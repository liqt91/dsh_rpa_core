// 信息板（board）面板的 UI 契约判据（进默认门禁）。
//
// M118：信息板从编辑器底栏搬到**管理后台页**（它是工作区级资产，不属于任何流程）。
// 实现也顺势从 main.js 抽成 `src/boards/panel.js`：DOM / ppx / 表格控件全注入，
// 所以本判据只跑这一个模块，不再把 5000 行的编辑器灌进沙箱。
//
// M119：渲染层从 Tabulator 换成 VTable（canvas）。判据跟着变了三处：
//   ① 表格不再持有数据——真值在面板的 rows 数组里，替身只要复刻「投影 → 事件 → 回查」；
//   ② **事件参数给的是旧值**（`getCellOriginValue` 才是新值），替身必须照这个来，
//      否则会重犯「编辑看着成功、存下来没变」的假绿；
//   ③ 产物层从 `tabulator-editable` 换成 VTable 的特征串。
//
// 分四层，缺一层都会漏：
//   1. 纯函数层 —— `boardColumns` 把 board.json 的列声明翻成中性列描述：
//      对齐、图片占位、哪些可编辑、结构键排最后；
//   2. 结构层 —— 后台页里信息板面板的容器与样式就位（容器缺一个 = 绑定静默落空）；
//   3. 接线层 —— 最小 DOM shim + 假表格真跑：列表→读板→表格投影、编辑回写、勾选、
//      新增行、视图、字段、批量、保存冲突、截断只读、缺控件降级；
//   4. 产物层 —— dist 里真有 VTable，别又打成「能画不能编辑」的半残版本。
//
// 另有一条防倒退：**编辑器里不许再留 boards 代码**（两处都能写同一块板，revision 会乱）。
import fs from 'node:fs'
import vm from 'node:vm'
import path from 'node:path'

