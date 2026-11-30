"""M112-S2 负向验证：注入破坏窗口判据，证明它们真的会红。

注入点：窗口标志 / BUTTON 子窗 / 躲鼠标定时器 / 替身绘制行数 / 收窗。
纪律：哨兵自检 / try-finally 还原 / 锚点整行唯一 / 期望失败集按推理补全 /
元验证绿 / md5 还原。元验证目标选 S1 判据（不依赖窗口实现）。
"""

from __future__ import annotations

import hashlib
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
WINDOW = ROOT / "src" / "rpa_core" / "runtime_float_window.py"
TEST = ROOT / "tests" / "unit" / "test_runtime_float_window.py"
PY = ROOT / ".venv" / "Scripts" / "python.exe"

_TARGET = "tests/unit/test_runtime_float_window.py"
_META = "tests/unit/test_runtime_float.py"

EX_TOPMOST = "            win32con.WS_EX_TOPMOST"
BUTTON_SLOT = (
    "        if not self._hfont:\n"
    "            self._hfont = win32gui.GetStockObject(_STOCK_GUI_FONT)\n"
    "        win32gui.InvalidateRect(hwnd, None, True)"
)
DRAW_LINE = (
    '                        kit.draw_text('
    'hdc, text, (_TEXT_X, y, _TEXT_W, height), (30, 30, 30))'
)
CLOSE_LINE = "            win32gui.DestroyWindow(hwnd)"

SENTINELS = (EX_TOPMOST, BUTTON_SLOT, DRAW_LINE, CLOSE_LINE)


def md5(path: Path) -> str:
    return hashlib.md5(path.read_bytes()).hexdigest()


def refresh_backups():
    return {p: p.read_bytes() for p in (WINDOW, TEST)}


def restore(backups):
    for path, raw in backups.items():
        path.write_bytes(raw)


def fail(msg):
    print(f"NEGATIVE FAILED: {msg}")
    raise SystemExit(1)


def inject(path: Path, anchor: str, replacement: str):
    raw = path.read_text(encoding="utf-8")
    count = raw.count(anchor)
    if count != 1:
        fail(f"anchor not unique in {path.name}: {count} for {anchor[:50]!r}")
    path.write_text(raw.replace(anchor, replacement, 1), encoding="utf-8", newline="\n")


def run_pytest(target: str):
    proc = subprocess.run(
        [str(PY), "-m", "pytest", target, "-q"],
        cwd=ROOT, capture_output=True, text=True, timeout=180,
    )
    out = proc.stdout + proc.stderr
    failed = set(re.findall(r"FAILED \S+::(\w+)", out))
    errors = set(re.findall(r"^ERROR \S+::(\w+)", out, flags=re.MULTILINE))
    return proc.returncode, failed, errors, out


def check(name, edits, expected_failed):
    backups = refresh_backups()
    try:
        for path, anchor, replacement in edits:
            inject(path, anchor, replacement)
        rc, failed, errors, out = run_pytest(_TARGET)
        if rc == 0:
            fail(f"{name}: injected but all green")
        if errors:
            fail(f"{name}: collection ERROR (语法破坏?):\n{out[-1200:]}")
        if failed != expected_failed:
            fail(
                f"{name}: failed set mismatch\n"
                f"  expected={sorted(expected_failed)}\n  actual={sorted(failed)}\n{out[-1200:]}"
            )
        mrc, mfailed, merrors, mout = run_pytest(_META)
        if mrc != 0:
            fail(f"{name}: meta test red (系统整体崩):\n{mout[-1200:]}")
        print(f"  {name}: rc={rc} red={sorted(failed)} meta_green=True")
    finally:
        restore(backups)


def main():
    for path in (WINDOW, TEST):
        if not path.is_file():
            fail(f"missing {path}")
    raw = WINDOW.read_text(encoding="utf-8")
    for marker in SENTINELS:
        if marker not in raw:
            fail(f"sentinel missing: {marker[:50]!r}")

    before = {p: md5(p) for p in (WINDOW, TEST)}

    # N1：去掉 TOPMOST 标志 ⇒ 形状判据红（替身判据不关心 ex_style，仍绿）
    check(
        "N1 去置顶标志",
        [(WINDOW, EX_TOPMOST, "            0  # topmost removed")],
        {"test_window_shape_has_no_button_no_avoid_timer"},
    )

    # N2：给窗口建一个 BUTTON 子窗 ⇒ 形状判据红
    check(
        "N2 塞进按钮",
        [
            (
                WINDOW,
                BUTTON_SLOT,
                BUTTON_SLOT
                + '\n        win32gui.CreateWindowEx('
                '0, "BUTTON", "", 0, 0, 0, 1, 1, hwnd, 0, 0, None)',
            )
        ],
        {"test_window_shape_has_no_button_no_avoid_timer"},
    )

    # N3：把绘制从三行改成一行 ⇒ 替身绘制判据 + 复用原语形状判据都红
    # （后者也断言源码里有 kit.draw_text 调用）
    check(
        "N3 绘制行数打掉",
        [(WINDOW, DRAW_LINE, "                        pass  # draw disabled")],
        {"test_wm_paint_draws_three_lines", "test_reuses_capture_kit_primitives_not_capture_float"},
    )

    # N4：WM_CLOSE 不销毁窗口 ⇒ 收窗判据红
    check(
        "N4 关窗不销毁",
        [(WINDOW, CLOSE_LINE, "            pass  # no destroy")],
        {"test_status_message_invalidates_and_hide_closes"},
    )

    after = {p: md5(p) for p in (WINDOW, TEST)}
    if before != after:
        fail(f"md5 mismatch after restore\nbefore={before}\nafter={after}")
    print(f"S2 NEGATIVE PASSED (4/4); md5 restored: {after[WINDOW][:12]}")


if __name__ == "__main__":
    main()
