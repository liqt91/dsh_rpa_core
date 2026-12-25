// 有界交互探页规划器真跑：危险控件不得进入点击清单，验证码必须先阻断。
import fs from 'node:fs'
import vm from 'node:vm'
import path from 'node:path'

const ROOT = path.resolve(import.meta.dirname, '..')
const source = fs.readFileSync(path.join(ROOT, 'src/rpa_core/ai_assist/page_probe.py'), 'utf8')
const match = source.match(/_EXPLORATION_SCRIPT = """([\s\S]*?)"""/)
if (!match) throw new Error('找不到交互探页脚本')

class El {
  constructor(tag, attrs = {}, text = '') {
    this.tagName = tag.toUpperCase()
    this.attrs = attrs
    this.id = attrs.id || ''
    this.innerText = text
    this.disabled = false
    this.children = []
  }
  getAttribute(name) {
    if (name === 'role') return this.attrs.role || null
    return this.attrs[name] ?? null
  }
  hasAttribute(name) { return this.attrs[name] !== undefined }
  getBoundingClientRect() { return { width: 20, height: 20 } }
  querySelectorAll() { return this.children }
}
const summary = new El('summary', { id: 'daily' }, '日K')
const tab = new El('div', { id: 'minute', role: 'tab' }, '分时')
const login = new El('summary', { id: 'login' }, '登录')
const link = new El('a', { id: 'link', href: '/daily' }, '日K')
const titledLink = new El('a', { id: 'titled-link', href: '/home', title: '东方财富' }, '东方财富')
const hover = new El('button', { id: 'more', type: 'button', title: '更多筛选' }, '更多筛选')
const close = new El('button', { id: 'close', type: 'button' }, '关闭')
const confirm = new El('button', { id: 'confirm', type: 'button' }, '确认')
const download = new El('a', { id: 'download', href: '/report.csv', download: '' }, '下载')
const remove = new El('button', { id: 'delete', type: 'button' }, '删除')
const payment = new El('button', { id: 'payment', type: 'button' }, '支付')
const follow = new El('button', { id: 'follow', type: 'button' }, '关注')
const trade = new El('button', { id: 'trade', type: 'button' }, '买入')
const closeIcon = new El('span', { id: 'icon-close', class: 'dialog-close' }, '×')
const dialog = new El('div', { id: 'dialog', role: 'dialog', class: 'popup-mask' }, '提示')
dialog.children = [close, confirm, closeIcon]
const all = [summary, tab, login, link, titledLink, hover, close, closeIcon, confirm, download, remove, payment, follow, trade]
const documentShim = {
  body: { innerText: '示例页' },
  querySelector() { return null },
  querySelectorAll(selector) {
    if (selector.includes('captcha')) return []
    if (selector.includes('[role="dialog"]')) return [dialog]
    if (selector.startsWith('#')) return all.filter((item) => item.id === selector.slice(1))
    return all
  },
}
function run(document) {
  return vm.runInNewContext(`(function () {\n${match[1]}\n})()`, {
    document,
    CSS: { escape: (value) => value },
    location: { href: 'https://demo.test/list' },
  })
}
const plan = run(documentShim)
const clickTexts = plan.clicks.map((item) => item.text)
for (const expected of ['日K', '分时', '关闭', '×']) {
  if (!clickTexts.includes(expected)) throw new Error(`安全点击缺失：${expected}`)
}
for (const forbidden of ['登录', '确认']) {
  if (clickTexts.includes(forbidden)) throw new Error(`危险点击进入清单：${forbidden}`)
}
const riskCategories = Object.fromEntries(plan.risks.map((item) => [item.css, item.category]))
const expectedRisks = {
  '#login': 'login', '#confirm': 'form_submit', '#download': 'download', '#delete': 'delete',
  '#payment': 'payment', '#follow': 'follow', '#trade': 'trade', '#link': 'navigate',
  '#titled-link': 'navigate',
}
for (const [selector, category] of Object.entries(expectedRisks)) {
  if (riskCategories[selector] !== category) {
    throw new Error(`风险动作分类缺失或错误：${selector}=${riskCategories[selector]}`)
  }
}
if (plan.clicks.some((item) => item.css === '#link')) throw new Error('导航链接进入安全点击')
if (!plan.hover.some((item) => item.text === '更多筛选')) throw new Error('悬浮入口没有识别')
if (plan.hover.some((item) => item.css === '#titled-link')) throw new Error('导航链接被误加入悬浮清单')
if (plan.dialogs.length !== 1 || plan.dialogs[0].closes.length !== 2) {
  throw new Error('弹窗关闭入口没有收窄到安全按钮')
}
documentShim.body.innerText = '请滑动完成安全验证'
if (!run(documentShim).captcha) throw new Error('验证码没有阻断')
console.log('check_interactive_probe: 6/6 通过（悬浮、页签、弹窗、风险分类、逐次授权候选、验证码）')
