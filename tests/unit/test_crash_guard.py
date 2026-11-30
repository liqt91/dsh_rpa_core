"""崩溃钩子 / 停滞诊断 / 遥测接口的判据（M111-S4）。"""

from __future__ import annotations

import json
import subprocess
import sys
import time
import types
from pathlib import Path

import pytest

from rpa_core import crash_guard
from rpa_core.crash_guard import (
    NoopTelemetrySink,
    crash_log_path,
    get_sink,
    install_crash_guard,
    report_stuck,
    set_sink,
    uninstall,
)
from rpa_core.stuck_check import StuckWatcher

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(autouse=True)
def _restore_hooks():
    yield
    uninstall()
    set_sink(NoopTelemetrySink())


def test_install_is_idempotent_and_targets_run_dir(tmp_path):
    first = install_crash_guard(tmp_path / "crash.log")
    second = install_crash_guard(tmp_path / "crash.log")
    assert first == second == tmp_path / "crash.log"
    assert sys.excepthook is crash_guard._hook
    assert "CRASH" not in first.read_text(encoding="utf-8")


def test_crash_log_path_override(monkeypatch, tmp_path):
    monkeypatch.setenv(crash_guard.CRASH_LOG_ENV, str(tmp_path / "custom.log"))
    assert crash_log_path() == tmp_path / "custom.log"
    assert crash_log_path(tmp_path / "run") == tmp_path / "run" / "crash.log"


def test_hook_writes_traceback_without_swallowing_original(tmp_path):
    install_crash_guard(tmp_path / "crash.log")
    seen = []
    emitted = []
    set_sink(types.SimpleNamespace(emit=lambda event, payload: emitted.append((event, payload))))
    original = crash_guard._original_excepthook
    crash_guard._original_excepthook = lambda *args: seen.append(args)
    try:
        try:
            raise ValueError("boom-from-hook")
        except ValueError:
            sys.excepthook(*sys.exc_info())
    finally:
        crash_guard._original_excepthook = original
    text = (tmp_path / "crash.log").read_text(encoding="utf-8")
    assert "CRASH unhandled exception" in text
    assert "ValueError: boom-from-hook" in text
    assert "Traceback (most recent call last)" in text
    assert len(seen) == 1
    assert any(
        event == "crash" and payload.get("type") == "ValueError" for event, payload in emitted
    )


def test_uncaught_exception_in_real_subprocess_writes_crash_log(tmp_path):
    """真进程未捕获异常 → crash.log 有栈（不是只测 hook 函数本身）。"""
    target = tmp_path / "crash.log"
    script = (
        "from rpa_core.crash_guard import install_crash_guard\n"
        f"install_crash_guard({str(target)!r})\n"
        "raise RuntimeError('real-subprocess-crash')\n"
    )
    proc = subprocess.run(
        [sys.executable, "-c", script],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    assert proc.returncode != 0
    text = target.read_text(encoding="utf-8")
    assert "RuntimeError: real-subprocess-crash" in text
    assert "Traceback (most recent call last)" in text


def test_stuck_watcher_reports_stall_only_once(tmp_path):
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    (run_dir / "events.jsonl").write_text('{"seq":1}\n', encoding="utf-8")
    seen, original, stuck_check = _patch_stuck_report()
    try:
        with StuckWatcher(run_dir, threshold_seconds=0.15, poll_seconds=0.05):
            time.sleep(0.55)
    finally:
        stuck_check.report_stuck = original
    assert len(seen) == 1
    assert seen[0][0] == run_dir
    assert "no event progress" in seen[0][1]


def _patch_stuck_report():
    """统一 patch stuck_check 的调用点（模块 import 时已绑定，patch crash_guard 无效）。"""
    from rpa_core import stuck_check

    seen: list[tuple[Path, str]] = []
    original = stuck_check.report_stuck
    stuck_check.report_stuck = lambda run, detail: seen.append((run, detail))
    return seen, original, stuck_check


def test_stuck_watcher_resets_on_event_progress(tmp_path):
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    events = run_dir / "events.jsonl"
    events.write_text("x", encoding="utf-8")  # 必须单调递增：首轮写 2 字节 > 1
    seen, original, stuck_check = _patch_stuck_report()
    try:
        with StuckWatcher(run_dir, threshold_seconds=0.3, poll_seconds=0.05):
            for i in range(5):
                time.sleep(0.12)
                events.write_text("x" * (i + 2), encoding="utf-8")
    finally:
        stuck_check.report_stuck = original
    assert seen == []


def test_stuck_watcher_skips_paused_and_terminal(tmp_path):
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    (run_dir / "events.jsonl").write_text("start", encoding="utf-8")
    (run_dir / "control.json").write_text(json.dumps({"pause": True}), encoding="utf-8")
    seen, original, stuck_check = _patch_stuck_report()
    try:
        with StuckWatcher(run_dir, threshold_seconds=0.1, poll_seconds=0.03):
            time.sleep(0.3)
            (run_dir / "control.json").write_text(json.dumps({"pause": False}), encoding="utf-8")
            (run_dir / "result.json").write_text("{}", encoding="utf-8")
            time.sleep(0.3)
    finally:
        stuck_check.report_stuck = original
    assert seen == []


def test_report_stuck_appends_to_crash_log(tmp_path):
    report_stuck(tmp_path, "probe detail")
    text = (tmp_path / "crash.log").read_text(encoding="utf-8")
    assert "STUCK probe detail" in text


def test_telemetry_default_is_noop_without_outbound_call(monkeypatch):
    assert isinstance(get_sink(), NoopTelemetrySink)

    def _forbidden(*args, **kwargs):
        raise AssertionError("默认遥测不得发起出站调用")

    import socket

    monkeypatch.setattr(socket, "socket", _forbidden)
    get_sink().emit("crash", {"message": "probe"})


def test_telemetry_sink_is_pluggable(tmp_path):
    seen = []
    set_sink(types.SimpleNamespace(emit=lambda event, payload: seen.append((event, payload))))
    install_crash_guard(tmp_path / "crash.log")
    report_stuck(tmp_path, "with sink")
    assert ("stuck", {"detail": "with sink"}) in seen


def test_faulthandler_enabled_on_install():
    """C 级信号崩溃的栈也要落同一文件——静态形状判据（真 SIGSEGV 单测不稳）。"""
    source = (Path(crash_guard.__file__)).read_text(encoding="utf-8")
    assert "faulthandler.enable(file=_crash_stream)" in source
    assert "faulthandler.disable()" in source  # uninstall 必须成对还原


def test_cli_installs_crash_guard_in_both_branches():
    """GUI Popen 与 CLI 直跑都走 cli.py run；两个分支都装才算覆盖两条路径。"""
    source = (ROOT / "src" / "rpa_core" / "cli.py").read_text(encoding="utf-8")
    assert source.count('install_crash_guard(run_dir / "crash.log")') == 2
    assert source.count("with RunLogger(run_dir) as log, StuckWatcher(run_dir):") == 2
