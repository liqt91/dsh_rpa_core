from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location(
    "real_model_guided_explore",
    ROOT / "scripts" / "real_model_guided_explore.py",
)
assert SPEC is not None and SPEC.loader is not None
explore = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = explore
SPEC.loader.exec_module(explore)


class FakeClient:
    def __init__(self):
        self.lock = threading.Lock()
        self.watch_state = {
            "url": "https://www.douyin.com/search/RPA?type=general",
            "ready_state": "complete",
            "dom_seq": 0,
        }
        self.snapshot = {"url": self.watch_state["url"], "nodes": []}

    def submit(self, op, args, *, timeout_seconds):
        assert op == "page.eval"
        with self.lock:
            if args["script"] == explore._WATCH_SCRIPT:
                return {"result": dict(self.watch_state)}
            return {"result": dict(self.snapshot)}


def node(**changes):
    value = {
        "candidate_id": "n10",
        "tag": "div",
        "role": "button",
        "text": "最新发布",
        "element_id": "",
        "input_type": "",
        "placeholder": "",
        "target_url": "",
        "action_tag": "div",
        "class_name": "option",
        "aria_selected": None,
        "disabled": False,
        "executable": True,
        "selector": "div:nth-of-type(2)",
        "action_selector": "div:nth-of-type(2)",
        "rect": {"x": 10, "y": 20, "width": 100, "height": 30},
    }
    value.update(changes)
    return value


def test_observation_watch_keeps_unchanged_epoch():
    client = FakeClient()
    watch = explore.ObservationWatch(client, 7, poll_interval=0.005)

    decision, baseline, current = explore._call_with_observation(watch, lambda: "ok")

    assert decision == "ok"
    assert explore.ObservationWatch.matches(baseline, current)
    assert baseline["action_epoch"] == "1:0"
    assert current["observation_seq"] > baseline["observation_seq"]


def test_only_context_change_requires_replan():
    baseline = {"url": "https://www.douyin.com/", "goal_revision": 1, "revision": 3}
    changed_dom = {**baseline, "revision": 4}
    changed_url = {**baseline, "url": "https://www.douyin.com/other"}

    assert explore._needs_replan(baseline, changed_dom) is False
    assert explore._needs_replan(baseline, changed_url) is True


def test_observation_watch_detects_change_while_model_is_running():
    client = FakeClient()
    watch = explore.ObservationWatch(client, 7, poll_interval=0.005)

    def model_call():
        time.sleep(0.04)
        with client.lock:
            client.watch_state["dom_seq"] += 1
        time.sleep(0.04)
        return "decision"

    decision, baseline, current = explore._call_with_observation(watch, model_call)

    assert decision == "decision"
    assert current["revision"] == baseline["revision"] + 1
    assert not explore.ObservationWatch.matches(baseline, current)
    assert watch.events[-1]["dom_seq"] == 1


def test_revalidate_action_refreshes_only_same_semantic_node(monkeypatch):
    client = FakeClient()
    selected = node()
    client.snapshot = {
        "url": client.watch_state["url"],
        "nodes": [node(candidate_id="n99", selector="#latest", action_selector="#latest")],
    }
    monkeypatch.setattr(explore, "eval_script", lambda c, t, script, timeout: (
        dict(client.watch_state) if script == explore._WATCH_SCRIPT else dict(client.snapshot)
    ))
    watch = explore.ObservationWatch(client, 7)
    baseline = watch.observe()

    refreshed = explore._revalidate_action(client, 7, watch, baseline, selected)

    assert refreshed["candidate_id"] == "n99"
    assert refreshed["selector"] == "#latest"
    assert refreshed["snapshot_revalidated"] is True


def test_revalidate_action_rejects_changed_target_signature():
    changed = node(text="综合排序")
    with pytest.raises(explore.ObservationChanged) as caught:
        explore._match_current_node(
            {"url": "https://www.douyin.com/", "nodes": [changed]},
            node(),
        )

    assert caught.value.code == "TARGET_SIGNATURE_STALE"


