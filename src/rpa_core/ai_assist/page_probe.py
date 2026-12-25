"""提问前的真实页面探索：先弄清页面结构与可达路径，再让模型提问。

标签页由探页器创建并最终关闭。交互层级、悬浮/点击预算由 ProbePolicy 决定；
风险动作必须由宿主逐项授权，验证码始终停止。页面事实与动作文本都是不可信数据。
"""

from __future__ import annotations

import hashlib
import json
import re
import time
from typing import Any
from urllib.parse import urlsplit

from .contracts import ProbePolicy

_URL_RE = re.compile(r"https?://[^\s，。；、）)\"']+")

# 页面事实：标题 + 前 30 个可见交互元素；唯一定位仅作待确认候选。
_INTERACTIVE_SCRIPT = """
const rows = [];
const attrValue = (value) => String(value).replace(/\\/g, '\\\\').replace(/"/g, '\\"');
const uniqueCss = (el) => {
  if (el.id) {
    const css = '#' + CSS.escape(el.id);
    if (document.querySelectorAll(css).length === 1) return css;
  }
  for (const name of ['name', 'placeholder', 'aria-label', 'title']) {
    const value = el.getAttribute(name);
    if (!value) continue;
    const css = el.tagName.toLowerCase() + '[' + name + '=\"' + attrValue(value) + '\"]';
    if (document.querySelectorAll(css).length === 1) return css;
  }
  const parts = [];
  let node = el;
  while (node && node.tagName) {
    const tag = node.tagName.toLowerCase();
    const siblings = node.parentNode
      ? Array.from(node.parentNode.children).filter((item) => item.tagName === node.tagName)
      : [node];
    parts.unshift(tag + ':nth-of-type(' + (siblings.indexOf(node) + 1) + ')');
    const css = parts.join(' > ');
    if (document.querySelectorAll(css).length === 1) return css;
    node = node.parentElement;
  }
  return null;
};
const sel = 'a,button,input,textarea,select,[role="button"],[role="tab"],[role="link"]';
for (const el of document.querySelectorAll(sel)) {
  const rect = el.getBoundingClientRect();
  if (!rect.width || !rect.height) continue;
  const raw = [el.innerText, el.value, el.getAttribute('placeholder'),
    el.getAttribute('aria-label')].find((v) => v) || '';
  const css = uniqueCss(el);
  rows.push({
    tag: el.tagName.toLowerCase(), role: el.getAttribute('role') || '',
    text: String(raw).trim().slice(0, 60), css: css || '',
    accessibleName: el.getAttribute('aria-label') || '',
    placeholder: el.getAttribute('placeholder') || '',
    label: el.getAttribute('title') || '',
  });
  if (rows.length >= 30) break;
}
return { title: document.title, url: location.href, interactive: rows };
"""


