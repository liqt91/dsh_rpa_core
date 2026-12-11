"""元素对象值（ADR 0026）：对标影刀 ``WebElement`` 的**可传递值形态**。

影刀把"获取相似元素列表"的输出做成 ``list<WebElement>``，循环项 ``loop_item`` 也是
``WebElement``，可以直接作为点击/悬停的操作目标。我们的扩展与编排器分处两个进程，
不可能把 DOM 节点句柄传过来，所以元素对象只能是**值**：

```
ElementValue = {
  "kind": "browser",
  "sessionId": "<网页会话>",
  "selector": "<命中集的组 selector>",
  "index": 0,                 # 该项在命中集里的位置
  "matchedCount": 10,         # 展开时的命中总数（越界校验用）
}
```

执行器拿 ``selector`` + ``index`` 调扩展，扩展 ``query(selector)[index]`` 现场定位——
与影刀 WebElement「对象可被传递、操作前重新定位」语义同构。

★ 为什么 selector 用组 selector + index，而不是给每项存一条唯一 selector：
ADR 0026 §1.1 定案即此形态，与影刀 `loop_item` + `loop_index` 双输出对应；
页面在循环期间 DOM 变化导致 index 漂移，影刀官方解法是「for 次数循环 + 每轮重取」，
我们同样明确不做自动重取（ADR §3），不在这里偷偷引入第二套定位语义。

★ fail-closed：形状不对 / index 越界一律返回错误，绝不静默取第 0 个——
那会让"点了别的标题"伪装成成功，正是本项目最忌讳的静默降级。
"""

from __future__ import annotations

from typing import Any

KIND_BROWSER = "browser"

# 字段集合封闭：多一个键、少一个键都不合法（与 elementRefs 封闭键集合同一纪律）。
_REQUIRED_KEYS = frozenset({"kind", "sessionId", "selector", "index", "matchedCount"})

# ★★ `element` 是 `selector` 的**替代定位入口**（二选一），不是并列参数。
# 声明放在这里而不是编译期/运行期各硬编码一个字面量：`.harness/scripts/check_*`
# 与两处实现必须读同一份口径，否则会出现「编译期认 element、运行期不认」这种
# 一边放行一边拦的半截契约（本项目最忌讳的「声明了不生效」复发形态）。
ELEMENT_PARAM = "element"
# 被替代的参数 → 替代者。目前只有 selector 一个（ADR 0026 §1.4 只铺 click/getText）。
SUBSTITUTED_PARAMS: dict[str, str] = {"selector": ELEMENT_PARAM}


def is_element_value(value: Any) -> bool:
    """快速判定一个值是否是合法的 ElementValue（执行器据此区分 element/selector 参数）。"""
    return element_value_error(value) is None


def element_value_error(value: Any) -> str | None:
    """校验 ElementValue 形状与越界；合法返回 None，否则返回可直接展示的错误原因。

    判据顺序固定：先形状（键集/类型），再越界。这样负向验证注入「删一个键」与
    「index 越界」会命中不同的错误文本，不会互相遮掩。
    """
    if not isinstance(value, dict):
        return "元素对象必须是对象"
    if set(value) != _REQUIRED_KEYS:
        return "元素对象字段不完整或不合法（需要 kind/sessionId/selector/index/matchedCount）"
    if value["kind"] != KIND_BROWSER:
        return "元素对象 kind 只支持 browser（桌面另立方案）"
    session_id = value["sessionId"]
    if not isinstance(session_id, str) or not session_id:
        return "元素对象 sessionId 必须是非空字符串"
    selector = value["selector"]
    if not isinstance(selector, str) or not selector:
        return "元素对象 selector 必须是非空字符串"

    index = value["index"]
    matched = value["matchedCount"]
    if isinstance(index, bool) or not isinstance(index, int) or index < 0:
        return "元素对象 index 必须是非负整数"
    if isinstance(matched, bool) or not isinstance(matched, int) or matched < 1:
        return "元素对象 matchedCount 必须是正整数"
    if index >= matched:
        return f"元素对象 index={index} 越界（展开时只命中 {matched} 个）"
    return None


def require_element_value(value: Any) -> dict[str, Any]:
    """校验并返回 ElementValue；非法时抛 ValueError（文案来自 element_value_error）。"""
    error = element_value_error(value)
    if error is not None:
        raise ValueError(error)
    return value


def element_target(value: Any) -> tuple[str, int, str]:
    """解包成执行器可直接用的 ``(selector, index, session_id)``，校验失败即抛。"""
    checked = require_element_value(value)
    return checked["selector"], checked["index"], checked["sessionId"]


def make_element_value(
    *, session_id: str, selector: str, index: int, matched_count: int
) -> dict[str, Any]:
    """构造 ElementValue 并自校验；调用方（getElements 执行器）只走这一个构造点。"""
    value: dict[str, Any] = {
        "kind": KIND_BROWSER,
        "sessionId": session_id,
        "selector": selector,
        "index": index,
        "matchedCount": matched_count,
    }
    require_element_value(value)
    return value


def expand_element_inputs(
    element_value: Any, inputs: dict[str, Any], *, session_slot: bool = True
) -> tuple[int | None, str | None]:
    """把 ``element`` 展开成 ``selector`` / ``sessionId``，返回 ``(index, error)``。

    两个调用点、**同一套规则**：

    1. 运行期（``orchestrator``）：schema 校验前把替代关系兑现成 schema 认得的形状
       —— ``required`` 里仍留着 ``selector``（编译期 `missing-required` 契约、卡片
       摘要字段、元素引用对账都靠它），所以不能让「只给 element」的合法节点被判缺参；
    2. 浏览器执行器：直接调用执行器时（命令矩阵、单测替身）拿到 ``index`` 注入
       ``_matchIndex``，供扩展 ``query(selector)[index]`` 定位。

    冲突规则刻意是「**不同才报错**」而不是「同时出现就报错」：运行期展开会把
    ``selector`` 写回去，之后执行器再展开一次是幂等重放；写成「同时出现即冲突」
    会让编排器路径 100% 自相矛盾（"刚写进去就被判冲突"）。

    ``index`` 由调用方决定写进哪里——运行期不能在校验前塞进 ``inputs``
    （``additionalProperties: false`` 会拒绝未声明的键），执行器侧则直接写 ``_matchIndex``。
    """
    error = element_value_error(element_value)
    if error is not None:
        return None, f"element 参数不合法：{error}"
    selector, index, session_id = element_target(element_value)
    existing_selector = str(inputs.get("selector") or "")
    if existing_selector and existing_selector != selector:
        return None, "element 与 selector 不能同时提供（两者的定位值不同）"
    inputs["selector"] = selector
    if session_slot:
        existing_session = str(inputs.get("sessionId") or "")
        if existing_session and existing_session != session_id:
            return None, "element 携带的 sessionId 与节点上的 sessionId 不一致"
        inputs["sessionId"] = session_id
    return int(index), None
