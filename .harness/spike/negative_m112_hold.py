"""M112-hold 负向验证：注入破坏收尾倒计时，证明判据真的会红。

纪律：哨兵 / try-finally / 锚点整行唯一 / 期望失败集按数据流推理补全 /
元验证绿 / md5 还原。元验证选 S1 纯函数判据（不依赖 driver 的 hold 逻辑）。
"""

from __future__ import annotations

import hashlib
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DRIVER = ROOT / "src" / "rpa_core" / "runtime_float.py"
PY = ROOT / ".venv" / "Scripts" / "python.exe"

_TARGET = "tests/unit/test_runtime_float_hold.py"
_META = "tests/unit/test_runtime_float.py"

HOLD_CALL = "        remaining, step = hold_steps(self._hold_seconds)"
STEPS_CEIL = "    remaining = int(math.ceil(holdSeconds))"
LABEL_DEFAULT = '    return _HOLD_LABELS.get(status, "运行结束")'
FINAL_RETURN = (
    '        return "unknown" if self._progress.status == "running" '
    "else self._progress.status"
)
SESSION_FINISH = "        driver.finish()"
FINISH_IDEM = (
    "        self._thread = None\n"
    "        if self._closed:\n"
    "            return\n"
    "        final = status or self._final_status()\n"
)

SENTINELS = (HOLD_CALL, STEPS_CEIL, LABEL_DEFAULT, FINAL_RETURN, SESSION_FINISH)


def md5(path: Path) -> str:
    return hashlib.md5(path.read_bytes()).hexdigest()


def fail(msg):
    print(f"NEGATIVE FAILED: {msg}")
    raise SystemExit(1)


def inject(path: Path, anchor: str, replacement: str):
    raw = path.read_text(encoding="utf-8")
    count = raw.count(anchor)
    if count != 1:
        fail(f"anchor not unique in {path.name}: {count} for {anchor[:60]!r}")
    path.write_text(raw.replace(anchor, replacement, 1), encoding="utf-8", newline="\n")


def run_pytest(target: str):
    proc = subprocess.run(
        [str(PY), "-m", "pytest", target, "-q"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=300,
    )
    out = proc.stdout + proc.stderr
    failed = set(re.findall(r"FAILED \S+::(\w+)", out))
    errors = set(re.findall(r"^ERROR \S+::(\w+)", out, flags=re.MULTILINE))
    return proc.returncode, failed, errors, out


def check(name, anchor, replacement, expected_failed):
    backup = DRIVER.read_bytes()
    try:
        inject(DRIVER, anchor, replacement)
        rc, failed, errors, out = run_pytest(_TARGET)
        if rc == 0:
            fail(f"{name}: injected but all green")
        if errors:
            fail(f"{name}: collection ERROR (语法破坏?):\n{out[-1200:]}")
        if failed != expected_failed:
            fail(
                f"{name}: failed set mismatch\n"
                f"  expected={sorted(expected_failed)}\n"
                f"  actual={sorted(failed)}\n{out[-1500:]}"
            )
        mrc, _mf, _me, mout = run_pytest(_META)
        if mrc != 0:
            fail(f"{name}: meta test red:\n{mout[-1200:]}")
        print(f"  {name}: red={sorted(failed)} meta_green=True")
    finally:
        DRIVER.write_bytes(backup)


def main():
    if not DRIVER.is_file():
        fail(f"missing {DRIVER}")
    raw = DRIVER.read_text(encoding="utf-8")
    for marker in SENTINELS:
        if marker not in raw:
            fail(f"sentinel missing: {marker[:60]!r}")
    if raw.count(FINISH_IDEM) != 1:
        fail(f"FINISH_IDEM not unique: {raw.count(FINISH_IDEM)}")

    before = md5(DRIVER)

    # N1：倒计时被关掉（remaining 恒 0）⇒ 所有「有倒计时」判据红
    check(
        "N1 关掉倒计时",
        HOLD_CALL,
        "        remaining, step = (0, 0.0)  # hold disabled",
        {
            "test_finish_counts_down_then_hides",
            "test_finish_keeps_progress_lines_and_replaces_only_duration",
            "test_finish_uses_event_status",
            "test_finish_without_terminal_event_says_ended",
            "test_float_session_goes_through_countdown",
        },
    )

    # N2：格数恒为 1（5 秒变 1 格）⇒ 格数纯函数 + 递减判据红
    check(
        "N2 格数恒为 1",
        STEPS_CEIL,
        "    remaining = 1",
        {
            "test_hold_steps_five_seconds_is_five_ticks",
            "test_finish_counts_down_then_hides",
        },
    )

    # N3：状态文案全糊成「运行成功」⇒ 映射与 failed 判据红
    check(
        "N3 状态文案糊弄",
        LABEL_DEFAULT,
        '    return "运行成功"',
        {
            "test_status_label_maps_terminal_states",
            "test_format_hold_line_is_exact",
            "test_finish_uses_event_status",
            "test_finish_without_terminal_event_says_ended",
        },
    )

    # N4：无终态也报成功（撒谎）⇒ 两条终态判据红
    check(
        "N4 无终态报成功",
        FINAL_RETURN,
        '        return "succeeded"',
        {
            "test_finish_uses_event_status",
            "test_finish_without_terminal_event_says_ended",
        },
    )

    # N5：float_session 直接收窗（不走倒计时）⇒ 短流程看得见那条红
    check(
        "N5 退出直接收窗",
        SESSION_FINISH,
        "        driver.stop()",
        {"test_float_session_goes_through_countdown"},
    )

    # N6：重复 finish 不拦 ⇒ 会多倒计时一次（多挂 5 秒）
    check(
        "N6 finish 不幂等",
        FINISH_IDEM,
        "        self._thread = None\n        final = status or self._final_status()\n",
        {"test_finish_is_idempotent"},
    )

    after = md5(DRIVER)
    if before != after:
        fail(f"md5 not restored: {before} -> {after}")
    print(f"ALL NEGATIVE CHECKS PASSED (md5 restored {after})")


if __name__ == "__main__":
    main()
