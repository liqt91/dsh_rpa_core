"""APA-S6A：完整 DOM 快照、签名游标、覆盖目录与 SQLite 证据存储。"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from .agent import AgentError
from .explore_contracts import (
    CoverageDirectory,
    DomNode,
    DomSnapshot,
    LayoutWarning,
    Rect,
    ResultGroup,
    ResultItem,
    SnapshotPage,
)

DOM_SNAPSHOT_SCRIPT = r"""
const rows = [];
const seen = new Map();
const attrValue = (value) => String(value).replace(/\\/g, '\\\\').replace(/"/g, '\\"')
  .replace(/\n/g, '\\n').replace(/\r/g, '\\r').replace(/\t/g, '\\t');
const count = (css) => {
  try { return document.querySelectorAll(css).length; } catch { return 0; }
};
const uniqueCss = (el) => {
  if (el.id) {
    const css = '#' + CSS.escape(el.id);
    if (count(css) === 1) return css;
  }
  for (const name of ['name', 'placeholder', 'aria-label', 'title', 'data-e2e', 'data-key']) {
    const value = el.getAttribute(name);
    if (!value) continue;
    const css = el.tagName.toLowerCase() + '[' + name + '=\"' + attrValue(value) + '\"]';
    if (count(css) === 1) return css;
  }
  const first = el.getAttribute('data-index1'), second = el.getAttribute('data-index2');
  if (first !== null && second !== null) {
    const css = el.tagName.toLowerCase() + '[data-index1=\"' + attrValue(first)
      + '\"][data-index2=\"' + attrValue(second) + '\"]';
    if (count(css) === 1) return css;
  }
  const parts = [];
  let node = el;
  while (node && node.tagName) {
    const siblings = node.parentNode
      ? Array.from(node.parentNode.children)
        .filter((item) => item.tagName === node.tagName) : [node];
    parts.unshift(
      node.tagName.toLowerCase() + ':nth-of-type(' + (siblings.indexOf(node) + 1) + ')',
    );
    const css = parts.join(' > ');
    if (count(css) === 1) return css;
    node = node.parentElement;
  }
  return '';
};
const textOf = (el) => {
  const direct = Array.from(el.childNodes).filter((node) => node.nodeType === Node.TEXT_NODE)
    .map((node) => node.textContent || '').join(' ').trim();
  const fallback = el.children.length === 0 ? (el.innerText || el.textContent || '') : '';
  return String(direct || el.value || el.getAttribute('aria-label')
    || el.getAttribute('placeholder') || el.getAttribute('title') || fallback || '')
    .trim().replace(/\s+/g, ' ').slice(0, 500);
};
const categoryOf = (el, text) => {
  const tag = el.tagName.toLowerCase(), type = String(el.type || '').toLowerCase();
  const href = el.href || el.getAttribute('href') || '', short = text.length <= 40;
  if (type === 'password') return 'login';
  if (short && /验证码|captcha/i.test(text)) return 'captcha';
  if (short && /登录|注册|sign in|log in/i.test(text)) return 'login';
  if (short && /下载|导出|download|export/i.test(text)) return 'download';
  if (short && /删除|清空|delete|remove/i.test(text)) return 'delete';
  if (short && /支付|购买|付款|pay|buy/i.test(text)) return 'payment';
  if (short && /关注|点赞|收藏|分享|follow|like/i.test(text)) return 'follow';
  if (short && /买入|卖出|交易|trade/i.test(text)) return 'trade';
  if (tag === 'a' && href) return 'navigate';
  if (type === 'submit' || (short && /搜索|search/i.test(text))) return 'form_submit';
  return 'safe';
};
const walk = (root, fallbackParent = null) => {
  for (const el of root.querySelectorAll('*')) {
    const rect = el.getBoundingClientRect(), style = getComputedStyle(el);
    if (!rect.width || !rect.height || style.display === 'none'
      || style.visibility === 'hidden' || style.visibility === 'collapse') continue;
    const text = textOf(el), role = el.getAttribute('role') || '', tag = el.tagName.toLowerCase();
    const interactive = ['a', 'button', 'input', 'textarea', 'select', 'summary'].includes(tag)
      || role || el.hasAttribute('onclick') || el.tabIndex >= 0;
    const positioned = ['fixed', 'sticky'].includes(style.position)
      && rect.width >= 100 && rect.height >= 80;
    if (!interactive && !text && !positioned) {
      if (el.shadowRoot) walk(el.shadowRoot, seen.get(el) || fallbackParent);
      continue;
    }
    let parent = fallbackParent;
    for (let node = el.parentElement; node; node = node.parentElement) {
      if (seen.has(node)) { parent = seen.get(node); break; }
    }
    const id = 'n' + rows.length;
    seen.set(el, id);
    const selector = uniqueCss(el);
    const actionTarget = el.closest(
      'button,a,[role="button"],[role="tab"],[role="link"],li,[onclick],[tabindex]',
    );
    rows.push({
      node_id: id, parent_id: parent, tag, role, text,
      frame_id: '0', frame_url: location.href,
      element_id: String(el.id || ''), input_type: String(el.type || ''),
      placeholder: el.getAttribute('placeholder') || '',
      selector, action_selector: actionTarget ? uniqueCss(actionTarget) : selector,
      action_tag: actionTarget ? actionTarget.tagName.toLowerCase() : tag,
      target_url: el.href || '', category: categoryOf(el, text),
      disabled: Boolean(el.disabled) || el.getAttribute('aria-disabled') === 'true',
      class_name: String(el.getAttribute('class') || '').slice(0, 240),
      aria_selected: el.getAttribute('aria-selected'),
      selected: false, selection_evidence: [],
      position: style.position, z_index: style.zIndex,
      group_id: '', group_text: '', executable: Boolean(selector),
      rect: {
        x: Math.round(rect.x), y: Math.round(rect.y),
        width: Math.round(rect.width), height: Math.round(rect.height),
      },
      in_viewport: rect.bottom > 0 && rect.right > 0
        && rect.top < innerHeight && rect.left < innerWidth,
    });
    if (el.shadowRoot) walk(el.shadowRoot, id);
  }
};
walk(document);
const rowById = new Map(rows.map((row) => [row.node_id, row]));
const groupIds = new Map();
let groupSerial = 0;
for (const [el, id] of seen.entries()) {
  const row = rowById.get(id);
  if (!row) continue;
  const nearest = el.closest('li,article,[role="article"],[role="listitem"]');
  let group = nearest;
  while (group && !group.querySelector('a[href]')) {
    group = group.parentElement
      ? group.parentElement.closest('li,article,[role="article"],[role="listitem"]') : null;
  }
  group ||= nearest;
  if (el.children.length === 0) {
    const classes = new Set(String(el.getAttribute('class') || '').split(/\s+/).filter(Boolean));
    const siblingClasses = new Set();
    for (const sibling of Array.from(el.parentElement?.children || [])) {
      if (sibling === el) continue;
      for (const name of String(sibling.getAttribute('class') || '').split(/\s+/).filter(Boolean)) {
        siblingClasses.add(name);
      }
    }
    const extra = [...classes].filter((name) => !siblingClasses.has(name));
    const aria = el.getAttribute('aria-selected') === 'true'
      || el.getAttribute('aria-checked') === 'true' || Boolean(el.getAttribute('aria-current'));
    row.selected = Boolean(aria || extra.length);
    row.selection_evidence = extra;
  }
  if (group) {
    if (!groupIds.has(group)) groupIds.set(group, 'g' + groupSerial++);
    row.group_id = groupIds.get(group);
    row.group_text = String(group.innerText || group.textContent || '')
      .trim().replace(/\s+/g, ' ').slice(0, 4000);
  }
  row.clipped_by = [];
  const elementRect = el.getBoundingClientRect();
  for (let p = el.parentElement; p; p = p.parentElement) {
    const style = getComputedStyle(p);
    if (!/hidden|clip/.test(style.overflow + style.overflowX + style.overflowY)) continue;
    const pr = p.getBoundingClientRect();
    if (elementRect.left < pr.left || elementRect.right > pr.right
      || elementRect.top < pr.top || elementRect.bottom > pr.bottom) {
      row.clipped_by.push(seen.get(p) || '');
    }
  }
  if (!row.in_viewport) {
    row.occluded = null; row.covering_node_id = ''; row.coverage_ratio = null;
    continue;
  }
  const left = Math.max(0, row.rect.x);
  const right = Math.min(innerWidth, row.rect.x + row.rect.width);
  const top = Math.max(0, row.rect.y);
  const bottom = Math.min(innerHeight, row.rect.y + row.rect.height);
  let samples = 0, hits = 0, covering = '';
  for (const px of [0.05, 0.25, 0.5, 0.75, 0.95]) {
    for (const py of [0.2, 0.5, 0.8]) {
      const x = Math.max(0, Math.min(innerWidth - 1, left + (right - left) * px));
      const y = Math.max(0, Math.min(innerHeight - 1, top + (bottom - top) * py));
      const topEl = document.elementFromPoint(x, y);
      samples += 1;
      if (topEl && (topEl === el || el.contains(topEl) || topEl.contains(el))) {
        hits += 1; continue;
      }
      covering ||= seen.get(topEl) || '';
    }
  }
  row.hit_samples = hits;
  row.coverage_ratio = samples ? Number((hits / samples).toFixed(3)) : 0;
  row.occluded = hits < samples;
  row.covering_node_id = covering;
}
const bodyText = String(document.body?.innerText || '');
const visible = (el) => {
  const r = el.getBoundingClientRect(), s = getComputedStyle(el);
  return r.width > 0 && r.height > 0 && s.display !== 'none'
    && s.visibility !== 'hidden' && s.visibility !== 'collapse';
};
const captchaNodes = Array.from(document.querySelectorAll(
  'iframe[src*="captcha" i],input[name*="captcha" i],[class*="captcha" i],[id*="captcha" i]',
)).filter(visible);
const captcha = captchaNodes.length > 0
  || /滑动.{0,12}验证|完成.{0,8}安全验证|人机验证|captcha/i.test(bodyText);
const passwordVisible = Array.from(document.querySelectorAll('input[type="password"]'))
  .some(visible);
const loginDialog = Array.from(document.querySelectorAll(
  '[role="dialog"],dialog,[aria-modal="true"],form',
))
  .filter(visible).some((el) => /登录|扫码|手机号|密码/i.test(el.innerText || ''));
const login_required = passwordVisible || loginDialog || /login|signin/i.test(location.pathname);
const unknown_challenge = !captcha && !login_required && captchaNodes.length === 0
  && Array.from(document.querySelectorAll('iframe')).filter(visible)
    .some((el) => /nocaptcha|challenge/i.test(el.id + ' ' + el.getAttribute('src')));
const visibleRows = rows.filter((item) => item.in_viewport);
const outside = rows.filter((item) => !item.in_viewport);
return {
  title: document.title, url: location.href, ready_state: document.readyState,
  captcha, login_required, unknown_challenge, body_excerpt: bodyText.slice(0, 300),
  layout: {
    viewport_width: innerWidth, viewport_height: innerHeight, dpr: devicePixelRatio,
    scroll_x: scrollX, scroll_y: scrollY,
  },
  nodes: [...visibleRows, ...outside], node_count: rows.length, truncated: false,
};
"""

_CURSOR_ORDER = "semantic"
_PAGE_SIZE = 200


def _canonical(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _numeric_z_index(node: DomNode) -> int:
    return int(node.z_index) if node.z_index.isdigit() else 0


def _overlap(first: Rect, second: Rect) -> tuple[float, float, Rect]:
    left, top = max(first.x, second.x), max(first.y, second.y)
    right = min(first.x + first.width, second.x + second.width)
    bottom = min(first.y + first.height, second.y + second.height)
    width, height = max(0.0, right - left), max(0.0, bottom - top)
    return width, height, Rect(x=left, y=top, width=width, height=height)


def layout_overlap_warnings(snapshot: DomSnapshot) -> list[LayoutWarning]:
    rows = snapshot.nodes
    positioned = [
        node
        for node in rows
        if node.in_viewport
        and node.position in {"fixed", "sticky"}
        and _numeric_z_index(node) > 0
        and node.rect.width >= 100
        and node.rect.height >= 80
    ]
    parents = {node.node_id: node.parent_id or "" for node in rows}

    def above_descendant(node_id: str, above_id: str) -> bool:
        visited: set[str] = set()
        while node_id and node_id not in visited:
            if node_id == above_id:
                return True
            visited.add(node_id)
            node_id = parents.get(node_id, "")
        return False

    warnings: list[LayoutWarning] = []
    for index, first in enumerate(positioned):
        for second in positioned[index + 1 :]:
            width, height, overlap = _overlap(first.rect, second.rect)
            if not width or not height:
                continue
            smaller = min(
                first.rect.width * first.rect.height, second.rect.width * second.rect.height
            )
            ratio = width * height / smaller if smaller else 0
            if not 0.02 <= ratio <= 0.95:
                continue
            above, below = (
                (first, second)
                if _numeric_z_index(first) >= _numeric_z_index(second)
                else (second, first)
            )
            affected = []
            for node in rows:
                if not node.in_viewport or above_descendant(node.node_id, above.node_id):
                    continue
                hit_w, hit_h, _ = _overlap(node.rect, overlap)
                if hit_w and hit_h:
                    affected.append(node.node_id)
            warnings.append(
                LayoutWarning(
                    kind="POSITIONED_REGION_OVERLAP",
                    above_node_id=above.node_id,
                    below_node_id=below.node_id,
                    overlap=overlap,
                    overlap_ratio=round(ratio, 3),
                    affected_node_ids=affected[:30],
                )
            )
    return sorted(warnings, key=lambda item: item.overlap_ratio, reverse=True)[:20]


def result_groups(snapshot: DomSnapshot, *, limit: int = 20) -> list[ResultGroup]:
    grouped: dict[str, dict[str, Any]] = {}
    for node in snapshot.nodes:
        if not node.group_id:
            continue
        entry = grouped.setdefault(node.group_id, {"text": "", "links": [], "ids": []})
        if len(node.group_text) > len(entry["text"]):
            entry["text"] = " ".join(node.group_text.split())[:4000]
        if node.target_url and node.target_url not in entry["links"]:
            entry["links"].append(node.target_url)
        entry["ids"].append(node.node_id)
    results = []
    for group_id, entry in grouped.items():
        if not entry["text"] or not entry["links"]:
            continue
        link_ids = [
            node.node_id for node in snapshot.nodes if node.group_id == group_id and node.target_url
        ]
        results.append(
            ResultGroup(
                group_id=group_id,
                text=entry["text"],
                links=entry["links"][:5],
                evidence_node_ids=list(dict.fromkeys(link_ids + entry["ids"]))[:8],
            )
        )
    return results[:limit]


def validate_result_group(snapshot: DomSnapshot, item: ResultItem, *, require_link: bool) -> str:
    nodes = {node.node_id: node for node in snapshot.nodes}
    evidence = []
    for node_id in item.evidence_node_ids:
        if node_id not in nodes:
            raise AgentError("INVALID_RESULT_EVIDENCE")
        evidence.append(nodes[node_id])
    group_ids = {node.group_id for node in evidence}
    if len(group_ids) != 1 or not next(iter(group_ids)):
        raise AgentError("RESULT_GROUP_MISMATCH")
    group_id = next(iter(group_ids))
    group_text = "".join(evidence[0].group_text.split())
    for value in (item.title, item.text):
        compact = "".join(value.split())
        if compact and compact not in group_text:
            raise AgentError("RESULT_CONTENT_NOT_IN_GROUP")
    if require_link:
        links = {
            node.target_url.rstrip("/")
            for node in snapshot.nodes
            if node.group_id == group_id and node.target_url
        }
        if item.url.rstrip("/") not in links:
            raise AgentError("RESULT_LINK_NOT_IN_GROUP")
    return group_id


def covered_evidence_nodes(snapshot: DomSnapshot, evidence_ids: set[str]) -> list[str]:
    return sorted(
        node.node_id
        for node in snapshot.nodes
        if node.node_id in evidence_ids
        and node.in_viewport
        and (node.occluded is True or any(item for item in node.clipped_by if item))
    )


class SnapshotStore:
    def __init__(self, path: Path):
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connection() as connection:
            connection.execute("PRAGMA journal_mode=WAL")
            connection.execute("""
                CREATE TABLE IF NOT EXISTS apa_snapshot (
                    snapshot_id TEXT PRIMARY KEY,
                    thread_id TEXT NOT NULL,
                    url TEXT NOT NULL,
                    snapshot_json TEXT NOT NULL,
                    snapshot_hash TEXT NOT NULL,
                    created_at REAL NOT NULL
                )
            """)

    @contextmanager
    def _connection(self):
        connection = sqlite3.connect(self.path, timeout=5)
        connection.row_factory = sqlite3.Row
        try:
            connection.execute("PRAGMA synchronous=FULL")
            yield connection
            connection.commit()
        finally:
            connection.close()

    @staticmethod
    def _validate(snapshot: DomSnapshot) -> DomSnapshot:
        if snapshot.page_error_status is None:
            snapshot = snapshot.model_copy(
                update={"page_error_status": page_error_status(snapshot)}
            )
        if snapshot.truncated:
            raise AgentError("SNAPSHOT_COVERAGE_INCOMPLETE")
        if snapshot.node_count != len(snapshot.nodes):
            raise AgentError("SNAPSHOT_NODE_COUNT_MISMATCH")
        ids = [node.node_id for node in snapshot.nodes]
        if len(ids) != len(set(ids)):
            raise AgentError("DUPLICATE_NODE_ID")
        if not snapshot.layout_warnings:
            snapshot = snapshot.model_copy(
                update={"layout_warnings": layout_overlap_warnings(snapshot)}
            )
        return snapshot

    def put(self, snapshot: DomSnapshot, *, thread_id: str) -> DomSnapshot:
        snapshot = self._validate(snapshot)
        payload = snapshot.model_dump(mode="json", exclude={"snapshot_id"})
        digest = hashlib.sha256(_canonical(payload).encode("utf-8")).hexdigest()
        snapshot = snapshot.model_copy(update={"snapshot_id": f"snap-{digest[:24]}"})
        with self._connection() as connection:
            connection.execute(
                "INSERT OR REPLACE INTO apa_snapshot VALUES (?, ?, ?, ?, ?, ?)",
                (
                    snapshot.snapshot_id,
                    thread_id,
                    snapshot.url,
                    snapshot.model_dump_json(),
                    digest,
                    time.time(),
                ),
            )
        return snapshot

    def get(self, snapshot_id: str) -> DomSnapshot:
        with self._connection() as connection:
            row = connection.execute(
                "SELECT snapshot_json FROM apa_snapshot WHERE snapshot_id = ?",
                (snapshot_id,),
            ).fetchone()
        if row is None:
            raise AgentError("SNAPSHOT_NOT_FOUND")
        return self._validate(DomSnapshot.model_validate_json(row["snapshot_json"]))

    @staticmethod
    def _cursor(snapshot_id: str, offset: int) -> str:
        digest = hashlib.sha256(f"{snapshot_id}:{offset}:{_CURSOR_ORDER}".encode()).hexdigest()[:16]
        return f"dom:{offset}:{digest}"

    @staticmethod
    def _offset(snapshot_id: str, cursor: str) -> int:
        if not cursor:
            return 0
        parts = cursor.split(":")
        if len(parts) != 3 or parts[0] != "dom" or not parts[1].isdigit():
            raise AgentError("INVALID_CURSOR")
        offset = int(parts[1])
        if cursor != SnapshotStore._cursor(snapshot_id, offset):
            raise AgentError("INVALID_CURSOR")
        return offset

    def page(self, snapshot_id: str, cursor: str = "") -> SnapshotPage:
        snapshot = self.get(snapshot_id)
        offset = self._offset(snapshot_id, cursor)
        if offset > len(snapshot.nodes):
            raise AgentError("INVALID_CURSOR")
        nodes = snapshot.nodes[offset : offset + _PAGE_SIZE]
        following = offset + len(nodes)
        remaining = [node.node_id for node in snapshot.nodes[following:]]
        has_more = bool(remaining)
        next_cursor = self._cursor(snapshot_id, following) if has_more else ""
        covered_regions = sorted({node.frame_id for node in nodes})
        coverage = CoverageDirectory(
            total_nodes=len(snapshot.nodes),
            observed_node_ids=[node.node_id for node in nodes],
            remaining_node_ids=remaining,
            covered_regions=covered_regions,
            uncaptured_regions=[region.region_id for region in snapshot.uncaptured_regions],
            has_more=has_more,
            complete=not has_more and not snapshot.uncaptured_regions,
        )
        return SnapshotPage(
            snapshot_id=snapshot_id,
            nodes=nodes,
            next_cursor=next_cursor,
            has_more=has_more,
            coverage=coverage,
        )

    def coverage(self, snapshot_id: str, cursors: list[str]) -> CoverageDirectory:
        snapshot = self.get(snapshot_id)
        observed: list[str] = []
        for cursor in cursors:
            page = self.page(snapshot_id, cursor)
            page_ids = [node.node_id for node in page.nodes]
            if observed and set(observed).intersection(page_ids):
                raise AgentError("CROSS_PAGE_DUPLICATE_NODE")
            observed.extend(page_ids)
        known = {node.node_id for node in snapshot.nodes}
        if set(observed) - known:
            raise AgentError("INVALID_CURSOR")
        remaining = [node.node_id for node in snapshot.nodes if node.node_id not in set(observed)]
        covered_regions = sorted(
            {node.frame_id for node in snapshot.nodes if node.node_id in set(observed)}
        )
        return CoverageDirectory(
            total_nodes=len(snapshot.nodes),
            observed_node_ids=observed,
            remaining_node_ids=remaining,
            covered_regions=covered_regions,
            uncaptured_regions=[region.region_id for region in snapshot.uncaptured_regions],
            has_more=bool(remaining),
            complete=not remaining and not snapshot.uncaptured_regions,
        )


def page_error_status(snapshot: DomSnapshot) -> int | None:
    title_match = re.search(r"(?:^|\s)(403|412|429|5\d\d)(?:\s|$)", snapshot.title)
    body_match = re.match(r"(403|412|429|5\d\d)(?:\s|$)", snapshot.body_excerpt.lstrip())
    match = title_match or body_match
    return int(match.group(1)) if match else None
