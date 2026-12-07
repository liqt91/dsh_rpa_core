"""openPost 不再整页导航的结构判据（run-52 事故后续）。

既有实测口径：搜索结果里的链接只用于卡片去重，点击应开**页面内弹层**。
旧脚本 `a.setAttribute('target','_self'); a.click()` 会强制整页导航，风控页
一拦就把后续 waitFor 全拖死。现在改为捕获阶段拦默认导航、让页面自己的点击
处理器开弹层。

★ 这是结构判据，只能证明「不再强制导航且给了弹层处理器接管的机会」。
小红书页面是否真的弹层、URL 是否被 pushState 改写，仍需真机复验。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
MAIN = ROOT / "workflows/xhs-modal-lazy/workflow.json"
WORKBENCH = ROOT / "apps/xhs-workbench/workflows/xhs-modal-lazy.json"


def _documents() -> list[dict[str, Any]]:
    return [json.loads(p.read_text(encoding="utf-8")) for p in (MAIN, WORKBENCH)]


def _walk(node: dict[str, Any]):
    yield node
    for branch in ("children", "then", "else", "catch"):
        for child in node.get(branch, []) or []:
            yield from _walk(child)


def _open_post(doc: dict[str, Any]) -> dict[str, Any]:
    node = next(n for n in _walk(doc["root"]) if n.get("id") == "openPost")
    assert node["command"] == "browser.executeScript"
    return node


def test_no_forced_navigation_in_either_copy() -> None:
    for doc in _documents():
        script = _open_post(doc)["with"]["script"]
        assert "setAttribute('target'" not in script, "又改回强制整页/新标签导航"
        assert "location.href =" not in script
        assert "window.open" not in script


def test_click_reaches_page_handler_without_default_navigation() -> None:
    for doc in _documents():
        node = _open_post(doc)
        script = node["with"]["script"]
        assert "addEventListener('click', blockNav, true)" in script
        assert "e.preventDefault()" in script
        assert "removeEventListener('click', blockNav, true)" in script
        assert "a.click()" in script
        assert "opened-modal:" in script
        assert "弹层" in node["_comment"]


def test_card_lookup_and_single_tab_contract_survive() -> None:
    for doc in _documents():
        script = _open_post(doc)["with"]["script"]
        for token in ("querySelectorAll", ".find(", ".scrollIntoView(", "normalize("):
            assert token in script, f"卡片定位被改坏: {token}"
        assert _open_post(doc)["with"]["sessionId"] == "{{webpage}}"


def test_copy_matches_main() -> None:
    main, copy = _documents()
    assert main["root"] == copy["root"]
