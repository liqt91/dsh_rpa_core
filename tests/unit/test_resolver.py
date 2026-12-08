import pytest

from rpa_core.model.workflow import Condition
from rpa_core.runtime.resolver import (
    ReferenceError,
    evaluate,
    resolve,
    resolve_inputs,
    resolve_js,
    resolve_mixed,
)

SCOPES = {
    "inputs": {"user": {"name": "Ada"}, "items": [{"name": "first"}]},
    "steps": {"count": {"outputs": {"value": 3}}},
    "loop": {},
}


def test_resolve_replaces_only_complete_reference_tokens():
    assert resolve("{{inputs.user.name}}", SCOPES) == "Ada"
    # 混排不是「解析失败」，而是字面量：文本里的引用只在 x-fx 字段才求值
    assert resolve("Hello {{inputs.user.name}}", SCOPES) == "Hello {{inputs.user.name}}"
    assert resolve({"name": "{{inputs.user.name}}"}, SCOPES) == {"name": "Ada"}


def test_lookup_fails_fast_on_missing_or_non_mapping_segments():
    with pytest.raises(ReferenceError, match="Unknown reference"):
        resolve("{{inputs.user.missing}}", SCOPES)
    with pytest.raises(ReferenceError, match="Unknown reference"):
        resolve("{{inputs.user.name.first}}", SCOPES)


def test_dollar_braces_are_plain_text():
    """`${…}` 是用户会手打的形态，运行期一律当字面量——引用只认 `{{…}}`。"""
    assert resolve("${inputs.user.name}", SCOPES) == "${inputs.user.name}"
    assert resolve_mixed("${inputs.user.name}", SCOPES) == "${inputs.user.name}"
    assert resolve_mixed("值=${inputs.user.name}", SCOPES) == "值=${inputs.user.name}"


def test_evaluate_uses_resolved_values_without_dynamic_execution():
    assert evaluate(Condition(op="gt", left="{{steps.count.outputs.value}}", right=2), SCOPES)
    assert evaluate(Condition(op="contains", left="Ada Lovelace", right="Ada"), SCOPES)
    assert evaluate(Condition(op="truthy", left="{{inputs.user}}", right=None), SCOPES)


def test_variable_reference_resolves_whole_output():
    """{{web_page1}} → scopes.variables['web_page1']（整个 outputs dict）。"""
    scopes = {
        "variables": {"web_page1": {"sessionId": "s-1", "resourceType": "webPage"}},
        "steps": {},
    }
    assert resolve("{{web_page1}}", scopes) == {
        "sessionId": "s-1",
        "resourceType": "webPage",
    }


def test_variable_reference_resolves_subfield():
    """{{web_page1.sessionId}} → 变量值 dict 的子字段。"""
    scopes = {
        "variables": {"web_page1": {"sessionId": "s-1", "resourceType": "webPage"}},
        "steps": {},
    }
    assert resolve("{{web_page1.sessionId}}", scopes) == "s-1"


def test_variable_missing_field_raises():
    scopes = {"variables": {"web_page1": {"sessionId": "s-1"}}}
    with pytest.raises(ReferenceError, match="Unknown reference"):
        resolve("{{web_page1.missing}}", scopes)


def test_undefined_variable_falls_through_to_scope_lookup_and_fails():
    """未定义的裸变量名最终报 Unknown reference（非 steps/inputs/loop）。"""
    with pytest.raises(ReferenceError, match="Unknown reference"):
        resolve("{{never_declared}}", SCOPES)


def test_variable_takes_precedence_over_equal_rooted_scope_path():
    """变量名与 scope 根同名时优先查 variables。"""
    scopes = {"inputs": {"count": 1}, "variables": {"count": 99}}
    assert resolve("{{count}}", scopes) == 99


MIXED_SCOPES = {
    "inputs": {"keyword": "新闻"},
    "variables": {"webpage1": {"sessionId": "s-1", "url": "https://a.b"}},
}


def test_mixed_interpolates_into_surrounding_text():
    """x-fx 字段里引用可与普通文本混排拼接（普通字段做不到，见上）。"""
    assert resolve_mixed("结果是{{inputs.keyword}}报告", MIXED_SCOPES) == "结果是新闻报告"


def test_mixed_supports_subpath():
    assert resolve_mixed("网址={{webpage1.url}}", MIXED_SCOPES) == "网址=https://a.b"


def test_mixed_whole_variable_renders_as_text():
    """引用整个 dict 时渲染为 JSON 文本，便于拼进字符串。"""
    assert "sessionId" in resolve_mixed("{{webpage1}}", MIXED_SCOPES)


def test_mixed_without_reference_is_untouched():
    assert resolve_mixed("纯文本没有引用", MIXED_SCOPES) == "纯文本没有引用"


