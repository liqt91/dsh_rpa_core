"""M115 负向验证：浮层「还原窗口后被遮挡」这条判据拦不拦得住。

三段各自打一个要害，红的时候还必须红在**对应的那句断言**上（同一个 check 里四条断言，
只看 check 名不足以证明打中了哪一处）：

  1. 拆掉 resize 监听      → 「还原后仍在视口外」
  2. 拆掉 hidden 守卫      → 「浮层关着也被 resize 摆了位置」
  3. 改成每次重置左上角    → 「视口没变小也把浮层挪了」

注入必须保持 JS 合法（注释掉 / 改条件），否则红的是语法错。
每条注完按字节还原，最后 md5 对回并复跑一次。

用法：./.venv/Scripts/python.exe .harness/spike/negative_m115_float_resize.py
"""

from __future__ import annotations

import hashlib
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = next(p for p in HERE.parents if (p / "src" / "rpa_core").is_dir())
MAIN = REPO / "apps" / "editor" / "gui" / "src" / "main.js"
CHECK = REPO / "scripts" / "check_param_form_ui.mjs"

SENTINEL = "M115-NEG-SENTINEL"
CHECK_NAME = "浮层：最大化时拖到最右，还原窗口后自动夹回视口内"

CASES = [
    (
        "拆掉 resize 监听",
        "  window.addEventListener?.('resize', clampFloatIntoView)",
        "  // window.addEventListener?.('resize', clampFloatIntoView)",
        "还原后仍在视口外",
    ),
    (
        "拆掉 hidden 守卫",
        "  if (!el.float || el.float.hidden === true) return",
        "  if (!el.float) return",
        "浮层关着也被 resize 摆了位置",
    ),
    (
        "每次重置左上角（不再保留用户位置）",
        "  setFloatPos(\n"
        "    Number.isFinite(left) ? left : FLOAT_MARGIN,\n"
        "    Number.isFinite(top) ? top : FLOAT_TOP,\n"
        "  )",
        "  setFloatPos(FLOAT_MARGIN, FLOAT_TOP)",
        "视口没变小也把浮层挪了",
    ),
    (
        "去掉退化视口（0×0）守卫",
        "  if (vw <= 0 || vh <= 0) return",
        "  if (vw < 0 || vh < 0) return",
        "0×0 视口把浮层甩到左上角了",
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
        print(f"[FAIL] 源码里残留哨兵 {SENTINEL}")
        return 2
    text = raw.decode("utf-8")
    before = hashlib.md5(raw).hexdigest()

    code, out = run_check()
    check("注入前基线是绿的", code == 0, f"rc={code}")
    if code != 0:
        print(out[-3000:])
        return 1

    for label, original, injected, expect_detail in CASES:
        check(f"[夹具] 锚点唯一：{label}", text.count(original) == 1, f"命中 {text.count(original)} 次")
        try:
            MAIN.write_bytes(text.replace(original, injected, 1).encode("utf-8"))
            code, out = run_check()
            check(f"{label} → 判据变红", code != 0, f"rc={code}")
            failed = [ln for ln in out.splitlines() if ln.startswith("FAIL ")]
            check(
                f"{label} → 红的是预期那条",
                len(failed) == 1 and CHECK_NAME in failed[0],
                f"实际红：{[ln.split(' — ')[0] for ln in failed]}",
            )
            check(
                f"{label} → 红在对应断言上",
                any(expect_detail in ln for ln in failed),
                failed[0] if failed else "没有 FAIL 行",
            )
            check(
                f"{label} → 汇总行也报 FAILED",
                "PARAM FORM UI CHECK FAILED" in out,
                out.strip().splitlines()[-1] if out.strip() else "无输出",
            )
        finally:
            MAIN.write_bytes(raw)

    after = hashlib.md5(MAIN.read_bytes()).hexdigest()
    check("逐字节还原", before == after, f"{before} vs {after}")
    code, out = run_check()
    check("还原后重新变绿", code == 0, f"rc={code}")
    if code != 0:
        print(out[-3000:])

    print("M115 NEGATIVE " + ("PASSED" if not failures else f"FAILED ({len(failures)})"))
    return 0 if not failures else 1


if __name__ == "__main__":
    sys.exit(main())
