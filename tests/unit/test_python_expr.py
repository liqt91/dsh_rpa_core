"""python 模式（py 开关）字段求值测试。

设计约束：
- 用户 Python 只在 worker 子进程执行（规则 5），orchestrator 进程不 eval/exec（规则 6）。
- 赋值产生的变量由 worker 回传、由 orchestrator 合并进 scopes.variables，
  handler 不直接改动作用域（规则 3），因此变量可跨节点使用。
"""

import asyncio
from pathlib import Path

import pytest

from rpa_core.catalog import load_catalog
from rpa_core.compiler import WorkflowCompiler
from rpa_core.executors import ExecutorRegistry
from rpa_core.executors.python_worker import PythonWorkerExecutor
from rpa_core.model.command import CommandInvocation, EffectKind, EffectRecord
from rpa_core.model.workflow import Workflow
from rpa_core.runtime import Orchestrator
from rpa_core.workers.python_worker import _eval_expression

COMMANDS = Path(__file__).resolve().parents[2] / "commands"


def _invoke(expressions, variables=None, builtins=None):
    inputs = {"expressions": expressions, "variables": variables or {}}
    if builtins is not None:
        inputs["builtins"] = builtins
    return CommandInvocation(
        command_id="python.evalExpression",
        command_version="1.0.0",
        run_id="run",
        step_id="step",
        attempt=1,
        inputs=inputs,
        deadline_monotonic=0,
    )


def test_expression_value_is_returned():
    result = _eval_expression(_invoke({"text": "1 + 1"}))
    assert result.status == "success"
    assert result.outputs["values"] == {"text": 2}


def test_assigned_variable_is_returned_for_write_back():
    """赋值语句产生的变量要回传，供后续节点引用。"""
    result = _eval_expression(_invoke({"text": "total = 10 + 5\ntotal * 2"}))
    assert result.outputs["values"] == {"text": 30}
    assert result.outputs["assignedVariables"] == {"total": 15}


def test_flow_variables_are_injected_as_locals():
    result = _eval_expression(
        _invoke({"text": 'webpage1["url"].upper()'}, {"webpage1": {"url": "https://a.b"}})
    )
    assert result.outputs["values"] == {"text": "HTTPS://A.B"}
    assert result.outputs["assignedVariables"] == {}


def test_multiple_fields_share_one_namespace():
    """同一节点内多个 py 字段共享命名空间，前面的赋值后面可用。"""
    result = _eval_expression(_invoke({"a": "x = 7\nx", "b": "x + 1"}))
    assert result.outputs["values"] == {"a": 7, "b": 8}
    assert result.outputs["assignedVariables"] == {"x": 7}


def test_updating_existing_variable_is_reported():
    result = _eval_expression(_invoke({"text": "n = n + 1\nn"}, {"n": 5}))
    assert result.outputs["values"] == {"text": 6}
    assert result.outputs["assignedVariables"] == {"n": 6}


def test_internal_namespace_keys_are_never_returned():
    """exec/eval 注入的 __builtins__ 等内部键不能污染流程变量。"""
    result = _eval_expression(_invoke({"text": "v = 1\nv"}))
    assert all(not key.startswith("__") for key in result.outputs["assignedVariables"])


def test_broken_expression_fails_cleanly():
    result = _eval_expression(_invoke({"text": "1 / 0"}))
    assert result.status == "error"
    assert "ZeroDivisionError" in result.error.message


def test_non_jsonable_value_is_converted_before_returning():
    """set/tuple 等非 JSON 原生类型要收敛，否则子进程回传会失败。"""
    result = _eval_expression(_invoke({"text": "set([1, 2])"}))
    assert result.status == "success"
    assert result.outputs["values"]["text"] == [1, 2]


def _build_workflow(workspace):
    return {
        "id": "expr-modes",
        "name": "expr-modes",
        "root": {
            "type": "sequence",
            "id": "root",
            "children": [
                {
                    "type": "action",
                    "id": "n1",
                    "command": "data.limit",
                    "with": {"items": [1, 2, 3, 4, 5], "count": 3},
                    "output_aliases": {"items": "nums"},
                },
                {
                    "type": "action",
                    "id": "n2",
                    "command": "data.writeText",
                    "with": {
                        "workspace": str(workspace),
                        "path": "fx.txt",
                        "text": "结果是{{nums}}",
                    },
                },
                {
                    "type": "action",
                    "id": "n3",
                    "command": "data.writeText",
                    "with": {
                        "workspace": str(workspace),
                        "path": "py.txt",
                        "text": "{{py: total = sum(nums)\ntotal * 10}}",
                    },
                },
                {
                    "type": "action",
                    "id": "n4",
                    "command": "data.writeText",
                    "with": {
                        "workspace": str(workspace),
                        "path": "pyvar.txt",
                        "text": "上一步的 total={{total}}",
                    },
                },
            ],
        },
    }


