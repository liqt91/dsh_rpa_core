"""M139 S3：提问前的真实页面探索（page_probe）——只读、一次探页、失败降级。"""

from __future__ import annotations

import pytest

from rpa_core.ai_assist import ProbePolicy, extract_url, probe_page
from rpa_core.extension_exec import ExtensionChannelError


class _FakeClient:
    def __init__(self, *, fail_on: str = ""):
        self.ops: list[tuple[str, dict]] = []
        self.fail_on = fail_on

    def submit(self, op, args, **kwargs):
        self.ops.append((op, args))
        if op == self.fail_on:
            raise ExtensionChannelError("CHANNEL_OFFLINE", "扩展离线")
        if op == "tabs.create":
            return {"tabId": 88, "url": "about:blank"}
        if op == "tabs.navigate":
            return {"tabId": 88, "url": args.get("url"), "completed": True}
        if op == "page.eval":
            return {"result": {"title": "示例首页", "interactive": [
                {"tag": "input", "role": "", "text": "搜索"},
                {"tag": "button", "role": "", "text": "查询"},
            ]}}
        return {}


def test_extract_url_only_http_https() -> None:
    assert extract_url("打开 https://demo.test/list 抓标题") == "https://demo.test/list"
    assert extract_url("先看 https://a.test/x，再看 https://b.test/y") == "https://a.test/x"
    assert extract_url("没有起始页") is None
    assert extract_url("ftp://demo.test/x") is None


def test_probe_page_reads_facts_and_closes_tab() -> None:
    client = _FakeClient()
    lifecycle = []
    facts = probe_page("https://demo.test/list", client=client, on_lifecycle=lifecycle.append)
    assert facts["ok"] is True
    assert facts["title"] == "示例首页"
    assert [item["text"] for item in facts["interactive"]] == ["搜索", "查询"]
    ops = [op for op, _ in client.ops]
    assert ops == ["tabs.create", "tabs.navigate", "page.eval", "tabs.close"]
    assert client.ops[1][1]["tabId"] == 88
    assert [event["stage"] for event in lifecycle] == ["created", "navigated", "closed"]


def test_probe_waits_for_dynamic_facts_instead_of_accepting_first_empty_read() -> None:
    class SlowFactsClient(_FakeClient):
        reads = 0

        def submit(self, op, args, **kwargs):
            if op == "page.eval":
                self.reads += 1
                self.ops.append((op, args))
                if self.reads == 1:
                    return {"result": {"title": "", "interactive": []}}
                return {"result": {
                    "title": "东方财富",
                    "interactive": [{"tag": "input", "role": "", "text": "搜索"}],
                }}
            return super().submit(op, args, **kwargs)

    client = SlowFactsClient()
    facts = probe_page("https://demo.test/", client=client, timeout_seconds=1)
    assert facts["title"] == "东方财富"
    assert facts["interactive"][0]["text"] == "搜索"
    assert client.reads == 2


def test_final_loaded_facts_replace_initial_empty_observation(monkeypatch) -> None:
    url = "https://demo.test/list"
    client = _ExplorationClient(
        plans=[{"url": url, "captcha": False, "dialogs": [], "hover": [], "clicks": []}],
        facts=[
            {"title": "", "interactive": []},
            {"title": "已加载页面", "interactive": [{"css": "#search", "text": "搜索"}]},
        ],
    )
    monkeypatch.setattr(
        "rpa_core.ai_assist.page_probe.time.monotonic",
        iter([0.0, 10.0]).__next__,
    )
    facts = probe_page(url, client=client, explore=True)
    assert facts["title"] == "已加载页面"
    assert facts["interactive"] == [{"css": "#search", "text": "搜索"}]


def test_probe_page_failure_is_structured_and_still_closes() -> None:
    client = _FakeClient(fail_on="page.eval")
    facts = probe_page("https://demo.test/list", client=client)
    assert facts["ok"] is False
    assert facts["error"] == "CHANNEL_OFFLINE"
    assert [op for op, _ in client.ops][-1] == "tabs.close"


