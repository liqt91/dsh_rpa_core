"""M139 APA-S1：受限动作、确定性策略门与 SQLite 动作日志。"""

from pathlib import Path
from typing import get_args

import pytest
from pydantic import ValidationError

from rpa_core.ai_assist import (
    ACTION_ARG_MODELS,
    ActionJournal,
    ActionKind,
    AgentBudget,
    AgentError,
    AgentState,
    DecisionNode,
    FakeDecisionProvider,
    FakeModelError,
    PolicyGate,
    RunScope,
    ToolResult,
    parse_next_action,
)

URL = "https://demo.test/start"
EXPECTED_ACTIONS = {
    "probe_page",
    "snapshot_page",
    "request_element",
    "verify_element",
    "generate_draft",
    "repair_draft",
    "ask_user",
    "finish",
}


def raw_action(
    kind: str = "probe_page",
    action_id: str = "a1",
    state_version: int = 0,
    args: dict | None = None,
) -> dict:
    if args is None:
        args = {"url": URL} if kind in {"probe_page", "snapshot_page"} else {}
    return {
        "kind": kind,
        "action_id": action_id,
        "state_version": state_version,
        "args": args,
        "reason": "测试动作",
    }


def state() -> AgentState:
    return AgentState(authorized_probe_url=URL)


def scope() -> RunScope:
    return RunScope(
        session_id="s1",
        tab_id=7,
        allowed_origins=["https://demo.test"],
    )


def gate(tmp_path: Path, budget: AgentBudget | None = None) -> PolicyGate:
    return PolicyGate(ActionJournal(tmp_path / "actions.sqlite"), budget)


def expect_code(code: str, call) -> None:
    with pytest.raises(AgentError) as caught:
        call()
    assert caught.value.code == code


def test_action_contract_is_closed_and_matches_argument_registry() -> None:
    assert set(get_args(ActionKind)) == EXPECTED_ACTIONS
    assert set(ACTION_ARG_MODELS) == EXPECTED_ACTIONS


def test_fake_decision_provider_runs_through_policy_and_starts_journal(
    tmp_path: Path,
) -> None:
    provider = FakeDecisionProvider([raw_action()])
    policy = gate(tmp_path, AgentBudget(tool_timeout_seconds=7))
    current = state()
    authorized = DecisionNode(provider, policy).decide(current, scope())
    assert authorized.action.kind == "probe_page"
    assert authorized.action.args == {"url": URL}
    assert authorized.timeout_seconds == 7
    assert len(provider.calls) == 1
    assert policy.journal.get("a1").status == "started"
    assert current.usage.decisions == 1
    assert current.usage.actions == 1
    assert current.usage.page_probes == 1


@pytest.mark.parametrize(
    ("kind", "code"),
    [
        ("unknown_tool", "UNKNOWN_ACTION"),
        ("apply", "ACTION_NOT_ALLOWED"),
        ("run", "ACTION_NOT_ALLOWED"),
        ("apply_workflow", "ACTION_NOT_ALLOWED"),
        ("run_workflow", "ACTION_NOT_ALLOWED"),
    ],
)
def test_unknown_and_runtime_actions_are_rejected(kind: str, code: str) -> None:
    expect_code(code, lambda: parse_next_action(raw_action(kind)))


@pytest.mark.parametrize(
    "patch",
    [
        {"action_id": ""},
        {"action_id": "bad id"},
        {"state_version": -1},
        {"ready": True},
        {"applied": True},
    ],
)
def test_invalid_envelope_and_forged_system_state_are_rejected(patch: dict) -> None:
    raw = raw_action("finish") | patch
    expect_code("ACTION_SCHEMA_INVALID", lambda: parse_next_action(raw))


@pytest.mark.parametrize(
    ("kind", "args"),
    [
        ("probe_page", {}),
        ("probe_page", {"url": "ftp://demo.test/file"}),
        ("snapshot_page", {"url": "not-a-url"}),
        ("verify_element", {"url": URL}),
        ("generate_draft", {"goal": ""}),
        ("repair_draft", {"validation_errors": []}),
        ("ask_user", {"questions": []}),
        ("finish", {"ready": True}),
    ],
)
def test_each_action_uses_its_own_argument_schema(kind: str, args: dict) -> None:
    expect_code("ACTION_ARGS_INVALID", lambda: parse_next_action(raw_action(kind, args=args)))


