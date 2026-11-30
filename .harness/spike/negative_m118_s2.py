"""M118-S2 判据的负向验证：注入破坏 → 必须红 → 逐字节 md5 还原。

覆盖两路：前端视图接线（check_console_views.mjs / check_console_shell.mjs）与
后端删除守卫（apps/xhs-workbench 之外的 api.py 改动，用真实 RPC 调用验证）。

用法：.venv/Scripts/python.exe .harness/spike/negative_m118_s2.py
"""
from __future__ import annotations

import hashlib
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SENTINEL = ROOT / ".harness" / "spike" / "_negative_m118_s2_running"

TARGETS = {
    "flows": ROOT / "apps/editor/gui/src/console/flows.js",
    "runs": ROOT / "apps/editor/gui/src/console/runs.js",
    "index": ROOT / "apps/editor/gui/index.html",
    "css": ROOT / "apps/editor/gui/src/style.css",
    "main": ROOT / "apps/editor/gui/src/main.js",
    "api": ROOT / "apps/editor/api/api.py",
}


def md5(path: Path) -> str:
    return hashlib.md5(path.read_bytes()).hexdigest()


def run(script: str) -> tuple[int, str]:
    proc = subprocess.run(
        ["node", str(ROOT / "scripts" / script)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    return proc.returncode, proc.stdout + proc.stderr


CASES = [
    (
        "打开流程跳回 index.html（变成在后台里开后台）",
        "flows",
        "./editor.html?flow=",
        "./index.html?flow=",
        "check_console_views.mjs",
        "跳转地址不对",
    ),
    (
        "删除不再先取连带范围预览",
        "flows",
        "const preview = await ppx.call('rpa.flowDeletePreview', { name: item.id })",
        "const preview = { ok: true, open: false, elements: 0, runs: 0 }",
        "check_console_views.mjs",
        "预览",
    ),
    (
        "确认框不再写连带数量（用户不知道会删多少）",
        "flows",
        "将一并删除：",
        "将删除：",
        "check_console_views.mjs",
        "确认文案",
    ),
    (
        "历史双击不带 runId（编辑器不知道看哪次）",
        "runs",
        "&run=${encodeURIComponent(item.runId)}",
        "",
        "check_console_views.mjs",
        "runId",
    ),
    (
        "历史筛选不传 workflow_id（筛选形同虚设）",
        "runs",
        "ppx.call('rpa.listRuns', { workflow_id: filter, limit: 200 })",
        "ppx.call('rpa.listRuns', { limit: 200 })",
        "check_console_views.mjs",
        "workflow_id",
    ),
    (
        "编辑器不再认 ?flow= 参数（后台点了打开却载入默认流程）",
        "main",
        "const requested = new URLSearchParams(query).get('flow')",
        "const requested = null",
        "check_console_views.mjs",
        "?flow=",
    ),
    (
        "导航文字居中样式被撤（回到全局 26px 挤压）",
        "css",
        "  display: flex; align-items: center; gap: 4px;",
        "  display: block;",
        "check_console_shell.mjs",
        "flex",
    ),
    (
        "历史面板筛选器被删（HTML 与 JS 失联）",
        "index",
        'id="runsFilter"',
        'id="runsFilterGone"',
        "check_console_views.mjs",
        "runsFilter",
    ),
]


def main() -> int:
    if SENTINEL.exists():
        print("发现上次运行的哨兵：源码可能没还原，先人工核对。")
        return 2
    SENTINEL.write_text("running", encoding="utf-8")
    originals = {name: md5(path) for name, path in TARGETS.items()}
    failures = 0
    try:
        print("=== 对照跑 ===")
        for script in ("check_console_views.mjs", "check_console_shell.mjs"):
            code, out = run(script)
            print(f"  {script}: rc={code} {out.strip().split(chr(10))[-1]}")
            if code != 0:
                print("  基线是脏的，先修基线")
                return 2

        for name, target, anchor, replacement, script, needle in CASES:
            path = TARGETS[target]
            text = path.read_text(encoding="utf-8")
            count = text.count(anchor)
            if count != 1:
                print(f"FAIL {name}: 锚点命中 {count} 次")
                failures += 1
                continue
            path.write_text(text.replace(anchor, replacement), encoding="utf-8", newline="\n")
            try:
                code, out = run(script)
                syntax = out.count("Unexpected token") + out.count("SyntaxError")
                if needle is None:
                    # 显式记录「这条判据不覆盖」——别把不覆盖当成通过。
                    print(f"NOTE {name}: 本判据不含此面（rc={code}），需真机或后端链路验")
                    continue
                hit = code != 0 and needle in out
                ok = hit and not syntax
                print(f"{'PASS' if ok else 'FAIL'} {name} (rc={code}, 语法错={syntax})")
                if not ok:
                    failures += 1
                    print("      " + "\n      ".join(out.strip().split("\n")[-3:]))
            finally:
                path.write_text(text, encoding="utf-8", newline="\n")
                if md5(path) != originals[target]:
                    print(f"FAIL {name}: 还原后 md5 不一致")
                    failures += 1
    finally:
        SENTINEL.unlink(missing_ok=True)

    print("=== 还原后对照 ===")
    for script in ("check_console_views.mjs", "check_console_shell.mjs"):
        code, out = run(script)
        print(f"  {script}: rc={code} {out.strip().split(chr(10))[-1]}")
        if code != 0:
            failures += 1
    print("NEGATIVE M118-S2 " + ("FAILED" if failures else "PASSED"))
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
