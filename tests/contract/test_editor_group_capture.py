"""相似元素捕获 S6.1：二样本 → 一条组描述符（ADR 0026 §N2）。

判据全部打在**真正的 RPC 入口**上：`apps/editor/api/api.py` 的 `_compose_group_capture`
是 capture 回调唯一组装组资产的地方，绕过它只测纯函数会漏掉「失败没挡住/首样本丢了」。
命中数是外部通道，用替身塞值——但错误码与 fail-closed 分支都是真跑。

负向锚点：① 去掉捕获复核的 `count < 2` ⇒ `test_single_match_rejected` 红
（编辑/保存口径对标影刀 `elementCount > 0`：命中 1 个放行、0 个才拒，单测在
`test_edit_check.py::test_group_success_is_any_match_like_yingdao`）；
② 组 doc 丢掉扩展带回的代表 path ⇒ `test_compose_group_accepts_extension_real_query_result` 红。
"""

from __future__ import annotations

import importlib.util
import json
import sys
import types
from pathlib import Path

import pytest

from rpa_core.capture_kit.group_selector import group_document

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
    pkg = types.ModuleType("editor_api_group_capture")
    pkg.__path__ = [str(API.parent)]
    sys.modules["editor_api_group_capture"] = pkg
    spec = importlib.util.spec_from_file_location("editor_api_group_capture.api", API)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def editor(monkeypatch):
    api = _load_api()
    api._CAPTURES.clear()
    monkeypatch.setattr(api, "_group_match_count", lambda css: (6, None))
    return api


def _path(tag: str, nth: int | None, *, fragment: str | None = None) -> dict:
    frag = fragment or f"{tag}.result"
    classes: list[str] = []
    used: list[str] = []
    if "result" in frag:
        classes.append("result")
        used.append("result")
    if "title" in frag:
        classes.append("title")
        used.append("title")
    return {
        "tag": tag,
        "id": None,
        "classes": classes,
        "usedClasses": used,
        "nthOfType": nth,
        "fragment": frag,
        "inCss": True,
    }


def _paths(tag_b: str = "div", nth_b: int = 3):
    return (
        [_path("html", None, fragment="html"), _path("body", None, fragment="body"),
         _path("div", 2), _path("span", None, fragment="span.title")],
        [_path("html", None, fragment="html"), _path("body", None, fragment="body"),
         _path(tag_b, nth_b), _path("span", None, fragment="span.title")],
    )


def _source_entry(api, path_a):
    key = api._capture_key("workflows/probe", "c1")
    api._CAPTURES[key] = {
        "id": "c1",
        "path": "workflows/probe",
        "captured": {
            "kind": "browser",
            "elementKind": "element",
            "selector": {"css": "div.result:nth-of-type(2) > span.title", "path": path_a},
            "verifyCount": 1,
        },
    }
    return key


def _second(path_b):
    return {
        "kind": "browser",
        "selector": {"css": "div.result:nth-of-type(3) > span.title", "path": path_b},
        "verifyCount": 1,
    }


def test_group_document_shape():
    doc = group_document("html > body > div", 6)
    assert doc["kind"] == "browser"
    assert doc["elementKind"] == "group"
    assert doc["verifyCount"] == 6
    assert doc["selector"] == {"css": "html > body > div", "candidates": []}
    assert "path" not in doc
    assert doc["metadata"] == {"captureSamples": 2}


def test_compose_group_happy(editor):
    path_a, path_b = _paths()
    _source_entry(editor, path_a)
    entry = {"path": "workflows/probe", "groupFrom": "c1"}
    doc = editor._compose_group_capture(entry, _second(path_b))
    assert doc == group_document(
        "html > body > div",
        6,
        diagnostics={"algorithm": "static-prefix", "matchedCount": 6},
        path=editor._group_path_from_paths(path_a, path_b),
    )
    assert doc["selector"]["css"] == "html > body > div"
    assert doc["selector"]["path"] is not None
    from rpa_core.capture_kit.selector_tree import compose, levels_from_path

    # 代表路径按编辑器同一套 compose 重组，必须逐字还原组 css
    assert compose(levels_from_path(doc["selector"]["path"])) == doc["selector"]["css"]


