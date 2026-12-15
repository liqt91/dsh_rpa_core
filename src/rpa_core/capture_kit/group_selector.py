"""二样本成组（ADR 0026 / S2）：从两条捕获路径产出一条"命中一组"的 css。

影刀对应机制：``SelectorNode.Merge/SameAs`` / ``BuildSimilarSelectorV2`` / JS 侧
``makePathMinimal``。**主实现已迁到扩展侧 content.js::groupBuildSimilar**：
样本校验（同 tag，可把 <a> 换成父节点）→ 公共祖先 → 从叶到根用真实 DOM 查询
贪心收缩（isValidPath：命中数严格减少且保留全部样本，**不是**要求命中集恰等于
样本集）→ class 逐个累加 / 普通属性 =值→存在降级 / useText=false → 删除冗余节点
→ shadow 分段。真实查询只有浏览器里能跑，能力层读不到活 DOM。

本文件保留**路径级静态前缀合并** ``group_css_from_paths``，仅作为扩展不可用/
第二样本没有带回组结果时的降级路径（首样本与第二样本的 ``selector.path`` 都在
描述符里时离线可算）。它直接取"最长公共前缀 + 差异级取 tag"，不碰 DOM。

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
    - 两条链完全一致 ⇒ 返回该链的 css；**是否成组由调用方实测命中数把关**（捕获时
      两个样本都应被命中；纯函数不访问 DOM，无法判命中数）。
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


def group_path_from_paths(
    path_a: list[dict[str, Any]], path_b: list[dict[str, Any]],
) -> list[dict[str, Any]] | None:
    """静态前缀合并的降级路径：产出与 ``group_css_from_paths`` 逐字一致的**代表路径**。

    与扩展侧一样，路径是合并后的代表链（根→组末级，不是两份样本原样拼接）：进入组
    css 的层 ``inCss=True``，末级差异层只留相同的 tag。这样组资产存下
    ``selector.path`` 后，编辑器能像单元素一样画层级树。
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
    entries: list[dict[str, Any]] = []
    for index in range(common):
        source = dict(path_a[index])
        raw = str(source.get("fragment") or source.get("tag") or "*")
        stripped = _NTH_RE.sub("", raw)
        source["fragment"] = stripped
        source["inCss"] = True
        if stripped != raw:
            source["nthOfType"] = None
        entries.append(source)
    if common < len(path_a) and common < len(path_b):
        tag_a = path_a[common].get("tag")
        tag_b = path_b[common].get("tag")
        if tag_a != tag_b:
            return None
        tag = str(tag_a or "*")
        entries.append({
            "tag": tag,
            "id": None,
            "classes": [],
            "usedClasses": [],
            "classModes": {},
            "nthOfType": None,
            "fragment": tag,
            "inCss": True,
        })
    # 代表路径止于组的末级（compose 强制目标级参与）；不再附带样本剩余的后代层。
    return entries or None


def group_document(
    css: str,
    matched_count: int,
    *,
    diagnostics: dict[str, Any] | None = None,
    path: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """成组描述符骨架（ADR 0026 / S6 + ADR 0027 §B）。

    只留**一条组 selector**；``path`` 是合并后的**一条代表路径**（影刀
    ``Selector.Path`` 口径，供元素编辑器画层级/属性），不是两份样本的原始 path。
    命中数由调用方**实测**后传入，本函数不碰 DOM；数量门槛（捕获时要求两个样本都
    命中、编辑/保存时影刀口径命中 ≥1 即可）在调用方（要带错误码回前端），这里不做静默兜底。
    ``diagnostics`` 是捕获期抽样诊断（算法、实际命中数、被采用的约束/删掉的节点），
    只在调用方有数据时写入 metadata（旧的两参调用形状不变）。
    """
    metadata: dict[str, Any] = {"captureSamples": 2}
    if diagnostics:
        metadata["diagnostics"] = dict(diagnostics)
    selector: dict[str, Any] = {"css": css, "candidates": []}
    if path:
        selector["path"] = [dict(entry) for entry in path]
    return {
        "kind": "browser",
        "elementKind": "group",
        "selector": selector,
        "verifyCount": int(matched_count),
        "metadata": metadata,
    }
