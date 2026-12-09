"""M128 S1/S3：统一指令面 `desktop.hotkey` / `desktop.menuSelect` 落到 win32 实现。

不真拉桌面：直接调 `_execute_sync`，按键与菜单动作用替身接住，
证明「新 id 真的走到了同一段实现」，而不是只多了两份 manifest。
"""

from __future__ import annotations

from typing import Any

import pytest

from rpa_core.catalog import load_catalog
from rpa_core.executors import desktop_win32
from rpa_core.executors.desktop_win32 import Win32DesktopExecutor, _Win32Session
from rpa_core.model.command import CommandInvocation


def _invocation(command_id: str, inputs: dict[str, Any]) -> CommandInvocation:
    return CommandInvocation(
        command_id=command_id,
        command_version="1.0.0",
        run_id="m128-s1",
        step_id="step",
        inputs=inputs,
    )


@pytest.fixture
def executor():
    exe = Win32DesktopExecutor()
    exe._sessions["s1"] = _Win32Session(process_id=1, window_handle=100, elements={})
    return exe


def test_catalog_routes_unified_ids_to_auto_dispatch():
    catalog = load_catalog("commands")
    for name in ("hotkey", "menuSelect"):
        unified = catalog[f"desktop.{name}"]
        # M128 S2/S3：统一面走分派层；旧 id 已硬切出目录（旧流程编译期硬报错）
        assert unified.executor == "desktop.auto"
        assert f"desktop.win32.{name}" not in catalog


def test_unified_hotkey_hits_send_keys(executor, monkeypatch):
    seen = []
    monkeypatch.setattr(desktop_win32, "send_keys", lambda keys: seen.append(keys))
    result = executor._execute_sync(
        _invocation("desktop.hotkey", {"sessionId": "s1", "keys": "{VK_F5}"})
    )
    assert result.status == "success", result.error
    assert seen == ["{VK_F5}"]


def test_unified_menu_select_hits_menu_path(executor, monkeypatch):
    seen = []
    monkeypatch.setattr(
        Win32DesktopExecutor, "_menu_select",
        staticmethod(lambda hwnd, path: seen.append((hwnd, path))),
    )
    result = executor._execute_sync(
        _invocation("desktop.menuSelect", {"sessionId": "s1", "menuPath": ["Actions", "Increment"]})
    )
    assert result.status == "success", result.error
    assert seen == [(100, ["Actions", "Increment"])]


def test_legacy_ids_are_rejected_after_the_hard_cut(executor):
    """S3 硬切：旧 `desktop.win32.*` 在执行层也不再被认得（不静默改名）。"""
    result = executor._execute_sync(
        _invocation("desktop.win32.hotkey", {"sessionId": "s1", "keys": "{VK_F5}"})
    )
    assert result.status != "success"


def test_unified_ids_keep_session_errors(executor):
    result = executor._execute_sync(
        _invocation("desktop.hotkey", {"sessionId": "no-such", "keys": "{VK_F5}"})
    )
    assert result.status == "error"
    assert "SESSION_NOT_FOUND" in str(result.error)
