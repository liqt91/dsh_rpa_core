"""S2：一次范围授权、目标页范围与可验证的搭建状态机。"""

from dataclasses import dataclass, field
from typing import Any, Literal
from urllib.parse import urlparse

from pydantic import BaseModel, ConfigDict, Field

from .evidence import EvidenceLog, ExecutionEvidence, redact_url


class BuildModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class BuildGrant(BuildModel):
    allowed_origins: list[str] = Field(min_length=1)
    allowed_actions: set[str] = Field(min_length=1)
    max_actions: int = Field(default=20, ge=1)
    max_seconds: float = Field(default=120, gt=0)
    no_progress_limit: int = Field(default=2, ge=1)
    confirmed: bool = False
    actions_used: int = 0
    started_at: float = 0.0


class RunScope(BuildModel):
    session_id: str
    tab_id: int
    allowed_origins: list[str] = Field(min_length=1)

    def assert_browser(self, browser: "FakeBrowser") -> None:
        if browser.tab_id != self.tab_id:
            raise BuildError("TAB_OUT_OF_SCOPE")
        origin = _origin(browser.url)
        if origin not in set(self.allowed_origins) and browser.page_id != "blank":
            raise BuildError("ORIGIN_NOT_ALLOWED")


class BuildStep(BuildModel):
    action: Literal["open", "capture", "input", "click", "read", "screenshot"]
    element: str | None = None
    url: str | None = None
    text: str | None = None
    capture_after: str | None = None
    expected_after: str | None = None
    snapshot_id: int | None = None
    node: str | None = None


class BuildResult(BuildModel):
    status: Literal["ready"]
    outputs: list[Any]
    confirmation_count: int
    actions_used: int


class BuildError(RuntimeError):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class FakeElement:
    name: str
    role: str = "button"
    text: str = ""
    visible: bool = True
    enabled: bool = True
    matched_count: int = 1


@dataclass
class FakePage:
    page_id: str
    url: str
    elements: dict[str, FakeElement]
    rows: list[Any] = field(default_factory=list)


@dataclass
class FakeBrowser:
    """只按显式状态表迁移；不在表里的动作绝不成功。"""

    pages: dict[str, FakePage]
    transitions: dict[tuple[str, str, str], str]
    page_id: str = "blank"
    url: str = "about:blank"
    tab_id: int = 1
    foreground_tab_id: int = 99
    snapshot_id: int = 0
    events: list[dict[str, Any]] = field(default_factory=list)
    hints: list[dict[str, Any]] = field(default_factory=list)

    @property
    def page(self) -> FakePage:
        return self.pages[self.page_id]

    def execute(self, action: str, step: BuildStep) -> Any:
        if action == "open":
            self.page_id = "home"
            self.url = str(step.url)
        elif action != "screenshot":
            element = self.page.elements.get(str(step.element))
            if element is None or not element.visible or not element.enabled:
                raise BuildError("ELEMENT_NOT_FOUND")
        if action == "capture":
            result: Any = self.page.elements[str(step.element)]
        elif action == "read":
            result = self.page.rows
        elif action == "screenshot":
            result = {"tabId": self.tab_id, "url": self.url}
        elif action == "open":
            result = {"tabId": self.tab_id, "url": self.url}
        else:
            next_page = self.transitions.get(
                (self.page_id, action, str(step.element)), self.page_id
            )
            self.page_id = next_page
            self.url = self.page.url
            result = {}
        self.snapshot_id += 1
        self.events.append({"action": action, "element": step.element, "page": self.page_id})
        return result


def _origin(url: str) -> str:
    parsed = urlparse(url)
    return f"{parsed.scheme}://{parsed.netloc}"


