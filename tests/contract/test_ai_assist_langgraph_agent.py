"""M139 APA-S2：LangGraph 只读探索、授权、停止与恢复。"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from copy import deepcopy
from pathlib import Path

import pytest

pytest.importorskip("langgraph")
pytest.importorskip("langgraph.checkpoint.sqlite")

from rpa_core.ai_assist import (  # noqa: E402
    ActionJournal,
    AgentBudget,
    AgentError,
    AgentState,
    FakeDecisionProvider,
    PolicyGate,
    ProbePolicy,
    RunScope,
    ToolResult,
)
from rpa_core.ai_assist.langgraph_agent import (  # noqa: E402
    Observation,
    ReadOnlyAgentRuntime,
    _plain,
    read_exploration_state,
    run_exploration,
)

ROOT = Path(__file__).resolve().parents[2]
URL_A = "https://demo.test/a"
URL_B = "https://demo.test/b"


def action(kind: str, action_id: str, version: int, url: str = URL_A) -> dict:
    args: dict = {}
    if kind in {"probe_page", "snapshot_page"}:
        args = {"url": url}
    elif kind == "generate_draft":
        args = {"goal": "目标"}
    elif kind == "ask_user":
        args = {
            "questions": [{
                "id": "start",
                "question": "起始页是什么？",
                "options": [
                    {"value": URL_A, "label": "示例页 A"},
                    {"value": URL_B, "label": "示例页 B"},
                ],
            }]
        }
    return {
        "kind": kind,
        "action_id": action_id,
        "state_version": version,
        "args": args,
        "reason": "测试决策",
    }


def scope() -> RunScope:
    return RunScope(session_id="s1", tab_id=9, allowed_origins=["https://demo.test"])


class FakePages:
    def __init__(self, payloads: dict[str, dict] | None = None):
        self.payloads = payloads or {}
        self.calls: list[tuple[str, str, int]] = []

    def _read(self, kind: str, url: str, timeout_seconds: int) -> dict:
        self.calls.append((kind, url, timeout_seconds))
        return deepcopy(self.payloads.get(url, {
            "ok": True,
            "url": url,
            "title": "示例页",
            "interactive": [{"tag": "a", "role": "link", "text": "进入"}],
        }))

    def probe(
        self,
        url: str,
        timeout_seconds: int,
        policy: ProbePolicy | None = None,
        action_runner=None,
    ) -> dict:
        self.last_policy = policy
        self.action_runner = action_runner
        return self._read("probe", url, timeout_seconds)

    def snapshot(self, url: str, timeout_seconds: int) -> dict:
        return self._read("snapshot", url, timeout_seconds)


def start(
    tmp_path: Path,
    provider: FakeDecisionProvider,
    pages: FakePages,
    goal: str = f"打开 {URL_A} 读取结构",
    budget: AgentBudget | None = None,
) -> dict:
    return run_exploration(
        tmp_path / "agent.sqlite",
        "thread-1",
        provider=provider,
        probe_fn=pages.probe,
        snapshot_fn=pages.snapshot,
        goal=goal,
        scope=scope(),
        budget=budget,
    )


def resume(
    tmp_path: Path,
    provider: FakeDecisionProvider,
    pages: FakePages,
    value,
    budget: AgentBudget | None = None,
) -> dict:
    return run_exploration(
        tmp_path / "agent.sqlite",
        "thread-1",
        provider=provider,
        probe_fn=pages.probe,
        snapshot_fn=pages.snapshot,
        budget=budget,
        resume=value,
    )


def test_initial_url_authorizes_before_model_then_probes_and_finishes(
    tmp_path: Path,
) -> None:
    provider = FakeDecisionProvider([
        action("probe_page", "p1", 0),
        action("finish", "f1", 1),
    ])
    pages = FakePages()
    started = start(tmp_path, provider, pages, budget=AgentBudget(tool_timeout_seconds=7))
    assert started["status"] == "interrupted"
    assert started["interrupt"]["kind"] == "page_probe_authorization"
    assert provider.calls == []
    assert pages.calls == []

    completed = resume(tmp_path, provider, pages, True)
    assert completed["status"] == "finished"
    assert completed["stop"] == {"code": "FINISHED"}
    assert pages.calls == [("probe", URL_A, 7)]
    assert len(provider.calls) == 2
    assert completed["agent"]["exploration_ready"] is True
    assert completed["agent"]["ready"] is False
    assert completed["agent"]["finished"] is True
    assert completed["agent"]["usage"]["decisions"] == 2
    assert completed["agent"]["usage"]["page_probes"] == 1
    assert len(completed["observations"]) == 1


def test_same_model_action_ids_do_not_collide_across_draft_sessions(tmp_path: Path) -> None:
    db_path = tmp_path / "agent.sqlite"
    pages = FakePages()

    def run_thread(thread_id: str, provider: FakeDecisionProvider, resume_value=None):
        return run_exploration(
            db_path,
            thread_id,
            provider=provider,
            probe_fn=pages.probe,
            snapshot_fn=pages.snapshot,
            goal=f"打开 {URL_A} 读取结构" if resume_value is None else None,
            scope=RunScope(
                session_id=thread_id,
                tab_id=9,
                allowed_origins=["https://demo.test"],
            ) if resume_value is None else None,
            resume=resume_value,
        )

    replies = [
        action("probe_page", "probe_eastmoney_home", 0),
        action("finish", "finish_draft", 1),
    ]
    for thread_id in ("draft-a", "draft-b"):
        provider = FakeDecisionProvider(deepcopy(replies))
        started = run_thread(thread_id, provider)
        assert started["status"] == "interrupted"
        completed = run_thread(thread_id, provider, True)
        assert completed["status"] == "finished"
        assert completed["stop"] == {"code": "FINISHED"}

    assert pages.calls == [("probe", URL_A, 30), ("probe", URL_A, 30)]
    records = ActionJournal(tmp_path / "agent.actions.sqlite").records()
    assert len(records) == 4
    assert len({record.action_id for record in records}) == 4
    assert {record.scope["session_id"] for record in records} == {"draft-a", "draft-b"}


def test_tool_marks_running_before_page_effect(tmp_path: Path) -> None:
    provider = FakeDecisionProvider([
        action("probe_page", "p1", 0),
        action("finish", "f1", 1),
    ])
    pages = FakePages()
    journal = ActionJournal(tmp_path / "agent.actions.sqlite")
    statuses = []

    def probe(url: str, timeout_seconds: int, **_kwargs) -> dict:
        statuses.append(journal.records()[0].status)
        return pages.probe(url, timeout_seconds)

    started = run_exploration(
        tmp_path / "agent.sqlite",
        "thread-1",
        provider=provider,
        probe_fn=probe,
        snapshot_fn=pages.snapshot,
        goal=f"打开 {URL_A}",
        scope=scope(),
    )
    assert started["status"] == "interrupted"
    completed = run_exploration(
        tmp_path / "agent.sqlite",
        "thread-1",
        provider=provider,
        probe_fn=probe,
        snapshot_fn=pages.snapshot,
        resume=True,
    )
    assert completed["status"] == "finished"
    assert statuses == ["running"]


def test_new_url_reauthorizes_and_cross_process_resume_does_not_reprobe_a(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "agent.sqlite"
    effect_path = tmp_path / "tools.jsonl"
    replies = [
        action("probe_page", "p1", 0, URL_A),
        action("probe_page", "p2", 1, URL_B),
        action("finish", "f1", 2, URL_B),
    ]
    provider = FakeDecisionProvider(replies)

    def probe(url: str, timeout_seconds: int, **_kwargs) -> dict:
        with effect_path.open("a", encoding="utf-8", newline="\n") as stream:
            stream.write(json.dumps({"url": url}) + "\n")
        return {"ok": True, "url": url, "title": url.rsplit("/", 1)[-1], "interactive": []}

    def snapshot(url: str, timeout_seconds: int) -> dict:
        raise AssertionError("本用例不应调用快照")

    common = {
        "provider": provider,
        "probe_fn": probe,
        "snapshot_fn": snapshot,
    }
    started = run_exploration(
        db_path,
        "thread-cross",
        goal=f"先看 {URL_A}",
        scope=scope(),
        **common,
    )
    assert started["status"] == "interrupted"
    assert provider.calls == []
    first = run_exploration(db_path, "thread-cross", resume=True, **common)
    assert first["status"] == "interrupted"
    assert first["interrupt"]["kind"] == "page_probe_authorization"
    assert first["interrupt"]["url"] == URL_B
    assert len(provider.calls) == 2
    assert len(first["observations"]) == 1
    assert [
        json.loads(line)["url"]
        for line in effect_path.read_text(encoding="utf-8").splitlines()
    ] == [URL_A]

    code = (
        "import json\n"
        "import sqlite3\n"
        "from pathlib import Path\n"
        "from langgraph.checkpoint.sqlite import SqliteSaver\n"
        "from rpa_core.ai_assist import ActionJournal, AgentBudget, FakeDecisionProvider\n"
        "from rpa_core.ai_assist.langgraph_agent import (\n"
        "    ReadOnlyAgentRuntime, _compile, run_exploration,\n"
        ")\n"
        f"replies = json.loads({json.dumps(json.dumps(replies))})\n"
        f"effect_path = Path({str(effect_path)!r})\n"
        "def probe(url, timeout_seconds, **kwargs):\n"
        "    with effect_path.open('a', encoding='utf-8', newline='\\n') as stream:\n"
        "        stream.write(json.dumps({'url': url}) + '\\n')\n"
        "    return {'ok': True, 'url': url, 'title': url.rsplit('/', 1)[-1], "
        "'interactive': []}\n"
        "def snapshot(url, timeout_seconds):\n"
        "    raise AssertionError('unexpected snapshot')\n"
        f"result = run_exploration(Path({str(db_path)!r}), 'thread-cross', "
        "provider=FakeDecisionProvider(replies), probe_fn=probe, snapshot_fn=snapshot, "
        "resume=True)\n"
        "runtime = ReadOnlyAgentRuntime(\n"
        "    FakeDecisionProvider(replies),\n"
        f"    ActionJournal(Path({str(db_path)!r}).with_suffix('.actions.sqlite')),\n"
        "    probe, snapshot, AgentBudget(),\n"
        ")\n"
        f"connection = sqlite3.connect(Path({str(db_path)!r}))\n"
        "graph = _compile(runtime, SqliteSaver(connection))\n"
        "raw = graph.get_state({'configurable': {'thread_id': 'thread-cross'}}).values\n"
        "types = [type(item).__name__ for item in raw['observations']]\n"
        "connection.close()\n"
        "assert types == ['dict', 'dict'], types\n"
        "print(json.dumps(result, ensure_ascii=False))"
    )
    completed = subprocess.run(
        [sys.executable, "-c", code],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
        env=os.environ | {"LANGGRAPH_STRICT_MSGPACK": "true"},
    )
    assert completed.returncode == 0, completed.stderr
    result = json.loads(completed.stdout.strip().splitlines()[-1])
    assert result["status"] == "finished"
    assert len(result["observations"]) == 2
    assert result["agent"]["usage"]["decisions"] == 3
    assert [
        json.loads(line)["url"]
        for line in effect_path.read_text(encoding="utf-8").splitlines()
    ] == [URL_A, URL_B]


def test_repeated_action_is_stopped_before_second_tool_call(tmp_path: Path) -> None:
    provider = FakeDecisionProvider([
        action("probe_page", "p1", 0),
        action("probe_page", "p1", 1),
    ])
    pages = FakePages()
    start(tmp_path, provider, pages)
    stopped = resume(tmp_path, provider, pages, True)
    assert stopped["status"] == "stopped"
    assert stopped["stop"] == {"code": "REPEATED_ACTION"}
    assert len(pages.calls) == 1
    assert len(stopped["observations"]) == 1


def test_same_observation_from_different_tool_stops_for_no_progress(tmp_path: Path) -> None:
    provider = FakeDecisionProvider([
        action("probe_page", "p1", 0),
        action("snapshot_page", "s1", 1),
    ])
    pages = FakePages()
    start(tmp_path, provider, pages, budget=AgentBudget(no_progress_limit=1))
    stopped = resume(tmp_path, provider, pages, True)
    assert stopped["stop"] == {"code": "NO_PROGRESS"}
    assert [call[0] for call in pages.calls] == ["probe", "snapshot"]
    assert stopped["agent"]["no_progress"] == 1


def test_decision_budget_survives_observation_and_stops_next_model_call(tmp_path: Path) -> None:
    provider = FakeDecisionProvider([action("probe_page", "p1", 0)])
    pages = FakePages()
    start(tmp_path, provider, pages, budget=AgentBudget(max_decisions=1))
    stopped = resume(tmp_path, provider, pages, True)
    assert stopped["stop"] == {"code": "BUDGET_EXCEEDED"}
    assert len(provider.calls) == 1
    assert len(pages.calls) == 1


def test_clarify_answer_with_url_enters_authorization_before_next_model(
    tmp_path: Path,
) -> None:
    replies = [
        action("ask_user", "q1", 0),
        action("probe_page", "p1", 1, URL_B),
        action("finish", "f1", 2, URL_B),
    ]
    provider = FakeDecisionProvider(replies)
    pages = FakePages()
    started = start(tmp_path, provider, pages, goal="需要采集，但未给起始页")
    assert started["status"] == "interrupted"
    assert started["interrupt"]["kind"] == "clarify"
    assert pages.calls == []
    waiting = resume(tmp_path, provider, pages, {"answer": f"从 {URL_B} 开始"})
    assert waiting["interrupt"]["kind"] == "page_probe_authorization"
    assert waiting["interrupt"]["url"] == URL_B
    assert len(provider.calls) == 1
    assert pages.calls == []
    completed = resume(tmp_path, provider, pages, True)
    assert completed["status"] == "finished", completed
    assert pages.calls == [("probe", URL_B, 30)]


def test_generation_action_is_rejected_in_read_only_phase(tmp_path: Path) -> None:
    provider = FakeDecisionProvider([action("generate_draft", "g1", 0)])
    pages = FakePages()
    stopped = start(tmp_path, provider, pages, goal="没有 URL 的目标")
    assert stopped["status"] == "stopped"
    assert stopped["stop"] == {"code": "ACTION_NOT_ALLOWED_IN_PHASE"}
    assert pages.calls == []


def test_page_observation_is_redacted_bounded_and_drops_extra_fields(tmp_path: Path) -> None:
    payload = {
        "ok": True,
        "url": "https://demo.test/a?token=secret#fragment",
        "title": "x" * 240,
        "interactive": [
            {"tag": "button", "role": "button", "text": f"项目{i}", "html": "raw"}
            for i in range(35)
        ],
        "raw_html": "不得入库",
        "evidence_refs": ["data:image/png;base64,secret", "evidence/p1.json"],
        "exploration": {
            "status": "blocked",
            "blockers": ["ELEMENT_COVERED"],
            "steps": [{
                "kind": "click",
                "selector": "#daily",
                "text": "日K",
                "status": "covered",
                "category": "safe",
                "action_id": "",
                "target_url": "",
                "error": "ELEMENT_COVERED",
                "added": [],
            }],
            "paths": [],
        },
    }
    provider = FakeDecisionProvider([
        action("probe_page", "p1", 0),
        action("finish", "f1", 1),
    ])
    pages = FakePages({URL_A: payload})
    start(tmp_path, provider, pages)
    completed = resume(tmp_path, provider, pages, True)
    output = completed["observations"][0]["result"]["output"]
    assert output["url"] == URL_A
    assert len(output["title"]) == 200
    assert len(output["interactive"]) == 30
    assert output["exploration"]["steps"][0]["error"] == "ELEMENT_COVERED"
    assert set(output) == {"url", "title", "interactive", "exploration", "blocked"}
    assert set(output["interactive"][0]) == {
        "tag", "role", "text", "css", "accessibleName", "placeholder", "label", "verifyCount",
    }
    assert completed["observations"][0]["result"]["evidence_refs"] == ["evidence/p1.json"]
    serialized = json.dumps(completed, ensure_ascii=False)
    assert "不得入库" not in serialized
    assert "token=secret" not in serialized


@pytest.mark.parametrize(
    ("payload", "code"),
    [
        ({"ok": False, "error": "CHANNEL_OFFLINE"}, "CHANNEL_OFFLINE"),
        ({"ok": True, "url": "https://outside.test/a"}, "ORIGIN_NOT_ALLOWED"),
        (["not", "a", "dict"], "INVALID_TOOL_RESULT"),
    ],
)
def test_tool_failure_is_structured_and_not_retried(
    tmp_path: Path,
    payload,
    code: str,
) -> None:
    provider = FakeDecisionProvider([action("probe_page", "p1", 0)])
    pages = FakePages({URL_A: payload})
    start(tmp_path, provider, pages)
    stopped = resume(tmp_path, provider, pages, True)
    assert stopped["status"] == "stopped"
    assert stopped["stop"] == {"code": code}
    assert len(provider.calls) == 1
    assert len(pages.calls) == 1
    journal = ActionJournal(tmp_path / "agent.actions.sqlite")
    assert journal.records()[0].status == "failed"


def test_observation_results_are_plain_json_data() -> None:
    observation = Observation(
        observation_id="p1",
        action_id="p1",
        kind="probe_page",
        state_version=0,
        fingerprint="f" * 64,
        result=ToolResult(action_id="p1", state_version=0, status="succeeded"),
    )
    value = _plain({"items": [observation]})
    assert type(value) is dict
    assert type(value["items"][0]) is dict
    assert type(value["items"][0]["result"]) is dict
    json.dumps(value)


def test_unrecovered_covered_observation_stops_without_fake_manual_resume(tmp_path: Path) -> None:
    provider = FakeDecisionProvider([action("probe_page", "p1", 0)])
    pages = FakePages({URL_A: {
        "ok": True,
        "url": URL_A,
        "title": "被遮挡页面",
        "interactive": [],
        "exploration": {
            "status": "blocked",
            "blockers": ["ELEMENT_COVERED"],
            "steps": [{
                "kind": "click", "selector": "#daily", "text": "日K", "status": "covered",
                "category": "safe", "action_id": "", "target_url": "",
                "error": "ELEMENT_COVERED", "added": [],
            }],
            "paths": [],
        },
    }})
    start(tmp_path, provider, pages)
    stopped = resume(tmp_path, provider, pages, True)
    assert stopped["status"] == "stopped"
    assert stopped["stop"] == {"code": "ELEMENT_COVERED"}
    assert stopped["observations"][0]["result"]["output"]["exploration"]["steps"][0][
        "selector"
    ] == "#daily"
    assert len(provider.calls) == 1


def test_captcha_observation_blocks_exploration_ready_and_asks_user(tmp_path: Path) -> None:
    provider = FakeDecisionProvider([
        action("probe_page", "p1", 0),
        action("ask_user", "q1", 1),
    ])
    pages = FakePages({URL_A: {
        "ok": True,
        "url": URL_A,
        "title": "人机验证",
        "interactive": [],
        "exploration": {
            "status": "blocked",
            "blockers": ["CAPTCHA_REQUIRED"],
            "steps": [],
            "paths": [],
        },
    }})
    start(tmp_path, provider, pages)
    waiting = resume(tmp_path, provider, pages, True)
    assert waiting["status"] == "interrupted"
    assert waiting["interrupt"]["kind"] == "clarify"
    assert waiting["agent"]["exploration_ready"] is False
    output = waiting["observations"][0]["result"]["output"]
    assert output["blocked"] is True
    assert output["exploration"]["blockers"] == ["CAPTCHA_REQUIRED"]


def test_rejecting_initial_authorization_keeps_model_and_page_at_zero(tmp_path: Path) -> None:
    provider = FakeDecisionProvider([action("probe_page", "p1", 0)])
    pages = FakePages()
    start(tmp_path, provider, pages)
    stopped = resume(tmp_path, provider, pages, {"authorized": False})
    assert stopped["stop"] == {"code": "PAGE_PROBE_AUTH_REQUIRED"}
    assert provider.calls == []
    assert pages.calls == []


def test_resume_cannot_replace_budget(tmp_path: Path) -> None:
    provider = FakeDecisionProvider([action("probe_page", "p1", 0)])
    pages = FakePages()
    start(tmp_path, provider, pages, budget=AgentBudget(max_decisions=5))
    with pytest.raises(AgentError) as caught:
        resume(tmp_path, provider, pages, True, budget=AgentBudget(max_decisions=6))
    assert caught.value.code == "BUDGET_MISMATCH"
    assert provider.calls == []
    assert pages.calls == []


def test_probe_policy_reaches_tool_and_risk_action_has_its_own_journal(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "agent.sqlite"
    provider = FakeDecisionProvider([
        action("probe_page", "p1", 0),
        action("finish", "f1", 1),
    ])
    policies = []
    authorized = []
    effects = []

    def probe(url: str, timeout_seconds: int, policy=None, action_runner=None) -> dict:
        policies.append(policy)
        if action_runner is not None:
            outcome = action_runner({
                "action_id": "risk-login-once",
                "kind": "click",
                "category": "login",
                "text": "登录",
                "selector": "#login",
                "url": url,
                "target_url": "",
                "path": [],
            }, lambda: effects.append("login"))
            assert outcome == {"authorized": True, "status": "succeeded"}
        return {
            "ok": True,
            "url": url,
            "title": "示例页",
            "interactive": [],
            "exploration": {
                "status": "completed",
                "steps": [],
                "paths": [],
                "hover_count": 0,
                "click_count": 1,
            },
        }

    def authorize(action: dict) -> bool:
        authorized.append(action)
        return True

    initial = run_exploration(
        db_path,
        "risk-thread",
        provider=provider,
        probe_fn=probe,
        snapshot_fn=probe,
        goal=f"打开 {URL_A}",
        scope=scope(),
        authorize_page_action=authorize,
    )
    assert initial["interrupt"]["kind"] == "page_probe_authorization"
    completed = run_exploration(
        db_path,
        "risk-thread",
        provider=provider,
        probe_fn=probe,
        snapshot_fn=probe,
        authorize_page_action=authorize,
        resume={
            "authorized": True,
            "policy": {
                "interaction_level": "guided",
                "hover_limit": 17,
                "click_limit": 19,
            },
        },
    )
    assert completed["status"] == "finished"
    assert policies == [ProbePolicy(
        interaction_level="guided",
        hover_limit=17,
        click_limit=19,
    )]
    assert len(authorized) == 1
    assert effects == ["login"]
    saved = read_exploration_state(db_path, "risk-thread")
    assert saved["session"]["probe_policy"]["hover_limit"] == 17
    records = ActionJournal(db_path.with_suffix(".actions.sqlite")).records()
    child = [record for record in records if record.action_id.startswith("r")]
    assert len(child) == 1
    assert child[0].status == "succeeded"
    assert child[0].result.output == {
        "category": "login",
        "target_url": "",
        "authorized_once": True,
    }


def test_running_action_recovers_without_replay_and_completed_result_is_reused(
    tmp_path: Path,
) -> None:
    journal = ActionJournal(tmp_path / "actions.sqlite")
    policy = PolicyGate(journal)
    current = AgentState(authorized_probe_url=URL_A)
    authorized = policy.authorize(action("probe_page", "p1", 0), current, scope())
    journal.mark_running("p1")
    pages = FakePages()
    runtime = ReadOnlyAgentRuntime(
        FakeDecisionProvider([]),
        journal,
        pages.probe,
        pages.snapshot,
        AgentBudget(),
    )
    graph_state = {
        "authorized": {
            "action": authorized.action.model_dump(mode="json"),
            "timeout_seconds": authorized.timeout_seconds,
        }
    }
    assert runtime.tool(graph_state)["stop"] == {"code": "ACTION_RECOVERY_REQUIRED"}
    assert pages.calls == []

    other = policy.authorize(action("snapshot_page", "p2", 0), current, scope())
    result = ToolResult(action_id="p2", state_version=0, status="succeeded")
    journal.complete(result)
    graph_state["authorized"] = {
        "action": other.action.model_dump(mode="json"),
        "timeout_seconds": other.timeout_seconds,
    }
    reused = runtime.tool(graph_state)
    assert ToolResult.model_validate(reused["tool_result"]) == result
    assert pages.calls == []