class _ExplorationClient(_FakeClient):
    def __init__(self, plans: list[dict], facts: list[dict], covered_once: str = ""):
        super().__init__()
        self.plans = list(plans)
        self.facts = list(facts)
        self.covered_once = covered_once
        self.covered_used = False

    def submit(self, op, args, **kwargs):
        self.ops.append((op, args))
        if op == "tabs.create":
            return {"tabId": 88}
        if op == "tabs.navigate":
            return {"completed": True}
        if op in {"cdp.click", "cdp.hover"}:
            if args.get("selector") == self.covered_once and not self.covered_used:
                self.covered_used = True
                raise ExtensionChannelError("ELEMENT_COVERED", "目标被浮层遮挡")
            return {"ok": True}
        if op == "page.eval":
            script = args["script"]
            if "const textOf" in script:
                return {"result": self.plans.pop(0)}
            return {"result": self.facts.pop(0)}
        return {"ok": True}


def test_interactive_probe_hovers_and_clicks_only_bounded_local_controls() -> None:
    url = "https://demo.test/list"
    client = _ExplorationClient(
        plans=[
            {
                "url": url,
                "captcha": False,
                "dialogs": [{"text": "登录提示", "closes": []}],
                "hover": [{"css": "#more", "text": "更多筛选", "kind": "hover"}],
                "clicks": [],
            },
            {
                "url": url,
                "captcha": False,
                "dialogs": [],
                "hover": [],
                "clicks": [{"css": "#daily", "text": "日K", "kind": "expand"}],
            },
            {"url": url, "captcha": False, "dialogs": [], "hover": [], "clicks": []},
        ],
        facts=[
            {"title": "列表", "interactive": [{"css": "#search", "text": "搜索"}]},
            {"title": "列表", "interactive": [
                {"css": "#search", "text": "搜索"},
                {"css": "#filter", "text": "高级筛选"},
            ]},
            {"title": "列表", "interactive": [
                {"css": "#filter", "text": "高级筛选"},
                {"css": "#daily", "text": "日K"},
            ]},
        ],
    )
    events = []
    facts = probe_page(url, client=client, explore=True, on_step=events.append)
    exploration = facts["exploration"]
    assert exploration["status"] == "completed"
    assert exploration["hover_count"] == 1
    assert exploration["click_count"] == 1
    assert len(exploration["steps"]) == 2
    assert len(exploration["paths"]) == 2
    assert exploration["dialogs"][0]["text"] == "登录提示"
    assert exploration["steps"][0]["added"] == [{"css": "#filter", "text": "高级筛选"}]
    assert exploration["steps"][1]["added"] == [{"css": "#daily", "text": "日K"}]
    assert [event["kind"] for event in events] == ["hover", "click"]
    assert [op for op, _ in client.ops].count("cdp.hover") == 1
    assert [op for op, _ in client.ops].count("cdp.click") == 1


def test_single_step_without_new_controls_does_not_stop_remaining_exploration() -> None:
    url = "https://demo.test/list"
    client = _ExplorationClient(
        plans=[
            {
                "url": url, "captcha": False, "dialogs": [],
                "hover": [{"css": "#more", "text": "更多", "kind": "hover"}], "clicks": [],
            },
            {
                "url": url, "captcha": False, "dialogs": [],
                "hover": [{"css": "#advanced", "text": "高级", "kind": "hover"}], "clicks": [],
            },
            {"url": url, "captcha": False, "dialogs": [], "hover": [], "clicks": []},
        ],
        facts=[
            {"title": "列表", "interactive": [{"css": "#base", "text": "基础"}]},
            {"title": "列表", "interactive": [{"css": "#base", "text": "基础"}]},
            {"title": "列表", "interactive": [
                {"css": "#base", "text": "基础"}, {"css": "#new", "text": "新控件"},
            ]},
        ],
    )
    exploration = probe_page(url, client=client, explore=True)["exploration"]
    assert exploration["hover_count"] == 2
    assert exploration["status"] == "completed"
    assert [step["text"] for step in exploration["steps"]] == ["更多", "高级"]


def test_interactive_probe_click_budget_is_hard_limited() -> None:
    url = "https://demo.test/list"
    plans = [
        {
            "url": url,
            "captcha": False,
            "dialogs": [],
            "hover": [],
            "clicks": [{"css": f"#tab-{index}", "text": f"页签{index}", "kind": "expand"}],
        }
        for index in range(3)
    ]
    facts = [
        {"title": "列表", "interactive": []},
        *[
            {"title": "列表", "interactive": [{"css": f"#tab-{index}", "text": f"页签{index}"}]}
            for index in range(3)
        ],
    ]
    client = _ExplorationClient(plans=plans, facts=facts)
    exploration = probe_page(
        url,
        client=client,
        explore=True,
        policy=ProbePolicy(click_limit=2),
    )["exploration"]
    assert exploration["click_count"] == 2
    assert [op for op, _ in client.ops].count("cdp.click") == 2


