"""M128 S2：分派层的路由与回退规则（假后端，不占真桌面）。

钉死的是「什么时候换后端」：只有 attach 的「找不到窗口」可以换，
执行失败绝不换——否则一次真失败会变成重复点击/重复输入。
"""

from __future__ import annotations

import asyncio
from typing import Any

from rpa_core.executors.desktop_auto import AutoDesktopExecutor
from rpa_core.model.command import CommandInvocation, CommandResult
from rpa_core.model.errors import ErrorCode


def _invocation(command_id: str, inputs: dict[str, Any] | None = None) -> CommandInvocation:
    return CommandInvocation(
        command_id=command_id,
        command_version="1.0.0",
        run_id="m128-s2",
        step_id="step",
        inputs=inputs or {},
    )


class FakeBackend:
    def __init__(self, attach_result: CommandResult | None = None):
        self.calls: list[str] = []
        self._sessions: dict[str, object] = {}
        self.attach_result = attach_result or CommandResult.success(
            outputs={"sessionId": "s1"}
        )

    async def execute(self, invocation, cancellation):
        self.calls.append(invocation.command_id)
        if invocation.command_id == "desktop.attachWindow":
            if self.attach_result.status == "success":
                self._sessions["s1"] = object()
            return self.attach_result
        return CommandResult.success()


def _run(coro):
    return asyncio.run(coro)


def test_win32_only_commands_route_statically():
    uia, win32 = FakeBackend(), FakeBackend()
    auto = AutoDesktopExecutor(uia, win32)
    result = _run(auto.execute(_invocation("desktop.hotkey", {"keys": "{VK_F5}"}), None))
    assert win32.calls == ["desktop.hotkey"]
    assert uia.calls == []
    assert result.diagnostics["desktopBackend"] == "win32"


def test_attach_auto_prefers_uia_and_remembers_the_session():
    uia, win32 = FakeBackend(), FakeBackend()
    auto = AutoDesktopExecutor(uia, win32)
    result = _run(auto.execute(_invocation("desktop.attachWindow", {"title": "t"}), None))
    assert result.status == "success"
    assert result.diagnostics["desktopBackend"] == "uia"
    assert win32.calls == []
    # 后续同会话的命令必须留在同一后端
    _run(auto.execute(_invocation("desktop.click", {"sessionId": "s1"}), None))
    assert uia.calls[-1] == "desktop.click"
    assert win32.calls == []


def test_attach_falls_back_only_when_window_not_found():
    not_found = CommandResult.failure(ErrorCode.ELEMENT_NOT_FOUND, "no such window")
    uia, win32 = FakeBackend(not_found), FakeBackend()
    auto = AutoDesktopExecutor(uia, win32)
    result = _run(auto.execute(_invocation("desktop.attachWindow", {"title": "t"}), None))
    assert result.status == "success"
    assert result.diagnostics["desktopBackend"] == "win32"
    assert result.diagnostics["desktopBackendFallback"] == "uia->win32"
    # 回退建立的会话同样被记住
    _run(auto.execute(_invocation("desktop.click", {"sessionId": "s1"}), None))
    assert win32.calls[-1] == "desktop.click"
    assert "desktop.click" not in uia.calls


def test_attach_execution_failure_does_not_retry_on_the_other_backend():
    failed = CommandResult.failure(ErrorCode.EXECUTOR_FAILED, "boom")
    uia, win32 = FakeBackend(failed), FakeBackend()
    auto = AutoDesktopExecutor(uia, win32)
    result = _run(auto.execute(_invocation("desktop.attachWindow", {"title": "t"}), None))
    assert result.status == "failed" or result.status == "error"
    assert win32.calls == [], "执行失败还换后端重试了（可能重复产生外部效果）"
    assert result.diagnostics["desktopBackend"] == "uia"


def test_attach_explicit_backend_and_invalid_value():
    uia, win32 = FakeBackend(), FakeBackend()
    auto = AutoDesktopExecutor(uia, win32)
    _run(auto.execute(_invocation("desktop.attachWindow", {"backend": "win32"}), None))
    assert win32.calls == ["desktop.attachWindow"]
    assert uia.calls == []
    bad = _run(auto.execute(_invocation("desktop.attachWindow", {"backend": "bogus"}), None))
    assert "INVALID_INPUT" in str(bad.error)


def test_attach_handle_with_uia_backend_is_rejected():
    """handle 是 Win32 HWND，UIA 侧没有按句柄定位的路径。

    合并后若把 handle 递给 UIA 执行器，它会静默忽略这个键、退化成按标题枚举——
    参数消费门禁也抓不到（UIA 根本不读 handle）。必须硬失败，不做假开关。
    """
    uia, win32 = FakeBackend(), FakeBackend()
    auto = AutoDesktopExecutor(uia, win32)
    bad = _run(
        auto.execute(
            _invocation("desktop.attachWindow", {"handle": 123, "backend": "uia"}), None
        )
    )
    assert bad.status == "error"
    assert "INVALID_INPUT" in str(bad.error)
    assert uia.calls == [] and win32.calls == []


def test_attach_handle_routes_to_win32_under_auto():
    """auto + handle 只能走 Win32；UIA 拿不到句柄，不该先试一次。"""
    uia, win32 = FakeBackend(), FakeBackend()
    auto = AutoDesktopExecutor(uia, win32)
    result = _run(auto.execute(_invocation("desktop.attachWindow", {"handle": 123}), None))
    assert result.status == "success"
    assert win32.calls == ["desktop.attachWindow"]
    assert uia.calls == []


def test_unknown_session_falls_to_uia_for_the_existing_error_path():
    uia, win32 = FakeBackend(), FakeBackend()
    auto = AutoDesktopExecutor(uia, win32)
    _run(auto.execute(_invocation("desktop.click", {"sessionId": "ghost"}), None))
    assert uia.calls == ["desktop.click"]
    assert win32.calls == []


def test_omitted_session_follows_the_last_used_backend():
    """缺省会话（最近激活 > 唯一）必须跟随**最近那个后端**：回退到 Win32 建的会话，
    下一条不写 sessionId 的命令也该落在 Win32，而不是被弹回 UIA 报 SESSION_NOT_FOUND。"""
    not_found = CommandResult.failure(ErrorCode.ELEMENT_NOT_FOUND, "no such window")
    uia, win32 = FakeBackend(not_found), FakeBackend()
    auto = AutoDesktopExecutor(uia, win32)
    _run(auto.execute(_invocation("desktop.attachWindow", {"title": "t"}), None))
    _run(auto.execute(_invocation("desktop.click"), None))  # 故意不写 sessionId
    assert win32.calls[-1] == "desktop.click"
    assert "desktop.click" not in uia.calls
