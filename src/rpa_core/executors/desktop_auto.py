"""桌面双后端分派层（M128 S2）：指令面只有 `desktop.*`，后端是实现细节。

三条规则：

1. 独有能力（hotkey / menuSelect）静态路由到 Win32；
2. `desktop.attachWindow` 由 `backend` 参数选择（auto / uia / win32，默认 auto）。
   auto 时 UIA 优先，**只有「找不到窗口」（ELEMENT_NOT_FOUND）才换 Win32 再试**——
   那一刻还没有任何外部效果，回退安全；其它错误（含执行失败）原样返回，绝不重试，
   否则一次真失败会变成重复点击 / 重复输入；
3. 会话归属记忆：attach 成功后记下 sessionId → 后端，后续命令按会话路由；
   分派层没见过的会话（例如跨进程恢复）改问两个后端谁持有。

证据：每次执行在 `result.diagnostics` 写 `desktopBackend`；发生回退时再写
`desktopBackendFallback: "uia->win32"`。
"""

from __future__ import annotations

from typing import Any

from rpa_core.model.command import CommandInvocation, CommandResult
from rpa_core.model.errors import ErrorCode

from .base import CommandExecutor

WIN32_ONLY_COMMANDS = frozenset({"desktop.hotkey", "desktop.menuSelect"})
BACKENDS = ("auto", "uia", "win32")


def _error_code(result: CommandResult) -> str:
    error = result.error
    if not error:
        return ""
    code = error.get("code") if isinstance(error, dict) else getattr(error, "code", "")
    return str(getattr(code, "value", code) or "")


class AutoDesktopExecutor(CommandExecutor):
    """按后端能力路由，不做「失败后换后端重试」。"""

    def __init__(self, uia: CommandExecutor, win32: CommandExecutor | None = None):
        self.uia = uia
        self.win32 = win32
        self._session_backend: dict[str, CommandExecutor] = {}
        self._last: CommandExecutor | None = None

    def _name_of(self, backend: CommandExecutor) -> str:
        return "win32" if backend is self.win32 else "uia"

    def _route(self, command: str, inputs: dict[str, Any]) -> CommandExecutor:
        if command in WIN32_ONLY_COMMANDS and self.win32 is not None:
            return self.win32
        session_id = str(inputs.get("sessionId") or "").strip()
        if not session_id:
            # 缺省会话语义不变：最近用过的后端优先，都没有就 UIA（由它按既有口径报错）
            return self._last or self.uia
        known = self._session_backend.get(session_id)
        if known is not None:
            return known
        holders = [
            backend
            for backend in (self.uia, self.win32)
            if backend is not None and session_id in getattr(backend, "_sessions", {})
        ]
        if len(holders) == 1:
            self._session_backend[session_id] = holders[0]
            return holders[0]
        # 两边都不认识：让 UIA 按既有口径报 SESSION_NOT_FOUND，不在这里另造错误
        return self.uia

    async def execute(
        self, invocation: CommandInvocation, cancellation: Any
    ) -> CommandResult:
        if invocation.command_id == "desktop.attachWindow":
            return await self._attach(invocation, cancellation)
        backend = self._route(invocation.command_id, invocation.inputs)
        result = await backend.execute(invocation, cancellation)
        result.diagnostics["desktopBackend"] = self._name_of(backend)
        self._track(invocation, backend, result)
        return result

    def _track(
        self, invocation: CommandInvocation, backend: CommandExecutor, result: CommandResult
    ) -> None:
        if result.status != "success":
            return
        session_id = str(invocation.inputs.get("sessionId") or "").strip()
        if not session_id:
            session_id = str((result.outputs or {}).get("sessionId") or "").strip()
        if not session_id:
            return
        if invocation.command_id == "desktop.closeSession":
            self._session_backend.pop(session_id, None)
            return
        self._session_backend[session_id] = backend
        self._last = backend

    async def _attach_one(
        self, backend: CommandExecutor, invocation: CommandInvocation, cancellation: Any
    ) -> CommandResult:
        result = await backend.execute(invocation, cancellation)
        result.diagnostics["desktopBackend"] = self._name_of(backend)
        self._track(invocation, backend, result)
        return result

    async def _attach(
        self, invocation: CommandInvocation, cancellation: Any
    ) -> CommandResult:
        requested = str(invocation.inputs.get("backend") or "auto").strip().lower()
        if requested not in BACKENDS:
            return CommandResult.failure(
                ErrorCode.INVALID_INPUT,
                f"backend must be one of {BACKENDS}",
            )
        # handle 是 Win32 HWND，UIA 侧没有按句柄定位的路径。合并后若把它递给 UIA
        # 执行器，会被静默忽略（参数消费门禁也查不出——UIA 根本不读这个键），
        # 于是「按句柄直连」变成「按标题枚举」，是典型的假开关。这里硬失败或改道。
        if invocation.inputs.get("handle") is not None:
            if requested == "uia":
                return CommandResult.failure(
                    ErrorCode.INVALID_INPUT,
                    "handle is a Win32 HWND and is not supported by backend=uia; "
                    "use backend=win32 or auto",
                )
            requested = "win32"  # auto + handle → 只能走 Win32
        if requested == "win32":
            if self.win32 is None:
                return CommandResult.failure(
                    ErrorCode.PLATFORM_UNSUPPORTED, "Win32 backend is unavailable"
                )
            return await self._attach_one(self.win32, invocation, cancellation)
        if requested == "uia":
            return await self._attach_one(self.uia, invocation, cancellation)

        first = await self._attach_one(self.uia, invocation, cancellation)
        # 只有「找不到」才换后端：此时没有任何外部效果。其它失败一律原样返回。
        if _error_code(first) != ErrorCode.ELEMENT_NOT_FOUND.value or self.win32 is None:
            return first
        second = await self._attach_one(self.win32, invocation, cancellation)
        second.diagnostics["desktopBackendFallback"] = "uia->win32"
        return second
