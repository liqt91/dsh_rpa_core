// 卡片断点的 UI/接线契约（M116-S3，进默认门禁）。
// Python 侧只能证明 startRun 的 argv 里有 --breakpoints；证明不了「卡片上有点」
// 「点了会变红」「点运行真的把 id 送过去」「停在断点时卡片看得见」。这里真跑 DOM。
import fs from 'node:fs'
import vm from 'node:vm'
import path from 'node:path'

const ROOT = path.resolve(import.meta.dirname, '..')
const MAIN = path.join(ROOT, 'apps/editor/gui/src/main.js')
const CSS = path.join(ROOT, 'apps/editor/gui/src/style.css')
const mainSrc = fs.readFileSync(MAIN, 'utf8')
const css = fs.readFileSync(CSS, 'utf8')

const tasks = []
const check = (name, fn) => tasks.push({ name, fn })
function assert(cond, msg) {
  if (!cond) throw new Error(msg)
}

class El {
  constructor(tag) {
    this.tagName = String(tag).toUpperCase()
    this.children = []
    this.dataset = {}
    this.style = { setProperty() {} }
    this.handlers = {}
    this.className = ''
    this.textContent = ''
    this.value = ''
    this.disabled = false
    this.hidden = false
    this.open = false
    this.parentNode = null
    this.scrollTop = 0
    this.scrollHeight = 0
    this.clientHeight = 0
    this.classList = {
      add: (c) => {
        if (!this.classList.contains(c)) this.className = `${this.className} ${c}`.trim()
      },
      remove: (c) => {
        this.className = this.className.split(/\s+/).filter((x) => x && x !== c).join(' ')
      },
      contains: (c) => this.className.split(/\s+/).filter(Boolean).includes(c),
      toggle: (c, on) => {
        const want = on === undefined ? !this.classList.contains(c) : Boolean(on)
        if (want) this.classList.add(c)
        else this.classList.remove(c)
      },
    }
  }
  append(...nodes) {
    for (const node of nodes) {
      if (node == null) continue
      node.parentNode = this
      this.children.push(node)
    }
  }
  replaceChildren(...nodes) {
    this.children = []
    this.append(...nodes)
  }
  remove() {
    if (!this.parentNode) return
    this.parentNode.children = this.parentNode.children.filter((n) => n !== this)
    this.parentNode = null
  }
  get firstElementChild() {
    return this.children[0] || null
  }
  setAttribute(key, value) {
    this.dataset[key] = String(value)
  }
  getAttribute(key) {
    return this.dataset[key]
  }
  addEventListener(type, fn) {
    ;(this.handlers[type] ||= []).push(fn)
  }
  removeEventListener(type, fn) {
    this.handlers[type] = (this.handlers[type] || []).filter((f) => f !== fn)
  }
  dispatch(type) {
    for (const fn of this.handlers[type] || []) {
      fn({ target: this, preventDefault() {}, stopPropagation() {} })
    }
  }
  focus() {}
  select() {}
  scrollIntoView() {}
  getBoundingClientRect() {
    return { left: 10, top: 20, width: 460, height: 300 }
  }
  contains(node) {
    if (node === this) return true
    return this.children.some((child) => child.contains && child.contains(node))
  }
  querySelector(sel) {
    return this.querySelectorAll(sel)[0] || null
  }
  querySelectorAll(sel) {
    const out = []
    const walk = (node) => {
      for (const child of node.children || []) {
        if (matches(child, sel)) out.push(child)
        walk(child)
      }
    }
    walk(this)
    return out
  }
}

function matches(node, sel) {
  if (!node.classList) return false
  if (sel.startsWith('.')) {
    return sel.slice(1).split('.').filter(Boolean).every((c) => node.classList.contains(c))
  }
  return false
}

const byId = new Map()
function nodeById(id) {
  if (!byId.has(id)) {
    const node = new El('div')
    if (id === 'nodeFloat') node.hidden = true
    byId.set(id, node)
  }
  return byId.get(id)
}