def test_mixed_and_python_modes_run_end_to_end(tmp_path):
    """混排拼接（x-fx 字段）、py 求值、以及 py 赋值的变量被后续节点引用。"""
    catalog = load_catalog(COMMANDS)
    plan = WorkflowCompiler(catalog).compile(
        Workflow.model_validate(_build_workflow(tmp_path)), {"workspace.write"}
    )

    async def run():
        runner = Orchestrator(
            catalog, ExecutorRegistry({"python.worker": PythonWorkerExecutor()}), tmp_path / "runs"
        )
        return await runner.run(plan)

    result = asyncio.run(run())
    assert result.status.value == "succeeded", result.error

    assert (tmp_path / "fx.txt").read_text(encoding="utf-8") == "结果是[1, 2, 3]"
    assert (tmp_path / "py.txt").read_text(encoding="utf-8") == "60"
    assert (tmp_path / "pyvar.txt").read_text(encoding="utf-8") == "上一步的 total=6"


def test_python_value_is_stringified_for_string_schema_field(tmp_path):
    """string 字段收到非字符串求值结果时收敛为文本，非 string 字段保留原类型。"""
    catalog = load_catalog(COMMANDS)
    workflow = {
        "id": "py-type",
        "name": "py-type",
        "root": {
            "type": "action",
            "id": "n1",
            "command": "data.writeText",
            "with": {"workspace": str(tmp_path), "path": "out.txt", "text": "{{py: 2 ** 5}}"},
        },
    }
    plan = WorkflowCompiler(catalog).compile(
        Workflow.model_validate(workflow), {"workspace.write"}
    )

    async def run():
        runner = Orchestrator(
            catalog, ExecutorRegistry({"python.worker": PythonWorkerExecutor()}), tmp_path / "runs"
        )
        return await runner.run(plan)

    result = asyncio.run(run())
    assert result.status.value == "succeeded", result.error
    assert (tmp_path / "out.txt").read_text(encoding="utf-8") == "32"


def test_non_ascii_bracket_text_is_left_untouched():
    """python 模式不解析引用：方括号文本（含中文）都按普通文本处理。"""
    result = _eval_expression(_invoke({"text": "'值=[不存在]'"}))
    assert result.outputs["values"] == {"text": "值=[不存在]"}


def test_unknown_reference_fails_compile(tmp_path):
    """引用未定义变量时**编译期**就失败。

    编译期必须挡在最前面——报错里带上字段名与引用名，用户才知道是哪一条。
    """
    from rpa_core.compiler.compiler import WorkflowCompileError

    catalog = load_catalog(COMMANDS)
    workflow = {
        "id": "fx-bad",
        "name": "fx-bad",
        "root": {
            "type": "action",
            "id": "n1",
            "command": "data.writeText",
            "with": {"workspace": str(tmp_path), "path": "out.txt", "text": "值={{nope}}"},
        },
    }
    with pytest.raises(WorkflowCompileError) as exc:
        WorkflowCompiler(catalog).compile(Workflow.model_validate(workflow), {"workspace.write"})
    message = str(exc.value)
    assert "nope" in message and "text" in message and "n1" in message


