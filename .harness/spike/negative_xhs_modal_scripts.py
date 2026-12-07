"""M125 DOM 行为门禁的负向验证：注入流程脚本，不是改测试期望。

每处注入是合法 JSON、合法 JavaScript 的精准破坏；实际失败集必须等于推理出的期望集，
退出阶段异常也要算失败。finally 逐字节还原并核 sha256。
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
WF = ROOT / "apps/xhs-workbench/workflows/xhs_product_search.json"
GATE = ROOT / "scripts/check_xhs_modal_scripts.mjs"
SENTINEL = "NV-M125-SCRIPT"


def digest() -> str:
    return hashlib.sha256(WF.read_bytes()).hexdigest()


def find(root: dict[str, Any], node_id: str) -> dict[str, Any]:
    hits = []

    def visit(node: dict[str, Any]) -> None:
        if node.get("id") == node_id:
            hits.append(node)
        for key in ("children", "then", "else", "catch"):
            for child in node.get(key, []):
                visit(child)

    visit(root)
    if len(hits) != 1:
        raise RuntimeError(f"锚点 {node_id} 命中 {len(hits)} 次")
    return hits[0]


def replace_once(doc: dict[str, Any], node_id: str, old: str, new: str) -> None:
    node = find(doc["root"], node_id)
    script = node["with"]["script"]
    if script.count(old) != 1:
        raise RuntimeError(f"{node_id} 注入锚点命中 {script.count(old)} 次，拒绝无效注入")
    node["with"]["script"] = script.replace(old, new)


def inject(mutate) -> None:
    doc = json.loads(WF.read_text(encoding="utf-8"))
    mutate(doc)
    doc["name"] += SENTINEL
    WF.write_bytes((json.dumps(doc, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))


def run_gate() -> set[str]:
    proc = subprocess.run(
        [shutil.which("node") or "node", str(GATE)], cwd=ROOT,
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60,
    )
    found = set(re.findall(r"^FAIL (.+?) —", proc.stdout, re.MULTILINE))
    if proc.returncode and not found:
        found.add("__execution_error__")
    return found


def no_dedup(doc: dict[str, Any]) -> None:
    replace_once(doc, "listPosts", "!href || seen.has(href)", "!href")


def empty_media(doc: dict[str, Any]) -> None:
    replace_once(
        doc, "grabPost",
        "mediaList.push({ type: type, url: url, poster:",
        "mediaList.push({ type: type, url: '', poster:",
    )


def stale_modal(doc: dict[str, Any]) -> None:
    replace_once(
        doc, "grabComments", "const root = Array.from(",
        "const root = [document.querySelector('.note-detail-mask')].concat(Array.from(",
    )


CASES = [
    ("不去重：同帖换签名会重复", no_dedup, {
        "listPosts：同帖换签名/重复卡片只留一次，过滤域外链接",
        "listPosts：已处理链接不再进入下一批",
    }),
    ("媒体地址被清空", empty_media, {"grabPost：只读可见弹层，媒体去重并排除头像"}),
    ("评论优先读旧弹层", stale_modal, {"grabComments：父子评论不丢、同作者同内容去重"}),
]


def main() -> int:
    if SENTINEL in WF.read_text(encoding="utf-8"):
        print("FAIL 已有注入哨兵，拒绝运行")
        return 2
    original = WF.read_bytes()
    before = digest()
    failures = 0
    try:
        base = run_gate()
        if base:
            print(f"FAIL 基线不绿：{sorted(base)}")
            return 1
        for name, mutate, expected in CASES:
            try:
                inject(mutate)
                actual = run_gate()
                if actual != expected:
                    failures += 1
                    print(f"FAIL {name}：期望 {sorted(expected)}，实际 {sorted(actual)}")
                else:
                    print(f"GREEN (negative verified) {name}")
            finally:
                WF.write_bytes(original)
    finally:
        WF.write_bytes(original)
    if digest() != before:
        failures += 1
        print("FAIL 流程未逐字节还原")
    verdict = "FAILED" if failures else "PASSED"
    print(f"NEGATIVE VERIFICATION {verdict} ({len(CASES) - failures}/{len(CASES)})")
    return int(bool(failures))


if __name__ == "__main__":
    raise SystemExit(main())
