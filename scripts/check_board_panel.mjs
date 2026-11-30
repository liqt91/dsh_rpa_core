// 信息板（board）面板的 UI 契约判据（进默认门禁）。
//
// M118：信息板从编辑器底栏搬到**管理后台页**（它是工作区级资产，不属于任何流程）。
// 实现也顺势从 main.js 抽成 `src/boards/panel.js`：DOM / ppx / Tabulator 全注入，
// 所以本判据只跑这一个模块，不再把 5000 行的编辑器灌进沙箱。
//
// 分三层，缺一层都会漏：
//   1. 纯函数层 —— `boardColumns` 把 board.json 的列声明翻成表格配置：
//      文本/数字对齐、图片占位、**全部 plaintext**（值来自抓取网页，当 HTML 渲染即 XSS）；
//   2. 结构层 —— 后台页里信息板面板的容器与样式就位（容器缺一个 = 绑定静默落空）；
//   3. 接线层 —— 最小 DOM shim + 假 Tabulator 真跑：列表→读板→表格实例收到数据，
//      新建、保存、保存冲突、截断只读、缺控件降级各一条。
//
// 另有一条防倒退：**编辑器里不许再留 boards 代码**（两处都能写同一块板，revision 会乱）。
import fs from 'node:fs'
import vm from 'node:vm'
import path from 'node:path'

const ROOT = path.resolve(import.meta.dirname, '..')
const GUI = path.join(ROOT, 'apps/editor/gui')
const PANEL = path.join(GUI, 'src/boards/panel.js')
const HTML = path.join(GUI, 'index.html') // 后台页（M118 起 index.html = 后台）
const EDITOR_HTML = path.join(GUI, 'editor.html')
const EDITOR_MAIN = path.join(GUI, 'src/main.js')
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

const panelSrc = fs.readFileSync(PANEL, 'utf8')
const html = fs.readFileSync(HTML, 'utf8')
const editorHtml = fs.existsSync(EDITOR_HTML) ? fs.readFileSync(EDITOR_HTML, 'utf8') : ''
const editorMain = fs.existsSync(EDITOR_MAIN) ? fs.readFileSync(EDITOR_MAIN, 'utf8') : ''
const css = fs.readFileSync(CSS, 'utf8')

// ---- 最小 DOM shim（只实现面板真用到的那几个方法） ----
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
    this.disabled = false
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
  addEventListener(type, fn) { (this.handlers[type] ||= []).push(fn) }
  click() { for (const fn of this.handlers.click || []) fn({ type: 'click' }) }
  focus() {}
}
function walk(node, out = []) {
  out.push(node)
  for (const child of node.children || []) walk(child, out)
  return out
}
const hasClass = (node, name) => String(node.className).split(/\s+/).includes(name)
const textOf = (node) => walk(node).map((n) => n.textContent).filter(Boolean).join(' ')

