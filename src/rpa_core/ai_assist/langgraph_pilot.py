"""LangGraph 设计期小型验证：SQLite 恢复 + 人工审阅 + 副作用不重复。

本模块是可选 agent extra 的技术验证，不接 GUI、真实 Provider 或正式运行层。
正式 workflow 仍由现有 compiler/runtime 执行；这里只产出已批准草稿及其 hash。
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from pathlib import Path
from typing import Any, TypedDict

from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt

from rpa_core.ai_assist import (
    FakeModelProvider,
    FakeReply,
    GenerationRequest,
    build_capability_package,
    generate_draft,
)
from rpa_core.catalog import load_catalog
from rpa_core.runtime.element_refs import element_capable_keys


class PilotState(TypedDict, total=False):
    goal: str
    page_facts: dict[str, Any]
    draft: dict[str, Any]
    validation: dict[str, Any]
    decision: dict[str, Any]
    final: dict[str, Any]


class PilotEffects:
    """可跨进程核数的确定性副作用；只写事件日志，不碰浏览器和正式流程。"""

    def __init__(self, db_path: Path):
        self.events_path = db_path.with_suffix(".events.jsonl")
        self.catalog = load_catalog(Path("commands"))
        self.package = build_capability_package(
            self.catalog,
            allowed_commands=["browser.navigate"],
            element_param_keys=element_capable_keys(),
        )

    def _record(self, kind: str, **payload: Any) -> None:
        line = json.dumps({"kind": kind, **payload}, ensure_ascii=False)
        with self.events_path.open("a", encoding="utf-8", newline="\n") as stream:
            stream.write(line + "\n")

    def explore(self, goal: str) -> dict[str, Any]:
        self._record("explore")
        return {
            "ok": True,
            "url": "https://example.test/",
            "title": "确定性探索页",
            "interactive": [{"tag": "a", "role": "link", "text": "进入列表"}],
        }

    def build_draft(self, goal: str) -> dict[str, Any]:
        self._record("draft")
        document = {
            "kind": "workflow_draft",
            "catalog_digest": self.package.catalog_digest,
            "goal_spec": {
                "goal": goal,
                "inputs": {},
                "fields": ["title"],
                "expand_before_extract": False,
                "output_format": "json",
            },
            "acceptance_spec": [{"predicate": "page_opened", "target": "示例页"}],
            "element_requests": [],
            "workflow": {
                "schema_version": "1.0",
                "id": "langgraph-pilot",
                "name": "LangGraph pilot",
                "inputs": {},
                "root": {
                    "type": "sequence",
                    "id": "root",
                    "children": [{
                        "type": "action",
                        "id": "open",
                        "command": "browser.navigate",
                        "with": {
                            "browserType": "msedge",
                            "url": "https://example.test/",
                            "action": "goto",
                            "timeoutMs": 30000,
                            "onTimeout": "error",
                        },
                    }],
                },
            },
            "unresolved": [],
        }
        provider = FakeModelProvider({("create", goal): [FakeReply(raw=document)]})
        result = generate_draft(
            GenerationRequest(goal=goal, package=self.package), provider, self.catalog,
        )
        return {
            "draft": result.draft.model_dump(mode="json"),
            "validation": {
                "status": result.status,
                "unresolved": result.draft.unresolved,
            },
        }

    def read_events(self) -> list[dict[str, Any]]:
        if not self.events_path.exists():
            return []
        lines = self.events_path.read_text(encoding="utf-8").splitlines()
        return [json.loads(line) for line in lines]


def _compile_pilot(effects: PilotEffects, checkpointer: SqliteSaver):
    def explore(state: PilotState) -> dict[str, Any]:
        return {"page_facts": effects.explore(state["goal"])}

    def draft(state: PilotState) -> dict[str, Any]:
        return effects.build_draft(state["goal"])

    def review(state: PilotState) -> dict[str, Any]:
        # 唯一人工中断点。恢复时从本节点重放，但 explore/draft 不会重新执行。
        decision = interrupt({
            "kind": "draft_review",
            "draft": state["draft"],
            "validation": state["validation"],
        })
        return {"decision": decision}

    def finalize(state: PilotState) -> dict[str, Any]:
        decision = state["decision"]
        approved = bool(decision.get("approved"))
        canonical = json.dumps(
            state["draft"]["workflow"], ensure_ascii=False, sort_keys=True, separators=(",", ":"),
        ).encode("utf-8")
        final = {
            "approved": approved,
            "draft_sha256": hashlib.sha256(canonical).hexdigest(),
            "validation": state["validation"],
        }
        effects._record("finalize", approved=approved)
        return {"final": final}

    builder = StateGraph(PilotState)
    builder.add_node("explore", explore)
    builder.add_node("draft", draft)
    builder.add_node("review", review)
    builder.add_node("finalize", finalize)
    builder.add_edge(START, "explore")
    builder.add_edge("explore", "draft")
    builder.add_edge("draft", "review")
    builder.add_edge("review", "finalize")
    builder.add_edge("finalize", END)
    return builder.compile(checkpointer=checkpointer)


def _config(thread_id: str) -> dict[str, Any]:
    return {"configurable": {"thread_id": thread_id}}


def start_pilot(db_path: Path, thread_id: str, goal: str) -> dict[str, Any]:
    effects = PilotEffects(db_path)
    connection = sqlite3.connect(db_path, check_same_thread=False)
    try:
        graph = _compile_pilot(effects, SqliteSaver(connection))
        result = graph.invoke({"goal": goal}, config=_config(thread_id), version="v2")
        if result.interrupts:
            return {"status": "needs_review", "review": result.interrupts[0].value}
        return {"status": "completed", "final": result.value["final"]}
    finally:
        connection.close()


def resume_pilot(db_path: Path, thread_id: str, decision: dict[str, Any]) -> dict[str, Any]:
    # 新连接、新图实例，模拟窗口/进程重启；副作用日志仍是同一份，供验收计数。
    effects = PilotEffects(db_path)
    connection = sqlite3.connect(db_path, check_same_thread=False)
    try:
        graph = _compile_pilot(effects, SqliteSaver(connection))
        result = graph.invoke(
            Command(resume=decision), config=_config(thread_id), version="v2",
        )
        return {"status": "completed", "final": result.value["final"]}
    finally:
        connection.close()
