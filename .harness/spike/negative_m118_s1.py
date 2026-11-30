"""M118-S1 判据的负向验证：注入破坏 → 必须红 → 逐字节 md5 还原。

重点不是「信息板逻辑对不对」（M117 已验），而是**搬家之后判据有没有跟着搬**：
判据若还读旧路径、或读的是后台页却找编辑器 id，会绿着失效。

用法：.venv/Scripts/python.exe .harness/spike/negative_m118_s1.py
"""
from __future__ import annotations

import hashlib
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SENTINEL = ROOT / ".harness" / "spike" / "_negative_m118_s1_running"

TARGETS = {
    "panel": ROOT / "apps/editor/gui/src/boards/panel.js",
    "console": ROOT / "apps/editor/gui/src/console.js",
    "index": ROOT / "apps/editor/gui/index.html",
    "editor": ROOT / "apps/editor/gui/editor.html",
    "vite": ROOT / "apps/editor/gui/vite.config.js",
    "main": ROOT / "apps/editor/gui/src/main.js",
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


# (名称, 目标文件, 注入锚点, 注入后, 判据脚本, 期望红里应出现的字样)
CASES = [
    (
        "信息板表格退回 html formatter（XSS 口）",
        "panel",
        "      formatter: 'plaintext',",
        "      formatter: 'html',",
        "check_board_panel.mjs",
        "plaintext",
    ),
    (
        "保存时不带 base_revision（乐观锁失效）",
        "panel",
        "        base_revision: revision,",
        "        base_revision: 0,",
        "check_board_panel.mjs",
        "base_revision",
    ),
    (
        "截断的板放开编辑（保存会删掉没显示的一半）",
        "panel",
        "    locked = Boolean(res.truncated)",
        "    locked = false",
        "check_board_panel.mjs",
        "截断",
    ),
    (
        "编辑器里偷偷留一份 boards 状态（两处写同一块板）",
        "main",
        "const DOCK_TABS = [",
        "let boardsItems = []\nconst DOCK_TABS = [",
        "check_board_panel.mjs",
        "防倒退",
    ),
    (
        "后台页删掉信息板面板（绑定静默落空）",
        "index",
        'id="panel-boards"',
        'id="panel-boards-removed"',
        "check_console_shell.mjs",
        "panel-boards",
    ),
    (
        "vite 漏配 editor.html 入口（打包态 404）",
        "vite",
        "        editor: resolve(import.meta.dirname, 'editor.html'),",
        "",
        "check_console_shell.mjs",
        "editor.html",
    ),
    (
        "编辑器返回链接改成绝对路径（file:// 下指到盘根）",
        "editor",
        'href="./"',
        'href="/"',
        "check_console_shell.mjs",
        "相对路径",
    ),
    (
        "定时任务页删掉「仅在应用运行时执行」（骗用户能无人值守）",
        "index",
        "仅在应用运行时执行",
        "由系统自动调度",
        "check_console_shell.mjs",
        "关窗即停",
    ),
    (
        "console.js 切页前不再问脏数据",
        "console",
        "  if (active === 'boards' && boardsPanel?.isDirty()) {",
        "  if (false) {",
        "check_console_shell.mjs",
        "未保存",
    ),
]


def main() -> int:
    if SENTINEL.exists():
        print("发现上次运行的哨兵：可能中途崩了，源码未必已还原。先人工核对。")
        return 2
    SENTINEL.write_text("running", encoding="utf-8")
    originals = {name: md5(path) for name, path in TARGETS.items()}
    failures = 0
    try:
        print("=== 对照跑（注入前必须全绿） ===")
        for script in ("check_board_panel.mjs", "check_console_shell.mjs"):
            code, out = run(script)
            tail = out.strip().split("\n")[-1]
            print(f"  {script}: rc={code} {tail}")
            if code != 0:
                print("  对照跑就红了：基线是脏的，先修基线再做注入。")
                return 2

        for name, target, anchor, replacement, script, needle in CASES:
            path = TARGETS[target]
            text = path.read_text(encoding="utf-8")
            count = text.count(anchor)
            if count != 1:
                print(f"FAIL {name}: 锚点命中 {count} 次（应为 1），锚点失效")
                failures += 1
                continue
            path.write_text(text.replace(anchor, replacement), encoding="utf-8", newline="\n")
            try:
                code, out = run(script)
                errors = out.count("Error:") + out.count("Unexpected token")
                hit = code != 0 and needle in out
                # 「红了」但红的是语法错，不算数：那证明不了判据在管这件事。
                verdict = "PASS" if hit and not errors else "FAIL"
                if verdict == "FAIL":
                    failures += 1
                print(f"{verdict} {name}")
                print(f"      rc={code} 命中字样={needle in out} 语法错={errors}")
                if not hit:
                    print("      " + "\n      ".join(out.strip().split("\n")[-4:]))
            finally:
                path.write_text(text, encoding="utf-8", newline="\n")
                if md5(path) != originals[target]:
                    print(f"FAIL {name}: {target} 还原后 md5 不一致")
                    failures += 1
    finally:
        SENTINEL.unlink(missing_ok=True)

    print("=== 还原后再跑一次对照 ===")
    for script in ("check_board_panel.mjs", "check_console_shell.mjs"):
        code, out = run(script)
        print(f"  {script}: rc={code} {out.strip().split(chr(10))[-1]}")
        if code != 0:
            failures += 1
    print("NEGATIVE M118-S1 " + ("FAILED" if failures else "PASSED"))
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
