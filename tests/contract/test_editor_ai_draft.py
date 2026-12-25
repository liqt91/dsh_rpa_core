"""PPX 编辑器的 AI 草稿审阅 RPC（S3）：预览 / 原子保存 / 未决拦截。

判据走真实 RPC handler（`ppx_py` 打桩），不读源码猜接线。模型用 FakeModelProvider
注入，真实配置只验证「缺配置时报结构化错误且不回显密钥」。
"""

from __future__ import annotations

import importlib.util
import json
import re
import sys
import time
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
API = ROOT / "apps" / "editor" / "api" / "api.py"
GOAL = "抓取最新帖子的作者、时间和完整正文"

ELEMENTS = ("雪球搜索框", "帖子列表")


def _load_api():
    stub = types.ModuleType("ppx_py")

    class BridgeError(Exception):
        def __init__(self, code: str, message: str):
            super().__init__(message)
            self.code = code

    def api_method(name: str):
        def decorate(fn):
            fn.__ppx_api_method__ = name
            return fn

        return decorate

    stub.api_method = api_method
    stub.BridgeError = BridgeError
    sys.modules["ppx_py"] = stub
    pkg = types.ModuleType("editor_api_ai_draft")
    pkg.__path__ = [str(API.parent)]
    sys.modules["editor_api_ai_draft"] = pkg
    spec = importlib.util.spec_from_file_location("editor_api_ai_draft.api", API)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def valid_document() -> dict:
    return {
        "kind": "workflow_draft",
        "catalog_digest": "",  # 由 fixture 填真实 digest
        "goal_spec": {
            "goal": GOAL,
            "inputs": {"keyword": "AI", "workspace": "run_artifacts"},
            "fields": ["author", "time", "content"],
            "expand_before_extract": True,
            "output_format": "json",
        },
        "acceptance_spec": [
            {"predicate": "latest_selected", "target": "最新讨论选中态"},
            {"predicate": "rows_match_output_schema", "target": "帖子列表"},
        ],
        "element_requests": [
            {"name": "雪球搜索框", "purpose": "输入关键词"},
            {"name": "帖子列表", "purpose": "采集作者、时间和完整正文"},
        ],
        "workflow": {
            "schema_version": "1.0",
            "id": "ai-draft",
            "name": "AI 草稿",
            "inputs": {"keyword": "AI", "workspace": "run_artifacts"},
            "root": {
                "type": "sequence",
                "id": "root",
                "children": [
                    {
                        "type": "action",
                        "id": "open",
                        "command": "browser.navigate",
                        "with": {
                            "browserType": "msedge",
                            "url": "https://demo.test/",
                            "action": "goto",
                            "timeoutMs": 30000,
                            "onTimeout": "error",
                        },
                        "output_aliases": {"sessionId": "webpage"},
                    },
                    {
                        "type": "action",
                        "id": "scrape",
                        "command": "browser.dataScraping",
                        "with": {
                            "sessionId": "{{webpage}}",
                            "rowSelector": "article.post",
                            "colSelectors": ["a.author", "a.time", "div.content"],
                            "maxRows": 20,
                        },
                        "elementRefs": {"selector": "帖子列表"},
                        "output_aliases": {"rows": "postRows"},
                    },
                    {
                        "type": "action",
                        "id": "save",
                        "command": "data.writeJson",
                        "with": {
                            "workspace": "{{inputs.workspace}}",
                            "path": "posts.json",
                            "data": "{{postRows}}",
                        },
                    },
                ],
            },
        },
        "unresolved": [],
    }


@pytest.fixture
def editor(tmp_path, monkeypatch):
    api = _load_api()
    monkeypatch.setattr(api, "WORKSPACE", tmp_path)
    monkeypatch.setattr(api, "SANDBOX", tmp_path / "_sandbox")
    monkeypatch.setattr(api, "_AI_TEST_PROVIDER", None)
    api._flows.clear()
    api._AI_DRAFTS.clear()
    return api