def test_probe_policy_defaults_to_guided_with_fifty_action_budgets() -> None:
    policy = ProbePolicy()
    assert policy.interaction_level == "guided"
    assert policy.hover_limit == 50
    assert policy.click_limit == 50


def test_read_only_and_safe_levels_never_request_or_execute_risky_actions() -> None:
    url = "https://demo.test/list"
    for level in ("read_only", "safe"):
        client = _ExplorationClient(
            plans=[{
                "url": url,
                "captcha": False,
                "dialogs": [],
                "hover": [],
                "clicks": [],
                "risks": [{
                    "css": "#login",
                    "text": "登录",
                    "category": "login",
                    "targetUrl": "",
                }],
            }],
            facts=[{"title": "列表", "interactive": []}],
        )
        requested = []
        facts = probe_page(
            url,
            client=client,
            explore=True,
            policy=ProbePolicy(interaction_level=level),
            action_runner=lambda action, execute, requested=requested: requested.append(action) or {
                "authorized": False,
            },
        )
        assert facts["ok"] is True
        assert requested == []
        assert [op for op, _ in client.ops if op.startswith("cdp.")] == []
        expected_status = "read_only" if level == "read_only" else "exhausted"
        assert facts["exploration"]["status"] == expected_status


def test_guided_risk_action_requires_current_action_approval() -> None:
    url = "https://demo.test/list"
    client = _ExplorationClient(
        plans=[
            {
                "url": url,
                "captcha": False,
                "dialogs": [],
                "hover": [],
                "clicks": [],
                "risks": [{
                    "css": "#login",
                    "text": "登录",
                    "category": "login",
                    "targetUrl": "",
                }],
            },
            {"url": url, "captcha": False, "dialogs": [], "hover": [], "clicks": [], "risks": []},
        ],
        facts=[
            {"title": "列表", "interactive": []},
            {"title": "登录页", "url": url, "interactive": [{"css": "#user", "text": "账号"}]},
        ],
    )
    requested = []

    def authorize_and_run(action, execute):
        requested.append(action)
        assert [op for op, _ in client.ops if op == "cdp.click"] == []
        execute()
        assert [op for op, _ in client.ops if op == "cdp.click"] == ["cdp.click"]
        assert client.ops[-1] == (
            "cdp.click",
            {"tabId": 88, "selector": "#login", "timeoutMs": 15000},
        )
        return {"authorized": True, "status": "succeeded"}

    facts = probe_page(
        url,
        client=client,
        explore=True,
        action_runner=authorize_and_run,
    )
    assert facts["ok"] is True, facts
    exploration = facts["exploration"]
    assert len(requested) == 1
    assert requested[0]["category"] == "login"
    assert requested[0]["action_id"].startswith("risk-")
    assert exploration["click_count"] == 1
    assert exploration["steps"][0]["status"] == "succeeded"
    assert exploration["steps"][0]["action_id"] == requested[0]["action_id"]


def test_guided_risk_action_rejection_means_zero_execution() -> None:
    url = "https://demo.test/list"
    client = _ExplorationClient(
        plans=[{
            "url": url,
            "captcha": False,
            "dialogs": [],
            "hover": [],
            "clicks": [],
            "risks": [{
                "css": "#delete",
                "text": "删除",
                "category": "delete",
                "targetUrl": "",
            }],
        }],
        facts=[{"title": "列表", "interactive": []}],
    )
    requested = []
    facts = probe_page(
        url,
        client=client,
        explore=True,
        action_runner=lambda action, execute: requested.append(action) or {"authorized": False},
    )
    assert len(requested) == 1
    assert facts["exploration"]["status"] == "authorization_declined"
    assert facts["exploration"]["steps"][0]["status"] == "denied"
    assert [op for op, _ in client.ops if op.startswith("cdp.")] == []