const ROOT = path.resolve(import.meta.dirname, '..')
const GUI = path.join(ROOT, 'apps/editor/gui')
const PANEL = path.join(GUI, 'src/boards/panel.js')
const CELLS = path.join(GUI, 'src/boards/cells.js')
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
const cellsSrc = fs.readFileSync(CELLS, 'utf8')
const html = fs.readFileSync(HTML, 'utf8')
const editorHtml = fs.existsSync(EDITOR_HTML) ? fs.readFileSync(EDITOR_HTML, 'utf8') : ''
const editorMain = fs.existsSync(EDITOR_MAIN) ? fs.readFileSync(EDITOR_MAIN, 'utf8') : ''
const css = fs.readFileSync(CSS, 'utf8')
// CSS 注释里会出现 `}` / `button.primary` 等字样，正则判据必须先看去掉注释的规则本体。
const cssRules = css.replace(/\/\*[\s\S]*?\*\//g, '')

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
    this.style = {}
    this.textContent = ''
    this.value = ''
    this.hidden = false
    this.disabled = false
    // 图片加载：面板预载缩略图靠 `<img>` 元素，src 一设就得回 onload——
    // 替身不回，`open()` 会永远卡在等图那一步（看着像「读取失败」）。
    this._src = ''
    Object.defineProperty(this, 'src', {
      get: () => this._src,
      set: (value) => {
        this._src = String(value)
        if (typeof this.onload === 'function') setTimeout(() => this.onload(), 0)
      },
    })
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
      // 真实 DOM 有 toggle(class, force)，面板用它点亮「分组生效」态。
      // 替身漏了它，面板一调就抛 TypeError —— 症状看着像实现坏了。
      toggle(c, force) {
        const has = self.className.split(/\s+/).includes(c)
        const on = force === undefined ? !has : Boolean(force)
        if (on && !has) this.add(c)
        if (!on && has) this.remove(c)
        return on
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
  remove() {
    if (!this.parent) return
    this.parent.children = this.parent.children.filter((x) => x !== this)
    this.parent = null
  }
  click() { for (const fn of this.handlers.click || []) fn({ type: 'click' }) }
  focus() {}
  querySelector(sel) {
    const cls = sel.replace(/^\./, '')
    return walk(this).find((n) => hasClass(n, cls)) || null
  }
}
function walk(node, out = []) {
  out.push(node)
  for (const child of node.children || []) walk(child, out)
  return out
}
const hasClass = (node, name) => String(node.className).split(/\s+/).includes(name)
const textOf = (node) => walk(node).map((n) => n.textContent).filter(Boolean).join(' ')

/**
 * 假表格：复刻 VTable 的行为里**判据真正依赖**的那几条。
 *
 * ★ 最重要的一条：`change_cell_value` 事件的 `rawValue` / `currentValue` 传的是**旧值**，
 * 此时表格内部已经是新值（`getCellOriginValue` 能读到）。真实控件就是这样——照参数写回，
 * 每次编辑都会写回原值，界面看着成功、存盘什么都没变。替身不复刻这条，判据就永远绿。
 */
class FakeTable {
  constructor(host, config) {
    FakeTable.instances.push(this)
    this.host = host
    this.options = config
    this.records = (config.records || []).slice()
    this.columns = config.columns || []
    this.handlers = {}
    this.released = false
    this.columnHeaderLevelCount = 1
    this.sortState = config.sortState || null
    this.scrollTop = 0
    this.scrollLeft = 0
    this.setRecordsCalls = 0
    this.zoomed = false
    // 单元格在视口里的矩形：行号列 46 宽、表头 40 高——给非零值，
    // 「点小叉」的坐标换算才真的被验到（全 0 的矩形怎么算都命中）。
    this.cellRect = { left: 46, top: 40, width: 160, height: 38 }
  }
  on(event, fn) { (this.handlers[event] ||= []).push(fn) }
  emit(event, ...args) {
    for (const fn of this.handlers[event] || []) fn(...args)
  }
  /** 真控件的行为：先改内部值，再发 change_cell_value（参数是旧值）。 */
  setCellValue(col, row, value) {
    const record = this.getCellOriginRecord(col, row)
    if (!record) return
    const field = this.columns[col - 1]?.field
    if (!field) return
    const oldValue = record[field]
    record[field] = value
    this.emit('change_cell_value', { col, row, rawValue: oldValue, currentValue: oldValue })
  }
  get rowCount() { return this.columnHeaderLevelCount + this.records.length }
  get colCount() { return 1 + this.columns.length }
  getCellOriginRecord(col, row) {
    if (row < this.columnHeaderLevelCount) return null
    return this.records[row - this.columnHeaderLevelCount] || null
  }
  getCellOriginValue(col, row) {
    const record = this.getCellOriginRecord(col, row)
    const field = this.columns[col - 1]?.field
    return record && field ? record[field] : undefined
  }
  getCellRange(col, row) {
    return { start: { col, row }, end: { col, row } }
  }
  getCellRangeRelativeRect() {
    // ★ 照真控件：返回 Rect 形状的 {left, top, width, height}（另带 bounds），
    // 且 top 已含表头——与画布上 MouseEvent.offsetY 同一坐标系。
    // 早期替身回 {bounds:{...}} 又让面板手工加表头，真机上「点缩略图」静默落空。
    return this.cellRect
  }
  setRecords(records) {
    this.setRecordsCalls += 1
    this.records = records.slice()
    // 真控件换数据后会重画；替身只把投影记下来。
    this.projected = records.slice()
  }
  scrollToCell() {}
  startEditCell() {}
  release() { this.released = true }
}
FakeTable.instances = []

/** FileReader 替身：真实现只做「读成 data URL」，这里给固定结果并异步回调。 */
class FakeFileReader {
  readAsDataURL(file) {
    this.result = (file && file.dataUrl) || 'data:image/png;base64,AAAA'
    setTimeout(() => this.onload && this.onload(), 0)
  }
}

function makeCellsStub() {
  const layout = () => ({ rootContainer: null, renderDefault: true })
  return {
    tag: layout,
    multiTag: layout,
    check: layout,
    progress: layout,
    image: layout,
    addRow: () => layout,
  }
}

function makeContext({ tableKit = true, calls = [], responses = {}, statuses = [], confirmValue = true } = {}) {
  // ★ 每个上下文一份干净的实例账本。`instances` 是模块级的，不清空的话后面每个用例的
  // `instances[0]` 拿到的都是**第一个用例**建的表格——值注进旧表、断言看着真、其实全假。
  // （首版就栽在这：13 条接线用例集体红，红的原因全在这里，不是实现坏了。）
  FakeTable.instances.length = 0
  const byId = new Map()
  const docHandlers = {}
  const buttons = [
    'boardsRefresh', 'boardsNew', 'boardsNewConfirm', 'boardsNewCancel',
    'boardsAddRow', 'boardsDeleteRow', 'boardsSave', 'boardsRevert', 'boardsClearView',
    'boardsViewNew', 'boardsFieldNew', 'boardsBulkClear', 'boardsOpenDetail',
  ]
  // 预览层挂在 #panel-boards 上（不是 body）：不预建它，「点开预览」就没地方挂。
  byId.set('panel-boards', new El('section'))
  const inputs = ['boardsNewName', 'boardsFilter', 'boardsGroupBy']
  const containers = [
    'boardsNewForm', 'boardsList', 'boardsTitle', 'boardsGrid', 'boardsNote',
    'boardsDetail', 'boardsViews', 'boardsField', 'boardsBulk', 'boardsBulkCount',
    'boardsGroupField', 'boardsStatusRows', 'boardsStatusSel',
  ]
  for (const id of [...buttons, ...inputs, ...containers, 'boardsCount']) {
    const tag = buttons.includes(id) ? 'button' : inputs.includes(id) ? 'input' : 'div'
    const node = new El(tag)
    node.id = id
    byId.set(id, node)
    if (id === 'boardsNewForm' || id === 'boardsBulk') node.hidden = true
  }

  const sandbox = {
    document: {
      querySelector: (sel) => {
        if (sel === '#panel-boards') {
          byId.set('panel-boards', byId.get('panel-boards') || new El('section'))
          return byId.get('panel-boards')
        }
        return sel.startsWith('#') ? byId.get(sel.slice(1)) || null : null
      },
      createElement: (tag) => new El(tag),
      addEventListener: (type, fn) => (docHandlers[type] ||= []).push(fn),
      defaultView: { confirm: () => confirmValue, prompt: () => '新视图' },
    },
    FileReader: FakeFileReader,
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
    setTimeout,
    clearTimeout,
  }
  if (tableKit) {
    sandbox.tableKit = {
      ListTable: FakeTable,
      themes: { DEFAULT: { extends: (patch) => ({ ...patch }) } },
      editors: { InputEditor: class InputEditor {} },
      cells: makeCellsStub(),
      typeIcon: () => '<svg></svg>',
    }
  }

  const ctx = vm.createContext(sandbox)
  // 模块是 ESM；沙箱里当脚本跑，所以剥掉 `export ` 前缀。
  // 只剥关键字、不改实现：判据跑的就是浏览器里那份代码，不是另一份拷贝。
  const runnable = panelSrc.replace(/^export\s+/gm, '')
  vm.runInContext(runnable, ctx, { filename: 'boards/panel.js' })
  vm.runInContext(
    'globalThis.panel = createBoardsPanel({ document, ppx, tableKit: globalThis.tableKit, onStatus })',
    ctx,
  )
  return {
    ctx,
    run: (expr) => vm.runInContext(expr, ctx),
    panel: sandbox.panel,
    calls,
    FakeTable,
    byId,
    // 粘贴图片挂在 document 上（canvas 不持焦点，挂容器收不到 Ctrl+V）。
    emitDoc: (type, event) => {
      for (const fn of docHandlers[type] || []) fn(event)
    },
  }
}

const flush = () => new Promise((resolve) => setImmediate(resolve))

const BOARD = {
  schema_version: 2,
  id: 'customer',
  title: '客户台账',
  revision: 7,
  columns: [
    { key: 'name', label: '姓名', type: 'text', width: 120 },
    { key: 'age', label: '年龄', type: 'number' },
    { key: 'state', label: '状态', type: 'select', options: ['新客', '老客'] },
    { key: 'tags', label: '标签', type: 'multiselect', options: ['重点', '跟进'] },
    { key: 'shot', label: '截图', type: 'image', width: 160 },
    { key: 'doc', label: '合同', type: 'file' },
  ],
  views: [
    { id: 'all', name: '全部', filter: '', groupBy: null, hidden: [], sort: [] },
    { id: 'short', name: '只看张三', filter: '张', groupBy: null, hidden: [], sort: [] },
  ],
  activeView: 'all',
  rows: [
    { _id: 'r-1', _source: 'flowA', _at: '2026-11-30T06:00:00+00:00', name: '张三', age: 30, state: '新客' },
    {
      _id: 'r-2',
      _source: 'flowB',
      _at: '2026-11-30T06:01:00+00:00',
      name: '李四',
      age: 28,
      state: '老客',
      // 附件值是数组：一格多个附件，不是「后贴的盖掉先贴的」。
      shot: ['abc1234567890abc.png'],
      doc: ['0123456789abcdef.pdf', '1111111111111111.xlsx'],
    },
  ],
  updated_at: '2026-11-30T06:01:00+00:00',
}

/** 起一个「列表 1 块 + 读板成功」的上下文，省掉每个用例重复摊开。 */
async function bootBoard(options = {}) {
  const ctx = makeContext({
    calls: options.calls,
    statuses: options.statuses,
    confirmValue: options.confirmValue,
    responses: {
      'rpa.listBoards': {
        ok: true,
        boards: [{ id: 'customer', title: '客户台账', rowCount: 2, columnCount: 4, revision: 7, error: null }],
      },
      'rpa.readBoard': { ok: true, board: BOARD, truncated: false, rowTotal: 2 },
      ...(options.responses || {}),
    },
  })
  await ctx.panel.refresh()
  await flush()
  return ctx
}

// ---------- 1. 纯函数层 ----------
check('boardColumns：列声明 → 中性列描述，末尾固定带「来源 / 添加时间」两个系统列', () => {
  const { run } = makeContext()
  const cols = run('boardColumns')(BOARD.columns)
  // 6 业务列 + 2 系统列（M122：用户拍板把溯源字段拿回表格）
  assert(cols.length === 8, `应有 8 列（6 业务 + 2 系统），实际 ${cols.length}`)
  assert(cols[0].key === 'name' && cols[0].label === '姓名', '首列 key/名称不对')
  assert(cols[0].width === 120, '列宽没透传')
  assert(cols[1].align === 'right', '数字列没右对齐')
  assert(cols[2].align === 'left', '文本型列不该右对齐')
  assert(cols[4].kind === 'image', '图片列没标成 image 画法')
  assert(cols[5].kind === 'file', '文件列没标成 file 画法')
  assert(!cols[5].editable, '文件列不该进格子编辑器（走粘贴）')
  assert(cols[2].kind === 'tag', '单选列没标成 tag 画法')
  assert(cols[3].kind === 'multiTag', '多选列没标成 multiTag 画法')
  assert(cols[0].minWidth === 100, '缺最小可点宽度')
  // 列宽默认 150（用户没拖过的列也有确定宽度，不靠 autoFillWidth 摊）。
  assert(cols[1].width === 150, `默认列宽不对：${cols[1].width}`)
  // 系统列：只读、跟在业务列后面、有独立默认宽；可在表头抽屉里隐藏。
  const last = cols.slice(-2)
  assert(last[0].key === '_source' && last[0].label === '来源', `倒数第二列应是「来源」：${last[0].key}`)
  assert(last[1].key === '_at' && last[1].label === '添加时间', `末列应是「添加时间」：${last[1].key}`)
  for (const col of last) {
    assert(col.system === true, `${col.key} 没标 system（表头抽屉会当成可改名字段的）`)
    assert(col.editable === false, `${col.key} 不该可编辑`)
    assert(col.width > 0, `${col.key} 缺默认宽`)
  }
})

check('boardColumns：图片列与 editable:false 一律不可编辑，单选/多选都带选项', () => {
  const { run } = makeContext()
  const cols = run('boardColumns')([
    { key: 'a', type: 'text' },
    { key: 'b', type: 'number' },
    { key: 'c', type: 'boolean' },
    { key: 'd', type: 'select', options: ['x', 'y'] },
    { key: 'e', type: 'image' },
    { key: 'f', type: 'text', editable: false },
    { key: 'g', type: 'multiselect', options: ['p', 'q'] },
  ])
  assert(cols[0].editable === true, 'text 列应可编辑')
  assert(cols[2].kind === 'check', 'boolean 列没有勾选画法')
  assert(JSON.stringify(cols[3].options) === '["x","y"]', 'select 列没把 options 带上')
  assert(!cols[4].editable, 'image 列不该可编辑')
  assert(!cols[5].editable, 'editable:false 的列被开放编辑了')
  assert(JSON.stringify(cols[6].options) === '["p","q"]', '多选列没把 options 带上')
  // 声明几列就出几列，外加固定的两个系统列。
  assert(cols.length === 9, `表格列应是 7 业务 + 2 系统，实际 ${cols.length}`)
})

check('autoColumnKey：列名派生存储键，中文保留、重名加序号、标点被吃掉', () => {
  const { run } = makeContext()
  const key = run('autoColumnKey')
  assert(key('客户名称') === '客户名称', `中文列名没直接当 key：${key('客户名称')}`)
  assert(key(' 订单 号 ') === '订单_号', `空白没收敛成下划线：${key(' 订单 号 ')}`)
  // 派生 key 不许以 `_` 开头（后端把 `_` 前缀留给结构键）
  assert(!key('_内部').startsWith('_'), `派生出了保留前缀的 key：${key('_内部')}`)
  assert(key('金额/元') === '金额元', `标点没被吃掉：${key('金额/元')}`)
  assert(key('') === 'col', `空列名没兜底：${key('')}`)
  assert(key('标签', ['标签']) === '标签-2', `重名没加序号：${key('标签', ['标签'])}`)
  assert(key('标签', ['标签', '标签-2']) === '标签-3', '连续重名只跳了一格')
})

check('parseOptions：逗号分隔去重，中英文逗号都认', () => {
  const { run } = makeContext()
  const parse = run('parseOptions')
  assert(JSON.stringify(parse('新客, 老客')) === '["新客","老客"]', '英文逗号解析不对')
  assert(parse('新客，老客').length === 2, '中文逗号没认')
  assert(parse('新客, 新客 , 老客').length === 2, '重复选项没去重')
  assert(parse('').length === 0, '空串应得空数组')
})

check('hitAttachment：每个附件有自己的小叉；点在附件中间是「看」不是「删」', () => {
  const { run } = makeContext()
  const hit = run('hitAttachment')
  const rect = { left: 46, top: 40, width: 200, height: 38 }
  // 第一个附件 x=6..40，第二个 x=40..74；小叉在附件左上（附件行内居中，top=4）
  assert(JSON.stringify(hit(rect, { offsetX: 46 + 10, offsetY: 40 + 6 }, 2)) === '{"index":0,"remove":true}', '第一个附件的小叉没命中')
  assert(JSON.stringify(hit(rect, { offsetX: 46 + 24, offsetY: 40 + 26 }, 2)) === '{"index":0,"remove":false}', '点在附件中间被当成删了')
  assert(JSON.stringify(hit(rect, { offsetX: 46 + 44, offsetY: 40 + 6 }, 2)) === '{"index":1,"remove":true}', '第二个附件的小叉没命中')
  assert(hit(rect, { offsetX: 46, offsetY: 20 }, 2) === null, '表头/格子外也算进来了')
  assert(hit(null, { offsetX: 50, offsetY: 44 }, 2) === null, '没有格子矩形时不该有命中')
  assert(hit(rect, { offsetX: 50, offsetY: 44 }, 0) === null, '空格子不该有命中')
})

check('attachmentNames：数组原样、字符串收成一项、空值回空数组', () => {
  const { run } = makeContext()
  const names = run('attachmentNames')
  assert(JSON.stringify(names(['a.png', 'b.png'])) === '["a.png","b.png"]', '数组被改了')
  assert(JSON.stringify(names('a.png')) === '["a.png"]', '字符串（流程 append 的旧值）没收成一项')
  assert(JSON.stringify(names('')) === '[]' && JSON.stringify(names(null)) === '[]', '空值应回空数组')
})

check('clipboardFiles：一次可粘多个；图片列只收图片，文件列全收', () => {
  const { run } = makeContext()
  const pick = run('clipboardFiles')
  const a = { name: 'a.png' }
  const b = { name: 'b.png' }
  const pdf = { name: 'c.pdf' }
  const items = [
    { kind: 'string', type: 'text/plain' },
    { kind: 'file', type: 'image/png', getAsFile: () => a },
    { kind: 'file', type: 'image/png', getAsFile: () => b },
    { kind: 'file', type: 'application/pdf', getAsFile: () => pdf },
  ]
  assert(pick(items, 'image').length === 2, `一次粘多张图没都收下：${pick(items, 'image').length}`)
  assert(pick(items, 'any').length === 3, '文件列把 PDF 挡掉了')
  assert(pick([{ kind: 'string', type: 'text/plain' }], 'image').length === 0, '文本粘贴被当成附件了')
})

// ---------- 2. 结构层 ----------
check('结构层：后台页有信息板面板，左列表 + 右表格的容器齐全', () => {
  const start = html.indexOf('id="panel-boards"')
  assert(start >= 0, '后台页缺 #panel-boards（信息板入口）')
  const panel = html.slice(start)
  for (const id of [
    'boardsRefresh', 'boardsNew', 'boardsNewForm', 'boardsNewName',
    'boardsNewConfirm', 'boardsNewCancel', 'boardsList', 'boardsTitle', 'boardsGrid',
    'boardsNote', 'boardsAddRow', 'boardsDeleteRow', 'boardsSave', 'boardsRevert',
    'boardsFilter', 'boardsGroupBy', 'boardsClearView', 'boardsDetail',
    'boardsViews', 'boardsViewNew', 'boardsFieldNew', 'boardsField', 'boardsOpenDetail',
    'boardsGroupField', 'boardsStatusRows', 'boardsStatusSel',
  ]) {
    assert(panel.includes(`id="${id}"`), `信息板面板缺 #${id}`)
  }
  assert(!panel.includes('id="boardsNewId"'), '还在让用户填板 id：id 应由后端自动维护')
  // 新建只填表名：列 key / 列名 / 列宽都不是这一屏的事。
  assert(!panel.includes('id="boardsNewColumns"'), '新建表单还在让人填列名（只该填表名）')
  assert(panel.indexOf('id="boardsGrid"') > panel.indexOf('id="boardsList"'), '表格排在列表之前')
  // 分组是独立功能：下拉必须包在带「分组」文字的控件里，不能是裸 select。
  const groupStart = panel.indexOf('class="boardsGroupField"')
  const groupSelect = panel.indexOf('id="boardsGroupBy"')
  assert(groupStart >= 0, '分组控件没有独立外壳（缺 .boardsGroupField）')
  assert(groupStart < groupSelect && groupSelect - groupStart < 600, '分组下拉没包在 .boardsGroupField 里')
  assert(panel.slice(groupStart, groupSelect).includes('分组'), '分组控件上没有「分组」文字')
  // 表头入口的文案：用户改的是表头，不是抽象的「字段」。
  const fieldBtn = panel.slice(panel.indexOf('id="boardsFieldNew"') - 60, panel.indexOf('id="boardsFieldNew"') + 80)
  assert(fieldBtn.includes('编辑表头'), `表头入口还叫「字段」：${fieldBtn}`)
})

check('样式层：左栏固定宽、表格区独立滚动（不是整页被撑开）', () => {
  for (const needle of [
    '.boardsPanel',
    '.boardsSide',
    '.boardsList',
    '.boardsGrid',
    '.boardsTools',
    '.boardViewTab.active',
    '.boardsDetail[hidden]',
    '.boardsTitle.warn',
    // M119：自绘表格后，编辑器与字段开关是新的 DOM 层，样式缺了就看不见选项。
    '.boardCellEditor',
    '.boardCellOption',
    '.boardsFieldEye',
    // M120：多选编辑器要换行、表单里被条件隐藏的行要真的不显示（flex 会忽略 [hidden]）。
    '.boardCellEditor.multi',
    '.boardsDetailRow[hidden]',
    '.boardsDetailThumb',
    // M121：附件预览层（DOM，不是 canvas）。缺样式的话预览会铺满页面没有遮罩。
    '.boardsViewer',
    '.boardsViewerMask',
    '.boardsViewerImage',
    '.boardsDetailAssets',
  ]) {
    assert(css.includes(needle), `style.css 缺 ${needle}`)
  }
  assert(/\.boardsSide\s*\{[^}]*flex:\s*0 0 216px/.test(css), '左栏不是固定宽，表格会被挤没')
  assert(/\.boardsGrid\s*\{[^}]*min-height:\s*0/.test(css), '表格区没给 min-height:0，撑不开滚动')
})

check('样式层：保存按钮白字压得住全局主按钮，工具条按钮不拆行', () => {
  // 全局 `button.primary:not(:disabled)` 带 :not，权重高于 `.boardsHeadBar .primary`；
  // 只在后者写 color:#fff 是假绿：浏览器实际渲染的是蓝底绿字。
  assert(
    /\.boardsHeadBar\s+button\.primary:not\(:disabled\)[^}]*color:\s*#fff/.test(cssRules),
    '保存按钮的白字没用同等权重覆盖全局主按钮（蓝底绿字看不清）',
  )
  assert(
    !/\.boardsHeadBar\s+\.primary\s*\{/.test(cssRules),
    '还在用低权重的 .boardsHeadBar .primary 写实心主按钮',
  )
  const tools = cssRules.match(/\.boardsTools\s*\{[^}]*\}/)?.[0] || ''
  assert(/flex-wrap:\s*wrap/.test(tools), '工具条不许换行，窄屏会把按钮挤变形')
  const toolBtn = cssRules.match(/\.boardsTools\s+button\s*\{[^}]*\}/)?.[0] || ''
  assert(/white-space:\s*nowrap/.test(toolBtn), '工具条按钮没禁换行，「+ 视图」会拆成两行')
  const headBtn = cssRules.match(/\.boardsHeadBar\s+button\s*\{[^}]*\}/)?.[0] || ''
  assert(/white-space:\s*nowrap/.test(headBtn), '板头按钮文字会拆行')
  const hint = cssRules.match(/\.boardsHint\s*\{[^}]*\}/)?.[0] || ''
  assert(!/white-space:\s*nowrap/.test(hint), '提示文字还霸占整行，仍会挤压按钮')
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

