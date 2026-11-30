"""工作区级信息展示板（board）的读写帮助模块。

board 是**工作区资产**，不属于任何流程：``<workspace>/boards/<id>.json``，单 JSON 对象。
流程节点只存 board id，多个流程可以写同一块板，所以这里与 ``workers/data_table.py``
有两处刻意差异：

1. **坏文件硬失败**（``BoardCorrupt``），不回落空表。数据表是单流程私有资产，坏文件按
   空表续跑只丢本流程一行；board 跨流程共享，按空表会在下一次保存时把别人的数据整表
   覆盖掉。
2. **每次保存递增 ``revision``**，给编辑器整表编辑做乐观锁（冲突检测在 S3）。

仅依赖 stdlib，不可 import 设计态层（apps/editor）或 runtime。
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

SCHEMA_VERSION = 1
MAX_ROWS = 50_000
MAX_BYTES = 32 * 1024 * 1024
COLUMN_TYPES = frozenset({"text", "number", "boolean", "date", "select", "image"})
RESERVED_PREFIX = "_"

_BOARD_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


class BoardError(Exception):
    """board 读写失败的基类；调用方按子类映射错误码。"""


class BoardNotFound(BoardError):
    """board 文件不存在（而不是内容坏）。"""


class BoardInputError(BoardError):
    """输入不合法：id、列声明或行字段不被接受。"""


class BoardCorrupt(BoardError):
    """已有文件无法解析或结构不合法——必须停，绝不能当空表继续。"""


class BoardConflict(BoardError):
    """界面读到的那一版已经过期（别人写过）——带上两边的 revision，让用户刷新重试。

    不用文件锁：跨进程、跨平台语义不一致，而且编辑器持锁会把运行期写方挂住。
    """

    def __init__(self, board_id: str, expected: int, actual: int):
        super().__init__(
            f"board {board_id} changed since revision {expected} "
            f"(now {actual}); reload and retry"
        )
        self.board_id = board_id
        self.expected = expected
        self.actual = actual


def _now_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def validate_board_id(board_id: str) -> str:
    """校验 board id 并返回；非法名称抛 ``BoardInputError``（防路径穿越）。"""
    if not isinstance(board_id, str) or not _BOARD_ID_RE.match(board_id):
        raise BoardInputError(
            f"invalid board id: {board_id!r}; allowed [A-Za-z0-9_-]{{1,64}}"
        )
    return board_id


def board_file(workspace: str | Path, board_id: str) -> Path:
    """board 文件绝对路径：``<workspace>/boards/<id>.json``。"""
    return Path(workspace) / "boards" / f"{validate_board_id(board_id)}.json"


def empty_board(
    board_id: str,
    columns: list[dict[str, Any]] | None = None,
    title: str | None = None,
) -> dict[str, Any]:
    """缺省空板结构；``columns`` 会先做一次声明校验。"""
    return {
        "schema_version": SCHEMA_VERSION,
        "id": validate_board_id(board_id),
        "title": title or board_id,
        "revision": 0,
        "columns": _validate_columns(columns or []),
        "rows": [],
        "updated_at": _now_iso(),
    }


def _validate_columns(columns: Any) -> list[dict[str, Any]]:
    if not isinstance(columns, list):
        raise BoardInputError("columns must be a list")
    seen: set[str] = set()
    cleaned: list[dict[str, Any]] = []
    for index, raw in enumerate(columns):
        if not isinstance(raw, dict):
            raise BoardInputError(f"column #{index} must be an object")
        key = raw.get("key")
        if not isinstance(key, str) or not key:
            raise BoardInputError(f"column #{index} is missing a non-empty key")
        if key.startswith(RESERVED_PREFIX):
            raise BoardInputError(f"column key {key!r} uses reserved prefix {RESERVED_PREFIX!r}")
        if key in seen:
            raise BoardInputError(f"duplicate column key: {key!r}")
        kind = raw.get("type", "text")
        if kind not in COLUMN_TYPES:
            raise BoardInputError(
                f"column {key!r} has unsupported type {kind!r}; "
                f"allowed {sorted(COLUMN_TYPES)}"
            )
        item: dict[str, Any] = {
            "key": key,
            "label": str(raw.get("label") or key),
            "type": kind,
        }
        if "width" in raw:
            width = raw["width"]
            if not isinstance(width, int) or width <= 0:
                raise BoardInputError(f"column {key!r} width must be a positive integer")
            item["width"] = width
        if "editable" in raw:
            if not isinstance(raw["editable"], bool):
                raise BoardInputError(f"column {key!r} editable must be a boolean")
            item["editable"] = raw["editable"]
        if kind == "select" and "options" in raw:
            options = raw["options"]
            if not isinstance(options, list) or not all(isinstance(v, str) for v in options):
                raise BoardInputError(f"column {key!r} options must be a list of strings")
            item["options"] = list(options)
        seen.add(key)
        cleaned.append(item)
    return cleaned


def create_board(
    workspace: str | Path,
    board_id: str,
    columns: list[dict[str, Any]],
    *,
    title: str | None = None,
    overwrite: bool = False,
) -> dict[str, Any]:
    """新建一块板并落盘；已存在且 ``overwrite=False`` 时拒绝。"""
    path = board_file(workspace, board_id)
    if path.exists() and not overwrite:
        raise BoardInputError(f"board already exists: {board_id}")
    if not columns:
        raise BoardInputError("a board needs at least one column")
    obj = empty_board(board_id, columns, title)
    save_board(workspace, obj)
    return obj


def load_board(workspace: str | Path, board_id: str) -> dict[str, Any]:
    """读取并校验 board；不存在抛 ``BoardNotFound``，内容坏抛 ``BoardCorrupt``。"""
    path = board_file(workspace, board_id)
    try:
        raw = path.read_text(encoding="utf-8")
    except FileNotFoundError as exc:
        raise BoardNotFound(f"unknown board: {board_id}") from exc
    except (OSError, UnicodeDecodeError) as exc:
        raise BoardCorrupt(f"cannot read board {board_id}: {exc}") from exc
    try:
        obj = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise BoardCorrupt(f"board {board_id} is not valid JSON: {exc}") from exc
    if not isinstance(obj, dict):
        raise BoardCorrupt(f"board {board_id} must be a JSON object")
    if obj.get("schema_version") != SCHEMA_VERSION:
        raise BoardCorrupt(
            f"board {board_id} has unsupported schema_version "
            f"{obj.get('schema_version')!r} (expected {SCHEMA_VERSION})"
        )
    if obj.get("id") != board_id:
        raise BoardCorrupt(
            f"board {board_id} declares id {obj.get('id')!r}; file name is the authority"
        )
    try:
        obj["columns"] = _validate_columns(obj.get("columns"))
    except BoardInputError as exc:
        raise BoardCorrupt(f"board {board_id} has invalid columns: {exc}") from exc
    rows = obj.get("rows")
    if not isinstance(rows, list):
        raise BoardCorrupt(f"board {board_id} rows must be a list")
    for index, row in enumerate(rows):
        if not isinstance(row, dict) or not isinstance(row.get("_id"), str):
            raise BoardCorrupt(f"board {board_id} row #{index} is missing _id")
    revision = obj.get("revision")
    if not isinstance(revision, int) or revision < 0:
        raise BoardCorrupt(f"board {board_id} revision must be a non-negative integer")
    return obj


def list_boards(workspace: str | Path) -> list[dict[str, Any]]:
    """列出工作区里的 board 摘要（按 id 排序），给编辑器面板做左栏列表。

    **单块板坏掉不抛**：只让它自己那条带 ``error``，其余照常列出——面板得能打开，
    用户还得知道是哪一块坏了。硬失败留给 ``load_board``（详情与写入走那条）。
    """
    root = Path(workspace) / "boards"
    if not root.is_dir():
        return []
    items: list[dict[str, Any]] = []
    for path in sorted(root.glob("*.json")):
        board_id = path.stem
        try:
            obj = load_board(workspace, board_id)
        except BoardError as exc:
            items.append(
                {
                    "id": board_id,
                    "title": board_id,
                    "rowCount": None,
                    "columnCount": None,
                    "revision": None,
                    "updatedAt": None,
                    "error": str(exc),
                }
            )
            continue
        items.append(
            {
                "id": obj["id"],
                "title": obj.get("title") or obj["id"],
                "rowCount": len(obj["rows"]),
                "columnCount": len(obj["columns"]),
                "revision": obj["revision"],
                "updatedAt": obj.get("updated_at"),
                "error": None,
            }
        )
    return items


def save_board(workspace: str | Path, obj: dict[str, Any]) -> None:
    """校验并原子写回 board；超限或结构不合法抛 ``BoardInputError``。"""
    board_id = validate_board_id(str(obj.get("id") or ""))
    columns = _validate_columns(obj.get("columns"))
    rows = obj.get("rows")
    if not isinstance(rows, list):
        raise BoardInputError("rows must be a list")
    if len(rows) > MAX_ROWS:
        raise BoardInputError(f"board {board_id} exceeds {MAX_ROWS} rows")
    payload_obj = {**obj, "columns": columns}
    payload_obj["updated_at"] = _now_iso()
    payload = json.dumps(payload_obj, ensure_ascii=False, indent=2).encode("utf-8")
    if len(payload) > MAX_BYTES:
        raise BoardInputError(
            f"board {board_id} would exceed {MAX_BYTES} bytes; export and trim it first"
        )
    path = board_file(workspace, board_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    _atomic_write_bytes(path, payload)
    obj["columns"] = columns
    obj["updated_at"] = payload_obj["updated_at"]


def _atomic_write_bytes(path: Path, payload: bytes) -> None:
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=".board-", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(payload)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def append_row(
    workspace: str | Path,
    board_id: str,
    row: dict[str, Any],
    *,
    source: str = "flow",
) -> dict[str, Any]:
    """向 board 追加一行，返回 ``index`` / ``rowCount`` / ``revision``。

    未知列、保留前缀键、非对象行一律拒绝——**不自动加列、不静默丢字段**。
    """
    if not isinstance(row, dict) or not row:
        raise BoardInputError("row must be a non-empty object {column: value}")
    obj = load_board(workspace, board_id)
    # 保留前缀先判：它比「未声明列」更精确——`_id` 之类是结构键，不是用户漏声明的列。
    reserved = sorted(str(key) for key in row if str(key).startswith(RESERVED_PREFIX))
    if reserved:
        raise BoardInputError(
            f"column key(s) use reserved prefix {RESERVED_PREFIX!r}: {', '.join(reserved)}"
        )
    known = {column["key"] for column in obj["columns"]}
    unknown = sorted(str(key) for key in row if key not in known)
    if unknown:
        raise BoardInputError(
            f"unknown column(s) for board {board_id}: {', '.join(unknown)}; "
            "declare them on the board first"
        )
    if len(obj["rows"]) >= MAX_ROWS:
        raise BoardInputError(f"board {board_id} already has {MAX_ROWS} rows")

    record: dict[str, Any] = {
        "_id": _row_id(obj["rows"], row),
        "_source": str(source or "flow"),
        "_at": _now_iso(),
    }
    record.update(row)
    obj["rows"].append(record)
    obj["revision"] = int(obj["revision"]) + 1
    save_board(workspace, obj)
    return {
        "index": len(obj["rows"]),
        "rowCount": len(obj["rows"]),
        "revision": obj["revision"],
    }


def replace_rows(
    workspace: str | Path,
    board_id: str,
    rows: list[dict[str, Any]],
    *,
    base_revision: int | None = None,
    source: str = "manual",
) -> dict[str, Any]:
    """整表替换（界面保存）；``base_revision`` 不匹配抛 ``BoardConflict`` 且**不写盘**。

    静默覆盖别人的行比报错难查得多：流程正在往这块板追加，用户在界面上改完一保存，
    中间那几行就没了。所以乐观锁是硬约束，不是优化。
    """
    if not isinstance(rows, list):
        raise BoardInputError("rows must be a list")
    obj = load_board(workspace, board_id)
    current = int(obj["revision"])
    if base_revision is not None and int(base_revision) != current:
        raise BoardConflict(board_id, int(base_revision), current)
    if len(rows) > MAX_ROWS:
        raise BoardInputError(f"board {board_id} exceeds {MAX_ROWS} rows")

    known = {column["key"] for column in obj["columns"]}
    existing = {row["_id"]: row for row in obj["rows"]}
    now = _now_iso()
    cleaned: list[dict[str, Any]] = []
    seen: set[str] = set()
    for index, raw in enumerate(rows):
        if not isinstance(raw, dict):
            raise BoardInputError(f"row #{index} must be an object")
        # 结构键里只有 `_id` / `_source` / `_at` 可以由界面带回来（保留溯源），其余拒绝。
        reserved = sorted(
            str(key)
            for key in raw
            if str(key).startswith(RESERVED_PREFIX) and key not in ("_id", "_source", "_at")
        )
        if reserved:
            raise BoardInputError(
                f"column key(s) use reserved prefix {RESERVED_PREFIX!r}: {', '.join(reserved)}"
            )
        unknown = sorted(
            str(key)
            for key in raw
            if key not in known and key not in ("_id", "_source", "_at")
        )
        if unknown:
            raise BoardInputError(
                f"unknown column(s) for board {board_id}: {', '.join(unknown)}; "
                "declare them on the board first"
            )
        row_id = str(raw.get("_id") or "").strip()
        if row_id:
            if row_id in seen:
                raise BoardInputError(f"duplicate row id: {row_id}")
        else:
            row_id = _row_id(cleaned, raw)
            while row_id in seen:  # 内容相同的两行不能撞同一个 id
                row_id += "x"
        seen.add(row_id)
        previous = existing.get(row_id) or {}
        record: dict[str, Any] = {
            "_id": row_id,
            "_source": str(raw.get("_source") or previous.get("_source") or source),
            "_at": str(raw.get("_at") or previous.get("_at") or now),
        }
        for key in known:
            if key in raw:
                record[key] = raw[key]
        cleaned.append(record)

    obj["rows"] = cleaned
    obj["revision"] = current + 1
    save_board(workspace, obj)
    return {"rowCount": len(cleaned), "revision": obj["revision"]}


def _row_id(rows: list[Any], row: dict[str, Any]) -> str:
    """内容 + 序号派生行 id：稳定、可测，不引入随机源。"""
    material = f"{len(rows)}|{json.dumps(row, sort_keys=True, ensure_ascii=False)}"
    return "r-" + hashlib.sha1(material.encode("utf-8")).hexdigest()[:8]
