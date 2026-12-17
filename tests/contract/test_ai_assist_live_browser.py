"""M139 S3：真实浏览器适配器（LiveBrowser）——显式 tabId、语义名解析、证据与范围边界。

用「假端点 + 真通道客户端」的桩：``submit`` / 错误整形 / 端点选择全走生产实现，
只把最底层 ``_exchange`` 换成按 op 应答的模拟扩展，断言的是「适配器真实下发了什么」。
"""

from __future__ import annotations

import pytest

from rpa_core.ai_assist import (
    BuildController,
    BuildError,
    BuildGrant,
    BuildStep,
    ExplorationBudget,
    ExplorationCandidate,
    ExplorationController,
    ExplorationError,
    LiveBrowser,
    LiveBrowserError,
    RunScope,
    page_id_from_url,
    selector_from_element_document,
)
from rpa_core.extension_exec import ExtensionChannelError, ExtensionExecClient

ORIGIN = "https://demo.test"
TAB_ID = 42
ELEMENTS = {
    "搜索框": {"selector": {"css": "#kw"}},
    "搜索按钮": {"selector": {"css": "#go"}},
    "结果列表": {"selector": {"css": "#rows"}},
}


class _FakeEndpointClient(ExtensionExecClient):
    """只替换最底层 `_exchange` 的假扩展端点（其余走真实实现）。"""

    def __init__(self, simulator: _ExtSim | None = None, *, endpoints: int = 1):
        super().__init__()
        self.sim = simulator or _ExtSim()
        self._endpoints = endpoints
        self.envelopes: list[dict] = []

    def _targets(self, target_host):
        return [f"fake_{index}" for index in range(self._endpoints)]

    def _exchange(self, endpoint, payload, timeout, *, expect_type="result", expect_id=""):
        self.envelopes.append({"endpoint": endpoint, **payload})
        outcome = self.sim.handle(str(payload.get("op") or ""), payload.get("args") or {})
        if isinstance(outcome, Exception):
            raise outcome
        return {"type": "result", "id": payload.get("id"), "ok": True, "value": outcome}


class _ExtSim:
    """模拟扩展的显式状态：URL、命中表、预检/通道错误、截图返回。"""

    def __init__(self, url: str = "about:blank"):
        self.url = url
        self.hits: dict[tuple[str, str], dict | Exception] = {}
        self.next_url_after: dict[str, str] = {}
        self.details_text = "页面正文"
        self.screenshot: dict | Exception = {
            "dataUrl": "data:image/png;base64,iVBORw0KGgo=",
        }
        self.navigate_timeout = False
        self.wait_load_timeout = False
        self.fail_on: dict[str, Exception] = {}

    def handle(self, op: str, args: dict) -> dict:
        if op in self.fail_on:
            raise self.fail_on[op]
        if op == "tabs.navigate":
            self.url = str(args.get("url") or "")
            return {
                "tabId": args.get("tabId"),
                "url": self.url,
                "completed": not self.navigate_timeout,
                "timedOut": self.navigate_timeout,
            }
        if op == "tabs.waitLoad":
            return {
                "url": self.url,
                "completed": not self.wait_load_timeout,
                "timedOut": self.wait_load_timeout,
            }
        if op == "tabs.details":
            if args.get("infoType") == "text":
                return {"value": self.details_text}
            return {"value": self.url}
        if op == "page.call":
            key = (str(args.get("selector")), str(args.get("method")))
            outcome = self.hits.get(key)
            if isinstance(outcome, Exception):
                raise outcome
            if outcome is None:
                return {"matchedCount": 0, "result": None}
            if key[1] == "click" and key[0] in self.next_url_after:
                self.url = self.next_url_after[key[0]]
            return outcome
        if op == "screenshot":
            if isinstance(self.screenshot, Exception):
                raise self.screenshot
            return dict(self.screenshot)
        raise AssertionError(f"unexpected op: {op}")


def _reader(name: str):
    return ELEMENTS.get(name)


