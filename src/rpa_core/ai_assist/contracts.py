"""AI 编排的设计期契约；只描述数据，不接模型厂商或浏览器。"""

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class ContractModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class GoalSpec(ContractModel):
    goal: str = Field(min_length=1)
    inputs: dict[str, Any] = Field(default_factory=dict)
    fields: list[str] = Field(min_length=1)
    expand_before_extract: bool = False
    filters: dict[str, Any] = Field(default_factory=dict)
    sort: str | None = None
    paginate: bool = False
    dedupe: bool = False
    output_format: Literal["json", "text"] = "json"
    assumptions: list[str] = Field(default_factory=list)

    @field_validator("fields")
    @classmethod
    def validate_fields(cls, value: list[str]) -> list[str]:
        if any(not item.strip() for item in value):
            raise ValueError("输出字段不能包含空字符串")
        if len(set(value)) != len(value):
            raise ValueError("输出字段不能重复")
        return value


class AcceptanceRule(ContractModel):
    predicate: str = Field(min_length=1)
    target: str | None = None
    required: bool = True


class ElementRequest(ContractModel):
    name: str = Field(min_length=1)
    kind: Literal["browser", "desktop"] = "browser"
    element_kind: Literal["element", "group"] = "element"
    purpose: str = Field(min_length=1)
    capture_after: str | None = None
    expected_role: str | None = None
    expected_text: str | None = None

    @field_validator("name")
    @classmethod
    def validate_chinese_name(cls, value: str) -> str:
        if not any("\u4e00" <= char <= "\u9fff" for char in value):
            raise ValueError("元素名必须包含中文语义")
        if any(char in value for char in ("/", "\\")):
            raise ValueError("元素名不能包含路径分隔符")
        return value


class ClarifyOption(ContractModel):
    """选择题的一个可点选项；value 是提交给模型的回答文本。"""

    value: str = Field(min_length=1)
    label: str = Field(min_length=1)


class ClarifyQuestion(ContractModel):
    """结构化选择题：能选项化的问题就不要写成自由文本未决项。"""

    id: str = Field(min_length=1)
    question: str = Field(min_length=1)
    options: list[ClarifyOption] = Field(min_length=2)
    allow_custom: bool = True
    target: str | None = None


class CapabilityPackage(ContractModel):
    schema_version: Literal["1.0"] = "1.0"
    catalog_digest: str = Field(min_length=1)
    commands: dict[str, dict[str, Any]]
    allowed_commands: list[str] = Field(min_length=1)
    existing_elements: list[str] = Field(default_factory=list)
    environment: dict[str, Any] = Field(default_factory=dict)
    policy: dict[str, Any] = Field(
        default_factory=lambda: {
            "allow_raw_selectors": False,
            "max_repair_rounds": 2,
        }
    )

    @model_validator(mode="after")
    def validate_command_scope(self) -> "CapabilityPackage":
        unknown = sorted(set(self.allowed_commands) - set(self.commands))
        if unknown:
            raise ValueError(f"授权命令不在能力卡片中: {unknown}")
        return self


class WorkflowDraft(ContractModel):
    kind: Literal["workflow_draft"] = "workflow_draft"
    catalog_digest: str = Field(min_length=1)
    goal_spec: GoalSpec
    acceptance_spec: list[AcceptanceRule] = Field(min_length=1)
    workflow: dict[str, Any]
    element_requests: list[ElementRequest] = Field(default_factory=list)
    questions: list[ClarifyQuestion] = Field(default_factory=list)
    unresolved: list[str] = Field(default_factory=list)


class GenerationRequest(ContractModel):
    mode: Literal["create", "edit", "repair"] = "create"
    goal: str = Field(min_length=1)
    # 对话式编排：用户逐轮补充的真实信息（不是模型输出）；模型必须优先采用，
    # 已明确的信息不得再写入 unresolved（见 real_provider 的提示词约束）。
    notes: list[str] = Field(default_factory=list)
    repair_round: int = Field(default=0, ge=0, le=2)
    validation_errors: list[str] = Field(default_factory=list)
    package: CapabilityPackage


class DraftValidationResult(ContractModel):
    status: Literal["ready", "needs_capture", "needs_clarification"]
    draft: WorkflowDraft


ActionKind = Literal[
    "probe_page",
    "snapshot_page",
    "request_element",
    "verify_element",
    "generate_draft",
    "repair_draft",
    "ask_user",
    "finish",
]


class NextAction(ContractModel):
    """模型唯一能提出的动作信封；args 还需通过逐动作 Schema 与 PolicyGate。"""

    kind: ActionKind
    action_id: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9._-]+$")
    state_version: int = Field(ge=0)
    args: dict[str, Any] = Field(default_factory=dict)
    reason: str = Field(default="", max_length=500)


class ToolResult(ContractModel):
    """工具结构化回执；output 只放脱敏摘要，大证据通过 evidence_refs 引用。"""

    action_id: str = Field(min_length=1, max_length=64)
    state_version: int = Field(ge=0)
    status: Literal["succeeded", "failed"]
    output: dict[str, Any] = Field(default_factory=dict)
    error_code: str | None = None
    evidence_refs: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_error_contract(self) -> "ToolResult":
        if self.status == "succeeded" and self.error_code is not None:
            raise ValueError("成功结果不得携带 error_code")
        if self.status == "failed" and not self.error_code:
            raise ValueError("失败结果必须携带 error_code")
        return self


class ProbePolicy(ContractModel):
    """一次网页探索的交互层级与硬预算；高风险动作始终逐次授权。"""

    interaction_level: Literal["read_only", "safe", "guided"] = "guided"
    hover_limit: int = Field(default=50, ge=0, le=50)
    click_limit: int = Field(default=50, ge=0, le=50)


class AgentBudget(ContractModel):
    max_decisions: int = Field(default=12, ge=1)
    max_actions: int = Field(default=12, ge=1)
    max_model_calls: int = Field(default=4, ge=1)
    max_page_probes: int = Field(default=2, ge=1)
    max_repairs: int = Field(default=2, ge=1)
    no_progress_limit: int = Field(default=2, ge=1)
    tool_timeout_seconds: int = Field(default=30, ge=1, le=300)


class BudgetUsage(ContractModel):
    decisions: int = Field(default=0, ge=0)
    actions: int = Field(default=0, ge=0)
    model_calls: int = Field(default=0, ge=0)
    page_probes: int = Field(default=0, ge=0)
    repairs: int = Field(default=0, ge=0)


class AgentState(ContractModel):
    """可进入 checkpoint 的确定性状态；ready/applied 不接受模型直接写入。"""

    state_version: int = Field(default=0, ge=0)
    ready: bool = False
    exploration_ready: bool = False
    applied: bool = False
    finished: bool = False
    has_draft: bool = False
    validation_failed: bool = False
    authorized_probe_url: str | None = None
    no_progress: int = Field(default=0, ge=0)
    decision_context: dict[str, Any] = Field(default_factory=dict)
    usage: BudgetUsage = Field(default_factory=BudgetUsage)


class ActionRecord(ContractModel):
    action_id: str = Field(min_length=1, max_length=64)
    state_version: int = Field(ge=0)
    kind: ActionKind
    status: Literal["started", "running", "succeeded", "failed", "unknown"]
    scope: dict[str, Any]
    args_hash: str = Field(min_length=64, max_length=64)
    result: ToolResult | None = None
