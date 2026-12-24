"""APA-S1：模型动作提议、确定性策略门与持久化动作日志。

本模块不接真实浏览器或模型厂商；S2 才把已授权动作接入 LangGraph 工具循环。
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from pydantic import Field, ValidationError, field_validator

from .build import RunScope
from .contracts import (
    ActionRecord,
    AgentBudget,
    AgentState,
    ClarifyQuestion,
    ContractModel,
    ElementRequest,
    NextAction,
    ToolResult,
)


class AgentError(RuntimeError):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


class PageArgs(ContractModel):
    url: str = Field(min_length=1)

    @field_validator("url")
    @classmethod
    def validate_http_url(cls, value: str) -> str:
        parsed = urlsplit(value)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise ValueError("页面动作只接受绝对 http/https URL")
        return value


class RequestElementArgs(ContractModel):
    request: ElementRequest


class VerifyElementArgs(PageArgs):
    name: str = Field(min_length=1)


class GenerateDraftArgs(ContractModel):
    goal: str = Field(min_length=1)
    notes: list[str] = Field(default_factory=list)


class RepairDraftArgs(ContractModel):
    validation_errors: list[str] = Field(min_length=1)


class AskUserArgs(ContractModel):
    questions: list[ClarifyQuestion] = Field(min_length=1)


class EmptyArgs(ContractModel):
    pass


ACTION_ARG_MODELS: dict[str, type[ContractModel]] = {
    "probe_page": PageArgs,
    "snapshot_page": PageArgs,
    "request_element": RequestElementArgs,
    "verify_element": VerifyElementArgs,
    "generate_draft": GenerateDraftArgs,
    "repair_draft": RepairDraftArgs,
    "ask_user": AskUserArgs,
    "finish": EmptyArgs,
}
_FORBIDDEN_MODEL_ACTIONS = {"apply", "run", "apply_workflow", "run_workflow"}
_PAGE_ACTIONS = {"probe_page", "snapshot_page", "verify_element"}
_MODEL_ACTIONS = {"generate_draft", "repair_draft"}


def parse_next_action(raw: Any) -> NextAction:
    """先区分未知/禁止动作，再用 Pydantic 冻结信封与逐动作参数。"""
    if not isinstance(raw, dict):
        raise AgentError("ACTION_SCHEMA_INVALID")
    kind = raw.get("kind")
    if kind in _FORBIDDEN_MODEL_ACTIONS:
        raise AgentError("ACTION_NOT_ALLOWED")
    if kind not in ACTION_ARG_MODELS:
        raise AgentError("UNKNOWN_ACTION")
    try:
        action = NextAction.model_validate(raw)
    except ValidationError as exc:
        raise AgentError("ACTION_SCHEMA_INVALID") from exc
    try:
        args = ACTION_ARG_MODELS[action.kind].model_validate(action.args)
    except ValidationError as exc:
        raise AgentError("ACTION_ARGS_INVALID") from exc
    return action.model_copy(update={"args": args.model_dump(mode="json")})


def _origin(url: str) -> str:
    parsed = urlsplit(url)
    return f"{parsed.scheme.lower()}://{parsed.netloc.lower()}"


def _args_hash(action: NextAction) -> str:
    payload = json.dumps(
        action.args,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


class ActionJournal:
    """SQLite 动作日志；先写 started，再执行，完成结果可跨实例消费。"""

    def __init__(self, path: Path):
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connection() as connection:
            connection.execute("PRAGMA journal_mode=WAL")
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS action_journal (
                    action_id TEXT PRIMARY KEY,
                    state_version INTEGER NOT NULL,
                    kind TEXT NOT NULL,
                    status TEXT NOT NULL,
                    scope_json TEXT NOT NULL,
                    args_hash TEXT NOT NULL,
                    result_json TEXT
                )
                """
            )

    @contextmanager
    def _connection(self):
        connection = sqlite3.connect(self.path, timeout=5)
        connection.row_factory = sqlite3.Row
        try:
            connection.execute("PRAGMA synchronous=FULL")
            yield connection
            connection.commit()
        finally:
            connection.close()

    @staticmethod
    def _from_row(row: sqlite3.Row) -> ActionRecord:
        return ActionRecord(
            action_id=row["action_id"],
            state_version=row["state_version"],
            kind=row["kind"],
            status=row["status"],
            scope=json.loads(row["scope_json"]),
            args_hash=row["args_hash"],
            result=(
                ToolResult.model_validate_json(row["result_json"])
                if row["result_json"] is not None
                else None
            ),
        )

    def get(self, action_id: str) -> ActionRecord | None:
        with self._connection() as connection:
            row = connection.execute(
                "SELECT * FROM action_journal WHERE action_id = ?",
                (action_id,),
            ).fetchone()
        return self._from_row(row) if row is not None else None

    def records(self) -> list[ActionRecord]:
        with self._connection() as connection:
            rows = connection.execute(
                "SELECT * FROM action_journal ORDER BY rowid"
            ).fetchall()
        return [self._from_row(row) for row in rows]

    def _require(self, action_id: str) -> ActionRecord:
        record = self.get(action_id)
        if record is None:
            raise AgentError("ACTION_NOT_FOUND")
        return record

    def begin(self, action: NextAction, scope: RunScope) -> ActionRecord:
        try:
            with self._connection() as connection:
                connection.execute(
                    """
                    INSERT INTO action_journal (
                        action_id, state_version, kind, status, scope_json, args_hash
                    ) VALUES (?, ?, ?, 'started', ?, ?)
                    """,
                    (
                        action.action_id,
                        action.state_version,
                        action.kind,
                        json.dumps(
                            scope.model_dump(mode="json"),
                            ensure_ascii=False,
                            sort_keys=True,
                        ),
                        _args_hash(action),
                    ),
                )
        except sqlite3.IntegrityError as exc:
            raise AgentError("DUPLICATE_ACTION_ID") from exc
        return self._require(action.action_id)

    def _finish(self, result: ToolResult, expected_status: str) -> ActionRecord:
        if result.status != expected_status:
            raise AgentError("TOOL_RESULT_STATUS_MISMATCH")
        record = self._require(result.action_id)
        if record.state_version != result.state_version:
            raise AgentError("TOOL_RESULT_IDENTITY_MISMATCH")
        if record.status not in {"started", "running"}:
            raise AgentError("INVALID_ACTION_STATUS")
        with self._connection() as connection:
            cursor = connection.execute(
                """
                UPDATE action_journal
                SET status = ?, result_json = ?
                WHERE action_id = ? AND status IN ('started', 'running')
                """,
                (expected_status, result.model_dump_json(), result.action_id),
            )
            if cursor.rowcount != 1:
                raise AgentError("INVALID_ACTION_STATUS")
        return self._require(result.action_id)

    def complete(self, result: ToolResult) -> ActionRecord:
        return self._finish(result, "succeeded")

    def fail(self, result: ToolResult) -> ActionRecord:
        return self._finish(result, "failed")

    def mark_running(self, action_id: str) -> ActionRecord:
        record = self._require(action_id)
        if record.status != "started":
            raise AgentError("INVALID_ACTION_STATUS")
        with self._connection() as connection:
            connection.execute(
                """
                UPDATE action_journal SET status = 'running'
                WHERE action_id = ? AND status = 'started'
                """,
                (action_id,),
            )
        return self._require(action_id)

    def mark_unknown(self, action_id: str) -> ActionRecord:
        record = self._require(action_id)
        if record.status != "started":
            raise AgentError("INVALID_ACTION_STATUS")
        with self._connection() as connection:
            connection.execute(
                """
                UPDATE action_journal SET status = 'unknown'
                WHERE action_id = ? AND status = 'started'
                """,
                (action_id,),
            )
        return self._require(action_id)

    def result_for_resume(self, action_id: str) -> ToolResult:
        """只消费确定完成的结果；执行中或结果不明时禁止调用方盲重试。"""
        record = self._require(action_id)
        if record.status in {"started", "running", "unknown"}:
            raise AgentError("ACTION_RECOVERY_REQUIRED")
        if record.result is None:
            raise AgentError("ACTION_RESULT_UNAVAILABLE")
        return record.result


