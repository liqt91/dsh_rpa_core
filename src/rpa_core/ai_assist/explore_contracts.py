"""APA-S6A：DOM 语义探索的数据契约；不接 Provider、不执行页面动作。"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import Field, model_validator

from .contracts import ContractModel


class Rect(ContractModel):
    x: float
    y: float
    width: float = Field(ge=0)
    height: float = Field(ge=0)


class ViewportLayout(ContractModel):
    viewport_width: int = Field(gt=0)
    viewport_height: int = Field(gt=0)
    dpr: float = Field(gt=0)
    scroll_x: float = 0
    scroll_y: float = 0


class DomNode(ContractModel):
    node_id: str = Field(min_length=1, max_length=64)
    parent_id: str | None = None
    tag: str
    role: str = ""
    frame_id: str = "0"
    frame_url: str = ""
    element_id: str = ""
    input_type: str = ""
    placeholder: str = ""
    text: str = ""
    class_name: str = ""
    aria_selected: str | None = None
    selected: bool = False
    selection_evidence: list[str] = Field(default_factory=list, max_length=20)
    disabled: bool = False
    selector: str = ""
    action_selector: str = ""
    action_tag: str = ""
    target_url: str = ""
    category: str = "safe"
    rect: Rect
    in_viewport: bool = False
    occluded: bool | None = None
    covering_node_id: str = ""
    coverage_ratio: float | None = Field(default=None, ge=0, le=1)
    hit_samples: int | None = Field(default=None, ge=0, le=15)
    clipped_by: list[str] = Field(default_factory=list, max_length=8)
    position: str = "static"
    z_index: str = "auto"
    group_id: str = ""
    group_text: str = ""
    executable: bool = False


class LayoutWarning(ContractModel):
    kind: Literal["POSITIONED_REGION_OVERLAP"]
    above_node_id: str
    below_node_id: str
    overlap: Rect
    overlap_ratio: float = Field(gt=0, le=1)
    affected_node_ids: list[str] = Field(default_factory=list, max_length=30)


class VisualRegion(ContractModel):
    region_id: str = Field(min_length=1)
    source: Literal["canvas", "closed_shadow", "inaccessible_frame", "image", "other"]
    bbox: Rect
    screenshot_ref: str = ""
    screenshot_hash: str = ""
    covered: bool = False
    uncaptured_reason: str = ""


class ResultItem(ContractModel):
    title: str = Field(default="", max_length=500)
    text: str = Field(default="", max_length=4000)
    url: str = Field(default="", max_length=2000)
    evidence_node_ids: list[str] = Field(min_length=1, max_length=8)
    group_id: str = ""


class ResultGroup(ContractModel):
    group_id: str
    text: str
    links: list[str] = Field(default_factory=list, max_length=5)
    evidence_node_ids: list[str] = Field(default_factory=list, max_length=8)


class SuccessPredicate(ContractModel):
    selected_text: str = Field(default="", max_length=200)
    selection_trigger_text: str = Field(default="", max_length=100)
    url_contains: str = Field(default="", max_length=500)
    node_state: dict[str, str] = Field(default_factory=dict)
    visual_state: dict[str, str] = Field(default_factory=dict)

    @model_validator(mode="after")
    def validate_non_empty(self) -> SuccessPredicate:
        if not (self.selected_text or self.url_contains or self.node_state or self.visual_state):
            raise ValueError("success predicate 至少声明一个条件")
        return self


class ExplorationCriteria(ContractModel):
    success_predicates: list[SuccessPredicate] = Field(default_factory=list, max_length=8)
    require_results: bool = False
    require_result_links: bool = False
    require_result_groups: bool = True


class WatchPoint(ContractModel):
    url: str
    goal_revision: int = Field(ge=1)
    revision: int = Field(ge=0)
    observation_seq: int = Field(ge=1)
    action_epoch: str


class ExploreDecision(ContractModel):
    action: Literal["act", "observe", "wait", "finish"]
    node_id: str | None = None
    operation: Literal["click", "hover", "scroll", "type", "press_enter", "press_escape"] | None = (
        None
    )
    text: str = Field(default="", max_length=500)
    cursor: str = Field(default="", max_length=500)
    rationale: str = Field(default="", max_length=500)
    expected_progress: str = Field(default="", max_length=300)
    success_signal: str = Field(default="", max_length=300)
    success_predicate: SuccessPredicate | None = None
    result: list[ResultItem] = Field(default_factory=list, max_length=5)

    @model_validator(mode="after")
    def validate_action_fields(self) -> ExploreDecision:
        if self.action == "act":
            if not self.node_id or self.operation is None:
                raise ValueError("act 必须提供 node_id 和 operation")
            if self.operation == "type" and not self.text:
                raise ValueError("type 必须提供非空 text")
        if self.action == "observe" and not self.cursor:
            raise ValueError("observe 必须提供 cursor")
        if self.action != "finish" and self.result:
            raise ValueError("只有 finish 可以携带 result")
        return self


class Observation(ContractModel):
    observation_id: str
    snapshot_id: str
    observation_seq: int = Field(ge=1)
    goal_revision: int = Field(ge=1)
    action_epoch: str
    url: str
    title: str = ""
    tab_id: int
    node_diff: dict[str, list[str]] = Field(default_factory=dict)
    layout: ViewportLayout
    layout_warnings: list[LayoutWarning] = Field(default_factory=list)
    blocker: str = ""


class HostCircuitState(ContractModel):
    host: str
    state: Literal["NORMAL", "SUSPECTED", "COOLDOWN", "MANUAL_REQUIRED", "VERIFY", "STOPPED"]
    consecutive_errors: int = Field(default=0, ge=0)
    last_status: int | None = None
    last_evidence: str = ""
    revision: int = Field(default=0, ge=0)
    cooldown_until: float | None = None
    last_successful_action: str = ""


class SemanticExplorationResult(ContractModel):
    status: Literal["completed", "needs_user", "blocked", "budget_exceeded", "needs_review"]
    path: list[Observation] = Field(default_factory=list)
    results: list[ResultItem] = Field(default_factory=list)
    observed_node_ids: list[str] = Field(default_factory=list)
    covered_regions: list[str] = Field(default_factory=list)
    uncaptured_regions: list[VisualRegion] = Field(default_factory=list)
    confirmed_expectations: dict[str, dict[str, Any]] = Field(default_factory=dict)
    layout_warnings: list[LayoutWarning] = Field(default_factory=list)


class DomSnapshot(ContractModel):
    snapshot_id: str
    url: str
    title: str = ""
    ready_state: str = ""
    captcha: bool = False
    login_required: bool = False
    unknown_challenge: bool = False
    body_excerpt: str = ""
    page_error_status: int | None = None
    node_count: int = Field(default=0, ge=0)
    truncated: bool = False
    layout: ViewportLayout
    nodes: list[DomNode] = Field(default_factory=list)
    visual_regions: list[VisualRegion] = Field(default_factory=list)
    uncaptured_regions: list[VisualRegion] = Field(default_factory=list)
    layout_warnings: list[LayoutWarning] = Field(default_factory=list)


class CoverageDirectory(ContractModel):
    total_nodes: int = Field(ge=0)
    observed_node_ids: list[str] = Field(default_factory=list)
    remaining_node_ids: list[str] = Field(default_factory=list)
    covered_regions: list[str] = Field(default_factory=list)
    uncaptured_regions: list[str] = Field(default_factory=list)
    has_more: bool
    complete: bool


class SnapshotPage(ContractModel):
    snapshot_id: str
    nodes: list[DomNode] = Field(default_factory=list, max_length=200)
    next_cursor: str = ""
    has_more: bool
    coverage: CoverageDirectory
