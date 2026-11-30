"""M112 收尾倒计时判据：run 结束后挂 N 秒再关窗（最短展示时长）。

维护者口径：「运行成功后挂 5 秒倒计时关闭」。实践上失败/取消更需要被看见，
所以终态通用，文案按状态区分。
"""

import json
import time

import pytest

from rpa_core.runtime_float import (
    HOLD_SECONDS,
    FloatDriver,
    float_session,
    format_hold_line,
    hold_steps,
    status_label,
)


class _FakeWindow:
    def __init__(self):
        self.shown = []
        self.updated = []
        self.hidden = 0

    def show(self, lines):
        self.shown.append(tuple(lines))

    def update(self, lines):
        self.updated.append(tuple(lines))

    def hide(self):
        self.hidden += 1


def _write_events(run_dir, events):
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / "events.jsonl").write_text(
        "".join(json.dumps(e, ensure_ascii=False) + "\n" for e in events),
        encoding="utf-8",
    )


def _finished(status):
    return [
        {"type": "stepStarted", "node_id": "n1", "payload": {"command": "web.click"}},
        {
            "type": "stepCompleted",
            "node_id": "n1",
            "payload": {"attempt": 1},
        },
        {"type": "runFinished", "node_id": None, "payload": {"status": status}},
    ]


def test_status_label_maps_terminal_states():
    assert status_label("succeeded") == "运行成功"
    assert status_label("failed") == "运行失败"
    assert status_label("cancelled") == "已取消"
    assert status_label("paused") == "已暂停"
    # 没见过的状态不许漏出英文原文
    assert status_label("unknown") == "运行结束"


def test_format_hold_line_is_exact():
    assert format_hold_line("succeeded", 5) == "运行成功 · 5 秒后关闭"
    assert format_hold_line("failed", 1) == "运行失败 · 1 秒后关闭"
    # 0 秒也得写「1 秒后关闭」，不能显示「0 秒后关闭」却还在
    assert format_hold_line("succeeded", 0) == "运行成功 · 1 秒后关闭"


def test_hold_steps_five_seconds_is_five_ticks():
    """5 秒必须正好 5 格、每格 1 秒——这是维护者要的观感，不能变成 1 格 5 秒。"""
    assert hold_steps(5.0) == (5, 1.0)
    assert hold_steps(0.3) == (1, 0.3)
    assert hold_steps(0) == (0, 0.0)
    assert hold_steps(-1) == (0, 0.0)


def test_default_hold_is_five_seconds():
    assert HOLD_SECONDS == 5.0


def test_finish_counts_down_then_hides(tmp_path):
    """倒计时真跑一遍：2 格 → 两次 update（2 秒后/1 秒后），最后收窗。"""
    run_dir = tmp_path / "run"
    _write_events(run_dir, _finished("succeeded"))
    window = _FakeWindow()
    driver = FloatDriver(
        window, run_dir=run_dir, workflowName="流程", total=1, hold_seconds=2.0
    )
    driver.start()
    driver.finish()
    assert [lines[2] for lines in window.updated] == [
        "运行成功 · 2 秒后关闭",
        "运行成功 · 1 秒后关闭",
    ]
    assert window.hidden == 1


def test_finish_keeps_progress_lines_and_replaces_only_duration(tmp_path):
    """倒计时只换第三行；流程名与步数那两行必须保持原样。"""
    run_dir = tmp_path / "run"
    _write_events(run_dir, _finished("succeeded"))
    window = _FakeWindow()
    driver = FloatDriver(
        window, run_dir=run_dir, workflowName="我的流程", total=1, hold_seconds=0.05
    )
    driver.start()
    driver.finish()
    first, second, third = window.updated[-1]
    assert first == "我的流程"
    assert second.startswith("已完成 1 / 共 1 步")
    assert third == "运行成功 · 1 秒后关闭"


