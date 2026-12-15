from datetime import UTC, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

IMAGE_DRIVER = "image"
#: 图像模板 locator 形状版本（M80）。V1 没有 DPI provenance ⇒ 显式拒绝，不迁移。
TEMPLATE_SCHEMA = 2
_DRIVER_KEYS = ("driver", "backend")


def is_explicit_image(request: Any) -> bool:
    """请求是否**显式**声明走图像驱动。

    严格等值：只有 ``driver``/``backend`` 字段的值恰好是 ``"image"``（忽略大小写）才算。
    「有 image 字段」「语义没找到」都**不算**显式选择——防止静默降级从后门溜进来。
    """
    if not isinstance(request, dict):
        return False
    for key in _DRIVER_KEYS:
        value = request.get(key)
        if isinstance(value, str) and value.strip().casefold() == IMAGE_DRIVER:
            return True
    return False


def image_locator_errors(request: Any) -> list[str]:
    """显式 image locator 的形状校验（模板 V2 / 文本路径各判各的）。"""
    if not isinstance(request, dict):
        return ["locator must be an object"]
    if not is_explicit_image(request):
        return ["image locator must be explicit"]
    if not request.get("imageTemplate"):
        return []
    errors: list[str] = []
    if request.get("templateSchema") != TEMPLATE_SCHEMA:
        errors.append("template-schema-requires-recapture")
    size = request.get("templateSize")
    if (
        not isinstance(size, (list, tuple))
        or len(size) != 2
        or not all(isinstance(v, int) and not isinstance(v, bool) and v > 0 for v in size)
    ):
        errors.append("template-size-must-be-positive-pair")
    return errors


class ElementDescriptor(BaseModel):
    """捕获产物：可回验命中的元素描述符（M10 元素库契约）。

    selector 语义按 kind 区分：
    - browser: ``{"css": "<css selector>", "candidates": [...] | 缺省,
      "path": [...] | 缺省}``
      ``css`` 必填且是第一顺位，语义与升级前**完全一致**；``candidates`` 可选，
      是捕获时额外收集的备选定位 ``[{"kind", "selector", "matchedCount"}]``；
      ``path`` 可选，是**目标 → 页面根**的完整祖先链
      ``[{"tag", "id", "classes", "nthOfType", "fragment", "inCss"}]``——元素编辑器据它
      画层级树，``inCss`` 标记哪些层组成了主 css（编辑器初始勾选）；用户勾选层级后
      按 ``fragment`` 重组主 css。它与 ``css`` 出自**同一个**片段生成处
      （``content.js::pathEntryFor``），所以树上的路径与真正下发执行的选择器必然是同一条。
      相似元素组（``elementKind=group``）同样可带 ``path``：一条**合并后的代表链**
      （影刀 ``Selector.Path`` 口径，ADR 0027 §B；不是两份样本的原始 path），供编辑器
      复用同一套层级/属性面。
    - desktop: ``{"locator": <DesktopLocator 文档>}``

    browser 的 ``metadata`` 另可携带语义特征（``role`` / ``accessibleName`` /
    ``placeholder`` / ``label`` / ``containerText``）与页面指纹（``url`` / ``title``），
    供将来元素改版后按候选排序。这些键必须放在 ``metadata`` 或 ``selector`` **内部**：
    描述符顶层与 metadata 一样是自由字典之处才行——顶层未知键会被 pydantic 默认的
    ``extra="ignore"`` **静默丢弃**（扩展曾长期回传顶层 ``url``，从未落盘即是此因）。
    """

    model_config = ConfigDict(populate_by_name=True)

    kind: Literal["browser", "desktop"]
    #: 单元素（默认）或相似元素组（ADR 0026）。组是一条命中 N 个的 selector，
    #: 不是 N 个样本资产——样本只是捕获原料，不落盘为独立资产。
    element_kind: Literal["element", "group"] = Field(default="element", alias="elementKind")
    selector: dict[str, Any]
    verify_count: int = Field(default=1, alias="verifyCount", ge=0)
    name: str | None = None
    # 元素库管理字段（M92/P1）：影刀的 group/framework/processName/winTitle/screenshot
    # 必须在描述符顶层有**显式**字段——顶层未知键会被 pydantic 静默丢弃（见上方注释），
    # 只靠元数据字典会让「界面写进去了、重开又没了」变成假实现。
    group: str | None = None
    framework: str | None = None
    process_name: str | None = Field(default=None, alias="processName")
    win_title: str | None = Field(default=None, alias="winTitle")
    screenshot: str | None = None
    last_verified_at: str | None = Field(default=None, alias="lastVerifiedAt")
    last_verify_error: str | None = Field(default=None, alias="lastVerifyError")
    metadata: dict[str, Any] = Field(default_factory=dict)
    captured_at: datetime = Field(
        default_factory=lambda: datetime.now(UTC), alias="capturedAt"
    )

    def document(self) -> dict[str, Any]:
        return self.model_dump(mode="json", by_alias=True)


class ElementDocumentError(ValueError):
    """元素文档不合法（结构/selector 语义），带 path/message 明细。"""

    def __init__(self, path: str, message: str):
        super().__init__(f"{path}: {message}")
        self.path = path
        self.message = message


def _validation_errors(exc: ValidationError) -> list[dict]:
    errors = []
    for error in exc.errors():
        location = ".".join(str(part) for part in error["loc"]) or "<root>"
        errors.append({"path": location, "message": error["msg"]})
    return errors


