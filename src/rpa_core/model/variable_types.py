"""变量类型的**编辑器/运行期共享元数据**：只暴露明确声明的零参只读方法。

这是影刀 fx 树「对象 → 方法」的对应物。方法名与返回类型在 commands/variable_types.json
里声明，前端不反射 Python 对象，运行期也不接受任意属性调用。
文件位于 `resources/`（不是 commands/）：catalog 只收指令 manifest，不能误把它当命令。
打包构建需要把该资源纳入 `resources/`，见对应构建脚本。
"""

from __future__ import annotations

import json
import os
from functools import lru_cache
from pathlib import Path
from typing import Any

_TYPES_PATH = Path(__file__).resolve().parents[1] / "resources" / "variable_types.json"


def _types_path() -> Path:
    # PPX 冻结态把运行时数据复制到 `_MEIPASS/resources`，由编辑器在 import 前指定。
    return Path(os.environ.get("RPA_VARIABLE_TYPES_JSON") or _TYPES_PATH)


@lru_cache(maxsize=8)
def _load(path_str: str) -> dict[str, Any]:
    return json.loads(Path(path_str).read_text(encoding="utf-8"))["types"]


def method_declarations(type_name: str, *, path: Path | None = None) -> dict[str, dict[str, Any]]:
    """某种变量类型允许出现在 fx 树中的方法，声明顺序即菜单顺序。"""
    types = _load(str(path or _types_path()))
    return dict((types.get(type_name) or {}).get("methods") or {})


def method_declaration(type_name: str, method: str) -> dict[str, Any] | None:
    declaration = method_declarations(type_name).get(method)
    if declaration is None or not declaration.get("readOnly"):
        return None
    return declaration
