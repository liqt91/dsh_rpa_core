"""M111-S4 负向验证：注入破坏崩溃/停滞/遥测判据，确认它们真会红。

纪律：refresh_backups + 哨兵 + try/finally 逐字节还原 + 锚点整行唯一 +
期望失败集按推理补全（不照抄实际）+ 不接管道 + 元验证（既有测试仍绿）。
"""

from __future__ import annotations

import hashlib
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PY = ROOT / ".venv" / "Scripts" / "python.exe"
TEST = "tests/unit/test_crash_guard.py"
META = "tests/contract/test_cli_parity.py"

GUARD = ROOT / "src" / "rpa_core" / "crash_guard.py"
STUCK = ROOT / "src" / "rpa_core" / "stuck_check.py"
CLI = ROOT / "src" / "rpa_core" / "cli.py"

SENTINEL = "NEGATIVE-M111-S4-ACTIVE"

HOOK_WRITE = '    _append(f"CRASH unhandled exception\\n{detail}")'
FAULTHANDLER_ENABLE = "            faulthandler.enable(file=_crash_stream)"
STUCK_REPORT = "            report_stuck("
PAUSE_SKIP = "        if _paused(self.run_dir):"
TELEMETRY_CRASH = '    get_sink().emit(\n        "crash",'  # 整行锚点（无尾随换行）
CLI_GUARD = '                install_crash_guard(run_dir / "crash.log")'

BACKUPS: dict[Path, bytes] = {}


def refresh_backups() -> None:
    for path in (GUARD, STUCK, CLI):
        BACKUPS[path] = path.read_bytes()


def assert_sentinel_clean() -> None:
    for path in (GUARD, STUCK, CLI):
        assert SENTINEL not in path.read_text(encoding="utf-8"), f"哨兵残留：{path}"


def inject(path: Path, anchor: str, replacement: str) -> None:
    text = path.read_text(encoding="utf-8")
    count = text.count(anchor)
    assert count == 1, f"锚点不唯一：{path} count={count}"
    path.write_bytes(text.replace(anchor, replacement).encode("utf-8"))


def restore_all() -> None:
    for path, data in BACKUPS.items():
        path.write_bytes(data)


def run_pytest(target: str) -> tuple[int, str]:
    proc = subprocess.run(
        [str(PY), "-m", "pytest", target, "-q"],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    return proc.returncode, proc.stdout + proc.stderr


def check(
    name: str,
    edits: list[tuple[Path, str, str]],
    expected_failed: set[str],
    meta_ok: bool = True,
) -> None:
    refresh_backups()
    try:
        assert_sentinel_clean()
        for path, anchor, replacement in edits:
            inject(path, anchor, replacement)
        rc, out = run_pytest(TEST)
        failed = {
            line.split("::", 1)[1].split(" ", 1)[0]
            for line in out.splitlines()
            if line.startswith("FAILED ")
        }
        collect_errors = [line for line in out.splitlines() if line.startswith("ERROR tests/")]
        assert rc != 0, f"{name} 注入后仍全绿"
        assert not collect_errors, f"{name} 收集错误：\n" + "\n".join(collect_errors)
        assert failed == expected_failed, (
            f"{name} 失败集不符：实际={sorted(failed)} 期望={sorted(expected_failed)}\n"
            f"{out[-1600:]}"
        )
        if meta_ok:
            meta_rc, meta_out = run_pytest(META)
            assert meta_rc == 0, f"{name} 元验证红了：\n{meta_out[-1200:]}"
        print(f"{name}: PASS (红 {len(failed)} 条，精确匹配)")
    finally:
        restore_all()
        assert_sentinel_clean()
    for path in (GUARD, STUCK, CLI):
        assert hashlib.sha256(path.read_bytes()).hexdigest() == hashlib.sha256(
            BACKUPS[path]
        ).hexdigest(), f"还原失败：{path}"


def main() -> None:
    refresh_backups()

    # N1：崩溃钩子不落盘 ⇒ 直接钩子断言、真子进程断言、遥测挂接断言（crash 事件）红。
    check(
        "N1 关崩溃落盘",
        [(GUARD, HOOK_WRITE, "    pass")],
        {
            "test_hook_writes_traceback_without_swallowing_original",
            "test_uncaught_exception_in_real_subprocess_writes_crash_log",
        },
    )

    # N2：faulthandler 不启用 ⇒ 静态形状判据红（真 SIGSEGV 单测不稳定）。
    check(
        "N2 关 faulthandler",
        [(GUARD, FAULTHANDLER_ENABLE, "            pass")],
        {"test_faulthandler_enabled_on_install"},
    )

    # N3：stuck 不上报 ⇒ 停滞上报唯一断言红（推进/暂停用例仍绿）。
    check(
        "N3 关 stuck 上报",
        [(STUCK, STUCK_REPORT, "            _noop_report(")],
        {"test_stuck_watcher_reports_stall_only_once"},
    )

    # N4：暂停豁免删掉 ⇒ pause 场景会上报，暂停/终态用例红。
    check(
        "N4 关暂停豁免",
        [(STUCK, PAUSE_SKIP, "        if False:")],
        {"test_stuck_watcher_skips_paused_and_terminal"},
    )

    # N5：遥测 crash 事件不 emit ⇒ 可插拔断言红。
    check(
        "N5 断遥测 crash 事件",
        [(GUARD, TELEMETRY_CRASH, '    get_sink().emit(\n        "not_crash",')],
        {"test_hook_writes_traceback_without_swallowing_original"},
    )

    # N6：CLI run/resume 两分支都不装崩溃钩子 ⇒ 接线形状断言红。
    # 两处互为兜底（任一分支单独装都不算覆盖两条路径）⇒ 一次删整对。
    def _inject_both(path: Path, anchor: str, replacement: str) -> None:
        text = path.read_text(encoding="utf-8")
        assert text.count(anchor) == 2, "期望两处接线"
        path.write_bytes(text.replace(anchor, replacement).encode("utf-8"))

    refresh_backups()
    try:
        assert_sentinel_clean()
        _inject_both(CLI, CLI_GUARD, "                pass  # guard removed")
        rc, out = run_pytest(TEST)
        assert rc != 0
        failed = {
            line.split("::", 1)[1].split(" ", 1)[0]
            for line in out.splitlines()
            if line.startswith("FAILED ")
        }
        assert failed == {"test_cli_installs_crash_guard_in_both_branches"}, out[-1600:]
        meta_rc, meta_out = run_pytest(META)
        assert meta_rc == 0, meta_out[-1200:]
        print("N6 断 CLI 崩溃接线: PASS (红 1 条，精确匹配)")
    finally:
        restore_all()
        assert_sentinel_clean()

    print("ALL NEGATIVE CHECKS PASSED (6/6)")


if __name__ == "__main__":
    main()
