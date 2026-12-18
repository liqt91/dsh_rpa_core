"""rpa_core 的人工中断协议：在 LangGraph 标准结构上扩展领域负载。"""

from __future__ import annotations

from typing import Any, Literal

from langgraph.prebuilt.interrupt import ActionRequest, HumanInterrupt, HumanInterruptConfig


class DraftInterrupt(HumanInterrupt, total=False):
    """草稿审阅中断：保留 HumanInterrupt 标准字段，附加 RPA 领域审阅面。"""

    kind: Literal["draft_review"]
    draft_id: str
    review: dict[str, Any]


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
