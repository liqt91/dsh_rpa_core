"""M139 S3：提问前的真实页面探索（page_probe）——只读、一次探页、失败降级。"""

from __future__ import annotations

from rpa_core.ai_assist import extract_url, probe_page
from rpa_core.extension_exec import ExtensionChannelError


class _FakeClient:
    def __init__(self, *, fail_on: str = ""):
        self.ops: list[tuple[str, dict]] = []
        self.fail_on = fail_on

    def submit(self, op, args, **kwargs):
        self.ops.append((op, args))
        if op == self.fail_on:
            raise ExtensionChannelError("CHANNEL_OFFLINE", "扩展离线")
        if op == "tabs.create":
            return {"tabId": 88, "url": "about:blank"}
        if op == "tabs.navigate":
            return {"tabId": 88, "url": args.get("url"), "completed": True}
        if op == "page.eval":
            return {"result": {"title": "示例首页", "interactive": [
                {"tag": "input", "role": "", "text": "搜索"},
                {"tag": "button", "role": "", "text": "查询"},
            ]}}
        return {}


def test_extract_url_only_http_https() -> None:
    assert extract_url("打开 https://demo.test/list 抓标题") == "https://demo.test/list"
    assert extract_url("先看 https://a.test/x，再看 https://b.test/y") == "https://a.test/x"
    assert extract_url("没有起始页") is None
    assert extract_url("ftp://demo.test/x") is None


def test_probe_page_reads_facts_and_closes_tab() -> None:
    client = _FakeClient()
    facts = probe_page("https://demo.test/list", client=client)
    assert facts["ok"] is True
    assert facts["title"] == "示例首页"
    assert [item["text"] for item in facts["interactive"]] == ["搜索", "查询"]
    ops = [op for op, _ in client.ops]
    assert ops == ["tabs.create", "tabs.navigate", "page.eval", "tabs.close"]
    assert client.ops[1][1]["tabId"] == 88


def test_probe_page_failure_is_structured_and_still_closes() -> None:
    client = _FakeClient(fail_on="page.eval")
    facts = probe_page("https://demo.test/list", client=client)
    assert facts["ok"] is False
    assert facts["error"] == "CHANNEL_OFFLINE"
    assert [op for op, _ in client.ops][-1] == "tabs.close"


def test_probe_page_channel_offline_before_create() -> None:
    client = _FakeClient(fail_on="tabs.create")
    facts = probe_page("https://demo.test/list", client=client)
    assert facts["ok"] is False
    assert facts["error"] == "CHANNEL_OFFLINE"
    assert [op for op, _ in client.ops] == ["tabs.create"]
