"""M114 负向验证：菜单落位 / 冗余章节标题 三条新判据真的拦得住。

做法照既有规矩：**按字节备份 → 注入一处合法语法改动 → 跑判据必须变红且红的正是
那一条 → 逐字节还原 → md5 对回**。注入必须让被改文件仍然是合法 JS，否则红的是
语法错，看着像判据灵、其实什么都没验到。

判据清单（scripts/check_element_library.mjs）：
  1. 「⋯」菜单贴按钮右对齐展开，不再被底栏高度顶出窗口
  2. 菜单贴底向上翻、贴右收进视口
  3. 清单不再有「已有资产」章节标题

用法：./.venv/Scripts/python.exe .harness/spike/negative_m113_menu.py
退出码 0 = 三条注入全被抓住且还原干净。
"""

from __future__ import annotations

import hashlib
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = next(p for p in HERE.parents if (p / "src" / "rpa_core").is_dir())
MAIN = REPO / "apps" / "editor" / "gui" / "src" / "main.js"
CHECK = REPO / "scripts" / "check_element_library.mjs"

SENTINEL = "M114-NEG-SENTINEL"

# (标签, 原文, 注入后, 期望出现在 FAIL 行里的判据名)
CASES = [
    (
        "菜单左对齐（丢掉右对齐换算）",
        "  let left = anchor.point ? anchor.left : anchor.right - w",
        "  let left = anchor.left",
        "「⋯」菜单贴按钮右对齐展开",
    ),
    (
        "不给上翻出口（放不下也硬往下展开）",
        "  if (vh && top + h > vh - pad) top = anchor.point ? vh - h - pad : anchor.top - h - gap",
        "  if (false) top = -1",
        "菜单贴底向上翻、贴右收进视口",
    ),
    (
        "把「已有资产」章节标题塞回去",
        "    for (const bucket of elementTreeBuckets(pickGroups, assets)) {",
        "    el.elemBody.append(mk('div', 'elemHead', '已有资产'))\n"
        "    for (const bucket of elementTreeBuckets(pickGroups, assets)) {",
        "清单不再有「已有资产」章节标题",
    ),
]

failures: list[str] = []


def check(label: str, ok: bool, detail: str = "") -> None:
    print(f"[{'PASS' if ok else 'FAIL'}] {label}" + (f"  {detail}" if detail else ""))
    if not ok:
        failures.append(label)


def run_check() -> tuple[int, str]:
    completed = subprocess.run(
        ["node", str(CHECK)], cwd=REPO, capture_output=True, text=True, encoding="utf-8"
    )
    return completed.returncode, (completed.stdout or "") + (completed.stderr or "")


def main() -> int:
    raw = MAIN.read_bytes()
    if SENTINEL.encode() in raw:
        print(f"[FAIL] 源码里残留哨兵 {SENTINEL} —— 上次注入没收干净，先人工确认")
        return 2
    text = raw.decode("utf-8")
    before = hashlib.md5(raw).hexdigest()

    code, out = run_check()
    check("注入前基线是绿的", code == 0, f"rc={code}")
    if code != 0:
        print(out[-2000:])
        return 1

    for label, original, injected, expect in CASES:
        check(f"[夹具] 锚点唯一：{label}", text.count(original) == 1, f"命中 {text.count(original)} 次")
        try:
            MAIN.write_bytes(text.replace(original, injected, 1).encode("utf-8"))
            code, out = run_check()
            check(f"{label} → 判据变红", code != 0, f"rc={code}")
            failed_lines = [ln for ln in out.splitlines() if ln.startswith("FAIL ")]
            check(
                f"{label} → 红的是预期那条",
                any(expect in ln for ln in failed_lines),
                f"实际红：{[ln.split(' — ')[0] for ln in failed_lines]}",
            )
            check(
                f"{label} → 汇总行也报 FAILED",
                "ELEMENT LIBRARY CHECK FAILED" in out,
                out.strip().splitlines()[-1] if out.strip() else "无输出",
            )
            # 注入必须是合法 JS：真错了会让所有用例一起红，那是语法错不是判据灵。
            check(f"{label} → 没有连带全体变红", len(failed_lines) <= 3, f"红了 {len(failed_lines)} 条")
        finally:
            MAIN.write_bytes(raw)

    after = hashlib.md5(MAIN.read_bytes()).hexdigest()
    check("逐字节还原", before == after, f"{before} vs {after}")
    code, out = run_check()
    check("还原后重新变绿", code == 0, f"rc={code}")
    if code != 0:
        print(out[-2000:])

    print("M114 NEGATIVE " + ("PASSED" if not failures else f"FAILED ({len(failures)})"))
    return 0 if not failures else 1


if __name__ == "__main__":
    sys.exit(main())
