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

# M129：支持「免会话直取」的命令。字面量元组是参数消费门禁的审计口径
# （`_command_names` 只认 `command in ("...",)`），换成变量或集合引用门禁就看不见。
# 17 条收 sessionId 的指令全在这里；attachWindow / getWindowList 不需要会话，不能加。
DIRECT_TARGET_COMMANDS = (
    "desktop.activateWindow",
    "desktop.click",
    "desktop.closeSession",
    "desktop.drag",
    "desktop.findElement",
    "desktop.getSelectedText",
    "desktop.getText",
    "desktop.getWindowTitle",
    "desktop.hotkey",
    "desktop.input",
    "desktop.menuSelect",
    "desktop.moveWindow",
    "desktop.resizeWindow",
    "desktop.screenshot",
    "desktop.select",
    "desktop.setWindowState",
    "desktop.setWindowVisible",
)
# attachWindow 已有的窗口定位参数，直取时直接复用（不引入第二套名字）。
DIRECT_TARGET_PARAMS = (
    "title",
    "className",
    "classNameRe",
    "processId",
    "matchMode",
    "handle",
    "backend",
    "timeoutMs",
)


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
        command = invocation.command_id
        inputs = invocation.inputs
        # M129 S2：字面量元组必须**内联**——门禁的 `_command_names` 只认
        # `command in ("...",)`，引用 DIRECT_TARGET_COMMANDS 变量会让它瞎（自查不到
        # 任何命令的参数消费）。两处重复是门禁口径的硬要求，不是冗余。
        if command in (
            "desktop.activateWindow",
            "desktop.click",
            "desktop.closeSession",
            "desktop.drag",
            "desktop.findElement",
            "desktop.getSelectedText",
            "desktop.getText",
            "desktop.getWindowTitle",
            "desktop.hotkey",
            "desktop.input",
            "desktop.menuSelect",
            "desktop.moveWindow",
            "desktop.resizeWindow",
            "desktop.screenshot",
            "desktop.select",
            "desktop.setWindowState",
            "desktop.setWindowVisible",
        ):
            session = str(inputs.get("sessionId") or "").strip()
            # 每个键都逐个字面量读：参数消费门禁只认 `inputs.get("x")` 形状，
            # 字典推导 + 变量键在 AST 里是 `inputs.get(name)`，门禁会判「从未读取」。
            direct: dict[str, Any] = {}
            for name, value in (
                ("title", inputs.get("title")),
                ("className", inputs.get("className")),
                ("classNameRe", inputs.get("classNameRe")),
                ("processId", inputs.get("processId")),
                ("matchMode", inputs.get("matchMode")),
                ("handle", inputs.get("handle")),
                ("backend", inputs.get("backend")),
                ("timeoutMs", inputs.get("timeoutMs")),
            ):
                if value is not None:
                    direct[name] = value
            # 只有「定位条件」算直取来源；backend / timeoutMs 是后端与预算选择，
            # 单独给它们不构成「要定位哪个窗口」，否则会误触发直取。
            locating = {
                name: value
                for name, value in direct.items()
                if name in ("title", "className", "classNameRe", "processId", "handle")
            }
            if session and locating:
                return CommandResult.failure(
                    ErrorCode.INVALID_INPUT,
                    "sessionId and window locator are mutually exclusive; "
                    "give one target source",
                )
            if not session and locating:
                return await self._execute_direct(invocation, direct, cancellation)
        backend = self._route(command, inputs)
        result = await backend.execute(invocation, cancellation)
        result.diagnostics["desktopBackend"] = self._name_of(backend)
        self._track(invocation, backend, result)
        return result

    async def _execute_direct(
        self, invocation: CommandInvocation, locator: dict[str, Any], cancellation: Any
    ) -> CommandResult:
        """现场 attach 一个临时会话，跑完原命令再清理。

        失败**不回退**到最近激活会话——那会把操作打到别的窗口上。attach 的
        `_track` 被跳过（临时会话不写回 `_last`）；清理放 finally，失败留诊断不吞。
        """
        attach_inv = invocation.model_copy(
            update={"command_id": "desktop.attachWindow", "inputs": dict(locator)}
        )
        attached = await self._attach(attach_inv, cancellation, track=False)
        if attached.status != "success":
            attached.diagnostics["desktopDirectTarget"] = "attach-failed"
            return attached
        session_id = str((attached.outputs or {}).get("sessionId") or "")
        run_inv = invocation.model_copy(
            update={"inputs": {**invocation.inputs, "sessionId": session_id}}
        )
        result: CommandResult | None = None
        try:
            # 先 _route 再直接调：绕过 execute 顶部的直取分支，避免二次 attach。
            # _route 会从两后端的 _sessions 找到刚建的临时会话并记入 _session_backend，
            # owner 必须在它之后取（之前取到的 None 会让清理落空）。
            routed = self._route(invocation.command_id, run_inv.inputs)
            owner: CommandExecutor | None = self._session_backend.get(session_id)
            result = await routed.execute(run_inv, cancellation)
            result.diagnostics["desktopBackend"] = self._name_of(routed)
            result.diagnostics["desktopDirectTarget"] = "temporary"
            result.diagnostics["temporarySessionId"] = session_id
        finally:
            # 两层都要清：分派层的 session→backend 映射 + 后端自己的会话表。
            self._session_backend.pop(session_id, None)
            cleanup = ""
            if owner is not None and session_id in getattr(owner, "_sessions", {}):
                try:
                    owner._sessions.pop(session_id, None)
                except Exception as exc:  # noqa: BLE001 清理失败要留证据，不吞
                    cleanup = f"detach-failed: {exc}"
            if result is not None:
                if cleanup:
                    result.diagnostics["temporarySessionCleanup"] = cleanup
                else:
                    result.diagnostics["temporarySessionCleanup"] = "detached"
        return result  # type: ignore[return-value] 失败路径在 try 里已抛，不会走到这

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
        self,
        backend: CommandExecutor,
        invocation: CommandInvocation,
        cancellation: Any,
        *,
        track: bool = True,
    ) -> CommandResult:
        # 后端执行器在 attachWindow 里会把新会话设为自己的 _last_session_id；
        # 临时直取不能污染它（否则后续省略 sessionId 的命令会落到别人的窗口）。
        last_before = getattr(backend, "_last_session_id", None)
        result = await backend.execute(invocation, cancellation)
        result.diagnostics["desktopBackend"] = self._name_of(backend)
        if not track:
            if hasattr(backend, "_last_session_id"):
                backend._last_session_id = last_before
            return result
        self._track(invocation, backend, result)
        # 成功时 _track 记录后端归属；失败时也别让后端的 last 改了分派层的记忆
        return result

    async def _attach(
        self, invocation: CommandInvocation, cancellation: Any, *, track: bool = True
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
            return await self._attach_one(self.win32, invocation, cancellation, track=track)
        if requested == "uia":
            return await self._attach_one(self.uia, invocation, cancellation, track=track)

        first = await self._attach_one(self.uia, invocation, cancellation, track=track)
        # 只有「找不到」才换后端：此时没有任何外部效果。其它失败一律原样返回。
        if _error_code(first) != ErrorCode.ELEMENT_NOT_FOUND.value or self.win32 is None:
            return first
        second = await self._attach_one(self.win32, invocation, cancellation, track=track)
        second.diagnostics["desktopBackendFallback"] = "uia->win32"
        return second
