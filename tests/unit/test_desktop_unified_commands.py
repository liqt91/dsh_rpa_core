"""M128 S1：统一指令面 `desktop.hotkey` / `desktop.menuSelect` 与 win32 旧 id 同实现。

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
        legacy = catalog[f"desktop.win32.{name}"]
        # M128 S2：统一面走分派层；实现 handler 不变，由分派层静态路由到 Win32
        assert unified.executor == "desktop.auto"
        assert unified.implementation == legacy.implementation


def test_unified_hotkey_hits_the_same_send_keys(executor, monkeypatch):
    seen = []
    monkeypatch.setattr(desktop_win32, "send_keys", lambda keys: seen.append(keys))
    for command_id in ("desktop.hotkey", "desktop.win32.hotkey"):
        result = executor._execute_sync(
            _invocation(command_id, {"sessionId": "s1", "keys": "{VK_F5}"})
        )
        assert result.status == "success", result.error
    assert seen == ["{VK_F5}", "{VK_F5}"]


def test_unified_menu_select_hits_the_same_menu_path(executor, monkeypatch):
    seen = []
    monkeypatch.setattr(
        Win32DesktopExecutor, "_menu_select",
        staticmethod(lambda hwnd, path: seen.append((hwnd, path))),
    )
    for command_id in ("desktop.menuSelect", "desktop.win32.menuSelect"):
        result = executor._execute_sync(
            _invocation(command_id, {"sessionId": "s1", "menuPath": ["Actions", "Increment"]})
        )
        assert result.status == "success", result.error
    assert seen == [(100, ["Actions", "Increment"])] * 2


def test_unified_ids_keep_session_errors(executor):
    result = executor._execute_sync(
        _invocation("desktop.hotkey", {"sessionId": "no-such", "keys": "{VK_F5}"})
    )
    assert result.status == "error"
    assert "SESSION_NOT_FOUND" in str(result.error)
