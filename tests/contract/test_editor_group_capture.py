"""相似元素捕获 S6.1：二样本 → 一条组描述符（ADR 0026 §N2）。

判据全部打在**真正的 RPC 入口**上：`apps/editor/api/api.py` 的 `_compose_group_capture`
是 capture 回调唯一组装组资产的地方，绕过它只测纯函数会漏掉「失败没挡住/首样本丢了」。
命中数是外部通道，用替身塞值——但错误码与 fail-closed 分支都是真跑。

负向锚点：① 去掉 `count < 2` ⇒ `test_single_match_rejected` 红；
② 组 doc 带上样本 path ⇒ `test_group_document_shape` 红。
"""

from __future__ import annotations

import importlib.util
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
    return {
        "tag": tag,
        "id": None,
        "classes": ["result"],
        "nthOfType": nth,
        "fragment": fragment or f"{tag}.result",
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
    assert doc == group_document("html > body > div", 6)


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
    path_a, path_b = _paths()
    _source_entry(editor, path_a)
    monkeypatch.setattr(editor, "_group_match_count", lambda css: (1, None))
    doc = editor._compose_group_capture(
        {"path": "workflows/probe", "groupFrom": "c1"}, _second(path_b)
    )
    assert doc["code"] == "GROUP_TOO_SMALL"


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


def test_recheck_rejects_single_match(editor, monkeypatch):
    monkeypatch.setattr(editor, "_group_match_count", lambda css: (1, None))
    captured = {"elementKind": "group", "selector": {"css": "div.result"}}
    error = editor._recheck_group_selector(captured, "span.old")
    assert "至少要 2 个" in error