def test_revalidate_action_rechecks_target_after_irrelevant_dom_change(monkeypatch):
    client = FakeClient()
    client.snapshot = {"url": client.watch_state["url"], "nodes": [node(selector="#latest")]}
    monkeypatch.setattr(explore, "eval_script", lambda c, t, script, timeout: (
        dict(client.watch_state) if script == explore._WATCH_SCRIPT else dict(client.snapshot)
    ))
    watch = explore.ObservationWatch(client, 7)
    baseline = watch.observe()
    client.watch_state["dom_seq"] += 1

    refreshed = explore._revalidate_action(client, 7, watch, baseline, node())

    assert refreshed["selector"] == "#latest"
    assert refreshed["snapshot_revalidated"] is True


def test_revalidate_action_rejects_navigation_before_fire(monkeypatch):
    client = FakeClient()
    monkeypatch.setattr(explore, "eval_script", lambda c, t, script, timeout: (
        dict(client.watch_state) if script == explore._WATCH_SCRIPT else dict(client.snapshot)
    ))
    watch = explore.ObservationWatch(client, 7)
    baseline = watch.observe()
    client.watch_state["url"] = "https://www.douyin.com/other"

    with pytest.raises(explore.ObservationChanged) as caught:
        explore._revalidate_action(client, 7, watch, baseline, node())

    assert caught.value.code == "OBSERVATION_CONTEXT_CHANGED"


def layout_snapshot():
    return {
        "nodes": [
            node(
                candidate_id="header", text="", position="fixed", z_index="200",
                in_viewport=True,
                rect={"x": 0, "y": 0, "width": 100, "height": 100},
            ),
            node(
                candidate_id="sidebar", text="相关搜索", position="sticky", z_index="199",
                in_viewport=True,
                rect={"x": 90, "y": 0, "width": 100, "height": 100},
            ),
        ]
    }


def test_layout_overlap_detects_fixed_header_over_sticky_sidebar():
    warnings = explore._layout_overlap_warnings(layout_snapshot())

    assert warnings[0]["kind"] == "POSITIONED_REGION_OVERLAP"
    assert warnings[0]["above_node_id"] == "header"
    assert warnings[0]["below_node_id"] == "sidebar"
    assert warnings[0]["overlap_ratio"] == 0.1
    assert "sidebar" in warnings[0]["affected_node_ids"]
    assert explore._layout_warning_blocks(warnings, {"sidebar"}) is True
    assert explore._layout_warning_blocks(warnings, {"unrelated"}) is False


def test_covered_evidence_node_blocks_completion_regardless_of_dom_text():
    snapshot = {
        "nodes": [
            node(candidate_id="covered", in_viewport=True, occluded=True, coverage_ratio=0.6),
            node(candidate_id="clear", in_viewport=True, occluded=False, coverage_ratio=1),
        ]
    }

    assert explore._covered_evidence_nodes(snapshot, {"covered", "clear"}) == ["covered"]
    assert explore._covered_evidence_nodes(snapshot, {"clear"}) == []


def result_group_snapshot():
    return {
        "nodes": [
            node(candidate_id="g1", tag="li", text=""),
            node(candidate_id="title", group_id="g1", group_text="标题 摘要", text="标题"),
            node(
                candidate_id="link", group_id="g1", group_text="标题 摘要",
                text="", target_url="https://www.douyin.com/video/123",
            ),
        ]
    }


def result_group_item():
    return explore.InfoItem(
        title="标题",
        text="摘要",
        url="https://www.douyin.com/video/123",
        evidence_node_ids=["title", "link"],
    )


