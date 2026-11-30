"""运行日志正文：manifest `x-log` → `logMessage` 事件（用户报的「打印日志看不到内容」）。

用户配了「打印日志」的内容，运行日志面板里只有一行「节点完成 · 2 个产出」——
worker 一直原样回传 `message`，缺的是事件流里的**正文通道**，面板只能数 outputs 的键。
本文件钉四件事：

1. 声明了 `x-log` 的命令，成功后**多出一条 `logMessage` 事件**，正文/级别原样带上，
   位置在 `stepCompleted` 之前（先输出正文，再收口节点）；
2. 没声明的命令不产出这条事件（否则面板会被无关输出刷屏）；
3. 级别缺省为 `info`；正文不是字符串时**不发**（宁可少一行，不发出 `{'x': 1}` 这种东西）；
4. `commands/data/log.json` 真的声明了 `x-log` —— 少了这一环，上面三条全绿也没用
   （装配号对不上面板的调用，就是「测试全过、功能全哑」）。
"""

import asyncio
import json
from pathlib import Path

from rpa_core.catalog import load_catalog
from rpa_core.compiler import WorkflowCompiler
from rpa_core.executors import ExecutorRegistry
from rpa_core.executors.base import CommandExecutor
from rpa_core.model.command import CommandManifest, CommandResult
from rpa_core.model.workflow import Workflow
from rpa_core.runtime import Orchestrator

REPO = Path(__file__).resolve().parents[2]


class _ByCommand(CommandExecutor):
    """按命令 id 回传固定 outputs 的替身：本文件判的是编排层事件，不是 worker 行为。"""

    def __init__(self, outputs_by_command: dict[str, dict]):
        self._map = outputs_by_command

    async def execute(self, invocation, cancellation):
        return CommandResult.success(outputs=dict(self._map[invocation.command_id]))


def _manifest(command_id: str, *, log: dict[str, str] | None) -> dict:
    manifest = {
        "id": command_id,
        "version": "1.0.0",
        "executor": "echo",
        "kind": "transform",
        "risk": "read",
        "capabilities": [],
        "resources": [],
        "stability": "stable",
        "effect": {"kind": "pure", "replay": "safe", "idempotency": "none"},
        "input_schema": {"type": "object", "properties": {"message": {"type": "string"}}},
        "output_schema": {
            "type": "object",
            "properties": {"message": {}, "level": {}},
        },
        "errors": ["EXECUTOR_FAILED"],
        "implementation": {"handler": "echo:execute"},
    }
    if log is not None:
        manifest["x-log"] = log
    return manifest


def _run(tmp_path: Path, commands: list[tuple[str, dict | None]], outputs: dict[str, dict]):
    """跑一条「按序调用这些命令」的流程，返回 events.jsonl 里的全部事件。"""
    caps = tmp_path / "commands"
    caps.mkdir()
    for command_id, log in commands:
        # 文件名 = id 的最后一段（catalog 自检：`data.log` → `log.json`）
        (caps / f"{command_id.rsplit('.', 1)[-1]}.json").write_text(
            json.dumps(_manifest(command_id, log=log)), encoding="utf-8"
        )
    raw = {
        "id": "log-message-test",
        "name": "log-message-test",
        "root": {
            "type": "sequence",
            "id": "root",
            "children": [
                {
                    "type": "action",
                    "id": f"n{index}",
                    "command": command_id,
                    "with": {"message": "ignored"},
                }
                for index, (command_id, _) in enumerate(commands, start=1)
            ],
        },
    }
    catalog = load_catalog(caps)
    plan = WorkflowCompiler(catalog).compile(Workflow.model_validate(raw), set())

    async def go():
        runner = Orchestrator(
            catalog, ExecutorRegistry({"echo": _ByCommand(outputs)}), tmp_path / "runs"
        )
        return await runner.run(plan)

    result = asyncio.run(go())
    assert result.status.value == "succeeded", result.error
    path = tmp_path / "runs" / result.run_id / "events.jsonl"
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def _log_events(events: list[dict]) -> list[dict]:
    return [event for event in events if event["type"] == "logMessage"]


def test_declared_command_emits_log_message_before_step_completed(tmp_path):
    events = _run(
        tmp_path,
        [("data.log", {"message": "message", "level": "level"})],
        {"data.log": {"message": "抓到的标题是 东方财富", "level": "warn"}},
    )
    # 顺序是规格：正文在节点收口之前。反过来面板会先看到「完成」再冒出内容，读起来像迟到。
    assert [event["type"] for event in events] == [
        "runStarted",
        "stepStarted",
        "stepAttemptStarted",
        "logMessage",
        "stepCompleted",
        "runFinished",
    ]
    log = _log_events(events)[0]
    assert log["node_id"] == "n1"
    assert log["payload"] == {
        "message": "抓到的标题是 东方财富",
        "level": "warn",
        "command": "data.log",
    }


def test_undeclared_command_emits_no_log_message(tmp_path):
    """没有 x-log 的命令即使 outputs 里有 message，也不该在运行日志里另起一行。"""
    events = _run(
        tmp_path,
        [("data.plain", None)],
        {"data.plain": {"message": "这不是日志", "level": "warn"}},
    )
    assert _log_events(events) == []
    assert "stepCompleted" in [event["type"] for event in events]


def test_missing_level_falls_back_to_info(tmp_path):
    events = _run(
        tmp_path,
        [("data.log", {"message": "message", "level": "level"})],
        {"data.log": {"message": "只有正文"}},
    )
    assert _log_events(events)[0]["payload"]["level"] == "info"


def test_non_text_message_is_not_emitted(tmp_path):
    """正文不是字符串就不发：面板宁可少一行，也不能把 JSON 结构塞进正文列。"""
    events = _run(
        tmp_path,
        [("data.log", {"message": "message", "level": "level"})],
        {"data.log": {"message": {"k": 1}, "level": "info"}},
    )
    assert _log_events(events) == []


def test_real_data_log_manifest_declares_x_log():
    """真 manifest 的声明是这条链的起点：少了它，编排层一条事件都不会发。"""
    raw = json.loads((REPO / "commands" / "data" / "log.json").read_text(encoding="utf-8"))
    manifest = CommandManifest.model_validate(raw)
    assert manifest.x_log == {"message": "message", "level": "level"}
