"""M111-S4：运行停滞诊断（只记录、不干预）。

为什么不是再造一个超时
----------------------
orchestrator 已有 workflow deadline（``runTimedOut``）与节点超时（``stepFailed``），
它们会**改变 run 结果**。本模块补的是另一类现场：事件循环被同步代码卡死时，
asyncio 的 timeout 根本没机会触发，GUI 只看到「界面不动、没有报错」。
所以用**独立守护线程**观察 ``events.jsonl`` 的字节数是否推进——线程不依赖事件循环，
卡死时仍能往 crash.log 写一条 ``STUCK`` 诊断。

三条硬约束
----------
1. **只诊断，不干预**：不上报 RpaError、不改 result.json、不杀进程。
   判红留给既有 deadline；本模块只回答「卡在哪、多久没动」。
2. **暂停与终态不算卡住**：``control.json`` 的 pause:true 是合法静止；
   ``result.json`` 出现即 run 已收口。两者都重置观察窗口。
3. **边沿触发**：一次停滞只写一条，不要每轮询一次刷一条把日志淹没。

生命周期：由 `cli.py run` 的 `with StuckWatcher(run_dir)` 包住等待期，
`__exit__` 置 stop 事件并 join；daemon=True 保证异常退出也不挂住进程。
"""

from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path

from rpa_core.control_channel import control_path
from rpa_core.crash_guard import report_stuck

STUCK_THRESHOLD_ENV = "RPA_CORE_STUCK_SECONDS"
DEFAULT_STUCK_SECONDS = 120.0
EVENTS_FILE = "events.jsonl"
RESULT_FILE = "result.json"


def _threshold_seconds() -> float:
    """env 覆盖；非法值回退默认（诊断参数写错不该让 run 罢工）。"""
    raw = os.environ.get(STUCK_THRESHOLD_ENV)
    if raw is None:
        return DEFAULT_STUCK_SECONDS
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return DEFAULT_STUCK_SECONDS
    return value if value > 0 else DEFAULT_STUCK_SECONDS


def _paused(run_dir: Path) -> bool:
    try:
        return json.loads(control_path(run_dir).read_text(encoding="utf-8")).get("pause") is True
    except (OSError, ValueError, AttributeError):
        return False


def _events_size(run_dir: Path) -> int:
    try:
        return (run_dir / EVENTS_FILE).stat().st_size
    except OSError:
        return 0


class StuckWatcher:
    """观察事件流停滞的守护线程；进入/退出成对管理。"""

    def __init__(
        self,
        run_dir: Path,
        *,
        threshold_seconds: float | None = None,
        poll_seconds: float | None = None,
    ) -> None:
        self.run_dir = Path(run_dir)
        raw_threshold = (
            _threshold_seconds() if threshold_seconds is None else float(threshold_seconds)
        )
        self.threshold = raw_threshold if raw_threshold > 0 else DEFAULT_STUCK_SECONDS
        raw_poll = min(1.0, self.threshold / 4) if poll_seconds is None else float(poll_seconds)
        self.poll = raw_poll if raw_poll > 0 else 0.05
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._last_size = 0
        self._last_progress = 0.0
        self._reported = False

    def __enter__(self) -> StuckWatcher:
        self._last_size = _events_size(self.run_dir)
        self._last_progress = time.monotonic()
        self._thread = threading.Thread(
            target=self._loop, name="rpa-stuck-watcher", daemon=True
        )
        self._thread.start()
        return self

    def __exit__(self, exc_type, exc, tb) -> bool:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=self.poll + 1.0)
        return False

    def _loop(self) -> None:
        while not self._stop.wait(self.poll):
            try:
                if self._step(time.monotonic()):
                    return
            except Exception:  # noqa: BLE001 - 诊断线程绝不能拖垮 run
                pass

    def _step(self, now: float) -> bool:
        """单轮观察；返回 True 表示 run 已收口、线程可退出。"""
        if (self.run_dir / RESULT_FILE).exists():
            return True
        if _paused(self.run_dir):
            self._last_progress = now
            self._reported = False
            return False
        size = _events_size(self.run_dir)
        if size > self._last_size:
            self._last_size = size
            self._last_progress = now
            self._reported = False
            return False
        idle = now - self._last_progress
        if idle >= self.threshold and not self._reported:
            self._reported = True
            report_stuck(
                self.run_dir,
                f"no event progress for {idle:.1f}s (events size={self._last_size})",
            )
        return False
