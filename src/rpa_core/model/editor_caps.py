"""字段编辑器能力表（对标影刀 §11）：fx/Py 由控件类型派生，不是字段开关。

manifest 只写 ``x-editor``；编译、运行与编辑器共用这里的派生声明。
``x-variable-options`` 是 select 的唯一额外配置：是否把同类型变量加入下拉。
"""

from __future__ import annotations

from typing import Any

# fxMode=button：在光标处插引用；options：把同类型变量加进 select，不显示 fx 按钮。
EDITOR_CAPS: dict[str, dict[str, Any]] = {
    "textbox": {"fx": True, "python": True, "fxMode": "button"},
    "memoedit": {"fx": True, "python": True, "fxMode": "button", "multiline": True},
    "spin": {"fx": True, "python": True, "fxMode": "button"},
    "password": {"fx": True, "python": True, "fxMode": "button"},
    "select": {"fx": False, "python": False, "fxMode": "options"},
    "checkbox": {"fx": False, "python": False, "fxMode": None},
    "uitarget": {"fx": False, "python": False, "fxMode": None},
    "images": {"fx": False, "python": False, "fxMode": None},
    "plaintext": {"fx": False, "python": False, "fxMode": None},
    "code": {"fx": True, "python": False, "fxMode": "button"},
    "value": {"fx": True, "python": True, "fxMode": "button"},
}


def editor_name(schema: dict[str, Any]) -> str:
    """从字段声明推导控件：显式 x-editor 优先，类型只负责给缺省控件。

    老字段尚未标 x-editor 时的缺省只决定**控件外形**，能力仍由 x-editor 决定；
    一旦声明就等价替换旧 x-fx/x-python 白名单，不叠加两套门控。
    """
    explicit = schema.get("x-editor")
    if explicit:
        return str(explicit).lower()
    if schema.get("enum"):
        return "select"
    if schema.get("x-element-ref") or schema.get("elementRef"):
        return "uitarget"
    if schema.get("type") == "boolean":
        return "checkbox"
    if schema.get("type") in ("integer", "number"):
        return "spin"
    return "textbox"


def derive_capabilities(schema: dict[str, Any]) -> dict[str, Any]:
    """返回可直接给 orchestrator/compiler/API 使用的字段声明（不改原对象）。"""
    name = editor_name(schema)
    caps = EDITOR_CAPS.get(name, EDITOR_CAPS["textbox"])
    return {
        "x-editor": name,
        "x-fx": caps["fx"],
        "x-python": caps["python"],
        "x-fx-mode": caps["fxMode"],
        "x-multiline": bool(schema.get("x-multiline") or caps.get("multiline")),
        "x-variable-options": bool(schema.get("x-variable-options")),
    }


def declared_capabilities(schema: dict[str, Any]) -> dict[str, Any]:
    """返回字段的**有效能力**：标了 x-editor 就以控件能力为准。

    未标字段沿用已有 x-fx/x-python 直到机械迁移完成；这是同一切换的过渡态，
    不是前向兼容层——新字段不得再写这两个开关。
    """
    if schema.get("x-editor"):
        derived = derive_capabilities(schema)
        if schema.get("enum") or schema.get("x-enum-source"):
            derived["x-python"] = False
        return derived
    if schema.get("enum") or schema.get("x-enum-source"):
        # 枚举/对象选择是封闭输入：即使迁移前残留了声明，也不能开 Py。
        return {
            "x-editor": "select",
            "x-fx": False,
            "x-python": False,
            "x-fx-mode": "options",
            "x-multiline": False,
            "x-variable-options": bool(schema.get("x-variable-options")),
        }
    return {
        "x-editor": editor_name(schema),
        "x-fx": bool(schema.get("x-fx")),
        "x-python": bool(schema.get("x-python")),
        "x-fx-mode": "button" if schema.get("x-fx") else None,
        "x-multiline": bool(schema.get("x-multiline")),
        "x-variable-options": bool(schema.get("x-variable-options")),
    }