def test_finish_uses_event_status(tmp_path):
    """终态取自 runFinished 事件，不是调用方传进来的。"""
    run_dir = tmp_path / "run"
    _write_events(run_dir, _finished("failed"))
    window = _FakeWindow()
    driver = FloatDriver(
        window, run_dir=run_dir, workflowName="流程", total=1, hold_seconds=0.05
    )
    driver.start()
    driver.finish()
    assert window.updated[-1][2] == "运行失败 · 1 秒后关闭"


def test_finish_without_terminal_event_says_ended(tmp_path):
    """异常/崩溃路径没有 runFinished ⇒ 不能谎报「运行成功」。"""
    run_dir = tmp_path / "run"
    _write_events(
        run_dir,
        [{"type": "stepStarted", "node_id": "n1", "payload": {"command": "web.click"}}],
    )
    window = _FakeWindow()
    driver = FloatDriver(
        window, run_dir=run_dir, workflowName="流程", total=1, hold_seconds=0.05
    )
    driver.start()
    driver.finish()
    assert window.updated[-1][2] == "运行结束 · 1 秒后关闭"


def test_finish_with_zero_hold_hides_immediately(tmp_path):
    """hold=0 是显式关闭倒计时的开关：一次 update 都不该有。"""
    run_dir = tmp_path / "run"
    _write_events(run_dir, _finished("succeeded"))
    window = _FakeWindow()
    driver = FloatDriver(
        window, run_dir=run_dir, workflowName="流程", total=1, hold_seconds=0
    )
    driver.start()
    driver.finish()
    assert window.updated == []
    assert window.hidden == 1


def test_finish_is_idempotent(tmp_path):
    """重复 finish 不许再倒计时一次（会多挂 5 秒）。"""
    run_dir = tmp_path / "run"
    _write_events(run_dir, _finished("succeeded"))
    window = _FakeWindow()
    driver = FloatDriver(
        window, run_dir=run_dir, workflowName="流程", total=1, hold_seconds=0.05
    )
    driver.start()
    driver.finish()
    count = len(window.updated)
    driver.finish()
    assert len(window.updated) == count
    assert window.hidden == 1


def test_float_session_goes_through_countdown(tmp_path):
    """float_session 正常退出必须走倒计时（不是直接 hide）——短流程看得见就靠这条。"""
    run_dir = tmp_path / "run"
    _write_events(run_dir, _finished("succeeded"))
    window = _FakeWindow()
    driver = FloatDriver(
        window, run_dir=run_dir, workflowName="流程", total=1, hold_seconds=0.05
    )
    with float_session(driver):
        pass
    assert window.shown, "首帧没画"
    assert window.updated, "退出时没挂倒计时"
    assert "秒后关闭" in window.updated[-1][2]
    assert window.hidden == 1


def test_finish_stops_background_tick(tmp_path):
    """finish 之后 tick 线程必须已停，否则它会把倒计时行覆盖回「运行时长」。"""
    run_dir = tmp_path / "run"
    _write_events(run_dir, _finished("succeeded"))
    window = _FakeWindow()
    driver = FloatDriver(
        window,
        run_dir=run_dir,
        workflowName="流程",
        total=1,
        hold_seconds=0.05,
        tick_seconds=0.01,
    )
    driver.start()
    driver.finish()
    count = len(window.updated)
    # tick 间隔 0.01 秒，等 0.08 秒还没新刷新 ⇒ 线程确实停了（不靠读私有字段）
    time.sleep(0.08)
    assert len(window.updated) == count
    for lines in window.updated:
        assert "运行时长" not in lines[2], "收尾阶段不该再出现运行时长行"


@pytest.mark.parametrize("hold", [0.05, 0.3])
def test_hold_never_leaks_duration_line(tmp_path, hold):
    run_dir = tmp_path / "run"
    _write_events(run_dir, _finished("succeeded"))
    window = _FakeWindow()
    driver = FloatDriver(
        window, run_dir=run_dir, workflowName="流程", total=1, hold_seconds=hold
    )
    driver.start()
    driver.finish()
    assert window.hidden == 1
