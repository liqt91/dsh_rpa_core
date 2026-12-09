"""剪贴板三件套（M130 S3）：读文本 / 写文本 / 清空。

## 为什么单独一个执行器而不是塞进 desktop

剪贴板不属于「某个窗口」或「某个会话」：它没有 sessionId，也不该因为桌面上没窗口就失败。
塞进 desktop 执行器会让「剪贴板操作」被迫带一个无关的会话参数（假参数），
而 `desktop.auto` 的后端分派对纯剪贴板操作毫无意义。

## 平台口径

只做 Windows（`win32clipboard`，与 `executors/base.py` 的 `mode=clipboard` 同一套 API）。
非 Windows 一律 `PLATFORM_UNSUPPORTED` —— **不写 xclip/pbcopy 的假实现**：能力位不齐时
明确报错，比「看起来能用、实际只吞不吐」好（AGENTS.md #9：跨平台是能力感知，不是行为一致）。

## 为什么要重试

`OpenClipboard` 会被占用剪贴板的其它进程挡下来（实测：某些输入法、截图工具会短暂持有）。
单次失败就报错会让流程偶发红；这里按 10 × 50ms 重试，仍失败才报错并说明是「被其它程序占用」。
剪贴板打开后必须 `CloseClipboard`，否则会把整台机器的剪贴板锁住——用上下文管理器保证。
"""

from __future__ import annotations

import asyncio
import contextlib
import sys
import time
from typing import Any

from rpa_core.model.command import (
    CommandInvocation,
    CommandResult,
    EffectKind,
    EffectRecord,
)
from rpa_core.model.errors import ErrorCode

from .base import CommandExecutor

# 供测试 monkeypatch：判平台用的是这个常量而不是直接读 sys.platform，
# 否则「非 Windows 报 PLATFORM_UNSUPPORTED」这条判据在 Windows 上永远跑不到。
SUPPORTED = sys.platform == "win32"

OPEN_RETRIES = 10
OPEN_RETRY_DELAY_SECONDS = 0.05


class ClipboardUnavailable(RuntimeError):
    """剪贴板被其它程序占用（重试耗尽）。"""


class ClipboardBackendMissing(RuntimeError):
    """平台是 Windows，但 pywin32 没装——环境问题，不是平台不支持。"""


def _backend() -> tuple[Any, Any]:
    """取 (win32clipboard, win32con)。缺 pywin32 时给一句能照着修的话，不抛裸 ImportError。"""
    try:
        import win32clipboard
        import win32con
    except ImportError as exc:
        raise ClipboardBackendMissing(f"clipboard requires pywin32: {exc}") from exc
    return win32clipboard, win32con


@contextlib.contextmanager
def _opened_clipboard() -> Any:
    win32clipboard, _ = _backend()

    last: Exception | None = None
    for _ in range(OPEN_RETRIES):
        try:
            win32clipboard.OpenClipboard()
            break
        except Exception as exc:  # noqa: BLE001 pywin32 抛的是通用 Exception
            last = exc
            time.sleep(OPEN_RETRY_DELAY_SECONDS)
    else:
        raise ClipboardUnavailable(f"clipboard is held by another process: {last}")
    try:
        yield win32clipboard
    finally:
        win32clipboard.CloseClipboard()


def _read_text() -> str:
    _, win32con = _backend()

    with _opened_clipboard() as clipboard:
        if not clipboard.IsClipboardFormatAvailable(win32con.CF_UNICODETEXT):
            # 「剪贴板里没有文本」不是错误：返回空串，让流程自己判空
            return ""
        value = clipboard.GetClipboardData(win32con.CF_UNICODETEXT)
        return str(value or "")


def _write_text(text: str) -> None:
    _, win32con = _backend()

    with _opened_clipboard() as clipboard:
        clipboard.EmptyClipboard()
        clipboard.SetClipboardText(text, win32con.CF_UNICODETEXT)


def _clear() -> None:
    with _opened_clipboard() as clipboard:
        clipboard.EmptyClipboard()


class ClipboardExecutor(CommandExecutor):
    async def execute(
        self, invocation: CommandInvocation, cancellation: Any
    ) -> CommandResult:
        if cancellation.is_set():
            return CommandResult(status="cancelled")
        command = invocation.command_id
        if command == "clipboard.getText":
            return await self._get_text(invocation)
        if command == "clipboard.setText":
            return await self._set_text(invocation)
        if command == "clipboard.clear":
            return await self._clear(invocation)
        return CommandResult.failure(
            ErrorCode.COMMAND_NOT_FOUND, f"Unsupported command: {command}"
        )

    async def _get_text(self, invocation: CommandInvocation) -> CommandResult:
        if not SUPPORTED:
            return _platform_unsupported()
        try:
            text = await asyncio.to_thread(_read_text)
        except (ClipboardUnavailable, ClipboardBackendMissing) as exc:
            return CommandResult.failure(ErrorCode.EXECUTOR_FAILED, str(exc))
        return CommandResult.success(
            outputs={"text": text},
            effects=[
                EffectRecord.committed(
                    invocation,
                    kind=EffectKind.READ,
                    resource="clipboard",
                    details={"operation": "getText", "length": len(text)},
                )
            ],
        )

    async def _set_text(self, invocation: CommandInvocation) -> CommandResult:
        if not SUPPORTED:
            return _platform_unsupported()
        text = invocation.inputs.get("text")
        if not isinstance(text, str):
            return CommandResult.failure(
                ErrorCode.INVALID_INPUT, "text must be a string"
            )
        try:
            await asyncio.to_thread(_write_text, text)
        except (ClipboardUnavailable, ClipboardBackendMissing) as exc:
            return CommandResult.failure(ErrorCode.EXECUTOR_FAILED, str(exc))
        return CommandResult.success(
            effects=[
                EffectRecord.committed(
                    invocation,
                    kind=EffectKind.UNSAFE_WRITE,
                    resource="clipboard",
                    details={"operation": "setText", "length": len(text)},
                )
            ]
        )

    async def _clear(self, invocation: CommandInvocation) -> CommandResult:
        if not SUPPORTED:
            return _platform_unsupported()
        try:
            await asyncio.to_thread(_clear)
        except (ClipboardUnavailable, ClipboardBackendMissing) as exc:
            return CommandResult.failure(ErrorCode.EXECUTOR_FAILED, str(exc))
        return CommandResult.success(
            effects=[
                EffectRecord.committed(
                    invocation,
                    kind=EffectKind.UNSAFE_WRITE,
                    resource="clipboard",
                    details={"operation": "clear"},
                )
            ]
        )


def _platform_unsupported() -> CommandResult:
    return CommandResult.failure(
        ErrorCode.PLATFORM_UNSUPPORTED,
        f"clipboard commands are Windows-only (sys.platform={sys.platform})",
    )
