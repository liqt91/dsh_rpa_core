"""M123 负向验证：证明「Excel 手感 / 自动保存 / 撤销」这批判据真拦得住退化。

逐条注入 → 只期望的那几条红 → 逐字节 md5 还原 → 复跑全绿。

    ./.venv/Scripts/python.exe .harness/spike/negative_m123.py
"""

from __future__ import annotations

import hashlib
import pathlib
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parents[2]
PANEL = ROOT / "apps/editor/gui/src/boards/panel.js"
CHECK = "scripts/check_board_panel.mjs"

UNDO_CASE = "撤销：改格子 → Ctrl+Z 回退 → Ctrl+Y 重做"
AUTO_SAVE_CASE = "自动保存：改完停手 800ms 自动落盘"
TRUNCATED_CASE = "截断：行数超限时标题写明"

CASES = [
    (
        "关掉单击编辑（退回双击）",
        PANEL,
        "      editCellTrigger: locked ? [] : ['click', 'keydown'],",
        "      editCellTrigger: locked ? [] : ['doubleclick', 'keydown'],",
        [TRUNCATED_CASE],
    ),
    (
        "关掉方向键导航",
        PANEL,
        "            moveFocusCellOnTab: true, // Tab → 右一格",
        "            moveFocusCellOnTab: false,",
        [TRUNCATED_CASE],
    ),
    (
        "关掉填充柄",
        PANEL,
        "      excelOptions: locked ? {} : { fillHandle: true },",
        "      excelOptions: locked ? {} : { fillHandle: false },",
        [TRUNCATED_CASE],
    ),
    (
        "关掉文本粘贴",
        PANEL,
        "            pasteValueToCell: true, // Ctrl+V 粘贴文本（附件列的粘贴走我们自己的 paste 事件）",
        "            pasteValueToCell: false,",
        [TRUNCATED_CASE],
    ),
    (
        "撤销栈不压记录（Ctrl+Z 没反应）",
        PANEL,
        "    if (prev !== next) {\n      pushUndo(",
        "    if (false) {\n      pushUndo(",
        [UNDO_CASE],
    ),
    (
        "自动保存不触发",
        PANEL,
        "    autoSaveTimer = setTimeout(() => {\n      autoSaveTimer = null\n      if (dirty && !busy && !locked && activeId) void save()\n    }, AUTO_SAVE_DELAY)",
        "    void 0",
        [AUTO_SAVE_CASE],
    ),
]


def run_check() -> tuple[int, str]:
    proc = subprocess.run(
        ["node", CHECK],
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=240,
    )
    return proc.returncode, proc.stdout or ""


def failed_cases(out: str) -> list[str]:
    return [
        line.removeprefix("FAIL ").split(" — ")[0].strip()
        for line in out.splitlines()
        if line.startswith("FAIL")
    ]


def main() -> int:
    backups = {PANEL: PANEL.read_bytes()}
    digests = {p: hashlib.md5(b).hexdigest() for p, b in backups.items()}

    rc, out = run_check()
    if rc != 0:
        print("基线就是红的，先修基线")
        print(out[-1500:])
        return 1
    print("基线：绿")

    ok_all = True
    try:
        for name, target, old, new, expected in CASES:
            text = backups[target].decode("utf-8")
            if text.count(old) != 1:
                print(f"★ 锚点不唯一或没命中（{text.count(old)} 处），注入无效：「{name}」")
                return 1
            target.write_bytes(text.replace(old, new, 1).encode("utf-8"))

            rc, out = run_check()
            got = failed_cases(out)
            extra = [item for item in got if not any(item.startswith(e) for e in expected)]
            missing = [e for e in expected if not any(item.startswith(e) for item in got)]
            hit = rc != 0 and not extra and not missing
            print(f"{'命中' if hit else '★ 没打中'}  注入「{name}」 rc={rc} 红={got}")
            if not hit:
                if extra:
                    print("   多红了（意料之外）：", extra)
                if missing:
                    print("   少红了（没拦住）：", missing)
                print(out[-900:])
                ok_all = False
                break

            target.write_bytes(backups[target])
    finally:
        for path, data in backups.items():
            path.write_bytes(data)

    rc, out = run_check()
    same = all(hashlib.md5(p.read_bytes()).hexdigest() == d for p, d in digests.items())
    print(f"还原后复跑：rc={rc} 逐字节一致={same}")
    if rc != 0 or not same:
        ok_all = False
    return 0 if ok_all else 1


if __name__ == "__main__":
    sys.exit(main())
