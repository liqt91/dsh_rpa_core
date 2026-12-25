"""APA-S6B：探索策略门、success predicate 与跨重启主机熔断。"""

from __future__ import annotations

import hashlib
import json
import sqlite3
import time
from collections.abc import Callable
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from .agent import ActionJournal, AgentError
from .build import RunScope
from .contracts import NextAction, ProbePolicy, ToolResult
from .dom_snapshot import (
    SnapshotStore,
    covered_evidence_nodes,
    layout_overlap_warnings,
    page_error_status,
    validate_result_group,
)
from .evidence import redact_url
from .explore_contracts import (
    DomNode,
    DomSnapshot,
    ExplorationCriteria,
    ExploreDecision,
    HostCircuitState,
    ResultItem,
    SuccessPredicate,
    WatchPoint,
)

RISK_CATEGORIES = {
    "login",
    "captcha",
    "download",
    "delete",
    "payment",
    "follow",
    "trade",
    "navigate",
    "form_submit",
}
OP_CODES = {
    "click": "c",
    "hover": "h",
    "type": "t",
    "press_enter": "e",
    "press_escape": "x",
    "scroll": "s",
}


def origin_of(url: str) -> str:
    parsed = urlsplit(url)
    return f"{parsed.scheme.lower()}://{parsed.netloc.lower()}"


def host_of(url: str) -> str:
    return (urlsplit(url).hostname or "").lower()


def node_signature(node: DomNode) -> tuple[Any, ...]:
    """只含稳定定位语义；class/rect 的无关重绘不让目标失效。"""
    return (
        node.frame_id,
        node.tag,
        node.role,
        node.text,
        node.element_id,
        node.input_type,
        node.placeholder,
        node.target_url,
        node.action_tag,
    )


