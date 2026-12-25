"""APA-S2：LangGraph 只读探索循环，不接 GUI、真实 Provider 或正式运行。

初始 URL 先授权再决策；后续新 URL 保存模型提议并重新授权。所有真实页面工具由调用方
注入，测试使用确定性假工具；正式 workflow AST 不在本阶段生成。
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from pathlib import Path
from typing import Any, Literal, TypedDict
from urllib.parse import urlsplit

from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt

from rpa_core.catalog import CommandCatalog

from .agent import ActionJournal, AgentError, DecisionNode, PolicyGate
from .build import RunScope
from .contracts import (
    AgentBudget,
    AgentState,
    CapabilityPackage,
    ContractModel,
    GenerationRequest,
    NextAction,
    ProbePolicy,
    ToolResult,
)
from .evidence import redact_url
from .explore_contracts import ExplorationCriteria
from .explore_loop import SemanticRunReport
from .generator import DraftValidationError, validate_draft
from .interrupts import (
    first_interrupt_response,
    make_clarify_interrupt,
    make_draft_interrupt,
    make_element_capture_interrupt,
    make_page_probe_interrupt,
)
from .page_probe import extract_url
from .review import review_validated

_SAFE_ERROR = re.compile(r"^[A-Za-z][A-Za-z0-9_]{0,63}$")
_DESIGN_ACTIONS = {
    "probe_page",
    "snapshot_page",
    "ask_user",
    "finish",
    "generate_draft",
    "repair_draft",
}


class ExplorationState(TypedDict, total=False):
    thread_id: str
    goal: str
    scope: dict[str, Any]
    budget: dict[str, Any]
    agent: dict[str, Any]
    proposal: dict[str, Any] | None
    authorized: dict[str, Any] | None
    tool_result: dict[str, Any] | None
    observations: list[dict[str, Any]]
    clarifications: list[str]
    package: dict[str, Any] | None
    raw_draft: str | None
    draft: dict[str, Any] | None
    review: dict[str, Any] | None
    validation_errors: list[str]
    provider_name: str
    model_name: str
    base_workflow: dict[str, Any] | None
    session: dict[str, Any]
    stop: dict[str, Any] | None


class Observation(ContractModel):
    observation_id: str
    action_id: str
    kind: Literal["probe_page", "snapshot_page"]
    state_version: int
    fingerprint: str
    result: ToolResult


def _safe_error(exc: Exception, fallback: str) -> str:
    code = getattr(exc, "code", None)
    return str(code) if code and _SAFE_ERROR.fullmatch(str(code)) else fallback


def _agent(state: ExplorationState) -> AgentState:
    return AgentState.model_validate(state["agent"])


def _scope(state: ExplorationState) -> RunScope:
    return RunScope.model_validate(state["scope"])


def _stop(code: str) -> dict[str, Any]:
    return {"code": code}


def _fingerprint(result: ToolResult) -> str:
    payload = {"status": result.status, "output": result.output}
    canonical = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


def _clean_text(value: Any, limit: int) -> str:
    return str(value or "").replace("\x00", "")[:limit]


def _exploration_output(payload: Any) -> dict[str, Any] | None:
    if not isinstance(payload, dict):
        return None
    steps = []
    for step in (payload.get("steps") or [])[:100]:
        if not isinstance(step, dict):
            continue
        steps.append({
            "kind": _clean_text(step.get("kind"), 16),
            "selector": _clean_text(step.get("selector"), 500),
            "text": _clean_text(step.get("text"), 80),
            "status": _clean_text(step.get("status"), 32),
            "category": _clean_text(step.get("category"), 32),
            "action_id": _clean_text(step.get("action_id"), 64),
            "target_url": redact_url(_clean_text(step.get("target_url"), 1000)),
            "error": _clean_text(step.get("error"), 64),
            "added": [
                {
                    "css": _clean_text(item.get("css"), 500),
                    "text": _clean_text(item.get("text"), 60),
                }
                for item in (step.get("added") or [])[:10]
                if isinstance(item, dict)
            ],
        })
    paths = []
    for path in (payload.get("paths") or [])[:100]:
        if not isinstance(path, dict):
            continue
        action = path.get("action") or {}
        paths.append({
            "from": _clean_text(path.get("from"), 32),
            "to": _clean_text(path.get("to"), 32),
            "action": {
                "kind": _clean_text(action.get("kind"), 16),
                "selector": _clean_text(action.get("selector"), 500),
                "text": _clean_text(action.get("text"), 80),
                "category": _clean_text(action.get("category"), 32),
                "action_id": _clean_text(action.get("action_id"), 64),
            },
        })
    status = _clean_text(payload.get("status"), 32) or "exhausted"
    semantic = payload.get("semantic") if isinstance(payload.get("semantic"), dict) else None
    cleaned = {
        "status": status,
        "blocked": status == "blocked",
        "blockers": [
            _clean_text(item, 64)
            for item in (payload.get("blockers") or [])[:5]
        ],
        "dialogs": [
            {"text": _clean_text(item.get("text"), 200)}
            for item in (payload.get("dialogs") or [])[:3]
            if isinstance(item, dict)
        ],
        "steps": steps,
        "paths": paths,
        "hover_count": min(int(payload.get("hover_count") or 0), 50),
        "click_count": min(int(payload.get("click_count") or 0), 50),
        "final_url": redact_url(_clean_text(payload.get("final_url"), 1000)),
    }
    if semantic is not None:
        cleaned["semantic"] = semantic
    return cleaned


def _page_result(action: NextAction, payload: Any) -> ToolResult:
    """把页面工具返回值裁剪成不可信、脱敏、有界的观察数据。"""
    if not isinstance(payload, dict):
        return ToolResult(
            action_id=action.action_id,
            state_version=action.state_version,
            status="failed",
            error_code="INVALID_TOOL_RESULT",
        )
    if payload.get("ok") is not True:
        raw_code = str(payload.get("error") or "PAGE_TOOL_FAILED")
        code = raw_code if _SAFE_ERROR.fullmatch(raw_code) else "PAGE_TOOL_FAILED"
        return ToolResult(
            action_id=action.action_id,
            state_version=action.state_version,
            status="failed",
            error_code=code,
        )
    url = redact_url(str(payload.get("url") or action.args["url"]))
    expected_origin = urlsplit_origin(action.args["url"])
    if not url or urlsplit_origin(url) != expected_origin:
        return ToolResult(
            action_id=action.action_id,
            state_version=action.state_version,
            status="failed",
            error_code="ORIGIN_NOT_ALLOWED",
        )
    interactive = []
    rows = payload.get("interactive")
    if isinstance(rows, list):
        for row in rows[:30]:
            if not isinstance(row, dict):
                continue
            css = _clean_text(row.get("css"), 500)
            interactive.append({
                "tag": _clean_text(row.get("tag"), 32),
                "role": _clean_text(row.get("role"), 32),
                "text": _clean_text(row.get("text"), 60),
                "css": css,
                "accessibleName": _clean_text(row.get("accessibleName"), 200),
                "placeholder": _clean_text(row.get("placeholder"), 200),
                "label": _clean_text(row.get("label"), 200),
                "verifyCount": 1 if css else 0,
            })
    refs = payload.get("evidence_refs")
    evidence_refs = []
    if isinstance(refs, list):
        evidence_refs = [
            item[:256]
            for item in refs
            if isinstance(item, str) and item and not item.startswith("data:")
        ][:20]
    exploration = _exploration_output(payload.get("exploration"))
    return ToolResult(
        action_id=action.action_id,
        state_version=action.state_version,
        status="succeeded",
        output={
            "url": url,
            "title": _clean_text(payload.get("title"), 200),
            "interactive": interactive,
            "exploration": exploration,
            "blocked": bool(exploration and exploration["blocked"]),
        },
        evidence_refs=evidence_refs,
    )


def urlsplit_origin(url: str) -> str:
    parsed = urlsplit(url)
    return f"{parsed.scheme.lower()}://{parsed.netloc.lower()}"


class ReadOnlyAgentRuntime:
    def __init__(
        self,
        provider,
        journal: ActionJournal,
        probe_fn,
        snapshot_fn,
        budget: AgentBudget,
        *,
        catalog: CommandCatalog | None = None,
        package: CapabilityPackage | None = None,
        base_workflow: dict[str, Any] | None = None,
        on_event=None,
        action_namespace: str = "",
        authorize_page_action=None,
        semantic_runner=None,
    ):
        self.provider = provider
        self.journal = journal
        self.probe_fn = probe_fn
        self.snapshot_fn = snapshot_fn
        self.catalog = catalog
        self.package = package
        self.base_workflow = base_workflow
        self.on_event = on_event
        self.gate = PolicyGate(journal, budget)
        self.decision = DecisionNode(provider, self.gate, namespace=action_namespace)
        self.action_namespace = action_namespace
        self.authorize_page_action = authorize_page_action
        self.semantic_runner = semantic_runner
        self._active_page_action: NextAction | None = None
        self._active_scope: RunScope | None = None

    def set_budget(self, budget: AgentBudget) -> None:
        self.gate.budget = budget

    def emit(self, kind: str, status: str, detail: str = "") -> None:
        if self.on_event is not None:
            self.on_event({"kind": kind, "status": status, "detail": detail})

    def budget(self, state: ExplorationState) -> AgentBudget:
        budget = AgentBudget.model_validate(state["budget"])
        self.set_budget(budget)
        return budget

    def start_route(self, state: ExplorationState) -> str:
        url = extract_url(state["goal"])
        if url and _agent(state).authorized_probe_url != url:
            return "authorize"
        return "decide"

    def run_page_action(self, action: dict[str, Any], execute) -> dict[str, Any]:
        """风险动作：宿主逐项同意后才建立独立日志并点火，绝不自动重放。"""
        if self.authorize_page_action is None:
            return {"authorized": False}
        try:
            accepted = self.authorize_page_action(action) is True
        except Exception:  # noqa: BLE001 - 授权通道失败等价于未授权，不得点火
            return {"authorized": False}
        if not accepted:
            return {"authorized": False}
        parent = self._active_page_action
        scope = self._active_scope
        if parent is None or scope is None:
            return {"authorized": True, "status": "failed", "error": "ACTION_CONTEXT_MISSING"}
        digest = hashlib.sha256(self.action_namespace.encode("utf-8")).hexdigest()[:12]
        child_id = f"r{digest}-{str(action.get('action_id', '')).removeprefix('risk-')}"
        child = NextAction(
            kind="probe_page",
            action_id=child_id,
            state_version=parent.state_version,
            args={"url": action["url"]},
            reason="用户逐项授权的设计期页面动作",
        )
        try:
            self.journal.begin(child, scope)
            self.journal.mark_running(child_id)
        except AgentError as exc:
            return {"authorized": True, "status": "failed", "error": exc.code}
        try:
            execute()
        except Exception as exc:  # noqa: BLE001 - 子动作失败也必须完成日志，不覆盖真实错误码
            result = ToolResult(
                action_id=child_id,
                state_version=parent.state_version,
                status="failed",
                error_code=_safe_error(exc, "EXPLORE_ACTION_FAILED"),
            )
            self.journal.fail(result)
            return {
                "authorized": True,
                "status": "failed",
                "error": result.error_code,
            }
        result = ToolResult(
            action_id=child_id,
            state_version=parent.state_version,
            status="succeeded",
            output={
                "category": action["category"],
                "target_url": redact_url(str(action.get("target_url") or "")),
                "authorized_once": True,
            },
        )
        self.journal.complete(result)
        return {"authorized": True, "status": "succeeded"}

    def authorize(self, state: ExplorationState) -> dict[str, Any]:
        proposal = state.get("proposal")
        if proposal:
            url = proposal["args"]["url"]
        else:
            source = state["goal"]
            if state.get("clarifications"):
                source = state["clarifications"][-1]
            url = extract_url(source)
        if not url:
            return {"stop": _stop("START_PAGE_URL_REQUIRED")}
        self.emit("probe", "waiting", redact_url(url))
        session = dict(state.get("session") or {})
        policy = ProbePolicy.model_validate(session.get("probe_policy") or {})
        response = interrupt([
            make_page_probe_interrupt(state["thread_id"], url, policy.model_dump(mode="json")),
        ])
        decision = first_interrupt_response(response)
        accepted = decision is True or (
            isinstance(decision, dict) and decision.get("authorized") is True
        )
        if not accepted:
            self.emit("probe", "failed", "PAGE_PROBE_AUTH_REQUIRED")
            return {"stop": _stop("PAGE_PROBE_AUTH_REQUIRED")}
        if isinstance(decision, dict) and "policy" in decision:
            policy = ProbePolicy.model_validate(decision["policy"])
        session["probe_policy"] = policy.model_dump(mode="json")
        current = _agent(state)
        current.authorized_probe_url = url
        current.no_progress = 0
        current_scope = _scope(state)
        scope_update = {}
        if current_scope.allowed_origins == ["*"]:
            current_scope.allowed_origins = [urlsplit_origin(url)]
            scope_update = {"scope": current_scope.model_dump(mode="json")}
        self.emit("probe", "authorized", redact_url(url))
        return {
            "agent": current.model_dump(mode="json"),
            "session": session,
            **scope_update,
        }

    def after_authorize(self, state: ExplorationState) -> str:
        if state.get("stop"):
            return END
        return "prepare" if state.get("proposal") else "decide"

    def decide(self, state: ExplorationState) -> dict[str, Any]:
        current = _agent(state)
        current.decision_context = {
            "phase": "drafting" if state.get("package") else "read_only",
            "goal": state["goal"],
            "observations": state.get("observations", []),
            "clarifications": state.get("clarifications", []),
            "validation_errors": state.get("validation_errors", []),
        }
        self.budget(state)
        self.emit("decide", "running")
        try:
            proposal = self.decision.propose(current)
        except Exception as exc:  # noqa: BLE001 - Provider 异常转结构化停止，不写成功状态
            code = _safe_error(exc, "DECISION_PROVIDER_FAILED")
            self.emit("decide", "failed", code)
            return {
                "agent": current.model_dump(mode="json"),
                "stop": _stop(code),
            }
        self.emit("decide", "done", proposal.kind)
        return {
            "agent": current.model_dump(mode="json"),
            "proposal": proposal.model_dump(mode="json"),
            "stop": None,
        }

    def proposal_route(self, state: ExplorationState) -> str:
        if state.get("stop"):
            return END
        proposal = state["proposal"]
        if proposal["kind"] not in _DESIGN_ACTIONS:
            return "reject"
        if proposal["kind"] in {"generate_draft", "repair_draft"} and not state.get("package"):
            return "reject"
        if proposal["kind"] in {"probe_page", "snapshot_page"}:
            url = proposal["args"]["url"]
            if _agent(state).authorized_probe_url != url:
                return "authorize"
        return "prepare"

    def reject(self, state: ExplorationState) -> dict[str, Any]:
        return {"stop": _stop("ACTION_NOT_ALLOWED_IN_PHASE")}

    def prepare(self, state: ExplorationState) -> dict[str, Any]:
        current = _agent(state)
        self.budget(state)
        try:
            authorized = self.gate.authorize(state["proposal"], current, _scope(state))
        except AgentError as exc:
            return {
                "agent": current.model_dump(mode="json"),
                "stop": _stop(exc.code),
            }
        return {
            "agent": current.model_dump(mode="json"),
            "authorized": {
                "action": authorized.action.model_dump(mode="json"),
                "timeout_seconds": authorized.timeout_seconds,
            },
            "stop": None,
        }

    def prepare_route(self, state: ExplorationState) -> str:
        if state.get("stop"):
            return END
        kind = state["authorized"]["action"]["kind"]
        if kind == "ask_user":
            return "clarify"
        if kind == "finish":
            return "finish"
        if kind in {"generate_draft", "repair_draft"}:
            return "draft"
        return "tool"

    def _run_semantic_probe(
        self, state: ExplorationState, action: NextAction, timeout: float
    ) -> ToolResult:
        if self.semantic_runner is None:
            raise AgentError("SEMANTIC_RUNNER_REQUIRED")
        decide_fn = getattr(self.provider, "decide_exploration", None)
        if not callable(decide_fn):
            raise AgentError("EXPLORE_PROVIDER_UNSUPPORTED")
        session = state.get("session") or {}
        policy = ProbePolicy.model_validate(session.get("probe_policy") or {})
        criteria = ExplorationCriteria.model_validate(session.get("exploration_criteria") or {})
        scope = _scope(state)
        self._active_page_action = action
        self._active_scope = scope
        forward_event = (
            (lambda event: self.emit(
                str(event.get("kind") or "explore_semantic"),
                str(event.get("status") or "done"),
                str(event.get("detail") or ""),
            ))
            if self.on_event is not None
            else None
        )
        report: SemanticRunReport = self.semantic_runner(
            action.args["url"],
            timeout_seconds=timeout,
            policy=policy,
            scope=scope,
            action=action,
            goal=state["goal"],
            criteria=criteria,
            decide_fn=decide_fn,
            journal=self.journal,
            risk_approver=self.authorize_page_action,
            on_event=forward_event,
        )
        exploration_base = {
            "blockers": report.blockers,
            "dialogs": [],
            "steps": report.steps,
            "paths": report.paths,
            "hover_count": report.hover_count,
            "click_count": report.click_count,
            "final_url": redact_url(report.final_url),
            "semantic": report.semantic,
        }
        if report.completed:
            payload = {
                "ok": True,
                "url": report.final_url,
                "title": report.title,
                "interactive": report.interactive,
                "exploration": {"status": "completed", **exploration_base},
                "evidence_refs": report.evidence_refs,
            }
            return _page_result(action, payload)
        code = (
            report.blockers[0]
            if report.blockers and _SAFE_ERROR.fullmatch(report.blockers[0])
            else f"EXPLORATION_{report.result.status.upper()}"
        )
        return ToolResult(
            action_id=action.action_id,
            state_version=action.state_version,
            status="failed",
            error_code=code[:64],
            output={
                "url": redact_url(report.final_url or action.args["url"]),
                "title": report.title[:200],
                "interactive": [],
                "exploration": _exploration_output({
                    "status": report.result.status, **exploration_base,
                }),
                "blocked": report.result.status == "blocked",
            },
            evidence_refs=report.evidence_refs[:20],
        )

    def tool(self, state: ExplorationState) -> dict[str, Any]:
        action = NextAction.model_validate(state["authorized"]["action"])
        timeout = state["authorized"]["timeout_seconds"]
        record = self.journal.get(action.action_id)
        if record is None:
            return {"stop": _stop("ACTION_NOT_FOUND")}
        if record.status in {"running", "unknown"}:
            return {"stop": _stop("ACTION_RECOVERY_REQUIRED")}
        if record.status in {"succeeded", "failed"}:
            result = self.journal.result_for_resume(action.action_id)
            return {"tool_result": result.model_dump(mode="json"), "stop": None}
        self.emit(action.kind, "running", redact_url(action.args["url"]))
        self.journal.mark_running(action.action_id)
        semantic_mode = (
            action.kind == "probe_page"
            and (state.get("session") or {}).get("snapshot_mode") == "dom_semantic"
        )
        try:
            if semantic_mode:
                result = self._run_semantic_probe(state, action, timeout)
            else:
                tool_fn = self.probe_fn if action.kind == "probe_page" else self.snapshot_fn
                if action.kind == "probe_page":
                    self._active_page_action = action
                    self._active_scope = _scope(state)
                    policy = ProbePolicy.model_validate(
                        (state.get("session") or {}).get("probe_policy") or {}
                    )
                    payload = tool_fn(
                        action.args["url"],
                        timeout_seconds=timeout,
                        policy=policy,
                        action_runner=self.run_page_action,
                    )
                else:
                    payload = tool_fn(action.args["url"], timeout_seconds=timeout)
                result = _page_result(action, payload)
        except Exception as exc:  # noqa: BLE001 - 工具异常进入失败回执，保留结构化错误码
            code = _safe_error(exc, "PAGE_TOOL_FAILED")
            if semantic_mode and code in {"ACTION_OUTCOME_UNKNOWN", "ACTION_RECOVERY_REQUIRED"}:
                # 子动作或模型决策在途结果未知：父动作保持 running，绝不落 failed/succeeded 供重放。
                unknown_result = ToolResult(
                    action_id=action.action_id,
                    state_version=action.state_version,
                    status="failed",
                    error_code=code,
                )
                return {
                    "tool_result": unknown_result.model_dump(mode="json"),
                    "stop": _stop("ACTION_RECOVERY_REQUIRED"),
                }
            result = ToolResult(
                action_id=action.action_id,
                state_version=action.state_version,
                status="failed",
                error_code=code,
            )
        finally:
            self._active_page_action = None
            self._active_scope = None
        if result.status == "succeeded":
            self.journal.complete(result)
        else:
            self.journal.fail(result)
        detail = (
            redact_url(action.args["url"])
            if result.status == "succeeded"
            else str(result.error_code)
        )
        self.emit(
            action.kind,
            "done" if result.status == "succeeded" else "failed",
            detail,
        )
        return {"tool_result": result.model_dump(mode="json"), "stop": None}

    def tool_route(self, state: ExplorationState) -> str:
        return END if state.get("stop") else "observe"

    def observe(self, state: ExplorationState) -> dict[str, Any]:
        result = ToolResult.model_validate(state["tool_result"])
        action = NextAction.model_validate(state["authorized"]["action"])
        current = _agent(state)
        previous = [
            Observation.model_validate(item) for item in state.get("observations", [])
        ]
        fingerprint = _fingerprint(result)
        if previous and previous[-1].fingerprint == fingerprint:
            current.no_progress += 1
        else:
            current.no_progress = 0
        current.state_version += 1
        semantic_probe = (
            action.kind == "probe_page"
            and (state.get("session") or {}).get("snapshot_mode") == "dom_semantic"
        )
        semantic_completed = (
            (result.output.get("exploration") or {}).get("status") == "completed"
        )
        if result.status == "succeeded" and not result.output.get("blocked", False):
            if not semantic_probe or semantic_completed:
                current.exploration_ready = True
        observation = Observation(
            observation_id=action.action_id,
            action_id=action.action_id,
            kind=action.kind,
            state_version=action.state_version,
            fingerprint=fingerprint,
            result=result,
        )
        stop = None
        if result.status == "failed":
            stop = _stop(result.error_code or "PAGE_TOOL_FAILED")
        elif "ELEMENT_COVERED" in (result.output.get("exploration") or {}).get("blockers", []):
            # 探页标签页已按契约关闭；不得再让模型生成「手动处理后继续」的假恢复入口。
            stop = _stop("ELEMENT_COVERED")
        elif current.no_progress >= self.budget(state).no_progress_limit:
            stop = _stop("NO_PROGRESS")
        return {
            "agent": current.model_dump(mode="json"),
            "observations": [
                *state.get("observations", []),
                observation.model_dump(mode="json"),
            ],
            "proposal": None,
            "authorized": None,
            "tool_result": None,
            "stop": stop,
        }

    def observe_route(self, state: ExplorationState) -> str:
        return END if state.get("stop") else "decide"

    def clarify(self, state: ExplorationState) -> dict[str, Any]:
        action = NextAction.model_validate(state["authorized"]["action"])
        record = self.journal.get(action.action_id)
        if record is None:
            return {"stop": _stop("ACTION_NOT_FOUND")}
        if record.status == "started":
            self.journal.mark_running(action.action_id)
        elif record.status != "running":
            return {"stop": _stop("INVALID_ACTION_STATUS")}
        self.emit("clarify", "waiting")
        response = interrupt([
            make_clarify_interrupt(state["thread_id"], action.args["questions"]),
        ])
        answer = first_interrupt_response(response)
        if isinstance(answer, dict):
            answer = answer.get("answer")
        if not isinstance(answer, str) or not answer.strip():
            return {"stop": _stop("CLARIFICATION_RESPONSE_INVALID")}
        answer = answer.strip()
        result = ToolResult(
            action_id=action.action_id,
            state_version=action.state_version,
            status="succeeded",
            output={"answered": True},
        )
        self.journal.complete(result)
        current = _agent(state)
        current.state_version += 1
        self.emit("clarify", "done")
        return {
            "agent": current.model_dump(mode="json"),
            "clarifications": [*state.get("clarifications", []), answer],
            "proposal": None,
            "authorized": None,
            "stop": None,
        }

    def clarify_route(self, state: ExplorationState) -> str:
        if state.get("stop"):
            return END
        answer = state["clarifications"][-1]
        url = extract_url(answer)
        if url and _agent(state).authorized_probe_url != url:
            return "authorize"
        return "decide"

    def _generation_request(
        self,
        state: ExplorationState,
        action: NextAction,
    ) -> GenerationRequest:
        if not state.get("package"):
            raise AgentError("CAPABILITY_PACKAGE_REQUIRED")
        package = CapabilityPackage.model_validate(state["package"])
        environment = dict(package.environment)
        observations = state.get("observations", [])
        if observations:
            latest = observations[-1]["result"]
            if latest["status"] == "succeeded":
                environment["page_probe"] = {"ok": True, **latest["output"]}
        package = package.model_copy(update={"environment": environment})
        repairing = action.kind == "repair_draft"
        current = _agent(state)
        return GenerationRequest(
            mode="create",
            goal=action.args.get("goal", state["goal"]),
            notes=list(state.get("clarifications", [])),
            repair_round=current.usage.repairs if repairing else 0,
            validation_errors=list(state.get("validation_errors", [])),
            package=package,
        )

    def draft(self, state: ExplorationState) -> dict[str, Any]:
        action = NextAction.model_validate(state["authorized"]["action"])
        record = self.journal.get(action.action_id)
        if record is None:
            return {"stop": _stop("ACTION_NOT_FOUND")}
        if record.status in {"running", "unknown"}:
            return {"stop": _stop("ACTION_RECOVERY_REQUIRED")}
        if record.status in {"succeeded", "failed"}:
            result = self.journal.result_for_resume(action.action_id)
            if result.status == "failed":
                return {"stop": _stop(result.error_code or "DRAFT_PROVIDER_FAILED")}
            raw = result.output.get("raw")
            if not isinstance(raw, str):
                return {"stop": _stop("ACTION_RESULT_UNAVAILABLE")}
            return {"raw_draft": raw, "stop": None}
        self.emit(action.kind, "running")
        self.journal.mark_running(action.action_id)
        try:
            request = self._generation_request(state, action)
            raw = self.provider.generate(request)
            if not isinstance(raw, str):
                raise AgentError("INVALID_MODEL_TEXT")
            if len(raw) > 200_000:
                raise AgentError("DRAFT_TOO_LARGE")
            result = ToolResult(
                action_id=action.action_id,
                state_version=action.state_version,
                status="succeeded",
                output={"raw": raw},
            )
        except Exception as exc:  # noqa: BLE001 - 模型/请求异常必须形成失败记录
            result = ToolResult(
                action_id=action.action_id,
                state_version=action.state_version,
                status="failed",
                error_code=_safe_error(exc, "DRAFT_PROVIDER_FAILED"),
            )
            self.journal.fail(result)
            self.emit(action.kind, "failed", result.error_code or "DRAFT_PROVIDER_FAILED")
            return {"stop": _stop(result.error_code or "DRAFT_PROVIDER_FAILED")}
        self.journal.complete(result)
        self.emit(action.kind, "done")
        return {"raw_draft": raw, "stop": None}

    def draft_route(self, state: ExplorationState) -> str:
        return END if state.get("stop") else "validate"

    def validate(self, state: ExplorationState) -> dict[str, Any]:
        current = _agent(state)
        action = NextAction.model_validate(state["authorized"]["action"])
        self.emit("validate", "running")
        try:
            if not state.get("raw_draft"):
                raise AgentError("DRAFT_TEXT_REQUIRED")
            if self.catalog is None:
                raise AgentError("CATALOG_REQUIRED")
            request = self._generation_request(state, action)
            result = validate_draft(state["raw_draft"], request.package, self.catalog)
        except (DraftValidationError, AgentError) as exc:
            code = getattr(exc, "code", "DRAFT_VALIDATION_FAILED")
            message = str(exc)[:500]
            current.has_draft = True
            current.validation_failed = True
            current.ready = False
            current.state_version += 1
            stop = None
            if current.usage.repairs >= self.budget(state).max_repairs:
                stop = _stop("REPAIR_LIMIT_EXCEEDED")
            self.emit("validate", "failed", str(code))
            return {
                "agent": current.model_dump(mode="json"),
                "validation_errors": [f"{code}: {message}"],
                "proposal": None,
                "authorized": None,
                "raw_draft": None,
                "stop": stop,
            }
        reviewed = review_validated(
            result,
            request,
            draft_id=state["thread_id"],
            provider_name=state.get("provider_name", "unknown"),
            model_name=state.get("model_name", "unknown"),
            repair_round=current.usage.repairs,
            base_workflow=self.base_workflow,
        )
        current.has_draft = True
        current.validation_failed = False
        current.ready = reviewed.review.status == "ready"
        current.state_version += 1
        self.emit("validate", "done", reviewed.review.status)
        return {
            "agent": current.model_dump(mode="json"),
            "draft": reviewed.draft.model_dump(mode="json"),
            "review": reviewed.review.model_dump(mode="json"),
            "validation_errors": [],
            "proposal": None,
            "authorized": None,
            "raw_draft": None,
            "stop": None,
        }

    def validate_route(self, state: ExplorationState) -> str:
        if state.get("stop"):
            return END
        if _agent(state).validation_failed:
            return "decide"
        if state["review"]["status"] == "needs_capture":
            return "capture"
        return "review"

    def capture(self, state: ExplorationState) -> dict[str, Any]:
        self.emit("capture", "waiting")
        response = interrupt([
            make_element_capture_interrupt(state["thread_id"], state["review"]),
        ])
        message = first_interrupt_response(response)
        if isinstance(message, dict):
            message = message.get("message")
        if not isinstance(message, str) or not message.strip():
            return {"stop": _stop("ELEMENT_CAPTURE_RESPONSE_INVALID")}
        current = _agent(state)
        current.ready = False
        current.state_version += 1
        return {
            "agent": current.model_dump(mode="json"),
            "clarifications": [*state.get("clarifications", []), message.strip()],
            "draft": None,
            "review": None,
            "stop": None,
        }

    def capture_route(self, state: ExplorationState) -> str:
        return END if state.get("stop") else "decide"

    def review(self, state: ExplorationState) -> dict[str, Any]:
        self.emit("review", "waiting")
        response = interrupt([
            make_draft_interrupt(state["thread_id"], state["review"]),
        ])
        message = first_interrupt_response(response)
        if isinstance(message, dict):
            message = message.get("message")
        if not isinstance(message, str) or not message.strip():
            return {"stop": _stop("DRAFT_REVIEW_RESPONSE_INVALID")}
        current = _agent(state)
        current.ready = False
        current.validation_failed = False
        current.state_version += 1
        return {
            "agent": current.model_dump(mode="json"),
            "clarifications": [*state.get("clarifications", []), message.strip()],
            "draft": None,
            "review": None,
            "stop": None,
        }

    def review_route(self, state: ExplorationState) -> str:
        return END if state.get("stop") else "decide"

    def finish(self, state: ExplorationState) -> dict[str, Any]:
        action = NextAction.model_validate(state["authorized"]["action"])
        self.journal.mark_running(action.action_id)
        result = ToolResult(
            action_id=action.action_id,
            state_version=action.state_version,
            status="succeeded",
            output={"exploration_ready": True},
        )
        self.journal.complete(result)
        current = _agent(state)
        current.state_version += 1
        self.emit("finish", "done")
        return {
            "agent": current.model_dump(mode="json"),
            "proposal": None,
            "authorized": None,
            "stop": _stop("FINISHED"),
        }


def _compile(runtime: ReadOnlyAgentRuntime, checkpointer: SqliteSaver):
    builder = StateGraph(ExplorationState)
    for name in (
        "authorize",
        "decide",
        "reject",
        "prepare",
        "tool",
        "observe",
        "clarify",
        "draft",
        "validate",
        "capture",
        "review",
        "finish",
    ):
        builder.add_node(name, getattr(runtime, name))
    builder.add_conditional_edges(START, runtime.start_route, ["authorize", "decide"])
    builder.add_conditional_edges(
        "authorize", runtime.after_authorize, ["decide", "prepare", END],
    )
    builder.add_conditional_edges(
        "decide", runtime.proposal_route, ["authorize", "prepare", "reject", END],
    )
    builder.add_edge("reject", END)
    builder.add_conditional_edges(
        "prepare", runtime.prepare_route, ["tool", "clarify", "draft", "finish", END],
    )
    builder.add_conditional_edges("draft", runtime.draft_route, ["validate", END])
    builder.add_conditional_edges(
        "validate", runtime.validate_route, ["decide", "capture", "review", END],
    )
    builder.add_conditional_edges("capture", runtime.capture_route, ["decide", END])
    builder.add_conditional_edges("review", runtime.review_route, ["decide", END])
    builder.add_conditional_edges("tool", runtime.tool_route, ["observe", END])
    builder.add_conditional_edges("observe", runtime.observe_route, ["decide", END])
    builder.add_conditional_edges("clarify", runtime.clarify_route, ["authorize", "decide", END])
    builder.add_edge("finish", END)
    return builder.compile(checkpointer=checkpointer)


def _config(thread_id: str) -> dict[str, Any]:
    return {"configurable": {"thread_id": thread_id}}


def _plain(value: Any) -> Any:
    if isinstance(value, ContractModel):
        return value.model_dump(mode="json")
    if isinstance(value, dict):
        return {key: _plain(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(item) for item in value]
    return value


def _run_result(graph, config: dict[str, Any], result) -> dict[str, Any]:
    values = dict(graph.get_state(config).values)
    if result.interrupts:
        pending = result.interrupts[0].value
        if isinstance(pending, list) and len(pending) == 1:
            pending = pending[0]
        return {
            "status": "interrupted",
            "interrupt": _plain(pending),
            "agent": _plain(values.get("agent")),
            "observations": _plain(values.get("observations", [])),
            "review": _plain(values.get("review")),
            "validation_errors": _plain(values.get("validation_errors", [])),
        }
    stop = values.get("stop") or {"code": "EXPLORATION_STOP_MISSING"}
    return {
        "status": "finished" if stop.get("code") == "FINISHED" else "stopped",
        "stop": _plain(stop),
        "agent": _plain(values.get("agent")),
        "observations": _plain(values.get("observations", [])),
        "review": _plain(values.get("review")),
        "draft": _plain(values.get("draft")),
        "validation_errors": _plain(values.get("validation_errors", [])),
    }


def run_exploration(
    db_path: Path,
    thread_id: str,
    *,
    provider,
    probe_fn,
    snapshot_fn,
    goal: str | None = None,
    scope: RunScope | None = None,
    budget: AgentBudget | None = None,
    catalog: CommandCatalog | None = None,
    package: CapabilityPackage | None = None,
    provider_name: str = "fake",
    model_name: str = "fake",
    base_workflow: dict[str, Any] | None = None,
    session: dict[str, Any] | None = None,
    on_event=None,
    authorize_page_action=None,
    recover: bool = False,
    resume: Any | None = None,
    semantic_runner=None,
) -> dict[str, Any]:
    """运行到下一次人工中断或停止；恢复时必须使用原预算，不得重置。"""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    journal = ActionJournal(db_path.with_suffix(".actions.sqlite"))
    runtime = ReadOnlyAgentRuntime(
        provider,
        journal,
        probe_fn,
        snapshot_fn,
        budget or AgentBudget(),
        catalog=catalog,
        package=package,
        base_workflow=base_workflow,
        on_event=on_event,
        action_namespace=thread_id,
        authorize_page_action=authorize_page_action,
        semantic_runner=semantic_runner,
    )
    connection = sqlite3.connect(db_path, check_same_thread=False)
    try:
        graph = _compile(runtime, SqliteSaver(connection))
        config = _config(thread_id)
        existing = graph.get_state(config).values
        if existing:
            stored_budget = AgentBudget.model_validate(existing["budget"])
            if budget is not None and budget != stored_budget:
                raise AgentError("BUDGET_MISMATCH")
            runtime.set_budget(stored_budget)
            stored_package = existing.get("package")
            if package is not None and package.model_dump(mode="json") != stored_package:
                raise AgentError("CAPABILITY_PACKAGE_MISMATCH")
            runtime.package = (
                CapabilityPackage.model_validate(stored_package)
                if stored_package
                else None
            )
            runtime.base_workflow = existing.get("base_workflow")
            if recover:
                result = graph.invoke(None, config=config, version="v2")
            elif resume is None:
                raise AgentError("RESUME_REQUIRED")
            else:
                result = graph.invoke(Command(resume=resume), config=config, version="v2")
        else:
            if recover:
                raise AgentError("EXPLORATION_NOT_FOUND")
            if resume is not None:
                raise AgentError("EXPLORATION_NOT_FOUND")
            if not goal or scope is None:
                raise AgentError("EXPLORATION_INITIAL_STATE_REQUIRED")
            initial: ExplorationState = {
                "thread_id": thread_id,
                "goal": goal,
                "scope": scope.model_dump(mode="json"),
                "budget": (budget or AgentBudget()).model_dump(mode="json"),
                "agent": AgentState().model_dump(mode="json"),
                "observations": [],
                "clarifications": [],
                "package": package.model_dump(mode="json") if package else None,
                "provider_name": provider_name,
                "model_name": model_name,
                "base_workflow": base_workflow,
                "session": dict(session or {}),
                "validation_errors": [],
            }
            result = graph.invoke(initial, config=config, version="v2")
        return _run_result(graph, config, result)
    finally:
        connection.close()


def _snapshot_payload(snapshot) -> dict[str, Any]:
    pending = None
    for task in snapshot.tasks:
        for item in task.interrupts:
            value = item.value
            if isinstance(value, list) and len(value) == 1:
                value = value[0]
            pending = _plain(value)
            break
        if pending is not None:
            break
    return {
        "state": _plain(dict(snapshot.values)),
        "updated_at": snapshot.created_at,
        "pending": pending,
    }


def _read_only_graph(db_path: Path, connection: sqlite3.Connection):
    runtime = ReadOnlyAgentRuntime(
        None,
        ActionJournal(db_path.with_suffix(".actions.sqlite")),
        lambda *args, **kwargs: None,
        lambda *args, **kwargs: None,
        AgentBudget(),
    )
    return _compile(runtime, SqliteSaver(connection))


def read_exploration_snapshot(db_path: Path, thread_id: str) -> dict[str, Any] | None:
    """读取单个会话的状态、更新时间和等待中断，不执行任何图节点。"""
    if not db_path.exists():
        return None
    connection = sqlite3.connect(db_path, check_same_thread=False)
    try:
        graph = _read_only_graph(db_path, connection)
        snapshot = graph.get_state(_config(thread_id))
        return _snapshot_payload(snapshot) if snapshot.values else None
    finally:
        connection.close()


def list_exploration_snapshots(db_path: Path, limit: int = 50) -> list[dict[str, Any]]:
    """按最近 checkpoint 列出会话；只读状态和 interrupt，不调用模型或页面工具。"""
    if not db_path.exists():
        return []
    limit = max(1, min(int(limit), 100))
    connection = sqlite3.connect(db_path, check_same_thread=False)
    try:
        graph = _read_only_graph(db_path, connection)
        thread_ids = [
            row[0]
            for row in connection.execute("SELECT DISTINCT thread_id FROM checkpoints")
        ]
        items = []
        for thread_id in thread_ids:
            snapshot = graph.get_state(_config(thread_id))
            if snapshot.values:
                items.append(_snapshot_payload(snapshot))
        items.sort(key=lambda item: item["updated_at"] or "", reverse=True)
        return items[:limit]
    finally:
        connection.close()


def read_exploration_state(db_path: Path, thread_id: str) -> dict[str, Any] | None:
    """只读 checkpoint，用于宿主窗口恢复；不执行节点、模型或页面工具。"""
    snapshot = read_exploration_snapshot(db_path, thread_id)
    return snapshot["state"] if snapshot else None


def update_exploration_state(
    db_path: Path,
    thread_id: str,
    values: dict[str, Any],
) -> None:
    """宿主重校验/应用结果写回同一 checkpoint，不执行图节点。"""
    runtime = ReadOnlyAgentRuntime(
        None,
        ActionJournal(db_path.with_suffix(".actions.sqlite")),
        lambda *args, **kwargs: None,
        lambda *args, **kwargs: None,
        AgentBudget(),
    )
    connection = sqlite3.connect(db_path, check_same_thread=False)
    try:
        graph = _compile(runtime, SqliteSaver(connection))
        if not graph.get_state(_config(thread_id)).values:
            raise AgentError("EXPLORATION_NOT_FOUND")
        graph.update_state(_config(thread_id), values)
    finally:
        connection.close()
