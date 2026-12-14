"""二样本成组（ADR 0026 / S2）：从两条捕获路径产出一条"命中一组"的 css。

影刀对应机制：``SelectorNode.Merge/SameAs`` / ``BuildSimilarSelectorV2`` / JS 侧
``makePathMinimal``（命中集恰等于目标集的最小路径）。我们不做完整 AST，直接在
``ElementDescriptor.selector.path`` 的祖先链上取"最长公共前缀 + 差异级取 tag"。

为什么要放在能力层（Python）而不是扩展 content.js：
``selector.path`` 在捕获时已完整落盘（M69，根→目标的 entry 链），成组是**离线**的
纯数据运算，不碰 DOM、不需要活动会话。放这里就不用改扩展、不用 bump EXT_BUILD、
不用用户重新加载插件——能力层是唯一事实源（AGENTS.md）。

路径方向：``pathFor`` 用 unshift 累积，故 ``path[0]`` 是根、``path[-1]`` 是目标；
``css`` 就是 inCss 级的 fragment 以 ``" > "`` 连接（content.js buildDescriptor 同款）。

★ 关键判据：两个同类兄弟往往 tag/class 都相同、只有 ``nthOfType`` 不同。若判"同一级"
时不看 nth，末级会被当成公共级并把 class 拼进组 css，结果只命中第一个——
成组退化成单点。所以 ``_same_level`` 必须把 nth 也纳入比较。
"""

from __future__ import annotations

import re
from typing import Any

_NTH_RE = re.compile(r":nth-of-type\(\d+\)")


def _same_level(a: dict[str, Any], b: dict[str, Any]) -> bool:
    """两级是否"同一位置"：tag / 稳定 id / class 集合 / nth 全相同才算公共级。"""
    return (
        a.get("tag") == b.get("tag")
        and (a.get("id") or None) == (b.get("id") or None)
        and list(a.get("classes") or []) == list(b.get("classes") or [])
        and (a.get("nthOfType") or None) == (b.get("nthOfType") or None)
    )


def group_css_from_paths(
    path_a: list[dict[str, Any]], path_b: list[dict[str, Any]]
) -> str | None:
    """两条根→目标的祖先链 → 一条命中这两个样本的组 css；不成组返回 None。

    - 取最长公共前缀（全部 ``_same_level`` 的级），公共级沿用 A 的 fragment，
      并剥掉其中的 ``:nth-of-type(n)``（位置序号是"第几个"，不属于组模式）；
    - 到第一个差异级停下：若两样本在该级 tag 相同（典型是同类兄弟、只 nth 不同），
      取该级 tag 作为"每一项"的锚，让它命中这一级的所有同类兄弟；
      若 tag 不同，说明两样本不是同类元素，不成组；
    - 根级就不同 ⇒ 不成组；
    - 两条链完全一致 ⇒ 返回该链的 css，但**单点不成组**由调用方实测命中数 < 2 拒绝
      （ADR §1.3；纯函数不访问 DOM，无法判命中数）。
    """
    if not path_a or not path_b:
        return None
    common = 0
    while (
        common < len(path_a)
        and common < len(path_b)
        and _same_level(path_a[common], path_b[common])
    ):
        common += 1
    if common == 0:
        return None

    parts = [_NTH_RE.sub("", str(path_a[i].get("fragment") or path_a[i].get("tag") or "*"))
             for i in range(common)]
    if common < len(path_a) and common < len(path_b):
        tag_a = path_a[common].get("tag")
        tag_b = path_b[common].get("tag")
        if tag_a != tag_b:
            return None
        parts.append(str(tag_a or "*"))
    css = " > ".join(part for part in parts if part)
    return css or None


def group_document(css: str, matched_count: int) -> dict[str, Any]:
    """成组描述符骨架（ADR 0026 / S6，影刀口径）。

    只留**一条组 selector**，不存两个样本的 path、也不留样本候选——
    样本是捕获原料，不是资产。命中数由调用方**实测**后传入，本函数不碰 DOM；
    ``matched_count < 2`` 的拦截在调用方（要带错误码回前端），这里不做静默兜底。
    """
    return {
        "kind": "browser",
        "elementKind": "group",
        "selector": {"css": css, "candidates": []},
        "verifyCount": int(matched_count),
        "metadata": {"captureSamples": 2},
    }
