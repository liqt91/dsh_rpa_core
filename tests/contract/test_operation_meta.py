"""S3 横幅真实运行元数据接线契约（host → 扩展命令信封）。

- flow/node/session 从 invocation 挂到扩展通道，随命令信封下发（opMeta）；
- 只透传白名单四字段、限长 40，URL/选择器/密钥不进页内浮层；
- 每步执行后还原，后续步骤不借用上一步的元数据；
- 无元数据的旧 invocation 行为不变（不产生 opMeta 键）。
"""

from __future__ import annotations

import asyncio

from rpa_core.executors.browser import PlaywrightExecutor
from rpa_core.executors.browser_ext import ExtensionExecSession
from rpa_core.extension_exec import ExtensionExecClient
from rpa_core.model.command import CommandInvocation


class _FakeEndpointClient(ExtensionExecClient):
    """把底层 `_exchange` 换成预设应答的假端点；其余走生产 submit。"""

    def __init__(self, handler):
        super().__init__()
        self._handler = handler
        self.envelopes: list[dict] = []

    def _targets(self, target_host):
        return ["fake"]

    def _exchange(self, endpoint, payload, timeout, *, expect_type="result", expect_id=""):
        self.envelopes.append({**payload})
        if expect_type == "status":
            return {"type": "status", "browser": "msedge", "instanceId": "inst"}
        value = self._handler(payload.get("op"), payload.get("args") or {})
        if isinstance(value, Exception):
            raise value
        return {"type": "result", "id": payload.get("id"), "ok": True, "value": value}


def _page_handler(by_selector):
    def handle(op, args):
        return by_selector.get(str(args.get("selector")), {"matchedCount": 0, "result": None})

    return handle


def _executor(client):
    return PlaywrightExecutor(ext_session=ExtensionExecSession(client=client))


def _invocation(command, *, flow_name="", node_name="", run_id="run", **inputs):
    return CommandInvocation(
        command_id=command, command_version="1.0.0",
        run_id=run_id, step_id="step", inputs=inputs,
        flow_name=flow_name, node_name=node_name,
    )


def _command_envelope(client: _FakeEndpointClient) -> dict:
    """取最后一条命令信封（跳过 status 探测）。"""
    commands = [env for env in client.envelopes if env.get("type") == "submit"]
    return commands[-1]


def _run(executor, invocation):
    executor._ext_sessions["s"] = "7"
    executor._last_session_id = "s"
    return asyncio.run(executor.execute(invocation, asyncio.Event()))


def test_invocation_carries_flow_and_node_names():
    invocation = _invocation(
        "browser.click", selector="#ok", sessionId="s",
        flow_name="小红书采集", node_name="展开正文",
    )
    assert invocation.flow_name == "小红书采集"
    assert invocation.node_name == "展开正文"
    assert invocation.run_id == "run"


def test_op_meta_flow_node_session_reach_envelope():
    """真实流程名/节点名/run_id 随命令信封下发给扩展。"""
    client = _FakeEndpointClient(_page_handler({"#ok": {"matchedCount": 1, "result": True}}))
    invocation = _invocation(
        "browser.click", selector="#ok", sessionId="s",
        flow_name="小红书采集", node_name="展开正文",
    )
    invocation.run_id = "run-42"
    result = _run(_executor(client), invocation)
    assert result.status == "success", result.error
    envelope = _command_envelope(client)
    assert envelope["opMeta"] == {
        "flow": "小红书采集", "node": "展开正文", "session": "run-42",
    }


def test_op_meta_whitelist_excludes_command_args():
    """命令参数里的 url/selector/token 不进 opMeta。"""
    client = _FakeEndpointClient(_page_handler({"#ok": {"matchedCount": 1, "result": True}}))
    invocation = _invocation(
        "browser.click", selector="#secret", sessionId="s",
        url="https://x/?token=abc", api_key="k",
        flow_name="流程", node_name="节点",
    )
    _run(_executor(client), invocation)
    op_meta = _command_envelope(client)["opMeta"]
    assert set(op_meta) <= {"flow", "node", "element", "session"}
    assert "token=abc" not in str(op_meta)
    assert "#secret" not in str(op_meta)


def test_submit_filters_op_meta_whitelist():
    """submit 层是白名单权威：即使 client.op_meta 被塞了脏字段也不透传。"""
    client = _FakeEndpointClient(_page_handler({"#ok": {"matchedCount": 1, "result": True}}))
    client.op_meta = {
        "flow": "流程", "node": "节点", "element": "元素", "session": "run",
        "url": "https://x/?token=abc", "selector": "#secret", "api_key": "k",
    }
    client.submit("page.call", {"tabId": "7"})
    op_meta = _command_envelope(client)["opMeta"]
    assert op_meta == {"flow": "流程", "node": "节点", "element": "元素", "session": "run"}


def test_op_meta_truncated_to_40():
    client = _FakeEndpointClient(_page_handler({"#ok": {"matchedCount": 1, "result": True}}))
    invocation = _invocation(
        "browser.click", selector="#ok", sessionId="s",
        flow_name="长" * 100, node_name="节点",
    )
    _run(_executor(client), invocation)
    assert len(_command_envelope(client)["opMeta"]["flow"]) == 40


def test_op_meta_cleared_after_step():
    """执行完还原 client.op_meta：下一步不借用上一步元数据。"""
    client = _FakeEndpointClient(_page_handler({"#ok": {"matchedCount": 1, "result": True}}))
    executor = _executor(client)
    first = _invocation("browser.click", selector="#ok", sessionId="s",
                        flow_name="流程甲", node_name="节点甲")
    _run(executor, first)
    assert not hasattr(client, "op_meta") or client.op_meta is None

    second = _invocation("browser.click", selector="#ok", sessionId="s")
    _run(executor, second)
    # session 恒在（run_id 始终存在），但上一步的 flow/node 不得残留。
    assert _command_envelope(client)["opMeta"] == {"session": "run"}


def test_legacy_invocation_without_meta_has_only_session():
    """旧 invocation（无 flow/node）：信封只带 session，不产生 flow/node 字段。"""
    client = _FakeEndpointClient(_page_handler({"#ok": {"matchedCount": 1, "result": True}}))
    result = _run(_executor(client), _invocation("browser.click", selector="#ok", sessionId="s"))
    assert result.status == "success", result.error
    assert _command_envelope(client)["opMeta"] == {"session": "run"}