_EXPLORATION_SCRIPT = """
const textOf = (el) => String(el.innerText || el.getAttribute('aria-label')
  || el.getAttribute('title') || el.value || '').trim().slice(0, 80);
const visible = (el) => {
  const rect = el.getBoundingClientRect();
  return rect.width > 0 && rect.height > 0;
};
const cssFor = (el) => {
  let css = '';
  if (el.id) css = '#' + CSS.escape(el.id);
  if (!css) {
    for (const name of ['aria-label', 'title', 'name']) {
      const value = el.getAttribute(name);
      if (value) {
        css = el.tagName.toLowerCase() + '[' + name + '=\"' + value + '\"]';
        break;
      }
    }
  }
  if (!css) {
    const siblings = el.parentNode
      ? Array.from(el.parentNode.children).filter((item) => item.tagName === el.tagName)
      : [el];
    css = el.tagName.toLowerCase() + ':nth-of-type(' + (siblings.indexOf(el) + 1) + ')';
  }
  return document.querySelectorAll(css).length === 1 ? css : '';
};
const entry = (el, kind, category) => ({
  css: cssFor(el), text: textOf(el), kind, category,
  targetUrl: String(el.href || el.getAttribute('href') || ''),
});
const bodyText = String(document.body?.innerText || '');
const captcha = Boolean(document.querySelector(
  'iframe[src*="captcha" i],input[name*="captcha" i],[class*="captcha" i],[id*="captcha" i]',
)) || /滑动.{0,12}验证|完成.{0,8}安全验证|人机验证|captcha/i.test(bodyText);
const closeText = new RegExp('^(关闭|取消|知道了|跳过|以后再说|不再提示|'
  + '×|✕|✖|x|close|dismiss)$', 'i');
const isCloseControl = (el, text) => closeText.test(text)
  || el.hasAttribute('data-dismiss')
  || /(^|\\s)[\\w-]*(close|dismiss)[\\w-]*(?=\\s|$)/i.test(String(el.getAttribute('class') || ''));
const dialogSelector = '[role="dialog"],dialog,[aria-modal="true"],.modal,.el-dialog,.ant-modal,'
  + '[class*="dialog" i],[class*="modal" i],[class*="popup" i],[class*="overlay" i]';
const closeSelector = 'button,[role="button"],a,[class*="close" i],'
  + '[aria-label],[title],[data-dismiss]';
const dialogs = [];
for (const el of document.querySelectorAll(dialogSelector)) {
  if (!visible(el)) continue;
  dialogs.push({ text: textOf(el), closes: Array.from(el.querySelectorAll(closeSelector))
    .filter((button) => isCloseControl(button, textOf(button)))
    .filter(visible).map((button) => entry(button, 'close', 'safe')).slice(0, 4) });
}
const categoryOf = (el, text) => {
  const tag = el.tagName.toLowerCase();
  const type = String(el.getAttribute('type') || '').toLowerCase();
  if (/买入|卖出|委托|交易/.test(text)) return 'trade';
  if (/支付|付款|购买|下单/.test(text)) return 'payment';
  if (/删除|移除|清空/.test(text)) return 'delete';
  if (/下载|导出/.test(text) || el.hasAttribute('download')) return 'download';
  if (/登录|注册|sign in|log in/i.test(text)) return 'login';
  if (/关注|点赞|收藏|分享/.test(text)) return 'follow';
  if (type === 'submit' || (tag === 'button' && !type && el.closest('form'))
    || /提交|确定|确认|保存|发送/.test(text)) return 'form_submit';
  if ((tag === 'a' && el.getAttribute('href')) || el.getAttribute('role') === 'link') {
    return 'navigate';
  }
  return '';
};
const hover = [];
const clicks = [];
const risks = [];
const selector = 'summary,a[href],button,input[type="submit"],[role="button"],'
  + '[role="tab"],[role="link"],[class*="close" i],[data-dismiss]';
for (const el of document.querySelectorAll(selector)) {
  if (!visible(el) || el.disabled) continue;
  const text = textOf(el);
  const isClose = isCloseControl(el, text);
  if (!text && !isClose) continue;
  const category = categoryOf(el, text);
  const item = entry(el, 'click', category || 'safe');
  if (!item.css) continue;
  if (category) {
    if (!isClose) risks.push(item);
  } else if (el.tagName.toLowerCase() === 'summary'
    || el.getAttribute('role') === 'tab' || isClose) {
    clicks.push(entry(el, isClose ? 'close' : 'expand', 'safe'));
  }
  const tag = el.tagName.toLowerCase();
  const role = el.getAttribute('role') || '';
  const hoverable = tag !== 'a' && role !== 'link';
  if (hoverable && (/更多|筛选|菜单|高级|展开|more|filter|menu|advanced/i.test(text)
    || el.hasAttribute('data-tooltip') || el.hasAttribute('title'))) {
    hover.push(entry(el, 'hover', category || 'safe'));
  }
}
return {
  url: location.href,
  captcha,
  dialogs: dialogs.slice(0, 3),
  hover: hover.slice(0, 50),
  clicks: clicks.slice(0, 50),
  risks: risks.slice(0, 50),
};
"""


def _eval_facts(client: Any, tab_id: int, timeout_seconds: float) -> dict[str, Any]:
    payload = client.submit(
        "page.eval", {"tabId": tab_id, "script": _INTERACTIVE_SCRIPT},
        timeout_seconds=timeout_seconds,
    )
    return payload.get("result") or {}


def _wait_for_facts(
    client: Any,
    tab_id: int,
    timeout_seconds: float,
) -> dict[str, Any]:
    """导航完成不等于动态内容已渲染；空标题且零控件时做短窗口重读。"""
    deadline = time.monotonic() + min(max(timeout_seconds, 0.1), 5.0)
    while True:
        facts = _eval_facts(client, tab_id, timeout_seconds)
        if facts.get("title") or facts.get("interactive"):
            return facts
        if time.monotonic() >= deadline:
            return facts
        time.sleep(0.1)


def _page_action(
    url: str,
    candidate: dict[str, Any],
    steps: list[dict[str, Any]],
) -> dict[str, Any]:
    path = [
        {key: step[key] for key in ("kind", "selector", "text")}
        for step in steps
        if step.get("status") == "succeeded"
    ]
    action = {
        "kind": "click",
        "category": str(candidate.get("category") or "other_sensitive"),
        "text": str(candidate.get("text") or "")[:80],
        "selector": str(candidate.get("css") or ""),
        "url": url,
        "target_url": str(candidate.get("targetUrl") or "")[:1000],
        "path": path,
    }
    canonical = json.dumps(action, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    action["action_id"] = "risk-" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:20]
    return action


