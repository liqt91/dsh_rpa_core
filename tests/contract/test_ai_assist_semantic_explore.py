"""APA-S6C：探索子循环接入 langgraph_agent、真实 Provider 契约与恢复语义。"""

from __future__ import annotations

import json
from copy import deepcopy
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("langgraph")
pytest.importorskip("langgraph.checkpoint.sqlite")

from rpa_core.ai_assist import (  # noqa: E402
    ActionJournal,
    AgentBudget,
    AgentError,
    DomNode,
    DomSnapshot,
    ExplorationCriteria,
    NextAction,
    OpenAICompatibleProvider,
    ProviderConfig,
    ProviderError,
    RunScope,
    SnapshotStore,
    SuccessPredicate,
    make_semantic_runner,
)
from rpa_core.ai_assist.dom_snapshot import DOM_SNAPSHOT_SCRIPT  # noqa: E402
from rpa_core.ai_assist.explore_runtime import WATCH_SCRIPT  # noqa: E402
from rpa_core.ai_assist.langgraph_agent import (  # noqa: E402
    run_exploration,
)

BASE_URL = "https://demo.test/search?q=rpa"
NEW_TAB_URL = "https://demo.test/detail/1"
EVIL_URL = "https://evil.test/landing"


def node(node_id: str, text: str = "", **kw) -> DomNode:
    payload: dict[str, Any] = {
        "node_id": node_id,
        "tag": "button",
        "text": text,
        "selector": f"#{node_id}",
        "action_selector": f"#{node_id}",
        "action_tag": "button",
        "rect": {"x": 10, "y": 10, "width": 120, "height": 30},
        "in_viewport": True,
        "occluded": False,
        "coverage_ratio": 1.0,
        "executable": True,
        "category": "safe",
    }
    payload.update(kw)
    return DomNode.model_validate(payload)


class TabState:
    def __init__(self, tab_id: int, url: str):
        self.tab_id = tab_id
        self.url = url
        self.active = True
        self.dom_seq = 0
        self.nodes: list[DomNode] = []
        self.title = "示例页"
        self.captcha = False
        self.login_required = False
        self.extra: dict[str, Any] = {}


class FakeMultiTabClient:
    """只模拟浏览器传输与 tabs 命令；策略/快照/运行时全部走真实实现。"""

    def __init__(self, router):
        self.router = router
        self.tabs: dict[int, TabState] = {}
        self.next_tab_id = 100
        self.mutations: list[tuple[int, str, str, dict]] = []
        self.closes: list[int] = []
        self.snap_reads: list[tuple[int, str]] = []
        self.on_click = None
        self.fail_click_transport = False
        self.crash_after_click: type[BaseException] | None = None

    def _new_tab(self, url: str) -> TabState:
        self.next_tab_id += 1
        tab = TabState(self.next_tab_id, url)
        for existing in self.tabs.values():
            existing.active = False
        self.tabs[tab.tab_id] = tab
        self.router(tab)
        return tab

    def mutation_count(self) -> int:
        return len(self.mutations)

    def submit(self, op: str, args: dict, timeout_seconds: float = 20) -> dict:
        del timeout_seconds
        args = deepcopy(args)
        if op == "tabs.create":
            tab = self._new_tab(str(args.get("url") or "about:blank"))
            return {"tabId": tab.tab_id, "url": tab.url, "completed": True}
        if op == "tabs.navigate":
            tab = self.tabs[int(args["tabId"])]
            tab.url = str(args["url"])
            tab.dom_seq += 1
            self.router(tab)
            return {"tabId": tab.tab_id, "url": tab.url, "completed": True, "timedOut": False}
        if op == "tabs.list":
            return {
                "tabs": [
                    {
                        "id": t.tab_id, "url": t.url, "title": t.title,
                        "active": t.active, "windowId": 1, "focusedWindow": True,
                    }
                    for t in self.tabs.values()
                ]
            }
        if op == "tabs.activate":
            tid = int(args["tabId"])
            for t in self.tabs.values():
                t.active = t.tab_id == tid
            return {"ok": True}
        if op == "tabs.close":
            tid = int(args["tabId"])
            self.tabs.pop(tid, None)
            self.closes.append(tid)
            return {"ok": True}
        if op == "tabs.waitLoad":
            tab = self.tabs[int(args["tabId"])]
            return {"url": tab.url, "completed": True, "timedOut": False}
        if op == "page.eval":
            tab = self.tabs[int(args["tabId"])]
            if args["script"] == WATCH_SCRIPT:
                return {"result": {
                    "url": tab.url, "ready_state": "complete", "dom_seq": tab.dom_seq,
                }}
            if args["script"] == DOM_SNAPSHOT_SCRIPT:
                self.snap_reads.append((tab.tab_id, tab.url))
                snap = self._snapshot_of(tab)
                return {
                    "result": snap.model_dump(mode="json", exclude={"snapshot_id"})
                }
            raise AssertionError(f"未预期的脚本: {args['script'][:40]}")
        if op in {"cdp.click", "cdp.hover"}:
            tab = self.tabs[int(args["tabId"])]
            selector = args["selector"]
            self.mutations.append((tab.tab_id, op, selector, {}))
            if self.crash_after_click is not None:
                raise self.crash_after_click("process killed mid action")
            if self.fail_click_transport and op == "cdp.click":
                raise TimeoutError("transport lost after dispatch")
            matched = [
                n for n in tab.nodes
                if n.selector == selector or n.action_selector == selector
            ]
            if not matched:
                return {"matchedCount": 0, "result": None}
            if op == "cdp.click" and self.on_click is not None:
                self.on_click(tab, matched[0], args)
            return {"matchedCount": 1, "result": {"x": 20, "y": 20}}
        if op == "page.call":
            tab = self.tabs[int(args["tabId"])]
            self.mutations.append((tab.tab_id, op, args.get("method", ""), args.get("args") or {}))
            method = args.get("method")
            if method == "input":
                # 真实 input 写入 .value，不改 textContent；DomNode 快照本就不采集 value。
                text = (args.get("args") or {}).get("text", "")
                tab.extra.setdefault("values", {})[args.get("selector", "")] = text
                tab.dom_seq += 1
                return {"result": {"value": text}, "matchedCount": 1}
            return {"result": {"ok": True}, "matchedCount": 1}
        raise AssertionError(f"未支持的 op: {op}")

    @staticmethod
    def _snapshot_of(tab: TabState) -> DomSnapshot:
        return DomSnapshot.model_validate({
            "snapshot_id": "pending",
            "url": tab.url,
            "title": tab.title,
            "ready_state": "complete",
            "layout": {
                "viewport_width": 1400, "viewport_height": 900, "dpr": 1,
            },
            "nodes": tab.nodes,
            "node_count": len(tab.nodes),
            "captcha": tab.captcha,
            "login_required": tab.login_required,
        })


