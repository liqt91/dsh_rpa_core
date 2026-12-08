"""引用语法 ``{{…}}`` 的编译期硬约束（M127）。

语法从 ``${…}`` 换到 ``{{…}}``，理由是「只有插入器会写出这个形态」：手打的 ``${x}``
（shell、JS 模板串）与 ``a[title]``（CSS 属性选择器）都必须是纯文本。但换了语法不设
约束，只是把「写了不生效」从 ``${}`` 搬到 ``{{}}``——所以编译期必须有这几条闸：

1. **整串引用**任何字段都能写（它是「保留原类型」的唯一形态）；
2. **混排**只在命令声明了 ``x-fx`` 的字段成立，其它字段直接报编译错——过去这里是
   静默按字面量，用户在 ``url`` 里拼一句查询参数，编得过、跑起来发出去的是字面量；
3. ``{{`` 出现却拼不出合法路径（漏了 ``}}``、名字数字开头）时报「写法不对」。

★ 用例里的命令与字段**从 catalog 现算**，不写死 ``browser.navigate.url`` 之类：manifest
调整一次就会让写死的用例变红——或者更糟，静默测了个已经不存在的字段（假绿）。
"""

from __future__ import annotations

import pytest

from rpa_core.catalog import load_catalog
from rpa_core.compiler.compiler import (
    WorkflowCompileError,
    WorkflowCompiler,
)
from rpa_core.model.editor_caps import declared_capabilities
from rpa_core.model.workflow import Workflow

CAPS = "commands"
# 这些字段的「写法」另有语义，混排报错会来自别的分支，拿来测「普通字段的混排闸」会测到
# 另一件事：`varName` 是变量声明位、`elementId` 是元素引用位（ref-only）、`sessionId`
# 是对象型参数（只能填网页对象别名，见 manifest 的 `x-enum-source`）。
_NOT_PLAIN = {"varName", "elementId", "sessionId"}


@pytest.fixture(scope="module")
def catalog():
    return load_catalog(CAPS)


@pytest.fixture(scope="module")
def granted(catalog) -> set[str]:
    out: set[str] = set()
    for manifest in catalog.values():
        out.update(getattr(manifest, "capabilities", ()) or ())
    return out


def _pick(catalog, *, need_fx: bool) -> tuple[str, str]:
    """挑一个「单行字符串、不带枚举」的普通字段：要不要声明 ``x-fx`` 由参数决定。"""
    for name in sorted(catalog):
        schema = dict(catalog[name].input_schema or {})
        properties = dict(schema.get("properties") or {})
        required = set(schema.get("required") or ())
        for key in sorted(properties):
            declared = dict(properties[key] or {})
            if key in _NOT_PLAIN or declared.get("enum"):
                continue
            if declared.get("type", "string") != "string":
                continue
            # 只留「别处没有必填参数」的命令：本判据只填这一个字段，缺别的必填项
            # 会先撞上 Missing required 那条闸，红得跟引用无关。
            if required - {key}:
                continue
            if declared_capabilities(declared)["x-fx"] is need_fx:
                return name, key
    raise AssertionError(
        f"catalog 里找不到「{'声明' if need_fx else '没声明'} x-fx 的单行字符串字段」，"
        "判据无法成立（先确认 x-fx 是否还在 manifest 里）"
    )


def _flow(command: str, values: dict) -> dict:
    return {
        "schema_version": "1.0",
        "id": "refs",
        "name": "refs",
        # `inputs.kw` 是这类流程里唯一「天然可见」的引用：整串与混排都得认得它。
        "inputs": {"kw": "x"},
        "root": {
            "type": "sequence",
            "id": "root",
            "children": [{"type": "action", "id": "a1", "command": command, "with": values}],
        },
    }


def _compile(document: dict, catalog, granted: set[str]) -> None:
    workflow = Workflow.model_validate(document)
    WorkflowCompiler(catalog).compile(workflow, granted)


def test_whole_reference_is_allowed_in_any_field(catalog, granted):
    """整串引用与「能不能混排」无关：它保类型（integer/array/object 靠的就是它）。"""
    command, key = _pick(catalog, need_fx=False)
    _compile(_flow(command, {key: "{{inputs.kw}}"}), catalog, granted)


