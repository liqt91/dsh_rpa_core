"""LangGraph 对话式草稿会话：生成→人工审阅→补充再生成。

只负责设计期状态与恢复；真实模型/探页由调用方注入，正式 workflow 运行不在此层。
"""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any, TypedDict

from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph import START, StateGraph
from langgraph.types import Command, interrupt

from .interrupts import (
    first_interrupt_response,
    make_draft_interrupt,
    make_page_probe_interrupt,
)


class DialogState(TypedDict, total=False):
    draft_id: str
    path: str
    goal: str
    messages: list[str]
    provider: str
    config_path: str
    page_facts: dict[str, Any] | None
    requires_explore: bool
    probe_url: str
    probe_authorized: bool
    draft: dict[str, Any]
    review: dict[str, Any]
    sha: str
    applied: bool
    pending_interrupt: dict[str, Any]


def _compile(explore_fn, generate_fn, detect_probe_fn, checkpointer: SqliteSaver):
    def needs_probe(state: DialogState) -> bool:
        return bool(
            state.get("requires_explore")
            and state.get("probe_url")
            and not state.get("probe_authorized")
        )

    def route(state: DialogState) -> str:
        return "authorize" if needs_probe(state) else "generate"

    def authorize(state: DialogState) -> dict[str, Any]:
        response = interrupt([
            make_page_probe_interrupt(state["draft_id"], state["probe_url"]),
        ])
        decision = first_interrupt_response(response)
        authorized = decision is True or (
            isinstance(decision, dict) and decision.get("authorized") is True
        )
        if not authorized:
            raise ValueError("PAGE_PROBE_AUTH_REQUIRED")
        return {"probe_authorized": True}

    def explore(state: DialogState) -> dict[str, Any]:
        if state.get("page_facts") is not None:
            return {}
        if not state.get("probe_authorized") or not state.get("probe_url"):
            raise RuntimeError("PAGE_PROBE_AUTH_REQUIRED")
        return {"page_facts": explore_fn(state)}

    def generate(state: DialogState) -> dict[str, Any]:
        return generate_fn(state)

    def review(state: DialogState) -> dict[str, Any]:
        response = interrupt([
            make_draft_interrupt(state["draft_id"], state["review"]),
        ])
        message = str(first_interrupt_response(response)).strip()
        probe_update = detect_probe_fn(state, message)
        return {
            "messages": [*state.get("messages", []), message],
            **probe_update,
        }

    builder = StateGraph(DialogState)
    builder.add_node("authorize", authorize)
    builder.add_node("explore", explore)
    builder.add_node("generate", generate)
    builder.add_node("review", review)
    builder.add_conditional_edges(START, route, ["authorize", "generate"])
    builder.add_edge("authorize", "explore")
    builder.add_edge("explore", "generate")
    builder.add_edge("generate", "review")
    builder.add_conditional_edges("review", route, ["authorize", "generate"])
    return builder.compile(checkpointer=checkpointer)


def _config(draft_id: str) -> dict[str, Any]:
    return {"configurable": {"thread_id": draft_id}}


def run_turn(
    db_path: Path,
    draft_id: str,
    initial_state: DialogState,
    *,
    explore_fn,
    generate_fn,
    detect_probe_fn=lambda state, message: {},
    resume_message: str | None = None,
    authorize_probe: bool = False,
) -> DialogState:
    """执行到下一次授权/审阅；授权或补充都不会重放已完成的探页。"""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(db_path, check_same_thread=False)
    try:
        graph = _compile(explore_fn, generate_fn, detect_probe_fn, SqliteSaver(connection))
        if authorize_probe:
            result = graph.invoke(
                Command(resume={"authorized": True}), config=_config(draft_id), version="v2",
            )
        elif resume_message is None:
            result = graph.invoke(initial_state, config=_config(draft_id), version="v2")
        else:
            result = graph.invoke(
                Command(resume=resume_message), config=_config(draft_id), version="v2",
            )
        if not result.interrupts:
            raise RuntimeError("DIALOG_INTERRUPT_NOT_REACHED")
        values = dict(graph.get_state(_config(draft_id)).values)
        pending = result.interrupts[0].value
        if isinstance(pending, list) and len(pending) == 1:
            pending = pending[0]
        values["pending_interrupt"] = pending
        return values
    finally:
        connection.close()


def read_conversation(db_path: Path, draft_id: str) -> DialogState | None:
    """只读 checkpoint，用于窗口重启后的恢复；不执行任何节点或模型调用。"""
    if not db_path.exists():
        return None
    connection = sqlite3.connect(db_path, check_same_thread=False)
    try:
        graph = _compile(
            lambda state: None,
            lambda state: {},
            lambda state, message: {},
            SqliteSaver(connection),
        )
        values = graph.get_state(_config(draft_id)).values
        return values or None
    finally:
        connection.close()


def update_conversation(db_path: Path, draft_id: str, values: dict[str, Any]) -> None:
    """把重校验/应用结果写回同一 checkpoint，不产生新的模型或页面副作用。"""
    connection = sqlite3.connect(db_path, check_same_thread=False)
    try:
        graph = _compile(
            lambda state: None,
            lambda state: {},
            lambda state, message: {},
            SqliteSaver(connection),
        )
        graph.update_state(_config(draft_id), values)
    finally:
        connection.close()
