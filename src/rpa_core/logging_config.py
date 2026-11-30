"""能力层统一主日志（M111-S3，对标影刀 log4net 主日志通道）。

设计要点
--------
- **唯一入口**：``get_logger(component)`` 返回按组件分片的 logger，文件落在
  ``~/.rpa-core/logs/<component>.log``；``RPA_CORE_LOG_DIR`` 可整体改根，显式 ``path``
  优先级最高（给 ext_bridge 的既有 ``RPA_EXT_BRIDGE_LOG`` 覆盖留口子）。
- **按日轮转**：``TimedRotatingFileHandler(when="MIDNIGHT", backupCount=7)``，
  格式 ``时间,毫秒 [线程] [级别] : 内容``，对应影刀 ``log/YYYYMMDD.<组件>.log``。
- **幂等**：同一 ``(component, path)`` 只挂一次 handler；重复调用返回同一对象，
  不会把一条消息写两遍。
- **诊断失败静默**：磁盘/权限异常不得影响主流程（与 ext_bridge 既有语义一致）。

有意不收编的两处（写在这里免得后人「顺手统一」踩坑）::

    capture/_trace.py    跨三侧（gui/desktop/agent/extension）共写一份 JSONL，
                         按 epoch 关联，格式是契约；改成文本日志会断诊断。
    apps/editor/api.py   ppx_py.bridge 是框架写死的 logger 名，只能统一格式，
                         不能换 logger 对象（框架异常只认那个名字）。

本模块是能力层，可被 apps/editor 静态 import（宿主边界只禁 PySide6 与反向 ppx_py）。
"""

from __future__ import annotations

import logging
import os
import threading
from logging.handlers import TimedRotatingFileHandler
from pathlib import Path

LOG_FORMAT = "%(asctime)s,%(msecs)03d [%(threadName)s] [%(levelname)s] : %(message)s"
LOG_DATEFMT = "%Y-%m-%d %H:%M:%S"
ROTATE_WHEN = "MIDNIGHT"
BACKUP_COUNT = 7
LOG_DIR_ENV = "RPA_CORE_LOG_DIR"

_LOGGER_NAME_PREFIX = "rpa_core.log."
_cache: dict[tuple[str, str], logging.Logger] = {}
_cache_lock = threading.Lock()


def default_log_path(component: str) -> Path:
    """组件的默认日志路径（环境覆盖 → 用户目录）。"""
    override = os.environ.get(LOG_DIR_ENV)
    root = Path(override).expanduser() if override else Path.home() / ".rpa-core" / "logs"
    return root / f"{component}.log"


def get_logger(component: str, *, path: Path | str | None = None) -> logging.Logger:
    """返回按组件分片的 logger；同一 ``(component, path)`` 幂等。

    ``path`` 显式指定时优先（ext_bridge 用既有 env 覆盖），否则走
    :func:`default_log_path`。落盘失败只降级为无 handler 的 logger，不抛异常。
    """
    target = Path(path).expanduser() if path is not None else default_log_path(component)
    key = (component, str(target.resolve()))
    with _cache_lock:
        cached = _cache.get(key)
        if cached is not None:
            return cached

        logger = logging.getLogger(f"{_LOGGER_NAME_PREFIX}{component}.{abs(hash(key))}")
        logger.setLevel(logging.DEBUG)
        logger.propagate = False
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            handler = TimedRotatingFileHandler(
                target,
                when=ROTATE_WHEN,
                backupCount=BACKUP_COUNT,
                encoding="utf-8",
            )
            handler.setFormatter(logging.Formatter(LOG_FORMAT, datefmt=LOG_DATEFMT))
            logger.addHandler(handler)
        except OSError:
            # 诊断通道绝不能拖垮主流程；保留空 logger，调用方的 info() 静默丢失。
            pass
        _cache[key] = logger
        return logger