def test_stale_state_version_is_rejected_before_action_starts(tmp_path: Path) -> None:
    policy = gate(tmp_path)
    expect_code(
        "STALE_STATE_VERSION",
        lambda: policy.authorize(raw_action(state_version=1), state(), scope()),
    )
    assert policy.journal.get("a1") is None


def test_repair_requires_a_failed_draft_validation(tmp_path: Path) -> None:
    policy = gate(tmp_path)
    raw = raw_action("repair_draft", args={"validation_errors": ["BAD_AST"]})
    expect_code(
        "INVALID_STATE_TRANSITION",
        lambda: policy.authorize(raw, state(), scope()),
    )
    current = state()
    current.has_draft = True
    current.validation_failed = True
    assert policy.authorize(raw, current, scope()).action.kind == "repair_draft"
    assert current.usage.repairs == 1


def test_finish_requires_system_ready_and_terminal_state_rejects_more_actions(
    tmp_path: Path,
) -> None:
    policy = gate(tmp_path)
    current = state()
    expect_code(
        "READY_NOT_SATISFIED",
        lambda: policy.authorize(raw_action("finish"), current, scope()),
    )
    current.ready = True
    policy.authorize(raw_action("finish"), current, scope())
    assert current.finished is True
    expect_code(
        "INVALID_STATE_TRANSITION",
        lambda: policy.authorize(raw_action(action_id="a2"), current, scope()),
    )


@pytest.mark.parametrize("kind", ["probe_page", "snapshot_page", "verify_element"])
def test_page_actions_require_explicit_url_authorization(
    tmp_path: Path,
    kind: str,
) -> None:
    args = {"url": URL}
    if kind == "verify_element":
        args["name"] = "搜索框"
    current = AgentState()
    expect_code(
        "PAGE_PROBE_AUTH_REQUIRED",
        lambda: gate(tmp_path).authorize(raw_action(kind, args=args), current, scope()),
    )


def test_new_url_requires_new_authorization_even_on_same_origin(tmp_path: Path) -> None:
    new_url = "https://demo.test/other"
    expect_code(
        "PAGE_PROBE_AUTH_REQUIRED",
        lambda: gate(tmp_path).authorize(
            raw_action(args={"url": new_url}),
            state(),
            scope(),
        ),
    )


def test_authorized_url_still_requires_origin_in_run_scope(tmp_path: Path) -> None:
    external = "https://outside.test/start"
    current = AgentState(authorized_probe_url=external)
    expect_code(
        "ORIGIN_NOT_ALLOWED",
        lambda: gate(tmp_path).authorize(
            raw_action(args={"url": external}),
            current,
            scope(),
        ),
    )


def test_decision_budget_is_fail_closed(tmp_path: Path) -> None:
    current = state()
    policy = gate(tmp_path, AgentBudget(max_decisions=1))
    policy.note_decision(current)
    expect_code("BUDGET_EXCEEDED", lambda: policy.note_decision(current))
    assert current.usage.decisions == 1


@pytest.mark.parametrize(
    ("budget", "kind", "usage_field", "prepare"),
    [
        ({"max_actions": 1}, "generate_draft", "actions", "none"),
        ({"max_model_calls": 1}, "generate_draft", "model_calls", "none"),
        ({"max_page_probes": 1}, "probe_page", "page_probes", "none"),
        ({"max_repairs": 1}, "repair_draft", "repairs", "repair"),
    ],
)
def test_every_action_budget_stops_before_journal_write(
    tmp_path: Path,
    budget: dict,
    kind: str,
    usage_field: str,
    prepare: str,
) -> None:
    current = state()
    setattr(current.usage, usage_field, 1)
    if prepare == "repair":
        current.has_draft = True
        current.validation_failed = True
    args = {"goal": "目标"} if kind == "generate_draft" else None
    if kind == "repair_draft":
        args = {"validation_errors": ["BAD_AST"]}
    raw = raw_action(kind, args=args)
    policy = gate(tmp_path, AgentBudget(**budget))
    expect_code("BUDGET_EXCEEDED", lambda: policy.authorize(raw, current, scope()))
    assert policy.journal.get("a1") is None
    assert getattr(current.usage, usage_field) == 1


