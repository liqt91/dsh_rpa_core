import asyncio
import json
import re
from pathlib import Path
from typing import Any

from rpa_core.model.runtime import EventRecord, RunResult

_REDACTED = "[REDACTED]"
_SENSITIVE_KEY = re.compile(
    r"pass(word)?|secret|token|credential|api[_-]?key|authorization|cookie", re.IGNORECASE
)
_MAX_SCALAR_CHARS = 200
_MAX_COLLECTION_ITEMS = 20
_MAX_DEPTH = 2


def summarize_inputs(inputs: dict[str, Any]) -> dict[str, Any]:
    """把节点输入压成可安全落盘的事件摘要。

    这是**唯一权威**：敏感键整值打码，长字符串/bytes 与大集合只留类型与长度，
    其余标量直记。调用方不得在 orchestrator 或 UI 另写一份脱敏规则。
    """
    return {str(key): _summarize_value(value, str(key), 0) for key, value in inputs.items()}


def _summarize_value(value: Any, key: str, depth: int) -> Any:
    if _SENSITIVE_KEY.search(key):
        return _REDACTED
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, str):
        if len(value) > _MAX_SCALAR_CHARS:
            return {"__type": "str", "length": len(value)}
        return value
    if isinstance(value, (bytes, bytearray)):
        return {"__type": "bytes", "length": len(value)}
    if isinstance(value, (list, tuple)):
        if len(value) > _MAX_COLLECTION_ITEMS or depth >= _MAX_DEPTH:
            return {"__type": type(value).__name__, "length": len(value)}
        return [_summarize_value(item, "", depth + 1) for item in value]
    if isinstance(value, dict):
        if depth >= _MAX_DEPTH:
            return {"__type": "dict", "length": len(value)}
        return {str(k): _summarize_value(v, str(k), depth + 1) for k, v in value.items()}
    return {"__type": type(value).__name__}


class RunPersistenceError(RuntimeError):
    def __init__(
        self,
        message: str,
        *,
        result: RunResult | None = None,
        cause: OSError | None = None,
    ):
        super().__init__(message)
        self.result = result
        self.cause = cause


class EventWriter:
    def __init__(self, run_dir: Path, run_id: str):
        self.run_dir = run_dir
        self.run_id = run_id
        self.path = run_dir / "events.jsonl"
        self._seq = 0
        self._write_lock = asyncio.Lock()

    async def initialize(self) -> None:
        await asyncio.to_thread(self.run_dir.mkdir, parents=True, exist_ok=True)
        if self._seq == 0 and self.path.is_file():
            self._seq = await asyncio.to_thread(self._read_last_seq)

    def _read_last_seq(self) -> int:
        last = 0
        try:
            with self.path.open("r", encoding="utf-8") as stream:
                for line in stream:
                    text = line.strip()
                    if not text:
                        continue
                    try:
                        record = json.loads(text)
                    except ValueError:
                        continue
                    if isinstance(record, dict):
                        seq = record.get("seq")
                        if isinstance(seq, int) and seq > last:
                            last = seq
        except OSError:
            return last
        return last

    async def append(
        self, event_type: str, *, node_id: str | None = None, payload: dict | None = None
    ) -> EventRecord:
        async with self._write_lock:
            self._seq += 1
            event = EventRecord(
                seq=self._seq,
                run_id=self.run_id,
                type=event_type,
                node_id=node_id,
                payload=payload or {},
            )
            line = event.model_dump_json() + "\n"
            try:
                await asyncio.to_thread(self._append_line, line)
            except OSError as exc:
                raise RunPersistenceError(
                    f"Failed to append run event {event_type!r}", cause=exc
                ) from exc
            return event

    def _append_line(self, line: str) -> None:
        with self.path.open("a", encoding="utf-8", newline="\n") as stream:
            stream.write(line)
