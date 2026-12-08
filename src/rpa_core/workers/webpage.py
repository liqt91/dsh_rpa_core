"""Py 模式里的网页对象：只保存会话 ID，方法经扩展 RPC 执行。

网页对象属于**流程的 Python 语义层**，不是浏览器页面里的 JavaScript 对象。它住在
python worker 子进程中，不持有浏览器进程内对象，也不把执行器带进用户脚本。

``{{webpage}}`` 在普通/JS 参数中仍解析为会话 ID；只有 Py 模式把它包装成这个对象。
JS 若需要 URL/标题等值，先用对象方法取回，再通过参数引用传入——函数不跨进程传输。
"""

from __future__ import annotations

from typing import Any

from rpa_core.executors.browser_ext import ExtensionExecSession


class WebPage:
    """绑定一个 RPA 网页会话的 Python 对象。

    读取方法每次调用都取当前页的值，不缓存 URL/标题；页面跳转后对象仍然代表同一会话。
    ``transport`` 仅供测试注入，生产默认使用与执行器相同的本地扩展通道。
    """

    def __init__(self, session_id: str, transport: Any = None):
        self._session_id = str(session_id)
        self._ext = transport or ExtensionExecSession()
        self._client = getattr(self._ext, "client", None)

    @property
    def session_id(self) -> str:
        return self._session_id

    def __str__(self) -> str:
        # 被拼进普通文本时保持「会话 ID」口径，不能变成 Python repr。
        return self._session_id

    def __repr__(self) -> str:
        return f"WebPage(session_id={self._session_id!r})"

    def __eq__(self, other: Any) -> bool:
        if isinstance(other, WebPage):
            return self.session_id == other.session_id
        return NotImplemented

    def __hash__(self) -> int:
        return hash(self.session_id)

    def __deepcopy__(self, memo: dict[int, Any]):
        # worker 为「改动前后比较」会 deepcopy 变量；RPC 客户端里的锁/连接不能复制。
        # 对象本身只是会话句柄 + 通道，复用同一对象不会复制页面数据，也不影响求值结果。
        return self

    def _call(self, method: str, *args: Any, **kwargs: Any) -> Any:
        # 测试可注入最小 client，生产则注入 ExtensionExecSession；两者走同一组 RPC 方法。
        if self._client is not None and hasattr(self._client, method):
            return getattr(self._client, method)(*args, **kwargs)
        return getattr(self._ext, method)(*args, **kwargs)

    def _details(self, info_type: str) -> str:
        result = self._call("tabs_details", self._session_id, info_type=info_type)
        return str(result.get("value") or "")

    def get_url(self) -> str:
        return self._details("url")

    def get_title(self) -> str:
        return self._details("title")

    def get_html(self) -> str:
        return self._details("html")

    def get_text(self) -> str:
        return self._details("text")

    def get_scroll_y(self) -> float:
        result = self._call("getScrollPosition", self._session_id, {
            "direction": "vertical", "position": "current",
        })
        return float((result or {}).get("scrollY") or 0)

    def reload(self) -> None:
        self._call("tabs_history", self._session_id, "reload")

    def back(self) -> None:
        self._call("tabs_history", self._session_id, "back")

    def forward(self) -> None:
        self._call("tabs_history", self._session_id, "forward")

    def stop_loading(self) -> None:
        self._call("stop_loading", self._session_id)

    def wait_load(self, timeout: float = 30) -> None:
        seconds = max(0.1, float(timeout))
        self._call("wait_load", self._session_id, timeout_ms=int(seconds * 1000))

    def activate(self) -> None:
        self._call("submit", "tabs.activate", {"tabId": self._session_id})