def test_mixed_unknown_reference_raises():
    """未定义引用必须报错，不能静默返回字面量。"""
    with pytest.raises(ReferenceError, match="Unknown reference"):
        resolve_mixed("值={{nope}}", MIXED_SCOPES)


def test_mixed_recurses_into_list_and_dict():
    value = {"a": ["x{{inputs.keyword}}", "y"], "b": {"c": "z{{webpage1.sessionId}}"}}
    assert resolve_mixed(value, MIXED_SCOPES) == {"a": ["x新闻", "y"], "b": {"c": "zs-1"}}


def test_mixed_whole_reference_preserves_native_type():
    """整串一个引用保留原 Python 类型（供 integer/boolean/array/object 用），混排再转文本。"""
    scopes = {
        "inputs": {"count": 5, "flag": False},
        "variables": {"items": [1, 2], "webpage1": {"sessionId": "s-1", "url": "https://a.b"}},
    }
    assert resolve_mixed("{{inputs.count}}", scopes) == 5
    assert resolve_mixed("{{inputs.flag}}", scopes) is False
    assert resolve_mixed("{{items}}", scopes) == [1, 2]
    assert resolve_mixed("{{webpage1}}", scopes) == {"sessionId": "s-1", "url": "https://a.b"}
    # 混排或连写多个引用仍是文本拼接
    assert resolve_mixed("计数={{inputs.count}}", scopes) == "计数=5"
    assert resolve_mixed("{{inputs.count}}{{inputs.flag}}", scopes) == "5false"


def test_chinese_identifier_resolves_in_both_forms():
    """中文变量名在整串与混排里都必须工作，含子路径与流程输入。"""
    scopes = {
        "inputs": {"关键词": "新闻"},
        "variables": {"测试变量": {"名称": "值"}},
    }
    assert resolve("{{测试变量.名称}}", scopes) == "值"
    assert resolve("{{inputs.关键词}}", scopes) == "新闻"
    assert resolve_mixed("结果={{测试变量.名称}}", scopes) == "结果=值"


def test_numeric_prefixed_name_is_not_an_identifier():
    """放宽到 Unicode 不等于放宽到任意文本：数字开头仍不是变量名。

    运行期不会因此报错——`{{1变量}}` 只是不匹配引用文法，按字面量原样返回；
    「写了个像引用却拼不对的东西」由编译期报 `Invalid reference syntax`。
    """
    scopes = {"variables": {"1变量": "x"}}
    assert resolve("{{1变量}}", scopes) == "{{1变量}}"
    assert resolve_mixed("值={{1变量}}", scopes) == "值={{1变量}}"


def test_js_reference_is_a_literal_not_bare_text():
    """代码字段里的引用要能被 JavaScript 直接解析；网页对象在本实现里是会话 ID。"""
    scopes = {
        "variables": {
            "webpage": "07be-abc",
            "rows": [{"名称": "中文", "n": 2}],
        }
    }
    assert resolve_js("console.log({{webpage}})", scopes) == 'console.log("07be-abc")'
    assert resolve_js("return {{rows}}", scopes) == 'return [{"名称": "中文", "n": 2}]'
    # 普通混排字段保持原口径，不因为新增代码语义而带引号。
    assert resolve_mixed("值={{webpage}}", scopes) == "值=07be-abc"


def test_resolve_inputs_dispatches_by_declared_capability():
    """混排能力来自命令声明（x-fx），不是节点里的模式：同一份值，两种解析结果。"""
    inputs = {
        "msg": "x{{inputs.keyword}}y",
        "url": "{{inputs.keyword}}",
        "script": "console.log({{inputs.keyword}})",
    }
    assert resolve_inputs(inputs, {"msg"}, MIXED_SCOPES, {"script"}) == {
        "msg": "x新闻y",
        "url": "新闻",
        "script": 'console.log("新闻")',
    }
    assert resolve_inputs(inputs, None, MIXED_SCOPES) == {
        "msg": "x{{inputs.keyword}}y",
        "url": "新闻",
        "script": "console.log({{inputs.keyword}})",
    }


def test_string_length_method_is_a_number_and_needs_a_string():
    """`{{v.len()}}` 是数字派生值（数字参数要靠它），类型不匹配与未知方法都硬失败。"""
    scopes = {"variables": {"title": "小红书", "count": 3}, "webpageAliases": ["page"]}
    assert resolve("{{title.len()}}", scopes) == 3
    assert resolve_inputs({"ms": "{{title.len()}}"}, {"ms"}, scopes) == {"ms": 3}
    with pytest.raises(ReferenceError, match="requires a string"):
        resolve("{{count.len()}}", scopes)
    with pytest.raises(ReferenceError, match="Unknown method reference"):
        resolve("{{title.get_url()}}", scopes)