def test_compose_group_accepts_extension_real_query_result(editor, monkeypatch):
    """扩展带回真实查询成组结果时直接采用（不再用路径静态前缀重算）。"""
    path_a, _ = _paths()
    _source_entry(editor, path_a)
    seen: list[str] = []
    monkeypatch.setattr(
        editor, "_group_match_count", lambda css: seen.append(css) or (3, None)
    )
    second = {
        "kind": "browser",
        "elementKind": "group",
        "selector": {
            "css": "ul.result-list > li > a.title",
            "candidates": [],
            "path": [
                {"tag": "ul", "id": None, "classes": ["result-list"],
                 "usedClasses": ["result-list"], "nthOfType": None,
                 "fragment": "ul.result-list", "inCss": True},
                {"tag": "li", "id": None, "classes": [], "usedClasses": [],
                 "nthOfType": None, "fragment": "li", "inCss": True,
                 "compound": True},
                {"tag": "a", "id": None, "classes": ["title"],
                 "usedClasses": ["title"], "classModes": {"title": "精确"},
                 "nthOfType": None, "fragment": "a.title", "inCss": True,
                 "compound": True},
            ],
        },
        "verifyCount": 3,
        "metadata": {
            "captureSamples": 2,
            "group": {
                "algorithm": "yingdao-v2",
                "constraints": ["a.title"],
                "removed": [],
            },
        },
    }
    doc = editor._compose_group_capture({"path": "workflows/probe", "groupFrom": "c1"}, second)
    assert seen == ["ul.result-list > li > a.title"]
    assert doc["verifyCount"] == 3
    assert doc["selector"]["css"] == "ul.result-list > li > a.title"
    assert doc["selector"]["candidates"] == []
    assert [entry["tag"] for entry in doc["selector"]["path"]] == ["ul", "li", "a"]
    diag = doc["metadata"]["diagnostics"]
    assert diag["algorithm"] == "yingdao-v2"
    assert diag["constraints"] == ["a.title"]
    assert diag["matchedCount"] == 3


def test_compose_group_extension_result_too_small_rejected(editor, monkeypatch):
    """捕获复核：两个样本成组却只实测命中 1 个 → 拦截并给出诊断指向（不是「数量下限」）。"""
    path_a, _ = _paths()
    _source_entry(editor, path_a)
    monkeypatch.setattr(editor, "_group_match_count", lambda css: (1, None))
    second = {
        "kind": "browser",
        "elementKind": "group",
        "selector": {"css": "div.result > a", "candidates": []},
        "verifyCount": 2,
        "metadata": {"captureSamples": 2, "group": {"algorithm": "yingdao-v2"}},
    }
    doc = editor._compose_group_capture({"path": "workflows/probe", "groupFrom": "c1"}, second)
    assert doc["code"] == "GROUP_TOO_SMALL"
    assert "没全命中" in doc["error"] and "重新捕获" in doc["error"]


@pytest.mark.parametrize(
    ("reason", "code", "needle"),
    [
        ("not-similar", "GROUP_NOT_SIMILAR", "不像同一类"),
        ("same-element", "GROUP_NOT_SIMILAR", "同一个元素"),
        ("nested-sample", "GROUP_NOT_SIMILAR", "父子关系"),
        ("no-common-ancestor", "GROUP_NOT_SIMILAR", "共同祖先"),
        ("single-sample", "GROUP_NOT_SIMILAR", "层级有问题"),
        ("first-sample-not-found", "GROUP_SOURCE_GONE", "找不到了"),
    ],
)
def test_extension_group_failure_is_surfaced_not_masked_by_static_merge(
    editor, monkeypatch, reason, code, needle
):
    """扩展明确报 groupFailure：按原因直说，不退回静态前缀合并再盖成「只命中 1 个」。"""
    path_a, path_b = _paths()
    _source_entry(editor, path_a)
    calls: list[str] = []
    monkeypatch.setattr(
        editor, "_group_match_count", lambda css: calls.append(css) or (1, None)
    )
    second = _second(path_b)
    second["groupFailure"] = reason
    doc = editor._compose_group_capture(
        {"path": "workflows/probe", "groupFrom": "c1"}, second
    )
    assert doc["code"] == code
    assert needle in doc["error"]
    assert calls == []


