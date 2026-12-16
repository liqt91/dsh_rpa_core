"""捕获后交互对齐影刀：编辑快照（carry）与保存并继续/重捕的状态面。

判据打在 ``apps/editor/api/api.py`` 的真入口：
- ``start_capture(carry=...)`` 存快照并把它作为新编辑框的预填名；
- ``capture_poll`` 把 ``edited``（similar/recapture）与 ``continue``（committed）透传；
- ``recapture_element(carry=...)`` 转发快照而不是丢弃。
"""

from __future__ import annotations

import importlib.util
import json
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
        seen["start"] = {"path": path, "name": name, "carry": carry, "replace": kw.get("replace")}
        return {"ok": True}

    monkeypatch.setattr(editor, "start_capture", _fake_start)
    snap = {"name": "搜索标题", "selector": "ul > li > a"}
    res = editor.recapture_element("probe.json", "c1", carry=snap)
    assert res["ok"] is True
    assert seen["cancel"] == ("probe.json", "c1")
    assert seen["start"] == {
        "path": "probe.json", "name": None, "carry": snap, "replace": None,
    }


# ---- 详情编辑（元素属性）里的重新捕获：替换已有资产而不是新建撞名 ----------


class _DetailDialog:
    available = True

    def __init__(self, snapshot):
        self.shown: dict = {}
        self.dismissed = 0
        self._snapshot = snapshot

    def show(self, **kwargs):
        self.shown = kwargs

    def dismiss(self):
        self.dismissed += 1

    def edited_snapshot(self):
        return self._snapshot


class _StartController:
    def __init__(self, **_kwargs):
        pass

    def start(self):
        return {"ok": True, "offline": False}

    def poll(self):
        return {"state": "pending"}

    def cancel(self):
        pass


def _detail_workspace(editor, tmp_path, monkeypatch):
    import json

    flow = tmp_path / "workflow.json"
    flow.write_text(
        json.dumps({
            "schema_version": "1.0",
            "id": "w",
            "name": "w",
            "root": {
                "type": "sequence",
                "id": "root",
                "children": [{
                    "id": "n1",
                    "type": "action",
                    "command": "browser.click",
                    "with": {},
                    "elementRefs": {"selector": "搜索框"},
                }],
            },
        }, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    ed = tmp_path / "elements"
    ed.mkdir(exist_ok=True)
    doc = {
        "name": "搜索框",
        "kind": "browser",
        "selector": {"css": "#q"},
        "verifyCount": 1,
        "group": "g1",
    }
    (ed / "搜索框.json").write_text(
        json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    monkeypatch.setattr(editor, "WORKSPACE", tmp_path)
    monkeypatch.setattr(editor, "_flow_path", lambda _path: flow)
    monkeypatch.setattr(editor, "_elements_dir", lambda _path: ed)
    monkeypatch.setattr(editor, "capability_snapshot", lambda: {
        "runtime": True, "extensionOnline": True, "browsers": {}, "fix": None,
    })
    monkeypatch.setattr(editor, "_scan_missing", lambda _path: [])
    monkeypatch.setattr(editor, "_new_float", lambda: None)
    monkeypatch.setattr(editor, "CaptureController", _StartController)
    return flow, ed


def test_edit_element_detail_recapture_hands_snapshot(editor, tmp_path, monkeypatch):
    """详情框点「重新捕获」：收框（不按取消处理）并把编辑快照交给轮询面。"""
    _detail_workspace(editor, tmp_path, monkeypatch)
    snap = {"name": "搜索框2", "selector": "", "editState": None}
    dialog = _DetailDialog(snap)
    monkeypatch.setattr(editor, "_new_edit_dialog", lambda: dialog)
    res = editor.edit_element("probe.json", "搜索框")
    assert res["ok"] is True
    assert dialog.shown["on_recapture"] is not None
    dialog.shown["on_recapture"]()
    assert dialog.dismissed == 1
    polled = editor.capture_poll("probe.json", res["editId"])
    assert polled["state"] == "recapture" and polled["edited"] == snap


def test_edit_recapture_same_name_replaces_asset_and_keeps_group(
    editor, tmp_path, monkeypatch
):
    """详情重捕沿用原名提交：覆盖原资产（不撞 NAME_TAKEN），分组归属保留。"""
    flow, ed = _detail_workspace(editor, tmp_path, monkeypatch)
    dialog = _DetailDialog({"name": "搜索框", "selector": "", "editState": None})
    monkeypatch.setattr(editor, "_new_edit_dialog", lambda: dialog)
    res = editor.edit_element("probe.json", "搜索框")
    dialog.shown["on_recapture"]()

    snap = {"name": "搜索框", "selector": "", "editState": None}
    start = editor.recapture_element("probe.json", res["editId"], carry=snap)
    assert start["ok"] is True
    entry = editor._CAPTURES[("probe.json", start["captureId"])]
    assert entry["replace"] == "搜索框"
    editor._hold_captured(entry, {
        "kind": "browser", "selector": {"css": "#q2"}, "verifyCount": 1,
    })
    assert entry["preview"]["name"] == "搜索框"
    assert editor.element_validate(
        "probe.json", "搜索框", "#q2", capture_id=start["captureId"]
    )["ok"] is True
    commit = editor.commit_element("probe.json", start["captureId"], "搜索框")
    assert commit["ok"] is True, commit
    saved = json.loads((ed / "搜索框.json").read_text(encoding="utf-8"))
    assert saved["selector"]["css"] == "#q2"
    assert saved["group"] == "g1"
    assert not (ed / "搜索框2.json").exists()


def test_edit_recapture_renamed_commit_moves_old_asset_and_rewrites_refs(
    editor, tmp_path, monkeypatch
):
    """详情重捕时改了名：提交按 replace 搬走旧资产文件并联动 elementRefs。"""
    import json

    flow, ed = _detail_workspace(editor, tmp_path, monkeypatch)
    dialog = _DetailDialog({"name": "登录框", "selector": "", "editState": None})
    monkeypatch.setattr(editor, "_new_edit_dialog", lambda: dialog)
    res = editor.edit_element("probe.json", "搜索框")
    dialog.shown["on_recapture"]()

    snap = {"name": "登录框", "selector": "", "editState": None}
    start = editor.recapture_element("probe.json", res["editId"], carry=snap)
    assert start["ok"] is True
    entry = editor._CAPTURES[("probe.json", start["captureId"])]
    editor._hold_captured(entry, {
        "kind": "browser", "selector": {"css": "#q2"}, "verifyCount": 1,
    })
    assert entry["preview"]["name"] == "登录框"
    # 旧名允许被替换（不是撞名），新名仍要过静态重名校验
    assert editor.element_validate(
        "probe.json", "搜索框", "#q2", capture_id=start["captureId"]
    )["ok"] is True
    assert editor.element_validate(
        "probe.json", "登录框", "#q2", capture_id=start["captureId"]
    )["ok"] is True
    commit = editor.commit_element("probe.json", start["captureId"], "登录框")
    assert commit["ok"] is True, commit
    assert not (ed / "搜索框.json").exists()
    saved = json.loads((ed / "登录框.json").read_text(encoding="utf-8"))
    assert saved["name"] == "登录框"
    assert saved["selector"]["css"] == "#q2"
    assert saved["group"] == "g1"
    flow_doc = json.loads(flow.read_text(encoding="utf-8"))
    node = flow_doc["root"]["children"][0]
    assert node["elementRefs"]["selector"] == "登录框"
