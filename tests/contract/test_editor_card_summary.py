"""编辑器卡片摘要的展示契约（对标影刀 CommentRichVisual）。

判据覆盖两层：
1. manifest 层：`x-comment` 模板引用的字段必须真实声明；
2. 接线层：`rpa.openFlow` 下发的卡片必须带 `summaryTokens`，且摘要走中文标签/枚举中文。
只测私有函数会假绿——参数面板历史上就吃过「中文层没有任何 UI 消费者」的亏。
"""

from __future__ import annotations

import importlib.util
import inspect
import json
import sys
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
API = ROOT / "apps" / "editor" / "api" / "api.py"


def _load_api():
    stub = types.ModuleType("ppx_py")

    class BridgeError(Exception):
        def __init__(self, code: str, message: str):
            super().__init__(message)
            self.code = code

    def api_method(name: str):
        """按真实装饰器打标记（只打不打桩）。

        以前这里返回恒等函数，于是「装饰器挂错函数」这类事故在测试里完全隐身——
        真机是 `INVALID_PARAMS: missing a required argument`。
        """

        def decorate(fn):
            fn.__ppx_api_method__ = name
            return fn

        return decorate

    stub.api_method = api_method
    stub.BridgeError = BridgeError
    sys.modules["ppx_py"] = stub
    # api 目录是多模块包（api.py + scheduler.py），必须给个假父包：
    # 直接以单文件加载会让 `from .scheduler import ...` 报「no known parent package」。
    pkg = types.ModuleType("editor_api_card_summary")
    pkg.__path__ = [str(API.parent)]
    sys.modules["editor_api_card_summary"] = pkg
    spec = importlib.util.spec_from_file_location("editor_api_card_summary.api", API)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def editor(tmp_path, monkeypatch):
    api = _load_api()
    monkeypatch.setattr(api, "WORKSPACE", tmp_path)
    monkeypatch.setattr(api, "SANDBOX", tmp_path / "_sandbox")
    api._flows.clear()
    return api


