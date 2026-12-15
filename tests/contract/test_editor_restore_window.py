"""主窗兜底还原（rpa.restoreWindow）：只在主窗真被最小化时才动它。

现场（2026-12-15）：详情编辑框打开再关闭，原本最大化的编辑器被缩成普通大小——
根因是前端兜底调了 ppx 的 window.restore（pywebview restore 会把 WindowState
设成 Normal），而详情编辑根本没最小化过主窗。这里钉住守卫：
没最小化 / 拿不到句柄都 no-op；只有 IsIconic 为真才 restore。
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

    stub.api_method = lambda _name: (lambda fn: fn)
    stub.BridgeError = BridgeError
    sys.modules["ppx_py"] = stub
    pkg = types.ModuleType("editor_api_restore_window")
    pkg.__path__ = [str(API.parent)]
    sys.modules["editor_api_restore_window"] = pkg
    spec = importlib.util.spec_from_file_location("editor_api_restore_window.api", API)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class _FakeWindow:
    def __init__(self):
        self.title = "RPA Probe"
        self.calls: list[str] = []

    def minimize(self):
        self.calls.append("minimize")

    def restore(self):
        self.calls.append("restore")

    def maximize(self):
        self.calls.append("maximize")


class _FakeWin32Gui:
    def __init__(self, hwnd: int, iconic: bool):
        self.hwnd = hwnd
        self.iconic = iconic

    def FindWindow(self, _cls, _title):
        return self.hwnd

    def IsIconic(self, _hwnd):
        return self.iconic

    def IsZoomed(self, _hwnd):
        return False


@pytest.fixture
def editor(monkeypatch):
    api = _load_api()
    window = _FakeWindow()
    webview = types.ModuleType("webview")
    webview.windows = [window]
    monkeypatch.setitem(sys.modules, "webview", webview)
    monkeypatch.setitem(
        sys.modules,
        "win32gui",
        _FakeWin32Gui(hwnd=7, iconic=False),
    )
    return api, window


def test_visible_maximized_window_is_left_alone(editor):
    """详情编辑框关闭时主窗没最小化：兜底还原必须是 no-op，最大化不能被取消。"""
    api, window = editor
    res = api.restore_window()
    assert res == {"ok": True, "restored": False}
    assert window.calls == []


def test_minimized_window_is_restored(editor, monkeypatch):
    api, window = editor
    monkeypatch.setitem(sys.modules, "win32gui", _FakeWin32Gui(hwnd=7, iconic=True))
    res = api.restore_window()
    assert res == {"ok": True, "restored": True}
    assert window.calls == ["restore"]


def test_missing_window_handle_is_noop(editor, monkeypatch):
    api, window = editor
    monkeypatch.setitem(sys.modules, "win32gui", _FakeWin32Gui(hwnd=0, iconic=True))
    res = api.restore_window()
    assert res == {"ok": True, "restored": False}
    assert window.calls == []
