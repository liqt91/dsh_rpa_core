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
    # §P 模板：item_var=el，selector 空（用户必填）、children 空——形状要能被 Workflow 反序列化
    assert created["type"] == "forEachElement"
    assert created["item_var"] == "el"
    assert created["selector"] == ""
    assert "items" not in created
    assert created["children"] == []


def test_detail_exposes_selector_with_fx_and_item_var(editor):
    """参数面板：`相似元素选择器` 必须有变量入口（字面串或整格引用），循环变量名可改。"""
    rel = _make_flow(
        editor,
        [{"type": "forEachElement", "id": "fe1", "selector": "#a h3",
          "item_var": "el", "children": []}],
    )
    detail = editor.structural_detail(rel, "fe1")
    fields = {f["key"]: f for f in detail["fields"]}
    assert set(fields) == {"selector", "item_var", "start_index", "end_index"}, fields.keys()
    # ★ 字面串 / 整格引用都支持：fx 必须为 True
    assert fields["selector"]["fx"] is True
    assert fields["selector"]["label"] == "相似元素选择器"


def test_save_accepts_selector_literal_and_compiles(editor):
    """§P：selector 字面串必须能存、能编译（编译期降糖成查询节点）。"""
    rel = _make_flow(
        editor,
        [{"type": "forEachElement", "id": "fe1", "selector": "",
          "item_var": "el", "children": []}],
    )
    saved = editor.save_structured_params(
        rel, "fe1", {
            "selector": "#content_left h3 > a", "item_var": "el",
            "start_index": 0, "end_index": -1,
        }
    )
    assert saved["ok"] is True, saved
    assert saved["compile"]["ok"] is True, saved["compile"]

    detail = editor.structural_detail(rel, "fe1")
    fields = {f["key"]: f for f in detail["fields"]}
    assert fields["selector"]["valueText"] == "#content_left h3 > a"
    # items 是内部字段，磁盘上不写
    doc = json.loads((editor.WORKSPACE / rel).read_text(encoding="utf-8"))
    assert "items" not in _find(doc["root"]["children"], "fe1")


def test_save_rejects_empty_selector(editor):
    """§P：selector 不能为空——空值保存即拒（编译期也会硬拒）。"""
    rel = _make_flow(
        editor,
        [{"type": "forEachElement", "id": "fe1", "selector": "",
          "item_var": "el", "children": []}],
    )
    saved = editor.save_structured_params(
        rel, "fe1", {
            "selector": "", "item_var": "el",
            "start_index": 0, "end_index": -1,
        }
    )
    assert saved["ok"] is False, saved
    # 报错里带 selector 字段，用户知道改哪一格
    assert "selector" in json.dumps(saved, ensure_ascii=False), saved


def test_cards_render_the_element_loop_label_and_tokens(editor):
    """卡片摘要：名称 + 可点 token（selector/item_var），不是裸 JSON。"""
    rel = _make_flow(
        editor,
        [{"type": "forEachElement", "id": "fe1", "selector": "#content_left h3 > a",
          "item_var": "el", "children": []}],
    )
    opened = editor.open_flow(rel)
    cards = {card["id"]: card for card in opened["cards"]}
    card = cards["fe1"]
    assert card["label"] == "循环相似元素"
    assert "查找相似元素" in card["summary"]
    tokens = [t for t in card["summaryTokens"] if t["kind"] == "field"]
    assert [t["field"] for t in tokens] == ["selector", "item_var"]


def test_structural_detail_returns_node_with_element_refs(editor):
    """结构节点也要回传原始 node：前端据此载入 elementRefs 渲染引用行，保存才不丢引用。"""
    rel = _make_flow(
        editor,
        [{"type": "forEachElement", "id": "fe1", "item_var": "el",
          "elementRefs": {"selector": "百度搜索结果标题"}, "children": []}],
    )
    detail = editor.structural_detail(rel, "fe1")
    assert detail["node"]["elementRefs"] == {"selector": "百度搜索结果标题"}, detail
    fields = {f["key"]: f for f in detail["fields"]}
    # 字段值只认字面 selector：引用态由前端 refBound 行显示资产名，
    # valueText 混进元素名会在解除引用后把元素名当 CSS 预填。
    assert fields["selector"]["valueText"] == ""


def test_save_structured_accepts_element_ref_selector_and_clears_literal(editor):
    """循环相似元素选元素库引用：selector 字段留空也能存，落盘 elementRefs、不写字面 selector。"""
    rel = _make_flow(
        editor,
        [{"type": "forEachElement", "id": "fe1", "selector": "",
          "item_var": "el", "children": []}],
    )
    saved = editor.save_structured_params(
        rel, "fe1", {
            "selector": "", "item_var": "el",
            "start_index": 0, "end_index": -1,
        },
        element_refs={"selector": "百度搜索结果标题"},
    )
    assert saved["ok"] is True, saved
    assert saved["compile"]["ok"] is True, saved["compile"]
    doc = json.loads((editor.WORKSPACE / rel).read_text(encoding="utf-8"))
    node = _find(doc["root"]["children"], "fe1")
    assert node["elementRefs"] == {"selector": "百度搜索结果标题"}, node
    assert "selector" not in node, node


def test_save_structured_prefers_ref_and_clears_old_literal(editor):
    """双写收口：节点原有字面 selector、这次选了元素引用 ⇒ 删掉字面值，只留 elementRefs。"""
    rel = _make_flow(
        editor,
        [{"type": "forEachElement", "id": "fe1", "selector": "#old > li",
          "item_var": "el", "children": []}],
    )
    saved = editor.save_structured_params(
        rel, "fe1", {
            "selector": "#old > li", "item_var": "el",
            "start_index": 0, "end_index": -1,
        },
        element_refs={"selector": "百度搜索结果标题"},
    )
    assert saved["ok"] is True, saved
    doc = json.loads((editor.WORKSPACE / rel).read_text(encoding="utf-8"))
    node = _find(doc["root"]["children"], "fe1")
    assert "selector" not in node, node
    assert node["elementRefs"] == {"selector": "百度搜索结果标题"}, node


def test_save_structured_unbind_ref_requires_and_keeps_literal(editor):
    """解除引用：element_refs 传空 dict 清掉 elementRefs，改读 selector 字面串。"""
    rel = _make_flow(
        editor,
        [{"type": "forEachElement", "id": "fe1", "item_var": "el",
          "elementRefs": {"selector": "百度搜索结果标题"}, "children": []}],
    )
    saved = editor.save_structured_params(
        rel, "fe1", {
            "selector": "#content_left h3 > a", "item_var": "el",
            "start_index": 0, "end_index": -1,
        },
        element_refs={},
    )
    assert saved["ok"] is True, saved
    assert saved["compile"]["ok"] is True, saved["compile"]
    doc = json.loads((editor.WORKSPACE / rel).read_text(encoding="utf-8"))
    node = _find(doc["root"]["children"], "fe1")
    assert node["selector"] == "#content_left h3 > a", node
    assert "elementRefs" not in node, node
