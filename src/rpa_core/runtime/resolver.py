import json
import re
from typing import Any

from rpa_core.model.references import (
    INLINE_REFERENCE_RE,
    REFERENCE_RE,
    has_refs,
    iter_refs,
)
from rpa_core.model.workflow import Condition

__all__ = [
    "ReferenceError",
    "evaluate",
    "has_refs",
    "iter_refs",
    "ref_to_text",
    "resolve",
    "resolve_inputs",
    "resolve_mixed",
    "resolve_js",
]


class ReferenceError(ValueError):
    pass


def _lookup(path: str, scopes: dict[str, Any]) -> Any:
    variables = scopes.get("variables", {})
    # 1) 整路径命中变量名（{{var_name}} → 变量值整体）
    if path in variables:
        return variables[path]
    # 2) 变量名 + 子路径（{{var_name.field.sub}} → 从变量值 dict 走子路径）
    if variables:
        head, dot, tail = path.partition(".")
        if dot and head in variables:
            value: Any = variables[head]
            for part in tail.split("."):
                if isinstance(value, dict) and part in value:
                    value = value[part]
                else:
                    raise ReferenceError(f"Unknown reference: {path}")
            return value
    parts = path.split(".")
    if parts[0] not in scopes:
        raise ReferenceError(f"Unknown reference: {path}")
    value: Any = scopes[parts[0]]
    for part in parts[1:]:
        if isinstance(value, dict) and part in value:
            value = value[part]
        else:
            raise ReferenceError(f"Unknown reference: {path}")
    return value


def resolve(value: Any, scopes: dict[str, Any]) -> Any:
    """只认**整串**引用；其余一律字面量（文本里的 ``{{x}}`` 原样保留）。

    这是「表达式位」的口径（条件左右值、``items``、``return``、非 fx 字段）：
    那些位置没有胶囊，能写的就是一个引用或一个字面值。
    """
    if isinstance(value, str):
        match = REFERENCE_RE.fullmatch(value)
        if match:
            return _lookup(match.group(1), scopes)
        return value
    if isinstance(value, list):
        return [resolve(item, scopes) for item in value]
    if isinstance(value, dict):
        return {key: resolve(item, scopes) for key, item in value.items()}
    return value


def ref_to_text(found: Any) -> str:
    """把引用取到的值摊成文本（混排拼接与 string 字段收敛共用一份口径）。"""
    if isinstance(found, str):
        return found
    if isinstance(found, (dict, list)):
        return json.dumps(found, ensure_ascii=False)
    if found is None:
        return ""
    if isinstance(found, bool):
        return "true" if found else "false"
    return str(found)


def resolve_mixed(value: Any, scopes: dict[str, Any]) -> Any:
    """声明了 ``x-fx`` 的字段：整串引用保类型，引用与文本混排则拼成字符串。

    与 ``resolve`` 的差别只有一处：文本里的 ``{{x}}`` 会被替换。整串仍是单个引用时
    保留原 Python 类型，供 integer / boolean / array / object 等非字符串字段使用。

    例："第 {{loop.index}} 项：{{row}}" → "第 3 项：张三"
    """
    if isinstance(value, str):
        match = REFERENCE_RE.fullmatch(value)
        if match:
            return _lookup(match.group(1), scopes)
        if INLINE_REFERENCE_RE.search(value) is None:
            return value

        def _replace(found: re.Match) -> str:
            return ref_to_text(_lookup(found.group(1), scopes))

        return INLINE_REFERENCE_RE.sub(_replace, value)
    if isinstance(value, list):
        return [resolve_mixed(item, scopes) for item in value]
    if isinstance(value, dict):
        return {key: resolve_mixed(item, scopes) for key, item in value.items()}
    return value


def resolve_js(value: Any, scopes: dict[str, Any]) -> Any:
    """解析 JavaScript 代码字段：``{{path}}`` 替换为**字面量表达式**，不是裸文本。

    字符串必须带引号，数字/布尔/null 与列表/对象按 JSON 写入。网页对象的引用在这里
    得到的是会话 ID（例如 ``console.log("uuid")``），不是浏览器里的 DOM 对象。
    本函数不执行代码；脚本仍在扩展的受限入口里运行。
    """
    if isinstance(value, str):
        return INLINE_REFERENCE_RE.sub(
            lambda found: json.dumps(_lookup(found.group(1), scopes), ensure_ascii=False),
            value,
        )
    if isinstance(value, list):
        return [resolve_js(item, scopes) for item in value]
    if isinstance(value, dict):
        return {key: resolve_js(item, scopes) for key, item in value.items()}
    return value


def resolve_inputs(
    inputs: dict[str, Any],
    mixed_keys: set[str] | frozenset[str] | None,
    scopes: dict[str, Any],
    code_keys: set[str] | frozenset[str] | None = None,
) -> dict[str, Any]:
    """按字段声明解析参数：普通字段认整串，x-fx 混排，代码字段写 JS 字面量。

    ``mixed_keys`` 由调用方从 manifest 的 ``x-fx`` 派生；``code_keys`` 从 ``x-code``
    派生。运行期不再有「fx 状态」这一层：能力写在命令声明里，不在节点数据里。
    """
    mixed = mixed_keys or set()
    code = code_keys or set()
    resolved: dict[str, Any] = {}
    for key, value in inputs.items():
        if key in code:
            resolved[key] = resolve_js(value, scopes)
        elif key in mixed:
            resolved[key] = resolve_mixed(value, scopes)
        else:
            resolved[key] = resolve(value, scopes)
    return resolved


def evaluate(condition: Condition, scopes: dict[str, Any]) -> bool:
    left = resolve(condition.left, scopes)
    right = resolve(condition.right, scopes)
    operations = {
        "eq": lambda: left == right,
        "ne": lambda: left != right,
        "gt": lambda: left > right,
        "gte": lambda: left >= right,
        "lt": lambda: left < right,
        "lte": lambda: left <= right,
        "contains": lambda: right in left,
        "truthy": lambda: bool(left),
    }
    return bool(operations[condition.op]())