const calls = []
const sandbox = {
  document: {
    createElement: (tag) => new El(tag),
    createTextNode: (text) => ({ textContent: String(text), parentNode: null }),
    querySelector: (sel) => (sel.startsWith('#') ? nodeById(sel.slice(1)) : null),
    querySelectorAll: () => [],
    addEventListener() {},
    removeEventListener() {},
    activeElement: null,
  },
  ppx: {
    call: async (name, args) => {
      calls.push({ name, args })
      if (name === 'rpa.bootstrap') return { commands: [], flows: [], catalogDigest: '' }
      if (name === 'rpa.startRun') return { ok: false, code: 'STUB', error: '不需要真起进程' }
      return { ok: true }
    },
  },
  console,
  performance: { now: () => 0 },
  setInterval: () => 0,
  clearInterval: () => {},
  setTimeout: () => 0,
  clearTimeout: () => {},
  window: {
    confirm: () => true,
    innerWidth: 1280,
    innerHeight: 800,
    addEventListener() {},
    removeEventListener() {},
  },
  CSS: { escape: (s) => s },
  URL,
  Date,
  Math,
  JSON,
  String,
  Number,
  Boolean,
  Array,
  Object,
  Set,
  Map,
  Promise,
  RegExp,
  Error,
}
const ctx = vm.createContext(sandbox)
vm.runInContext(mainSrc.replace(/^import .*$/gm, ''), ctx, { filename: 'main.js' })
const run = (expr) => vm.runInContext(expr, ctx)

const CARD = {
  kind: 'action',
  id: 'n1',
  no: 1,
  label: '点击元素',
  command: 'browser.click',
  depth: 0,
  draft: false,
  summary: '点击#kw',
  summaryTokens: [],
}

function primeCards() {
  run('cards = []')
  run(`cards.push(${JSON.stringify(CARD)})`)
  run('selected = null')
  run('breakpoints.clear()')
  run('RUN.pausedAtNode = null')
  run('renderCards()')
  return nodeById('cards').querySelector('.card')
}

check('渲染/交互层：断点小圆点可点，状态与 aria-pressed 同步', () => {
  let row = primeCards()
  const bp = row.querySelector('.bp')
  assert(bp, '卡片没有断点按钮')
  assert(bp.tagName === 'BUTTON', '断点按钮不是 button')
  assert(bp.getAttribute('aria-pressed') === 'false', '初始 aria-pressed 不对')
  bp.dispatch('click')
  assert(run('breakpoints.has("n1")') === true, '点一下没有写进断点集合')
  row = nodeById('cards').querySelector('.card')
  const on = row.querySelector('.bp')
  assert(on.classList.contains('on'), '设了断点按钮没变红')
  assert(on.getAttribute('aria-pressed') === 'true', 'aria-pressed 没跟着变')
  on.dispatch('click')
  assert(run('breakpoints.has("n1")') === false, '再点一下没有取消断点')
})

check('线路层：点运行把断点 id 送给 rpa.startRun', async () => {
  primeCards()
  run('breakpoints.add("n1")')
  run('currentPath = "workflows/probe/workflow.json"')
  run('RUN.running = false')
  run('globalThis.__isDirty = isDirty')
  run('isDirty = () => false')
  calls.length = 0
  await run('runFlow()')
  run('isDirty = globalThis.__isDirty')
  const hit = calls.find((c) => c.name === 'rpa.startRun')
  assert(hit, '没有调用 rpa.startRun')
  assert(
    JSON.stringify(hit.args.breakpoints) === JSON.stringify(['n1']),
    `断点没按顺序送过去：${JSON.stringify(hit.args)}`,
  )
  assert(hit.args.path === 'workflows/probe/workflow.json', '运行路径不对')
})

check('状态层：runPaused 点亮卡片，runResumed 熄灭', () => {
  primeCards()
  run('syncActiveNode([{ type: "runPaused", node_id: "n1", payload: { reason: "breakpoint" } }])')
  let row = nodeById('cards').querySelector('.card')
  assert(row.classList.contains('paused'), '停在断点时卡片没有 paused 态')
  run('syncActiveNode([{ type: "runResumed" }])')
  row = nodeById('cards').querySelector('.card')
  assert(!row.classList.contains('paused'), '继续运行后 paused 态没清掉')
})

check('样式层：断点与暂停都有独立视觉规则', () => {
  assert(/\.card\s+\.bp\.on\s*\{/.test(css), '断点常亮样式缺失')
  assert(/\.card\.paused\s*\{/.test(css), '暂停态样式缺失')
})

const results = []
for (const task of tasks) {
  try {
    await task.fn()
    results.push({ name: task.name, ok: true })
  } catch (error) {
    results.push({ name: task.name, ok: false, detail: String(error.message || error) })
  }
}
for (const item of results) {
  console.log(`${item.ok ? 'PASS' : 'FAIL'} ${item.name}${item.ok ? '' : ' — ' + item.detail}`)
}
const failed = results.filter((item) => !item.ok)
if (failed.length) {
  console.log(`CARD BREAKPOINT UI CHECK FAILED (${results.length - failed.length}/${results.length})`)
  process.exit(1)
}
console.log(`CARD BREAKPOINT UI CHECK PASSED (${results.length}/${results.length})`)
