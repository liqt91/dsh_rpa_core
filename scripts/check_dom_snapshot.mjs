// APA-S6A：Node 真跑完整 DOM 快照；不依赖浏览器或第三方 DOM 包。
import fs from 'node:fs'
import vm from 'node:vm'
import path from 'node:path'

const ROOT = path.resolve(import.meta.dirname, '..')
const source = fs.readFileSync(path.join(ROOT, 'src/rpa_core/ai_assist/dom_snapshot.py'), 'utf8')
const match = source.match(/DOM_SNAPSHOT_SCRIPT = r"""([\s\S]*?)"""/)
if (!match) throw new Error('找不到 DOM_SNAPSHOT_SCRIPT')

class El {
  constructor(tag, attrs = {}, text = '', rect = null) {
    this.tagName = tag.toUpperCase()
    this.attrs = { ...attrs }
    this.id = attrs.id || ''
    this.innerText = text
    this.textContent = text
    this.children = []
    this.childNodes = text ? [{ nodeType: 3, textContent: text }] : []
    this.parentElement = null
    this.parentNode = null
    this.shadowRoot = null
    this.tabIndex = attrs.tabIndex ?? -1
    this.type = attrs.type || ''
    this.value = attrs.value || ''
    this.href = attrs.href || ''
    this.disabled = Boolean(attrs.disabled)
    this.rect = rect || { x: 0, y: 0, width: 20, height: 20 }
  }
  append(...nodes) {
    for (const node of nodes) {
      node.parentElement = this
      node.parentNode = this
      this.children.push(node)
    }
  }
  getAttribute(name) {
    if (name === 'class') return this.attrs.class ?? null
    if (name === 'role') return this.attrs.role ?? null
    return this.attrs[name] ?? null
  }
  hasAttribute(name) { return this.attrs[name] !== undefined }
  getBoundingClientRect() {
    const { x, y, width, height } = this.rect
    return {
      x, y, width, height, left: x, top: y,
      right: x + width, bottom: y + height,
    }
  }
  contains(other) {
    if (this === other) return true
    return this.children.some((child) => child.contains(other))
  }
  querySelectorAll(selector) {
    const out = []
    const walk = (node) => {
      for (const child of node.children) {
        if (selector === '*' || matchesSimple(child, selector)) out.push(child)
        walk(child)
      }
    }
    walk(this)
    return out
  }
  querySelector(selector) { return this.querySelectorAll(selector)[0] || null }
  closest(selector) {
    let node = this
    while (node) {
      if (selector.includes('li,article')) {
        if (['LI', 'ARTICLE'].includes(node.tagName) || ['article', 'listitem'].includes(node.getAttribute('role'))) return node
      } else if (selector.includes('button,a,[role')) {
        if (['BUTTON', 'A', 'SUMMARY', 'LI'].includes(node.tagName)
          || node.getAttribute('role') || node.hasAttribute('onclick') || node.tabIndex >= 0) return node
      } else if (matchesSimple(node, selector)) return node
      node = node.parentElement
    }
    return null
  }
}

