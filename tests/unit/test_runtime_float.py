"""M112-S1：运行时浮窗状态计算与 --float 开关判据。"""

import argparse
import sys
from pathlib import Path

import pytest

from rpa_core.runtime_float import (
    FloatProgress,
    compute_progress,
    format_progress_lines,
    tick_elapsed,
)

_ROOT = Path(__file__).resolve().parents[2]
_API_PY = _ROOT / "apps" / "editor" / "api" / "api.py"


def _evt(kind, *, node="n1", command="web.click", payload=None, status=None):
    data = {}
    if command is not None:
        data["command"] = command
    if status is not None:
        data["status"] = status
    if payload is not None:
        data = payload
    return {"type": kind, "node_id": node, "payload": data}


def test_empty_events_give_zero_progress():
    assert compute_progress([], total=3, elapsedSec=0) == FloatProgress(
        stepIndex=0, total=3, activeCommand=None, elapsedSec=0, status="running"
    )


def test_step_started_lights_current_command():
    events = [_evt("stepStarted", node="n2", command="desktop.click")]
    assert compute_progress(events, total=5, elapsedSec=7) == FloatProgress(
        stepIndex=0,
        total=5,
        activeCommand="desktop.click",
        elapsedSec=7,
        status="running",
    )


def test_completed_step_counts_and_clears_active():
    events = [
        _evt("stepStarted", node="n1", command="web.click"),
        _evt("stepCompleted", node="n1", payload={"attempt": 1, "durationMs": 12}),
    ]
    assert compute_progress(events, total=4, elapsedSec=2) == FloatProgress(
        stepIndex=1, total=4, activeCommand=None, elapsedSec=2, status="running"
    )


def test_failed_step_clears_active_without_counting():
    events = [
        _evt("stepStarted", node="n1", command="data.log"),
        _evt("stepFailed", node="n1", payload={"code": "E"}),
    ]
    assert compute_progress(events, total=2) == FloatProgress(
        stepIndex=0, total=2, activeCommand=None, elapsedSec=0, status="running"
    )


def test_retry_does_not_double_count():
    events = [
        _evt("stepStarted", node="n1", command="web.click"),
        _evt("stepAttemptStarted", node="n1", payload={"attempt": 1}),
        _evt("stepRetried", node="n1", payload={"attempt": 2}),
        _evt("stepCompleted", node="n1", payload={"attempt": 2}),
    ]
    got = compute_progress(events, total=1)
    assert got.stepIndex == 1
    assert got.activeCommand is None


def test_pause_and_resume_drive_status():
    paused = compute_progress([_evt("runPaused", node=None, payload={"reason": "user"})], total=3)
    assert paused.status == "paused"
    resumed = compute_progress(
        [
            _evt("runPaused", node=None, payload={"reason": "user"}),
            _evt("runResumed", node=None, payload={}),
        ],
        total=3,
    )
    assert resumed.status == "running"


def test_run_finished_uses_payload_status():
    events = [_evt("runFinished", node=None, payload={"status": "failed"})]
    assert compute_progress(events, total=3).status == "failed"
    # 缺省 status 时回落到 succeeded（与 orchestrator 的默认一致）
    fallback = compute_progress([_evt("runFinished", node=None, payload={})], total=3)
    assert fallback.status == "succeeded"


def test_total_is_caller_supplied_not_derived_from_events():
    """事件里没有节点数；total 必须是调用方给的计划数，不从 step 事件猜。"""
    events = [_evt("stepStarted")]
    assert compute_progress(events, total=99).total == 99
    assert compute_progress(events, total=1).total == 1


def test_tick_elapsed_paused_does_not_grow():
    assert tick_elapsed(0, paused=False) == 1
    assert tick_elapsed(9, paused=False) == 10
    assert tick_elapsed(9, paused=True) == 9


def test_format_progress_lines_exact():
    progress = FloatProgress(
        stepIndex=2, total=7, activeCommand="web.click", elapsedSec=65, status="running"
    )
    assert format_progress_lines(progress, workflowName="签到流程") == (
        "签到流程",
        "已完成 2 / 共 7 步 · 当前：web.click",
        "运行时长 01:05",
    )


def test_format_progress_lines_no_active_command():
    progress = FloatProgress(
        stepIndex=3, total=3, activeCommand=None, elapsedSec=0, status="succeeded"
    )
    lines = format_progress_lines(progress, workflowName="清理")
    assert lines[1] == "已完成 3 / 共 3 步 · 当前：（无）"
    assert lines[2] == "运行时长 00:00"


def test_float_flag_defaults_off(monkeypatch):
    """`rpa-core run <flow>` 不带 --float 时 args.float 必须是 False。"""
    from rpa_core import cli

    captured = {}

    class _Stop(Exception):
        pass

    original = argparse.ArgumentParser.parse_args

    def spy(self, *args, **kwargs):
        captured["ns"] = original(self, *args, **kwargs)
        raise _Stop()

    monkeypatch.setattr(argparse.ArgumentParser, "parse_args", spy)
    monkeypatch.setattr(sys, "argv", ["rpa-core", "run", "flow.json"])
    with pytest.raises(_Stop):
        cli.main()
    assert captured["ns"].float is False

    # 带开关时必须为 True（同一解析入口，证明开关确实接在 run 上）
    captured.clear()
    monkeypatch.setattr(sys, "argv", ["rpa-core", "run", "flow.json", "--float"])
    with pytest.raises(_Stop):
        cli.main()
    assert captured["ns"].float is True


def test_float_flag_not_accepted_by_resume(monkeypatch):
    """--float 只属于 run；resume 是调试行为，不该带这个开关。"""
    from rpa_core import cli

    monkeypatch.setattr(
        sys, "argv", ["rpa-core", "resume", "flow.json", "--run-id", "x", "--float"]
    )
    with pytest.raises(SystemExit) as exc:
        cli.main()
    assert exc.value.code == 2


def test_gui_start_run_float_flag_is_opt_in():
    """--float 是**可选**的：只有 show_float=True（定时/后台正式运行）才传。

    旧断言写于 show_float 参数还不存在的时候（「GUI 发起的是调试，命令行里不得出现
    --float」），参数一加上它就恒红。行为层的两种取值（默认不传 / show_float=True 传）
    由 tests/contract/test_editor_breakpoints.py 用真 handler + 替身子进程钉住，
    这里只守「开关还在、且是 opt-in」这一层结构。
    """
    source = _API_PY.read_text(encoding="utf-8")
    marker = '@api_method("rpa.startRun")'
    assert source.count(marker) == 1
    body = source.split(marker, 1)[1]
    # 到下一个 api_method 装饰器为止，就是 start_run 的函数体
    body = body.split("\n@api_method(", 1)[0]
    assert '"run",' in body
    assert "show_float: bool = False" in body, "show_float 开关没了（浮窗退化成永远开/永远关）"
    assert "if show_float:" in body, "--float 没有挂在 show_float 分支下：调试也会弹浮窗"
    # 传参动作必须出现在 if 之后，不能在它之前就无条件拼进 argv
    assert body.index("if show_float:") < body.index('"--float"'), "--float 在开关判断之前就拼了"