def test_duplicate_action_id_is_rejected_by_policy_and_database(tmp_path: Path) -> None:
    journal = ActionJournal(tmp_path / "actions.sqlite")
    policy = PolicyGate(journal)
    current = state()
    authorized = policy.authorize(raw_action(), current, scope())
    expect_code(
        "DUPLICATE_ACTION_ID",
        lambda: policy.authorize(raw_action(), current, scope()),
    )
    expect_code("DUPLICATE_ACTION_ID", lambda: journal.begin(authorized.action, scope()))
    assert current.usage.actions == 1
    assert journal.get("a1").status == "started"


def test_completed_result_is_durable_and_consumed_after_reopen(tmp_path: Path) -> None:
    path = tmp_path / "actions.sqlite"
    journal = ActionJournal(path)
    policy = PolicyGate(journal)
    policy.authorize(raw_action(), state(), scope())
    result = ToolResult(
        action_id="a1",
        state_version=0,
        status="succeeded",
        output={"title": "首页"},
        evidence_refs=["evidence/a1.json"],
    )
    journal.complete(result)
    reopened = ActionJournal(path)
    assert reopened.get("a1").status == "succeeded"
    assert reopened.result_for_resume("a1") == result


def test_failed_result_is_durable_and_does_not_trigger_retry(tmp_path: Path) -> None:
    path = tmp_path / "actions.sqlite"
    journal = ActionJournal(path)
    PolicyGate(journal).authorize(raw_action(), state(), scope())
    result = ToolResult(
        action_id="a1",
        state_version=0,
        status="failed",
        error_code="CHANNEL_OFFLINE",
    )
    journal.fail(result)
    reopened = ActionJournal(path)
    assert reopened.get("a1").status == "failed"
    assert reopened.result_for_resume("a1") == result


@pytest.mark.parametrize("mark_unknown", [False, True])
def test_started_or_unknown_action_requires_recovery_after_reopen(
    tmp_path: Path,
    mark_unknown: bool,
) -> None:
    path = tmp_path / "actions.sqlite"
    journal = ActionJournal(path)
    PolicyGate(journal).authorize(raw_action(), state(), scope())
    if mark_unknown:
        journal.mark_unknown("a1")
    reopened = ActionJournal(path)
    expected_status = "unknown" if mark_unknown else "started"
    assert reopened.get("a1").status == expected_status
    expect_code("ACTION_RECOVERY_REQUIRED", lambda: reopened.result_for_resume("a1"))
    assert reopened.get("a1").status == expected_status


def test_result_identity_status_and_double_completion_are_checked(tmp_path: Path) -> None:
    journal = ActionJournal(tmp_path / "actions.sqlite")
    PolicyGate(journal).authorize(raw_action(), state(), scope())
    wrong_version = ToolResult(action_id="a1", state_version=1, status="succeeded")
    expect_code("TOOL_RESULT_IDENTITY_MISMATCH", lambda: journal.complete(wrong_version))
    wrong_status = ToolResult(action_id="a1", state_version=0, status="failed", error_code="X")
    expect_code("TOOL_RESULT_STATUS_MISMATCH", lambda: journal.complete(wrong_status))
    result = ToolResult(action_id="a1", state_version=0, status="succeeded")
    journal.complete(result)
    expect_code("INVALID_ACTION_STATUS", lambda: journal.complete(result))
    expect_code("INVALID_ACTION_STATUS", lambda: journal.mark_unknown("a1"))


def test_tool_result_error_contract_is_not_self_contradictory() -> None:
    with pytest.raises(ValidationError, match="成功结果不得携带"):
        ToolResult(action_id="a1", state_version=0, status="succeeded", error_code="X")
    with pytest.raises(ValidationError, match="失败结果必须携带"):
        ToolResult(action_id="a1", state_version=0, status="failed")


def test_fake_decision_provider_exhaustion_and_exception_are_not_success() -> None:
    provider = FakeDecisionProvider([RuntimeError("boom")])
    current = state()
    with pytest.raises(RuntimeError, match="boom"):
        provider.decide(current)
    with pytest.raises(FakeModelError) as caught:
        provider.decide(current)
    assert caught.value.code == "UNEXPECTED_CALL"
