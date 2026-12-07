"""waitFor 的通道错误归因（run-52 事故回归）。

事故现场：风控把页面换成「该笔记无法查看」，waitFor 等的弹层一直不出现；等待途中
bridge 端点恰好丢失，用户看到的却是「自研插件未在线」。本文件钉住两条口径：

1. 端点「暂时不可达」不等于「插件没装/没启用」，文案不许再下这个断言；
2. 等待已经开始、此前轮询成功过时，端点丢失只能算等待失败的内容层细节，
   不能让通道文案截胡「目标元素没出现」。首轮就丢端点仍报通道错误——那时
   「元素没出现」只是通道故障的假象，不能反过来误导。
"""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from rpa_core import extension_exec
from rpa_core.executors.browser import PlaywrightExecutor
from rpa_core.extension_exec import ExtensionChannelError
from rpa_core.model.command import CommandInvocation
from rpa_core.model.errors import ErrorCode

_SELECTOR = "#detail-title"
_TARGET = "08e48648"


class _FakeExt:
    """前 N 次轮询正常返回 0 命中，之后端点消失。"""

    def __init__(self, calls_before_drop: int) -> None:
        self.calls_before_drop = calls_before_drop
        self.calls = 0

    def page_call(self, *_args: Any, **_kwargs: Any) -> dict[str, Any]:
        self.calls += 1
        if self.calls > self.calls_before_drop:
            raise ExtensionChannelError(
                "TARGET_HOST_OFFLINE",
                f"目标浏览器/实例 {_TARGET!r} 的 bridge 端点暂时不可达（无对应端点）",
            )
        return {"matchedCount": 0}


def _invocation() -> CommandInvocation:
    return CommandInvocation(
        command_id="browser.waitFor",
        command_version="1",
        run_id="run-52",
        step_id="waitPost",
        inputs={},
    )


def _wait(calls_before_drop: int):
    ext = _FakeExt(calls_before_drop)

    async def run():
        executor = PlaywrightExecutor(ext_session=ext)
        return await executor._ext_wait_for(
            _invocation(),
            {"state": "visible"},
            "session-1",
            "tab-1",
            _SELECTOR,
            3.0,
            _TARGET,
            asyncio.Event(),
        )

    return asyncio.run(run())


def test_wait_for_reports_element_not_appearing_when_endpoint_drops_mid_wait() -> None:
    """此前轮询成功过 ⇒ 报内容失败，通道错误降级为 details。"""
    result = _wait(calls_before_drop=1)
    assert result.status == "error"
    assert result.error is not None
    assert result.error.code == ErrorCode.TIMEOUT
    assert "未等到目标元素" in result.error.message
    assert "插件未在线" not in result.error.message
    assert result.error.details == {
        "selector": _SELECTOR,
        "state": "visible",
        "matchedCount": 0,
        "reason": "endpoint_lost_during_wait",
        "channelCode": "TARGET_HOST_OFFLINE",
        "channelMessage": (
            "TARGET_HOST_OFFLINE: "
            f"目标浏览器/实例 {_TARGET!r} 的 bridge 端点暂时不可达（无对应端点）"
        ),
    }


def test_wait_for_keeps_channel_error_when_endpoint_missing_on_first_poll() -> None:
    """首轮就找不到端点 ⇒ 通道错误原样上抛，不伪装成「等元素超时」。"""
    with pytest.raises(ExtensionChannelError) as excinfo:
        _wait(calls_before_drop=0)
    assert excinfo.value.code == "TARGET_HOST_OFFLINE"


def test_target_host_offline_message_does_not_assert_plugin_is_offline(monkeypatch) -> None:
    client = extension_exec.ExtensionExecClient()
    monkeypatch.setattr(extension_exec, "list_extension_endpoints", lambda browser=None: [])
    with pytest.raises(ExtensionChannelError) as excinfo:
        client.submit("tabs.list", {}, timeout_seconds=1, target_host=_TARGET)
    message = str(excinfo.value)
    assert "bridge 端点暂时不可达" in message
    assert "插件未在线" not in message
    # 排查方向仍要列全，但不能把其中一种可能说成事实
    assert "扩展正在重连" in message
    assert "插件未安装/未启用" in message


def test_executor_channel_failure_message_does_not_assert_plugin_is_offline() -> None:
    executor = PlaywrightExecutor()
    result = executor._ext_channel_failure(
        ExtensionChannelError("TARGET_HOST_OFFLINE", "bridge 端点暂时不可达")
    )
    assert result.error is not None
    assert result.error.code == ErrorCode.EXECUTOR_FAILED
    assert "bridge 端点暂时不可达" in result.error.message
    assert "插件未在线" not in result.error.message
    assert result.error.details["reason"] == "target_host_offline"