await checkAsync('列表渲染 → 点一行拉 readBoard → 表格拿到投影数据与列', async () => {
  const calls = []
  const ctx = await bootBoard({ calls })
  const { panel, FakeTable, byId } = ctx

  const list = byId.get('boardsList')
  const rows = list.children.filter((n) => hasClass(n, 'boardRow'))
  assert(rows.length === 1, `列表应有 1 行，实际 ${rows.length}`)
  assert(textOf(rows[0]).includes('客户台账'), '列表行没显示标题')
  assert(textOf(rows[0]).includes('2 行'), '列表行没显示行数')

  const read = calls.filter((c) => c.name === 'rpa.readBoard')
  assert(read.length === 1, `首屏应自动读第一块板（readBoard ${read.length} 次）`)
  assert(read[0].args.board_id === 'customer', `readBoard 参数不对：${JSON.stringify(read[0].args)}`)

  const grid = FakeTable.instances[0]
  assert(grid, '没创建表格实例')
  // 状态栏默认口径：数据真值行数 + 未选择（占位行不算一条记录）。
  assert(textOf(byId.get('boardsStatusRows')).includes('2 条记录'), `状态栏行数不对：${textOf(byId.get('boardsStatusRows'))}`)
  assert(textOf(byId.get('boardsStatusSel')).includes('未选择'), '状态栏初始不是「未选择」')
  // 投影 = 2 行业务数据 + 底部「+ 新增记录」占位行
  assert(grid.options.records.length === 3, `投影应有 3 行（2 数据 + 占位），实际 ${grid.options.records.length}`)
  assert(grid.options.records[2].__add === true, '末尾没有「+ 新增记录」占位行')
  assert(grid.columns.length === 8, `表格收到 ${grid.columns.length} 列，应为 8（6 业务 + 2 系统）`)
  assert(grid.columns[0].field === 'name', '列顺序不对')
  assert(typeof grid.columns[0].customLayout === 'function', '业务列没有自定义画法（标签/勾选框全靠它）')
  assert(Array.isArray(grid.columns[0].headerIcon), '列头没有字段类型图标')
  // 列少时必须撑满容器：不然表格画成内容宽度，右边一大片空白，看着像老式数据表。
  // M121：列宽不再撑满容器——autoFillWidth 会把剩余空间摊回各列，用户拖出来的宽度
  // 当场被吃掉。每列默认 150、表头可拖（下面「列宽」那条用例盯落盘）。
  assert(grid.options.autoFillWidth === false, '表格还在撑满容器（拖列宽会被摊回去）')
  // 行号列 = 批量勾选入口，表头那个框负责全选
  assert(grid.options.rowSeriesNumber?.cellType === 'checkbox', '行号列没给勾选框，批量选行没有入口')
  assert(grid.options.rowSeriesNumber?.headerType === 'checkbox', '表头没有全选框')
  assert(panel.rows().length === 2, '数据真值应为 2 行')
})

