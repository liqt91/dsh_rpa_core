"""M139 S3：运行证据元数据——按 session/tab 绑定、携带流程/节点/元素名、URL 脱敏。"""

from urllib.parse import quote

import pytest

from rpa_core.ai_assist import (
    BuildController,
    BuildGrant,
    BuildStep,
    EvidenceLog,
    ExecutionEvidence,
    FakeBrowser,
    FakeElement,
    FakePage,
    RunScope,
    redact_url,
)

ORIGIN = "https://demo.test"
ACTIONS = {"open", "capture", "input", "click", "read", "screenshot"}
SESSION = "s3-evidence"


def make_browser() -> FakeBrowser:
    return FakeBrowser(
        pages={
            "home": FakePage(
                "home", ORIGIN + "/", {"搜索框": FakeElement("搜索框", role="textbox")}
            ),
            "results": FakePage(
                "results", ORIGIN + "/search", {"讨论标签": FakeElement("讨论标签")}
            ),
        },
        transitions={
            ("home", "input", "搜索框"): "results",
        },
    )


def make_controller(browser: FakeBrowser, flow="雪球采集", log: EvidenceLog | None = None):
    scope = RunScope(session_id=SESSION, tab_id=1, allowed_origins=[ORIGIN])
    return BuildController(
        BuildGrant(allowed_origins=[ORIGIN], allowed_actions=ACTIONS),
        scope, browser, flow_name=flow, evidence_log=log,
    )


def test_evidence_binds_session_tab_flow_node_element() -> None:
    browser = make_browser()
    controller = make_controller(browser)
    controller.run([
        BuildStep(action="open", url=ORIGIN + "/", node="打开首页"),
        BuildStep(action="input", element="搜索框", text="AI", node="输入关键词",
                  expected_after="results"),
    ])
    entries = controller.evidence.entries
    assert len(entries) == 2
    assert all(e.session_id == SESSION and e.tab_id == 1 for e in entries)
    assert entries[0].flow == "雪球采集"
    assert entries[0].node == "打开首页"
    assert entries[1].element == "搜索框"
    assert entries[1].action == "input"


def test_foreground_tab_change_does_not_rebind_evidence() -> None:
    browser = make_browser()
    controller = make_controller(browser)
    browser.foreground_tab_id = 42  # 用户切到别的工作页
    controller.run([BuildStep(action="open", url=ORIGIN + "/", node="打开首页")])
    assert all(e.tab_id == 1 for e in controller.evidence.entries)
    assert controller.evidence.for_tab(42) == []
    assert len(controller.evidence.for_tab(1)) == 1


def test_failed_step_leaves_evidence_and_keeps_error_code() -> None:
    browser = make_browser()
    controller = make_controller(browser)
    with pytest.raises(Exception) as caught:
        controller.run([
            BuildStep(action="open", url=ORIGIN + "/"),
            BuildStep(action="click", element="搜索框", node="错误点击",
                      expected_after="results"),  # click 不触发迁移
        ])
    assert getattr(caught.value, "code", None) == "POSTCONDITION_FAILED"
    failures = controller.evidence.failures()
    assert len(failures) == 1
    assert failures[0].node == "错误点击"
    assert failures[0].ok is False


def test_screenshot_carries_evidence_ref() -> None:
    browser = make_browser()
    controller = make_controller(browser)
    controller.run([
        BuildStep(action="open", url=ORIGIN + "/"),
        BuildStep(action="screenshot", node="页面留证"),
    ])
    shots = controller.evidence.screenshots()
    assert len(shots) == 1
    assert shots[0].screenshot_ref.startswith(f"{SESSION}/1/")


def test_redact_url_drops_query_and_fragment() -> None:
    secret = "supersecret123"
    url = f"{ORIGIN}/page?api_key={quote(secret)}&x=1#token=abc"
    redacted = redact_url(url)
    assert secret not in redacted
    assert "token" not in redacted
    assert redacted == ORIGIN + "/page"


def test_evidence_url_is_redacted_at_record_time() -> None:
    browser = make_browser()
    controller = make_controller(browser)
    url = ORIGIN + "/?api_key=leakme123"
    controller.run([
        BuildStep(action="open", url=url, text=None),
    ])
    stored = " ".join(e.url for e in controller.evidence.entries)
    assert "leakme123" not in stored
    assert "api_key" not in stored


def test_evidence_log_rejects_scope_mismatch() -> None:
    log = EvidenceLog(session_id=SESSION, tab_id=1)
    with pytest.raises(ValueError) as caught:
        log.record(ExecutionEvidence(
            session_id=SESSION, tab_id=2, action="click",
        ))
    assert caught.value.args[0] == "EVIDENCE_SCOPE_MISMATCH"


def test_summary_has_no_raw_url_or_secret() -> None:
    browser = make_browser()
    controller = make_controller(browser)
    controller.run([
        BuildStep(action="open", url=ORIGIN + "/?token=abc123", node="打开"),
        BuildStep(action="input", element="搜索框", text="我的私密输入",
                  expected_after="results"),
    ])
    summary = controller.evidence.summary()
    serialized = str(summary)
    assert "abc123" not in serialized
    assert "我的私密输入" not in serialized
    assert summary["tab_id"] == 1
    assert "搜索框" in summary["elements"]
