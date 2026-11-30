"""运行时悬浮窗的**状态层 + 驱动层**（M112-S1/S3）。

三条硬约束（对纯函数与驱动类都成立）：

- 不碰 win32 / 不创建窗口——窗口由注入的 ``window`` 接口提供；
- 不读全局时钟——tick 由 ``tick()`` 显式驱动；
- 不读全局状态——"当前第几步" 完全由喂进来的事件序列决定。

于是单测可以直接喂事件 dict 列表 + 假 window，真机没有窗口也能验语义。
事件形状与 ``EventRecord.model_dump()`` / ``events.jsonl`` 的 JSON 行一致：
``type`` / ``node_id`` / ``payload`` 三个键。
"""

from __future__ import annotations

import json
import math
import sys
import threading
from collections.abc import Callable, Iterable
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

# run 结束后浮窗继续挂多久（秒）。由维护者定为 5 秒：
# 短流程（实测 4 节点 596ms）若立刻收窗，用户根本看不到浮窗。
HOLD_SECONDS = 5.0

_HOLD_LABELS = {
    "succeeded": "运行成功",
    "failed": "运行失败",
    "cancelled": "已取消",
    "paused": "已暂停",
}


@dataclass(frozen=True)
class FloatProgress:
    """浮窗某一刻的显示状态。字段名与任务单 M112-S1 的验收口径一致。"""

    stepIndex: int  # 已完成的步骤执行数（stepCompleted 条数；循环会让它超过 total）
    total: int  # 计划节点数，由调用方传入（分支 / forEach 时与实际执行数不等）
    activeCommand: str | None  # 当前执行节点的 command；无活跃节点时为 None
    elapsedSec: int  # 累计秒数，由接线层 tick 累加（暂停时不涨）
    status: str  # running / paused / succeeded / failed / ...

    # 注意：这里没有 workflowName——流程名来自 plan，不属于事件流的产物，
    #       由 format_progress_lines 的入参单独传入。


def compute_progress(
    events: Iterable[dict[str, Any]],
    *,
    total: int,
    elapsedSec: int = 0,
) -> FloatProgress:
    """从事件序列算出浮窗状态。

    - ``stepStarted`` 点亮当前节点（command 取 payload["command"]）；
    - ``stepCompleted`` 计一步，``stepCompleted`` / ``stepFailed`` 熄灭同节点；
    - ``runPaused`` → paused，``runResumed`` → running，
      ``runFinished`` → payload["status"]（缺省 succeeded）。

    纯函数：不修改入参、不读外部状态，同一输入必得同一输出。
    """
    step_index = 0
    active_node: str | None = None
    active_command: str | None = None
    status = "running"

    for event in events:
        kind = event.get("type")
        payload = event.get("payload") or {}
        node_id = event.get("node_id")

        if kind == "stepStarted":
            active_node = node_id
            active_command = payload.get("command")
        elif kind == "stepCompleted":
            step_index += 1
            if node_id == active_node:
                active_node = None
                active_command = None
        elif kind == "stepFailed":
            if node_id == active_node:
                active_node = None
                active_command = None
        elif kind == "runPaused":
            status = "paused"
        elif kind == "runResumed":
            status = "running"
        elif kind == "runFinished":
            status = payload.get("status") or "succeeded"

    return FloatProgress(
        stepIndex=step_index,
        total=total,
        activeCommand=active_command,
        elapsedSec=elapsedSec,
        status=status,
    )


def tick_elapsed(elapsedSec: int, *, paused: bool) -> int:
    """一次 1 秒 tick：暂停时不涨。

    ``paused`` 由接线层从 ``control.json`` 只读得到（``pause_requested``），
    本函数不读文件——保留纯函数性质，单测可直接喂 True / False。
    """
    return elapsedSec if paused else elapsedSec + 1


def format_progress_lines(
    progress: FloatProgress, *, workflowName: str
) -> tuple[str, str, str]:
    """三行显示文本，对齐影刀的标题 / 进度消息 / 时长。

    流程名来自 plan，不是事件产物，故作为参数传入。
    """
    current = progress.activeCommand or "（无）"
    minutes, seconds = divmod(max(0, progress.elapsedSec), 60)
    return (
        workflowName,
        f"已完成 {progress.stepIndex} / 共 {progress.total} 步 · 当前：{current}",
        f"运行时长 {minutes:02d}:{seconds:02d}",
    )


