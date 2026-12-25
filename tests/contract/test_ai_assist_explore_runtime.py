"""APA-S6B：策略门、确定性执行、后置验收与持久化熔断判据。"""

from __future__ import annotations

from copy import deepcopy
from pathlib import Path

import pytest
from pydantic import ValidationError

from rpa_core.ai_assist import (
    ActionJournal,
    AgentError,
    DomNode,
    DomSnapshot,
    ExplorationCriteria,
    ExploreDecision,
    ExplorePolicyGate,
    ExploreRuntime,
    HostCircuitStore,
    ProbePolicy,
    Rect,
    ResultItem,
    RunScope,
    SnapshotStore,
    SuccessPredicate,
    ViewportLayout,
)
from rpa_core.ai_assist.dom_snapshot import DOM_SNAPSHOT_SCRIPT
from rpa_core.ai_assist.explore_runtime import WATCH_SCRIPT


def layout() -> ViewportLayout:
    return ViewportLayout(viewport_width=1400, viewport_height=900, dpr=1)


def node(node_id: str = "n1", **changes) -> DomNode:
    payload = {
        "node_id": node_id,
        "tag": "button",
        "text": "最新发布",
        "selector": f"#{node_id}",
        "action_selector": f"#{node_id}",
        "action_tag": "button",
        "rect": {"x": 10, "y": 10, "width": 100, "height": 30},
        "in_viewport": True,
        "occluded": False,
        "coverage_ratio": 1,
        "executable": True,
        "category": "safe",
    }
    payload.update(changes)
    return DomNode.model_validate(payload)


def snapshot(nodes: list[DomNode] | None = None, **changes) -> DomSnapshot:
    rows = nodes if nodes is not None else [node()]
    payload = {
        "snapshot_id": "pending",
        "url": "https://demo.test/search?type=video",
        "title": "搜索",
        "ready_state": "complete",
        "layout": layout(),
        "nodes": rows,
        "node_count": len(rows),
    }
    payload.update(changes)
    return DomSnapshot.model_validate(payload)


class FakeClient:
    def __init__(self, current: DomSnapshot):
        self.current = current
        self.queue: list[DomSnapshot] = []
        self.watch = {"url": current.url, "ready_state": "complete", "dom_seq": 0}
        self.ops: list[tuple[str, dict]] = []
        self.dispatched: list[tuple[str, dict]] = []
        self.prechecks: list[str] = []
        self.fail_transport_on: str = ""
        self.on_action = None

    def submit(self, op: str, args: dict, timeout_seconds: float = 20):
        del timeout_seconds
        args = deepcopy(args)
        self.ops.append((op, args))
        if op == "page.eval" and args["script"] == WATCH_SCRIPT:
            return {"result": dict(self.watch)}
        if op == "page.eval" and args["script"] == DOM_SNAPSHOT_SCRIPT:
            current = self.queue.pop(0) if self.queue else self.current
            self.watch["url"] = current.url
            return {"result": current.model_dump(mode="json", exclude={"snapshot_id"})}

        if self.fail_transport_on == op:
            raise TimeoutError("transport lost after dispatch")
        if op == "cdp.click" and self.prechecks:
            return {"matchedCount": 0, "precheck": {"code": self.prechecks.pop(0)}}
        self.dispatched.append((op, args))
        if self.on_action is not None:
            self.on_action(op, args)
        if op in {"cdp.click", "cdp.hover"}:
            return {"matchedCount": 1, "result": {"x": 20, "y": 20}}
        return {"result": {"ok": True}}

    def mutation_calls(self) -> list[tuple[str, dict]]:
        return [
            (op, args)
            for op, args in self.dispatched
            if op in {"cdp.click", "cdp.hover", "page.call"}
        ]


