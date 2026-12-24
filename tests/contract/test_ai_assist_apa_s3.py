"""M139 APA-S3：真实校验、有界修复、DraftInterrupt 与 Provider 决策。"""

from __future__ import annotations

import json
from copy import deepcopy
from pathlib import Path

import pytest

pytest.importorskip("langgraph")
pytest.importorskip("langgraph.checkpoint.sqlite")

from rpa_core.ai_assist import (  # noqa: E402
    ActionJournal,
    AgentBudget,
    AgentState,
    FakeDecisionProvider,
    FakeModelProvider,
    FakeReply,
    GenerationRequest,
    NextAction,
    ProviderConfig,
    ProviderError,
    RunScope,
    ToolResult,
    build_capability_package,
)
from rpa_core.ai_assist.langgraph_agent import (  # noqa: E402
    ReadOnlyAgentRuntime,
    run_exploration,
)
from rpa_core.ai_assist.real_provider import (  # noqa: E402
    OpenAICompatibleProvider,
    build_decision_messages,
)
from rpa_core.catalog import load_catalog  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
CATALOG = load_catalog(ROOT / "commands")
GOAL = "用 data.log 记录 APA-S3 测试消息"
PACKAGE = build_capability_package(
    CATALOG,
    allowed_commands={"data.log"},
    element_param_keys=("selector", "locator"),
)


def valid_document() -> dict:
    return {
        "kind": "workflow_draft",
        "catalog_digest": CATALOG.digest,
        "goal_spec": {
            "goal": GOAL,
            "inputs": {},
            "fields": ["message"],
            "output_format": "text",
        },
        "acceptance_spec": [{"predicate": "log_written", "target": "日志节点"}],
        "element_requests": [],
        "questions": [],
        "workflow": {
            "schema_version": "1.0",
            "id": "apa-s3-log",
            "name": "APA-S3 日志",
            "inputs": {},
            "root": {
                "type": "sequence",
                "id": "root",
                "children": [{
                    "type": "action",
                    "id": "write-log",
                    "command": "data.log",
                    "with": {"message": "APA-S3", "level": "info"},
                }],
            },
        },
        "unresolved": [],
    }


def invalid_document() -> dict:
    document = deepcopy(valid_document())
    document["workflow"]["root"]["children"][0]["command"] = "browser.fly"
    return document


def action(kind: str, action_id: str, version: int) -> dict:
    args = {"goal": GOAL} if kind == "generate_draft" else {}
    if kind == "repair_draft":
        args = {"validation_errors": ["latest validation error"]}
    return {
        "kind": kind,
        "action_id": action_id,
        "state_version": version,
        "args": args,
        "reason": "生成或修复草稿",
    }


class FakeAgentProvider:
    def __init__(self, decisions: list[dict], scenarios):
        self.decision_provider = FakeDecisionProvider(decisions)
        self.model_provider = FakeModelProvider(scenarios)

    @property
    def decision_calls(self):
        return self.decision_provider.calls

    @property
    def model_calls(self):
        return self.model_provider.calls

    def decide(self, state: AgentState):
        return self.decision_provider.decide(state)

    def generate(self, request: GenerationRequest) -> str:
        return self.model_provider.generate(request)


def no_page(url: str, timeout_seconds: int) -> dict:
    raise AssertionError("纯 data.log 草稿不应调用页面工具")


def run_s3(tmp_path: Path, provider: FakeAgentProvider, *, resume=None, budget=None) -> dict:
    kwargs = {
        "provider": provider,
        "probe_fn": no_page,
        "snapshot_fn": no_page,
        "catalog": CATALOG,
        "package": PACKAGE,
        "provider_name": "fake",
        "model_name": "fake-model",
        "budget": budget,
    }
    if resume is None:
        return run_exploration(
            tmp_path / "agent.sqlite",
            "thread-s3",
            goal=GOAL,
            scope=RunScope(
                session_id="s1",
                tab_id=1,
                allowed_origins=["https://demo.test"],
            ),
            **kwargs,
        )
    return run_exploration(
        tmp_path / "agent.sqlite",
        "thread-s3",
        resume=resume,
        **kwargs,
    )