def test_spin_python_expression_produces_integer(tmp_path):
    """spin 的 Py 入口由 x-editor 派生；求值结果必须保持 integer，不是文本。"""
    raw = {
        "id": "spin-python",
        "name": "spin-python",
        "root": {
            "type": "action",
            "id": "wait",
            "command": "browser.waitFor",
            "with": {"selector": "#ok", "timeoutMs": "{{py: 1000 + 250}}"},
        },
    }
    plan = WorkflowCompiler(load_catalog(COMMANDS)).compile(
        Workflow.model_validate(raw), {"browser.control", "browser.read"}
    )

    class BrowserStub:
        """`browser.waitFor` 的 effect 是 read，不是 pure：非纯命令必须回传效果证据，
        否则编排器判 `INVALID_OUTPUT`（「returned no effect evidence」）。

        这条契约比本用例晚落地，替身一直没跟上——红的是替身，不是 Py 求值。
        """

        async def execute(self, invocation, cancellation):
            from rpa_core.model.command import CommandResult

            assert invocation.inputs["timeoutMs"] == 1250
            # `browser.waitFor` 的 output_schema 是空对象（additionalProperties: false，
            # 原来那个 `found` / `matchedCount` 都被删了），替身不能自带输出键。
            return CommandResult.success(
                outputs={},
                effects=[
                    EffectRecord.committed(
                        invocation, kind=EffectKind.READ, resource="browser.session:waitFor"
                    )
                ],
            )

    result = asyncio.run(Orchestrator(
        load_catalog(COMMANDS),
        ExecutorRegistry({
            "browser.playwright": BrowserStub(),
            "python.worker": PythonWorkerExecutor(),
        }),
        tmp_path / "runs",
    ).run(plan))
    assert result.status.value == "succeeded", result.error


def test_unknown_reference_also_fails_at_runtime():
    """运行期防线仍在：编译被绕过（手改 plan / 旧文件）时也不静默写字面量。

    编译期校验只是把错误提前，不能成为唯一防线——`resolve_mixed` 遇到取不到的变量
    必须抛 `ReferenceError`，而不是把 `{{nope}}` 原样写进文件。
    """
    from rpa_core.runtime.resolver import ReferenceError, resolve_mixed

    with pytest.raises(ReferenceError):
        resolve_mixed("值={{nope}}", {"variables": {}})


@pytest.mark.parametrize("missing", ["__builtins__"])
def test_assigned_never_contains_internal_key(missing):
    result = _eval_expression(_invoke({"f": "z = 3\nz"}))
    assert missing not in result.outputs["assignedVariables"]


def test_eval_source_supports_multiline_trailing_expression():
    result = _eval_expression(_invoke({"f": "x = 2\n[\n  x,\n  x * 3,\n]"}))
    assert result.status == "success", result.error
    assert result.outputs["values"]["f"] == [2, 6]


def test_eval_expression_captures_inplace_container_mutation():
    variables = {"items": ["a"]}
    result = _eval_expression(_invoke({"f": "items.append('b')\nlen(items)"}, variables=variables))
    assert result.status == "success", result.error
    assert result.outputs["values"]["f"] == 2
    assert result.outputs["assignedVariables"]["items"] == ["a", "b"]
    assert variables["items"] == ["a"]


def test_rename_python_skips_attribute_and_kwarg_names():
    from rpa_core.model.ref_rename import rename_python

    rewritten = rename_python("foo.bar(bar=bar)", {"bar": "baz"})
    assert rewritten is not None
    source, count = rewritten
    assert count == 1
    assert source == "foo.bar(bar=baz)"


def test_python_expr_reads_builtin_scopes_without_polluting_assigned_variables():
    """Py 模式可读 inputs / loop / steps / error 内置作用域（含点号与下标），且不回写为流程变量。"""
    builtins = {
        "inputs": {"who": "world"},
        "loop": {"row": {"name": "alice"}, "index": 1},
        "steps": {"n1": {"outputs": {"count": 7}}},
        "error": {"code": "BOOM", "message": "failed"},
    }
    expr = (
        'f"{inputs.who}:{loop.row.name}:{loop[\'index\']}'
        ':{steps.n1.outputs.count}:{error.message}"'
    )
    result = _eval_expression(
        _invoke(
            {
                "text": expr,
                "row": "saved = loop.row.name\nloop.index + 10",
            },
            builtins=builtins,
        )
    )
    assert result.status == "success", result.error
    assert result.outputs["values"] == {"text": "world:alice:1:7:failed", "row": 11}
    assert result.outputs["assignedVariables"] == {"saved": "alice"}


def test_python_variables_take_precedence_over_builtin_scopes():
    """与内置作用域同名时，用户流程变量优先覆盖（与引用 _lookup 同口径）。"""
    result = _eval_expression(
        _invoke(
            {"text": "loop + 1"},
            variables={"loop": 99},
            builtins={"loop": {"index": 0}},
        )
    )
    assert result.status == "success", result.error
    assert result.outputs["values"] == {"text": 100}


