"""显式选择守卫（M75 S2）：禁止 UIA→坐标静默降级（ADR 0003 硬约束）。

ADR 0003 分层边界原文：「禁止从 UIA 静默降级到坐标点击。降级必须由 workflow 明确
选择不同 locator/driver，并在证据中记录实际使用层。」

本模块是这条铁律的**唯一守卫**：
* 只有请求**显式声明** ``driver="image"`` / ``backend="image"`` 才允许走图像后端；
* 语义（UIA/win32）空命中时**绝不**自动调图像——这是 ADR 0003 明确禁止的静默降级；
* 每次解析都把实际使用层写进证据 ``usedLayer``，供运行记录/诊断消费。

它**不实现定位**：语义查找与图像查找都是注入的 callable，守卫只决定「调哪一个」，
不碰 S1 的 ``image_locator`` 实现，也不碰 ``DesktopExecutor._find``。
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from rpa_core.model.capture import (  # noqa: F401  # 跨模块 re-export
    IMAGE_DRIVER,
    TEMPLATE_SCHEMA,
    image_locator_errors,
    is_explicit_image,
)

SEMANTIC_LAYER = "semantic"
IMAGE_LAYER = "image"


@dataclass(frozen=True)
class LayerDecision:
    """解析决定：用了哪一层 + 图像命中结果（若走图像）。"""

    used_layer: str
    result: Any = None

    def as_evidence(self) -> dict[str, Any]:
        """落进证据/诊断的形状。"""
        return {"usedLayer": self.used_layer}


def resolve_locator_layer(
    request: Any,
    *,
    semantic_find: Callable[[Any], Any],
    image_find: Callable[[Any], Any],
    evidence: dict[str, Any] | None = None,
) -> LayerDecision:
    """按「是否显式选 image」分派到语义或图像后端，并记录使用层。

    - 显式 image ⇒ 调 ``image_find(request)``，``used_layer="image"``；
    - 否则 ⇒ 只调 ``semantic_find(request)``，``used_layer="semantic"``；
      **即便语义返回空命中也绝不调 ``image_find``**（ADR 0003 静默降级红线）。
    - ``evidence`` 若传入，写入 ``usedLayer``（不改动其它键）。

    ``semantic_find`` / ``image_find`` 是注入点：测试用计数替身证明「谁被调用、调用几次」。
    """
    explicit = is_explicit_image(request)
    if explicit:
        result = image_find(request)
        decision = LayerDecision(used_layer=IMAGE_LAYER, result=result)
    else:
        # 语义空命中也到此为止——绝不 fall through 到 image_find
        result = semantic_find(request)
        decision = LayerDecision(used_layer=SEMANTIC_LAYER, result=result)

    if evidence is not None:
        evidence["usedLayer"] = decision.used_layer
    return decision
