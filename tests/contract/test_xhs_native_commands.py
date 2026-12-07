"""xhs-modal-lazy：脚本节点替换为现有浏览器指令的结构判据。

覆盖本轮四个替换：三个按文本点击改 browser.click(xpath)、
rememberScroll 改 browser.getScrollPosition 且 probeBatch 改从 args 取上一轮滚动位置。

同时钉住 fallbackNav：browser.navigate(goto) 语义是**新建标签页**，
不能替代「当前标签页 location.href」——这条若被误换会让后续节点全部断在旧会话上。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
FLOW_FILES = (
    "workflows/xhs-modal-lazy/workflow.json",
    "apps/xhs-workbench/workflows/xhs-modal-lazy.json",
    "apps/xhs-workbench/workflows/xhs_product_search.json",
)

TEXT_CLICKS = {
    "clickFilter": "筛选",
    "clickLatest": "最新",
    "clickOneDay": "一天内",
}


def _load(rel: str) -> dict:
    return json.loads((ROOT / rel).read_text(encoding="utf-8"))


def _walk(node: dict):
    yield node
    for key in ("children", "body", "orelse", "then", "else", "catch"):
        for child in node.get(key) or []:
            if isinstance(child, dict):
                yield from _walk(child)


def _node(doc: dict, node_id: str) -> dict:
    hits = [n for n in _walk(doc["root"]) if n.get("id") == node_id]
    assert len(hits) == 1, (node_id, len(hits))
    return hits[0]


@pytest.mark.parametrize("rel", FLOW_FILES)
def test_text_clicks_use_xpath_selector(rel: str) -> None:
    doc = _load(rel)
    for node_id, label in TEXT_CLICKS.items():
        node = _node(doc, node_id)
        assert node["command"] == "browser.click", (node_id, node["command"])
        with_params = node["with"]
        selector = with_params["selector"]
        assert selector.startswith("xpath:"), (node_id, selector)
        assert f"normalize-space(.)='{label}'" in selector, (node_id, selector)
        # 等值断言：args / script 必须整体消失（旧脚本靠 __RPA_ARGS__[0] 传文本）
        assert "script" not in with_params, node_id
        assert "args" not in with_params, node_id


@pytest.mark.parametrize("rel", FLOW_FILES)
def test_remember_scroll_uses_native_command(rel: str) -> None:
    doc = _load(rel)
    node = _node(doc, "rememberScroll")
    assert node["command"] == "browser.getScrollPosition"
    assert "script" not in node["with"]


@pytest.mark.parametrize("rel", FLOW_FILES)
def test_probe_batch_reads_scroll_from_args(rel: str) -> None:
    doc = _load(rel)
    node = _node(doc, "probeBatch")
    assert node["command"] == "browser.executeScript"
    script = node["with"]["script"]
    assert "sessionStorage.getItem('__rpa_xhs_scroll_y__')" not in script
    assert "__RPA_ARGS__[0] == null ? '-1' : __RPA_ARGS__[0]" in script
    assert node["with"]["args"] == ["{{pageScrollY}}"]


@pytest.mark.parametrize("rel", FLOW_FILES)
def test_fallback_nav_stays_in_current_tab(rel: str) -> None:
    """钉住：goto 会新建标签页，不能替换当前标签页导航。"""
    node = _node(_load(rel), "fallbackNav")
    assert node["command"] == "browser.executeScript"
    assert "location.href =" in node["with"]["script"]
    assert node["with"]["args"] == ["{{inputs.keyword}}"]


def test_all_three_flows_share_same_root() -> None:
    roots = [_load(rel)["root"] for rel in FLOW_FILES]
    assert roots[0] == roots[1] == roots[2]
