"""APA-S4：副作用后、结果写回前崩溃，恢复不得重放。"""

from pathlib import Path

import pytest

pytest.importorskip("langgraph")
pytest.importorskip("langgraph.checkpoint.sqlite")

from rpa_core.ai_assist import (  # noqa: E402
    ActionJournal,
    FakeDecisionProvider,
    RunScope,
    build_capability_package,
)
from rpa_core.ai_assist.langgraph_agent import run_exploration  # noqa: E402
from rpa_core.catalog import load_catalog  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
URL = "https://demo.test/"


class Crash(BaseException):
    pass


def action(kind: str, action_id: str, version: int = 0) -> dict:
    return {
        "kind": kind,
        "action_id": action_id,
        "state_version": version,
        "args": {"url": URL} if kind == "probe_page" else {"goal": "记录日志"},
    }


def scope() -> RunScope:
    return RunScope(session_id="s1", tab_id=1, allowed_origins=[URL])


def test_page_effect_crash_recovers_without_replaying_tool(tmp_path: Path) -> None:
    db_path = tmp_path / "agent.sqlite"
    effects = []
    provider = FakeDecisionProvider([action("probe_page", "p1")])

    def probe(url: str, timeout_seconds: int, **_kwargs) -> dict:
        effects.append(url)
        raise Crash("process died after page effect")

    started = run_exploration(
        db_path,
        "crash-page",
        provider=provider,
        probe_fn=probe,
        snapshot_fn=probe,
        goal=f"打开 {URL}",
        scope=scope(),
    )
    assert started["status"] == "interrupted"
    with pytest.raises(Crash):
        run_exploration(
            db_path,
            "crash-page",
            provider=provider,
            probe_fn=probe,
            snapshot_fn=probe,
            resume=True,
        )
    journal = ActionJournal(tmp_path / "agent.actions.sqlite")
    assert journal.records()[0].status == "running"
    assert effects == [URL]

    recovered = run_exploration(
        db_path,
        "crash-page",
        provider=provider,
        probe_fn=probe,
        snapshot_fn=probe,
        recover=True,
    )
    assert recovered["status"] == "stopped"
    assert recovered["stop"] == {"code": "ACTION_RECOVERY_REQUIRED"}
    assert effects == [URL]


def test_authorized_page_action_crash_recovers_without_replaying_click(tmp_path: Path) -> None:
    db_path = tmp_path / "agent.sqlite"
    effects = []
    provider = FakeDecisionProvider([action("probe_page", "p1")])

    def probe(url: str, timeout_seconds: int, **kwargs) -> dict:
        def execute():
            effects.append("login")
            raise Crash("process died after authorized click")

        kwargs["action_runner"]({
            "action_id": "risk-login-crash",
            "kind": "click",
            "category": "login",
            "text": "登录",
            "selector": "#login",
            "url": url,
            "target_url": "",
            "path": [],
        }, execute)
        raise AssertionError("崩溃不应返回正常页面结果")

    started = run_exploration(
        db_path,
        "crash-risk-action",
        provider=provider,
        probe_fn=probe,
        snapshot_fn=probe,
        goal=f"打开 {URL}",
        scope=scope(),
        authorize_page_action=lambda _action: True,
    )
    assert started["status"] == "interrupted"
    with pytest.raises(Crash):
        run_exploration(
            db_path,
            "crash-risk-action",
            provider=provider,
            probe_fn=probe,
            snapshot_fn=probe,
            authorize_page_action=lambda _action: True,
            resume=True,
        )
    records = ActionJournal(db_path.with_suffix(".actions.sqlite")).records()
    assert [record.status for record in records] == ["running", "running"]
    assert records[1].action_id.startswith("r")
    assert effects == ["login"]

    recovered = run_exploration(
        db_path,
        "crash-risk-action",
        provider=provider,
        probe_fn=probe,
        snapshot_fn=probe,
        recover=True,
    )
    assert recovered["status"] == "stopped"
    assert recovered["stop"] == {"code": "ACTION_RECOVERY_REQUIRED"}
    assert effects == ["login"]


def test_generation_crash_recovers_without_second_model_call(tmp_path: Path) -> None:
    db_path = tmp_path / "agent.sqlite"
    catalog = load_catalog(ROOT / "commands")
    package = build_capability_package(
        catalog,
        allowed_commands={"data.log"},
        element_param_keys=("selector", "locator"),
    )
    calls = []

    class Provider:
        def decide(self, state):
            return action("generate_draft", "g1", state.state_version)

        def generate(self, request):
            calls.append(request)
            raise Crash("process died after model response")

    provider = Provider()

    def no_page(url: str, timeout_seconds: int) -> dict:
        raise AssertionError("不应访问页面")

    with pytest.raises(Crash):
        run_exploration(
            db_path,
            "crash-draft",
            provider=provider,
            probe_fn=no_page,
            snapshot_fn=no_page,
            goal="记录日志",
            scope=scope(),
            catalog=catalog,
            package=package,
        )
    journal = ActionJournal(tmp_path / "agent.actions.sqlite")
    assert journal.records()[0].status == "running"
    assert len(calls) == 1

    recovered = run_exploration(
        db_path,
        "crash-draft",
        provider=provider,
        probe_fn=no_page,
        snapshot_fn=no_page,
        catalog=catalog,
        recover=True,
    )
    assert recovered["status"] == "stopped"
    assert recovered["stop"] == {"code": "ACTION_RECOVERY_REQUIRED"}
    assert len(calls) == 1


def test_first_authorization_binds_wildcard_scope_and_blocks_cross_origin(tmp_path: Path) -> None:
    db_path = tmp_path / "agent.sqlite"
    other = "https://outside.test/b"
    second = action("probe_page", "p2", 1)
    second["args"] = {"url": other}
    provider = FakeDecisionProvider([action("probe_page", "p1"), second])
    calls = []

    def probe(url: str, timeout_seconds: int, **_kwargs) -> dict:
        calls.append(url)
        return {"ok": True, "url": url, "title": "页面", "interactive": []}

    wildcard = RunScope(session_id="s1", tab_id=1, allowed_origins=["*"])
    started = run_exploration(
        db_path,
        "bind-origin",
        provider=provider,
        probe_fn=probe,
        snapshot_fn=probe,
        goal=f"打开 {URL}",
        scope=wildcard,
    )
    assert started["status"] == "interrupted"
    waiting = run_exploration(
        db_path,
        "bind-origin",
        provider=provider,
        probe_fn=probe,
        snapshot_fn=probe,
        resume=True,
    )
    assert waiting["interrupt"]["url"] == other
    assert calls == [URL]
    stopped = run_exploration(
        db_path,
        "bind-origin",
        provider=provider,
        probe_fn=probe,
        snapshot_fn=probe,
        resume=True,
    )
    assert stopped["stop"] == {"code": "ORIGIN_NOT_ALLOWED"}
    assert calls == [URL]
    from rpa_core.ai_assist.langgraph_agent import read_exploration_state
    saved = read_exploration_state(db_path, "bind-origin")
    assert saved["scope"]["allowed_origins"] == ["https://demo.test"]