@pytest.mark.parametrize("kind", ["hover", "click"])
def test_default_policy_allows_exactly_fifty_hover_or_click_actions(kind: str) -> None:
    url = "https://demo.test/list"
    plans = [
        {
            "url": url,
            "captcha": False,
            "dialogs": [],
            "hover": [{
                "css": f"#item-{index}", "text": "项目", "kind": "hover",
            }] if kind == "hover" else [],
            "clicks": [] if kind == "hover" else [{
                "css": f"#item-{index}", "text": "项目", "kind": "expand",
            }],
            "risks": [],
        }
        for index in range(50)
    ]
    plans.append({"url": url, "captcha": False, "dialogs": [], "hover": [], "clicks": []})
    client = _ExplorationClient(
        plans=plans,
        facts=[
            {"title": "列表", "interactive": []},
            *[
                {"title": "列表", "interactive": [{"css": f"#new-{index}", "text": str(index)}]}
                for index in range(50)
            ],
        ],
    )
    exploration = probe_page(url, client=client, explore=True)["exploration"]
    assert exploration[f"{kind}_count"] == 50
    assert [op for op, _ in client.ops].count(f"cdp.{kind}") == 50


def test_covered_safe_action_closes_overlay_and_retries_without_no_progress_exit() -> None:
    url = "https://demo.test/list"
    close = {"css": "#close", "text": "×", "kind": "close", "category": "safe"}
    daily = {"css": "#daily", "text": "日K", "kind": "expand", "category": "safe"}
    client = _ExplorationClient(
        plans=[
            {"url": url, "captcha": False, "dialogs": [], "hover": [], "clicks": [daily]},
            {"url": url, "captcha": False, "dialogs": [], "hover": [], "clicks": [close, daily]},
            {"url": url, "captcha": False, "dialogs": [], "hover": [], "clicks": [daily]},
            {"url": url, "captcha": False, "dialogs": [], "hover": [], "clicks": []},
        ],
        facts=[
            {"title": "列表", "interactive": []},
            {"title": "列表", "interactive": []},
            {"title": "列表", "interactive": [{"css": "#daily", "text": "日K"}]},
        ],
        covered_once="#daily",
    )
    events = []
    exploration = probe_page(
        url, client=client, explore=True, on_step=events.append,
    )["exploration"]
    assert [args["selector"] for op, args in client.ops if op == "cdp.click"] == [
        "#daily", "#close", "#daily",
    ]
    assert exploration["status"] == "completed"
    assert exploration["click_count"] == 2
    assert [step["status"] for step in exploration["steps"]] == [
        "covered", "succeeded", "succeeded",
    ]
    assert exploration["steps"][0]["error"] == "ELEMENT_COVERED"
    assert [step["text"] for step in exploration["steps"]] == ["日K", "×", "日K"]
    assert len(exploration["paths"]) == 2
    assert [event["status"] for event in events] == ["covered", "succeeded", "succeeded"]


def test_covered_optional_hover_without_close_skips_to_next_path() -> None:
    url = "https://quote.eastmoney.com/"
    covered = {"css": 'a[title="东方财富"]', "text": "东方财富", "kind": "hover"}
    daily = {"css": "#daily", "text": "日K", "kind": "expand", "category": "safe"}
    client = _ExplorationClient(
        plans=[
            {"url": url, "captcha": False, "dialogs": [], "hover": [covered], "clicks": [daily]},
            {"url": url, "captcha": False, "dialogs": [], "hover": [covered], "clicks": [daily]},
            {"url": url, "captcha": False, "dialogs": [], "hover": [covered], "clicks": [daily]},
            {"url": url, "captcha": False, "dialogs": [], "hover": [], "clicks": []},
        ],
        facts=[
            {"title": "行情", "interactive": [{"css": "#base", "text": "行情"}]},
            {"title": "行情", "interactive": [
                {"css": "#base", "text": "行情"}, {"css": "#daily", "text": "日K"},
            ]},
        ],
        covered_once='a[title="东方财富"]',
    )
    exploration = probe_page(url, client=client, explore=True)["exploration"]
    assert exploration["status"] == "completed"
    assert exploration["blockers"] == []
    assert [step["status"] for step in exploration["steps"]] == ["covered", "succeeded"]
    assert [step["text"] for step in exploration["steps"]] == ["东方财富", "日K"]
    assert exploration["hover_count"] == 0
    assert exploration["click_count"] == 1