class Harness:
    def __init__(
        self, root: Path, current: DomSnapshot | None = None, *, db_stem: str = "evidence"
    ):
        self.db = root / f"{db_stem}.sqlite"
        self.journal = ActionJournal(self.db)
        self.store = SnapshotStore(self.db)
        self.circuit = HostCircuitStore(root / "circuit.sqlite")
        self.policy = ExplorePolicyGate(
            self.journal,
            self.store,
            self.circuit,
            namespace=f"session:{root.name}",
            max_actions=50,
        )
        self.scope = RunScope(
            session_id=f"session:{root.name}",
            tab_id=7,
            allowed_origins=["https://demo.test", "https://other.test"],
        )
        initial = current or snapshot()
        self.client = FakeClient(initial)
        self.saved = self.store.put(initial, thread_id=self.scope.session_id)
        self.client.current = self.saved
        self.runtime = ExploreRuntime(self.client, self.policy)

    def save_current(self, value: DomSnapshot) -> DomSnapshot:
        self.saved = self.store.put(value, thread_id=self.scope.session_id)
        self.client.current = self.saved
        return self.saved

    def point(self, goal_revision: int | None = None):
        watch = self.runtime.watch_for(self.scope.tab_id)
        if goal_revision is not None and goal_revision != watch.goal_revision:
            watch.change_goal(goal_revision)
        return watch.observe()

    def authorize(
        self,
        decision: ExploreDecision | dict,
        current_snapshot: DomSnapshot | None = None,
        *,
        policy: ProbePolicy | None = None,
        risk_approver=None,
        baseline=None,
    ):
        snap = current_snapshot or self.saved
        point = baseline or self.point()
        return self.policy.authorize(
            decision,
            snap,
            scope=self.scope,
            state_version=3,
            baseline=point,
            current=point,
            probe_policy=policy,
            risk_approver=risk_approver,
        )


def expect_code(code: str, call) -> AgentError:
    with pytest.raises(AgentError) as caught:
        call()
    assert caught.value.code == code
    return caught.value


@pytest.mark.parametrize(
    ("operation", "expected_op", "expected_method"),
    [
        ("click", "cdp.click", ""),
        ("hover", "cdp.hover", ""),
        ("type", "page.call", "input"),
        ("press_enter", "page.call", "pressKey"),
        ("press_escape", "page.call", "pressKey"),
        ("scroll", "page.call", "scroll"),
    ],
)
def test_six_operations_dispatch_with_frame_zero_and_budget(
    tmp_path, operation, expected_op, expected_method
):
    h = Harness(tmp_path / operation)
    target = node(input_type="text")
    h.save_current(snapshot([target]))
    secret = "机密关键词Q"
    decision = ExploreDecision(
        action="act",
        node_id=target.node_id,
        operation=operation,
        text=secret if operation == "type" else "",
    )
    grant = h.authorize(decision)
    result = h.runtime.execute_act(grant)
    assert result.effect_status == "action_executed"
    calls = [(op, args) for op, args in h.client.dispatched if op == expected_op]
    assert len(calls) == 1
    assert calls[0][1]["tabId"] == 7
    if expected_method:
        assert calls[0][1]["method"] == expected_method
    raw_db = b"".join(p.read_bytes() for p in h.db.parent.glob("evidence.sqlite*"))
    assert secret.encode() not in raw_db


def test_unknown_node_arbitrary_selector_and_budget_are_rejected(tmp_path):
    h = Harness(tmp_path / "unknown")
    with pytest.raises(ValidationError):
        ExploreDecision.model_validate(
            {
                "action": "act",
                "node_id": "n1",
                "operation": "click",
                "selector": "body",
            }
        )
    expect_code(
        "NODE_NOT_IN_SNAPSHOT",
        lambda: h.authorize(ExploreDecision(action="act", node_id="missing", operation="click")),
    )
    expect_code(
        "BUDGET_EXCEEDED",
        lambda: h.authorize(
            ExploreDecision(action="act", node_id="n1", operation="click"),
            policy=ProbePolicy(click_limit=0),
        ),
    )
    assert h.client.mutation_calls() == []

    forged = h.saved.model_copy(
        update={"nodes": [h.saved.nodes[0].model_copy(update={"selector": "body"})]}
    )
    expect_code(
        "SNAPSHOT_STALE",
        lambda: h.authorize(ExploreDecision(action="act", node_id="n1", operation="click"), forged),
    )
    assert h.client.mutation_calls() == []