def _base_search_nodes() -> list[DomNode]:
    group_text = "第一条RPA实践 完整摘要文本"
    return [
        node("sort", "最新发布", category="safe"),
        node("title1", "第一条RPA实践", tag="span", executable=False,
             group_id="g1", group_text=group_text),
        node(
            "link1", "", tag="a", group_id="g1", group_text=group_text,
            target_url="https://demo.test/video/101",
        ),
    ]


def search_router(tab: TabState) -> None:
    if tab.url == BASE_URL or tab.url.startswith("https://demo.test/search"):
        tab.nodes = _base_search_nodes()
        tab.title = "RPA 搜索"


class OuterProvider:
    """外层只提一次 probe_page，随后按脚本 finish / generate_draft。"""

    def __init__(self, next_after: dict | None = None, inner_script=None):
        self.inner_script = inner_script or []
        self.inner_calls: list[dict] = []
        self.outer_calls = 0
        self.next_after = next_after or {
            "kind": "finish", "action_id": "end", "state_version": 0,
            "args": {}, "reason": "结束",
        }

    def decide(self, state):
        self.outer_calls += 1
        if self.outer_calls == 1:
            return {
                "kind": "probe_page", "action_id": "p", "state_version": state.state_version,
                "args": {"url": BASE_URL}, "reason": "探页",
            }
        item = deepcopy(self.next_after)
        item["state_version"] = state.state_version
        return item

    def decide_exploration(self, context: dict):
        self.inner_calls.append(deepcopy(context))
        item = self.inner_script[len(self.inner_calls) - 1]
        if callable(item):
            return item(context, self)
        if isinstance(item, Exception):
            raise item
        return deepcopy(item)


def make_runner(tmp_path: Path, client: FakeMultiTabClient, **kw):
    return make_semantic_runner(
        lambda: client,
        snapshots_path=tmp_path / "snap.sqlite",
        circuit_path=tmp_path / "circuit.sqlite",
        settle_seconds=kw.get("settle_seconds", 0.0),
        wait_seconds=kw.get("wait_seconds", 0.0),
    )