def test_covered_action_without_other_close_entry_fails_with_action_evidence() -> None:
    url = "https://demo.test/list"
    daily = {"css": "#daily", "text": "日K", "kind": "expand", "category": "safe"}
    client = _ExplorationClient(
        plans=[
            {"url": url, "captcha": False, "dialogs": [], "hover": [], "clicks": [daily]},
            {"url": url, "captcha": False, "dialogs": [], "hover": [], "clicks": [daily]},
        ],
        facts=[{"title": "列表", "interactive": []}],
        covered_once="#daily",
    )
    exploration = probe_page(url, client=client, explore=True)["exploration"]
    assert exploration["status"] == "blocked"
    assert exploration["blockers"] == ["ELEMENT_COVERED"]
    assert exploration["steps"] == [{
        "kind": "click",
        "selector": "#daily",
        "text": "日K",
        "status": "covered",
        "category": "safe",
        "action_id": "",
        "target_url": "",
        "error": "ELEMENT_COVERED",
        "added": [],
    }]


def test_covered_risk_action_closes_overlay_but_requires_fresh_authorization() -> None:
    url = "https://demo.test/list"
    close = {"css": "#close", "text": "关闭", "kind": "close", "category": "safe"}
    login = {
        "css": "#login", "text": "登录", "kind": "click",
        "category": "login", "targetUrl": "",
    }
    def risk_plan(clicks, with_risk=True):
        return {
            "url": url,
            "captcha": False,
            "dialogs": [],
            "hover": [],
            "clicks": clicks,
            "risks": [login] if with_risk else [],
        }

    client = _ExplorationClient(
        plans=[risk_plan([]), risk_plan([close]), risk_plan([]), risk_plan([], False)],
        facts=[
            {"title": "列表", "interactive": []},
            {"title": "列表", "interactive": []},
            {"title": "登录页", "interactive": [{"css": "#user", "text": "账号"}]},
        ],
        covered_once="#login",
    )
    requested = []

    def runner(action, execute):
        requested.append(action)
        try:
            execute()
        except ExtensionChannelError as exc:
            return {"authorized": True, "status": "failed", "error": exc.code}
        return {"authorized": True, "status": "succeeded"}

    exploration = probe_page(
        url, client=client, explore=True, action_runner=runner,
    )["exploration"]
    assert len(requested) == 2
    assert requested[0]["action_id"] != requested[1]["action_id"]
    assert [step["status"] for step in exploration["steps"]] == [
        "covered", "succeeded", "succeeded",
    ]
    assert exploration["status"] == "completed"


def test_interactive_probe_captcha_stops_before_any_hover_or_click() -> None:
    url = "https://demo.test/list"
    client = _ExplorationClient(
        plans=[{
            "url": url,
            "captcha": True,
            "dialogs": [],
            "hover": [{"css": "#more", "text": "更多", "kind": "hover"}],
            "clicks": [{"css": "#daily", "text": "日K", "kind": "expand"}],
        }],
        facts=[{"title": "验证", "interactive": []}],
    )
    facts = probe_page(url, client=client, explore=True)
    assert facts["exploration"]["status"] == "blocked"
    assert facts["exploration"]["blockers"] == ["CAPTCHA_REQUIRED"]
    assert [op for op, _ in client.ops if op.startswith("cdp.")] == []


def test_interactive_probe_unexpected_navigation_stops_after_evidence() -> None:
    url = "https://demo.test/list"
    client = _ExplorationClient(
        plans=[
            {
                "url": url,
                "captcha": False,
                "dialogs": [],
                "hover": [],
                "clicks": [{"css": "#daily", "text": "日K", "kind": "expand"}],
            },
            {
                "url": "https://other.test/redirect",
                "captcha": False,
                "dialogs": [],
                "hover": [],
                "clicks": [],
            },
        ],
        facts=[
            {"title": "列表", "interactive": [{"css": "#daily", "text": "日K"}]},
            {"title": "跳转", "interactive": [{"css": "#other", "text": "其它"}]},
        ],
    )
    facts = probe_page(url, client=client, explore=True)
    assert facts["exploration"]["status"] == "blocked"
    assert facts["exploration"]["blockers"] == ["UNEXPECTED_NAVIGATION"]
    assert len(facts["exploration"]["steps"]) == 1


def test_probe_page_channel_offline_before_create() -> None:
    client = _FakeClient(fail_on="tabs.create")
    facts = probe_page("https://demo.test/list", client=client)
    assert facts["ok"] is False
    assert facts["error"] == "CHANNEL_OFFLINE"
    assert [op for op, _ in client.ops] == ["tabs.create"]