def test_stale_url_goal_or_target_signature_stops_before_fire(tmp_path):
    h = Harness(tmp_path / "stale")
    grant = h.authorize(ExploreDecision(action="act", node_id="n1", operation="click"))
    h.client.watch["url"] = "https://demo.test/other"
    h.client.current = snapshot([node()], url="https://demo.test/other")
    expect_code("OBSERVATION_CONTEXT_CHANGED", lambda: h.runtime.execute_act(grant))
    assert h.client.mutation_calls() == []

    h2 = Harness(tmp_path / "goal")
    grant2 = h2.authorize(ExploreDecision(action="act", node_id="n1", operation="click"))
    h2.point(goal_revision=2)
    expect_code("OBSERVATION_CONTEXT_CHANGED", lambda: h2.runtime.execute_act(grant2))
    assert h2.client.mutation_calls() == []

    h3 = Harness(tmp_path / "signature")
    grant3 = h3.authorize(ExploreDecision(action="act", node_id="n1", operation="click"))
    h3.client.current = snapshot([node(text="另一个按钮")])
    expect_code("TARGET_SIGNATURE_STALE", lambda: h3.runtime.execute_act(grant3))
    assert h3.client.mutation_calls() == []


def test_unrelated_dom_redraw_rebinds_selector_on_same_semantic_node(tmp_path):
    h = Harness(tmp_path / "rebase")
    grant = h.authorize(ExploreDecision(action="act", node_id="n1", operation="click"))
    h.client.current = snapshot(
        [node(selector="#dynamic-2", action_selector="#dynamic-2", class_name="new")]
    )
    h.client.watch["dom_seq"] = 9
    h.runtime.execute_act(grant)
    assert h.client.dispatched[-1][1]["selector"] == "#dynamic-2"


def test_top_frame_and_iframe_same_selector_never_cross_hit(tmp_path):
    top = node("top", selector="#same", action_selector="#same")
    inner = node("inner", selector="#same", action_selector="#same", frame_id="frame-2")
    h = Harness(tmp_path / "frames", snapshot([top, inner]))
    expect_code(
        "FRAME_EXECUTION_UNSUPPORTED",
        lambda: h.authorize(ExploreDecision(action="act", node_id="inner", operation="click")),
    )
    assert h.client.mutation_calls() == []
    grant = h.authorize(ExploreDecision(action="act", node_id="top", operation="click"))
    h.runtime.execute_act(grant)
    assert len(h.client.mutation_calls()) == 1
    assert h.client.dispatched[-1][1]["selector"] == "#same"


def test_risk_login_password_and_captcha_boundaries_execute_zero(tmp_path):
    risk_node = node("risk", category="form_submit", text="提交搜索")
    h = Harness(tmp_path / "risk", snapshot([risk_node]))
    decision = ExploreDecision(action="act", node_id="risk", operation="click")
    expect_code(
        "RISK_ACTION_AUTH_REQUIRED",
        lambda: h.authorize(decision, risk_approver=lambda _req: False),
    )
    expect_code(
        "RISK_ACTION_NOT_ALLOWED",
        lambda: h.authorize(decision, policy=ProbePolicy(interaction_level="safe")),
    )
    assert h.client.mutation_calls() == []

    requests = []
    grant = h.authorize(
        decision,
        risk_approver=lambda req: requests.append(req) or True,
    )
    h.runtime.execute_act(grant)
    assert len(h.client.mutation_calls()) == 1
    assert requests[0]["snapshot_id"] == h.saved.snapshot_id
    assert requests[0]["category"] == "form_submit"

    password = node("pwd", input_type="password")
    hp = Harness(tmp_path / "pwd", snapshot([password]))
    expect_code(
        "PASSWORD_INPUT_FORBIDDEN",
        lambda: hp.authorize(
            ExploreDecision(action="act", node_id="pwd", operation="type", text="pw")
        ),
    )
    captcha_node = node("cap", category="captcha", text="验证码")
    hc = Harness(tmp_path / "cap", snapshot([captcha_node]))
    expect_code(
        "CAPTCHA_ACTION_FORBIDDEN",
        lambda: hc.authorize(
            ExploreDecision(action="act", node_id="cap", operation="click"),
            risk_approver=lambda _req: True,
        ),
    )
    assert hp.client.mutation_calls() == [] and hc.client.mutation_calls() == []


