"""字段配置 / 视图 RPC 契约（M118-S4）。

判据钉住两件事：
1. RPC 签名与前端调用一一对应（``active_view`` 不能偷改成 ``activeView``）；
2. 视图改动只改「看法」，不改 rows；字段与视图都共用 revision，冲突不写盘。
"""

from __future__ import annotations

import importlib.util
import inspect
import sys
import types
from pathlib import Path

import pytest

from rpa_core.workers import board_store

ROOT = Path(__file__).resolve().parents[2]
API = ROOT / "apps" / "editor" / "api" / "api.py"


def _load_api():
    stub = types.ModuleType("ppx_py")
    stub.api_method = lambda _name: (lambda fn: fn)
    stub.BridgeError = type("BridgeError", (Exception,), {})
    sys.modules["ppx_py"] = stub
    # api 目录是多模块包（api.py + scheduler.py），必须给个假父包：
    # 直接以单文件加载会让 `from .scheduler import ...` 报「no known parent package」。
    pkg = types.ModuleType("editor_api_board_schema")
    pkg.__path__ = [str(API.parent)]
    sys.modules["editor_api_board_schema"] = pkg
    spec = importlib.util.spec_from_file_location("editor_api_board_schema.api", API)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def editor(tmp_path, monkeypatch):
    api = _load_api()
    monkeypatch.setattr(api, "WORKSPACE", tmp_path)
    return api


def test_rpc_signatures_match_frontend(editor):
    schema = inspect.signature(editor.save_board_schema).parameters
    view = inspect.signature(editor.save_board_view).parameters
    assert set(schema) == {"board_id", "columns", "base_revision"}
    assert set(view) == {"board_id", "views", "active_view", "base_revision"}


def test_save_board_schema_roundtrip(editor):
    created = editor.create_board("台账", [{"key": "name", "type": "text"}])
    board_id = created["board"]["id"]
    columns = [
        {"key": "name", "label": "姓名", "type": "text"},
        {"key": "stage", "label": "阶段", "type": "select", "options": ["新", "完成"]},
    ]
    result = editor.save_board_schema(board_id, columns, 0)
    assert result["ok"] is True
    assert result["revision"] == 1
    obj = board_store.load_board(editor.WORKSPACE, board_id)
    assert obj["columns"][1]["options"] == ["新", "完成"]


def test_save_board_schema_conflict_is_reported(editor):
    created = editor.create_board("台账", [{"key": "name", "type": "text"}])
    board_id = created["board"]["id"]
    board_store.append_row(editor.WORKSPACE, board_id, {"name": "张三"})
    path = editor.WORKSPACE / "boards" / f"{board_id}.json"
    before = path.read_bytes()
    result = editor.save_board_schema(board_id, [{"key": "name", "type": "text"}], 0)
    assert result["ok"] is False
    assert result["code"] == "BOARD_CONFLICT"
    assert result["expected"] == 0 and result["actual"] == 1
    assert path.read_bytes() == before


def test_save_board_view_changes_view_only(editor):
    created = editor.create_board("台账", [{"key": "name", "type": "text"}])
    board_id = created["board"]["id"]
    board_store.append_row(editor.WORKSPACE, board_id, {"name": "张三"})
    view = {
        "id": "zhang",
        "name": "张三",
        "filter": "张",
        "groupBy": None,
        "hidden": [],
        "sort": [],
    }
    result = editor.save_board_view(board_id, [board_store.default_view(), view], "zhang", 1)
    assert result["ok"] is True
    assert result["revision"] == 2
    obj = board_store.load_board(editor.WORKSPACE, board_id)
    assert obj["activeView"] == "zhang"
    assert [row["name"] for row in obj["rows"]] == ["张三"]


def test_save_board_view_rejects_unknown_group_by(editor):
    created = editor.create_board("台账", [{"key": "name", "type": "text"}])
    board_id = created["board"]["id"]
    bad = {"id": "bad", "name": "坏视图", "groupBy": "没有这列", "hidden": [], "sort": []}
    result = editor.save_board_view(board_id, [bad], "bad", 0)
    assert result["ok"] is False
    assert result["code"] == "INVALID_INPUT"
    assert "unknown column" in result["error"]
