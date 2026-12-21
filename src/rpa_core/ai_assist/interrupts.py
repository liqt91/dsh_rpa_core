"""rpa_core 的人工中断协议：在 LangGraph 标准结构上扩展领域负载。"""

from __future__ import annotations

from typing import Any, Literal

from langgraph.prebuilt.interrupt import ActionRequest, HumanInterrupt, HumanInterruptConfig


class DraftInterrupt(HumanInterrupt, total=False):
    """草稿审阅中断：保留 HumanInterrupt 标准字段，附加 RPA 领域审阅面。"""

    kind: Literal["draft_review"]
    draft_id: str
    review: dict[str, Any]


class ClarifyInterrupt(HumanInterrupt, total=False):
    """设计期提问/选择题中断；原始回答由调用方按用户输入处理。"""

    kind: Literal["clarify"]
    draft_id: str
    questions: list[dict[str, Any]]


class ElementCaptureInterrupt(HumanInterrupt, total=False):
    """草稿元素资产待捕获；复用审阅面，但不冒充最终草稿审阅。"""

    kind: Literal["element_capture"]
    draft_id: str
    review: dict[str, Any]


class PageProbeInterrupt(HumanInterrupt, total=False):
    """网页只读探页授权：明确 URL 和动作范围，accept 之前不得探页。"""

    kind: Literal["page_probe_authorization"]
    draft_id: str
    url: str
    scope: list[str]


def make_clarify_interrupt(
    draft_id: str,
    questions: list[dict[str, Any]],
) -> ClarifyInterrupt:
    return ClarifyInterrupt(
        action_request=ActionRequest(
            action="answer_clarification",
            args={"draft_id": draft_id},
        ),
        config=HumanInterruptConfig(
            allow_ignore=False,
            allow_respond=True,
            allow_edit=False,
            allow_accept=False,
        ),
        description="回答以下问题后继续只读探索",
        kind="clarify",
        draft_id=draft_id,
        questions=questions,
    )


def make_element_capture_interrupt(
    draft_id: str,
    review: dict[str, Any],
) -> ElementCaptureInterrupt:
    return ElementCaptureInterrupt(
        action_request=ActionRequest(
            action="capture_workflow_elements",
            args={"draft_id": draft_id},
        ),
        config=HumanInterruptConfig(
            allow_ignore=False,
            allow_respond=True,
            allow_edit=False,
            allow_accept=True,
        ),
        description="按中文语义名捕获元素，再重校验同一草稿",
        kind="element_capture",
        draft_id=draft_id,
        review=review,
    )


def make_page_probe_interrupt(draft_id: str, url: str) -> PageProbeInterrupt:
    return PageProbeInterrupt(
        action_request=ActionRequest(
            action="probe_webpage",
            args={"draft_id": draft_id, "url": url},
        ),
        config=HumanInterruptConfig(
            allow_ignore=False,
            allow_respond=False,
            allow_edit=False,
            allow_accept=True,
        ),
        description="授权后打开该页面，只读标题和可交互元素，再继续设计期编排",
        kind="page_probe_authorization",
        draft_id=draft_id,
        url=url,
        scope=["新建独立标签页", "读取标题和前 30 个可交互元素", "读取后关闭标签页"],
    )


def make_draft_interrupt(draft_id: str, review: dict[str, Any]) -> DraftInterrupt:
    """创建草稿审阅中断负载；不携带密钥或模型原始配置。"""
    return DraftInterrupt(
        action_request=ActionRequest(
            action="apply_workflow_draft",
            args={"draft_id": draft_id},
        ),
        config=HumanInterruptConfig(
            allow_ignore=True,
            allow_respond=True,
            allow_edit=True,
            allow_accept=True,
        ),
        description="请审阅流程草稿，确认、编辑或补充后再应用",
        kind="draft_review",
        draft_id=draft_id,
        review=review,
    )


def first_interrupt_response(response: Any) -> Any:
    """兼容单项与多项 interrupt 响应；保持现有字符串 resume 协议。"""
    if isinstance(response, list):
        if len(response) != 1:
            raise ValueError("DRAFT_REVIEW_RESPONSE_INVALID")
        return response[0]
    return response
