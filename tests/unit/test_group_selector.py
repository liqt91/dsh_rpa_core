"""二样本成组（ADR 0026 / S2）契约。

判据：
1. 两个同类兄弟（tag/class 相同、只 nth 不同）→ 公共前缀 + 末级 tag；
2. nth 出现在公共级时剥掉；
3. 差异级 tag 不同 → 不成组；
4. 根级不同 / 空输入 → 不成组；
5. 两条链一致 → 返回该链 css（是否成组由调用方实测命中数把关）。

负向锚点：``_same_level`` 必须纳入 nthOfType——摘掉它，判据 1 会退化成把末级
class 拼进去（组 css 只命中第一个），测试会红。
"""

import pytest

from rpa_core.capture_kit.group_selector import group_css_from_paths, group_document


def entry(tag, *, id=None, classes=None, nth=None, fragment=None):
    return {
        "tag": tag,
        "id": id,
        "classes": classes or [],
        "nthOfType": nth,
        "fragment": fragment or tag,
    }


def test_two_siblings_group_to_common_prefix_plus_tag():
    a = [
        entry("ul", fragment="ul.result-list"),
        entry("li"),
        entry("div", fragment="div.title-wrap"),
        entry("a", classes=["title"], nth=1, fragment="a.title:nth-of-type(1)"),
    ]
    b = [
        entry("ul", fragment="ul.result-list"),
        entry("li"),
        entry("div", fragment="div.title-wrap"),
        entry("a", classes=["title"], nth=2, fragment="a.title:nth-of-type(2)"),
    ]
    assert group_css_from_paths(a, b) == "ul.result-list > li > div.title-wrap > a"


def test_nth_in_common_prefix_is_stripped():
    a = [entry("ul"), entry("li", nth=2, fragment="li:nth-of-type(2)")]
    b = [entry("ul"), entry("li", nth=3, fragment="li:nth-of-type(3)")]
    assert ":nth-of-type" not in group_css_from_paths(a, b)


def test_different_tag_at_divergence_is_not_group():
    assert group_css_from_paths([entry("ul"), entry("a")], [entry("ul"), entry("span")]) is None


def test_different_root_is_not_group():
    assert group_css_from_paths([entry("ul")], [entry("div")]) is None


@pytest.mark.parametrize("a,b", [([], [entry("a")]), ([entry("a")], []), ([], [])])
def test_empty_path_is_not_group(a, b):
    assert group_css_from_paths(a, b) is None


def test_identical_paths_return_that_css_count_check_is_caller_duty():
    path = [entry("ul"), entry("a")]
    assert group_css_from_paths(path, path) == "ul > a"


def test_class_difference_at_divergence_does_not_leak_into_css():
    """两个样本末级 class 不同（title vs desc）时，公共前缀到父级、末级取 tag。"""
    a = [entry("ul"), entry("a", classes=["title"], nth=1, fragment="a.title:nth-of-type(1)")]
    b = [entry("ul"), entry("a", classes=["desc"], nth=2, fragment="a.desc:nth-of-type(2)")]
    assert group_css_from_paths(a, b) == "ul > a"


def test_id_ancestry_is_kept_as_stable_anchor():
    a = [
        entry("div", id="results", fragment="#results"),
        entry("a", classes=["t"], nth=1, fragment="a.t:nth-of-type(1)"),
    ]
    b = [
        entry("div", id="results", fragment="#results"),
        entry("a", classes=["t"], nth=2, fragment="a.t:nth-of-type(2)"),
    ]
    assert group_css_from_paths(a, b) == "#results > a"


def test_group_document_metadata_carries_optional_diagnostics():
    plain = group_document("ul > li > a", 4)
    assert plain["metadata"] == {"captureSamples": 2}
    diag = {"algorithm": "yingdao-v2", "matchedCount": 4, "constraints": ["a.t"]}
    doc = group_document("ul > li > a.t", 4, diagnostics=diag)
    assert doc["metadata"] == {"captureSamples": 2, "diagnostics": diag}
    assert doc["verifyCount"] == 4
    assert "path" not in doc
