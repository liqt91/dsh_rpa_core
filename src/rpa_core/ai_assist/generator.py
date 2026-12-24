"""S1：从原始模型文本到可审阅草稿的真实校验链。"""

import json
from collections.abc import Iterable
from typing import Any

from pydantic import ValidationError

from rpa_core.catalog import CommandCatalog, build_agent_view
from rpa_core.compiler import WorkflowCompileError, WorkflowCompiler
from rpa_core.model.workflow import Workflow

from .contracts import (
    CapabilityPackage,
    DraftValidationResult,
    GenerationRequest,
    WorkflowDraft,
)
from .provider import ModelProvider


class DraftValidationError(ValueError):
    def __init__(self, code: str, message: str, *, node_id: str | None = None):
        super().__init__(message)
        self.code = code
        self.node_id = node_id


def build_capability_package(
    catalog: CommandCatalog,
    *,
    allowed_commands: Iterable[str],
    element_param_keys: Iterable[str],
    existing_elements: Iterable[str] = (),
    environment: dict[str, Any] | None = None,
    policy: dict[str, Any] | None = None,
) -> CapabilityPackage:
    """从不可变 catalog 现算任务子集，不手维护第二份命令说明。"""
    allowed = set(allowed_commands)
    view = build_agent_view(catalog, element_param_keys=element_param_keys)
    cards = {card["semantic_id"]: card for card in view["commands"]}
    return CapabilityPackage(
        catalog_digest=catalog.digest,
        commands=cards,
        allowed_commands=sorted(allowed),
        existing_elements=list(existing_elements),
        environment=environment or {},
        policy=policy or {"allow_raw_selectors": False, "max_repair_rounds": 2},
    )


def _walk_nodes(value: Any):
    if isinstance(value, dict):
        if value.get("type") in {"action", "forEachElement"}:
            yield value
        for child in value.values():
            yield from _walk_nodes(child)
    elif isinstance(value, list):
        for item in value:
            yield from _walk_nodes(item)


def _element_names(draft: WorkflowDraft) -> set[str]:
    names = {request.name for request in draft.element_requests}
    if len(names) != len(draft.element_requests):
        raise DraftValidationError(
            "duplicate_element_name", "元素请求里的中文名称不能重复"
        )
    return names


def _validate_element_ref(
    name: str,
    *,
    available: set[str],
    node_id: str,
) -> None:
    if name not in available:
        raise DraftValidationError(
            "unknown_element", f"节点 {node_id} 引用了未声明元素: {name}", node_id=node_id
        )


def _validate_action(
    node: dict[str, Any],
    package: CapabilityPackage,
    available_elements: set[str],
) -> None:
    node_id = str(node.get("id") or "")
    command = str(node.get("command") or "")
    card = package.commands.get(command)
    if card is None:
        raise DraftValidationError(
            "unknown_command", f"节点 {node_id} 使用未知命令: {command}", node_id=node_id
        )
    if command not in set(package.allowed_commands):
        raise DraftValidationError(
            "command_not_granted", f"节点 {node_id} 的命令未获本次授权: {command}", node_id=node_id
        )
    aliases = node.get("output_aliases") or {}
    if isinstance(aliases, dict):
        output_fields = set(card.get("x_outputs") or {})
        for field, alias in aliases.items():
            if not isinstance(alias, str):
                continue  # 非字符串别名交给后面的 Workflow Schema 统一报错
            if field in output_fields:
                continue
            if alias in output_fields:
                wrong = json.dumps({field: alias}, ensure_ascii=False)
                corrected = json.dumps({alias: field}, ensure_ascii=False)
                raise DraftValidationError(
                    "invalid_output_alias",
                    f"节点 {node_id} 的 output_aliases 写反了：{wrong} 应改为 {corrected}；"
                    "键是命令输出字段，值才是后续引用变量名",
                    node_id=node_id,
                )
            raise DraftValidationError(
                "invalid_output_alias",
                f"节点 {node_id} 的 output_aliases 含未知输出字段 {field}；"
                f"可选字段为 {sorted(output_fields)}",
                node_id=node_id,
            )
    params = card.get("params") or {}
    element_params = set(card.get("element_params") or [])
    with_values = node.get("with") or {}
    refs = node.get("elementRefs") or {}
    unknown_params = sorted(set(with_values) - set(params))
    if unknown_params:
        raise DraftValidationError(
            "unknown_parameter",
            f"节点 {node_id} 含未声明参数: {unknown_params}",
            node_id=node_id,
        )
    allow_raw = bool(package.policy.get("allow_raw_selectors", False))
    for key in element_params & set(with_values):
        if not allow_raw:
            raise DraftValidationError(
                "raw_selector_forbidden",
                f"节点 {node_id} 的元素参数 {key} 必须使用中文元素引用",
                node_id=node_id,
            )
        if key in refs:
            raise DraftValidationError(
                "element_snapshot_conflict",
                f"节点 {node_id} 的参数 {key} 不能同时有值和元素引用",
                node_id=node_id,
            )
    for key in refs:
        if key not in element_params:
            raise DraftValidationError(
                "invalid_element_param",
                f"节点 {node_id} 的参数 {key} 不支持元素引用",
                node_id=node_id,
            )
        _validate_element_ref(str(refs[key]), available=available_elements, node_id=node_id)
    for key, spec in params.items():
        if spec.get("required") and key not in with_values and key not in refs:
            raise DraftValidationError(
                "missing_required_parameter",
                f"节点 {node_id} 缺少必填参数: {key}",
                node_id=node_id,
            )


