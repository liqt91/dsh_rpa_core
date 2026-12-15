import ast
import copy
import datetime
import hashlib
import json
import re
import shutil
import sys
import time
from pathlib import Path
from typing import Any

from rpa_core.model.command import (
    CommandInvocation,
    CommandResult,
    EffectKind,
    EffectRecord,
)
from rpa_core.model.errors import ErrorCode
from rpa_core.model.field_value import value_to_text
from rpa_core.workers import board_store as _board
from rpa_core.workers import data_table as _table
from rpa_core.workers.webpage import WebPage, session_tab_id

_TEMPLATE_PLACEHOLDER = re.compile(r"\{([A-Za-z_]\w*)\}")


def _resolve_output_path(inputs: dict) -> tuple[Path, Path]:
    workspace = Path(str(inputs["workspace"])).resolve()
    raw_path = Path(str(inputs["path"]))
    if raw_path.is_absolute():
        output_path = raw_path.resolve()
    else:
        output_path = (workspace / raw_path).resolve()
    return workspace, output_path


def _within_workspace(workspace: Path, output_path: Path) -> bool:
    return output_path == workspace or workspace in output_path.parents


def _write_effect(
    invocation: CommandInvocation, operation: str, output_path: Path
) -> CommandResult:
    normalized_path = str(output_path)
    idempotency_key = hashlib.sha256(normalized_path.encode("utf-8")).hexdigest()
    return CommandResult.success(
        outputs={"path": normalized_path},
        effects=[
            EffectRecord.committed(
                invocation,
                kind=EffectKind.IDEMPOTENT_WRITE,
                resource=f"file:{normalized_path}",
                idempotency_key=idempotency_key,
                details={"operation": operation},
            )
        ],
    )


def _read_effect(invocation: CommandInvocation, path: Path) -> list[EffectRecord]:
    """读取类命令的 READ 证据（orchestrator 对非 pure 命令要求返回）。"""
    return [
        EffectRecord.committed(
            invocation,
            kind=EffectKind.READ,
            resource=f"file:{path}",
        )
    ]


def _unsafe_write_effect(
    invocation: CommandInvocation, operation: str, path: Path
) -> list[EffectRecord]:
    """非幂等写（追加/删除）的 UNSAFE_WRITE 证据。"""
    return [
        EffectRecord.committed(
            invocation,
            kind=EffectKind.UNSAFE_WRITE,
            resource=f"file:{path}",
            details={"operation": operation},
        )
    ]


# data.setVar 类型格式化的报错文案（对标影刀「设置变量」变量类型）
_TYPE_COERCE_MSG = {
    "number": "值无法转成数字",
    "boolean": "值无法转成布尔",
    "object": "值无法转成对象（需 JSON 对象或 JSON 字符串）",
    "array": "值无法转成数组（需 JSON 数组或 JSON 字符串）",
}


def _coerce_by_type(value: Any, var_type: str) -> Any:
    """把变量值按 varType 格式化为目标类型，空值给该类型默认值（对标影刀）。"""
    if var_type == "string":
        return "" if value is None else str(value)
    if var_type == "number":
        if value is None:
            return 0
        if isinstance(value, bool):
            return int(value)
        if isinstance(value, (int, float)):
            return value
        if isinstance(value, str):
            stripped = value.strip()
            if not stripped:
                return 0
            try:
                return int(stripped)
            except ValueError:
                try:
                    return float(stripped)
                except ValueError:
                    raise ValueError(_TYPE_COERCE_MSG["number"]) from None
        raise ValueError(_TYPE_COERCE_MSG["number"])
    if var_type == "boolean":
        if value is None:
            return False
        if isinstance(value, bool):
            return value
        if isinstance(value, (int, float)):
            return bool(value)
        if isinstance(value, str):
            return value.strip().lower() in ("true", "1", "yes")
        raise ValueError(_TYPE_COERCE_MSG["boolean"])
    if var_type == "object":
        if value is None:
            return {}
        if isinstance(value, dict):
            return value
        if isinstance(value, str):
            text = value.strip()
            if not text:
                return {}
            try:
                parsed = json.loads(text)
            except json.JSONDecodeError:
                raise ValueError(_TYPE_COERCE_MSG["object"]) from None
            if not isinstance(parsed, dict):
                raise ValueError(_TYPE_COERCE_MSG["object"])
            return parsed
        raise ValueError(_TYPE_COERCE_MSG["object"])
    if var_type == "array":
        if value is None:
            return []
        if isinstance(value, list):
            return value
        if isinstance(value, str):
            text = value.strip()
            if not text:
                return []
            try:
                parsed = json.loads(text)
            except json.JSONDecodeError:
                raise ValueError(_TYPE_COERCE_MSG["array"]) from None
            if not isinstance(parsed, list):
                raise ValueError(_TYPE_COERCE_MSG["array"])
            return parsed
        raise ValueError(_TYPE_COERCE_MSG["array"])
    # auto / 未知类型：原样返回
    return value


class _AttrDict(dict):
    """同时支持下标与属性点号读取的字典，供 Py 模式兼容 inputs.who / loop.row 等引用。"""

    def __getattr__(self, name: str) -> Any:
        if name in self:
            return self[name]
        raise AttributeError(name)


def _wrap_attr_dict(value: Any) -> Any:
    if isinstance(value, dict):
        return _AttrDict({key: _wrap_attr_dict(item) for key, item in value.items()})
    if isinstance(value, list):
        return [_wrap_attr_dict(item) for item in value]
    return value


def _jsonable(value: Any) -> Any:
    """把求值结果收敛为 JSON 可序列化形态，避免子进程回传失败。"""
    if isinstance(value, WebPage):
        # 对象边界：返回给流程存储的是会话 ID，不是 repr，更不能带 RPC 客户端跨进程序列化。
        return value.session_id
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, dict):
        return {str(key): _jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_jsonable(item) for item in value]
    return str(value)


def _eval_source(source: str, namespace: dict) -> Any:
    """执行多行表达式，返回最后一个表达式的值。

    运行在 worker 子进程内（不在 orchestrator 进程），与 data.* 命令同一隔离模型。
    """
    stripped = source.strip()
    if not stripped:
        return None
    tree = ast.parse(stripped, mode="exec")
    if not tree.body:
        return None
    if isinstance(tree.body[-1], ast.Expr):
        last_expr = ast.Expression(body=tree.body[-1].value)
        prefix = ast.Module(body=tree.body[:-1], type_ignores=[])
        if prefix.body:
            exec(compile(prefix, "<python_worker>", "exec"), namespace)
        return eval(compile(last_expr, "<python_worker>", "eval"), namespace)
    exec(compile(tree, "<python_worker>", "exec"), namespace)
    return None