def test_selection_not_applied_retries_once_and_cannot_finish_or_replay(tmp_path):
    h = Harness(tmp_path / "not-applied")
    unselected = node(selected=False)
    h.save_current(snapshot([unselected]))
    predicate = SuccessPredicate(selected_text="最新发布")
    grant = h.authorize(
        ExploreDecision(
            action="act",
            node_id="n1",
            operation="click",
            success_predicate=predicate,
        )
    )
    expect_code("TARGET_STATE_NOT_APPLIED", lambda: h.runtime.execute_act(grant))
    clicks = [op for op, _ in h.client.dispatched if op == "cdp.click"]
    assert clicks == ["cdp.click", "cdp.click"]
    positions = [args["clickPosition"] for op, args in h.client.dispatched if op == "cdp.click"]
    assert positions == ["center", "random"]
    record = h.journal.get(grant.action.action_id)
    assert record.status == "succeeded"
    assert record.result.output["effect_status"] == "uncertain"
    assert record.result.output["goal_progress_confirmed"] is False

    expect_code(
        "TARGET_STATE_NOT_APPLIED",
        lambda: h.runtime.finish(
            h.saved,
            ExploreDecision(action="finish"),
            scope=h.scope,
            criteria=ExplorationCriteria(success_predicates=[predicate], require_results=False),
        ),
    )
    before = len(h.client.mutation_calls())
    expect_code("REPEATED_ACTION", lambda: h.runtime.execute_act(grant))
    assert len(h.client.mutation_calls()) == before


def test_closed_filter_panel_reopens_once_for_selection_verification(tmp_path):
    trigger = node("trigger", text="筛选", selector="#trigger", action_selector="#trigger")
    option = node("option", text="最新发布", selector="#option", action_selector="#option")
    state = {"panel_open": True, "selected": False}
    h = Harness(tmp_path / "closed-panel")

    def sync() -> None:
        rows = [trigger] + (
            [option.model_copy(update={"selected": state["selected"]})]
            if state["panel_open"]
            else []
        )
        h.client.current = snapshot(rows)

    def on_action(op: str, args: dict) -> None:
        if op != "cdp.click":
            return
        if args["selector"] == "#option":
            state["selected"] = True
            state["panel_open"] = False
        elif args["selector"] == "#trigger":
            state["panel_open"] = True
        h.client.watch["dom_seq"] += 1
        sync()

    h.client.on_action = on_action
    h.save_current(snapshot([trigger, option]))
    sync()
    grant = h.authorize(
        ExploreDecision(
            action="act",
            node_id="option",
            operation="click",
            success_predicate=SuccessPredicate(
                selected_text="最新发布", selection_trigger_text="筛选"
            ),
        )
    )
    result = h.runtime.execute_act(grant)
    assert result.effect_status == "goal_progress_confirmed"
    assert result.attempts == 1 and result.reopened_for_verification is True
    selectors = [args["selector"] for op, args in h.client.dispatched if op == "cdp.click"]
    assert selectors == ["#option", "#trigger"]


def test_closed_panel_reopen_transport_unknown_is_not_swallowed(tmp_path):
    trigger = node("trigger", text="筛选", selector="#trigger", action_selector="#trigger")
    option = node("option", text="最新发布", selector="#option", action_selector="#option")
    h = Harness(tmp_path / "reopen-unknown")

    def on_action(op: str, args: dict) -> None:
        if op == "cdp.click" and args["selector"] == "#option":
            h.client.current = snapshot([trigger])
        h.client.watch["dom_seq"] += 1

    h.client.on_action = on_action
    h.save_current(snapshot([trigger, option]))

    original_dispatch = h.runtime._dispatch_once

    def dispatch(tab_id, target, decision, position):
        if target.text == "筛选":
            raise TimeoutError("lost during reopen")
        return original_dispatch(tab_id, target, decision, position)

    h.runtime._dispatch_once = dispatch
    grant = h.authorize(
        ExploreDecision(
            action="act",
            node_id="option",
            operation="click",
            success_predicate=SuccessPredicate(
                selected_text="最新发布", selection_trigger_text="筛选"
            ),
        )
    )
    expect_code("ACTION_OUTCOME_UNKNOWN", lambda: h.runtime.execute_act(grant))


