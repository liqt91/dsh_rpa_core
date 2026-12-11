"""编辑器参数表单的端到端契约（M108）：中文标签 / 表达式模式 / 落盘清理。

对齐影刀参数机制时暴露的问题不是「缺一个开关」，而是**参数的四层里有三层没有接线**：

1. 定义层（manifest 的 `input_schema` + `x-*`）：很完整，甚至比影刀细；
2. 标签层（`gui/i18n.js`）：全仓唯一事实源，但**没有任何 UI 消费者**——
   编辑器把 `label` 写死成键名，于是 324 个字段在界面上是 `postDelayMs` 这种英文；
3. 模式层（`_exprModes`）：运行期认 fx/python，前端却一个入口都没有，
   用户只能手改 JSON；
4. 提交层（`save_node_params` 七道闸）：不收 `_exprModes`，于是手改出来的模式
   在下一次保存时被**原样留下但不再受控**（连清理都没人做）。

本文件的判据全部走**真实 RPC**（`ppx_py` 打桩后直接调 `api.py` 的 handler），不是
纯函数直调——参数表单的 bug 从来不是算错，而是「这条路径没人走」。
"""

from __future__ import annotations

import importlib.util
import json
import sys
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
API = ROOT / "apps" / "editor" / "api" / "api.py"


def _load_api():
    """加载 `apps/editor/api/api.py`：`ppx_py` 打桩（门禁环境没有 ppx 运行时）。"""
    stub = types.ModuleType("ppx_py")

    class BridgeError(Exception):
        def __init__(self, code: str, message: str):
            super().__init__(message)
            self.code = code

    stub.api_method = lambda _name: (lambda fn: fn)
    stub.BridgeError = BridgeError
    sys.modules["ppx_py"] = stub
    # api 目录是多模块包（api.py + scheduler.py），必须给个假父包：
    # 直接以单文件加载会让 `from .scheduler import ...` 报「no known parent package」。
    pkg = types.ModuleType("editor_api_param_form")
    pkg.__path__ = [str(API.parent)]
    sys.modules["editor_api_param_form"] = pkg
    spec = importlib.util.spec_from_file_location("editor_api_param_form.api", API)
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