def _eval_expression(invocation: CommandInvocation) -> CommandResult:
    """python 模式字段求值：注入流程变量与只读内置作用域，支持赋值并回传新增/变更变量。"""
    expressions = invocation.inputs.get("expressions") or {}
    variables = invocation.inputs.get("variables") or {}
    builtins = invocation.inputs.get("builtins") or {}
    # 普通/JS 引用仍拿到会话 ID；这里只替换 Py 命名空间里的对象绑定。
    webpage_aliases = set(invocation.inputs.get("webpageAliases") or [])
    # 会话 ID → tabId 的换算也带进子进程：builtins.steps 里有会话绑定记录，
    # 不换算的话对象方法会把 UUID 当 tabId 传给 chrome.tabs.get。
    tab_scopes = {"steps": builtins.get("steps") or {}}
    variables = {
        key: (
            WebPage(value, tab_id=session_tab_id(tab_scopes, value))
            if key in webpage_aliases and isinstance(value, str)
            else value
        )
        for key, value in variables.items()
    }
    before = copy.deepcopy(variables)
    builtins_snapshot = {
        key: _wrap_attr_dict(copy.deepcopy(value))
        for key, value in builtins.items()
        if not key.startswith("__")
    }
    namespace: dict = {}
    # 内置作用域（inputs / loop / steps / 错误变量）先注入，同名流程变量优先覆盖
    namespace.update(copy.deepcopy(builtins_snapshot))
    namespace.update(copy.deepcopy(variables))
    values: dict[str, Any] = {}
    error_field: str | None = None
    error_text: str | None = None
    for field, source in expressions.items():
        try:
            values[field] = _eval_source(str(source), namespace)
        except Exception as exc:
            error_field = field
            error_text = f"{type(exc).__name__}: {exc}"
            break
    if error_text is not None:
        return CommandResult.failure(
            ErrorCode.SCRIPT_FAILED,
            f"Python expression failed in field '{error_field}': {error_text}",
        )
    assigned = {
        key: _jsonable(value)
        for key, value in namespace.items()
        # 过滤 exec/eval 自动注入的 __builtins__ 等内部键，且未改动的内置作用域不回写到 variables
        if not key.startswith("__")
        and (
            (key in before and before[key] != value)
            or (
                key not in before
                and (key not in builtins_snapshot or builtins_snapshot[key] != value)
            )
        )
    }
    return CommandResult.success(
        outputs={
            "values": {key: _jsonable(value) for key, value in values.items()},
            "assignedVariables": assigned,
        }
    )


def _execute_table_command(invocation: CommandInvocation) -> CommandResult:
    """data.table.* 系列：读写流程数据表格（文件位于 flow_dir/data/*.json）。"""
    inputs = invocation.inputs
    flow_dir = inputs.get("flowDir")
    if not flow_dir:
        return CommandResult.failure(
            ErrorCode.INVALID_INPUT,
            "missing flowDir; table commands require runtime flowDir injection",
        )
    table = str(inputs.get("table") or "default")
    try:
        handler = _TABLE_HANDLERS[invocation.command_id]
    except KeyError:
        return CommandResult.failure(
            ErrorCode.COMMAND_NOT_FOUND,
            f"Unsupported table command: {invocation.command_id}",
        )
    try:
        return handler(invocation, flow_dir, table, inputs)
    except _TableInputError as exc:
        code = ErrorCode.CAPABILITY_DENIED if exc.outside else ErrorCode.INVALID_INPUT
        return CommandResult.failure(code, str(exc))
    except ValueError as exc:
        # 表格名非法等输入问题
        return CommandResult.failure(ErrorCode.INVALID_INPUT, str(exc))


class _TableInputError(Exception):
    """表格命令输入错误；outside=True 表示越权（如导出路径逃逸流程目录）。"""

    def __init__(self, message: str, *markers, outside: bool = False):
        super().__init__(message)
        self.outside = outside


def _table_row_index(value) -> int:
    try:
        index = int(value)
    except (TypeError, ValueError) as exc:
        raise _TableInputError("row must be an integer") from exc
    if index < 1:
        raise _TableInputError("row must be >= 1")
    return index


def _table_ensure_column(obj: dict, label: str) -> str:
    """按列 label 取列 key；列不存在则自动追加到 schema（对齐影刀动态加列语义）。

    行数据按列 label 寻址（key 即 label），导出按 columns 顺序带表头。
    """
    for column in obj["columns"]:
        if column.get("label") == label:
            return str(column["key"])
    obj["columns"].append({"key": str(label), "label": str(label), "type": "text"})
    return str(label)


def _table_effect(
    invocation: CommandInvocation, kind: EffectKind, resource: str, *, idempotency: bool
) -> list[EffectRecord]:
    """按 manifest 声明构造匹配的 COMMITTED 证据（orchestrator 校验非 pure 命令必须返回）。"""
    idempotency_key = hashlib.sha256(resource.encode("utf-8")).hexdigest() if idempotency else None
    return [
        EffectRecord.committed(
            invocation,
            kind=kind,
            resource=f"file:{resource}",
            idempotency_key=idempotency_key,
        )
    ]


def _table_get_cell(invocation, flow_dir: str, table: str, inputs: dict) -> CommandResult:
    obj = _table.load_table(flow_dir, table)
    row = _table_row_index(inputs.get("row"))
    column = str(inputs.get("column") or "")
    var_name = str(inputs["varName"])
    key = _table.column_key_by_label(obj["columns"], column)
    rows = obj["rows"]
    value = rows[row - 1].get(key) if 0 < row <= len(rows) else None
    return CommandResult.success(
        value=value,
        outputs={"varName": var_name, "value": value},
        effects=_table_effect(
            invocation, EffectKind.READ, str(_table.table_file(flow_dir, table)), idempotency=False
        ),
    )


