"""S3：有界探索——每轮一个候选、固定后置谓词、预算有限、视觉线索不得直接落库。

探索只在设计期产出步骤候选；执行仍复用 S2 的 BuildController（授权/范围/后置/预算）。
视觉线索（CUA 局部图）不得带坐标执行，只能登记为待捕获请求（见 ADR 0028 §2.3.1）。
"""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from .build import BuildController, BuildError, BuildStep
from .contracts import ElementRequest


class ExplorationModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ExplorationBudget(ExplorationModel):
    max_rounds: int = Field(default=4, ge=1)
    max_actions: int = Field(default=12, ge=1)
    no_progress_limit: int = Field(default=2, ge=1)


class ExplorationCandidate(ExplorationModel):
    """一轮探索只提一个候选；必须带固定后置谓词，任何候选都不得携带屏幕坐标。"""

    action: Literal["click", "input", "open", "capture", "read"]
    element: str | None = None
    text: str | None = None
    url: str | None = None
    expected_page: str = Field(min_length=1)
    snapshot_id: int = Field(ge=0)
    cue: Literal["semantic", "visual"] = "semantic"
    cue_source: str | None = None
    x: int | None = None
    y: int | None = None


class ExplorationResult(ExplorationModel):
    status: Literal["settled", "stopped"]
    rounds: int
    actions_used: int
    captured: list[ElementRequest] = Field(default_factory=list)
    pending_capture: list[ElementRequest] = Field(default_factory=list)
    reason: str | None = None


class ExplorationError(RuntimeError):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


class ExplorationController:
    """包装 BuildController：每轮一个候选、后置谓词固定、无进展停止、视觉线索转捕获请求。"""

    def __init__(self, build: BuildController, budget: ExplorationBudget):
        self.build = build
        self.budget = budget

    def run(self, rounds: list[list[ExplorationCandidate]]) -> ExplorationResult:
        # 探索同样受一次范围授权约束，不逐候选确认。
        self.build.authorize()
        rounds_used = 0
        captured: list[ElementRequest] = []
        pending: list[ElementRequest] = []
        last_page = self.build.browser.page_id
        stalled = 0

        for candidates in rounds:
            if len(candidates) != 1:
                raise ExplorationError("ONE_CANDIDATE_PER_ROUND")
            candidate = candidates[0]

            # 坐标是运行期现场定点的产物，设计期探索也不得把它带进任何候选。
            if candidate.x is not None or candidate.y is not None:
                raise ExplorationError("COORDINATE_REJECTED")
            if rounds_used >= self.budget.max_rounds:
                return ExplorationResult(
                    status="stopped", rounds=rounds_used,
                    actions_used=self.build.grant.actions_used,
                    captured=captured, pending_capture=pending, reason="MAX_ROUNDS",
                )
            if self.build.grant.actions_used >= self.budget.max_actions:
                return ExplorationResult(
                    status="stopped", rounds=rounds_used,
                    actions_used=self.build.grant.actions_used,
                    captured=captured, pending_capture=pending, reason="MAX_ACTIONS",
                )
            if candidate.snapshot_id != self.build.browser.snapshot_id:
                raise ExplorationError("STALE_SNAPSHOT")

            if candidate.cue == "visual":
                # 视觉线索不得直接执行：登记为待捕获请求，交 S2 按图像 locator 契约重新捕获入库。
                if not candidate.element or not any(
                    "\u4e00" <= ch <= "\u9fff" for ch in candidate.element
                ):
                    raise ExplorationError("VISUAL_CUE_NEEDS_CHINESE_NAME")
                pending.append(ElementRequest(
                    name=candidate.element,
                    kind="desktop",
                    purpose=str(candidate.cue_source or "视觉线索待转受控定位"),
                    capture_after=candidate.expected_page,
                ))
                rounds_used += 1
                continue

            step = BuildStep(
                action=candidate.action,
                element=candidate.element,
                text=candidate.text,
                url=candidate.url,
                expected_after=candidate.expected_page,
                snapshot_id=candidate.snapshot_id,
            )
            try:
                self.build.execute_one(step)
            except BuildError as exc:
                # 预算/无进展属正常停止，带回已捕获结果；
                # 其余（后置失败、越权等）不重试，抛真实错误码。
                if exc.code in {"NO_PROGRESS", "BUDGET_EXCEEDED", "TIME_BUDGET_EXCEEDED"}:
                    return ExplorationResult(
                        status="stopped", rounds=rounds_used,
                        actions_used=self.build.grant.actions_used,
                        captured=captured, pending_capture=pending, reason=exc.code,
                    )
                raise ExplorationError(exc.code) from exc

            if candidate.element:
                captured.append(ElementRequest(
                    name=candidate.element,
                    purpose="探索试走发现的可交互元素",
                    capture_after=candidate.expected_page,
                ))
            rounds_used += 1

            current = self.build.browser.page_id
            if current == last_page and candidate.action in {"click", "input"}:
                stalled += 1
                if stalled >= self.budget.no_progress_limit:
                    return ExplorationResult(
                        status="stopped", rounds=rounds_used,
                        actions_used=self.build.grant.actions_used,
                        captured=captured, pending_capture=pending, reason="NO_PROGRESS",
                    )
            else:
                stalled = 0
            last_page = current

        return ExplorationResult(
            status="settled", rounds=rounds_used,
            actions_used=self.build.grant.actions_used,
            captured=captured, pending_capture=pending,
        )
