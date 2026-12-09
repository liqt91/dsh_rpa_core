import asyncio
import json

from rpa_core.catalog import CommandCatalog, load_catalog
from rpa_core.compiler import WorkflowCompiler
from rpa_core.executors import ExecutorRegistry
from rpa_core.executors.base import CommandExecutor
from rpa_core.model.command import CommandResult, EffectKind, EffectRecord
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
    """output_aliases 节点输出存入 variables；后续节点经 {{var}} 引用别名。"""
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
                    "with": {"ref": "{{web}}"},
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
    # EchoExecutor 返回 consumer 收到的 ref（={{web}} 别名解析值）
    assert consumer_events[-1]["payload"]["outputs"]["value"] == "sess-abc"


def test_javascript_reference_reaches_executor_as_literal(tmp_path):
    """真实编排链：manifest 的 x-code 声明必须让执行器收到合法 JS 字面量。"""
    catalog = load_catalog("commands")
    # 加一个流程内用的纯数据命令；它仍走共享 EchoExecutor，不替换浏览器命令的真实声明。
    produce = _manifest("data.produce", {
        "type": "object",
        "properties": {"sessionId": {"type": "string"}},
    })
    (tmp_path / "produce.json").write_text(json.dumps(produce), encoding="utf-8")
    base_catalog = load_catalog("commands")
    catalog = CommandCatalog(
        {**base_catalog, "data.produce": load_catalog(tmp_path)["data.produce"]},
        base_catalog.digest,
    )
    manifest = catalog["browser.executeScript"]
    script_schema = manifest.input_schema["properties"]["script"]
    assert script_schema["x-code"] == "javascript"

    class ScriptEchoExecutor(CommandExecutor):
        seen: list[str] = []

        async def execute(self, invocation, cancellation):
            self.seen.append(invocation.inputs["script"])
            return CommandResult.success(
                outputs={"result": "ok", "sessionId": "07be-abc"},
                effects=[EffectRecord.committed(
                    invocation, kind=EffectKind.UNSAFE_WRITE, resource="browser.session:script"
                )],
            )

    raw = {
        "id": "js-reference-test",
        "name": "js-reference-test",
        "root": {
            "type": "sequence",
            "id": "root",
            "children": [
                {
                    "type": "action",
                    "id": "producer",
                    "command": "data.produce",
                    "output_aliases": {"sessionId": "webpage"},
                    "with": {"sessionId": "07be-abc"},
                },
                {
                    "type": "action",
                    "id": "consumer",
                    "command": "browser.executeScript",
                    "with": {"script": "console.log(123)\nconsole.log({{webpage}})"},
                },
            ],
        },
    }
    plan = WorkflowCompiler(catalog).compile(Workflow.model_validate(raw), {"browser.control"})

    async def run():
        runner = Orchestrator(
            catalog,
            ExecutorRegistry({"echo": EchoExecutor(), "browser.playwright": ScriptEchoExecutor()}),
            tmp_path / "runs",
        )
        return await runner.run(plan)

    result = asyncio.run(run())
    assert result.status.value == "succeeded", result.error
    assert ScriptEchoExecutor.seen == ['console.log(123)\nconsole.log("07be-abc")']