def _make_flow(api, nodes, inputs=None) -> str:
    """在临时工作区落一份流程，返回相对路径（`_flow_path` 认这种口径）。"""
    rel = "workflows/probe/workflow.json"
    target = api.WORKSPACE / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    document = {
        "schema_version": "1.0",
        "id": "param.form",
        "name": "param form",
        "inputs": inputs or {"who": "世界"},
        "root": {"type": "sequence", "id": "root", "children": nodes},
    }
    target.write_text(
        json.dumps(document, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    # 每次重写都是一份新文件：丢掉 `_flows` 里的旧 SHA，否则保存会被 FLOW_CHANGED 闸
    # 拦下（那道闸本身是对的——它防的是覆盖别人在编辑器外做的修改）。
    api._flows.pop(rel, None)
    return rel


def _log_node(node_id="log1", message="你好") -> dict:
    return {"type": "action", "id": node_id, "command": "data.log", "with": {"message": message}}


def _node(api, rel: str) -> dict:
    path = api.WORKSPACE / rel
    return json.loads(path.read_text(encoding="utf-8"))["root"]["children"][0]


# ---- 标签层 -----------------------------------------------------------------
def test_field_labels_come_from_i18n_not_from_the_key(editor):
    """字段标签必须是中文（来自 `gui/i18n.js`），不是键名。

    `label == key` 是 M108 之前的实际行为：`i18n.js` 里的 fields/commandFields 只有
    生成脚本在读，缺一条标签完全无症状。判据写「等值」而不是「至少有一半是中文」——
    阈值型判据容得下几十个字段裸显示英文键名。
    """
    rel = _make_flow(editor, [_log_node()])
    detail = editor.node_detail(rel, "log1")
    labels = {f["key"]: f["label"] for f in detail["fields"]}
    assert labels["message"] == "日志内容"
    assert labels["level"] == "日志级别"
    assert all(labels[key] != key for key in labels), labels


def test_field_metadata_carries_expression_capability(editor):
    """`fx` / `python` / `mode` / `varWrite` 由 manifest 声明算出，不是前端猜的。"""
    rel = _make_flow(
        editor,
        [
            {"type": "action", "id": "set1", "command": "data.setVar",
             "with": {"varName": "who2", "value": "x"}},
            _log_node(),
        ],
    )
    log_fields = {f["key"]: f for f in editor.node_detail(rel, "log1")["fields"]}
    assert log_fields["message"]["fx"] is True
    assert log_fields["level"]["fx"] is False
    assert log_fields["message"]["mode"] == ""

    setv = {f["key"]: f for f in editor.node_detail(rel, "set1")["fields"]}
    # 「是不是变量写入目标」认 manifest 的 x-var-write，不认命令 id
    assert setv["varName"]["varWrite"] is True
    assert setv["value"]["varWrite"] is False
    assert setv["value"]["fx"] is True


# ---- 模式层 + 提交层 --------------------------------------------------------
def test_save_keeps_mixed_reference_and_runtime_resolves_it(editor):
    """x-fx 字段里的混排引用按**字符串**存下，运行期按声明解析（节点里没有模式状态）。"""
    rel = _make_flow(editor, [_log_node(message="你好{{inputs.who}}")])
    result = editor.save_node_params(
        rel, "log1", {"message": "你好{{inputs.who}}", "level": ""},
    )
    assert result["ok"] is True, result
    node = _node(editor, rel)
    assert node["with"]["message"] == "你好{{inputs.who}}"
    assert "_exprModes" not in node, "变量引用不再是模式：节点里不该留下状态"

    from rpa_core.runtime.resolver import resolve_mixed

    assert resolve_mixed("你好{{inputs.who}}", {"inputs": {"who": "世界"}}) == "你好世界"


def test_legacy_fx_mode_in_file_is_rejected(editor):
    """Py 已进入值模型；旧 `_exprModes` 不再被静默当惰性残留，必须明确报未知字段。"""
    rel = _make_flow(
        editor,
        [
            {
                "type": "action",
                "id": "log1",
                "command": "data.log",
                "with": {"message": "你好{{inputs.who}}", "level": "info"},
                "_exprModes": {"message": "fx"},
            }
        ],
        inputs={"who": "世界"},
    )
    with pytest.raises(Exception) as excinfo:
        editor.node_detail(rel, "log1")
    assert "_exprModes" in str(excinfo.value)


def test_save_removes_empty_mode_map_entirely(editor):
    """全部表达式模式都被撤销 ⇒ 整个 `_exprModes` 键消失（不留 `{}` 噪声）。"""
    rel = _make_flow(
        editor,
        [
            {
                "type": "action",
                "id": "set1",
                "command": "data.setVar",
                "with": {"varName": "v", "varType": "number", "value": "1 + 1"},
            }
        ],
    )
    result = editor.save_node_params(
        rel, "set1", {"varName": "v", "varType": "number", "value": ""},
        expr_modes={"value": "python"},
    )
    assert result["ok"] is True, result
    assert "_exprModes" not in _node(editor, rel)


def test_save_rejects_mode_not_declared_by_manifest(editor):
    """字段没声明 `x-python` 就不许设 python，而且**一个字都不许写盘**。

    这条挡的是前端 bug 与手改文件：能力由 manifest 决定，界面不该能造出一个
    声明里没有的模式。判据要连带核「文件逐字节未变」——只断言「返回了错误」的话，
    一个先写盘再返回错误的实现照样能过。
    """
    rel = _make_flow(editor, [_log_node()])
    before = (editor.WORKSPACE / rel).read_bytes()
    result = editor.save_node_params(
        rel, "log1", {"message": "你好", "level": "info"},
        expr_modes={"level": "python"},
    )
    assert result["ok"] is False
    assert result["code"] == "INVALID_VALUE"
    assert "x-python" in result["error"]
    assert (editor.WORKSPACE / rel).read_bytes() == before


def test_save_rejects_unknown_mode_value(editor):
    """`js` 这种值运行期会被当普通模式（静默降级）⇒ 提交时就拒。

    `fx` 也在这张拒绝表里：M127 起它不再是模式，前端若还提交 fx，必须当场红——
    静默忽略会让「我明明开了变量模式」变成一句无从查证的话。
    """
    rel = _make_flow(editor, [_log_node()])
    for bad in ("js", "fx"):
        result = editor.save_node_params(
            rel, "log1", {"message": "你好", "level": ""}, expr_modes={"message": bad}
        )
        assert result["ok"] is False and result["code"] == "INVALID_VALUE", result
        assert bad in result["error"]


def test_compile_reports_unknown_reference(editor):
    """引用不存在的变量 ⇒ 保存后的编译结果必须红（而不是等运行期）。

    保存语义仍是「落盘 + 回报编译结果」（与既有类型错误一致），但回报必须是红：
    前端把 `compile.ok === false` 显示出来，用户当场就知道 `{{nope}}` 打错了。
    """
    rel = _make_flow(editor, [_log_node(message="值={{nope}}")])
    result = editor.save_node_params(
        rel, "log1", {"message": "值={{nope}}", "level": ""}
    )
    assert result["ok"] is True, result
    assert result["compile"]["ok"] is False, result["compile"]
    assert "nope" in result["compile"]["error"]


# ---- 变量菜单 ---------------------------------------------------------------
def _scoped_flow(editor, target: str = "", message: str = "x") -> str:
    """一个同时有「前序变量 / 循环 / catch」的流程，用来验菜单的三种作用域。

    ``target`` 指定把 ``message`` 写进哪个节点——只写给目标节点。把 `loop.row` 同时
    写给 catch 里的节点会**正确地**编译红（出了循环体 loop.row 不可见），那会让
    「菜单项能不能编译」的判据测到别的东西上。
    """
    def log(node_id: str) -> dict:
        return _log_node(node_id, message if node_id == target else "x")

    return _make_flow(
        editor,
        [
            {"type": "action", "id": "set1", "command": "data.setVar",
             "with": {"varName": "alpha", "value": "1"}},
            {
                "type": "forEach", "id": "loop1", "items": [1], "item_var": "row",
                "children": [log("logIn")],
            },
            {"type": "try", "id": "try1", "children": [], "catch": [log("logCatch")]},
        ],
    )


def test_variable_menu_uses_compiler_visible_scope(editor):
    """菜单内容 = `visible_scope` 的三组，各自带正确的引用形态。

    循环变量必须是 ``loop.row``：编译器只认这个形态，裸 ``row`` 会报
    `Unsupported reference root`。第一版判据就写错过这一点，所以这里写成**等值**断言。
    """
    rel = _scoped_flow(editor)
    inside_loop = editor.variable_scopes(rel, "logIn")
    refs = {
        group["label"]: [item["ref"] for item in group["items"]]
        for group in inside_loop["groups"]
    }
    assert refs["流程参数"] == ["inputs.who"]
    assert refs["变量"] == ["alpha"]
    assert refs["循环变量"] == ["loop.row", "loop.index"]
    assert "错误变量" not in refs  # 循环体内不在 catch 里，error 不可见

    in_catch = editor.variable_scopes(rel, "logCatch")
    catch_refs = {
        group["label"]: [item["ref"] for item in group["items"]]
        for group in in_catch["groups"]
    }
    assert catch_refs["错误变量"] == ["error"]
    assert "循环变量" not in catch_refs  # 出了循环体 ⇒ loop.row 不再可见


def test_variable_menu_expands_declared_webpage_read_methods(editor):
    rel = _make_flow(editor, [
        {
            "type": "action", "id": "open", "command": "browser.navigate",
            "with": {"browserType": "msedge", "url": "https://a.test/"},
            "output_aliases": {"sessionId": "webpage"},
        },
        {"type": "action", "id": "set", "command": "data.setVar",
         "with": {"varName": "plain", "value": "x"}},
        _log_node("target"),
    ])
    scope = editor.variable_scopes(rel, "target")
    items = next(group["items"] for group in scope["groups"] if group["label"] == "变量")
    webpage = next(item for item in items if item["ref"] == "webpage")
    plain = next(item for item in items if item["ref"] == "plain")
    assert webpage["type"] == "webPage"
    assert [child["ref"] for child in webpage["children"]] == [
        "webpage.get_url()", "webpage.get_title()", "webpage.get_html()", "webpage.get_text()"
    ]
    assert all(
        child["kind"] == "method" and child["returns"] == "string"
        for child in webpage["children"]
    )
    assert not any("reload" in child["ref"] for child in webpage["children"])
    # 字符串变量只展开自己的方法（len:number），不许挂网页对象的方法：
    # 挂上了引用也编译得过，运行期会把会话 ID 当 URL。
    assert [child["ref"] for child in plain.get("children") or []] == ["plain.len()"]
    assert plain["children"][0]["returns"] == "number"


def test_variable_menu_hides_later_and_self_declarations(editor):
    """自身 / 更靠后节点声明的变量不进菜单（编译器也不会放行）。

    只验正例的话，一个「永远返回全流程变量」的实现也能全绿——所以这里要同时验
    「该出现的没出现」与「不该出现的确实不在」。
    """
    rel = _make_flow(
        editor,
        [
            {"type": "action", "id": "set1", "command": "data.setVar",
             "with": {"varName": "early", "value": "1"}},
            {"type": "action", "id": "set2", "command": "data.setVar",
             "with": {"varName": "late", "value": "2"}},
        ],
    )
    at_first = editor.variable_scopes(rel, "set1")
    refs = [item["ref"] for group in at_first["groups"] for item in group["items"]]
    assert "late" not in refs, "后置声明的变量进了菜单"
    assert "early" not in refs, "自身声明的变量进了菜单（读自己写入目标的新值是取不到的）"

    at_second = editor.variable_scopes(rel, "set2")
    refs2 = [item["ref"] for group in at_second["groups"] for item in group["items"]]
    assert "early" in refs2 and "late" not in refs2


def test_every_menu_entry_actually_compiles(editor):
    """菜单给出的**每一条**路径塞进该节点都必须编译通过。

    这是「菜单 ⊆ 编译通过」的端到端兑现点，也是唯一能发现「ref 形态写错」的判据：
    纯字符串比对口径会随实现一起漂，编译器不会。
    """
    rel = _scoped_flow(editor)
    checked = 0
    for node_id in ("logIn", "logCatch"):
        scopes = editor.variable_scopes(rel, node_id)
        for group in scopes["groups"]:
            for item in group["items"]:
                value = "{{" + item["ref"] + "}}"
                rel = _scoped_flow(editor, target=node_id, message=value)
                result = editor.save_node_params(rel, node_id, {"message": value, "level": ""})
                assert result["ok"] is True, (node_id, item, result)
                assert result["compile"]["ok"] is True, (node_id, item, result["compile"])
                checked += 1
    # 流程参数 + 变量 + 循环变量 / 错误变量，两个节点合计至少 5 条
    assert checked >= 5, f"只验证了 {checked} 条菜单项，判据没打中"

# ---- 分组层 / 联动层：声明必须真的到界面上 -----------------------------------
def test_groups_come_from_manifest_and_auto_group_absorbs_the_rest(editor):
    """分组是 manifest 声明的（不是前端硬编码的命令名表）。

    `auto: true` 的组织方式是刻意的：显式列字段的分组**必然**会在新增参数时把它漏进
    「其他」，而「其他」这个标题用户读不出是分组还是警告。所以这里同时钉住两件事：
    分组标签来自声明、且 auto 组真的兜住了没被认领的字段。
    """
    rel = _make_flow(
        editor,
        [{"type": "action", "id": "click1", "command": "browser.click",
          "with": {"selector": "#go"}}],
    )
    detail = editor.node_detail(rel, "click1")
    assert [group["label"] for group in detail["groups"]] == ["常规", "拟人化"]

    grouped = {}
    for field in detail["fields"]:
        grouped.setdefault(field["group"], set()).add(field["key"])
    # auto 组 = 常规：没被「拟人化」认领的字段都在这里，一个不漏
    # `element` 是 ADR 0026 S4 新增的替代定位入口（与 selector 二选一，同留常规组）。
    assert grouped["常规"] == {
        "sessionId", "selector", "element", "timeoutMs", "clickType", "button",
        "modifiers", "clickPosition", "postDelayMs", "offsetX", "offsetY",
    }
    assert grouped["拟人化"] == {
        "injection", "simulateHuman", "hoverMode", "pressDelayMs", "detachAfter",
    }
    assert "其他" not in grouped, "有字段没被任何组认领"


def test_desktop_direct_target_group_reaches_the_param_form(editor):
    """M129 S3：manifest 的「目标窗口」分组必须走到真实参数表单。

    只测 manifest 的 `x-param-groups` 会假绿——那证明不了 RPC 把 group 送到了 UI。
    这里走真 `node_detail`（与字段标签用例同一条路），断言组内字段逐项到齐、
    sessionId 仍留在常规组（两种目标来源并存由 S1 的执行层硬拒，UI 只做呈现）。
    """
    rel = _make_flow(
        editor,
        [{"type": "action", "id": "click1", "command": "desktop.click",
          "with": {"elementId": "e1", "title": "Notepad"}}],
    )
    detail = editor.node_detail(rel, "click1")
    grouped: dict[str, set[str]] = {}
    for field in detail["fields"]:
        grouped.setdefault(field["group"], set()).add(field["key"])
    direct = "目标窗口（免会话直取）"
    assert direct in grouped, f"目标窗口分组没到 UI：{sorted(grouped)}"
    assert grouped[direct] == {
        "title", "className", "classNameRe", "processId", "matchMode", "handle", "backend",
    }
    assert "sessionId" in grouped["常规"], "会话字段被错误并进直取组"


def test_depends_marks_the_cdp_only_fields(editor):
    """`x-depends` 必须到描述符里，且**只标**说明里真的写了「仅某模式生效」的字段。

    判据写成等值集合：少标一个 = 那个参数在 dom 通道下永远白填；多标一个 = 用户明明
    该改的参数被置灰，改不动。两种都比不标更耗信任。
    """
    rel = _make_flow(
        editor,
        [{"type": "action", "id": "click1", "command": "browser.click",
          "with": {"selector": "#go"}}],
    )
    detail = editor.node_detail(rel, "click1")
    depends = {field["key"]: field["depends"] for field in detail["fields"]}
    marked = {key for key, value in depends.items() if value}
    assert marked == {"simulateHuman", "hoverMode", "pressDelayMs", "detachAfter"}, marked
    assert depends["hoverMode"] == [{"key": "injection", "value": "cdp"}]
    assert depends["simulateHuman"] == [{"key": "injection", "value": "dom"}]
    assert depends["selector"] == []


def test_save_accepts_references_and_python_on_non_string_typed_fields(editor):
    """integer / object 等非字符串字段写引用或 python 时，保存阶段跳过字面 JSON 强转。"""
    rel = _make_flow(
        editor,
        [
            {"type": "action", "id": "get1", "command": "data.table.getCell",
             "with": {"table": "default", "row": 1, "column": "姓名", "varName": "cellVal"}},
            {"type": "action", "id": "add1", "command": "data.table.appendRow",
             "with": {"table": "default", "row": {"姓名": "张三"}}},
        ],
        inputs={"who": "李四", "rowNum": 2},
    )

    res_fx = editor.save_node_params(
        rel,
        "get1",
        {"table": "default", "row": "{{inputs.rowNum}}", "column": "姓名"},
    )
    assert res_fx["ok"] is True, res_fx
    assert res_fx["compile"]["ok"] is True, res_fx["compile"]
    root_children = json.loads((editor.WORKSPACE / rel).read_text(encoding="utf-8"))["root"][
        "children"
    ]
    saved_nodes = {n["id"]: n for n in root_children}
    assert saved_nodes["get1"]["with"]["row"] == "{{inputs.rowNum}}"
    assert "_exprModes" not in saved_nodes["get1"]

    # 不是引用就必须是合法整数字面量，不能绕开类型校验
    bad_fx = editor.save_node_params(
        rel,
        "get1",
        {"table": "default", "row": "not_int", "column": "姓名"},
    )
    assert bad_fx["ok"] is False and bad_fx["code"] == "INVALID_VALUE"

    res_py = editor.save_node_params(
        rel,
        "add1",
        {"table": "default", "row": '{"姓名": inputs.who}'},
        expr_modes={"row": "python"},
    )
    assert res_py["ok"] is True, res_py
    assert res_py["compile"]["ok"] is True, res_py["compile"]
    root_children2 = json.loads((editor.WORKSPACE / rel).read_text(encoding="utf-8"))["root"][
        "children"
    ]
    saved_nodes2 = {n["id"]: n for n in root_children2}
    assert saved_nodes2["add1"]["with"]["row"] == '{{py: {"姓名": inputs.who}}}'
    assert "_exprModes" not in saved_nodes2["add1"]
    described = editor.node_detail(rel, "add1")
    field = next(item for item in described["fields"] if item["key"] == "row")
    assert field["mode"] == "python"
    assert field["valueText"] == '{"姓名": inputs.who}'


def test_array_param_takes_a_variable_reference_not_only_a_json_literal(editor):
    """M131 S0：`type: array` 的参数必须能整格引用一个列表变量。

    这是「数据处理集」35 条指令的地基之一。数组参数在保存链上有一条专属的分叉：
    非引用文本要被 `json.loads` 强转成 list（`_coerce`），引用文本则必须**原样落盘**，
    否则用户写 `{{清单}}` 会得到「不是合法 JSON」。分叉的开关是字段的 `fx` 能力，
    而能力只从 `x-editor` 派生 —— 所以这里同时钉住三件事：字段元数据有 fx、
    引用保存成原样、非引用的坏值仍然被拒（负向：不能为了放行引用而放行一切）。
    """
    rel = _make_flow(
        editor,
        [
            {"type": "action", "id": "limit1", "command": "data.limit",
             "with": {"items": [1, 2, 3], "count": 2}},
        ],
        inputs={"清单": [1, 2, 3]},
    )

    field = next(
        item for item in editor.node_detail(rel, "limit1")["fields"] if item["key"] == "items"
    )
    assert field["type"] == "array"
    assert field["fx"] is True

    saved = editor.save_node_params(
        rel, "limit1", {"items": "{{inputs.清单}}", "count": "2"}
    )
    assert saved["ok"] is True, saved
    assert saved["compile"]["ok"] is True, saved["compile"]
    assert _node(editor, rel)["with"]["items"] == "{{inputs.清单}}"

    # 引用之外仍是 JSON 字面量口径：合法就转成 list，非法就拒（不能顺手把校验一起放开）
    literal = editor.save_node_params(rel, "limit1", {"items": "[1, 2]", "count": "1"})
    assert literal["ok"] is True, literal
    assert _node(editor, rel)["with"]["items"] == [1, 2]

    bad = editor.save_node_params(rel, "limit1", {"items": "不是 JSON", "count": "1"})
    assert bad["ok"] is False and bad["code"] == "INVALID_VALUE"


def test_foreach_items_accepts_unquoted_ref_and_exposes_fx(editor):
    """forEach.items 支持不带引号的 {{...}}，详情回显不包多余引号，且带变量入口。"""
    rel = _make_flow(
        editor,
        [{"type": "forEach", "id": "loop1", "items": [], "item_var": "row", "children": []}],
        inputs={"rows": ["a", "b"]},
    )
    detail_before = editor.structural_detail(rel, "loop1")
    fields_before = {f["key"]: f for f in detail_before["fields"]}
    assert fields_before["items"]["fx"] is True

    saved = editor.save_structured_params(
        rel,
        "loop1",
        {"items": "{{inputs.rows}}", "item_var": "row"},
    )
    assert saved["ok"] is True, saved
    assert saved["compile"]["ok"] is True, saved["compile"]

    detail_after = editor.structural_detail(rel, "loop1")
    fields_after = {f["key"]: f for f in detail_after["fields"]}
    assert fields_after["items"]["valueText"] == "{{inputs.rows}}"

    bad = editor.save_structured_params(
        rel,
        "loop1",
        {"items": "not_json_and_not_ref", "item_var": "row"},
    )
    assert bad["ok"] is False and bad["code"] == "INVALID_VALUE"


def test_chinese_loop_variable_survives_save_and_enters_fx_menu(editor):
    """循环变量名走结构表单保存后，必须是子节点可变菜单里真实的 `loop.<中文>`。"""
    rel = _make_flow(
        editor,
        [
            {
                "type": "forEach",
                "id": "loop1",
                "items": [],
                "item_var": "row",
                "children": [_log_node("child1")],
            }
        ],
        inputs={"rows": ["a", "b"]},
    )
    saved = editor.save_structured_params(
        rel, "loop1", {"items": "{{inputs.rows}}", "item_var": "项"}
    )
    assert saved["ok"] is True, saved
    assert saved["compile"]["ok"] is True, saved["compile"]

    doc = json.loads((editor.WORKSPACE / rel).read_text(encoding="utf-8"))
    assert doc["root"]["children"][0]["item_var"] == "项"
    refs = {
        item["ref"]
        for group in editor.variable_scopes(rel, "child1")["groups"]
        for item in group["items"]
    }
    assert "loop.项" in refs, refs

    bad = editor.save_structured_params(
        rel, "loop1", {"items": "{{inputs.rows}}", "item_var": "1项"}
    )
    assert bad["ok"] is False and bad["code"] == "INVALID_VALUE"


def test_var_name_schema_accepts_chinese_in_both_manifest_copies():
    """内核 commands/ 与编辑器 resources/commands/ 的 varName 规则必须同时放宽。"""
    from jsonschema import Draft202012Validator

    copies = [
        ROOT / "commands" / "data" / "setVar.json",
        ROOT / "apps" / "editor" / "api" / "resources" / "commands" / "data" / "setVar.json",
    ]
    for path in copies:
        schema = json.loads(path.read_text(encoding="utf-8"))["input_schema"]["properties"][
            "varName"
        ]
        validator = Draft202012Validator({"type": "string", **schema})
        assert not list(validator.iter_errors("测试变量")), path
        assert list(validator.iter_errors("1测试")), path


def test_for_range_while_break_continue_editor_lifecycle(editor):
    """次数循环 / 条件循环 / break / continue 的插入、编辑保存、校验与 loop.index 菜单完整闭环。"""
    rel = _make_flow(editor, [])
    fr = editor.insert_control_node(rel, "forRange")
    assert fr["ok"] is True, fr
    fr_id = fr["newNodeId"]
    editor.insert_control_node(rel, "while", anchor_id=fr_id, branch="children")
    wh_id = next(c["id"] for c in fr["flow"]["cards"] if c["kind"] == "forRange")
    assert wh_id == fr_id
    doc = json.loads((editor.WORKSPACE / rel).read_text(encoding="utf-8"))
    while_id = doc["root"]["children"][0]["children"][0]["id"]
    br = editor.insert_control_node(rel, "break", anchor_id=while_id, branch="children")
    assert br["ok"] is True, br
    br_id = br["newNodeId"]

    scopes_in_while = editor.variable_scopes(rel, br_id)
    loop_refs = {
        g["label"]: [it["ref"] for it in g["items"]] for g in scopes_in_while["groups"]
    }
    assert "loop.i" in loop_refs["循环变量"] and "loop.index" in loop_refs["循环变量"]

    bad_range = editor.save_structured_params(
        rel, fr_id, {"start": "0", "end": "5", "step": "0", "item_var": "i"}
    )
    assert bad_range["ok"] is False and bad_range["code"] == "INVALID_VALUE"

    good_range = editor.save_structured_params(
        rel, fr_id, {"start": "1", "end": "{{inputs.who}}", "step": "2", "item_var": "idx"}
    )
    assert good_range["ok"] is True, good_range

    good_while = editor.save_structured_params(
        rel,
        while_id,
        {"op": "eq", "left": "{{inputs.who}}", "right": "世界", "max_iterations": "50"},
    )
    assert good_while["ok"] is True, good_while
    assert editor.structural_detail(rel, br_id)["editable"] is False


# ---- 网页对象下拉（sessionId） ----------------------------------------------
# 影刀口径：网页对象是「选择一个之前通过【打开网页】或【获取已打开的网页对象】
# 指令创建的网页对象」，只能选不能手打。这两条走**真实 RPC**：`node_detail` 把
# `enumSource` 交给前端、`list_webpages` 给出候选值。只测 compiler 的话，中间那层
# 「字段不带 enumSource ⇒ 前端永远渲染成文本框」是测不到的。
def test_session_field_advertises_webpage_enum_source(editor):
    rel = _make_flow(
        editor,
        [
            {
                "type": "action",
                "id": "openHome",
                "command": "browser.navigate",
                "with": {"browserType": "chrome", "url": "https://example.com", "action": "goto"},
                "output_aliases": {"sessionId": "webpage"},
            },
            {
                "type": "action",
                "id": "read1",
                "command": "browser.getText",
                "with": {"sessionId": "{{webpage}}", "selector": "body"},
            },
        ],
    )
    fields = {f["key"]: f for f in editor.node_detail(rel, "read1")["fields"]}
    field = fields["sessionId"]
    assert field["enumSource"] == "webpages", field
    assert field["fx"] is False, "网页对象字段还挂着 fx：等于同一格两个入口"


def test_list_webpages_returns_visible_browser_objects_only(editor):
    rel = _make_flow(
        editor,
        [
            {
                "type": "action",
                "id": "openHome",
                "command": "browser.navigate",
                "with": {"browserType": "chrome", "url": "https://example.com", "action": "goto"},
                "output_aliases": {"sessionId": "webpage"},
            },
            # 桌面窗口实例：同名输出，但不是网页对象
            {
                "type": "action",
                "id": "win1",
                "command": "desktop.attachWindow",
                "with": {},
                "output_aliases": {"sessionId": "win"},
            },
            _log_node(),
        ],
    )
    before = editor.list_webpages(rel, "openHome")
    assert before["ok"] is True, before
    assert before["webpages"] == [], "产出点自身不该出现在自己的可选清单里"

    after = editor.list_webpages(rel, "log1")
    assert after["ok"] is True, after
    refs = [item["ref"] for item in after["webpages"]]
    assert refs == ["webpage"], f"混进了非网页对象：{refs}"
    # 来源节点 id 要给界面显示「这个对象是哪一步开的」
    assert after["webpages"][0]["nodeId"] == "openHome", after["webpages"][0]
    assert "openHome" in after["webpages"][0]["label"], after["webpages"][0]


def test_list_webpages_reports_missing_node(editor):
    rel = _make_flow(editor, [_log_node()])
    res = editor.list_webpages(rel, "nope")
    assert res["ok"] is False and res["code"] == "NODE_NOT_FOUND", res
    assert res["webpages"] == []