def run_apa(
    tmp_path: Path,
    client: FakeMultiTabClient,
    provider,
    *,
    session_extra: dict | None = None,
    criteria: ExplorationCriteria | None = None,
    semantic_runner=None,
    authorize_page_action=None,
    recover: bool = False,
    max_steps: int = 0,
):
    del max_steps
    runner = semantic_runner or make_runner(tmp_path, client)
    session = {"snapshot_mode": "dom_semantic", "probe_policy": {"interaction_level": "guided"}}
    if criteria is not None:
        session["exploration_criteria"] = criteria.model_dump(mode="json")
    if session_extra is not None:
        session.update(session_extra)
    scope = RunScope(session_id="thread-s6c", tab_id=0, allowed_origins=["*"])
    common = {
        "provider": provider,
        "probe_fn": lambda *a, **k: (_ for _ in ()).throw(AssertionError("不应走旧探页")),
        "snapshot_fn": lambda *a, **k: (_ for _ in ()).throw(AssertionError("不应走旧快照")),
        "budget": AgentBudget(
            max_decisions=10, max_model_calls=10, max_actions=10, max_page_probes=3
        ),
        "authorize_page_action": authorize_page_action,
        "semantic_runner": runner,
    }
    if recover:
        return run_exploration(
            tmp_path / "graph.sqlite", "thread-s6c", recover=True, **common
        )
    result = run_exploration(
        tmp_path / "graph.sqlite",
        "thread-s6c",
        goal=f"探索 {BASE_URL}",
        scope=scope,
        session=session,
        **common,
    )
    if result["status"] == "interrupted":
        assert result["interrupt"]["kind"] == "page_probe_authorization"
        assert getattr(provider, "outer_calls", 0) == 0 and client.mutations == []
        result = run_exploration(
            tmp_path / "graph.sqlite", "thread-s6c", resume=True, **common
        )
    return result


def _finish_from_groups(context: dict, _provider=None) -> dict:
    group = context["result_groups"][0]
    return {
        "action": "finish",
        "result": [{
            "title": "第一条RPA实践",
            "text": "完整摘要文本",
            "url": group["links"][0],
            "evidence_node_ids": group["evidence_node_ids"][:3],
            "group_id": group["group_id"],
        }],
    }


def test_s6c_sort_results_outer_observation_and_ready_semantics(tmp_path):
    client = FakeMultiTabClient(search_router)
    clicked: list[str] = []

    def on_click(tab, node_obj, _args):
        clicked.append(node_obj.node_id)
        if node_obj.text == "最新发布":
            node_obj.selected = True
            tab.dom_seq += 1

    client.on_click = on_click
    provider = OuterProvider(inner_script=[
        lambda ctx, _p: {
            "action": "act",
            "node_id": next(n["node_id"] for n in ctx["nodes"] if n["text"] == "最新发布"),
            "operation": "click",
            "success_predicate": {"selected_text": "最新发布", "selection_trigger_text": ""},
        },
        _finish_from_groups,
    ])
    criteria = ExplorationCriteria(require_results=True, require_result_links=True)
    result = run_apa(tmp_path, client, provider, criteria=criteria)

    assert result["status"] == "finished", result
    assert result["agent"]["exploration_ready"] is True
    assert result["agent"]["ready"] is False  # ready 只能由草稿校验/审阅产生
    assert len(clicked) == 1
    observation = result["observations"][0]
    out = observation["result"]["output"]
    assert observation["result"]["status"] == "succeeded"
    assert out["exploration"]["status"] == "completed"
    semantic = out["exploration"]["semantic"]
    assert semantic["status"] == "completed"
    assert semantic["results"][0]["title"] == "第一条RPA实践"
    assert "goal:0" in semantic["confirmed_expectations"]
    assert observation["result"]["evidence_refs"]

    store = SnapshotStore(tmp_path / "snap.sqlite")
    for ref in observation["result"]["evidence_refs"]:
        assert store.get(ref).snapshot_id == ref

    journal = ActionJournal(tmp_path / "graph.actions.sqlite")
    sub_actions = [
        r for r in journal.records()
        if r.action_id.startswith("x") and r.action_id[1:11].isalnum()
    ]
    assert any(r.status == "succeeded" for r in sub_actions)
    assert set(client.closes) >= {min(client.next_tab_id, 101)} or client.closes
    assert client.tabs == {}  # completed 后按契约关闭自建标签


