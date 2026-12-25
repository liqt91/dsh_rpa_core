"""APA-S6C：DOM 语义探索子循环（observe→decide→gate→act→settle→verify）。

只通过 ExplorePolicyGate 和 ExploreRuntime 执行动作；模型只拿到 node_id/cursor，
不直接拿 selector 点火。本子循环由 snapshot_mode="dom_semantic" 显式隔离启用。
"""

from __future__ import annotations

import hashlib
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from pydantic import ValidationError

from .agent import ActionJournal, AgentError
from .build import RunScope
from .contracts import NextAction, ProbePolicy, ToolResult
from .dom_snapshot import SnapshotStore, result_groups
from .evidence import redact_url
from .explore_contracts import (
    DomNode,
    DomSnapshot,
    ExplorationCriteria,
    ExploreDecision,
    SemanticExplorationResult,
    SuccessPredicate,
    ViewportLayout,
)
from .explore_policy import (
    ExplorePolicyGate,
    HostCircuitStore,
    node_signature_hash,
    origin_of,
)
from .explore_runtime import ExploreRuntime, ObservationWatch

_BLOCKER_STATUS = {
    "CAPTCHA_REQUIRED": "needs_user",
    "LOGIN_REQUIRED": "needs_user",
    "UNKNOWN_CHALLENGE": "needs_user",
    "RISK_ACTION_AUTH_REQUIRED": "needs_user",
    "RISK_ACTION_NOT_ALLOWED": "needs_user",
    "SITE_CHALLENGE_SUSPECTED": "blocked",
    "HOST_CIRCUIT_OPEN": "blocked",
    "HOST_CIRCUIT_SUSPECTED": "blocked",
    "BUDGET_EXCEEDED": "budget_exceeded",
}
_UNKNOWN_OUTCOME_CODES = {"ACTION_OUTCOME_UNKNOWN", "ACTION_RECOVERY_REQUIRED"}
_MAX_GOAL_PREDICATES = 8


@dataclass
class SemanticRunReport:
    result: SemanticExplorationResult
    final_url: str
    title: str
    snapshot_id: str
    interactive: list[dict[str, Any]] = field(default_factory=list)
    steps: list[dict[str, Any]] = field(default_factory=list)
    paths: list[dict[str, Any]] = field(default_factory=list)
    blockers: list[str] = field(default_factory=list)
    hover_count: int = 0
    click_count: int = 0
    evidence_refs: list[str] = field(default_factory=list)
    semantic: dict[str, Any] = field(default_factory=dict)
    cursor_pages: list[str] = field(default_factory=list)

    @property
    def completed(self) -> bool:
        return self.result.status == "completed"


def interactive_from_snapshot(snapshot: DomSnapshot, limit: int = 30) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for node in snapshot.nodes:
        if not node.executable or not node.selector:
            continue
        rows.append({
            "tag": node.tag[:32],
            "role": node.role[:32],
            "text": node.text[:60],
            "css": node.action_selector or node.selector,
            "accessibleName": node.text[:200],
            "placeholder": node.placeholder[:200],
            "label": node.text[:200],
        })
        if len(rows) >= limit:
            break
    return rows


def make_semantic_runner(
    client_factory: Callable[[], Any],
    *,
    snapshots_path: Path | str,
    circuit_path: Path | str,
    settle_seconds: float = 0.3,
    wait_seconds: float = 0.5,
) -> Callable[..., SemanticRunReport]:
    """生产/本地 fixture 适配器：绑定真实扩展客户端与独立证据 SQLite。"""
    snapshots_path = Path(snapshots_path)
    circuit_path = Path(circuit_path)

    def run_semantic(
        url: str,
        *,
        timeout_seconds: float,
        policy: ProbePolicy,
        scope: RunScope,
        action: NextAction,
        goal: str,
        criteria: ExplorationCriteria,
        decide_fn: Callable[[dict[str, Any]], Any],
        journal: ActionJournal,
        risk_approver: Callable[[dict[str, Any]], bool] | None,
        on_event: Callable[[dict[str, Any]], None] | None = None,
        on_lifecycle: Callable[[dict[str, Any]], None] | None = None,
    ) -> SemanticRunReport:
        client = client_factory()
        namespace = f"{scope.session_id}:{action.action_id}"
        explorer = SemanticExplorer(
            client,
            journal,
            SnapshotStore(snapshots_path),
            HostCircuitStore(circuit_path),
            namespace=namespace,
            max_actions=min(
                policy.click_limit + policy.hover_limit + 4,
                50,
            ),
            settle_seconds=settle_seconds,
            wait_seconds=wait_seconds,
            on_event=on_event,
            on_lifecycle=on_lifecycle,
        )
        return explorer.run(
            url,
            scope=scope,
            policy=policy,
            goal=goal,
            criteria=criteria,
            state_version=action.state_version,
            timeout_seconds=timeout_seconds,
            decide_fn=decide_fn,
            risk_approver=risk_approver,
        )

    return run_semantic


