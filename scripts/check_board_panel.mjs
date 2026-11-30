// 信息板（board）底栏面板的 UI 契约判据（进默认门禁）。
//
// 分两层，缺一层都会漏：
//   1. 纯函数层 —— `boardColumns` 把 board.json 的列声明翻成表格配置：
//      文本/数字对齐、图片占位、**全部 plaintext**（值来自抓取网页，当 HTML 渲染即 XSS）；
//   2. 接线层 —— 用最小 DOM shim 真跑 main.js：切到信息板 tab 才拉 `rpa.listBoards`，
//      点列表行拉 `rpa.readBoard`，表格实例收到 columns/rows；坏板、缺控件都有明确提示。
//
// 表格控件用替身：main.js 里 `typeof Tabulator === 'undefined'` 时走降级分支，
// 沙箱注入假构造器后走正常分支——两条路径分别可判，不用真装 Tabulator 也能跑门禁。
import fs from 'node:fs'
import vm from 'node:vm'
import path from 'node:path'

const ROOT = path.resolve(import.meta.dirname, '..')
const GUI = path.join(ROOT, 'apps/editor/gui')
const MAIN = path.join(GUI, 'src/main.js')
const HTML = path.join(GUI, 'index.html')
const CSS = path.join(GUI, 'src/style.css')

const results = []
function check(name, fn) {
  try {
    fn()
    results.push({ name, ok: true })
  } catch (error) {
    results.push({ name, ok: false, detail: String(error.message || error) })
  }
}
async function checkAsync(name, fn) {
  try {
    await fn()
    results.push({ name, ok: true })
  } catch (error) {
    results.push({ name, ok: false, detail: String(error.message || error) })
  }
}
function assert(cond, msg) {
  if (!cond) throw new Error(msg)
}

const mainSrc = fs.readFileSync(MAIN, 'utf8')
const html = fs.readFileSync(HTML, 'utf8')
const css = fs.readFileSync(CSS, 'utf8')

// ---- 最小 DOM shim（只实现 main.js 真用到的那几个方法） ----
class El {
  constructor(tag) {
    this.tagName = String(tag).toUpperCase()
    this.children = []
    this.parent = null
    this.className = ''
    this.attributes = {}
    this.dataset = {}
    this.handlers = {}
    this.textContent = ''
    this.value = ''
    this.hidden = false
    this.open = false
    this.disabled = false
    this.style = { setProperty() {} }
    const self = this
    this.classList = {
      add(c) {
        const set = new Set(self.className.split(/\s+/).filter(Boolean))
        set.add(c)
        self.className = [...set].join(' ')
      },
      remove(c) {
        self.className = self.className.split(/\s+/).filter((x) => x && x !== c).join(' ')
      },
      contains(c) {
        return self.className.split(/\s+/).includes(c)
      },
    }
  }
  append(...nodes) {
    for (const node of nodes) {
      if (node.parent) node.parent.children = node.parent.children.filter((x) => x !== node)
      node.parent = this
      this.children.push(node)
    }
  }
  replaceChildren(...nodes) {
    for (const child of this.children) child.parent = null
    this.children = []
    this.append(...nodes)
  }
  setAttribute(key, value) { this.attributes[key] = value }
  addEventListener(type, fn) { (this.handlers[type] ||= []).push(fn) }
  click() { for (const fn of this.handlers.click || []) fn({ type: 'click' }) }
  contains(node) {
    return node === this || (this.children || []).some((child) => child.contains?.(node))
  }
  querySelector() { return null }
  querySelectorAll() { return [] }
  focus() {}
  scrollIntoView() {}
}
function walk(node, out = []) {
  out.push(node)
  for (const child of node.children || []) walk(child, out)
  return out
}
const hasClass = (node, name) => String(node.className).split(/\s+/).includes(name)
const textOf = (node) => walk(node).map((n) => n.textContent).filter(Boolean).join(' ')

const byId = new Map()
function make(tag, id, cls, dataset) {
  const node = new El(tag)
  if (id) { node.id = id; byId.set(id, node) }
  if (cls) node.className = cls
  if (dataset) Object.assign(node.dataset, dataset)
  return node
}
function nodeById(id) {
  if (!byId.has(id)) byId.set(id, make('div', id, ''))
  return byId.get(id)
}

