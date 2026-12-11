"""相似元素组资产（ADR 0026 / S2）契约：elementKind=group 的落盘与校验。

- 旧资产（无 elementKind）默认 element，行为不变；
- group 必须 browser + verifyCount≥2 + 有 path；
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


def test_group_requires_two_or_more_matches():
    el = validate_element_document(_group_document(verifyCount=1))
    assert any(e["path"] == "verifyCount" for e in selector_errors(el))


def test_group_requires_path():
    doc = _group_document()
    del doc["selector"]["path"]
    el = validate_element_document(doc)
    assert any(e["path"] == "selector.path" for e in selector_errors(el))


def test_group_requires_browser():
    doc = _group_document(kind="desktop", selector={"locator": {"backend": "uia"}})
    el = validate_element_document(doc)
    assert any(e["path"] == "elementKind" for e in selector_errors(el))


@pytest.mark.parametrize("bad", ["table", "", 3])
def test_invalid_element_kind_is_rejected(bad):
    with pytest.raises(ValueError):
        validate_element_document(_group_document(elementKind=bad))