class SemanticExplorer:
    def __init__(
        self,
        client: Any,
        journal: ActionJournal,
        snapshots: SnapshotStore,
        circuit: HostCircuitStore,
        *,
        namespace: str,
        max_steps: int = 16,
        max_model_calls: int = 16,
        max_actions: int = 50,
        max_waits: int = 3,
        settle_seconds: float = 0.0,
        wait_seconds: float = 0.0,
        sleeper: Callable[[float], None] = time.sleep,
        on_event: Callable[[dict[str, Any]], None] | None = None,
        on_lifecycle: Callable[[dict[str, Any]], None] | None = None,
    ):
        self.client = client
        self.journal = journal
        self.snapshots = snapshots
        self.circuit = circuit
        self.namespace = namespace
        self.namespace_hash = hashlib.sha256(namespace.encode("utf-8")).hexdigest()[:10]
        self.max_steps = max(1, min(int(max_steps), 50))
        self.max_model_calls = max(1, min(int(max_model_calls), 50))
        self.max_actions = max(1, min(int(max_actions), 100))
        self.max_waits = max(0, min(int(max_waits), 10))
        self.settle_seconds = settle_seconds
        self.wait_seconds = wait_seconds
        self.sleeper = sleeper
        self.on_event = on_event
        self.on_lifecycle = on_lifecycle

    def _emit(self, kind: str, status: str, detail: str = "") -> None:
        if self.on_event is not None:
            self.on_event({"kind": kind, "status": status, "detail": detail})

    def _lifecycle(self, stage: str, status: str = "succeeded") -> None:
        if self.on_lifecycle is not None:
            self.on_lifecycle({"stage": stage, "status": status})

    def _tabs(self) -> list[dict[str, Any]]:
        response = self.client.submit("tabs.list", {}, timeout_seconds=10)
        tabs = response.get("tabs")
        return [item for item in tabs if isinstance(item, dict)] if isinstance(tabs, list) else []

    def _check_no_running_children(self, session_id: str) -> None:
        prefixes = (f"x{self.namespace_hash}-", f"d{self.namespace_hash}-")
        for record in self.journal.records():
            if not record.action_id.startswith(prefixes):
                continue
            if record.scope.get("session_id") != session_id:
                continue
            if record.status in {"started", "running", "unknown"}:
                raise AgentError("ACTION_RECOVERY_REQUIRED")

    @staticmethod
    def _node_view(node: DomNode) -> dict[str, Any]:
        return {
            "node_id": node.node_id,
            "tag": node.tag,
            "role": node.role,
            "text": node.text[:160],
            "input_type": node.input_type,
            "placeholder": node.placeholder,
            "category": node.category,
            "selected": node.selected,
            "disabled": node.disabled,
            "executable": node.executable,
            "frame_id": node.frame_id,
            "occluded": node.occluded,
            "group_id": node.group_id,
            "target_url": node.target_url,
        }

    def _decide_journaled(
        self,
        decide_fn: Callable[[dict[str, Any]], Any],
        context: dict[str, Any],
        watch: ObservationWatch,
        scope: RunScope,
        state_version: int,
        seq: int,
        feedback_note: str,
    ) -> tuple[ExploreDecision | None, str]:
        """模型决策写 ActionJournal；超时/网络异常记失败不重放，进程崩溃保留 running。"""
        payload = {
            "decision_kind": "explore",
            "snapshot_id": context["snapshot_id"],
            "cursor": context["cursor"],
            "goal_hash": hashlib.sha256(
                str(context["goal"]).encode("utf-8")
            ).hexdigest(),
            "feedback": feedback_note[:80],
        }
        action_id = f"d{self.namespace_hash}-{seq:04d}"
        envelope = NextAction(
            kind="probe_page",
            action_id=action_id,
            state_version=state_version,
            args=payload,
            reason="S6C 探索子决策；系统签发 ID，只存参数 hash",
        )
        self.journal.begin(envelope, scope)
        self.journal.mark_running(action_id)
        try:
            raw, _, after = watch.during(lambda: decide_fn(context))
        except Exception as exc:  # noqa: BLE001 - 模型超时/异常不盲重放，映射为确定性失败码
            code = getattr(exc, "code", None)
            safe_code = (
                str(code)
                if code and str(code).replace("_", "").isalnum()
                else "EXPLORE_PROVIDER_FAILED"
            )
            self.journal.fail(
                ToolResult(
                    action_id=action_id,
                    state_version=state_version,
                    status="failed",
                    error_code=safe_code[:64],
                )
            )
            return None, safe_code[:64]
        try:
            decision = ExploreDecision.model_validate(raw)
        except ValidationError:
            self.journal.fail(
                ToolResult(
                    action_id=action_id,
                    state_version=state_version,
                    status="failed",
                    error_code="EXPLORE_DECISION_INVALID",
                )
            )
            return None, "EXPLORE_DECISION_INVALID"
        decision_hash = hashlib.sha256(
            decision.model_dump_json().encode("utf-8")
        ).hexdigest()
        self.journal.complete(
            ToolResult(
                action_id=action_id,
                state_version=state_version,
                status="succeeded",
                output={"decision_hash": decision_hash, "kind": decision.action},
            )
        )
        del after
        return decision, ""

    def run(
        self,
        url: str,
        *,
        scope: RunScope,
        policy: ProbePolicy | None = None,
        goal: str = "",
        criteria: ExplorationCriteria | None = None,
        state_version: int = 0,
        timeout_seconds: float = 30,
        decide_fn: Callable[[dict[str, Any]], Any],
        risk_approver: Callable[[dict[str, Any]], bool] | None = None,
    ) -> SemanticRunReport:
        policy = policy or ProbePolicy()
        base_criteria = criteria or ExplorationCriteria()
        self._check_no_running_children(scope.session_id)
        policy_gate = ExplorePolicyGate(
            self.journal,
            self.snapshots,
            self.circuit,
            namespace=self.namespace,
            max_actions=self.max_actions,
        )
        runtime = ExploreRuntime(
            self.client,
            policy_gate,
            settle_seconds=self.settle_seconds,
            sleeper=self.sleeper,
        )
        goal_predicates = list(base_criteria.success_predicates)
        confirmed_expectations: dict[str, dict[str, str]] = {}
        observed_cursors: list[str] = []
        observed_node_ids: list[str] = []
        covered_regions: set[str] = set()
        executed_semantic: set[tuple[str, str, str]] = set()
        steps: list[dict[str, Any]] = []
        paths: list[dict[str, Any]] = []
        blockers: list[str] = []
        evidence_refs: list[str] = []
        hover_count = 0
        click_count = 0
        model_calls = 0
        waits = 0
        finish_rejections = 0
        no_progress = 0
        last_feedback = ""
        current_cursor = ""

        created = self.client.submit(
            "tabs.create", {"url": "about:blank", "active": True},
            timeout_seconds=timeout_seconds,
        )
        root_tab_id = int(created["tabId"])
        active_tab_id = root_tab_id
        owned_tabs = [root_tab_id]
        known_tab_ids = {root_tab_id}
        self._lifecycle("created")
        run_scope = scope.model_copy(update={"tab_id": root_tab_id})
        try:
            self.client.submit(
                "tabs.navigate",
                {
                    "tabId": root_tab_id,
                    "url": url,
                    "timeoutMs": int(timeout_seconds * 1000),
                },
                timeout_seconds=timeout_seconds,
            )
            self._lifecycle("navigated")
            watch = runtime.watch_for(active_tab_id, goal_revision=1)
            snapshot = runtime.observe_snapshot(run_scope, url, timeout_seconds=timeout_seconds)
            # 空初读短窗重读：不能拿首屏未渲染的空页当最终事实。
            for _ in range(2):
                if snapshot.nodes or snapshot.title:
                    break
                if self.wait_seconds > 0:
                    self.sleeper(self.wait_seconds)
                snapshot = runtime.observe_snapshot(
                    run_scope, url, timeout_seconds=timeout_seconds
                )
            evidence_refs.append(snapshot.snapshot_id)
        except AgentError as exc:
            fallback = DomSnapshot(
                snapshot_id="unsaved",
                url=url,
                layout=ViewportLayout(viewport_width=1280, viewport_height=800, dpr=1),
            )
            blockers = [exc.code]
            self._emit("explore_semantic", "failed", exc.code)
            return self._build_report(
                _BLOCKER_STATUS.get(exc.code, "needs_review"),
                fallback,
                results=[],
                confirmed=confirmed_expectations,
                observed_node_ids=observed_node_ids,
                covered_regions=sorted(covered_regions),
                uncaptured=[],
                layout_warnings=[],
                steps=steps,
                paths=paths,
                blockers=blockers,
                hover_count=hover_count,
                click_count=click_count,
                evidence_refs=evidence_refs,
                interactive=[],
            )
        except Exception:
            # 非预期异常/模拟进程崩溃：保留标签现场，父动作由上层按 running 处理。
            raise

        def record_observed(page) -> None:
            for item in page.nodes:
                if item.node_id not in observed_node_ids:
                    observed_node_ids.append(item.node_id)
            covered_regions.update(page.coverage.covered_regions)

        initial_page = self.snapshots.page(snapshot.snapshot_id, "")
        observed_cursors.append("")
        record_observed(initial_page)

        for _step_index in range(self.max_steps):
            page = self.snapshots.page(snapshot.snapshot_id, current_cursor)
            record_observed(page)
            coverage = self.snapshots.coverage(snapshot.snapshot_id, observed_cursors)
            watch.observe()
            context: dict[str, Any] = {
                "goal": goal,
                "url": snapshot.url,
                "title": snapshot.title,
                "snapshot_id": snapshot.snapshot_id,
                "cursor": current_cursor,
                "nodes": [self._node_view(item) for item in page.nodes],
                "result_groups": [
                    item.model_dump(mode="json") for item in result_groups(snapshot, limit=20)
                ],
                "pagination": {
                    "total_nodes": coverage.total_nodes,
                    "has_more": page.has_more,
                    "next_cursor": page.next_cursor or "",
                    "remaining_count": len(page.coverage.remaining_node_ids),
                    "observed_count": len(observed_node_ids),
                },
                "coverage": coverage.model_dump(mode="json"),
                "criteria": base_criteria.model_dump(mode="json"),
                "goal_predicates": [
                    item.model_dump(mode="json") for item in goal_predicates
                ],
                "confirmed_expectations": confirmed_expectations,
                "feedback": last_feedback,
                "policy": {
                    "interaction_level": policy.interaction_level,
                },
                "recent_steps": [
                    {key: step.get(key, "") for key in ("action", "operation", "status", "error")}
                    for step in steps[-6:]
                ],
                "schema": ExploreDecision.model_json_schema(),
            }
            if model_calls >= self.max_model_calls:
                blockers = ["BUDGET_EXCEEDED"]
                return self._finish_report(
                    "budget_exceeded", snapshot, root_tab_id, owned_tabs, steps, paths,
                    blockers, hover_count, click_count, evidence_refs, confirmed_expectations,
                    observed_node_ids, sorted(covered_regions), [],
                    interactive_from_snapshot(snapshot),
                )
            model_calls += 1
            decision, error_or_context = self._decide_journaled(
                decide_fn, context, watch, run_scope, state_version, model_calls, last_feedback
            )
            if decision is None:
                blockers = [error_or_context or "EXPLORE_PROVIDER_FAILED"]
                status: Literal[
                    "completed", "needs_user", "blocked", "budget_exceeded", "needs_review"
                ] = "needs_review"
                return self._finish_report(
                    status, snapshot, root_tab_id, owned_tabs, steps, paths, blockers,
                    hover_count, click_count, evidence_refs, confirmed_expectations,
                    observed_node_ids, sorted(covered_regions), [],
                    interactive_from_snapshot(snapshot),
                    close_tabs=False,
                )
            last_feedback = ""

            if decision.action == "observe":
                try:
                    next_page = self.snapshots.page(snapshot.snapshot_id, decision.cursor)
                except AgentError as exc:
                    blockers = [exc.code]
                    return self._finish_report(
                        "needs_review", snapshot, root_tab_id, owned_tabs, steps, paths,
                        blockers, hover_count, click_count, evidence_refs,
                        confirmed_expectations, observed_node_ids, sorted(covered_regions),
                        [], interactive_from_snapshot(snapshot), close_tabs=False,
                    )
                if decision.cursor in observed_cursors:
                    no_progress += 1
                else:
                    no_progress = 0
                observed_cursors.append(decision.cursor)
                record_observed(next_page)
                current_cursor = decision.cursor
                steps.append({
                    "kind": "observe",
                    "selector": "",
                    "text": decision.cursor,
                    "status": "succeeded",
                    "category": "read_only",
                    "action_id": "",
                    "target_url": redact_url(snapshot.url),
                    "error": "",
                    "added": [],
                })
                self._emit("explore_semantic", "done", f"observe {len(next_page.nodes)} 节点")
                if no_progress >= 3:
                    blockers = ["NO_PROGRESS"]
                    return self._finish_report(
                        "needs_review", snapshot, root_tab_id, owned_tabs, steps, paths,
                        blockers, hover_count, click_count, evidence_refs,
                        confirmed_expectations, observed_node_ids, sorted(covered_regions),
                        [], interactive_from_snapshot(snapshot), close_tabs=False,
                    )
                continue

            if decision.action == "wait":
                waits += 1
                if waits > self.max_waits:
                    blockers = ["BUDGET_EXCEEDED"]
                    return self._finish_report(
                        "budget_exceeded", snapshot, root_tab_id, owned_tabs, steps, paths,
                        blockers, hover_count, click_count, evidence_refs,
                        confirmed_expectations, observed_node_ids, sorted(covered_regions),
                        [], interactive_from_snapshot(snapshot), close_tabs=False,
                    )
                if self.wait_seconds > 0:
                    self.sleeper(self.wait_seconds)
                snapshot = runtime.observe_snapshot(
                    run_scope, url, timeout_seconds=timeout_seconds
                )
                if snapshot.snapshot_id not in evidence_refs:
                    evidence_refs.append(snapshot.snapshot_id)
                del evidence_refs[:-20]
                current_cursor = ""
                observed_cursors.clear()
                observed_cursors.append("")
                steps.append({
                    "kind": "wait", "selector": "", "text": "", "status": "succeeded",
                    "category": "read_only", "action_id": "",
                    "target_url": redact_url(snapshot.url),
                    "error": "", "added": [],
                })
                last_feedback = "waited"
                continue

            if decision.action == "act":
                node_matches = [
                    item for item in snapshot.nodes if item.node_id == decision.node_id
                ]
                node_sig_hash = (
                    node_signature_hash(node_matches[0])
                    if len(node_matches) == 1
                    else ""
                )
                semantic_key = (
                    node_sig_hash, decision.operation or "", decision.text
                )
                if node_sig_hash and (
                    (snapshot.url, *semantic_key) in executed_semantic
                ):
                    no_progress += 1
                    last_feedback = "REPEATED_ACTION"
                    steps.append({
                        "kind": decision.operation or "click",
                        "selector": "",
                        "text": node_matches[0].text[:80] if node_matches else "",
                        "status": "skipped",
                        "category": node_matches[0].category if node_matches else "safe",
                        "action_id": "",
                        "target_url": "",
                        "error": "REPEATED_ACTION",
                        "added": [],
                    })
                    if no_progress >= 3:
                        blockers = ["NO_PROGRESS"]
                        return self._finish_report(
                            "needs_review", snapshot, root_tab_id, owned_tabs, steps, paths,
                            blockers, hover_count, click_count, evidence_refs,
                            confirmed_expectations, observed_node_ids,
                            sorted(covered_regions), [], interactive_from_snapshot(snapshot),
                            close_tabs=False,
                        )
                    continue

                current_page_url = snapshot.url
                node_label = node_matches[0].text if node_matches else ""

                def approve_risk(
                    request: dict[str, Any],
                    *,
                    _url: str = current_page_url,
                    _text: str = node_label,
                ) -> bool:
                    if risk_approver is None:
                        return False
                    enriched = {**request, "url": _url, "text": _text}
                    try:
                        return risk_approver(enriched) is True
                    except Exception:  # noqa: BLE001 - 授权通道异常按未授权处理
                        return False

                before_point = watch.observe()
                try:
                    grant = policy_gate.authorize(
                        decision,
                        snapshot,
                        scope=run_scope,
                        state_version=state_version,
                        baseline=before_point,
                        current=watch.observe(),
                        probe_policy=policy,
                        risk_approver=approve_risk,
                    )
                except AgentError as exc:
                    if exc.code in _UNKNOWN_OUTCOME_CODES:
                        raise
                    mapped = _BLOCKER_STATUS.get(exc.code)
                    steps.append({
                        "kind": decision.operation or "click",
                        "selector": "",
                        "text": node_matches[0].text[:80] if node_matches else "",
                        "status": "failed",
                        "category": node_matches[0].category if node_matches else "safe",
                        "action_id": "",
                        "target_url": "",
                        "error": exc.code,
                        "added": [],
                    })
                    if mapped is not None:
                        blockers = [exc.code]
                        return self._finish_report(
                            mapped, snapshot, root_tab_id, owned_tabs, steps, paths,
                            blockers, hover_count, click_count, evidence_refs,
                            confirmed_expectations, observed_node_ids,
                            sorted(covered_regions), [], interactive_from_snapshot(snapshot),
                            close_tabs=False,
                        )
                    if exc.code in {"OBSERVATION_CONTEXT_CHANGED", "TARGET_SIGNATURE_STALE"}:
                        # URL/目标已变或语义重基线失败：重新观察后再让模型规划，不点火旧目标。
                        snapshot = runtime.observe_snapshot(
                            run_scope, snapshot.url, timeout_seconds=timeout_seconds
                        )
                    last_feedback = exc.code
                    no_progress += 1 if exc.code == "REPEATED_ACTION" else 0
                    continue

                try:
                    executed = runtime.execute_act(grant, probe_policy=policy)
                except AgentError as exc:
                    if exc.code in _UNKNOWN_OUTCOME_CODES:
                        # 子动作保持 running，父动作也不得写成成功；直接向上抛。
                        raise
                    last_feedback = exc.code
                    steps.append({
                        "kind": decision.operation or "click",
                        "selector": "",
                        "text": grant.node.text[:80],
                        "status": "failed",
                        "category": grant.node.category,
                        "action_id": grant.action.action_id,
                        "target_url": redact_url(grant.node.target_url),
                        "error": exc.code,
                        "added": [],
                    })
                    # 排序未生效等结果已点火但后置未证实的记录是 succeeded(uncertain)，
                    # 记录语义指纹，阻止原语义原样重放。
                    if exc.code == "TARGET_STATE_NOT_APPLIED":
                        executed_semantic.add((snapshot.url, *semantic_key))
                    continue

                executed_semantic.add((snapshot.url, *semantic_key))
                confirmed_expectations.update(executed.confirmed_expectations)
                self._remember_goal_predicate(
                    goal_predicates, decision.success_predicate
                )
                if decision.operation in {"click", "type", "press_enter"}:
                    click_count += 1
                elif decision.operation == "hover":
                    hover_count += 1
                steps.append({
                    "kind": decision.operation or "click",
                    "selector": "",
                    "text": grant.node.text[:80],
                    "status": "succeeded",
                    "category": grant.node.category,
                    "action_id": grant.action.action_id,
                    "target_url": redact_url(grant.node.target_url),
                    "error": "",
                    "added": [],
                })
                self._emit(
                    "explore_semantic", "done",
                    f"{decision.operation} {grant.node.text[:40]}".strip(),
                )

                try:
                    active_tab_id, run_scope, new_tab_url = self._settle_and_follow(
                        active_tab_id, known_tab_ids, owned_tabs, run_scope
                    )
                    watch = runtime.watch_for(active_tab_id)
                    if new_tab_url:
                        # target=_blank 打开新标签：从新标签重新读完整快照，绝不继续读旧标签。
                        snapshot = runtime.observe_snapshot(
                            run_scope, new_tab_url, timeout_seconds=timeout_seconds
                        )
                    else:
                        snapshot = executed.snapshot
                    if snapshot.snapshot_id not in evidence_refs:
                        evidence_refs.append(snapshot.snapshot_id)
                    del evidence_refs[:-20]
                except AgentError as exc:
                    mapped = _BLOCKER_STATUS.get(exc.code, "needs_review")
                    blockers = [exc.code]
                    return self._finish_report(
                        mapped, snapshot, root_tab_id, owned_tabs, steps, paths,
                        blockers, hover_count, click_count, evidence_refs,
                        confirmed_expectations, observed_node_ids,
                        sorted(covered_regions), [], interactive_from_snapshot(snapshot),
                        close_tabs=False,
                    )
                current_cursor = ""
                observed_cursors.clear()
                observed_cursors.append("")
                record_observed(self.snapshots.page(snapshot.snapshot_id, ""))
                no_progress = 0
                continue

            # action == "finish"
            effective = base_criteria.model_copy(update={
                "success_predicates": goal_predicates[:_MAX_GOAL_PREDICATES],
            })
            try:
                results, _group_ids, finish_confirmed, fresh = runtime.finish(
                    snapshot, decision, scope=run_scope, criteria=effective
                )
            except AgentError as exc:
                if exc.code in _UNKNOWN_OUTCOME_CODES:
                    raise
                finish_rejections += 1
                last_feedback = exc.code
                steps.append({
                    "kind": "finish", "selector": "", "text": "", "status": "failed",
                    "category": "safe", "action_id": "", "target_url": "",
                    "error": exc.code, "added": [],
                })
                if finish_rejections >= 3 or exc.code in {
                    "OBSERVATION_CONTEXT_CHANGED", "SNAPSHOT_COVERAGE_INCOMPLETE"
                }:
                    blockers = [exc.code]
                    return self._finish_report(
                        "needs_review", snapshot, root_tab_id, owned_tabs, steps, paths,
                        blockers, hover_count, click_count, evidence_refs,
                        confirmed_expectations, observed_node_ids,
                        sorted(covered_regions), [], interactive_from_snapshot(snapshot),
                        close_tabs=False,
                    )
                continue

            confirmed_expectations.update(finish_confirmed)
            all_confirmed = dict(confirmed_expectations)
            snapshot = fresh
            if fresh.snapshot_id not in evidence_refs:
                evidence_refs.append(fresh.snapshot_id)
            coverage = self.snapshots.coverage(snapshot.snapshot_id, observed_cursors)
            report = self._build_report(
                "completed",
                snapshot,
                results=results,
                confirmed=all_confirmed,
                observed_node_ids=list(dict.fromkeys([
                    *observed_node_ids,
                    *(node.node_id for node in page.nodes),
                ])),
                covered_regions=sorted(covered_regions),
                uncaptured=fresh.uncaptured_regions,
                layout_warnings=fresh.layout_warnings,
                steps=steps,
                paths=paths,
                blockers=[],
                hover_count=hover_count,
                click_count=click_count,
                evidence_refs=evidence_refs,
                interactive=interactive_from_snapshot(fresh),
            )
            report.semantic["coverage"] = coverage.model_dump(mode="json")
            report.cursor_pages = list(observed_cursors)
            closed = self._close_quietly(owned_tabs)
            if closed:
                self._lifecycle("closed")
            self._emit("explore_semantic", "done", "completed")
            return report

        blockers = ["BUDGET_EXCEEDED"]
        return self._finish_report(
            "budget_exceeded", snapshot, root_tab_id, owned_tabs, steps, paths,
            blockers, hover_count, click_count, evidence_refs, confirmed_expectations,
            observed_node_ids, sorted(covered_regions), [], interactive_from_snapshot(snapshot),
            close_tabs=False,
        )

    @staticmethod
    def _remember_goal_predicate(
        goal_predicates: list[SuccessPredicate], predicate: SuccessPredicate | None
    ) -> None:
        if predicate is None or not (predicate.selected_text or predicate.url_contains):
            return
        known = {item.model_dump_json() for item in goal_predicates}
        if predicate.model_dump_json() not in known and len(goal_predicates) < _MAX_GOAL_PREDICATES:
            goal_predicates.append(predicate)

    def _settle_and_follow(
        self,
        active_tab_id: int,
        known_tab_ids: set[int],
        owned_tabs: list[int],
        run_scope: RunScope,
    ) -> tuple[int, RunScope, str]:
        tabs = self._tabs()
        new_tabs = [
            item for item in tabs
            if int(item.get("id") or 0) not in known_tab_ids and item.get("id") is not None
        ]
        if new_tabs:
            candidate = new_tabs[-1]
            candidate_id = int(candidate["id"])
            new_url = str(candidate.get("url") or "")
            if origin_of(new_url) not in set(run_scope.allowed_origins):
                raise AgentError("ORIGIN_NOT_ALLOWED")
            self.client.submit(
                "tabs.activate", {"tabId": candidate_id}, timeout_seconds=5
            )
            known_tab_ids.add(candidate_id)
            owned_tabs.append(candidate_id)
            self._emit("explore_semantic", "done", f"跟随新标签 {candidate_id}")
            return (
                candidate_id,
                run_scope.model_copy(update={"tab_id": candidate_id}),
                new_url,
            )
        return active_tab_id, run_scope, ""

    def _close_quietly(self, tab_ids: list[int]) -> list[int]:
        closed: list[int] = []
        for tab_id in dict.fromkeys(tab_ids):
            try:
                self.client.submit("tabs.close", {"tabId": tab_id}, timeout_seconds=5)
                closed.append(tab_id)
            except Exception:  # noqa: BLE001 - 关闭失败不覆盖探索结论
                pass
        return closed

    def _build_report(
        self,
        status: Literal["completed", "needs_user", "blocked", "budget_exceeded", "needs_review"],
        snapshot: DomSnapshot,
        *,
        results,
        confirmed: dict[str, dict[str, str]],
        observed_node_ids: list[str],
        covered_regions: list[str],
        uncaptured: list,
        layout_warnings: list,
        steps: list[dict[str, Any]],
        paths: list[dict[str, Any]],
        blockers: list[str],
        hover_count: int,
        click_count: int,
        evidence_refs: list[str],
        interactive: list[dict[str, Any]],
    ) -> SemanticRunReport:
        semantic_result = SemanticExplorationResult(
            status=status,
            results=list(results),
            observed_node_ids=observed_node_ids[:5000],
            covered_regions=covered_regions,
            uncaptured_regions=uncaptured,
            confirmed_expectations=confirmed,
            layout_warnings=layout_warnings,
        )
        semantic_view = {
            "status": status,
            "blockers": blockers[:10],
            "results": [
                {
                    "title": item.title[:200],
                    "text": item.text[:400],
                    "url": redact_url(item.url),
                    "evidence_node_ids": item.evidence_node_ids[:8],
                    "group_id": item.group_id,
                }
                for item in results[:5]
            ],
            "confirmed_expectations": confirmed,
            "observed_count": len(observed_node_ids),
            "covered_regions": covered_regions,
            "uncaptured_regions": [
                item.model_dump(mode="json") for item in uncaptured[:10]
            ],
            "layout_warnings": [
                item.model_dump(mode="json") for item in layout_warnings[:10]
            ],
        }
        legacy_steps = []
        for step in steps[-100:]:
            legacy_steps.append({
                "kind": _legacy_kind(step.get("kind", "")),
                "selector": "",
                "text": str(step.get("text") or "")[:80],
                "status": (
                    "succeeded"
                    if step.get("status") == "succeeded"
                    else str(step.get("status"))[:32]
                ),
                "category": str(step.get("category") or "safe")[:32],
                "action_id": str(step.get("action_id") or "")[:64],
                "target_url": str(step.get("target_url") or ""),
                "error": str(step.get("error") or "")[:64],
                "added": step.get("added") or [],
            })
        return SemanticRunReport(
            result=semantic_result,
            final_url=snapshot.url,
            title=snapshot.title,
            snapshot_id=snapshot.snapshot_id,
            interactive=interactive,
            steps=legacy_steps,
            paths=paths,
            blockers=blockers,
            hover_count=hover_count,
            click_count=click_count,
            evidence_refs=list(dict.fromkeys(evidence_refs))[:20],
            semantic=semantic_view,
        )

    def _finish_report(
        self,
        status: Literal["completed", "needs_user", "blocked", "budget_exceeded", "needs_review"],
        snapshot: DomSnapshot,
        root_tab_id: int,
        owned_tabs: list[int],
        steps: list[dict[str, Any]],
        paths: list[dict[str, Any]],
        blockers: list[str],
        hover_count: int,
        click_count: int,
        evidence_refs: list[str],
        confirmed: dict[str, dict[str, str]],
        observed_node_ids: list[str],
        covered_regions: list[str],
        uncaptured: list,
        interactive: list[dict[str, Any]],
        *,
        close_tabs: bool = False,
    ) -> SemanticRunReport:
        del root_tab_id, close_tabs
        fallback = snapshot
        report = self._build_report(
            status,
            fallback,
            results=[],
            confirmed=confirmed,
            observed_node_ids=observed_node_ids,
            covered_regions=covered_regions,
            uncaptured=uncaptured,
            layout_warnings=fallback.layout_warnings,
            steps=steps,
            paths=paths,
            blockers=blockers,
            hover_count=hover_count,
            click_count=click_count,
            evidence_refs=evidence_refs,
            interactive=interactive,
        )
        self._emit("explore_semantic", "failed" if status == "blocked" else "done", status)
        # 非 completed 状态一律保留现场标签，供人工接管与取证。
        return report


def _legacy_kind(kind: str) -> str:
    if kind in {"click", "hover", "type", "scroll", "input", "key"}:
        return "type" if kind in {"type", "input"} else kind
    if kind == "press_enter":
        return "click"
    return kind[:16]