def _step_event(step: dict[str, Any]) -> dict[str, Any]:
    return {
        "kind": step["kind"],
        "text": step["text"],
        "category": step.get("category", "safe"),
        "action_id": step.get("action_id", ""),
        "added_count": len(step.get("added") or []),
        "status": step["status"],
        "error": step.get("error", ""),
    }


def _explore_page(
    client: Any,
    tab_id: int,
    url: str,
    timeout_seconds: float,
    on_step: Any = None,
    initial_interactive: list[dict[str, Any]] | None = None,
    policy: ProbePolicy | None = None,
    action_runner: Any = None,
) -> dict[str, Any]:
    """按配置探索；风险动作由 action_runner 逐项授权、记账并执行一次。"""
    current_policy = policy or ProbePolicy()
    steps: list[dict[str, Any]] = []
    blockers: list[str] = []
    dialogs: list[dict[str, Any]] = []
    seen_actions: set[tuple[str, str]] = set()
    covered_attempts: dict[tuple[str, str], int] = {}
    retry_pending: set[tuple[str, str]] = set()
    hover_count = 0
    click_count = 0
    status = "exhausted"
    allowed_url = url
    max_rounds = current_policy.hover_limit + current_policy.click_limit + 1
    for _ in range(max_rounds):
        plan = client.submit(
            "page.eval", {"tabId": tab_id, "script": _EXPLORATION_SCRIPT},
            timeout_seconds=timeout_seconds,
        ).get("result") or {}
        if not dialogs:
            dialogs = plan.get("dialogs") or []
        if plan.get("captcha"):
            blockers.append("CAPTCHA_REQUIRED")
            status = "blocked"
            break
        if str(plan.get("url") or allowed_url) != allowed_url:
            blockers.append("UNEXPECTED_NAVIGATION")
            status = "blocked"
            break
        action = None
        kind = ""
        risky = False
        for candidate in plan.get("clicks") or []:
            key = ("click", str(candidate.get("css") or ""))
            if (
                candidate.get("kind") == "close"
                and key not in seen_actions
                and click_count < current_policy.click_limit
            ):
                action = candidate
                kind = "click"
                break
        if action is None:
            for candidate in plan.get("hover") or []:
                key = ("hover", str(candidate.get("css") or ""))
                if key not in seen_actions and hover_count < current_policy.hover_limit:
                    action = candidate
                    kind = "hover"
                    break
        if action is None:
            for candidate in plan.get("clicks") or []:
                key = ("click", str(candidate.get("css") or ""))
                if key not in seen_actions and click_count < current_policy.click_limit:
                    action = candidate
                    kind = "click"
                    break
        if action is None and current_policy.interaction_level == "guided":
            for candidate in plan.get("risks") or []:
                key = ("click", str(candidate.get("css") or ""))
                if key not in seen_actions and click_count < current_policy.click_limit:
                    action = candidate
                    kind = "click"
                    risky = True
                    break
        if action is None:
            break
        css = str(action.get("css") or "")
        action_key = (kind, css)
        if not css:
            seen_actions.add(action_key)
            continue
        seen_actions.add(action_key)
        page_action = _page_action(allowed_url, action, steps) if risky else None
        if risky and action_runner is None:
            blockers.append("PAGE_ACTION_AUTHORIZER_MISSING")
            status = "blocked"
            break

        def execute(kind=kind, css=css) -> None:
            client.submit(
                f"cdp.{kind}",
                {"tabId": tab_id, "selector": css, "timeoutMs": int(timeout_seconds * 1000)},
                timeout_seconds=timeout_seconds,
            )

        outcome = {"authorized": True, "status": "succeeded"}
        if risky:
            outcome = action_runner(page_action, execute)
        else:
            try:
                execute()
            except Exception as exc:  # noqa: BLE001 - 安全动作失败也必须有停止证据
                outcome = {
                    "authorized": True,
                    "status": "failed",
                    "error": str(getattr(exc, "code", "EXPLORE_ACTION_FAILED")),
                }
        if not outcome.get("authorized"):
            step = {
                "kind": kind,
                "selector": css,
                "text": str(action.get("text") or "")[:80],
                "status": "denied",
                "category": page_action["category"],
                "action_id": page_action["action_id"],
                "target_url": page_action["target_url"],
                "error": "",
                "added": [],
                "visible": steps[-1]["visible"] if steps else (initial_interactive or []),
            }
            steps.append(step)
            if on_step is not None:
                on_step(_step_event(step))
            blockers.append("PAGE_ACTION_AUTH_DECLINED")
            status = "authorization_declined"
            break
        if outcome.get("status") != "succeeded":
            error = str(outcome.get("error") or "EXPLORE_ACTION_FAILED")
            failed_step = {
                "kind": kind,
                "selector": css,
                "text": str(action.get("text") or "")[:80],
                "status": "covered" if error == "ELEMENT_COVERED" else "failed",
                "category": page_action["category"] if risky else "safe",
                "action_id": page_action["action_id"] if risky else "",
                "target_url": page_action["target_url"] if risky else "",
                "error": error,
                "added": [],
                "visible": steps[-1]["visible"] if steps else (initial_interactive or []),
            }
            steps.append(failed_step)
            if on_step is not None:
                on_step(_step_event(failed_step))
            if error == "ELEMENT_COVERED" and covered_attempts.get(action_key, 0) < 1:
                recovery_plan = client.submit(
                    "page.eval",
                    {"tabId": tab_id, "script": _EXPLORATION_SCRIPT},
                    timeout_seconds=timeout_seconds,
                ).get("result") or {}
                if recovery_plan.get("captcha"):
                    blockers.append("CAPTCHA_REQUIRED")
                    status = "blocked"
                    break
                if str(recovery_plan.get("url") or allowed_url) != allowed_url:
                    blockers.append("UNEXPECTED_NAVIGATION")
                    status = "blocked"
                    break
                close_action = next((
                    candidate
                    for candidate in recovery_plan.get("clicks") or []
                    if candidate.get("kind") == "close"
                    and candidate.get("css")
                    and ("click", str(candidate.get("css"))) not in seen_actions
                ), None)
                if close_action is not None:
                    covered_attempts[action_key] = covered_attempts.get(action_key, 0) + 1
                    close_css = str(close_action["css"])
                    close_key = ("click", close_css)
                    try:
                        client.submit(
                            "cdp.click",
                            {
                                "tabId": tab_id,
                                "selector": close_css,
                                "timeoutMs": int(timeout_seconds * 1000),
                            },
                            timeout_seconds=timeout_seconds,
                        )
                    except Exception as close_exc:  # noqa: BLE001 - 恢复失败保留真实错误码
                        blockers.append(str(getattr(close_exc, "code", "EXPLORE_ACTION_FAILED")))
                        status = "blocked"
                        break
                    seen_actions.add(close_key)
                    seen_actions.discard(action_key)
                    retry_pending.add(action_key)
                    click_count += 1
                    after_close = _eval_facts(client, tab_id, timeout_seconds)
                    before_close = {
                        (item.get("css"), item.get("text"))
                        for item in failed_step["visible"]
                    }
                    close_visible = (after_close.get("interactive") or [])[:30]
                    close_added = [
                        {"css": item.get("css", ""), "text": item.get("text", "")}
                        for item in close_visible
                        if (item.get("css"), item.get("text")) not in before_close
                    ][:10]
                    close_step = {
                        "kind": "click",
                        "selector": close_css,
                        "text": str(close_action.get("text") or "")[:80],
                        "status": "succeeded",
                        "category": "safe",
                        "action_id": "",
                        "target_url": "",
                        "error": "",
                        "added": close_added,
                        "visible": close_visible,
                    }
                    steps.append(close_step)
                    if on_step is not None:
                        on_step(_step_event(close_step))
                    status = "recovering"
                    continue
            if error == "ELEMENT_COVERED" and kind == "hover" and not risky:
                # hover 只是可选线索；单个被挡且无可关闭浮层时，跳过并探索其它路径。
                status = "no_progress"
                continue
            blockers.append(error)
            status = "blocked"
            break
        if kind == "hover":
            hover_count += 1
        else:
            click_count += 1
        after = _eval_facts(client, tab_id, timeout_seconds)
        previous = steps[-1]["visible"] if steps else (initial_interactive or [])
        before_keys = {(item.get("css"), item.get("text")) for item in previous}
        visible_rows = (after.get("interactive") or [])[:30]
        added = [
            {"css": item.get("css", ""), "text": item.get("text", "")}
            for item in visible_rows
            if (item.get("css"), item.get("text")) not in before_keys
        ][:10]
        actual_url = str(after.get("url") or allowed_url)
        step = {
            "kind": kind,
            "selector": css,
            "text": str(action.get("text") or "")[:80],
            "status": "succeeded",
            "category": page_action["category"] if risky else "safe",
            "action_id": page_action["action_id"] if risky else "",
            "target_url": page_action["target_url"] if risky else "",
            "error": "",
            "added": added,
            "visible": visible_rows,
        }
        steps.append(step)
        retry_pending.discard(action_key)
        if on_step is not None:
            on_step(_step_event(step))
        if actual_url != allowed_url:
            target_url = str(action.get("targetUrl") or "")
            target_origin = urlsplit(actual_url).netloc
            previous_origin = urlsplit(allowed_url).netloc
            navigation_matches = bool(target_url) and actual_url == target_url
            implicit_same_origin = not target_url and target_origin == previous_origin
            if risky and action.get("category") == "navigate" and (
                navigation_matches or implicit_same_origin
            ):
                allowed_url = actual_url
            else:
                blockers.append("UNEXPECTED_NAVIGATION")
                status = "blocked"
                break
        if not added and actual_url == allowed_url and not risky and not retry_pending:
            # 单步无新增不等于整页无进展：继续尝试其他未执行候选，预算负责收敛。
            status = "no_progress"
            continue
        status = "completed"
    paths = []
    previous = "initial"
    reachable = [step for step in steps if step.get("status") == "succeeded"]
    for index, step in enumerate(reachable, 1):
        target = f"step-{index}"
        paths.append({
            "from": previous,
            "to": target,
            "action": {
                key: step[key]
                for key in ("kind", "selector", "text", "category", "action_id")
            },
        })
        previous = target
    return {
        "status": status,
        "blockers": blockers,
        "dialogs": dialogs,
        "steps": [
            {
                key: step[key]
                for key in (
                    "kind", "selector", "text", "status", "category", "action_id",
                    "target_url", "error", "added",
                )
            }
            for step in steps
        ],
        "paths": paths,
        "hover_count": hover_count,
        "click_count": click_count,
        "final_url": allowed_url,
    }


