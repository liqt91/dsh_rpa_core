"""S3 真实浏览器适配器：把 BuildController / ExplorationController 接到真实标签页。

与 ``FakeBrowser`` 同形（``tab_id`` / ``url`` / ``page_id`` / ``snapshot_id`` / ``hints`` /
``execute``），S2 的状态机、授权、预算、后置谓词、运行证据原样复用，不重写第二套规则。

硬边界（ADR 0028）：

- **只按显式 ``tab_id`` 操作**：每条扩展命令都带构造时的 tabId，绝不回退到「当前活动
  标签页」、不 list/activate/close 标签页——标签页生命周期归调用方（scope 之外的事）。
- **元素只按语义名解析**：``element`` 是中文语义名，经注入的读取器映射到元素资产里的
  ``selector.css``；取不到就 ``ELEMENT_REF_MISSING`` 硬失败，不猜、不用坐标。
- 页面身份 ``page_id`` 由脱敏 URL（scheme://netloc/path，去 query/fragment）派生，
  初始/不可解析为 ``blank``——与 FakeBrowser 的「按页 id 判后置与无进展」同构。
- 本包不反向依赖 runtime / executors：元素读取器与扩展客户端都由调用方注入，
  扩展异常按 duck-typing 取 ``code`` 转成 ``LiveBrowserError``（仍是 ``BuildError``，
  证据链照常记失败）。
- 截图只回引用所需的最小元数据（tabId/url/字节数），原始 dataUrl 留在 ``last_screenshot``
  不进入结果与证据。
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any
from urllib.parse import urlparse

from .build import BuildError, BuildStep
from .evidence import redact_url


class LiveBrowserError(BuildError):
    """真实浏览器执行失败：错误码沿用扩展/预检口径（ELEMENT_NOT_FOUND 等）。"""


def page_id_from_url(url: str) -> str:
    """脱敏 URL → 页面身份：只留 scheme://netloc/path（小写 scheme/host），无 query/fragment。

    ``about:blank`` / 空串 / 无 scheme 或 host → ``blank``（冷启动态，scope 不按 origin 判）。
    """
    text = str(url or "").strip()
    if not text:
        return "blank"
    parsed = urlparse(text)
    if parsed.scheme in {"about", "chrome", "edge", "devtools", "view-source"}:
        return "blank"
    if not parsed.scheme or not parsed.netloc:
        return "blank"
    return (
        f"{parsed.scheme.lower()}://{parsed.netloc.lower()}"
        f"{parsed.path or '/'}"
    )


def selector_from_element_document(document: Any) -> str | None:
    """元素资产文档 → browser CSS（只认 ``selector.css``；桌面 locator 不在适配器范围）。"""
    if not isinstance(document, dict):
        return None
    selector = document.get("selector")
    if not isinstance(selector, dict):
        return None
    css = selector.get("css")
    if isinstance(css, str) and css.strip():
        return css.strip()
    return None


class LiveBrowser:
    """真实标签页上的浏览器驱动（扩展通道客户端由调用方注入并负责生命周期）。"""

    def __init__(
        self,
        client: Any,
        *,
        tab_id: int,
        element_reader: Callable[[str], dict[str, Any] | None],
        timeout_seconds: float = 15.0,
    ) -> None:
        if isinstance(tab_id, bool) or not isinstance(tab_id, int) or tab_id <= 0:
            raise LiveBrowserError("TAB_OUT_OF_SCOPE")
        self._client = client
        self._element_reader = element_reader
        self._timeout = max(0.1, float(timeout_seconds))
        self.tab_id = tab_id
        self.hints: list[dict[str, Any]] = []
        self.snapshot_id = 0
        self.url = "about:blank"
        self.page_id = "blank"
        self.last_screenshot: str | None = None

    # -- 通道 ---------------------------------------------------------------

    def _submit(self, op: str, args: dict[str, Any]) -> dict[str, Any]:
        # 每条命令都写死 scope 的 tabId：绝不把 tabId 留空让扩展挑活动标签页。
        if args.get("tabId") != self.tab_id:
            raise LiveBrowserError("TAB_OUT_OF_SCOPE")
        try:
            payload = self._client.submit(op, args, timeout_seconds=self._timeout)
        except LiveBrowserError:
            raise
        except Exception as exc:  # noqa: BLE001 - 通道异常按 code 归一，不反向 import 通道模块
            code = getattr(exc, "code", None)
            if isinstance(code, str) and code:
                raise LiveBrowserError(code) from exc
            raise
        if not isinstance(payload, dict):
            raise LiveBrowserError("CHANNEL_BAD_PAYLOAD")
        return payload

    def refresh(self) -> str:
        """经扩展读回目标标签页当前 URL；失败按通道错误码上抛（不静默沿用旧值）。"""
        payload = self._submit(
            "tabs.details", {"tabId": self.tab_id, "infoType": "url"},
        )
        value = payload.get("value")
        if not isinstance(value, str):
            raise LiveBrowserError("TAB_DETAILS_FAILED")
        self._apply_url(value)
        return self.url

    def _apply_url(self, url: str) -> None:
        self.url = str(url or "")
        self.page_id = page_id_from_url(self.url)

    # -- 元素语义名 → 选择器 -------------------------------------------------

    def _selector_for(self, element: str | None) -> str:
        name = str(element or "").strip()
        if not name:
            raise LiveBrowserError("ELEMENT_NOT_FOUND")
        css = selector_from_element_document(self._element_reader(name))
        if css is None:
            raise LiveBrowserError("ELEMENT_REF_MISSING")
        return css

    @staticmethod
    def _require_hit(payload: dict[str, Any]) -> None:
        matched = payload.get("matchedCount")
        if not isinstance(matched, int) or matched <= 0:
            raise LiveBrowserError("ELEMENT_NOT_FOUND")

    def _page_call(
        self, element: str | None, method: str, args: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        selector = self._selector_for(element)
        return self._submit(
            "page.call",
            {
                "tabId": self.tab_id,
                "selector": selector,
                "method": method,
                "args": args or {},
            },
        )

    def _settle_after_action(self) -> None:
        """动作后等目标页加载落定，再读回权威 URL（导航/SPA 改 URL 后才判后置谓词）。"""
        payload = self._submit(
            "tabs.waitLoad",
            {"tabId": self.tab_id, "timeoutMs": int(self._timeout * 1000)},
        )
        if payload.get("timedOut"):
            raise LiveBrowserError("WAIT_LOAD_TIMEOUT")
        url = payload.get("url")
        if isinstance(url, str) and url:
            self._apply_url(url)
        else:
            self.refresh()

    # -- 与 FakeBrowser.execute 同形 ------------------------------------------

    def execute(self, action: str, step: BuildStep) -> Any:
        if action == "open":
            result = self._open(step)
        elif action == "click":
            payload = self._page_call(step.element, "click")
            self._require_hit(payload)
            self._settle_after_action()
            result = {}
        elif action == "input":
            payload = self._page_call(
                step.element, "input", {"text": step.text or "", "mode": "fill"},
            )
            if payload.get("inputRejected"):
                raise LiveBrowserError("INPUT_REJECTED")
            self._require_hit(payload)
            self._settle_after_action()
            result = payload.get("result")
        elif action == "read":
            result = self._read(step)
        elif action == "screenshot":
            result = self._screenshot()
        else:
            raise LiveBrowserError("UNSUPPORTED_ACTION")
        self.snapshot_id += 1
        return result

    def _open(self, step: BuildStep) -> dict[str, Any]:
        url = str(step.url or "").strip()
        if not url:
            raise LiveBrowserError("OPEN_URL_REQUIRED")
        payload = self._submit(
            "tabs.navigate",
            {
                "tabId": self.tab_id,
                "url": url,
                "timeoutMs": int(self._timeout * 1000),
            },
        )
        if payload.get("timedOut"):
            raise LiveBrowserError("NAVIGATE_TIMEOUT")
        self._apply_url(str(payload.get("url") or url))
        return {"tabId": self.tab_id, "url": self.url}

    def _read(self, step: BuildStep) -> Any:
        if step.element:
            payload = self._page_call(step.element, "queryAll")
            self._require_hit(payload)
            value = payload.get("result")
            result = value if isinstance(value, list) else []
        else:
            payload = self._submit(
                "tabs.details", {"tabId": self.tab_id, "infoType": "text"},
            )
            value = payload.get("value")
            result = value if isinstance(value, str) else ""
        self.refresh()
        return result

    def _screenshot(self) -> dict[str, Any]:
        payload = self._submit(
            "screenshot", {"tabId": self.tab_id, "area": "viewport", "format": "png"},
        )
        data_url = str(payload.get("dataUrl") or "")
        if not data_url:
            raise LiveBrowserError("SCREENSHOT_EMPTY")
        # 原始像素留在适配器属性上，结果与证据只带元数据与引用（evidence.screenshot_ref）；
        # URL 同样脱敏后才进结果——token 只允许留在适配器内部用于页面身份判定。
        self.last_screenshot = data_url
        return {
            "tabId": self.tab_id,
            "url": redact_url(self.url),
            "bytes": len(data_url),
        }
