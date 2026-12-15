"""捕获后交互对齐影刀：编辑快照（carry）与保存并继续/重捕的状态面。

判据打在 ``apps/editor/api/api.py`` 的真入口：
- ``start_capture(carry=...)`` 存快照并把它作为新编辑框的预填名；
- ``capture_poll`` 把 ``edited``（similar/recapture）与 ``continue``（committed）透传；
- ``recapture_element(carry=...)`` 转发快照而不是丢弃。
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
    pkg = types.ModuleType("editor_api_capture_carry")
    pkg.__path__ = [str(API.parent)]
    sys.modules["editor_api_capture_carry"] = pkg
    spec = importlib.util.spec_from_file_location("editor_api_capture_carry.api", API)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def editor():
    api = _load_api()
    api._CAPTURES.clear()
    return api


class _Ctl:
    def __init__(self, state=None):
        self.state = state or {"state": "pending"}

    def poll(self):
        return self.state

    def cancel(self):
        pass


def test_start_capture_carry_prefills_edited_name(editor, monkeypatch, tmp_path):
    class _Controller:
        def __init__(self, **kwargs):
            self.kwargs = kwargs

        def start(self):
            return {"ok": True, "offline": False}

        def poll(self):
            return {"state": "pending"}

        def cancel(self):
            pass

    monkeypatch.setattr(editor, "capability_snapshot", lambda: {
        "runtime": True, "extensionOnline": True, "browsers": {}, "fix": None,
    })
    monkeypatch.setattr(editor, "_scan_missing", lambda path: [])
    monkeypatch.setattr(editor, "_flow_path", lambda path: tmp_path / "workflow.json")
    monkeypatch.setattr(editor, "_elements_dir", lambda path: tmp_path / "elements")
    monkeypatch.setattr(editor, "CaptureController", _Controller)
    monkeypatch.setattr(editor, "_new_float", lambda: None)

    res = editor.start_capture(
        "probe.json", carry={"name": "搜索标题", "selector": "ul > li > a"}
    )
    assert res["ok"] is True, res
    entry = editor._CAPTURES[("probe.json", res["captureId"])]
    assert entry["carry"]["name"] == "搜索标题"
    editor._hold_captured(entry, {
        "kind": "browser", "selector": {"css": "div"}, "verifyCount": 1,
    })
    assert entry["preview"]["name"] == "搜索标题"


def test_capture_poll_passes_edited_snapshot_and_continue(editor):
    path = "probe.json"
    snap = {"name": "搜索标题", "selector": "ul > li > a", "editState": None}
    editor._CAPTURES[(path, "c1")] = {
        "controller": _Ctl({"state": "similar", "edited": snap}),
        "notified": False,
    }
    res = editor.capture_poll(path, "c1")
    assert res["state"] == "similar" and res["groupFrom"] == "c1"
    assert res["edited"] == snap

    editor._CAPTURES[(path, "c2")] = {
        "controller": _Ctl({"state": "recapture", "edited": snap}),
        "notified": False,
    }
    res = editor.capture_poll(path, "c2")
    assert res["state"] == "recapture" and res["edited"] == snap
    assert (path, "c2") in editor._CAPTURES

    editor._CAPTURES[(path, "c3")] = {
        "controller": _Ctl({"state": "committed", "name": "搜索标题", "continue": True}),
        "notified": False,
    }
    res = editor.capture_poll(path, "c3")
    assert res["state"] == "committed" and res["name"] == "搜索标题"
    assert res["continue"] is True
    assert (path, "c3") not in editor._CAPTURES


def test_recapture_element_forwards_carry(editor, monkeypatch):
    seen: dict = {}
    monkeypatch.setattr(
        editor, "cancel_capture",
        lambda path, capture_id: seen.setdefault("cancel", (path, capture_id)),
    )
    def _fake_start(path, name=None, carry=None, **kw):
        seen["start"] = {"path": path, "name": name, "carry": carry}
        return {"ok": True}

    monkeypatch.setattr(editor, "start_capture", _fake_start)
    snap = {"name": "搜索标题", "selector": "ul > li > a"}
    res = editor.recapture_element("probe.json", "c1", carry=snap)
    assert res["ok"] is True
    assert seen["cancel"] == ("probe.json", "c1")
    assert seen["start"] == {"path": "probe.json", "name": None, "carry": snap}