await checkAsync('编辑回写：事件参数是旧值，真值必须从表格里读', async () => {
  const { panel, FakeTable } = await bootBoard()
  const grid = FakeTable.instances[0]
  const before = panel.rows()[0].name
  assert(before === '张三', `初始值不对：${before}`)

  // 复刻 VTable：内部已更新成新值，事件参数仍是旧值
  const projected = grid.records[0]
  projected.name = '张三改'
  grid.emit('change_cell_value', { col: 1, row: 1, rawValue: '张三', currentValue: '张三' })

  const after = panel.rows()[0].name
  assert(after === '张三改', `编辑没写回真值（还是 ${after}）——照事件参数写回就会写成旧值`)
  assert(true, '')
})

await checkAsync('编辑回写：数字列收回成 number，不把 "3" 当字符串存盘', async () => {
  const { panel, FakeTable } = await bootBoard()
  const grid = FakeTable.instances[0]
  grid.records[0].age = '42'
  grid.emit('change_cell_value', { col: 2, row: 1, rawValue: 30, currentValue: 30 })
  assert(panel.rows()[0].age === 42, `数字列存成了 ${typeof panel.rows()[0].age}：${panel.rows()[0].age}`)
})

await checkAsync('勾选：点行号列复选框 → 批量条出现，删除只作用于选中的行', async () => {
  const { panel, FakeTable, byId } = await bootBoard()
  const grid = FakeTable.instances[0]
  assert(byId.get('boardsBulk').hidden === true, '没选中行时批量条应隐藏')

  grid.emit('checkbox_state_change', { col: 0, row: 1, checked: true })
  assert(byId.get('boardsBulk').hidden === false, '勾选后批量条没出现')
  assert(textOf(byId.get('boardsBulkCount')).includes('1'), '批量条没显示选中数')
  // 状态栏跟批量条同一口径：选中数要一起变。
  assert(textOf(byId.get('boardsStatusSel')).includes('已选 1 行'), `状态栏没显示选中数：${textOf(byId.get('boardsStatusSel'))}`)
  assert(byId.get('boardsDeleteRow').disabled === false, '勾选后删除按钮仍禁用')
  assert(byId.get('boardsOpenDetail').disabled === false, '只选了一行，记录卡按钮却不可用')

  byId.get('boardsDeleteRow').handlers.click[0]()
  await flush()
  assert(panel.rows().length === 1, `删除没生效：剩 ${panel.rows().length} 行`)
  assert(grid.records.length === 2, `投影应剩 1 数据 + 1 占位，实际 ${grid.records.length}`)
  assert(byId.get('boardsBulk').hidden === true, '删除后批量条没收起')
  assert(textOf(byId.get('boardsStatusSel')).includes('未选择'), '删完状态栏还挂着选中数')
  assert(textOf(byId.get('boardsStatusRows')).includes('1 条记录'), `状态栏行数没跟着删：${textOf(byId.get('boardsStatusRows'))}`)
})

await checkAsync('新增行：点底部占位行就加一行，占位行不进数据真值', async () => {
  const { panel, FakeTable } = await bootBoard()
  const grid = FakeTable.instances[0]
  const placeholder = grid.records.length - 1
  assert(grid.records[placeholder].__add === true, '夹具里占位行不在末尾')
  grid.emit('click_cell', { col: 1, row: placeholder + grid.columnHeaderLevelCount })
  await flush()
  assert(panel.rows().length === 3, `点新增行没加数据，实际 ${panel.rows().length} 行`)
  assert(panel.rows().every((row) => !row.__add), '占位行被写进了数据真值')
})

await checkAsync('视图：切视图只改筛选，不碰数据真值，并把 activeView 落盘', async () => {
  const calls = []
  const ctx = await bootBoard({
    calls,
    responses: {
      'rpa.saveBoardView': ({ views, active_view }) => ({ ok: true, revision: 8, views, activeView: active_view }),
    },
  })
  const { panel, FakeTable, byId } = ctx
  const grid = FakeTable.instances[0]
  const rowsBefore = JSON.stringify(panel.rows())

  const tabs = byId.get('boardsViews').children.filter((node) => hasClass(node, 'boardViewTab'))
  assert(tabs.length === 2, `应有 2 个视图 tab，实际 ${tabs.length}`)
  const setRecordsBefore = grid.setRecordsCalls
  tabs[1].click()
  await flush()
  await flush()

  assert(JSON.stringify(panel.rows()) === rowsBefore, '切视图改了数据真值：看法改动碰到了 rows')
  assert(grid.setRecordsCalls > setRecordsBefore, '切视图后没有重新投影（筛选没生效）')
  const projected = grid.records.filter((row) => !row.__add)
  assert(projected.length === 1 && projected[0].name === '张三', `筛选没生效：投影 ${JSON.stringify(projected.map((r) => r.name))}`)
  const saved = calls.filter((item) => item.name === 'rpa.saveBoardView')
  assert(saved.length === 1, `saveBoardView 调了 ${saved.length} 次`)
  assert(saved[0].args.active_view === 'short', `activeView 不对：${JSON.stringify(saved[0].args)}`)
  assert(saved[0].args.base_revision === 7, '视图保存没带 base_revision')
  assert(!('rows' in saved[0].args), '视图 RPC 不该上传 rows')
})

await checkAsync('默认不分组：打开板子就是平铺，分组只能显式选', async () => {
  const { FakeTable, byId } = await bootBoard()
  const group = byId.get('boardsGroupBy')
  // ① 下拉停在「不分组」：默认值必须是空串，不能自动取第一列。
  assert(group.value === '', `分组默认值应是空串（不分组），实际 ${JSON.stringify(group.value)}`)
  assert(textOf(group.children[0]) === '不分组', `首个选项应是「不分组」，实际 ${textOf(group.children[0])}`)
  // ② 表格构造参数里不该有 groupConfig —— 有就是默认按某列分组了。
  const grid = FakeTable.instances[0]
  assert(!grid.options.groupConfig, `默认就带了分组配置：${JSON.stringify(grid.options.groupConfig)}`)
  // ③ 分组是带文字的独立控件（结构层另有断言），生效态由 .on 表达。
  const field = byId.get('boardsGroupField')
  assert(!hasClass(field, 'on'), '没分组却点亮了分组态')
  // ④ 不分组时冻结行号列（=勾选列宽度固定、拖不动）
  assert(grid.options.frozenColCount === 1, `不分组时应冻结行号列：${grid.options.frozenColCount}`)
  assert(grid.options.rowSeriesNumber.width === 46, '行号列宽度不该变')
  assert(!grid.options.groupTitleStyle, '没分组时不该给分组头样式')
  // groupTitleStyle 挂在 **theme** 上（VTable 的 ts-types/theme.d.ts），不是顶层 option。
  assert(!grid.options.theme?.groupTitleStyle, '没分组时 theme 里不该有分组头样式')
})

await checkAsync('分组：不冻结勾选列（标题铺满整行），分组头有底色与加粗', async () => {
  const { byId, FakeTable } = await bootBoard()
  const group = byId.get('boardsGroupBy')
  group.value = 'state'
  group.handlers.change[0]()
  await flush()
  const grid = FakeTable.instances.at(-1)
  assert(grid.options.groupConfig?.groupBy?.[0] === 'state', '分组字段没接上')
  // 冻结勾选列会把分组标题挤到右侧、左边那条竖线压在标题上——用户报的就是这个。
  assert(grid.options.frozenColCount === 0, `分组时还冻结勾选列：${grid.options.frozenColCount}`)
  const style = grid.options.theme?.groupTitleStyle
  assert(style, '分组头没有专属样式（theme.groupTitleStyle）——分组行和普通行长一样，看不出分了组')
  assert(style.fontWeight >= 600, '分组头没加粗')
  assert(style.bgColor && style.bgColor !== '#ffffff', '分组头没底色')
})

