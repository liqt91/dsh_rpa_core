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