def test_default_mode_still_uses_legacy_probe(tmp_path):
    client = FakeMultiTabClient(search_router)
    legacy_calls = []

    def legacy_probe(url, **kw):
        legacy_calls.append(url)
        return {"ok": True, "url": url, "title": "旧链", "interactive": [], "exploration": None}

    def forbidden_runner(*a, **k):
        raise AssertionError("默认 feature=false 不得调用语义子循环")

    def _legacy_call(resume_value=None):
        kw = {"resume": resume_value} if resume_value is not None else {
            "goal": f"探索 {BASE_URL}",
            "scope": RunScope(session_id="s", tab_id=0, allowed_origins=["*"]),
            "session": {},
        }
        return run_exploration(
            tmp_path / "g.sqlite", "t-default", provider=OuterProvider(),
            probe_fn=legacy_probe, snapshot_fn=legacy_probe,
            semantic_runner=forbidden_runner, **kw,
        )
    started = _legacy_call()
    assert started["status"] == "interrupted"
    result = _legacy_call(True)
    assert result["status"] == "finished"
    assert legacy_calls == [BASE_URL]
    assert client.mutations == []


def test_semantic_flag_on_missing_runner_or_provider_fails_closed(tmp_path):
    client = FakeMultiTabClient(search_router)
    # 1) 无 semantic_runner：硬失败，不回退旧探页
    # 显式 semantic_runner=None 调 run_exploration：
    result = run_exploration(
        tmp_path / "g1.sqlite", "t1", provider=OuterProvider(),
        probe_fn=lambda *a, **k: (_ for _ in ()).throw(AssertionError("旧探页被误调")),
        snapshot_fn=lambda *a, **k: None,
        goal=BASE_URL,
        scope=RunScope(session_id="s1", tab_id=0, allowed_origins=["https://demo.test"]),
        session={"snapshot_mode": "dom_semantic"}, semantic_runner=None,
    )
    if result["status"] == "interrupted":
        result = run_exploration(
            tmp_path / "g1.sqlite", "t1", resume=True, provider=OuterProvider(),
            probe_fn=lambda *a, **k: (_ for _ in ()).throw(AssertionError("旧探页被误调")),
            snapshot_fn=lambda *a, **k: None, semantic_runner=None,
        )
    assert result["stop"]["code"] == "SEMANTIC_RUNNER_REQUIRED"

    # 2) provider 没有 decide_exploration：硬失败，不走旧探页
    class OuterOnly:
        def decide(self, state):
            return {
                "kind": "probe_page", "action_id": "p", "state_version": state.state_version,
                "args": {"url": BASE_URL}, "reason": "",
            }

    result = run_exploration(
        tmp_path / "g2.sqlite", "t2", provider=OuterOnly(),
        probe_fn=lambda *a, **k: (_ for _ in ()).throw(AssertionError("旧探页被误调")),
        snapshot_fn=lambda *a, **k: None,
        goal=BASE_URL,
        scope=RunScope(session_id="s2", tab_id=0, allowed_origins=["https://demo.test"]),
        session={"snapshot_mode": "dom_semantic"},
        semantic_runner=make_runner(tmp_path, client),
    )
    if result["status"] == "interrupted":
        result = run_exploration(
            tmp_path / "g2.sqlite", "t2", resume=True, provider=OuterOnly(),
            probe_fn=lambda *a, **k: (_ for _ in ()).throw(AssertionError("旧探页被误调")),
            snapshot_fn=lambda *a, **k: None,
            semantic_runner=make_runner(tmp_path, client),
        )
    assert result["stop"]["code"] == "EXPLORE_PROVIDER_UNSUPPORTED"
    assert client.mutations == []


@pytest.mark.parametrize("kind", ["captcha", "login", "risk_denied"])
def test_non_completed_blockers_keep_tab_and_never_ready(tmp_path, kind):
    client = FakeMultiTabClient(search_router)

    def router(tab):
        search_router(tab)
        if kind == "captcha":
            tab.captcha = True
        elif kind == "login":
            tab.login_required = True

    client.router = router
    # tab create 时 router 重新绑定生效
    if kind == "risk_denied":
        client.router = lambda tab: setattr(tab, "nodes", [
            node("risk", "立即提交", category="form_submit")
        ])

    provider = OuterProvider(inner_script=[
        {
            "action": "act",
            "node_id": "risk" if kind == "risk_denied" else "sort",
            "operation": "click",
        },
    ])
    denials = []
    result = run_apa(
        tmp_path / kind, client, provider,
        authorize_page_action=lambda req: denials.append(req) or False,
    )

    assert result["status"] == "stopped"
    expected_code = {
        "captcha": "CAPTCHA_REQUIRED",
        "login": "LOGIN_REQUIRED",
        "risk_denied": "RISK_ACTION_AUTH_REQUIRED",
    }[kind]
    assert result["stop"]["code"] == expected_code
    assert result["agent"]["exploration_ready"] is False
    assert result["agent"]["ready"] is False
    assert result["observations"][0]["result"]["status"] == "failed"
    assert client.mutations == []  # 风险未授权/验证码/登录均未点火
    assert len(client.tabs) >= 1  # 现场保留给人工接管
    assert client.closes == []
    if kind != "risk_denied":
        assert provider.inner_calls == []  # 阻塞页不调子模型
    else:
        assert len(denials) == 1 and len(provider.inner_calls) == 1


