"""ADR 0026 S5：`forEachElement`（循环相似元素）在编辑器里的接线。

只验**编辑器**这一层（插节点 / 面板字段 / 保存 / 卡片摘要 / 容器语义）：
执行语义在 `tests/unit/test_for_each_element.py`，参数契约在
`tests/contract/test_get_elements.py` 与 `tests/unit/test_element_input_orchestrator.py`。

为什么必须有一条编辑器用例：控制流节点是 AST，不是 manifest 命令，
catalog 里查不到它——`main.js` 的 `CONTROL_NODES` 与 api.py 的
`_CONTROL_TEMPLATES` / `_node_fields` / `_BRANCHES_BY_TYPE` 各自维护同一份形状，
漏一处就是「点得出来但插不进」或「插进去了面板是空的」。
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
    pkg = types.ModuleType("editor_api_element_loop")
    pkg.__path__ = [str(API.parent)]
    sys.modules["editor_api_element_loop"] = pkg
    spec = importlib.util.spec_from_file_location("editor_api_element_loop.api", API)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def editor(tmp_path, monkeypatch):
    api = _load_api()
    monkeypatch.setattr(api, "WORKSPACE", tmp_path)
    monkeypatch.setattr(api, "SANDBOX", tmp_path / "_sandbox")
    api._flows.clear()
    return api


def _make_flow(api, nodes) -> str:
    rel = "workflows/probe/workflow.json"
    target = api.WORKSPACE / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    document = {
        "schema_version": "1.0",
        "id": "element.loop",
        "name": "element loop",
        "inputs": {},
        "root": {"type": "sequence", "id": "root", "children": nodes},
    }
    target.write_text(
        json.dumps(document, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    api._flows.pop(rel, None)
    return rel


def _find(nodes, node_id):
    for node in nodes:
        if node.get("id") == node_id:
            return node
        for key in ("children", "then", "else", "catch"):
            found = _find(node.get(key) or [], node_id)
            if found is not None:
                return found
    return None


def test_insert_control_node_creates_element_loop(editor):
    """面板点「循环相似元素」必须真插出一个合法节点（模板缺字段会在这里红）。"""
    rel = _make_flow(editor, [])
    result = editor.insert_control_node(rel, "forEachElement", parent_id="root")
    assert result.get("ok") is True, result
    document = json.loads((editor.WORKSPACE / rel).read_text(encoding="utf-8"))
    created_nodes = document["root"]["children"]
    assert len(created_nodes) == 1, created_nodes
    created = created_nodes[0]
    # 模板默认：item_var=el，items 空、children 空——形状要能被 Workflow 反序列化
    assert created["type"] == "forEachElement"
    assert created["item_var"] == "el"
    assert created["items"] == []
    assert created["children"] == []


def test_detail_exposes_items_with_fx_and_item_var(editor):
    """参数面板：`相似元素列表` 必须有变量入口（整格引用是主用法），循环变量名可改。"""
    rel = _make_flow(
        editor,
        [{"type": "forEachElement", "id": "fe1", "items": [], "item_var": "el", "children": []}],
    )
    detail = editor.structural_detail(rel, "fe1")
    fields = {f["key"]: f for f in detail["fields"]}
    assert set(fields) == {"items", "item_var", "start_index", "end_index"}, fields.keys()
    # ★ 引用写法是主用法：fx 必须为 True，否则用户只能手打 JSON 字面量
    assert fields["items"]["fx"] is True
    assert fields["items"]["label"] == "相似元素列表"


def test_save_accepts_whole_reference_and_compiles(editor):
    """`items` 整格引用 `{{steps.get1.outputs.elements}}` 必须能存、能编译。

    引用写法不许被当非法 JSON（规范形态 = outputs 一层）。
    """
    rel = _make_flow(
        editor,
        [
            {"type": "action", "id": "get1", "command": "browser.getElements",
             "with": {"sessionId": "s", "selector": ".title"}},
            {"type": "forEachElement", "id": "fe1", "items": [], "item_var": "el", "children": []},
        ],
    )
    saved = editor.save_structured_params(
        rel, "fe1", {
            "items": "{{steps.get1.outputs.elements}}", "item_var": "el",
            "start_index": 0, "end_index": -1,
        }
    )
    assert saved["ok"] is True, saved
    assert saved["compile"]["ok"] is True, saved["compile"]

    detail = editor.structural_detail(rel, "fe1")
    fields = {f["key"]: f for f in detail["fields"]}
    assert fields["items"]["valueText"] == "{{steps.get1.outputs.elements}}"


def test_save_rejects_shorthand_step_reference(editor):
    """简写 `{{steps.get1.elements}}` 编译期就要拒：运行期只认 outputs 一层。"""
    rel = _make_flow(
        editor,
        [
            {"type": "action", "id": "get1", "command": "browser.getElements",
             "with": {"sessionId": "s", "selector": ".title"}},
            {"type": "forEachElement", "id": "fe1", "items": [], "item_var": "el", "children": []},
        ],
    )
    saved = editor.save_structured_params(
        rel, "fe1", {
            "items": "{{steps.get1.elements}}", "item_var": "el",
            "start_index": 0, "end_index": -1,
        }
    )
    assert saved["ok"] is False or saved["compile"]["ok"] is False, saved
    text = json.dumps(saved, ensure_ascii=False)
    assert "steps.<id>.outputs.<key>" in text, saved


def test_cards_render_the_element_loop_label_and_tokens(editor):
    """卡片摘要：名称 + 可点 token（items/item_var），不是裸 JSON。"""
    rel = _make_flow(
        editor,
        [
            {"type": "action", "id": "get1", "command": "browser.getElements",
             "with": {"sessionId": "s", "selector": ".title"}},
            {"type": "forEachElement", "id": "fe1",
             "items": "{{steps.get1.outputs.elements}}", "item_var": "el", "children": []},
        ],
    )
    opened = editor.open_flow(rel)
    cards = {card["id"]: card for card in opened["cards"]}
    card = cards["fe1"]
    assert card["label"] == "循环相似元素"
    assert "依次处理" in card["summary"]
    tokens = [t for t in card["summaryTokens"] if t["kind"] == "field"]
    assert [t["field"] for t in tokens] == ["items", "item_var"]