def _browser(sim: _ExtSim | None = None, *, endpoints: int = 1):
    sim = sim or _ExtSim()
    client = _FakeEndpointClient(sim, endpoints=endpoints)
    browser = LiveBrowser(client, tab_id=TAB_ID, element_reader=_reader, timeout_seconds=5.0)
    return browser, client, sim


def _controller(browser: LiveBrowser, *, origins=("https://demo.test",)):
    grant = BuildGrant(
        allowed_origins=list(origins),
        allowed_actions={"open", "capture", "input", "click", "read", "screenshot"},
    )
    scope = RunScope(session_id="s3-live", tab_id=TAB_ID, allowed_origins=list(origins))
    return BuildController(grant, scope, browser, flow_name="示例流程")


def _happy_sim() -> _ExtSim:
    sim = _ExtSim()
    sim.hits = {
        ("#kw", "input"): {"matchedCount": 1, "result": "AI"},
        ("#go", "click"): {"matchedCount": 1, "result": True},
        ("#rows", "queryAll"): {"matchedCount": 2, "result": ["标题一", "标题二"]},
    }
    sim.next_url_after["#go"] = ORIGIN + "/list?token=secret"
    return sim


# -- 纯函数 -----------------------------------------------------------------


def test_page_id_from_url_strips_query_fragment_and_normalizes() -> None:
    assert page_id_from_url("HTTPS://Demo.Test:8443/List?token=abc#frag") == (
        "https://demo.test:8443/List"
    )
    assert page_id_from_url("https://demo.test") == "https://demo.test/"
    for blank in ("", "about:blank", "chrome://extensions", "data:text/html,hi", "not a url"):
        assert page_id_from_url(blank) == "blank"


def test_selector_resolution_only_accepts_selector_css() -> None:
    assert selector_from_element_document({"selector": {"css": " #go "}}) == "#go"
    assert selector_from_element_document({"selector": {"locator": {"role": "button"}}}) is None
    assert selector_from_element_document({"selector": {"css": "   "}}) is None
    assert selector_from_element_document("not-a-dict") is None


def test_constructor_requires_positive_explicit_tab_id() -> None:
    client = _FakeEndpointClient()
    for bad in (0, -1, True):
        with pytest.raises(LiveBrowserError) as caught:
            LiveBrowser(client, tab_id=bad, element_reader=_reader)
        assert caught.value.code == "TAB_OUT_OF_SCOPE"


# -- 与 BuildController 接线（真实 S2 状态机 + 证据） --------------------------


def test_build_flow_uses_only_scoped_tab_and_records_redacted_evidence() -> None:
    browser, client, sim = _browser(_happy_sim())
    controller = _controller(browser)
    steps = [
        BuildStep(action="open", url=ORIGIN + "/?from=goal"),
        BuildStep(action="input", element="搜索框", text="AI", expected_after=ORIGIN + "/"),
        BuildStep(action="click", element="搜索按钮", expected_after=ORIGIN + "/list"),
        BuildStep(action="read", element="结果列表"),
        BuildStep(action="screenshot"),
        BuildStep(action="read"),
    ]
    result = controller.run(steps)
    assert result.status == "ready"
    assert result.confirmation_count == 1
    assert result.actions_used == 6
    assert browser.snapshot_id == 6
    # 后置谓词按脱敏 page_id 判定：query 不参与页面身份
    assert browser.page_id == ORIGIN + "/list"
    assert browser.url == ORIGIN + "/list?token=secret"

    # 每一步扩展命令都显式带 scope tabId；不创建/列举/关闭标签页、不回退前台。
    assert client.envelopes
    assert all(env["args"]["tabId"] == TAB_ID for env in client.envelopes)
    ops = [env["op"] for env in client.envelopes]
    assert "tabs.create" not in ops
    assert "tabs.list" not in ops
    assert "tabs.activate" not in ops
    assert "tabs.close" not in ops
    assert ops.count("screenshot") == 1
    assert ops.count("tabs.navigate") == 1

    # 输出：读取元素列表 / 截图元数据（不含原始 dataUrl、URL 已脱敏）/ 整页文本
    assert result.outputs[0] == ["标题一", "标题二"]
    shot = result.outputs[1]
    assert shot["tabId"] == TAB_ID and shot["url"] == ORIGIN + "/list"
    assert "token=secret" not in str(shot)
    assert "dataUrl" not in shot and shot["bytes"] > 0
    assert browser.last_screenshot == sim.screenshot["dataUrl"]
    assert result.outputs[2] == "页面正文"

    # 证据：tab 绑定、URL 脱敏（无 token）、截图引用
    entries = controller.evidence.entries
    assert len(entries) == 6
    assert all(e.tab_id == TAB_ID and e.session_id == "s3-live" for e in entries)
    assert all("token=secret" not in e.url for e in entries)
    assert entries[2].url == ORIGIN + "/list"
    assert entries[3].element == "结果列表"
    assert [e.screenshot_ref is not None for e in entries] == [
        False, False, False, False, True, False,
    ]
    summary = controller.evidence.summary()
    assert "token" not in str(summary)
    assert summary["total"] == 6 and summary["screenshots"] == 1


