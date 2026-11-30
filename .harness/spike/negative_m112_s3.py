"""M112-S3 负向验证：注入破坏驱动/收窗/CLI 接线判据，证明它们真的会红。

纪律：哨兵 / try-finally / 锚点整行唯一 / 期望失败集按数据流推理补全 /
元验证绿 / md5 还原。元验证目标选 S1 判据（不依赖 S3 驱动）。
"""

from __future__ import annotations

import hashlib
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DRIVER = ROOT / "src" / "rpa_core" / "runtime_float.py"
CLI = ROOT / "src" / "rpa_core" / "cli.py"
TEST = ROOT / "tests" / "unit" / "test_runtime_float_driver.py"
PY = ROOT / ".venv" / "Scripts" / "python.exe"

_TARGET = "tests/unit/test_runtime_float_driver.py"
_META = "tests/unit/test_runtime_float.py"

TICK_LINE = "        self._elapsed = tick_elapsed(self._elapsed, paused=self._is_paused())"
READ_LINE = "        events = self._read(self._run_dir)"
HIDE_LINE = "        self._window.hide()"
CLI_SESSION = "                    with float_session(float_driver):"

SENTINELS = (TICK_LINE, READ_LINE, HIDE_LINE, CLI_SESSION)


def md5(path: Path) -> str:
    return hashlib.md5(path.read_bytes()).hexdigest()


def refresh_backups():
    return {p: p.read_bytes() for p in (DRIVER, CLI, TEST)}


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
            fail(f"{name}: meta test red:\n{mout[-1200:]}")
        print(f"  {name}: rc={rc} red={sorted(failed)} meta_green=True")
    finally:
        restore(backups)


def main():
    for path in (DRIVER, CLI, TEST):
        if not path.is_file():
            fail(f"missing {path}")
    raw = DRIVER.read_text(encoding="utf-8")
    for marker in SENTINELS[:3]:
        if marker not in raw:
            fail(f"driver sentinel missing: {marker[:50]!r}")
    if CLI_SESSION not in CLI.read_text(encoding="utf-8"):
        fail("cli sentinel missing")

    before = {p: md5(p) for p in (DRIVER, CLI, TEST)}

    # N1：tick 不读 pause ⇒ 暂停不计时判据红
    check(
        "N1 暂停仍计时",
        [(DRIVER, TICK_LINE, "        self._elapsed = tick_elapsed(self._elapsed, paused=False)")],
        {"test_driver_tick_paused_does_not_grow"},
    )

    # N2：只读一次事件（tick 不重读）⇒ 事件推进判据红
    check(
        "N2 事件不重读",
        [(DRIVER, READ_LINE, "        events = []  # frozen snapshot")],
        {
            "test_driver_start_shows_first_frame_and_tick_updates",
            "test_driver_reads_events_each_tick",
        },
    )

    # N3：stop 不收窗 ⇒ 收窗两条判据红
    check(
        "N3 不收窗",
        [(DRIVER, HIDE_LINE, "        pass  # no hide")],
        {
            "test_driver_start_shows_first_frame_and_tick_updates",
            "test_driver_stop_is_idempotent",
            "test_float_session_hides_on_exception",
        },
    )

    # N4：CLI 不接 float_session ⇒ 接线形状判据红。
    # 注入必须是合法语法的精准放宽：把 with 换成等价的直接 await，保持后续缩进。
    check(
        "N4 断 CLI 接线",
        [
            (
                CLI,
                CLI_SESSION,
                "                    if False:\n                        raise AssertionError",
            )
        ],
        {"test_cli_float_wiring_shape"},
    )

    after = {p: md5(p) for p in (DRIVER, CLI, TEST)}
    if before != after:
        fail(f"md5 mismatch after restore\nbefore={before}\nafter={after}")
    print(f"S3 NEGATIVE PASSED (4/4); md5 restored: {after[DRIVER][:12]}")


if __name__ == "__main__":
    main()