def _table_set_cell(invocation, flow_dir: str, table: str, inputs: dict) -> CommandResult:
    obj = _table.load_table(flow_dir, table)
    row = _table_row_index(inputs.get("row"))
    column = str(inputs.get("column") or "")
    key = _table_ensure_column(obj, column)
    rows = obj["rows"]
    while len(rows) < row:
        rows.append({})
    rows[row - 1][key] = inputs["value"]
    _table.save_table(obj, flow_dir, table)
    resource = str(_table.table_file(flow_dir, table))
    return CommandResult.success(
        value=None,
        outputs={"cellCount": 1},
        effects=_table_effect(invocation, EffectKind.IDEMPOTENT_WRITE, resource, idempotency=True),
    )


def _table_append_row(invocation, flow_dir: str, table: str, inputs: dict) -> CommandResult:
    row_input = inputs.get("row")
    if not isinstance(row_input, dict):
        raise _TableInputError("row must be an object {column: value}")
    obj = _table.load_table(flow_dir, table)
    new_row = {
        _table_ensure_column(obj, str(label)): value
        for label, value in row_input.items()
    }
    obj["rows"].append(new_row)
    _table.save_table(obj, flow_dir, table)
    count = len(obj["rows"])
    resource = str(_table.table_file(flow_dir, table))
    return CommandResult.success(
        value=None,
        outputs={"index": count, "rowCount": count},
        effects=_table_effect(invocation, EffectKind.UNSAFE_WRITE, resource, idempotency=False),
    )


def _table_delete_row(invocation, flow_dir: str, table: str, inputs: dict) -> CommandResult:
    obj = _table.load_table(flow_dir, table)
    row = _table_row_index(inputs.get("row"))
    rows = obj["rows"]
    if row > len(rows):
        raise _TableInputError(f"row {row} out of range (only {len(rows)} rows)")
    del rows[row - 1]
    _table.save_table(obj, flow_dir, table)
    resource = str(_table.table_file(flow_dir, table))
    return CommandResult.success(
        value=None,
        outputs={"rowCount": len(rows)},
        effects=_table_effect(invocation, EffectKind.UNSAFE_WRITE, resource, idempotency=False),
    )


def _table_clear(invocation, flow_dir: str, table: str, inputs: dict) -> CommandResult:
    obj = _table.load_table(flow_dir, table)
    obj["rows"] = []
    _table.save_table(obj, flow_dir, table)
    resource = str(_table.table_file(flow_dir, table))
    return CommandResult.success(
        value=None,
        outputs={"rowCount": 0},
        effects=_table_effect(
            invocation, EffectKind.IDEMPOTENT_WRITE, resource, idempotency=True
        ),
    )


def _table_export_csv(invocation, flow_dir: str, table: str, inputs: dict) -> CommandResult:
    obj = _table.load_table(flow_dir, table)
    base = Path(flow_dir).resolve()
    raw_path = str(inputs.get("path") or "").strip()
    if raw_path:
        candidate = Path(raw_path)
        output_path = (
            candidate.resolve() if candidate.is_absolute() else (base / candidate).resolve()
        )
    else:
        output_path = _table.table_file(flow_dir, table).with_suffix(".csv")
    # 只允许导出到流程目录内，防止越权写任意路径
    if output_path != base and base not in output_path.parents:
        raise _TableInputError("export path must stay inside flow dir", outside=True)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_bytes(_table.rows_to_csv(obj["columns"], obj["rows"]))
    resource = str(output_path.resolve())
    return CommandResult.success(
        outputs={"path": resource},
        effects=_table_effect(
            invocation, EffectKind.IDEMPOTENT_WRITE, resource, idempotency=True
        ),
    )


_TABLE_HANDLERS = {
    "data.table.getCell": _table_get_cell,
    "data.table.setCell": _table_set_cell,
    "data.table.appendRow": _table_append_row,
    "data.table.deleteRow": _table_delete_row,
    "data.table.clear": _table_clear,
    "data.table.exportCsv": _table_export_csv,
}


def _execute_board_append(invocation: CommandInvocation) -> CommandResult:
    """board.append：向工作区展示板追加一行（board 不存在即失败，不自动建板）。"""
    inputs = invocation.inputs
    workspace = inputs.get("workspaceDir")
    if not workspace:
        return CommandResult.failure(
            ErrorCode.INVALID_INPUT,
            "missing workspaceDir; board commands require runtime workspace injection",
        )
    board_id = inputs.get("board")
    if not isinstance(board_id, str) or not board_id:
        return CommandResult.failure(
            ErrorCode.INVALID_INPUT, "board must be a non-empty string"
        )
    row = inputs.get("row")
    if not isinstance(row, dict):
        return CommandResult.failure(
            ErrorCode.INVALID_INPUT, "row must be an object {column: value}"
        )
    flow_dir = inputs.get("flowDir")
    source = Path(str(flow_dir)).name if flow_dir else "flow"
    try:
        result = _board.append_row(str(workspace), board_id, row, source=source)
    except _board.BoardNotFound as exc:
        return CommandResult.failure(ErrorCode.INVALID_INPUT, str(exc))
    except _board.BoardInputError as exc:
        return CommandResult.failure(ErrorCode.INVALID_INPUT, str(exc))
    except _board.BoardCorrupt as exc:
        return CommandResult.failure(ErrorCode.PERSISTENCE_FAILED, str(exc))
    except OSError as exc:
        return CommandResult.failure(
            ErrorCode.PERSISTENCE_FAILED, f"cannot write board: {exc}"
        )
    resource = str(_board.board_file(str(workspace), board_id))
    return CommandResult.success(
        outputs=result,
        effects=_unsafe_write_effect(invocation, "board.append", Path(resource)),
    )


