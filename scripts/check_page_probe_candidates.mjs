// 探页候选脚本真跑：可见性过滤 + 唯一 CSS，不把不可定位控件冒充候选。
import fs from 'node:fs'
import vm from 'node:vm'
import path from 'node:path'

const ROOT = path.resolve(import.meta.dirname, '..')
const source = fs.readFileSync(path.join(ROOT, 'src/rpa_core/ai_assist/page_probe.py'), 'utf8')
const match = source.match(/_INTERACTIVE_SCRIPT = """([\s\S]*?)"""/)
if (!match) throw new Error('找不到探页脚本')

class El {
  constructor(tag, attrs = {}, visible = true) {
    this.tagName = tag.toUpperCase()
    this.attrs = attrs
    this.id = attrs.id || ''
    this.innerText = attrs.innerText || ''
    this.value = attrs.value || ''
    this.visible = visible
    this.parentNode = null
    this.parentElement = null
    this.children = []
  }
  getAttribute(name) { return this.attrs[name] ?? null }
  getBoundingClientRect() {
    return this.visible ? { width: 20, height: 20 } : { width: 0, height: 0 }
  }
}
function link(parent, children) {
  parent.children = children
  for (const child of children) {
    child.parentNode = parent
    child.parentElement = parent
  }
}
function signature(el) {
  const parts = []
  let node = el
  while (node) {
    const tag = node.tagName.toLowerCase()
    const siblings = node.parentNode
      ? node.parentNode.children.filter((item) => item.tagName === node.tagName)
      : [node]
    parts.unshift(`${tag}:nth-of-type(${siblings.indexOf(node) + 1})`)
    node = node.parentElement
  }
  return parts.join(' > ')
}
const html = new El('html')
const body = new El('body')
link(html, [body])
const search = new El('input', { id: 'stock-search', placeholder: '搜索股票' })
const hidden = new El('button', { id: 'hidden-button', innerText: '隐藏' }, false)
const query = new El('button', { 'aria-label': '查询', innerText: '查询' })
const removeA = new El('button', { 'aria-label': '删除', innerText: '删除' })
const removeB = new El('button', { 'aria-label': '删除', innerText: '删除' })
link(body, [search, hidden, query, removeA, removeB])
const all = [search, hidden, query, removeA, removeB]
const documentShim = {
  title: '示例页',
  documentElement: html,
  querySelectorAll(selector) {
    if (selector.includes(',')) return all
    if (selector.startsWith('#')) return all.filter((el) => el.id === selector.slice(1))
    const attr = selector.match(/^(\w+)\[([\w-]+)="([\s\S]*)"\]$/)
    if (attr) {
      return all.filter((el) => el.tagName.toLowerCase() === attr[1]
        && el.getAttribute(attr[2]) === attr[3])
    }
    return all.filter((el) => signature(el) === selector)
  },
}
const result = vm.runInNewContext(`(function () {\n${match[1]}\n})()`, {
  document: documentShim,
  CSS: { escape: (value) => value },
  location: { href: 'https://demo.test/list' },
})
if (result.interactive.length !== 4) {
  throw new Error(`隐藏控件进入候选：${JSON.stringify(result.interactive)}`)
}
if (result.interactive[0].css !== '#stock-search') throw new Error('稳定 ID 没有成为唯一 CSS')
if (result.interactive[1].css !== 'button[aria-label="查询"]') throw new Error('语义属性没有成为唯一 CSS')
if (!result.interactive[2].css.includes(':nth-of-type(')
  || !result.interactive[3].css.includes(':nth-of-type(')) {
  throw new Error('重复属性没有回退 nth-of-type')
}
for (const row of result.interactive) {
  if (!row.css || row.verifyCount === 0) throw new Error(`候选缺唯一性信息：${JSON.stringify(row)}`)
}
console.log('check_page_probe_candidates: 3/3 通过（隐藏过滤、稳定/语义 CSS、nth 回退）')
