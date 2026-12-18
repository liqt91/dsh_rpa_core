"""提问前的真实页面探索：先弄清页面结构，再让模型提问，避免流程方向跑偏。

只读、短生命周期：自建标签页打开目标 URL、等加载、读标题与可交互元素线索，随后关闭。
线索只是「页面上看到了什么」（标签/角色/文本），**不承诺选择器**——选择器仍须捕获入库。
扩展离线或读取失败时返回 ok=False + 错误码，调用方据此降级，不编造页面事实。
"""

from __future__ import annotations

import re
from typing import Any

_URL_RE = re.compile(r"https?://[^\s，。；、）)\"']+")

# 只读页面事实：标题 + 前 30 个可交互元素的标签/角色/文本（各 60 字符）。
_INTERACTIVE_SCRIPT = """
const rows = [];
const sel = 'a,button,input,textarea,select,[role="button"],[role="tab"],[role="link"]';
for (const el of document.querySelectorAll(sel)) {
  const raw = [el.innerText, el.value, el.getAttribute('placeholder'),
    el.getAttribute('aria-label')].find((v) => v) || '';
  const row = { tag: el.tagName.toLowerCase(), role: el.getAttribute('role') || '' };
  row.text = String(raw).trim().slice(0, 60);
  rows.push(row);
  if (rows.length >= 30) break;
}
return { title: document.title, interactive: rows };
"""


def extract_url(text: str) -> str | None:
    """从自然语言目标里提取首个 http(s) URL；没有就返回 None（不猜起始页）。"""
    match = _URL_RE.search(text or "")
    return match.group(0) if match else None


def probe_page(url: str, *, client: Any, timeout_seconds: float = 15.0) -> dict[str, Any]:
    """在真实浏览器里只读探页，返回页面事实或结构化失败。"""
    tab_id: int | None = None
    try:
        created = client.submit(
            "tabs.create", {"url": "about:blank", "active": True},
            timeout_seconds=timeout_seconds,
        )
        tab_id = int(created["tabId"])
        client.submit(
            "tabs.navigate",
            {"tabId": tab_id, "url": url, "timeoutMs": int(timeout_seconds * 1000)},
            timeout_seconds=timeout_seconds,
        )
        payload = client.submit(
            "page.eval", {"tabId": tab_id, "script": _INTERACTIVE_SCRIPT},
            timeout_seconds=timeout_seconds,
        )
        facts = payload.get("result") or {}
        interactive = facts.get("interactive")
        return {
            "ok": True,
            "url": url,
            "title": str(facts.get("title") or ""),
            "interactive": interactive if isinstance(interactive, list) else [],
        }
    except Exception as exc:  # noqa: BLE001 - 探页失败按错误码降级，不影响主生成链
        code = getattr(exc, "code", None)
        return {"ok": False, "url": url, "error": str(code or type(exc).__name__)}
    finally:
        if tab_id is not None:
            try:
                client.submit("tabs.close", {"tabId": tab_id}, timeout_seconds=5.0)
            except Exception:  # noqa: BLE001 - 清理失败不覆盖探页结论
                pass