def result_nodes() -> list[DomNode]:
    return [
        node(
            "title", tag="div", text="标题A", group_id="g0", group_text="标题A 摘要A", target_url=""
        ),
        node(
            "link",
            tag="a",
            text="",
            group_id="g0",
            group_text="标题A 摘要A",
            target_url="https://demo.test/video/1",
            selector="#link",
            action_selector="#link",
        ),
    ]


def test_finish_requires_current_predicate_group_link_and_clear_evidence(tmp_path):
    predicate = SuccessPredicate(selected_text="最新发布")
    rows = result_nodes() + [node("active", text="最新发布", selected=True)]
    h = Harness(tmp_path / "finish", snapshot(rows))
    original = h.saved
    item = ResultItem(
        title="标题A",
        text="摘要A",
        url="https://demo.test/video/1",
        evidence_node_ids=["title", "link"],
    )
    decision = ExploreDecision(action="finish", result=[item])
    criteria = ExplorationCriteria(
        success_predicates=[predicate], require_results=True, require_result_links=True
    )
    results, groups, confirmed, _ = h.runtime.finish(
        original, decision, scope=h.scope, criteria=criteria
    )
    assert len(results) == 1 and groups == ["g0"] and confirmed

    cross = item.model_copy(update={"evidence_node_ids": ["title", "active"]})
    expect_code(
        "RESULT_GROUP_MISMATCH",
        lambda: h.runtime.finish(
            original,
            ExploreDecision(action="finish", result=[cross]),
            scope=h.scope,
            criteria=criteria,
        ),
    )

    search_url = item.model_copy(update={"url": h.saved.url})
    expect_code(
        "RESULT_DIRECT_LINK_REQUIRED",
        lambda: h.runtime.finish(
            original,
            ExploreDecision(action="finish", result=[search_url]),
            scope=h.scope,
            criteria=criteria,
        ),
    )

    covered_rows = [
        row.model_copy(update={"occluded": True}) if row.node_id == "title" else row for row in rows
    ]
    h.save_current(snapshot(covered_rows))
    expect_code(
        "LAYOUT_EVIDENCE_UNRELIABLE",
        lambda: h.runtime.finish(original, decision, scope=h.scope, criteria=criteria),
    )


def test_result_evidence_rebinds_to_new_snapshot_ids(tmp_path):
    rows = result_nodes() + [node("active", text="最新发布", selected=True)]
    h = Harness(tmp_path / "rebind", snapshot(rows))
    original = h.saved
    fresh_rows = [row.model_copy(update={"node_id": "new-" + row.node_id}) for row in rows]
    fresh_raw = snapshot(fresh_rows)
    h.client.queue.append(fresh_raw)
    item = ResultItem(
        title="标题A",
        text="摘要A",
        url="https://demo.test/video/1",
        evidence_node_ids=["title", "link"],
    )
    results, _, _, fresh = h.runtime.finish(
        original,
        ExploreDecision(action="finish", result=[item]),
        scope=h.scope,
        criteria=ExplorationCriteria(require_results=True, require_result_links=True),
    )
    assert set(results[0].evidence_node_ids) == {node.node_id for node in fresh.nodes} & {
        "new-title",
        "new-link",
    }