def test_mixed_reference_rejected_without_x_fx(catalog, granted):
    """内部注入字段仍无表达式入口：控件能力表不能把 flowDir 暴露成可编辑文本。

    这条负例刻意选运行时注入字段，而不是再找一个「普通 string」——影刀式 textbox
    已经默认有 fx/Py；真正需要挡住的是不属于用户参数面的字段。
    """
    document = _flow("data.table.appendRow", {
        "table": "default", "row": {}, "flowDir": "前{{inputs.kw}}后"
    })
    with pytest.raises(WorkflowCompileError) as excinfo:
        _compile(document, catalog, granted)
    message = str(excinfo.value)
    assert "不支持变量与文本混排" in message, message
    assert "flowDir" in message, f"错误里没带字段名：{message}"
    assert "a1" in message, f"错误里没带节点 id：{message}"


def test_mixed_reference_allowed_when_declared(catalog, granted):
    """同一个值放进声明了 ``x-fx`` 的字段就能编过（能力来自声明，不是节点里的模式）。"""
    command, key = _pick(catalog, need_fx=True)
    _compile(_flow(command, {key: "前{{inputs.kw}}后"}), catalog, granted)


def test_dollar_braces_and_css_selectors_stay_literal(catalog, granted):
    """``${x}`` 与 ``a[title]`` 是纯文本——这条是换掉旧语法的**全部理由**。

    ``${…}`` 是用户会手打的形态；``[…]`` 与 CSS 属性选择器撞车，而声明了 ``x-fx``
    的字段里有 21 个就是 ``selector``。两者都必须在普通字段里编得过。
    """
    command, key = _pick(catalog, need_fx=False)
    _compile(_flow(command, {key: "${inputs.kw} 与 div[title]"}), catalog, granted)


def _webpage_method_flow(script: str) -> dict:
    return {
        "id": "method-refs",
        "name": "method-refs",
        "root": {
            "type": "sequence",
            "id": "root",
            "children": [
                {
                    "type": "action",
                    "id": "open",
                    "command": "browser.navigate",
                    "with": {"browserType": "msedge", "url": "https://a.test/"},
                    "output_aliases": {"sessionId": "webpage"},
                },
                {
                    "type": "action",
                    "id": "eval",
                    "command": "browser.executeScript",
                    "with": {"script": script},
                },
            ],
        },
    }


def test_webpage_read_method_is_a_reference_not_a_subfield(catalog, granted):
    """影刀式方法胶囊：整串、混排与 JS 表达式位都合法；根仍按对象可见性校验。"""
    for script in (
        "return {{webpage.get_url()}}",
        "console.log({{webpage.get_title()}})",
        "return '地址：{{webpage.get_url()}}'",
    ):
        _compile(_webpage_method_flow(script), catalog, granted)


def test_webpage_method_is_whitelist_not_arbitrary_python(catalog, granted):
    for script in (
        "return {{webpage.reload()}}",
        "return {{webpage._call('x')}}",
        "return {{webpage.get_url(1)}}",
        "return {{unknown.get_url()}}",
    ):
        with pytest.raises(WorkflowCompileError):
            _compile(_webpage_method_flow(script), catalog, granted)


def test_webpage_method_rename_keeps_call():
    from rpa_core.model.ref_rename import rename_text

    assert rename_text("前{{webpage.get_url()}}后", {"webpage": "page2"}) == (
        "前{{page2.get_url()}}后",
        1,
    )


def test_malformed_reference_is_reported(catalog, granted):
    """``{{`` 出现却拼不出合法路径（漏了 ``}}``、数字开头）⇒ 报「写法不对」，不许当字面量。"""
    command, key = _pick(catalog, need_fx=False)
    for broken in ("{{inputs.kw", "{{1kw}}", "{{}}"):
        with pytest.raises(WorkflowCompileError) as excinfo:
            _compile(_flow(command, {key: broken}), catalog, granted)
        assert "引用写法不对" in str(excinfo.value), (broken, str(excinfo.value))