def _execute_board_update(invocation: CommandInvocation) -> CommandResult:
    """board.update：修改某一行的几列（只动指定列，其他列原样保留）。"""
    inputs = invocation.inputs
    workspace = inputs.get("workspaceDir")
    if not workspace:
        return CommandResult.failure(
            ErrorCode.INVALID_INPUT,
            "missing workspaceDir; board commands require runtime workspace injection",
        )
    board_id = inputs.get("board")
    if not isinstance(board_id, str) or not board_id:
        return CommandResult.failure(
            ErrorCode.INVALID_INPUT, "board must be a non-empty string"
        )
    row_id = inputs.get("rowId")
    if not isinstance(row_id, str) or not row_id:
        return CommandResult.failure(
            ErrorCode.INVALID_INPUT, "rowId must be a non-empty string"
        )
    cells = inputs.get("cells")
    if not isinstance(cells, dict) or not cells:
        return CommandResult.failure(
            ErrorCode.INVALID_INPUT, "cells must be a non-empty object {column: value}"
        )
    try:
        result = _board.update_cells(str(workspace), board_id, row_id, cells)
    except _board.BoardNotFound as exc:
        return CommandResult.failure(ErrorCode.INVALID_INPUT, str(exc))
    except _board.BoardInputError as exc:
        return CommandResult.failure(ErrorCode.INVALID_INPUT, str(exc))
    except _board.BoardCorrupt as exc:
        return CommandResult.failure(ErrorCode.PERSISTENCE_FAILED, str(exc))
    except OSError as exc:
        return CommandResult.failure(
            ErrorCode.PERSISTENCE_FAILED, f"cannot write board: {exc}"
        )
    resource = str(_board.board_file(str(workspace), board_id))
    return CommandResult.success(
        outputs=result,
        effects=_unsafe_write_effect(invocation, "board.update", Path(resource)),
    )


class _ValueInputError(ValueError):
    """数据处理指令的入参不合型 / 取值越界。

    错误码**由 raise 现场给出**，不在一个统一的捕获点里硬编码：`check_error_contract`
    按「命令分支 / 注册表 handler 体里出现的 `ErrorCode.X`」切片，码写在捕获点会让这
    23 条命令集体落进 `unsliced`（「不可静态证明」），从此不受错误契约检查——那正是
    这个门禁要防的「静默出口」。写在 raise 现场，代价是重复一个常量，换来的是
    每条命令的错误面都真的被查过。
    """

    def __init__(self, code: ErrorCode, message: str):
        super().__init__(message)
        self.code = code


_STANDARD_DELIMITERS = {"space": " ", "tab": "\t", "newline": "\n"}

# 单行控件里按回车就是提交表单，所以「换行」只能写成 `\n`；这层还原不是语法糖，
# 而是这个控件形态下唯一能表达换行的办法。
_ESCAPE_SEQUENCES = {"\\n": "\n", "\\t": "\t", "\\r": "\r", "\\\\": "\\"}


def _expand_escapes(text: str) -> str:
    return re.sub(r"\\(?:[ntr]|\\)", lambda found: _ESCAPE_SEQUENCES[found.group(0)], text)


def _require_text(value: Any, label: str) -> str:
    if not isinstance(value, str):
        raise _ValueInputError(ErrorCode.INVALID_INPUT, f"{label}必须是文本")
    return value


def _text_split(invocation: CommandInvocation) -> CommandResult:
    text = _require_text(invocation.inputs.get("text", ""), "文本内容")
    mode = str(invocation.inputs.get("separator") or "space")
    custom = invocation.inputs.get("customSeparator")
    as_regex = bool(invocation.inputs.get("isRegex", False))
    remove_empty = bool(invocation.inputs.get("removeEmpty", False))
    if mode == "custom":
        delimiter = _expand_escapes(str(custom or ""))
        if not delimiter:
            raise _ValueInputError(
                ErrorCode.INVALID_INPUT, "分隔符选「自定义」时必须填分隔符内容"
            )
    elif mode in _STANDARD_DELIMITERS:
        delimiter = _STANDARD_DELIMITERS[mode]
    else:
        raise _ValueInputError(ErrorCode.INVALID_INPUT, f"未知的分隔符类型：{mode}")
    if as_regex:
        try:
            parts = re.compile(delimiter).split(text)
        except re.error as exc:
            raise _ValueInputError(
                ErrorCode.INVALID_INPUT, f"分隔符不是合法的正则表达式：{exc}"
            ) from exc
    else:
        parts = text.split(delimiter)
    if remove_empty:
        parts = [item for item in parts if item.strip()]
    return CommandResult.success(value=parts, outputs={"items": parts, "count": len(parts)})


def _text_join(invocation: CommandInvocation) -> CommandResult:
    items = invocation.inputs.get("items")
    joiner_text = invocation.inputs.get("joiner")
    if not isinstance(items, list):
        raise _ValueInputError(
            ErrorCode.INVALID_INPUT, "待转换的列表必须是列表（可整格引用一个列表变量）"
        )
    joiner = _expand_escapes("" if joiner_text is None else str(joiner_text))
    text = joiner.join(value_to_text(item) for item in items)
    return CommandResult.success(value=text, outputs={"text": text})


def _text_replace(invocation: CommandInvocation) -> CommandResult:
    text = _require_text(invocation.inputs.get("text", ""), "内容源")
    find = invocation.inputs.get("find")
    replacement = invocation.inputs.get("replace")
    as_regex = bool(invocation.inputs.get("isRegex", False))
    ignore_case = bool(invocation.inputs.get("ignoreCase", False))
    first_only = bool(invocation.inputs.get("firstOnly", False))
    if not isinstance(find, str) or find == "":
        raise _ValueInputError(ErrorCode.INVALID_INPUT, "被替换内容不能为空")
    target = "" if replacement is None else str(replacement)
    flags = re.IGNORECASE if ignore_case else 0
    if as_regex:
        try:
            pattern = re.compile(find, flags)
        except re.error as exc:
            raise _ValueInputError(
                ErrorCode.INVALID_INPUT, f"被替换内容不是合法的正则表达式：{exc}"
            ) from exc
    else:
        pattern = re.compile(re.escape(find), flags)
    replaced, count = pattern.subn(target, text, count=1 if first_only else 0)
    return CommandResult.success(value=replaced, outputs={"text": replaced, "count": count})


def _text_extract(invocation: CommandInvocation) -> CommandResult:
    text = _require_text(invocation.inputs.get("text", ""), "文本内容")
    pattern_text = invocation.inputs.get("pattern")
    first_only = bool(invocation.inputs.get("firstOnly", False))
    ignore_case = bool(invocation.inputs.get("ignoreCase", False))
    if not isinstance(pattern_text, str) or pattern_text == "":
        raise _ValueInputError(ErrorCode.INVALID_INPUT, "正则表达式不能为空")
    try:
        pattern = re.compile(pattern_text, re.IGNORECASE if ignore_case else 0)
    except re.error as exc:
        raise _ValueInputError(
            ErrorCode.INVALID_INPUT, f"正则表达式无效：{exc}"
        ) from exc
    # `findall` 在带分组时返回元组而不是整段匹配，用户看到的是被拆碎的片段；
    # `finditer().group(0)` 才是「提取到的内容」这个语义。
    matches = [found.group(0) for found in pattern.finditer(text)]
    if first_only:
        matches = matches[:1]
    first = matches[0] if matches else ""
    return CommandResult.success(
        value=first,
        outputs={"matches": matches, "value": first, "found": bool(matches), "count": len(matches)},
    )