function makeContext({ tabulator = true, calls = [], responses = {}, statuses = [] } = {}) {
  const byId = new Map()
  const buttons = [
    'boardsRefresh', 'boardsNew', 'boardsNewConfirm', 'boardsNewCancel',
    'boardsAddRow', 'boardsDeleteRow', 'boardsSave', 'boardsRevert',
  ]
  const inputs = ['boardsNewId', 'boardsNewColumns']
  const containers = ['boardsNewForm', 'boardsList', 'boardsTitle', 'boardsGrid', 'boardsNote']
  for (const id of [...buttons, ...inputs, ...containers, 'boardsCount']) {
    const tag = buttons.includes(id) ? 'button' : inputs.includes(id) ? 'input' : 'div'
    const node = new El(tag)
    node.id = id
    byId.set(id, node)
    if (id === 'boardsNewForm') node.hidden = true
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
    document: {
      querySelector: (sel) => (sel.startsWith('#') ? byId.get(sel.slice(1)) || null : null),
      createElement: (tag) => new El(tag),
      defaultView: { confirm: () => true },
    },
    ppx: {
      call: async (name, args) => {
        calls.push({ name, args })
        if (name in responses) {
          const value = responses[name]
          return typeof value === 'function' ? value(args) : value
        }
        return { ok: true }
      },
    },
    onStatus: (text) => statuses.push(text),
    console,
    Date, Math, JSON, String, Number, Array, Object, Set, Map, Promise, RegExp, Error,
    FakeGrid,
  }
  if (tabulator) sandbox.Tabulator = FakeGrid

  const ctx = vm.createContext(sandbox)
  // 模块是 ESM；沙箱里当脚本跑，所以剥掉 `export ` 前缀。
  // 只剥关键字、不改实现：判据跑的就是浏览器里那份代码，不是另一份拷贝。
  const runnable = panelSrc.replace(/^export\s+/gm, '')
  vm.runInContext(runnable, ctx, { filename: 'boards/panel.js' })
  vm.runInContext(
    'globalThis.panel = createBoardsPanel({ document, ppx, tabulator: globalThis.Tabulator, onStatus })',
    ctx,
  )
  return {
    ctx,
    run: (expr) => vm.runInContext(expr, ctx),
    panel: sandbox.panel,
    calls,
    FakeGrid,
    byId,
  }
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

// ---------- 2. 结构层 ----------
check('结构层：后台页有信息板面板，左列表 + 右表格的容器齐全', () => {
  const start = html.indexOf('id="panel-boards"')
  assert(start >= 0, '后台页缺 #panel-boards（信息板入口）')
  const panel = html.slice(start)
  for (const id of [
    'boardsRefresh', 'boardsNew', 'boardsNewForm', 'boardsNewId', 'boardsNewColumns',
    'boardsNewConfirm', 'boardsNewCancel', 'boardsList', 'boardsTitle', 'boardsGrid',
    'boardsNote', 'boardsAddRow', 'boardsDeleteRow', 'boardsSave', 'boardsRevert',
  ]) {
    assert(panel.includes(`id="${id}"`), `信息板面板缺 #${id}`)
  }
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

check('防倒退：编辑器里不再留 boards 代码（两处都能写同一块板，revision 会乱）', () => {
  assert(editorHtml, 'editor.html 不存在：编辑器入口必须平移到这个文件')
  assert(!editorHtml.includes('data-tab="boards"'), '编辑器底栏还留着信息板 tab')
  assert(!editorHtml.includes('data-panel="boards"'), '编辑器底栏还留着信息板 panel')
  assert(!/id="boardsList"/.test(editorHtml), '编辑器 HTML 里还留着 boards 容器')
  assert(!/function bindBoardsPanel/.test(editorMain), 'main.js 里还留着 bindBoardsPanel')
  assert(!/let boardsItems/.test(editorMain), 'main.js 里还留着 boards 状态')
  assert(!/rpa\.saveBoard/.test(editorMain), 'main.js 里还留着 saveBoard 调用')
  assert(!/key: 'boards'/.test(editorMain), 'DOCK_TABS 里还留着 boards')
})

// ---------- 3. 接线层 ----------
await checkAsync('进入面板才拉 listBoards，建面板本身不打 RPC', async () => {
  const calls = []
  const { panel } = makeContext({ calls, responses: { 'rpa.listBoards': { ok: true, boards: [] } } })
  assert(!calls.some((c) => c.name === 'rpa.listBoards'), '建面板就拉了 listBoards')
  await panel.refresh()
  await flush()
  const hit = calls.filter((c) => c.name === 'rpa.listBoards')
  assert(hit.length === 1, `refresh 后 listBoards 调了 ${hit.length} 次，应为 1`)
})

await checkAsync('列表渲染 → 点一行拉 readBoard → 表格实例收到 columns/rows', async () => {
  const calls = []
  const { panel, FakeGrid, byId } = makeContext({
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
  await panel.refresh()
  await flush()

  const list = byId.get('boardsList')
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
  const { panel, byId } = makeContext({
    calls,
    responses: {
      'rpa.listBoards': { ok: true, boards: [] },
      'rpa.createBoard': { ok: true, board: { id: 'orders', title: 'orders', revision: 0 } },
    },
  })
  await panel.refresh()
  await flush()
  const form = byId.get('boardsNewForm')
  assert(form.hidden === true, '表单初始应隐藏')

  byId.get('boardsNew').click()
  assert(form.hidden === false, '点新建没展开表单')

  byId.get('boardsNewId').value = 'orders'
  byId.get('boardsNewColumns').value = '订单号，金额'
  byId.get('boardsNewConfirm').click()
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
  const { panel, byId } = makeContext({
    responses: {
      'rpa.listBoards': { ok: true, boards: [] },
      'rpa.createBoard': {
        ok: false,
        code: 'INVALID_INPUT',
        error: 'board already exists: orders',
      },
    },
  })
  await panel.refresh()
  await flush()
  byId.get('boardsNew').click()
  byId.get('boardsNewId').value = 'orders'
  byId.get('boardsNewConfirm').click()
  await flush()
  await flush()

  assert(byId.get('boardsNewForm').hidden === false, '失败却把表单收了，用户得重填一遍')
  assert(textOf(byId.get('boardsNote')).includes('INVALID_INPUT'), '失败没在状态位显示错误码')
})

await checkAsync('坏板：列表里标出来、点了给出错误文案，而不是整栏白屏', async () => {
  const { panel, FakeGrid, byId } = makeContext({
    responses: {
      'rpa.listBoards': {
        ok: true,
        boards: [{ id: 'broken', title: 'broken', rowCount: null, columnCount: null, error: 'board broken is not valid JSON' }],
      },
      'rpa.readBoard': { ok: false, code: 'BOARD_CORRUPT', error: 'board broken is not valid JSON' },
    },
  })
  await panel.refresh()
  await flush()
  const row = byId.get('boardsList').children.find((n) => hasClass(n, 'boardRow'))
  assert(row && hasClass(row, 'error'), '坏板行没标 error')
  assert(textOf(row).includes('读取失败'), '坏板行没写明读取失败')
  assert(FakeGrid.instances.length === 0, '坏板不该建表格实例')
  assert(textOf(byId.get('boardsGrid')).includes('BOARD_CORRUPT'), '表格区没显示错误码')
  assert(textOf(byId.get('boardsNote')).includes('BOARD_CORRUPT'), '状态位没显示错误码')
})

await checkAsync('截断：行数超限时标题栏写明「只显示前 N 行」', async () => {
  const { panel, byId } = makeContext({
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
  await panel.refresh()
  await flush()
  const title = byId.get('boardsTitle')
  assert(textOf(title).includes('8000 行'), '标题没给总行数')
  assert(textOf(title).includes('只显示前 2 行'), '截断没写在脸上')
  assert(hasClass(title, 'warn'), '截断状态没显色')
})

await checkAsync('保存：带上界面读到的 revision，成功后版本号跟着更新', async () => {
  const calls = []
  const statuses = []
  const { panel, FakeGrid, byId } = makeContext({
    calls,
    statuses,
    responses: {
      'rpa.listBoards': {
        ok: true,
        boards: [{ id: 'customer', title: '客户台账', rowCount: 2, columnCount: 3, revision: 7, error: null }],
      },
      'rpa.readBoard': { ok: true, board: BOARD, truncated: false, rowTotal: 2 },
      'rpa.saveBoard': { ok: true, rowCount: 3, revision: 8 },
    },
  })
  await panel.refresh()
  await flush()
  const grid = FakeGrid.instances[0]
  assert(byId.get('boardsSave').disabled === true, '没改就允许保存了')
  assert(panel.isDirty() === false, '没改就标脏')

  grid.emit('cellEdited', {})
  assert(byId.get('boardsSave').disabled === false, '改过之后保存按钮还是灰的')
  assert(panel.isDirty() === true, '改过之后 isDirty 没亮（切页守卫要靠它）')

  grid.addRow({ name: '王五' })
  byId.get('boardsSave').click()
  await flush()
  await flush()

  const saved = calls.filter((c) => c.name === 'rpa.saveBoard')
  assert(saved.length === 1, `saveBoard 调了 ${saved.length} 次`)
  assert(saved[0].args.board_id === 'customer', 'board_id 不对')
  assert(saved[0].args.base_revision === 7, `base_revision 应为 7，实际 ${saved[0].args.base_revision}`)
  assert(saved[0].args.rows.length === 3, `rows 应带 3 行，实际 ${saved[0].args.rows.length}`)
  assert(byId.get('boardsSave').disabled === true, '保存成功后按钮没变灰')
  assert(textOf(byId.get('boardsTitle')).includes('r8'), '标题没更新到新版本号')
  assert(statuses.some((s) => s.includes('r8')), '保存成功没回吐状态简报')
})

await checkAsync('保存冲突：报 BOARD_CONFLICT 并说清两边版本，不静默覆盖、不丢本地编辑', async () => {
  const calls = []
  const { panel, FakeGrid, byId } = makeContext({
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
  await panel.refresh()
  await flush()
  const grid = FakeGrid.instances[0]
  grid.emit('cellEdited', {})
  byId.get('boardsSave').click()
  await flush()
  await flush()

  const note = textOf(byId.get('boardsNote'))
  assert(note.includes('BOARD_CONFLICT'), '没报冲突码')
  assert(note.includes('r11') && note.includes('r7'), `冲突提示没说清两边版本：${note}`)
  assert(byId.get('boardsSave').disabled === false, '冲突后本地编辑被丢弃（按钮变灰）')

  // 再点一次仍带 7：界面没把 revision 偷偷改成磁盘那版（那样第二次就"成功"覆盖了）
  byId.get('boardsSave').click()
  await flush()
  await flush()
  const again = calls.filter((c) => c.name === 'rpa.saveBoard')
  assert(again.length === 2, `saveBoard 应为 2 次，实际 ${again.length}`)
  assert(again[1].args.base_revision === 7, '冲突后 base_revision 被改写成磁盘版本了')
})

await checkAsync('截断的板只读：保存/加行/删行都禁用（保存会删掉没显示的那一半）', async () => {
  const { panel, FakeGrid, byId } = makeContext({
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
  await panel.refresh()
  await flush()
  assert(byId.get('boardsSave').disabled === true, '截断的板还能保存')
  assert(byId.get('boardsAddRow').disabled === true, '截断的板还能加行')
  const grid = FakeGrid.instances[0]
  grid.emit('cellEdited', {})
  assert(byId.get('boardsSave').disabled === true, '截断板改过之后保存按钮亮了')
})

await checkAsync('表格控件缺失：给明确提示，不留白屏', async () => {
  const { panel, FakeGrid, byId } = makeContext({
    tabulator: false,
    responses: {
      'rpa.listBoards': {
        ok: true,
        boards: [{ id: 'customer', title: '客户台账', rowCount: 2, columnCount: 3, revision: 7, error: null }],
      },
      'rpa.readBoard': { ok: true, board: BOARD, truncated: false, rowTotal: 2 },
    },
  })
  await panel.refresh()
  await flush()
  assert(FakeGrid.instances.length === 0, '没有控件却建了实例')
  assert(textOf(byId.get('boardsGrid')).includes('表格控件未加载'), '缺控件时表格区是空的')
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