def extract_url(text: str) -> str | None:
    """从自然语言目标里提取首个 http(s) URL；没有就返回 None（不猜起始页）。"""
    match = _URL_RE.search(text or "")
    return match.group(0) if match else None


def probe_page(
    url: str,
    *,
    client: Any,
    timeout_seconds: float = 15.0,
    explore: bool = False,
    on_step: Any = None,
    policy: ProbePolicy | None = None,
    action_runner: Any = None,
    on_lifecycle: Any = None,
) -> dict[str, Any]:
    """按 ProbePolicy 探页；guided 风险动作必须经 action_runner 逐项授权。"""
    current_policy = policy or ProbePolicy()

    def lifecycle(stage: str, status: str = "succeeded") -> None:
        if on_lifecycle is not None:
            on_lifecycle({"stage": stage, "status": status})

    tab_id: int | None = None
    try:
        created = client.submit(
            "tabs.create", {"url": "about:blank", "active": True},
            timeout_seconds=timeout_seconds,
        )
        tab_id = int(created["tabId"])
        lifecycle("created")
        client.submit(
            "tabs.navigate",
            {"tabId": tab_id, "url": url, "timeoutMs": int(timeout_seconds * 1000)},
            timeout_seconds=timeout_seconds,
        )
        lifecycle("navigated")
        facts = _wait_for_facts(client, tab_id, timeout_seconds)
        interactive = facts.get("interactive")
        exploration = None
        if explore:
            if current_policy.interaction_level == "read_only":
                exploration = {
                    "status": "read_only",
                    "blockers": [],
                    "dialogs": [],
                    "steps": [],
                    "paths": [],
                    "hover_count": 0,
                    "click_count": 0,
                    "final_url": url,
                }
            else:
                exploration = _explore_page(
                    client,
                    tab_id,
                    url,
                    timeout_seconds,
                    on_step,
                    interactive if isinstance(interactive, list) else [],
                    current_policy,
                    action_runner,
                )
        if explore and not facts.get("title") and not interactive:
            # 初次空观察不能覆盖后续已加载页面的事实，结束前再读一次。
            facts = _eval_facts(client, tab_id, timeout_seconds)
            interactive = facts.get("interactive")
        return {
            "ok": True,
            "url": url,
            "title": str(facts.get("title") or ""),
            "interactive": interactive if isinstance(interactive, list) else [],
            "exploration": exploration,
        }
    except Exception as exc:  # noqa: BLE001 - 探页失败按错误码降级，不影响主生成链
        code = getattr(exc, "code", None)
        return {"ok": False, "url": url, "error": str(code or type(exc).__name__)}
    finally:
        if tab_id is not None:
            try:
                client.submit("tabs.close", {"tabId": tab_id}, timeout_seconds=5.0)
                lifecycle("closed")
            except Exception:  # noqa: BLE001 - 清理失败不覆盖探页结论
                pass