def test_group_sample_for_builds_full_path(editor):
    captured = {
        "kind": "browser",
        "selector": {
            "css": "#app > a",
            "path": [
                {"tag": "html", "fragment": "html"},
                {"tag": "body", "fragment": "body"},
                {"tag": "a", "fragment": "#app"},
            ],
        },
    }
    assert editor._group_sample_for(captured) == {
        "css": "#app > a",
        "fullPath": "html > body > #app",
    }


def test_not_similar_rejected(editor):
    path_a, _ = _paths()
    _, path_b = _paths(tag_b="p")
    _source_entry(editor, path_a)
    doc = editor._compose_group_capture(
        {"path": "workflows/probe", "groupFrom": "c1"}, _second(path_b)
    )
    assert doc["code"] == "GROUP_NOT_SIMILAR"
    assert "error" in doc


def test_single_match_rejected(editor, monkeypatch):
    """降级静态合并实测绘只命中 1 个（两个样本没全中）→ 拦截并指向校验页签/页面变化。"""
    path_a, path_b = _paths()
    _source_entry(editor, path_a)
    monkeypatch.setattr(editor, "_group_match_count", lambda css: (1, None))
    doc = editor._compose_group_capture(
        {"path": "workflows/probe", "groupFrom": "c1"}, _second(path_b)
    )
    assert doc["code"] == "GROUP_TOO_SMALL"
    assert "没全命中" in doc["error"] and "重新捕获" in doc["error"]


def test_desktop_rejected(editor, monkeypatch):
    path_a, path_b = _paths()
    _source_entry(editor, path_a)
    calls = []
    monkeypatch.setattr(
        editor, "_group_match_count", lambda css: calls.append(css) or (6, None)
    )
    second = _second(path_b)
    second["kind"] = "desktop"
    doc = editor._compose_group_capture(
        {"path": "workflows/probe", "groupFrom": "c1"}, second
    )
    assert doc["code"] == "GROUP_NOT_BROWSER"
    assert calls == []


def test_source_gone_rejected(editor):
    _, path_b = _paths()
    doc = editor._compose_group_capture(
        {"path": "workflows/probe", "groupFrom": "c9"}, _second(path_b)
    )
    assert doc["code"] == "GROUP_SOURCE_GONE"


def test_recheck_only_when_css_changed(editor, monkeypatch):
    calls = []
    monkeypatch.setattr(
        editor, "_group_match_count", lambda css: calls.append(css) or (3, None)
    )
    captured = {
        "elementKind": "group",
        "selector": {"css": "div.result", "candidates": []},
        "verifyCount": 6,
    }
    assert editor._recheck_group_selector(captured, "div.result") is None
    assert calls == []
    assert captured["verifyCount"] == 6
    assert editor._recheck_group_selector(captured, "span.old") is None
    assert calls == ["div.result"]
    assert captured["verifyCount"] == 3


def test_recheck_accepts_single_match_like_yingdao(editor, monkeypatch):
    """对标影刀 ValidateResult（isSuccess = elementCount > 0）：改完命中 1 个也放行并回写。"""
    monkeypatch.setattr(editor, "_group_match_count", lambda css: (1, None))
    captured = {"elementKind": "group", "selector": {"css": "div.result"}}
    assert editor._recheck_group_selector(captured, "span.old") is None
    assert captured["verifyCount"] == 1


def test_recheck_zero_match_is_warning_not_block(editor, monkeypatch):
    """改完 0 命中只给提醒文案、不拦保存；不回写 verifyCount。"""
    monkeypatch.setattr(editor, "_group_match_count", lambda css: (0, None))
    captured = {"elementKind": "group", "selector": {"css": "div.result"}}
    warning = editor._recheck_group_selector(captured, "span.old")
    assert warning is not None and "没命中" in warning
    assert "verifyCount" not in captured


def test_recheck_channel_error_is_warning_not_block(editor, monkeypatch):
    """页面已关闭/跳走导致通道报错：同样只提醒，不拦保存。"""
    monkeypatch.setattr(
        editor, "_group_match_count", lambda css: (0, "这个组没法实测命中：扩展离线")
    )
    captured = {"elementKind": "group", "selector": {"css": "div.result"}}
    warning = editor._recheck_group_selector(captured, "span.old")
    assert warning == "这个组没法实测命中：扩展离线"
    assert "verifyCount" not in captured


