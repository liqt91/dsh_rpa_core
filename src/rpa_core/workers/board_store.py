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

import base64
import binascii
import hashlib
import json
import os
import re
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Any

SCHEMA_VERSION = 2
MAX_ROWS = 50_000
MAX_BYTES = 32 * 1024 * 1024
COLUMN_TYPES = frozenset(
    {"text", "number", "boolean", "date", "select", "multiselect", "image", "file"}
)
# 只有这两种列带「选项」：选项是列声明的一部分，不是行数据。
OPTION_TYPES = frozenset({"select", "multiselect"})
RESERVED_PREFIX = "_"
# 每块板都有的系统列（M122）：来源 / 添加时间。它们不进 ``board.columns``
# （那会被当成业务字段、且 `_` 前缀键被拒），但视图可以引用它们。
SYSTEM_COLUMN_KEYS = frozenset({"_source", "_at"})
DEFAULT_VIEW_ID = "all"
VIEW_SORT_DIRS = frozenset({"asc", "desc"})

# -- 图片列的板资产：格子里的值只是一个文件名，图本身躺在 boards/assets/<board>/ 下。
# 不做「base64 直接进 board.json」：一张截图 400KB 起，几十行就是几十 MB 的 JSON，
# 每次读写整块板都要把它搬一遍。文件名按内容哈希，同一张图粘两次只落一份。
ASSET_SUBDIR = "assets"
ASSET_MAX_BYTES = 8 * 1024 * 1024
ASSET_MIME_EXT = {
    "image/png": "png",
    "image/jpeg": "jpg",
    "image/jpg": "jpg",
    "image/webp": "webp",
    "image/gif": "gif",
    "image/bmp": "bmp",
}
ASSET_EXT_MIME = {ext: mime for mime, ext in ASSET_MIME_EXT.items() if mime != "image/jpg"}
# 文件列不挑格式：PDF / 表格 / 压缩包都是合法资产。扩展名本身保留原样，
# 只有「拿 MIME 推扩展名」时才需要上面那张表。
ASSET_MIME_OCTET = "application/octet-stream"
# 文件名只由哈希与扩展名组成：它会被当成路径段拼，必须自己先挡住穿越。
# 扩展名限 1..10 位字母数字：够覆盖 xlsx/pdf/7z，又不至于让怪字符混进路径。
_ASSET_NAME_RE = re.compile(r"^(?:[0-9a-f]{16})\.([a-z0-9]{1,10})$")
# 文件列的 data URL 不一定以 image/ 开头（PDF 是 application/pdf），所以放宽到任意 MIME。
_DATA_URL_RE = re.compile(r"^data:([a-z0-9][a-z0-9.+-]*/[a-z0-9.+-]+);base64,([A-Za-z0-9+/=\s]+)$")

_BOARD_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
# 自动分配的 id 形态：名称是给人看的，id 是给 board.append 定位用的，两者不互相推导。
_AUTO_ID_RE = re.compile(r"^board-(\d+)$")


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
    # 带本地时区偏移：用户看到的「添加时间」应该是本地时间，不是 UTC。
    # `datetime.now(UTC)` 会写成 `+00:00`，中国用户看到的就是「凌晨 5 点」而不是「下午 1 点」。
    return datetime.now().astimezone().isoformat(timespec="seconds")


def validate_board_id(board_id: str) -> str:
    """校验 board id 并返回；非法名称抛 ``BoardInputError``（防路径穿越）。"""
    if not isinstance(board_id, str) or not _BOARD_ID_RE.match(board_id):
        raise BoardInputError(
            f"invalid board id: {board_id!r}; allowed [A-Za-z0-9_-]{{1,64}}"
        )
    return board_id


def validate_board_title(title: str) -> str:
    """名称是给人看的：允许中文，但不能空、不能只有空白，也不能长到撑破列表。"""
    if not isinstance(title, str) or not title.strip():
        raise BoardInputError("board title must be a non-empty string")
    cleaned = title.strip()
    if len(cleaned) > 120:
        raise BoardInputError("board title must be at most 120 characters")
    return cleaned


