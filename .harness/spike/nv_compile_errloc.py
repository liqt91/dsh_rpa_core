"""负向验证：编译错误定位这一批判据（M117-S1）到底拦不拦得住。

五组注入，每组只改一处，跑完立刻还原并核 md5：
  A 删掉 compiler 的节点兜底       → pytest 6 条参数化全红
  B 把「定位不到」填成 root        → pytest 诚实层 1 条红
  C 删掉卡片的 invalid class       → node 渲染层 + 负向用例前置 2 条红
  D 删掉空 nodeId 的过滤           → node 诚实层 1 条红
  E 砍掉 invalid 的左缘红条        → node 样式层 1 条红

★ 一次跑完，不在中途停下：中途失败也必须还原（finally）。
★ 每组的期望红名单写死，实际红名单要**逐条相等**——只比计数会把「红错了一条」当通过。
"""

from __future__ import annotations

import hashlib
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PY = ROOT / ".venv" / "Scripts" / "python.exe"
PYTEST_FILE = "tests/contract/test_editor_compile_errors.py"
NODE_FILE = "scripts/check_card_compile_error_ui.mjs"

COMPILER = ROOT / "src/rpa_core/compiler/compiler.py"
API = ROOT / "apps/editor/api/api.py"
MAIN = ROOT / "apps/editor/gui/src/main.js"
CSS = ROOT / "apps/editor/gui/src/style.css"

GROUPS = [
    {
        "name": "A 删掉 compiler 的节点兜底",
        "path": COMPILER,
        "old": """            try:
                _walk(node, loop_vars, error_vars, in_loop)
            except WorkflowCompileError as exc:
                if exc.node_id is None:
                    exc.node_id = node.id
                raise""",
        "new": "            _walk(node, loop_vars, error_vars, in_loop)",
        "runner": "pytest",
        # 参数化 6 条全部依赖 node_id；诚实层与干净编译两条不受影响。
        "expect_failed": 6,
        "expect_passed": 2,
        "expect_names": [
            "test_locatable_error_names_a_real_node[missing-required]",
            "test_locatable_error_names_a_real_node[unknown-param]",
            "test_locatable_error_names_a_real_node[unknown-reference]",
            "test_locatable_error_names_a_real_node[break-outside-loop]",
            "test_locatable_error_names_a_real_node[unknown-command]",
            "test_locatable_error_names_a_real_node[fx-bad-tag]",
        ],
    },
    {
        "name": "B 把「定位不到」填成 root",
        "path": API,
        "old": '    return {"nodeId": node_id or "", "message": message}',
        "new": '    return {"nodeId": node_id or "root", "message": message}',

        "runner": "pytest",
        "expect_failed": 1,
        "expect_passed": 7,
        "expect_names": ["test_model_level_error_stays_unlocated"],
    },
    {
        "name": "C 删掉卡片的 invalid class",
        "path": MAIN,
        "old": "        (compileErrors.has(card.id) ? ' invalid' : ''),",
        "new": "        '',",
        "runner": "node",
        # 渲染层直接红；负向用例的前置断言（「先确认它红着」）也跟着红——这是该有的。
        "expect_failed": 2,
        "expect_names": [
            "渲染层：带 nodeId 的错误让那张卡变红并挂出原因",
            "负向：编译通过后错误态必须自己消失",
        ],
    },
    {
        "name": "D 删掉空 nodeId 的过滤",
        "path": MAIN,
        "old": "    (errors || []).filter((e) => e && e.nodeId).map((e) => [e.nodeId, e.message || '']),",
        "new": "    (errors || []).filter((e) => e).map((e) => [e.nodeId, e.message || '']),",
        "runner": "node",
        "expect_failed": 1,
        "expect_names": ["诚实层：定位不到节点的错误不许染红任何卡片"],
    },
    {
        "name": "E 砍掉 invalid 的左缘红条",
        "path": CSS,
        "old": "  box-shadow: inset 3px 0 0 var(--danger);",
        "new": "  box-shadow: none;",
        "runner": "node",
        "expect_failed": 1,
        "expect_names": ["样式层：编译错误与「待补元素」是两种可区分的红"],
    },
]


def md5(path: Path) -> str:
    return hashlib.md5(path.read_bytes()).hexdigest()


def marker_for(path: Path) -> str:
    """哨兵必须用该语言自己的注释语法：往 js 里塞 `#` 会变成语法错，
    整个探针崩掉后「所有断言都没跑」看起来和「没打中」一模一样。"""
    if path.suffix == ".py":
        return "\n# INJECTED-NV\n"
    if path.suffix in {".js", ".mjs"}:
        return "\n// INJECTED-NV\n"
    return "\n/* INJECTED-NV */\n"


def injected_marker(path: Path) -> bool:
    return "INJECTED-NV" in path.read_text(encoding="utf-8")


def run_pytest() -> tuple[int, int, int, list[str]]:
    proc = subprocess.run(
        # 不传 -q：pyproject 的 addopts 已有 -q，叠成 -qq 会吞掉 summary 行。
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
    out = proc.stdout + proc.stderr
    return re.findall(r"^FAIL (.+)$", out, re.M)


def main() -> int:
    # 起手自愈：只还原「本轮哨兵还在」的文件——没有哨兵就不许覆盖别人的改动。
    for group in GROUPS:
        path: Path = group["path"]
        if injected_marker(path):
            print(f"!! {path.name} 带着未清理的注入哨兵，先手工确认再跑", file=sys.stderr)
            return 2

    bad = 0
    for group in GROUPS:
        path: Path = group["path"]
        before = md5(path)
        source = path.read_text(encoding="utf-8")
        old = group["old"]
        assert source.count(old) == 1, f"{group['name']}：锚点命中 {source.count(old)} 次，必须是 1"
        injected = source.replace(old, group["new"]) + marker_for(path)
        path.write_text(injected, encoding="utf-8", newline="\n")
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
                if not ok:
                    print(f"  实际红名单：{names}")
                    print(f"  期望红名单：{group['expect_names']}")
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
            after = md5(path)
            if after != before:
                print(f"  !! 还原后 md5 不一致 {before} -> {after}", file=sys.stderr)
                bad += 1
            if injected_marker(path):
                print("  !! 还原后仍有哨兵", file=sys.stderr)
                bad += 1

    # 收尾复跑：还原后必须全绿，否则留下的是坏状态。
    print("\n=== 还原后复跑 ===")
    failed, passed, error, _ = run_pytest()
    node_fail = run_node()
    clean = failed == 0 and error == 0 and passed == 8 and not node_fail
    print(f"pytest {passed} passed / {failed} failed / {error} error；node 红 {len(node_fail)}")
    if not clean:
        bad += 1

    print("\nNEGATIVE VERIFICATION PASSED" if bad == 0 else f"\nNEGATIVE VERIFICATION FAILED ({bad})")
    return 0 if bad == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
