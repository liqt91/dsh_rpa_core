"""Py 网页对象：真实 worker 求值 + 会话 RPC，不伪造浏览器 DOM 对象。"""

from __future__ import annotations

import json

from rpa_core.model.command import CommandInvocation
from rpa_core.workers.python_worker import execute
from rpa_core.workers.webpage import WebPage


class StubClient:
    def __init__(self):
        self.calls = []

    def tabs_details(self, tab_id, *, info_type="url", **kwargs):
        self.calls.append(("tabs.details", tab_id, info_type))
        return {"value": {"url": "https://a.test/", "title": "中文标题"}.get(info_type, "正文")}

    def tabs_history(self, tab_id, action, **kwargs):
        self.calls.append(("tabs.history", tab_id, action))
        return {}

    def stop_loading(self, tab_id, **kwargs):
        self.calls.append(("tabs.stopLoading", tab_id))
        return {}

    def wait_load(self, tab_id, *, timeout_ms=30000, **kwargs):
        self.calls.append(("tabs.waitLoad", tab_id, timeout_ms))
        return {}

    def submit(self, op, args, **kwargs):
        self.calls.append((op, args))
        return {}


def test_webpage_methods_use_existing_session_rpc():
    client = StubClient()
    page = WebPage("session-1", client)
    assert page.session_id == "session-1"
    assert str(page) == "session-1"
    assert page.get_url() == "https://a.test/"
    assert page.get_title() == "中文标题"
    assert page.get_text() == "正文"
    page.reload()
    page.back()
    page.forward()
    page.stop_loading()
    page.wait_load(timeout=1.5)
    page.activate()
    assert client.calls[-1] == ("tabs.activate", {"tabId": "session-1"})
    assert ("tabs.waitLoad", "session-1", 1500) in client.calls
    assert ("tabs.history", "session-1", "reload") in client.calls


def test_worker_exposes_webpage_methods_only_for_declared_aliases():
    invocation = CommandInvocation(
        command_id="python.evalExpression",
        command_version="1.0.0",
        run_id="run",
        step_id="step",
        inputs={
            "expressions": {
                "url": "webpage.get_url()",
                "plain": "not_a_webpage",
            },
            "variables": {"webpage": "session-1", "not_a_webpage": "07be-abc"},
            "webpageAliases": ["webpage"],
        },
    )
    # 只替换传输工厂，执行的是真 worker 求值函数，不是复制出来的假实现。
    import rpa_core.workers.python_worker as worker

    original = worker.WebPage
    class StubWebPage(WebPage):
        def __init__(self, session_id):
            super().__init__(session_id, StubClient())

    worker.WebPage = StubWebPage
    try:
        result = execute(invocation)
    finally:
        worker.WebPage = original
    assert result.status == "success", result.error
    assert result.outputs["values"] == {"url": "https://a.test/", "plain": "07be-abc"}
    assert result.outputs["assignedVariables"] == {}


def test_method_reference_evaluates_then_becomes_safe_text_or_js(monkeypatch):
    from rpa_core.runtime import resolver

    monkeypatch.setattr(
        "rpa_core.workers.webpage.WebPage",
        lambda session_id: WebPage(session_id, StubClient()),
    )
    scopes = {"variables": {"webpage": "session-1"}, "webpageAliases": {"webpage"}}
    assert resolver.resolve("{{webpage.get_url()}}", scopes) == "https://a.test/"
    assert resolver.resolve_mixed("地址：{{webpage.get_title()}}", scopes) == "地址：中文标题"
    assert resolver.resolve_js("console.log({{webpage.get_title()}})", scopes) == (
        'console.log("中文标题")'
    )


def test_webpage_deepcopy_does_not_clone_rpc_transport():
    import copy
    import threading

    client = StubClient()
    client.lock = threading.RLock()
    page = WebPage("session-1", client)
    assert copy.deepcopy(page) is page


def test_webpage_cannot_be_serialized_as_a_python_object():
    invocation = CommandInvocation(
        command_id="python.evalExpression",
        command_version="1.0.0",
        run_id="run",
        step_id="step",
        inputs={
            "expressions": {"value": "type(webpage).__name__"},
            "variables": {"webpage": "session-1"},
            "webpageAliases": ["webpage"],
        },
    )
    result = execute(invocation)
    assert result.status == "success", result.error
    # 引用仍是安全 ID；JS 的函数跨进程边界由 resolver 的 JSON 字面量负责。
    assert result.outputs["values"]["value"] == "WebPage"
    assert json.dumps(result.outputs)  # 整个回传必须可 JSON 序列化