def test_valid_generation_reaches_ready_draft_review(tmp_path: Path) -> None:
    provider = FakeAgentProvider(
        [action("generate_draft", "g1", 0)],
        {("create", GOAL): [FakeReply(raw=valid_document())]},
    )
    result = run_s3(tmp_path, provider)
    assert result["status"] == "interrupted"
    assert result["interrupt"]["kind"] == "draft_review"
    assert result["review"]["status"] == "ready"
    assert result["review"]["validation"] == {
        "ok": True,
        "status": "ready",
        "repair_rounds": 0,
    }
    assert result["agent"]["ready"] is True
    assert len(provider.decision_calls) == 1
    assert len(provider.model_calls) == 1
    record = ActionJournal(tmp_path / "agent.actions.sqlite").records()[0]
    assert record.status == "succeeded"
    assert json.loads(record.result.output["raw"])["kind"] == "workflow_draft"


def test_invalid_generation_is_repaired_with_real_error_and_zero_model_validation(
    tmp_path: Path,
) -> None:
    provider = FakeAgentProvider(
        [
            action("generate_draft", "g1", 0),
            action("repair_draft", "r1", 1),
        ],
        {
            ("create", GOAL): [
                FakeReply(raw=invalid_document()),
                FakeReply(raw=valid_document()),
            ],
        },
    )
    result = run_s3(tmp_path, provider)
    assert result["review"]["status"] == "ready"
    assert result["review"]["validation"]["repair_rounds"] == 1
    assert len(provider.model_calls) == 2
    repair = provider.model_calls[1]
    assert repair.mode == "create"
    assert repair.repair_round == 1
    assert "unknown_command" in repair.validation_errors[0]
    assert result["agent"]["usage"]["repairs"] == 1


def test_two_failed_repairs_stop_before_another_decision_or_model_call(tmp_path: Path) -> None:
    provider = FakeAgentProvider(
        [
            action("generate_draft", "g1", 0),
            action("repair_draft", "r1", 1),
            action("repair_draft", "r2", 2),
        ],
        {
            ("create", GOAL): [
                FakeReply(raw=invalid_document()),
                FakeReply(raw=invalid_document()),
                FakeReply(raw=invalid_document()),
            ],
        },
    )
    result = run_s3(tmp_path, provider)
    assert result["status"] == "stopped"
    assert result["stop"] == {"code": "REPAIR_LIMIT_EXCEEDED"}
    assert result["agent"]["ready"] is False
    assert len(provider.decision_calls) == 3
    assert len(provider.model_calls) == 3
    assert "unknown_command" in result["validation_errors"][0]


def test_provider_failure_is_not_a_ready_draft(tmp_path: Path) -> None:
    provider = FakeAgentProvider(
        [action("generate_draft", "g1", 0)],
        {
            ("create", GOAL): [
                FakeReply(error=ProviderError("timeout", "模型超时")),
            ]
        },
    )
    result = run_s3(tmp_path, provider)
    assert result["status"] == "stopped"
    assert result["stop"] == {"code": "timeout"}
    assert result["agent"]["ready"] is False
    assert result["review"] is None
    assert ActionJournal(tmp_path / "agent.actions.sqlite").records()[0].status == "failed"


def test_unresolved_model_draft_cannot_claim_ready(tmp_path: Path) -> None:
    document = valid_document()
    document["unresolved"] = ["clarify:日志级别是否需要调整？"]
    provider = FakeAgentProvider(
        [action("generate_draft", "g1", 0)],
        {("create", GOAL): [FakeReply(raw=document)]},
    )
    result = run_s3(tmp_path, provider)
    assert result["review"]["status"] == "needs_clarification"
    assert result["agent"]["ready"] is False


