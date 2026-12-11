"""ElementValue（ADR 0026 / S1）契约：形状、越界、fail-closed。

负向验证锚点：
- 删掉任一必填键 → 非法
- 多塞一个键 → 非法（键集封闭）
- index 越界 / 负数 / 非整数 → 非法
- matchedCount 非正 / 非整数 → 非法
- kind 非 browser → 非法
"""

import pytest

from rpa_core.model.element_value import (
    element_target,
    element_value_error,
    is_element_value,
    make_element_value,
    require_element_value,
)


def _valid(**overrides):
    value = {
        "kind": "browser",
        "sessionId": "sess-1",
        "selector": ".result-title",
        "index": 2,
        "matchedCount": 10,
    }
    value.update(overrides)
    return value


def test_valid_value_is_element_value():
    assert is_element_value(_valid())
    assert element_value_error(_valid()) is None


def test_make_element_value_is_self_checking():
    got = make_element_value(
        session_id="sess-1", selector=".t", index=0, matched_count=3
    )
    assert got == {
        "kind": "browser",
        "sessionId": "sess-1",
        "selector": ".t",
        "index": 0,
        "matchedCount": 3,
    }


@pytest.mark.parametrize("missing", ["kind", "sessionId", "selector", "index", "matchedCount"])
def test_missing_required_key_is_rejected(missing):
    value = _valid()
    del value[missing]
    assert not is_element_value(value)
    assert "字段不完整" in element_value_error(value)


def test_extra_key_is_rejected():
    assert not is_element_value(_valid(unexpected=1))


@pytest.mark.parametrize("index", [10, 11, -1, 2.0, True, "2"])
def test_bad_index_is_rejected(index):
    assert not is_element_value(_valid(index=index))


@pytest.mark.parametrize("matched", [0, -1, 2.5, True, "10"])
def test_bad_matched_count_is_rejected(matched):
    assert not is_element_value(_valid(matchedCount=matched))


def test_non_browser_kind_is_rejected():
    assert not is_element_value(_valid(kind="desktop"))
    assert "只支持 browser" in element_value_error(_valid(kind="desktop"))


@pytest.mark.parametrize("field,value", [("sessionId", ""), ("selector", "")])
def test_empty_identity_is_rejected(field, value):
    assert not is_element_value(_valid(**{field: value}))


def test_non_dict_is_rejected():
    assert not is_element_value("{{loop.item}}")
    assert not is_element_value(None)


def test_require_raises_with_same_message():
    with pytest.raises(ValueError, match="越界"):
        require_element_value(_valid(index=99))


def test_element_target_unpacks_selector_index_session():
    assert element_target(_valid()) == (".result-title", 2, "sess-1")


def test_every_rejection_has_explicit_message():
    """fail-closed 的另一半：任何非法值都要给出非空原因，不能返回 None 之外的静默。"""
    for bad in [_valid(index=99), _valid(matchedCount=0), {"kind": "browser"}, "x", None]:
        error = element_value_error(bad)
        assert isinstance(error, str) and error, bad