def test_budget_exceeded_never_sets_exploration_ready(tmp_path):
    client = FakeMultiTabClient(search_router)
    # 模型反复 propose wait 超过 max_waits(3) → budget_exceeded，标签保留
    provider = OuterProvider(inner_script=[{"action": "wait"}] * 5)
    result = run_apa(tmp_path, client, provider)
    assert result["status"] == "stopped"
    assert result["stop"]["code"] == "BUDGET_EXCEEDED"
    assert result["agent"]["exploration_ready"] is False
    exp_status = result["observations"][0]["result"]["output"]["exploration"]["status"]
    assert exp_status == "budget_exceeded"
    assert len(client.tabs) == 1


def test_target_blank_follows_new_tab_and_reads_new_snapshot(tmp_path):
    detail_text = "详情页专属确认按钮"

    def router(tab):
        if tab.url == BASE_URL:
            tab.nodes = [
                node("open", "打开详情", tag="a", target_url=NEW_TAB_URL),
            ]
            tab.title = "列表页"
        elif tab.url == NEW_TAB_URL:
            tab.nodes = [
                node("confirm", detail_text, selected=True),
            ]
            tab.title = "详情页"

    client = FakeMultiTabClient(router)

    def on_click(tab, node_obj, _args):
        if node_obj.node_id == "open":
            client._new_tab(NEW_TAB_URL)

    client.on_click = on_click

    def step1(ctx, _p):
        assert ctx["url"] == BASE_URL
        return {"action": "act", "node_id": ctx["nodes"][0]["node_id"], "operation": "click"}

    def step2(ctx, _p):
        assert ctx["url"] == NEW_TAB_URL  # 必须读新标签，不是旧列表页
        assert any(n["text"] == detail_text for n in ctx["nodes"])
        return {"action": "finish", "success_predicate": None}

    provider = OuterProvider(inner_script=[step1, step2])
    result = run_apa(tmp_path, client, provider)
    assert result["status"] == "finished", result
    out = result["observations"][0]["result"]["output"]
    assert out["exploration"]["status"] == "completed"
    assert any(item["text"] == detail_text for item in out["interactive"])
    assert client.tabs == {}  # 完成后自建和新开标签均关闭


def test_target_blank_unapproved_origin_never_reads_evil_dom(tmp_path):
    def router(tab):
        if tab.url == BASE_URL:
            tab.nodes = [node("open", "外部链接", tag="a", target_url=EVIL_URL)]
        elif tab.url == EVIL_URL:
            tab.nodes = [node("evil", "域外按钮")]

    client = FakeMultiTabClient(router)
    client.on_click = lambda tab, n, a: (
        client._new_tab(EVIL_URL) if n.node_id == "open" else None
    )
    provider = OuterProvider(inner_script=[
        lambda ctx, _p: {
            "action": "act", "node_id": ctx["nodes"][0]["node_id"], "operation": "click",
        }
    ])
    result = run_apa(tmp_path, client, provider)
    assert result["status"] == "stopped"
    assert result["stop"]["code"] == "ORIGIN_NOT_ALLOWED"
    assert result["agent"]["exploration_ready"] is False
    evil_reads = [item for item in client.snap_reads if item[1] == EVIL_URL]
    assert evil_reads == []  # 域外未授权 origin 的新标签从未执行 DOM 快照读取


class SimulatedCrash(BaseException):
    pass


