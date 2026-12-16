"""编译期降糖契约（ADR 0026 §P）。

用户态「循环相似元素」单卡 → 内存树 sequence(getElements → forEachElement)。
钉住四件事：
1. 生成的树形状与引用路径（items → steps.<gen>.outputs.elements）；
2. id 确定性与避冲突（同输入两次编译逐字一致）；
3. ref-only：元素引用只进 elementRefs，字面串只进 with；
4. children 递归（嵌套循环也展开）+ 无循环节点时零拷贝。
"""

from __future__ import annotations

from pathlib import Path

from rpa_core.compiler.desugar import desugar_workflow
from rpa_core.model.workflow import Workflow

COMMANDS = Path(__file__).resolve().parents[2] / "commands"


def _wf(root: dict) -> Workflow:
    return Workflow.model_validate({"id": "wf", "name": "wf", "root": root})


def _loop(**extra) -> dict:
    return {"type": "forEachElement", "id": "fe1", "selector": "#a h3", "children": [], **extra}


def test_desugar_shape_and_reference():
    out = desugar_workflow(_wf(_loop(item_var="el")))
    assert out.root.type == "sequence" and out.root.id == "fe1__seq"
    query, loop = out.root.children
    assert (query.id, query.command) == ("fe1__getElements", "browser.getElements")
    assert query.with_ == {"selector": "#a h3"}
    assert loop.items == "{{steps.fe1__getElements.outputs.elements}}"
    assert loop.item_var == "el"
    # 用户态节点没变
    assert _wf(_loop()).root.selector == "#a h3"


def test_desugar_ref_only():
    node = {"type": "forEachElement", "id": "fe1", "elementRefs": {"selector": "百度标题"},
            "children": []}
    query = desugar_workflow(_wf(node)).root.children[0]
    assert query.with_ == {}
    assert query.element_refs == {"selector": "百度标题"}


def test_desugar_id_deterministic():
    node = _loop(children=[{"type": "action", "id": "w1", "command": "data.log",
                            "with": {"message": "x"}}])
    a = desugar_workflow(_wf(node))
    b = desugar_workflow(_wf(node))
    assert a.model_dump(by_alias=True) == b.model_dump(by_alias=True)


def test_desugar_id_avoids_collision():
    # 原流程里已有 fe1__getElements 节点 → 生成的 id 必须换名，不能撞。
    node = {"type": "sequence", "id": "root", "children": [
        {"type": "action", "id": "fe1__getElements", "command": "data.log",
         "with": {"message": "占位"}},
        _loop(id="fe1"),
    ]}
    out = desugar_workflow(_wf(node))
    seq = next(c for c in out.root.children if c.type == "sequence")
    query = seq.children[0]
    assert query.id != "fe1__getElements"
    assert query.id.startswith("fe1__getElements")
    assert seq.children[1].items == f"{{{{steps.{query.id}.outputs.elements}}}}"


def test_desugar_recurses_into_children():
    inner = {"type": "forEachElement", "id": "inner", "selector": "#b span", "children": []}
    out = desugar_workflow(_wf(_loop(children=[inner])))
    outer_seq = out.root
    outer_loop = outer_seq.children[1]
    inner_seq = outer_loop.children[0]
    assert inner_seq.type == "sequence" and inner_seq.id == "inner__seq"
    assert inner_seq.children[0].command == "browser.getElements"


def test_desugar_no_loop_returns_same_object():
    wf = _wf({"type": "action", "id": "a1", "command": "data.log", "with": {"message": "x"}})
    assert desugar_workflow(wf) is wf


def test_desugar_in_if_and_try_branches():
    node = {"type": "sequence", "id": "root", "children": [
        {"type": "if", "id": "cond", "condition": {"op": "truthy", "left": True},
         "then": [_loop(id="inThen")], "else": [_loop(id="inElse")]},
        {"type": "try", "id": "tr", "children": [_loop(id="inTry")],
         "catch": [_loop(id="inCatch")]},
    ]}
    out = desugar_workflow(_wf(node))
    cond, tr = out.root.children
    assert cond.then[0].id == "inThen__seq"
    assert cond.otherwise[0].id == "inElse__seq"
    assert tr.children[0].id == "inTry__seq"
    assert tr.catch[0].id == "inCatch__seq"


def test_compile_sees_desugared_tree():
    """compile() 返回的 plan.workflow 是展开后的树，编排器据此运行。"""
    from rpa_core.catalog import load_catalog
    from rpa_core.compiler import WorkflowCompiler

    plan = WorkflowCompiler(load_catalog(COMMANDS)).compile(
        _wf(_loop()), {"browser.read", "browser.session"}
    )
    assert plan.workflow.root.type == "sequence"
    assert plan.workflow.root.children[0].command == "browser.getElements"
    assert "browser.read" in plan.required_capabilities