def status_label(status: str) -> str:
    """终态 → 倒计时首段文案。没见过的状态退回「运行结束」。"""
    return _HOLD_LABELS.get(status, "运行结束")


def format_hold_line(status: str, remainingSec: int) -> str:
    """收尾倒计时的第三行：``运行成功 · 5 秒后关闭``。

    ``remainingSec`` 至少显示 1——写 0 秒会让人以为已经该关了却还在。
    """
    return f"{status_label(status)} · {max(1, remainingSec)} 秒后关闭"


def hold_steps(holdSeconds: float) -> tuple[int, float]:
    """倒计时的（格数, 每格秒数）。

    5 秒 → ``(5, 1.0)``：屏幕上是 5→4→3→2→1，每格 1 秒。
    0.3 秒 → ``(1, 0.3)``：不足一格按一格算，只显示「1 秒后关闭」。
    ``<=0`` 返回 ``(0, 0.0)``，表示不挂倒计时、直接收窗。

    抽成纯函数，是为了让「5 秒就该显示 5 格」能被精确断言，
    不必真等 5 秒去数刷新次数。
    """
    if holdSeconds <= 0:
        return 0, 0.0
    remaining = int(math.ceil(holdSeconds))
    return remaining, holdSeconds / remaining


def count_action_nodes(node: Any) -> int:
    """数 workflow 树里的 action 节点，作为浮窗的「共 M 步」。

    与 compiler._iter_action_nodes 同构（只递归 children/then/otherwise/catch），
    但这里是显示用的近似值，不依赖 compiler 私有函数。
    """
    kind = getattr(node, "type", None)
    if kind == "action":
        return 1
    total = 0
    for attr in ("children", "then", "otherwise", "catch"):
        for child in getattr(node, attr, None) or []:
            total += count_action_nodes(child)
    return total


class FloatWindow(Protocol):
    """驱动层对窗口的最小依赖（真窗与替身都满足）。"""

    def show(self, lines: tuple[str, str, str]) -> None: ...

    def update(self, lines: tuple[str, str, str]) -> None: ...

    def hide(self) -> None: ...


class _EventTail:
    """按字节偏移增量读取 ``events.jsonl``（截断重置、未换行尾部不丢）。"""

    def __init__(self, path: Path) -> None:
        self._path = Path(path)
        self._offset = 0
        self._events: list[dict[str, Any]] = []

    def read(self) -> list[dict[str, Any]]:
        try:
            size = self._path.stat().st_size
        except OSError:
            self._offset = 0
            self._events = []
            return []
        if size < self._offset:
            self._offset = 0
            self._events = []
        if size > self._offset:
            try:
                with self._path.open("rb") as stream:
                    stream.seek(self._offset)
                    chunk = stream.read()
            except OSError:
                return list(self._events)
            for raw_line in chunk.splitlines(keepends=True):
                text = raw_line.decode("utf-8", errors="replace").strip()
                if not text:
                    self._offset += len(raw_line)
                    continue
                try:
                    payload = json.loads(text)
                except ValueError:
                    if raw_line.endswith(b"\n"):
                        self._offset += len(raw_line)
                        continue
                    break
                self._offset += len(raw_line)
                if isinstance(payload, dict):
                    self._events.append(payload)
        return list(self._events)


def read_events(run_dir: Path) -> list[dict[str, Any]]:
    """逐行读 ``events.jsonl``，坏行跳过（写入方可能正在追加最后一行）。"""
    return _EventTail(Path(run_dir) / "events.jsonl").read()