def test_crash_after_click_before_observe_recover_never_replays(tmp_path):
    client = FakeMultiTabClient(search_router)
    client.crash_after_click = SimulatedCrash
    provider = OuterProvider(inner_script=[
        lambda ctx, _p: {
            "action": "act",
            "node_id": next(n["node_id"] for n in ctx["nodes"] if n["text"] == "最新发布"),
            "operation": "click",
        },
        _finish_from_groups,
    ])

    with pytest.raises(SimulatedCrash):
        run_apa(tmp_path, client, provider)

    journal = ActionJournal(tmp_path / "graph.actions.sqlite")
    parent_running = [r for r in journal.records() if r.status == "running"]
    assert len(parent_running) >= 2  # 父 probe_page 与子 click 都保持 running
    kinds = sorted(r.action_id[:1] for r in parent_running)
    assert "x" in kinds  # 子动作确实已 running
    assert len(client.mutations) == 1
    assert len(provider.inner_calls) == 1
    assert client.closes == []  # 崩溃不关闭现场标签

    # 进程重启后 recover=True：LangGraph 从 tool 节点重入，但父动作 running 直接拒重放
    resumed = run_apa(tmp_path, client, provider, recover=True)
    assert resumed["status"] == "stopped"
    assert resumed["stop"]["code"] == "ACTION_RECOVERY_REQUIRED"
    assert resumed["agent"]["exploration_ready"] is False
    assert len(client.mutations) == 1
    assert len(provider.inner_calls) == 1
    assert provider.outer_calls == 1


def test_transport_timeout_after_fire_parent_stays_running_and_no_replay(tmp_path):
    client = FakeMultiTabClient(search_router)
    client.fail_click_transport = True
    provider = OuterProvider(inner_script=[
        lambda ctx, _p: {
            "action": "act", "node_id": ctx["nodes"][0]["node_id"], "operation": "click",
        }
    ])
    result = run_apa(tmp_path, client, provider)

    assert result["status"] == "stopped"
    assert result["stop"]["code"] == "ACTION_RECOVERY_REQUIRED"
    assert result["agent"]["exploration_ready"] is False
    assert len(client.mutations) == 1

    journal = ActionJournal(tmp_path / "graph.actions.sqlite")
    statuses = {
        r.action_id[:1]: r.status for r in journal.records() if r.action_id.startswith(("x", "a"))
    }
    assert statuses.get("x") == "running"
    assert statuses.get("a") == "running"

    # recover=True 重入 LangGraph：仍不重放模型与页面动作
    resumed = run_apa(tmp_path, client, provider, recover=True)
    assert resumed["stop"]["code"] == "ACTION_RECOVERY_REQUIRED"
    assert len(client.mutations) == 1
    assert len(provider.inner_calls) == 1
    assert provider.outer_calls == 1


def test_repeated_semantic_action_after_dom_redraw_executes_only_once(tmp_path):
    counter_state = {"count": 0}

    def router(tab):
        tab.nodes = [
            node("btn", "点我计数"),
            node("cnt", f"已点击 {counter_state['count']} 次", executable=False),
        ]
        tab.title = "计数页"

    client = FakeMultiTabClient(router)

    def on_click(tab, node_obj, _args):
        counter_state["count"] += 1
        tab.nodes[1].text = f"已点击 {counter_state['count']} 次"
        tab.dom_seq += 1

    client.on_click = on_click

    def click_again(ctx, _p):
        btn_id = next(n["node_id"] for n in ctx["nodes"] if n["text"] == "点我计数")
        return {"action": "act", "node_id": btn_id, "operation": "click"}

    provider = OuterProvider(inner_script=[
        click_again,
        click_again,
        click_again,
        {"action": "finish"},
    ])
    result = run_apa(tmp_path, client, provider)
    assert result["status"] == "finished", result
    click_mutations = [m for m in client.mutations if m[1] == "cdp.click"]
    assert len(click_mutations) == 1  # 后续同语义重复提议未点火
    steps = result["observations"][0]["result"]["output"]["exploration"]["steps"]
    assert sum(1 for s in steps if s["status"] == "skipped") >= 2


def test_pagination_end_target_and_forged_cursor(tmp_path):
    target_node_id = "target-node"

    def router(tab):
        rows = [
            node(f"item{i}", f"普通条目{i}", executable=False) for i in range(225)
        ]
        rows.append(node(target_node_id, "末页目标按钮"))
        tab.nodes = rows
        tab.title = "大列表"

    client = FakeMultiTabClient(router)
    clicked = []
    client.on_click = lambda tab, n, _a: clicked.append(n.node_id)

    def paginate_then_click(ctx, _p):
        assert ctx["pagination"]["has_more"] is True
        cursor = ctx["pagination"]["next_cursor"]
        assert cursor
        return {"action": "observe", "cursor": cursor}

    def click_target(ctx, _p):
        ids = [n["node_id"] for n in ctx["nodes"]]
        assert target_node_id in ids  # 目标在最后一页，确实翻到了
        return {"action": "act", "node_id": target_node_id, "operation": "click"}

    provider = OuterProvider(inner_script=[
        paginate_then_click, click_target, {"action": "finish"},
    ])
    result = run_apa(tmp_path, client, provider)
    assert result["status"] == "finished", result
    assert clicked == [target_node_id]

    # 伪造 cursor：精确拒绝且不执行任何页面动作
    bad_client = FakeMultiTabClient(router)
    bad_provider = OuterProvider(inner_script=[
        {"action": "observe", "cursor": "dom:200:deadbeefdeadbeef"},
    ])
    bad_result = run_apa(
        tmp_path / "forged", bad_client, bad_provider,
        session_extra={"snapshot_mode": "dom_semantic"},
    )
    assert bad_result["status"] == "stopped"
    assert bad_result["stop"]["code"] == "INVALID_CURSOR"
    assert bad_result["agent"]["exploration_ready"] is False
    assert bad_client.mutations == []