def test_result_group_view_exposes_card_text_link_and_evidence():
    groups = explore._result_group_view(result_group_snapshot()["nodes"])

    assert len(groups) == 1
    assert groups[0]["group_id"] == "g1"
    assert groups[0]["text"] == "标题 摘要"
    assert groups[0]["links"] == ["https://www.douyin.com/video/123"]
    assert groups[0]["evidence_node_ids"][0] == "link"
    assert "title" in groups[0]["evidence_node_ids"]


def test_result_group_accepts_matching_content_and_link():
    assert explore._validate_result_group(
        result_group_snapshot(), result_group_item(), require_link=True,
    ) == "g1"


def test_result_group_ignores_layout_whitespace_but_not_content():
    snapshot = result_group_snapshot()
    snapshot["nodes"][1]["group_text"] = "标题 摘要 #标签"
    item = result_group_item()
    item.text = "摘要#标签"

    assert explore._validate_result_group(snapshot, item, require_link=True) == "g1"
    item.text = "摘要#不同标签"
    with pytest.raises(explore.ObservationChanged) as caught:
        explore._validate_result_group(snapshot, item, require_link=True)
    assert caught.value.code == "RESULT_CONTENT_NOT_IN_GROUP"


def test_result_group_rejects_cross_card_evidence():
    snapshot = result_group_snapshot()
    snapshot["nodes"].append(
        node(candidate_id="other", group_id="g2", group_text="其他", text="其他")
    )
    item = result_group_item()
    item.evidence_node_ids = ["title", "other"]

    with pytest.raises(explore.ObservationChanged) as caught:
        explore._validate_result_group(snapshot, item, require_link=True)

    assert caught.value.code == "RESULT_GROUP_MISMATCH"


def test_result_group_rejects_link_from_another_card():
    item = result_group_item()
    item.url = "https://www.douyin.com/video/456"

    with pytest.raises(explore.ObservationChanged) as caught:
        explore._validate_result_group(result_group_snapshot(), item, require_link=True)

    assert caught.value.code == "RESULT_LINK_NOT_IN_GROUP"


def test_result_link_must_identify_result_not_search_page():
    item = explore.InfoItem(
        title="结果",
        url="https://www.douyin.com/search/RPA?type=general",
        evidence_node_ids=["n1"],
    )
    current = "https://www.douyin.com/search/RPA?type=general"

    assert explore._result_link_valid(item, current) is False
    item.url = "https://www.douyin.com/video/123?modal_id=123"
    assert explore._result_link_valid(item, current) is True


def test_result_evidence_rebinds_to_latest_snapshot():
    decision = explore.Decision(
        action="finish",
        result=[explore.InfoItem(title="结果", evidence_node_ids=["n10"])],
    )

    explore._rebase_result_evidence(
        {"nodes": [node()]},
        {"nodes": [node(candidate_id="n99", selector="#result")]},
        decision,
    )

    assert decision.result[0].evidence_node_ids == ["n99"]


def test_result_evidence_rebases_ambiguous_container_by_group_text():
    decision = explore.Decision(
        action="finish",
        result=[explore.InfoItem(title="结果", evidence_node_ids=["group-old"])],
    )
    original = node(candidate_id="group-old", tag="li", text="", group_text="唯一卡片全文")
    fresh_other = node(candidate_id="other", tag="li", text="", group_text="其他卡片")
    fresh_target = node(candidate_id="group-new", tag="li", text="", group_text="唯一卡片全文")

    explore._rebase_result_evidence(
        {"nodes": [original]},
        {"nodes": [fresh_other, fresh_target]},
        decision,
    )

    assert decision.result[0].evidence_node_ids == ["group-new"]


def test_result_evidence_rejects_changed_node():
    decision = explore.Decision(
        action="finish",
        result=[explore.InfoItem(title="结果", evidence_node_ids=["n10"])],
    )

    with pytest.raises(explore.ObservationChanged) as caught:
        explore._rebase_result_evidence(
            {"nodes": [node()]},
            {"nodes": [node(candidate_id="n99", text="别的结果")]},
            decision,
        )

    assert caught.value.code == "RESULT_EVIDENCE_STALE"


