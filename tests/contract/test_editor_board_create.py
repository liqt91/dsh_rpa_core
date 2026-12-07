"""rpa.createBoard 的 RPC 契约：用户给中文名，id 由后端分配。

判据钉住「界面不上传 id」这件事的两个方向：RPC 签名里不能有 board_id，
传空名称必须被拒且不能落盘（否则界面少填一处就造出一块无名板）。
"""

from __future__ import annotations

import importlib.util
import inspect
import sys
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
API = ROOT / "apps" / "editor" / "api" / "api.py"


def _load_api():
    stub = types.ModuleType("ppx_py")
    stub.api_method = lambda _name: (lambda fn: fn)
    stub.BridgeError = type("BridgeError", (Exception,), {})
    sys.modules["ppx_py"] = stub
    # api 目录是多模块包（api.py + scheduler.py），必须给个假父包：
    # 直接以单文件加载会让 `from .scheduler import ...` 报「no known parent package」。
    pkg = types.ModuleType("editor_api_board_create")
    pkg.__path__ = [str(API.parent)]
    sys.modules["editor_api_board_create"] = pkg
    spec = importlib.util.spec_from_file_location("editor_api_board_create.api", API)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def editor(tmp_path, monkeypatch):
    api = _load_api()
    monkeypatch.setattr(api, "WORKSPACE", tmp_path)
    return api


def test_create_board_assigns_id_and_keeps_chinese_title(editor):
    result = editor.create_board(
        "客户台账", [{"key": "name", "label": "姓名", "type": "text"}]
    )
    assert result["ok"] is True
    assert result["board"]["id"] == "board-0001"
    assert result["board"]["title"] == "客户台账"
    assert (editor.WORKSPACE / "boards" / "board-0001.json").is_file()
    assert "board_id" not in inspect.signature(editor.create_board).parameters


def test_create_board_rejects_blank_title_without_writing(editor):
    result = editor.create_board("   ")
    assert result["ok"] is False
    assert result["code"] == "INVALID_INPUT"
    assert not (editor.WORKSPACE / "boards").exists()