def test_two_502_open_circuit_no_third_read_and_survive_restart(tmp_path):
    error1 = snapshot(
        title="502 Bad Gateway", body_excerpt="502 Bad Gateway", nodes=[node("e", text="")]
    )
    h = Harness(tmp_path / "circuit", error1)
    h.client.queue = [error1, error1]

    expect_code(
        "SITE_CHALLENGE_SUSPECTED",
        lambda: h.runtime.observe_snapshot(h.scope, h.saved.url),
    )
    expect_code(
        "HOST_CIRCUIT_OPEN",
        lambda: h.runtime.observe_snapshot(h.scope, h.saved.url),
    )
    expect_code(
        "HOST_CIRCUIT_OPEN",
        lambda: h.runtime.observe_snapshot(h.scope, h.saved.url),
    )
    dom_reads = [
        1
        for op, args in h.client.ops
        if op == "page.eval" and args["script"] == DOM_SNAPSHOT_SCRIPT
    ]
    assert len(dom_reads) == 2
    assert h.circuit.get("demo.test").state == "COOLDOWN"

    reopened_circuit = HostCircuitStore(h.circuit.path)
    assert reopened_circuit.get("demo.test").state == "COOLDOWN"
    restarted = Harness(
        tmp_path / "circuit-restart", snapshot(url="https://demo.test/"), db_stem="restart"
    )
    restarted.circuit = reopened_circuit
    restarted.policy.circuit = reopened_circuit
    before = len(restarted.client.ops)
    expect_code(
        "HOST_CIRCUIT_OPEN",
        lambda: restarted.runtime.observe_snapshot(restarted.scope, "https://demo.test/"),
    )
    assert len(restarted.client.ops) == before

    restarted.client.current = snapshot(url="https://other.test/page")
    other = restarted.runtime.observe_snapshot(restarted.scope, "https://other.test/page")
    assert other.url.startswith("https://other.test")
    assert restarted.circuit.get("other.test").state == "NORMAL"


def test_recovery_requires_fresh_verify_and_old_grant_cannot_replay(tmp_path):
    h = Harness(tmp_path / "recover")
    old_grant = h.authorize(ExploreDecision(action="act", node_id="n1", operation="click"))
    error = snapshot(title="502 Bad Gateway", body_excerpt="502 Bad Gateway")
    h.circuit.observe(error)
    h.circuit.observe(error)
    h.client.queue = [snapshot(title="502 Bad Gateway", body_excerpt="502")]
    h.circuit.begin_recovery("https://demo.test")
    expect_code(
        "HOST_VERIFY_FAILED",
        lambda: h.circuit.verify_recovery("https://demo.test", h.client.queue[0]),
    )
    assert h.circuit.get("demo.test").state == "COOLDOWN"

    h.circuit.begin_recovery("https://demo.test")
    h.client.queue = [snapshot([node()], url="https://demo.test/search?type=video")]
    recovered = h.runtime.verify_host_recovery(h.scope, "https://demo.test")
    assert h.circuit.get("demo.test").state == "NORMAL"
    assert recovered.url.startswith("https://demo.test")
    expect_code("OBSERVATION_CONTEXT_CHANGED", lambda: h.runtime.execute_act(old_grant))
    assert h.client.mutation_calls() == []


def test_captcha_and_login_stop_observe_without_actions_or_model(tmp_path):
    for field_name, code in (("captcha", "CAPTCHA_REQUIRED"), ("login_required", "LOGIN_REQUIRED")):
        h = Harness(tmp_path / field_name)
        h.client.queue = [snapshot([node()], **{field_name: True})]
        model_calls = []

        def observe_then_model(h=h, model_calls=model_calls):
            h.runtime.observe_snapshot(h.scope, h.saved.url)
            model_calls.append(1)

        expect_code(code, observe_then_model)
        assert model_calls == [] and h.client.mutation_calls() == []


def test_transport_timeout_stays_running_and_blocks_replay(tmp_path):
    h = Harness(tmp_path / "timeout")
    grant = h.authorize(ExploreDecision(action="act", node_id="n1", operation="click"))
    h.client.fail_transport_on = "cdp.click"
    expect_code("ACTION_OUTCOME_UNKNOWN", lambda: h.runtime.execute_act(grant))
    assert h.journal.get(grant.action.action_id).status == "running"

    before = len(h.client.dispatched)
    expect_code("ACTION_RECOVERY_REQUIRED", lambda: h.runtime.execute_act(grant))
    assert len(h.client.dispatched) == before


def test_observation_watch_sees_change_during_call_and_goal_change_invalidates(tmp_path):
    h = Harness(tmp_path / "watch")
    watch = h.runtime.watch_for(7)

    def model_call():
        h.client.watch["dom_seq"] += 1

    _, baseline, current = watch.during(model_call)
    assert current.revision > baseline.revision
    assert baseline.action_epoch != current.action_epoch
    watch.change_goal(2)
    changed = watch.observe()
    assert not type(watch).same_context(current, changed)
    assert changed.goal_revision == 2