def _text_trim(invocation: CommandInvocation) -> CommandResult:
    text = _require_text(invocation.inputs.get("text", ""), "原始文本")
    side = str(invocation.inputs.get("side") or "both")
    if side == "left":
        result = text.lstrip()
    elif side == "right":
        result = text.rstrip()
    elif side == "both":
        result = text.strip()
    else:
        raise _ValueInputError(ErrorCode.INVALID_INPUT, f"未知的删除方式：{side}")
    return CommandResult.success(value=result, outputs={"text": result})


def _text_substring(invocation: CommandInvocation) -> CommandResult:
    text = _require_text(invocation.inputs.get("text", ""), "文本内容")
    start_mode = str(invocation.inputs.get("startMode") or "begin")
    start_index = invocation.inputs.get("start")
    start_text = invocation.inputs.get("startText")
    include_start = bool(invocation.inputs.get("includeStart", True))
    length_mode = str(invocation.inputs.get("lengthMode") or "end")
    length = invocation.inputs.get("length")
    if start_mode == "begin":
        begin = 0
    elif start_mode == "position":
        begin = int(start_index or 0)
        if begin < 0:
            raise _ValueInputError(
                ErrorCode.INVALID_INPUT, "起始位置不能是负数（0 表示第 1 个字符）"
            )
    elif start_mode == "text":
        if not isinstance(start_text, str) or start_text == "":
            raise _ValueInputError(ErrorCode.INVALID_INPUT, "起始文本不能为空")
        found_at = text.find(start_text)
        if found_at < 0:
            return CommandResult.success(value="", outputs={"text": "", "found": False})
        begin = found_at if include_start else found_at + len(start_text)
    else:
        raise _ValueInputError(ErrorCode.INVALID_INPUT, f"未知的起始位置方式：{start_mode}")
    if length_mode == "end":
        end = len(text)
    elif length_mode == "length":
        count = int(length or 0)
        if count < 0:
            raise _ValueInputError(ErrorCode.INVALID_INPUT, "截取长度不能是负数")
        end = begin + count
    else:
        raise _ValueInputError(ErrorCode.INVALID_INPUT, f"未知的截取方式：{length_mode}")
    # 越界按边界截取（与 Python 切片一致）：循环里拿长度不一的文本时，越界报错会让
    # 流程半夜停在「第 7 条数据比第 6 条少两个字符」这种地方，而用户要的本来就是空串。
    result = text[begin:end]
    return CommandResult.success(value=result, outputs={"text": result, "found": True})


def _require_list(value: Any, label: str = "列表") -> list:
    if not isinstance(value, list):
        raise _ValueInputError(
            ErrorCode.INVALID_INPUT, f"{label}必须是列表（可整格引用一个列表变量）"
        )
    return value


def _require_index(value: Any, length: int, label: str = "项位置") -> int:
    """位置可以是负数（-1 = 最后一项），越界**硬报错**——静默给 None 会让流程半夜写坏数据。"""
    if not isinstance(value, int) or isinstance(value, bool):
        raise _ValueInputError(ErrorCode.INVALID_INPUT, f"{label}必须是整数")
    position = value if value >= 0 else length + value
    if position < 0 or position >= length:
        raise _ValueInputError(
            ErrorCode.INVALID_INPUT,
            f"{label} {value} 超出范围（列表长度 {length}，负数从末尾数起）",
        )
    return position


def _list_result(var_name: Any, items: list) -> CommandResult:
    """列表类命令的统一出口：返回新列表 + 目标变量名（写回由 orchestrator 按声明完成）。"""
    return CommandResult.success(
        value=items,
        outputs={"varName": "" if var_name is None else str(var_name), "value": items,
                 "count": len(items)},
    )


def _list_create(invocation: CommandInvocation) -> CommandResult:
    items = invocation.inputs.get("items")
    var_name = invocation.inputs.get("varName")
    if items is None:
        items = []
    return _list_result(var_name, _require_list(items))


def _list_append(invocation: CommandInvocation) -> CommandResult:
    items = _require_list(invocation.inputs.get("items"))
    var_name = invocation.inputs.get("varName")
    if "elem" not in invocation.inputs:
        raise _ValueInputError(
            ErrorCode.INVALID_INPUT, "新增内容不能为空（要追加空值请显式填 null）"
        )
    # 函数式：返回**新**列表而不是原地改。原地改会让回放与分支看到「半改状态」——
    # 同一个列表变量在两个分支里各 append 一次，谁先谁后决定结果，这是不可复现的根源。
    return _list_result(var_name, [*items, invocation.inputs.get("elem")])


def _list_set_by_idx(invocation: CommandInvocation) -> CommandResult:
    items = _require_list(invocation.inputs.get("items"))
    var_name = invocation.inputs.get("varName")
    position = _require_index(invocation.inputs.get("index"), len(items))
    if "elem" not in invocation.inputs:
        raise _ValueInputError(ErrorCode.INVALID_INPUT, "修改项不能为空（要设为空值请显式填 null）")
    result = list(items)
    result[position] = invocation.inputs.get("elem")
    return _list_result(var_name, result)


def _list_get_by_idx(invocation: CommandInvocation) -> CommandResult:
    items = _require_list(invocation.inputs.get("items"))
    position = _require_index(invocation.inputs.get("index"), len(items))
    return CommandResult.success(value=items[position], outputs={"value": items[position]})


