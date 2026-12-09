"""M130 S3：剪贴板执行器的逻辑判据（假 win32clipboard，不碰真实剪贴板）。

真读真写的回环在 `tests/commands/test_clipboard_matrix.py`（opt-in，需 pywin32 + 桌面会话）。
本文件管的是**门禁每次都要跑的那部分**：平台守卫、参数校验、占用重试、错误码。
两层的分工写在这里，是为了避免「矩阵跑不了 = 没人测」。

假后端替的是 pywin32 三个调用（Open/Empty/Set·Get），保留的语义恰恰是容易写错的那几条：
打开之后必须关闭（否则锁死整机剪贴板）、占用要重试、没文本格式时读空串不报错。
"""

from __future__ import annotations

import asyncio
import sys
from types import SimpleNamespace

import pytest

from rpa_core.executors import clipboard as clipboard_mod
from rpa_core.executors.clipboard import ClipboardExecutor
from rpa_core.model.command import CommandInvocation

CF_UNICODETEXT = 13


class FakeWin32Clipboard:
    """最小替身：只实现执行器真正用到的那几个调用，并把调用序列记下来。"""

    def __init__(self, *, open_failures: int = 0, text: str | None = "hello"):
        self.calls: list[str] = []
        self.text = text
        self._open_failures = open_failures
        self._opened = False

    def OpenClipboard(self) -> None:  # noqa: N802 pywin32 的命名
        self.calls.append("OpenClipboard")
        if self._open_failures > 0:
            self._open_failures -= 1
            raise RuntimeError("clipboard busy")
        if self._opened:
            raise RuntimeError("already open")
        self._opened = True

    def CloseClipboard(self) -> None:  # noqa: N802
        self.calls.append("CloseClipboard")
        self._opened = False

    def EmptyClipboard(self) -> None:  # noqa: N802
        self.calls.append("EmptyClipboard")
        self.text = None

    def SetClipboardText(self, value: str, fmt: int) -> None:  # noqa: N802
        self.calls.append(f"SetClipboardText:{value}:{fmt}")
        self.text = value

    def IsClipboardFormatAvailable(self, fmt: int) -> bool:  # noqa: N802
        return self.text is not None and fmt == CF_UNICODETEXT

    def GetClipboardData(self, fmt: int) -> str:  # noqa: N802
        assert fmt == CF_UNICODETEXT
        return self.text or ""


@pytest.fixture
def fake_backend(monkeypatch):
    def install(**kwargs) -> FakeWin32Clipboard:
        backend = FakeWin32Clipboard(**kwargs)
        monkeypatch.setitem(sys.modules, "win32clipboard", backend)
        monkeypatch.setitem(
            sys.modules, "win32con", SimpleNamespace(CF_UNICODETEXT=CF_UNICODETEXT)
        )
        return backend

    monkeypatch.setattr(clipboard_mod, "SUPPORTED", True)
    return install


def _invocation(command: str, inputs: dict | None = None) -> CommandInvocation:
    return CommandInvocation(
        command_id=command,
        command_version="1.0.0",
        run_id="m130-s3",
        step_id="step",
        inputs=inputs or {},
    )


def _run(command: str, inputs: dict | None = None):
    return asyncio.run(ClipboardExecutor().execute(_invocation(command, inputs), asyncio.Event()))


def test_non_windows_reports_platform_unsupported(monkeypatch):
    monkeypatch.setattr(clipboard_mod, "SUPPORTED", False)
    for command in ("clipboard.getText", "clipboard.setText", "clipboard.clear"):
        result = _run(command, {"text": "x"})
        assert result.status == "error"
        assert "PLATFORM_UNSUPPORTED" in str(result.error)


def test_set_text_empties_then_writes_and_closes(fake_backend):
    backend = fake_backend(text="old")
    result = _run("clipboard.setText", {"text": "new"})
    assert result.status == "success", result.error
    # 必须「先清空再写」：只 Set 不清，旧格式会留在剪贴板上
    assert backend.calls == [
        "OpenClipboard",
        "EmptyClipboard",
        f"SetClipboardText:new:{CF_UNICODETEXT}",
        "CloseClipboard",
    ]
    assert result.effects[0].details == {"operation": "setText", "length": 3}


def test_get_text_returns_the_current_text(fake_backend):
    backend = fake_backend(text="剪贴板内容")
    result = _run("clipboard.getText")
    assert result.status == "success", result.error
    assert result.outputs == {"text": "剪贴板内容"}
    assert backend.calls[-1] == "CloseClipboard"


def test_get_text_without_text_format_returns_empty(fake_backend):
    fake_backend(text=None)
    result = _run("clipboard.getText")
    assert result.status == "success", result.error
    assert result.outputs == {"text": ""}


def test_clear_empties_and_closes(fake_backend):
    backend = fake_backend(text="junk")
    result = _run("clipboard.clear")
    assert result.status == "success", result.error
    assert backend.calls == ["OpenClipboard", "EmptyClipboard", "CloseClipboard"]
    assert backend.text is None


def test_busy_clipboard_is_retried_then_succeeds(fake_backend):
    backend = fake_backend(open_failures=2, text="keep")
    result = _run("clipboard.getText")
    assert result.status == "success", result.error
    assert backend.calls.count("OpenClipboard") == 3


def test_busy_clipboard_that_never_opens_fails_with_reason(fake_backend):
    fake_backend(open_failures=clipboard_mod.OPEN_RETRIES)
    result = _run("clipboard.clear")
    assert result.status == "error"
    assert "EXECUTOR_FAILED" in str(result.error)
    assert "held by another process" in str(result.error)


def test_missing_pywin32_is_reported_not_swallowed(monkeypatch):
    monkeypatch.setattr(clipboard_mod, "SUPPORTED", True)
    monkeypatch.setitem(sys.modules, "win32clipboard", None)  # import 会抛 ImportError
    result = _run("clipboard.getText")
    assert result.status == "error"
    assert "pywin32" in str(result.error)


def test_non_string_text_is_rejected(fake_backend):
    backend = fake_backend(text="keep")
    result = _run("clipboard.setText", {"text": 123})
    assert result.status == "error"
    assert "INVALID_INPUT" in str(result.error)
    # 不许 str(123) 之后偷偷写进去
    assert backend.calls == []


def test_unknown_command_reports_command_not_found(fake_backend):
    fake_backend()
    result = _run("clipboard.nope")
    assert result.status == "error"
    assert "COMMAND_NOT_FOUND" in str(result.error)