await checkAsync('视图：分组是构造参数，换分组必须重建表格', async () => {
  const { panel, FakeTable, byId } = await bootBoard()
  const first = FakeTable.instances[0]
  const group = byId.get('boardsGroupBy')
  group.value = 'state'
  group.handlers.change[0]()
  await flush()
  const second = FakeTable.instances[1]
  assert(second && second !== first, '换分组没重建表格实例（VTable 的分组是构造参数）')
  assert(first.released === true, '旧表格实例没释放（canvas 会叠着）')
  assert(Array.isArray(second.options.groupConfig?.groupBy), '重建后的表格没带分组配置')
  assert(second.options.groupConfig.groupBy[0] === 'state', '分组字段不对')
  assert(panel.rows().length === 2, '分组不该动数据真值')
  assert(hasClass(byId.get('boardsGroupField'), 'on'), '分组生效了但控件没点亮（看不出现在有分组）')
})

await checkAsync('编辑表头：抽屉列出全部字段，隐藏列走视图并重建表格', async () => {
  const { panel, FakeTable, byId } = await bootBoard({
    responses: { 'rpa.saveBoardView': ({ views }) => ({ ok: true, revision: 8, views, activeView: 'all' }) },
  })
  byId.get('boardsFieldNew').handlers.click[0]()
  const field = byId.get('boardsField')
  assert(field.hidden === false, '「编辑表头」按钮没打开抽屉')
  const title = textOf(field).split(' ')[0]
  assert(textOf(field).includes('表头字段编辑'), `抽屉标题不对：${title}`)
  const items = walk(field).filter((node) => hasClass(node, 'boardsFieldItem'))
  // 抽屉列的是**表里全部字段**：业务列 + 来源/添加时间（系统列）+ 末尾「＋ 表头字段」。
  const expected = BOARD.columns.length + 3
  assert(items.length === expected, `字段列表应是 ${expected} 项（${BOARD.columns.length} 业务 + 2 系统 + 新增），实际 ${items.length}`)
  assert(items.some((node) => textOf(node).includes('文本')), '字段列表没标出类型')
  assert(textOf(items.at(-1)).includes('表头字段'), `新增入口文案不对：${textOf(items.at(-1))}`)

  const eyes = walk(field).filter((node) => hasClass(node, 'boardsFieldEye'))
  assert(eyes.length === BOARD.columns.length + 2, `每个字段一个显隐开关，实际 ${eyes.length}`)
  // 系统列可以隐藏（走视图），但不能改名/删除：点进去只见说明文字。
  const sys = items.find((node) => node.dataset?.fieldKey === '_source')
  assert(sys, '字段列表里没有「来源」')
  sys.click()
  assert(textOf(field).includes('系统自带的默认列'), '系统列没有只读说明')
  assert(!walk(field).some((n) => n.dataset?.field === 'label'), '系统列还给列名输入框（能改名）')
  // 回到普通字段，继续验隐藏
  items[0].click()
  const before = FakeTable.instances.length
  eyes[0].handlers.click[0]({ stopPropagation() {} })
  await flush()
  assert(FakeTable.instances.length === before + 1, '隐藏列没重建表格（VTable 删列只能重建）')
  const latest = FakeTable.instances.at(-1)
  assert(!latest.columns.some((col) => col.field === 'name'), '隐藏的列还在表格里')
  assert(panel.rows().length === 2, '隐藏列不该动数据真值')
})

await checkAsync('编辑表头：只填列名，key 自动派生且保留列宽，表单不出 key/列宽', async () => {
  const calls = []
  const ctx = await bootBoard({
    calls,
    responses: {
      'rpa.saveBoardSchema': ({ columns }) => ({ ok: true, revision: 8, columns, views: BOARD.views }),
    },
  })
  const { byId } = ctx
  byId.get('boardsFieldNew').handlers.click[0]()
  const field = byId.get('boardsField')
  // 用户实际走的路：点「编辑表头」→ 抽屉列出全部字段 → 点「姓名」才是改这一列。
  const items = walk(field).filter((node) => hasClass(node, 'boardsFieldItem'))
  items[0].click()
  const all = walk(field)
  const input = (name) => all.find((node) => node.dataset && node.dataset.field === name)
  assert(input('label'), '表单缺「列名」输入')
  // 列 key 与列宽都不该出现在界面上：一个是存储细节，一个靠表头拖动。
  assert(!input('key'), '表单还在让人填列 key（应由列名派生）')
  assert(!input('width'), '表单还在让人填列宽（应直接在表头拖）')
  input('label').value = '客户名'
  const saveBtn = all.find((node) => node.tagName === 'BUTTON' && textOf(node) === '保存')
  assert(saveBtn, '表单缺「保存」按钮')
  saveBtn.handlers.click[0]()
  await flush()
  await flush()

  const rpc = calls.filter((item) => item.name === 'rpa.saveBoardSchema')
  assert(rpc.length === 1, `saveBoardSchema 调了 ${rpc.length} 次`)
  const first = rpc[0].args.columns[0]
  assert(first.label === '客户名', `列名没透传：${JSON.stringify(first)}`)
  assert(first.key === 'name', `改列名把存储键也改了：${first.key}（等于丢掉这一列的值）`)
  assert(first.width === 120, `保存时丢了列宽：${JSON.stringify(first)}`)
  assert(rpc[0].args.base_revision === 7, '表头保存没带 base_revision')
  assert(!('rows' in rpc[0].args), '表头 RPC 不该上传 rows')
  // M123 追加：保存后抽屉不关（用户可能接着改下一个字段）
  assert(field.hidden === false, '保存成功后抽屉被关了')
})

await checkAsync('编辑表头：选项只在单选/多选出现，多选落成数组', async () => {
  const calls = []
  const ctx = await bootBoard({
    calls,
    responses: {
      'rpa.saveBoardSchema': ({ columns }) => ({ ok: true, revision: 8, columns, views: BOARD.views }),
    },
  })
  const { byId } = ctx
  byId.get('boardsFieldNew').handlers.click[0]()
  const field = byId.get('boardsField')
  const all = () => walk(field)
  const find = (name) => all().find((node) => node.dataset && node.dataset.field === name)
  const addBtn = all().filter((node) => hasClass(node, 'boardsFieldItem')).at(-1)
  addBtn.click()
  const optionsRow = find('optionsRow')
  assert(optionsRow, '表单缺「选项」行（单选/多选要用）')
  assert(optionsRow.hidden === true, '文本类型也显示「选项」：用户会以为填了能生效')
  find('label').value = '标签'
  find('type').value = 'multiselect'
  find('type').handlers.change[0]()
  assert(optionsRow.hidden === false, '切到多选后「选项」没出现')
  find('options').value = '重点, 跟进，重点'
  const saveBtn = all().find((node) => node.tagName === 'BUTTON' && textOf(node) === '保存')
  saveBtn.handlers.click[0]()
  await flush()
  await flush()

  const rpc = calls.filter((item) => item.name === 'rpa.saveBoardSchema')
  const added = rpc[0].args.columns.at(-1)
  assert(added.type === 'multiselect', `类型没透传：${JSON.stringify(added)}`)
  assert(added.key === '标签', `key 没从列名派生：${added.key}`)
  assert(JSON.stringify(added.options) === '["重点","跟进"]', `选项没去重/没解析：${JSON.stringify(added.options)}`)
})

await checkAsync('新建板：只填表名，id 与列都交给后端，createBoard 成功重拉列表', async () => {
  const calls = []
  const { panel, byId } = makeContext({
    calls,
    responses: {
      'rpa.listBoards': { ok: true, boards: [] },
      'rpa.createBoard': { ok: true, board: { id: 'board-0001', title: '订单台账', revision: 0 } },
    },
  })
  await panel.refresh()
  await flush()
  const form = byId.get('boardsNewForm')
  assert(form.hidden === true, '表单初始应隐藏')
  byId.get('boardsNew').click()
  assert(form.hidden === false, '点新建没展开表单')

  byId.get('boardsNewName').value = '订单台账'
  byId.get('boardsNewConfirm').click()
  await flush()
  await flush()

  const created = calls.filter((c) => c.name === 'rpa.createBoard')
  assert(created.length === 1, `createBoard 调了 ${created.length} 次`)
  const args = created[0].args
  assert(args.title === '订单台账', `名称没透传：${JSON.stringify(args)}`)
  assert(!('board_id' in args), `界面不该上传 board_id：${JSON.stringify(args)}`)
  // 列不再是这一屏的事：只填表名，起点列由后端给。
  assert(!('columns' in args), `新建还上传了列声明：${JSON.stringify(args.columns)}`)
  assert(form.hidden === true, '创建成功后表单没收起')
  assert(calls.filter((c) => c.name === 'rpa.listBoards').length === 2, '创建后没重拉列表')
})

