import asyncio
import json

from rpa_core.catalog import load_catalog
from rpa_core.compiler import WorkflowCompiler
from rpa_core.executors import ExecutorRegistry
from rpa_core.executors.base import CommandExecutor
from rpa_core.model.command import CommandResult
from rpa_core.model.workflow import Workflow
from rpa_core.runtime import Orchestrator


class FakeExecutor(CommandExecutor):
    async def execute(self, invocation, cancellation):
        if cancellation.is_set():
            return CommandResult(status="cancelled")
        return CommandResult.success(outputs={"value": invocation.inputs.get("value", "ok")})


def test_orchestrator_writes_terminal_evidence(tmp_path):
    raw = {
        "id": "runtime-test",
        "name": "runtime-test",
        "root": {"type": "action", "id": "step", "command": "data.fake", "with": {"value": "done"}},
    }
    manifest = {
        "id": "data.fake",
        "version": "1.0.0",
        "executor": "fake",
        "kind": "transform",
        "risk": "read",
        "capabilities": [],
        "resources": [],
        "stability": "stable",
        "effect": {"kind": "pure", "replay": "safe", "idempotency": "none"},
        "input_schema": {"type": "object"},
        "output_schema": {
            "type": "object",
            "required": ["value"],
            "properties": {"value": {"type": "string"}},
        },
        "errors": ["EXECUTOR_FAILED"],
        "implementation": {"handler": "fake:execute"},
    }
    commands = tmp_path / "commands"
    commands.mkdir()
    (commands / "fake.json").write_text(json.dumps(manifest), encoding="utf-8")
    catalog = load_catalog(commands)
    plan = WorkflowCompiler(catalog).compile(Workflow.model_validate(raw), set())

    async def run():
        runner = Orchestrator(
            catalog, ExecutorRegistry({"fake": FakeExecutor()}), tmp_path / "runs"
        )
        return await runner.run(plan)

    result = asyncio.run(run())
    assert result.status.value == "succeeded"
    run_dir = tmp_path / "runs" / result.run_id
    assert (run_dir / "events.jsonl").exists()
    assert (run_dir / "result.json").exists()
    assert '"type":"runFinished"' in (run_dir / "events.jsonl").read_text(encoding="utf-8")


class EchoExecutor(CommandExecutor):
    """把解析后的输入回显到 outputs，用于断言变量子路径解析贯穿运行时。"""

    async def execute(self, invocation, cancellation):
        inputs = invocation.inputs or {}
        return CommandResult.success(
            outputs={
                "value": inputs.get("ref"),
                "sessionId": inputs.get("sessionId", "made-in-echo"),
                "resourceType": "webPage",
            }
        )


def _manifest(command_id, output_schema):
    return {
        "id": command_id,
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
            "properties": {"ref": {"type": ["string", "object"]}, "sessionId": {"type": "string"}},
        },
        "output_schema": output_schema,
        "errors": ["EXECUTOR_FAILED"],
        "implementation": {"handler": "echo:execute"},
    }


def test_orchestrator_resolves_output_name_subfield_reference(tmp_path):
    """output_aliases 节点输出存入 variables；后续节点经 ${var} 引用别名。"""
    commands = tmp_path / "commands"
    commands.mkdir()
    launch_out = {
        "type": "object",
        "required": ["sessionId", "resourceType"],
        "properties": {
            "sessionId": {"type": "string"},
            "resourceType": {"type": "string"},
        },
    }
    consume_out = {
        "type": "object",
        "required": ["value"],
        "properties": {"value": {"type": ["string", "object", "null"]}},
    }
    (commands / "produce.json").write_text(
        json.dumps(_manifest("data.produce", launch_out)), encoding="utf-8"
    )
    (commands / "consume.json").write_text(
        json.dumps(_manifest("data.consume", consume_out)), encoding="utf-8"
    )
    catalog = load_catalog(commands)

    raw = {
        "id": "var-subfield-test",
        "name": "var-subfield-test",
        "root": {
            "type": "sequence",
            "id": "root",
            "children": [
                {
                    "type": "action",
                    "id": "producer",
                    "command": "data.produce",
                    "output_aliases": {"sessionId": "web"},
                    "with": {"sessionId": "sess-abc"},
                },
                {
                    "type": "action",
                    "id": "consumer",
                    "command": "data.consume",
                    "with": {"ref": "${web}"},
                },
            ],
        },
    }
    plan = WorkflowCompiler(catalog).compile(Workflow.model_validate(raw), set())

    async def run():
        runner = Orchestrator(
            catalog, ExecutorRegistry({"echo": EchoExecutor()}), tmp_path / "runs"
        )
        return await runner.run(plan)

    result = asyncio.run(run())
    assert result.status.value == "succeeded"
    events_path = tmp_path / "runs" / result.run_id / "events.jsonl"
    raw = events_path.read_text(encoding="utf-8").replace("\n", ",").rstrip(",")
    events = json.loads(f"[{raw}]")
    # 找到 consumer 的 stepCompleted 事件，验证其收到解析后的 sessionId 字符串
    consumer_events = [
        e for e in events if e.get("type") == "stepCompleted" and e.get("node_id") == "consumer"
    ]
    assert consumer_events, "consumer stepCompleted event missing"
    # EchoExecutor 返回 consumer 收到的 ref（=${web} 别名解析值）
    assert consumer_events[-1]["payload"]["outputs"]["value"] == "sess-abc"


