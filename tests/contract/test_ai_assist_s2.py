"""M139 S2：真实授权/范围/状态机，假页面只按显式表迁移。"""

import pytest

from rpa_core.ai_assist import (
    BuildController,
    BuildError,
    BuildGrant,
    BuildStep,
    FakeBrowser,
    FakeElement,
    FakePage,
    RunScope,
)

ORIGIN = "https://demo.test"
ACTIONS = {"open", "capture", "input", "click", "read", "screenshot"}
ROWS = [["作者甲", "1分钟前", "完整正文"]]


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
            "latest": FakePage(
                "latest", ORIGIN + "/latest",
                {"展开正文按钮组": FakeElement("展开正文按钮组", text="展开", matched_count=9)},
            ),
            "expanded": FakePage(
                "expanded", ORIGIN + "/expanded", {"帖子列表": FakeElement("帖子列表")}, rows=ROWS,
            ),
        },
        transitions={
            ("home", "input", "搜索框"): "results",
            ("results", "click", "讨论标签"): "discussion",
            ("discussion", "click", "最新讨论"): "latest",
            ("latest", "click", "展开正文按钮组"): "expanded",
        },
    )


def make_controller(browser: FakeBrowser, **grant_changes) -> BuildController:
    values = {"allowed_origins": [ORIGIN], "allowed_actions": ACTIONS, **grant_changes}
    grant = BuildGrant(**values)
    return BuildController(
        grant,
        RunScope(session_id="fake-session", tab_id=1, allowed_origins=[ORIGIN]),
        browser,
    )


def happy_steps() -> list[BuildStep]:
    return [
        BuildStep(action="open", url=ORIGIN + "/"),
        BuildStep(action="capture", element="搜索框", capture_after="home"),
        BuildStep(action="input", element="搜索框", text="AI", expected_after="results"),
        BuildStep(action="capture", element="讨论标签", capture_after="results"),
        BuildStep(action="click", element="讨论标签", expected_after="discussion"),
        BuildStep(action="capture", element="最新讨论", capture_after="discussion"),
        BuildStep(action="click", element="最新讨论", expected_after="latest"),
        BuildStep(action="capture", element="展开正文按钮组", capture_after="latest"),
        BuildStep(action="click", element="展开正文按钮组", expected_after="expanded"),
        BuildStep(action="capture", element="帖子列表", capture_after="expanded"),
        BuildStep(action="screenshot"),
        BuildStep(action="read", element="帖子列表"),
    ]


def test_cold_start_uses_one_grant_and_reaches_ready() -> None:
    browser = make_browser()
    result = make_controller(browser).run(happy_steps())
    assert result.status == "ready"
    assert result.confirmation_count == 1
    assert result.actions_used == len(happy_steps())
    assert result.outputs[0] == {"tabId": 1, "url": ORIGIN + "/expanded"}
    assert result.outputs[1] == ROWS
    assert all(item["tabId"] == 1 for item in browser.hints)
    assert browser.hints[0]["active"] is True
    assert browser.hints[-1]["active"] is False
    assert browser.foreground_tab_id == 99


def test_capture_precondition_fails_before_touching_element() -> None:
    browser = make_browser()
    with pytest.raises(BuildError) as caught:
        make_controller(browser).run([
            BuildStep(action="capture", element="展开正文按钮组", capture_after="latest")
        ])
    assert caught.value.code == "CAPTURE_PRECONDITION"
    assert browser.events == []


def test_stale_snapshot_blocks_click() -> None:
    browser = make_browser()
    controller = make_controller(browser)
    with pytest.raises(BuildError) as caught:
        controller.run([
            BuildStep(action="open", url=ORIGIN + "/"),
            BuildStep(action="click", element="搜索框", snapshot_id=0),
        ])
    assert caught.value.code == "STALE_SNAPSHOT"
    assert [event["action"] for event in browser.events] == ["open"]


def test_cross_origin_is_rejected_without_execution() -> None:
    browser = make_browser()
    with pytest.raises(BuildError) as caught:
        make_controller(browser).run([BuildStep(action="open", url="https://evil.test/")])
    assert caught.value.code == "ORIGIN_NOT_ALLOWED"
    assert browser.events == []


def test_ungranted_action_has_zero_side_effects() -> None:
    browser = make_browser()
    controller = make_controller(browser, allowed_actions={"open"})
    with pytest.raises(BuildError) as caught:
        controller.run([
            BuildStep(action="open", url=ORIGIN + "/"),
            BuildStep(action="click", element="搜索框"),
        ])
    assert caught.value.code == "ACTION_NOT_GRANTED"
    assert [event["action"] for event in browser.events] == ["open"]


def test_tab_change_is_out_of_scope() -> None:
    browser = make_browser()
    controller = make_controller(browser)
    controller.authorize()
    controller._execute(BuildStep(action="open", url=ORIGIN + "/"))
    browser.tab_id = 2
    with pytest.raises(BuildError) as caught:
        controller._execute(BuildStep(action="capture", element="搜索框"))
    assert caught.value.code == "TAB_OUT_OF_SCOPE"


def test_no_progress_stops_before_second_identical_click() -> None:
    browser = make_browser()
    controller = make_controller(browser)
    with pytest.raises(BuildError) as caught:
        controller.run([
            BuildStep(action="open", url=ORIGIN + "/"),
            BuildStep(action="click", element="搜索框"),
            BuildStep(action="click", element="搜索框"),
        ])
    assert caught.value.code == "NO_PROGRESS"
    assert [event["action"] for event in browser.events].count("click") == 1


def test_action_and_time_budgets_are_enforced() -> None:
    browser = make_browser()
    with pytest.raises(BuildError) as caught:
        make_controller(browser, max_actions=1).run([
            BuildStep(action="open", url=ORIGIN + "/"),
            BuildStep(action="capture", element="搜索框"),
        ])
    assert caught.value.code == "BUDGET_EXCEEDED"


def test_expected_postcondition_is_not_optional() -> None:
    browser = make_browser()
    with pytest.raises(BuildError) as caught:
        make_controller(browser).run([
            BuildStep(action="open", url=ORIGIN + "/"),
            BuildStep(action="input", element="搜索框", expected_after="latest"),
        ])
    assert caught.value.code == "POSTCONDITION_FAILED"
