"""影刀式层级编辑器的纯函数层：层级模型 + 勾选重组 + 转义。

事实源是 ``extension/content.js::pathEntryFor``——捕获时主 css 与 ``selector.path``
出自同一个片段生成处（每级 ``{tag, id, classes, nthOfType, fragment}``，主 css 就是
fragment 以 ``" > "`` 连接）。本模块是**重组侧**的唯一权威：用户在编辑器里勾掉
层级、改属性、换匹配方式后，新的 css 只能从这里产出，编辑器控件不自己拼字符串。

重组规则：
- 每级按勾选产出片段：id 勾选 ⇒ ``#id``（截断本层其他属性，与捕获侧同口径）；
  否则 ``tag``（或 ``*``）+ 勾选的 class（精确 ``.cls`` / 包含 ``[class*="v"]``）
  + 勾选的位置序号 ``:nth-of-type(n)``；
- 级间连接：原链上**相邻**的两个勾选级用 ``" > "``，中间隔着被勾掉的级用 ``" "``
  （后代）——全部用 ``" > "`` 连接非相邻级会得到匹配不到的死选择器；
- 目标级（链尾）永远参与，不允许勾掉。

★ **层级勾选是唯一的参与门禁**：一层被勾掉，它下面勾着的属性（id/class/序号）
一个都不进选择器，也不存在「勾属性把层拉回来」的反向联动——M109 拍板。属性
只是「该层参与时用哪些字段」，不决定「该层参不参与」；两件事混在一起时，用户
取消层级后发现选择器里还留着这一层（属性勾选把它拉回去了）。
"""

from __future__ import annotations

from typing import Any

_SAFE = frozenset(
    "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-"  #
)


def css_escape(value: str) -> str:
    """id/class 名进 css 的转义（非安全字符一律反斜杠）。"""
    return "".join(ch if ch in _SAFE else "\\" + ch for ch in str(value))


def attr_escape(value: str) -> str:
    """属性选择器引号内的转义（``\\`` 与 ``"``，与 content.js ``attrValue`` 同口径）。"""
    return str(value).replace("\\", "\\\\").replace('"', '\\"')


