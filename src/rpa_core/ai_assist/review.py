"""S3：把已校验草稿整理成可人工审阅的差异与未决项。

本模块只做纯计算：调用既有 S1 的有界生成/校验链，补一道「元素资产是否真的存在」
的门禁，再产出节点级 diff。它不碰编辑器、浏览器或模型配置；原子保存由宿主负责。
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Literal

from pydantic import Field

from rpa_core.catalog import CommandCatalog

from .contracts import (
    AcceptanceRule,
    ClarifyQuestion,
    ContractModel,
    DraftValidationResult,
    ElementRequest,
    GenerationRequest,
    GoalSpec,
    WorkflowDraft,
)
from .generator import DraftValidationError, generate_draft
from .provider import ModelProvider


class ReviewError(ValueError):
    """审阅层自己的输入错误；校验层错误仍由 `DraftValidationError` 原样上抛。"""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


class DraftChange(ContractModel):
    op: Literal["add", "remove", "update"]
    node_id: str
    kind: str
    command: str | None = None
    detail: str | None = None


class CaptureItem(ContractModel):
    """一个待捕获元素及其当前资产状态（供对话内选项卡显示已捕获/未捕获）。"""

    name: str
    captured: bool = False


class CapturePlanItem(ContractModel):
    """向导中的逐项捕获计划；顺序按 AST 首次引用，再按请求声明顺序。"""

    name: str
    purpose: str = ""
    element_kind: Literal["element", "group"] = "element"
    capture_after: str | None = None
    order: int
    captured: bool = False


class DraftReview(ContractModel):
    """给 GUI 看的只读审阅面；不包含模型原文、密钥或完整能力包。"""

    draft_id: str
    status: Literal["ready", "needs_capture", "needs_clarification"]
    provider: str
    model: str
    catalog_digest: str
    goal_spec: GoalSpec
    acceptance_spec: list[AcceptanceRule]
    element_requests: list[ElementRequest]
    unresolved: list[str]
    questions: list[ClarifyQuestion] = Field(default_factory=list)
    capture_items: list[CaptureItem] = Field(default_factory=list)
    capture_plan: list[CapturePlanItem] = Field(default_factory=list)
    changes: list[DraftChange]
    workflow: dict[str, Any]
    validation: dict[str, Any]


@dataclass(frozen=True)
class ReviewResult:
    """审阅面 + 已校验草稿；草稿只留进程内，供人工确认后原子保存。"""

    review: DraftReview
    draft: WorkflowDraft
    repair_rounds: int


def _walk_nodes(value: Any):
    if isinstance(value, dict):
        if value.get("id") and isinstance(value.get("type"), str):
            yield value
        for child in value.values():
            yield from _walk_nodes(child)
    elif isinstance(value, list):
        for item in value:
            yield from _walk_nodes(item)


def _node_map(workflow: dict[str, Any] | None) -> dict[str, dict[str, Any]]:
    nodes: dict[str, dict[str, Any]] = {}
    if not workflow:
        return nodes
    for node in _walk_nodes(workflow.get("root") or workflow):
        node_id = str(node["id"])
        if node_id == "root":
            continue
        nodes[node_id] = node
    return nodes


def _comparable(node: dict[str, Any]) -> str:
    """只比控制流语义字段；展示用的备注不进 diff。"""
    keys = (
        "type", "command", "with", "elementRefs",
        "children", "then", "else", "catch", "condition",
    )
    trimmed = {key: node[key] for key in keys if key in node}
    return json.dumps(trimmed, ensure_ascii=False, sort_keys=True)


def diff_workflows(
    base: dict[str, Any] | None,
    draft: dict[str, Any],
) -> list[DraftChange]:
    """按节点 id 给增删改；id 变化视为「删 + 加」，不会被当成「原地修改」。"""
    before = _node_map(base)
    after = _node_map(draft)
    changes: list[DraftChange] = []
    for node_id in sorted(set(before) - set(after)):
        node = before[node_id]
        changes.append(
            DraftChange(
                op="remove",
                node_id=node_id,
                kind=str(node.get("type") or ""),
                command=node.get("command"),
            )
        )
    for node_id in sorted(set(after)):
        node = after[node_id]
        if node_id not in before:
            changes.append(
                DraftChange(
                    op="add",
                    node_id=node_id,
                    kind=str(node.get("type") or ""),
                    command=node.get("command"),
                )
            )
            continue
        if _comparable(node) == _comparable(before[node_id]):
            continue
        changed = sorted(
            key
            for key in ("command", "with", "elementRefs", "condition", "children")
            if node.get(key) != before[node_id].get(key)
        )
        changes.append(
            DraftChange(
                op="update",
                node_id=node_id,
                kind=str(node.get("type") or ""),
                command=node.get("command"),
                detail="、".join(changed) or "结构变化",
            )
        )
    return changes


def referenced_elements_in_order(workflow: dict[str, Any]) -> list[str]:
    """按 AST 首次使用顺序返回中文元素名；后续引用不重复追加。"""
    names: list[str] = []
    for node in _walk_nodes(workflow.get("root") or workflow):
        refs = node.get("elementRefs") or {}
        for value in refs.values():
            if isinstance(value, str) and value.strip():
                name = value.strip()
                if name not in names:
                    names.append(name)
    return names


def referenced_elements(workflow: dict[str, Any]) -> set[str]:
    """草稿里真正被节点引用的中文元素名，含循环相似元素组。"""
    return set(referenced_elements_in_order(workflow))


def capture_plan_for(draft: WorkflowDraft, known: set[str]) -> list[CapturePlanItem]:
    """把缺失元素变成用户可逐项执行的捕获计划，而不是无顺序的徽标堆。"""
    referenced = referenced_elements_in_order(draft.workflow)
    order = {name: index for index, name in enumerate(referenced)}
    requests = {
        item.name: (index, item)
        for index, item in enumerate(draft.element_requests)
    }
    names = sorted(
        (name for name in referenced if name in requests),
        key=lambda name: (order[name], requests[name][0]),
    )
    return [
        CapturePlanItem(
            name=name,
            purpose=requests[name][1].purpose,
            element_kind=requests[name][1].element_kind,
            capture_after=requests[name][1].capture_after,
            order=index,
            captured=name in known,
        )
        for index, name in enumerate(names)
    ]


def review_validated(
    result: DraftValidationResult,
    request: GenerationRequest,
    *,
    draft_id: str,
    provider_name: str,
    model_name: str,
    repair_round: int,
    base_workflow: dict[str, Any] | None = None,
) -> ReviewResult:
    """纯函数：把已校验草稿变成审阅面，不调用模型。"""
    unresolved = list(result.draft.unresolved)
    known = set(request.package.existing_elements)
    missing = sorted(referenced_elements(result.draft.workflow) - known)
    for name in missing:
        marker = f"capture:{name}"
        if marker not in unresolved:
            unresolved.append(marker)
    if any(item.startswith("clarify:") for item in unresolved) or result.draft.questions:
        status: Literal["ready", "needs_capture", "needs_clarification"] = "needs_clarification"
    elif unresolved:
        status = "needs_capture"
    else:
        status = "ready"
    review = DraftReview(
        draft_id=draft_id,
        status=status,
        provider=provider_name,
        model=model_name,
        catalog_digest=result.draft.catalog_digest,
        goal_spec=result.draft.goal_spec,
        acceptance_spec=result.draft.acceptance_spec,
        element_requests=result.draft.element_requests,
        unresolved=unresolved,
        questions=result.draft.questions,
        capture_items=[
            CaptureItem(
                name=item[len("capture:"):].strip(),
                captured=item[len("capture:"):].strip() in known,
            )
            for item in unresolved
            if item.startswith("capture:")
        ],
        capture_plan=capture_plan_for(result.draft, known),
        changes=diff_workflows(base_workflow, result.draft.workflow),
        workflow=result.draft.workflow,
        validation={"ok": True, "status": status, "repair_rounds": repair_round},
    )
    return ReviewResult(review=review, draft=result.draft, repair_rounds=repair_round)


def build_review(
    request: GenerationRequest,
    provider: ModelProvider,
    catalog: CommandCatalog,
    *,
    draft_id: str,
    provider_name: str,
    model_name: str,
    base_workflow: dict[str, Any] | None = None,
) -> ReviewResult:
    """有界生成 + 审阅门禁；错误码沿用 S1，不在这里吞掉或改码。"""
    max_rounds = int(request.package.policy.get("max_repair_rounds", 2)) + 1
    errors: list[str] = []
    result = None
    for repair_round in range(max_rounds):
        attempt = request.model_copy(
            update={"repair_round": repair_round, "validation_errors": list(errors)}
        )
        try:
            result = generate_draft(attempt, provider, catalog)
        except DraftValidationError as exc:
            errors.append(f"{exc.code}: {exc}")
            if repair_round + 1 >= max_rounds:
                raise
            continue
        break
    if result is None:  # pragma: no cover - 循环必然 return/raise，留作防御
        raise ReviewError("no_review", "审阅流程没有产出草稿")

    return review_validated(
        result,
        request,
        draft_id=draft_id,
        provider_name=provider_name,
        model_name=model_name,
        repair_round=repair_round,
        base_workflow=base_workflow,
    )
