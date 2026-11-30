"""次数循环（forRange）、条件循环（while）、break 与 continue 控制流测试。"""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from rpa_core.catalog import load_catalog
from rpa_core.compiler import WorkflowCompiler
from rpa_core.compiler.compiler import WorkflowCompileError
from rpa_core.executors import ExecutorRegistry
from rpa_core.executors.python_worker import PythonWorkerExecutor
from rpa_core.model.errors import ErrorCode
from rpa_core.model.workflow import Workflow
from rpa_core.runtime import Orchestrator

COMMANDS = Path(__file__).resolve().parents[2] / "commands"


def _run_workflow(tmp_path: Path, workflow: dict, inputs: dict | None = None):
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


def test_for_range_iterates_with_step_and_loop_index(tmp_path):
    workflow = {
        "id": "for-range-demo",
        "name": "for-range-demo",
        "inputs": {"start": 2, "end": 8, "step": 3},
        "root": {
            "type": "forRange",
            "id": "fr1",
            "start": "${inputs.start}",
            "end": "${inputs.end}",
            "step": "${inputs.step}",
            "item_var": "idx",
            "children": [
                {
                    "type": "action",
                    "id": "w1",
                    "command": "data.writeText",
                    "with": {
                        "workspace": str(tmp_path),
                        "path": "r_[loop.index].txt",
                        "text": "[loop.idx]",
                    },
                    "_exprModes": {"path": "fx", "text": "fx"},
                }
            ],
        },
    }
    result = _run_workflow(tmp_path, workflow)
    assert result.status.value == "succeeded", result.error
    assert (tmp_path / "r_0.txt").read_text(encoding="utf-8") == "2"
    assert (tmp_path / "r_1.txt").read_text(encoding="utf-8") == "5"
    assert not (tmp_path / "r_2.txt").exists()


def test_break_and_continue_affect_innermost_loop_only(tmp_path):
    workflow = {
        "id": "break-continue-nested",
        "name": "break-continue-nested",
        "root": {
            "type": "sequence",
            "id": "root",
            "children": [
                {
                    "type": "action",
                    "id": "init",
                    "command": "data.setVar",
                    "with": {"varName": "log", "value": "init"},
                },
                {
                    "type": "forEach",
                    "id": "outer",
                    "items": ["A", "B"],
                    "item_var": "outerItem",
                    "children": [
                        {
                            "type": "forRange",
                            "id": "inner",
                            "start": 0,
                            "end": 5,
                            "step": 1,
                            "item_var": "n",
                            "children": [
                                {
                                    "type": "if",
                                    "id": "skipOne",
                                    "condition": {"op": "eq", "left": "${loop.n}", "right": 1},
                                    "then": [{"type": "continue", "id": "c1"}],
                                    "else": [],
                                },
                                {
                                    "type": "if",
                                    "id": "stopThree",
                                    "condition": {"op": "gte", "left": "${loop.n}", "right": 3},
                                    "then": [{"type": "break", "id": "b1"}],
                                    "else": [],
                                },
                                {
                                    "type": "action",
                                    "id": "w1",
                                    "command": "data.writeText",
                                    "with": {
                                        "workspace": str(tmp_path),
                                        "path": "[loop.outerItem]_[loop.n].txt",
                                        "text": "ok",
                                    },
                                    "_exprModes": {"path": "fx"},
                                },
                            ],
                        }
                    ],
                },
            ],
        },
    }
    result = _run_workflow(tmp_path, workflow)
    assert result.status.value == "succeeded", result.error
    created = sorted(p.name for p in tmp_path.glob("*.txt"))
    assert created == ["A_0.txt", "A_2.txt", "B_0.txt", "B_2.txt"]


def test_while_loop_terminates_on_condition_and_guards_max_iterations(tmp_path):
    good_flow = {
        "id": "while-counter",
        "name": "while-counter",
        "root": {
            "type": "sequence",
            "id": "root",
            "children": [
                {
                    "type": "action",
                    "id": "init",
                    "command": "data.setVar",
                    "with": {"varName": "cnt", "varType": "number", "value": 0},
                },
                {
                    "type": "while",
                    "id": "wloop",
                    "condition": {"op": "lt", "left": "${cnt}", "right": 3},
                    "max_iterations": 10,
                    "children": [
                        {
                            "type": "action",
                            "id": "write",
                            "command": "data.writeText",
                            "with": {
                                "workspace": str(tmp_path),
                                "path": "w_[loop.index].txt",
                                "text": "[cnt]",
                            },
                            "_exprModes": {"path": "fx", "text": "fx"},
                        },
                        {
                            "type": "action",
                            "id": "inc",
                            "command": "data.setVar",
                            "with": {"varName": "cnt", "varType": "number", "value": "cnt + 1"},
                            "_exprModes": {"value": "python"},
                        },
                    ],
                },
            ],
        },
    }
    result = _run_workflow(tmp_path, good_flow)
    assert result.status.value == "succeeded", result.error
    assert [
        (tmp_path / f"w_{i}.txt").read_text(encoding="utf-8") for i in range(3)
    ] == ["0", "1", "2"]
    assert not (tmp_path / "w_3.txt").exists()

    runaway_flow = {
        "id": "while-runaway",
        "name": "while-runaway",
        "root": {
            "type": "while",
            "id": "wloop",
            "condition": {"op": "truthy", "left": True},
            "max_iterations": 2,
            "children": [],
        },
    }
    fail_result = _run_workflow(tmp_path / "runaway", runaway_flow)
    assert fail_result.status.value == "failed"
    assert fail_result.error["code"] == ErrorCode.TIMEOUT


@pytest.mark.parametrize("kind", ["break", "continue"])
def test_break_and_continue_outside_loop_fail_compile(kind):
    catalog = load_catalog(COMMANDS)
    workflow = {
        "id": f"bad-{kind}",
        "name": f"bad-{kind}",
        "root": {
            "type": "sequence",
            "id": "root",
            "children": [{"type": kind, "id": "badNode"}],
        },
    }
    with pytest.raises(WorkflowCompileError, match="must be inside a loop"):
        WorkflowCompiler(catalog).compile(Workflow.model_validate(workflow), set())
