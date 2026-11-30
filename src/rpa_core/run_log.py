"""M111-S2：一次运行一份 `run.log`（引擎生命周期 + stderr 汇聚）。

**权威落盘点在 `cli.py run`**：GUI（`apps/editor/api/api.py` 的 Popen）与 CLI 直跑
最终都执行这同一条命令，所以只需一处写入就覆盖两条用户路径，不会出现
「只改了一条」的静默断链。

范围：汇聚本进程 Python 层写到 `sys.stderr` 的内容与未捕获异常的 traceback。
fd 级别的 worker 子进程 stderr 不在本模块内（那是 worker 自己的日志 / CommandResult）。
stdout 是 CLI 的 JSON 协议行，绝不写入本文件。
"""

from __future__ import annotations

import os
import sys
import traceback
from datetime import UTC, datetime
from pathlib import Path
from typing import TextIO

RUN_LOG_FILE = "run.log"


def _stamp() -> str:
    return datetime.now(UTC).astimezone().isoformat(timespec="milliseconds")


class RunLogger:
    """把 stderr 同时写回原流与 run.log，并在首尾落生命周期行。"""

    def __init__(self, run_dir: Path) -> None:
        self.path = run_dir / RUN_LOG_FILE
        self._stream: TextIO | None = None
        self._original: TextIO | None = None

    def __enter__(self) -> RunLogger:
        # start() 同步返回时 run 目录由异步任务创建，可能还没落地；mkdir 幂等，
        # 不依赖 EventWriter 的时序（GUI 拿到 realRunId 后目录已存在也无害）。
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._stream = self.path.open("a", encoding="utf-8", newline="\n")
        self._original = sys.stderr
        sys.stderr = self
        self._write(f"engine start pid:{os.getpid()}")
        return self

    def __exit__(self, exc_type, exc, tb) -> bool:
        if exc_type is not None:
            self._write("stderr: unhandled exception")
            for block in traceback.format_exception(exc_type, exc, tb):
                for line in block.rstrip("\n").splitlines():
                    self._write(f"stderr: {line}")
        sys.stderr = self._original
        self._write(f"engine end pid:{os.getpid()}")
        self._stream.close()
        self._stream = None
        return False

    def write(self, text: str) -> int:
        if self._original is not None:
            self._original.write(text)
        for line in text.splitlines():
            if line.strip():
                self._write(f"stderr: {line}")
        return len(text)

    def flush(self) -> None:
        if self._original is not None:
            self._original.flush()
        if self._stream is not None:
            self._stream.flush()

    def status(self, status: str, error: dict | None) -> None:
        if error:
            self._write(
                f"run status: {status} error: {error.get('code')}: {error.get('message')}"
            )
        else:
            self._write(f"run status: {status}")

    def _write(self, text: str) -> None:
        if self._stream is not None:
            self._stream.write(f"{_stamp()} {text}\n")
            self._stream.flush()