def next_board_id(workspace: str | Path) -> str:
    """分配下一块板的 id：序号单调增，删掉旧板也不回收号。

    ★ 不能只扫现存文件：流程里可能还引用着已删的 board-0003，回收这个号会让
    新板静默接到旧流程的写入上。所以序号另存 ``boards/.idcounter``，与现存文件
    取最大值兜底（计数器丢了也不会重复）。
    id 不从名称推导——中文名要 transliteration 才能进 ASCII 白名单，规则一改，
    老板就引用不到了；同名板本就该允许存在（不同月份的同名台账）。
    """
    root = Path(workspace) / "boards"
    highest = 0
    if root.is_dir():
        for path in root.glob("*.json"):
            match = _AUTO_ID_RE.match(path.stem)
            if match:
                highest = max(highest, int(match.group(1)))
        counter = root / ".idcounter"
        if counter.is_file():
            try:
                highest = max(highest, int(counter.read_text(encoding="ascii").strip()))
            except (OSError, ValueError):
                pass  # 计数器损坏时按现存文件续，不因此拒绝建板
    number = highest + 1
    root.mkdir(parents=True, exist_ok=True)
    _atomic_write_bytes(root / ".idcounter", str(number).encode("ascii"))
    return f"board-{number:04d}"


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
        "title": validate_board_title(title) if title is not None else board_id,
        "revision": 0,
        "columns": _validate_columns(columns or []),
        "views": [default_view()],
        "activeView": DEFAULT_VIEW_ID,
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
        if kind in OPTION_TYPES and "options" in raw:
            options = raw["options"]
            if not isinstance(options, list) or not all(isinstance(v, str) for v in options):
                raise BoardInputError(f"column {key!r} options must be a list of strings")
            item["options"] = list(options)
        seen.add(key)
        cleaned.append(item)
    return cleaned


def default_view() -> dict[str, Any]:
    """每块板至少有一个「全部」视图：没有视图就没有「看法」的落点。"""
    return {
        "id": DEFAULT_VIEW_ID,
        "name": "全部",
        "filter": "",
        "groupBy": None,
        "hidden": [],
        "sort": [],
        "widths": {},
    }