def test_webpage_method_reaches_javascript_executor(tmp_path, monkeypatch):
    """对象产出 → 方法引用 → 扩展载荷：读到的 URL 是字符串字面量，不是函数对象。"""
    from rpa_core.workers.webpage import WebPage

    class MethodWebPage(WebPage):
        seen_tabs = []

        def __init__(self, session_id, tab_id=None):
            super().__init__(session_id, tab_id=tab_id)
            MethodWebPage.seen_tabs.append(tab_id)
            self._ext = type("Ext", (), {
                "tabs_details": lambda _self, _sid, **_kw: {"value": "https://a.test/"},
            })()
            self._client = None

    monkeypatch.setattr("rpa_core.workers.webpage.WebPage", MethodWebPage)
    raw = {
        "id": "webpage-method-runtime",
        "name": "webpage-method-runtime",
        "root": {
            "type": "sequence",
            "id": "root",
            "children": [
                {
                    "type": "action",
                    "id": "open",
                    "command": "browser.navigate",
                    "with": {"browserType": "msedge", "url": "https://a.test/"},
                    "output_aliases": {"sessionId": "webpage"},
                },
                {
                    "type": "action",
                    "id": "eval",
                    "command": "browser.executeScript",
                    "with": {"script": "return {{webpage.get_url()}}"},
                },
            ],
        },
    }
    catalog = load_catalog("commands")
    plan = WorkflowCompiler(catalog).compile(
        Workflow.model_validate(raw), {"browser.control", "process.start"}
    )

    class BrowserStub(CommandExecutor):
        seen = []

        async def execute(self, invocation, cancellation):
            self.seen.append(invocation)
            if invocation.command_id == "browser.navigate":
                return CommandResult.success(
                    outputs={
                        "sessionId": "session-1",
                        "url": "https://a.test/",
                        "resourceType": "webPage",
                    },
                    effects=[EffectRecord.committed(
                        invocation, kind=EffectKind.SESSION, resource="browser.session:session-1",
                        details={"operation": "navigate", "tabId": "123"},
                    )],
                )
            return CommandResult.success(
                outputs={"result": "https://a.test/", "sessionId": "session-1"},
                effects=[EffectRecord.committed(
                    invocation, kind=EffectKind.UNSAFE_WRITE, resource="browser.session:1:script"
                )],
            )

    result = asyncio.run(Orchestrator(
        catalog, ExecutorRegistry({"browser.playwright": BrowserStub()}), tmp_path / "runs"
    ).run(plan))
    assert result.status.value == "succeeded", result.error
    assert BrowserStub.seen[-1].inputs["script"] == 'return "https://a.test/"'
    # 端到端换算也要到位：方法引用拿到的是 tabId，不是会话 UUID
    assert MethodWebPage.seen_tabs == ["123"]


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
                    "with": {"varName": "snapshot", "value": "{{webpage1}}"},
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
    """中文变量名要能从 manifest 校验、编译走到运行期，并被整串 / 混排两种形态读到。

    只放宽 manifest 的 pattern 会让流程存得进、跑不通（或引用不到），所以这里走
    「定义 → 整串引用 → 混排引用 → 重赋值」整条链，并在 checkpoint 里看最终值。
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
                    "with": {"varName": "普通结果", "value": "{{测试变量}}"},
                },
                {
                    "type": "action",
                    "id": "fx",
                    "command": "data.setVar",
                    "with": {"varName": "混排结果", "value": "值={{测试变量}}"},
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
    assert variables["混排结果"] == "值=你好"


def test_object_values_survive_as_values_not_text(tmp_path):
    """M131 S0：对象值（列表 / 字典）能当**值**在变量与参数之间往返，不被字符串化。

    这是「数据处理集」35 条指令的地基：`text.join` 要拿真列表、`dict.set` 要拿真字典、
    `json.stringify` 要拿真对象。地基若靠「转成 JSON 文本再各自解析」凑，就会出现
    「`"1"` 与 `1`」「`["a"]` 与 `"a"`」这类安静的类型漂移（任务单 §风险第一条）。

    本用例走**真实编排器 + 真子进程 worker**，一次性钉住四件事：

    1. `x-var-write` 写进 variables 的列表/字典保持原类型（checkpoint 是落盘事实，不是内存）；
    2. 没声明 `x-fx` 的 `type: array` 参数也能整串引用取值（`resolve` 口径保类型）；
    3. 值真的以数组形状过了 input_schema 校验并抵达 worker（`count` 取自数组长度）；
    4. 混排文本仍按 `ref_to_text` 摊成 JSON 文本——「变成文本」必须是因为用户写了混排，
       不是因为管线见不得对象。
    """
    from pathlib import Path

    from rpa_core.executors.python_worker import PythonWorkerExecutor

    root = Path(__file__).resolve().parents[2]
    catalog = load_catalog(root / "commands")
    raw = {
        "id": "object-value-model",
        "name": "object-value-model",
        "root": {
            "type": "sequence",
            "id": "root",
            "children": [
                {
                    "type": "action",
                    "id": "make-list",
                    "command": "data.setVar",
                    "with": {
                        "varName": "清单",
                        "varType": "array",
                        "value": ["a", "b", {"k": 2}],
                    },
                },
                {
                    "type": "action",
                    "id": "read-list",
                    "command": "data.limit",
                    "with": {"items": "{{清单}}", "count": 2},
                },
                {
                    "type": "action",
                    "id": "make-dict",
                    "command": "data.setVar",
                    "with": {"varName": "字典", "varType": "object", "value": {"k": [1, 2]}},
                },
                {
                    "type": "action",
                    "id": "read-dict",
                    "command": "data.setVar",
                    "with": {"varName": "直接引用", "varType": "object", "value": "{{字典}}"},
                },
                {
                    "type": "action",
                    "id": "mixed",
                    "command": "data.setVar",
                    "with": {"varName": "混排", "varType": "string", "value": "共{{清单}}"},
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
    run_dir = tmp_path / "runs" / result.run_id
    checkpoint = json.loads((run_dir / "checkpoint.json").read_text(encoding="utf-8"))
    variables = checkpoint["scopes"]["variables"]
    assert variables["清单"] == ["a", "b", {"k": 2}]
    assert variables["字典"] == {"k": [1, 2]}
    assert variables["直接引用"] == {"k": [1, 2]}
    # 混排是「用户要文本」的显式动作 ⇒ 按 ref_to_text 摊成 JSON，而不是被管线悄悄转掉
    assert variables["混排"] == '共["a", "b", {"k": 2}]'

    # 数组真的走到了 worker：limit 的 count 是切片后长度，值被切对才可能相等
    steps = {}
    for line in (run_dir / "events.jsonl").read_text(encoding="utf-8").splitlines():
        event = json.loads(line)
        if event.get("type") == "stepCompleted":
            steps[event["node_id"]] = event["payload"]
    assert steps["read-list"]["outputs"] == {"items": ["a", "b"], "count": 2}