def _list_remove(invocation: CommandInvocation) -> CommandResult:
    items = _require_list(invocation.inputs.get("items"))
    var_name = invocation.inputs.get("varName")
    mode = str(invocation.inputs.get("removeMode") or "index")
    result = list(items)
    if mode == "index":
        position = _require_index(invocation.inputs.get("index"), len(result))
        del result[position]
    elif mode == "elem":
        if "elem" not in invocation.inputs:
            raise _ValueInputError(ErrorCode.INVALID_INPUT, "按内容删除时必须填待删除的内容")
        try:
            position = result.index(invocation.inputs.get("elem"))
        except ValueError as exc:
            # 静默当成功是更坏的选择：用户的删除意图没实现，流程却继续往下跑完。
            raise _ValueInputError(
                ErrorCode.INVALID_INPUT, "列表里没有这一项（按内容删除要求内容完全一致）"
            ) from exc
        del result[position]
    else:
        raise _ValueInputError(ErrorCode.INVALID_INPUT, f"未知的删除方式：{mode}")
    return _list_result(var_name, result)


def _list_length(invocation: CommandInvocation) -> CommandResult:
    items = _require_list(invocation.inputs.get("items"))
    return CommandResult.success(value=len(items), outputs={"length": len(items)})


def _list_sort(invocation: CommandInvocation) -> CommandResult:
    items = _require_list(invocation.inputs.get("items"))
    var_name = invocation.inputs.get("varName")
    order = str(invocation.inputs.get("order") or "ascend")
    if order not in ("ascend", "descend"):
        raise _ValueInputError(ErrorCode.INVALID_INPUT, f"未知的排序方式：{order}")
    try:
        result = sorted(items, reverse=order == "descend")
    except TypeError as exc:
        # 混类型的列表在 Python 里直接抛 TypeError（'<' not supported between str and int）。
        # 这条消息是英文的，必须换成「用户看得懂 + 知道该改成什么」的说法，否则排查方向
        # 会跑到「引擎坏了」而不是「这份数据里数字和文本混在一起」。
        raise _ValueInputError(
            ErrorCode.INVALID_INPUT,
            "列表里的项类型不一致（如数字与文本混在一起），无法排序；"
            "请先统一类型再排，或改用「列表聚合成文本」自己拼接",
        ) from exc
    return _list_result(var_name, result)


def _list_dedupe(invocation: CommandInvocation) -> CommandResult:
    items = _require_list(invocation.inputs.get("items"))
    var_name = invocation.inputs.get("varName")
    # 保序去重，用 `==` 判重：字典/列表这类不可哈希的项在 `set` 里会直接抛 TypeError，
    # 而「抓下来的每条数据是个对象」恰恰是最常见的场景。
    result: list = []
    for item in items:
        if not any(item == seen for seen in result):
            result.append(item)
    return _list_result(var_name, result)


def _require_dict(value: Any) -> dict:
    if not isinstance(value, dict):
        raise _ValueInputError(
            ErrorCode.INVALID_INPUT, "字典必须是字典（可整格引用一个字典变量）"
        )
    return value


def _require_key(value: Any) -> str:
    if not isinstance(value, str) or value == "":
        raise _ValueInputError(ErrorCode.INVALID_INPUT, "键名不能为空（键名按文本处理）")
    return value


def _dict_result(var_name: Any, record: dict) -> CommandResult:
    return CommandResult.success(
        value=record,
        outputs={"varName": "" if var_name is None else str(var_name), "value": record,
                 "count": len(record)},
    )


def _dict_create(invocation: CommandInvocation) -> CommandResult:
    entries = invocation.inputs.get("entries")
    var_name = invocation.inputs.get("varName")
    if entries is None:
        entries = {}
    # 浅拷贝：直接把调用方的字典塞进 outputs 会让「同一个对象」在变量与 outputs 之间共享，
    # 后面某条命令原地改它（Py 表达式里很容易）就同时改了「结果」与「变量」两份记录。
    return _dict_result(var_name, dict(_require_dict(entries)))


def _dict_set(invocation: CommandInvocation) -> CommandResult:
    record = _require_dict(invocation.inputs.get("dict"))
    key = _require_key(invocation.inputs.get("key"))
    var_name = invocation.inputs.get("varName")
    result = dict(record)
    result[key] = invocation.inputs.get("value")
    return _dict_result(var_name, result)


def _dict_get(invocation: CommandInvocation) -> CommandResult:
    record = _require_dict(invocation.inputs.get("dict"))
    key = _require_key(invocation.inputs.get("key"))
    missing = str(invocation.inputs.get("missing") or "raise_error")
    # 先校验档位再看键在不在：键存在就提前返回会让「未知档位」这种拼写错误永远不报，
    # 等到流程真的走到缺键那天才炸（而且换了一条分支，排查方向全错）。
    if missing not in ("raise_error", "return_default_value"):
        raise _ValueInputError(ErrorCode.INVALID_INPUT, f"未知的键不存在处理方式：{missing}")
    if key in record:
        found = record[key]
        return CommandResult.success(value=found, outputs={"value": found, "found": True})
    if missing == "return_default_value":
        default = invocation.inputs.get("defaultValue")
        return CommandResult.success(value=default, outputs={"value": default, "found": False})
    # 键名要出现在消息里：只报「键不存在」等于让用户自己去翻字典有哪几个键。
    raise _ValueInputError(
        ErrorCode.INVALID_INPUT,
        f"字典里没有键「{key}」（现有键：{'、'.join(sorted(record)) or '空'}）",
    )


def _dict_keys(invocation: CommandInvocation) -> CommandResult:
    record = _require_dict(invocation.inputs.get("dict"))
    keys = list(record.keys())
    return CommandResult.success(value=keys, outputs={"items": keys, "count": len(keys)})


def _dict_values(invocation: CommandInvocation) -> CommandResult:
    record = _require_dict(invocation.inputs.get("dict"))
    values = list(record.values())
    return CommandResult.success(value=values, outputs={"items": values, "count": len(values)})


def _dict_remove(invocation: CommandInvocation) -> CommandResult:
    record = _require_dict(invocation.inputs.get("dict"))
    key = _require_key(invocation.inputs.get("key"))
    var_name = invocation.inputs.get("varName")
    if key not in record:
        raise _ValueInputError(
            ErrorCode.INVALID_INPUT,
            f"字典里没有键「{key}」（现有键：{'、'.join(sorted(record)) or '空'}）",
        )
    result = dict(record)
    del result[key]
    return _dict_result(var_name, result)


