"""统一主日志判据（M111-S3）。

判据形状来自任务单：同组件同日同文件、不同组件互不串台、格式字段齐全、
幂等不重复挂 handler、落盘失败静默；外加上帝视角的两处收编形状。
"""

from __future__ import annotations

import re
from pathlib import Path

from rpa_core.logging_config import (
    BACKUP_COUNT,
    LOG_DIR_ENV,
    ROTATE_WHEN,
    default_log_path,
    get_logger,
)

_LINE_RE = re.compile(
    r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2},\d{3} "  # 时间,毫秒
    r"\[[^\]]+\] "  # 线程
    r"\[(DEBUG|INFO|WARNING|ERROR|CRITICAL)\] "  # 级别
    r": .+$"  # 内容
)


def _lines(path: Path) -> list[str]:
    return [line for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def test_same_component_writes_same_file(tmp_path):
    logger = get_logger("unit_same", path=tmp_path / "unit_same.log")
    logger.info("first event")
    logger.warning("second event")
    files = list(tmp_path.glob("unit_same.log*"))
    assert len(files) == 1
    lines = _lines(files[0])
    assert len(lines) == 2
    assert "first event" in lines[0] and "second event" in lines[1]


def test_different_components_isolated(tmp_path):
    alpha = get_logger("unit_alpha", path=tmp_path / "unit_alpha.log")
    beta = get_logger("unit_beta", path=tmp_path / "unit_beta.log")
    alpha.info("alpha only")
    beta.info("beta only")
    assert "alpha only" in (tmp_path / "unit_alpha.log").read_text(encoding="utf-8")
    assert "alpha only" not in (tmp_path / "unit_beta.log").read_text(encoding="utf-8")
    assert "beta only" in (tmp_path / "unit_beta.log").read_text(encoding="utf-8")


def test_format_fields_complete(tmp_path):
    path = tmp_path / "unit_format.log"
    get_logger("unit_format", path=path).info("hello world")
    line = _lines(path)[0]
    assert _LINE_RE.match(line), line
    assert line.endswith(": hello world")


def test_get_logger_idempotent(tmp_path):
    path = tmp_path / "unit_idem.log"
    first = get_logger("unit_idem", path=path)
    second = get_logger("unit_idem", path=path)
    assert first is second
    assert len(first.handlers) == 1
    first.info("once")
    assert len(_lines(path)) == 1


def test_rotation_config(tmp_path):
    logger = get_logger("unit_rotate", path=tmp_path / "unit_rotate.log")
    from logging.handlers import TimedRotatingFileHandler

    handlers = [h for h in logger.handlers if isinstance(h, TimedRotatingFileHandler)]
    assert len(handlers) == 1
    assert handlers[0].when == ROTATE_WHEN
    assert handlers[0].backupCount == BACKUP_COUNT


def test_default_path_prefers_env(tmp_path, monkeypatch):
    monkeypatch.setenv(LOG_DIR_ENV, str(tmp_path / "custom"))
    assert default_log_path("unit_env") == tmp_path / "custom" / "unit_env.log"


def test_explicit_path_wins_over_env(tmp_path, monkeypatch):
    monkeypatch.setenv(LOG_DIR_ENV, str(tmp_path / "env_root"))
    logger = get_logger("unit_explicit", path=tmp_path / "explicit.log")
    logger.info("landed")
    assert (tmp_path / "explicit.log").exists()
    assert not (tmp_path / "env_root" / "unit_explicit.log").exists()


def test_log_failure_never_raises(tmp_path):
    blocker = tmp_path / "blocker"
    blocker.write_text("not a directory", encoding="utf-8")
    logger = get_logger("unit_failure", path=blocker / "nested.log")
    logger.info("silently dropped")  # 不得抛


def test_ext_bridge_log_uses_unified_format(tmp_path, monkeypatch):
    from rpa_core.workers import ext_bridge

    monkeypatch.setenv(ext_bridge._LOG_ENV, str(tmp_path / "ext-host.log"))
    ext_bridge._log("bridge diagnostic")
    lines = _lines(tmp_path / "ext-host.log")
    assert len(lines) == 1
    assert _LINE_RE.match(lines[0]), lines[0]
    assert lines[0].endswith(": bridge diagnostic")


def test_editor_bridge_handler_uses_unified_format():
    """宿主侧只统一 formatter、不换 logger —— 静态形状判据（import 副作用重）。"""
    api = Path(__file__).resolve().parents[2] / "apps" / "editor" / "api" / "api.py"
    source = api.read_text(encoding="utf-8")
    assert "from rpa_core.logging_config import LOG_DATEFMT, LOG_FORMAT" in source
    assert "logging.Formatter(LOG_FORMAT, datefmt=LOG_DATEFMT)" in source
    assert 'logging.getLogger("ppx_py.bridge")' in source


def test_capture_trace_not_replaced():
    """跨三侧 JSONL 是契约：统一 logger 不得接管它。"""
    source = Path(__file__).resolve().parents[2]
    trace = source / "src" / "rpa_core" / "capture" / "_trace.py"
    text = trace.read_text(encoding="utf-8")
    assert "logging" not in text
    assert "json.dumps(record" in text