function makeContext({ tabulator = true, calls = [], responses = {} } = {}) {
  byId.clear()
  const head = new El('head')
  const mainHost = new El('main')
  const dock = make('section', 'bottomDock', 'bottomDock')
  const tabBar = make('div', '', 'dockTabs')
  const panelsWrap = make('div', '', 'dockPanels')
  const tabKeys = [...html.matchAll(/data-tab="([a-z]+)"/g)].map((m) => m[1])
  const panelKeys = [...html.matchAll(/data-panel="([a-z]+)"/g)].map((m) => m[1])
  const dockTabs = []
  for (const key of tabKeys) {
    const button = make('button', '', `dockTab${key === 'globals' ? ' active' : ''}`, { tab: key })
    button.append(make('span', '', ''))
    tabBar.append(button)
    dockTabs.push(button)
  }
  const dockPanels = []
  for (const key of panelKeys) {
    const panel = make('div', '', `dockPanel${key === 'globals' ? ' active' : ''}`, { panel: key })
    panelsWrap.append(panel)
    dockPanels.push(panel)
  }
  const fold = make('button', '', 'dockFold')
  fold.textContent = '收起'
  tabBar.append(fold)
  dock.append(make('div', 'dockResize', 'dockResize'), tabBar, panelsWrap)
  mainHost.append(dock)
  // 面板内部的容器由 main.js 按 id 取；shim 直接预置成 div（真实页面里是 HTML 骨架）。
  const buttons = [
    'boardsRefresh', 'boardsNew', 'boardsNewConfirm', 'boardsNewCancel',
    'boardsAddRow', 'boardsDeleteRow', 'boardsSave', 'boardsRevert',
  ]
  const inputs = ['boardsNewId', 'boardsNewColumns']
  const containers = ['boardsNewForm', 'boardsList', 'boardsTitle', 'boardsGrid', 'boardsNote']
  for (const id of [...buttons, ...inputs, ...containers]) {
    const tag = buttons.includes(id) ? 'button' : inputs.includes(id) ? 'input' : 'div'
    const node = make(tag, id, '')
    if (tag === 'input') node.value = ''
    if (id === 'boardsNewForm') node.hidden = true
  }

  const docHandlers = {}
  const doc = {
    head,
    createElement: (tag) => new El(tag),
    querySelector: (sel) => {
      if (sel === 'main') return mainHost
      if (sel === 'head') return head
      if (sel.startsWith('#')) return nodeById(sel.slice(1))
      if (sel.startsWith('.')) return walk(mainHost).find((n) => hasClass(n, sel.slice(1))) || null
      return null
    },
    querySelectorAll: (sel) =>
      sel.startsWith('.') ? walk(mainHost).filter((n) => hasClass(n, sel.slice(1))) : [],
    addEventListener(type, fn) { (docHandlers[type] ||= []).push(fn) },
    removeEventListener(type, fn) {
      docHandlers[type] = (docHandlers[type] || []).filter((f) => f !== fn)
    },
    activeElement: null,
  }

  class FakeGrid {
    constructor(host, options) {
      FakeGrid.instances.push(this)
      this.host = host
      this.options = options
      this.columns = null
      this.rows = []
      this.handlers = {}
      this.selected = []
      this.destroyed = false
    }
    on(event, fn) { (this.handlers[event] ||= []).push(fn) }
    emit(event, ...args) { for (const fn of this.handlers[event] || []) fn(...args) }
    setColumns(columns) { this.columns = columns; return Promise.resolve() }
    setData(rows) { this.rows = rows.slice(); return Promise.resolve() }
    getData() { return this.rows }
    addRow(row) { this.rows.push(row); return Promise.resolve() }
    getSelectedRows() { return this.selected }
    deleteRow(row) { this.rows = this.rows.filter((item) => item !== row); return Promise.resolve() }
    destroy() { this.destroyed = true }
  }
  FakeGrid.instances = []

  const sandbox = {
    document: doc,
    ppx: {
      call: async (name, args) => {
        calls.push({ name, args })
        if (name in responses) {
          const value = responses[name]
          return typeof value === 'function' ? value(args) : value
        }
        if (name === 'rpa.bootstrap') {
          return { commands: [], flows: [], catalogDigest: '', python: '', catalogMs: 0 }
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
    window: { confirm: () => true },
    CSS: { escape: (s) => s },
    URL,
    Date, Math, JSON, String, Number, Array, Object, Set, Map, Promise, RegExp, Error,
    FakeGrid,
  }
  if (tabulator) sandbox.Tabulator = FakeGrid

  const src = mainSrc.replace(/^import .*$/gm, '')
  const ctx = vm.createContext(sandbox)
  vm.runInContext(src, ctx, { filename: 'main.js' })
  return { ctx, run: (expr) => vm.runInContext(expr, ctx), dockTabs, dockPanels, calls, FakeGrid }
}

const flush = () => new Promise((resolve) => setImmediate(resolve))

const BOARD = {
  schema_version: 1,
  id: 'customer',
  title: '客户台账',
  revision: 7,
  columns: [
    { key: 'name', label: '姓名', type: 'text', width: 120 },
    { key: 'age', label: '年龄', type: 'number' },
    { key: 'shot', label: '截图', type: 'image', width: 160 },
  ],
  rows: [
    { _id: 'r-1', _source: 'flowA', _at: '2026-11-30T06:00:00+00:00', name: '张三', age: 30 },
    { _id: 'r-2', _source: 'flowB', _at: '2026-11-30T06:01:00+00:00', name: '李四', age: 28 },
  ],
  updated_at: '2026-11-30T06:01:00+00:00',
}

// ---------- 1. 纯函数层 ----------
check('boardColumns：列声明 → 表格配置，数字右对齐、图片占位、结构键排最后', () => {
  const { run } = makeContext()
  const cols = run('boardColumns')(BOARD.columns)
  assert(cols.length === 5, `应有 5 列（3 业务 + 来源 + 时间），实际 ${cols.length}`)
  assert(cols[0].title === '姓名' && cols[0].field === 'name', '首列标题/字段不对')
  assert(cols[0].width === 120, '列宽没透传')
  assert(cols[1].hozAlign === 'right', '数字列没右对齐')
  assert(cols[1].sorter === 'number', '数字列没用数字排序（会按字符串排成 1,10,2）')
  const imageCell = cols[2].formatter
  assert(typeof imageCell === 'function' && imageCell() === '[图片]', '图片列没占位')
  assert(cols[3].field === '_source' && cols[4].field === '_at', '来源/时间没排在业务列之后')
})

check('boardColumns：所有列都走 plaintext，抓来的网页文本当 HTML 渲染就是 XSS', () => {
  const { run } = makeContext()
  const cols = run('boardColumns')(BOARD.columns)
  for (const col of cols) {
    // 图片列是函数（返回固定占位文案），其余必须是 plaintext。
    assert(
      col.formatter === 'plaintext' || typeof col.formatter === 'function',
      `列 ${col.field} 没有 plaintext formatter：${String(col.formatter)}`,
    )
  }
  const plain = cols.filter((c) => c.formatter === 'plaintext')
  assert(plain.length === 4, `应 4 列 plaintext（3 业务 - 1 图片 + 2 结构），实际 ${plain.length}`)
})

check('boardColumnsFromText：中英文逗号都认、重名去重、空串回退一列', () => {
  const { run } = makeContext()
  const parse = run('boardColumnsFromText')
  assert(
    JSON.stringify(parse('姓名, 年龄')) ===
      JSON.stringify([
        { key: '姓名', label: '姓名', type: 'text' },
        { key: '年龄', label: '年龄', type: 'text' },
      ]),
    `英文逗号解析不对：${JSON.stringify(parse('姓名, 年龄'))}`,
  )
  assert(parse('姓名，年龄').length === 2, '中文逗号没认')
  assert(parse('姓名, 姓名 , 年龄').length === 2, '重名列没去重（后端会整条拒绝）')
  assert(parse('').length === 1 && parse('')[0].key === 'content', '空输入没有回退到 content 列')
  assert(parse('  ,  ').length === 1, '只有分隔符时没回退')
})

// ---------- 2. 结构层 ----------
check('结构层：信息板 tab/panel 就位，左列表 + 右表格的容器在', () => {
  assert(html.includes('data-tab="boards"'), '缺信息板 tab')
  assert(html.includes('data-panel="boards"'), '缺信息板 panel')
  const panel = html.slice(html.indexOf('data-panel="boards"'), html.indexOf('data-panel="log"'))
  for (const id of [
    'boardsRefresh', 'boardsNew', 'boardsNewForm', 'boardsNewId', 'boardsNewColumns',
    'boardsNewConfirm', 'boardsNewCancel', 'boardsList', 'boardsTitle', 'boardsGrid',
    'boardsNote',
  ]) {
    assert(panel.includes(`id="${id}"`), `信息板 panel 缺 #${id}`)
  }
  // 表格容器必须在，main.js 是往它里面挂实例的。
  assert(panel.indexOf('id="boardsGrid"') > panel.indexOf('id="boardsList"'), '表格排在列表之前')
})

check('样式层：左栏固定宽、表格区独立滚动（不是整页被撑开）', () => {
  for (const needle of [
    '.boardsPanel',
    '.boardsSide',
    '.boardsList',
    '.boardsGrid',
    '.boardsTitle.warn',
  ]) {
    assert(css.includes(needle), `style.css 缺 ${needle}`)
  }
  assert(/\.boardsSide\s*\{[^}]*flex:\s*0 0 216px/.test(css), '左栏不是固定宽，表格会被挤没')
  assert(/\.boardsGrid\s*\{[^}]*min-height:\s*0/.test(css), '表格区没给 min-height:0，撑不开滚动')
})

// ---------- 3. 接线层 ----------
await checkAsync('切到信息板 tab 才拉 listBoards，首屏不多打一次 RPC', async () => {
  const calls = []
  const { dockTabs } = makeContext({
    calls,
    responses: { 'rpa.listBoards': { ok: true, boards: [] } },
  })
  assert(
    !calls.some((c) => c.name === 'rpa.listBoards'),
    'bootstrap 阶段就拉了 listBoards：切 tab 再说，别拖慢启动',
  )
  dockTabs.find((t) => t.dataset.tab === 'boards').click()
  await flush()
  await flush()
  const hit = calls.filter((c) => c.name === 'rpa.listBoards')
  assert(hit.length === 1, `切 tab 后 listBoards 调了 ${hit.length} 次，应为 1`)
})

await checkAsync('列表渲染 → 点一行拉 readBoard → 表格实例收到 columns/rows', async () => {
  const calls = []
  const { dockTabs, FakeGrid } = makeContext({
    calls,
    responses: {
      'rpa.listBoards': {
        ok: true,
        boards: [
          { id: 'customer', title: '客户台账', rowCount: 2, columnCount: 3, revision: 7, error: null },
          { id: 'orders', title: '订单', rowCount: 0, columnCount: 2, revision: 0, error: null },
        ],
      },
      'rpa.readBoard': { ok: true, board: BOARD, truncated: false, rowTotal: 2 },
    },
  })
  dockTabs.find((t) => t.dataset.tab === 'boards').click()
  await flush()
  await flush()

  const list = nodeById('boardsList')
  const rows = list.children.filter((n) => hasClass(n, 'boardRow'))
  assert(rows.length === 2, `列表应有 2 行，实际 ${rows.length}`)
  assert(textOf(rows[0]).includes('客户台账'), '列表行没显示标题')
  assert(textOf(rows[0]).includes('2 行'), '列表行没显示行数')

  const read = calls.filter((c) => c.name === 'rpa.readBoard')
  assert(read.length === 1, `首屏应自动读第一块板（readBoard ${read.length} 次）`)
  assert(read[0].args.board_id === 'customer', `readBoard 参数不对：${JSON.stringify(read[0].args)}`)

  const grid = FakeGrid.instances[0]
  assert(grid, '没创建表格实例')
  assert(grid.options.index === '_id', '表格索引没用 _id（行 id 会重排）')
  assert(grid.columns.length === 5, `表格收到 ${grid.columns.length} 列，应为 5`)
  assert(grid.rows.length === 2 && grid.rows[0].name === '张三', '表格没收到行数据')

  rows[1].click()
  await flush()
  await flush()
  const again = calls.filter((c) => c.name === 'rpa.readBoard')
  assert(again.length === 2 && again[1].args.board_id === 'orders', '点第二块板没去读它')
})

await checkAsync('新建板：点新建展开表单，填 id 与列名后调 createBoard 并重拉列表', async () => {
  const calls = []
  const { dockTabs } = makeContext({
    calls,
    responses: {
      'rpa.listBoards': { ok: true, boards: [] },
      'rpa.createBoard': { ok: true, board: { id: 'orders', title: 'orders', revision: 0 } },
    },
  })
  dockTabs.find((t) => t.dataset.tab === 'boards').click()
  await flush()
  await flush()
  const form = nodeById('boardsNewForm')
  assert(form.hidden === true, '表单初始应隐藏')

  nodeById('boardsNew').click()
  assert(form.hidden === false, '点新建没展开表单')

  nodeById('boardsNewId').value = 'orders'
  nodeById('boardsNewColumns').value = '订单号，金额'
  nodeById('boardsNewConfirm').click()
  await flush()
  await flush()

  const created = calls.filter((c) => c.name === 'rpa.createBoard')
  assert(created.length === 1, `createBoard 调了 ${created.length} 次`)
  const args = created[0].args
  assert(args.board_id === 'orders', `board_id 参数不对：${JSON.stringify(args)}`)
  assert(
    JSON.stringify(args.columns) ===
      JSON.stringify([
        { key: '订单号', label: '订单号', type: 'text' },
        { key: '金额', label: '金额', type: 'text' },
      ]),
    `columns 参数不对：${JSON.stringify(args.columns)}`,
  )
  assert(form.hidden === true, '创建成功后表单没收起')
  assert(calls.filter((c) => c.name === 'rpa.listBoards').length === 2, '创建后没重拉列表')
})

await checkAsync('新建失败（重名/非法 id）：表单留在原地并显示错误码', async () => {
  const { dockTabs } = makeContext({
    responses: {
      'rpa.listBoards': { ok: true, boards: [] },
      'rpa.createBoard': {
        ok: false,
        code: 'INVALID_INPUT',
        error: 'board already exists: orders',
      },
    },
  })
  dockTabs.find((t) => t.dataset.tab === 'boards').click()
  await flush()
  await flush()
  nodeById('boardsNew').click()
  nodeById('boardsNewId').value = 'orders'
  nodeById('boardsNewConfirm').click()
  await flush()
  await flush()

  assert(nodeById('boardsNewForm').hidden === false, '失败却把表单收了，用户得重填一遍')
  assert(
    textOf(nodeById('boardsNote')).includes('INVALID_INPUT'),
    '失败没在状态位显示错误码',
  )
})

await checkAsync('坏板：列表里标出来、点了给出错误文案，而不是整栏白屏', async () => {
  const { dockTabs, FakeGrid } = makeContext({
    responses: {
      'rpa.listBoards': {
        ok: true,
        boards: [{ id: 'broken', title: 'broken', rowCount: null, columnCount: null, error: 'board broken is not valid JSON' }],
      },
      'rpa.readBoard': { ok: false, code: 'BOARD_CORRUPT', error: 'board broken is not valid JSON' },
    },
  })
  dockTabs.find((t) => t.dataset.tab === 'boards').click()
  await flush()
  await flush()
  const row = nodeById('boardsList').children.find((n) => hasClass(n, 'boardRow'))
  assert(row && hasClass(row, 'error'), '坏板行没标 error')
  assert(textOf(row).includes('读取失败'), '坏板行没写明读取失败')
  assert(FakeGrid.instances.length === 0, '坏板不该建表格实例')
  assert(textOf(nodeById('boardsGrid')).includes('BOARD_CORRUPT'), '表格区没显示错误码')
  assert(textOf(nodeById('boardsNote')).includes('BOARD_CORRUPT'), '状态位没显示错误码')
})

await checkAsync('截断：行数超限时标题栏写明「只显示前 N 行」', async () => {
  const { dockTabs } = makeContext({
    responses: {
      'rpa.listBoards': {
        ok: true,
        boards: [{ id: 'big', title: '大板', rowCount: 8000, columnCount: 2, revision: 1, error: null }],
      },
      'rpa.readBoard': {
        ok: true,
        board: { ...BOARD, id: 'big', title: '大板', rows: BOARD.rows },
        truncated: true,
        rowTotal: 8000,
      },
    },
  })
  dockTabs.find((t) => t.dataset.tab === 'boards').click()
  await flush()
  await flush()
  const title = nodeById('boardsTitle')
  assert(textOf(title).includes('8000 行'), '标题没给总行数')
  assert(textOf(title).includes('只显示前 2 行'), '截断没写在脸上')
  assert(hasClass(title, 'warn'), '截断状态没显色')
})

check('boardColumns：编辑器按类型给，editable:false 与结构键一律不可编辑', () => {
  const { run } = makeContext()
  const cols = run('boardColumns')([
    { key: 'a', type: 'text' },
    { key: 'b', type: 'number' },
    { key: 'c', type: 'boolean' },
    { key: 'd', type: 'select', options: ['x', 'y'] },
    { key: 'e', type: 'image' },
    { key: 'f', type: 'text', editable: false },
  ])
  assert(cols[0].editor === 'input', 'text 列编辑器不对')
  assert(cols[1].editor === 'number', 'number 列编辑器不对')
  assert(cols[2].editor === 'tickCross', 'boolean 列编辑器不对')
  assert(
    cols[3].editor === 'list' && JSON.stringify(cols[3].editorParams.values) === '["x","y"]',
    'select 列没把 options 交给编辑器',
  )
  assert(!cols[4].editor, 'image 列不该有编辑器')
  assert(!cols[5].editor, 'editable:false 的列被开放编辑了')
  assert(!cols[6].editor && !cols[7].editor, '来源/写入时间不该可编辑（溯源字段被手改就没意义）')
})

await checkAsync('保存：带上界面读到的 revision，成功后版本号跟着更新', async () => {
  const calls = []
  const { dockTabs, FakeGrid } = makeContext({
    calls,
    responses: {
      'rpa.listBoards': {
        ok: true,
        boards: [{ id: 'customer', title: '客户台账', rowCount: 2, columnCount: 3, revision: 7, error: null }],
      },
      'rpa.readBoard': { ok: true, board: BOARD, truncated: false, rowTotal: 2 },
      'rpa.saveBoard': { ok: true, rowCount: 3, revision: 8 },
    },
  })
  dockTabs.find((t) => t.dataset.tab === 'boards').click()
  await flush()
  await flush()
  const grid = FakeGrid.instances[0]
  assert(nodeById('boardsSave').disabled === true, '没改就允许保存了')

  grid.emit('cellEdited', {})
  assert(nodeById('boardsSave').disabled === false, '改过之后保存按钮还是灰的')

  grid.addRow({ name: '王五' })
  nodeById('boardsSave').click()
  await flush()
  await flush()

  const saved = calls.filter((c) => c.name === 'rpa.saveBoard')
  assert(saved.length === 1, `saveBoard 调了 ${saved.length} 次`)
  assert(saved[0].args.board_id === 'customer', 'board_id 不对')
  assert(
    saved[0].args.base_revision === 7,
    `base_revision 应为 7，实际 ${saved[0].args.base_revision}`,
  )
  assert(saved[0].args.rows.length === 3, `rows 应带 3 行，实际 ${saved[0].args.rows.length}`)
  assert(nodeById('boardsSave').disabled === true, '保存成功后按钮没变灰')
  assert(textOf(nodeById('boardsTitle')).includes('r8'), '标题没更新到新版本号')
})

await checkAsync('保存冲突：报 BOARD_CONFLICT 并说清两边版本，不静默覆盖、不丢本地编辑', async () => {
  const calls = []
  const { dockTabs, FakeGrid } = makeContext({
    calls,
    responses: {
      'rpa.listBoards': {
        ok: true,
        boards: [{ id: 'customer', title: '客户台账', rowCount: 2, columnCount: 3, revision: 7, error: null }],
      },
      'rpa.readBoard': { ok: true, board: BOARD, truncated: false, rowTotal: 2 },
      'rpa.saveBoard': {
        ok: false,
        code: 'BOARD_CONFLICT',
        actual: 11,
        expected: 7,
        error: 'board customer changed since revision 7 (now 11)',
      },
    },
  })
  dockTabs.find((t) => t.dataset.tab === 'boards').click()
  await flush()
  await flush()
  const grid = FakeGrid.instances[0]
  grid.emit('cellEdited', {})
  nodeById('boardsSave').click()
  await flush()
  await flush()

  const note = textOf(nodeById('boardsNote'))
  assert(note.includes('BOARD_CONFLICT'), '没报冲突码')
  assert(note.includes('r11') && note.includes('r7'), `冲突提示没说清两边版本：${note}`)
  assert(nodeById('boardsSave').disabled === false, '冲突后本地编辑被丢弃（按钮变灰）')

  // 再点一次仍带 7：界面没把 revision 偷偷改成磁盘那版（那样第二次就"成功"覆盖了）
  nodeById('boardsSave').click()
  await flush()
  await flush()
  const again = calls.filter((c) => c.name === 'rpa.saveBoard')
  assert(again.length === 2, `saveBoard 应为 2 次，实际 ${again.length}`)
  assert(again[1].args.base_revision === 7, '冲突后 base_revision 被改写成磁盘版本了')
})

await checkAsync('截断的板只读：保存/加行/删行都禁用（保存会删掉没显示的那一半）', async () => {
  const { dockTabs, FakeGrid } = makeContext({
    responses: {
      'rpa.listBoards': {
        ok: true,
        boards: [{ id: 'big', title: '大板', rowCount: 8000, columnCount: 2, revision: 3, error: null }],
      },
      'rpa.readBoard': {
        ok: true,
        board: { ...BOARD, id: 'big', title: '大板', rows: BOARD.rows, revision: 3 },
        truncated: true,
        rowTotal: 8000,
      },
    },
  })
  dockTabs.find((t) => t.dataset.tab === 'boards').click()
  await flush()
  await flush()
  assert(nodeById('boardsSave').disabled === true, '截断的板还能保存')
  assert(nodeById('boardsAddRow').disabled === true, '截断的板还能加行')
  const grid = FakeGrid.instances[0]
  grid.emit('cellEdited', {})
  assert(nodeById('boardsSave').disabled === true, '截断板改过之后保存按钮亮了')
})

await checkAsync('表格控件缺失：给明确提示，不留白屏', async () => {
  const { dockTabs, FakeGrid } = makeContext({
    tabulator: false,
    responses: {
      'rpa.listBoards': {
        ok: true,
        boards: [{ id: 'customer', title: '客户台账', rowCount: 2, columnCount: 3, revision: 7, error: null }],
      },
      'rpa.readBoard': { ok: true, board: BOARD, truncated: false, rowTotal: 2 },
    },
  })
  dockTabs.find((t) => t.dataset.tab === 'boards').click()
  await flush()
  await flush()
  assert(FakeGrid.instances.length === 0, '没有控件却建了实例')
  assert(textOf(nodeById('boardsGrid')).includes('表格控件未加载'), '缺控件时表格区是空的')
})

// ---------- 输出 ----------
let failed = 0
for (const item of results) {
  if (item.ok) {
    console.log(`PASS ${item.name}`)
  } else {
    failed += 1
    console.log(`FAIL ${item.name} — ${item.detail}`)
  }
}
if (failed) {
  console.log(`BOARD PANEL CHECK FAILED (${failed}/${results.length})`)
  process.exit(1)
}
console.log(`BOARD PANEL CHECK PASSED (${results.length}/${results.length})`)
