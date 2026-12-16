"""相似元素循环节点（ADR 0026 / S3）编译与运行契约。

- Model：ForEachElementNode 可反序列化，且**没有** operation 开关（见下）；
- 运行：逐项展开 ElementValue 到 loop 变量，children 能整格引用 {{loop.el}} 的子字段；
- fail-closed：混入非元素对象（标量文本 / index 越界）一律硬失败，
  不静默跳过——漏点标题不能伪装成成功。

★ 为什么没有 `operation`：影刀那条指令上的 element/text/value/href/html/attr 是
「同一个指令取什么」，而我们的 `getElements` 只产元素对象，文本读取由 `queryAll`
承担。留一个没有产出源的枚举就是假开关（勾了不生效），所以这里刻意把契约收紧：
**本节点只遍历元素对象列表**；要遍历文本列表用 `forEach`。
"""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from rpa_core.catalog import load_catalog
from rpa_core.compiler import WorkflowCompiler
from rpa_core.executors import ExecutorRegistry
from rpa_core.executors.python_worker import PythonWorkerExecutor
from rpa_core.model.command import (
    CommandInvocation,
    CommandResult,
    EffectKind,
    EffectRecord,
)
from rpa_core.model.workflow import ForEachElementNode, Workflow
from rpa_core.runtime import Orchestrator

COMMANDS = Path(__file__).resolve().parents[2] / "commands"


class _FakeGetElements:
    """替身：让降糖生成的 browser.getElements 吐出 inputs.els（假元素列表）。

    新形态（§P）下节点自带 selector，编译期真的会生成查询节点；这里不查 DOM，
    用替身把测试注入的元素对象接回 outputs.elements，端到端覆盖降糖 + 遍历。
    """

    def __init__(self, elements: list[dict]) -> None:
        self.elements = elements
        self.seen: list[dict] = []

    async def execute(
        self, invocation: CommandInvocation, cancellation: asyncio.Event
    ) -> CommandResult:
        self.seen.append(dict(invocation.inputs))
        return CommandResult.success(
            outputs={"elements": self.elements, "count": len(self.elements)},
            effects=[
                EffectRecord.committed(
                    invocation, kind=EffectKind.READ, resource="browser.session"
                )
            ],
        )

    async def close(self) -> None:
        pass


def _run_workflow(tmp_path: Path, workflow: dict, inputs: dict):
    catalog = load_catalog(COMMANDS)
    plan = WorkflowCompiler(catalog).compile(
        Workflow.model_validate(workflow), {"workspace.write", "browser.read", "browser.session"}
    )

    async def run():
        fake = _FakeGetElements(list(inputs.get("els", [])))
        runner = Orchestrator(
            catalog,
            ExecutorRegistry({
                "python.worker": PythonWorkerExecutor(),
                "browser.playwright": fake,
            }),
            tmp_path / "runs",
        )
        return await runner.run(plan, inputs=inputs)

    return asyncio.run(run())


def _element(index, matched=3):
    return {
        "kind": "browser",
        "sessionId": "sess",
        "selector": ".title",
        "index": index,
        "matchedCount": matched,
    }


def _workflow(tmp_path: Path):
    return {
        "id": "each-element-demo",
        "name": "each-element-demo",
        "inputs": {"els": []},
        "root": {
            "type": "forEachElement",
            "id": "fe1",
            "selector": "#content_left h3 > a",
            "item_var": "el",
            "children": [
                {
                    "type": "action",
                    "id": "w1",
                    "command": "data.writeText",
                    "with": {
                        "workspace": str(tmp_path),
                        "path": "item_{{loop.index}}.txt",
                        "text": "{{loop.el.selector}}#{{loop.el.index}}",
                    },
                }
            ],
        },
    }


def test_model_accepts_foreach_element_node():
    node = ForEachElementNode.model_validate(
        {"id": "fe", "selector": "#list h3", "children": []}
    )
    assert node.type == "forEachElement"
    assert node.item_var == "el"
    assert node.selector == "#list h3"


def test_model_rejects_operation_field():
    """没有产出源的 operation 开关已删除：再写它就是 unknown key（硬拒，不是静默忽略）。"""
    with pytest.raises(ValueError):
        ForEachElementNode.model_validate(
            {"id": "fe", "selector": "#list", "children": [], "element_operation": "text"}
        )


def test_model_allows_empty_selector_for_editing():
    """空 selector 的卡片要能落盘（编辑中状态），硬拒放在编译期。"""
    node = ForEachElementNode.model_validate({"id": "fe", "children": []})
    assert node.selector == ""


def test_compile_rejects_missing_selector():
    """新形态硬切：编译期没有 selector 也没有 elementRefs.selector 就拒绝。"""
    from rpa_core.compiler import WorkflowCompileError
    wf = {"id": "wf", "name": "wf",
          "root": {"type": "forEachElement", "id": "fe", "children": []}}
    with pytest.raises(WorkflowCompileError, match="selector"):
        WorkflowCompiler(load_catalog(COMMANDS)).compile(
            Workflow.model_validate(wf), {"browser.read", "browser.session"}
        )