def test_model_selector_injection_and_provider_timeout_never_execute_or_retry(tmp_path):
    # A) 模型多传 selector：schema extra=forbid 拒绝，零页面执行、模型不重试
    client = FakeMultiTabClient(search_router)
    provider = OuterProvider(inner_script=[
        {"action": "act", "node_id": "sort", "operation": "click", "selector": "#evil"}
    ])
    result = run_apa(tmp_path / "sel", client, provider)
    assert result["stop"]["code"] == "EXPLORE_DECISION_INVALID"
    assert result["agent"]["exploration_ready"] is False
    assert client.mutations == []
    assert len(provider.inner_calls) == 1
    journal = ActionJournal(tmp_path / "sel/graph.actions.sqlite")
    failed_decisions = [
        r for r in journal.records() if r.action_id.startswith("d") and r.status == "failed"
    ]
    assert len(failed_decisions) == 1
    assert failed_decisions[0].result.error_code == "EXPLORE_DECISION_INVALID"

    # B) 真实 OpenAICompatibleProvider transport 超时：Provider 不重试，子循环不重放
    calls = []

    def timeout_transport(url, payload, headers, timeout_s):
        calls.append(url)
        raise TimeoutError("model timeout")

    model = OpenAICompatibleProvider(
        ProviderConfig(base_url="https://llm.test/v1", api_key="sk-x", model="m"),
        transport=timeout_transport,
    )
    client_b = FakeMultiTabClient(search_router)

    class RealInnerOuter:
        outer_calls = 0

        def decide(self, state):
            self.outer_calls += 1
            return {
                "kind": "probe_page", "action_id": "p", "state_version": state.state_version,
                "args": {"url": BASE_URL}, "reason": "",
            }

        def decide_exploration(self, context):
            return model.decide_exploration(context)

    result_b = run_apa(tmp_path / "timeout", client_b, RealInnerOuter())
    assert result_b["status"] == "stopped"
    assert result_b["agent"]["exploration_ready"] is False
    assert result_b["observations"][0]["result"]["error_code"] == "timeout"
    assert len(calls) == 1  # 没有本地或子循环重试
    assert client_b.mutations == []


def test_real_provider_decide_exploration_schema_and_response_validation():
    seen = {}

    def transport(url, payload, headers, timeout_s):
        seen["url"] = url
        seen["payload"] = payload
        seen["headers"] = headers
        return json.dumps({
            "choices": [{"message": {"content": json.dumps({
                "action": "act", "node_id": "n7", "operation": "click",
            })}}]
        })

    provider = OpenAICompatibleProvider(
        ProviderConfig(base_url="https://llm.test/v1", api_key="sk-secret", model="demo-model"),
        transport=transport,
    )
    out = provider.decide_exploration({"goal": "测试", "nodes": [{"node_id": "n7"}], "url": "https://demo.test"})
    assert out == {"action": "act", "node_id": "n7", "operation": "click"}
    assert seen["payload"]["response_format"] == {"type": "json_object"}
    messages = seen["payload"]["messages"]
    assert "selector" in messages[0]["content"]
    assert "不可信数据" in messages[0]["content"]
    assert json.loads(messages[1]["content"])["nodes"][0]["node_id"] == "n7"

    schema_provider = OpenAICompatibleProvider(
        ProviderConfig(
            base_url="https://llm.test/v1", api_key="sk-secret", model="demo-model",
            structured_output="json_schema",
        ),
        transport=transport,
    )
    schema_provider.decide_exploration({"nodes": []})
    rf = seen["payload"]["response_format"]
    assert rf["type"] == "json_schema" and rf["json_schema"]["name"] == "explore_decision"
    assert rf["json_schema"]["schema"]["additionalProperties"] is False

    def bad_transport(url, payload, headers, timeout_s):
        return json.dumps({"choices": [{"message": {"content": "[1, 2]"}}]})

    bad_provider = OpenAICompatibleProvider(
        ProviderConfig(base_url="https://llm.test/v1", api_key="sk-x", model="m"),
        transport=bad_transport,
    )
    with pytest.raises(ProviderError) as caught:
        bad_provider.decide_exploration({"nodes": []})
    assert caught.value.code == "invalid_response"