def _validate_views(views: Any, columns: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """校验视图声明：filter/groupBy/hidden/sort 只能引用已声明的列 key。

    视图是「看法」，不是第二份数据：它引用未知列时界面会静默什么都不显示，
    比直接报「列不存在」难查得多，所以这里硬拒。

    M122 起系统列（来源 ``_source`` / 添加时间 ``_at``）也合法：它们是「每块板都有
    的默认列」，不进 ``board.columns``，但视图要能隐藏/排序/按它们分组。
    """
    if not isinstance(views, list) or not views:
        raise BoardInputError("views must be a non-empty list")
    known = {column["key"] for column in columns} | SYSTEM_COLUMN_KEYS
    seen: set[str] = set()
    cleaned: list[dict[str, Any]] = []
    for index, raw in enumerate(views):
        if not isinstance(raw, dict):
            raise BoardInputError(f"view #{index} must be an object")
        view_id = raw.get("id")
        if not isinstance(view_id, str) or not view_id or view_id in seen:
            raise BoardInputError(f"view #{index} needs a unique non-empty id")
        seen.add(view_id)
        name = raw.get("name")
        if not isinstance(name, str) or not name.strip() or len(name) > 80:
            raise BoardInputError(f"view {view_id!r} name must be 1..80 characters")
        text = raw.get("filter", "")
        if not isinstance(text, str) or len(text) > 1000:
            raise BoardInputError(f"view {view_id!r} filter must be a string of at most 1000 chars")
        group_by = raw.get("groupBy")
        if group_by is not None and (not isinstance(group_by, str) or group_by not in known):
            raise BoardInputError(
                f"view {view_id!r} groupBy references unknown column {group_by!r}"
            )
        hidden = raw.get("hidden", [])
        if not isinstance(hidden, list) or not all(isinstance(key, str) for key in hidden):
            raise BoardInputError(f"view {view_id!r} hidden must be a list of column keys")
        unknown_hidden = sorted({key for key in hidden if key not in known})
        if unknown_hidden:
            raise BoardInputError(
                f"view {view_id!r} hidden references unknown column(s): {', '.join(unknown_hidden)}"
            )
        sorts = raw.get("sort", [])
        if not isinstance(sorts, list):
            raise BoardInputError(f"view {view_id!r} sort must be a list")
        clean_sorts: list[dict[str, str]] = []
        for item in sorts:
            if not isinstance(item, dict):
                raise BoardInputError(f"view {view_id!r} sort item must be an object")
            field = item.get("field")
            direction = item.get("dir", "asc")
            if field not in known or direction not in VIEW_SORT_DIRS:
                raise BoardInputError(
                    f"view {view_id!r} sort must be {{field: known column, dir: asc|desc}}"
                )
            clean_sorts.append({"field": field, "dir": direction})
        # M122：列宽可以挂在视图上（尤其系统列——它们不在 board.columns 里）。
        # 形状：{ 列 key: 正整数像素 }；只认已声明列（含系统列），别的键丢弃。
        widths_raw = raw.get("widths")
        widths: dict[str, int] = {}
        if widths_raw is not None:
            if not isinstance(widths_raw, dict):
                raise BoardInputError(f"view {view_id!r} widths must be an object")
            for key, value in widths_raw.items():
                if key not in known:
                    continue
                if isinstance(value, bool) or not isinstance(value, (int, float)):
                    raise BoardInputError(f"view {view_id!r} widths[{key!r}] must be a number")
                width = int(value)
                if width <= 0 or width > 4000:
                    raise BoardInputError(f"view {view_id!r} widths[{key!r}] out of range")
                widths[str(key)] = width
        cleaned.append(
            {
                "id": view_id,
                "name": name.strip(),
                "filter": text,
                "groupBy": group_by,
                "hidden": list(dict.fromkeys(hidden)),
                "sort": clean_sorts,
                "widths": widths,
            }
        )
    return cleaned


def _validate_active_view(active: Any, views: list[dict[str, Any]]) -> str:
    ids = {view["id"] for view in views}
    if not isinstance(active, str) or active not in ids:
        raise BoardInputError(f"activeView must refer to one of {sorted(ids)}")
    return active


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
        obj["views"] = _validate_views(obj.get("views"), obj["columns"])
        obj["activeView"] = _validate_active_view(obj.get("activeView"), obj["views"])
    except BoardInputError as exc:
        raise BoardCorrupt(f"board {board_id} has invalid schema: {exc}") from exc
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
    views = _validate_views(obj.get("views"), columns)
    active_view = _validate_active_view(obj.get("activeView"), views)
    rows = obj.get("rows")
    if not isinstance(rows, list):
        raise BoardInputError("rows must be a list")
    if len(rows) > MAX_ROWS:
        raise BoardInputError(f"board {board_id} exceeds {MAX_ROWS} rows")
    payload_obj = {**obj, "columns": columns, "views": views, "activeView": active_view}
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
    obj["views"] = views
    obj["activeView"] = active_view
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


def _require_revision(obj: dict[str, Any], base_revision: int | None) -> int:
    """乐观锁共用：版本对不上抛冲突，调用方一律不写盘。"""
    current = int(obj["revision"])
    if base_revision is not None and int(base_revision) != current:
        raise BoardConflict(str(obj["id"]), int(base_revision), current)
    return current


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
    current = _require_revision(obj, base_revision)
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


def save_board_schema(
    workspace: str | Path,
    board_id: str,
    columns: list[dict[str, Any]],
    *,
    base_revision: int | None = None,
) -> dict[str, Any]:
    """保存字段定义（增列 / 改类型 / 改选项 / 改宽），带同样的乐观锁。

    列 key 是行的存储键，改名等于丢数据，所以只允许新增或原地修改；
    类型可改但不自动转换已有值——开发期硬切，不做隐式数据迁移。
    """
    cleaned = _validate_columns(columns)
    obj = load_board(workspace, board_id)
    current = _require_revision(obj, base_revision)
    existing = {column["key"] for column in obj["columns"]}
    incoming = {column["key"] for column in cleaned}
    removed = sorted(existing - incoming)
    if removed:
        raise BoardInputError(
            f"column key(s) cannot be removed or renamed: {', '.join(removed)}; "
            "hide them in a view instead"
        )
    obj["columns"] = cleaned
    # 视图可能引用了旧选项/宽，key 没变所以校验仍成立；顺手再过一遍更稳。
    obj["views"] = _validate_views(obj.get("views"), cleaned)
    obj["revision"] = current + 1
    save_board(workspace, obj)
    return {"columns": cleaned, "views": obj["views"], "revision": obj["revision"]}


def save_board_views(
    workspace: str | Path,
    board_id: str,
    views: list[dict[str, Any]],
    active_view: str,
    *,
    base_revision: int | None = None,
) -> dict[str, Any]:
    """保存视图定义（看法），不改 rows；同样带乐观锁。"""
    obj = load_board(workspace, board_id)
    current = _require_revision(obj, base_revision)
    cleaned = _validate_views(views, obj["columns"])
    active = _validate_active_view(active_view, cleaned)
    obj["views"] = cleaned
    obj["activeView"] = active
    obj["revision"] = current + 1
    save_board(workspace, obj)
    return {"views": cleaned, "activeView": active, "revision": obj["revision"]}


def _row_id(rows: list[Any], row: dict[str, Any]) -> str:
    """内容 + 序号派生行 id：稳定、可测，不引入随机源。"""
    material = f"{len(rows)}|{json.dumps(row, sort_keys=True, ensure_ascii=False)}"
    return "r-" + hashlib.sha1(material.encode("utf-8")).hexdigest()[:8]


# -- 图片资产（M120）：格子存文件名，图落 boards/assets/<board>/<sha1前16>.<ext> -----


def assets_dir(workspace: str | Path, board_id: str) -> Path:
    """某块板的资产目录：``boards/assets/<id>/``。"""
    return Path(workspace) / "boards" / ASSET_SUBDIR / validate_board_id(board_id)


def validate_asset_name(name: Any) -> str:
    """校验格子里的资产名；非法（含路径穿越）一律拒绝，不尝试「清洗后继续用」。"""
    if not isinstance(name, str) or not _ASSET_NAME_RE.match(name):
        raise BoardInputError(f"invalid board asset name: {name!r}")
    return name


def asset_path(workspace: str | Path, board_id: str, name: str) -> Path:
    return assets_dir(workspace, board_id) / validate_asset_name(name)


def save_asset(
    workspace: str | Path,
    board_id: str,
    data_url: Any,
    *,
    filename: str | None = None,
) -> dict[str, Any]:
    """把 ``data:<mime>;base64,`` 落成资产文件，返回 ``{name, bytes}``。

    界面粘贴/选文件进来的就是 data URL（浏览器只给 Blob），所以解析放这一侧：
    前端不做 base64 解码，也就不必为「解出来多大」再写一遍上限判断。
    同名（同内容）不重写——同一张图/同一个文件传两次只占一份磁盘。

    扩展名的取法：优先用 MIME 表（图片），认不出的类型从 ``filename`` 借原扩展名，
    两边都没有就落 ``.bin``。**绝不把 MIME 里的 ``/``、``+`` 之类带进文件名**。
    """
    if not isinstance(data_url, str):
        raise BoardInputError("asset data must be a data URL string")
    match = _DATA_URL_RE.match(data_url.strip())
    if not match:
        raise BoardInputError("asset data must look like data:<mime>;base64,...")
    mime = match.group(1).lower()
    ext = ASSET_MIME_EXT.get(mime)
    if not ext:
        # 非图片（PDF / 表格 / 压缩包）：扩展名从用户给的原名借，借不到就是 bin。
        raw_ext = Path(str(filename or "")).suffix.lstrip(".").lower()
        ext = raw_ext if re.fullmatch(r"[a-z0-9]{1,10}", raw_ext) else "bin"
    try:
        payload = base64.b64decode(match.group(2), validate=True)
    except (binascii.Error, ValueError) as exc:
        raise BoardInputError(f"asset data is not valid base64: {exc}") from exc
    if not payload:
        raise BoardInputError("asset data is empty")
    if len(payload) > ASSET_MAX_BYTES:
        raise BoardInputError(
            f"asset is {len(payload)} bytes; the limit is {ASSET_MAX_BYTES}"
        )
    name = f"{hashlib.sha1(payload).hexdigest()[:16]}.{ext}"
    path = assets_dir(workspace, board_id) / name
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        _atomic_write_bytes(path, payload)
    return {"name": name, "bytes": len(payload)}


def read_asset(workspace: str | Path, board_id: str, name: str) -> bytes | None:
    """读一张资产；不存在回 ``None``（图被删是正常状态，不是错误）。"""
    path = asset_path(workspace, board_id, name)
    try:
        return path.read_bytes()
    except OSError:
        return None


def asset_data_url(workspace: str | Path, board_id: str, name: str) -> str | None:
    """资产 → 可直接塞 canvas/``<img>`` 的 data URL；读不到回 ``None``。"""
    payload = read_asset(workspace, board_id, name)
    if payload is None:
        return None
    mime = ASSET_EXT_MIME.get(Path(name).suffix.lstrip("."), ASSET_MIME_OCTET)
    return f"data:{mime};base64," + base64.b64encode(payload).decode("ascii")


def update_cells(
    workspace: str | Path,
    board_id: str,
    row_id: str,
    cells: dict[str, Any],
    *,
    base_revision: int | None = None,
    source: str = "manual",
) -> dict[str, Any]:
    """改某一行的几列（界面「修改单元格」指令）；``base_revision`` 不匹配抛 ``BoardConflict``。

    与 `replace_rows` 的区别：只动指定列，其他列原样保留——「改状态」不该把「备注」冲掉。
    """
    if not isinstance(row_id, str) or not row_id:
        raise BoardInputError("row_id must be a non-empty string")
    if not isinstance(cells, dict) or not cells:
        raise BoardInputError("cells must be a non-empty object {column: value}")
    obj = load_board(workspace, board_id)
    current = _require_revision(obj, base_revision)

    # 系统列（_source/_at）不许被流程改：它们是「这行哪来的」的证据，改了等于毁迹。
    # 先查系统列再查未知列——否则 _source 会先被「unknown column」拦掉，报错不对。
    for key in cells:
        if str(key).startswith(RESERVED_PREFIX):
            raise BoardInputError(
                f"cannot modify system column {key!r} (reserved prefix {RESERVED_PREFIX!r})"
            )
    known = {column["key"] for column in obj["columns"]}
    unknown = sorted(str(key) for key in cells if key not in known)
    if unknown:
        raise BoardInputError(
            f"unknown column(s) for board {board_id}: {', '.join(unknown)}"
        )

    target = None
    for row in obj["rows"]:
        if row.get("_id") == row_id:
            target = row
            break
    if target is None:
        raise BoardInputError(f"row {row_id!r} not found in board {board_id}")

    now = _now_iso()
    for key, value in cells.items():
        target[key] = value
    target["_at"] = now  # 修改时间刷新（添加时间不动）
    obj["revision"] = current + 1
    obj["updated_at"] = now
    save_board(workspace, obj)
    return {"rowCount": len(obj["rows"]), "revision": obj["revision"]}