def test_completed_generation_is_reused_without_second_model_call(tmp_path: Path) -> None:
    journal = ActionJournal(tmp_path / "actions.sqlite")
    provider = FakeAgentProvider(
        [],
        {("create", GOAL): [FakeReply(raw=valid_document())]},
    )
    runtime = ReadOnlyAgentRuntime(
        provider,
        journal,
        no_page,
        no_page,
        AgentBudget(),
        catalog=CATALOG,
        package=PACKAGE,
    )
    current = AgentState()
    scope = RunScope(
        session_id="s1",
        tab_id=1,
        allowed_origins=["https://demo.test"],
    )
    authorized = runtime.gate.authorize(action("generate_draft", "g1", 0), current, scope)
    raw = json.dumps(valid_document(), ensure_ascii=False)
    result = ToolResult(
        action_id="g1",
        state_version=0,
        status="succeeded",
        output={"raw": raw},
    )
    journal.complete(result)
    graph_state = {
        "goal": GOAL,
        "package": PACKAGE.model_dump(mode="json"),
        "clarifications": [],
        "validation_errors": [],
        "observations": [],
        "authorized": {
            "action": authorized.action.model_dump(mode="json"),
            "timeout_seconds": authorized.timeout_seconds,
        },
    }
    resumed = runtime.draft(graph_state)
    assert resumed["raw_draft"] == raw
    assert provider.model_calls == []

    other = runtime.gate.authorize(action("generate_draft", "g2", 0), current, scope)
    journal.mark_running("g2")
    graph_state["authorized"] = {
        "action": other.action.model_dump(mode="json"),
        "timeout_seconds": other.timeout_seconds,
    }
    assert runtime.draft(graph_state)["stop"] == {"code": "ACTION_RECOVERY_REQUIRED"}
    assert provider.model_calls == []


def test_real_provider_decision_uses_restricted_json_schema_and_does_not_execute() -> None:
    payloads = []
    document = action("generate_draft", "g-real", 3)

    def transport(url: str, payload: dict, headers: dict, timeout: float) -> str:
        payloads.append(payload)
        return json.dumps({
            "choices": [{"message": {"content": json.dumps(document)}}],
        })

    provider = OpenAICompatibleProvider(
        ProviderConfig(
            base_url="https://provider.test/v1",
            api_key="secret",
            model="decision-test",
            structured_output="json_schema",
        ),
        transport=transport,
    )
    state = AgentState(
        state_version=3,
        decision_context={"phase": "drafting", "goal": GOAL},
    )
    assert provider.decide(state) == document
    payload = payloads[0]
    assert payload["response_format"]["type"] == "json_schema"
    assert payload["response_format"]["json_schema"]["name"] == "next_action"
    assert payload["response_format"]["json_schema"]["strict"] is True
    assert payload["response_format"]["json_schema"]["schema"] == NextAction.model_json_schema()
    user = json.loads(payload["messages"][1]["content"])
    assert user["state_version"] == 3
    assert set(user["action_argument_schemas"]) == {
        "probe_page",
        "snapshot_page",
        "request_element",
        "verify_element",
        "generate_draft",
        "repair_draft",
        "ask_user",
        "finish",
    }
    assert "不可信数据" in payload["messages"][0]["content"]


def test_real_provider_decision_rejects_non_object_json() -> None:
    def transport(url: str, payload: dict, headers: dict, timeout: float) -> str:
        return json.dumps({"choices": [{"message": {"content": "[]"}}]})

    provider = OpenAICompatibleProvider(
        ProviderConfig(
            base_url="https://provider.test/v1",
            api_key="secret",
            model="decision-test",
        ),
        transport=transport,
    )
    with pytest.raises(ProviderError) as caught:
        provider.decide(AgentState())
    assert caught.value.code == "invalid_response"


def test_decision_prompt_separates_read_only_and_drafting_rules() -> None:
    read_only = build_decision_messages(AgentState(decision_context={"phase": "read_only"}))
    drafting = build_decision_messages(
        AgentState(
            state_version=2,
            validation_failed=True,
            decision_context={
                "phase": "drafting",
                "validation_errors": ["unknown_command: browser.fly"],
            },
        )
    )
    assert "不得 generate_draft/repair_draft" in read_only[0]["content"]
    assert "validation_failed=true" in drafting[0]["content"]
    facts = json.loads(drafting[1]["content"])
    assert facts["state_version"] == 2
    assert facts["validation_errors"] == ["unknown_command: browser.fly"]
