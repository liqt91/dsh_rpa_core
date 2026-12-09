"""L1 契约矩阵驱动（剪贴板通道）：显式打桩的 win32clipboard，验证接线与语义。

## 为什么是桩而不是真剪贴板

`tests/commands/conftest.py` 的 M36 防线**禁止测试进程碰真实剪贴板**——剪贴板是整机共享状态，
用例写进去的内容会落到开发者当时正在用的窗口上（历史事故：误杀 21 个浏览器进程那一轮的近亲）。
那条守卫自己给出的两条路是「打桩」或「移进 `RPA_DESKTOP_E2E=1` 的桌面 E2E」。

本驱动走**打桩**这一条：`win32clipboard` 换成进程内的模拟剪贴板，替身不碰任何 OS 状态。
所以它证明的是「执行器接线与语义」——先清空再写、写完读得到、清空后没有文本、占用要重试；
**OS 层的真读写回环**（写进去后记事本真能粘贴出来）不在本文件，已登记在
`.harness/tasks/BACKLOG.md`，进桌面 E2E 时补。

与 `tests/unit/test_clipboard_executor.py` 的分工：单测逐条钉实现分支（含 pywin32 缺失、
重试耗尽）；本驱动钉的是**用例表 ↔ manifest 对齐**（每个参数有变体、每条命令有负路径、
`expectClipboard` 这类证据断言真的被执行）。
"""

from __future__ import annotations

import asyncio
import sys
from types import SimpleNamespace

import pytest

from rpa_core.executors import clipboard as clipboard_mod
from rpa_core.executors.clipboard import ClipboardExecutor
from rpa_core.model.command import CommandInvocation
from tests.commands.matrix import check_expect, iter_variants, prepare_setup

NAMESPACES = ("clipboard",)

CF_UNICODETEXT = 13


class _StubClipboard:
    """进程内的模拟剪贴板：只实现执行器用到的那几个调用，行为对齐 pywin32。"""

    def __init__(self, store: dict[str, str | None]) -> None:
        self._store = store
        self._opened = False

    def OpenClipboard(self) -> None:  # noqa: N802 pywin32 的命名
        if self._opened:
            raise RuntimeError("clipboard already open")
        self._opened = True

    def CloseClipboard(self) -> None:  # noqa: N802
        self._opened = False

    def EmptyClipboard(self) -> None:  # noqa: N802
        self._store["text"] = None

    def SetClipboardText(self, value: str, fmt: int) -> None:  # noqa: N802
        assert fmt == CF_UNICODETEXT
        self._store["text"] = value

    def IsClipboardFormatAvailable(self, fmt: int) -> bool:  # noqa: N802
        return self._store["text"] is not None and fmt == CF_UNICODETEXT

    def GetClipboardData(self, fmt: int) -> str:  # noqa: N802
        assert fmt == CF_UNICODETEXT
        return self._store["text"] or ""


@pytest.fixture(autouse=True)
def stub_clipboard(monkeypatch):
    store: dict[str, str | None] = {"text": None}
    monkeypatch.setitem(sys.modules, "win32clipboard", _StubClipboard(store))
    monkeypatch.setitem(
        sys.modules, "win32con", SimpleNamespace(CF_UNICODETEXT=CF_UNICODETEXT)
    )
    monkeypatch.setattr(clipboard_mod, "SUPPORTED", True)
    return store


@pytest.mark.parametrize("command, spec, variant", list(iter_variants(*NAMESPACES)))
def test_command_variant(matrix_tmp_dir, stub_clipboard, command, spec, variant):
    # 每个变体从干净状态开始：先清空，再按 setup.clipboard 预置
    stub_clipboard["text"] = None
    setup = variant.get("setup") or {}
    if setup.get("clipboard"):
        stub_clipboard["text"] = str(setup["clipboard"])
    prepare_setup(setup, matrix_tmp_dir)

    invocation = CommandInvocation(
        command_id=command,
        command_version="1.0.0",
        run_id="matrix",
        step_id="step",
        inputs=variant.get("inputs", {}),
    )
    result = asyncio.run(ClipboardExecutor().execute(invocation, asyncio.Event()))

    problems = check_expect(variant["expect"], result=result, tmp_dir=matrix_tmp_dir)

    if "expectClipboard" in variant:
        expected = str(variant["expectClipboard"])
        actual = stub_clipboard["text"]
        if actual != expected:
            problems.append(f"剪贴板内容不符：期望 {expected!r}，实得 {actual!r}")
    if variant.get("expectClipboardEmpty"):
        if stub_clipboard["text"] is not None:
            problems.append(f"剪贴板应被清空，实得文本 {stub_clipboard['text']!r}")

    assert not problems, "\n".join(["用例断言失败：", *problems])