def _json_parse(invocation: CommandInvocation) -> CommandResult:
    text = _require_text(invocation.inputs.get("text", ""), "要解析的文本")
    try:
        value = json.loads(text)
    except json.JSONDecodeError as exc:
        # 位置必须进消息：一整段 JSON 里报「解析失败」等于让用户自己逐字符数。
        raise _ValueInputError(
            ErrorCode.INVALID_INPUT,
            f"JSON 解析失败：第 {exc.lineno} 行第 {exc.colno} 列 — {exc.msg}",
        ) from exc
    return CommandResult.success(value=value, outputs={"value": value})


def _json_stringify(invocation: CommandInvocation) -> CommandResult:
    if "value" not in invocation.inputs:
        raise _ValueInputError(ErrorCode.INVALID_INPUT, "要转换的内容不能为空")
    value = invocation.inputs.get("value")
    indent = int(invocation.inputs.get("indent") or 0)
    if indent < 0:
        raise _ValueInputError(ErrorCode.INVALID_INPUT, "缩进不能是负数")
    if indent:
        text = json.dumps(value, ensure_ascii=False, indent=indent)
    else:
        # 紧凑档：分隔符去掉多余空格，落盘后按行 diff 才不会因为 ", " 与 "," 的差别整段红。
        text = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    return CommandResult.success(value=text, outputs={"text": text})


# ★ 必须是**裸赋值**的字典字面量：`check_param_consumption` / `check_error_contract`
#   靠 `ast.Assign` 认注册表，写成 `X: dict[str, Any] = {...}`（AnnAssign）会让两张门禁
#   都看不见这 6 条——参数门禁把它们降级成「通用读取」（跨命令掩蔽），错误门禁直接判
#   「找不到分派点」。实测就是这么红的。
_VALUE_HANDLERS = {
    "dict.create": _dict_create,
    "dict.get": _dict_get,
    "dict.keys": _dict_keys,
    "dict.remove": _dict_remove,
    "dict.set": _dict_set,
    "dict.values": _dict_values,
    "json.parse": _json_parse,
    "json.stringify": _json_stringify,
    "list.append": _list_append,
    "list.create": _list_create,
    "list.dedupe": _list_dedupe,
    "list.getByIdx": _list_get_by_idx,
    "list.length": _list_length,
    "list.remove": _list_remove,
    "list.setByIdx": _list_set_by_idx,
    "list.sort": _list_sort,
    "text.extract": _text_extract,
    "text.join": _text_join,
    "text.replace": _text_replace,
    "text.split": _text_split,
    "text.substring": _text_substring,
    "text.trim": _text_trim,
}


def _execute_value_command(invocation: CommandInvocation) -> CommandResult:
    """数据处理集统一入口：注册表分派，异常按 raise 现场给的错误码折成失败。"""
    handler = _VALUE_HANDLERS.get(invocation.command_id)
    if handler is None:
        return CommandResult.failure(
            ErrorCode.COMMAND_NOT_FOUND,
            f"Unsupported data value command: {invocation.command_id}",
        )
    try:
        return handler(invocation)
    except _ValueInputError as exc:
        return CommandResult.failure(exc.code, str(exc))


