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

from .interrupts import first_interrupt_response, make_draft_interrupt


class DialogState(TypedDict, total=False):
    draft_id: str
    path: str
    goal: str
    messages: list[str]
    provider: str
    config_path: str
    page_facts: dict[str, Any] | None
    draft: dict[str, Any]
    review: dict[str, Any]
    sha: str
    applied: bool


def _compile(explore_fn, generate_fn, checkpointer: SqliteSaver):
    def explore(state: DialogState) -> dict[str, Any]:
        if state.get("page_facts") is not None:
            return {}
        return {"page_facts": explore_fn(state)}

    def generate(state: DialogState) -> dict[str, Any]:
        return generate_fn(state)

    def review(state: DialogState) -> dict[str, Any]:
        response = interrupt([
            make_draft_interrupt(state["draft_id"], state["review"]),
        ])
        message = first_interrupt_response(response)
        return {"messages": [*state.get("messages", []), str(message).strip()]}

    builder = StateGraph(DialogState)
    builder.add_node("explore", explore)
    builder.add_node("generate", generate)
    builder.add_node("review", review)
    builder.add_edge(START, "explore")
    builder.add_edge("explore", "generate")
    builder.add_edge("generate", "review")
    builder.add_edge("review", "generate")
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
    resume_message: str | None = None,
) -> DialogState:
    """执行到下一次人工审阅；resume 时从 review 回 generate，不重复 explore。"""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(db_path, check_same_thread=False)
    try:
        graph = _compile(explore_fn, generate_fn, SqliteSaver(connection))
        if resume_message is None:
            result = graph.invoke(initial_state, config=_config(draft_id), version="v2")
        else:
            result = graph.invoke(
                Command(resume=resume_message), config=_config(draft_id), version="v2",
            )
        if not result.interrupts:
            raise RuntimeError("DIALOG_REVIEW_NOT_REACHED")
        return graph.get_state(_config(draft_id)).values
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
            SqliteSaver(connection),
        )
        graph.update_state(_config(draft_id), values)
    finally:
        connection.close()