def test_missing_element_reference_fails_closed_before_any_page_call() -> None:
    browser, client, _ = _browser(_happy_sim())
    controller = _controller(browser)
    controller.authorize()
    with pytest.raises(LiveBrowserError) as caught:
        controller.execute_one(BuildStep(action="click", element="未捕获按钮"))
    assert caught.value.code == "ELEMENT_REF_MISSING"
    assert "page.call" not in [env["op"] for env in client.envelopes]
    assert controller.evidence.failures()[0].ok is False
    assert controller.browser.snapshot_id == 0


def test_zero_match_is_element_not_found() -> None:
    sim = _ExtSim()
    browser, client, _ = _browser(sim)
    controller = _controller(browser)
    controller.authorize()
    with pytest.raises(LiveBrowserError) as caught:
        controller.execute_one(BuildStep(action="click", element="搜索按钮"))
    assert caught.value.code == "ELEMENT_NOT_FOUND"
    assert controller.evidence.failures()[0].action == "click"


def test_channel_precheck_error_code_is_preserved() -> None:
    sim = _ExtSim()
    sim.hits = {("#go", "click"): ExtensionChannelError("ELEMENT_COVERED", "被遮挡")}
    browser, _, _ = _browser(sim)
    controller = _controller(browser)
    controller.authorize()
    with pytest.raises(LiveBrowserError) as caught:
        controller.execute_one(BuildStep(action="click", element="搜索按钮"))
    assert caught.value.code == "ELEMENT_COVERED"
    assert controller.evidence.failures()[0].ok is False


def test_channel_offline_fails_closed() -> None:
    sim = _ExtSim()
    client = _FakeEndpointClient(sim, endpoints=0)
    browser = LiveBrowser(client, tab_id=TAB_ID, element_reader=_reader)
    controller = _controller(browser)
    controller.authorize()
    with pytest.raises(LiveBrowserError) as caught:
        controller.execute_one(BuildStep(action="open", url=ORIGIN + "/"))
    assert caught.value.code == "CHANNEL_OFFLINE"
    assert browser.snapshot_id == 0


def test_scope_rejection_happens_before_any_extension_call() -> None:
    browser, client, _ = _browser(_happy_sim())
    controller = _controller(browser)
    controller.authorize()
    with pytest.raises(BuildError) as caught:
        controller.execute_one(BuildStep(action="open", url="https://evil.test/"))
    assert caught.value.code == "ORIGIN_NOT_ALLOWED"
    assert client.envelopes == []
    assert controller.evidence.failures()[0].ok is False


def test_navigate_timeout_and_empty_url_fail_closed() -> None:
    sim = _happy_sim()
    sim.navigate_timeout = True
    browser, _, _ = _browser(sim)
    controller = _controller(browser)
    controller.authorize()
    with pytest.raises(LiveBrowserError) as caught:
        controller.execute_one(BuildStep(action="open", url=ORIGIN + "/"))
    assert caught.value.code == "NAVIGATE_TIMEOUT"
    assert browser.page_id == "blank"

    with pytest.raises(LiveBrowserError) as caught:
        browser.execute("open", BuildStep(action="open", url="   "))
    assert caught.value.code == "OPEN_URL_REQUIRED"


