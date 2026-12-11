// 编译错误画到卡片上的 UI 契约（对标影刀 `BlockViewModel.ValidationError` + 错误 Adorner）。
//
// Python 侧（tests/contract/test_editor_compile_errors.py）只能证明 `_compile` 返回的
// `errors[].nodeId` 是对的；它证明不了三件只在浏览器里发生的事：
//   1. 那个 nodeId 真的让**那张卡**变红并挂出原因（而不是只在浮层里多一行文字）；
//   2. 点错误条目真的经 selectCard 选中那张卡（跳到一个不存在的地方是假绿）；
//   3. 定位不到节点的错误**不许**把某张卡染红（宁可只显示文本，也不许瞎指）。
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
    this.focused = false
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
  setAttribute(key, value) {
    this.dataset[key] = String(value)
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
  focus() {
    this.focused = true
  }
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
  const attr = /\[data-([\w-]+)="([^"]*)"\]$/.exec(sel)
  let base = sel
  if (attr) {
    const key = attr[1].replace(/-([a-z])/g, (_, c) => c.toUpperCase())
    if (String(node.dataset[key]) !== attr[2]) return false
    base = sel.slice(0, attr.index)
  }
  if (!base) return true
  if (base.startsWith('.')) {
    return base.slice(1).split('.').filter(Boolean).every((c) => node.classList.contains(c))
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
      if (name === 'rpa.nodeDetail') {
        return {
          fields: [
            {
              key: 'selector',
              label: '操作目标',
              type: 'string',
              typeSource: 'declared',
              semantic: 'param',
              declared: true,
              required: true,
              set: true,
              value: '#kw',
              valueText: '#kw',
              default: null,
              hasDefault: false,
              enum: [],
              description: '',
              multiline: false,
              fx: false,
              python: false,
              mode: '',
              varWrite: false,
              depends: [],
              group: '常规',
              hidden: false,
            },
          ],
          groups: [{ label: '常规', collapsed: true, fields: ['selector'] }],
          outputs: [],
          node: { id: args && args.node_id },
        }
      }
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
  summaryTokens: [{ kind: 'text', text: '点击#kw' }],
}

function reset(card = CARD) {
  run('cards = []')
  run(`cards.push(${JSON.stringify(card)})`)
  run('selected = null')
  run('compileErrors = new Map()')
  nodeById('cards').replaceChildren()
  nodeById('compileOut').replaceChildren()
}

const FAIL = {
  ok: false,
  ms: 3,
  error: 'Unknown command: nope.nope',
  errors: [{ nodeId: 'n1', message: 'Unknown command: nope.nope' }],
}

check('渲染层：带 nodeId 的错误让那张卡变红并挂出原因', () => {
  reset()
  run(`renderCompile(${JSON.stringify(FAIL)})`)
  const row = nodeById('cards').querySelector('.card')
  assert(row.classList.contains('invalid'), '错误没画到卡片上（class 没加）')
  const cap = row.querySelector('.cap.bad')
  assert(cap, '卡片上没有「编译错误」标记')
  assert(cap.textContent.includes('编译错误'), `标记文案不对：${cap.textContent}`)
  assert(row.title.includes('Unknown command'), 'title 里没有具体原因，用户还得去浮层找')
})

check('接线层：点错误条目经 selectCard 选中那张卡', () => {
  reset()
  run(`renderCompile(${JSON.stringify(FAIL)})`)
  const entry = nodeById('compileOut').querySelector('.cerr.located')
  assert(entry, '错误条目没渲染成可点行')
  assert(entry.tagName === 'BUTTON', '可定位的错误条目不是 button（键盘用户点不到）')
  assert(entry.dataset.nodeId === undefined, '条目不该把 nodeId 塞进 dataset.nodeId（会和卡片的选中态混）')
  const before = calls.length
  entry.dispatch('click')
  const selected = run('selected && selected.id')
  assert(selected === 'n1', `点击后没选中对应卡片：${selected}`)
  const detail = calls.slice(before).some((c) => c.name === 'rpa.nodeDetail' && c.args.node_id === 'n1')
  assert(detail, '没拉 n1 的节点详情：参数面板会停在上一张卡')
})

