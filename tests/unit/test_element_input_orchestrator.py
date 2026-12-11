"""ADR 0026 S4：`element` 作为 `selector` 替代入口的**运行期**契约。

为什么要单独一条编排器层用例（而不是只靠编译期 + 执行器单测）：

- 编译期只判「键集合」（`element` 满足 required），不碰运行期 schema 校验；
- 执行器单测（`tests/commands/harness.py`）**绕过编排器**，直接喂 inputs——
  它证明不了「只写 element 的合法节点不会被 `additionalProperties: false` 判缺参」；
- 而这正是本次最容易静默坏掉的一环：`required` 里留着 selector、schema 又封闭键集，
  一旦忘了在校验前兑现替代关系，用户看到的是「缺必填 selector」——**参数面板上明明填了**。

口径：`element` 展开成 selector/sessionId 发生在 **schema 校验之前**（编排器），
`index` → `_matchIndex` 发生在**校验之后**（执行器）——后者在校验前塞会被封闭键集拒绝。
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from rpa_core.catalog import load_catalog
from rpa_core.compiler import WorkflowCompiler
from rpa_core.executors import ExecutorRegistry
from rpa_core.model.command import CommandInvocation, CommandResult, EffectKind, EffectRecord
from rpa_core.model.errors import ErrorCode
from rpa_core.model.workflow import Workflow
from rpa_core.runtime import Orchestrator

COMMANDS = Path(__file__).resolve().parents[2] / "commands"


class _RecordingExecutor:
    """替身：只记录收到的 inputs，避免真起浏览器（本用例只验输入契约）。"""

    def __init__(self) -> None:
        self.seen: list[dict] = []

    async def execute(
        self, invocation: CommandInvocation, cancellation: asyncio.Event
    ) -> CommandResult:
        self.seen.append(dict(invocation.inputs))
        # click 声明的是 unsafe-write，编排器要求「有副作用就得有证据」——
        # 替身必须补一条 committed effect，否则会以 INVALID_OUTPUT 收场（与参数无关）。
        return CommandResult.success(
            outputs={"matchedCount": 1, "sessionId": "sess"},
            effects=[
                EffectRecord.committed(
                    invocation, kind=EffectKind.UNSAFE_WRITE, resource="browser.session"
                )
            ],
        )

    async def close(self) -> None:  # pragma: no cover - 收尾接口
        return None


def _catalog(tmp_path: Path) -> Path:
    """只放一份 click.json，executor 换成替身名——其余（required/封闭键集）原样保留。"""
    root = tmp_path / "commands"
    (root / "browser").mkdir(parents=True, exist_ok=True)
    manifest = json.loads((COMMANDS / "browser" / "click.json").read_text(encoding="utf-8"))
    manifest["executor"] = "fake.recording"
    (root / "browser" / "click.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return root


def _element(index: int = 1, matched: int = 3, selector: str = ".title") -> dict:
    return {
        "kind": "browser",
        "sessionId": "sess",
        "selector": selector,
        "index": index,
        "matchedCount": matched,
    }


def _workflow(element_value: object, extra_with: dict | None = None) -> dict:
    body = {"element": element_value}
    body.update(extra_with or {})
    return {
        "id": "element-input-demo",
        "name": "element-input-demo",
        "inputs": {"el": {}},
        "root": {
            "type": "sequence",
            "id": "root",
            "children": [
                {
                    "type": "action",
                    "id": "click1",
                    "command": "browser.click",
                    "with": body,
                }
            ],
        },
    }


def _run(tmp_path: Path, workflow: dict):
    catalog = load_catalog(_catalog(tmp_path))
    plan = WorkflowCompiler(catalog).compile(
        Workflow.model_validate(workflow), {"browser.control", "workspace.write"}
    )
    executor = _RecordingExecutor()

    async def run():
        runner = Orchestrator(
            catalog, ExecutorRegistry({"fake.recording": executor}), tmp_path / "runs"
        )
        return await runner.run(plan, inputs={"el": _element()})

    return asyncio.run(run()), executor


def test_element_only_satisfies_required_selector_at_runtime(tmp_path):
    """只写 `element` 的节点必须真的跑起来：展开后的 selector/sessionId 进到执行器。

    这条是 S4 的主判据——它红了意味着「参数面板能填、流程编译过、一跑就报缺 selector」。
    """
    result, executor = _run(tmp_path, _workflow("{{inputs.el}}"))
    assert result.status.value == "succeeded", result.error
    assert executor.seen, "执行器没被调用，说明在校验层就被拦了"
    inputs = executor.seen[0]
    assert inputs["selector"] == ".title"
    assert inputs["sessionId"] == "sess"
    # index 不在这里：`_matchIndex` 由浏览器执行器在**校验后**注入（封闭键集不允许提前塞）
    assert "_matchIndex" not in inputs


def test_out_of_range_element_fails_before_executor(tmp_path):
    """越界必须在编排器层就死掉，且不许静默取第 0 个。"""
    catalog = load_catalog(_catalog(tmp_path))
    plan = WorkflowCompiler(catalog).compile(
        Workflow.model_validate(_workflow("{{inputs.el}}")),
        {"browser.control", "workspace.write"},
    )
    executor = _RecordingExecutor()

    async def run():
        runner = Orchestrator(
            catalog, ExecutorRegistry({"fake.recording": executor}), tmp_path / "runs"
        )
        return await runner.run(plan, inputs={"el": _element(index=99)})

    bad = asyncio.run(run())
    assert bad.status.value == "failed", bad.status
    # 运行结果里的 error 是结构化 dict（code/message/details），不是 RpaError 实例
    assert bad.error is not None and bad.error["code"] == ErrorCode.INVALID_INPUT
    assert "越界" in bad.error["message"]
    assert not executor.seen, "越界项不该走到执行器"


@pytest.mark.parametrize(
    ("extra_with", "fragment"),
    [
        ({"selector": "#other"}, "不能同时提供"),
        ({"selector": ".title"}, None),  # 同一个定位值 = 幂等重放，必须放行
    ],
)
def test_explicit_selector_conflict_rule(tmp_path, extra_with, fragment):
    """冲突口径是「**不同**才报错」——编排器自己写回的 selector 不许反过来被判冲突。"""
    result, executor = _run(tmp_path, _workflow("{{inputs.el}}", extra_with))
    if fragment is None:
        assert result.status.value == "succeeded", result.error
        assert executor.seen[0]["selector"] == ".title"
        return
    assert result.status.value == "failed", result.status
    assert fragment in result.error["message"]
    assert not executor.seen