def test_orchestrator_var_write_reassignment(tmp_path):
    """data.setVar 可写变量：定义 → 重赋值 → 再读，后者拿到改后的值。"""
    from pathlib import Path

    from rpa_core.executors.python_worker import PythonWorkerExecutor

    catalog = load_catalog(Path(__file__).resolve().parents[2] / "commands")
    raw = {
        "id": "var-write-test",
        "name": "var-write-test",
        "root": {
            "type": "sequence",
            "id": "root",
            "children": [
                {
                    "type": "action",
                    "id": "define",
                    "command": "data.setVar",
                    "with": {"varName": "webpage1", "value": "first"},
                },
                {
                    "type": "action",
                    "id": "reassign",
                    "command": "data.setVar",
                    "with": {"varName": "webpage1", "value": "second"},
                },
                {
                    "type": "action",
                    "id": "read",
                    "command": "data.setVar",
                    "with": {"varName": "snapshot", "value": "${webpage1}"},
                },
            ],
        },
    }
    plan = WorkflowCompiler(catalog).compile(Workflow.model_validate(raw), set())

    async def run():
        runner = Orchestrator(
            catalog,
            ExecutorRegistry({"python.worker": PythonWorkerExecutor()}),
            tmp_path / "runs",
        )
        return await runner.run(plan)

    result = asyncio.run(run())
    assert result.status.value == "succeeded"
    checkpoint = json.loads(
        (tmp_path / "runs" / result.run_id / "checkpoint.json").read_text(encoding="utf-8")
    )
    assert checkpoint["scopes"]["variables"]["webpage1"] == "second"
    assert checkpoint["scopes"]["variables"]["snapshot"] == "second"


def test_orchestrator_accepts_chinese_variable_names(tmp_path):
    """中文变量名要能从 manifest 校验、编译走到运行期，并被 ${} / fx 两种语法读到。

    只放宽 manifest 的 pattern 会让流程存得进、跑不通（或引用不到），所以这里走
    「定义 → 普通引用 → fx 标签 → 重赋值」整条链，并在 checkpoint 里看最终值。
    """
    from pathlib import Path

    from rpa_core.executors.python_worker import PythonWorkerExecutor

    catalog = load_catalog(Path(__file__).resolve().parents[2] / "commands")
    raw = {
        "id": "cn-var-runtime",
        "name": "cn-var-runtime",
        "root": {
            "type": "sequence",
            "id": "root",
            "children": [
                {
                    "type": "action",
                    "id": "define",
                    "command": "data.setVar",
                    "with": {"varName": "测试变量", "value": "你好"},
                },
                {
                    "type": "action",
                    "id": "plain",
                    "command": "data.setVar",
                    "with": {"varName": "普通结果", "value": "${测试变量}"},
                },
                {
                    "type": "action",
                    "id": "fx",
                    "command": "data.setVar",
                    "with": {"varName": "标签结果", "value": "值=[测试变量]"},
                    "_exprModes": {"value": "fx"},
                },
            ],
        },
    }
    plan = WorkflowCompiler(catalog).compile(Workflow.model_validate(raw), set())

    async def run():
        runner = Orchestrator(
            catalog,
            ExecutorRegistry({"python.worker": PythonWorkerExecutor()}),
            tmp_path / "runs",
        )
        return await runner.run(plan)

    result = asyncio.run(run())
    assert result.status.value == "succeeded", result.error
    checkpoint = json.loads(
        (tmp_path / "runs" / result.run_id / "checkpoint.json").read_text(encoding="utf-8")
    )
    variables = checkpoint["scopes"]["variables"]
    assert variables["测试变量"] == "你好"
    assert variables["普通结果"] == "你好"
    assert variables["标签结果"] == "值=你好"
