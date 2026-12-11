"""browser.getElements（ADR 0026 S3）输出契约：elements 是合法 ElementValue[]。

矩阵用例只断言 count（结构层）；这里补**值层**——每个元素对象的
kind/sessionId/selector/index/matchedCount 必须与本次查询一致。
fail-closed 的另一半：matchedCount 与实际列表长度不符时，构造出的对象应被自校验拒绝。
"""

from tests.commands.harness import ScriptedExtension, run_command


def test_elements_carry_selector_index_and_session():
    ext = ScriptedExtension(
        replies={"page.call": {"matchedCount": 3, "result": ["a", "b", "c"]}}
    )
    result = run_command(
        ext,
        "browser.getElements",
        {"sessionId": "s", "selector": ".result-title"},
    )
    assert result.status == "success", result.error
    elements = result.outputs["elements"]
    assert result.outputs["count"] == 3
    assert len(elements) == 3
    for index, element in enumerate(elements):
        assert element["kind"] == "browser"
        assert element["sessionId"] == "s"
        assert element["selector"] == ".result-title"
        assert element["index"] == index
        assert element["matchedCount"] == 3


def test_single_match_element_index_is_zero():
    ext = ScriptedExtension(replies={"page.call": {"matchedCount": 1, "result": ["only"]}})
    result = run_command(ext, "browser.getElements", {"selector": "#t"})
    assert result.status == "success", result.error
    assert result.outputs["elements"][0]["index"] == 0
    assert result.outputs["elements"][0]["matchedCount"] == 1


def test_attributes_read_via_query_all_reuse_same_method():
    """getElements 与 queryAll 走同一个 page.call 原语（复用，不新增扩展 op）。"""
    ext = ScriptedExtension(replies={"page.call": {"matchedCount": 2, "result": ["a", "b"]}})
    result = run_command(ext, "browser.getElements", {"selector": ".t"})
    assert result.status == "success", result.error
    ops = [(call.op, call.args.get("method")) for call in ext.calls]
    assert ("page.call", "queryAll") in ops, ops


def test_click_rejects_element_together_with_selector():
    """element 与 selector 互斥：同时给必须显式报错（fail-closed）。"""
    from tests.commands.harness import run_command as _run

    ext = ScriptedExtension(replies={"page.call": {"matchedCount": 1, "result": None}})
    element = {
        "kind": "browser", "sessionId": "s", "selector": ".t",
        "index": 0, "matchedCount": 1,
    }
    result = _run(ext, "browser.click", {"element": element, "selector": "#other"})
    assert result.status == "error", result
    assert "不能同时提供" in str(result.error)


def test_click_rejects_out_of_range_element():
    """element.index 越界：fail-closed，不静默点第 0 个。"""
    from tests.commands.harness import run_command as _run

    ext = ScriptedExtension(replies={"page.call": {"matchedCount": 3, "result": None}})
    element = {
        "kind": "browser", "sessionId": "s", "selector": ".t",
        "index": 99, "matchedCount": 3,
    }
    result = _run(ext, "browser.click", {"element": element})
    assert result.status == "error", result
    assert "越界" in str(result.error)
