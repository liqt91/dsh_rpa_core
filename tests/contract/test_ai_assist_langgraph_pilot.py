"""LangGraph pilot 验收：真实 SQLite、真实跨进程恢复、真实 Draft 校验。"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

pytest.importorskip("langgraph")
pytest.importorskip("langgraph.checkpoint.sqlite")

from rpa_core.ai_assist.langgraph_pilot import (  # noqa: E402, I001
    PilotEffects,
    resume_pilot,
    start_pilot,
)


ROOT = Path(__file__).resolve().parents[2]
GOAL = "打开示例页"


def test_sqlite_resume_across_process_does_not_repeat_explore_or_draft(tmp_path: Path) -> None:
    db_path = tmp_path / "pilot.sqlite"
    started = start_pilot(db_path, "thread-1", GOAL)
    assert started["status"] == "needs_review"
    assert started["review"]["kind"] == "draft_review"
    assert started["review"]["validation"]["status"] == "ready"
    assert db_path.exists()

    before = PilotEffects(db_path).read_events()
    assert [event["kind"] for event in before].count("explore") == 1
    assert [event["kind"] for event in before].count("draft") == 1

    # 真正换一个 Python 进程恢复，而不是在同进程里再 new 一个图假装重启。
    code = (
        "import json; from pathlib import Path; "
        "from rpa_core.ai_assist.langgraph_pilot import resume_pilot; "
        f"print(json.dumps(resume_pilot(Path({str(db_path)!r}), 'thread-1', "
        "{'approved': True, 'note': 'ok'}), ensure_ascii=False))"
    )
    completed = subprocess.run(
        [sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True, timeout=60,
    )
    assert completed.returncode == 0, completed.stderr
    resumed = json.loads(completed.stdout.strip().splitlines()[-1])
    assert resumed["status"] == "completed"
    assert resumed["final"]["approved"] is True
    assert len(resumed["final"]["draft_sha256"]) == 64
    assert resumed["final"]["validation"]["status"] == "ready"

    after = PilotEffects(db_path).read_events()
    assert [event["kind"] for event in after].count("explore") == 1
    assert [event["kind"] for event in after].count("draft") == 1
    assert [event["kind"] for event in after].count("finalize") == 1


def test_same_draft_hash_is_stable_across_two_independent_threads(tmp_path: Path) -> None:
    hashes = []
    for index in range(2):
        db_path = tmp_path / f"pilot-{index}.sqlite"
        thread = f"thread-{index}"
        started = start_pilot(db_path, thread, GOAL)
        assert started["status"] == "needs_review"
        resumed = resume_pilot(db_path, thread, {"approved": True})
        hashes.append(resumed["final"]["draft_sha256"])
    assert hashes[0] == hashes[1]