def _validate_for_each_element(
    node: dict[str, Any],
    package: CapabilityPackage,
    available_elements: set[str],
) -> None:
    node_id = str(node.get("id") or "")
    refs = node.get("elementRefs") or {}
    if "selector" in node and not package.policy.get("allow_raw_selectors", False):
        raise DraftValidationError(
            "raw_selector_forbidden",
            f"节点 {node_id} 的元素组必须使用中文元素引用",
            node_id=node_id,
        )
    if "selector" not in refs:
        raise DraftValidationError(
            "element_ref_required", f"节点 {node_id} 缺少元素组引用", node_id=node_id
        )
    _validate_element_ref(str(refs["selector"]), available=available_elements, node_id=node_id)


def validate_draft(
    raw: str,
    package: CapabilityPackage,
    catalog: CommandCatalog,
) -> DraftValidationResult:
    try:
        document = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise DraftValidationError("invalid_json", f"模型原文不是合法 JSON: {exc.msg}") from exc
    try:
        draft = WorkflowDraft.model_validate(document)
    except ValidationError as exc:
        raise DraftValidationError("invalid_draft", "草稿不符合 WorkflowDraft 契约") from exc
    if draft.catalog_digest != package.catalog_digest:
        raise DraftValidationError("catalog_digest_mismatch", "草稿绑定的 catalog digest 已变化")
    available_elements = _element_names(draft) | set(package.existing_elements)
    for node in _walk_nodes(draft.workflow):
        if node.get("type") == "action":
            _validate_action(node, package, available_elements)
        else:
            _validate_for_each_element(node, package, available_elements)
    try:
        workflow = Workflow.model_validate(draft.workflow)
    except ValidationError as exc:
        raise DraftValidationError("invalid_workflow", "workflow 不符合现有 AST 模型") from exc
    granted = {capability for manifest in catalog.values() for capability in manifest.capabilities}
    try:
        WorkflowCompiler(catalog).compile(workflow, granted)
    except WorkflowCompileError as exc:
        raise DraftValidationError("compile_error", str(exc), node_id=exc.node_id) from exc
    if any(item.startswith("clarify:") for item in draft.unresolved):
        status = "needs_clarification"
    elif draft.unresolved:
        status = "needs_capture"
    else:
        status = "ready"
    return DraftValidationResult(status=status, draft=draft)


def generate_draft(
    request: GenerationRequest,
    provider: ModelProvider,
    catalog: CommandCatalog,
) -> DraftValidationResult:
    max_rounds = int(request.package.policy.get("max_repair_rounds", 2))
    if request.repair_round > max_rounds:
        raise DraftValidationError("repair_limit_exceeded", "已超过本次允许的修复轮数")
    raw = provider.generate(request)
    return validate_draft(raw, request.package, catalog)