class BuildController:
    def __init__(
        self, grant: BuildGrant, scope: RunScope, browser: FakeBrowser,
        flow_name: str = "", evidence_log: EvidenceLog | None = None,
    ):
        self.grant = grant
        self.scope = scope
        self.browser = browser
        self.flow_name = flow_name
        self.evidence = evidence_log or EvidenceLog(
            session_id=scope.session_id, tab_id=scope.tab_id,
        )
        self.confirmation_count = 0
        self._no_progress = 0
        self._last_signature: tuple[str, str, str] | None = None
        self._now = 0.0

    def authorize(self) -> None:
        if self.grant.confirmed:
            return
        self.grant.confirmed = True
        self.grant.started_at = self._now
        self.confirmation_count = 1

    def _check(self, step: BuildStep) -> None:
        if not self.grant.confirmed:
            raise BuildError("GRANT_REQUIRED")
        if step.action not in self.grant.allowed_actions:
            raise BuildError("ACTION_NOT_GRANTED")
        if self.grant.actions_used >= self.grant.max_actions:
            raise BuildError("BUDGET_EXCEEDED")
        if self._now - self.grant.started_at > self.grant.max_seconds:
            raise BuildError("TIME_BUDGET_EXCEEDED")
        if step.action == "open" and _origin(str(step.url)) not in set(self.grant.allowed_origins):
            raise BuildError("ORIGIN_NOT_ALLOWED")
        if step.snapshot_id is not None and step.snapshot_id != self.browser.snapshot_id:
            raise BuildError("STALE_SNAPSHOT")
        self.scope.assert_browser(self.browser)
        signature = (step.action, str(step.element), self.browser.page_id)
        if (
            step.action in {"input", "click"}
            and signature == self._last_signature
            and self._no_progress + 1 >= self.grant.no_progress_limit
        ):
            raise BuildError("NO_PROGRESS")
        if step.capture_after and step.capture_after != self.browser.page_id:
            raise BuildError("CAPTURE_PRECONDITION")

    def execute_one(self, step: BuildStep) -> Any:
        """单步搭建，供有界探索复用授权/范围/后置谓词/预算校验；失败不重试。

        成功与失败都记一条运行证据；异常原样抛出，保持既有错误码契约。
        """
        try:
            result = self._execute(step)
        except BuildError:
            self._record(step, ok=False)
            raise
        self._record(step, ok=True)
        return result

    def _record(self, step: BuildStep, *, ok: bool) -> None:
        screenshot_ref = None
        if step.action == "screenshot":
            screenshot_ref = (
                f"{self.scope.session_id}/{self.browser.tab_id}/"
                f"{self.browser.snapshot_id}"
            )
        self.evidence.record(ExecutionEvidence(
            session_id=self.scope.session_id,
            tab_id=self.browser.tab_id,
            url=redact_url(self.browser.url),
            flow=self.flow_name,
            node=step.node or "",
            element=step.element or "",
            action=step.action,
            ok=ok,
            screenshot_ref=screenshot_ref,
        ))

    def _execute(self, step: BuildStep) -> Any:
        self._check(step)
        before = self.browser.page_id
        self.browser.hints.append({"tabId": self.browser.tab_id, "active": True})
        try:
            result = self.browser.execute(step.action, step)
        finally:
            self.browser.hints.append({"tabId": self.browser.tab_id, "active": False})
        self.grant.actions_used += 1
        if step.expected_after and step.expected_after != self.browser.page_id:
            raise BuildError("POSTCONDITION_FAILED")
        if step.action in {"input", "click"}:
            self._no_progress = self._no_progress + 1 if before == self.browser.page_id else 0
            self._last_signature = (
                (step.action, str(step.element), before)
                if before == self.browser.page_id
                else None
            )
        return result

    def run(self, steps: list[BuildStep]) -> BuildResult:
        self.authorize()
        outputs = []
        for step in steps:
            result = self.execute_one(step)
            if step.action in {"read", "screenshot"}:
                outputs.append(result)
        return BuildResult(
            status="ready",
            outputs=outputs,
            confirmation_count=self.confirmation_count,
            actions_used=self.grant.actions_used,
        )
