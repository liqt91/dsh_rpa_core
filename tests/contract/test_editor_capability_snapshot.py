"""capabilitySnapshot 的离线提示分级（q 实测：提示笼统导致误判）。

真机事实：Chrome 装了插件但进程没开 ⇒ online=False；Edge 开发者模式装载、
图标不可见，用户以为没装，实际 online=True。旧文案「已装插件：chrome, edge」
把两个浏览器一锅端，还不区分「没开着」与「开着没连上」。
"""

from __future__ import annotations

import importlib.util
import sys
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
API = ROOT / "apps" / "editor" / "api" / "api.py"


def _load_api():
    stub = types.ModuleType("ppx_py")

    class BridgeError(Exception):
        def __init__(self, code: str, message: str):
            super().__init__(message)
            self.code = code

    def api_method(name: str):
        def decorate(fn):
            fn.__ppx_api_method__ = name
            return fn

        return decorate

    stub.api_method = api_method
    stub.BridgeError = BridgeError
    sys.modules["ppx_py"] = stub
    pkg = types.ModuleType("editor_api_capability")
    pkg.__path__ = [str(API.parent)]
    sys.modules["editor_api_capability"] = pkg
    spec = importlib.util.spec_from_file_location("editor_api_capability.api", API)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def editor():
    return _load_api()


def _snapshot(editor, monkeypatch, browsers):
    monkeypatch.setattr(editor, "_rpa_argv", lambda: ["rpa-core"])
    monkeypatch.setattr(
        editor, "_env_status_json", lambda argv: (0, {"browsers": browsers})
    )
    monkeypatch.setattr(editor, "_session_reachable", lambda: False)
    return editor.capability_snapshot()


def test_fix_names_only_the_browser_that_needs_action(editor, monkeypatch):
    """Chrome 装了没开、Edge 没装：提示只说 Chrome，不把 Edge 算成「已装」。"""
    snap = _snapshot(editor, monkeypatch, {
        "chrome": {"installed": True, "enabled": True, "running": False, "online": False},
        "edge": {"installed": False, "enabled": False, "running": True, "online": False},
    })
    assert snap["extensionOnline"] is False
    assert "Chrome 没开着" in snap["fix"]
    assert "Edge" not in snap["fix"]


def test_fix_distinguishes_running_but_disconnected(editor, monkeypatch):
    """开着但没连上 ≠ 没开着：前者要完全退出重开（单实例会吞注入/连接）。"""
    snap = _snapshot(editor, monkeypatch, {
        "chrome": {"installed": True, "enabled": True, "running": True, "online": False},
    })
    assert "开着但插件没连上" in snap["fix"]
    assert "完全退出" in snap["fix"]


def test_fix_when_nothing_installed(editor, monkeypatch):
    snap = _snapshot(editor, monkeypatch, {
        "chrome": {"installed": False, "enabled": False, "running": False, "online": False},
    })
    assert "还没装浏览器插件" in snap["fix"]


def test_online_browser_means_no_fix(editor, monkeypatch):
    """任何一个浏览器在线就不该出现「修法」——Edge 在线时 Chrome 离线不阻塞。"""
    snap = _snapshot(editor, monkeypatch, {
        "edge": {"installed": True, "enabled": True, "running": True, "online": True},
        "chrome": {"installed": True, "enabled": True, "running": False, "online": False},
    })
    assert snap["extensionOnline"] is True
    assert snap["fix"] is None