def test_typed_integer_and_py_builtin_scopes_end_to_end(tmp_path):
    """端到端：forEach 内读 loop / inputs / try-catch error，integer 用整串引用保留类型。"""
    catalog = load_catalog(COMMANDS)
    workflow = {
        "id": "fx-typed-and-py-builtins",
        "name": "fx-typed-and-py-builtins",
        "inputs": {"take": 2},
        "root": {
            "type": "sequence",
            "id": "root",
            "children": [
                {
                    "type": "action",
                    "id": "lim",
                    "command": "data.limit",
                    "with": {"items": [10, 20, 30], "count": "{{inputs.take}}"},
                    "output_aliases": {"items": "topItems"},
                },
                {
                    "type": "forEach",
                    "id": "loop1",
                    "items": "{{topItems}}",
                    "item_var": "row",
                    "children": [
                        {
                            "type": "action",
                            "id": "w1",
                            "command": "data.writeText",
                            "with": {
                                "workspace": str(tmp_path),
                                "path": "row_{{loop.row}}.txt",
                                "text": '{{py: f"{inputs.take}:{loop.index}:{loop.row}"}}',
                            },
                        }
                    ],
                },
                {
                    "type": "try",
                    "id": "try1",
                    "children": [
                        {
                            "type": "action",
                            "id": "bad",
                            "command": "data.readText",
                            "with": {"workspace": str(tmp_path), "path": "missing.txt"},
                        }
                    ],
                    "catch": [
                        {
                            "type": "action",
                            "id": "werr",
                            "command": "data.writeText",
                            "with": {
                                "workspace": str(tmp_path),
                                "path": "err.txt",
                                "text": '{{py: f"{error.code}:{error.message}"}}',
                            },
                        }
                    ],
                },
            ],
        },
    }
    plan = WorkflowCompiler(catalog).compile(
        Workflow.model_validate(workflow), {"workspace.read", "workspace.write"}
    )

    async def run():
        runner = Orchestrator(
            catalog, ExecutorRegistry({"python.worker": PythonWorkerExecutor()}), tmp_path / "runs"
        )
        return await runner.run(plan)

    result = asyncio.run(run())
    assert result.status.value == "succeeded", result.error
    assert (tmp_path / "row_10.txt").read_text(encoding="utf-8") == "2:0:10"
    assert (tmp_path / "row_20.txt").read_text(encoding="utf-8") == "2:1:20"
    err_text = (tmp_path / "err.txt").read_text(encoding="utf-8")
    assert err_text.startswith("INVALID_INPUT:")


def test_loop_index_compiles_inside_foreach_only(tmp_path):
    """loop.index 在 forEach 内可编译运行（整串与混排），在循环外必须编译失败。"""
    from rpa_core.compiler.compiler import WorkflowCompileError

    catalog = load_catalog(COMMANDS)
    good_flow = {
        "id": "loop-index-ok",
        "name": "loop-index-ok",
        "root": {
            "type": "forEach",
            "id": "loop1",
            "items": ["x", "y"],
            "item_var": "row",
            "children": [
                {
                    "type": "action",
                    "id": "s1",
                    "command": "data.setVar",
                    "with": {"varName": "curIdx", "value": "{{loop.index}}"},
                },
                {
                    "type": "action",
                    "id": "w1",
                    "command": "data.writeText",
                    "with": {
                        "workspace": str(tmp_path),
                        "path": "idx_{{loop.index}}.txt",
                        "text": "{{curIdx}}",
                    },
                },
            ],
        },
    }
    plan = WorkflowCompiler(catalog).compile(
        Workflow.model_validate(good_flow), {"workspace.write"}
    )

    async def run():
        runner = Orchestrator(
            catalog, ExecutorRegistry({"python.worker": PythonWorkerExecutor()}), tmp_path / "runs"
        )
        return await runner.run(plan)

    result = asyncio.run(run())
    assert result.status.value == "succeeded", result.error
    assert (tmp_path / "idx_0.txt").read_text(encoding="utf-8") == "0"
    assert (tmp_path / "idx_1.txt").read_text(encoding="utf-8") == "1"

    bad_flow = {
        "id": "loop-index-outside",
        "name": "loop-index-outside",
        "root": {
            "type": "action",
            "id": "w1",
            "command": "data.log",
            "with": {"message": "{{loop.index}}"},
        },
    }
    with pytest.raises(WorkflowCompileError, match="loop\\.index"):
        WorkflowCompiler(catalog).compile(Workflow.model_validate(bad_flow), set())