function matchesSimple(el, selector) {
  if (selector === 'a[href]') return el.tagName === 'A' && Boolean(el.href)
  if (selector === 'input[type="password"]') return el.tagName === 'INPUT' && el.type === 'password'
  if (selector === 'iframe') return el.tagName === 'IFRAME'
  const attr = selector.match(/^(\w+)\[([\w-]+)=\"([\s\S]*)\"\](?:\[([\w-]+)=\"([\s\S]*)\"\])?$/)
  if (attr) {
    const expected = (value) => String(value).replace(/\\/g, '\\\\').replace(/"/g, '\\"')
      .replace(/\n/g, '\\n').replace(/\r/g, '\\r').replace(/\t/g, '\\t')
    return el.tagName.toLowerCase() === attr[1]
      && expected(el.getAttribute(attr[2]) ?? '') === attr[3]
      && (!attr[4] || expected(el.getAttribute(attr[4]) ?? '') === attr[5])
  }
  return false
}

const all = []
function add(tag, attrs = {}, text = '', rect = null, parent = null) {
  const el = new El(tag, attrs, text, rect)
  all.push(el)
  if (parent) parent.append(el)
  return el
}
const body = add('body', {}, '示例页')
body.rect = { x: 0, y: 0, width: 1600, height: 900 }
const search = add('input', { id: 'search', type: 'submit', value: '搜索' }, '', { x: 10, y: 10, width: 100, height: 30 }, body)
const plain = add('div', { id: 'plain', role: 'tab' }, '日K', { x: 130, y: 10, width: 60, height: 30 }, body)
const attr = add('div', { title: '第一行\n第二行' }, '', { x: 210, y: 10, width: 100, height: 30 }, body)
const bad = add('div', { title: '非法[css' }, '非法属性', { x: 330, y: 10, width: 100, height: 30 }, body)
const list = add('li', {}, '', { x: 10, y: 100, width: 250, height: 280 }, body)
list.innerText = '标题 摘要'
const link = add('a', { id: 'card-link', href: 'https://demo.test/video/123' }, '', list.rect, list)
const title = add('div', { id: 'card-title' }, '标题 摘要', { x: 20, y: 180, width: 200, height: 40 }, link)
for (let index = 0; index < 640; index += 1) {
  add('span', { id: `filler-${index}` }, `节点${index}`, { x: 500, y: 50 + index, width: 30, height: 20 }, body)
}
const overlay = add('div', { id: 'overlay', class: 'mask' }, '', plain.rect, body)
overlay.attrs.style = 'position:fixed;z-index:200'
add('iframe', { id: 'nocaptcha-container', style: 'display:none' }, '', { x: 0, y: 0, width: 0, height: 0 }, body)
const selectedTab = add('button', { 'aria-selected': 'true' }, '最新发布', { x: 120, y: 400, width: 90, height: 30 }, body)

function cssFor(el) {
  const parts = []
  let node = el
  while (node && node.tagName) {
    const siblings = node.parentNode
      ? node.parentNode.children.filter((item) => item.tagName === node.tagName) : [node]
    parts.unshift(node.tagName.toLowerCase() + ':nth-of-type(' + (siblings.indexOf(node) + 1) + ')')
    node = node.parentElement
  }
  return parts.join(' > ')
}

const documentShim = {
  body,
  documentElement: body,
  title: '示例页',
  readyState: 'complete',
  querySelectorAll(selector) {
    if (selector.includes('非法')) throw new Error('invalid selector')
    if (selector.includes('captcha')) {
      return all.filter((el) => /captcha/i.test(`${el.id} ${el.attrs.name || ''} ${el.attrs.class || ''} ${el.attrs.src || ''}`))
    }
    if (selector.includes('[role="dialog"]')) return []
    if (selector === '*') return all.filter((el) => el !== body)
    if (selector === 'input[type="password"]') return []
    if (selector === 'iframe') return all.filter((el) => el.tagName === 'IFRAME')
    if (selector.startsWith('#')) return all.filter((el) => el.id === selector.slice(1))
    if (selector.includes(':nth-of-type')) return all.filter((el) => cssFor(el) === selector)
    return all.filter((el) => matchesSimple(el, selector))
  },
  elementFromPoint(x, y) {
    if (x >= overlay.rect.x && x <= overlay.rect.x + overlay.rect.width
      && y >= overlay.rect.y && y <= overlay.rect.y + overlay.rect.height) return overlay
    const hits = all.filter((el) => {
      const r = el.getBoundingClientRect()
      return x >= r.left && x <= r.right && y >= r.top && y <= r.bottom
    })
    return hits.at(-1) || body
  },
}
const context = {
  document: documentShim,
  Node: { TEXT_NODE: 3 },
  CSS: { escape: (value) => value },
  location: { href: 'https://demo.test/list', pathname: '/list' },
  innerWidth: 1600,
  innerHeight: 900,
  devicePixelRatio: 1,
  scrollX: 0,
  scrollY: 0,
  getComputedStyle(el) {
    return {
      display: String(el.attrs.style || '').includes('display:none') || el.rect.width === 0 ? 'none' : 'block',
      visibility: 'visible',
      position: el.id === 'overlay' ? 'fixed' : (el.attrs.position || 'static'),
      zIndex: el.id === 'overlay' ? '200' : 'auto',
      overflow: 'visible', overflowX: 'visible', overflowY: 'visible',
    }
  },
}
const result = vm.runInNewContext(`(function () {\n${match[1]}\n})()`, context)
if (result.truncated !== false) throw new Error('完整快照仍被截断')
if (result.node_count !== result.nodes.length || result.node_count < 640) throw new Error('节点数量或覆盖不完整')
if (!result.nodes.some((node) => node.text === '日K' && node.role === 'tab')) throw new Error('普通语义节点缺失')
const attrNode = result.nodes.find((node) => node.text.includes('第一行'))
if (!attrNode.selector.includes('title=')) throw new Error('属性换行没有进入唯一语义定位')
const badNode = result.nodes.find((node) => node.text === '非法属性')
if (!badNode.selector.includes(':nth-of-type')) throw new Error('非法 CSS 没有安全回退')
const linkNode = result.nodes.find((node) => node.element_id === 'card-link')
const titleNode = result.nodes.find((node) => node.element_id === 'card-title')
if (!linkNode.group_id || linkNode.group_id !== titleNode.group_id) throw new Error('共同结果容器分组失败')
if (!titleNode.group_text.includes('标题 摘要')) throw new Error('结果组全文缺失')
const plainNode = result.nodes.find((node) => node.element_id === 'plain')
if (!(plainNode.coverage_ratio < 1) || plainNode.occluded !== true) {
  throw new Error('边缘遮挡没有被多点采样发现')
}
if (result.captcha || result.login_required) throw new Error('普通页面被误判为挑战页')
if (result.layout.viewport_width !== 1600 || result.layout.scroll_y !== 0) throw new Error('布局现场缺失')
if (result.captcha || result.unknown_challenge) throw new Error('隐藏 nocaptcha 被误判为可见挑战')
if (!result.nodes.find((node) => node.node_id && node.text === '最新发布')?.selected) throw new Error('选中态证据缺失')
console.log(`check_dom_snapshot: 11/11 通过（完整节点、语义属性、非法 CSS、共同容器、边缘遮挡、布局、隐藏挑战、选中态） nodes=${result.node_count}`)
