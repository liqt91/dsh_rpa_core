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
    def __init__(
        self,
        attach_result: CommandResult | None = None,
        *,
        attach_session: str = "s1",
        execute_result: CommandResult | None = None,
    ):
        self.calls: list[str] = []
        self._sessions: dict[str, object] = {}
        self._last_session_id: str | None = None
        self.attach_result = attach_result or CommandResult.success(
            outputs={"sessionId": attach_session}
        )
        self.attach_session = attach_session
        self.execute_result = execute_result or CommandResult.success()

    async def execute(self, invocation, cancellation):
        self.calls.append(invocation.command_id)
        if invocation.command_id == "desktop.attachWindow":
            if self.attach_result.status == "success":
                self._sessions[self.attach_session] = object()
                # 真后端会把新会话设为最近激活；临时直取的分派层必须恢复它
                self._last_session_id = self.attach_session
            return self.attach_result
        return self.execute_result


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


# ---- M129 S1：免会话直取 ---------------------------------------------------
# 四类路径 + 临时会话不污染会话表。假后端不占真桌面，断言的是「哪条路径被调用、
# 会话表/最近激活前后是否一致」，不假装真的点了窗口。

def test_direct_target_attaches_then_cleans_the_temporary_session():
    """无 sessionId + 有定位条件 → 现场 attach → 原命令复用同会话 → 用完清干净。"""
    uia, win32 = FakeBackend(), FakeBackend()
    auto = AutoDesktopExecutor(uia, win32)
    before_sessions = dict(uia._sessions)
    before_last = uia._last_session_id
    result = _run(
        auto.execute(
            _invocation("desktop.click", {"title": "MyWindow", "elementId": "e1"}), None
        )
    )
    assert result.status == "success"
    assert result.diagnostics["desktopDirectTarget"] == "temporary"
    assert result.diagnostics["temporarySessionCleanup"] == "detached"
    # 先 attach、再 click；两后端只用了 UIA
    assert uia.calls == ["desktop.attachWindow", "desktop.click"]
    assert win32.calls == []
    # 会话表与最近激活逐项回到原样
    assert uia._sessions == before_sessions
    assert uia._last_session_id == before_last
    assert auto._session_backend == {}
    assert auto._last is None


def test_direct_target_does_not_fall_back_to_last_session_on_failure():
    """直取失败绝不能回退到最近激活会话——那会把操作打到别的窗口上。"""
    not_found = CommandResult.failure(ErrorCode.ELEMENT_NOT_FOUND, "no such window")
    uia, win32 = FakeBackend(), FakeBackend()
    auto = AutoDesktopExecutor(uia, win32)
    # 先建一个正常会话，确认「最近激活」存在（auto 下 UIA 先试、失败会回退 Win32，
    # 所以这里不绑具体后端——那个归属由 M128 的回退用例钉）。
    _run(auto.execute(_invocation("desktop.attachWindow", {"title": "Other"}), None))
    assert auto._last is not None
    # 再把两后端都切成「找不到」——只让 UIA 失败会触发 M128 的合法回退，
    # 那就不是「直取失败」而是「回退后成功」了。
    for backend in (uia, win32):
        backend.attach_result = not_found
    result = _run(
        auto.execute(
            _invocation("desktop.click", {"title": "Missing", "elementId": "e1"}), None
        )
    )
    assert result.status == "error"
    assert "ELEMENT_NOT_FOUND" in str(result.error)
    assert result.diagnostics["desktopDirectTarget"] == "attach-failed"
    # 原会话还在，且 click 没有被执行
    assert uia.calls.count("desktop.click") == 0
    assert "s1" in uia._sessions


def test_direct_target_rejects_both_target_sources():
    """sessionId + 定位条件并存 → INVALID_INPUT，防止两个目标来源打架。"""
    uia, win32 = FakeBackend(), FakeBackend()
    auto = AutoDesktopExecutor(uia, win32)
    result = _run(
        auto.execute(
            _invocation(
                "desktop.click", {"sessionId": "s1", "title": "W", "elementId": "e1"}
            ),
            None,
        )
    )
    assert result.status == "error"
    assert "INVALID_INPUT" in str(result.error)
    assert uia.calls == [] and win32.calls == []


def test_direct_target_ignores_timeout_only_inputs():
    """只给 backend/timeoutMs 不算「指定窗口」，不能误触发直取。"""
    uia, win32 = FakeBackend(), FakeBackend()
    auto = AutoDesktopExecutor(uia, win32)
    result = _run(
        auto.execute(
            _invocation(
                "desktop.click", {"backend": "win32", "timeoutMs": 2000, "elementId": "e1"}
            ),
            None,
        )
    )
    assert result.status == "success"
    assert "desktop.attachWindow" not in uia.calls + win32.calls
    assert "desktopDirectTarget" not in result.diagnostics
