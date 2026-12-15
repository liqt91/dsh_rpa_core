"""ADR 0026 / S7.1：`data.itemAt` 的端到端契约——刷新场景的「每轮重取 + 按位置取项」。

为什么要在编排器层真跑一条工作流（而不是只测 worker 纯函数）：

- 纯函数只证明 `items[i]` 取对了；证明不了 **跨节点引用** `{{steps.getX.elements}}`
  与 `{{loop.index}}` 在解析后仍是原类型（element 对象 dict 不能被摊成字符串）；
- 也证明不了 `itemAt.item` 整格引用喂给 `browser.click.element` 后，编排器在 schema
  校验**之前**把它兑现成 selector/sessionId（`element` 是 selector 的替代入口）；
- 影刀官方对「页面刷新导致元素失效」的解法正是这套 For 次数循环 + 每轮重取 + 下标取项，
  ADR 0026 §1.5 写「现有能力就能搭」却没有一等取项命令——本用例把这个承诺兑现成实测。
"""

from __future__ import annotations

import asyncio
from pathlib import Path

from rpa_core.catalog import load_catalog
from rpa_core.compiler import WorkflowCompiler
from rpa_core.executors import ExecutorRegistry
from rpa_core.model.command import CommandInvocation, CommandResult, EffectKind, EffectRecord
from rpa_core.model.workflow import Workflow
from rpa_core.runtime import Orchestrator

COMMANDS = Path(__file__).resolve().parents[2] / "commands"


class _RecordingExecutor:
    """替身：记录每个命令收到的 inputs；click 补 committed effect 满足副作用证据口径。"""

    def __init__(self) -> None:
        self.seen: list[tuple[str, dict]] = []
        self.round = 0

    async def execute(
        self, invocation: CommandInvocation, cancellation: asyncio.Event
    ) -> CommandResult:
        cmd = invocation.command_id
        inputs = dict(invocation.inputs)
        self.seen.append((cmd, inputs))
        if cmd == "browser.getElements":
            # 每轮返回新的一批元素对象（selector 相同、index 不同），模拟页面刷新后重取。
            self.round += 1
            matched = 3
            elements = [
                {
                    "kind": "browser",
                    "sessionId": "sess",
                    "selector": ".title",
                    "index": i,
                    "matchedCount": matched,
                }
                for i in range(matched)
            ]
            return CommandResult.success(
                outputs={"elements": elements, "count": matched},
                effects=[
                    EffectRecord.committed(
                        invocation, kind=EffectKind.READ, resource="browser.session"
                    )
                ],
            )
        if cmd == "data.itemAt":
            item = inputs["items"][inputs["index"]]
            return CommandResult.success(outputs={"item": item})
        if cmd == "browser.click":
            return CommandResult.success(
                outputs={"matchedCount": 1, "sessionId": "sess"},
                effects=[
                    EffectRecord.committed(
                        invocation, kind=EffectKind.UNSAFE_WRITE, resource="browser.session"
                    )
                ],
            )
        raise AssertionError(f"Unexpected command: {cmd}")

    async def close(self) -> None:
        pass


def _workflow() -> dict:
    """forRange 两轮：每轮重新 getElements → itemAt 按 loop.index 取 → click 该元素对象。"""
    return {
        "id": "refresh-loop",
        "name": "refresh-loop",
        "root": {
            "type": "sequence",
            "id": "root",
            "children": [
                {
                    "type": "forRange",
                    "id": "loop1",
                    "start": 0,
                    "end": 2,
                    "step": 1,
                    "item_var": "i",
                    "children": [
                        {
                            "type": "action",
                            "id": "get1",
                            "command": "browser.getElements",
                            "with": {"selector": ".title"},
                        },
                        {
                            "type": "action",
                            "id": "pick1",
                            "command": "data.itemAt",
                            "with": {
                                "items": "{{steps.get1.outputs.elements}}",
                                "index": "{{loop.index}}",
                            },
                        },
                        {
                            "type": "action",
                            "id": "click1",
                            "command": "browser.click",
                            "with": {
                                "element": "{{steps.pick1.outputs.item}}",
                            },
                        },
                    ],
                }
            ],
        },
    }


def test_refresh_scenario_reget_and_pick_by_index(tmp_path):
    """两轮各自重取列表、按下标取到正确的元素对象、click 拿到兑现后的 selector。"""
    catalog = load_catalog(COMMANDS)
    compiled = WorkflowCompiler(catalog).compile(
        Workflow.model_validate(_workflow()), {"browser.control", "browser.read", "workspace.write"}
    )
    executor = _RecordingExecutor()
    registry = ExecutorRegistry(
        {name: executor for name in ("browser.playwright", "python.worker")}
    )

    orch = Orchestrator(catalog, registry, tmp_path / "runs")
    result = asyncio.run(orch.run(compiled))

    assert result.status.value == "succeeded", result.error
    gets = [inp for cmd, inp in executor.seen if cmd == "browser.getElements"]
    picks = [inp for cmd, inp in executor.seen if cmd == "data.itemAt"]
    clicks = [inp for cmd, inp in executor.seen if cmd == "browser.click"]
    assert len(gets) == len(picks) == len(clicks) == 2, executor.seen
    # 每轮都重新取列表（不是循环外取一次）
    assert executor.round == 2
    # 两轮分别取第 0、1 项；element 对象保型（dict 没被摊成字符串）
    assert [p["index"] for p in picks] == [0, 1], picks
    assert all(isinstance(p["items"], list) for p in picks)
    assert [c["element"]["index"] for c in clicks] == [0, 1]
    # element 在 schema 校验前已兑现成 selector/sessionId
    assert all(c["selector"] == ".title" for c in clicks)


def test_item_at_out_of_range_fails_closed(tmp_path):
    """index 超界 → 硬失败，不静默取首项（对齐 ElementValue 越界口径）。"""
    wf = _workflow()
    inner = wf["root"]["children"][0]["children"]
    inner[1]["with"]["index"] = 99  # 超出命中集
    catalog = load_catalog(COMMANDS)
    compiled = WorkflowCompiler(catalog).compile(
        Workflow.model_validate(wf), {"browser.control", "browser.read", "workspace.write"}
    )
    executor = _RecordingExecutor()
    registry = ExecutorRegistry(
        {name: executor for name in ("browser.playwright", "python.worker")}
    )
    result = asyncio.run(Orchestrator(catalog, registry, tmp_path / "runs").run(compiled))
    assert result.status.value == "failed"
    assert "out of range" in result.error["message"]
    assert not [1 for cmd, _ in executor.seen if cmd == "browser.click"]
