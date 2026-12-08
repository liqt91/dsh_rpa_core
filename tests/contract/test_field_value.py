"""字段值模型：Py 是值的一种，不是 `_exprModes` 的旁路状态。"""

import pytest
from pydantic import ValidationError

from rpa_core.model.field_value import as_python_value, parse_field_value, python_source
from rpa_core.model.workflow import Workflow


def test_value_kinds_cover_text_variable_mixed_and_python():
    assert parse_field_value("你好").kind == "text"
    assert parse_field_value("{{name}}").kind == "variable"
    assert parse_field_value("你好{{name}}").kind == "mixed"
    assert parse_field_value("{{webpage.get_url()}}").kind == "variable"
    assert parse_field_value('{{py: "你好" + name}}').kind == "python"


def test_python_value_roundtrip_keeps_source_and_type():
    raw = as_python_value('{"title": webpage.get_title()}')
    assert raw == '{{py: {"title": webpage.get_title()}}}'
    assert python_source(raw) == '{"title": webpage.get_title()}'
    assert parse_field_value(raw).raw() == raw


def test_python_syntax_is_checked():
    from rpa_core.catalog import load_catalog
    from rpa_core.compiler import WorkflowCompiler
    from rpa_core.compiler.compiler import WorkflowCompileError

    raw = {
        "id": "bad-py", "name": "bad-py",
        "root": {"type": "action", "id": "n1", "command": "data.log",
                 "with": {"message": "{{py: def (:}}"}},
    }
    with pytest.raises(WorkflowCompileError, match="语法错"):
        WorkflowCompiler(load_catalog("commands")).compile(Workflow.model_validate(raw), set())


def test_python_capability_is_checked_independent_of_syntax():
    """合法 Py 源码 + 不支持 Py 的 select：错误只能来自能力门，不是语法分支。"""
    from rpa_core.catalog import load_catalog
    from rpa_core.compiler import WorkflowCompiler
    from rpa_core.compiler.compiler import WorkflowCompileError

    raw = {
        "id": "bad-py-cap", "name": "bad-py-cap",
        "root": {"type": "action", "id": "n1", "command": "data.log",
                 "with": {"level": "{{py: 'info'}}"}},
    }
    with pytest.raises(WorkflowCompileError, match="不支持 Python"):
        WorkflowCompiler(load_catalog("commands")).compile(Workflow.model_validate(raw), set())


def test_python_value_reaches_real_worker_as_source():
    from rpa_core.model.command import CommandInvocation
    from rpa_core.workers.python_worker import execute

    result = execute(CommandInvocation(
        command_id="python.evalExpression", command_version="1.0.0", run_id="r", step_id="s",
        inputs={
            "expressions": {"text": python_source("{{py: '值：' + str(2 ** 5)}}")},
            "variables": {},
        },
    ))
    assert result.status == "success", result.error
    assert result.outputs["values"]["text"] == "值：32"


def test_action_no_longer_has_expr_modes():
    workflow = Workflow.model_validate({
        "id": "field-value", "name": "field-value",
        "root": {
            "type": "action", "id": "log", "command": "data.log",
            "with": {"message": "{{py: '你好'}}"},
        },
    })
    node = workflow.root
    assert not hasattr(node, "expr_modes")
    assert node.with_["message"] == "{{py: '你好'}}"
    with pytest.raises(ValidationError):
        Workflow.model_validate({
            "id": "old", "name": "old",
            "root": {
                "type": "action", "id": "log", "command": "data.log",
                "with": {"message": "你好"}, "_exprModes": {"message": "python"},
            },
        })