def _make_flow(api, *, with_elements: bool = True) -> str:
    rel = "workflows/probe/workflow.json"
    target = api.WORKSPACE / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    document = {
        "schema_version": "1.0",
        "id": "probe",
        "name": "probe",
        "inputs": {"keyword": "AI", "workspace": "run_artifacts"},
        "root": {"type": "sequence", "id": "root", "children": []},
    }
    target.write_text(
        json.dumps(document, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    if with_elements:
        elements = target.parent / "elements"
        elements.mkdir(exist_ok=True)
        for name in ELEMENTS:
            (elements / f"{name}.json").write_text(
                json.dumps({"kind": "browser", "selector": {"css": "#probe"}}, ensure_ascii=False),
                encoding="utf-8",
            )
    api._flows.pop(rel, None)
    return rel


def _use_fake(editor, document: dict):
    from rpa_core.ai_assist import FakeModelProvider, FakeReply

    editor._AI_TEST_PROVIDER = FakeModelProvider({
        ("create", GOAL): [FakeReply(raw=document)],
    })
    return editor._AI_TEST_PROVIDER


def _preview(editor, rel: str) -> dict:
    document = valid_document()
    document["catalog_digest"] = editor._catalog_snapshot().digest
    _use_fake(editor, document)
    return editor.ai_draft_preview(rel, GOAL, provider="fake")


def test_allowed_commands_are_real_catalog_ids(editor) -> None:
    assert set(editor._AI_ALLOWED_COMMANDS) <= set(editor._catalog_snapshot())


def test_existing_scroll_commands_reach_ai_and_pass_draft_validation(editor) -> None:
    rel = _make_flow(editor)
    document = valid_document()
    document["catalog_digest"] = editor._catalog_snapshot().digest
    document["workflow"]["root"]["children"].insert(1, {
        "type": "action",
        "id": "scroll_more",
        "command": "browser.scroll",
        "with": {"sessionId": "{{webpage}}", "position": "page", "smooth": False},
    })
    provider = _use_fake(editor, document)
    preview = editor.ai_draft_preview(rel, GOAL, provider="fake")
    assert preview["ok"] is True
    package = provider.calls[0].package
    assert {"browser.scroll", "browser.getScrollPosition"} <= set(package.allowed_commands)
    commands = [node["command"] for node in preview["review"]["workflow"]["root"]["children"]]
    assert "browser.scroll" in commands
    assert preview["review"]["status"] == "ready"


def test_preview_returns_review_and_never_echoes_credentials(editor) -> None:
    rel = _make_flow(editor)
    result = _preview(editor, rel)
    assert result["ok"] is True, result
    assert result["review"]["status"] == "ready"
    assert result["review"]["provider"] == "fake"
    assert [change["op"] for change in result["review"]["changes"]] == ["add"] * 3
    assert "api_key" not in json.dumps(result, ensure_ascii=False)
    assert editor._AI_DRAFTS[result["draft_id"]]["sha"]


def test_apply_replaces_root_atomically_and_only_once(editor) -> None:
    rel = _make_flow(editor)
    preview = _preview(editor, rel)
    applied = editor.ai_draft_apply(preview["draft_id"], rel)
    assert applied["ok"] is True, applied
    assert applied["compile"]["ok"] is True
    saved = json.loads((editor.WORKSPACE / rel).read_text(encoding="utf-8"))
    assert [node["id"] for node in saved["root"]["children"]] == ["open", "scrape", "save"]
    assert applied["flow"]["path"] == rel
    again = editor.ai_draft_apply(preview["draft_id"], rel)
    assert again["ok"] is False and again["code"] == "DRAFT_ALREADY_APPLIED"


def test_unresolved_draft_cannot_be_applied_without_writing(editor) -> None:
    rel = _make_flow(editor, with_elements=False)
    preview = _preview(editor, rel)
    assert preview["review"]["status"] == "needs_capture"
    before = (editor.WORKSPACE / rel).read_bytes()
    applied = editor.ai_draft_apply(preview["draft_id"], rel)
    assert applied["ok"] is False and applied["code"] == "DRAFT_UNRESOLVED"
    assert "capture:帖子列表" in applied["unresolved"]
    assert (editor.WORKSPACE / rel).read_bytes() == before


def test_preview_rejects_file_changed_after_review(editor) -> None:
    rel = _make_flow(editor)
    preview = _preview(editor, rel)
    target = editor.WORKSPACE / rel
    target.write_text(target.read_text(encoding="utf-8") + "\n", encoding="utf-8")
    applied = editor.ai_draft_apply(preview["draft_id"], rel)
    assert applied["ok"] is False and applied["code"] == "FLOW_CHANGED"
    assert target.read_text(encoding="utf-8").endswith("\n\n")


def test_missing_provider_config_returns_structured_error(editor, monkeypatch) -> None:
    rel = _make_flow(editor)
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    monkeypatch.delenv("DEEPSEEK_MODEL", raising=False)
    result = editor.ai_draft_preview(
        rel, GOAL, provider="deepseek",
        config_path=str(editor.WORKSPACE / "missing.json"),
    )
    assert result["ok"] is False and result["code"] == "missing_credentials"
    assert "api_key" in result["error"] and "sk-" not in result["error"]


def test_legacy_generate_endpoints_cannot_bypass_probe_authorization(editor) -> None:
    rel = _make_flow(editor)
    preview = editor.ai_draft_preview(rel, "打开 https://demo.test/ 采集", provider="fake")
    assert preview["ok"] is False and preview["code"] == "PROBE_AUTH_REQUIRED"
    ready = _preview(editor, rel)
    follow = editor.ai_draft_message(
        ready["draft_id"], rel, "改为 https://new.test/ 采集", provider="fake",
    )
    assert follow["ok"] is False and follow["code"] == "PROBE_AUTH_REQUIRED"


class _StreamFake:
    """带 stream() 的假 Provider：按脚本发 delta，返回完整 JSON 文本。"""

    def __init__(self, document: dict, chunks: list[str]):
        self.document = document
        self.chunks = chunks
        self.calls = []
        self.decision_calls = []

    def decide(self, state):
        self.decision_calls.append(state)
        context = state.decision_context
        index = len(self.decision_calls)
        if state.validation_failed:
            return {
                "kind": "repair_draft",
                "action_id": f"r{index}",
                "state_version": state.state_version,
                "args": {"validation_errors": context.get("validation_errors", [])},
            }
        notes = context.get("clarifications") or []
        source = notes[-1] if notes else context.get("goal", "")
        match = re.search(r"https?://[^\s，。；、）)\"']+", source)
        url = match.group(0) if match else None
        if url and (not context.get("observations") or state.authorized_probe_url != url):
            return {
                "kind": "probe_page",
                "action_id": f"p{index}",
                "state_version": state.state_version,
                "args": {"url": url},
            }
        return {
            "kind": "generate_draft",
            "action_id": f"g{index}",
            "state_version": state.state_version,
            "args": {"goal": context.get("goal", GOAL)},
        }

    def stream(self, request, on_delta):
        self.calls.append(request)
        text = json.dumps(self.document, ensure_ascii=False)
        for chunk in self.chunks:
            on_delta(chunk)
        return text


def _wait_stream(editor, turn_id: str) -> tuple[dict, str]:
    collected = ""
    deadline = time.time() + 8
    result = None
    while time.time() < deadline:
        result = editor.ai_draft_poll(turn_id, len(collected))
        assert result["ok"] is True, result
        collected += result["delta"]
        if result["done"]:
            return result, collected
        time.sleep(0.01)
    raise AssertionError("流式生成超时未完成")


def test_capture_items_expose_captured_state(editor) -> None:
    rel = _make_flow(editor, with_elements=False)
    blocked = _preview(editor, rel)
    assert blocked["review"]["capture_items"] == [{"name": "帖子列表", "captured": False}]

    # 同一流程补上元素资产后再生成：待捕获项清零。
    elements = (editor.WORKSPACE / rel).parent / "elements"
    elements.mkdir(exist_ok=True)
    for name in ELEMENTS:
        (elements / f"{name}.json").write_text(
            json.dumps({"kind": "browser", "selector": {"css": "#probe"}}, ensure_ascii=False),
            encoding="utf-8",
        )
    ready = _preview(editor, rel)
    assert ready["review"]["capture_items"] == []


def test_streaming_start_poll_emits_deltas_then_review(editor) -> None:
    rel = _make_flow(editor)
    document = valid_document()
    document["catalog_digest"] = editor._catalog_snapshot().digest
    full = json.dumps(document, ensure_ascii=False)
    editor._AI_TEST_PROVIDER = _StreamFake(document, [full[:40], full[40:]])
    started = editor.ai_draft_start(rel, GOAL, provider="fake")
    assert started["ok"] is True, started
    result, collected = _wait_stream(editor, started["turn_id"])
    assert result["review"]["status"] == "ready"
    assert result["draft_id"] == started["draft_id"]
    assert collected == full
    # 增量接口：再取一次不会重复返回旧文本。
    again = editor.ai_draft_poll(started["turn_id"], len(collected))
    assert again["delta"] == "" and again["done"] is True
    assert editor._AI_DRAFTS[started["draft_id"]]["messages"] == []


def test_streaming_followup_reuses_goal_and_accumulates_notes(editor) -> None:
    rel = _make_flow(editor)
    document = valid_document()
    document["catalog_digest"] = editor._catalog_snapshot().digest
    full = json.dumps(document, ensure_ascii=False)
    provider = _StreamFake(document, [full])
    editor._AI_TEST_PROVIDER = provider
    started = editor.ai_draft_start(rel, GOAL, provider="fake")
    _wait_stream(editor, started["turn_id"])
    follow = editor.ai_draft_start(
        rel, "保存到 out.json", provider="fake", draft_id=started["draft_id"],
    )
    assert follow["draft_id"] == started["draft_id"]
    result, _ = _wait_stream(editor, follow["turn_id"])
    assert result["review"]["status"] == "ready"
    assert provider.calls[-1].goal == GOAL
    assert provider.calls[-1].notes == ["保存到 out.json"]
    assert editor._AI_DRAFTS[started["draft_id"]]["messages"] == ["保存到 out.json"]


def test_streaming_rejects_empty_message_and_unknown_stream(editor) -> None:
    rel = _make_flow(editor)
    empty = editor.ai_draft_start(rel, "   ", provider="fake")
    assert empty["ok"] is False and empty["code"] == "EMPTY_MESSAGE"
    missing = editor.ai_draft_poll("no-such-turn", 0)
    assert missing["ok"] is False and missing["code"] == "STREAM_NOT_FOUND"


def test_langgraph_dialog_restores_after_memory_reset(editor) -> None:
    rel = _make_flow(editor)
    document = valid_document()
    document["catalog_digest"] = editor._catalog_snapshot().digest
    full = json.dumps(document, ensure_ascii=False)
    provider = _StreamFake(document, [full])
    editor._AI_TEST_PROVIDER = provider
    started = editor.ai_draft_start(rel, GOAL, provider="fake")
    _wait_stream(editor, started["turn_id"])
    assert editor._ai_dialog_db_path().exists()

    # 模拟窗口重启：内存草稿全丢，后续补充必须从 SQLite 恢复，而不是 DRAFT_NOT_FOUND。
    editor._AI_DRAFTS.clear()
    follow = editor.ai_draft_start(
        rel, "保存到 out.json", provider="fake", draft_id=started["draft_id"],
    )
    assert follow["ok"] is True
    _wait_stream(editor, follow["turn_id"])
    assert provider.calls[-1].notes == ["保存到 out.json"]

    # 应用也走恢复；写盘后 applied 同样持久化，再次清空内存也不能重复应用。
    editor._AI_DRAFTS.clear()
    applied = editor.ai_draft_apply(started["draft_id"], rel)
    assert applied["ok"] is True, applied
    editor._AI_DRAFTS.clear()
    again = editor.ai_draft_apply(started["draft_id"], rel)
    assert again["ok"] is False and again["code"] == "DRAFT_ALREADY_APPLIED"


def test_message_turn_accumulates_notes_and_regenerates_same_draft(editor) -> None:
    rel = _make_flow(editor)
    preview = _preview(editor, rel)
    provider = editor._AI_TEST_PROVIDER
    before = len(provider.calls)
    result = editor.ai_draft_message(
        preview["draft_id"], rel, "保存到 _sandbox/out.json", provider="fake",
    )
    assert result["ok"] is True, result
    assert result["draft_id"] == preview["draft_id"]
    assert result["messages"] == ["保存到 _sandbox/out.json"]
    # 同一草稿就地更新，模型仍拿到原目标 + 全部补充，不丢对话上下文。
    assert len(provider.calls) == before + 1
    last = provider.calls[-1]
    assert last.goal == GOAL
    assert last.notes == ["保存到 _sandbox/out.json"]
    assert result["review"]["status"] == "ready"
    entry = editor._AI_DRAFTS[preview["draft_id"]]
    assert entry["messages"] == ["保存到 _sandbox/out.json"]

    # 第二轮补充继续累积（不覆盖第一轮）。
    editor.ai_draft_message(preview["draft_id"], rel, "最多保留 5 条", provider="fake")
    assert provider.calls[-1].notes == ["保存到 _sandbox/out.json", "最多保留 5 条"]


def test_message_turn_guards_missing_draft_empty_message_and_path(editor) -> None:
    rel = _make_flow(editor)
    preview = _preview(editor, rel)
    missing = editor.ai_draft_message("no-such-draft", rel, "补充", provider="fake")
    assert missing["ok"] is False and missing["code"] == "DRAFT_NOT_FOUND"
    empty = editor.ai_draft_message(preview["draft_id"], rel, "   ", provider="fake")
    assert empty["ok"] is False and empty["code"] == "EMPTY_MESSAGE"
    other = editor.ai_draft_message(
        preview["draft_id"], "workflows/other/workflow.json", "补充", provider="fake",
    )
    assert other["ok"] is False and other["code"] == "DRAFT_PATH_MISMATCH"


def test_revalidate_clears_capture_items_without_calling_model(editor) -> None:
    rel = _make_flow(editor, with_elements=False)
    preview = _preview(editor, rel)
    assert preview["review"]["status"] == "needs_capture"
    provider = editor._AI_TEST_PROVIDER
    before = len(provider.calls)

    # 只捕获了「雪球搜索框」、但草稿实际引用的是「帖子列表」——不应被清掉。
    result = editor.ai_draft_revalidate(preview["draft_id"], rel)
    assert result["ok"] is True
    assert result["review"]["status"] == "needs_capture"
    assert result["cleared"] == []

    elements = (editor.WORKSPACE / rel).parent / "elements"
    elements.mkdir(exist_ok=True)
    (elements / "帖子列表.json").write_text(
        json.dumps({"kind": "browser", "selector": {"css": "#probe"}}, ensure_ascii=False),
        encoding="utf-8",
    )
    result = editor.ai_draft_revalidate(preview["draft_id"], rel)
    assert result["review"]["status"] == "ready"
    assert result["review"]["unresolved"] == []
    assert result["review"]["capture_items"] == []
    assert result["cleared"] == ["capture:帖子列表"]
    # 重校验完全不调模型。
    assert len(provider.calls) == before


def test_revalidate_keeps_non_capture_unresolved(editor) -> None:
    rel = _make_flow(editor, with_elements=False)
    document = valid_document()
    document["catalog_digest"] = editor._catalog_snapshot().digest
    document["unresolved"] = ["clarify:保存路径未明确"]
    _use_fake(editor, document)
    preview = editor.ai_draft_preview(rel, GOAL, provider="fake")
    assert preview["review"]["status"] == "needs_clarification"

    elements = (editor.WORKSPACE / rel).parent / "elements"
    elements.mkdir(exist_ok=True)
    (elements / "帖子列表.json").write_text(
        json.dumps({"kind": "browser", "selector": {"css": "#probe"}}, ensure_ascii=False),
        encoding="utf-8",
    )
    result = editor.ai_draft_revalidate(preview["draft_id"], rel)
    assert result["review"]["status"] == "needs_clarification"
    assert result["review"]["unresolved"] == ["clarify:保存路径未明确"]
    assert result["cleared"] == ["capture:帖子列表"]
    # 业务澄清项没被重校验误清，应用仍应被拦。
    applied = editor.ai_draft_apply(preview["draft_id"], rel)
    assert applied["ok"] is False and applied["code"] == "DRAFT_UNRESOLVED"


def test_start_probes_page_once_and_reuses_facts(editor, monkeypatch) -> None:
    rel = _make_flow(editor)
    document = valid_document()
    document["catalog_digest"] = editor._catalog_snapshot().digest
    editor._AI_TEST_PROVIDER = _StreamFake(document, [json.dumps(document, ensure_ascii=False)])
    calls = []

    def fake_probe(url, **kwargs):
        calls.append(url)
        for stage in ("created", "navigated", "closed"):
            kwargs["on_lifecycle"]({"stage": stage, "status": "succeeded"})
        return {"ok": True, "url": url, "title": "首页", "interactive": []}

    monkeypatch.setattr(editor, "probe_page", fake_probe)
    started = editor.ai_draft_start(rel, "打开 https://demo.test/ 抓标题", provider="fake")
    pending, _ = _wait_stream(editor, started["turn_id"])
    assert pending["authorization"]["kind"] == "page_probe_authorization"
    assert pending["authorization"]["url"] == "https://demo.test/"
    assert calls == []
    assert editor._AI_TEST_PROVIDER.calls == []

    authorized = editor.ai_draft_authorize(started["draft_id"], rel)
    result, _ = _wait_stream(editor, authorized["turn_id"])
    assert result["review"]["status"] == "ready"
    assert calls == ["https://demo.test/"]
    lifecycle = [
        step["detail"] for step in result["steps"] if step["kind"] == "probe_lifecycle"
    ]
    assert lifecycle == ["已创建前台标签页", "已导航到授权页面，开始读取", "探页结束，已关闭标签页"]

    # 后续补充复用首轮探页结果，不重复打开页面。
    follow = editor.ai_draft_start(
        rel, "保存到 out.json", provider="fake", draft_id=started["draft_id"],
    )
    _wait_stream(editor, follow["turn_id"])
    assert calls == ["https://demo.test/"]


@pytest.mark.parametrize("accepted", [True, False])
def test_risk_action_rpc_authorizes_only_matching_action_once(
    editor, monkeypatch, accepted: bool,
) -> None:
    from rpa_core.ai_assist import ActionJournal

    rel = _make_flow(editor)
    document = valid_document()
    document["catalog_digest"] = editor._catalog_snapshot().digest
    editor._AI_TEST_PROVIDER = _StreamFake(document, [json.dumps(document, ensure_ascii=False)])
    effects = []
    policies = []

    def fake_probe(url, **kwargs):
        policies.append(kwargs["policy"])
        action_runner = kwargs["action_runner"]
        outcome = action_runner({
            "action_id": "risk-login-rpc",
            "kind": "click",
            "category": "login",
            "text": "登录",
            "selector": "#login",
            "url": url,
            "target_url": "",
            "path": [],
        }, lambda: effects.append("login"))
        assert outcome["authorized"] is accepted
        return {
            "ok": True,
            "url": url,
            "title": "首页",
            "interactive": [],
            "exploration": {
                "status": "completed" if accepted else "authorization_declined",
                "steps": [],
                "paths": [],
                "hover_count": 0,
                "click_count": int(accepted),
            },
        }

    monkeypatch.setattr(editor, "probe_page", fake_probe)
    started = editor.ai_draft_start(rel, "打开 https://demo.test/ 抓标题", provider="fake")
    pending, _ = _wait_stream(editor, started["turn_id"])
    assert pending["authorization"]["policy"]["hover_limit"] == 50
    authorized = editor.ai_draft_authorize(
        started["draft_id"],
        rel,
        policy={"interaction_level": "guided", "hover_limit": 23, "click_limit": 24},
    )
    turn_id = authorized["turn_id"]
    deadline = time.time() + 8
    while True:
        current = editor.ai_draft_poll(turn_id)
        if current.get("action_authorization"):
            break
        assert not current["done"], current
        assert time.time() < deadline, "风险动作授权卡没有出现"
        time.sleep(0.01)
    action = current["action_authorization"]["action"]
    assert current["waiting"] == "page_action_authorization"
    assert current["done"] is False
    assert effects == []
    wrong = editor.ai_draft_authorize_action(turn_id, "risk-other", True)
    assert wrong["ok"] is False and wrong["code"] == "ACTION_AUTH_NOT_PENDING"
    decided = editor.ai_draft_authorize_action(turn_id, action["action_id"], accepted)
    assert decided["ok"] is True
    result, _ = _wait_stream(editor, turn_id)
    assert result.get("error") is None, result
    assert result["review"]["status"] == "ready"
    assert effects == (["login"] if accepted else [])
    assert policies[0].hover_limit == 23
    assert policies[0].click_limit == 24
    records = ActionJournal(editor._ai_dialog_db_path().with_suffix(".actions.sqlite")).records()
    children = [record for record in records if record.action_id.startswith("r")]
    assert len(children) == int(accepted)
    if accepted:
        assert children[0].status == "succeeded"
        repeated = editor.ai_draft_authorize_action(turn_id, action["action_id"], True)
        assert repeated["ok"] is False and repeated["code"] == "ACTION_AUTH_NOT_PENDING"


def test_two_draft_chats_can_probe_same_url_with_same_model_action_ids(
    editor, monkeypatch,
) -> None:
    rel = _make_flow(editor)
    document = valid_document()
    document["catalog_digest"] = editor._catalog_snapshot().digest
    raw = json.dumps(document, ensure_ascii=False)
    calls = []
    monkeypatch.setattr(
        editor, "probe_page",
        lambda url, **kwargs: calls.append(url) or {
            "ok": True, "url": url, "title": "首页", "interactive": [],
        },
    )
    for _ in range(2):
        # 新对话从相同的模型剧本开始，action_id 与上一对话完全相同。
        editor._AI_TEST_PROVIDER = _StreamFake(document, [raw])
        started = editor.ai_draft_start(rel, "打开 https://demo.test/ 抓标题", provider="fake")
        pending, _ = _wait_stream(editor, started["turn_id"])
        assert pending["authorization"]["kind"] == "page_probe_authorization"
        authorized = editor.ai_draft_authorize(started["draft_id"], rel)
        result, _ = _wait_stream(editor, authorized["turn_id"])
        assert result.get("error") is None
        assert result["review"]["status"] == "ready"
    assert calls == ["https://demo.test/", "https://demo.test/"]


def test_repair_limit_error_includes_actual_validation_details(editor) -> None:
    rel = _make_flow(editor)
    document = valid_document()
    document["catalog_digest"] = editor._catalog_snapshot().digest
    document["workflow"]["root"]["children"][0]["output_aliases"] = {
        "webpage": "sessionId",
    }
    editor._AI_TEST_PROVIDER = _StreamFake(document, ["{}"])
    started = editor.ai_draft_start(rel, GOAL, provider="fake")
    result, _ = _wait_stream(editor, started["turn_id"])
    assert result["error"]["code"] == "REPAIR_LIMIT_EXCEEDED"
    details = result["error"]["details"]
    assert len(details) == 1
    assert "invalid_output_alias" in details[0]
    assert '"sessionId": "webpage"' in details[0]
    assert len(editor._AI_TEST_PROVIDER.calls) == 3


def test_history_lists_and_restores_waiting_points_without_model_or_page_calls(
    editor, monkeypatch,
) -> None:
    rel = _make_flow(editor)
    document = valid_document()
    document["catalog_digest"] = editor._catalog_snapshot().digest
    provider = _StreamFake(document, [json.dumps(document, ensure_ascii=False)])
    editor._AI_TEST_PROVIDER = provider
    ready = editor.ai_draft_start(rel, GOAL, provider="fake")
    ready_result, _ = _wait_stream(editor, ready["turn_id"])
    assert ready_result["review"]["status"] == "ready"
    waiting = editor.ai_draft_start(rel, "打开 https://demo.test/ 抓标题", provider="fake")
    pending, _ = _wait_stream(editor, waiting["turn_id"])
    assert pending["authorization"]["kind"] == "page_probe_authorization"
    page_calls = []
    monkeypatch.setattr(editor, "probe_page", lambda *args, **kwargs: page_calls.append(args))
    decision_count = len(provider.decision_calls)
    model_count = len(provider.calls)

    history = editor.ai_draft_history()
    assert history["ok"] is True
    assert [item["draft_id"] for item in history["drafts"]] == [
        waiting["draft_id"], ready["draft_id"],
    ]
    waiting_item, ready_item = history["drafts"]
    assert waiting_item["status"] == "page_probe_authorization"
    assert waiting_item["resumable"] is True
    assert ready_item["status"] == "draft_review"
    assert ready_item["review_status"] == "ready"
    assert waiting_item["path"] == rel and waiting_item["updated_at"]
    serialized = json.dumps(history, ensure_ascii=False)
    assert "raw_draft" not in serialized and "config_path" not in serialized

    restored_waiting = editor.ai_draft_restore(waiting["draft_id"])
    assert restored_waiting["authorization"]["kind"] == "page_probe_authorization"
    assert restored_waiting["resumable"] is True
    restored_ready = editor.ai_draft_restore(ready["draft_id"])
    assert restored_ready["review"]["status"] == "ready"
    assert len(provider.decision_calls) == decision_count
    assert len(provider.calls) == model_count
    assert page_calls == []

    applied = editor.ai_draft_apply(ready["draft_id"], rel)
    assert applied["ok"] is True
    applied_item = next(
        item for item in editor.ai_draft_history()["drafts"]
        if item["draft_id"] == ready["draft_id"]
    )
    assert applied_item["status"] == "applied"
    assert applied_item["applied"] is True
    assert editor.ai_draft_restore(ready["draft_id"])["applied"] is True


def test_probe_candidates_can_be_confirmed_into_library_without_model(
    editor, monkeypatch,
) -> None:
    rel = _make_flow(editor, with_elements=False)
    document = valid_document()
    document["catalog_digest"] = editor._catalog_snapshot().digest
    document["element_requests"][1]["element_kind"] = "group"
    document["element_requests"][1]["expected_text"] = "雪球搜索框"
    editor._AI_TEST_PROVIDER = _StreamFake(document, [json.dumps(document, ensure_ascii=False)])
    monkeypatch.setattr(
        editor, "probe_page",
        lambda url, **kwargs: {
            "ok": True,
            "url": url,
            "title": "雪球",
            "interactive": [{
                "tag": "input",
                "role": "searchbox",
                "text": "雪球搜索框",
                "css": "input[placeholder=\"雪球搜索框\"]",
                "accessibleName": "雪球搜索框",
                "placeholder": "雪球搜索框",
                "label": "",
                "verifyCount": 1,
            }],
        },
    )
    started = editor.ai_draft_start(rel, "打开 https://demo.test/ 抓标题", provider="fake")
    _wait_stream(editor, started["turn_id"])
    authorized = editor.ai_draft_authorize(started["draft_id"], rel)
    result, _ = _wait_stream(editor, authorized["turn_id"])
    assert result["review"]["status"] == "needs_capture"
    candidates = editor.ai_draft_capture_candidates(started["draft_id"], "雪球搜索框")
    assert candidates["ok"] is True and len(candidates["candidates"]) == 1
    candidate = candidates["candidates"][0]
    assert editor.ai_draft_capture_candidates(started["draft_id"], "帖子列表")["candidates"] == []
    model_calls = len(editor._AI_TEST_PROVIDER.calls)

    used = editor.ai_draft_use_candidate(
        started["draft_id"], rel, "雪球搜索框", candidate["candidate_id"],
    )
    assert used["ok"] is True
    assert used["review"]["status"] == "needs_capture"
    element_path = (editor.WORKSPACE / rel).parent / "elements" / "雪球搜索框.json"
    saved = json.loads(element_path.read_text(encoding="utf-8"))
    assert saved["selector"]["css"] == candidate["css"]
    assert saved["verifyCount"] == 1
    assert saved["metadata"]["accessibleName"] == "雪球搜索框"
    assert len(editor._AI_TEST_PROVIDER.calls) == model_calls
    rejected = editor.ai_draft_use_candidate(
        started["draft_id"], rel, "雪球搜索框", "c0-99",
    )
    assert rejected["ok"] is False and rejected["code"] == "CANDIDATE_NOT_FOUND"


def test_new_url_in_followup_requires_authorization_and_survives_memory_reset(
    editor, monkeypatch,
) -> None:
    rel = _make_flow(editor)
    document = valid_document()
    document["catalog_digest"] = editor._catalog_snapshot().digest
    provider = _StreamFake(document, [json.dumps(document, ensure_ascii=False)])
    editor._AI_TEST_PROVIDER = provider
    started = editor.ai_draft_start(rel, GOAL, provider="fake")
    _wait_stream(editor, started["turn_id"])
    calls = []
    monkeypatch.setattr(
        editor, "probe_page",
        lambda url, **kwargs: calls.append(url) or {
            "ok": True, "url": url, "title": "新页面", "interactive": [],
        },
    )
    follow = editor.ai_draft_start(
        rel, "改为打开 https://new.test/list 再采集", provider="fake",
        draft_id=started["draft_id"],
    )
    pending, _ = _wait_stream(editor, follow["turn_id"])
    assert pending["authorization"]["url"] == "https://new.test/list"
    assert calls == []
    assert len(provider.calls) == 1

    # 授权点也能脱离内存恢复；授权后才允许探页和第二次模型生成。
    editor._AI_DRAFTS.clear()
    authorized = editor.ai_draft_authorize(started["draft_id"], rel)
    result, _ = _wait_stream(editor, authorized["turn_id"])
    assert result["review"]["status"] == "ready"
    assert calls == ["https://new.test/list"]
    assert len(provider.calls) == 2
    assert provider.calls[-1].notes == ["改为打开 https://new.test/list 再采集"]


def test_ai_config_save_masks_secret_and_blank_key_preserves_it(editor, monkeypatch) -> None:
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    saved = editor.ai_config_save(
        "deepseek", "deepseek-flash", "https://api.deepseek.com", api_key="SECRET_GUI_KEY",
    )
    assert saved["ok"] is True
    assert saved["settings"]["deepseek"]["api_key_configured"] is True
    assert "SECRET_GUI_KEY" not in json.dumps(saved, ensure_ascii=False)
    config_path = editor.WORKSPACE / "ai_assist.local.json"
    saved_document = json.loads(config_path.read_text(encoding="utf-8"))
    assert saved_document["deepseek"]["api_key"] == "SECRET_GUI_KEY"

    again = editor.ai_config_save(
        "deepseek", "deepseek-v2", "https://api.deepseek.com/v1", api_key="",
    )
    assert again["settings"]["deepseek"]["model"] == "deepseek-v2"
    saved_document = json.loads(config_path.read_text(encoding="utf-8"))
    assert saved_document["deepseek"]["api_key"] == "SECRET_GUI_KEY"
    public = editor.ai_config_get()
    assert public["settings"]["deepseek"]["api_key_source"] == "file"
    assert "SECRET_GUI_KEY" not in json.dumps(public, ensure_ascii=False)
    assert {item["id"] for item in public["providers"]} >= {
        "openai", "deepseek", "kimi", "qwen", "zhipu", "doubao", "openrouter",
        "gemini", "anthropic", "ollama", "lmstudio",
    }


def test_custom_ai_multiple_entries_require_alias_and_keep_independent_secrets(editor) -> None:
    missing = editor.ai_config_custom_save(
        alias="", model="m1", base_url="https://a.test/v1",
    )
    assert missing["ok"] is False and missing["code"] == "ALIAS_REQUIRED"
    legacy = editor.ai_config_save("custom", "m1", "https://a.test/v1")
    assert legacy["ok"] is False and legacy["code"] == "CUSTOM_PROVIDER_REQUIRED"
    first = editor.ai_config_custom_save(
        alias="内部推理 A", model="model-a", base_url="https://a.test/v1", api_key="SECRET_A",
    )
    second = editor.ai_config_custom_save(
        alias="备用推理 B", model="model-b", base_url="https://b.test/v1", api_key="SECRET_B",
    )
    assert first["ok"] is True and second["ok"] is True
    first_id = first["saved"]
    second_id = second["saved"]
    assert first_id != second_id
    labels = {item["id"]: item["label"] for item in second["providers"]}
    assert labels[first_id] == "内部推理 A"
    assert labels[second_id] == "备用推理 B"
    assert second["settings"][first_id]["alias"] == "内部推理 A"

    duplicate = editor.ai_config_custom_save(
        provider_id=first_id, alias="备用推理 B", model="model-a2",
        base_url="https://a.test/v1",
    )
    assert duplicate["ok"] is False and duplicate["code"] == "ALIAS_DUPLICATE"
    updated = editor.ai_config_custom_save(
        provider_id=first_id, alias="内部推理 A1", model="model-a2",
        base_url="https://a.test/v1", api_key="",
    )
    assert updated["settings"][first_id]["alias"] == "内部推理 A1"
    path = editor._ai_config_path("")
    raw = json.loads(path.read_text(encoding="utf-8"))
    entries = {item["id"]: item for item in raw["custom_providers"]}
    assert entries[first_id]["api_key"] == "SECRET_A"
    assert entries[second_id]["api_key"] == "SECRET_B"
    public_text = json.dumps(updated, ensure_ascii=False)
    assert "SECRET_A" not in public_text and "SECRET_B" not in public_text

    resolved = editor.resolve_provider(first_id, config_path=path, environ={})
    assert resolved.config.model == "model-a2"
    assert resolved.config.api_key.get_secret_value() == "SECRET_A"
    deleted = editor.ai_config_custom_delete(second_id)
    assert deleted["ok"] is True
    assert second_id not in deleted["settings"]
    assert first_id in deleted["settings"]


def test_ai_config_probe_uses_saved_provider_without_echoing_secret(editor, monkeypatch) -> None:
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    editor.ai_config_save("deepseek", "m1", "https://api.deepseek.com", api_key="PROBE_SECRET")
    seen = {}

    def fake_probe(provider):
        seen["model"] = provider.config.model
        return {"ok": True, "model": provider.config.model, "reply": "pong"}

    monkeypatch.setattr(editor, "probe", fake_probe)
    result = editor.ai_config_probe("deepseek")
    assert result == {"ok": True, "provider": "deepseek", "model": "m1", "reply": "pong"}
    assert seen == {"model": "m1"}
    assert "PROBE_SECRET" not in json.dumps(result)


def test_ai_config_rejects_unknown_provider_and_missing_fields(editor) -> None:
    unknown = editor.ai_config_save("not-real", "m", "https://demo.test", api_key="x")
    assert unknown["ok"] is False and unknown["code"] == "unknown_provider"
    missing = editor.ai_config_save("deepseek", "", "https://api.deepseek.com")
    assert missing["ok"] is False and missing["code"] == "MODEL_REQUIRED"


def test_apa_steps_and_capture_wait_are_visible_in_poll(editor) -> None:
    rel = _make_flow(editor, with_elements=False)
    document = valid_document()
    document["catalog_digest"] = editor._catalog_snapshot().digest
    editor._AI_TEST_PROVIDER = _StreamFake(document, [json.dumps(document)])
    started = editor.ai_draft_start(rel, GOAL, provider="fake")
    result, _ = _wait_stream(editor, started["turn_id"])
    assert result["waiting"] == "element_capture"
    assert result["review"]["status"] == "needs_capture"
    steps = result["steps"]
    assert {"decide", "generate_draft", "validate", "capture"} <= {
        item["kind"] for item in steps
    }
    validate = [item for item in steps if item["kind"] == "validate"]
    assert [item["status"] for item in validate] == ["running", "done"]
    assert steps[-1] == {"kind": "capture", "status": "waiting", "detail": ""}


def test_clarify_answer_resumes_same_checkpoint_without_regenerating_early(editor) -> None:
    rel = _make_flow(editor)
    document = valid_document()
    document["catalog_digest"] = editor._catalog_snapshot().digest
    provider = _StreamFake(document, [json.dumps(document)])
    editor._AI_TEST_PROVIDER = provider
    original_decide = provider.decide
    first = [True]

    def decide(state):
        if first[0]:
            first[0] = False
            provider.decision_calls.append(state)
            return {
                "kind": "ask_user",
                "action_id": "q1",
                "state_version": state.state_version,
                "args": {
                    "questions": [{
                        "id": "q-mode",
                        "question": "是否需要网页？",
                        "options": [
                            {"value": "不需要网页", "label": "只记录日志"},
                            {"value": "需要网页", "label": "打开网页"},
                        ],
                    }]
                },
            }
        return original_decide(state)

    provider.decide = decide
    started = editor.ai_draft_start(rel, GOAL, provider="fake")
    waiting, _ = _wait_stream(editor, started["turn_id"])
    assert waiting["waiting"] == "clarify"
    assert waiting["clarification"]["questions"][0]["id"] == "q-mode"
    assert provider.calls == []

    responded = editor.ai_draft_respond(started["draft_id"], rel, "不需要网页")
    result, _ = _wait_stream(editor, responded["turn_id"])
    assert result["review"]["status"] == "ready"
    assert provider.calls[-1].notes == ["不需要网页"]
    assert result["draft_id"] == started["draft_id"]


def test_capture_revalidate_updates_checkpoint_ready_after_memory_reset(editor) -> None:
    rel = _make_flow(editor, with_elements=False)
    document = valid_document()
    document["catalog_digest"] = editor._catalog_snapshot().digest
    provider = _StreamFake(document, [json.dumps(document)])
    editor._AI_TEST_PROVIDER = provider
    started = editor.ai_draft_start(rel, GOAL, provider="fake")
    waiting, _ = _wait_stream(editor, started["turn_id"])
    assert waiting["waiting"] == "element_capture"
    before = len(provider.calls)
    elements = (editor.WORKSPACE / rel).parent / "elements"
    elements.mkdir(exist_ok=True)
    for name in ELEMENTS:
        (elements / f"{name}.json").write_text(
            json.dumps({"kind": "browser", "selector": {"css": "#probe"}}),
            encoding="utf-8",
        )
    revalidated = editor.ai_draft_revalidate(started["draft_id"], rel)
    assert revalidated["review"]["status"] == "ready"
    assert len(provider.calls) == before
    editor._AI_DRAFTS.clear()
    from rpa_core.ai_assist.langgraph_agent import read_exploration_state
    restored = read_exploration_state(editor._ai_dialog_db_path(), started["draft_id"])
    assert restored["agent"]["ready"] is True
    assert restored["review"]["status"] == "ready"
    assert restored["review"]["capture_plan"]
    assert all(item["captured"] for item in restored["review"]["capture_plan"])


def _start_apa_ready(editor, rel: str) -> dict:
    document = valid_document()
    document["catalog_digest"] = editor._catalog_snapshot().digest
    provider = _StreamFake(document, [json.dumps(document)])
    editor._AI_TEST_PROVIDER = provider
    started = editor.ai_draft_start(rel, GOAL, provider="fake")
    result, _ = _wait_stream(editor, started["turn_id"])
    assert result["review"]["status"] == "ready"
    return started


def test_apply_crash_after_file_replace_recovers_without_second_write(
    editor, monkeypatch,
) -> None:
    rel = _make_flow(editor)
    started = _start_apa_ready(editor, rel)
    target = editor.WORKSPACE / rel
    original_replace = editor.os.replace

    class Crash(BaseException):
        pass

    def replace_then_crash(source, destination):
        original_replace(source, destination)
        raise Crash("process died after replace")

    monkeypatch.setattr(editor.os, "replace", replace_then_crash)
    with pytest.raises(Crash):
        editor.ai_draft_apply(started["draft_id"], rel)
    from rpa_core.ai_assist.langgraph_agent import read_exploration_state
    saved = read_exploration_state(editor._ai_dialog_db_path(), started["draft_id"])
    journal = saved["session"]["apply"]
    assert journal["status"] == "started"
    assert saved["agent"]["applied"] is False
    assert editor._sha256(target.read_bytes()) == journal["target_sha"]

    monkeypatch.setattr(editor.os, "replace", original_replace)
    editor._AI_DRAFTS.clear()

    def forbidden_replace(source, destination):
        raise AssertionError("恢复不得再次写文件")

    monkeypatch.setattr(editor.os, "replace", forbidden_replace)
    recovered = editor.ai_draft_apply(started["draft_id"], rel)
    assert recovered["ok"] is True, recovered
    assert recovered["recovered"] is True
    restored = read_exploration_state(editor._ai_dialog_db_path(), started["draft_id"])
    assert restored["agent"]["applied"] is True
    assert restored["session"]["apply"]["status"] == "applied"


def test_apply_crash_before_file_replace_can_retry(editor, monkeypatch) -> None:
    rel = _make_flow(editor)
    started = _start_apa_ready(editor, rel)
    target = editor.WORKSPACE / rel
    before = target.read_bytes()
    original_replace = editor.os.replace

    class Crash(BaseException):
        pass

    def crash_before_replace(source, destination):
        raise Crash("process died before replace")

    monkeypatch.setattr(editor.os, "replace", crash_before_replace)
    with pytest.raises(Crash):
        editor.ai_draft_apply(started["draft_id"], rel)
    assert target.read_bytes() == before
    monkeypatch.setattr(editor.os, "replace", original_replace)
    editor._AI_DRAFTS.clear()
    applied = editor.ai_draft_apply(started["draft_id"], rel)
    assert applied["ok"] is True, applied
    assert applied["recovered"] is False
    assert target.read_bytes() != before


def test_apply_recovery_refuses_later_user_edit(editor, monkeypatch) -> None:
    rel = _make_flow(editor)
    started = _start_apa_ready(editor, rel)
    target = editor.WORKSPACE / rel
    original_replace = editor.os.replace

    class Crash(BaseException):
        pass

    def replace_then_crash(source, destination):
        original_replace(source, destination)
        raise Crash("process died after replace")

    monkeypatch.setattr(editor.os, "replace", replace_then_crash)
    with pytest.raises(Crash):
        editor.ai_draft_apply(started["draft_id"], rel)
    monkeypatch.setattr(editor.os, "replace", original_replace)
    target.write_bytes(target.read_bytes() + b"\n")
    changed = target.read_bytes()
    editor._AI_DRAFTS.clear()
    rejected = editor.ai_draft_apply(started["draft_id"], rel)
    assert rejected["ok"] is False
    assert rejected["code"] == "FLOW_CHANGED"
    assert target.read_bytes() == changed


def test_apa_unresolved_draft_cannot_start_apply_journal(editor) -> None:
    rel = _make_flow(editor, with_elements=False)
    document = valid_document()
    document["catalog_digest"] = editor._catalog_snapshot().digest
    provider = _StreamFake(document, [json.dumps(document)])
    editor._AI_TEST_PROVIDER = provider
    started = editor.ai_draft_start(rel, GOAL, provider="fake")
    waiting, _ = _wait_stream(editor, started["turn_id"])
    assert waiting["waiting"] == "element_capture"
    target = editor.WORKSPACE / rel
    before = target.read_bytes()
    rejected = editor.ai_draft_apply(started["draft_id"], rel)
    assert rejected["ok"] is False
    assert rejected["code"] == "DRAFT_UNRESOLVED"
    assert target.read_bytes() == before
    from rpa_core.ai_assist.langgraph_agent import read_exploration_state
    saved = read_exploration_state(editor._ai_dialog_db_path(), started["draft_id"])
    assert "apply" not in saved["session"]


def test_apply_rejects_draft_changed_after_journal_started(editor, monkeypatch) -> None:
    rel = _make_flow(editor)
    started = _start_apa_ready(editor, rel)
    original_replace = editor.os.replace

    class Crash(BaseException):
        pass

    def replace_then_crash(source, destination):
        original_replace(source, destination)
        raise Crash("process died after replace")

    monkeypatch.setattr(editor.os, "replace", replace_then_crash)
    with pytest.raises(Crash):
        editor.ai_draft_apply(started["draft_id"], rel)
    monkeypatch.setattr(editor.os, "replace", original_replace)
    from rpa_core.ai_assist.langgraph_agent import (
        read_exploration_state,
        update_exploration_state,
    )
    saved = read_exploration_state(editor._ai_dialog_db_path(), started["draft_id"])
    changed_draft = dict(saved["draft"])
    changed_draft["goal_spec"] = {**changed_draft["goal_spec"], "goal": "已被改变的目标"}
    update_exploration_state(
        editor._ai_dialog_db_path(),
        started["draft_id"],
        {"draft": changed_draft},
    )
    editor._AI_DRAFTS.clear()
    rejected = editor.ai_draft_apply(started["draft_id"], rel)
    assert rejected["ok"] is False
    assert rejected["code"] == "APPLY_STALE"
