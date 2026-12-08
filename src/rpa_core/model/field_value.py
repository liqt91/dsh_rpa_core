"""字段值模型：普通文本、变量/方法引用、混排、Python 表达式。

影刀用 FieldValue.Kind 区分这些值。我们保留现有 JSON 参数结构，只把「Py 表达式」
编码为 ``{{py: <源码>}}``；普通 ``{{path}}`` / ``{{object.read_method()}}`` 仍是受限引用。

因此模式由**值本身**恢复，不再有 `_exprModes` 这个第二事实源。对象/数组等原始 JSON
值原样保留，不把 JSON 字典误当文本解析。
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from rpa_core.model.references import REFERENCE_RE, REFERENCE_TOKEN_RE

PY_PREFIX = "{{py:"
PY_SUFFIX = "}}"


@dataclass(frozen=True)
class FieldValue:
    kind: str
    content: Any

    @property
    def is_python(self) -> bool:
        return self.kind == "python"

    def raw(self) -> Any:
        """落盘/AST 的唯一值形态。"""
        if self.is_python:
            return self.content
        return self.content


def is_python_value(value: Any) -> bool:
    return isinstance(value, str) and value.startswith(PY_PREFIX) and value.endswith(PY_SUFFIX)


def python_source(value: Any) -> str:
    if not is_python_value(value):
        raise ValueError("Not a Python expression value")
    return value[len(PY_PREFIX):-len(PY_SUFFIX)].strip()


def parse_field_value(value: Any) -> FieldValue:
    """把 AST 里的参数值归类；Py 标记优先于普通引用文法。"""
    if is_python_value(value):
        return FieldValue("python", value)
    if isinstance(value, str):
        token = REFERENCE_TOKEN_RE.fullmatch(value)
        if REFERENCE_RE.fullmatch(value) or (token and token.group("method")):
            return FieldValue("variable", value)
        if REFERENCE_TOKEN_RE.search(value):
            return FieldValue("mixed", value)
        return FieldValue("text", value)
    return FieldValue("literal", value)


def as_python_value(source: str) -> str:
    """生成 Py 表达式值；正文按 Python AST 解析，不能靠正则拆内部花括号。"""
    return PY_PREFIX + " " + source + PY_SUFFIX


def serialized_text(value: Any) -> str:
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False)