class FloatDriver:
    """把 run 的事件流驱动成浮窗显示；不碰 win32、不创建线程以外的资源。

    ``tick_seconds`` 默认 1 秒，由 ``start()`` 起一条守护线程按 tick  refresh：
    每次读事件 → `compute_progress` → 格式化 → `window.update()`；
    时长用 `tick_elapsed` 累加，暂停由 ``is_paused`` 回调提供（只读控制文件）。
    ``stop()`` 置事件并收窗；重复调用幂等。
    """

    def __init__(
        self,
        window: FloatWindow,
        *,
        run_dir: Path,
        workflowName: str,
        total: int,
        is_paused: Callable[[], bool] | None = None,
        read: Callable[[Path], list[dict[str, Any]]] | None = None,
        tick_seconds: float = 1.0,
        hold_seconds: float = HOLD_SECONDS,
    ) -> None:
        self._window = window
        self._run_dir = Path(run_dir)
        self._workflow_name = workflowName
        self._total = total
        self._is_paused = is_paused or (lambda: False)
        if read is None:
            tail = _EventTail(self._run_dir / "events.jsonl")
            self._read = lambda _dir: tail.read()
        else:
            self._read = read
        self._tick_seconds = tick_seconds
        self._hold_seconds = max(0.0, hold_seconds)
        self._stop = threading.Event()
        # hold 用独立 Event：_stop 在 finish 里已 set，用它 wait 会立刻返回、倒计时被跳过。
        self._hold = threading.Event()
        self._thread: threading.Thread | None = None
        self._elapsed = 0
        self._closed = False
        self._progress = FloatProgress(0, total, None, 0, "running")

    def start(self) -> None:
        if self._thread is not None:
            return
        self._refresh(first=True)  # 立刻显示首帧，不等第一个 tick
        self._thread = threading.Thread(
            target=self._loop, name="runtime-float-driver", daemon=True
        )
        self._thread.start()

    def stop(self) -> None:
        """立即收窗（幂等）。异常路径与 hold 结束都走这里。"""
        if self._closed:
            return
        self._closed = True
        self._stop.set()
        self._hold.set()
        self._window.hide()
        thread = self._thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=2)
        self._thread = None

    def finish(self, *, status: str | None = None) -> None:
        """run 结束后的收尾：停 tick → 挂 ``hold_seconds`` 倒计时 → 收窗。

        为什么要挂：实测 4 节点流程 596ms 就跑完，立刻收窗等于用户看不到浮窗。
        ``status`` 一般不传——终态从 ``runFinished`` 事件读（写入方 orchestrator 保证）；
        事件里没有终态（异常/崩溃）时显示「运行结束」。
        """
        self._stop.set()
        thread = self._thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=2)
        self._thread = None
        if self._closed:
            return
        final = status or self._final_status()
        remaining, step = hold_steps(self._hold_seconds)
        if remaining <= 0:
            self.stop()
            return
        base = format_progress_lines(self._progress, workflowName=self._workflow_name)
        for left in range(remaining, 0, -1):
            self._window.update((base[0], base[1], format_hold_line(final, left)))
            if self._hold.wait(step):
                break
        self.stop()

    def _final_status(self) -> str:
        """读最后一次事件确定终态；没有 ``runFinished`` 时返回 unknown。"""
        events = self._read(self._run_dir)
        self._progress = compute_progress(
            events, total=self._total, elapsedSec=self._elapsed
        )
        return "unknown" if self._progress.status == "running" else self._progress.status

    def tick(self) -> None:
        """单步驱动，供单测直接调用（不依赖真实时间）。"""
        self._elapsed = tick_elapsed(self._elapsed, paused=self._is_paused())
        self._refresh(first=False)

    def _refresh(self, *, first: bool) -> None:
        events = self._read(self._run_dir)
        self._progress = compute_progress(
            events, total=self._total, elapsedSec=self._elapsed
        )
        lines = format_progress_lines(self._progress, workflowName=self._workflow_name)
        (self._window.show if first else self._window.update)(lines)

    def _loop(self) -> None:
        while not self._stop.wait(self._tick_seconds):
            self.tick()


def make_float_driver(
    *,
    run_dir: Path,
    workflowName: str,
    total: int,
    is_paused: Callable[[], bool] | None = None,
    hold_seconds: float = HOLD_SECONDS,
) -> FloatDriver:
    """工厂：非 Windows 返回带 no-op 窗口的 driver（不建线程前调用方不会 start）。"""
    if sys.platform == "win32":
        from rpa_core.runtime_float_window import RuntimeFloat

        window = RuntimeFloat()
    else:

        class _NoopWindow:
            def show(self, lines): pass
            def update(self, lines): pass
            def hide(self): pass

        window = _NoopWindow()  # type: ignore[assignment]
    return FloatDriver(
        window,
        run_dir=run_dir,
        workflowName=workflowName,
        total=total,
        is_paused=is_paused,
        hold_seconds=hold_seconds,
    )


@contextmanager
def float_session(
    driver: FloatDriver | None,
):
    """run 主体的生命周期包裹：有 driver 才起窗，退出（含异常）走收尾倒计时后收窗。

    退出时**不立刻收窗**：``finish()`` 先挂 ``hold_seconds`` 秒倒计时，
    让短流程也看得见结果（实测 596ms 的流程若立即收窗就是一闪而过）。
    """
    if driver is None:
        yield
        return
    driver.start()
    try:
        yield
    finally:
        driver.finish()