def execute(invocation: CommandInvocation) -> CommandResult:
    if invocation.command_id == "board.append":
        return _execute_board_append(invocation)
    if invocation.command_id == "board.update":
        return _execute_board_update(invocation)
    if invocation.command_id.startswith("data.table."):
        return _execute_table_command(invocation)
    if invocation.command_id in _VALUE_HANDLERS:
        return _execute_value_command(invocation)
    if invocation.command_id == "python.evalExpression":
        # 内部通道（无 manifest）：供 orchestrator 在 worker 子进程内求值 x-python 表达式字段
        return _eval_expression(invocation)
    if invocation.command_id == "data.writeJson":
        workspace, output_path = _resolve_output_path(invocation.inputs)
        if not _within_workspace(workspace, output_path):
            return CommandResult.failure(
                ErrorCode.CAPABILITY_DENIED,
                "Output path must stay inside workspace",
            )
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(
            json.dumps(invocation.inputs.get("data"), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        return _write_effect(invocation, "writeJson", output_path)
    if invocation.command_id == "data.writeText":
        workspace, output_path = _resolve_output_path(invocation.inputs)
        if not _within_workspace(workspace, output_path):
            return CommandResult.failure(
                ErrorCode.CAPABILITY_DENIED,
                "Output path must stay inside workspace",
            )
        if "text" in invocation.inputs:
            content = str(invocation.inputs["text"])
        else:
            content = "\n".join(str(line) for line in invocation.inputs["lines"])
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(content, encoding="utf-8")
        return _write_effect(invocation, "writeText", output_path)
    if invocation.command_id == "data.readText":
        workspace, output_path = _resolve_output_path(invocation.inputs)
        if not _within_workspace(workspace, output_path):
            return CommandResult.failure(
                ErrorCode.CAPABILITY_DENIED, "Path must stay inside workspace"
            )
        if not output_path.is_file():
            return CommandResult.failure(
                ErrorCode.INVALID_INPUT, f"File not found: {output_path}"
            )
        text = output_path.read_text(encoding="utf-8")
        return CommandResult.success(
            value=text,
            outputs={"text": text, "path": str(output_path)},
            effects=_read_effect(invocation, output_path),
        )
    if invocation.command_id == "data.readJson":
        workspace, output_path = _resolve_output_path(invocation.inputs)
        if not _within_workspace(workspace, output_path):
            return CommandResult.failure(
                ErrorCode.CAPABILITY_DENIED, "Path must stay inside workspace"
            )
        if not output_path.is_file():
            return CommandResult.failure(
                ErrorCode.INVALID_INPUT, f"File not found: {output_path}"
            )
        try:
            value = json.loads(output_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            return CommandResult.failure(
                ErrorCode.INVALID_INPUT,
                f"{output_path.name} 不是合法 JSON："
                f"第 {exc.lineno} 行第 {exc.colno} 列 — {exc.msg}",
            )
        return CommandResult.success(
            value=value,
            outputs={"value": value, "path": str(output_path)},
            effects=_read_effect(invocation, output_path),
        )
    if invocation.command_id == "data.appendText":
        workspace, output_path = _resolve_output_path(invocation.inputs)
        if not _within_workspace(workspace, output_path):
            return CommandResult.failure(
                ErrorCode.CAPABILITY_DENIED, "Path must stay inside workspace"
            )
        if "text" in invocation.inputs:
            content = str(invocation.inputs["text"])
        else:
            content = "\n".join(str(line) for line in invocation.inputs["lines"])
        output_path.parent.mkdir(parents=True, exist_ok=True)
        with output_path.open("a", encoding="utf-8", newline="\n") as handle:
            handle.write(content)
        return CommandResult.success(
            outputs={"path": str(output_path)},
            effects=_unsafe_write_effect(invocation, "appendText", output_path),
        )
    if invocation.command_id == "data.fileExists":
        workspace, output_path = _resolve_output_path(invocation.inputs)
        if not _within_workspace(workspace, output_path):
            return CommandResult.failure(
                ErrorCode.CAPABILITY_DENIED, "Path must stay inside workspace"
            )
        exists = output_path.exists()
        return CommandResult.success(
            value=exists,
            outputs={"exists": exists, "path": str(output_path)},
            effects=_read_effect(invocation, output_path),
        )
    if invocation.command_id == "data.deletePath":
        workspace, output_path = _resolve_output_path(invocation.inputs)
        if not _within_workspace(workspace, output_path):
            return CommandResult.failure(
                ErrorCode.CAPABILITY_DENIED, "Path must stay inside workspace"
            )
        if not output_path.exists():
            return CommandResult.success(
                value=False,
                outputs={"deleted": False, "path": str(output_path)},
                effects=_unsafe_write_effect(invocation, "deletePath-noop", output_path),
            )
        try:
            if output_path.is_dir():
                if bool(invocation.inputs.get("recursive", False)):
                    shutil.rmtree(output_path)
                else:
                    output_path.rmdir()
            else:
                output_path.unlink()
        except OSError as exc:
            return CommandResult.failure(
                ErrorCode.INVALID_INPUT, f"delete failed: {exc}"
            )
        return CommandResult.success(
            value=True,
            outputs={"deleted": True, "path": str(output_path)},
            effects=_unsafe_write_effect(invocation, "deletePath", output_path),
        )
    if invocation.command_id == "data.datetimeNow":
        fmt = invocation.inputs.get("format")
        now = datetime.datetime.now()
        iso = now.isoformat()
        value = now.strftime(str(fmt)) if fmt else iso
        return CommandResult.success(
            value=value,
            outputs={"value": value, "iso": iso, "timestamp": int(time.time())},
        )
    if invocation.command_id == "workflow.sleep":
        seconds = float(invocation.inputs["seconds"])
        if seconds < 0:
            return CommandResult.failure(
                ErrorCode.INVALID_INPUT, "seconds must be >= 0"
            )
        time.sleep(seconds)
        return CommandResult.success(
            value=int(seconds * 1000),
            outputs={"sleptMs": int(seconds * 1000)},
        )
    if invocation.command_id == "data.limit":
        items = invocation.inputs["items"]
        count = int(invocation.inputs["count"])
        if count < 0:
            return CommandResult.failure(
                ErrorCode.INVALID_INPUT, "count must be >= 0"
            )
        sliced = list(items)[:count]
        return CommandResult.success(
            value=sliced,
            outputs={"items": sliced, "count": len(sliced)},
        )
    if invocation.command_id == "data.itemAt":
        # ADR 0026 / S7.1：按位置取项，对齐影刀「For 次数循环 + 每轮重取 + 按下标取项」。
        # 越界 fail-closed（不静默取首项）——与 ElementValue 越界口径一致；用户要「点第一项」
        # 就显式写 index=0，不靠这里降级。item 保原类型（元素对象 dict 原样透传）。
        items = invocation.inputs["items"]
        if not isinstance(items, list):
            return CommandResult.failure(
                ErrorCode.INVALID_INPUT, "items must be a list"
            )
        index = int(invocation.inputs["index"])
        if index < 0 or index >= len(items):
            return CommandResult.failure(
                ErrorCode.INVALID_INPUT,
                f"index {index} out of range for list of length {len(items)}",
            )
        return CommandResult.success(
            value=items[index], outputs={"item": items[index]}
        )
    if invocation.command_id == "data.setVar":
        # 变量写入由 orchestrator 按 manifest x-var-write 完成（规则 3：handler 不改 scopes）。
        # 这里按 varType 对 value 类型格式化（对标影刀），回传 varName + value。
        var_name = str(invocation.inputs["varName"])
        value = invocation.inputs["value"]
        # 缺省类型=字符串（对标影刀：默认按字符串格式化）；auto 已移除，未知值按原样兜底
        var_type = invocation.inputs.get("varType") or "string"
        if var_type != "auto":
            try:
                value = _coerce_by_type(value, var_type)
            except ValueError as exc:
                return CommandResult.failure(
                    ErrorCode.INVALID_INPUT, f"varType={var_type}: {exc}"
                )
        return CommandResult.success(
            value=value, outputs={"varName": var_name, "value": value}
        )
    if invocation.command_id == "data.log":
        # 打印日志（对标影刀「打印日志」）：纯透传——message 已由 orchestrator
        # 按 {{…}} 引用解析为最终文本（混排只在 x-fx 字段），回传 outputs 供运行日志/结果消费。
        message = str(invocation.inputs.get("message", ""))
        level = str(invocation.inputs.get("level") or "info")
        return CommandResult.success(
            value=message, outputs={"message": message, "level": level}
        )
    if invocation.command_id == "data.format":
        template = str(invocation.inputs["template"])
        values = invocation.inputs["values"]
        missing = sorted(
            {
                match
                for match in _TEMPLATE_PLACEHOLDER.findall(template)
                if match not in values
            }
        )
        if missing:
            return CommandResult.failure(
                ErrorCode.INVALID_INPUT,
                "Template placeholders missing from values",
                details={"missing": missing},
            )

        def _replace(match: re.Match) -> str:
            value = values[match.group(1)]
            return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)

        text = _TEMPLATE_PLACEHOLDER.sub(_replace, template)
        return CommandResult.success(value=text, outputs={"text": text})
    return CommandResult.failure(
        ErrorCode.COMMAND_NOT_FOUND,
        f"Unsupported Python worker command: {invocation.command_id}",
    )


def main() -> int:
    try:
        invocation = CommandInvocation.model_validate_json(sys.stdin.buffer.read())
        result = execute(invocation)
        sys.stdout.buffer.write(result.model_dump_json().encode("utf-8"))
        return 0
    except Exception as exc:
        sys.stderr.buffer.write(str(exc).encode("utf-8", errors="replace"))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