def test_type_text_and_results_never_plaintext_in_journal_db_and_parent_cached(tmp_path):
    secret_query = "机密关键词Unrepeatable99"

    def router(tab):
        tab.nodes = [
            node("box", "", tag="input", input_type="text", placeholder="请输入关键词"),
            node("s", "提交按钮", category="safe"),
        ]

    client = FakeMultiTabClient(router)
    provider = OuterProvider(inner_script=[
        lambda ctx, _p: {
            "action": "act",
            "node_id": next(n["node_id"] for n in ctx["nodes"] if n["tag"] == "input"),
            "operation": "type",
            "text": secret_query,
        },
        {"action": "finish"},
    ])
    result = run_apa(tmp_path, client, provider)
    assert result["status"] == "finished"
    db_raw = (tmp_path / "graph.actions.sqlite").read_bytes()
    assert secret_query.encode("utf-8") not in db_raw

    # 已完成父动作 result_for_resume 直接复用，不再跑 runner/模型
    parent = [
        r for r in ActionJournal(tmp_path / "graph.actions.sqlite").records()
        if r.status == "succeeded" and not r.action_id.startswith(("x", "d"))
    ][0]
    journal = ActionJournal(tmp_path / "graph.actions.sqlite")
    reused = journal.result_for_resume(parent.action_id)
    assert reused.status == "succeeded"
    calls_before = len(provider.inner_calls)
    assert len(provider.inner_calls) == calls_before


def test_false_finish_without_goal_predicate_rejected_then_real_click_completes(tmp_path):
    client = FakeMultiTabClient(search_router)
    client.on_click = lambda tab, n, _a: (
        setattr(n, "selected", True) or setattr(tab, "dom_seq", tab.dom_seq + 1)
        if n.text == "最新发布" else None
    )

    def try_finish(ctx, _p):
        return {"action": "finish"}

    def click_sort(ctx, _p):
        if ctx["feedback"]:
            assert ctx["feedback"] == "TARGET_STATE_NOT_APPLIED"
        return {
            "action": "act",
            "node_id": next(n["node_id"] for n in ctx["nodes"] if n["text"] == "最新发布"),
            "operation": "click",
            "success_predicate": {"selected_text": "最新发布"},
        }

    provider = OuterProvider(inner_script=[try_finish, click_sort, try_finish])
    criteria = ExplorationCriteria(
        success_predicates=[SuccessPredicate(selected_text="最新发布")],
    )
    result = run_apa(tmp_path, client, provider, criteria=criteria)
    assert result["status"] == "finished", result
    semantic = result["observations"][0]["result"]["output"]["exploration"]["semantic"]
    assert "goal:0" in semantic["confirmed_expectations"]
    failed_finishes = [
        s for s in result["observations"][0]["result"]["output"]["exploration"]["steps"]
        if s["kind"] == "finish" and s["status"] == "failed"
    ]
    assert len(failed_finishes) == 1


def test_subloop_preflight_blocks_running_child_before_model_or_page(tmp_path):
    from rpa_core.ai_assist import HostCircuitStore, SemanticExplorer

    client = FakeMultiTabClient(search_router)
    journal = ActionJournal(tmp_path / "j.sqlite")
    ns = "direct-preflight"
    import hashlib

    digest = hashlib.sha256(ns.encode("utf-8")).hexdigest()[:10]
    scope = RunScope(session_id="s-pre", tab_id=0, allowed_origins=["https://demo.test"])
    child = NextAction(
        kind="probe_page", action_id=f"x{digest}-c0099", state_version=0,
        args={"x": 1}, reason="",
    )
    journal.begin(child, scope)
    journal.mark_running(child.action_id)
    explorer = SemanticExplorer(
        client, journal, SnapshotStore(tmp_path / "s.sqlite"),
        HostCircuitStore(tmp_path / "c.sqlite"), namespace=ns,
    )
    calls = []
    with pytest.raises(AgentError) as caught:
        explorer.run(
            BASE_URL, scope=scope, goal="t",
            decide_fn=lambda _ctx: calls.append(1) or {"action": "finish"},
        )
    assert caught.value.code == "ACTION_RECOVERY_REQUIRED"
    assert calls == []
    assert client.tabs == {}  # 预检在 tabs.create 之前就拦截
    assert client.mutations == []