def test_risk_keywords_do_not_turn_long_result_title_into_follow_button():
    category_source = explore._DOM_SNAPSHOT_SCRIPT.split("const categoryOf =", 1)[1]
    category_source = category_source.split("const walk =", 1)[0]
    long_title = (
        "不要让Ai自动化上架。可以让Ai做一个自动化rpa脚本，2分钟就可以上架一个链接，"
        "而且不费算力，电商搬砖人#干货知识分享 #ai干货 #ai自动化 #电商ai工具"
    )
    script = (
        "const categoryOf =" + category_source
        + "const el={tagName:'DIV',type:'',href:'',getAttribute:()=>null};"
        + f"console.log(categoryOf(el,{json.dumps(long_title, ensure_ascii=False)}));"
        + "console.log(categoryOf(el,'分享'));"
    )
    proc = subprocess.run(
        ["node", "-e", script],
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )

    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.splitlines() == ["safe", "follow"]


def test_selection_verification_reopens_closed_panel_before_judging(monkeypatch):
    client = FakeClient()
    states = iter([
        {"found": False, "selected": False},
        {"found": True, "selected": True},
    ])
    monkeypatch.setattr(explore, "_selection_state", lambda *args: next(states))
    trigger = node(text="筛选", in_viewport=True, occluded=False)
    monkeypatch.setattr(
        explore,
        "eval_script",
        lambda *args: {"url": client.watch_state["url"], "nodes": [trigger]},
    )
    monkeypatch.setattr(explore, "_revalidate_action", lambda *args: dict(trigger))
    executed = []
    monkeypatch.setattr(explore, "_execute_action", lambda *args: executed.append(args))
    watch = explore.ObservationWatch(client, 7)
    watch.observe = lambda: {"url": client.watch_state["url"], "goal_revision": 1}

    state = explore._verify_selection(client, 7, watch, "最新发布", "筛选")

    assert state["selected"] is True
    assert state["reopened_for_verification"] is True
    assert len(executed) == 1


def test_selection_verification_does_not_reopen_without_trigger(monkeypatch):
    client = FakeClient()
    monkeypatch.setattr(
        explore,
        "_selection_state",
        lambda *args: {"found": False, "selected": False},
    )
    watch = explore.ObservationWatch(client, 7)

    state = explore._verify_selection(client, 7, watch, "周K", "")

    assert state == {"found": False, "selected": False}


def test_decision_parser_clears_operation_for_non_action_decision():
    decision = explore._parse_decision({
        "action": "observe",
        "operation": "observe",
        "cursor": "dom:200",
    })

    assert decision.action == "observe"
    assert decision.operation is None


def test_decision_parser_converts_action_wrapped_observe():
    decision = explore._parse_decision({
        "action": "act",
        "operation": "observe",
        "cursor": "dom:200",
    })

    assert decision.action == "observe"
    assert decision.operation is None


def test_page_error_status_ignores_numbers_in_normal_content():
    assert explore._page_error_status({
        "title": "发现更多精彩视频 - 抖音搜索",
        "body_excerpt": "RPA 教程 569 次播放",
    }) is None
    assert explore._page_error_status({"title": "502 Bad Gateway"}) == 502
    body_error = {"title": "搜索", "body_excerpt": "503 Service Unavailable"}
    assert explore._page_error_status(body_error) == 503


def test_host_circuit_opens_on_second_error_and_recovers_only_after_normal_page():
    circuit = explore.HostCircuit()

    error_page = {"title": "502 Bad Gateway", "url": "https://www.douyin.com/"}
    assert circuit.observe(error_page) == "suspected"
    assert circuit.observe(error_page) == "cooldown"
    assert len(circuit.states) == 2
    assert circuit.observe({"page_error_status": None}) == "normal"
    assert circuit.consecutive_errors == 0
