"""xhs-modal-lazy 风控页探针的结构判据（run-52 事故后续）。

风控把页面换成「该笔记无法查看」后，帖子弹层永远不渲染；过去只能等 `waitPost`
超时。这里钉住「点击后先读页面文本 → 条件命中 → 错误级日志 + 提前结束」这条
链路，且必须复用现有 `browser.getText` / `data.log` 指令，不新增脚本节点。

判据同时覆盖通用工作台副本：只改主流程不改副本，工作台跑的还是旧流程。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
MAIN = ROOT / "workflows/xhs-modal-lazy/workflow.json"
WORKBENCH = ROOT / "apps/xhs-workbench/workflows/xhs-modal-lazy.json"
BRANCHES = ("children", "then", "else", "catch")


def _document(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def _walk(node: dict[str, Any]):
    yield node
    for branch in BRANCHES:
        for child in node.get(branch, []) or []:
            yield from _walk(child)


def _by_id(path: Path) -> dict[str, dict[str, Any]]:
    return {n["id"]: n for n in _walk(_document(path)["root"])}


def _each_post_children() -> list[dict[str, Any]]:
    loop = _by_id(MAIN)["eachPost"]
    assert loop["type"] == "forEach"
    return loop["children"]


def test_probe_sits_between_click_and_wait() -> None:
    children = _each_post_children()
    ids = [n["id"] for n in children]
    # 等值断言：探针必须紧接 openPost，且 waitPost 前没有别的节点插队
    assert ids[ids.index("openPost") + 1] == "probeRiskPage"
    assert ids[ids.index("probeRiskPage") + 1] == "riskHit"
    assert ids[ids.index("riskHit") + 1] == "rememberListScroll"


def test_probe_reuses_existing_get_text_command() -> None:
    probe = _by_id(MAIN)["probeRiskPage"]
    assert probe["command"] == "browser.getText"
    assert probe["with"] == {
        "sessionId": "{{webpage}}",
        "selector": "body",
        "infoType": "text",
        "timeoutMs": 5000,
    }


def test_condition_matches_risk_page_text_and_reports_it() -> None:
    nodes = _by_id(MAIN)
    gate = nodes["riskHit"]
    assert gate["type"] == "if"
    assert gate["condition"] == {
        "op": "contains",
        "left": "{{riskPageText}}",
        "right": "该笔记无法查看",
    }
    assert [n["id"] for n in gate["then"]] == ["reportRisk", "stopRisk"]
    assert gate["else"] == []
    report = nodes["reportRisk"]
    assert report["command"] == "data.log"
    assert report["with"]["level"] == "error"
    assert "命中风控" in report["with"]["message"]
    assert "该笔记无法查看" in report["with"]["message"]
    assert nodes["stopRisk"]["type"] == "return"


def test_workbench_copy_carries_the_same_probe() -> None:
    """通用工作台是另一套目录存储：副本不同步，用户点的还是旧流程。"""
    assert _document(MAIN)["root"] == _document(WORKBENCH)["root"]