class _FakeDialog:
    available = True

    def __init__(self):
        self.shown: dict = {}

    def show(self, **kwargs):
        self.shown = kwargs


def _group_workspace(api, tmp_path, monkeypatch, *, with_path: bool = False):
    import json

    monkeypatch.setattr(api, "WORKSPACE", tmp_path)
    flow = tmp_path / "workflows" / "probe" / "workflow.json"
    flow.parent.mkdir(parents=True, exist_ok=True)
    flow.write_text(
        json.dumps({
            "schema_version": "1.0",
            "id": "group.edit",
            "name": "group edit",
            "root": {"type": "sequence", "id": "root", "children": []},
        }) + "\n",
        encoding="utf-8",
    )
    path = None
    if with_path:
        path = [
            {"tag": "div", "id": None, "classes": ["result"], "usedClasses": ["result"],
             "classModes": {"result": "精确"}, "nthOfType": None,
             "fragment": "div.result", "inCss": True},
            {"tag": "a", "id": None, "classes": [], "usedClasses": [],
             "classModes": {}, "nthOfType": None, "fragment": "a",
             "inCss": True, "compound": True},
        ]
    doc = group_document("div.result > a", 5, path=path)
    doc["name"] = "titles"
    (flow.parent / "elements").mkdir(exist_ok=True)
    (flow.parent / "elements" / "titles.json").write_text(
        json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return "workflows/probe/workflow.json", flow.parent / "elements" / "titles.json"


def test_edit_element_group_uses_group_face_and_descriptor(editor, tmp_path, monkeypatch):
    """组详情弹框必须带 group 标记 + 完整描述符，不能落进无图的简式形态。"""
    path, _ = _group_workspace(editor, tmp_path, monkeypatch)
    dialog = _FakeDialog()
    monkeypatch.setattr(editor, "_new_edit_dialog", lambda: dialog)
    res = editor.edit_element(path, "titles")
    assert res["ok"] is True
    shown = dialog.shown
    assert shown["group"] is True
    assert shown["descriptor"]["elementKind"] == "group"
    assert "levels" not in shown and "nodes" not in shown
    assert shown["selector"] == "div.result > a"
    assert "相似元素组" in shown["info"]
    assert "相似元素" in shown["meta"]


def test_edit_element_group_with_path_uses_tree_levels_and_keeps_group_flag(
    editor, tmp_path, monkeypatch
):
    """带合并代表路径的组详情走层级树（与单元素同面），同时保留 group 标记与描述符。"""
    path, _ = _group_workspace(editor, tmp_path, monkeypatch, with_path=True)
    dialog = _FakeDialog()
    monkeypatch.setattr(editor, "_new_edit_dialog", lambda: dialog)
    res = editor.edit_element(path, "titles")
    assert res["ok"] is True
    shown = dialog.shown
    assert shown["group"] is True
    assert shown["descriptor"]["elementKind"] == "group"
    assert len(shown["levels"]) == 2
    assert shown["levels"][0]["classes"] == [
        {"on": True, "value": "result", "mode": "精确"},
    ]
    assert shown["levels"][1]["included"] is True
    from rpa_core.capture_kit.selector_tree import compose

    assert compose(shown["levels"]) == "div.result > a"
    assert "selector" not in shown  # 层级形态由 compose(levels) 产出，不再走可编辑文本框
    assert "相似元素组" in shown["info"]


def test_edit_element_group_save_updates_verify_count(editor, tmp_path, monkeypatch):
    """组详情改 css：实测有命中就落盘（影刀口径不设 ≥2 下限），新命中数写回 verifyCount。"""
    path, target = _group_workspace(editor, tmp_path, monkeypatch)
    dialog = _FakeDialog()
    monkeypatch.setattr(editor, "_new_edit_dialog", lambda: dialog)
    monkeypatch.setattr(editor, "_group_match_count", lambda css: (7, None))
    editor.edit_element(path, "titles")
    save = dialog.shown["on_save"]
    assert save("titles", "div.other > a", None) is None
    saved = json.loads(target.read_text(encoding="utf-8"))
    assert saved["selector"]["css"] == "div.other > a"
    assert saved["verifyCount"] == 7


def test_edit_element_group_save_accepts_single_match_like_yingdao(
    editor, tmp_path, monkeypatch
):
    """对标影刀：组选择器改到只命中 1 个也允许保存，verifyCount 同步写 1。"""
    path, target = _group_workspace(editor, tmp_path, monkeypatch)
    dialog = _FakeDialog()
    monkeypatch.setattr(editor, "_new_edit_dialog", lambda: dialog)
    monkeypatch.setattr(editor, "_group_match_count", lambda css: (1, None))
    editor.edit_element(path, "titles")
    save = dialog.shown["on_save"]
    assert save("titles", "div.other > a", None) is None
    saved = json.loads(target.read_text(encoding="utf-8"))
    assert saved["verifyCount"] == 1


def test_edit_element_group_save_zero_match_still_saves_and_warns(
    editor, tmp_path, monkeypatch
):
    """改成 0 命中（通道错或页面已离开）仍允许保存，提醒随 committed 状态交回前端。"""
    path, target = _group_workspace(editor, tmp_path, monkeypatch)
    dialog = _FakeDialog()
    monkeypatch.setattr(editor, "_new_edit_dialog", lambda: dialog)
    monkeypatch.setattr(editor, "_group_match_count", lambda css: (0, None))
    opened = editor.edit_element(path, "titles")
    save = dialog.shown["on_save"]
    assert save("renamed", "div.other > a", None) is None
    saved_path = target.parent / "renamed.json"
    assert saved_path.is_file() and not target.exists()
    saved = json.loads(saved_path.read_text(encoding="utf-8"))
    assert saved["selector"]["css"] == "div.other > a"
    # 保存成功后的提醒经 capturePoll(committed) 交给前端，不拦框关闭。
    polled = editor.capture_poll(path, opened["editId"])
    assert polled["state"] == "committed"
    assert "没命中" in polled["warning"]


def test_commit_element_group_zero_match_still_saves_with_warning(
    editor, tmp_path, monkeypatch
):
    """Web 确认框（commitElement）：0 命中/通道错照常入库，响应带 warning 不报 GROUP_INVALID。"""
    path, target = _group_workspace(editor, tmp_path, monkeypatch)
    doc = json.loads(target.read_text(encoding="utf-8"))
    entry = {
        "path": path,
        "captured": doc,
        "preview": {"name": "titles", "kind": "browser", "selector": "div.result > a"},
        "name": None,
    }
    editor._CAPTURES[("workflows/probe/workflow.json", "c-web")] = entry
    monkeypatch.setattr(
        editor, "_group_match_count", lambda css: (0, "这个组没法实测命中：扩展离线")
    )
    res = editor.commit_element(
        "workflows/probe/workflow.json", "c-web", "titles-new", "div.other > a"
    )
    assert res["ok"] is True
    assert res["warning"] == "这个组没法实测命中：扩展离线"
    saved = json.loads((target.parent / "titles-new.json").read_text(encoding="utf-8"))
    assert saved["selector"]["css"] == "div.other > a"


def test_win32_commit_zero_match_still_commits_and_warns_in_poll(
    editor, tmp_path, monkeypatch
):
    """win32 确认框：_recheck 只存提醒不拦 _do_commit，capturePoll 带 warning。"""
    path, _ = _group_workspace(editor, tmp_path, monkeypatch)
    doc = json.loads((tmp_path / "workflows" / "probe" / "elements" / "titles.json")
                     .read_text(encoding="utf-8"))
    entry = {"path": path, "captured": doc, "name": None, "preview": {"name": "titles"}}
    monkeypatch.setattr(editor, "_group_match_count", lambda css: (0, None))
    assert editor._commit_from_dialog(entry, "titles2", "div.other > a") is None
    assert entry["commitWarning"] and "没命中" in entry["commitWarning"]
    saved = json.loads(
        (tmp_path / "workflows" / "probe" / "elements" / "titles2.json").read_text(encoding="utf-8")
    )
    assert saved["selector"]["css"] == "div.other > a"

    class _Done:
        def poll(self):
            return {"state": "committed", "name": "titles2"}

    entry["controller"] = _Done()
    editor._CAPTURES[(path, "c-win")] = entry
    polled = editor.capture_poll(path, "c-win")
    assert polled["state"] == "committed"
    assert "没命中" in polled["warning"]


def test_verify_draft_reports_flashed_for_editor_to_hide_during_blink(editor, monkeypatch):
    """Web 编辑框据 flashed 决定闪完前不弹回来（盖住命中框就白校验了）。"""
    import rpa_core.capture_kit as capture_kit
    from rpa_core.capture_kit import edit_check

    monkeypatch.setattr(
        editor,
        "_edit_descriptor",
        lambda _path, _capture_id, _name: ({}, {"kind": "browser", "selector": {"css": "#q"}}),
    )
    # verify_draft 走包级导出（from rpa_core.capture_kit import check_draft），patch 包属性
    monkeypatch.setattr(
        capture_kit,
        "check_draft",
        lambda _doc, _sel, **_kw: edit_check.EditCheckResult(
            success=True, count=2, message="已找到 2 个元素"
        ),
    )
    hit = editor.verify_draft("workflows/probe", "#q")
    assert hit["ok"] is True and hit["flashed"] is True

    monkeypatch.setattr(
        capture_kit,
        "check_draft",
        lambda _doc, _sel, **_kw: edit_check.EditCheckResult(
            success=False, count=0, message="未找到元素"
        ),
    )
    miss = editor.verify_draft("workflows/probe", "#q")
    assert miss["ok"] is True and miss["flashed"] is False


def test_group_failure_reopens_first_sample_editor_with_reason(editor, monkeypatch):
    """组失败回首样本编辑框：原因进框内 note，不再靠桌面浮窗一闪而过。"""
    notices: list[tuple[str, str]] = []
    monkeypatch.setattr(editor, "_notify", lambda t, d="", **kw: notices.append((t, d)))
    reopened: list[tuple[dict, str]] = []

    class _SourceController:
        def reopen_edit_dialog(self, doc, note=""):
            reopened.append((doc, note))
            return True

    class _FailedController:
        def poll(self):
            return {"state": "failed", "reason": "这两个元素不像同一类"}

    editor._CAPTURES[("probe", "c1")] = {
        "controller": _SourceController(),
        "captured": {"kind": "browser", "selector": {"css": "div.a"}},
        "preview": {"name": "首个", "kind": "browser", "selector": "div.a"},
    }
    editor._CAPTURES[("probe", "c2")] = {
        "controller": _FailedController(),
        "groupFrom": "c1",
        "notified": False,
    }
    res = editor.capture_poll("probe", "c2")
    assert res["groupReopened"] is True
    assert "不像同一类" in reopened[0][1]
    assert reopened[0][0]["selector"]["css"] == "div.a"
    assert notices == [], "框内已回显，不该再弹桌面浮窗"


def test_group_failure_web_fallback_returns_source_preview(editor, monkeypatch):
    """非 Windows 没原生框可重开：回传首样本 preview + 原因给页面框。"""
    notices: list[tuple[str, str]] = []
    monkeypatch.setattr(editor, "_notify", lambda t, d="", **kw: notices.append((t, d)))

    class _FailedController:
        def poll(self):
            return {"state": "failed", "reason": "父子关系"}

    editor._CAPTURES[("probe", "c1")] = {
        "controller": None,
        "captured": {"kind": "browser", "selector": {"css": "div.a"}},
        "preview": {"name": "首个", "kind": "browser", "selector": "div.a"},
    }
    editor._CAPTURES[("probe", "c2")] = {
        "controller": _FailedController(), "groupFrom": "c1", "notified": False,
    }
    res = editor.capture_poll("probe", "c2")
    assert res["groupReopen"]["captureId"] == "c1"
    assert res["groupReopen"]["preview"]["name"] == "首个"
    assert res["groupReopen"]["reason"] == "父子关系"
    assert notices == []


def test_group_failure_source_gone_still_notifies(editor, monkeypatch):
    """首样本会话已丢（页面变了/超时）：无处回显，浮窗兜底仍要说原因。"""
    notices: list[tuple[str, str]] = []
    monkeypatch.setattr(editor, "_notify", lambda t, d="", **kw: notices.append((t, d)))

    class _FailedController:
        def poll(self):
            return {"state": "failed", "reason": "第一个元素找不到了"}

    editor._CAPTURES[("probe", "c2")] = {
        "controller": _FailedController(), "groupFrom": "c1", "notified": False,
    }
    res = editor.capture_poll("probe", "c2")
    assert "groupReopened" not in res and "groupReopen" not in res
    assert len(notices) == 1 and "找不到了" in notices[0][1]
