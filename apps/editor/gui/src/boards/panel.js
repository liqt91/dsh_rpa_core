/* 信息板（board）面板：左栏板列表 + 右栏多维表格（M117 起，M118 搬家，M119 换 VTable）。
 *
 * board 是**工作区级**资产：`WORKSPACE/boards/<id>.json`，多个流程可写同一块，
 * 流程节点只存 board id。M118 起它住在管理后台页，不再是编辑器底栏的 tab——
 * 「不属于任何流程」的东西不该寄生在「编辑单个流程」的界面里。
 *
 * 模块边界：本文件不 import 任何东西，DOM / ppx / 表格控件全部由调用方注入。
 * 这样判据脚本可以用最小 DOM shim + 假表格真跑全部交互（含保存冲突、截断只读），
 * 不必装真控件，也不必把 5000 行的编辑器 main.js 灌进沙箱。
 *
 * ★ M119：渲染层从 Tabulator 换成 VTable（canvas）。最大的一处结构变化是
 * **数据真值从「控件里」搬到「本地 rows 数组」**：筛选/排序/分组/隐藏列以前是
 * 让控件自己算，现在控件只画，算的部分在这里。好处是切视图绝不碰数据、保存上传的
 * 就是这一份 rows；代价是每次结构变化要重建表格实例，得自己保住滚动位置。
 *
 * 两条硬约定：
 * - 单元格文本一律 canvas 里画（cells 注入），不拼 HTML：board 里的值可能来自抓取的
 *   网页文本，拼 HTML 就是 XSS 入口。图片列画的是**自己加载的资产**，值只是一个哈希名。
 * - 截断的板整体只读：后端超 5000 行会截断，此时保存等于把没显示的那一半整段删掉。
 *
 * ★ M120 交互定稿（用户按「填表的人不该看见存储细节」提的）：
 * - 新建板只填名称；列 key 从列名派生（`autoColumnKey`），界面上不出现；
 * - 列宽不填数字，表头直接拖（`resize_column_end` → 落盘）；「选项」只在单选/多选出现；
 * - 图片列：点中格子 → Ctrl+V 粘贴 → 缩略图；左上角小叉删除（二次确认）。
 *   剪贴板只有 Blob，所以走 `saveBoardAsset` 存成 `boards/assets/<board>/` 下的文件，
 *   格子里存文件名——base64 直接进 board.json 会把整块板撑成几十 MB。
 *
 * ★ M121 附件化：
 * - 图片列与新增的**文件列**共用一套逻辑：一格可放多个附件，值存**数组**；
 *   点缩略图看大图（预览层，Esc/点遮罩关），小叉删的是「第几个附件」。
 * - 列宽不再 autoFillWidth 撑满：每列默认 150，表头拖到多少就多少。
 *
 * ★ M122（2026-12-04 用户拍板，**推翻 M119b 的两条取向**）：
 * - 「来源 / 添加时间」回到表格当**默认列**（只读，可在表头抽屉里隐藏）。
 *   之前的口径是「溯源列只占记录卡」，用户要的是「不写流程也能看见这行哪来的」。
 * - 分组头不再被冻结的勾选列盖住：`frozenColCount` 从 1 改 0——冻结会让分组标题
 *   从勾选列右侧才开始画，左边那条竖线正好压在标题上。
 */

/** 列类型 → 画法（cells 里的键名）。没列在这里的走默认文本渲染。 */
export const BOARD_KIND = {
  text: '',
  number: '',
  boolean: 'check',
  date: 'date',
  select: 'tag',
  multiselect: 'multiTag',
  image: 'image',
  file: 'file',
}

/** 字段类型 → 抽屉列表里的图标 / 中文名。把「类型」变成一眼能认的东西。 */
export const FIELD_ICONS = {
  text: 'Aa',
  number: '#',
  boolean: '✓',
  date: '日',
  select: '▾',
  multiselect: '☰',
  image: '▣',
  file: '📎',
}
export const FIELD_LABELS = {
  text: '文本',
  number: '数字',
  boolean: '勾选',
  date: '日期',
  select: '单选',
  multiselect: '多选',
  image: '图片',
  file: '文件',
}

const COLUMN_TYPES = ['text', 'number', 'boolean', 'date', 'select', 'multiselect', 'image', 'file']
/** 只有这两种类型带「选项」：其余类型填了也没有消费者，表单里直接不出现。 */
const OPTION_TYPES = ['select', 'multiselect']
/** 附件列：图片与文件共用一套「一格多个、点开看、小叉删」的逻辑。 */
const ATTACHMENT_TYPES = ['image', 'file']
const DEFAULT_COLUMN_WIDTH = 150
/** 格子里最多并排画几个附件：再多就挤成点了也认不清的小块，尾部用 +N 表示。 */
const MAX_VISIBLE_ATTACHMENTS = 3
const ATTACHMENT_SLOT = 34
/** 一次最多预载这么多张缩略图；与后端 `BOARD_ASSET_BATCH` 同口径。 */
const BOARD_ASSET_BATCH = 200

/**
 * board.json 的列声明 → 表格列的中性描述（纯函数，判据直接调）。
 *
 * 刻意不含渲染器：这里只说「这一列是个标签 / 是个勾选框」，具体怎么画由 cells 决定。
 * 这样纯函数层可以脱开 canvas 校验，换渲染库也不用动它。
 */
export function boardColumns(columns) {
  const out = (columns || []).map((col) => {
    const type = COLUMN_TYPES.includes(col.type) ? col.type : 'text'
    return {
      key: col.key,
      label: col.label || col.key,
      type,
      kind: BOARD_KIND[type] || '',
      width: Number(col.width) > 0 ? Number(col.width) : DEFAULT_COLUMN_WIDTH,
      // 首列冻结旧版里看起来像行号，用户以为整行不能编辑；最小宽度还保证格子点得到。
      minWidth: 100,
      // 对齐：数字右对齐才好对位；勾选居中；其余左对齐。
      align: type === 'number' ? 'right' : type === 'boolean' ? 'center' : 'left',
      // 附件列不开放格子内编辑：它的入口是「点格子 → 粘贴图片/选文件」，走 VTable 的
      // 输入框无从谈起。`editable: false` 是板自己的声明（只读列），界面不许绕过。
      editable: !ATTACHMENT_TYPES.includes(type) && col.editable !== false,
      options: OPTION_TYPES.includes(type) && Array.isArray(col.options) ? [...col.options] : [],
    }
  })
  // ★ M122：溯源字段（来源 / 添加时间）回到表格当**默认列**，跟在业务列后面。
  // 只读、给较窄的默认宽；用户嫌占地方就在表头抽屉里关掉（走 view.hidden，不动数据）。
  out.push(
    {
      key: '_source', label: '来源', type: 'text', kind: '', system: true,
      width: 110, minWidth: 80, align: 'left', editable: false, options: [],
    },
    {
      key: '_at', label: '添加时间', type: 'date', kind: 'date', system: true,
      width: 160, minWidth: 130, align: 'left', editable: false, options: [],
    },
  )
  return out
}

/**
 * 列名 → 列 key（存储键）。用户只填列名，key 由这里派生，界面不再暴露。
 *
 * 为什么还留 key：行数据是「key → 值」的对象，改 key 等于丢那一列的值（后端也硬拒
 * 改名）。派生规则尽量贴近人话（中文名就用中文当 key），只是去掉空白与标点——
 * 这样流程里 `board.append` 写列名时，用户看到的名字和 key 是同一个。
 */
export function autoColumnKey(label, taken = []) {
  const used = new Set((taken || []).filter(Boolean))
  const cleaned = String(label || '')
    .trim()
    .replace(/\s+/g, '_')
    // 只留字母数字下划线、中文与连字符；剩下的标点当分隔符直接丢掉。
    .replace(/[^\w\u4e00-\u9fff-]/g, '')
    .replace(/^_+/, '')
  const base = cleaned || 'col'
  let key = base
  let index = 2
  while (used.has(key)) {
    key = `${base}-${index}`
    index += 1
  }
  return key
}

/** 选项输入 → 去重后的字符串数组（中英文逗号都认）。 */
export function parseOptions(text) {
  return [
    ...new Set(
      String(text || '')
        .split(/[,，]/)
        .map((item) => item.trim())
        .filter(Boolean),
    ),
  ]
}

/**
 * 附件格的值 → 附件名数组。一格可放多个附件，所以真值存**数组**；
 * 但流程 `board.append` 可能写一个字符串（旧板也是），这里把它收成一个元素。
 */
export function attachmentNames(value) {
  if (Array.isArray(value)) return value.map((item) => String(item || '')).filter(Boolean)
  if (typeof value === 'string' && value) return [value]
  return []
}

/**
 * 一格并排画得下几个附件，以及每一个的 x 起点（相对格子左缘）。
 * 与 `cells.image` / `cells.file` 的画法共用同一份几何：两边各写一遍必然错位。
 */
export function attachmentSlots(width, count) {
  const n = Number(count) || 0
  const shown = Math.max(0, Math.min(n, MAX_VISIBLE_ATTACHMENTS))
  return Array.from({ length: shown }, (_, i) => 6 + i * ATTACHMENT_SLOT)
}

/** 附件（含尾部 +N 徽标）的 x 起点。点开预览时用得上「+N」也算一个可点目标。 */
function attachmentSlotXs(width, count) {
  const slots = attachmentSlots(width, count)
  const overflow = count > MAX_VISIBLE_ATTACHMENTS ? 1 : 0
  if (overflow) slots.push(6 + MAX_VISIBLE_ATTACHMENTS * ATTACHMENT_SLOT)
  return slots
}

/**
 * 点中的位置对应哪个附件，以及是不是点在了它的小叉上。
 *
 * 纯函数（坐标进、动作出）：canvas 里没有 DOM 元素可点，命中只能自己算。
 * 小叉在**每个附件自己的**左上角 16×16（cells 里画的圆就在那儿）；
 * 点在附件中间 = 「看这个附件」，返回 `{ index, remove: false }`。
 */
export function hitAttachment(rect, event, count = 0, size = 16) {
  const x = Number(event?.offsetX)
  const y = Number(event?.offsetY)
  if (!rect || !Number.isFinite(x) || !Number.isFinite(y)) return null
  const h = rect.height || 38
  // 事件与 rect 都在画布坐标系（见 cellViewportRect），直接相减即可。
  const localX = x - rect.left
  const localY = y - rect.top
  if (localX < 0 || localY < 0 || localY > h) return null
  const xs = attachmentSlotXs(rect.width, count)
  if (!xs.length) return null
  let index = -1
  for (let i = 0; i < xs.length; i += 1) {
    if (localX >= xs[i] && localX < xs[i] + ATTACHMENT_SLOT) index = i
  }
  if (index < 0) return null
  // ★ 小叉是附件左上角的一个圆（圆心 = 附件左缘 +8，半径 8）。命中区要按**这个圆**
  // 算，不能按「附件上半部分」算：38 高的行里缩略图 30 高、垂直居中，若把命中区写成
  // 附件上缘 16px，缩略图的正中心也会落在里面——点「看图」就变成「删图」。
  const side = Math.max(18, Math.min(h - 8, 30))
  const top = (h - side) / 2
  const cx = xs[index] + 8
  const cy = top + 8
  const dx = localX - cx
  const dy = localY - cy
  const remove = dx * dx + dy * dy <= 9 * 9
  return { index, remove }
}