@dataclass(frozen=True)
class AuthorizedAction:
    """策略门签发的执行凭证；ToolNode 必须按此超时执行，不再自行放宽。"""

    action: NextAction
    timeout_seconds: int


class PolicyGate:
    """模型提议与真实执行之间的唯一确定性裁决点。"""

    def __init__(self, journal: ActionJournal, budget: AgentBudget | None = None):
        self.journal = journal
        self.budget = budget or AgentBudget()

    @staticmethod
    def _ensure_below(limit: int, used: int) -> None:
        if used >= limit:
            raise AgentError("BUDGET_EXCEEDED")

    def note_decision(self, state: AgentState) -> None:
        if state.finished or state.applied:
            raise AgentError("INVALID_STATE_TRANSITION")
        self._ensure_below(self.budget.max_decisions, state.usage.decisions)
        state.usage.decisions += 1

    @staticmethod
    def _check_transition(action: NextAction, state: AgentState) -> None:
        if state.finished or state.applied:
            raise AgentError("INVALID_STATE_TRANSITION")
        if action.kind == "repair_draft" and not (
            state.has_draft and state.validation_failed
        ):
            raise AgentError("INVALID_STATE_TRANSITION")
        if action.kind == "finish" and not (state.ready or state.exploration_ready):
            raise AgentError("READY_NOT_SATISFIED")

    @staticmethod
    def _check_page_scope(action: NextAction, state: AgentState, scope: RunScope) -> None:
        if action.kind not in _PAGE_ACTIONS:
            return
        url = action.args["url"]
        if _origin(url) not in {_origin(item) for item in scope.allowed_origins}:
            raise AgentError("ORIGIN_NOT_ALLOWED")
        if state.authorized_probe_url != url:
            raise AgentError("PAGE_PROBE_AUTH_REQUIRED")

    def _check_budget(self, action: NextAction, state: AgentState) -> None:
        self._ensure_below(self.budget.max_actions, state.usage.actions)
        if action.kind in _MODEL_ACTIONS:
            self._ensure_below(self.budget.max_model_calls, state.usage.model_calls)
        if action.kind == "probe_page":
            self._ensure_below(self.budget.max_page_probes, state.usage.page_probes)
        if action.kind == "repair_draft":
            self._ensure_below(self.budget.max_repairs, state.usage.repairs)

    @staticmethod
    def _consume(action: NextAction, state: AgentState) -> None:
        state.usage.actions += 1
        if action.kind in _MODEL_ACTIONS:
            state.usage.model_calls += 1
        if action.kind == "probe_page":
            state.usage.page_probes += 1
        if action.kind == "repair_draft":
            state.usage.repairs += 1

    def authorize(
        self,
        raw: Any,
        state: AgentState,
        scope: RunScope,
    ) -> AuthorizedAction:
        action = parse_next_action(raw)
        if action.state_version != state.state_version:
            raise AgentError("STALE_STATE_VERSION")
        self._check_transition(action, state)
        self._check_page_scope(action, state, scope)
        if self.journal.get(action.action_id) is not None:
            raise AgentError("DUPLICATE_ACTION_ID")
        args_hash = _args_hash(action)
        if action.kind in _PAGE_ACTIONS and any(
            record.kind == action.kind
            and record.args_hash == args_hash
            and record.scope.get("session_id") == scope.session_id
            for record in self.journal.records()
        ):
            raise AgentError("REPEATED_ACTION")
        self._check_budget(action, state)
        self.journal.begin(action, scope)
        self._consume(action, state)
        if action.kind == "finish":
            state.finished = True
        return AuthorizedAction(action, self.budget.tool_timeout_seconds)


class DecisionNode:
    """假/真决策 Provider 的统一接线；Provider 只返回数据，不执行动作。"""

    def __init__(self, provider, gate: PolicyGate, *, namespace: str = ""):
        self.provider = provider
        self.gate = gate
        self.namespace = namespace

    def propose(self, state: AgentState) -> NextAction:
        """只生成并校验提议；图内执行 ID 由系统按会话和动作序号签发。"""
        self.gate.note_decision(state)
        action = parse_next_action(self.provider.decide(state))
        if self.namespace:
            digest = hashlib.sha256(self.namespace.encode("utf-8")).hexdigest()[:12]
            action = action.model_copy(update={
                "action_id": f"a{digest}-{state.usage.actions}",
            })
        return action

    def decide(self, state: AgentState, scope: RunScope) -> AuthorizedAction:
        action = self.propose(state)
        return self.gate.authorize(action.model_dump(mode="json"), state, scope)