def levels_from_path(path: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """捕获的 ``selector.path`` → 编辑器层级模型（初始勾选与主 css 一致）。

    ``path`` 是**目标 → 页面根**的完整祖先链（M69 起），每层带 ``inCss`` 标记
    它是否参与主 css——初始勾选只开 ``inCss`` 的层（id 祖先往下的短链），
    上面的层展示但默认不参与。旧资产没有 ``inCss`` 时按「全参与」兼容。

    ★ 相似元素组的代表路径（ADR 0027 §B）在单元素形状上加了可选扩展：
    - ``classModes``：类名 → ``精确``/``包含``（组 V2 的 ``[class*="base"]``）；
    - ``attrs``：``[{name, value, op, on}]``，除 id/class/nth 外被真实查询采用的属性；
    - ``compound``：该层片段是「标签 + id + class + 序号 + 属性」复合形态，compose
      不得像单元素的 ``#id`` 那样把别的字段截掉。
    单元素路径没有这些键，行为与升级前逐字一致。
    """
    levels: list[dict[str, Any]] = []
    for entry in path:
        ident = entry.get("id")
        classes = list(entry.get("classes") or [])
        nth = entry.get("nthOfType")
        # M105：捕获侧按「最能消歧的 class」累加，不再固定首类。usedClasses 是进
        # fragment 的类名，初始勾选必须与它一致；旧资产缺这个键时回退首类（硬切不迁移）。
        # ★ 键存在就按它来（哪怕是空列表：该层一个 class 都没进片段，别误勾状态类）。
        if "usedClasses" in entry:
            used_list = [str(name) for name in (entry.get("usedClasses") or [])]
        else:
            used_list = classes[:1] if classes else []
        used = set(used_list)
        modes = entry.get("classModes") if isinstance(entry.get("classModes"), dict) else {}
        # 勾上的类排在前面（顺序跟着捕获片段追加顺序），其余保留原始顺序供展示
        ordered: list[str] = []
        for name in [*used_list, *classes]:
            if name not in ordered:
                ordered.append(name)
        level: dict[str, Any] = {
            "tag": str(entry.get("tag") or "*"),
            "included": bool(entry.get("inCss", True)),
            "id": {"on": bool(ident), "value": str(ident or "")},
            "classes": [
                {
                    "on": name in used,
                    "value": name,
                    "mode": str(modes.get(name) or "精确"),
                }
                for name in ordered
            ],
            "nth": {"on": nth is not None, "value": str(nth or "")},
        }
        if entry.get("compound"):
            level["compound"] = True
        raw_attrs = entry.get("attrs")
        if isinstance(raw_attrs, list):
            attrs = [
                {
                    "name": str(item.get("name") or ""),
                    "on": bool(item.get("on", True)),
                    "value": str(item.get("value") or ""),
                    "op": str(item.get("op") or "="),
                }
                for item in raw_attrs
                if isinstance(item, dict) and str(item.get("name") or "").strip()
            ]
            if attrs:
                level["attrs"] = attrs
        levels.append(level)
    return levels


def level_included_after_toggle(count: int, index: int, wanted: bool) -> bool:
    """用户点层级复选框后的勾选值：目标级（链尾）永远参与，点掉也弹回。

    两条产出路径（原生对话框 / Web 对话框）都调这一条口径；别在控件里各写一份
    ``index == len(levels) - 1``——一处改了另一处就会静默漂移。
    """
    return True if count > 0 and index == count - 1 else bool(wanted)


def _class_piece(cls: dict[str, Any]) -> str:
    if cls.get("mode") == "包含":
        return f'[class*="{attr_escape(cls["value"])}"]'
    return "." + css_escape(cls["value"])


def _attr_piece(attr: dict[str, Any]) -> str:
    """通用属性谓词：``[name="v"]`` / ``[name*="v"]`` / 存在 ``[name]``。"""
    name = str(attr.get("name") or "")
    if not name:
        return ""
    op = str(attr.get("op") or "=")
    if op in ("exists", "存在"):
        return f"[{name}]"
    value = str(attr.get("value") or "")
    if not value:
        return f"[{name}]"
    if op in ("*=", "包含"):
        return f'[{name}*="{attr_escape(value)}"]'
    return f'[{name}="{attr_escape(value)}"]'


def _fragment_for(level: dict[str, Any]) -> str:
    ident = level["id"]
    attrs = level.get("attrs") or []
    if level.get("compound"):
        # 组代表路径的层级：标签、id、class、序号、通用属性全在同一个复合片段里，
        # 谁勾上谁进；不能像单元素 #id 那样把其余字段整个截掉。
        fragment = level["tag"] or "*"
        if ident["on"] and ident["value"]:
            fragment += "#" + css_escape(ident["value"])
        for cls in level["classes"]:
            if cls["on"] and cls["value"]:
                fragment += _class_piece(cls)
        nth = level["nth"]
        if nth["on"] and nth["value"]:
            fragment += f":nth-of-type({nth['value']})"
        for attr in attrs:
            if attr.get("on"):
                fragment += _attr_piece(attr)
        return fragment
    if ident["on"] and ident["value"]:
        return "#" + css_escape(ident["value"])
    fragment = level["tag"] or "*"
    for cls in level["classes"]:
        if not cls["on"] or not cls["value"]:
            continue
        fragment += _class_piece(cls)
    nth = level["nth"]
    if nth["on"] and nth["value"]:
        fragment += f":nth-of-type({nth['value']})"
    for attr in attrs:
        if attr.get("on"):
            fragment += _attr_piece(attr)
    return fragment


def compose(levels: list[dict[str, Any]]) -> str:
    """勾选状态 → css。目标级（链尾）始终参与；空链或全不勾回退目标级片段。"""
    if not levels:
        return ""
    picked = [i for i, level in enumerate(levels) if level["included"]]
    last = len(levels) - 1
    if not picked or picked[-1] != last:
        picked.append(last)
    parts: list[str] = []
    previous: int | None = None
    for index in picked:
        if previous is not None:
            parts.append(" > " if index == previous + 1 else " ")
        parts.append(_fragment_for(levels[index]))
        previous = index
    return "".join(parts)


def preferred_tokens(levels: list[dict[str, Any]]) -> list[str]:
    """勾选态 → 候选选择器里应当优先出现的片段（影刀 ``aiSelectedAttrs`` 的本地形态）。

    只取**参与层级**（``included``）的勾选字段：层没勾，层里的 id/class/序号一律不算
    用户偏好——这是 M109 已拍板的「层级是唯一参与门禁」在候选层的同一口径。
    """
    tokens: list[str] = []
    for level in levels or []:
        if not isinstance(level, dict) or not level.get("included"):
            continue
        ident = level.get("id") or {}
        if isinstance(ident, dict) and ident.get("on") and ident.get("value"):
            tokens.append("#" + str(ident["value"]))
        for cls in level.get("classes") or []:
            if not isinstance(cls, dict) or not cls.get("on") or not cls.get("value"):
                continue
            value = str(cls["value"])
            if cls.get("mode") == "包含":
                tokens.append(f'[class*="{attr_escape(value)}"]')
            else:
                tokens.append("." + css_escape(value))
        nth = level.get("nth") or {}
        if isinstance(nth, dict) and nth.get("on") and nth.get("value"):
            tokens.append(f':nth-of-type({nth["value"]})')
        for attr in level.get("attrs") or []:
            if not isinstance(attr, dict) or not attr.get("on"):
                continue
            piece = _attr_piece(attr)
            if piece:
                tokens.append(piece)
    return tokens


def preferred_candidates(
    candidates: list[dict[str, Any]], levels: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """按勾选偏好把候选重排：**偏好多的在前，其余保持原稳定序**。

    这就是影刀「先用勾选属性唯一化、失败再退回全部候选」的两轮策略：运行期
    ``_page_call_with_fallback`` 按列表顺序逐个 try，排前面的就是第一轮；后面的
    候选一条不删，仍是第二轮。偏好为空时原样返回，不改捕获期的排序结果。
    """
    items = [item for item in (candidates or []) if isinstance(item, dict)]
    tokens = preferred_tokens(levels)
    if not tokens:
        return items
    return sorted(
        items,
        key=lambda item: sum(
            1 for token in tokens if token in str(item.get("selector") or "")
        ),
        reverse=True,  # sorted 稳定：同分保持捕获期 / penalty 排序的原有顺序
    )


def summary(level: dict[str, Any]) -> str:
    """层级在树里的展示文案：<tag id="x" class="a b" index="2">。"""
    bits = [level["tag"]]
    if level["id"]["value"]:
        bits.append(f'id="{level["id"]["value"]}"')
    classes = " ".join(cls["value"] for cls in level["classes"] if cls["value"])
    if classes:
        bits.append(f'class="{classes}"')
    if level["nth"]["value"]:
        bits.append(f'index="{level["nth"]["value"]}"')
    for attr in level.get("attrs") or []:
        name = str(attr.get("name") or "")
        if not name:
            continue
        value = str(attr.get("value") or "")
        if value and str(attr.get("op") or "=") not in ("exists", "存在"):
            bits.append(f'{name}="{value}"')
        else:
            bits.append(name)
    return "<" + " ".join(bits) + ">"
