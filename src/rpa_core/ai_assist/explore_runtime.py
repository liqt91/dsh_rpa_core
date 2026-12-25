"""APA-S6B：持续观察、点火前复核与单动作确定性执行；不含模型子循环。"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from .agent import AgentError
from .build import RunScope
from .contracts import ProbePolicy, ToolResult
from .dom_snapshot import DOM_SNAPSHOT_SCRIPT
from .explore_contracts import (
    DomNode,
    DomSnapshot,
    ExplorationCriteria,
    ExploreDecision,
    ResultItem,
    SuccessPredicate,
    WatchPoint,
)
from .explore_policy import (
    AuthorizedExploreAction,
    ExplorePolicyGate,
    evaluate_predicate,
    node_signature,
    origin_of,
)

WATCH_SCRIPT = r"""
const key = '__rpaSemanticExploreWatchV1';
const previous = window[key];
if (!previous || previous.url !== location.href) {
  if (previous && previous.observer) previous.observer.disconnect();
  const state = {url: location.href, domSeq: 0, observer: null};
  state.observer = new MutationObserver(() => { state.domSeq += 1; });
  state.observer.observe(document.documentElement, {
    subtree: true, childList: true, characterData: true, attributes: true,
    attributeFilter: ['aria-selected', 'aria-checked', 'aria-current', 'disabled'],
  });
  window[key] = state;
}
return {
  url: location.href, ready_state: document.readyState,
  dom_seq: window[key].domSeq,
};
"""


class _KnownNotExecuted(Exception):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def eval_script(
    client: Any,
    tab_id: int,
    script: str,
    timeout_seconds: float = 20,
    args: list[Any] | None = None,
) -> dict[str, Any]:
    payload = {
        "tabId": tab_id,
        "script": script,
    }
    if args is not None:
        payload["args"] = args
    response = client.submit("page.eval", payload, timeout_seconds=timeout_seconds)
    result = response.get("result")
    return result if isinstance(result, dict) else {}


class ObservationWatch:
    """持续读取页面变更计数；模型思考时页面版本也会推进。"""

    def __init__(
        self,
        client: Any,
        tab_id: int,
        *,
        goal_revision: int = 1,
        poll_interval: float = 0.2,
        timeout_seconds: float = 5,
    ):
        self.client = client
        self.tab_id = tab_id
        self.goal_revision = goal_revision
        self.poll_interval = poll_interval
        self.timeout_seconds = timeout_seconds
        self.revision = 0
        self.observation_seq = 0
        self.events: list[WatchPoint] = []
        self._signature: tuple[Any, ...] | None = None
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._error: Exception | None = None

    @staticmethod
    def same_context(first: WatchPoint, second: WatchPoint) -> bool:
        return first.url == second.url and first.goal_revision == second.goal_revision

    def observe(self) -> WatchPoint:
        with self._lock:
            current = eval_script(self.client, self.tab_id, WATCH_SCRIPT, self.timeout_seconds)
            if not current.get("url"):
                raise AgentError("OBSERVATION_WATCH_FAILED")
            signature = (
                current.get("url"),
                current.get("ready_state"),
                current.get("dom_seq"),
            )
            self.observation_seq += 1
            if self._signature is not None and signature != self._signature:
                self.revision += 1
                point = WatchPoint(
                    url=str(current["url"]),
                    goal_revision=self.goal_revision,
                    revision=self.revision,
                    observation_seq=self.observation_seq,
                    action_epoch=f"{self.goal_revision}:{self.revision}",
                )
                self.events.append(point)
                del self.events[:-100]
            self._signature = signature
            return WatchPoint(
                url=str(current["url"]),
                goal_revision=self.goal_revision,
                revision=self.revision,
                observation_seq=self.observation_seq,
                action_epoch=f"{self.goal_revision}:{self.revision}",
            )

    def change_goal(self, goal_revision: int) -> None:
        with self._lock:
            if goal_revision <= self.goal_revision:
                raise AgentError("GOAL_REVISION_INVALID")
            self.goal_revision = goal_revision
            self.revision += 1

    def _run(self) -> None:
        while not self._stop.wait(self.poll_interval):
            try:
                self.observe()
            except Exception as exc:  # noqa: BLE001 - 统一交由主线程 fail-closed
                with self._lock:
                    self._error = exc
                return

    def start(self) -> None:
        if self._thread is not None:
            raise AgentError("OBSERVATION_WATCH_ALREADY_RUNNING")
        self._stop.clear()
        self._error = None
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        thread = self._thread
        if thread is not None:
            thread.join(timeout=self.timeout_seconds + 2)
            if thread.is_alive():
                raise AgentError("OBSERVATION_WATCH_FAILED")
        self._thread = None
        with self._lock:
            error, self._error = self._error, None
        if error is not None:
            raise error

    def during(self, call: Callable[[], Any]) -> tuple[Any, WatchPoint, WatchPoint]:
        baseline = self.observe()
        self.start()
        try:
            result = call()
        finally:
            self.stop()
        return result, baseline, self.observe()


@dataclass(frozen=True)
class ExecutedExploreAction:
    snapshot: DomSnapshot
    effect_status: str
    attempts: int
    confirmed_expectations: dict[str, dict[str, Any]] = field(default_factory=dict)
    reopened_for_verification: bool = False


class ExploreRuntime:
    """执行单个已授权动作或核验一次 finish；模型循环在 S6C 接入。"""

    def __init__(
        self,
        client: Any,
        policy: ExplorePolicyGate,
        *,
        settle_seconds: float = 0,
        sleeper: Callable[[float], None] = time.sleep,
    ):
        self.client = client
        self.policy = policy
        self.settle_seconds = settle_seconds
        self.sleeper = sleeper
        self._watches: dict[int, ObservationWatch] = {}

    def watch_for(self, tab_id: int, goal_revision: int | None = None) -> ObservationWatch:
        watch = self._watches.get(tab_id)
        if watch is None:
            watch = ObservationWatch(self.client, tab_id, goal_revision=goal_revision or 1)
            self._watches[tab_id] = watch
        elif goal_revision is not None and goal_revision != watch.goal_revision:
            watch.change_goal(goal_revision)
        return watch

    def _read_snapshot(self, tab_id: int, timeout_seconds: float) -> DomSnapshot:
        raw = eval_script(self.client, tab_id, DOM_SNAPSHOT_SCRIPT, timeout_seconds)
        return DomSnapshot.model_validate({"snapshot_id": "pending", **raw})

    def _save_and_gate_snapshot(self, snapshot: DomSnapshot, scope: RunScope) -> DomSnapshot:
        saved = self.policy.snapshots.put(snapshot, thread_id=scope.session_id)
        circuit = self.policy.circuit.observe(saved)
        if circuit.state in {"COOLDOWN", "MANUAL_REQUIRED", "STOPPED"}:
            raise AgentError("HOST_CIRCUIT_OPEN")
        self.policy.check_blockers(saved)
        if origin_of(saved.url) not in set(scope.allowed_origins):
            raise AgentError("ORIGIN_NOT_ALLOWED")
        return saved

    def observe_snapshot(
        self, scope: RunScope, expected_url: str, *, timeout_seconds: float = 20
    ) -> DomSnapshot:
        """熔断后先查锁再读页，确保两次 502 后没有第三次站点请求。"""
        self.policy.circuit.require_not_open(expected_url)
        snapshot = self._read_snapshot(scope.tab_id, timeout_seconds)
        return self._save_and_gate_snapshot(snapshot, scope)

    def verify_host_recovery(
        self, scope: RunScope, expected_url: str, *, timeout_seconds: float = 20
    ) -> DomSnapshot:
        self.policy.circuit.begin_recovery(expected_url)
        snapshot = self._read_snapshot(scope.tab_id, timeout_seconds)
        saved = self.policy.snapshots.put(snapshot, thread_id=scope.session_id)
        self.policy.circuit.verify_recovery(expected_url, saved)
        watch = self.watch_for(scope.tab_id)
        watch.change_goal(watch.goal_revision + 1)
        self.policy.check_blockers(saved)
        return saved

    def finish(
        self,
        original_snapshot: DomSnapshot,
        decision: ExploreDecision | dict[str, Any],
        *,
        scope: RunScope,
        criteria: ExplorationCriteria,
    ) -> tuple[list[ResultItem], list[str], dict[str, dict[str, str]], DomSnapshot]:
        decision = ExploreDecision.model_validate(decision)
        self.policy.circuit.require_not_open(original_snapshot.url)
        fresh = self.observe_snapshot(scope, original_snapshot.url)
        results, groups, confirmed = self.policy.verify_finish(
            original_snapshot, fresh, decision, scope=scope, criteria=criteria
        )
        return results, groups, confirmed, fresh

    def _match_fresh_node(self, snapshot: DomSnapshot, selected: DomNode) -> DomNode:
        if selected.frame_id != "0":
            raise AgentError("FRAME_EXECUTION_UNSUPPORTED")
        matches = [
            node
            for node in snapshot.nodes
            if node.executable
            and node.frame_id == selected.frame_id
            and node_signature(node) == node_signature(selected)
        ]
        if len(matches) != 1 or not matches[0].selector:
            raise AgentError("TARGET_SIGNATURE_STALE")
        refreshed = matches[0]
        if refreshed.disabled:
            raise AgentError("NODE_NOT_EXECUTABLE")
        return refreshed

    def revalidate_before_fire(
        self,
        grant: AuthorizedExploreAction,
        watch: ObservationWatch | None = None,
    ) -> tuple[DomNode, WatchPoint]:
        watch = watch or self.watch_for(grant.scope.tab_id)
        current = watch.observe()
        self.policy.check_context(grant.baseline, current)
        self.policy.circuit.require_not_open(grant.baseline.url)
        snapshot = self._read_snapshot(grant.scope.tab_id, 20)
        if snapshot.url != grant.baseline.url:
            raise AgentError("UNEXPECTED_NAVIGATION")
        saved = self._save_and_gate_snapshot(snapshot, grant.scope)
        refreshed = self._match_fresh_node(saved, grant.node)
        after = watch.observe()
        self.policy.check_context(grant.baseline, after)
        return refreshed, after

    @staticmethod
    def _check_reply(reply: dict[str, Any], operation: str) -> None:
        precheck = reply.get("precheck")
        if isinstance(precheck, dict) and precheck.get("code"):
            raise _KnownNotExecuted(str(precheck["code"]))
        if operation == "type" and (reply.get("inputRejected") or reply.get("result") is None):
            raise _KnownNotExecuted("INPUT_REJECTED")
        if operation in {"click", "hover"} and (
            not reply.get("matchedCount") or reply.get("result") is None
        ):
            raise _KnownNotExecuted("ELEMENT_NOT_FOUND")

    def _dispatch_once(
        self, tab_id: int, node: DomNode, decision: ExploreDecision, position: str
    ) -> None:
        operation = decision.operation
        assert operation is not None
        selector = node.action_selector or node.selector
        if operation in {"click", "hover"}:
            op = "cdp.click" if operation == "click" else "cdp.hover"
            args = {
                "tabId": tab_id,
                "selector": selector,
                "clickPosition": position,
                "timeoutMs": 20000,
            }
        elif operation == "type":
            op = "page.call"
            args = {
                "tabId": tab_id,
                "selector": node.selector,
                "method": "input",
                "args": {
                    "text": decision.text,
                    "mode": "fill",
                    "clickBeforeInput": True,
                    "verifyInput": True,
                },
            }
        elif operation == "press_enter":
            op = "page.call"
            args = {
                "tabId": tab_id,
                "selector": node.selector,
                "method": "pressKey",
                "args": {"keys": "Enter"},
            }
        elif operation == "press_escape":
            op = "page.call"
            args = {
                "tabId": tab_id,
                "selector": "",
                "method": "pressKey",
                "args": {"keys": "Escape"},
            }
        elif operation == "scroll":
            op = "page.call"
            args = {
                "tabId": tab_id,
                "selector": "",
                "method": "scroll",
                "args": {"position": "page"},
            }
        else:
            raise AgentError("EXPLORE_OPERATION_UNSUPPORTED")
        reply = self.client.submit(op, args, timeout_seconds=20)
        self._check_reply(reply, operation)

    def _complete_uncertain(
        self, grant: AuthorizedExploreAction, attempts: int, fresh: DomSnapshot | None
    ) -> None:
        self.policy.journal.complete(
            ToolResult(
                action_id=grant.action.action_id,
                state_version=grant.action.state_version,
                status="succeeded",
                output={
                    "executed": True,
                    "effect_status": "uncertain",
                    "goal_progress_confirmed": False,
                    "attempts": attempts,
                    "snapshot_id": fresh.snapshot_id if fresh else "",
                },
                evidence_refs=[fresh.snapshot_id] if fresh else [],
            )
        )

    def _verify_with_optional_reopen(
        self,
        grant: AuthorizedExploreAction,
        predicate: SuccessPredicate,
        fresh: DomSnapshot,
        *,
        probe_policy: ProbePolicy,
        allow_reopen: bool,
    ) -> tuple[bool, DomSnapshot, bool]:
        if evaluate_predicate(fresh, predicate):
            return True, fresh, False
        target_leaves = [
            node
            for node in fresh.nodes
            if predicate.selected_text and node.text == predicate.selected_text
        ]
        if (
            not allow_reopen
            or not predicate.selected_text
            or not predicate.selection_trigger_text
            or target_leaves
        ):
            return False, fresh, False
        triggers = [
            node
            for node in fresh.nodes
            if node.text == predicate.selection_trigger_text
            and node.frame_id == "0"
            and node.executable
            and not node.disabled
            and node.in_viewport
            and not node.occluded
        ]
        if len(triggers) != 1:
            return False, fresh, False
        watch = self.watch_for(grant.scope.tab_id)
        current = watch.observe()
        try:
            reopen_grant = self.policy.authorize(
                ExploreDecision(
                    action="act",
                    node_id=triggers[0].node_id,
                    operation="click",
                ),
                fresh,
                scope=grant.scope,
                state_version=grant.action.state_version,
                baseline=current,
                current=current,
                probe_policy=probe_policy,
            )
            reopened = self._execute_grant(
                reopen_grant,
                probe_policy=probe_policy,
                verify_postcondition=False,
            )
        except AgentError as exc:
            if exc.code in {
                "ACTION_OUTCOME_UNKNOWN",
                "ACTION_RECOVERY_REQUIRED",
                "HOST_CIRCUIT_OPEN",
            }:
                raise
            return False, fresh, False
        return (
            evaluate_predicate(reopened.snapshot, predicate),
            reopened.snapshot,
            True,
        )

    def _execute_grant(
        self,
        grant: AuthorizedExploreAction,
        *,
        probe_policy: ProbePolicy,
        verify_postcondition: bool = True,
    ) -> ExecutedExploreAction:
        record = self.policy.journal.get(grant.action.action_id)
        if record is None:
            raise AgentError("ACTION_NOT_FOUND")
        if record.status in {"running", "unknown"}:
            raise AgentError("ACTION_RECOVERY_REQUIRED")
        if record.status != "started":
            raise AgentError("REPEATED_ACTION")

        try:
            node, current = self.revalidate_before_fire(grant)
        except AgentError as exc:
            self.policy.fail_started(grant, exc.code)
            raise

        predicate = grant.decision.success_predicate if verify_postcondition else None
        safe_click_retry = grant.decision.operation == "click" and grant.node.category == "safe"
        attempts = 0
        fresh: DomSnapshot | None = None
        reopened = False
        self.policy.journal.mark_running(grant.action.action_id)
        try:
            for attempt in range(2):
                if attempt:
                    # 第二次尝试也重新读取目标，只允许同语义节点改随机点，绝不换节点。
                    current = self.watch_for(grant.scope.tab_id).observe()
                    self.policy.check_context(grant.baseline, current)
                    node, current = self.revalidate_before_fire(grant)
                attempts = attempt + 1
                try:
                    self._dispatch_once(
                        grant.scope.tab_id,
                        node,
                        grant.decision,
                        "center" if attempt == 0 else "random",
                    )
                except _KnownNotExecuted as exc:
                    if exc.code == "ELEMENT_COVERED" and safe_click_retry and attempt == 0:
                        continue
                    self.policy.journal.fail(
                        ToolResult(
                            action_id=grant.action.action_id,
                            state_version=grant.action.state_version,
                            status="failed",
                            error_code=exc.code,
                        )
                    )
                    raise AgentError(exc.code) from exc
                except Exception as exc:  # noqa: BLE001 - 点火后异常无法证明页面未变
                    raise AgentError("ACTION_OUTCOME_UNKNOWN") from exc

                if self.settle_seconds > 0:
                    self.sleeper(self.settle_seconds)
                try:
                    fresh = self._save_and_gate_snapshot(
                        self._read_snapshot(grant.scope.tab_id, 20), grant.scope
                    )
                except AgentError:
                    self._complete_uncertain(grant, attempts, None)
                    raise
                if predicate is None:
                    break
                met, fresh, reopened_now = self._verify_with_optional_reopen(
                    grant,
                    predicate,
                    fresh,
                    probe_policy=probe_policy,
                    allow_reopen=True,
                )
                reopened = reopened or reopened_now
                if met:
                    break
                if not (safe_click_retry and predicate.selected_text and attempt == 0):
                    break
            else:  # pragma: no cover - 循环内部必有出口，保留防御
                raise AgentError("EXPLORE_RETRY_EXHAUSTED")
        except AgentError:
            # 已知 _KnownNotExecuted 已记 failed；其余点火后异常保持 running，禁止盲重放。
            raise
        except Exception as exc:  # noqa: BLE001 - 通信中断无法证明是否已执行
            raise AgentError("ACTION_OUTCOME_UNKNOWN") from exc

        assert fresh is not None
        if predicate is not None and not evaluate_predicate(fresh, predicate):
            self._complete_uncertain(grant, attempts, fresh)
            raise AgentError("TARGET_STATE_NOT_APPLIED")

        confirmed = (
            {grant.action.action_id: predicate.model_dump(mode="json")}
            if predicate is not None
            else {}
        )
        self.policy.journal.complete(
            ToolResult(
                action_id=grant.action.action_id,
                state_version=grant.action.state_version,
                status="succeeded",
                output={
                    "executed": True,
                    "effect_status": "goal_progress_confirmed" if predicate else "action_executed",
                    "goal_progress_confirmed": True if predicate else None,
                    "attempts": attempts,
                    "reopened_for_verification": reopened,
                    "snapshot_id": fresh.snapshot_id,
                },
                evidence_refs=[fresh.snapshot_id],
            )
        )
        return ExecutedExploreAction(
            snapshot=fresh,
            effect_status="goal_progress_confirmed" if predicate else "action_executed",
            attempts=attempts,
            confirmed_expectations=confirmed,
            reopened_for_verification=reopened,
        )

    def execute_act(
        self,
        grant: AuthorizedExploreAction,
        *,
        probe_policy: ProbePolicy | None = None,
        current: WatchPoint | None = None,
    ) -> ExecutedExploreAction:
        if current is not None:
            self.policy.check_context(grant.baseline, current)
        return self._execute_grant(
            grant,
            probe_policy=probe_policy or ProbePolicy(),
        )
