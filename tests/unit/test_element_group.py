"""相似元素组资产（ADR 0026 / S2）契约：elementKind=group 的落盘与校验。

- 旧资产（无 elementKind）默认 element，行为不变；
- group 必须 browser + verifyCount≥1（至少命中一个，对标影刀 elementCount > 0），
  不要求 path（S6 只留一条 selector）；
- 组是一条 selector，不是 N 个样本资产。
"""

import pytest

from rpa_core.model.capture import selector_errors, validate_element_document


def _group_document(**overrides):
    doc = {
        "kind": "browser",
        "elementKind": "group",
        "selector": {
            "css": "ul.result-list > li > a",
            "path": [
                {"tag": "ul", "fragment": "ul.result-list", "inCss": True},
                {"tag": "li", "fragment": "li", "inCss": True},
                {"tag": "a", "fragment": "a", "inCss": True},
            ],
        },
        "verifyCount": 10,
        "metadata": {"captureSamples": 2},
    }
    doc.update(overrides)
    return doc


def test_old_document_defaults_to_element_kind():
    el = validate_element_document({"kind": "browser", "selector": {"css": "#q"}})
    assert el.element_kind == "element"
    assert selector_errors(el) == []


def test_valid_group_passes():
    el = validate_element_document(_group_document())
    assert el.element_kind == "group"
    assert selector_errors(el) == []


def test_group_document_roundtrips_element_kind():
    el = validate_element_document(_group_document())
    assert el.document()["elementKind"] == "group"


def test_group_requires_at_least_one_match_like_yingdao():
    """对标影刀：相似元素组命中 1 个也合法（isSuccess = elementCount > 0），0 个才拒。"""
    one = validate_element_document(_group_document(verifyCount=1))
    assert selector_errors(one) == []
    zero = validate_element_document(_group_document(verifyCount=0))
    assert any(e["path"] == "verifyCount" for e in selector_errors(zero))


def test_group_without_path_passes():
    """S6 组文档只留一条 selector（无 path）；校验不得再拿 path 当必填。"""
    from rpa_core.capture_kit.group_selector import group_document

    el = validate_element_document(group_document("ul.result-list > li > a", 10))
    assert selector_errors(el) == []


def test_group_with_path_still_validates_path_shape():
    doc = _group_document()
    doc["selector"]["path"] = [{}]
    el = validate_element_document(doc)
    assert any(e["path"].startswith("selector.path") for e in selector_errors(el))


def test_group_requires_browser():
    doc = _group_document(kind="desktop", selector={"locator": {"backend": "uia"}})
    el = validate_element_document(doc)
    assert any(e["path"] == "elementKind" for e in selector_errors(el))


@pytest.mark.parametrize("bad", ["table", "", 3])
def test_invalid_element_kind_is_rejected(bad):
    with pytest.raises(ValueError):
        validate_element_document(_group_document(elementKind=bad))