def _make_flow(api, nodes) -> str:
    rel = "workflows/probe/workflow.json"
    target = api.WORKSPACE / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    document = {
        "schema_version": "1.0",
        "id": "card.summary",
        "name": "card summary",
        "inputs": {},
        "root": {"type": "sequence", "id": "root", "children": nodes},
    }
    target.write_text(
        json.dumps(document, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    api._flows.pop(rel, None)
    return rel


def _cards(editor, nodes) -> dict[str, dict]:
    rel = _make_flow(editor, nodes)
    opened = editor.open_flow(rel)
    assert "cards" in opened, opened
    return {card["id"]: card for card in opened["cards"] if card["kind"] == "action"}


def test_all_x_comment_fields_are_declared(editor):
    """`x-comment` 是展示契约：引用不存在字段必须红，不许静默显示 `%field%`。"""
    declared: set[str] = set()
    command_ids: set[str] = set()
    verb_only: set[str] = set()
    for path in sorted((ROOT / "commands").rglob("*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        command_ids.add(data["id"])
        schema = data.get("input_schema") or {}
        if "x-comment" not in schema:
            continue
        template = schema["x-comment"]
        assert isinstance(template, str) and template.strip(), path
        fields = editor._COMMENT_FIELD.findall(template)
        properties = schema.get("properties") or {}
        for field in fields:
            assert field in properties, (path, field, "模板引用了未声明字段")
        # 「激活窗口」「获取当前时间」这类命令没有参数可摊，纯动词模板是合法形态。
        if not fields:
            verb_only.add(data["id"])
        declared.add(data["id"])

    # 所有真实指令都必须有自然语言摘要，不能靠「参数名=参数值」的兼容回退凑展示。
    assert declared == command_ids, f"缺少 x-comment：{sorted(command_ids - declared)}"
    # 纯动词模板也得真的存在，别让「模板只是非空串」成为空过判据。
    assert {"desktop.activateWindow", "data.datetimeNow"} <= verb_only, verb_only


def test_declared_template_renders_natural_summary_with_tokens(editor):
    cards = _cards(
        editor,
        [
            {
                "type": "action",
                "id": "nav1",
                "command": "browser.navigate",
                "with": {"browserType": "chrome", "action": "goto", "url": "https://example.com"},
            },
            {
                "type": "action",
                "id": "clk1",
                "command": "browser.click",
                "with": {
                    "selector": "#kw",
                    "clickType": "single",
                    "button": "left",
                    "clickPosition": "center",
                },
            },
        ],
    )
    nav = cards["nav1"]
    assert nav["summary"] == "用Chrome 打开新网址 https://example.com", nav
    assert [t["field"] for t in nav["summaryTokens"] if t["kind"] == "field"] == [
        "browserType",
        "action",
        "url",
    ]

    click = cards["clk1"]
    assert click["summary"] == "左键单击#kw的元素中心", click
    assert [t["field"] for t in click["summaryTokens"] if t["kind"] == "field"] == [
        "button",
        "clickType",
        "selector",
        "clickPosition",
    ]


def test_click_and_screenshot_summaries_read_as_complete_actions(editor):
    cards = _cards(
        editor,
        [
            {
                "type": "action", "id": "desktopClick", "command": "desktop.click",
                "with": {"elementId": "保存按钮"},
            },
            {
                "type": "action", "id": "shotFull", "command": "browser.screenshot",
                "with": {
                    "sessionId": "{{webpage}}", "area": "fullPage",
                    "savePath": "{{inputs.shotPath}}",
                },
            },
            {
                "type": "action", "id": "shotView", "command": "browser.screenshot",
                "with": {
                    "sessionId": "{{webpage}}", "area": "viewport",
                    "savePath": "{{inputs.shotPath}}",
                },
            },
            {
                "type": "action", "id": "shotElement", "command": "browser.screenshot",
                "with": {
                    "sessionId": "{{webpage}}", "area": "element", "selector": "#logo",
                    "savePath": "{{inputs.shotPath}}",
                },
            },
            {
                "type": "action", "id": "desktopShot", "command": "desktop.screenshot",
                "with": {"elementId": "主窗口", "savePath": "shot.png"},
            },
        ],
    )
    assert cards["desktopClick"]["summary"] == "左键单击保存按钮的元素中心"
    assert cards["shotFull"]["summary"] == (
        "截取webpage的完整网页，保存到inputs.shotPath"
    )
    assert cards["shotView"]["summary"] == (
        "截取webpage的当前可见区，保存到inputs.shotPath"
    )
    assert cards["shotElement"]["summary"] == (
        "截取webpage的指定元素#logo，保存到inputs.shotPath"
    )
    assert cards["desktopShot"]["summary"] == "截取主窗口，保存到shot.png"


def test_control_flow_summaries_use_chinese_instead_of_program_syntax(editor):
    rel = _make_flow(
        editor,
        [
            {
                "type": "if", "id": "if1",
                "condition": {"left": "{{searchProbe}}", "op": "truthy"},
                "then": [], "else": [],
            },
            {
                "type": "forEach", "id": "each1", "items": "{{inputs.rows}}",
                "item_var": "row", "children": [],
            },
            {
                "type": "forRange", "id": "range1", "start": 0,
                "end": "{{inputs.total}}", "step": 1, "item_var": "batch", "children": [],
            },
            {
                "type": "while", "id": "while1",
                "condition": {"left": "{{inputs.more}}", "op": "truthy"}, "children": [],
            },
        ],
    )
    cards = {card["id"]: card for card in editor.open_flow(rel)["cards"]}
    assert cards["if1"]["summary"] == "searchProbe 为真（非空）"
    assert cards["each1"]["summary"] == "逐项处理inputs.rows，当前项作为row"
    assert cards["range1"]["summary"] == "从0到inputs.total（不含），步长1，当前值作为batch"
    assert cards["while1"]["summary"] == "inputs.more 为真（非空）"


def test_wait_load_summary_names_webpage_without_reference_braces(editor):
    cards = _cards(
        editor,
        [{
            "type": "action", "id": "waitHome", "command": "browser.waitLoad",
            "with": {"sessionId": "{{webpage}}", "timeoutMs": 20000},
        }],
    )
    card = cards["waitHome"]
    assert card["label"] == "等待页面加载"
    assert card["summary"] == "等待网页对象webpage加载完成", card
    token = next(t for t in card["summaryTokens"] if t.get("field") == "sessionId")
    assert token["text"] == "webpage" and token["fullText"] == "webpage", token
    assert token["tag"] == "variable", token


def test_node_comment_is_visible_alongside_action_and_saved_with_params(editor):
    cards = _cards(
        editor,
        [{
            "type": "action", "id": "scan", "command": "browser.executeScript",
            "_comment": "扫描当前已加载帖子并按链接去重",
            "with": {"script": "return [];"},
        }],
    )
    assert cards["scan"]["label"] == "执行JS脚本"
    assert cards["scan"]["comment"] == "扫描当前已加载帖子并按链接去重"
    # 备注不再吞掉动作摘要：用户既能看到「为什么做」，也能看到「做什么」。
    assert cards["scan"]["summary"] == "执行脚本"
    assert cards["scan"]["summaryTokens"] == [
        {"kind": "text", "text": "执行脚本", "fullText": "执行脚本"},
    ]
    detail = editor.node_detail("workflows/probe/workflow.json", "scan")
    assert detail["node"]["_comment"] == cards["scan"]["comment"]
    saved = editor.save_node_params(
        path="workflows/probe/workflow.json", node_id="scan",
        params={
            "script": "return [];", "sessionId": "", "selector": "", "args": "[]",
            "executionWorld": "MAIN", "timeoutMs": "",
        },
        comment="扫描新一批卡片",
    )
    assert saved["ok"] is True, saved
    reopened = editor.open_flow("workflows/probe/workflow.json")
    assert reopened["cards"][0]["comment"] == "扫描新一批卡片"
    assert reopened["cards"][0]["summary"] == "执行脚本"
    saved_node = editor.node_detail("workflows/probe/workflow.json", "scan")["node"]
    assert saved_node["with"]["script"] == "return [];"
    assert "_comment" not in saved_node["with"], "注释不得混进命令参数"
    assert saved_node["_comment"] == "扫描新一批卡片"


def test_long_template_value_is_truncated_but_keeps_full_text(editor):
    long_text = "长" * 80
    cards = _cards(
        editor,
        [
            {
                "type": "action",
                "id": "in1",
                "command": "browser.input",
                "with": {"selector": "#kw", "text": long_text},
            }
        ],
    )
    token = next(
        t for t in cards["in1"]["summaryTokens"] if t.get("field") == "text"
    )
    assert token["text"] == "长" * 49 + "…", token
    assert token["fullText"] == long_text, token
    assert cards["in1"]["summary"] == f"在#kw输入{token['text']}"


def test_element_refs_are_visible_in_template_and_fallback_summaries(editor):
    """ref-only：元素名只在 elementRefs 里；卡片摘要必须把操作对象摆出来。

    这条判据照着 `workflows/xiaohongshu/workflow.json` 的真实形态写：被引用字段
    不进 with_，模板摘要和回退摘要都不能退化成「在输入 …」/「点击：…」。
    """
    cards = _cards(
        editor,
        [
            {
                "type": "action",
                "id": "in1",
                "command": "browser.input",
                "with": {"text": "东方财富"},
                "elementRefs": {"selector": "小红书输入框1"},
            },
            {
                "type": "action",
                "id": "clk1",
                "command": "browser.click",
                "with": {"clickType": "single"},
                "elementRefs": {"selector": "AI搜索框关闭按钮"},
            },
            {
                "type": "action",
                "id": "wait1",
                "command": "browser.waitFor",
                "with": {"state": "visible"},
                "elementRefs": {"selector": "AI搜索框关闭按钮"},
            },
            {
                "type": "action",
                "id": "pos1",
                "command": "browser.getPosition",
                "with": {"timeoutMs": 1000},
                "elementRefs": {"selector": "AI搜索框关闭按钮"},
            },
        ],
    )
    assert cards["in1"]["summary"] == "在小红书输入框1输入东方财富", cards["in1"]
    assert cards["clk1"]["summary"] == "左键单击AI搜索框关闭按钮的元素中心", cards["clk1"]
    assert cards["wait1"]["summary"] == "等待AI搜索框关闭按钮变为可见", cards["wait1"]
    assert cards["pos1"]["summary"] == "读取AI搜索框关闭按钮的位置", cards["pos1"]
    for card_id in ("in1", "clk1", "wait1", "pos1"):
        token = next(
            t for t in cards[card_id]["summaryTokens"] if t.get("field") == "selector"
        )
        assert token["kind"] == "field" and token["text"], (card_id, token)
        assert token["text"] in cards[card_id]["summary"], (card_id, token)
        # ref-only 的 token 类别是「元素引用」，卡片靠它上色
        assert token["tag"] == "element", (card_id, token)

    # ★ 回退路径不能再靠「某条顺手没写模板的元素命令」验证了：元素操作类现在被
    #   `test_element_commands_declare_natural_language_comment` 要求全量声明。
    #   直接喂一个 catalog 里没有的命令，走的就是回退分支——这也更接近它的真实用途：
    #   给「还没写模板的新命令」兜底。
    tokens, summary = editor._summary_tokens(
        "fake.element.command", {"timeoutMs": 1000}, {"selector": "AI搜索框关闭按钮"}
    )
    assert summary.startswith("AI搜索框关闭按钮 "), summary
    assert "1000" in summary, summary
    assert tokens[0]["tag"] == "element", tokens[0]


@pytest.mark.parametrize(
    ("command", "with_", "refs", "expected"),
    [
        ("browser.hover", {"timeoutMs": 1000}, {"selector": "搜索框"}, "悬停在搜索框"),
        (
            "browser.waitFor",
            {"state": "visible"},
            {"selector": "弹窗关闭按钮"},
            "等待弹窗关闭按钮变为可见",
        ),
        ("browser.scroll", {"position": "bottom"}, {"selector": "列表"}, "把列表滚动到底部"),
        ("browser.select", {"value": "A"}, {"selector": "下拉框"}, "在下拉框选择A"),
        ("browser.getText", {"infoType": "text"}, {"selector": "标题"}, "读取标题的可见文本"),
        (
            "browser.screenshot", {"savePath": "shot.png"}, {},
            "截取当前网页的当前可见区，保存到shot.png",
        ),
        (
            "browser.upload",
            {"files": ["a.png"]},
            {"selector": "文件输入框"},
            "把a.png上传到文件输入框",
        ),
        (
            "browser.handleDialog",
            {"action": "accept"},
            {},
            "处理弹窗：确定 / 接受",
        ),
        (
            "desktop.click",
            {"clickType": "single"},
            {"elementId": "确定按钮"},
            "左键单击确定按钮的元素中心",
        ),
        (
            "desktop.click",
            {"clickType": "single"},
            {"elementId": "确定按钮"},
            "左键单击确定按钮的元素中心",
        ),
        (
            "desktop.input",
            {"text": "hello"},
            {"elementId": "用户名输入框"},
            "在用户名输入框输入hello",
        ),
        (
            "desktop.input",
            {"text": "hello"},
            {"elementId": "用户名输入框"},
            "在用户名输入框输入hello",
        ),
        ("desktop.hotkey", {"keys": "Ctrl+C"}, {}, "按下Ctrl+C"),
        ("desktop.activateWindow", {}, {}, "激活窗口"),
        ("desktop.activateWindow", {}, {}, "激活窗口"),
        ("data.setVar", {"varName": "测试变量", "value": 42}, {}, "设 测试变量 = 42"),
        ("data.log", {"message": "未找到弹窗"}, {}, "记录日志：未找到弹窗"),
        ("data.readText", {"workspace": "default", "path": "in.txt"}, {}, "读取文件in.txt"),
        (
            "data.writeText",
            {"workspace": "default", "path": "out.txt", "text": "内容"},
            {},
            "把内容写入文件out.txt",
        ),
        ("data.datetimeNow", {}, {}, "获取当前时间"),
        ("workflow.sleep", {"seconds": 1}, {}, "等待1秒"),
    ],
)
def test_high_frequency_comments_read_naturally(editor, command, with_, refs, expected):
    """高频指令的摘要走真实 openFlow 路径，文案逐条钉死，不靠「差不多」判据。"""
    card = _cards(
        editor,
        [{"type": "action", "id": "p1", "command": command, "with": with_, "elementRefs": refs}],
    )["p1"]
    assert card["summary"] == expected, (command, card)


def test_fallback_summary_uses_field_label_and_enum_label(editor, monkeypatch):
    """没声明 `x-comment` 的旧命令也不能再露出裸键名和枚举原值。"""

    class _Manifest:
        input_schema = {
            "type": "object",
            "properties": {
                "clickType": {
                    "type": "string",
                    "enum": ["single", "double"],
                    "x-enum-labels": {"single": "单击", "double": "双击"},
                }
            },
        }

    monkeypatch.setattr(
        editor, "_catalog_snapshot", lambda: {"fake.cmd": _Manifest()}
    )
    tokens, summary = editor._summary_tokens("fake.cmd", {"clickType": "single"})
    assert summary == "点击方式=单击", summary
    assert "clickType=" not in summary
    field_tokens = [t for t in tokens if t["kind"] == "field"]
    assert len(field_tokens) == 1 and field_tokens[0]["field"] == "clickType"
    assert field_tokens[0]["label"] == "点击方式"


def test_group_rows_carry_empty_summary_tokens(editor):
    rel = _make_flow(
        editor,
        [
            {
                "type": "if",
                "id": "if1",
                "condition": {"left": "{{inputs.x}}", "op": "truthy"},
                "then": [],
                "else": [],
            }
        ],
    )
    opened = editor.open_flow(rel)
    groups = [card for card in opened["cards"] if card["kind"] == "group"]
    assert groups and all(card["summaryTokens"] == [] for card in groups), groups


def test_token_tags_name_where_the_value_comes_from(editor):
    """token 的 `tag` = 「值从哪来」：卡片按它上色（影刀 SpanType 的对应物）。

    五种来源刻意放进同一条流程：任何一处判定次序写反（把元素名当字面量、把混排引用
    当普通文本）都会在同一条断言里暴露。写法上用**全等**比对，不是子集——
    「新增一个类别但没人审」也要在这里停下来看一眼。
    """
    cards = _cards(
        editor,
        [
            {
                "type": "action",
                "id": "in1",
                "command": "browser.input",
                "with": {"text": "{{inputs.kw}}"},
                "elementRefs": {"selector": "搜索框"},
            },
            {
                "type": "action",
                "id": "clk1",
                "command": "browser.click",
                "with": {"selector": "#kw", "button": "left"},
            },
            {
                "type": "action",
                "id": "lg1",
                "command": "data.log",
                "with": {"message": "共 {{inputs.kw}} 条"},
            },
            {
                "type": "action",
                "id": "lg2",
                "command": "data.log",
                "with": {"message": "{{py: len(rows)}}"},
            },
        ],
    )

    def tags(card_id: str) -> dict[str, str]:
        return {
            t["field"]: t["tag"]
            for t in cards[card_id]["summaryTokens"]
            if t["kind"] == "field"
        }

    # 元素引用优先于一切：ref-only 下它的值根本不在 with_ 里，只是个名字。
    assert tags("in1") == {"selector": "element", "text": "variable"}, tags("in1")
    # 同一个命令里「写死的选择器」是字面量，「枚举」走标签——两者要能分开。
    assert tags("clk1") == {
        "selector": "plain",
        "button": "enum",
        "clickType": "enum",
        "clickPosition": "enum",
    }, tags("clk1")
    # 混排与 python 都是「活值」，但一个拼在文本里、一个是整段源码，得分得开。
    assert tags("lg1") == {"message": "expr"}, tags("lg1")
    assert tags("lg2") == {"message": "python"}, tags("lg2")
    # 正文不带 `{{py: }}` 外壳：模式已经在 tag 里，卡片只留源码本身。
    assert [t["text"] for t in cards["lg2"]["summaryTokens"] if t.get("field") == "message"] == [
        "len(rows)"
    ], cards["lg2"]["summaryTokens"]


def test_token_tag_separates_whole_reference_from_mixed(editor):
    """整串引用与「引用 + 文本」是两种来源，判据只看值本身（节点里没有模式状态）。

    前者读作「这一格就是那个变量」，后者读作「拼出来的文本」——卡片配色不同，
    用户扫一眼就知道这一步的值是整块搬来的还是拼的。
    """
    cards = _cards(
        editor,
        [
            {
                "type": "action",
                "id": "whole",
                "command": "data.log",
                "with": {"message": "{{inputs.kw}}"},
            },
            {
                "type": "action",
                "id": "mixed",
                "command": "data.log",
                "with": {"message": "共 {{inputs.kw}} 条"},
            },
        ],
    )

    def tag(card_id: str) -> str:
        return next(
            t for t in cards[card_id]["summaryTokens"] if t.get("field") == "message"
        )["tag"]

    assert tag("whole") == "variable"
    assert tag("mixed") == "expr"
    # 纯文本不能因为「看起来像」被误判：`${x}` 只是字面量
    plain = _cards(
        editor,
        [
            {
                "type": "action",
                "id": "p1",
                "command": "data.log",
                "with": {"message": "共 ${inputs.kw} 条"},
            }
        ],
    )
    token = next(t for t in plain["p1"]["summaryTokens"] if t.get("field") == "message")
    assert token["tag"] == "plain", token


def test_element_commands_declare_natural_language_comment():
    """元素操作类命令必须声明 `x-comment`：这类卡片丢掉操作对象是最贵的损失。

    清单**从 manifest 自己算**，不手抄 id 列表——手抄的清单在新增命令那天就过期了。
    这条不是「把 95 条铺满」（M116-S5 维护者已拍板不批量铺低频命令），而是守住
    「参数里有 elementId/selector」或「resources 声明了 *.element」这一类。
    """
    missing: list[str] = []
    seen_by_domain: dict[str, int] = {}
    for path in sorted((ROOT / "commands").rglob("*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        schema = data.get("input_schema") or {}
        properties = set(schema.get("properties") or {})
        element_op = bool(properties & {"elementId", "selector"}) or any(
            "element" in str(item) for item in (data.get("resources") or [])
        )
        if not element_op:
            continue
        domain = data["id"].split(".")[0]
        seen_by_domain[domain] = seen_by_domain.get(domain, 0) + 1
        if "x-comment" not in schema:
            missing.append(data["id"])
    assert missing == [], f"这些元素操作命令没有卡片摘要模板：{missing}"
    # 防空过：判据口径坏了会让扫描掉到个位数或只剩一个域。
    # 不写死总数（M128 删掉双后端重复 manifest 后总数从 30+ 掉到 29，硬阈值误报），
    # 改按「域覆盖 + 每域至少几条」判——事实从 manifest 现算，删重复面不会误红。
    for domain in ("browser", "desktop"):
        assert seen_by_domain.get(domain, 0) >= 5, (
            f"{domain} 域只扫到 {seen_by_domain.get(domain, 0)} 条元素命令，判定口径可能坏了"
        )


def test_element_command_summaries_read_like_sentences(editor):
    """抽样钉死语序：有模板不等于说人话，「把把」「的在」这类病句要在这里拦住。

    四条覆盖四种句式（读取 / 写入 / 状态变更 / 带坐标的拖动），刻意包含一条
    纯数字插值（拖到 (x,y)）——它最容易因为模板少个括号而拼出「拖到100,200」。
    """
    cards = _cards(
        editor,
        [
            {
                "type": "action",
                "id": "t1",
                "command": "desktop.getText",
                "with": {"elementId": "AI搜索框"},
            },
            {
                "type": "action",
                "id": "v1",
                "command": "browser.setValue",
                "with": {"selector": "#kw", "value": "东方财富"},
            },
            {
                "type": "action",
                "id": "c1",
                "command": "browser.check",
                "with": {"selector": "#agree", "operation": "uncheck"},
            },
            {
                "type": "action",
                "id": "d1",
                "command": "desktop.drag",
                "with": {"elementId": "滑块", "targetX": 100, "targetY": 200},
            },
        ],
    )
    assert cards["t1"]["summary"] == "读取AI搜索框的文本", cards["t1"]["summary"]
    assert cards["v1"]["summary"] == "把东方财富写入#kw", cards["v1"]["summary"]
    # 枚举走 x-enum-labels：卡片上不该出现 uncheck 这种英文原值。
    assert cards["c1"]["summary"] == "取消勾选#agree", cards["c1"]["summary"]
    assert cards["d1"]["summary"] == "把滑块拖到(100,200)", cards["d1"]["summary"]


# ---- 左栏「查看指令」预览 ----------------------------------------------------
# 预览是单击指令后唯一能看到的内容（不是卡片、也不进流程），所以它和摘要一样
# 需要钉住两层：文案渲染走 manifest 默认值，接线走 bootstrap 下发的 commands。


def _overview(api, cid: str) -> dict:
    return api._command_overview(cid, api._catalog_snapshot()[cid], api._display_names())


def test_command_preview_renders_defaults_and_marks_missing_fields(editor):
    """默认值是已知的（左键单击 / 元素中心），预览要把它们读出来；
    真正要用户填的格子才标成【字段名】，与参数面板的标签对齐。"""
    click = _overview(editor, "browser.click")
    assert click["label"] == "点击元素"
    assert click["description"] == "左键单击【操作目标】的元素中心", click["description"]
    # 必填/输出都走中文标签，前端不再拼一次
    assert click["required"] == ["操作目标"], click["required"]
    assert click["outputs"] == ["匹配数量"], click["outputs"]


def test_every_command_preview_is_a_sentence_not_a_template(editor):
    """全量口径从 manifest 现算：不许残留 `%字段%`，也不许整句以占位符开头。

    「没登记」在这里等于「点了没内容」，所以不抽样——新命令那天自己就会被拦住。
    """
    catalog = editor._catalog_snapshot()
    labels = editor._display_names()
    rows = [
        editor._command_overview(cid, catalog[cid], labels) for cid in sorted(catalog)
    ]
    assert len(rows) >= 100, f"只扫到 {len(rows)} 条指令，判定口径可能坏了"
    assert [r["id"] for r in rows if not r["description"].strip()] == []
    assert [r["id"] for r in rows if "%" in r["description"]] == []
    assert [r["id"] for r in rows if r["description"].startswith("【")] == []
    # 字段标签全量中文化：必填项里不该出现生键名（field_label 兜底会回键名）。
    ascii_required = [r["id"] for r in rows if any(x.isascii() for x in r["required"])]
    assert ascii_required == [], ascii_required


def test_bootstrap_ships_preview_fields_to_the_palette(editor, monkeypatch):
    """纯函数绿 ≠ 接线绿：bootstrap 下发的 commands 必须真的带 description。"""
    monkeypatch.setattr(
        editor, "_scheduler_instance", lambda: types.SimpleNamespace(start=lambda: None)
    )
    payload = editor.bootstrap()
    commands = payload["commands"]
    assert len(commands) >= 100, len(commands)
    by_id = {item["id"]: item for item in commands}
    click = by_id["browser.click"]
    assert click["description"] == "左键单击【操作目标】的元素中心", click
    assert click["required"] == ["操作目标"]
    assert click["outputs"] == ["匹配数量"]
    assert set(click) >= {"id", "label", "ns", "description", "required", "outputs"}


def test_bootstrap_flow_labels_use_flow_name(editor, monkeypatch):
    """顶栏下拉显示流程名，不是目录路径。

    画布标题写的是流程自己的 `name`，下拉原来写 `examples/api-usage`——同一个流程
    两套称呼，挑流程时对不上号。有名字用名字，没填才回退目录路径。
    """
    monkeypatch.setattr(
        editor, "_scheduler_instance", lambda: types.SimpleNamespace(start=lambda: None)
    )

    def write(rel, name=None):
        target = editor.WORKSPACE / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        document = {"schema_version": "1.0", "id": "probe", "inputs": {}, "steps": []}
        if name is not None:
            document["name"] = name
        target.write_text(json.dumps(document, ensure_ascii=False), encoding="utf-8")

    write("examples/named/workflow.json", "有名字的流程")
    write("workflows/unnamed/workflow.json")  # 没填 name：必须回退，不能显示空串
    labels = {f["path"]: f["label"] for f in editor.bootstrap()["flows"]}
    assert labels["examples/named/workflow.json"] == "有名字的流程", labels
    assert labels["workflows/unnamed/workflow.json"] == "workflows/unnamed", labels


def test_bootstrap_is_registered_on_its_own_paramless_handler(editor):
    """装饰器必须挂在 `bootstrap` 自己身上，且入口零参数。

    2026-12-10 真机事故：在 `@api_method("rpa.bootstrap")` 与 `def bootstrap` 之间插入
    新函数后，装饰器跟着挂到了 `_command_overview(cid, manifest, labels)`，而 `bootstrap`
    反而没注册。前端 `ppx.call('rpa.bootstrap')` 不带参数 ⇒ 桥层 `signature.bind` 抛
    `INVALID_PARAMS: missing a required argument: 'cid'`，编辑器起手就红。
    私有不带前缀的函数不该是 RPC 入口——一起钉住。
    """
    assert getattr(editor.bootstrap, "__ppx_api_method__", None) == "rpa.bootstrap"
    assert list(inspect.signature(editor.bootstrap).parameters) == []
    private = sorted(
        fn.__name__
        for fn in vars(editor).values()
        if inspect.isfunction(fn)
        and fn.__name__.startswith("_")
        and getattr(fn, "__ppx_api_method__", None)
    )
    assert private == [], f"这些私有函数被注册成了 RPC 入口：{private}"


def test_control_node_parameters_are_clickable_tokens(editor):
    """控制节点的摘要也要能点到参数：纯文本摘要等于「只能看，不能改」。

    token 的 `field` 必须是该节点参数表单里**真有的键**，否则点了落不到控件——
    这条绑定靠 `_structural_fields` 现算，不手抄键名。
    """
    nodes = [
        {
            "type": "if", "id": "gate",
            "condition": {"op": "gte", "left": "{{staleBatches}}", "right": 3},
            "then": [{"type": "break", "id": "b1"}], "else": [],
        },
        {
            "type": "forEach", "id": "each", "items": "{{steps.list.outputs.rows}}",
            "item_var": "row", "children": [],
        },
        {
            "type": "forRange", "id": "times", "start": 0, "end": "{{inputs.total}}",
            "step": 1, "item_var": "i", "children": [],
        },
        {"type": "return", "id": "ret", "value": "{{inputs.result}}"},
    ]
    rel = _make_flow(editor, nodes)
    cards = {card["id"]: card for card in editor.open_flow(rel)["cards"]}

    gate = cards["gate"]
    assert gate["summary"] == "staleBatches 大于等于 3", gate["summary"]
    assert [t["field"] for t in gate["summaryTokens"] if t["kind"] == "field"] == [
        "left", "op", "right",
    ], gate["summaryTokens"]
    # 引用应该一眼看出来是变量，字面量不是。
    assert [t["tag"] for t in gate["summaryTokens"] if t["kind"] == "field"] == [
        "variable", "enum", "plain",
    ], gate["summaryTokens"]

    assert cards["each"]["summary"] == "逐项处理steps.list.outputs.rows，当前项作为row"
    assert cards["times"]["summary"] == "从0到inputs.total（不含），步长1，当前值作为i"
    assert cards["ret"]["summary"] == "inputs.result"

    # 每个 field token 都必须在对应节点的参数表单里有落点。
    for node in nodes:
        keys = {field["key"] for field in editor._structural_fields(node)}
        for token in cards[node["id"]]["summaryTokens"]:
            if token["kind"] != "field":
                continue
            assert token["field"] in keys, (node["id"], token["field"], keys)


def test_empty_condition_says_pending_and_has_nothing_to_click(editor):
    """新插入的 if 左值是空的：说「待设置条件」，不要造一个能点却无内容的参数。"""
    rel = _make_flow(
        editor,
        [{"type": "if", "id": "gate", "condition": {"op": "truthy", "left": ""},
          "then": [], "else": []}],
    )
    gate = {card["id"]: card for card in editor.open_flow(rel)["cards"]}["gate"]
    assert gate["summary"] == "待设置条件"
    assert [t for t in gate["summaryTokens"] if t["kind"] == "field"] == []


def test_long_selector_summary_keeps_the_recognizable_anchor(editor):
    """长定位器的摘要要留「认得出是哪个元素」的那一截。

    2026-12-10 实拍：xhs 流程里六张「点击元素」卡片的摘要都截在
    `xpath:(//*[normalize-space(.)='筛选' and not(.//*[normalize-space(.)='筛…`——
    彼此唯一的区别（筛选 / 最新 / 一天内）正好被切掉，扫流程时六行长得一模一样。
    """
    xpath = (
        "xpath:(//*[normalize-space(.)='筛选' and not(.//*[normalize-space(.)='筛选'])])[1]"
    )
    assert editor._brief(xpath, 50) == "文本「筛选」"

    # 压缩只改展示：原文必须还在 fullText 里（卡片 tooltip 与参数面板都靠它）
    tokens, _ = editor._summary_tokens("browser.click", {"selector": xpath})
    token = next(t for t in tokens if t.get("field") == "selector")
    assert token["text"] == "文本「筛选」", token
    assert token["fullText"] == xpath, token


def test_css_chain_and_candidates_are_shortened_without_losing_count(editor):
    """CSS 后代链留末级；一个字段的多候选留第一个 + 剩余数量。"""
    chain = (
        "div.main-content > div.ai-feeds-page > div.search-layout-wrapper "
        "> div.search-layout > div.search-layout__top > div.filter"
    )
    assert editor._brief(chain, 50) == "div.filter"
    candidates = (
        '.note-detail-mask #detail-title, [role="dialog"] #detail-title, '
        "#note-container #detail-title"
    )
    assert editor._brief(candidates, 50) == "#detail-title +2"


def test_selector_candidate_split_ignores_commas_inside_functions(editor):
    """`contains(text(),'确定')` 里的逗号不是「多候选」分隔符。

    按逗号直接切会把函数参数当成第二个候选，字面量提取失配后一路退到属性锚点，
    摘要显示成 `文本「x」`（@class 的值）——指向的是一个完全无关的短语。
    """
    xpath = "xpath://div[@class='x']/span[contains(text(),'确定')]"
    assert editor._brief(xpath, 50) == "文本「确定」"

def test_list_flows_counts_nodes_from_ast(editor):
    """流程列表主 meta 的节点数从 AST 现算；元素资产数多数为 0，不能冒充流程规模。"""
    _make_flow(editor, [
        {"id": "a", "type": "command", "command": "browser.navigate", "with": {}},
        {"id": "page", "type": "if", "children": [],
         "then": [{"id": "b", "type": "command", "command": "browser.click", "with": {}}]},
    ])
    flows = {item["id"]: item for item in editor.list_flows()["flows"]}
    assert flows["probe"]["nodeCount"] == 4  # root + a + if + then 里的 b
    assert flows["probe"]["elementCount"] == 0