def node_signature_hash(node: DomNode) -> str:
    raw = json.dumps(node_signature(node), ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _canonical_hash(value: Any) -> str:
    raw = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _same_snapshot(stored: DomSnapshot, current: DomSnapshot) -> bool:
    first = stored.model_dump(mode="json", exclude={"snapshot_id", "layout_warnings"})
    second = current.model_dump(mode="json", exclude={"snapshot_id", "layout_warnings"})
    return first == second


def _valid_http_url(value: str) -> bool:
    parsed = urlsplit(value)
    return parsed.scheme in {"http", "https"} and bool(parsed.netloc)


def evaluate_predicate(snapshot: DomSnapshot, predicate: SuccessPredicate) -> bool:
    if predicate.visual_state:
        raise AgentError("VISUAL_PREDICATE_UNSUPPORTED")
    if predicate.url_contains and predicate.url_contains not in snapshot.url:
        return False
    if predicate.selected_text:
        candidates = [
            node
            for node in snapshot.nodes
            if node.text == predicate.selected_text and node.in_viewport and not node.occluded
        ]
        if not candidates or not any(node.selected for node in candidates):
            return False
    by_id = {node.node_id: node for node in snapshot.nodes}
    for node_id, expected in predicate.node_state.items():
        node = by_id.get(node_id)
        if node is None or node.frame_id != "0":
            return False
        if expected == "selected" and not node.selected:
            return False
        if expected == "enabled" and node.disabled:
            return False
        if expected == "disabled" and not node.disabled:
            return False
        if expected == "visible" and (not node.in_viewport or node.occluded):
            return False
        if expected not in {"selected", "enabled", "disabled", "visible"} and (
            not expected.startswith("text=") or node.text != expected.removeprefix("text=")
        ):
            raise AgentError("SUCCESS_PREDICATE_INVALID")
    return True


class HostCircuitStore:
    """按 host 持久化熔断；新预算或进程重启都不能清锁。"""

    def __init__(self, path: Path, *, clock: Callable[[], float] = time.time):
        self.path = path
        self.clock = clock
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connection() as connection:
            connection.execute("PRAGMA journal_mode=WAL")
            connection.execute(
                """CREATE TABLE IF NOT EXISTS apa_host_circuit (
                    host TEXT PRIMARY KEY,
                    state_json TEXT NOT NULL,
                    updated_at REAL NOT NULL
                )"""
            )

    @contextmanager
    def _connection(self):
        connection = sqlite3.connect(self.path, timeout=5)
        connection.row_factory = sqlite3.Row
        try:
            connection.execute("PRAGMA synchronous=FULL")
            yield connection
            connection.commit()
        finally:
            connection.close()

    def _save(self, state: HostCircuitState) -> HostCircuitState:
        with self._connection() as connection:
            connection.execute(
                "INSERT OR REPLACE INTO apa_host_circuit VALUES (?, ?, ?)",
                (state.host, state.model_dump_json(), self.clock()),
            )
        return state

    def get(self, host: str) -> HostCircuitState:
        host = host.lower()
        with self._connection() as connection:
            row = connection.execute(
                "SELECT state_json FROM apa_host_circuit WHERE host = ?", (host,)
            ).fetchone()
        if row is None:
            return HostCircuitState(host=host, state="NORMAL")
        return HostCircuitState.model_validate_json(row["state_json"])

    def observe(self, snapshot: DomSnapshot) -> HostCircuitState:
        host = host_of(snapshot.url)
        current = self.get(host)
        status = snapshot.page_error_status or page_error_status(snapshot)
        if current.state in {"COOLDOWN", "MANUAL_REQUIRED", "VERIFY", "STOPPED"}:
            return current
        now = self.clock()
        if status is None:
            if current.state == "NORMAL":
                return current
            return self._save(
                current.model_copy(
                    update={
                        "state": "NORMAL",
                        "consecutive_errors": 0,
                        "last_status": None,
                        "cooldown_until": None,
                        "revision": current.revision + 1,
                    }
                )
            )
        consecutive = current.consecutive_errors + 1 if current.last_status == status else 1
        next_state = "COOLDOWN" if consecutive >= 2 else "SUSPECTED"
        return self._save(
            current.model_copy(
                update={
                    "state": next_state,
                    "consecutive_errors": consecutive,
                    "last_status": status,
                    "last_evidence": f"HTTP {status} {redact_url(snapshot.url)}",
                    "cooldown_until": now + 300 if next_state == "COOLDOWN" else None,
                    "revision": current.revision + 1,
                }
            )
        )

    def require_not_open(self, url: str, *, for_verify: bool = False) -> None:
        state = self.get(host_of(url)).state
        blocked = {"MANUAL_REQUIRED", "STOPPED", "COOLDOWN"}
        if not for_verify:
            blocked.add("VERIFY")
        if state in blocked:
            raise AgentError("HOST_CIRCUIT_OPEN")

    def begin_recovery(self, url: str) -> HostCircuitState:
        host = host_of(url)
        current = self.get(host)
        if current.state not in {"COOLDOWN", "MANUAL_REQUIRED", "VERIFY"}:
            raise AgentError("HOST_CIRCUIT_NOT_OPEN")
        return self._save(
            current.model_copy(
                update={"state": "VERIFY", "cooldown_until": None, "revision": current.revision + 1}
            )
        )

    def verify_recovery(self, url: str, snapshot: DomSnapshot) -> HostCircuitState:
        """只接受真实新快照；文本声明或人工标志本身都不能解除熔断。"""
        host = host_of(url)
        current = self.get(host)
        if current.state != "VERIFY" or host_of(snapshot.url) != host:
            raise AgentError("HOST_VERIFY_FAILED")
        status = snapshot.page_error_status or page_error_status(snapshot)
        healthy = not (
            status
            or snapshot.captcha
            or snapshot.login_required
            or snapshot.unknown_challenge
            or not snapshot.nodes
            or not _valid_http_url(snapshot.url)
        )
        if not healthy:
            self._save(
                current.model_copy(
                    update={
                        "state": "COOLDOWN",
                        "consecutive_errors": max(2, current.consecutive_errors),
                        "last_evidence": f"VERIFY_FAILED {redact_url(snapshot.url)}",
                        "cooldown_until": self.clock() + 300,
                        "revision": current.revision + 1,
                    }
                )
            )
            raise AgentError("HOST_VERIFY_FAILED")
        return self._save(
            current.model_copy(
                update={
                    "state": "NORMAL",
                    "consecutive_errors": 0,
                    "last_status": None,
                    "last_evidence": f"VERIFY_OK {redact_url(snapshot.url)}",
                    "cooldown_until": None,
                    "revision": current.revision + 1,
                }
            )
        )


@dataclass(frozen=True)
class AuthorizedExploreAction:
    action: NextAction
    scope: RunScope
    decision: ExploreDecision
    node: DomNode
    snapshot_id: str
    baseline: WatchPoint
    risk_authorized: bool
    action_hash: str


class ExplorePolicyGate:
    """只校验当前快照上的模型提议；系统签发子动作 ID，风险授权不跨调用复用。"""

    def __init__(
        self,
        journal: ActionJournal,
        snapshots: SnapshotStore,
        circuit: HostCircuitStore,
        *,
        namespace: str,
        max_actions: int = 50,
    ):
        self.journal = journal
        self.snapshots = snapshots
        self.circuit = circuit
        self.namespace = namespace
        self.namespace_hash = hashlib.sha256(namespace.encode("utf-8")).hexdigest()[:10]
        self.max_actions = max_actions
        self._sequence = self._initial_sequence()

    def _prefix(self) -> str:
        return f"x{self.namespace_hash}-"

    def _initial_sequence(self) -> int:
        prefix = self._prefix()
        values = []
        for record in self.journal.records():
            if record.action_id.startswith(prefix):
                tail = record.action_id[len(prefix) :]
                if len(tail) > 2 and tail[1:].isdigit():
                    values.append(int(tail[1:]))
        return max(values, default=0) + 1

    def _session_records(self, session_id: str, code: str = "") -> list[Any]:
        prefix = self._prefix() + code
        return [
            record
            for record in self.journal.records()
            if record.action_id.startswith(prefix) and record.scope.get("session_id") == session_id
        ]

    def check_snapshot(self, snapshot: DomSnapshot, scope: RunScope) -> DomSnapshot:
        stored = self.snapshots.get(snapshot.snapshot_id)
        if not _same_snapshot(stored, snapshot):
            raise AgentError("SNAPSHOT_STALE")
        if origin_of(snapshot.url) not in set(scope.allowed_origins):
            raise AgentError("ORIGIN_NOT_ALLOWED")
        self.circuit.require_not_open(snapshot.url)
        if self.circuit.get(host_of(snapshot.url)).state != "NORMAL":
            raise AgentError("HOST_CIRCUIT_SUSPECTED")
        return stored

    @staticmethod
    def check_context(baseline: WatchPoint, current: WatchPoint) -> None:
        if baseline.url != current.url or baseline.goal_revision != current.goal_revision:
            raise AgentError("OBSERVATION_CONTEXT_CHANGED")

    @staticmethod
    def check_blockers(snapshot: DomSnapshot) -> None:
        if snapshot.page_error_status or page_error_status(snapshot):
            raise AgentError("SITE_CHALLENGE_SUSPECTED")
        if snapshot.captcha:
            raise AgentError("CAPTCHA_REQUIRED")
        if snapshot.login_required:
            raise AgentError("LOGIN_REQUIRED")
        if snapshot.unknown_challenge:
            raise AgentError("UNKNOWN_CHALLENGE")

    def _next_action_id(self, operation: str) -> str:
        while True:
            candidate = f"{self._prefix()}{OP_CODES[operation]}{self._sequence:04d}"
            self._sequence += 1
            if self.journal.get(candidate) is None:
                return candidate

    def authorize(
        self,
        decision: ExploreDecision | dict[str, Any],
        snapshot: DomSnapshot,
        *,
        scope: RunScope,
        state_version: int,
        baseline: WatchPoint,
        current: WatchPoint,
        probe_policy: ProbePolicy | None = None,
        risk_approver: Callable[[dict[str, Any]], bool] | None = None,
    ) -> AuthorizedExploreAction:
        decision = ExploreDecision.model_validate(decision)
        if decision.action != "act" or decision.operation is None:
            raise AgentError("EXPLORE_ACTION_REQUIRED")
        self.check_snapshot(snapshot, scope)
        self.check_blockers(snapshot)
        self.check_context(baseline, current)
        policy = probe_policy or ProbePolicy()
        if policy.interaction_level == "read_only":
            raise AgentError("INTERACTION_NOT_ALLOWED")
        session_records = self._session_records(scope.session_id)
        if len(session_records) >= self.max_actions:
            raise AgentError("BUDGET_EXCEEDED")

        matches = [node for node in snapshot.nodes if node.node_id == decision.node_id]
        if len(matches) != 1:
            raise AgentError("NODE_NOT_IN_SNAPSHOT")
        node = matches[0]
        if node.frame_id != "0":
            # 扩展当前 page.call/cdp.click 只执行顶层；绝不拿同 selector 点顶层冒充 iframe。
            raise AgentError("FRAME_EXECUTION_UNSUPPORTED")
        frame_url = node.frame_url or snapshot.url
        if frame_url != snapshot.url:
            raise AgentError("FRAME_TARGET_MISMATCH")
        if origin_of(frame_url) not in set(scope.allowed_origins):
            raise AgentError("FRAME_ORIGIN_NOT_ALLOWED")
        if not node.executable or not node.selector or node.disabled:
            raise AgentError("NODE_NOT_EXECUTABLE")
        if (
            len(
                [
                    item
                    for item in snapshot.nodes
                    if item.executable and node_signature(item) == node_signature(node)
                ]
            )
            != 1
        ):
            raise AgentError("TARGET_SIGNATURE_AMBIGUOUS")

        if decision.success_predicate is not None:
            evaluate_predicate(snapshot, decision.success_predicate)
        category = "safe" if decision.operation in {"press_escape", "scroll"} else node.category
        is_risk = category in RISK_CATEGORIES
        if category == "captcha":
            raise AgentError("CAPTCHA_ACTION_FORBIDDEN")
        if is_risk and policy.interaction_level != "guided":
            raise AgentError("RISK_ACTION_NOT_ALLOWED")
        click_like = decision.operation in {"click", "type", "press_enter"}
        click_used = len(
            self._session_records(scope.session_id, "c")
            + self._session_records(scope.session_id, "t")
            + self._session_records(scope.session_id, "e")
        )
        hover_used = len(self._session_records(scope.session_id, "h"))
        if click_like and click_used >= policy.click_limit:
            raise AgentError("BUDGET_EXCEEDED")
        if decision.operation == "hover" and hover_used >= policy.hover_limit:
            raise AgentError("BUDGET_EXCEEDED")
        if node.input_type == "password" and decision.operation in {"type", "press_enter"}:
            raise AgentError("PASSWORD_INPUT_FORBIDDEN")

        action_id = self._next_action_id(decision.operation)
        payload = {
            "decision": decision.model_dump(mode="json"),
            "snapshot_id": snapshot.snapshot_id,
            "action_epoch": current.action_epoch,
            "frame_id": node.frame_id,
            "selector": node.selector,
            "action_selector": node.action_selector,
        }
        action_hash = _canonical_hash(payload)
        for record in session_records:
            if record.args_hash == action_hash and record.status in {
                "started",
                "running",
                "unknown",
                "succeeded",
            }:
                raise AgentError("REPEATED_ACTION")

        risk_authorized = False
        if is_risk:
            request = {
                "action_id": action_id,
                "action_hash": action_hash,
                "snapshot_id": snapshot.snapshot_id,
                "action_epoch": current.action_epoch,
                "category": category,
                "operation": decision.operation,
                "node_signature_hash": node_signature_hash(node),
            }
            risk_authorized = risk_approver is not None and risk_approver(request) is True
            if not risk_authorized:
                raise AgentError("RISK_ACTION_AUTH_REQUIRED")

        action = NextAction(
            kind="probe_page",
            action_id=action_id,
            state_version=state_version,
            args=payload,
            reason="S6B 子动作；系统签发，绑定快照与 epoch",
        )
        self.journal.begin(action, scope)
        return AuthorizedExploreAction(
            action=action,
            scope=scope,
            decision=decision,
            node=node,
            snapshot_id=snapshot.snapshot_id,
            baseline=current,
            risk_authorized=risk_authorized,
            action_hash=action_hash,
        )

    def fail_started(self, grant: AuthorizedExploreAction, code: str) -> None:
        record = self.journal.get(grant.action.action_id)
        if record is not None and record.status == "started":
            self.journal.fail(
                ToolResult(
                    action_id=grant.action.action_id,
                    state_version=grant.action.state_version,
                    status="failed",
                    error_code=code,
                )
            )

    def rebind_results(
        self,
        original: DomSnapshot,
        fresh: DomSnapshot,
        results: list[ResultItem],
    ) -> list[ResultItem]:
        old_by_id = {node.node_id: node for node in original.nodes}
        rebound: list[ResultItem] = []
        for item in results:
            ids = []
            for old_id in item.evidence_node_ids:
                source = old_by_id.get(old_id)
                if source is None:
                    raise AgentError("INVALID_RESULT_EVIDENCE")
                matches = [
                    node for node in fresh.nodes if node_signature(node) == node_signature(source)
                ]
                if len(matches) > 1 and source.group_text:
                    matches = [node for node in matches if node.group_text == source.group_text]
                if len(matches) != 1:
                    raise AgentError("RESULT_EVIDENCE_STALE")
                ids.append(matches[0].node_id)
            rebound.append(item.model_copy(update={"evidence_node_ids": ids}))
        return rebound

    def verify_finish(
        self,
        original_snapshot: DomSnapshot,
        fresh_snapshot: DomSnapshot,
        decision: ExploreDecision,
        *,
        scope: RunScope,
        criteria: ExplorationCriteria,
    ) -> tuple[list[ResultItem], list[str], dict[str, dict[str, str]]]:
        if decision.action != "finish":
            raise AgentError("FINISH_DECISION_REQUIRED")
        stored = self.check_snapshot(fresh_snapshot, scope)
        self.check_blockers(stored)
        if stored.url != original_snapshot.url:
            raise AgentError("OBSERVATION_CONTEXT_CHANGED")

        confirmed: dict[str, dict[str, str]] = {}
        for index, predicate in enumerate(criteria.success_predicates):
            if not evaluate_predicate(stored, predicate):
                raise AgentError("TARGET_STATE_NOT_APPLIED")
            confirmed[f"goal:{index}"] = predicate.model_dump(mode="json")

        if criteria.require_results and not decision.result:
            raise AgentError("RESULT_REQUIRED")
        results = self.rebind_results(original_snapshot, stored, decision.result)
        group_ids: list[str] = []
        for item in results:
            if not _valid_http_url(item.url) or (
                criteria.require_result_links and item.url.rstrip("/") == stored.url.rstrip("/")
            ):
                raise AgentError("RESULT_DIRECT_LINK_REQUIRED")
            if criteria.require_result_groups or criteria.require_result_links:
                group_id = validate_result_group(
                    stored,
                    item,
                    require_link=criteria.require_result_links,
                )
            else:
                known = {node.node_id for node in stored.nodes}
                if not set(item.evidence_node_ids).issubset(known):
                    raise AgentError("INVALID_RESULT_EVIDENCE")
                group_id = ""
            if group_id:
                group_ids.append(group_id)
        evidence_ids = {node_id for item in results for node_id in item.evidence_node_ids} | set(
            group_ids
        )
        warnings = layout_overlap_warnings(stored)
        if covered_evidence_nodes(stored, evidence_ids) or any(
            evidence_ids.intersection(warning.affected_node_ids) for warning in warnings
        ):
            raise AgentError("LAYOUT_EVIDENCE_UNRELIABLE")
        return results, list(dict.fromkeys(group_ids)), confirmed
