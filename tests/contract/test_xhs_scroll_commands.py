"""scroll 位置记忆/恢复改用浏览器指令的结构判据。

旧做法用两段脚本把滚动位置塞进 sessionStorage，再手工 scrollTo；现在读写都由
`browser.getScrollPosition` / `browser.scroll` 完成——节点更少，也不再依赖
页面内部的存储键。两份流程副本必须同步。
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


def _by_id(doc: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {n["id"]: n for n in _walk(doc["root"]) if n.get("type") == "action"}


def test_scroll_position_read_by_browser_command() -> None:
    for doc in _documents():
        node = _by_id(doc)["rememberListScroll"]
        assert node["command"] == "browser.getScrollPosition"
        assert node["with"] == {"sessionId": "{{webpage}}"}
        assert "script" not in node["with"]


def test_scroll_position_restored_by_browser_command() -> None:
    for doc in _documents():
        node = _by_id(doc)["restoreListScroll"]
        assert node["command"] == "browser.scroll"
        assert node["with"] == {
            "sessionId": "{{webpage}}",
            "position": "point",
            "x": 0,
            "y": "{{listScrollY}}",
        }
        assert "script" not in node["with"]


def test_read_precedes_restore_inside_post_loop() -> None:
    for doc in _documents():
        loop = next(n for n in _walk(doc["root"]) if n.get("id") == "eachPost")
        ids = [n["id"] for n in loop["children"]]
        assert ids.index("rememberListScroll") < ids.index("restoreListScroll")


def test_copy_matches_main() -> None:
    main, copy = _documents()
    assert main["root"] == copy["root"]
