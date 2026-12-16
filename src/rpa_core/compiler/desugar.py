"""编译期降糖：把「循环相似元素」单卡展开成查询 + 遍历两节点（ADR 0026 §P）。

用户配置的是**一张**带 ``selector`` 的 ``forEachElement`` 节点，对标影刀
``web.element.foreach_element``「选选择器 → 进循环查命中集逐项给 loop_item」。
编排器不能 import executors（COM 初始化会阻断 GUI），所以 DOM 查询必须由
``ActionNode`` 落到执行器——降糖就是这层翻译，**只在内存里做，不落盘**：

    用户态：  forEachElement { selector, item_var, children }
    编译后：  sequence {
                action  browser.getElements { selector } → 输出 elements/count
                forEachElement { items: "{{steps.<gen>.outputs.elements}}", ... }
              }

编排器 / 运行时拿到的是展开后的树，原有遍历逻辑一行不用改。用户磁盘上的
workflow.json 仍是单卡形态；编辑器展示、别名/元素引用对账也都按单卡口径。

★ 生成的 id 必须**确定性**：同一份 workflow 编译两次要得到完全相同的树，否则
checkpoint 的步骤 id、引用路径都会漂移。这里用「原节点 id + 固定后缀」，并在
全树收集已有 id 后避冲突（后缀递增）。
"""

from __future__ import annotations

from rpa_core.model.workflow import (
    ActionNode,
    ForEachElementNode,
    IfNode,
    SequenceNode,
    TryNode,
    Workflow,
    WorkflowNode,
)

_QUERY_COMMAND = "browser.getElements"
_SUFFIX = "__getElements"
_SEQ_SUFFIX = "__seq"


def _collect_ids(node: WorkflowNode, out: set[str]) -> None:
    out.add(node.id)
    if isinstance(node, SequenceNode | ForEachElementNode):
        for child in node.children:
            _collect_ids(child, out)
    elif isinstance(node, IfNode):
        for child in node.then + node.otherwise:
            _collect_ids(child, out)
    elif isinstance(node, TryNode):
        for child in node.children + node.catch:
            _collect_ids(child, out)
    else:
        # ForEach / ForRange / While 都是 children；其它节点无子节点
        children = getattr(node, "children", None)
        for child in children or ():
            _collect_ids(child, out)


class _Desugar:
    def __init__(self, root: WorkflowNode) -> None:
        self.used: set[str] = set()
        _collect_ids(root, self.used)

    def _fresh(self, base: str) -> str:
        if base not in self.used:
            self.used.add(base)
            return base
        i = 2
        while f"{base}_{i}" in self.used:
            i += 1
        fresh = f"{base}_{i}"
        self.used.add(fresh)
        return fresh

    def node(self, node: WorkflowNode) -> WorkflowNode:
        if isinstance(node, ForEachElementNode):
            # ★ 编译期收口：selector 字面串与元素引用二选一，且至少一个非空。
            # 放在这里而不是模型层——编辑器插入的空卡片（selector=""）要能落盘，
            # 只有「真正要编译运行」时才要求填好。
            has_literal = bool(str(node.selector).strip())
            has_ref = bool((node.element_refs or {}).get("selector"))
            if has_literal and has_ref:
                raise ValueError(
                    f"节点 {node.id} 的 selector 同时有字面值和元素引用（旧版双写）；"
                    "元素引用即唯一真值——请删掉 selector 字面值，或去掉元素引用"
                )
            if not has_literal and not has_ref:
                raise ValueError(
                    f"节点 {node.id} 的循环相似元素必须配置 selector（选择器串）"
                    "或 elementRefs.selector（元素资产引用）"
                )

            query_id = self._fresh(node.id + _SUFFIX)
            seq_id = self._fresh(node.id + _SEQ_SUFFIX)

            # ref-only：元素引用不写进 with；字面 selector 原样带过去。
            payload: dict[str, object] = {"id": query_id, "command": _QUERY_COMMAND}
            if has_ref:
                payload["elementRefs"] = {"selector": node.element_refs["selector"]}
            else:
                payload["with"] = {"selector": node.selector}
            query = ActionNode.model_validate(payload)
            loop = node.model_copy(
                update={
                    "id": node.id,
                    "items": f"{{{{steps.{query_id}.outputs.elements}}}}",
                    "children": [self.node(child) for child in node.children],
                }
            )
            return SequenceNode(id=seq_id, children=[query, loop])

        if isinstance(node, SequenceNode):
            return node.model_copy(update={"children": [self.node(c) for c in node.children]})
        if isinstance(node, IfNode):
            return node.model_copy(
                update={
                    "then": [self.node(c) for c in node.then],
                    "otherwise": [self.node(c) for c in node.otherwise],
                }
            )
        if isinstance(node, TryNode):
            return node.model_copy(
                update={
                    "children": [self.node(c) for c in node.children],
                    "catch": [self.node(c) for c in node.catch],
                }
            )
        children = getattr(node, "children", None)
        if children:
            return node.model_copy(update={"children": [self.node(c) for c in children]})
        return node


def desugar_workflow(workflow: Workflow) -> Workflow:
    """返回一棵等价的、已展开所有 ``forEachElement`` 的新 Workflow。

    没有循环相似元素节点时返回**同一个对象**（零拷贝、零行为变化）。
    """
    if not _contains_element_loop(workflow.root):
        return workflow
    new_root = _Desugar(workflow.root).node(workflow.root)
    return workflow.model_copy(update={"root": new_root})


def _contains_element_loop(node: WorkflowNode) -> bool:
    if isinstance(node, ForEachElementNode):
        return True
    children: list[WorkflowNode] = []
    if isinstance(node, SequenceNode | ForEachElementNode):
        children = node.children
    elif isinstance(node, IfNode):
        children = node.then + node.otherwise
    elif isinstance(node, TryNode):
        children = node.children + node.catch
    else:
        children = list(getattr(node, "children", None) or ())
    return any(_contains_element_loop(child) for child in children)