def test_compile_rejects_double_selector_source():
    """selector 字面串与元素引用二选一，双写编译即拒（ref-only 唯一真值源）。"""
    from rpa_core.compiler import WorkflowCompileError
    wf = {"id": "wf", "name": "wf",
          "root": {"type": "forEachElement", "id": "fe", "selector": "#list",
                   "elementRefs": {"selector": "标题"}, "children": []}}
    with pytest.raises(WorkflowCompileError, match="双写"):
        WorkflowCompiler(load_catalog(COMMANDS)).compile(
            Workflow.model_validate(wf), {"browser.read", "browser.session"}
        )


def test_expands_elements_to_loop_variable(tmp_path):
    result = _run_workflow(
        tmp_path, _workflow(tmp_path), {"els": [_element(0), _element(1), _element(2)]}
    )
    assert result.status.value == "succeeded", result.error
    for index in range(3):
        assert (tmp_path / f"item_{index}.txt").read_text(encoding="utf-8") == f".title#{index}"
    assert not (tmp_path / "item_3.txt").exists()


def test_invalid_element_item_fails_closed(tmp_path):
    # 混入一个 index 越界的项：不能静默跳过，也不能写出前两项就当成功
    result = _run_workflow(
        tmp_path, _workflow(tmp_path), {"els": [_element(0), _element(99, matched=3)]}
    )
    assert result.status.value == "failed", result.status
    error_text = str(result.error)
    assert "不是合法元素对象" in error_text or "越界" in error_text, error_text
    # 越界项在进入循环体前就被拒（预校验整批），两项都不该写出
    assert not (tmp_path / "item_0.txt").exists()
    assert not (tmp_path / "item_1.txt").exists()


def test_scalar_items_fail_closed(tmp_path):
    """标量列表不是本节点的合法上游（那是 `forEach` 的活）——必须硬失败，不能"能用就行"。"""
    result = _run_workflow(tmp_path, _workflow(tmp_path), {"els": ["标题A", "标题B"]})
    assert result.status.value == "failed", result.status
    assert "不是合法元素对象" in str(result.error), result.error
    assert not (tmp_path / "item_0.txt").exists()


# --- ADR 0026 / S7.4：起止索引（对标影刀循环开始/结束位置） -------------------------


def _workflow_with_range(tmp_path: Path, start: object, end: object) -> dict:
    wf = _workflow(tmp_path)
    wf["root"]["start_index"] = start
    wf["root"]["end_index"] = end
    return wf


def test_start_and_end_index_slice_inclusively(tmp_path):
    """0 基、含结束位置：items=[0,1,2,3]，start=1/end=2 ⇒ 只跑第 1、2 项。"""
    wf = _workflow_with_range(tmp_path, 1, 2)
    result = _run_workflow(
        tmp_path, wf, {"els": [_element(i) for i in range(4)]}
    )
    assert result.status.value == "succeeded", result.error
    assert (tmp_path / "item_0.txt").read_text(encoding="utf-8") == ".title#1"
    assert (tmp_path / "item_1.txt").read_text(encoding="utf-8") == ".title#2"
    assert not (tmp_path / "item_2.txt").exists()


def test_end_index_minus_one_means_last(tmp_path):
    """-1 = 最后一项（含），等价于不设索引。"""
    wf = _workflow_with_range(tmp_path, 0, -1)
    result = _run_workflow(
        tmp_path, wf, {"els": [_element(i) for i in range(3)]}
    )
    assert result.status.value == "succeeded", result.error
    for index in range(3):
        assert (tmp_path / f"item_{index}.txt").exists()


def test_start_beyond_length_is_zero_iterations(tmp_path):
    """起点 > 长度 ⇒ 零轮（影刀口径），不是取末项、也不是报错。"""
    wf = _workflow_with_range(tmp_path, 10, -1)
    result = _run_workflow(
        tmp_path, wf, {"els": [_element(i) for i in range(3)]}
    )
    assert result.status.value == "succeeded", result.error
    assert not (tmp_path / "item_0.txt").exists()


def test_end_beyond_length_clamps_to_last(tmp_path):
    """结束位置超过长度 ⇒ 截到末项，不越界报错。"""
    wf = _workflow_with_range(tmp_path, 1, 99)
    result = _run_workflow(
        tmp_path, wf, {"els": [_element(i) for i in range(3)]}
    )
    assert result.status.value == "succeeded", result.error
    assert (tmp_path / "item_0.txt").read_text(encoding="utf-8") == ".title#1"
    assert (tmp_path / "item_1.txt").read_text(encoding="utf-8") == ".title#2"
    assert not (tmp_path / "item_2.txt").exists()


def test_index_reference_works(tmp_path):
    """起止索引可整格引用前置变量（影刀可绑列表长度/循环下标）。"""
    wf = _workflow_with_range(tmp_path, "{{inputs.from}}", "{{inputs.to}}")
    wf["inputs"]["from"] = 1
    wf["inputs"]["to"] = 1
    result = _run_workflow(
        tmp_path, wf, {"els": [_element(i) for i in range(3)], "from": 1, "to": 1}
    )
    assert result.status.value == "succeeded", result.error
    assert (tmp_path / "item_0.txt").read_text(encoding="utf-8") == ".title#1"
    assert not (tmp_path / "item_1.txt").exists()
