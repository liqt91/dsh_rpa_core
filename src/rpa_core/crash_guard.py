"""M111-S4：进程级崩溃钩子 + 可插拔遥测（默认关闭）。

职责边界
--------
- **crash.log** 只记「进程级灾难」：`sys.excepthook` 捕获的未捕获异常（带完整栈）
  与 :func:`report_stuck` 的停滞诊断。run 内的普通失败仍由 `run.log` 承接
  （S2 的 `RunLogger.__exit__` 已写 traceback），两者不互相替代。
- **权威安装点在 `cli.py run`**：GUI（api.py 的 Popen）与 CLI 直跑最终都执行
  这一条命令，一处安装覆盖两条路径；crash.log 随 run 分片落在
  `run_artifacts/<run_id>/crash.log`。
- **faulthandler** 把 C 级信号崩溃（段错误 / SIGABRT）的栈写同一文件；
  文件句柄必须常开，因此安装后不主动关闭，直到 :func:`uninstall`。
- **遥测只有接口**：默认 `NoopTelemetrySink`，零出站调用；不实现任何网络通道，
  免得在「还没人要用」时就引入关注点（AGENTS 规则 10）。要接外部上报的，
  用 :func:`set_sink` 注入自己的实现。

诊断失败静默：磁盘/权限异常绝不影响主流程。
"""

from __future__ import annotations

import faulthandler
import os
import sys
import threading
import traceback
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol

from rpa_core.logging_config import default_log_path

CRASH_LOG_ENV = "RPA_CRASH_LOG"
CRASH_LOG_FILE = "crash.log"

_original_excepthook: Any = None
_crash_stream: Any = None
_faulthandler_path: str | None = None
_path: Path | None = None
_crash_lock = threading.Lock()


class TelemetrySink(Protocol):
    """可插拔遥测出口；默认实现完全 no-op。"""

    def emit(self, event: str, payload: dict[str, Any]) -> None: ...


class NoopTelemetrySink:
    """默认遥测：不产生任何出站调用。"""

    def emit(self, event: str, payload: dict[str, Any]) -> None:
        return None


_sink: TelemetrySink = NoopTelemetrySink()


def get_sink() -> TelemetrySink:
    return _sink


def set_sink(sink: TelemetrySink) -> None:
    global _sink
    _sink = sink


def crash_log_path(run_dir: Path | None = None) -> Path:
    """显式 run 目录优先；否则 env 覆盖；再否则统一日志目录。"""
    if run_dir is not None:
        return run_dir / CRASH_LOG_FILE
    override = os.environ.get(CRASH_LOG_ENV)
    if override:
        return Path(override).expanduser()
    return default_log_path("crash")


def _stamp() -> str:
    return datetime.now(UTC).astimezone().isoformat(timespec="milliseconds")


def _append(text: str, target: Path | None = None) -> None:
    path = target if target is not None else (_path or crash_log_path())
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with _crash_lock, path.open("a", encoding="utf-8", newline="\n") as handle:
            handle.write(f"{_stamp()} [{os.getpid()}] {text}\n")
    except OSError:
        pass


def _hook(exc_type: Any, exc: BaseException, tb: Any) -> None:
    """未捕获异常的进程级钩子：先落盘，再交还原 hook 保持 stderr 行为。"""
    detail = "".join(traceback.format_exception(exc_type, exc, tb)).rstrip()
    _append(f"CRASH unhandled exception\n{detail}")
    try:
        get_sink().emit(
            "crash",
            {"type": getattr(exc_type, "__name__", str(exc_type)), "message": str(exc)},
        )
    except Exception:  # noqa: BLE001 - sink 故障绝不阻断原 excepthook
        pass
    if _original_excepthook is not None:
        _original_excepthook(exc_type, exc, tb)


def install_crash_guard(path: Path | None = None) -> Path:
    """幂等安装钩子；返回实际落盘路径。重复调用只更新目标文件。"""
    global _original_excepthook, _crash_stream, _faulthandler_path, _path

    target = crash_log_path() if path is None else Path(path)
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass
    with _crash_lock:
        if _original_excepthook is None:
            _original_excepthook = sys.excepthook
            sys.excepthook = _hook
        _path = target

        if _faulthandler_path != str(target):
            faulthandler.disable()
            if _crash_stream is not None:
                _crash_stream.close()
                _crash_stream = None
            try:
                _crash_stream = target.open("a", encoding="utf-8", newline="\n")
                faulthandler.enable(file=_crash_stream)
                _faulthandler_path = str(target)
            except (OSError, ValueError):
                _crash_stream = None
                _faulthandler_path = None
    return target


def uninstall() -> None:
    """仅供测试收尾：还原 excepthook / faulthandler 并关闭文件。"""
    global _original_excepthook, _crash_stream, _faulthandler_path, _path
    with _crash_lock:
        if _original_excepthook is not None:
            sys.excepthook = _original_excepthook
            _original_excepthook = None
        faulthandler.disable()
        if _crash_stream is not None:
            _crash_stream.close()
            _crash_stream = None
        _faulthandler_path = None
        _path = None


def report_stuck(run_dir: Path, detail: str) -> None:
    """停滞上报（只诊断、不干预）——由 stuck watcher 的回调调用。"""
    _append(f"STUCK {detail}", run_dir / CRASH_LOG_FILE)
    get_sink().emit("stuck", {"detail": detail})
