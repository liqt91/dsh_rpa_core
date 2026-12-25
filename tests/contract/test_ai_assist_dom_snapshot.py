"""APA-S6A：快照契约、覆盖游标、SQLite 证据与结果分组判据。"""

from __future__ import annotations

import pytest

from rpa_core.ai_assist import (
    AgentError,
    DomNode,
    DomSnapshot,
    ExploreDecision,
    Rect,
    ResultItem,
    SnapshotStore,
    ViewportLayout,
    VisualRegion,
    covered_evidence_nodes,
    layout_overlap_warnings,
    page_error_status,
    result_groups,
    validate_result_group,
)


def layout() -> ViewportLayout:
    return ViewportLayout(viewport_width=1600, viewport_height=900, dpr=1, scroll_x=0, scroll_y=0)


def node(node_id: str, **changes) -> DomNode:
    payload = {
        "node_id": node_id,
        "tag": "div",
        "text": "文本",
        "selector": f"#{node_id}",
        "rect": {"x": 0, "y": 0, "width": 20, "height": 20},
        "in_viewport": True,
        "executable": True,
    }
    payload.update(changes)
    return DomNode.model_validate(payload)


def snapshot(count: int = 1, **changes) -> DomSnapshot:
    payload = {
        "snapshot_id": "pending",
        "url": "https://demo.test/list",
        "title": "示例",
        "ready_state": "complete",
        "layout": layout(),
        "nodes": [node(f"n{index}") for index in range(count)],
        "node_count": count,
    }
    payload.update(changes)
    return DomSnapshot.model_validate(payload)


def test_store_pages_650_nodes_without_truncating_and_reopens(tmp_path):
    store = SnapshotStore(tmp_path / "evidence.sqlite")
    saved = store.put(snapshot(650), thread_id="thread-a")
    assert saved.snapshot_id.startswith("snap-")
    assert len(store.get(saved.snapshot_id).nodes) == 650

    pages = []
    cursor = ""
    for expected_size in (200, 200, 200, 50):
        page = store.page(saved.snapshot_id, cursor)
        assert len(page.nodes) == expected_size
        pages.append(page)
        cursor = page.next_cursor
    assert cursor == ""
    cursors = ["", pages[0].next_cursor, pages[1].next_cursor, pages[2].next_cursor]
    coverage = store.coverage(saved.snapshot_id, cursors)
    assert coverage.complete is True
    assert len(coverage.observed_node_ids) == 650
    assert coverage.remaining_node_ids == []

    reopened = SnapshotStore(tmp_path / "evidence.sqlite")
    assert reopened.get(saved.snapshot_id).snapshot_id == saved.snapshot_id


def test_cursor_signature_and_cross_page_duplicates_are_rejected(tmp_path):
    store = SnapshotStore(tmp_path / "evidence.sqlite")
    saved = store.put(snapshot(201), thread_id="thread-a")
    first = store.page(saved.snapshot_id)

    with pytest.raises(AgentError, match="INVALID_CURSOR"):
        store.page(saved.snapshot_id, "dom:200:forged")
    with pytest.raises(AgentError, match="CROSS_PAGE_DUPLICATE_NODE"):
        store.coverage(saved.snapshot_id, ["", first.next_cursor, first.next_cursor])


def test_truncated_duplicate_and_uncaptured_coverage_are_explicit(tmp_path):
    store = SnapshotStore(tmp_path / "evidence.sqlite")
    with pytest.raises(AgentError, match="SNAPSHOT_COVERAGE_INCOMPLETE"):
        store.put(snapshot(1, truncated=True), thread_id="thread-a")
    with pytest.raises(AgentError, match="DUPLICATE_NODE_ID"):
        store.put(snapshot(2, nodes=[node("n0"), node("n0")]), thread_id="thread-a")

    region = VisualRegion(
        region_id="canvas-1",
        source="canvas",
        bbox=Rect(x=0, y=0, width=100, height=100),
        uncaptured_reason="CANVAS_REQUIRES_VISION",
    )
    saved = store.put(snapshot(1, uncaptured_regions=[region]), thread_id="thread-a")
    coverage = store.coverage(saved.snapshot_id, [""])
    assert coverage.complete is False
    assert coverage.uncaptured_regions == ["canvas-1"]


def result_snapshot() -> DomSnapshot:
    return snapshot(
        3,
        nodes=[
            node("g0", tag="li", text=""),
            node(
                "title",
                group_id="g0",
                group_text="标题 摘要 #标签",
                text="标题",
            ),
            node(
                "link",
                group_id="g0",
                group_text="标题 摘要 #标签",
                text="",
                target_url="https://demo.test/video/123",
            ),
        ],
    )


def result_item() -> ResultItem:
    return ResultItem(
        title="标题",
        text="摘要#标签",
        url="https://demo.test/video/123",
        evidence_node_ids=["title", "link"],
    )


def test_result_group_view_and_content_link_validation():
    groups = result_groups(result_snapshot())
    assert len(groups) == 1
    assert groups[0].group_id == "g0"
    assert groups[0].links == ["https://demo.test/video/123"]
    assert groups[0].evidence_node_ids[0] == "link"
    assert validate_result_group(result_snapshot(), result_item(), require_link=True) == "g0"


def test_cross_group_content_and_foreign_link_are_rejected():
    item = result_item()
    item.evidence_node_ids = ["title", "g0"]
    with pytest.raises(AgentError, match="RESULT_GROUP_MISMATCH"):
        validate_result_group(result_snapshot(), item, require_link=True)

    item = result_item()
    item.url = "https://demo.test/video/456"
    with pytest.raises(AgentError, match="RESULT_LINK_NOT_IN_GROUP"):
        validate_result_group(result_snapshot(), item, require_link=True)


def test_layout_overlap_and_covered_evidence_are_goal_scoped():
    current = snapshot(
        3,
        nodes=[
            node(
                "header",
                position="fixed",
                z_index="200",
                rect=Rect(x=0, y=0, width=100, height=100),
            ),
            node(
                "sidebar",
                position="sticky",
                z_index="199",
                rect=Rect(x=90, y=0, width=100, height=100),
            ),
            node("covered", occluded=True, coverage_ratio=0.6),
        ],
    )
    warnings = layout_overlap_warnings(current)
    assert warnings[0].above_node_id == "header"
    assert warnings[0].below_node_id == "sidebar"
    assert warnings[0].overlap_ratio == 0.1
    assert covered_evidence_nodes(current, {"covered", "sidebar"}) == ["covered"]


def test_explore_decision_requires_action_node_cursor_and_finish_evidence():
    with pytest.raises(ValueError, match="act 必须提供"):
        ExploreDecision(action="act", operation="click")
    with pytest.raises(ValueError, match="observe 必须提供 cursor"):
        ExploreDecision(action="observe")
    with pytest.raises(ValueError, match="只有 finish 可以携带 result"):
        ExploreDecision(
            action="wait",
            result=[ResultItem(title="x", evidence_node_ids=["n0"])],
        )
    decision = ExploreDecision(action="act", node_id="n0", operation="click")
    assert decision.node_id == "n0"


def test_page_error_status_ignores_regular_numbers():
    assert page_error_status(snapshot(1, body_excerpt="教程 569 次播放")) is None
    assert page_error_status(snapshot(1, title="502 Bad Gateway")) == 502
    assert page_error_status(snapshot(1, body_excerpt="503 Service Unavailable")) == 503
