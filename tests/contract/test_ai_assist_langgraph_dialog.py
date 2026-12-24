"""DraftInterrupt 协议与 LangGraph review/resume 接线。"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import pytest

pytest.importorskip("langgraph")

from rpa_core.ai_assist.interrupts import (  # noqa: E402, I001
    make_draft_interrupt,
    make_page_probe_interrupt,
)
from rpa_core.ai_assist.langgraph_dialog import run_turn  # noqa: E402, I001


def test_draft_interrupt_extends_standard_human_interrupt_fields() -> None:
    payload = make_draft_interrupt("d1", {"status": "ready"})
    assert payload["action_request"] == {
        "action": "apply_workflow_draft", "args": {"draft_id": "d1"},
    }
    assert payload["config"] == {
        "allow_ignore": True,
        "allow_respond": True,
        "allow_edit": True,
        "allow_accept": True,
    }
    assert payload["description"]
    assert payload["kind"] == "draft_review"
    assert payload["draft_id"] == "d1"
    assert payload["review"] == {"status": "ready"}


def test_page_probe_interrupt_lists_scope_policy_and_allows_configuration() -> None:
    payload = make_page_probe_interrupt("d1", "https://demo.test/")
    assert payload["action_request"]["action"] == "probe_webpage"
    assert payload["action_request"]["args"]["url"] == "https://demo.test/"
    assert payload["config"] == {
        "allow_ignore": False,
        "allow_respond": False,
        "allow_edit": True,
        "allow_accept": True,
    }
    assert payload["kind"] == "page_probe_authorization"
    assert payload["url"] == "https://demo.test/"
    assert len(payload["scope"]) == 6
    assert payload["policy"] == {
        "interaction_level": "guided",
        "hover_limit": 50,
        "click_limit": 50,
    }


def test_review_uses_draft_interrupt_and_plain_text_resume_still_works(tmp_path: Path) -> None:
    db_path = tmp_path / "dialog.sqlite"
    explored = []
    generated = []

    def explore(_state):
        explored.append(1)
        return {"title": "首页"}

    def generate(state):
        generated.append(list(state.get("messages", [])))
        return {
            "draft": {"root": {"type": "sequence", "id": "root", "children": []}},
            "review": {"status": "ready"},
            "sha": "base-sha",
        }

    initial = {
        "draft_id": "d1", "path": "workflows/p/workflow.json", "goal": "目标",
        "messages": [], "provider": "fake", "config_path": "", "applied": False,
    }
    with patch(
        "rpa_core.ai_assist.langgraph_dialog.make_draft_interrupt",
        wraps=make_draft_interrupt,
    ) as factory:
        started = run_turn(
            db_path, "d1", initial, explore_fn=explore, generate_fn=generate,
        )
    assert factory.call_count == 1
    payload = factory.call_args.args[1]
    assert payload["status"] == "ready"
    assert explored == []
    assert generated == [[]]

    resumed = run_turn(
        db_path, "d1", started,
        explore_fn=explore, generate_fn=generate, resume_message="补充保存路径",
    )
    assert resumed["messages"] == ["补充保存路径"]
    assert generated == [[], ["补充保存路径"]]
    assert explored == []