def test_input_rejected_is_not_a_success() -> None:
    sim = _ExtSim()
    sim.hits = {("#kw", "input"): {"matchedCount": 1, "result": None, "inputRejected": True}}
    browser, _, _ = _browser(sim)
    controller = _controller(browser)
    controller.authorize()
    with pytest.raises(LiveBrowserError) as caught:
        controller.execute_one(BuildStep(action="input", element="搜索框", text="AI"))
    assert caught.value.code == "INPUT_REJECTED"


def test_wait_load_timeout_after_click_fails_closed_and_records_failure() -> None:
    sim = _happy_sim()
    sim.wait_load_timeout = True
    browser, _, _ = _browser(sim)
    controller = _controller(browser)
    controller.authorize()
    with pytest.raises(LiveBrowserError) as caught:
        controller.execute_one(BuildStep(action="click", element="搜索按钮"))
    assert caught.value.code == "WAIT_LOAD_TIMEOUT"
    assert controller.evidence.failures()[0].action == "click"


def test_screenshot_empty_pixels_fail_closed() -> None:
    sim = _happy_sim()
    sim.screenshot = {"dataUrl": ""}
    browser, _, _ = _browser(sim)
    controller = _controller(browser)
    controller.authorize()
    with pytest.raises(LiveBrowserError) as caught:
        controller.execute_one(BuildStep(action="screenshot"))
    assert caught.value.code == "SCREENSHOT_EMPTY"
    assert browser.last_screenshot is None


# -- 与 ExplorationController 接线 ------------------------------------------


def test_exploration_over_live_browser_visual_cue_makes_no_extension_call() -> None:
    browser, client, _ = _browser(_happy_sim())
    controller = _controller(browser)
    controller.authorize()
    explorer = ExplorationController(controller, ExplorationBudget())
    result = explorer.run([
        [ExplorationCandidate(
            action="open", url=ORIGIN + "/", expected_page=ORIGIN + "/", snapshot_id=0,
        )],
        [ExplorationCandidate(
            action="click", element="搜索按钮", expected_page=ORIGIN + "/list",
            snapshot_id=1, cue="visual", cue_source="局部截图候选",
        )],
    ])
    assert result.status == "settled"
    assert [e.name for e in result.pending_capture] == ["搜索按钮"]
    assert result.pending_capture[0].kind == "desktop"
    # 视觉线索只转待捕获请求：除首轮 open 外没有任何 page.call 命中点击
    assert "page.call" not in [env["op"] for env in client.envelopes]
    assert [e.name for e in result.captured] == []


def test_exploration_over_live_browser_semantic_round_captures_element() -> None:
    browser, _, _ = _browser(_happy_sim())
    controller = _controller(browser)
    controller.authorize()
    explorer = ExplorationController(controller, ExplorationBudget())
    result = explorer.run([
        [ExplorationCandidate(
            action="open", url=ORIGIN + "/", expected_page=ORIGIN + "/", snapshot_id=0,
        )],
        [ExplorationCandidate(
            action="click", element="搜索按钮", expected_page=ORIGIN + "/list", snapshot_id=1,
        )],
    ])
    assert result.status == "settled"
    assert [e.name for e in result.captured] == ["搜索按钮"]
    assert browser.snapshot_id == 2


def test_exploration_over_live_browser_rejects_coordinates() -> None:
    browser, client, _ = _browser(_happy_sim())
    controller = _controller(browser)
    controller.authorize()
    explorer = ExplorationController(controller, ExplorationBudget())
    with pytest.raises(ExplorationError) as caught:
        explorer.run([[ExplorationCandidate(
            action="click", element="搜索按钮", expected_page=ORIGIN + "/list",
            snapshot_id=0, x=120, y=240,
        )]])
    assert caught.value.code == "COORDINATE_REJECTED"
    assert client.envelopes == []
