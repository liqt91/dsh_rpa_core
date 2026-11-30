"""M111-S1：步骤事件的 inputs 摘要与 durationMs 判据。

判据形状遵循仓库铁律：字段存在写等值断言；摘要内容写精确相等；
耗时是运行期值，只断言类型为 int 且非负（不对具体数值下注）。
"""

import asyncio
import json

from rpa_core.catalog import load_catalog
from rpa_core.compiler import WorkflowCompiler
from rpa_core.executors import ExecutorRegistry
from rpa_core.executors.base import CommandExecutor
from rpa_core.model.command import CommandResult
from rpa_core.model.workflow import Workflow
from rpa_core.runtime import Orchestrator
from rpa_core.runtime.events import summarize_inputs


def test_summarize_inputs_scalars_and_sensitive_keys():
    assert summarize_inputs(
        {
            "message": "hello",
            "count": 3,
            "flag": True,
            "password": "hunter2",
            "apiKey": "sk-xxx",
            "Authorization": "Bearer x",
            "user_token": "abc",
        }
    ) == {
        "message": "hello",
        "count": 3,
        "flag": True,
        "password": "[REDACTED]",
        "apiKey": "[REDACTED]",
        "Authorization": "[REDACTED]",
        "user_token": "[REDACTED]",
    }


def test_summarize_inputs_large_values_drop_payload():
    long_text = "NEVER-IN-EVENTS-" + "z" * 500
    summary = summarize_inputs(
        {"body": long_text, "items": list(range(50)), "raw": b"\x00" * 300}
    )
    assert summary["body"] == {"__type": "str", "length": len(long_text)}
    assert summary["items"] == {"__type": "list", "length": 50}
    assert summary["raw"] == {"__type": "bytes", "length": 300}
    assert long_text not in json.dumps(summary)


def test_summarize_inputs_nested_dict_keeps_structure():
    assert summarize_inputs(
        {"opts": {"user": "q", "token": "abc", "tags": ["a", "b"]}}
    ) == {"opts": {"user": "q", "token": "[REDACTED]", "tags": ["a", "b"]}}


class _Echo(CommandExecutor):
    async def execute(self, invocation, cancellation):
        return CommandResult.success(outputs={"value": invocation.inputs.get("value", "")})


def _run_echo(tmp_path, value: str):
    manifest = {
        "id": "data.echo",
        "version": "1.0.0",
        "executor": "echo",
        "kind": "transform",
        "risk": "read",
        "capabilities": [],
        "resources": [],
        "stability": "stable",
        "effect": {"kind": "pure", "replay": "safe", "idempotency": "none"},
        "input_schema": {
            "type": "object",
            "properties": {"value": {"type": "string"}},
        },
        "output_schema": {
            "type": "object",
            "required": ["value"],
            "properties": {"value": {"type": "string"}},
        },
        "errors": ["EXECUTOR_FAILED"],
        "implementation": {"handler": "echo:execute"},
    }
    commands = tmp_path / "commands"
    commands.mkdir()
    (commands / "echo.json").write_text(json.dumps(manifest), encoding="utf-8")
    catalog = load_catalog(commands)
    raw = {
        "id": "event-summary-test",
        "name": "event-summary-test",
        "root": {
            "type": "action",
            "id": "step",
            "command": "data.echo",
            "with": {"value": value},
        },
    }
    plan = WorkflowCompiler(catalog).compile(Workflow.model_validate(raw), set())

    async def go():
        runner = Orchestrator(
            catalog, ExecutorRegistry({"echo": _Echo()}), tmp_path / "runs"
        )
        return await runner.run(plan)

    result = asyncio.run(go())
    assert result.status.value == "succeeded"
    path = tmp_path / "runs" / result.run_id / "events.jsonl"
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def test_step_events_carry_input_summary_and_duration(tmp_path):
    events = _run_echo(tmp_path, "done")
    started = [
        event
        for event in events
        if event["type"] == "stepStarted" and event["node_id"] == "step"
    ]
    completed = [
        event
        for event in events
        if event["type"] == "stepCompleted" and event["node_id"] == "step"
    ]
    assert len(started) == 1
    assert len(completed) == 1
    assert started[0]["payload"]["inputs"] == {"value": "done"}
    assert set(completed[0]["payload"]) == {
        "attempt",
        "outputs",
        "effects",
        "durationMs",
    }
    duration = completed[0]["payload"]["durationMs"]
    assert isinstance(duration, int) and duration >= 0


def test_large_input_summary_never_leaks_payload(tmp_path):
    """S1 只承诺 inputs 摘要不泄漏；outputs 原样回显是既有行为，另案登记。"""
    long_text = "NEVER-IN-EVENTS-" + "z" * 1000
    events = _run_echo(tmp_path, long_text)
    started = [event for event in events if event["type"] == "stepStarted"]
    assert len(started) == 1
    assert started[0]["payload"]["inputs"] == {
        "value": {"__type": "str", "length": len(long_text)}
    }
    assert long_text not in json.dumps(started[0]["payload"])