def validate_element_document(body: dict) -> ElementDescriptor:
    """校验元素文档为合法 ElementDescriptor（CLI/devserver 共用能力层入口）。"""
    try:
        return ElementDescriptor.model_validate(body)
    except ValidationError as exc:
        detail = _validation_errors(exc)[0]
        raise ElementDocumentError(detail["path"], detail["message"]) from exc


def _candidate_errors(element: ElementDescriptor) -> list[dict]:
    """``selector.candidates`` 可选；一旦出现就按 ``{kind, selector, matchedCount}`` 校验。

    候选是捕获时额外收集的备选定位（形状与影刀导出格式对齐：``kind`` + ``selector``），
    将来元素自愈要靠它排序。**缺省完全不校验**——既有元素文档只有 ``css``，
    必须继续合法；这是「加法兼容」的落点。`matchedCount` 是捕获时实测命中数，允许缺席。
    """
    errors: list[dict] = []
    raw = element.selector.get("candidates")
    if raw is None:
        return errors
    if not isinstance(raw, list):
        return [{"path": "selector.candidates", "message": "candidates 需要数组"}]
    for index, item in enumerate(raw):
        path = f"selector.candidates[{index}]"
        if not isinstance(item, dict):
            errors.append({"path": path, "message": "候选需要对象"})
            continue
        kind = item.get("kind")
        if not isinstance(kind, str) or not kind.strip():
            errors.append({"path": f"{path}.kind", "message": "候选需要非空 kind"})
        selector = item.get("selector")
        if not isinstance(selector, str) or not selector.strip():
            errors.append({"path": f"{path}.selector", "message": "候选需要非空 selector"})
        matched = item.get("matchedCount")
        if matched is not None and (
            isinstance(matched, bool) or not isinstance(matched, int) or matched < 1
        ):
            errors.append(
                {"path": f"{path}.matchedCount", "message": "matchedCount 需要 >=1 的整数"}
            )
    return errors


def _path_errors(element: ElementDescriptor) -> list[dict]:
    """``selector.path`` 可选；一旦出现就按「每级需非空 tag 与 fragment」校验。

    path 是捕获时回传的**祖先链**（每级 ``{tag, id, classes, nthOfType, fragment}``），
    元素编辑器据此画节点树、用户勾选层级后按 fragment 重组主 css。与 ``candidates``
    同款**加法兼容**：缺省完全不校验——既有元素文档只有 ``css``，必须继续合法。
    """
    errors: list[dict] = []
    raw = element.selector.get("path")
    if raw is None:
        return errors
    if not isinstance(raw, list):
        return [{"path": "selector.path", "message": "path 需要数组"}]
    for index, item in enumerate(raw):
        path = f"selector.path[{index}]"
        if not isinstance(item, dict):
            errors.append({"path": path, "message": "path 每级需要对象"})
            continue
        for key in ("tag", "fragment"):
            value = item.get(key)
            if not isinstance(value, str) or not value.strip():
                errors.append({"path": f"{path}.{key}", "message": f"path 每级需要非空 {key}"})
    return errors


def _group_errors(element: ElementDescriptor) -> list[dict]:
    """相似元素组（ADR 0026 S2）的语义校验。

    组 = 一条命中 N≥1 个的 selector；必须：
    - kind=browser（桌面另立方案，见 ADR §3）；
    - verifyCount≥1（影刀 ``ValidateResult``：``isSuccess = elementCount > 0``，相似元素
      组命中 1 个也合法；校验/保存都不查「至少 2 个」下限）。

    ★ ``selector.path`` 可选：存在时是合并后的代表路径（ADR 0027 §B，供编辑器画
    层级/属性），由 ``_path_errors`` 校验；旧组资产 / shadow 组没有 path 仍合法。
    """
    if element.element_kind != "group":
        return []
    errors: list[dict] = []
    if element.kind != "browser":
        errors.append({"path": "elementKind", "message": "相似元素组只支持 browser 元素"})
    if element.verify_count < 1:
        errors.append(
            {"path": "verifyCount", "message": "相似元素组需要 verifyCount≥1（至少命中一个元素）"}
        )
    return errors


def selector_errors(element: ElementDescriptor) -> list[dict]:
    """selector 语义结构校验：browser 需非空 css；desktop 需合法 DesktopLocator。

    browser 另校验可选的 ``candidates``（见 ``_candidate_errors``）与 ``path``
    （见 ``_path_errors``）；相似元素组另走 ``_group_errors``（ADR 0026）。
    """
    errors: list[dict] = []
    errors.extend(_group_errors(element))
    if element.kind == "browser":
        css = element.selector.get("css")
        if not isinstance(css, str) or not css.strip():
            errors.append({"path": "selector.css", "message": "browser 元素需要非空 css selector"})
        errors.extend(_candidate_errors(element))
        errors.extend(_path_errors(element))
    elif element.kind == "desktop":
        locator = element.selector.get("locator")
        if not isinstance(locator, dict):
            errors.append({"path": "selector.locator", "message": "desktop 元素需要 locator 对象"})
            return errors
        if is_explicit_image(locator):
            # M80：image locator 是独立形状，不再被 DesktopLocator.extra="forbid" 误判；
            # 校验权威在 model.capture，静态校验与活体校验共用。
            for message in image_locator_errors(locator):
                errors.append({"path": f"selector.locator.{message}", "message": message})
            return errors

        from rpa_core.model.desktop import DesktopLocator

        try:
            DesktopLocator.model_validate(locator)
        except ValidationError as exc:
            for error in exc.errors():
                location = ".".join(str(part) for part in error["loc"]) or "<root>"
                errors.append({"path": f"selector.locator.{location}", "message": error["msg"]})
    return errors