/**
 * 剪贴板里的附件文件，按类型过滤（图片列只收 image/*，文件列全收）。
 * 一次粘贴可以带好几个文件：「只能粘一张」和用户贴三张截图的直觉冲突。
 */
export function clipboardFiles(items, accept = 'image') {
  const out = []
  for (const item of items || []) {
    if (!item || item.kind !== 'file') continue
    const file = item.getAsFile?.()
    if (!file) continue
    if (accept === 'image' && !String(item.type || file.type || '').startsWith('image/')) continue
    out.push(file)
  }
  return out
}

/** 视图里的排序 → VTable 的 sortState。视图只认 {field, dir}。 */
function sortStateOf(sort) {
  return (sort || [])
    .filter((item) => item && item.field)
    .map((item) => ({ field: item.field, order: item.dir === 'desc' ? 'desc' : 'asc' }))
}

/** 表格底部「+ 新增记录」占位行的 id：它不是真数据，永远不进 rows。 */
const ADD_ROW_ID = '__add__'

/**
 * 建面板。`host` 里必须已有一组 #boardsXxx 节点（HTML 骨架负责）。
 *
 * @param {object} options
 * @param {Document} options.document 页面 document（判据给 shim）
 * @param {object} options.ppx RPC 客户端，只需 `call(name, args)`
 * @param {object} [options.tableKit] `{ ListTable, themes, editors, cells, typeIcon }`；
 *   缺省时走降级提示（判据也用它验「控件缺失不留白屏」）
 * @param {(text: string) => void} [options.onStatus] 保存成功等简报的回吐口
 */
