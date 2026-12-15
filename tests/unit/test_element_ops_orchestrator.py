"""ADR 0026 / S7.2：hover / setValue / setAttribute 的 element 入口编排器契约。

S4 只验了 click —— 三条新命令虽然复用同一套 `expand_element_inputs`，但各自 manifest
的 `required` 不同（setValue 还要 value、setAttribute 还要 name+value），必须单独证明
「只给 element、不给 selector」不会在 schema 校验层被判缺参，且执行器拿到 matchIndex。
"""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from rpa_core.catalog import load_catalog
from rpa_core.compiler import WorkflowCompiler
from rpa_core.executors import ExecutorRegistry
from rpa_core.model.command import CommandInvocation, CommandResult, EffectKind, EffectRecord
from rpa_core.model.workflow import Workflow
from rpa_core.runtime import Orchestrator

COMMANDS = Path(__file__).resolve().parents[2] / "commands"

_EXTRA = {
    "browser.setValue": {"value": "hello"},
    "browser.setAttribute": {"name": "data-x", "value": "y"},
}


class _RecordingExecutor:
    def __init__(self) -> None:
        self.seen: list[tuple[str, dict]] = []

    async def execute(
        self, invocation: CommandInvocation, cancellation: asyncio.Event
    ) -> CommandResult:
        cmd = invocation.command_id
        inputs = dict(invocation.inputs)
        self.seen.append((cmd, inputs))
        outputs = {"matchedCount": 1}
        if cmd == "browser.hover":
            outputs["sessionId"] = "sess"
        return CommandResult.success(
            outputs=outputs,
            effects=[
                EffectRecord.committed(
                    invocation, kind=EffectKind.UNSAFE_WRITE, resource="browser.session"
                )
            ],
        )

    async def close(self) -> None:
        pass


@pytest.mark.parametrize("cmd", ["browser.hover", "browser.setValue", "browser.setAttribute"])
def test_element_only_satisfies_required_and_keeps_extra_fields(tmp_path, cmd):
    with_ = {"element": {
        "kind": "browser", "sessionId": "sess", "selector": ".title",
        "index": 2, "matchedCount": 4,
    }, **_EXTRA.get(cmd, {})}
    wf = {
        "id": "elem-ops", "name": "elem-ops",
        "inputs": {"el": {}},
        "root": {"type": "sequence", "id": "root", "children": [
            {"type": "action", "id": "op1", "command": cmd, "with": with_},
        ]},
    }
    catalog = load_catalog(COMMANDS)
    compiled = WorkflowCompiler(catalog).compile(
        Workflow.model_validate(wf), {"browser.control", "browser.read"}
    )
    executor = _RecordingExecutor()
    registry = ExecutorRegistry({"browser.playwright": executor})
    result = asyncio.run(Orchestrator(catalog, registry, tmp_path / "runs").run(compiled))
    assert result.status.value == "succeeded", result.error
    assert len(executor.seen) == 1
    seen_cmd, inputs = executor.seen[0]
    assert seen_cmd == cmd
    assert inputs["selector"] == ".title"
    assert inputs["sessionId"] == "sess"
    for key, value in _EXTRA.get(cmd, {}).items():
        assert inputs[key] == value
