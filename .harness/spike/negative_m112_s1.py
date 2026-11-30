"""M112-S1 负向验证：注入破坏判据，证明它们真的会红。

纪律：哨兵自检 / try-finally 逐字节还原 / 锚点整行唯一 / 期望失败集按推理补全 /
每组元验证绿（证明不是全局崩）/ md5 还原一致。不接管道。
"""

from __future__ import annotations

import hashlib
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
FLOAT = ROOT / "src" / "rpa_core" / "runtime_float.py"
CLI = ROOT / "src" / "rpa_core" / "cli.py"
TEST = ROOT / "tests" / "unit" / "test_runtime_float.py"
PY = ROOT / ".venv" / "Scripts" / "python.exe"

_TARGET = "tests/unit/test_runtime_float.py"
_META = "tests/unit/test_run_log.py"

COUNT_LINE = "            step_index += 1"
ACTIVE_LINE = "            active_command = payload.get(\"command\")"
TICK_LINE = "    return elapsedSec if paused else elapsedSec + 1"
CLI_FLAG = (
    '            sub.add_argument(\n'
    '                "--float", action="store_true",\n'
    '                help="运行时显示桌面置顶进度浮窗（M112；默认关，页面内调试不传）",\n'
    '            )'
)

SENTINELS = (COUNT_LINE, ACTIVE_LINE, TICK_LINE, CLI_FLAG)


def md5(path: Path) -> str:
    return hashlib.md5(path.read_bytes()).hexdigest()


def refresh_backups():
    return {p: p.read_bytes() for p in (FLOAT, CLI, TEST)}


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


def check(name, edits, expected_failed, *, meta_ok=True):
    backups = refresh_backups()
    try:
        for path, anchor, replacement in edits:
            inject(path, anchor, replacement)
        rc, failed, errors, out = run_pytest(_TARGET)
        if rc == 0:
            fail(f"{name}: injected but all green (判据没打中)")
        if errors:
            fail(f"{name}: collection/session ERROR (注入语法破坏?):\n{out[-1200:]}")
        if failed != expected_failed:
            fail(
                f"{name}: failed set mismatch\n"
                f"  expected={sorted(expected_failed)}\n  actual={sorted(failed)}\n{out[-1200:]}"
            )
        if meta_ok:
            mrc, mfailed, merrors, mout = run_pytest(_META)
            if mrc != 0:
                fail(f"{name}: meta test red (系统整体崩而非新判据):\n{mout[-1200:]}")
        print(f"  {name}: rc={rc} red={sorted(failed)} meta_green={meta_ok}")
    finally:
        restore(backups)


def main():
    for path in (FLOAT, CLI, TEST):
        if not path.is_file():
            fail(f"missing {path}")
    raw = "\n".join(p.read_text(encoding="utf-8") for p in (FLOAT, CLI, TEST))
    for marker in SENTINELS:
        if marker not in raw:
            fail(f"sentinel missing: {marker[:50]!r}")

    before = {p: md5(p) for p in (FLOAT, CLI, TEST)}

    # N1：删掉 --float 开关 ⇒ run 的 Namespace 没这个属性，默认值判据红。
    # resume 拒绝判据仍绿：resume 从来不接受 --float，删 run 的开关不影响它。
    check(
        "N1 删 --float 开关",
        [(CLI, CLI_FLAG, "")],
        {"test_float_flag_defaults_off"},
    )

    # N2：关掉 stepCompleted 计数 ⇒ 只有走 compute_progress 的计数判据红；
    # format_progress_lines 两条直接构造 FloatProgress，不经计算层，仍然绿。
    check(
        "N2 关步数计数",
        [(FLOAT, COUNT_LINE, "            pass  # count disabled")],
        {
            "test_completed_step_counts_and_clears_active",
            "test_retry_does_not_double_count",
        },
    )

    # N3：关掉 activeCommand 点亮 ⇒ 只看 stepStarted 后仍亮着的那条红；
    # 完成/失败后立即熄灭的判据本来期望 None，关掉点亮不影响它们。
    check(
        "N3 关当前节点点亮",
        [(FLOAT, ACTIVE_LINE, "            active_command = None")],
        {"test_step_started_lights_current_command"},
    )

    # N4：暂停时照常累加 ⇒ tick 判据红
    check(
        "N4 暂停仍计时",
        [(FLOAT, TICK_LINE, "    return elapsedSec + 1")],
        {"test_tick_elapsed_paused_does_not_grow"},
    )

    after = {p: md5(p) for p in (FLOAT, CLI, TEST)}
    if before != after:
        fail(f"md5 mismatch after restore\nbefore={before}\nafter={after}")
    print(f"S1 NEGATIVE PASSED (4/4); md5 restored: {after[TEST][:12]}")


if __name__ == "__main__":
    main()