await checkAsync('新建失败（重名/非法 id）：表单留在原地并显示错误码', async () => {
  const { panel, byId } = makeContext({
    responses: {
      'rpa.listBoards': { ok: true, boards: [] },
      'rpa.createBoard': { ok: false, code: 'INVALID_INPUT', error: 'board already exists: orders' },
    },
  })
  await panel.refresh()
  await flush()
  byId.get('boardsNew').click()
  byId.get('boardsNewName').value = '订单台账'
  byId.get('boardsNewConfirm').click()
  await flush()
  await flush()
  assert(byId.get('boardsNewForm').hidden === false, '失败却把表单收了，用户得重填一遍')
  assert(textOf(byId.get('boardsNote')).includes('INVALID_INPUT'), '失败没在状态位显示错误码')
})

await checkAsync('坏板：列表里标出来、点了给出错误文案，而不是整栏白屏', async () => {
  const { panel, FakeTable, byId } = makeContext({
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
  assert(FakeTable.instances.length === 0, '坏板不该建表格实例')
  assert(textOf(byId.get('boardsGrid')).includes('BOARD_CORRUPT'), '表格区没显示错误码')
  assert(textOf(byId.get('boardsNote')).includes('BOARD_CORRUPT'), '状态位没显示错误码')
})

await checkAsync('截断：行数超限时标题写明「只显示前 N 行」，且整体只读', async () => {
  const ctx = makeContext({
    responses: {
      'rpa.listBoards': {
        ok: true,
        boards: [{ id: 'big', title: '大板', rowCount: 8000, columnCount: 2, revision: 1, error: null }],
      },
      'rpa.readBoard': {
        ok: true,
        board: { ...BOARD, id: 'big', title: '大板', rows: BOARD.rows, revision: 3 },
        truncated: true,
        rowTotal: 8000,
      },
    },
  })
  await ctx.panel.refresh()
  await flush()
  const title = ctx.byId.get('boardsTitle')
  assert(textOf(title).includes('8000 行'), '标题没给总行数')
  assert(textOf(title).includes('只显示前 2 行'), '截断没写在脸上')
  assert(hasClass(title, 'warn'), '截断状态没显色')
  assert(ctx.byId.get('boardsSave').disabled === true, '截断的板还能保存')
  assert(ctx.byId.get('boardsAddRow').disabled === true, '截断的板还能加行')

  const grid = ctx.FakeTable.instances[0]
  assert(JSON.stringify(grid.options.editCellTrigger) === '[]', '截断的板还开着编辑触发（控件层没堵死）')
  // M123：非截断的板要开单击编辑 + 键盘导航 + 填充柄 + 文本粘贴
  const ctx2 = await bootBoard()
  const live = ctx2.FakeTable.instances[0]
  assert(live.options.editCellTrigger.includes('click'), '没开单击编辑')
  assert(live.options.keyboardOptions?.moveFocusCellOnTab === true, 'Tab 导航没开')
  assert(live.options.keyboardOptions?.editCellOnEnter === true, 'Enter 编辑没开')
  assert(live.options.keyboardOptions?.moveFocusCellOnEnter === true, 'Enter 下移没开')
  assert(live.options.keyboardOptions?.moveEditCellOnArrowKeys === true, '方向键跳格没开')
  assert(live.options.keyboardOptions?.pasteValueToCell === true, '文本粘贴没开')
  assert(live.options.excelOptions?.fillHandle === true, '填充柄没开')
  assert(grid.options.rowSeriesNumber?.cellType === 'text', '截断的板还给了勾选框（能选中就能删）')
  assert(grid.records.every((row) => !row.__add), '截断的板不该出现「+ 新增记录」占位行')
})

await checkAsync('保存：带上界面读到的 revision，上传数据真值且不含占位行', async () => {
  const calls = []
  const statuses = []
  const { panel, FakeTable, byId } = await bootBoard({
    calls,
    statuses,
    responses: { 'rpa.saveBoard': { ok: true, rowCount: 3, revision: 8 } },
  })
  const grid = FakeTable.instances[0]
  assert(byId.get('boardsSave').disabled === true, '没改就允许保存了')
  assert(panel.isDirty() === false, '没改就标脏')

  grid.records[0].name = '王五'
  grid.emit('change_cell_value', { col: 1, row: 1, rawValue: '张三', currentValue: '张三' })
  assert(byId.get('boardsSave').disabled === false, '改过之后保存按钮还是灰的')
  assert(panel.isDirty() === true, '改过之后 isDirty 没亮（切页守卫要靠它）')

  byId.get('boardsSave').click()
  await flush()
  await flush()

  const saved = calls.filter((c) => c.name === 'rpa.saveBoard')
  assert(saved.length === 1, `saveBoard 调了 ${saved.length} 次`)
  assert(saved[0].args.board_id === 'customer', 'board_id 不对')
  assert(saved[0].args.base_revision === 7, `base_revision 应为 7，实际 ${saved[0].args.base_revision}`)
  assert(saved[0].args.rows.length === 2, `rows 应带 2 行（占位行不算），实际 ${saved[0].args.rows.length}`)
  assert(saved[0].args.rows.every((row) => !row.__add), '占位行被当成数据上传了')
  assert(saved[0].args.rows[0].name === '王五', '上传的不是改后的值')
  assert(byId.get('boardsSave').disabled === true, '保存成功后按钮没变灰')
  assert(textOf(byId.get('boardsTitle')).includes('r8'), '标题没更新到新版本号')
  assert(statuses.some((s) => s.includes('r8')), '保存成功没回吐状态简报')
})

await checkAsync('保存冲突：报 BOARD_CONFLICT 并说清两边版本，不静默覆盖、不丢本地编辑', async () => {
  const calls = []
  const { panel, FakeTable, byId } = await bootBoard({
    calls,
    responses: {
      'rpa.saveBoard': {
        ok: false,
        code: 'BOARD_CONFLICT',
        actual: 11,
        expected: 7,
        error: 'board customer changed since revision 7 (now 11)',
      },
    },
  })
  const grid = FakeTable.instances[0]
  grid.records[0].name = '王五'
  grid.emit('change_cell_value', { col: 1, row: 1, rawValue: '张三', currentValue: '张三' })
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

await checkAsync('附件：打开板时按名批量取，图片列与文件列里的名字都收', async () => {
  const calls = []
  await bootBoard({
    calls,
    responses: {
      'rpa.readBoardAssets': ({ names }) => ({ ok: true, assets: Object.fromEntries(names.map((n) => [n, `data:image/png;base64,${n}`])) }),
    },
  })
  const rpc = calls.filter((c) => c.name === 'rpa.readBoardAssets')
  assert(rpc.length === 1, `readBoardAssets 调了 ${rpc.length} 次（应一次批量取完）`)
  assert(rpc[0].args.board_id === 'customer', `board_id 不对：${JSON.stringify(rpc[0].args)}`)
  assert(
    JSON.stringify(rpc[0].args.names) ===
      JSON.stringify(['abc1234567890abc.png', '0123456789abcdef.pdf', '1111111111111111.xlsx']),
    `取的资产名不对：${JSON.stringify(rpc[0].args.names)}`,
  )
})

await checkAsync('附件：一次粘贴多张图 → 逐个存资产，追加进同一格', async () => {
  const calls = []
  const statuses = []
  const ctx = await bootBoard({
    calls,
    statuses,
    responses: {
      'rpa.saveBoardAsset': ({ filename }) => ({
        ok: true,
        name: `${String(filename).replace(/[^a-z]/g, '') || 'x'}0000000000abc.png`,
        bytes: 12,
        dataUrl: 'data:image/png;base64,AAAA',
      }),
    },
  })
  const grid = ctx.FakeTable.instances[0]
  // 两张图一起粘：文件名 a.png / b.png → 资产名不同
  const items = [
    { kind: 'file', type: 'image/png', getAsFile: () => ({ name: 'a.png', dataUrl: 'data:image/png;base64,AAAA' }) },
    { kind: 'file', type: 'image/png', getAsFile: () => ({ name: 'b.png', dataUrl: 'data:image/png;base64,AAAA' }) },
  ]
  // 第 1 行第 5 列（截图）空白格
  grid.emit('click_cell', { col: 5, row: 1, event: { offsetX: 150, offsetY: 60 } })
  ctx.emitDoc('paste', { clipboardData: { items }, preventDefault() {} })
  // 两张图各自要等 FileReader(setTimeout) + RPC + 图片解码(setTimeout)：
  // 固定睡一个「看起来够」的毫秒数是 flaky 的写法，这里轮询到 busy 真的落下。
  for (let i = 0; i < 200; i += 1) {
    await new Promise((resolve) => setTimeout(resolve, 10))
    if (Array.isArray(ctx.panel.rows()[0].shot) && ctx.panel.rows()[0].shot.length === 2) break
  }
  await flush()

  const rpc = calls.filter((c) => c.name === 'rpa.saveBoardAsset')
  assert(rpc.length === 2, `saveBoardAsset 调了 ${rpc.length} 次（两张图该存两次）`)
  assert(rpc[0].args.filename === 'a.png', `原始文件名没传给后端：${JSON.stringify(rpc[0].args)}`)
  const value = ctx.panel.rows()[0].shot
  assert(Array.isArray(value) && value.length === 2, `这一格该是 2 个附件：${JSON.stringify(value)}`)
  assert(ctx.panel.isDirty() === true, '粘完没标脏')
  assert(statuses.some((text) => text.includes('已添加 2 个附件')), `状态没报对：${JSON.stringify(statuses)}`)
})

await checkAsync('附件：小叉删的是「第几个」，取消不删，点在中间不删', async () => {
  // ① 取消：什么都不变。★ 坐标必须落在**真实**的小叉命中区里（附件行内居中，top=4），
  // 否则「确认框没了」和「点错地方」无法区分——曾经这条断言因为点在格子顶端而恒绿。
  const HEAD = 40
  const no = await bootBoard({ confirmValue: false })
  no.FakeTable.instances[0].emit('click_cell', { col: 5, row: 2, event: { offsetX: 46 + 10, offsetY: HEAD + 6 } })
  assert(JSON.stringify(no.panel.rows()[1].shot) === '["abc1234567890abc.png"]', '取消确认也删了')
  // ② 点在附件中间：这是「看」，不是删（命中区算错就会把误删放进来）
  const mid = await bootBoard({ confirmValue: true })
  mid.FakeTable.instances[0].emit('click_cell', { col: 5, row: 2, event: { offsetX: 46 + 22, offsetY: HEAD + 26 } })
  assert(JSON.stringify(mid.panel.rows()[1].shot) === '["abc1234567890abc.png"]', '点附件中间也删了（误删）')
  // ③ 文件列：删第二个附件，第一个要留下
  const yes = await bootBoard({ confirmValue: true })
  const grid = yes.FakeTable.instances[0]
  // 文件列 col=6，第二个附件 x=40..74，小叉在其左上 16×16 → 偏移 6+34+8=48
  grid.emit('click_cell', { col: 6, row: 2, event: { offsetX: 46 + 48, offsetY: HEAD + 6 } })
  assert(
    JSON.stringify(yes.panel.rows()[1].doc) === '["0123456789abcdef.pdf"]',
    `删第 2 个附件不对：${JSON.stringify(yes.panel.rows()[1].doc)}`,
  )
  assert(yes.panel.isDirty() === true, '删完没标脏')
})

await checkAsync('附件预览：点缩略图弹出大图，Esc 关掉', async () => {
  const ctx = await bootBoard({
    responses: {
      'rpa.readBoardAssets': ({ names }) => ({ ok: true, assets: Object.fromEntries(names.map((n) => [n, `data:image/png;base64,${n}`])) }),
    },
  })
  const grid = ctx.FakeTable.instances[0]
  // 点在附件中间（不是小叉）：这是「看」的动作
  grid.emit('click_cell', { col: 5, row: 2, event: { offsetX: 46 + 22, offsetY: 40 + 26 } })
  const root = ctx.byId.get('panel-boards')
  const overlay = root.children.find((n) => hasClass(n, 'boardsViewer'))
  assert(overlay, '点缩略图没弹预览层')
  const img = walk(overlay).find((n) => hasClass(n, 'boardsViewerImage'))
  assert(img, '预览层里没有大图')
  assert(String(img.src).includes('abc1234567890abc.png'), `大图不是这一张：${img.src}`)
  ctx.emitDoc('keydown', { key: 'Escape' })
  assert(!root.children.some((n) => hasClass(n, 'boardsViewer')), 'Esc 没关掉预览层')
  // 附件还在：看一眼不等于删了
  assert(JSON.stringify(ctx.panel.rows()[1].shot) === '["abc1234567890abc.png"]', '看预览把附件弄没了')
})

await checkAsync('列宽：表头拖完就落盘，不靠表单填数字', async () => {
  const calls = []
  const ctx = await bootBoard({
    calls,
    responses: {
      'rpa.saveBoardSchema': ({ columns }) => ({ ok: true, revision: 8, columns, views: BOARD.views }),
    },
  })
  const grid = ctx.FakeTable.instances[0]
  // resize_column_end 的 colWidths 是「数据列」的宽度数组，col 含行号列。
  grid.emit('resize_column_end', { col: 2, colWidths: [120, 240, 150, 150, 160] })
  await new Promise((resolve) => setTimeout(resolve, 5))

  const rpc = calls.filter((c) => c.name === 'rpa.saveBoardSchema')
  assert(rpc.length === 1, `拖列宽没落盘（saveBoardSchema ${rpc.length} 次）`)
  const col = rpc[0].args.columns.find((item) => item.key === 'age')
  assert(col && col.width === 240, `拖后的宽度没写进列声明：${JSON.stringify(col)}`)
  assert(rpc[0].args.columns.find((item) => item.key === 'name').width === 120, '别的列宽被顺手改了')
})

await checkAsync('系统列：宽度走视图（view.widths），不进 board.columns', async () => {
  const calls = []
  const ctx = await bootBoard({
    calls,
    responses: {
      'rpa.saveBoardView': ({ views }) => ({ ok: true, revision: 8, views, activeView: 'all' }),
    },
  })
  const grid = ctx.FakeTable.instances[0]
  // 来源列 col=7（行号列 1 + 6 业务列 = 7），拖到 200
  grid.emit('resize_column_end', { col: 7, colWidths: [120, 150, 150, 150, 160, 150, 200, 160] })
  await new Promise((resolve) => setTimeout(resolve, 5))
  const view = calls.find((c) => c.name === 'rpa.saveBoardView')
  assert(view, '拖系统列宽度没走 saveBoardView')
  const widths = view.args.views.find((v) => v.id === 'all')?.widths
  assert(widths?._source === 200, `系统列宽度没进视图：${JSON.stringify(widths)}`)
  // 后端 columns 不接受 `_` 前缀键，所以绝不能走 saveBoardSchema。
  assert(!calls.some((c) => c.name === 'rpa.saveBoardSchema'), '系统列宽度走了 saveBoardSchema（后端会拒）')
})

await checkAsync('表头：有未保存的行也能改表头，保存表头后行编辑不丢', async () => {
  const calls = []
  const ctx = await bootBoard({
    calls,
    responses: {
      'rpa.saveBoardSchema': ({ columns }) => ({ ok: true, revision: 8, columns, views: BOARD.views }),
    },
  })
  const grid = ctx.FakeTable.instances[0]
  // 先改一格（未保存）：姓名 张三 → 赵六。用 setCellValue（真控件：先改内部值再发事件）。
  grid.setCellValue(1, 1, '赵六')
  assert(ctx.panel.isDirty() === true, '改格子后没标脏')
  // 这时点「编辑表头」必须能开——行数据和列定义是两个 revision 域
  ctx.byId.get('boardsFieldNew').handlers.click[0]()
  const field = ctx.byId.get('boardsField')
  assert(field.hidden === false, '有未保存的行时表头抽屉被拦了')
  // 改列名并保存
  const items = walk(field).filter((node) => hasClass(node, 'boardsFieldItem'))
  items[0].click()
  const input = walk(field).find((node) => node.dataset?.field === 'label')
  input.value = '客户名'
  const saveBtn = walk(field).find((node) => node.tagName === 'BUTTON' && textOf(node) === '保存')
  saveBtn.handlers.click[0]()
  await flush()
  await flush()
  assert(calls.some((c) => c.name === 'rpa.saveBoardSchema'), '表头没保存')
  assert(ctx.panel.rows()[0].name === '赵六', `保存表头把未保存的行编辑冲掉了：${ctx.panel.rows()[0].name}`)
  assert(ctx.panel.isDirty() === true, '行编辑还在但 dirty 被清了（点保存会什么都不存）')
  // 重建后的表格（saveSchema 会 renderTable）里，这一格也必须是新值——
  // 否则用户看到的是「表头改了，格子又变回张三」。
  const latest = ctx.FakeTable.instances.at(-1)
  assert(latest !== grid, '保存表头没重建表格')
  assert(latest.getCellOriginValue(1, 1) === '赵六', `重建后格子里是旧值：${latest.getCellOriginValue(1, 1)}`)
})

await checkAsync('撤销：改格子 → Ctrl+Z 回退 → Ctrl+Y 重做', async () => {
  const ctx = await bootBoard()
  const grid = ctx.FakeTable.instances[0]
  grid.setCellValue(1, 1, '赵六')
  assert(ctx.panel.rows()[0].name === '赵六', '改格子没生效')
  // Ctrl+Z 回退
  ctx.emitDoc('keydown', { ctrlKey: true, key: 'z', preventDefault() {} })
  assert(ctx.panel.rows()[0].name === '张三', `撤销没回退：${ctx.panel.rows()[0].name}`)
  // Ctrl+Y 重做
  ctx.emitDoc('keydown', { ctrlKey: true, key: 'y', preventDefault() {} })
  assert(ctx.panel.rows()[0].name === '赵六', `重做没恢复：${ctx.panel.rows()[0].name}`)
})

await checkAsync('自动保存：改完停手 800ms 自动落盘', async () => {
  const calls = []
  const ctx = await bootBoard({
    calls,
    responses: { 'rpa.saveBoard': { ok: true, rowCount: 2, revision: 8 } },
  })
  const grid = ctx.FakeTable.instances[0]
  grid.setCellValue(1, 1, '赵六')
  assert(ctx.panel.isDirty() === true, '改完没标脏')
  // 等自动保存触发（800ms + 余量）
  await new Promise((resolve) => setTimeout(resolve, 900))
  const saved = calls.filter((c) => c.name === 'rpa.saveBoard')
  assert(saved.length === 1, `自动保存没触发：saveBoard 调了 ${saved.length} 次`)
  assert(saved[0].args.rows[0].name === '赵六', '存的不是新值')
  assert(ctx.panel.isDirty() === false, '存完还标脏')
})

await checkAsync('清除视图：groupBy 清空用 null，不报 unknown column', async () => {
  const calls = []
  const ctx = await bootBoard({
    calls,
    responses: { 'rpa.saveBoardView': ({ views }) => ({ ok: true, revision: 8, views, activeView: 'all' }) },
  })
  // 先分组，再清除
  const group = ctx.byId.get('boardsGroupBy')
  group.value = 'state'
  group.handlers.change[0]()
  await flush()
  ctx.byId.get('boardsClearView').handlers.click[0]()
  await flush()
  const saved = calls.find((c) => c.name === 'rpa.saveBoardView')
  assert(saved, '清除视图没落盘')
  const all = saved.args.views.find((v) => v.id === 'all')
  assert(all.groupBy === null, `groupBy 该是 null 不是空串：${JSON.stringify(all.groupBy)}`)
})

await checkAsync('表头顺序：上移/下移按钮调 board.columns 顺序，系统列不参与', async () => {
  const calls = []
  const ctx = await bootBoard({
    calls,
    responses: {
      'rpa.saveBoardSchema': ({ columns }) => ({ ok: true, revision: 8, columns, views: BOARD.views }),
    },
  })
  ctx.byId.get('boardsFieldNew').handlers.click[0]()
  const field = ctx.byId.get('boardsField')
  const items = walk(field).filter((node) => hasClass(node, 'boardsFieldItem'))
  // 第一个字段（姓名）有下移按钮，点上移应该没反应（已在最前）
  const first = items[0]
  const moves = walk(first).filter((node) => hasClass(node, 'boardsFieldMove'))
  assert(moves.length === 2, '业务列没有上移/下移按钮')
  // 点下移：姓名 ↔ 年龄 换位置
  moves[1].handlers.click[0]({ stopPropagation() {} })
  await flush()
  const rpc = calls.find((c) => c.name === 'rpa.saveBoardSchema')
  assert(rpc, '下移没落盘')
  assert(rpc.args.columns[0].key === 'age', `下移后第一列不是 age：${rpc.args.columns[0].key}`)
  assert(rpc.args.columns[1].key === 'name', `下移后第二列不是 name：${rpc.args.columns[1].key}`)
  // 系统列（来源/添加时间）没有上移/下移按钮
  const sys = items.find((node) => node.dataset?.fieldKey === '_source')
  assert(sys, '没有来源列')
  assert(!walk(sys).some((n) => hasClass(n, 'boardsFieldMove')), '系统列不该有排序按钮')
})

await checkAsync('日期列：ISO 原文格式化成「MM-DD HH:mm」（本地时区）', async () => {
  // cells.js 不在判据沙箱里（沙箱只装 panel.js），这里读源码验画法存在。
  const src = fs.readFileSync(CELLS, 'utf8')
  assert(src.includes('function date('), 'cells.js 里没有 date 画法')
  assert(src.includes('getHours') && src.includes('getMinutes'), 'date 画法没取本地时分')
})

await checkAsync('表头抽屉：调列顺序后抽屉不关，停在同一字段', async () => {
  const calls = []
  const ctx = await bootBoard({
    calls,
    responses: {
      'rpa.saveBoardSchema': ({ columns }) => ({ ok: true, revision: 8, columns, views: BOARD.views }),
    },
  })
  ctx.byId.get('boardsFieldNew').handlers.click[0]()
  const field = ctx.byId.get('boardsField')
  const items = walk(field).filter((node) => hasClass(node, 'boardsFieldItem'))
  // 点第二个字段（年龄），再点下移
  items[1].click()
  const moves = walk(items[1]).filter((node) => hasClass(node, 'boardsFieldMove'))
  moves[1].handlers.click[0]({ stopPropagation() {} })
  await flush()
  await flush()
  // 抽屉还开着
  assert(field.hidden === false, '调列顺序后抽屉关了')
  // 还停在「年龄」上（现在它是第三列）
  const active = walk(field).find((node) => hasClass(node, 'boardsFieldItem') && hasClass(node, 'active'))
  assert(active?.dataset?.fieldKey === 'age', `没停在同一字段：${active?.dataset?.fieldKey}`)
})

await checkAsync('表头：表格控件缺失时给明确提示，不留白屏', async () => {
  const { panel, FakeTable, byId } = makeContext({
    tableKit: false,
    responses: {
      'rpa.listBoards': {
        ok: true,
        boards: [{ id: 'customer', title: '客户台账', rowCount: 2, columnCount: 4, revision: 7, error: null }],
      },
      'rpa.readBoard': { ok: true, board: BOARD, truncated: false, rowTotal: 2 },
    },
  })
  await panel.refresh()
  await flush()
  assert(FakeTable.instances.length === 0, '没有控件却建了实例')
  assert(textOf(byId.get('boardsGrid')).includes('表格控件未加载'), '缺控件时表格区是空的')
})

// ---------- 4. 产物层 ----------
// ★ RPC 名对不上是**静默失败**：界面照常渲染，一点就报「方法不存在」。
// 所以把面板真正调的名字逐个拿去 api.py 里认。
check('RPC 契约：面板调的每个 rpa.* 都在 api.py 里注册过', () => {
  const apiSrc = fs.readFileSync(path.join(ROOT, 'apps/editor/api/api.py'), 'utf8')
  const names = [...panelSrc.matchAll(/ppx\.call\(\s*'[^']*?'/g)].map((m) =>
    m[0].replace(/^ppx\.call\(\s*'/, '').replace(/'$/, ''),
  )
  const unique = [...new Set(names)]
  assert(unique.length >= 8, `只从 panel.js 里认出 ${unique.length} 个 RPC，正则没打中（判据会空过）`)
  const missing = unique.filter((name) => !apiSrc.includes(`@api_method("${name}")`))
  assert(!missing.length, `这些 RPC 在 api.py 里不存在：${missing.join(', ')}`)
  // 图片列两个 RPC 尤其要认：它们不存在时，粘贴只会「看着没反应」。
  assert(unique.includes('rpa.saveBoardAsset'), '面板没调 saveBoardAsset（图片存不下来）')
  assert(unique.includes('rpa.readBoardAssets'), '面板没调 readBoardAssets（缩略图取不回来）')
})

// ★ 真实产物才会暴露的坑（M118-S4 事故，M119 换库后同样的形态仍在）：
// 「表格画得出来、按钮点得动，但单元格点不进编辑器，而且不报错」。
// 上面所有判据用的是假表格，全绿——所以这条必须去源码与产物里认。
check('消费端用 VTable，且产物里真有它（不是空壳占位）', () => {
  const consoleSrc = fs.readFileSync(path.join(GUI, 'src/console.js'), 'utf8')
  assert(
    /import\s*\{\s*ListTable\s*,\s*themes\s*\}\s*from\s*'@visactor\/vtable'/.test(consoleSrc),
    'console.js 没引入 VTable 的 ListTable',
  )
  assert(
    /import\s*\{\s*InputEditor\s*\}\s*from\s*'@visactor\/vtable-editors'/.test(consoleSrc),
    'console.js 没引入 VTable 的编辑器（缺了 Excel 式输入框，双击只能看不能改）',
  )
  assert(!/from\s*'tabulator-tables'/.test(consoleSrc), '还在引入 tabulator-tables（已换库，留着白撑包体）')
  // 表头图标与自绘单元格用的是 vrender 的绘图原语，缺了列头就是光秃秃一片
  assert(/from\s*'@visactor\/vtable\/es\/vrender'/.test(consoleSrc), '没引 vrender 绘图原语')
  // 引进来还不够：必须真的**注入给 cells**，否则 cells 里的 createImage 是 undefined，
  // 图片列在真机上永远画不出来（判据只认 import 时这里会假绿——注入验证抓到过）。
  assert(
    /cells:\s*createCells\(\{[^}]*\bcreateImage\b[^}]*\}\)/.test(consoleSrc),
    'console.js 引了 createImage 却没注入 cells（图片列画不出缩略图）',
  )
  // 缩略图与小叉都是 canvas 画的：源头缺一样，真机就是「图片格永远是空的」。
  assert(/createImage\(\{/.test(cellsSrc), 'cells.js 没画缩略图')
  assert(/text:\s*'✕'/.test(cellsSrc), 'cells.js 没画删除小叉（用户找不到删图的入口）')

  const assetsDir = path.join(GUI, 'dist/assets')
  if (!fs.existsSync(assetsDir)) {
    // dist 不入库：干净检出时没有产物。跳过要出声，别装作验过了。
    console.log('  · dist 未构建，跳过产物层校验（npm --prefix apps/editor/gui run build）')
    return
  }
  const hay = fs
    .readdirSync(assetsDir)
    .filter((name) => name.endsWith('.js'))
    .map((name) => fs.readFileSync(path.join(assetsDir, name), 'utf8'))
    .join('\n')
  assert(
    hay.includes('getCellOriginRecord'),
    '产物里没有 VTable 的 API 痕迹：表格没打进包，真机上是空白表格区（core 版/空壳被打进去了）',
  )
  assert(
    hay.includes('rowSeriesNumber'),
    '产物里没有 rowSeriesNumber：行号/勾选列没接上，批量操作没有入口',
  )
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