export function createBoardsPanel({ document, ppx, tableKit, onStatus }) {
  const el = {}
  for (const id of [
    'boardsCount', 'boardsRefresh', 'boardsNew', 'boardsNewForm', 'boardsNewName',
    'boardsNewConfirm', 'boardsNewCancel', 'boardsList',
    'boardsTitle', 'boardsGrid', 'boardsNote', 'boardsAddRow', 'boardsDeleteRow',
    'boardsSave', 'boardsRevert', 'boardsFilter', 'boardsGroupBy', 'boardsGroupField', 'boardsClearView',
    'boardsDetail', 'boardsViews', 'boardsViewNew', 'boardsFieldNew', 'boardsField',
    'boardsBulk', 'boardsBulkCount', 'boardsBulkClear', 'boardsOpenDetail',
    'boardsStatusRows', 'boardsStatusSel',
  ]) {
    el[id] = document.querySelector(`#${id}`)
  }

  let items = []
  let activeId = null
  let error = ''
  let busy = false
  let table = null
  // 表格实例认的是**容器**：容器换掉（重建面板）时必须跟着重建，否则数据写进旧节点。
  let tableHost = null
  // 这张表格实例是按哪个分组字段建的：分组是构造参数，换了必须重建。
  let renderedGroupBy = ''
  let revision = null
  let dirty = false

  /* ---------------- 自动保存 + 撤销/重做（M123-S2） ---------------- */
  // 自动保存：改完停手 800ms 落盘。不是每敲一个字都存——那样撤销栈会疯狂写盘。
  let autoSaveTimer = null
  const AUTO_SAVE_DELAY = 800
  // 撤销栈：每条记录是一次「可回退的操作」（改格子/增删行/附件增删）。
  // 只存本地编辑；切换板子/刷新时清空。已落盘的也算——撤销到任意一点都会再自动存回去。
  const undoStack = []
  const redoStack = []
  const UNDO_LIMIT = 200 // 上限防内存膨胀，够用了
  // 批量操作认集合：只有单行场景（打开记录卡）才用 selectedId。
  let selectedId = null
  const selectedIds = new Set()
  let locked = false
  // S4：视图是 board.views 里的共享资产，不是浏览器本地偏好。
  let views = []
  let activeViewId = ''
  let view = { filter: '', groupBy: null, hidden: [], sort: [] }
  let columnDefs = []
  let columnList = [] // boardColumns() 的中性描述（不含渲染器）
  let detailRowId = null

  // ★ 图片列：格子里存的是资产文件名，图本身在 boards/assets/<board>/ 下。
  // 打开板时一次性把这一屏要用的图取回来并解码成 <img>，绘制时同步拿得到——
  // 否则 canvas 每格都要等一次异步加载，滚动起来就是一片空白格。
  const assetUrls = new Map() // name → data URL
  const assetImages = new Map() // name → HTMLImageElement（已 decode）
  // 原始文件名：哈希名没法给人认，存图/存文件时把用户给的名字记下来（仅在本次会话内）。
  const assetTitles = new Map() // name 或 `${key}:${name}` → 原始文件名
  // 当前点中的格子：粘贴图片/文件要知道「粘到哪一格」。
  let activeCell = null // { rowId, key }

  // ★ 数据真值：表格只是这份数组的投影。保存上传的、筛选用的、统计用的都是它。
  let rows = []

  function mk(tag, cls, text) {
    const n = document.createElement(tag)
    if (cls) n.className = cls
    if (text != null) n.textContent = text
    return n
  }

  function copyView(raw) {
    const source = raw || {}
    return {
      id: source.id || '',
      name: source.name || '全部',
      filter: source.filter || '',
      groupBy: source.groupBy || null,
      hidden: [...(source.hidden || [])],
      sort: (source.sort || []).map((item) => ({ ...item })),
      // 列宽（M122）：系统列（来源/添加时间）的宽度只能存在这里，因为它们不在 board.columns。
      widths: { ...(source.widths || {}) },
    }
  }

  function syncCurrentView() {
    const index = views.findIndex((item) => item.id === activeViewId)
    if (index < 0) return
    views[index] = { ...copyView(view), id: activeViewId, name: views[index].name }
  }

  function renderViewControls() {
    if (el.boardsViews) {
      el.boardsViews.replaceChildren()
      for (const item of views) {
        const tab = mk('button', 'boardViewTab', item.name || item.id)
        tab.type = 'button'
        tab.dataset.viewId = item.id
        if (item.id === activeViewId) tab.classList.add('active')
        tab.addEventListener('click', () => switchView(item.id))
        el.boardsViews.append(tab)
      }
    }
    if (el.boardsFilter && el.boardsFilter.value !== view.filter) el.boardsFilter.value = view.filter
    if (el.boardsGroupBy) {
      el.boardsGroupBy.replaceChildren()
      const none = mk('option', '', '不分组')
      none.value = ''
      el.boardsGroupBy.append(none)
      for (const col of columnList) {
        const option = mk('option', '', col.label || col.key)
        option.value = col.key
        el.boardsGroupBy.append(option)
      }
      el.boardsGroupBy.value = view.groupBy || ''
      // 生效态跟着当前视图走：分组是显式选择，界面必须让人看得见「现在有没有分组」。
      renderGroupState()
    }
  }

  /* ---------------- 投影：rows → 表格要画的那份 ---------------- */

  /** 当前视图的筛选条件（纯文本模糊匹配所有字段）。 */
  function matchFilter(row) {
    const text = String(view.filter || '').trim().toLowerCase()
    if (!text) return true
    return Object.values(row || {}).some((value) => String(value ?? '').toLowerCase().includes(text))
  }

  function visibleColumns() {
    return columnList.filter((col) => !view.hidden.includes(col.key))
  }

  /** 数据行 + 底部「+ 新增记录」占位。只读（截断）时不加新增行。 */
  function projectRows() {
    const body = rows.filter(matchFilter).map((row) => ({ ...row }))
    if (locked || !body.length) {
      // 空表也要有新增入口：只放占位行，VTable 的 emptyTip 就永远不出现。
      return locked ? body : [{ _id: ADD_ROW_ID, __add: true }]
    }
    return [...body, { _id: ADD_ROW_ID, __add: true }]
  }

  /* ---------------- 两个 DOM 编辑器（VTable 只内置输入框） ---------------- */

  /**
   * 单选编辑器：点选项即改、点「清空」置空。
   *
   * ★ 接口不是 `onStartEdit` 那套旧名字：新版是 `createElement / setValue / getValue /
   * prepareEdit / onStart / adjustPosition / onEnd / isEditorElement`，提交靠 `onStart`
   * 传进来的 `endEdit` 回调。
   * ★ `prepareEdit` 里必须把预建元素设成 `opacity:0 + pointerEvents:none`：这个元素在
   * **单击**（选中）时就建好了，不透明的话它挡住双击的第二下，`dblclick_cell` 永不触发，
   * 症状是「单击能选、双击没反应」，而且不报错。
   */
  class SelectEditor {
    constructor(options) {
      this.editorType = 'BoardSelectEditor'
      this.options = options || []
      this.current = ''
      this.element = null
    }

    createElement() {
      const wrap = document.createElement('div')
      wrap.className = 'boardCellEditor'
      wrap.style.position = 'absolute'
      wrap.style.boxSizing = 'border-box'
      this.element = wrap
      return wrap
    }

    ensureMounted(container) {
      if (!this.element) this.createElement()
      if (!container.contains(this.element)) container.appendChild(this.element)
    }

    syncUI() {
      if (!this.element) return
      this.element.replaceChildren()
      for (const option of this.options) {
        const item = mk('button', this.current === option ? 'boardCellOption on' : 'boardCellOption', option)
        item.type = 'button'
        item.addEventListener('mousedown', (event) => {
          event.preventDefault()
          this.current = option
          this.commit()
        })
        this.element.append(item)
      }
      const clear = mk('button', 'boardCellOption clear', '清空')
      clear.type = 'button'
      clear.addEventListener('mousedown', (event) => {
        event.preventDefault()
        this.current = ''
        this.commit()
      })
      this.element.append(clear)
    }

    commit() {
      this.successCallback?.()
    }

    setValue(value) {
      this.current = value == null ? '' : String(value)
      this.syncUI()
    }

    getValue() {
      return this.current
    }

    prepareEdit({ referencePosition, container }) {
      this.ensureMounted(container)
      this.element.style.opacity = '0'
      this.element.style.pointerEvents = 'none'
      if (referencePosition?.rect) this.adjustPosition(referencePosition.rect)
    }

    onStart({ value, referencePosition, container, endEdit }) {
      this.successCallback = endEdit
      this.ensureMounted(container)
      this.setValue(value)
      if (referencePosition?.rect) this.adjustPosition(referencePosition.rect)
      this.element.style.opacity = '1'
      this.element.style.pointerEvents = 'auto'
      this.element.style.display = 'flex'
    }

    adjustPosition(rect) {
      this.element.style.top = `${rect.top}px`
      this.element.style.left = `${rect.left}px`
      this.element.style.width = `${rect.width}px`
      this.element.style.height = `${rect.height}px`
    }

    endEditing() {}

    onEnd() {
      this.element?.remove()
      this.element = null
    }

    isEditorElement(target) {
      return this.element?.contains(target) ?? false
    }
  }

  /**
   * 多选编辑器：选项逐个开关，「完成」才提交。
   *
   * 与单选不同：单选点一下就该关（选择即结论），多选要连点几下，点一下就关等于
   * 「只能选一个」。所以这里不提交、只翻转勾选态，等明确的「完成」。
   * 值存成**字符串数组**：选项名里可能有逗号，拼成 "a,b" 再拆回来就会串味。
   */
  class MultiSelectEditor {
    constructor(options) {
      this.editorType = 'BoardMultiSelectEditor'
      this.options = options || []
      this.current = []
      this.element = null
    }

    createElement() {
      const wrap = document.createElement('div')
      wrap.className = 'boardCellEditor multi'
      wrap.style.position = 'absolute'
      wrap.style.boxSizing = 'border-box'
      this.element = wrap
      return wrap
    }

    ensureMounted(container) {
      if (!this.element) this.createElement()
      if (!container.contains(this.element)) container.appendChild(this.element)
    }

    syncUI() {
      if (!this.element) return
      this.element.replaceChildren()
      for (const option of this.options) {
        const on = this.current.includes(option)
        const item = mk('button', on ? 'boardCellOption on' : 'boardCellOption', option)
        item.type = 'button'
        item.addEventListener('mousedown', (event) => {
          event.preventDefault()
          if (on) this.current = this.current.filter((value) => value !== option)
          else this.current = [...this.current, option]
          this.syncUI()
        })
        this.element.append(item)
      }
      const done = mk('button', 'boardCellOption done', '完成')
      done.type = 'button'
      done.addEventListener('mousedown', (event) => {
        event.preventDefault()
        this.successCallback?.()
      })
      this.element.append(done)
    }

    setValue(value) {
      // 兼容两类历史值：数组（本版写入的）与逗号串（流程 append 写进来的）。
      if (Array.isArray(value)) this.current = value.map((item) => String(item)).filter(Boolean)
      else this.current = parseOptions(value)
      this.syncUI()
    }

    getValue() {
      return [...this.current]
    }

    prepareEdit({ referencePosition, container }) {
      this.ensureMounted(container)
      this.element.style.opacity = '0'
      this.element.style.pointerEvents = 'none'
      if (referencePosition?.rect) this.adjustPosition(referencePosition.rect)
    }

    onStart({ value, referencePosition, container, endEdit }) {
      this.successCallback = endEdit
      this.ensureMounted(container)
      this.setValue(value)
      if (referencePosition?.rect) this.adjustPosition(referencePosition.rect)
      this.element.style.opacity = '1'
      this.element.style.pointerEvents = 'auto'
    }

    adjustPosition(rect) {
      this.element.style.top = `${rect.top}px`
      this.element.style.left = `${rect.left}px`
      this.element.style.width = `${rect.width}px`
      this.element.style.height = `${rect.height}px`
    }

    endEditing() {}

    onEnd() {
      this.element?.remove()
      this.element = null
    }

    isEditorElement(target) {
      return this.element?.contains(target) ?? false
    }
  }

  /** 布尔编辑器：一个复选框，勾了即刻提交。 */
  class BoolEditor {
    constructor() {
      this.editorType = 'BoardBoolEditor'
      this.value = false
      this.element = null
    }

    createElement() {
      const wrap = document.createElement('div')
      wrap.className = 'boardCellEditor bool'
      wrap.style.position = 'absolute'
      wrap.style.boxSizing = 'border-box'
      const box = document.createElement('input')
      box.type = 'checkbox'
      box.addEventListener('change', () => {
        this.value = box.checked
        this.successCallback?.()
      })
      wrap.append(box)
      this.element = wrap
      return wrap
    }

    ensureMounted(container) {
      if (!this.element) this.createElement()
      if (!container.contains(this.element)) container.appendChild(this.element)
    }

    prepareEdit({ referencePosition, container }) {
      this.ensureMounted(container)
      this.element.style.opacity = '0'
      this.element.style.pointerEvents = 'none'
      if (referencePosition?.rect) this.adjustPosition(referencePosition.rect)
    }

    onStart({ value, referencePosition, container, endEdit }) {
      this.successCallback = endEdit
      this.ensureMounted(container)
      this.setValue(value)
      if (referencePosition?.rect) this.adjustPosition(referencePosition.rect)
      this.element.style.opacity = '1'
      this.element.style.pointerEvents = 'auto'
    }

    adjustPosition(rect) {
      this.element.style.top = `${rect.top}px`
      this.element.style.left = `${rect.left}px`
      this.element.style.width = `${rect.width}px`
      this.element.style.height = `${rect.height}px`
    }

    setValue(value) {
      this.value = value === true || value === 'true'
      const box = this.element?.querySelector('input')
      if (box) box.checked = this.value
    }

    getValue() {
      return this.value
    }

    endEditing() {}

    onEnd() {
      this.element?.remove()
      this.element = null
    }

    isEditorElement(target) {
      return this.element?.contains(target) ?? false
    }
  }

  /* ---------------- 表格构造 ---------------- */

  function editorFor(col, kit) {
    const { editors } = kit
    if (!col.editable) return undefined
    if (col.type === 'select') return new SelectEditor(col.options)
    if (col.type === 'multiselect') return new MultiSelectEditor(col.options)
    if (col.type === 'boolean') return new BoolEditor()
    return editors?.InputEditor ? new editors.InputEditor() : undefined
  }

  /** 中性列描述 → VTable 列配置（画法、编辑器、表头图标都在这层接上）。 */
  function toTableColumns(kit) {
    const list = visibleColumns()
    return list.map((col, index) => {
      const config = {
        field: col.key,
        title: col.label,
        width: Number(view.widths?.[col.key]) > 0 ? Number(view.widths[col.key]) : col.width,
        minWidth: col.minWidth,
        style: { textAlign: col.align },
        headerStyle: { fontWeight: '500' },
        editor: editorFor(col, kit),
        showTooltip: true,
      }
      if (kit.typeIcon) {
        config.headerIcon = [
          { type: 'svg', svg: kit.typeIcon(col.type), width: 14, height: 14, positionType: 'left', name: 'field-type', marginRight: 5 },
        ]
      }
      // 每种类型套上「新增记录占位行」的外壳：占位行不是真数据，所有列都要认它。
      const layout = col.kind ? kit.cells[col.kind] : null
      const addRow = kit.cells.addRow(index === 0)
      config.customLayout = (args) => {
        const record = args.table?.getCellOriginRecord?.(args.col, args.row)
        if (record && record.__add) return addRow(args)
        if (!layout) return { renderDefault: true }
        // 附件列要多喂两样东西：这一格的附件名列表，以及每个名字对应的已解码 <img>。
        // 文件列没有缩略图（画的是扩展名徽标），所以 file 类型不解码图。
        if (col.kind === 'image' || col.kind === 'file') {
          const names = attachmentNames(record?.[col.key])
          return layout(args, {
            names,
            images: col.kind === 'image' ? names.map((name) => assetImages.get(name)) : [],
            titles: names.map((name) => originalName(col.key, name)),
          })
        }
        return layout(args)
      }
      return config
    })
  }

  function tableConfig(kit) {
    const records = projectRows()
    const config = {
      records,
      columns: toTableColumns(kit),
      widthMode: 'standard',
      // ★ M121：不再撑满容器。列宽是「用户拖到多少就多少」，autoFillWidth 会把剩余空间
      // 按比例摊回各列，拖出来的宽度当场被吃掉——「我拖了 300，怎么变成 420」。
      // 每列默认 150（`DEFAULT_COLUMN_WIDTH`），表头可拖，落盘在 `applyColumnWidth`。
      autoFillWidth: false,
      defaultRowHeight: 38,
      defaultHeaderRowHeight: 40,
      // ★ M122：行号列不许被拖宽（用户说「多选框的格子宽度固定，不能调整」）。
      // VTable 的 rowSeriesNumber 没有 disableColumnResize，冻结列能挡住 resize；
      // 但分组标题会被冻结列压住，所以只在**不分组**时冻结（见下）。
      // 非分组：冻结行号列，宽度固定 46。分组：不冻结（分组标题要铺满整行）。
      frozenColCount: view.groupBy ? 0 : 1,
      // ★ M123：Excel 手感。单击即编辑（不再双击），方向键/Tab/Enter 导航，填充柄，文本粘贴。
      // 只读（截断）时不给编辑触发：控件层面就堵死，不靠每个格子自己判断。
      editCellTrigger: locked ? [] : ['click', 'keydown'],
      // 键盘导航（Excel 的核心手感）
      keyboardOptions: locked
        ? {}
        : {
            moveFocusCellOnTab: true, // Tab → 右一格
            editCellOnEnter: true, // Enter 进编辑
            moveFocusCellOnEnter: true, // 编辑完 Enter → 下一行
            moveEditCellOnArrowKeys: true, // 编辑中方向键跳格
            moveSelectedCellOnArrowKeys: true, // 非编辑时方向键移动选中格
            selectAllOnCtrlA: true, // Ctrl+A 全选
            copySelected: true, // Ctrl+C 复制
            pasteValueToCell: true, // Ctrl+V 粘贴文本（附件列的粘贴走我们自己的 paste 事件）
            showCopyCellBorder: true, // 复制后显示蚂蚁线
          },
      // 填充柄：拖右下角批量填充（Excel 的招牌动作）
      excelOptions: locked ? {} : { fillHandle: true },
      rowSeriesNumber: {
        title: '',
        width: 46,
        // 行号列同时是批量勾选入口：表头那个框负责全选。
        cellType: locked ? 'text' : 'checkbox',
        headerType: locked ? 'text' : 'checkbox',
      },
      // 分组头（M122）：底色 + 加粗，让「分组」和「数据行」一眼分得开。
      // ★ `groupTitleStyle` 是 **theme** 的属性（vtable ts-types/theme.d.ts），
      // 不是顶层 option——写在顶层会被静默忽略，分组行照样和普通行长一样。
      theme: kit.themes.DEFAULT.extends({
        scrollStyle: { barToSide: true, visible: 'always' },
        headerStyle: { color: '#646a73', fontSize: 13, bgColor: '#f8f9fb', borderColor: '#e5e8ef' },
        bodyStyle: { color: '#1f2329', fontSize: 13, borderColor: '#eef0f4' },
        selectionStyle: { bgColor: 'rgba(51,112,255,0.08)', borderColor: '#3370ff', borderLineWidth: 2 },
        groupTitleStyle: view.groupBy
          ? { fontSize: 13, fontWeight: 600, color: '#1d4ed8', bgColor: '#eef3ff' }
          : undefined,
      }),
      menu: {
        contextMenuItems: [
          { text: '打开记录卡', menuKey: 'detail' },
          { text: '删除此行', menuKey: 'delete' },
        ],
      },
      emptyTip: { text: '这块板还没有数据' },
    }
    const sortState = sortStateOf(view.sort)
    if (sortState.length) config.sortState = sortState
    if (view.groupBy) {
      config.groupConfig = {
        groupBy: [view.groupBy],
        titleFieldFormat: (record) => {
          const value = record?.vtableMergeName ?? record?.[view.groupBy]
          const name = value === '' || value == null ? '(空)' : value
          const count = (record?.vtableChildren || record?.children || []).filter(
            (child) => child?._id !== ADD_ROW_ID,
          ).length
          return `${name} · ${count} 项`
        },
      }
    }
    return config
  }

  /** 全量重建。结构变化（换板/列/分组/隐藏列）走这里，保住滚动位置。 */
  function renderTable() {
    const host = el.boardsGrid
    if (!host) return
    const kit = tableKit
    if (!kit || !kit.ListTable) {
      dropTable()
      host.replaceChildren(mk('div', 'boardsEmpty', '表格控件未加载：重新构建前端产物后再试。'))
      return
    }
    const keepTop = table?.scrollTop ?? 0
    const keepLeft = table?.scrollLeft ?? 0
    dropTable()
    host.replaceChildren()
    try {
      table = new kit.ListTable(host, tableConfig(kit))
      tableHost = host
      renderedGroupBy = view.groupBy || ''
      bindTableEvents(table)
      if (keepTop || keepLeft) {
        try {
          table.scrollTop = keepTop
          table.scrollLeft = keepLeft
        } catch {
          // 新表行数比原来少时恢复滚动会越界，忽略即可。
        }
      }
    } catch (err) {
      // 控件起不来时给一条能查的错，不留白屏。
      table = null
      tableHost = null
      error = `表格初始化失败：${String(err?.message || err)}`
      host.replaceChildren(mk('div', 'boardsEmpty', error))
    }
    renderDirty()
    renderStatus()
  }

  /** 只换数据：筛选、排序、增删行都走这里，不重建列。 */
  function refreshRecords() {
    if (!table || typeof table.setRecords !== 'function') {
      renderTable()
      return
    }
    try {
      table.setRecords(projectRows())
    } catch {
      renderTable()
    }
    renderDirty()
    renderStatus()
  }

  /** 底部状态栏：行数 / 选中数。跟表格同样的口径（rows 是真值，不含占位行）。 */
  function renderStatus() {
    if (el.boardsStatusRows) el.boardsStatusRows.textContent = `共 ${rows.length} 条记录`
    if (el.boardsStatusSel) {
      el.boardsStatusSel.textContent = selectedIds.size ? `已选 ${selectedIds.size} 行` : '未选择'
    }
  }

  function dropTable() {
    if (!table) return
    try {
      table.release?.()
    } catch {
      // release 里抛异常（控件半死状态）不该拦住后续重建。
    }
    table = null
    tableHost = null
  }

  function bindTableEvents(instance) {
    // 编辑：写回本地 rows（真值），标脏。落盘要用户点「保存」——运行时可能正在往
    // 同一块板追加，边改边存会把刚追加的行覆盖掉。
    // ★ 两个坑叠在一起，实测过才知道：
    //  ① 字段名不能用 `args.field`——那是 FieldDef，不一定是字符串，拿去当键会把值
    //     写到 "[object Object]" 上，界面看着编辑成功、存下来什么都没变；
    //  ② **事件里的 `rawValue` / `currentValue` 都是旧值**。事件派发时表格内部已经
    //     更新了（`getCellOriginValue` 拿到的是新值），但参数里传的是改之前那个。
    //     照参数写回，等于每次编辑都写回原值——不报错，只是白改。
    instance.on('change_cell_value', (args) => {
      writeCell(instance, args.col, args.row)
    })
    instance.on('change_cell_values', (args) => {
      for (const item of args?.values || []) writeCell(instance, item.col, item.row)
      markDirty()
    })
    // 勾选：行号列的复选框（表头那个是全选）。
    instance.on('checkbox_state_change', (args) => {
      if (args.row < (instance.columnHeaderLevelCount ?? 1)) {
        const keep = args.checked ? rows.map((row) => row._id) : []
        selectedIds.clear()
        for (const id of keep) selectedIds.add(id)
      } else {
        const record = instance.getCellOriginRecord?.(args.col, args.row)
        if (!record || record.__add || !record._id) return
        if (args.checked) selectedIds.add(record._id)
        else selectedIds.delete(record._id)
      }
      selectedId = selectedIds.size === 1 ? [...selectedIds][0] : null
      renderDirty()
    })
    // 点底部「+ 新增记录」：那一行不是数据，点它就加一行并就地开编辑。
    // 其余格子：记住「当前格」（粘贴的落点）；附件格里再判断点的是哪个附件、是不是小叉。
    instance.on('click_cell', (args) => {
      const record = instance.getCellOriginRecord?.(args.col, args.row)
      if (record && record.__add) {
        addRow()
        return
      }
      if (!record || !record._id) return
      const key = columnKeyAt(args.col)
      activeCell = key ? { rowId: record._id, key } : null
      const def = columnList.find((item) => item.key === key)
      if (!ATTACHMENT_TYPES.includes(def?.type)) return
      const names = attachmentNames(record[key])
      if (!names.length) return
      const hit = hitAttachment(cellViewportRect(instance, args.col, args.row), args.event, names.length)
      if (!hit) return
      if (hit.remove) {
        deleteAttachment(record._id, key, hit.index)
        return
      }
      // 点在附件上 = 看：图片给大图预览，文件给「文件名 + 下载」。这点不做就是「有图看不了」。
      openAttachmentViewer(record._id, key, Math.min(hit.index, names.length - 1))
    })
    // 表头拖列宽：宽度不再是表单字段，用户拖到哪就是哪，松手落盘。
    instance.on('resize_column_end', (args) => {
      const key = columnKeyAt(args.col)
      const width = Number(args?.colWidths?.[args.col - 1])
      if (!key || !Number.isFinite(width) || width <= 0) return
      applyColumnWidth(key, Math.round(width))
    })
    instance.on('dropdown_menu_click', (args) => {
      const record = instance.getCellOriginRecord?.(args.col, args.row)
      if (!record || record.__add || !record._id) return
      if (args.menuKey === 'detail') openRowDetail(record)
      else if (args.menuKey === 'delete') deleteRowById(record._id)
    })
    // 表头排序：控件自己排，排完把状态写回视图（视图是共享资产，下次打开还这么看）。
    instance.on('after_sort', () => {
      const state = instance.sortState
      const list = Array.isArray(state) ? state : state ? [state] : []
      view.sort = list
        .filter((item) => item && item.field)
        .map((item) => ({ field: item.field, dir: item.order === 'desc' ? 'desc' : 'asc' }))
      syncCurrentView()
      persistViews()
    })
  }

  /** 一次编辑落到数据真值上：投影行只提供 _id，真正改的是 rows 里那一行。 */
  function writeCell(instance, col, row) {
    const record = instance.getCellOriginRecord?.(col, row)
    if (!record || record.__add || !record._id) return
    const target = rows.find((item) => item._id === record._id)
    if (!target) return
    const key = columnKeyAt(col)
    if (!key) return
    const def = columnList.find((item) => item.key === key)
    // 值从表格里读（事件参数是旧值，见上面 ②）
    let next =
      typeof instance.getCellOriginValue === 'function'
        ? instance.getCellOriginValue(col, row)
        : record[key]
    // 输入框回来的一律是字符串：数字列不收回来的话，存盘会变成 "3" 而不是 3。
    if (def?.type === 'number') {
      if (next === '' || next == null) next = ''
      else if (!Number.isNaN(Number(next))) next = Number(next)
    }
    const prev = target[key]
    target[key] = next
    // ★ 面板 rows 与表格投影行是**两份对象**（projectRows 每次浅拷贝）。
    // 只写 rows 的话，重建表格（比如保存表头后）时投影行会被旧值顶掉——
    // 「改了格子 → 改表头 → 刚才的编辑没了」。
    // 同步写回投影行，让两边始终一致。
    if (record && !record.__add) record[key] = next
    // 撤销栈：改格子是最常见的操作，必须能回退。
    if (prev !== next) {
      pushUndo(
        () => {
          target[key] = prev
          refreshRecords()
        },
        () => {
          target[key] = next
          refreshRecords()
        },
      )
    }
    markDirty()
  }

  /** 事件里拿不到字段名时的兜底：按可见列序号反查。 */
  function columnKeyAt(col) {
    // col 0 是行号列，数据列从 1 开始。
    const list = visibleColumns()
    return list[col - 1]?.key || ''
  }

  /* ---------------- 附件格：缩略图 / 文件徽标、小叉删除、粘贴、预览 ---------------- */

  /**
   * 单元格在**画布坐标系**里的矩形，归一成 `{left, top, width, height}`。
   *
   * ★ 真机实测（读源码 + 逐像素截图核对）：
   * `getCellRangeRelativeRect` 回的是 vrender 的 **Rect 对象**，字段是
   * `left / top / width / height`（同时带 `bounds` 包围盒）。它的 top **已含表头**——
   * 表头行 y≈1..41，第一行数据 y=41，与画布上鼠标事件的 offsetY 同一坐标系。
   * 早期我误读 `bounds` 又手工加表头，等于把命中点挪出格子，「点缩略图」静默没反应。
   */
  function cellViewportRect(instance, col, row) {
    try {
      const range = instance.getCellRange?.(col, row)
      let raw = null
      if (range && typeof instance.getCellRangeRelativeRect === 'function') {
        raw = instance.getCellRangeRelativeRect(range) || null
      }
      if (!raw && typeof instance.getCellRect === 'function') raw = instance.getCellRect(col, row)
      if (!raw) return null
      // Rect 对象：left/top 是 getter，bounds 里存的是 x1/y1/x2/y2。
      // 读 left 可能拿到 Bounds 的 x1（如果 bounds 被覆盖），所以优先读 bounds。
      const b = raw.bounds || raw
      const left = Number(b.x1 ?? b.left)
      const top = Number(b.y1 ?? b.top)
      const right = Number(b.x2 ?? (b.left + (b.width || 0)))
      const bottom = Number(b.y2 ?? (b.top + (b.height || 0)))
      if (![left, top, right, bottom].every(Number.isFinite)) return null
      return { left, top, width: Math.max(0, right - left), height: Math.max(0, bottom - top) }
    } catch {
      return null
    }
  }

  /** 表头在画布上占的高度：事件 offsetY 含表头、rect 不含，两边要减掉同一截。 */
  function headerOffsetOf(instance) {
    const levels = Number(instance?.columnHeaderLevelCount) || 1
    const h = Number(instance?.options?.defaultHeaderRowHeight) || 40
    return levels * h
  }

  /** 删掉这一格里的第 index 个附件：二次确认，只清值（资产文件留着，别处可能还在用）。 */
  function deleteAttachment(rowId, key, index) {
    const target = rows.find((row) => row._id === rowId)
    if (!target) return
    const names = attachmentNames(target[key])
    if (!names.length || index < 0 || index >= names.length) return
    const go = document.defaultView?.confirm?.(`删除这个附件？（${originalName(key, names[index])}）`)
    if (go === false) return
    const prev = names.slice()
    const next = names.filter((_, i) => i !== index)
    target[key] = next
    refreshRecords()
    // 撤销：把删掉的那张放回去
    pushUndo(
      () => {
        target[key] = prev
        refreshRecords()
      },
      () => {
        target[key] = next
        refreshRecords()
      },
    )
    markDirty()
    onStatus?.('附件已删除')
  }

  /** 附件的原始文件名：存图/存文件时记下来的，界面上给人看（哈希名没法认）。 */
  function originalName(key, name) {
    return assetTitles.get(`${key}:${name}`) || assetTitles.get(name) || name
  }

  /** File → data URL。剪贴板只给 Blob，浏览器里唯一的读法就是 FileReader。 */
  function readFileAsDataUrl(file) {
    return new Promise((resolve, reject) => {
      if (typeof FileReader === 'undefined') {
        reject(new Error('当前环境不支持读取剪贴板图片'))
        return
      }
      const reader = new FileReader()
      reader.onload = () => resolve(String(reader.result || ''))
      reader.onerror = () => reject(reader.error || new Error('读取图片失败'))
      reader.readAsDataURL(file)
    })
  }

  function loadImageElement(url) {
    return new Promise((resolve) => {
      const img = document.createElement('img')
      img.onload = () => resolve(img)
      img.onerror = () => resolve(null)
      img.src = url
    })
  }

  /**
   * 把一个附件落到「当前点中的那一格」：存成资产 → 追加到这一格的数组里。
   *
   * 为什么认当前格而不是弹个上传框：用户的心智是「我点了这个格子，东西就该进这里」。
   * 落在别处或静默丢弃，比报错还难查。
   */
  async function attachFiles(files, accept) {
    if (!files.length) return
    const cell = activeCell
    const def = cell ? columnList.find((item) => item.key === cell.key) : null
    if (!cell || !ATTACHMENT_TYPES.includes(def?.type)) {
      error = '先点一个图片列或文件列的格子，再粘贴'
      renderNote()
      return
    }
    busy = true
    error = ''
    renderNote()
    renderDirty()
    let added = 0
    try {
      const target = rows.find((row) => row._id === cell.rowId)
      if (!target) return
      const list = attachmentNames(target[cell.key])
      for (const file of files) {
        const dataUrl = await readFileAsDataUrl(file)
        const res = await ppx.call('rpa.saveBoardAsset', {
          board_id: activeId,
          data: dataUrl,
          filename: file.name || '',
        })
        if (!res || res.ok === false) {
          error = `${res?.code || 'PASTE_FAILED'}：${res?.error || '附件保存失败'}`
          return
        }
        const url = res.dataUrl || dataUrl
        assetUrls.set(res.name, url)
        assetTitles.set(res.name, file.name || res.name)
        assetTitles.set(`${cell.key}:${res.name}`, file.name || res.name)
        // 追加（不是覆盖）：一格多个附件才是常态——用户贴三张截图不该只剩最后一张。
        list.push(res.name)
        added += 1
        if (accept === 'image') {
          const image = await loadImageElement(url)
          if (image) assetImages.set(res.name, image)
        }
      }
      const prev = attachmentNames(target[cell.key])
      target[cell.key] = list
      refreshRecords()
      // 撤销：把刚加的附件拿掉
      pushUndo(
        () => {
          target[cell.key] = prev
          refreshRecords()
        },
        () => {
          target[cell.key] = list
          refreshRecords()
        },
      )
      markDirty()
      onStatus?.(`已添加 ${added} 个附件`)
    } catch (err) {
      error = `${err?.code || '粘贴失败'}：${String(err?.message || err)}`
    } finally {
      busy = false
      renderNote()
      renderDirty()
    }
  }

  async function handleImagePaste(event) {
    if (busy || locked || !activeId) return
    const cell = activeCell
    const def = cell ? columnList.find((item) => item.key === cell.key) : null
    const accept = def?.type === 'file' ? 'any' : 'image'
    const files = clipboardFiles(event?.clipboardData?.items, accept)
    if (!files.length) return
    event.preventDefault?.()
    await attachFiles(files, accept)
  }

  /** 打开板时把要用的资产一次取回并解码：绘制时同步拿得到，不留空白格。 */
  async function preloadAssets(board) {
    assetUrls.clear()
    assetImages.clear()
    const keys = (board?.columns || [])
      .filter((col) => col && ATTACHMENT_TYPES.includes(col.type))
      .map((col) => col.key)
    if (!keys.length) return
    const names = new Set()
    for (const row of board.rows || []) {
      for (const key of keys) {
        for (const name of attachmentNames(row?.[key])) names.add(name)
      }
    }
    if (!names.size) return
    const wanted = [...names].slice(0, BOARD_ASSET_BATCH)
    try {
      const res = await ppx.call('rpa.readBoardAssets', {
        board_id: board.id,
        names: wanted,
      })
      for (const name of wanted) {
        const url = res?.assets?.[name]
        if (!url) continue
        assetUrls.set(name, url)
        const image = await loadImageElement(url)
        if (image) assetImages.set(name, image)
      }
    } catch {
      // 图取不回来就画占位：不该因为一张缩略图打不开，整块板都读不出来。
    }
  }

  /**
   * 附件预览层：点缩略图/文件徽标弹出来，Esc 或点遮罩关掉。
   *
   * 为什么是 DOM 而不是 canvas：预览是「整张图铺满屏幕」的交互，画在 canvas 里
   * 还要自己处理缩放/键盘焦点/滚动；DOM 一个 `<img>` 就够，而且不污染表格绘制。
   */
  function closeViewer() {
    el.boardsViewer?.remove?.()
    if (el.boardsViewer) el.boardsViewer = null
  }

  function openAttachmentViewer(rowId, key, index = 0) {
    const target = rows.find((row) => row._id === rowId)
    if (!target) return
    const names = attachmentNames(target[key])
    if (!names.length) return
    const col = columnList.find((item) => item.key === key)
    let at = Math.max(0, Math.min(index, names.length - 1))

    const overlay = mk('div', 'boardsViewer')
    overlay.dataset.key = key
    const backdrop = mk('div', 'boardsViewerMask')
    backdrop.addEventListener('click', () => closeViewer())
    overlay.append(backdrop)
    const box = mk('div', 'boardsViewerBox')
    overlay.append(box)

    function draw() {
      const name = names[at]
      box.replaceChildren()
      const head = mk('div', 'boardsViewerHead')
      head.append(mk('span', 'boardsViewerTitle', originalName(key, name)))
      head.append(mk('span', 'boardsViewerMeta', `${at + 1} / ${names.length}`))
      const close = mk('button', 'boardsDetailClose', '关闭')
      close.type = 'button'
      close.addEventListener('click', () => closeViewer())
      head.append(close)
      box.append(head)

      const body = mk('div', 'boardsViewerBody')
      const url = assetUrls.get(name) || ''
      if (col?.type === 'image' && url) {
        const img = mk('img', 'boardsViewerImage')
        img.src = url
        img.alt = originalName(key, name)
        body.append(img)
      } else if (url) {
        // 文件列没有「看图」这回事：给名字 + 一个下载入口（浏览器自己处理格式）。
        body.append(mk('div', 'boardsViewerFileName', originalName(key, name)))
        const link = mk('a', 'boardsViewerDownload', '下载 / 另存为')
        link.href = url
        link.download = originalName(key, name)
        body.append(link)
      } else {
        body.append(mk('div', 'boardsViewerFileName', `附件缺失：${name}`))
      }
      box.append(body)

      if (names.length > 1) {
        const bar = mk('div', 'boardsViewerBar')
        const prev = mk('button', '', '← 上一张')
        prev.type = 'button'
        prev.disabled = at === 0
        prev.addEventListener('click', () => {
          at = Math.max(0, at - 1)
          draw()
        })
        const next = mk('button', '', '下一张 →')
        next.type = 'button'
        next.disabled = at >= names.length - 1
        next.addEventListener('click', () => {
          at = Math.min(names.length - 1, at + 1)
          draw()
        })
        bar.append(prev, next)
        box.append(bar)
      }
    }

    draw()
    closeViewer()
    const root = document.querySelector('#panel-boards') || document.body
    root?.append?.(overlay)
    el.boardsViewer = overlay
  }

  /** 拖完列宽落盘。宽度是列声明的一部分，不存就会「拖了个寂寞」。 */
  function applyColumnWidth(key, width) {
    if (!activeId || busy || locked) return
    const col = columnList.find((item) => item.key === key)
    if (!col) return
    if (Number(col.width) === width) return
    // 系统列（来源/添加时间）不在 board.columns 里：它们是「每块板都有的默认列」，
    // 宽度存进**视图**（view.widths），与 hidden 同处——后端 columns 不接受 `_` 前缀键。
    if (col.system) {
      const widths = { ...(view.widths || {}), [key]: width }
      view.widths = widths
      persistViews()
      return
    }
    const index = columnDefs.findIndex((item) => item.key === key)
    if (index < 0) return
    const next = columnDefs.map((item, i) => (i === index ? { ...item, width } : { ...item }))
    // 拖拽事件里重建表格（释放 canvas）容易踩到控件半死状态，挪到下一拍。
    setTimeout(() => saveSchema(next, '列宽已保存'), 0)
  }

  /** 视图只改「怎么看」：筛选/分组/隐藏列/排序都不置脏、不碰 rows。 */
  /** 只刷「分组生效」这一个视觉状态：下拉自身不重建，免得点一下就丢焦点。 */
  function renderGroupState() {
    el.boardsGroupField?.classList.toggle('on', Boolean(view.groupBy))
  }

  function applyView() {
    if (!table) return
    renderGroupState()
    // 分组是构造参数，改分组必须重建；其余（筛选/排序）只换数据。
    if ((view.groupBy || '') !== renderedGroupBy) {
      renderTable()
      return
    }
    refreshRecords()
  }

  function clearView() {
    // ★ groupBy 清空要用 null，不是空串：后端 `_validate_views` 只认 `null` 或已知列名，
    // 空串会报 `groupBy references unknown column ''`（用户点「清除视图」就撞这个）。
    view = { ...copyView(view), filter: '', groupBy: null, hidden: [], sort: [] }
    syncCurrentView()
    renderViewControls()
    renderTable()
    closeDetail()
    persistViews()
  }

  async function persistViews() {
    if (!activeId || busy) return
    syncCurrentView()
    try {
      const res = await ppx.call('rpa.saveBoardView', {
        board_id: activeId,
        views,
        active_view: activeViewId,
        base_revision: revision,
      })
      if (!res || res.ok === false) {
        error =
          res?.code === 'BOARD_CONFLICT'
            ? `BOARD_CONFLICT：视图基于 r${res.expected}，磁盘已是 r${res.actual}。点刷新后再改视图。`
            : `${res?.code || 'SAVE_VIEW_FAILED'}：${res?.error || '视图保存失败'}`
        renderNote()
        return
      }
      revision = res.revision
      views = res.views || views
      activeViewId = res.activeView || activeViewId
    } catch (err) {
      error = `${err?.code || '视图保存失败'}：${String(err?.message || err)}`
      renderNote()
    }
  }

  function switchView(id) {
    const found = views.find((item) => item.id === id)
    if (!found || id === activeViewId) return
    activeViewId = id
    view = copyView(found)
    renderViewControls()
    applyView() // 只改看法，绝不改 rows —— 视图切换不许碰数据。
    persistViews()
  }

  function newView() {
    const asked = document.defaultView?.prompt?.('新视图名称', `视图 ${views.length + 1}`)
    if (!asked || !String(asked).trim()) return
    const created = {
      ...copyView(view),
      id: `v-${Date.now().toString(36)}`,
      name: String(asked).trim().slice(0, 80),
    }
    views.push(created)
    activeViewId = created.id
    view = copyView(created)
    renderViewControls()
    applyView()
    persistViews()
  }

  function closeFieldEditor() {
    if (el.boardsField) {
      el.boardsField.hidden = true
      el.boardsField.replaceChildren()
    }
  }

  /**
   * 表头抽屉（按钮叫「编辑表头」）：先列出表里所有字段，点一个再改它的属性。
   *
   * 为什么不是「一进来就是空表单」：用户想改的通常是**已有的**表头字段，
   * 而「表里到底有哪些字段、各自什么类型」本身就值得一眼看完。
   *
   * ★ 表单只让人填**列名**：列 key 是存储键，从列名派生（`autoColumnKey`），
   *   界面上不出现——用户填了也只会和「改名不能改 key」这条规则打架。
   *   列宽同理：表头直接拖，没有数字输入框。
   * ★ 换 VTable 后，列的显示/隐藏只能重建表格（没有 hideColumn），所以把
   *   「隐藏此列」从列头菜单搬到这里：字段列表每行一个眼睛按钮，点完重建一次。
   */
  function openFieldEditor(key = null, afterKey = null) {
    if (locked || busy) return
    // ★ M122 修订：不再因为「有未保存的行」就拦表头编辑。
    // 行数据与列定义是两个 revision 域（saveBoard / saveBoardSchema 分开），
    // 改表头不会丢行编辑——保存表头后本地未保存的行照样留着（见 saveSchema）。
    // 之前那句「先保存当前行的修改」是为了省冲突判断写的，代价是贴完图就再也改不了表头。
    renderFieldDrawer(key, afterKey)
  }

  let fieldDrawerKey = null
  function renderFieldDrawer(key, afterKey) {
    const box = el.boardsField
    if (!box) return
    fieldDrawerKey = key
    const existing = columnList.find((item) => item.key === key)
    const isNew = !existing
    box.hidden = false
    box.replaceChildren()
    const head = mk('div', 'boardsDetailHead')
    head.append(mk('span', 'boardsDetailTitle', '表头字段编辑'))
    const close = mk('button', 'boardsDetailClose', '关闭')
    close.type = 'button'
    close.addEventListener('click', () => closeFieldEditor())
    head.append(close)
    box.append(head)

    // 全部字段：图标 + 名称 + 类型 + 显示开关。点一行就切过去，抽屉不关。
    const list = mk('div', 'boardsFieldList')
    for (const col of columnList) {
      const item = mk('button', 'boardsFieldItem')
      item.type = 'button'
      item.dataset.fieldKey = col.key
      item.append(mk('span', 'boardsFieldIcon', FIELD_ICONS[col.type] || FIELD_ICONS.text))
      item.append(mk('span', 'boardsFieldName', col.label || col.key))
      item.append(mk('span', 'boardsFieldType', FIELD_LABELS[col.type] || col.type))
      if (view.hidden.includes(col.key)) item.classList.add('hidden')
      if (col.key === key) item.classList.add('active')
      item.addEventListener('click', () => renderFieldDrawer(col.key, null))
      // 上移/下移：调的是 board.columns 的顺序（系统列固定在最后，不参与排序）。
      // 系统列没有这两个按钮——它们永远排在业务列后面。
      if (!col.system) {
        const idx = columnDefs.findIndex((c) => c.key === col.key)
        const move = (dir) => {
          const next = [...columnDefs]
          const [item] = next.splice(idx, 1)
          next.splice(idx + dir, 0, item)
          void saveSchema(next, '列顺序已保存')
        }
        const up = mk('span', 'boardsFieldMove', '▲')
        up.title = '上移一列'
        up.addEventListener('click', (event) => {
          event.stopPropagation()
          if (idx > 0) move(-1)
        })
        const down = mk('span', 'boardsFieldMove', '▼')
        down.title = '下移一列'
        down.addEventListener('click', (event) => {
          event.stopPropagation()
          if (idx < columnDefs.length - 1) move(1)
        })
        item.append(up, down)
      }
      const eye = mk('span', 'boardsFieldEye', view.hidden.includes(col.key) ? '隐藏' : '显示')
      eye.title = view.hidden.includes(col.key) ? '点一下重新显示' : '点一下隐藏这一列'
      eye.addEventListener('click', (event) => {
        event.stopPropagation()
        toggleColumn(col.key)
      })
      item.append(eye)
      list.append(item)
    }
    const add = mk('button', 'boardsFieldItem')
    add.type = 'button'
    add.append(mk('span', 'boardsFieldIcon', '+'))
    add.append(mk('span', 'boardsFieldName', '＋ 表头字段'))
    add.addEventListener('click', () => renderFieldDrawer(null, null))
    list.append(add)
    box.append(list)

    const section = mk('div', 'boardsFieldSection')
    box.append(section)
    // 系统列（来源/添加时间）：只读。改名/改类型/删除都没有意义——它们是每块板
    // 自带的元信息，动它们只会把「这行哪来的」弄丢。要嫌占地方，用上面的显隐开关。
    if (existing?.system) {
      section.append(mk('h3', '', existing.label))
      section.append(
        mk(
          'p',
          'boardsFieldHint',
          '这是系统自带的默认列：每行都有，记录「这行数据哪来的 / 什么时候加的」。只读，'
            + '可在上面的列表里用「显示 / 隐藏」控制它出不出现在表格里。',
        ),
      )
      return
    }
    const source = existing || { label: '', type: 'text' }

    function line(label, control) {
      const row = mk('label', 'boardsDetailRow')
      row.append(mk('span', 'boardsDetailLabel', label))
      row.append(control)
      section.append(row)
      return { row, control }
    }
    const labelRow = line('列名', mk('input'))
    const labelInput = labelRow.control
    labelInput.type = 'text'
    labelInput.value = source.label || ''
    labelInput.placeholder = '例如：客户名称'
    labelInput.dataset.field = 'label'
    const typeRow = line('类型', mk('select'))
    const typeInput = typeRow.control
    for (const type of COLUMN_TYPES) {
      const option = mk('option', '', FIELD_LABELS[type] || type)
      option.value = type
      typeInput.append(option)
    }
    typeInput.value = source.type || 'text'
    typeInput.dataset.field = 'type'
    const optionsRow = line('选项（逗号分隔）', mk('input'))
    const optionsInput = optionsRow.control
    optionsInput.type = 'text'
    optionsInput.value = (source.options || []).join(', ')
    optionsInput.dataset.field = 'options'
    // 「选项」只对单选/多选有意义：别的类型留着这一行，用户会以为填了能生效。
    optionsRow.row.dataset.field = 'optionsRow'
    function syncOptionsRow() {
      optionsRow.row.hidden = !OPTION_TYPES.includes(typeInput.value)
    }
    typeInput.addEventListener('change', syncOptionsRow)
    syncOptionsRow()

    const editableRow = line('允许编辑', mk('input'))
    const editableInput = editableRow.control
    editableInput.type = 'checkbox'
    editableInput.checked = source.editable !== false
    editableInput.dataset.field = 'editable'

    const bar = mk('div', 'boardsFieldBar')
    const saveBtn = mk('button', '', '保存')
    saveBtn.type = 'button'
    saveBtn.addEventListener('click', () => {
      const label = String(labelInput.value || '').trim()
      if (!label) {
        error = '列名不能为空'
        renderNote()
        return
      }
      const column = {
        key: isNew ? autoColumnKey(label, columnDefs.map((item) => item.key)) : existing.key,
        label,
        type: typeInput.value,
        editable: Boolean(editableInput.checked),
      }
      // 改类型/改名字都不能把已有的列宽丢掉：宽度是拖出来的，不是这张表单管的。
      const keptWidth = Number(existing?.width)
      if (keptWidth > 0) column.width = keptWidth
      if (OPTION_TYPES.includes(column.type)) {
        column.options = parseOptions(optionsInput.value)
      }
      const next = columnDefs.map((item) => ({ ...item }))
      if (isNew) {
        const index = afterKey ? next.findIndex((item) => item.key === afterKey) : -1
        next.splice(index >= 0 ? index + 1 : next.length, 0, column)
      } else {
        const index = next.findIndex((item) => item.key === key)
        next[index] = column
      }
      saveSchema(next)
    })
    const cancelBtn = mk('button', '', '取消')
    cancelBtn.type = 'button'
    cancelBtn.addEventListener('click', () => closeFieldEditor())
    bar.append(saveBtn, cancelBtn)
    section.append(bar)
  }

  /** 显隐一列：隐藏是视图属性（不置脏），改了重建表格。 */
  function toggleColumn(key) {
    if (view.hidden.includes(key)) view.hidden = view.hidden.filter((item) => item !== key)
    else view.hidden.push(key)
    syncCurrentView()
    renderTable()
    // 重建后抽屉还停在原来那个字段上，别把用户弹回新建表单。
    renderFieldDrawer(key, null)
    persistViews()
  }

  async function saveSchema(columns, note = '表头已保存') {
    if (!activeId || busy || locked) return
    // 记住抽屉里当前选中的字段：保存后重开抽屉要停回同一格。
    const keepKey = fieldDrawerKey
    error = ''
    busy = true
    renderNote()
    renderDirty()
    try {
      const res = await ppx.call('rpa.saveBoardSchema', {
        board_id: activeId,
        columns,
        base_revision: revision,
      })
      if (!res || res.ok === false) {
        error =
          res?.code === 'BOARD_CONFLICT'
            ? `BOARD_CONFLICT：字段基于 r${res.expected}，磁盘已是 r${res.actual}。点刷新后再改。`
            : `${res?.code || 'SAVE_SCHEMA_FAILED'}：${res?.error || '字段保存失败'}`
        return
      }
      revision = res.revision
      columnDefs = res.columns || columns
      columnList = boardColumns(columnDefs)
      views = res.views || views
      const active = views.find((item) => item.id === activeViewId)
      view = copyView(active || view)
      renderViewControls()
      renderTable()
      // ★ 抽屉不关：用户调列顺序/改列名后通常还要接着调下一个，关掉会打断节奏。
      // 重新打开并停在刚才那个字段上（列顺序变了，但 key 没变）。
      renderFieldDrawer(keepKey, null)
      onStatus?.(`${note || '表头已保存'} · r${revision}`)
    } catch (err) {
      error = `${err?.code || '字段保存失败'}：${String(err?.message || err)}`
    } finally {
      busy = false
      renderDirty()
      renderNote()
    }
  }

  function closeDetail() {
    detailRowId = null
    if (el.boardsDetail) {
      el.boardsDetail.hidden = true
      el.boardsDetail.replaceChildren()
    }
  }

  function openRowDetail(row) {
    const data = row || {}
    if (!data._id || locked) return
    detailRowId = data._id
    const box = el.boardsDetail
    if (!box) return
    box.hidden = false
    box.replaceChildren()
    const head = mk('div', 'boardsDetailHead')
    head.append(mk('span', 'boardsDetailTitle', `记录 · ${data._id}`))
    const close = mk('button', 'boardsDetailClose', '关闭')
    close.type = 'button'
    close.addEventListener('click', () => closeDetail())
    head.append(close)
    box.append(head)

    for (const col of columnDefs) {
      const line = mk('label', 'boardsDetailRow')
      line.append(mk('span', 'boardsDetailLabel', col.label || col.key))
      if (col.type === 'image' || col.type === 'file') {
        // 附件列在记录卡里只读展示：改附件走「点格子 → 粘贴」，不做上传按钮（两套入口必然漂移）。
        const names = attachmentNames(data[col.key])
        if (!names.length) {
          line.append(mk('span', 'boardsDetailLabel', '（空）'))
          box.append(line)
          continue
        }
        const strip = mk('div', 'boardsDetailAssets')
        names.forEach((name, index) => {
          const url = assetUrls.get(name) || ''
          const title = originalName(col.key, name)
          if (col.type === 'image' && url) {
            const thumb = mk('img', 'boardsDetailThumb')
            thumb.src = url
            thumb.alt = title
            thumb.title = `${title}（点开看大图）`
            thumb.addEventListener('click', () => openAttachmentViewer(data._id, col.key, index))
            strip.append(thumb)
          } else {
            const item = mk('button', 'boardsDetailFile', `📎 ${title}`)
            item.type = 'button'
            item.addEventListener('click', () => openAttachmentViewer(data._id, col.key, index))
            strip.append(item)
          }
        })
        line.append(strip)
        box.append(line)
        continue
      }
      let control
      if (col.type === 'boolean') {
        control = mk('input')
        control.type = 'checkbox'
        control.checked = Boolean(data[col.key])
      } else if (col.type === 'select' && Array.isArray(col.options)) {
        control = mk('select')
        const blank = mk('option', '', '（空）')
        blank.value = ''
        control.append(blank)
        for (const option of col.options) {
          const item = mk('option', '', option)
          item.value = option
          control.append(item)
        }
        control.value = data[col.key] == null ? '' : String(data[col.key])
      } else {
        control = mk('input')
        control.type = col.type === 'number' ? 'number' : 'text'
        control.value = data[col.key] == null ? '' : String(data[col.key])
      }
      control.addEventListener('change', () => {
        let value = control.type === 'checkbox' ? control.checked : control.value
        if (col.type === 'number' && value !== '') value = Number(value)
        updateRowField(detailRowId, col.key, value)
      })
      line.append(control)
      box.append(line)
    }
    const meta = mk('div', 'boardsDetailMeta')
    meta.textContent = `来源 ${data._source || '—'} · 写入 ${data._at || '—'}`
    box.append(meta)
  }

  function updateRowField(rowId, key, value) {
    if (locked) return
    const target = rows.find((row) => row._id === rowId)
    if (!target) return
    target[key] = value
    refreshRecords()
    markDirty()
  }

  function deleteRowById(rowId) {
    if (busy || locked || !rowId) return
    const index = rows.findIndex((row) => row._id === rowId)
    if (index < 0) return
    const removed = rows[index]
    rows = rows.filter((row) => row._id !== rowId)
    selectedIds.delete(rowId)
    if (selectedId === rowId) selectedId = null
    if (detailRowId === rowId) closeDetail()
    refreshRecords()
    // 撤销：把删掉的行放回原位置
    pushUndo(
      () => {
        rows.splice(index, 0, removed)
        refreshRecords()
      },
      () => {
        rows = rows.filter((row) => row._id !== rowId)
        refreshRecords()
      },
    )
    markDirty()
  }

  function renderNote() {
    if (el.boardsNote) {
      el.boardsNote.className = error ? 'boardsNote error' : 'boardsNote'
      el.boardsNote.textContent = busy ? '读取中…' : error
    }
    if (el.boardsCount) el.boardsCount.textContent = items.length ? String(items.length) : ''
    if (el.boardsRefresh) el.boardsRefresh.disabled = busy
  }

  function renderList() {
    if (!el.boardsList) return
    el.boardsList.replaceChildren()
    if (!items.length) {
      el.boardsList.append(
        mk(
          'div',
          'boardsEmpty',
          '工作区里还没有信息板。点「新建」造一块，或在流程里用 board.append 写入。',
        ),
      )
      renderNote()
      return
    }
    for (const item of items) {
      const row = mk('button', 'boardRow')
      row.type = 'button'
      row.dataset.boardId = item.id
      if (item.id === activeId) row.classList.add('active')
      if (item.error) row.classList.add('error')
      row.append(mk('span', 'boardRowTitle', item.title || item.id))
      // id 由后端维护，界面不给人填，但流程里的 board.append 要靠它定位——
      // 所以列表里必须露出 id，否则「自动维护」等于「用户再也找不到这块板」。
      row.append(
        mk(
          'span',
          'boardRowMeta',
          item.error
            ? '读取失败'
            : `${item.rowCount} 行 · ${item.columnCount} 列 · ${item.id}`,
        ),
      )
      row.title = item.id
      // 坏板也能点：点了看具体报错，比「列表里静默少一条」好查。
      row.addEventListener('click', () => open(item.id))
      el.boardsList.append(row)
    }
    renderNote()
  }

  function showEmpty(text) {
    dropTable()
    closeDetail()
    closeFieldEditor()
    if (el.boardsGrid) el.boardsGrid.replaceChildren(mk('div', 'boardsEmpty', text))
  }

  function renderDirty() {
    // 表格没起来时按钮全灰：此刻点了也不会生效，放行等于让用户点了个假按钮。
    const live = Boolean(table) && activeId !== null && !locked
    if (el.boardsSave) el.boardsSave.disabled = !live || !dirty || busy
    if (el.boardsRevert) el.boardsRevert.disabled = !live || !dirty || busy
    if (el.boardsAddRow) el.boardsAddRow.disabled = !live || busy
    if (el.boardsDeleteRow) el.boardsDeleteRow.disabled = !live || selectedIds.size === 0 || busy
    if (el.boardsOpenDetail) el.boardsOpenDetail.disabled = !live || selectedIds.size !== 1
    renderBulk()
    if (el.boardsTitle) {
      if (dirty) el.boardsTitle.classList.add('dirty')
      else el.boardsTitle.classList.remove('dirty')
    }
  }

  /** 选中行时把工具条切成批量条：不另起一行，表格高度不跳。 */
  function renderBulk() {
    const count = selectedIds.size
    if (el.boardsBulk) el.boardsBulk.hidden = count === 0
    if (el.boardsBulkCount) el.boardsBulkCount.textContent = count ? `已选 ${count} 行` : ''
    renderStatus()
  }

  function clearSelection() {
    selectedIds.clear()
    selectedId = null
    renderTable()
  }

  function markDirty() {
    // 截断的板不许改：本地改了也存不下去（保存会删掉没显示的那一半）。
    if (locked) return
    dirty = true
    renderDirty()
    // 自动保存：改完停手 800ms 落盘。busy（正在存）时不重复排。
    if (autoSaveTimer) clearTimeout(autoSaveTimer)
    autoSaveTimer = setTimeout(() => {
      autoSaveTimer = null
      if (dirty && !busy && !locked && activeId) void save()
    }, AUTO_SAVE_DELAY)
  }

  /** 压一条撤销记录。op 是「怎么回退」的函数，redo 是「怎么重做」的函数。 */
  function pushUndo(undo, redo) {
    undoStack.push({ undo, redo })
    if (undoStack.length > UNDO_LIMIT) undoStack.shift()
    redoStack.length = 0 // 新操作清空重做栈（Excel 也这样）
  }

  function undo() {
    if (!undoStack.length || busy || locked) return
    const entry = undoStack.pop()
    redoStack.push(entry)
    entry.undo()
    // 撤销也是一次修改：标脏 + 自动保存
    markDirty()
  }

  function redo() {
    if (!redoStack.length || busy || locked) return
    const entry = redoStack.pop()
    undoStack.push(entry)
    entry.redo()
    markDirty()
  }

  function apply(res) {
    const board = res.board || {}
    const total = res.rowTotal ?? (board.rows || []).length
    // revision 与界面显示的同源：保存时原样带回做乐观锁，别从别处推。
    revision = typeof board.revision === 'number' ? board.revision : null
    dirty = false
    selectedId = null
    selectedIds.clear()
    // 截断的板只读：保存会把「没显示的那一半」整段删掉。
    locked = Boolean(res.truncated)
    if (el.boardsTitle) {
      const bits = [`${total} 行`, `r${board.revision}`]
      // 截断必须写在脸上：少显示一半却不说，比慢更糟。
      if (res.truncated) bits.push(`只显示前 ${(board.rows || []).length} 行（只读）`)
      // 板名走大字号、元信息走小灰字：一个标题里混两种信息，不拆开就只能一样大。
      el.boardsTitle.replaceChildren()
      el.boardsTitle.append(mk('span', 'boardsTitleName', board.title || board.id))
      el.boardsTitle.append(mk('span', 'boardsTitleMeta', bits.join(' · ')))
      el.boardsTitle.className = res.truncated ? 'boardsTitle warn' : 'boardsTitle'
    }
    // 换板 = 换一份数据和一套共享视图；activeView 由 board 文件说了算。
    columnDefs = board.columns || []
    columnList = boardColumns(columnDefs)
    rows = (board.rows || []).map((row) => ({ ...row }))
    views = (board.views || [
      { id: 'all', name: '全部', filter: '', groupBy: null, hidden: [], sort: [] },
    ]).map((item) => copyView(item))
    activeViewId = board.activeView || (views[0] && views[0].id) || ''
    view = copyView(views.find((item) => item.id === activeViewId) || views[0])
    activeCell = null
    assetTitles.clear()
    closeViewer()
    closeDetail()
    closeFieldEditor()
    renderViewControls()
    renderTable()
    renderDirty()
  }

  async function open(id) {
    if (busy) return
    // 切走会丢掉没保存的编辑，先问一句——「点了另一块板，改的东西没了」最招骂。
    if (dirty && id !== activeId) {
      const go = document.defaultView?.confirm?.('当前编辑还没保存，切换会丢掉。继续？')
      if (go === false) return
    }
    activeId = id
    error = ''
    renderList()
    busy = true
    renderNote()
    try {
      const res = await ppx.call('rpa.readBoard', { board_id: id })
      if (!res || res.ok === false) {
        error = `${res?.code || 'READ_FAILED'}：${res?.error || '读取失败'}`
        showEmpty(error)
        renderList()
        return
      }
      // 缩略图先到位再建表：canvas 里没有「图片加载完成再重画」的便宜路径，
      // 晚一步就只能看到占位块（或者靠整表重绘去补）。
      await preloadAssets(res.board)
      apply(res)
      // 切换板子：撤销栈清空（旧板子的操作不该回退到新板子上）。
      undoStack.length = 0
      redoStack.length = 0
      if (autoSaveTimer) {
        clearTimeout(autoSaveTimer)
        autoSaveTimer = null
      }
    } catch (err) {
      error = `${err?.code || '读取失败'}：${String(err?.message || err)}`
      showEmpty(error)
    } finally {
      busy = false
      renderDirty()
      renderNote()
    }
  }

  async function refresh() {
    if (busy) return
    busy = true
    error = ''
    renderNote()
    let target = null
    try {
      const res = await ppx.call('rpa.listBoards', {})
      items = (res && res.boards) || []
      if (!items.some((item) => item.id === activeId)) {
        activeId = items.length ? items[0].id : null
      }
      target = activeId
      renderList()
    } catch (err) {
      error = `${err?.code || '读取失败'}：${String(err?.message || err)}`
      renderList()
    } finally {
      busy = false
      renderNote()
    }
    if (target) await open(target)
    else if (!error) showEmpty('工作区里还没有信息板。')
  }

  function toggleNew(show) {
    if (!el.boardsNewForm) return
    el.boardsNewForm.hidden = !show
    if (!show) return
    error = ''
    renderNote()
    if (el.boardsNewName) el.boardsNewName.value = ''
    el.boardsNewName?.focus?.()
  }

  async function submitNew() {
    if (busy) return
    // 只填名称：id 由后端分配（自动维护），列也由后端给一列起点，
    // 表头之后在「编辑表头」里加。空名本地先拦，不必走一趟 RPC。
    const name = String(el.boardsNewName?.value || '').trim()
    if (!name) {
      error = '名称不能为空'
      renderNote()
      return
    }
    busy = true
    error = ''
    renderNote()
    try {
      const res = await ppx.call('rpa.createBoard', { title: name })
      if (!res || res.ok === false) {
        error = `${res?.code || 'CREATE_FAILED'}：${res?.error || '创建失败'}`
        return
      }
      toggleNew(false)
      activeId = res.board?.id || null
    } catch (err) {
      error = `${err?.code || '创建失败'}：${String(err?.message || err)}`
    } finally {
      busy = false
      renderNote()
    }
    // 失败时表单留在原地（改个名再试）；成功才重拉列表。
    if (!error) await refresh()
  }

  async function save() {
    if (!table || !activeId || busy || locked) return
    if (revision === null) {
      error = '这块板的版本未知（读取不完整），先刷新再改'
      renderNote()
      return
    }
    busy = true
    error = ''
    renderNote()
    renderDirty()
    try {
      const res = await ppx.call('rpa.saveBoard', {
        board_id: activeId,
        rows,
        base_revision: revision,
      })
      if (!res || res.ok === false) {
        // 冲突说得具体：用户要知道磁盘上是第几版、自己基于第几版。
        error =
          res?.code === 'BOARD_CONFLICT'
            ? `BOARD_CONFLICT：这块板已被其他流程改过（磁盘 r${res.actual}，你基于 r${res.expected}）。点「刷新」看最新数据再决定。`
            : `${res?.code || 'SAVE_FAILED'}：${res?.error || '保存失败'}`
        renderNote()
        return
      }
      revision = res.revision
      dirty = false
      items = items.map((item) =>
        item.id === activeId ? { ...item, rowCount: res.rowCount, revision: res.revision } : item,
      )
      renderList()
      const item = items.find((entry) => entry.id === activeId)
      if (el.boardsTitle) {
        el.boardsTitle.textContent = `${item?.title || activeId} · ${res.rowCount} 行 · r${res.revision}`
      }
      onStatus?.(`信息板已保存 · ${res.rowCount} 行 · r${res.revision}`)
    } catch (err) {
      error = `${err?.code || '保存失败'}：${String(err?.message || err)}`
    } finally {
      busy = false
      renderDirty()
      renderNote()
    }
  }

  async function revert() {
    if (!activeId || busy) return
    // 撤销 = 放弃本地编辑、按磁盘重读；不走「记住原始快照」那条路，省一份状态。
    dirty = false
    await open(activeId)
  }

  function blankRow() {
    const row = { _id: `r-${Date.now().toString(36)}${Math.floor(Math.random() * 1e4)}` }
    for (const col of columnDefs) row[col.key] = col.type === 'boolean' ? false : ''
    return row
  }

  function addRow() {
    if (!table || busy || locked) return
    const row = blankRow()
    rows.push(row)
    refreshRecords()
    // 撤销：把刚加的行拿掉
    pushUndo(
      () => {
        rows = rows.filter((item) => item._id !== row._id)
        refreshRecords()
      },
      () => {
        rows.push(row)
        refreshRecords()
      },
    )
    markDirty()
    // 新行排在可见行末尾（新增占位行之前）：滚过去并就地开编辑，否则用户以为点了没反应。
    // 行索引要算上表头层数——VTable 的行号是把表头算进去的。
    try {
      const dataIndex = table.columnHeaderLevelCount ?? 1
      const visibleIndex = rows.filter(matchFilter).length
      const last = dataIndex + visibleIndex - 1
      table.scrollToCell?.({ col: 1, row: last })
      table.startEditCell?.(1, last)
    } catch {
      // 滚动/开编辑失败不影响数据，别把新增整条断掉。
    }
  }

  function openSelectedDetail() {
    if (selectedIds.size !== 1) return
    const id = [...selectedIds][0]
    const target = rows.find((row) => row._id === id)
    if (target) openRowDetail(target)
  }

  function deleteRows() {
    if (!table || busy || locked) return
    if (!selectedIds.size) return
    const doomed = new Set(selectedIds)
    rows = rows.filter((row) => !doomed.has(row._id))
    selectedIds.clear()
    selectedId = null
    closeDetail()
    refreshRecords()
    markDirty()
    renderDirty()
  }

  el.boardsRefresh?.addEventListener('click', () => refresh())
  // 再点一次收起：同一个按钮既开也关，省一个「取消」按钮的心智负担。
  el.boardsNew?.addEventListener('click', () => toggleNew(el.boardsNewForm?.hidden !== false))
  el.boardsNewCancel?.addEventListener('click', () => toggleNew(false))
  el.boardsNewConfirm?.addEventListener('click', () => submitNew())
  el.boardsSave?.addEventListener('click', () => save())
  el.boardsRevert?.addEventListener('click', () => revert())
  el.boardsAddRow?.addEventListener('click', () => addRow())
  el.boardsDeleteRow?.addEventListener('click', () => deleteRows())
  el.boardsOpenDetail?.addEventListener('click', () => openSelectedDetail())
  el.boardsBulkClear?.addEventListener('click', () => clearSelection())
  el.boardsFilter?.addEventListener('input', () => {
    view.filter = String(el.boardsFilter.value || '')
    applyView()
  })
  el.boardsFilter?.addEventListener('change', () => {
    syncCurrentView()
    persistViews()
  })
  el.boardsGroupBy?.addEventListener('change', () => {
    view.groupBy = String(el.boardsGroupBy.value || '')
    syncCurrentView()
    applyView()
    persistViews()
  })
  el.boardsClearView?.addEventListener('click', () => clearView())
  el.boardsViewNew?.addEventListener('click', () => newView())
  el.boardsFieldNew?.addEventListener('click', () => openFieldEditor(null))
  // 粘贴图片挂在 document 上：canvas 不持有焦点，挂在表格容器上收不到 Ctrl+V。
  // 只处理「剪贴板里有图」的情况，文本粘贴照旧交给浏览器。
  document.addEventListener?.('paste', (event) => {
    handleImagePaste(event)
  })
  // Esc 关预览层：canvas 里没有焦点概念，键盘只能挂在 document 上。
  document.addEventListener?.('keydown', (event) => {
    if (event?.key === 'Escape' && el.boardsViewer) closeViewer()
    // Ctrl+Z 撤销 / Ctrl+Y 重做（Excel 的招牌快捷键）。
    // 只在信息板面板激活时响应，别抢编辑器的。
    if (!activeId || busy || locked) return
    if (event?.ctrlKey && event?.key === 'z') {
      event.preventDefault?.()
      undo()
    } else if (event?.ctrlKey && event?.key === 'y') {
      event.preventDefault?.()
      redo()
    }
  })
  renderList()
  renderDirty()

  return {
    refresh,
    open,
    /** 面板当前是否有未保存编辑：后台切页面前据此提示。 */
    isDirty: () => dirty,
    /** 判据用：当前数据真值（保存上传的就是它）。 */
    rows: () => rows,
    /** 判据用：表格实例（真实点击探针要按单元格坐标打点）。 */
    table: () => table,
    /** 探针用：预览层是否开着（canvas 无 DOM，预览是 DOM，可直接认）。 */
    viewerOpen: () => Boolean(el.boardsViewer),
    /** 探针用：把一格的附件几何算出来（真机上验「点哪儿会命中」）。 */
    hit: (col, row, event) => {
      const record = table?.getCellOriginRecord?.(col, row)
      if (!record) return null
      const key = columnKeyAt(col)
      const names = attachmentNames(record[key])
      return {
        key,
        names,
        rect: cellViewportRect(table, col, row),
        headerOffset: headerOffsetOf(table),
        rawEvent: { offsetX: event?.offsetX, offsetY: event?.offsetY },
        hit: hitAttachment(cellViewportRect(table, col, row), event, names.length),
        geo: (() => {
          const rect = cellViewportRect(table, col, row)
          const localX = (event?.offsetX || 0) - rect.left
          const localY = (event?.offsetY || 0) - rect.top
          const h = rect.height || 38
          const side = Math.max(18, Math.min(h - 8, 30))
          const slots = attachmentSlotXs(rect.width, names.length)
          return { localX, localY, top: (h - side) / 2, slots, count: names.length }
        })(),
      }
    },
  }
}
