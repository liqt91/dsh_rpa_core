"""M112-S3：浮窗驱动与 CLI 接线判据。"""

import json
from pathlib import Path

from rpa_core.model.workflow import (
    ActionNode,
    ForEachNode,
    IfNode,
    SequenceNode,
)
from rpa_core.runtime_float import (
    FloatDriver,
    count_action_nodes,
    float_session,
    make_float_driver,
    read_events,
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


def _event(kind, *, node="n1", command="web.click", payload=None, status=None):
    data = {}
    if command is not None:
        data["command"] = command
    if status is not None:
        data["status"] = status
    if payload is not None:
        data = payload
    return {"type": kind, "node_id": node, "payload": data}


def _write_events(run_dir, events):
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / "events.jsonl").write_text(
        "".join(json.dumps(e, ensure_ascii=False) + "\n" for e in events),
        encoding="utf-8",
    )


def test_read_events_skips_bad_lines(tmp_path):
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    (run_dir / "events.jsonl").write_text(
        json.dumps(_event("stepStarted")) + "\n"
        + "{broken json\n"
        + "\n"
        + json.dumps(_event("stepCompleted", payload={"attempt": 1})) + "\n",
        encoding="utf-8",
    )
    events = read_events(run_dir)
    assert [e["type"] for e in events] == ["stepStarted", "stepCompleted"]


def test_read_events_missing_file_returns_empty(tmp_path):
    assert read_events(tmp_path / "none") == []


def test_driver_start_shows_first_frame_and_tick_updates(tmp_path):
    run_dir = tmp_path / "run"
    _write_events(run_dir, [_event("stepStarted")])
    window = _FakeWindow()
    driver = FloatDriver(window, run_dir=run_dir, workflowName="签到", total=3)
    driver.start()
    try:
        assert len(window.shown) == 1
        assert window.shown[0][0] == "签到"
        assert "当前：web.click" in window.shown[0][1]
        driver.tick()
        assert len(window.updated) == 1
        assert "运行时长 00:01" in window.updated[0][2]
    finally:
        driver.stop()
    assert window.hidden == 1


def test_driver_tick_paused_does_not_grow(tmp_path):
    run_dir = tmp_path / "run"
    _write_events(run_dir, [])
    window = _FakeWindow()
    state = {"paused": True}
    driver = FloatDriver(
        window,
        run_dir=run_dir,
        workflowName="流程",
        total=1,
        is_paused=lambda: state["paused"],
    )
    driver.start()
    try:
        driver.tick()
        assert "运行时长 00:00" in window.updated[0][2]
        state["paused"] = False
        driver.tick()
        assert "运行时长 00:01" in window.updated[1][2]
    finally:
        driver.stop()


def test_driver_reads_events_each_tick(tmp_path):
    """事件流推进后，下一次 tick 必须反映新的步数（不是启动时快照）。"""
    run_dir = tmp_path / "run"
    _write_events(run_dir, [_event("stepStarted")])
    window = _FakeWindow()
    driver = FloatDriver(window, run_dir=run_dir, workflowName="流程", total=2)
    driver.start()
    try:
        assert "已完成 0" in window.shown[0][1]
        _write_events(
            run_dir,
            [
                _event("stepStarted"),
                _event("stepCompleted", node="n1", payload={"attempt": 1}),
            ],
        )
        driver.tick()
        assert "已完成 1 / 共 2 步" in window.updated[0][1]
    finally:
        driver.stop()


def test_driver_stop_is_idempotent(tmp_path):
    run_dir = tmp_path / "run"
    _write_events(run_dir, [])
    window = _FakeWindow()
    driver = FloatDriver(window, run_dir=run_dir, workflowName="流程", total=1)
    driver.start()
    driver.stop()
    driver.stop()
    # 真幂等：第二次 stop 不再 hide（M112 hold 落地时改的，旧断言是「每次 stop 都 hide」）
    assert window.hidden == 1


def test_float_session_without_driver_yields():
    entered = []
    with float_session(None):
        entered.append(True)
    assert entered == [True]


def test_float_session_hides_on_exception(tmp_path):
    run_dir = tmp_path / "run"
    _write_events(run_dir, [])
    window = _FakeWindow()
    driver = FloatDriver(
        window, run_dir=run_dir, workflowName="流程", total=1, hold_seconds=0.02
    )
    try:
        with float_session(driver):
            raise ValueError("boom")
    except ValueError:
        pass
    assert window.hidden == 1


def test_count_action_nodes_walks_all_branches():
    node = SequenceNode(
        id="root",
        children=[
            ActionNode(id="a1", command="data.log"),
            IfNode(
                id="if1",
                condition={"op": "truthy", "left": True},
                then=[ActionNode(id="a2", command="web.click")],
                **{"else": [ActionNode(id="a3", command="desktop.click")]},
            ),
            ForEachNode(
                id="loop",
                items=[1, 2],
                children=[ActionNode(id="a4", command="data.log")],
            ),
        ],
    )
    assert count_action_nodes(node) == 4


def test_make_float_driver_non_windows_is_noop(monkeypatch, tmp_path):
    monkeypatch.setattr("rpa_core.runtime_float.sys.platform", "linux")
    driver = make_float_driver(
        run_dir=tmp_path, workflowName="流程", total=2
    )
    driver.start()
    try:
        driver.tick()
    finally:
        driver.stop()
    # 非 Windows 不建真窗，驱动照常跑（just no visible output）


def test_cli_float_wiring_shape():
    """结构层：--float 只接在 run 分支；resume 不接；try/finally 收窗。"""
    cli = Path(__file__).resolve().parents[2] / "src" / "rpa_core" / "cli.py"
    source = cli.read_text(encoding="utf-8")
    assert source.count('sub.add_argument(\n                "--float"') == 1
    assert "float_session(float_driver)" in source
    assert "float_driver.stop" not in source  # 收窗由 float_session 的 finally 负责
    assert source.count("float_session(float_driver)") == 1  # 只 run 分支，resume 不接
    # 接线层真的引用了读侧 pause_requested（不是只 import 写侧 request_pause）
    assert "pause_requested(run_dir)" in source
    assert "pause_requested," in source or "pause_requested\n" in source


def test_event_tail_handles_incremental_partial_and_truncation(tmp_path):
    """_EventTail 只增量读新行，未换行半行等待补齐，文件截断时从头重读。"""
    from rpa_core.runtime_float import _EventTail

    events_path = tmp_path / "events.jsonl"
    tail = _EventTail(events_path)
    assert tail.read() == []

    first = json.dumps(_event("stepStarted")) + "\n"
    second_full = json.dumps(_event("stepCompleted")) + "\n"
    half = second_full[:10]
    rest = second_full[10:]

    events_path.write_text(first + half, encoding="utf-8")
    assert [e["type"] for e in tail.read()] == ["stepStarted"]

    with events_path.open("a", encoding="utf-8") as fh:
        fh.write(rest)
    assert [e["type"] for e in tail.read()] == ["stepStarted", "stepCompleted"]

    # 文件变小（截断/重写）必须清缓存并重读新内容
    events_path.write_text(json.dumps(_event("runPaused")) + "\n", encoding="utf-8")
    assert [e["type"] for e in tail.read()] == ["runPaused"]