check('诚实层：定位不到节点的错误不许染红任何卡片', () => {
  reset()
  run(
    'renderCompile(' +
      JSON.stringify({
        ok: false,
        ms: 2,
        error: 'ValidationError: extra_forbidden',
        errors: [{ nodeId: '', message: 'ValidationError: extra_forbidden' }],
      }) +
      ')',
  )
  const row = nodeById('cards').querySelector('.card')
  assert(!row.classList.contains('invalid'), '无 nodeId 的错误也把卡片染红了（凭空指认）')
  // ★ 顺带守住数据层：空 nodeId 一旦进了表，将来任何 id 为空的卡片（草稿卡）
  //   都会莫名其妙变红。这条能抓到「过滤条件被删掉」这种只改一处的退化。
  assert(run('compileErrors.has("")') === false, '空 nodeId 被写进了错误表')
  const entry = nodeById('compileOut').querySelector('.cerr')
  assert(entry, '错误文本没显示')
  assert(entry.tagName !== 'BUTTON', '定位不到的条目做成了按钮：点下去什么也不会发生')
})

check('负向：编译通过后错误态必须自己消失', () => {
  reset()
  run(`renderCompile(${JSON.stringify(FAIL)})`)
  assert(nodeById('cards').querySelector('.card').classList.contains('invalid'), '前置没红')
  run('renderCompile(' + JSON.stringify({ ok: true, ms: 2, digest: 'abc', capabilities: [], workflowId: 'w', errors: [] }) + ')')
  const row = nodeById('cards').querySelector('.card')
  assert(!row.classList.contains('invalid'), '编译通过了卡片还红着')
  assert(!row.querySelector('.cap.bad'), '编译通过了标记还在')
})

check('接线：卡片「待补」是可点按钮，直接起该元素的捕获且不选中卡片', () => {
  reset()
  run('currentPath = "workflows/x/workflow.json"')
  run('missingNodeIds = new Set(["n1"])')
  run('pickMissing = [{ nodeId: "n1", name: "baidu_kw" }]')
  run('renderCards()')
  const row = nodeById('cards').querySelector('.card')
  const cap = row.querySelector('.cap.fill')
  assert(cap, '待补卡片没有标记')
  assert(cap.tagName === 'BUTTON', '待补还是静态文本：用户不知道去哪补（q 的实测困惑）')
  assert(cap.title.includes('baidu_kw'), 'title 没说是哪个元素没捕获')
  const before = calls.length
  cap.dispatch('click')
  assert(run('selected === null'), '点待补把卡片选中了（弹浮层会挡住捕获）')
  const call = calls.slice(before).find((c) => c.name === 'rpa.startCapture')
  assert(call && call.args.name === 'baidu_kw', '没对该元素起捕获（应与「补一下」同一调用）')
  run('missingNodeIds = new Set()')
  run('pickMissing = []')
  run('currentPath = null')
})

check('样式层：编译错误与「待补元素」是两种可区分的红', () => {
  const invalid = /\.card\.invalid\s*\{([^}]*)\}/.exec(css)
  const missing = /\.card\.missing\s*\{([^}]*)\}/.exec(css)
  assert(invalid, 'CSS 里没有 .card.invalid 规则')
  assert(missing, 'CSS 里没有 .card.missing 规则')
  assert(invalid[1] !== missing[1], '两种红完全同款：分不清「还没做」和「做了但错了」')
  assert(invalid[1].includes('inset'), '.card.invalid 没有左缘红条（与 missing 的区分点）')
})

let failed = 0
for (const { name, fn } of tasks) {
  try {
    fn()
    console.log(`PASS ${name}`)
  } catch (error) {
    failed += 1
    console.log(`FAIL ${name}\n     ${error.message}`)
  }
}
if (failed) {
  console.log(`\nCARD COMPILE ERROR UI CHECK FAILED (${failed}/${tasks.length})`)
  process.exit(1)
}
console.log(`\nCARD COMPILE ERROR UI CHECK PASSED (${tasks.length}/${tasks.length})`)