def test_read_only_and_password_budget_and_rect_contract_are_strict(tmp_path):
    with pytest.raises(ValidationError):
        Rect(x=0, y=0, width=-1, height=2)
    h = Harness(tmp_path / "readonly")
    expect_code(
        "INTERACTION_NOT_ALLOWED",
        lambda: h.authorize(
            ExploreDecision(action="act", node_id="n1", operation="click"),
            policy=ProbePolicy(interaction_level="read_only"),
        ),
    )


def test_covered_precheck_retries_only_safe_click_once(tmp_path):
    h = Harness(tmp_path / "covered-safe")
    h.client.prechecks = ["ELEMENT_COVERED"]
    grant = h.authorize(ExploreDecision(action="act", node_id="n1", operation="click"))
    result = h.runtime.execute_act(grant)
    assert result.attempts == 2
    clicks = [args for op, args in h.client.dispatched if op == "cdp.click"]
    assert [item["clickPosition"] for item in clicks] == ["random"]

    risk = node("risk-cover", category="form_submit")
    hr = Harness(tmp_path / "covered-risk", snapshot([risk]))
    hr.client.prechecks = ["ELEMENT_COVERED"]
    risk_grant = hr.authorize(
        ExploreDecision(action="act", node_id="risk-cover", operation="click"),
        risk_approver=lambda _req: True,
    )
    expect_code("ELEMENT_COVERED", lambda: hr.runtime.execute_act(risk_grant))
    assert hr.client.dispatched == []
    assert hr.journal.get(risk_grant.action.action_id).status == "failed"


def test_action_budget_and_repeated_guard_survive_policy_restart(tmp_path):
    h = Harness(tmp_path / "budget-restart")
    h.policy.max_actions = 1
    grant = h.authorize(ExploreDecision(action="act", node_id="n1", operation="click"))
    h.runtime.execute_act(grant)

    restarted_policy = ExplorePolicyGate(
        ActionJournal(h.db),
        SnapshotStore(h.db),
        HostCircuitStore(h.circuit.path),
        namespace=h.policy.namespace,
        max_actions=1,
    )
    point = h.point()
    expect_code(
        "BUDGET_EXCEEDED",
        lambda: restarted_policy.authorize(
            ExploreDecision(action="act", node_id="n1", operation="hover"),
            h.saved,
            scope=h.scope,
            state_version=3,
            baseline=point,
            current=point,
        ),
    )

    h2 = Harness(tmp_path / "duplicate")
    point = h2.point()
    first = h2.policy.authorize(
        ExploreDecision(action="act", node_id="n1", operation="click"),
        h2.saved,
        scope=h2.scope,
        state_version=3,
        baseline=point,
        current=point,
    )
    expect_code(
        "REPEATED_ACTION",
        lambda: h2.policy.authorize(
            ExploreDecision(action="act", node_id="n1", operation="click"),
            h2.saved,
            scope=h2.scope,
            state_version=3,
            baseline=point,
            current=point,
        ),
    )
    assert first.action.action_id != ""


def test_frame_url_mismatch_and_press_enter_url_predicate(tmp_path):
    bad = node(frame_url="https://demo.test/embedded-frame")
    h = Harness(tmp_path / "frame-url", snapshot([bad]))
    expect_code(
        "FRAME_TARGET_MISMATCH",
        lambda: h.authorize(ExploreDecision(action="act", node_id="n1", operation="click")),
    )

    h2 = Harness(tmp_path / "enter-url")
    grant = h2.authorize(
        ExploreDecision(
            action="act",
            node_id="n1",
            operation="press_enter",
            success_predicate=SuccessPredicate(url_contains="submitted=1"),
        )
    )

    def submit() -> None:
        h2.client.current = snapshot(url="https://demo.test/search?submitted=1")
        h2.client.watch["dom_seq"] += 1

    h2.client.on_action = lambda op, args: submit()
    result = h2.runtime.execute_act(grant)
    assert result.effect_status == "goal_progress_confirmed"
