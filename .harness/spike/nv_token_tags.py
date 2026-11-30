"""负向验证：摘要 token 的「值从哪来」这一批判据（M116-S7）拦不拦得住。

四组注入，每组只改一处：
  A `_token_tag` 一律返回 plain       → pytest 两条用例红（分类整体失效）
  B 删掉元素引用分支                  → pytest 一条红（优先级判定失效）
  C 前端不拼类别 class                → node 渲染层红
  D 前端去掉 tag 形态约束             → node 形态层红

★ C 与 D 必须红在**不同的** check 上：同一个 check 里红，就无法证明两条断言
  「各自精确命中」（其中一条可能永远跟着另一条一起红，是摆设）。
"""

from __future__ import annotations

import hashlib
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PY = ROOT / ".venv" / "Scripts" / "python.exe"
PYTEST_FILE = "tests/contract/test_editor_card_summary.py"
NODE_FILE = "scripts/check_card_summary_ui.mjs"

API = ROOT / "apps/editor/api/api.py"
MAIN = ROOT / "apps/editor/gui/src/main.js"

TAG_LINE = "        const tag = /^[a-z]+$/.test(token.tag || '') ? ' t-' + token.tag : ''"

GROUPS = [
    {
        "name": "A 分类整体失效（一律 plain）",
        "path": API,
        "old": "    if element_refs and field in element_refs:\n        return \"element\"",
        "new": "    return \"plain\"\n    if element_refs and field in element_refs:\n        return \"element\"",
        "runner": "pytest",
        "expect_failed": 2,
        "expect_passed": 27,
        "expect_names": [
            "test_token_tags_name_where_the_value_comes_from",
            "test_token_tag_reads_mode_not_text_shape",
        ],
    },
    {
        "name": "B 删掉元素引用分支",
        "path": API,
        "old": "    if element_refs and field in element_refs:\n        return \"element\"\n",
        "new": "",
        "runner": "pytest",
        "expect_failed": 1,
        "expect_passed": 28,
        "expect_names": ["test_token_tags_name_where_the_value_comes_from"],
    },
    {
        "name": "C 前端不拼类别 class",
        "path": MAIN,
        "old": TAG_LINE,
        "new": "        const tag = ''",
        "runner": "node",
        "expect_failed": 1,
        "expect_names": ["渲染层：token 的 tag 变成类别 class，老数据仍能渲染"],
    },
    {
        "name": "D 前端去掉 tag 形态约束",
        "path": MAIN,
        "old": TAG_LINE,
        "new": "        const tag = token.tag ? ' t-' + token.tag : ''",
        "runner": "node",
        "expect_failed": 1,
        "expect_names": ["形态层：非法 tag 不拼 class（前端不抄枚举，也不许造野 class）"],
    },
]


def md5(path: Path) -> str:
    return hashlib.md5(path.read_bytes()).hexdigest()


def marker_for(path: Path) -> str:
    return "\n# INJECTED-NV\n" if path.suffix == ".py" else "\n// INJECTED-NV\n"


def has_marker(path: Path) -> bool:
    return "INJECTED-NV" in path.read_text(encoding="utf-8")


def run_pytest() -> tuple[int, int, int, list[str]]:
    # 不传 -q：pyproject 的 addopts 已有 -q，叠成 -qq 会吞掉 summary 行。
    proc = subprocess.run(
        [str(PY), "-m", "pytest", PYTEST_FILE, "--tb=no", "-p", "no:cacheprovider"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=300,
    )
    out = proc.stdout + proc.stderr
    names = re.findall(r"^FAILED \S+::(\S+)", out, re.M)
    failed = int(m.group(1)) if (m := re.search(r"(\d+) failed", out)) else 0
    passed = int(m.group(1)) if (m := re.search(r"(\d+) passed", out)) else 0
    error = int(m.group(1)) if (m := re.search(r"(\d+) error", out)) else 0
    return failed, passed, error, names


def run_node() -> list[str]:
    proc = subprocess.run(
        ["node", NODE_FILE],
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=300,
    )
    return re.findall(r"^FAIL (.+?)(?: —|$)", proc.stdout + proc.stderr, re.M)


def main() -> int:
    for group in GROUPS:
        if has_marker(group["path"]):
            print(f"!! {group['path'].name} 带未清理哨兵，先手工确认", file=sys.stderr)
            return 2

    bad = 0
    for group in GROUPS:
        path: Path = group["path"]
        before = md5(path)
        source = path.read_text(encoding="utf-8")
        old = group["old"]
        assert source.count(old) == 1, f"{group['name']}：锚点命中 {source.count(old)} 次"
        path.write_text(source.replace(old, group["new"]) + marker_for(path), encoding="utf-8", newline="\n")
        print(f"\n=== {group['name']} ===")
        try:
            assert md5(path) != before, "注入没写进文件"
            if group["runner"] == "pytest":
                failed, passed, error, names = run_pytest()
                print(f"pytest: {failed} failed / {passed} passed / {error} error")
                ok = (
                    failed == group["expect_failed"]
                    and passed == group["expect_passed"]
                    and error == 0
                    and sorted(names) == sorted(group["expect_names"])
                )
            else:
                names = run_node()
                print(f"node: {len(names)} failed")
                ok = sorted(names) == sorted(group["expect_names"])
            if not ok:
                print(f"  实际红名单：{names}")
                print(f"  期望红名单：{group['expect_names']}")
            print("  命中" if ok else "  !! 没打中预期判据")
            bad += 0 if ok else 1
        finally:
            path.write_text(source, encoding="utf-8", newline="\n")
            if md5(path) != before or has_marker(path):
                print("  !! 还原失败", file=sys.stderr)
                bad += 1

    print("\n=== 还原后复跑 ===")
    failed, passed, error, _ = run_pytest()
    node_fail = run_node()
    clean = failed == 0 and error == 0 and passed == 29 and not node_fail
    print(f"pytest {passed} passed / {failed} failed / {error} error；node 红 {len(node_fail)}")
    if not clean:
        bad += 1

    print("\nNEGATIVE VERIFICATION PASSED" if bad == 0 else f"\nNEGATIVE VERIFICATION FAILED ({bad})")
    return 0 if bad == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
