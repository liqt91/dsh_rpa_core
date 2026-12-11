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
from rpa_core.model.workflow import ForEachElementNode, Workflow
from rpa_core.runtime import Orchestrator

COMMANDS = Path(__file__).resolve().parents[2] / "commands"


def _run_workflow(tmp_path: Path, workflow: dict, inputs: dict):
    catalog = load_catalog(COMMANDS)
    plan = WorkflowCompiler(catalog).compile(
        Workflow.model_validate(workflow), {"workspace.write"}
    )

    async def run():
        runner = Orchestrator(
            catalog,
            ExecutorRegistry({"python.worker": PythonWorkerExecutor()}),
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
            "items": "{{inputs.els}}",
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
        {"id": "fe", "items": "{{inputs.els}}", "children": []}
    )
    assert node.type == "forEachElement"
    assert node.item_var == "el"


def test_model_rejects_operation_field():
    """没有产出源的 operation 开关已删除：再写它就是 unknown key（硬拒，不是静默忽略）。"""
    with pytest.raises(ValueError):
        ForEachElementNode.model_validate(
            {"id": "fe", "items": [], "children": [], "element_operation": "text"}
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
