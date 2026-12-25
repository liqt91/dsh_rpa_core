"""只读诊断抖音结果页的布局、焦点、裁切与遮挡；不点击、不输入。"""
from __future__ import annotations

import base64
import json
from pathlib import Path

from rpa_core.extension_exec import ExtensionExecClient

ROOT = Path(__file__).resolve().parents[2]
TAB_ID = 934001630
SCRIPT = r"""
const wanted = [
  '财务共享中心', 'coze', '财务自动化工具', '影刀rpa收费价目表',
  '影刀rpa为什么突然火了', 'rpa是什么意思', 'rpa指令大全',
  '不要让Ai自动化上架', '电商自动化之RPA', '能用 Excel 解决的',
];
const visible = (el) => {
  const r = el.getBoundingClientRect();
  const s = getComputedStyle(el);
  return r.width > 0 && r.height > 0 && s.display !== 'none'
    && s.visibility !== 'hidden' && s.visibility !== 'collapse';
};
const describe = (el) => {
  const r = el.getBoundingClientRect();
  const s = getComputedStyle(el);
  const cx = Math.max(0, Math.min(innerWidth - 1, r.x + r.width / 2));
  const cy = Math.max(0, Math.min(innerHeight - 1, r.y + r.height / 2));
  const top = document.elementFromPoint(cx, cy);
  return {
    tag: el.tagName.toLowerCase(), id: el.id || '',
    class: String(el.className || '').slice(0, 240),
    text: String(el.innerText || el.textContent || '').trim().replace(/\s+/g, ' ').slice(0, 300),
    rect: {x:r.x,y:r.y,width:r.width,height:r.height},
    position: s.position, zIndex: s.zIndex, transform: s.transform,
    overflow: s.overflow, overflowX: s.overflowX, overflowY: s.overflowY,
    fontSize: s.fontSize, lineHeight: s.lineHeight,
    padding: s.padding, margin: s.margin,
    clientWidth: el.clientWidth, scrollWidth: el.scrollWidth,
    clientHeight: el.clientHeight, scrollHeight: el.scrollHeight,
    topAtCenter: top ? `${top.tagName}.${String(top.className || '').slice(0,100)}` : '',
    topContains: top ? (el.contains(top) || top.contains(el)) : false,
  };
};
const matches = [];
for (const el of document.querySelectorAll('body *')) {
  if (!visible(el)) continue;
  const text = String(el.innerText || el.textContent || '').trim();
  if (!wanted.some((item) => text.includes(item))) continue;
  if (el.children.length && !['A','LI'].includes(el.tagName)) continue;
  const clipping = [];
  for (let p = el.parentElement; p; p = p.parentElement) {
    const s = getComputedStyle(p);
    if (!/hidden|clip|auto|scroll/.test(s.overflow + s.overflowX + s.overflowY)) continue;
    const r = el.getBoundingClientRect();
    const pr = p.getBoundingClientRect();
    const clipped = r.left < pr.left || r.right > pr.right || r.top < pr.top || r.bottom > pr.bottom;
    if (clipped || p.scrollWidth > p.clientWidth || p.scrollHeight > p.clientHeight) {
      clipping.push({...describe(p), clipped});
    }
  }
  matches.push({...describe(el), clipping: clipping.slice(0,4)});
  if (matches.length >= 60) break;
}
const active = document.activeElement;
const highLayers = Array.from(document.querySelectorAll('body *')).filter((el) => {
  if (!visible(el)) return false;
  const s = getComputedStyle(el);
  const r = el.getBoundingClientRect();
  return ['fixed','absolute','sticky'].includes(s.position) && r.width > 100 && r.height > 80
    && Number(s.zIndex || 0) > 0;
}).slice(0,40).map(describe);
return {
  url: location.href, title: document.title,
  viewport: {width:innerWidth,height:innerHeight,dpr:devicePixelRatio,scrollX,scrollY},
  activeElement: active ? describe(active) : null,
  matches, highLayers,
};
"""

client = ExtensionExecClient()
result = client.submit(
    "page.eval", {"tabId": TAB_ID, "script": SCRIPT}, timeout_seconds=30,
).get("result") or {}
out = ROOT / "_sandbox" / "douyin-layout-diagnostic.json"
out.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
print(json.dumps({
    "url": result.get("url"), "viewport": result.get("viewport"),
    "activeElement": result.get("activeElement"),
    "matches": result.get("matches"), "highLayers": result.get("highLayers"),
}, ensure_ascii=False, indent=2))
try:
    shot = client.submit(
        "screenshot", {"tabId": TAB_ID, "area": "viewport", "format": "png"},
        timeout_seconds=20,
    )
    data_url = str(shot.get("dataUrl") or "")
    if data_url.startswith("data:image/png;base64,"):
        target = ROOT / "_sandbox" / "douyin-layout-current.png"
        target.write_bytes(base64.b64decode(data_url.split(",", 1)[1]))
        print(f"SCREENSHOT {target}")
except Exception as exc:
    print(f"SCREENSHOT_ERROR {type(exc).__name__}: {exc}")
