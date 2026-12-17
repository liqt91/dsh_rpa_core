"""M139 S3：有界探索——每轮一个候选、后置谓词、预算、视觉线索转捕获请求。"""

import pytest

from rpa_core.ai_assist import (
    BuildController,
    BuildGrant,
    ExplorationBudget,
    ExplorationCandidate,
    ExplorationController,
    ExplorationError,
    FakeBrowser,
    FakeElement,
    FakePage,
    RunScope,
)

ORIGIN = "https://demo.test"
ACTIONS = {"open", "capture", "input", "click", "read", "screenshot"}


def make_browser() -> FakeBrowser:
    return FakeBrowser(
        pages={
            "home": FakePage(
                "home", ORIGIN + "/", {"搜索框": FakeElement("搜索框", role="textbox")}
            ),
            "results": FakePage(
                "results", ORIGIN + "/search", {"讨论标签": FakeElement("讨论标签", text="讨论")}
            ),
            "discussion": FakePage(
                "discussion", ORIGIN + "/discussion",
                {"最新讨论": FakeElement("最新讨论", text="最新讨论")},
            ),
        },
        transitions={
            ("home", "input", "搜索框"): "results",
            ("results", "click", "讨论标签"): "discussion",
        },
    )


def make_explorer(browser: FakeBrowser, **budget_changes) -> ExplorationController:
    grant = BuildGrant(allowed_origins=[ORIGIN], allowed_actions=ACTIONS)
    build = BuildController(
        grant,
        RunScope(session_id="s3-explore", tab_id=1, allowed_origins=[ORIGIN]),
        browser,
    )
    return ExplorationController(build, ExplorationBudget(**budget_changes))


def candidate(action, element, expected_page, snapshot_id, **changes) -> ExplorationCandidate:
    return ExplorationCandidate(
        action=action, element=element, expected_page=expected_page,
        snapshot_id=snapshot_id, **changes,
    )


def test_semantic_rounds_settle_and_capture_semantic_elements() -> None:
    browser = make_browser()
    explorer = make_explorer(browser)
    # snapshot 随每步自增：open=1, input=2, click=3。
    result = explorer.run([
        [candidate("open", None, "home", 0, url=ORIGIN + "/")],
        [candidate("input", "搜索框", "results", 1, text="AI")],
        [candidate("click", "讨论标签", "discussion", 2)],
    ])
    assert result.status == "settled"
    assert result.rounds == 3
    assert result.actions_used == 3
    assert [e.name for e in result.captured] == ["搜索框", "讨论标签"]
    assert result.pending_capture == []


def test_one_candidate_per_round_is_enforced() -> None:
    browser = make_browser()
    explorer = make_explorer(browser)
    with pytest.raises(ExplorationError) as caught:
        explorer.run([[
            candidate("open", None, "home", 0, url=ORIGIN + "/"),
            candidate("input", "搜索框", "results", 0, text="AI"),
        ]])
    assert caught.value.code == "ONE_CANDIDATE_PER_ROUND"


def test_stale_snapshot_is_rejected() -> None:
    browser = make_browser()
    explorer = make_explorer(browser)
    with pytest.raises(ExplorationError) as caught:
        explorer.run([[candidate("open", None, "home", 5, url=ORIGIN + "/")]])
    assert caught.value.code == "STALE_SNAPSHOT"


def test_visual_cue_becomes_pending_capture_not_executed() -> None:
    browser = make_browser()
    explorer = make_explorer(browser)
    result = explorer.run([[
        candidate("click", "图片按钮", "home", 0, cue="visual",
                  cue_source="CUA 局部截图"),
    ]])
    assert result.status == "settled"
    assert result.pending_capture[0].name == "图片按钮"
    assert result.pending_capture[0].kind == "desktop"
    assert result.captured == []
    assert browser.events == []  # 视觉线索未触发任何执行


def test_visual_coordinate_is_rejected() -> None:
    browser = make_browser()
    explorer = make_explorer(browser)
    with pytest.raises(ExplorationError) as caught:
        explorer.run([[
            candidate("click", "图片按钮", "home", 0, cue="visual", x=260, y=215),
        ]])
    assert caught.value.code == "COORDINATE_REJECTED"


def test_semantic_coordinate_is_also_rejected() -> None:
    browser = make_browser()
    explorer = make_explorer(browser)
    with pytest.raises(ExplorationError) as caught:
        explorer.run([[candidate("click", "讨论标签", "home", 0, x=10, y=20)]])
    assert caught.value.code == "COORDINATE_REJECTED"


def test_visual_cue_needs_chinese_name() -> None:
    browser = make_browser()
    explorer = make_explorer(browser)
    with pytest.raises(ExplorationError) as caught:
        explorer.run([[
            candidate("click", "btn_ok", "home", 0, cue="visual"),
        ]])
    assert caught.value.code == "VISUAL_CUE_NEEDS_CHINESE_NAME"


def test_postcondition_failure_propagates_without_retry() -> None:
    browser = make_browser()
    explorer = make_explorer(browser)
    with pytest.raises(ExplorationError) as caught:
        explorer.run([
            [candidate("open", None, "home", 0, url=ORIGIN + "/")],
            [candidate("input", "搜索框", "discussion", 1, text="AI")],  # 错后置
        ])
    assert caught.value.code == "POSTCONDITION_FAILED"
    assert sum(1 for e in browser.events if e["action"] == "input") == 1


def test_no_progress_stops_within_budget() -> None:
    browser = make_browser()
    explorer = make_explorer(browser, no_progress_limit=2)
    result = explorer.run([
        [candidate("open", None, "home", 0, url=ORIGIN + "/")],
        [candidate("click", "搜索框", "home", 1)],  # 不迁移
        [candidate("click", "搜索框", "home", 2)],
    ])
    assert result.status == "stopped"
    assert result.reason == "NO_PROGRESS"


def test_max_rounds_stops() -> None:
    browser = make_browser()
    explorer = make_explorer(browser, max_rounds=1)
    result = explorer.run([
        [candidate("open", None, "home", 0, url=ORIGIN + "/")],
        [candidate("input", "搜索框", "results", 1, text="AI")],
    ])
    assert result.status == "stopped"
    assert result.reason == "MAX_ROUNDS"
    assert result.rounds == 1


def test_max_actions_stops() -> None:
    browser = make_browser()
    explorer = make_explorer(browser, max_actions=1)
    result = explorer.run([
        [candidate("open", None, "home", 0, url=ORIGIN + "/")],
        [candidate("input", "搜索框", "results", 1, text="AI")],
    ])
    assert result.status == "stopped"
    assert result.reason == "MAX_ACTIONS"
