import { ppx } from 'ppx-js'
import './style.css'
import './bridgeGuard.js'
// 信息板（M117）已随 M118 搬到管理后台页：`src/boards/panel.js` + `src/console.js`。
// 这里不再 import Tabulator——它是信息板的依赖，编辑器用不到，引进来只会撑大包体。
// 判据脚本仍会剥掉 import 后在 vm 里跑本文件，所以**顶层不许 new 任何外部控件**。

const DEPTH = ['#0969da', '#1a7f37', '#9a6700', '#8250df', '#bc4c00', '#0598bc']
// 摘要 token 的「值从哪来」（后端 `_token_tag` 给 tag，这里只负责说人话）。
// 颜色是主通道，这层文字进 tooltip——色盲用户看不出蓝/紫，但读得到「变量」。
const TAG_LABEL = {
  element: '元素引用',
  variable: '变量',
  expr: '表达式',
  python: 'Python',
  enum: '选项',
}
// 默认打开试验台副本，不碰 examples/ 里的既有流程。
// 想看的夹具叫 struct.json（同时含 action / if / forEach / try / return，四种节点形态都能点到）。
// 但**不能写死仓库内绝对路径**：后端 bootstrap 只扫 `examples/`、`workflows/`、`_sandbox/`，
// 写死的旧路径（`.harness/demo/ppx_probe/_sandbox/struct.json`）永远匹配不上列表，
// 编辑器一转正（ADR 0021）那条路就彻底死了 —— 所以按文件名认，认不出就退回列表首项。
const DEMO_FLOW_NAME = 'struct.json'

/* 控制流是 workflow AST 节点，不是 catalog 里的 manifest 命令（AGENTS.md 规则 1）。
   所以它们不进 89 条指令的分组，单独一组，点击走 rpa.insertControlNode。
   id 必须与后端 _CONTROL_TEMPLATES 的键一致。 */
const CONTROL_NODES = [
  { id: 'if', label: '如果 / 否则', control: true, description: '按条件选择要执行的分支。' },
  { id: 'forEach', label: '循环每一项', control: true, description: '逐项处理列表或集合中的内容。' },
  { id: 'forEachElement', label: '循环相似元素', control: true, description: '选一个相似元素选择器，自动查出命中的一组元素逐个处理：每轮当前项是元素对象，可直接喂给点击/读取文本。' },
  { id: 'forRange', label: '次数循环', control: true, description: '按开始值、结束值和步长循环。' },
  { id: 'while', label: '条件循环', control: true, description: '条件成立时重复执行内部步骤。' },
  { id: 'break', label: '跳出循环', control: true, description: '立即结束当前所在的循环。' },
  { id: 'continue', label: '继续下次循环', control: true, description: '跳过本次剩余步骤，进入下一轮。' },
  { id: 'try', label: '尝试 / 捕获', control: true, description: '尝试执行步骤，出错时进入异常分支。' },
  { id: 'return', label: '返回', control: true, description: '结束流程并返回指定结果。' },
]
// 左侧分类只说用户做的事；底层命名空间仍保留在每条指令的悬浮提示里。
const NAMESPACE_LABELS = {
  board: '信息板',
  browser: '网页',
  clipboard: '剪贴板',
  data: '数据',
  desktop: '桌面',
  dict: '字典',
  http: '网络',
  json: 'JSON',
  list: '列表',
  ocr: '图像识别',
  system: '系统',
  text: '文本',
  workflow: '流程',
  control: '流程控制',
}
function namespaceLabel(ns) {
  return NAMESPACE_LABELS[ns] || ns
}

// 同源 iframe 里 HTML5 DnD 可用；自定义 MIME 避免把 JSON 当普通文本拖进输入框。
const DND_MIME = 'application/x-ppx-node'
// 元素库内部拖拽用**另一个** MIME：画布只认 DND_MIME（hasDragPayload），
// 复用同一个会让「拖元素经过画布」点亮一堆节点落点提示。
const DND_ELEM_MIME = 'application/x-ppx-element'

/* 版式（拖拽落点、底部 dock）都在 style.css 里，DOM 骨架在 editor.html 里（M118 起 index.html 是管理后台）。
   ADR 0022-R3 把原型目录改为三分支共享后，不再需要往 main.js 里塞运行时样式。 */

/* 底部 dock：元素资产 / 全局参数 / 运行日志，结构见 editor.html。 */

const el = {
  status: document.querySelector('#status'),
  picker: document.querySelector('#flowPicker'),
  compile: document.querySelector('#compileBtn'),
  aiDraft: document.querySelector('#aiDraftBtn'),
  aiDraftPanel: document.querySelector('#aiDraftPanel'),
  aiDraftClose: document.querySelector('#aiDraftClose'),
  aiDraftProvider: document.querySelector('#aiDraftProvider'),
  aiDraftCancel: document.querySelector('#aiDraftCancel'),
  aiDraftNote: document.querySelector('#aiDraftNote'),
  aiDraftReview: document.querySelector('#aiDraftReview'),
  aiChatLog: document.querySelector('#aiChatLog'),
  aiDraftMessage: document.querySelector('#aiDraftMessage'),
  aiDraftSend: document.querySelector('#aiDraftSend'),
  aiDraftNew: document.querySelector('#aiDraftNew'),
  aiDraftHistory: document.querySelector('#aiDraftHistory'),
  run: document.querySelector('#runBtn'),
  stop: document.querySelector('#stopBtn'),
  runBox: document.querySelector('#runBox'),
  runTitle: document.querySelector('#runTitle'),
  runLog: document.querySelector('#runLog'),
  search: document.querySelector('#search'),
  cmds: document.querySelector('#cmds'),
  commandPreview: document.querySelector('#commandPreview'),
  cmdCount: document.querySelector('#cmdCount'),
  title: document.querySelector('#flowTitle'),
  cardTools: document.querySelector('#cardTools'),
  nodeSearch: document.querySelector('#nodeSearch'),
  cardFilters: document.querySelector('#cardFilters'),
  cardFilterCount: document.querySelector('#cardFilterCount'),
  cards: document.querySelector('#cards'),
  detail: document.querySelector('#detail'),
  rpcMs: document.querySelector('#rpcMs'),
  compileOut: document.querySelector('#compileOut'),
  // M109：右栏拆成浮层。form / save / revert / dirty / unset / rpcMs / detail /
  // compileOut 的 id 一个没改（只是父节点从 aside#right 换成 section#nodeFloat），
  // 所以下面十几处写入路径全都不用动。
  float: document.querySelector('#nodeFloat'),
  // 打开编辑窗时铺满全屏的遮罩：编辑期间画布 / 左栏 / 顶栏都不许点，
  // 否则「点了别的指令 → 弹未保存提示 → 刚填的东西丢不丢」成了每次都要答的题。
  floatMask: document.querySelector('#floatMask'),
  floatHead: document.querySelector('#nodeFloatHead'),
  floatClose: document.querySelector('#nodeFloatClose'),
  floatTitle: document.querySelector('#nodeFloatTitle'),
  form: document.querySelector('#paramForm'),
  save: document.querySelector('#saveBtn'),
  revert: document.querySelector('#revertBtn'),
  dirty: document.querySelector('#dirty'),
  unset: document.querySelector('#unset'),
  elemBody: document.querySelector('#elemBody'),
  elemDetail: document.querySelector('#elemDetail'),
  elemCount: document.querySelector('#elemCount'),
  elemCapture: document.querySelector('#elemCapture'),
  elemCaptureImage: document.querySelector('#elemCaptureImage'),
  elemSearch: document.querySelector('#elemSearch'),
  elemVerifyAll: document.querySelector('#elemVerifyAll'),
  elemLibLayer: document.querySelector('#elemLibLayer'),
  dialog: document.querySelector('#elemDialog'),
  dialogTitle: document.querySelector('#elemDialogTitle'),
  dialogName: document.querySelector('#elemDialogName'),
  dialogMeta: document.querySelector('#elemDialogMeta'),
  dialogNote: document.querySelector('#elemDialogNote'),
  dialogSave: document.querySelector('#elemDialogSave'),
  dialogCancel: document.querySelector('#elemDialogCancel'),
  dialogClose: document.querySelector('#elemDialogClose'),
  dialogEditor: document.querySelector('#elemDialogEditor'),
  dialogTreePane: document.querySelector('#elemTreePane'),
  dialogAttrPane: document.querySelector('#elemAttrPane'),
  dialogSimplePane: document.querySelector('#elemSimplePane'),
  dialogLevels: document.querySelector('#elemDialogLevels'),
  dialogAttrs: document.querySelector('#elemDialogAttrs'),
  dialogSelector: document.querySelector('#elemDialogSelector'),
  dialogPreviewField: document.querySelector('#elemDialogPreviewField'),
  dialogPreview: document.querySelector('#elemDialogPreview'),
  dialogRecapture: document.querySelector('#elemDialogRecapture'),
  dialogSimilar: document.querySelector('#elemDialogSimilar'),
  dialogValidate: document.querySelector('#elemDialogValidate'),
  hotkeyHint: document.querySelector('#elemHotkeyHint'),
  // 校验：提示条 + 命中截图（与 win32 编辑框同一套语义）
  toast: document.querySelector('#elemToast'),
  dialogShot: document.querySelector('#elemDialogShot'),
  dialogShotImg: document.querySelector('#elemDialogShotImg'),
  dialogSaveContinue: document.querySelector('#elemDialogSaveContinue'),
  dock: document.querySelector('#bottomDock'),
  dockFold: document.querySelector('.dockFold'),
  dockResize: document.querySelector('#dockResize'),
  globalsRows: document.querySelector('#globalsRows'),
  globalsCount: document.querySelector('#globalsCount'),
  globalsAdd: document.querySelector('#globalsAdd'),
  globalsSave: document.querySelector('#globalsSave'),
  globalsRevert: document.querySelector('#globalsRevert'),
  globalsNote: document.querySelector('#globalsNote'),
}

/* ---- 底部 dock：元素资产 / 图像资产 / 全局参数 / 运行日志 -------------------
 * 前三块原本分散：元素资产缩在右栏、运行日志缩在中栏、全局参数没有界面；
 * 图像资产本轮只占一个 tab，放按图捕获入口。
 * 现在整块搬进横跨三列的底栏，节点 id 一个不改，所以 renderElementsPanel /
 * setRunTitle / runLog 的既有写入路径原样有效（只是父节点换了）。
 */
const DOCK_TABS = [
  { key: 'elements', label: '元素资产' },
  { key: 'images', label: '图像资产' },
  { key: 'globals', label: '全局参数' },
  { key: 'log', label: '运行日志' },
]
const GLOBAL_KINDS = [
  { id: 'string', label: '文本' },
  { id: 'number', label: '数字' },
  { id: 'boolean', label: '布尔' },
  { id: 'json', label: 'JSON' },
]

const dockTabs = {}
const dockPanels = {}
let dockActive = 'globals'
let globalsSaved = {}
let globalsRows = []
let globalsDirty = false
let globalsError = ''
let globalsBusy = false
// 函数定义的执行顺序），状态放在函数区会撞 TDZ——`Cannot access before initialization`。

function activateDockTab(key) {
  if (!DOCK_TABS.some((tab) => tab.key === key)) return
  dockActive = key
  for (const tab of DOCK_TABS) {
    const action = tab.key === key ? 'add' : 'remove'
    dockTabs[tab.key]?.classList[action]('active')
    dockPanels[tab.key]?.classList[action]('active')
  }
}

/* ---- 底栏高度：顶边拖拽 + 记住高度（M94）---------------------------------
 * CSS 的 clamp 只解决「默认够高」；元素一多还是得按屏幕自己拉。这里把影刀式
 * 可拖拽底栏接上：上拖加高、下拖压低，范围夹在 140px ~ 视口减 160px（给顶栏和
 * 画布留地方），拉完写 localStorage，刷新后保持。折叠态由 CSS 隐藏手柄。
 */
const DOCK_H_MIN = 140
const DOCK_H_RESERVE = 160
const DOCK_H_KEY = 'rpa.dockHeight'
function dockHeightBounds() {
  const vh = typeof window !== 'undefined' && Number.isFinite(window.innerHeight)
    ? window.innerHeight : 900
  return { min: DOCK_H_MIN, max: Math.max(DOCK_H_MIN, vh - DOCK_H_RESERVE) }
}
function savedDockHeight() {
  if (typeof localStorage === 'undefined') return 0
  try { return Number(localStorage.getItem(DOCK_H_KEY)) || 0 } catch { return 0 }
}
function saveDockHeight(px) {
  if (typeof localStorage === 'undefined') return
  try { localStorage.setItem(DOCK_H_KEY, String(px)) } catch { /* 隐私模式不阻止拖拽 */ }
}
function setDockHeight(px) {
  const { min, max } = dockHeightBounds()
  const height = Math.round(Math.min(max, Math.max(min, px)))
  el.dock.style.height = `${height}px`
  return height
}
function bindDockResize() {
  const grip = el.dockResize
  if (!grip || !el.dock) return
  const saved = savedDockHeight()
  const bounds = dockHeightBounds()
  if (saved >= bounds.min && saved <= bounds.max) setDockHeight(saved)

  let startY = 0
  let startH = 0
  let onMove = null
  let onUp = null
  grip.addEventListener('mousedown', (event) => {
    if (el.dock.classList.contains('collapsed')) return
    const box = el.dock.getBoundingClientRect?.()
    const measured = box && Number.isFinite(box.height) ? box.height : 0
    startH = measured || (saved > 0 ? saved : 320)
    startY = Number.isFinite(event.clientY) ? event.clientY : 0
    grip.classList.add('dragging')
    onMove = (move) => {
      if (!Number.isFinite(move.clientY)) return
      setDockHeight(startH + (startY - move.clientY))
    }
    onUp = () => {
      grip.classList.remove('dragging')
      document.removeEventListener?.('mousemove', onMove)
      document.removeEventListener?.('mouseup', onUp)
      onMove = onUp = null
      const px = parseFloat(el.dock.style.height)
      if (Number.isFinite(px)) saveDockHeight(px)
    }
    document.addEventListener?.('mousemove', onMove)
    document.addEventListener?.('mouseup', onUp)
    event.preventDefault?.()
  })
}

/* ---- 节点详情浮层：非模态、可拖、可关（M109）-------------------------------
 * 右栏 340px 装不下 click 的 13 个字段 + 分组 + 输出变量，改成浮层后中栏吃满宽度。
 * 不遮罩：点卡片即开、点别的卡片就地换内容（位置不动），能边看流程边填。
 * 关闭只是 hidden，不动 fields / exprModes —— 再点同一张卡片会重新走 RPC 拉一份，
 * 所以不存在「关了还偷偷脏着」的中间态。
 */
const FLOAT_MARGIN = 12   // 离视口边缘的最小距离，贴边会点不到边框
const FLOAT_TOP = 64      // 顶栏高度 + 余量：默认别盖住「编译校验 / 运行」
const FLOAT_DEFAULT_W = 460

/* 浮层必须**完整**留在视口里：能拖到屏幕外就再也抓不回来了（它是 fixed，
 * 不属于任何可滚动容器，也没有任务栏图标可点）。窗口比浮层还窄时 max < min，
 * 用 Math.max 让 min 赢 —— 宁可右边被裁一点，也不能把左上角拖出屏幕。 */
function floatBounds(vw, vh, width, height) {
  const minLeft = FLOAT_MARGIN
  const minTop = FLOAT_MARGIN
  return {
    minLeft,
    minTop,
    maxLeft: Math.max(minLeft, vw - width - FLOAT_MARGIN),
    maxTop: Math.max(minTop, vh - height - FLOAT_MARGIN),
  }
}

function setFloatPos(left, top) {
  if (!el.float) return { left: 0, top: 0 }
  const box = el.float.getBoundingClientRect?.()
  const width = box && Number.isFinite(box.width) && box.width > 0 ? box.width : FLOAT_DEFAULT_W
  const height = box && Number.isFinite(box.height) && box.height > 0 ? box.height : 0
  const vw = Number.isFinite(window.innerWidth) ? window.innerWidth : 1280
  const vh = Number.isFinite(window.innerHeight) ? window.innerHeight : 900
  const bounds = floatBounds(vw, vh, width, height)
  const x = Math.round(Math.min(bounds.maxLeft, Math.max(bounds.minLeft, Number(left) || 0)))
  const y = Math.round(Math.min(bounds.maxTop, Math.max(bounds.minTop, Number(top) || 0)))
  el.float.style.left = `${x}px`
  el.float.style.top = `${y}px`
  return { left: x, top: y }
}

/* 浮层落点：跟被编辑那张卡片挂钩，而不是固定贴屏幕右上角。
 *
 * 原来固定右上角——双击第 1 行卡片，浮层出现在屏幕另一端，眼睛要在两处之间来回。
 * 但卡片是**满宽**的（占掉整个中栏），右侧根本放不下 460px 的窗：要么翻到左边盖住
 * 指令栏，要么怼到屏幕外。所以改成「浮在这张卡片上、右缘对齐」——位置随卡片走，
 * 视觉上是从这一行长出来的，视线不用离开卡片区。 */
const FLOAT_GAP = 12
function floatSpotFor(card, width, vw, vh) {
  const fallback = { left: vw - width - 20, top: FLOAT_TOP }
  const nodeId = card && card.id
  if (!nodeId || !el.cards || typeof el.cards.querySelector !== 'function') return fallback
  let row = null
  try {
    const escaped = typeof CSS !== 'undefined' && CSS.escape ? CSS.escape(nodeId) : nodeId
    row = el.cards.querySelector(`[data-node-id="${escaped}"]`)
  } catch {
    row = null
  }
  const rect = row && row.getBoundingClientRect ? row.getBoundingClientRect() : null
  if (!rect || !Number.isFinite(rect.top) || !(rect.width > 0)) return fallback
  // 右缘与卡片右缘留 12px 对齐；卡片贴屏幕右边时再往左收进视口
  const left = Math.max(FLOAT_MARGIN, Math.min(rect.right, vw - FLOAT_MARGIN) - width - FLOAT_GAP)
  // 上下跟卡片顶对齐；卡片贴近底部时上提一点，别让窗跑出视口
  const top = Math.max(FLOAT_TOP, Math.min(rect.top, vh - 260))
  return { left, top }
}

function openNodeFloat(card) {
  if (!el.float) return
  // hidden 的（或从没显示过的）才落位：切换节点时保留用户拖到的位置，
  // 每点一下就跳回右上角的话，连续核对几个节点会一直拽同一块地方。
  if (el.float.hidden !== false) {
    el.float.hidden = false
    const box = el.float.getBoundingClientRect?.()
    const width = box && Number.isFinite(box.width) && box.width > 0 ? box.width : FLOAT_DEFAULT_W
    const vw = Number.isFinite(window.innerWidth) ? window.innerWidth : 1280
    const vh = Number.isFinite(window.innerHeight) ? window.innerHeight : 900
    const spot = floatSpotFor(card, width, vw, vh)
    setFloatPos(spot.left, spot.top)
  }
  // 模态：编辑窗开着就把其它区域罩住。遮罩在浮层之下（z 25 < 30），
  // 所以浮层自己的按钮、fx 菜单、提示条照常能点。
  if (el.floatMask) el.floatMask.hidden = false
  if (el.floatTitle) el.floatTitle.textContent = (card && card.label) || '节点详情'
}

function closeNodeFloat() {
  if (!el.float) return
  el.float.hidden = true
  if (el.floatMask) el.floatMask.hidden = true
}

function bindNodeFloatDrag() {
  const head = el.floatHead
  if (!head || !el.float) return
  let startX = 0
  let startY = 0
  let startLeft = 0
  let startTop = 0
  let onMove = null
  let onUp = null
  head.addEventListener('mousedown', (event) => {
    // 关闭按钮长在头部：在它上面按下不该开始拖，否则松手时会顺手关掉
    if (event.target === el.floatClose) return
    const box = el.float.getBoundingClientRect?.()
    startLeft = box && Number.isFinite(box.left) ? box.left : parseFloat(el.float.style.left) || FLOAT_MARGIN
    startTop = box && Number.isFinite(box.top) ? box.top : parseFloat(el.float.style.top) || FLOAT_TOP
    startX = Number.isFinite(event.clientX) ? event.clientX : 0
    startY = Number.isFinite(event.clientY) ? event.clientY : 0
    head.classList.add('dragging')
    onMove = (move) => {
      if (!Number.isFinite(move.clientX)) return
      setFloatPos(startLeft + (move.clientX - startX), startTop + (move.clientY - startY))
    }
    onUp = () => {
      head.classList.remove('dragging')
      document.removeEventListener?.('mousemove', onMove)
      document.removeEventListener?.('mouseup', onUp)
      onMove = onUp = null
    }
    document.addEventListener?.('mousemove', onMove)
    document.addEventListener?.('mouseup', onUp)
    event.preventDefault?.()
  })
  el.floatClose?.addEventListener('click', closeNodeFloat)
}

/* 视口变小要把浮层重新夹一次。浮层是 fixed + 像素 left/top：最大化时按大视口算出的
 * 坐标（如 left 1448）在还原成小窗口后仍原样保留，于是整块留在新视口右边之外 ——
 * 用户看到的就是「还原窗口后指令编辑窗被画布/窗口边挡掉、抓不回来」。
 * 还在视口里就原地不动：setFloatPos 只往下夹，不会把用户拖到的位置拽回来。 */
function clampFloatIntoView() {
  if (!el.float || el.float.hidden === true) return
  // 最小化时个别宿主会报 0×0 的视口：拿它算边界会把浮层甩到左上角，还原后又「夹得住」，
  // 用户就再也看不到了。退化视口直接跳过，等真的放大回来再夹。
  const vw = Number(window && window.innerWidth) || 0
  const vh = Number(window && window.innerHeight) || 0
  if (vw <= 0 || vh <= 0) return
  const left = parseFloat(el.float.style.left)
  const top = parseFloat(el.float.style.top)
  setFloatPos(
    Number.isFinite(left) ? left : FLOAT_MARGIN,
    Number.isFinite(top) ? top : FLOAT_TOP,
  )
}

function bindNodeFloatResize() {
  // 渲染层判据的最小 DOM shim 只给 document、没有 window（见 bindDockResize 的口径），
  // 这里按同样的方式兜住：真实页面永远有 window，替身环境不该因此整片挂掉。
  if (!el.float || typeof window === 'undefined') return
  // 单独绑：不依赖拖拽用的头部节点，也不进 bindBottomDock 的数量守卫。
  window.addEventListener?.('resize', clampFloatIntoView)
}

function bindBottomDock() {
  const tabNodes = Array.from(document.querySelectorAll('.dockTab') || [])
  const panelNodes = Array.from(document.querySelectorAll('.dockPanel') || [])
  // 渲染层判据的最小 DOM shim 没有完整选择器；真实页面里两列各 3 个。
  if (tabNodes.length !== DOCK_TABS.length || panelNodes.length !== DOCK_TABS.length) return
  for (const tab of DOCK_TABS) {
    const button = tabNodes.find((n) => n.dataset.tab === tab.key)
    const panel = panelNodes.find((n) => n.dataset.panel === tab.key)
    if (!button || !panel) return
    dockTabs[tab.key] = button
    dockPanels[tab.key] = panel
    button.addEventListener('click', () => activateDockTab(tab.key))
  }
  if (el.dockFold) {
    let folded = false
    el.dockFold.addEventListener('click', () => {
      folded = !folded
      el.dock.classList[folded ? 'add' : 'remove']('collapsed')
      el.dockFold.textContent = folded ? '展开' : '收起'
    })
  }
  // 两个 details 在 HTML 里已 open，这里再钉一次：runFlow 也会重设，别让旧态复活。
  bindDockResize()
  if (el.runBox) {
    el.runBox.hidden = false
    el.runBox.open = true
  }
  const elemBox = document.querySelector('#elemBox')
  if (elemBox) elemBox.open = true
  bindGlobalsPanel()
  bindElementTools()
  activateDockTab(dockActive)
  renderGlobals()
}

/* ---- 全局参数：编辑的是 workflow.inputs 声明 ------------------------------
 * 权威规则在 rpa_core.model.inputs（名称格式 / 保留名 / 默认值 JSON），前端只做
 * 「非空、不重名、JSON 能解析、类型对得上」这层语法预检，不复制一套标识符规则。
 * 行内文本按类型编码成 JSON 文本再交给 rpa.saveFlowInputs，与 Qt RunParamsDialog 同口径。
 */
function globalsFromInputs(inputs) {
  return Object.entries(inputs || {}).map(([name, value]) => {
    const kind =
      typeof value === 'string'
        ? 'string'
        : typeof value === 'number'
          ? 'number'
          : typeof value === 'boolean'
            ? 'boolean'
            : 'json'
    return { name, kind, text: kind === 'string' ? value : JSON.stringify(value) }
  })
}

function encodeGlobalRow(row) {
  if (row.kind === 'string') return JSON.stringify(row.text)
  const text = String(row.text).trim()
  return text === '' ? 'null' : text
}

function globalsProblems() {
  const seen = new Set()
  const problems = []
  for (const row of globalsRows) {
    const name = String(row.name).trim()
    if (!name) {
      problems.push('参数名不能为空')
      continue
    }
    if (seen.has(name)) {
      problems.push(`参数名重复：${name}`)
      continue
    }
    seen.add(name)
    if (row.kind === 'string') continue
    let parsed
    try {
      parsed = JSON.parse(encodeGlobalRow(row))
    } catch {
      problems.push(`${name} 的默认值不是合法 JSON`)
      continue
    }
    if (row.kind === 'number' && typeof parsed !== 'number') problems.push(`${name} 应为数字`)
    if (row.kind === 'boolean' && typeof parsed !== 'boolean') problems.push(`${name} 应为 true / false`)
  }
  return problems
}

function bindGlobalsPanel() {
  if (el.globalsAdd) {
    el.globalsAdd.addEventListener('click', () => {
      globalsRows.push({ name: '', kind: 'string', text: '' })
      markGlobalsDirty()
      renderGlobals()
    })
  }
  if (el.globalsSave) el.globalsSave.addEventListener('click', () => saveGlobals())
  if (el.globalsRevert) {
    el.globalsRevert.addEventListener('click', () => {
      globalsRows = globalsFromInputs(globalsSaved)
      globalsDirty = false
      globalsError = ''
      renderGlobals()
    })
  }
}

function renderGlobalsNote() {
  if (!el.globalsNote) return
  el.globalsNote.className = globalsError ? 'globalsNote error' : 'globalsNote'
  el.globalsNote.textContent = globalsError || (globalsDirty ? '未保存' : `${globalsRows.length} 项`)
  if (el.globalsSave) el.globalsSave.disabled = globalsBusy || (!globalsDirty && !globalsError)
  if (el.globalsRevert) el.globalsRevert.disabled = globalsBusy || !globalsDirty
  if (el.globalsAdd) el.globalsAdd.disabled = globalsBusy
  if (el.globalsCount) el.globalsCount.textContent = `${globalsRows.length} 项`
}

function markGlobalsDirty() {
  globalsDirty = true
  globalsError = ''
  renderGlobalsNote()
}

function renderGlobals() {
  if (!el.globalsRows) return
  el.globalsRows.replaceChildren()
  if (!globalsRows.length) {
    el.globalsRows.append(
      mk('div', 'globalsEmpty', '还没有全局参数。点「+ 添加参数」，之后在节点参数里用 ${inputs.名称} 引用。'),
    )
  }
  for (const [index, row] of globalsRows.entries()) {
    const line = mk('div', 'globalRow')
    const name = document.createElement('input')
    name.value = row.name
    name.placeholder = '如 keyword'
    name.setAttribute('aria-label', '参数名')
    name.addEventListener('input', () => {
      row.name = name.value
      markGlobalsDirty()
    })
    const kind = document.createElement('select')
    kind.setAttribute('aria-label', '类型')
    for (const option of GLOBAL_KINDS) {
      const item = document.createElement('option')
      item.value = option.id
      item.textContent = option.label
      kind.append(item)
    }
    kind.value = row.kind
    kind.addEventListener('change', () => {
      row.kind = kind.value
      markGlobalsDirty()
      renderGlobals()
    })
    const value = document.createElement('input')
    value.value = row.text
    value.placeholder = row.kind === 'string' ? '文本' : 'JSON'
    value.setAttribute('aria-label', '默认值')
    value.addEventListener('input', () => {
      row.text = value.value
      markGlobalsDirty()
    })
    const del = mk('button', 'globalDel', '×')
    del.type = 'button'
    del.title = '删除该参数'
    del.addEventListener('click', () => {
      globalsRows.splice(index, 1)
      markGlobalsDirty()
      renderGlobals()
    })
    line.append(name, kind, value, del)
    el.globalsRows.append(line)
  }
  renderGlobalsNote()
}

async function saveGlobals() {
  if (!currentPath || globalsBusy) return
  const problems = globalsProblems()
  if (problems.length) {
    globalsError = problems[0]
    renderGlobalsNote()
    return
  }
  const values = {}
  for (const row of globalsRows) values[String(row.name).trim()] = encodeGlobalRow(row)
  globalsBusy = true
  renderGlobalsNote()
  try {
    const res = await ppx.call('rpa.saveFlowInputs', { path: currentPath, values })
    globalsSaved = res.inputs || {}
    globalsRows = globalsFromInputs(globalsSaved)
    globalsDirty = false
    const compile = res.compile
    globalsError = compile && compile.ok === false ? `已保存，但编译不通过：${compile.error}` : ''
    setStatus(
      `全局参数已保存 · ${globalsRows.length} 项`,
      compile && compile.ok === false ? compile.error : '',
    )
    renderGlobals()
  } catch (error) {
    globalsError = `${error?.code || '保存失败'}：${String(error?.message || error)}`
  } finally {
    globalsBusy = false
    renderGlobalsNote()
  }
}

bindBottomDock()
// 浮层的拖动与关闭单独绑：它不依赖底栏，也不该被 bindBottomDock 的
// 「tab/panel 数量对不上就整体 return」守卫连坐。
bindNodeFloatDrag()
// 最大化/还原、拖窗口边缘都要重新夹一次（fixed 浮层不会跟着视口缩放）。
bindNodeFloatResize()

let commands = []
// 同一棵树原地展开：默认全收起，各分类独立保存展开状态；搜索临时切到结果页。
const expandedCommandGroups = new Set()
let selectedCommandId = '' // 单击只查看；双击/拖拽才插入，避免浏览指令时误改流程
let flows = []
let currentPath = null
let cards = []
const FLOW_CONTAINERS = new Set(['if', 'forEach', 'forEachElement', 'forRange', 'while', 'try'])
// 仅是画布视图状态：不写 workflow，也不改变运行；换流程时清空。
const collapsedFlowNodes = new Set()
// 卡片区的搜索与筛选（会话态，不落盘）：70 行流程滚五个屏，靠折叠找不到「第 34 行
// 那个点筛选的节点」。搜索命中时忽略折叠，否则藏在折叠分支里的节点搜出来也是空的。
let nodeQuery = ''
let nodeFilter = '' // '' | 'error' | 'missing' | 'bp'
// 断点是「本次编辑会话」的调试意图，不写进流程文件：runtime/CLI 的 --breakpoints
// 才是执行期事实源。换流程/节点被删时同步清掉，避免把旧 id 传给下一轮运行。
const breakpoints = new Set()
let selected = null // 当前选中的卡片
let fields = [] // 该节点的可编辑字段（服务端算的，含未设置的声明字段）
let groups = [] // 分组定义与顺序，服务端给；展示层用 Tab 分区
let paramTab = '' // 当前参数分类；节点切换时重置，表单联动重画时保留
// 输出变量列：与参数列是同一张表单的两半。`x-outputs` 声明「有哪些输出」，
// 值就是 node.output_aliases（跨节点引用的唯一稳定入口）。
let outputs = []
let panelMode = 'param' // param | struct —— 决定保存走哪个 RPC
let formError = null
// 从卡片摘要 token 点进来时要聚焦的字段。renderForm 会被元素候选异步重画一次，
// 焦点不能只在 selectCard 里设一次——记在这里，重画后由 renderForm 自己补回来。
let pendingFocusField = ''
// ★ ref-only：被引用参数故意不进 with，参数表里就是「未设置」。真值只在
// node.elementRefs 里，不渲染出来用户就会以为删除提示是假的、也找不到地方改。
let nodeRefs = {} // 当前节点的 elementRefs 编辑副本（param → 资产名）
// M110：换绑/解除都写 nodeRefs，没有基准就没法判脏——用户点了「更换」保存按钮却是灰的。
let savedRefs = {} // 打开节点（或上次保存成功）时的引用快照，脏判定与撤销都认它
let elemCapableKeys = null // null=还没问过后端；不猜参数键，事实源在内核 element_refs
let elemCapableLoading = false
let pendingUnbinds = new Set() // 待随「保存参数」一起提交的解除项
// 表达式模式只有 Python 一档：整段按 Python 求值。变量引用不再是「模式」——
// 它在参数框里就是一个胶囊（`{{变量}}`），插进去看得见、删得掉，没有开/关状态。
// ★ 编辑态双缓冲：普通文本与 python 各一槽；切模式时「先存当前槽、再取目标槽」，
//   缓冲只在内存里，落盘仍是「一个模式 + 一份值」（`_exprModes`）。
let exprModes = {} // 当前节点 _exprModes 的编辑副本（field → 'python'）
let savedModes = {} // 打开该节点时的快照，脏判定与撤销都以它为基准
let nodeComment = '' // 节点级用途注释（_comment），不是 JS 源码，也不是命令参数
let savedComment = ''
let exprSlots = {} // field → { text, python }
let scopeCache = null // 本节点的作用域清单（菜单首次打开时取一次）
let scopeMenuEl = null // 打开中的变量菜单浮层
// 待补元素所在的节点 id 集合：AI 生成的工作流把交互元素写成 elementRefs 占位，
// 这些节点在卡片上标「⚠ 待补」，并在元素面板里给出捕获入口。
let missingNodeIds = new Set()
// 最近一次「编译」的结论里**能归到节点**的那些错误：nodeId → message。
// ★ 只在点过顶栏「编译」之后才有值，且一直被保留到下一次编译——参数改了但没重编时
//   卡片仍红，这是对的（那条错误确实还没被证明修好），别在编辑动作里顺手清掉。
let compileErrors = new Map()
// 运行态：id/seen 是轮询游标（只追加），activeNode 用来在卡片上标「正在跑」
const RUN = { id: null, seen: 0, timer: null, running: false, activeNode: null, pausedAtNode: null }

function mk(tag, cls, text) {
  const n = document.createElement(tag)
  if (cls) n.className = cls
  if (text != null) n.textContent = text
  return n
}

/* 顶栏状态是单行省略的。长句会被夹断，所以「显示一行短的 + 全文进 tooltip」必须
   一起写：只 set textContent 会留下上一次的 tooltip，悬停时报出的是旧消息。 */
function setStatus(text, detail = '') {
  el.status.textContent = text
  el.status.title = detail || text
}

/* 参数加载耗时：平时不显示。
 *
 * 它原本常驻在浮层标题右侧，用户看到的是「节点详情 0.0 ms」——一个跟当前任务毫无
 * 关系、又看不懂的数字。但真慢的时候（大 manifest、冷盘）它是最有用的线索，所以
 * 不删，只在超过 200ms 时冒出来，完整数值留在 tooltip 里。 */
const RPC_MS_VISIBLE_FROM = 200
function setRpcMs(ms) {
  if (!el.rpcMs) return
  const slow = Number.isFinite(ms) && ms >= RPC_MS_VISIBLE_FROM
  el.rpcMs.textContent = slow ? `${Math.round(ms)} ms` : ''
  el.rpcMs.title = slow ? `这一步的参数加载用了 ${Math.round(ms)} ms（超过 ${RPC_MS_VISIBLE_FROM}ms 才显示）` : ''
}

function renderCommandPreview(command) {
  const box = el.commandPreview
  if (!box) return
  box.replaceChildren()
  if (!command) {
    box.hidden = true
    return
  }
  box.hidden = false
  box.append(mk('div', 'commandPreviewTitle', command.label))
  box.append(mk('div', 'commandPreviewMeta', `${namespaceLabel(command.control ? 'control' : command.ns)} · ${command.id}`))
  if (command.description) box.append(mk('div', 'commandPreviewDescription', command.description))
  if (command.required?.length) {
    box.append(mk('div', 'commandPreviewFields', `必填：${command.required.join('、')}`))
  }
  if (command.outputs?.length) {
    box.append(mk('div', 'commandPreviewFields', `输出：${command.outputs.join('、')}`))
  }
  box.append(mk('div', 'commandPreviewHint', '双击或拖入流程添加'))
}

function renderCommands(list) {
  el.cmds.replaceChildren()
  const q = el.search.value.trim().toLowerCase()
  const controls = q
    ? CONTROL_NODES.filter((c) => c.id.toLowerCase().includes(q) || c.label.includes(q))
    : CONTROL_NODES
  const groups = new Map()
  for (const c of list) {
    if (!groups.has(c.ns)) groups.set(c.ns, [])
    groups.get(c.ns).push(c)
  }

  const activate = (row, fn) => {
    row.setAttribute('role', 'button')
    row.tabIndex = 0
    row.addEventListener('click', fn)
    row.addEventListener('keydown', (event) => {
      if (event.key !== 'Enter' && event.key !== ' ') return
      event.preventDefault()
      fn()
    })
  }
  const appendCommand = (c, showNamespace = false, parent = el.cmds) => {
    const row = mk('div', 'cmd commandRow')
    row.dataset.commandId = c.id
    if (c.id === selectedCommandId) row.classList.add('selected')
    row.append(mk('span', 'commandLabel', c.label))
    if (showNamespace) row.append(mk('span', 'cmdNs', namespaceLabel(c.control ? 'control' : c.ns)))
    const commandTitle = c.control ? `插入结构节点：${c.id}` : c.id
    row.title = `${commandTitle}\n单击查看 · 双击或拖入流程添加`
    row.draggable = true
    row.addEventListener('dragstart', (event) =>
      setDragPayload(event, { mode: 'insert', command: c }, 'copy'),
    )
    row.addEventListener('click', () => {
      // 再点一次同一条 = 收起预览。预览是浮在列表上的（会盖住底部几行），
      // 没有关闭入口的话，看完想接着翻下面的指令只能去滚轮里找缝。
      if (selectedCommandId === c.id && el.commandPreview && !el.commandPreview.hidden) {
        selectedCommandId = ''
        el.cmds.querySelectorAll('.commandRow.selected').forEach((item) => item.classList.remove('selected'))
        setStatus('', '')
        renderCommandPreview(null)
        return
      }
      selectedCommandId = c.id
      el.cmds.querySelectorAll('.commandRow.selected').forEach((item) => item.classList.remove('selected'))
      row.classList.add('selected')
      setStatus(`已选中「${c.label}」`, '单击只查看；双击或拖入流程添加')
      renderCommandPreview(c)
    })
    row.addEventListener('dblclick', () => insertCommand(c))
    parent.append(row)
  }

  if (q) {
    // 搜索始终跨分类，不要求用户先进入某一组；清空后回到原来的分类页。
    el.cmds.dataset.view = 'search'
    for (const c of [...controls, ...list]) appendCommand(c, true)
    el.cmdCount.textContent = `${list.length} 条`
    return
  }

  el.cmds.dataset.view = 'tree'
  const appendCategory = (ns, items) => {
    const group = mk('div', 'nsTreeGroup')
    group.dataset.ns = ns
    const row = mk('div', 'cmd nsEntry')
    const expanded = expandedCommandGroups.has(ns)
    row.setAttribute('aria-expanded', String(expanded))
    row.title = `${expanded ? '收起' : '展开'}${namespaceLabel(ns)}分类 · ${items.length} 条指令`
    row.append(
      mk('span', 'nsLabel', namespaceLabel(ns)),
      mk('span', 'nsCount', `${items.length} 条`),
      mk('span', 'nsChevron', '›'),
    )
    activate(row, () => {
      if (expandedCommandGroups.has(ns)) expandedCommandGroups.delete(ns)
      else expandedCommandGroups.add(ns)
      renderCommands(commands)
    })
    group.append(row)
    if (expanded) {
      const children = mk('div', 'nsTreeChildren')
      for (const c of items) appendCommand(c, false, children)
      group.append(children)
    }
    el.cmds.append(group)
  }
  // 流程控制是编排骨架，固定先于具体指令。
  if (controls.length) appendCategory('control', controls)
  for (const [ns, items] of groups) appendCategory(ns, items)
  el.cmdCount.textContent = `${list.length} 条`
}

/** 插入一个真节点。双击走 anchor 末尾语义；拖入传 dropTarget 走显式落点。 */
async function insertCommand(command, dropTarget = null) {
  if (!currentPath) return
  // 选中「否则 / 异常」这类虚拟组行时，锚点是它的父容器 + 分支键；
  // 选中普通卡片时沿用原语义（容器进默认分支、叶子进父容器的当前分支）。
  const isGroup = selected?.kind === 'group'
  const anchor = isGroup ? selected.parentId : (selected?.id || '')
  const branch = isGroup ? selected.branch : ''
  const t0 = performance.now()
  try {
    const rpc = command.control ? 'rpa.insertControlNode' : 'rpa.insertNode'
    const args = { path: currentPath, anchor_id: anchor, branch }
    if (command.control) args.kind = command.id
    else args.command = command.id
    // 拖拽落点：服务端按 (parent_id, branch, index) 精确插入，不再追加到分支末尾。
    if (dropTarget) {
      args.anchor_id = ''
      args.branch = dropTarget.branch
      args.explicit = true
      args.parent_id = dropTarget.parentId
      args.index = dropTarget.index
    }
    const res = await ppx.call(rpc, args)
    if (!res.ok) {
      setStatus(`插入失败 ${res.code}：${res.error}`)
      return
    }
    cards = res.flow.cards
    const placed = res.placed
    renderCards()
    renderCompile(res.compile)
    const from = dropTarget ? '拖放落点' : `anchor ${placed.anchor || 'root'}`
    setStatus(`插入 ${command.label} → ${placed.parent}/${placed.branch}[${placed.index}] · ${res.bytes[0]}→${res.bytes[1]} B · ${res.ms} ms（${from}）`)
    // 新节点 with 是空的（与 Qt 一致），参数全未设置 ⇒ 直接跳到它，省一次点击
    const fresh = cards.find((c) => c.id === res.newNodeId)
    if (fresh) {
      await selectCard(fresh)
      // 落点是「anchor 所在分支的末尾」，常常不在当前视野里。不滚过去 + 闪一下，
      // 用户会觉得「点了没反应」，然后再点一次——生成两个重复节点。
      const row = el.cards.querySelector(`[data-node-id="${CSS.escape(fresh.id)}"]`)
      if (row) {
        row.scrollIntoView({ block: 'nearest' })
        row.classList.add('flash')
        row.addEventListener('animationend', () => row.classList.remove('flash'), { once: true })
      }
    }
  } catch (error) {
    setStatus(`${error.code}: ${error.message}`)
  } finally {
    setRpcMs(performance.now() - t0)
  }
}

/* ---- 拖拽：左栏拖入 + 画布 grip 排序 -------------------------------------
 * 两条通道共用一套落点。卡片的 parentId / branch / index 由 openFlow 下发，
 * 前端只算「落在哪一行的上半区还是下半区」，AST 怎么改全部交给后端。
 */
function setDragPayload(event, payload, effect) {
  event.dataTransfer.setData(DND_MIME, JSON.stringify(payload))
  event.dataTransfer.effectAllowed = effect
}

function readDragPayload(event) {
  const raw = event.dataTransfer.getData(DND_MIME)
  if (!raw) return null
  try {
    return JSON.parse(raw)
  } catch {
    return null
  }
}

// dragover 阶段读不到 data（浏览器只在 drop 时放开），但 types 一直可读。
function hasDragPayload(event) {
  return Array.from(event.dataTransfer.types || []).includes(DND_MIME)
}

function clearDropHint() {
  for (const row of el.cards.querySelectorAll('.drop-before, .drop-after, .drop-into')) {
    row.classList.remove('drop-before', 'drop-after', 'drop-into')
  }
}

function dragTarget(event) {
  const row = event.target instanceof Element ? event.target.closest('.card') : null
  const empty = { parentId: '', branch: '', index: -1, row: null, mode: '' }
  if (!row) return empty // 画布空白处 = root 末尾
  const card = cards.find((c) => (c.id || '') === row.dataset.cardId)
  if (!card) return empty
  if (card.kind === 'group') {
    // 虚拟组行代表整条分支，拖到它上面一律插这条分支的末尾
    return {
      parentId: card.parentId || '',
      branch: card.branch || '',
      index: card.index ?? 0,
      row,
      mode: 'into',
    }
  }
  const box = row.getBoundingClientRect()
  const before = event.clientY < box.top + box.height / 2
  return {
    parentId: card.parentId || '',
    branch: card.branch || '',
    index: (card.index ?? 0) + (before ? 0 : 1),
    row,
    mode: before ? 'before' : 'after',
  }
}

function showDropHint(target) {
  clearDropHint()
  if (target.row) target.row.classList.add(`drop-${target.mode}`)
}

async function moveCard(nodeId, target) {
  if (!currentPath) return
  const t0 = performance.now()
  try {
    const res = await ppx.call('rpa.moveNode', {
      path: currentPath,
      node_id: nodeId,
      parent_id: target.parentId,
      branch: target.branch,
      index: target.index,
    })
    if (!res.ok) {
      setStatus(`移动失败 ${res.code}：${res.error}`)
      return
    }
    cards = res.flow.cards
    renderCards()
    renderCompile(res.compile)
    const moved = res.moved
    setStatus(`移动 ${moved.nodeId} → ${moved.parent}/${moved.branch}[${moved.index}] · ${res.ms} ms`)
  } catch (error) {
    setStatus(`${error.code}: ${error.message}`)
  } finally {
    setRpcMs(performance.now() - t0)
  }
}

/* ---- 行内确认气泡 ---------------------------------------------------------
 * 删除节点原来走 `window.confirm`：那是宿主画的系统对话框，位置由它说了算
 * （窗口正中，甚至另一块屏幕），离刚点的那个「×」十万八千里。删除是就地决策，
 * 确认也应该就地出现：气泡贴着删除按钮，就地确认 / 就地取消。
 */
let confirmPop = null
let confirmPopCleanup = null

function closeConfirmPop(result = false) {
  if (confirmPopCleanup) {
    confirmPopCleanup()
    confirmPopCleanup = null
  }
  if (confirmPop && confirmPop.parentNode) confirmPop.parentNode.removeChild(confirmPop)
  confirmPop = null
  return result
}

/** 在 anchor 附近弹一个确认气泡，返回 Promise<boolean>（点外面 / Esc = 取消）。 */
function confirmPopover(anchor, { title, okText = '删除', cancelText = '取消' }) {
  closeConfirmPop(false)
  const rect = anchor && anchor.getBoundingClientRect
    ? anchor.getBoundingClientRect()
    : { left: 0, right: 0, top: 0, bottom: 0 }
  const box = mk('div', 'confirmPop')
  box.setAttribute('role', 'alertdialog')
  const text = mk('div', 'confirmPopText', title)
  const actions = mk('div', 'confirmPopActions')
  const ok = mk('button', 'confirmPopOk', okText)
  const cancel = mk('button', 'confirmPopCancel', cancelText)
  ok.type = cancel.type = 'button'
  actions.append(cancel, ok)
  box.append(text, actions)

  const vw = Number(window.innerWidth) || 1280
  const vh = Number(window.innerHeight) || 800
  const POP_W = 264
  const POP_H = 104
  // 右对齐按钮：删除按钮在卡片最右缘，气泡右缘对齐它，视线不用横移
  const left = Math.max(8, Math.min((rect.right || rect.left || 0) - POP_W, vw - POP_W - 8))
  // 默认落在按钮下方；下方放不下就翻到上方，绝不能伸出视口
  let top = (rect.bottom || 0) + 6
  if (top + POP_H > vh - 8) top = Math.max(8, (rect.top || 0) - POP_H - 6)
  box.style.left = `${Math.round(left)}px`
  box.style.top = `${Math.round(top)}px`

  let done = false
  let resolve = null
  const promise = new Promise((res) => { resolve = res })
  const finish = (value) => {
    if (done) return
    done = true
    closeConfirmPop()
    resolve(value)
  }
  const onOutside = (event) => {
    if (box.contains(event.target)) return
    finish(false)
  }
  const onKey = (event) => {
    if (event.key === 'Escape') {
      event.stopPropagation()
      finish(false)
    }
  }
  confirmPop = box
  confirmPopCleanup = () => {
    document.removeEventListener?.('mousedown', onOutside)
    document.removeEventListener?.('keydown', onKey)
  }
  ok.addEventListener('click', () => finish(true))
  cancel.addEventListener('click', () => finish(false))
  box.addEventListener('mousedown', (event) => event.stopPropagation())
  ;(document.body || el.cards).append(box)
  document.addEventListener?.('mousedown', onOutside)
  document.addEventListener?.('keydown', onKey)
  // 默认焦点给「取消」：删除是破坏性动作，回车不能顺手就删了
  if (typeof cancel.focus === 'function') cancel.focus()
  return promise
}

async function removeCard(card, anchor) {
  if (!currentPath) return
  const doomed = cards.find((c) => c.id === card.id)
  if (!doomed) return
  const ok = await confirmPopover(anchor, {
    title: `删除「${doomed.label}」？容器节点会连同里面的节点一起删。`,
  })
  if (!ok) return
  try {
    const res = await ppx.call('rpa.deleteNode', { path: currentPath, node_id: card.id })
    if (!res.ok) {
      setStatus(`删除失败 ${res.code}：${res.error}`)
      return
    }
    cards = res.flow.cards
    if (selected && res.removed.ids.includes(selected.id)) {
      selected = null
      fields = []
      groups = []
      renderForm()
      // 浮层里挂的是已被删掉的节点：留着它，下一次「保存」就是 NODE_NOT_FOUND
      closeNodeFloat()
    }
    renderCards()
    renderCompile(res.compile)
    const extra = res.removed.ids.length > 1 ? `（连带 ${res.removed.ids.length - 1} 个子节点）` : ''
    setStatus(`删除 ${res.removed.id}${extra} · ${res.bytes[0]}→${res.bytes[1]} B · ${res.ms} ms`)
  } catch (error) {
    setStatus(`${error.code}: ${error.message}`)
  }
}

function toggleBreakpoint(card) {
  if (!card || !card.id || card.kind === 'group' || card.draft) return
  if (breakpoints.delete(card.id)) {
    setStatus(`已取消第 ${card.no} 行断点`)
  } else {
    breakpoints.add(card.id)
    setStatus(`已在第 ${card.no} 行设断点 · 下次运行生效`)
  }
  renderCards()
}

function flowParent(card) {
  return cards.find((item) => item.kind !== 'group' && item.id === card?.parentId) || null
}

function isFlowDescendant(card, ancestorId) {
  let parent = flowParent(card)
  const seen = new Set()
  while (parent && !seen.has(parent.id)) {
    if (parent.id === ancestorId) return true
    seen.add(parent.id)
    parent = flowParent(parent)
  }
  return false
}

function flowStepCount(nodeId) {
  return cards.filter((card) => card.kind !== 'group' && isFlowDescendant(card, nodeId)).length
}

function flowCardHidden(card) {
  let parent = flowParent(card)
  const seen = new Set()
  while (parent && !seen.has(parent.id)) {
    if (collapsedFlowNodes.has(parent.id)) return true
    seen.add(parent.id)
    parent = flowParent(parent)
  }
  return false
}

function revealFlowCard(card) {
  let parent = flowParent(card)
  while (parent) {
    collapsedFlowNodes.delete(parent.id)
    parent = flowParent(parent)
  }
}

function toggleAllFlowFolds() {
  const containers = cards.filter((card) => FLOW_CONTAINERS.has(card.kind))
  if (collapsedFlowNodes.size) collapsedFlowNodes.clear()
  else for (const card of containers) collapsedFlowNodes.add(card.id)
  renderCards()
}

function flowFoldAllButton() {
  const button = mk('button', 'flowFoldAll', '全部折叠')
  button.type = 'button'
  button.addEventListener('click', toggleAllFlowFolds)
  return button
}

function renderCards() {
  // replaceChildren 会先把内容清空，滚动容器的 scrollTop 随之被夹到 0；
  // 于是「滚到第 20 行点它」会在重绘后跳回顶部，选中的卡片跑出视野。
  const keepTop = el.cards.scrollTop
  // ---- 搜索与筛选（长流程导航）--------------------------------------------
  // 命中项要**忽略折叠**：折叠的分支里藏着要改的那一步，搜出来却看不见等于没搜。
  const query = nodeQuery.trim().toLowerCase()
  const filtering = Boolean(query) || Boolean(nodeFilter)
  const matchesQuery = (card) => {
    if (!query) return true
    const haystack = [card.label, card.command, card.summary, card.comment]
      .filter(Boolean)
      .join(' ')
      .toLowerCase()
    return haystack.includes(query)
  }
  const matchesFilter = (card) => {
    if (nodeFilter === 'error') return compileErrors.has(card.id)
    if (nodeFilter === 'missing') return missingNodeIds.has(card.id)
    if (nodeFilter === 'bp') return breakpoints.has(card.id)
    return true
  }
  for (const id of breakpoints) {
    if (!cards.some((card) => card.id === id)) breakpoints.delete(id)
  }
  const containerIds = new Set(cards.filter((card) => FLOW_CONTAINERS.has(card.kind)).map((card) => card.id))
  for (const id of collapsedFlowNodes) {
    if (!containerIds.has(id)) collapsedFlowNodes.delete(id)
  }
  const foldAll = el.cardTools?.querySelector('.flowFoldAll')
  if (foldAll) {
    foldAll.disabled = !containerIds.size
    foldAll.textContent = collapsedFlowNodes.size ? '全部展开' : '全部折叠'
    foldAll.title = collapsedFlowNodes.size ? '展开全部控制节点' : '折叠全部控制节点'
  }
  const visibleCards = cards.filter(
    (card) => (filtering || !flowCardHidden(card)) && matchesQuery(card) && matchesFilter(card),
  )
  // 缩进只推左边界：把最深层数交给 CSS，由列表右侧留出等量空白，于是所有卡片的
  // 右边界落在同一条线上（深度不同不再让卡片一张比一张窄）。
  // 用**全部**卡片算最深：按筛选结果算的话，一开筛选右边界就往外跳一截。
  el.cards.style.setProperty(
    '--max-depth',
    String(cards.reduce((deepest, card) => Math.max(deepest, card.depth || 0), 0)),
  )
  el.cards.replaceChildren()
  for (const card of visibleCards) {
    const depth = card.depth || 0
    if (card.kind === 'group') {
      // 空分支 = 落点卡（虚线 + 「拖入指令」）；非空分支 = 细色带 + 小字。
      // 点它只会选中分支，不会弹指令选择，所以文案不能承诺「点选后添加」。
      const empty = !card.steps
      const group = mk(
        'div',
        'card group ' + (empty ? 'empty' : 'filled') +
          (selected && card.id && card.id === selected.id ? ' selected' : ''),
      )
      // 组行也要参与缩进与竖线，否则组行会漂在父节点左边的同一列
      group.dataset.depth = String(depth)
      group.dataset.cardId = card.id || ''
      group.dataset.branch = card.branch || ''
      group.style.setProperty('--depth-n', String(depth))
      group.append(
        mk('span', 'gdot'),
        mk('span', 'gname', card.label),
        mk('span', 'ghint', empty ? '空 · 拖入指令' : `· ${card.steps} 步`),
      )
      // 组行不是 AST 节点，但它是「往这条分支插节点」的唯一可见落点：可点、可键盘选中。
      if (card.branch) {
        group.title = empty
          ? `「${card.label}」分支还是空的：把左侧指令拖到这里；也可以先选中这一行再点指令`
          : `「${card.label}」分支有 ${card.steps} 步：把指令拖到这一行插到末尾；也可以先选中这一行再点指令`
        group.tabIndex = 0
        group.setAttribute('role', 'button')
        group.addEventListener('click', () => selectCard(card))
        group.addEventListener('keydown', (event) => {
          if (event.key !== 'Enter' && event.key !== ' ') return
          event.preventDefault()
          selectCard(card)
        })
      }
      el.cards.append(group)
      continue
    }
    const row = mk(
      'div',
      'card' +
        (card.draft ? ' draft' : '') +
        (selected && card.id === selected.id ? ' selected' : '') +
        (RUN.activeNode && card.id === RUN.activeNode ? ' running' : '') +
        (RUN.pausedAtNode && card.id === RUN.pausedAtNode ? ' paused' : '') +
        (missingNodeIds.has(card.id) ? ' missing' : '') +
        (compileErrors.has(card.id) ? ' invalid' : ''),
    )
    row.dataset.nodeId = card.id || ''
    row.dataset.cardId = card.id || ''
    row.dataset.depth = String(depth)
    row.style.setProperty('--depth-n', String(depth))
    row.style.setProperty('--accent', DEPTH[depth % DEPTH.length])
    // 只有 grip 可拖：整行 draggable 会跟「点选 / 删除 / 键盘空格」抢事件。
    // 先 append grip 再 append 其余内容：把手就是行首，跟左侧指令列表「从左拖出」
    // 方向一致。原来夹在行尾的删除按钮旁边，既靠后又只有 12px，很难看见也难抓。
    if (!card.draft) {
      const grip = mk('span', 'grip', '⠿')
      grip.title = '拖动排序：拖到目标行的上半区插在前面，下半区插在后面'
      grip.draggable = true
      grip.addEventListener('dragstart', (event) => {
        event.stopPropagation()
        setDragPayload(event, { mode: 'move', nodeId: card.id }, 'move')
      })
      row.append(grip)
    }
    if (!card.draft && card.id) {
      const on = breakpoints.has(card.id)
      const bp = mk('button', 'bp' + (on ? ' on' : ''), on ? '●' : '○')
      bp.type = 'button'
      bp.dataset.nodeId = card.id
      bp.setAttribute('aria-pressed', on ? 'true' : 'false')
      bp.title = on ? '取消断点（下次运行生效）' : '设断点（下次运行生效）'
      bp.addEventListener('click', (event) => {
        event.stopPropagation()
        toggleBreakpoint(card)
      })
      row.append(bp)
    }
    row.append(mk('span', 'no', String(card.no)))
    if (FLOW_CONTAINERS.has(card.kind)) {
      const collapsed = collapsedFlowNodes.has(card.id)
      if (collapsed) row.classList.add('collapsed')
      const fold = mk('button', 'cardFold', collapsed ? '▸' : '▾')
      fold.type = 'button'
      fold.setAttribute('aria-expanded', collapsed ? 'false' : 'true')
      fold.title = collapsed ? `展开内部 ${flowStepCount(card.id)} 步` : '折叠内部步骤'
      fold.addEventListener('click', (event) => {
        event.stopPropagation()
        if (collapsedFlowNodes.has(card.id)) collapsedFlowNodes.delete(card.id)
        else collapsedFlowNodes.add(card.id)
        renderCards()
      })
      row.append(fold)
    }
    // 指令名称始终保留：它回答「这是哪条指令」，摘要负责把参数读成具体动作。
    row.append(mk('span', 'name', card.label))
    // 「执行脚本」这种不含参数的摘要没有增量信息：有备注时让备注直接跟在名称后。
    // 但点击对象、截图路径等有效摘要仍保留，不能因写了备注又丢掉实际操作。
    const hasParamSummary = (card.summaryTokens || []).some((token) => token.kind === 'field')
    const showSummary = !card.comment || hasParamSummary
    let summaryShown = false
    if (showSummary && card.summaryTokens && card.summaryTokens.length) {
      const sum = mk('span', card.kind === 'action' ? 'sum actionSummary' : 'sum')
      for (const token of card.summaryTokens) {
        if (token.kind !== 'field') {
          sum.append(document.createTextNode(token.text))
          continue
        }
        // token 是「点到参数」的入口，不只是高亮：button 让键盘用户也能 Tab 到。
        // 类别只约束**形态**（小写字母），不在这里再抄一份枚举：新类别由后端加，
        // 前端只会「没有对应样式」，不会把未知值拼成一个怪 class。
        const tag = /^[a-z]+$/.test(token.tag || '') ? ' t-' + token.tag : ''
        const chip = mk('button', 'sumToken' + tag, token.text)
        chip.type = 'button'
        chip.dataset.field = token.field
        // 颜色之外还有一条文字通道：色盲用户看不出蓝/紫，tooltip 里照样读得到来源。
        const from = TAG_LABEL[token.tag] ? `${TAG_LABEL[token.tag]} · ` : ''
        chip.title = token.fullText && token.fullText !== token.text
          ? `${from}${token.label || token.field}：${token.fullText}（已截断）`
          : `${from}${token.label || token.field}：${token.text}`
        chip.addEventListener('click', (event) => {
          event.stopPropagation()
          selectCard(card, { openFloat: true, focusField: token.field })
        })
        chip.addEventListener('dblclick', (event) => event.stopPropagation())
        sum.append(chip)
      }
      row.append(sum)
      summaryShown = true
    } else if (showSummary && card.summary) {
      row.append(mk('span', card.kind === 'action' ? 'sum actionSummary' : 'sum', card.summary))
      summaryShown = true
    }
    if (card.comment) {
      // 备注是「人写的附注」，不是参数的延续。紧跟着摘要时用一道竖线隔开——
      // 否则 `…的元素中心 备注：点击"筛选"…` 读起来是同一句话（2026-12-10 实拍）。
      const note = mk(
        'span',
        'nodeCommentText' + (summaryShown ? ' afterSum' : ''),
        `备注：${card.comment}`,
      )
      note.title = card.comment
      row.append(note)
    }
    if (collapsedFlowNodes.has(card.id)) {
      row.append(mk('span', 'foldCount', `包含 ${flowStepCount(card.id)} 步`))
    }
    if (missingNodeIds.has(card.id)) {
      // 「待补」必须能点：静态标记只告诉用户「有问题」，不告诉他去哪补——
      // q 打开指令参数也看不出毛病（引用名看着像有值，其实资产不存在）。
      // 点击 = 元素面板「补一下」的同一调用，直接起这个元素的捕获。
      const miss = pickMissing.find((m) => m.nodeId === card.id)
      const cap = mk('button', 'cap fill', '⚠ 待补')
      cap.title = `元素「${miss?.name || ''}」还没捕获，点这里直接补（同元素面板的「补一下」）`
      cap.addEventListener('click', (event) => {
        event.stopPropagation()
        startCapture(miss?.name || null)
      })
      row.append(cap)
    }
    // 编译错误挂在**卡片上**，不是只留一段整文本在浮层里：用户要从「哪一行坏了」
    // 直接读出来。文案只写「编译错误」，具体原因进 title 与浮层列表，别挤在 38px 行里。
    const compileError = compileErrors.get(card.id)
    if (compileError) row.append(mk('span', 'cap bad', '✕ 编译错误'))
    if (!card.draft) {
      const del = mk('button', 'del', '×')
      del.title = '删除这个节点（容器会连同里面的一起删）'
      del.addEventListener('click', (event) => {
        event.stopPropagation()
        removeCard(card, del)
      })
      row.append(del)
      // 主行只读一遍动作；完整指令名、id、摘要和备注都留在悬浮提示里供核对。
      const fullText = [
        `${card.label}${card.command ? `（${card.command}）` : ''}`,
        card.summary || '',
        card.comment ? `备注：${card.comment}` : '',
      ].filter(Boolean).join('\n')
      row.title = compileError
        ? `${fullText}\n\n编译错误：${compileError}\n\n单击选中 · 双击打开参数编辑框`
        : `${fullText}\n\n单击选中 · 双击打开参数编辑框`
      row.addEventListener('click', () => selectCard(card))
      row.addEventListener('dblclick', () => selectCard(card, { openFloat: true }))
      // 卡片是 div：不补 tabindex 的话，整个画布对键盘用户是死的（一个节点都选不中）
      row.tabIndex = 0
      row.setAttribute('role', 'button')
      row.setAttribute('aria-current', selected && card.id === selected.id ? 'true' : 'false')
      row.addEventListener('keydown', (event) => {
        if (event.key !== 'Enter' && event.key !== ' ') return
        if (event.target !== row) return // 空格落在删除按钮上时别抢
        event.preventDefault()
        selectCard(card, { openFloat: event.key === 'Enter' })
      })
    }
    el.cards.append(row)
  }
  // 长流程的收尾提示。空流程那句话原来挂在 `#cards:empty::after` 上，现在末尾
  // 总会追加一行占位，`:empty` 不再成立，所以文案跟着走同一条路径。
  if (filtering) {
    if (!visibleCards.length) {
      el.cards.append(
        mk('div', 'cardEmpty', query ? `没有匹配「${nodeQuery.trim()}」的节点` : '当前筛选下没有节点'),
      )
    }
  } else {
    el.cards.append(
      mk(
        'div',
        'cardTail',
        visibleCards.length
          ? '+ 双击左侧指令插入 · 也可以把指令拖到任意一行'
          : '这个流程还没有节点。从左边双击一条，或把指令拖到这里。',
      ),
    )
  }
  renderCardTools(filtering ? visibleCards.length : 0, filtering)
  el.cards.scrollTop = keepTop
}

/* 工具条右侧：筛选按钮只在真存在这类节点时出现（没有报错就没有「报错」按钮），
 * 选中态的按钮高亮 + 再点一次取消。计数给「现在看到的是几行中的几行」。 */
function renderCardTools(shown, filtering) {
  if (!el.cardFilters) return
  const chips = [
    ['error', '报错', compileErrors.size],
    ['missing', '待补元素', missingNodeIds.size],
    ['bp', '断点', breakpoints.size],
  ].filter(([, , count]) => count > 0)
  el.cardFilters.replaceChildren(
    ...chips.map(([key, label, count]) => {
      const on = nodeFilter === key
      const chip = mk('button', 'cardFilter' + (on ? ' on' : ''), `${label} ${count}`)
      chip.type = 'button'
      chip.dataset.filter = key
      chip.setAttribute('aria-pressed', on ? 'true' : 'false')
      chip.title = on ? `取消「只看${label}」` : `只看${label}的节点`
      return chip
    }),
  )
  if (el.cardFilterCount) {
    el.cardFilterCount.textContent = filtering ? `${shown} / ${cards.length} 行` : ''
  }
}

/* ---- 参数表单 ----------------------------------------------------------
 * 语义与 Qt 的「应用参数」一致：表单呈现的是**命令声明的全部字段**，
 * 空 = 未设置 = 不写进节点的 with。所以每个控件都必须能表达「未设置」这个第三态，
 * 否则「打开面板 → 保存」就会把没填过的参数写成显式空值。
 */

function currentValues() {
  const values = {}
  for (const field of fields) {
    const node = el.form.querySelector(`[data-key="${CSS.escape(field.key)}"]`)
    // 控件缺失时回落到原文而不是跳过：漏传一个键会被服务端判 INCOMPLETE_SUBMIT，
    // 与其让保存失败，不如原样提交（用户没改过它）。
    values[field.key] = node ? node.value : field.valueText
  }
  return values
}

/** 固定选项下拉的初始值：只展示真实选项，未设置时直接落在声明默认值上。 */
function initialChoiceValue(field) {
  if (field.set || field.semantic === 'enum') return String(field.value ?? '')
  if (field.enum.length) {
    const choices = field.enum.map((option) => String(option.value))
    const configured = field.hasDefault ? String(field.default) : ''
    return choices.includes(configured) ? configured : choices[0]
  }
  if (field.type === 'boolean') return field.hasDefault ? String(field.default) : 'true'
  return ''
}

/** 下拉显示默认值不等于用户改过；脏判定要与同一个初始显示值比较。 */
function initialControlText(field) {
  return field.enum.length || field.type === 'boolean' ? initialChoiceValue(field) : field.valueText
}

/** 切节点 / 撤销 / 保存成功后重置表达式状态：槽与菜单都属于「当前这个节点」。
 *
 * ★ 落盘的模式先过一道白名单（只认 `python`）：`fx` 这一态已取消（能不能混排由
 *   manifest 的 `x-fx` 决定，见 `model/references.py` 的 ★★ 注释）。旧流程里残留的
 *   `{"k":"fx"}` 若不在这里滤掉，会被 `expr_modes` 原样提交回去，而 `_clean_expr_modes`
 *   会以「未知的表达式模式」拒收——用户什么都没改却看到一条红字。
 */
function resetExprState(nodeModes) {
  const modes = Object.fromEntries(
    Object.entries(nodeModes || {}).filter(([, mode]) => mode === 'python'),
  )
  savedModes = { ...modes }
  exprModes = { ...modes }
  exprSlots = {}
  scopeCache = null
  closeScopeMenu()
}

/** 落盘的 Python 模式现在只存在值里（`{{py: …}}`），`_exprModes` 已从模型删除：
 *  nodeDetail 会把这类字段标成 `mode: 'python'`。不从这里播种，重新打开节点就会
 *  显示成「一段普通文本 + Py 灭着」，再保存一次就把它当字面量写回去（静默改语义）。
 */
function resetExprModes(node, list) {
  const derived = {}
  for (const field of list || []) {
    if (field && field.mode === 'python') derived[field.key] = 'python'
  }
  resetExprState({ ...derived, ...((node && node._exprModes) || {}) })
}

/** 引用也要有基准快照：换绑只改 nodeRefs，不比基准就永远不算脏（保存按钮点不动）。 */
function resetRefs(refs) {
  savedRefs = { ...(refs || {}) }
  nodeRefs = { ...savedRefs }
  pendingUnbinds.clear()
}

function refsDirty() {
  // 排序后比：两次 JSON.parse 出来的键顺序不保证一致，直接比字符串会假脏。
  const pair = (obj) => Object.entries(obj).sort(([a], [b]) => a.localeCompare(b))
  return JSON.stringify(pair(nodeRefs)) !== JSON.stringify(pair(savedRefs))
}

function modesDirty() {
  // 只比较「有值的模式」：撤销后 exprModes 里会留下空串键（不删键是为了保住槽位），
  // 拿它跟快照比会把「什么都没改」误判成脏。
  const live = Object.entries(exprModes)
    .filter(([, mode]) => mode)
    .sort()
  const base = Object.entries(savedModes)
    .filter(([, mode]) => mode)
    .sort()
  return JSON.stringify(live) !== JSON.stringify(base)
}

function isDirty() {
  if (nodeComment !== savedComment) return true
  // 「解除引用」不落在任何控件里，得单独算脏，否则保存按钮是灰的、解除白点了。
  if (pendingUnbinds.size) return true
  if (refsDirty()) return true
  if (modesDirty()) return true
  if (aliasDirty()) return true
  if (!fields.length) return false
  const values = currentValues()
  return fields.some((field) => (values[field.key] ?? '') !== initialControlText(field))
}

/** 输出变量列的全量提交内容（与参数同一次写盘，见 rpa.saveNodeParams 的 aliases）。 */
function currentAliases() {
  const values = {}
  for (const row of outputs) {
    const input = el.form.querySelector(`[data-alias="${CSS.escape(row.key)}"]`)
    // 控件缺失时回落到落盘值：与 currentValues 同口径，漏一个键不该算成「删掉别名」。
    values[row.key] = (input ? input.value : row.alias || '').trim()
  }
  return values
}

function aliasDirty() {
  const live = currentAliases()
  return outputs.some((row) => (live[row.key] || '') !== (row.alias || ''))
}

function unsetCount() {
  const values = currentValues()
  return fields.filter((field) => (values[field.key] ?? '') === '').length
}

function refreshDirty() {
  const dirty = isDirty()
  el.dirty.textContent = dirty ? '● 未保存' : ''
  el.save.disabled = !dirty
  el.revert.disabled = !dirty
  if (!fields.length) {
    el.unset.textContent = ''
    return
  }
  const blank = unsetCount()
  el.unset.textContent = blank ? `${fields.length - blank}/${fields.length} 已设置` : `${fields.length} 项全设置`
  el.unset.className = 'unsetCount' + (blank ? ' partial' : '')
}

function addOption(control, value, label) {
  const option = document.createElement('option')
  option.value = value
  option.textContent = label
  control.append(option)
  return option
}

/* ---- 参数面板的「从元素库选」 -------------------------------------------
 * 哪些参数能引用元素由内核 element_refs 决定（与运行期解析同一份集合），
 * 前端不硬编码 selector/locator。选中只写 nodeRefs，随「保存参数」全量提交。
 */

async function fillElemPick(select, key) {
  try {
    const res = await ppx.call('rpa.elementCandidates', { path: currentPath, param_key: key })
    for (const e of res?.elements || []) {
      addOption(select, e.name, `${e.name}（${kindLabel(e.kind)}）`)
    }
  } catch {
    // 候选拿不到就留空选项：不猜名字，更不把手填的值当引用写进去。
  }
}

function buildElemPick(field, refName, hidden = false) {
  if (!elemCapableKeys || !elemCapableKeys.has(field.key)) return null
  // ★ M110：不能叫 elemPick —— 那是元素库资产行的 15×15 checkbox 类名，同名会把
  // 参数面板的下拉也压成 15px 高（用户看到的就是那条只露出半个字的窄条）。
  const select = mk('select', 'elemRefPick')
  addOption(select, '', refName ? '换一个元素…' : '从元素库选…')
  // 不给 data-key：currentValues() 按 data-key 取值，引用态要认隐藏 input 的落盘值。
  select.hidden = hidden
  select.title = '选中后只写元素引用，运行期从资产库取最新定位'
  fillElemPick(select, field.key)
  select.addEventListener('change', () => {
    const name = select.value
    if (!name) return
    nodeRefs[field.key] = name
    pendingUnbinds.delete(field.key)
    refreshDirty()
    renderForm()
  })
  return select
}

function defaultHint(field) {
  if (!field.hasDefault) return ''
  const text = typeof field.default === 'string' ? field.default : JSON.stringify(field.default)
  return `默认 ${text}`
}

/* ---- 表达式与变量入口 ---------------------------------------------------
 * 与 manifest 的字段级声明一一对应：声明了 `x-fx` 才有「插入变量」按钮，声明了
 * `x-python` 才有 Py。**不给「所有字符串字段都挂一个按钮」的宽松入口**——能点一个
 * 不该点的按钮，比没有按钮更让人困惑。
 *
 * 三种内容：
 *   引用   → `{{变量}}`，由「插入变量」写进光标处，界面里是一个胶囊
 *            （运行期 `resolve_mixed`：整串保类型、混排拼文本）；
 *   普通   → 字面文本。手打的 `${…}` 也是字面文本：编辑器不认、运行期不解析，
 *            所以 `executeScript` 里的 JS 模板串是安全的；
 *   python → 整段按 Python 求值，在 worker 子进程里跑。
 */

/** 把「当前显示值」记进对应槽（切模式与插入标签都要同步，否则切回去会丢字）。 */
function syncSlot(key, value, mode) {
  const slot = exprSlots[key] || (exprSlots[key] = { text: value, python: value })
  if (mode === 'python') slot.python = value
  else slot.text = value
}

function closeScopeMenu() {
  if (scopeMenuEl && scopeMenuEl.parentNode) scopeMenuEl.parentNode.removeChild(scopeMenuEl)
  scopeMenuEl = null
}

/** 点菜单外面就关掉：菜单是临时浮层，留着会挡住下一次点选。 */
function onScopeOutside(event) {
  if (scopeMenuEl && !scopeMenuEl.contains(event.target)) closeScopeMenu()
}

/** 在光标处插入一段文本：变量菜单与「选变量」下拉共用一份光标口径，否则两处插法会漂。 */
function insertAtCaret(control, snippet) {
  if (control && control.chipInput) {
    pushChipUndo(control)
    insertChipAtCaret(control, snippet)
    return
  }
  const start = typeof control.selectionStart === 'number' ? control.selectionStart : control.value.length
  const end = typeof control.selectionEnd === 'number' ? control.selectionEnd : start
  control.value = control.value.slice(0, start) + snippet + control.value.slice(end)
  const caret = start + snippet.length
  if (typeof control.setSelectionRange === 'function') control.setSelectionRange(caret, caret)
  if (typeof control.focus === 'function') control.focus()
}

/* ---- 引用胶囊（chip） -----------------------------------------------------
 * 影刀口径：参数框里的变量是一个「块」，前后还能写文本。这里用 contenteditable 容器
 * 承载——文本片段是文本节点，引用是 `contenteditable="false"` 的 span。
 *
 * ★ 序列化形态是 `{{变量}}`，与后端 `model/references.py` 同一套文法。为什么不沿用
 *   `${…}`：那是用户会手打的形态（shell、JS 模板串），而手打的文字必须保持字面量
 *   ——同一份字符串里运行期分不出「手打」与「插入」，只能靠语法本身区分。
 *   方括号更不行：`a[title]` 是 CSS 属性选择器，而 x-fx 字段里有 21 个就是 selector。
 * ★ 真值仍从 `control.value` 读（容器上挂了 getter/setter 做序列化），所以
 *   `currentValues()` / `syncSlot` / `applyVarPick` 整条链路一行都不用改。
 * ★ 只在「外部设值」时重渲染（切模式 / 下拉落值 / 插入）；用户打字期间不碰 DOM，
 *   否则中文输入法会在 composition 中途被拆掉。
 */
const REF_SPLIT_RE = /\{\{([^}]*)\}\}/g
// 判「有没有引用」另用一份非全局正则：`/g` 的 test() 会带 lastIndex，
// 连判两次同一条字符串会一次真一次假（实测过，别合并）。
const REF_TEST_RE = /\{\{[^}]*\}\}/

/** 文本 → 段列表：`a${x}b` → `[{text:a},{ref:x},{text:b}]`。 */
function splitRefs(text) {
  const source = String(text ?? '')
  const re = new RegExp(REF_SPLIT_RE.source, 'g')
  const out = []
  let last = 0
  let match
  while ((match = re.exec(source))) {
    if (match.index > last) out.push({ type: 'text', value: source.slice(last, match.index) })
    out.push({ type: 'ref', ref: match[1] })
    last = match.index + match[0].length
  }
  if (last < source.length) out.push({ type: 'text', value: source.slice(last) })
  return out
}

/** 段列表 → 文本；与 `splitRefs` 互为逆运算（`joinRefs(splitRefs(s)) === s` 恒成立）。 */
function joinRefs(parts) {
  return parts.map((part) => (part.type === 'ref' ? '{{' + part.ref + '}}' : part.value)).join('')
}

/** 造一个胶囊：`data-ref` 是序列化时唯一的取值来源（不靠解析显示文本）。 */
function makeChip(ref) {
  const chip = mk('span', 'varChip', ref)
  chip.dataset.ref = ref
  chip.setAttribute('contenteditable', 'false')
  chip.title = `变量「${ref}」：整块选中/删除，不能逐字改（要换请在右侧重选）`
  return chip
}

/** 渲染：把文本值铺成「文本节点 + 胶囊 + 换行」，旧内容清空。
 *
 * ★ 多行文本必须显式拆 `\n` 成 `<br>`：把含换行的字符串直接塞进 `createTextNode`，
 *   Chromium 的 contenteditable 会把它**重排成块级 `<div>`**，而重排过程中 `{{…}}`
 *   可能被拆到不同的文本节点里——表现就是「单行有胶囊、多行里 `{{}}` 变纯文本」。
 *   自己掌控换行的形状，就不依赖浏览器的重排时机。
 */
function renderChipValue(host, text) {
  const nodes = []
  for (const part of splitRefs(text)) {
    if (part.type === 'ref') {
      nodes.push(makeChip(part.ref))
      continue
    }
    const lines = String(part.value).split('\n')
    for (let i = 0; i < lines.length; i++) {
      if (i > 0) nodes.push(document.createElement('br'))
      if (lines[i]) nodes.push(document.createTextNode(lines[i]))
    }
  }
  if (typeof host.replaceChildren === 'function') host.replaceChildren(...nodes)
  else {
    while (host.firstChild) host.removeChild(host.firstChild)
    for (const node of nodes) host.append(node)
  }
}

/** 序列化：容器里的节点拼回 `{{…}}` 文本；多行字段把 `<div>` / `<br>` 统一成 `\n`。
 *
 * ★ 必须**递归**，不能对块级容器用 `textContent`：`textContent` 只给胶囊的显示字
 *   （`webpage.get_url()`），会把 `{{…}}` 和 `data-ref` 一起吃掉。真机上粘贴出来的
 *   胶囊一旦落在 `<div>` 里，失焦时按 textContent 读回就变成纯文本——胶囊看着还在，
 *   值已经不是引用了。
 */
function readChipValue(host) {
  return serializeChipNodes(chipChildren(host), '')
}

/** 子节点：真 DOM 用 `childNodes`（含文本节点），最小 DOM 替身只给 `children`。 */
function chipChildren(node) {
  if (node.childNodes && node.childNodes.length) return Array.from(node.childNodes)
  return Array.from(node.children || [])
}

/** `out` 是已产出的文本：块级元素前要不要补 `\n` 取决于它，所以必须带进来。 */
function serializeChipNodes(nodes, out) {
  for (const node of nodes || []) {
    if (node.nodeType === 3) {
      out += node.nodeValue == null ? '' : node.nodeValue
      continue
    }
    if (node.classList && node.classList.contains('varChip')) {
      out += '{{' + node.dataset.ref + '}}'
      continue
    }
    if (node.tagName === 'BR') {
      out += '\n'
      continue
    }
    // contenteditable 里回车会派生成 <div>（Chromium）或 <br>；两者都归一成 \n
    if (node.tagName === 'DIV' || node.tagName === 'P') {
      // 块首补换行（除非它就在开头或上一行已经换过）
      if (out && !out.endsWith('\n')) out += '\n'
      out = serializeChipNodes(chipChildren(node), out)
      continue
    }
    // 其它元素（b/span/code…）：继续往下钻，别用 textContent 把胶囊压成纯文本
    out = serializeChipNodes(chipChildren(node), out)
  }
  return out
}

/** 哪些字段用胶囊输入：字符串字段（单行与多行都算）。
 *
 * 多行不再排除：contenteditable 里回车派生的 `<div>` / `<br>` 已在 `readChipValue`
 * 统一归一成 `\n`。输入内容、JS 脚本这类字段恰恰是最需要混排的地方。
 */
function chipEligible(field) {
  const type = field.type || 'string'
  return type === 'string' && !field.enumSource && !field.elementRef && !field.ref
}

/**
 * 造一个「带胶囊的单行输入」。
 *
 * 对外表现成一个普通控件：有 `.value`、`dataset.key`、`focus()`，所以 `buildControl`
 * 之后的绑定（dirty / depends / 表达式模式）都不用分叉。`chipInput` 标记给
 * `insertAtCaret` 用——那条路径要走 Range 而不是 `selectionStart`。
 */
function makeChipInput(field) {
  const host = mk('div', 'chipInput')
  host.dataset.key = field.key
  host.setAttribute('contenteditable', 'true')
  host.setAttribute('role', 'textbox')
  host.setAttribute('spellcheck', 'false')
  host.chipInput = true
  host.savedRange = null
  // 光标的**字符偏移**口径（与序列化文本同一套）。`savedRange` 存的是 DOM 指针，
  // 一重渲染就指向已摘掉的节点；fx 按钮又会夺焦点触发 blur 重渲染，于是插入点丢失
  // ——实测退化成「插到行首」。偏移在重排后仍然有效，所以以它为准。
  host.caretRange = { start: 0, end: 0 }
  host.undoStack = []
  host.redoStack = []
  host.lastEditValue = field.valueText
  if (field.hasDefault) host.dataset.placeholder = `未设置 · ${defaultHint(field)}`
  else host.dataset.placeholder = '未设置'
  Object.defineProperty(host, 'value', {
    get() {
      return readChipValue(host)
    },
    set(next) {
      const text = next == null ? '' : String(next)
      renderChipValue(host, text)
      // 外部整格设值：旧光标位置没有意义，收回末尾（再由 restoreChip 按快照改）
      host.savedRange = null
      host.caretRange = { start: text.length, end: text.length }
    },
  })
  host.value = field.valueText

  // ---- 编辑交互（M127 补回：50a1705 的 blur 被误删，且退格/粘贴/选中从没做过）----

  // 失焦归一化：手打的 `{{x}}` 变成胶囊。打字期间不动 DOM（会断中文输入法）。
  // ★ 重渲染会换掉全部节点，旧 Range 随之作废——所以先记字符偏移，重排后按偏移重建，
  //   否则「点 fx 插入」会插到行首（重排后 Selection 常被压成 host 的 offset 0）。
  host.addEventListener('blur', () => {
    const text = readChipValue(host)
    // 有 `{{` 才需要重渲染；纯文本不动（避免无谓的光标跳动）
    if (!REF_TEST_RE.test(text)) return
    const caret = host.caretRange || { start: text.length, end: text.length }
    renderChipValue(host, text)
    host.caretRange = caret
    host.savedRange = chipRangeFromOffsets(host, caret.start, caret.end)
    refreshDirty()
  })

  host.addEventListener('mouseup', () => rememberChipRange(host))
  host.addEventListener('keyup', () => rememberChipRange(host))
  host.addEventListener('focus', () => rememberChipRange(host))
  // 输入法拼字不发 keyup（composition 期间 keydown 也给 229），DOM 改完再记一次
  host.addEventListener('input', () => rememberChipRange(host))

  host.addEventListener('beforeinput', (event) => {
    if (event.inputType === 'historyUndo') {
      event.preventDefault()
      undoChip(host)
      return
    }
    if (event.inputType === 'historyRedo') {
      event.preventDefault()
      redoChip(host)
      return
    }
    pushChipUndo(host)
  })

  // 退格 / Delete：光标紧贴胶囊时整块删除，而不是删括号里的字符。
  host.addEventListener('keydown', (event) => {
    if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'z') {
      event.preventDefault()
      if (event.shiftKey) redoChip(host)
      else undoChip(host)
      return
    }
    if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'y') {
      event.preventDefault()
      redoChip(host)
      return
    }
    if (!event.ctrlKey && !event.metaKey) pushChipUndo(host)
    if (event.key !== 'Backspace' && event.key !== 'Delete') return
    const sel = window.getSelection()
    if (!sel || !sel.rangeCount) return
    const range = sel.getRangeAt(0)
    // 只处理「光标是折叠的」（没有选中文本）的情况；有选区时走浏览器默认删除
    if (!range.collapsed) return
    const container = range.startContainer
    const offset = range.startOffset

    // 情况 A：光标在文本节点里，且紧贴在胶囊后面（Backspace）或前面（Delete）
    if (container.nodeType === Node.TEXT_NODE) {
      const parent = container.parentNode
      if (!parent) return
      const siblings = Array.from(parent.childNodes)
      const idx = siblings.indexOf(container)
      if (event.key === 'Backspace' && offset === 0 && idx > 0) {
        const prev = siblings[idx - 1]
        if (prev.nodeType === Node.ELEMENT_NODE && prev.classList.contains('varChip')) {
          event.preventDefault()
          prev.remove()
          host.lastEditValue = readChipValue(host)
          refreshDirty()
          return
        }
      }
      if (event.key === 'Delete' && offset === container.length && idx < siblings.length - 1) {
        const next = siblings[idx + 1]
        if (next.nodeType === Node.ELEMENT_NODE && next.classList.contains('varChip')) {
          event.preventDefault()
          next.remove()
          host.lastEditValue = readChipValue(host)
          refreshDirty()
          return
        }
      }
    }

    // 情况 B：光标直接在宿主元素上（offset 是子节点索引）
    if (container === host) {
      const idx = event.key === 'Backspace' ? offset - 1 : offset
      const node = host.childNodes[idx]
      if (node && node.nodeType === Node.ELEMENT_NODE && node.classList.contains('varChip')) {
        event.preventDefault()
        node.remove()
        host.lastEditValue = readChipValue(host)
        refreshDirty()
      }
    }
  })

  // 内部复制/剪切：contenteditable 的纯文本默认只给胶囊显示字，不带 data-ref。
  // 统一把选区序列化为 {{path}}，本编辑器与其它输入框都能贴回同一个引用。
  const copySelection = (event, cut) => {
    const selection = window.getSelection && window.getSelection()
    if (!selection || !selection.rangeCount) return
    const range = selection.getRangeAt(0)
    if (!host.contains(range.startContainer) || !host.contains(range.endContainer)) return
    const fragment = range.cloneContents()
    const text = readChipValue({ childNodes: Array.from(fragment.childNodes || []) })
    if (!text) return
    event.preventDefault()
    const clipboard = event.clipboardData || window.clipboardData
    clipboard.setData('text/plain', text)
    if (cut) {
      pushChipUndo(host)
      range.deleteContents()
      host.savedRange = range.cloneRange()
      host.lastEditValue = readChipValue(host)
      refreshDirty()
    }
  }
  host.addEventListener('copy', (event) => copySelection(event, false))
  host.addEventListener('cut', (event) => copySelection(event, true))

  // 粘贴：把剪贴板里的 `{{x}}` 文本转成胶囊，保留已有胶囊的 data-ref。
  // 多行文本按 `\n` 拆成文本节点 + `<br>`，否则 contenteditable 里换行不显示。
  host.addEventListener('paste', (event) => {
    event.preventDefault()
    rememberChipRange(host)
    pushChipUndo(host)
    const text = (event.clipboardData || window.clipboardData).getData('text/plain')
    if (!text) return
    // 把粘贴文本按引用拆分，逐段插入（文本直接插，引用做成胶囊）
    const parts = splitRefs(text)
    for (const part of parts) {
      if (part.type === 'ref') {
        insertChipAtCaret(host, '{{' + part.ref + '}}')
      } else {
        // 多行文本：按 \n 拆成多个文本节点 + <br>
        const lines = part.value.split('\n')
        for (let i = 0; i < lines.length; i++) {
          if (i > 0) insertChipAtCaret(host, '\n')
          if (lines[i]) insertChipAtCaret(host, lines[i])
        }
      }
    }
    host.lastEditValue = readChipValue(host)
    refreshDirty()
  })

  // 选中样式：胶囊被选中时给高亮（contenteditable=false 的块默认不显示选中态）。
  const paintSelection = () => {
    rememberChipRange(host)
    const sel = window.getSelection()
    if (!sel || !sel.rangeCount) return
    const range = sel.getRangeAt(0)
    // 遍历宿主里的胶囊，看是否落在选区内
    for (const chip of host.querySelectorAll('.varChip')) {
      const chipRange = document.createRange()
      chipRange.selectNode(chip)
      // 选区与胶囊有交集即算选中
      const intersects =
        range.compareBoundaryPoints(Range.START_TO_START, chipRange) <= 0 &&
        range.compareBoundaryPoints(Range.END_TO_END, chipRange) >= 0
      chip.classList.toggle('selected', intersects)
    }
  }
  host.addEventListener('mouseup', paintSelection)
  host.addEventListener('keyup', paintSelection)
  host.addEventListener('selectstart', paintSelection)
  if (typeof document.addEventListener === 'function') {
    document.addEventListener('selectionchange', () => {
      const selection = window.getSelection && window.getSelection()
      if (selection && selection.rangeCount && host.contains(selection.anchorNode)) paintSelection()
    })
  }

  return host
}

function rememberChipRange(host) {
  if (typeof window === 'undefined' || typeof window.getSelection !== 'function') return
  // ★ 只认「输入框自己拿着焦点」时的选区。
  //   点 fx / 点菜单项会让 contenteditable 失焦，而 Chromium 在编辑宿主失焦时会把
  //   文档选区收回到宿主开头（offset 0）——此时 `selectionchange` 仍会把 anchorNode
  //   报在宿主里，照抄下来就等于把光标钉在行首。这不是「没存光标」，是存完又被盖掉。
  const active = typeof document !== 'undefined' ? document.activeElement : null
  if (active && active !== host) return
  const selection = window.getSelection()
  if (!selection || !selection.rangeCount) return
  const range = selection.getRangeAt(0)
  if (range && host.contains(range.startContainer) && host.contains(range.endContainer)) {
    host.savedRange = range.cloneRange()
    // 同时记偏移：`savedRange` 只在这一版 DOM 里有效，偏移能活过重渲染
    const start = chipOffset(host, range.startContainer, range.startOffset)
    const end = range.collapsed ? start : chipOffset(host, range.endContainer, range.endOffset)
    host.caretRange = { start, end }
  }
}

function chipOffset(host, node, offset) {
  // 把 DOM Range 折成序列化文本里的字符偏移：撤销重渲染后仍能找回光标。
  const range = document.createRange()
  range.selectNodeContents(host)
  range.setEnd(node, offset)
  return readChipValue({ childNodes: range.cloneContents().childNodes }).length
}

/**
 * 字符偏移 → DOM Range。偏移口径与 `readChipValue` 必须逐格对齐，否则胶囊/换行各算
 * 几格一旦有分歧，插入点就整体漂移。
 *
 * ★ 不能只按「文本节点长度」累加：胶囊占的是 `{{ref}}` 那么长、`<br>` 与块级容器各
 *   占一格换行。这里把 DOM 走一遍，产出与序列化同序的 atom 列表（每个 atom 记它在
 *   序列化文本里的区间），再按区间落到具体的 node/offset 上。
 */
function chipAtoms(nodes, state, out) {
  for (const node of nodes || []) {
    if (node.nodeType === 3) {
      const value = node.nodeValue || ''
      out.push({ kind: 'text', node, start: state.len, end: state.len + value.length })
      state.len += value.length
      if (value) state.lastChar = value.slice(-1)
      continue
    }
    if (node.classList && node.classList.contains('varChip')) {
      const size = readChipValue({ childNodes: [node] }).length
      out.push({ kind: 'chip', node, start: state.len, end: state.len + size })
      state.len += size
      state.lastChar = '}'
      continue
    }
    if (node.tagName === 'BR') {
      out.push({ kind: 'br', node, start: state.len, end: state.len + 1 })
      state.len += 1
      state.lastChar = '\n'
      continue
    }
    if (node.tagName === 'DIV' || node.tagName === 'P') {
      // 块首那一格换行是**虚拟**的：它不属于任何 <br>，落到容器本身
      if (state.len > 0 && state.lastChar !== '\n') {
        out.push({ kind: 'br', synth: true, node, start: state.len, end: state.len + 1 })
        state.len += 1
        state.lastChar = '\n'
      }
      chipAtoms(chipChildren(node), state, out)
      continue
    }
    chipAtoms(chipChildren(node), state, out)
  }
  return out
}

function chipRangeFromOffsets(host, start, end = start) {
  const range = document.createRange()
  const atoms = chipAtoms(chipChildren(host), { len: 0, lastChar: '' }, [])
  const place = (offset, isStart) => {
    const setBefore = isStart ? 'setStartBefore' : 'setEndBefore'
    const setAfter = isStart ? 'setStartAfter' : 'setEndAfter'
    for (const atom of atoms) {
      if (offset > atom.end) continue
      if (atom.kind === 'text') {
        range[isStart ? 'setStart' : 'setEnd'](atom.node, Math.max(0, offset - atom.start))
        return
      }
      if (atom.kind === 'chip') {
        if (offset <= atom.start) range[setBefore](atom.node)
        else range[setAfter](atom.node)
        return
      }
      // br / 虚拟换行：offset 落在它前面就贴近它；悬在虚拟换行之后要往下钻到块内容里
      if (offset <= atom.start) {
        range[setBefore](atom.node)
        return
      }
      if (atom.synth) continue
      range[setAfter](atom.node)
      return
    }
    range[isStart ? 'setStart' : 'setEnd'](host, chipChildren(host).length)
  }
  place(Math.max(0, start), true)
  place(Math.max(start, end), false)
  return range
}

function snapshotChip(host) {
  // 偏移优先：savedRange 只对「当前这版 DOM」有效，快照要活到重渲染之后
  const caret = host.caretRange
  const text = readChipValue(host)
  const start = caret ? Math.min(caret.start, text.length) : text.length
  const end = caret ? Math.min(Math.max(caret.end, start), text.length) : text.length
  return { text, start, end }
}

function pushChipUndo(host) {
  const snap = snapshotChip(host)
  if (host.undoStack.length && host.undoStack[host.undoStack.length - 1].text === snap.text) return
  host.undoStack.push(snap)
  if (host.undoStack.length > 100) host.undoStack.shift()
  host.redoStack = []
}

function restoreChip(host, snap) {
  if (!snap) return
  host.value = snap.text
  host.lastEditValue = snap.text
  host.savedRange = null
  host.caretRange = { start: snap.start, end: snap.end }
  if (typeof host.focus === 'function') host.focus()
  if (typeof window.getSelection === 'function' && typeof document.createRange === 'function') {
    const selection = window.getSelection()
    const range = chipRangeFromOffsets(host, snap.start, snap.end)
    selection.removeAllRanges()
    selection.addRange(range)
    host.savedRange = range
  }
  refreshDirty()
}

function undoChip(host) {
  if (!host.undoStack.length) return false
  host.redoStack.push(snapshotChip(host))
  restoreChip(host, host.undoStack.pop())
  return true
}

function redoChip(host) {
  if (!host.redoStack.length) return false
  host.undoStack.push(snapshotChip(host))
  restoreChip(host, host.redoStack.pop())
  return true
}

/** 在胶囊输入里插到光标处：`{{ref}}` 插成胶囊，`\n` 插成 `<br>`，其它文本原样插。 */
function insertChipAtCaret(host, snippet) {
  const match = /^\{\{((?:[^\W\d]\w*)(?:\.[^\W\d]\w*)*(?:\.[^\W\d]\w*\(\))?)\}\}$/u.exec(snippet)
  // 插入后统一补一个空文本节点：胶囊落在末尾时没有它，光标就没地方落（Chromium 行为）。
  // 换行必须插 `<br>`：contenteditable 里文本节点的 `\n` 不渲染成换行。
  let node
  if (match) node = makeChip(match[1])
  else if (snippet === '\n') node = document.createElement('br')
  else node = document.createTextNode(snippet)
  const selection =
    typeof window !== 'undefined' && typeof window.getSelection === 'function' ? window.getSelection() : null
  if ((!selection && !host.savedRange) || typeof document.createRange !== 'function') {
    // 没有 Selection API 也没有保存选区：追加到末尾。宁可位置不准，也不能吞掉输入。
    host.append(node)
    if (typeof host.focus === 'function') host.focus()
    return
  }
  let range = null
  // ★ 首选「字符偏移」：fx 按钮会夺走焦点，blur 之后还要重渲染一遍（DOM 全换），
  //   存 Range 等于存了一个指向旧 DOM 的指针；退化后的 Selection 又常在 host 的
  //   offset 0 上，于是「插入变量」插到了行首。
  if (host.caretRange) {
    const caret = chipRangeFromOffsets(host, host.caretRange.start, host.caretRange.end)
    // 偏移可能大于当前内容（外部改过值）：落到末尾而不是抛错
    range = caret
  } else if (host.savedRange && host.contains(host.savedRange.startContainer)) {
    range = host.savedRange
  } else if (selection.rangeCount > 0) {
    const candidate = selection.getRangeAt(0)
    if (candidate && host.contains(candidate.startContainer) && candidate.startContainer !== host) range = candidate
  }
  if (!range) {
    range = document.createRange()
    range.selectNodeContents(host)
    range.collapse(false)
  }
  range.deleteContents()
  range.insertNode(node)
  const tail = document.createTextNode('')
  if (node.parentNode) node.parentNode.insertBefore(tail, node.nextSibling)
  range.setStartAfter(node)
  range.collapse(true)
  // ★ 先拿焦点再落选区：反过来的话，focus() 可能把刚设好的光标压回开头
  //   （这也是「插到最前面」的一种来源）
  if (typeof host.focus === 'function') host.focus()
  if (selection) {
    selection.removeAllRanges()
    selection.addRange(range)
  }
  host.savedRange = range.cloneRange()
  host.lastEditValue = readChipValue(host)
  // 插入后把偏移同步到新光标处（下一次插入接着往后走，而不是回到原位）
  rememberChipRange(host)
}

/** 在光标处插入变量：Py 模式插裸引用，其余一律插成胶囊 `{{ref}}`（不再切任何模式）。 */
function insertTag(control, ref) {
  const key = control.dataset ? control.dataset.key : ''
  const inStruct = panelMode === 'struct'
  const inPy = !inStruct && Boolean(key && (exprModes[key] || '') === 'python')
  if (control && control.chipInput) rememberChipRange(control)
  insertAtCaret(control, inPy ? ref : '{{' + ref + '}}')
  // syncSlot 只读序列化文本，不能给 control.value 赋值——那会重渲染并抹掉光标。
  if (!inStruct && key) syncSlot(key, control.value, exprModes[key] || '')
}

function scopeTypeLabel(type) {
  return ({ string: 'string', number: 'number', integer: 'number', boolean: 'boolean',
    object: 'object', array: 'array', webPage: 'webPage', unknown: 'unknown' })[type || 'unknown'] || 'unknown'
}

/**
 * 变量清单只取一次（同一节点内）。`fx` 菜单、`Py` 插入、「选变量」下拉三处消费同一份缓存：
 * 三次各拉一遍不仅慢，缓存不同步还会让「下拉里有、菜单里没有」这种假分歧出现。
 */
async function loadScope() {
  if (scopeCache) return scopeCache
  const res = await ppx.call('rpa.variableScopes', {
    path: currentPath,
    node_id: selected.id,
  })
  scopeCache = res || { groups: [] }
  return scopeCache
}

/**
 * 变量菜单：内容**全部来自后端** `rpa.variableScopes`（唯一权威是编译器的
 * `visible_scope`）。前端绝不自算一遍作用域——两份实现漂移的代价是「菜单里有、
 * 编译不过」，用户点了保存才看到红字。
 */
async function openScopeMenu(anchor, field, control) {
  if (scopeMenuEl) {
    closeScopeMenu()
    return
  }
  let scope
  try {
    scope = await loadScope()
  } catch (error) {
    setStatus(`变量清单取不到：${error.code || ''} ${error.message || error}`.trim())
    return
  }
  const groups = (scope && scope.groups) || []
  const inStruct = panelMode === 'struct'
  const inPy = !inStruct && Boolean(control.dataset && (exprModes[control.dataset.key] || '') === 'python')
  const menu = mk('div', 'scopeMenu')
  menu.setAttribute('role', 'listbox')
  if (!groups.length) {
    menu.append(
      mk(
        'div',
        'scopeEmpty',
        '这里还没有可引用的变量：在前面用「设置变量」建一个，或在本节点的接收变量里起个名',
      ),
    )
  }
  for (const group of groups) {
    menu.append(mk('div', 'scopeGroup', group.label))
    for (const item of group.items) {
      const numeric = field.type === 'integer' || field.type === 'number'
      const objectOnly = item.type === 'webPage' || item.type === 'object' || (item.children && item.children.length)
      const compatible = !numeric || item.type === 'number' || item.type === 'unknown'
      const row = mk('button', 'scopeItem' + (!compatible ? ' scopeDisabled' : ''))
      row.type = 'button'
      row.setAttribute('role', 'option')
      row.setAttribute('aria-disabled', String(!compatible))
      row.append(mk('span', 'scopeName', item.name))
      row.append(mk('span', 'scopeType', scopeTypeLabel(item.type)))
      row.title = inPy ? `插入变量 ${item.ref}` : '插入 {{' + item.ref + '}}'
      // 菜单项同样不夺焦点：点它的时候输入框还握着光标，插入点才准
      row.addEventListener('mousedown', (event) => event.preventDefault())
      row.addEventListener('click', () => {
        if (numeric && objectOnly) return // 对象本身不能塞进数字参数，只能用它的数字方法
        if (!compatible) return // 数字区域里非数字项置灰（子项仍可点）
        insertTag(control, item.ref)
        closeScopeMenu()
        refreshDirty()
      })
      menu.append(row)
      // ★ 树**平铺**：属性/方法直接缩进挂在变量下面，不再点一下才展开。
      //   层级只有两层（变量 → 方法），一展开反而要多点一次才知道里面有什么；
      //   方法来自后端类型声明，前端不反射或猜名字。
      for (const child of item.children || []) {
        const childCompatible = !numeric || child.returns === 'number'
        const childRow = mk('button', 'scopeItem scopeMethod' + (!childCompatible ? ' scopeDisabled' : ''))
        childRow.type = 'button'
        childRow.setAttribute('role', 'option')
        childRow.setAttribute('aria-disabled', String(!childCompatible))
        childRow.append(mk('span', 'scopeName', child.name))
        childRow.append(mk('span', 'scopeType', scopeTypeLabel(child.returns)))
        childRow.title = inPy ? `插入 ${child.ref}` : '插入 {{' + child.ref + '}}'
        childRow.addEventListener('mousedown', (event) => event.preventDefault())
        childRow.addEventListener('click', () => {
          if (!childCompatible) return
          insertTag(control, child.ref)
          closeScopeMenu()
          refreshDirty()
        })
        menu.append(childRow)
      }
    }
  }
  const rect = anchor.getBoundingClientRect ? anchor.getBoundingClientRect() : { left: 0, bottom: 0 }
  menu.style.position = 'fixed'
  menu.style.left = `${Math.max(8, Math.min(rect.left, (window.innerWidth || 1280) - 268))}px`
  menu.style.top = `${rect.bottom + 4}px`
  const host = document.body || el.form
  host.append(menu)
  scopeMenuEl = menu
  setTimeout(() => document.addEventListener('mousedown', onScopeOutside, { once: true }), 0)
}

/* ---- 参数面板的「选变量」下拉 ---------------------------------------------
 * 变量路径（`inputs.keyword` / `webpage1` / `loop.row`）靠记是记不住的，手打
 * `${…}` 又多一层转义。每个能写字符串的参数配一格下拉：选一次就落值。
 *
 * 与「插入变量」按钮的分工：fx 是「插到光标」的编辑（能做混排），下拉是「这格就
 * 填这个变量」的一次性动作。两者吃同一份 `rpa.variableScopes`——菜单里没有的
 * 下拉里也不会凭空长出来。
 */

/** 摊平分组清单：`<select>` 装不下组标题，把来源塞进选项文字里。 */
function scopeItems(scope) {
  const out = []
  for (const group of (scope && scope.groups) || []) {
    for (const item of group.items || []) {
      out.push({ ref: item.ref, name: item.name, origin: item.origin, group: group.label })
    }
  }
  return out
}

/**
 * 选中变量后落值：**只有整格 `{{ref}}` 一种形态**。
 *
 * 下拉只出现在「没有 fx / Py 入口」的字段上（见 `buildVarPick` 的门），那些字段
 * 不能混排（运行期只认整串引用），所以这里不需要再按模式分流。
 */
function applyVarPick(control, ref) {
  const key = control.dataset ? control.dataset.key : ''
  const replaced = Boolean((control.value || '').trim())
  control.value = '{{' + ref + '}}'
  if (key) syncSlot(key, control.value, '')
  if (replaced) setStatus('该参数不支持与文本混排：已把整格替换成变量引用')
  refreshDirty()
}

/** 选项异步补：拿不到就只留占位项，绝不猜变量名（猜错的代价是保存时才红）。 */
async function fillVarPick(select) {
  let items = []
  try {
    items = scopeItems(await loadScope())
  } catch {
    select.title = '变量清单取不到：确认流程已保存，或重启编辑器再试'
    return
  }
  if (!items.length) {
    select.title = '这里还没有可引用的变量：在前面用「设置变量」建一个，或在本节点的接收变量里起个名'
    return
  }
  for (const item of items) {
    addOption(select, item.ref, item.origin ? `${item.name} · ${item.origin}` : item.name)
  }
}

function buildVarPick(field, control) {
  // ★ 与右上角 fx **二选一**：字段能写表达式（声明了 x-fx / x-python）就只留 fx——
  //   两个入口落的是同一个值，并排放只会让人问「这两个有什么区别」。
  //   对齐影刀：它的参数行也只有一个变量选择器（fx），模式开关是左边的 Python 图标。
  if (field && (field.fx || field.python)) return null
  // 只挂在能写字符串的控件上：枚举/布尔本身就是 `<select>`，元素引用态是隐藏 input，
  // 自定义控件自己管值——给它们配下拉只会多一个点不动的入口。
  // 胶囊控件是 contenteditable（tagName 是 DIV）但语义就是字符串输入，按标记放行。
  if (!control.chipInput && control.tagName !== 'INPUT' && control.tagName !== 'TEXTAREA') return null
  if (control.type === 'hidden') return null
  // 数字字段写入 `{{ref}}` 会在校验层被当成字符串：宁可少给一个入口，也不给一个
  // 「选完必红」的入口。数字若要引用变量，只能在结构化面板里直接写引用。
  if (field && ['integer', 'number', 'boolean'].includes(field.type)) return null
  // 数组/对象/JSON 参数在普通模式下必须是合法 JSON，塞一条引用就是坏值；结构表单
  // （if / forEach）吃的正是 `${ref}`，那边照给。
  if (panelMode !== 'struct' && field && ['array', 'object', 'json'].includes(field.type)) return null
  const select = mk('select', 'varPick')
  addOption(select, '', '变量▾')
  select.title = '把这个变量整格填进这一格（本参数不支持与文本混排）'
  // 不给 data-key：`currentValues()` 按 data-key 收值，下拉是动作不是值。
  fillVarPick(select)
  select.addEventListener('change', () => {
    const ref = select.value
    select.value = '' // 每次都是「执行一次」的动作，不停在选中态
    if (!ref) return
    applyVarPick(control, ref)
  })
  return select
}

/** 字段右上角的模式按钮组（不是所有字段都有；没有声明就返回 null）。 */
function buildExprBar(field) {
  if (!field.fx && !field.python) return null
  const bar = mk('div', 'exprBar')
  const mode = exprModes[field.key] || ''
  let pyBtn = null
  let fxBtn = null
  if (field.python) {
    pyBtn = mk('button', 'exprBtn py' + (mode === 'python' ? ' on' : ''), 'Py')
    pyBtn.type = 'button'
    pyBtn.title = 'Python 表达式模式：这一格的内容按 Python 求值（在子进程里跑，不碰编辑器进程）'
    bar.append(pyBtn)
  }
  if (field.fx) {
    fxBtn = mk('button', 'exprBtn fx', 'fx')
    fxBtn.type = 'button'
    fxBtn.title = '插入变量：点一下列出这个位置能引用的变量，选中即插成一个胶囊（可与文本混排）'
    bar.append(fxBtn)
  }
  return { bar, fxBtn, pyBtn }
}

function bindExprBehaviour(field, control, parts) {
  const key = field.key
  const paint = () => {
    if (parts.pyBtn) parts.pyBtn.classList.toggle('on', (exprModes[key] || '') === 'python')
  }
  const setMode = (next) => {
    const current = exprModes[key] || ''
    if (current === next) return
    syncSlot(key, control.value, current)
    if (next === 'python') {
      exprModes[key] = 'python'
      control.value = (exprSlots[key] || {}).python ?? ''
    } else {
      delete exprModes[key]
      control.value = (exprSlots[key] || {}).text ?? ''
    }
    paint()
    refreshDirty()
  }
  control._setExprMode = setMode
  if (parts.pyBtn) {
    parts.pyBtn.addEventListener('click', () => {
      setMode((exprModes[key] || '') === 'python' ? '' : 'python')
    })
  }
  if (parts.fxBtn) {
    // ★ 按下不夺焦点：按钮一旦拿到焦点，输入框就 blur、光标位置随之丢掉。
    //   对 contenteditable 来说「焦点还在」是光标还活着的唯一前提，所以这里拦掉
    //   mousedown 的默认行为（保留 click 事件，菜单照常弹）。
    parts.fxBtn.addEventListener('mousedown', (event) => event.preventDefault())
    parts.fxBtn.addEventListener('click', () => {
      // Py 模式下保持 Py 态，fx 按钮直接充当向 Python 表达式光标处插入变量名/点路径的入口
      openScopeMenu(parts.fxBtn, field, control)
    })
  }
  control.addEventListener('input', () => {
    syncSlot(key, control.value, exprModes[key] || '')
  })
}

function buildControl(field) {
  const wrap = mk('div', 'field' + (field.set ? '' : ' unset'))
  // applyDepends 按 data-field 找回整行（要同时改控件的 disabled 与整行的灰态）
  wrap.dataset.field = field.key
  const row = mk('div', 'labelRow')
  // 结构字段（if/forEach/return）有中文标签，指令参数的标签就是参数名——统一走 label，
  // 参数名降级进 tooltip，这样两种节点在同一个侧栏里排版一致。
  const keyLabel = mk('span', 'key', field.label || field.key)
  if (field.label && field.label !== field.key) keyLabel.title = field.key
  row.append(keyLabel)
  row.append(mk('span', 'type', field.type))
  if (!field.declared) {
    const warn = mk('span', 'type warn', 'manifest 未声明')
    warn.title = '该参数不在命令声明的 input_schema 里：类型按文件里现有值推断'
    row.append(warn)
  }
  if (field.required) row.append(mk('span', 'req', '必填'))
  // 按钮贴在标签行最右：影刀把「插入变量」放在字段右上角，视线不用离开这一行。
  const exprParts = buildExprBar(field)
  if (exprParts) row.append(exprParts.bar)
  wrap.append(row)

  // ★ 被引用参数本来就不在 with 里：给一个空输入框 +「必填但当前未设置」是假报警。
  // M110：引用只在字段里展示一次（元素名 + 更换 + 解除），顶部那份重复面板撤掉。
  // 保留隐藏 input 让 currentValues() 仍能全量提交（漏键会被服务端判 INCOMPLETE_SUBMIT）。
  const boundName = nodeRefs[field.key]
  const unbinding = Boolean(boundName && pendingUnbinds.has(field.key))
  const refName = unbinding ? null : boundName
  let control
  // ★ M124-S2：自定义控件（manifest 里 `x-custom-widget` 声明）。
  // 目前只有 `board-row-editor`：给 board.append / board.update 的 row/cells 字段用，
  // 从 RPC 读板子的列，逐字段生成输入（文本/数字/日期/图片路径/剪贴板）。
  if (field.customWidget === 'board-row-editor') {
    control = document.createElement('div')
    control.className = 'boardRowEditor'
    control.dataset.key = field.key
    control.dataset.boardField = field.key // 标记这是行映射控件
    // 异步加载板子的列，回来再渲染
    setTimeout(() => {
      renderBoardRowEditor(control, field)
    }, 0)
  } else if (refName) {
    control = document.createElement('input')
    control.type = 'hidden'
    control.value = field.valueText
    wrap.classList.add('refBound')
    const bound = mk('div', 'refBoundRow')
    bound.append(mk('span', 'refBoundIcon', '◈'), mk('span', 'refBoundName', refName))
    const pick = buildElemPick(field, refName, true)
    if (pick) {
      const swap = mk('button', 'refSwapBtn', '更换')
      swap.title = '展开元素库清单；选中后保存参数生效'
      swap.addEventListener('click', () => { pick.hidden = !pick.hidden })
      bound.append(swap)
    }
    const unbind = mk('button', 'refUnbind', '解除引用')
    unbind.title = '解除后要自己补上定位值，保存参数才生效'
    unbind.addEventListener('click', () => {
      pendingUnbinds.add(field.key)
      renderForm()
    })
    bound.append(unbind)
    wrap.append(bound)
    if (pick) wrap.append(pick)
  } else if (field.enumSource === 'boards') {
    // M124-S2：动态枚举——从工作区 boards/ 目录读板列表。
    control = document.createElement('select')
    addOption(control, '', '（选择信息板）')
    ppx.call('rpa.listBoards', {}).then((res) => {
      const boards = res?.boards || []
      for (const b of boards) {
        addOption(control, b.id, `${b.title || b.id}（${b.rowCount} 行）`)
      }
      control.value = field.set ? String(field.value) : ''
    }).catch(() => {
      addOption(control, '', '（读取失败）')
    })
  } else if (field.enumSource === 'webpages') {
    // 网页对象只能选、不能手打。影刀官方文档（填写输入框(web)）原文：「选择一个之前
    // 通过【打开网页】或【获取已打开的网页对象】指令创建的网页对象」。
    // 选项来自 `rpa.listWebpages`，后端取的就是编译期可见集 ⇒ 能选到的必然编译通过，
    // 不会出现「选了立刻红」。空选项保留「当前网页」——那是运行期的缺省兜底
    // （显式 > 最近激活 > 唯一会话），不是所有流程都必须写死一个对象。
    control = document.createElement('select')
    addOption(control, '', '（当前网页）')
    ppx
      .call('rpa.listWebpages', { path: currentPath, node_id: selected.id })
      .then((res) => {
        const pages = res?.webpages || []
        const current = field.set ? String(field.value) : ''
        for (const page of pages) {
          addOption(control, '{{' + page.ref + '}}', page.label)
        }
        // 已填、但不在清单里的值（手写的裸名，或对象建在别的分支里）：不补这一条，
        // `<select>` 会回落成空选项 ⇒ 用户以为「没设」，一保存就把原值抹掉。
        if (current && !pages.some((p) => '{{' + p.ref + '}}' === current)) {
          addOption(control, current, `${current}（当前值，不在清单内）`)
        }
        if (!pages.length && !current) {
          // 用 `children[0]` 而不是 `options[0]`：后者只有真 `<select>` 有，
          // 判据里的替身元素没有这个集合，用了就等于「只有真机跑得通」。
          control.children[0].textContent = '（当前网页 · 没有可选对象，先加「打开网页」）'
        }
        control.value = current
      })
      .catch(() => {
        addOption(control, '', '（读取失败）')
      })
  } else if (field.enum.length) {
    control = document.createElement('select')
    const known = new Set(field.enum.map((o) => String(o.value)))
    if (field.set && !known.has(String(field.value))) {
      addOption(control, String(field.value), `${field.value}（当前值，不在枚举内）`)
    }
    for (const option of field.enum) addOption(control, String(option.value), option.label)
    // 只列真实可选值；未设置时选中声明默认值，不再多一项「未设置 · 默认 …」。
    control.value = initialChoiceValue(field)
  } else if (field.type === 'boolean') {
    control = document.createElement('select')
    addOption(control, 'true', '是（true）')
    addOption(control, 'false', '否（false）')
    control.value = initialChoiceValue(field)
  } else if (field.type === 'array' || field.type === 'object' || field.type === 'json') {
    control = document.createElement('textarea')
    control.spellcheck = false
    control.value = field.valueText
    if (field.type === 'array' || field.type === 'object') {
      control.placeholder = 'JSON，如 ["a", "b"]'
    } else if (field.type === 'json') {
      control.placeholder = 'JSON 值；留空表示缺省'
    }
  } else if (chipEligible(field)) {
    // 字符串（含多行）走胶囊输入：`{{…}}` 渲染成块。多行的换行由 `readChipValue`
    // 把 `<div>`/`<br>` 归一成 `\n`；样式上用 min-height 区分多行。
    control = makeChipInput(field)
    if (field.multiline) control.classList.add('multiline')
  } else {
    control = document.createElement('input')
    control.type = 'text'
    control.spellcheck = false
    control.value = field.valueText
    control.placeholder = field.hasDefault ? `未设置 · ${defaultHint(field)}` : '未设置'
  }
  control.dataset.key = field.key
  control.addEventListener('input', refreshDirty)
  control.addEventListener('change', refreshDirty)
  // 自己也可能是别人的「控制字段」：改完要重算谁该置灰（x-depends）
  if (fields.some((other) => (other.depends || []).some((dep) => dep.key === field.key))) {
    control.addEventListener('input', applyDepends)
    control.addEventListener('change', applyDepends)
  }
  // 「选变量」下拉与控件同一行：一个 13 参数的节点若每个字段都多一行下拉，面板会
  // 被撑长一屏。并排之后宽度从输入框让出来，视觉上仍读作「这一格」。
  const varPick = buildVarPick(field, control)
  if (varPick) {
    const valueRow = mk('div', 'valueRow')
    valueRow.append(control, varPick)
    wrap.append(valueRow)
  } else {
    wrap.append(control)
  }
  if (unbinding) {
    // 顶部面板删了，撤销解除得就地给——否则误点一次就只能整单重开节点。
    const row = mk('div', 'refBoundRow refPending')
    row.append(mk('span', 'refBoundName', `原引用「${boundName}」待解除`))
    const undo = mk('button', 'refUnbind', '撤销解除')
    undo.addEventListener('click', () => {
      pendingUnbinds.delete(field.key)
      renderForm()
    })
    row.append(undo)
    wrap.append(row)
  }
  // 模式按钮的行为要拿到控件本身（切模式=换内容槽、插标签=按光标切分），所以绑定
  // 放在控件建好之后。没有声明的字段 exprParts 为 null，一条都不绑。
  if (exprParts) bindExprBehaviour(field, control, exprParts)
  const note = refName
    ? '运行期从资产库解析，这里不用填'
    : unbinding
      ? '解除保存后生效，请在这里补上定位值'
      : field.description || (!field.set && field.required ? '必填但当前未设置' : '')
  if (note) {
    const desc = mk('div', 'desc', note)
    // manifest 的 description 动辄四五句（browserType 那段 90 字），全铺开会把 340px 的
    // 侧栏撑成一大片留白。收成两行，全文进 tooltip——想读的人有地方读。
    desc.title = note
    wrap.append(desc)
  }
  if (!refName) {
    const pick = buildElemPick(field, refName)
    if (pick) wrap.append(pick)
  }
  if ((field.depends || []).length) {
    // 文案留给 applyDepends 填：它要拿控制字段的中文标签与枚举标签，这里拿不到。
    const hint = mk('div', 'depHint')
    hint.title = '该参数只在控制参数取特定值时生效：条件不满足时置灰，但已填的值会保留'
    wrap.append(hint)
  }
  return wrap
}

/** 按服务端给的 groups 顺序切桶；有分类时，未分组字段归入「常规」Tab。 */
function groupFields() {
  const buckets = new Map()
  for (const field of fields) {
    const key = field.group ?? null
    if (!buckets.has(key)) buckets.set(key, [])
    buckets.get(key).push(field)
  }
  const ordered = []
  for (const group of groups) {
    const items = buckets.get(group.label)
    if (items && items.length) {
      ordered.push({ label: group.label, fields: items })
      buckets.delete(group.label)
    }
  }
  for (const [label, items] of buckets) ordered.push({ label, fields: items })
  if (ordered.some((group) => group.label)) {
    for (const group of ordered) {
      if (!group.label) group.label = '常规'
    }
  }
  return ordered
}

/** 只切可见面板，不重建控件：其他 Tab 的草稿、Py 态和全量提交都原样保留。 */
function activateParamTab(label, { focus = false } = {}) {
  // querySelectorAll 返回 NodeList，不是 Array：真实 WebView 没有 .find()。
  // 之前最小 DOM shim 返回数组，恰好把这个运行时 TypeError 遮成了假绿。
  const tabs = Array.from(el.form.querySelectorAll('.paramTab'))
  const panels = Array.from(el.form.querySelectorAll('.paramGroup'))
  const target = tabs.find((tab) => tab.dataset.group === label)
  if (!target) return false
  paramTab = label
  for (const tab of tabs) {
    const active = tab === target
    tab.classList.toggle('active', active)
    tab.setAttribute('aria-selected', active ? 'true' : 'false')
    tab.tabIndex = active ? 0 : -1
  }
  for (const panel of panels) panel.hidden = panel.dataset.group !== label
  if (focus) target.focus?.()
  return true
}

function buildParamGroups(groupList) {
  const box = mk('div', 'paramGroups')
  const tabList = mk('div', 'paramTabs')
  tabList.setAttribute('role', 'tablist')
  tabList.setAttribute('aria-label', '参数分类')
  const bodies = mk('div', 'paramGroupBodies')
  groupList.forEach((group, index) => {
    const tabId = `paramTab${index}`
    const panelId = `paramPanel${index}`
    const tab = mk('button', 'paramTab')
    tab.type = 'button'
    tab.id = tabId
    tab.dataset.group = group.label
    tab.setAttribute('role', 'tab')
    tab.setAttribute('aria-controls', panelId)
    const filled = group.fields.filter((field) => field.set).length
    tab.title = `${group.label}：已设置 ${filled}/${group.fields.length}`
    tab.append(
      mk('span', 'paramTabLabel', group.label),
      mk('span', 'paramTabCount', `${filled}/${group.fields.length}`),
    )
    tab.addEventListener('click', () => activateParamTab(group.label))
    tab.addEventListener('keydown', (event) => {
      const tabs = Array.from(el.form.querySelectorAll('.paramTab'))
      const current = tabs.findIndex((item) => item.dataset.group === group.label)
      let next = current
      if (event.key === 'ArrowRight') next = (current + 1) % tabs.length
      else if (event.key === 'ArrowLeft') next = (current - 1 + tabs.length) % tabs.length
      else if (event.key === 'Home') next = 0
      else if (event.key === 'End') next = tabs.length - 1
      else return
      event.preventDefault()
      activateParamTab(tabs[next].dataset.group, { focus: true })
    })
    tabList.append(tab)

    const panel = mk('div', 'paramGroup')
    panel.id = panelId
    panel.dataset.group = group.label
    panel.setAttribute('role', 'tabpanel')
    panel.setAttribute('aria-labelledby', tabId)
    for (const field of group.fields) panel.append(buildControl(field))
    bodies.append(panel)
  })
  box.append(tabList, bodies)
  return box
}

/** M110：字段内的引用行已经是主入口，这里只兜底「找不到对应字段」的引用。
 * 不能整块删掉：elementRefs 里可能有 manifest 没声明的旧键，看不到就解不掉，
 * 元素库那边会一直以为它还被引用（M72 修过的老问题）。 */
function buildOrphanRefs() {
  const known = new Set(fields.map((field) => field.key))
  const orphan = Object.entries(nodeRefs).filter(([param]) => !known.has(param))
  if (!orphan.length) return null
  const box = mk('div', 'refOrphanPanel')
  box.append(mk('div', 'refPanelTitle', '元素引用 · 未在当前参数表中'))
  for (const [param, name] of orphan) {
    const row = mk('div', 'refRow')
    row.append(mk('span', 'refParam', param), mk('span', 'refArrow', '→'), mk('span', 'refName', name))
    const btn = mk('button', 'refUnbind', pendingUnbinds.has(param) ? '撤销解除' : '解除引用')
    btn.addEventListener('click', () => {
      if (pendingUnbinds.has(param)) pendingUnbinds.delete(param)
      else pendingUnbinds.add(param)
      renderForm()
    })
    row.append(btn)
    box.append(row)
  }
  box.append(mk('div', 'refPanelHint', '这些引用没有对应字段，只能在这里解除；点「保存参数」生效。'))
  return box
}

/** 输出变量列：把 `x-outputs` 声明的输出变成「一行一个变量名」。
 *
 * 与参数列同一次保存（同一份全量提交、同一次编译）。改名不是换个标签：后端会把
 * 全流程指向旧名的引用一起改（`${旧}` / `[旧]` / py 里的裸标识符），回执里的
 * `refs` 就是「改了几处」。不清空输入框 = 保留原别名，清空 = 删掉这个别名。
 */
function buildOutputPanel() {
  const box = mk('div', 'outPanel')
  const title = mk('div', 'outTitle', '输出变量')
  title.title = '给这个节点的输出起个名字，后续节点用 [名字] 或 ${名字} 引用；改名会同步流程里已有的引用'
  box.append(title)
  for (const row of outputs) {
    const line = mk('div', 'outRow')
    const label = mk('span', 'outLabel', row.label || row.key)
    label.title = row.declared ? row.key : `${row.key}（不是这条命令声明的输出）`
    const input = document.createElement('input')
    input.type = 'text'
    input.className = 'aliasInput'
    input.spellcheck = false
    input.placeholder = row.primary ? '起个名字，如 web' : '留空 = 不起名'
    input.value = row.alias || ''
    input.dataset.alias = row.key
    input.addEventListener('input', refreshDirty)
    line.append(label, input)
    if (!row.declared) line.append(mk('span', 'type warn', '未声明'))
    box.append(line)
  }
  return box
}

/* ---- 参数联动（x-depends） ----------------------------------------------
 * 声明形态只有「控制字段 == 某值」这一种（后端 `_depends_of` 同口径）。条件不成立时
 * **置灰而不隐藏**：隐藏会让 `currentValues()` 少一个键，服务端按 INCOMPLETE_SUBMIT
 * 整单拒收；而且用户会以为「这个参数被删了」。置灰保留值，运行期由命令自己忽略它。
 */

/** 控件的**生效值**：没填就按声明默认值算——条件是「等于某值」，未设置不等于任何值。 */
function effectiveValue(field) {
  const node = el.form.querySelector(`[data-key="${CSS.escape(field.key)}"]`)
  if (node && node.value !== '') return node.value
  if (field.set) return field.valueText
  if (field.hasDefault) return field.default
  return undefined
}

/** 值是不是「运行期才知道」的引用：是就别置灰，静态条件判不了它。 */
function isDynamic(value) {
  const text = String(value ?? '')
  // 引用语法只有 `{{…}}`（与后端 model/references 同一形状）。手打的 `${…}` 是字面
  // 文本，不在此列——它静态就能判，把它当动态值会让 `x-depends` 永远不置灰。
  return REF_TEST_RE.test(text)
}

function applyDepends() {
  if (!fields.length) return
  const index = new Map(fields.map((field) => [field.key, field]))
  for (const field of fields) {
    if (!field.depends || !field.depends.length) continue
    const wrap = el.form.querySelector(`.field[data-field="${CSS.escape(field.key)}"]`)
    const control = el.form.querySelector(`[data-key="${CSS.escape(field.key)}"]`)
    if (!wrap || !control) continue
    let blocked = false
    const why = []
    for (const dep of field.depends) {
      const other = index.get(dep.key)
      const value = other ? effectiveValue(other) : undefined
      const expected = dep.value
      const label = other ? other.label || other.key : dep.key
      const shown = other && other.enum?.length
        ? other.enum.find((o) => String(o.value) === String(expected))?.label ?? expected
        : expected
      if (value === undefined || value === null || value === '' || isDynamic(value)) {
        // 未设置或引用了变量：条件成立与否要到运行期才知道，不置灰（宁可多给入口）
        blocked = blocked || value === undefined || value === null || value === ''
        why.push(`${label} = ${shown}`)
        continue
      }
      if (String(value) !== String(expected)) {
        blocked = true
        why.push(`${label} = ${shown}`)
      }
    }
    // Py 模式的这一格内容由求值决定，静态条件管不到它
    const off = blocked && !field.mode
    control.disabled = off
    // contenteditable 没有 disabled：只设 `control.disabled` 会「看着灰、还能打字」。
    if (control.chipInput) {
      control.setAttribute('contenteditable', off ? 'false' : 'true')
      control.classList.toggle('isOff', off)
    }
    // 下拉要跟着置灰：能点但落不进值，比灰着更像坏了。
    const pick = wrap.querySelector('.varPick')
    if (pick) pick.disabled = off
    wrap.classList.toggle('depOff', off)
    const hint = wrap.querySelector('.depHint')
    if (hint) hint.textContent = `仅当 ${why.join(' 且 ')} 时生效`
  }
}

/** 摘要 token → 参数行：切到所在 Tab、滚到可见处、把焦点放进真实控件。 */
function focusFieldControl(field) {
  if (!field || !el.form) return false
  const wrap = el.form.querySelector(`.field[data-field="${CSS.escape(field)}"]`)
  if (!wrap) return false
  const panel = wrap.parentNode
  if (panel?.classList?.contains('paramGroup')) activateParamTab(panel.dataset.group)
  const control = wrap.querySelector(`[data-key="${CSS.escape(field)}"]`)
  if (control && !control.disabled) {
    control.focus?.({ preventScroll: true })
    control.select?.()
  }
  wrap.scrollIntoView?.({ block: 'nearest' })
  return true
}

/**
 * 信息板行映射编辑器（M124-S2）：给 board.append / board.update 的 row/cells 字段用。
 *
 * 从 RPC 读板子的列，逐字段生成输入：
 * - 文本/数字/日期：普通输入框
 * - 图片/文件：路径输入 + 「选文件」按钮 + 「粘贴」按钮（剪贴板）
 * - 单选/多选：下拉/复选
 *
 * 值写回隐藏 input（currentValues() 会收），格式是 {列 key: 值}。
 */
function renderBoardRowEditor(container, field) {
  const boardId = currentValues().board || ''
  if (!boardId) {
    container.textContent = '先选一个信息板'
    return
  }
  container.textContent = '加载中…'
  ppx.call('rpa.readBoard', { board_id: boardId }).then((res) => {
    if (!res || res.ok === false) {
      container.textContent = `读取失败：${res?.error || '未知错误'}`
      return
    }
    const columns = res.board?.columns || []
    container.replaceChildren()
    const current = field.value && typeof field.value === 'object' ? field.value : {}
    for (const col of columns) {
      const row = document.createElement('div')
      row.className = 'boardRowEditorRow'
      const label = document.createElement('span')
      label.className = 'boardRowEditorLabel'
      label.textContent = col.label || col.key
      row.append(label)
      let input
      if (col.type === 'image' || col.type === 'file') {
        input = document.createElement('div')
        input.className = 'boardRowEditorAsset'
        const pathInput = document.createElement('input')
        pathInput.type = 'text'
        pathInput.placeholder = '文件路径或粘贴'
        pathInput.value = current[col.key] || ''
        pathInput.dataset.colKey = col.key
        const pickBtn = document.createElement('button')
        pickBtn.textContent = '选文件'
        pickBtn.type = 'button'
        pickBtn.addEventListener('click', () => {
          // 调 PPX 的文件选择对话框（如果有的话），没有就提示用户手填路径
          ppx.call('rpa.pickFile', {}).then((res) => {
            if (res?.path) {
              pathInput.value = res.path
              updateBoardRowValue(container, field, col.key, res.path)
            }
          }).catch(() => {
            pathInput.placeholder = '请手填文件路径'
          })
        })
        const pasteBtn = document.createElement('button')
        pasteBtn.textContent = '粘贴'
        pasteBtn.type = 'button'
        pasteBtn.addEventListener('click', async () => {
          try {
            const items = await navigator.clipboard.read()
            for (const item of items) {
              for (const type of item.types) {
                if (type.startsWith('image/') || type === 'application/pdf') {
                  const blob = await item.getType(type)
                  const reader = new FileReader()
                  reader.onload = () => {
                    pathInput.value = reader.result
                    updateBoardRowValue(container, field, col.key, reader.result)
                  }
                  reader.readAsDataURL(blob)
                  return
                }
              }
            }
          } catch {
            pathInput.placeholder = '剪贴板里没有图片/文件'
          }
        })
        input.append(pathInput, pickBtn, pasteBtn)
      } else if (col.type === 'boolean') {
        input = document.createElement('select')
        input.innerHTML = '<option value="">未设置</option><option value="true">是</option><option value="false">否</option>'
        input.value = current[col.key] === true ? 'true' : current[col.key] === false ? 'false' : ''
        input.dataset.colKey = col.key
      } else if (col.type === 'select' || col.type === 'multiselect') {
        input = document.createElement('select')
        input.multiple = col.type === 'multiselect'
        const opts = col.options || []
        input.innerHTML = opts.map((o) => `<option value="${o}">${o}</option>`).join('')
        if (col.type === 'multiselect') {
          const vals = Array.isArray(current[col.key]) ? current[col.key] : []
          for (const opt of input.options) opt.selected = vals.includes(opt.value)
        } else {
          input.value = current[col.key] || ''
        }
        input.dataset.colKey = col.key
      } else {
        input = document.createElement('input')
        input.type = col.type === 'number' ? 'number' : 'text'
        input.value = current[col.key] ?? ''
        input.dataset.colKey = col.key
      }
      input.addEventListener('change', () => {
        const value = col.type === 'multiselect'
          ? Array.from(input.selectedOptions).map((o) => o.value)
          : col.type === 'boolean'
            ? (input.value === 'true' ? true : input.value === 'false' ? false : undefined)
            : input.value
        updateBoardRowValue(container, field, col.key, value)
      })
      row.append(input)
      container.append(row)
    }
  }).catch((err) => {
    container.textContent = `读取失败：${err.message || err}`
  })
}

/** 把行映射的值写回隐藏 input（currentValues() 会收）。 */
function updateBoardRowValue(container, field, colKey, value) {
  const hidden = container.querySelector('input[type="hidden"]')
  if (!hidden) return
  const current = JSON.parse(hidden.value || '{}')
  if (value === undefined || value === '') delete current[colKey]
  else current[colKey] = value
  hidden.value = JSON.stringify(current)
  hidden.dispatchEvent(new Event('change', { bubbles: true }))
}

function renderForm() {
  // 能引用元素的参数集合只在内核定义；异步取一次，回来再重画一次表单。
  // 成功/失败都赋值，避免 RPC 一直失败时每次 renderForm 都发起新请求。
  if (!elemCapableKeys && !elemCapableLoading && currentPath) {
    elemCapableLoading = true
    ppx.call('rpa.elementCandidates', { path: currentPath })
      .then((res) => {
        elemCapableKeys = new Set(
          res && res.ok && Array.isArray(res.capableKeys) ? res.capableKeys : [],
        )
      })
      .catch(() => { elemCapableKeys = new Set() })
      .finally(() => {
        elemCapableLoading = false
        renderForm()
      })
  }
  el.form.replaceChildren()
  if (formError) el.form.append(mk('div', 'formError', formError))
  if (!selected) {
    el.form.append(mk('div', 'hint', '点击中间卡片查看参数'))
  } else if (selected.kind === 'action') {
    const noteRow = mk('div', 'field nodeComment')
    const noteLabel = mk('label', null, '指令用途注释')
    noteLabel.htmlFor = 'nodeCommentInput'
    const noteInput = mk('input', 'nodeCommentInput')
    noteInput.id = 'nodeCommentInput'
    noteInput.type = 'text'
    noteInput.placeholder = '例如：读取当前弹层的标题、正文与媒体'
    noteInput.title = '显示在指令卡片和失败日志里；不改变脚本或运行参数'
    noteInput.value = nodeComment
    noteInput.addEventListener('input', () => { nodeComment = noteInput.value; refreshDirty() })
    noteRow.append(noteLabel, noteInput)
    el.form.append(noteRow)
  }
  if (selected && selected.kind === 'action' && !fields.length && !outputs.length) {
    el.form.append(
      mk(
        'div',
        'hint',
        selected.kind === 'action'
          ? `${selected.label} 没有可改的参数（命令未声明任何字段）`
          : `${selected.label} 没有可编辑的结构字段（顺序容器只是壳）`,
      ),
    )
  } else {
    const groupList = groupFields()
    if (groupList.length === 1 && !groupList[0].label) {
      for (const field of groupList[0].fields) el.form.append(buildControl(field))
    } else if (groupList.length) {
      el.form.append(buildParamGroups(groupList))
      const active = groupList.some((group) => group.label === paramTab) ? paramTab : groupList[0].label
      activateParamTab(active)
    }
  }
  // 输出变量列排在参数之后：参数决定「这一步做什么」，输出变量决定「后面怎么接」。
  if (outputs.length) el.form.append(buildOutputPanel())
  // 兜底区放最后：主入口已经跟着各自的字段走了，这里只处理找不到字段的旧引用。
  const orphans = buildOrphanRefs()
  if (orphans) el.form.append(orphans)
  applyDepends()
  refreshDirty()
  if (pendingFocusField) {
    const field = pendingFocusField
    pendingFocusField = ''
    focusFieldControl(field)
  }
}

async function selectCard(card, { openFloat = false, focusField = '' } = {}) {
  if (isDirty() && !window.confirm('当前改动还没保存，切换会丢弃。继续？')) return
  // 从错误/运行记录定位到折叠内部时，先展开祖先，目标行才真的会出现。
  revealFlowCard(card)
  // 编辑框默认不展示：仅双击指令（openFloat=true）或浮层本已展开时才同步打开/刷新。
  // 先开浮层再填内容：`hidden=false` 之后才量得到真实宽度，落位才不会算错。
  if (openFloat || (el.float && el.float.hidden === false)) {
    openNodeFloat(card)
  }
  if (card.kind === 'group') {
    // 虚拟组行没有节点详情可查，它的作用只是给下一次插入指定 branch。
    selected = card
    fields = []
    groups = []
    paramTab = ''
    outputs = []
    resetRefs(null)
    resetExprState(null)
    renderCards()
    renderForm()
    el.detail.textContent =
      `分支锚点：${card.label}（${card.branch}）\n父节点：${card.parentId}\n\n` +
      '点左侧任意指令或控制流节点，会插进这条分支。'
    setStatus(`已选中「${card.label}」分支 · 点左侧指令插入`)
    return
  }
  selected = card
  paramTab = ''
  formError = null
  const hadFocus = el.cards.contains(document.activeElement)
  renderCards()
  if (hadFocus) {
    const row = el.cards.querySelector(`[data-node-id="${CSS.escape(card.id)}"]`)
    if (row) row.focus({ preventScroll: true })
  }
  const rpc = card.kind === 'action' ? 'rpa.nodeDetail' : 'rpa.structuralDetail'
  panelMode = card.kind === 'action' ? 'param' : 'struct'
  pendingFocusField = focusField
  const t0 = performance.now()
  try {
    const res = await ppx.call(rpc, { path: currentPath, node_id: card.id })
    setRpcMs(performance.now() - t0)
    fields = res.fields || []
    groups = res.groups || []
    outputs = res.outputs || []
    resetRefs(res.node && res.node.elementRefs)
    resetExprModes(res.node, fields)
    savedComment = String(res.node?._comment || '')
    nodeComment = savedComment
    renderForm()
    el.detail.textContent = JSON.stringify(res.node ?? res, null, 2)
  } catch (error) {
    fields = []
    groups = []
    paramTab = ''
    outputs = []
    formError = `参数加载失败：${error.code ? `${error.code}: ` : ''}${error.message || error}`
    resetRefs(null)
    resetExprState(null)
    renderForm()
    el.detail.textContent = `${error.code}: ${error.message}`
  }
}

async function saveParams() {
  // 只有输出变量、没有参数的节点也要能存（命令可以只产不改）。
  // 结构节点（循环相似元素/条件/次数循环…）同样能存：它们的字段也走这张表单，
  // 之前只放行 action 会让控制卡点保存直接静默返回（选完元素存不下去也没提示）。
  if (!selected || selected.kind === 'group') return
  const params = currentValues()
  el.save.disabled = true
  el.revert.disabled = true
  const rpc = panelMode === 'struct' ? 'rpa.saveStructuredParams' : 'rpa.saveNodeParams'
  const t0 = performance.now()
  try {
    // 引用也是全量提交：解除标记在这里落地，服务端按整份 elementRefs 覆盖。
    // 结构节点也要带 element_refs（循环相似元素的「从元素库选」走的就是这条）；
    // 只对 action 额外带模式/别名/备注——结构节点没有这些通道，多塞就是 INVALID_PARAMS。
    const refsPayload = {
      element_refs: Object.fromEntries(
        Object.entries(nodeRefs).filter(([key]) => !pendingUnbinds.has(key)),
      ),
      ...(panelMode === 'struct'
        ? {}
        : {
          // 模式也是全量提交（空 dict = 该节点不再有任何表达式模式）。
          expr_modes: { ...exprModes },
          // 输出变量与参数同一次写盘、同一次编译：分两个 RPC 会留下「参数存了、别名
          // 被拒」的半成功状态，用户既不知道文件到哪一步，也没法撤销。
          aliases: currentAliases(),
          comment: nodeComment.trim(),
        }),
    }
    const res = await ppx.call(rpc, {
      path: currentPath,
      node_id: selected.id,
      params,
      ...refsPayload,
    })
    if (!res.ok) {
      formError = `${res.code}：${res.error}`
      renderForm()
      return
    }
    formError = null
    cards = res.flow.cards
    const keepId = selected.id
    selected = cards.find((c) => c.id === keepId) || null
    const detailRpc = panelMode === 'struct' ? 'rpa.structuralDetail' : 'rpa.nodeDetail'
    const detail = await ppx.call(detailRpc, { path: currentPath, node_id: keepId })
    fields = detail.fields || []
    groups = detail.groups || []
    outputs = detail.outputs || []
    resetRefs(detail.node && detail.node.elementRefs)
    // 保存成功后以**落盘值**为新基准：服务端可能撤销了无标签的 fx（modesCleared），
    // 那之后前端还留着旧模式就会显示成「改了但没保存」。
    resetExprModes(detail.node, fields)
    savedComment = String(detail.node?._comment || '')
    nodeComment = savedComment
    renderCards()
    renderForm()
    renderCompile(res.compile)
    const bytes = res.changed ? `${res.bytes[0]} → ${res.bytes[1]} B` : '内容未变，未写盘'
    const touched = []
    if (res.added?.length) touched.push(`+${res.added.join(',')}`)
    if (res.removed?.length) touched.push(`−${res.removed.join(',')}`)
    const delta = touched.length ? ` · ${touched.join(' ')}` : ''
    // 结构节点的软警告（能存但可能跑不起来，如 items 不是数组）必须说出来，
    // 否则就是「保存成功 + 编译通过」而运行期才 INVALID_INPUT。
    const warned = (res.warnings || []).length
      ? ` · ⚠ ${res.warnings.map((w) => `${w.key}：${w.reason}`).join('；')}`
      : ''
    // 服务端撤销了模式（标签被删光 / 值被清空）要说出来：否则用户会以为「我明明开了 fx」。
    const cleared = (res.modesCleared || []).length
      ? ` · 已撤销模式：${res.modesCleared.join(',')}`
      : ''
    // 改名联动要说清楚改了几处引用：不说，用户会以为「只改了个名字」，直到运行才
    // 发现（或没发现）别的节点也变了。py 表达式改不动的，得明确让他自己去改。
    const renamePairs = Object.entries(res.renamed || {})
    const refCount = (res.refs || []).reduce((sum, hit) => sum + (hit.count || 0), 0)
    const renamed = renamePairs.length
      ? ` · 改名 ${renamePairs.map(([from, to]) => `${from}→${to}`).join(',')}，同步 ${refCount} 处引用`
      : ''
    const aliasDelta = (res.aliasesAdded || []).length || (res.aliasesRemoved || []).length
      ? ` · 别名 +${(res.aliasesAdded || []).length} −${(res.aliasesRemoved || []).length}`
      : ''
    const pySkipped = (res.pySkipped || []).length
      ? ` · ⚠ ${res.pySkipped.map((s) => `${s.nodeId}.${s.field}`).join(',')} 的 Python 表达式语法错，未跟着改名，请手动改`
      : ''
    // 保存后关窗：改动已落盘、状态栏有回执，画布上接着干下一个。失败路径在上面
    // 提前 return 了，不会走到这里 —— 报错时窗口必须留着，否则用户连改哪一格都不知道。
    closeNodeFloat()
    setStatus(`保存 ${selected ? selected.label : keepId} · ${bytes}${delta}${aliasDelta}${renamed}${warned}${cleared}${pySkipped} · sha ${res.sha} · ${(performance.now() - t0).toFixed(0)} ms`)
  } catch (error) {
    formError = `${error.code}：${error.message}`
    renderForm()
  } finally {
    refreshDirty()
  }
}

function revertParams() {
  // 解除标记也算一次编辑，撤销要把它一起撤掉——重建表单用 field.valueText 回填。
  // 换绑同样要回基准：refsDirty 认 savedRefs，只清 pending 会留下假脏。
  resetRefs(savedRefs)
  // 模式与编辑槽也回到打开节点时的样子：撤销是「回到保存时」，不是「回到上次切换模式」。
  resetExprState(savedModes)
  nodeComment = savedComment
  renderForm()
}

/* ---- 设计期 AI 草稿审阅（S3） -------------------------------------------
 * 模型输出只进审阅面；保存必须人工点「应用到流程」，并走后端原子替换。
 * 审阅内容一律 textContent 写入：目标/元素名来自模型，拼 HTML 就是 XSS。
 */
const AI_DRAFT = {
  id: '', review: null, path: '',
  stage: 'review', captureBusy: '', candidates: {},
  awaitingProbe: false, awaitingClarify: false, awaitingAction: false,
  probePolicy: { interaction_level: 'guided', hover_limit: 50, click_limit: 50 },
  pending: null, pendingTimer: null, pendingStarted: 0, pendingElapsed: null,
}
const AI_STATUS_LABEL = {
  ready: '校验通过 · 可应用',
  needs_capture: '待补齐元素',
  needs_clarification: '待澄清',
}

function aiSetNote(text, kind = '') {
  if (!el.aiDraftNote) return
  el.aiDraftNote.textContent = text || ''
  el.aiDraftNote.className = `modalNote ${kind || ''}`.trim()
}

// 只按反引号切分并新建节点，不拼 HTML：模型/用户文本里的命令、路径仍安全展示。
function aiFillText(node, text) {
  const parts = String(text ?? '').split(/`([^`]+)`/)
  parts.forEach((part, index) => {
    if (!part) return
    if (index % 2 === 1) node.append(mk('code', 'aiInlineCode', part))
    else node.append(mk('span', 'aiText', part))
  })
  return node
}

function aiRow(text, cls = '') {
  return aiFillText(mk('div', `aiDraftRow ${cls}`.trim()), text)
}

function aiBlock(title, rows) {
  const box = mk('div', 'aiDraftBlock')
  box.append(mk('div', 'aiDraftBlockHead', title))
  for (const row of rows) box.append(row)
  return box
}

function aiTextList(items, empty = '（无）') {
  const list = (items || []).filter(Boolean)
  return list.length ? list.join('、') : empty
}

// 「正在生成/校验」的实时状态卡：有阶段文案、耗时与动态圆点，完成即移除。
function beginAiPending(stage) {
  endAiPending()
  if (!el.aiChatLog) return
  const card = mk('div', 'aiChatMsg assistant pending')
  const body = mk('div', 'aiDraftPending')
  body.append(mk('span', 'aiDraftPendingDots', '•••'))
  body.append(mk('span', 'aiDraftPendingText', stage))
  const elapsed = mk('span', 'aiDraftPendingElapsed', '0.0s')
  body.append(elapsed)
  card.append(body)
  el.aiChatLog.append(card)
  AI_DRAFT.pending = card
  AI_DRAFT.pendingElapsed = elapsed
  AI_DRAFT.pendingStarted = Date.now()
  AI_DRAFT.pendingTimer = setInterval(() => {
    const seconds = (Date.now() - AI_DRAFT.pendingStarted) / 1000
    elapsed.textContent = `${seconds.toFixed(1)}s`
  }, 100)
  card.scrollIntoView({ block: 'nearest' })
}

function endAiPending() {
  if (AI_DRAFT.pendingTimer) {
    clearInterval(AI_DRAFT.pendingTimer)
    AI_DRAFT.pendingTimer = null
  }
  if (AI_DRAFT.pending) {
    AI_DRAFT.pending.remove()
    AI_DRAFT.pending = null
  }
}

/* 真正的流式：start 后按 offset 轮询 delta，生成过程实时上屏；完成再渲染最终回复。 */
const AI_STREAM = {
  turnId: '', offset: 0, text: '', node: null, pre: null, stepsNode: null, done: false,
  shownAction: '', actionBusy: false, actionButtons: [],
}
const AI_STEP_KIND = {
  decide: '判断下一步', probe: '探页授权', probe_page: '交互探页', explore: '交互探索',
  risk_action: '风险动作授权', probe_lifecycle: '页面打开 / 关闭',
  snapshot_page: '读取页面快照', generate_draft: '生成草稿', repair_draft: '修复草稿',
  validate: '真实 Schema / compiler 校验', clarify: '等待补充信息',
  capture: '等待元素捕获', review: '等待草稿审阅', finish: '完成探索',
}
const AI_STEP_STATUS = {
  running: '进行中', done: '完成', failed: '失败', waiting: '等待人工', authorized: '已授权',
  denied: '已拒绝', covered: '被遮挡，正在尝试关闭浮层',
}

function renderAiSteps(steps) {
  if (!AI_STREAM.stepsNode) return
  const rows = (steps || []).map((step) => {
    const kind = String(step.kind || '')
    const status = String(step.status || '')
    const row = mk('div', `aiStepRow ${status}`)
    const label = AI_STEP_KIND[kind] || kind
    const state = AI_STEP_STATUS[status] || status
    const detail = step.detail ? ` · ${step.detail}` : ''
    row.textContent = `${label} · ${state}${detail}`
    return row
  })
  AI_STREAM.stepsNode.replaceChildren(...rows)
}

function beginAiStreaming() {
  endAiStreaming()
  if (!el.aiChatLog) return
  const card = mk('div', 'aiChatMsg assistant')
  const bubble = mk('div', 'aiChatBubble aiAssistantBubble')
  const head = mk('div', 'aiDraftCardHead')
  head.append(
    mk('span', 'aiDraftAgent', 'AI 助手'),
    mk('span', 'aiDraftPendingDots', '•••'),
    mk('span', 'aiDraftPendingText', '正在流式生成…'),
  )
  const details = mk('details', 'aiDraftDetails aiStreamDetails')
  details.open = true
  details.append(mk('summary', 'aiDraftDetailsSummary', '生成过程（实时流式）'))
  const pre = mk('pre', 'aiStreamText', '')
  details.append(pre)
  const stepsNode = mk('div', 'aiStepList')
  bubble.append(head, stepsNode, details)
  card.append(bubble)
  el.aiChatLog.append(card)
  AI_STREAM.node = card
  AI_STREAM.pre = pre
  AI_STREAM.stepsNode = stepsNode
  AI_STREAM.text = ''
  AI_STREAM.offset = 0
  AI_STREAM.done = false
  AI_STREAM.shownAction = ''
  AI_STREAM.actionButtons = []
  card.scrollIntoView({ block: 'nearest' })
}

function appendAiStream(delta) {
  if (!AI_STREAM.pre || !delta) return
  AI_STREAM.text += delta
  AI_STREAM.pre.textContent = AI_STREAM.text
  AI_STREAM.node?.scrollIntoView({ block: 'nearest' })
}

function endAiStreaming() {
  if (AI_STREAM.node) AI_STREAM.node.remove()
  AI_STREAM.node = null
  AI_STREAM.pre = null
  AI_STREAM.stepsNode = null
  AI_STREAM.text = ''
  AI_STREAM.turnId = ''
  AI_STREAM.offset = 0
  AI_STREAM.done = false
  AI_STREAM.shownAction = ''
  AI_STREAM.actionButtons = []
}

function renderAiFailure(failure) {
  const previous = document.querySelector('#aiDraftReview')
  if (previous) previous.removeAttribute('id')
  AI_DRAFT.awaitingProbe = false
  AI_DRAFT.awaitingClarify = false
  AI_DRAFT.awaitingAction = false
  AI_DRAFT.review = null
  const card = mk('div', 'aiChatMsg assistant')
  const bubble = mk('div', 'aiChatBubble aiAssistantBubble aiFailureCard')
  bubble.id = 'aiDraftReview'
  const head = mk('div', 'aiDraftCardHead')
  head.append(
    mk('span', 'aiDraftAgent', 'AI 助手'),
    mk('span', 'aiDraftBadge blocked', '生成已停止'),
  )
  bubble.append(head)
  bubble.append(mk('p', 'aiDraftParagraph', '这次草稿没有生成成功，不会应用到流程。请按下面的真实错误调整后新开对话。'))
  bubble.append(aiBlock(failure.code || 'AI_ERROR', [aiRow(failure.error || '生成失败')]))
  const details = failure.details || []
  if (details.length) bubble.append(aiBlock('实际校验错误', details.map((item) => aiRow(item))))
  const actions = mk('div', 'aiDraftActionsInline')
  actions.append(
    aiActionButton('新开对话', 'primary aiFailureNew', () => resetAiChat()),
    aiActionButton('查看最近草稿', 'aiFailureHistory', () => showAiDraftHistory()),
  )
  bubble.append(actions)
  card.append(bubble)
  el.aiChatLog.append(card)
  el.aiDraftReview = bubble
  card.scrollIntoView({ block: 'nearest' })
}

async function pumpAiStream() {
  if (!AI_STREAM.turnId || AI_STREAM.done) return
  let res
  try {
    res = await ppx.call('rpa.aiDraftPoll', {
      turn_id: AI_STREAM.turnId, offset: AI_STREAM.offset,
    })
  } catch (error) {
    aiSetNote(`${error?.code || 'AI_ERROR'}: ${error?.message || error}`, 'error')
    endAiStreaming()
    return
  }
  if (!res || !res.ok) {
    aiSetNote(`${res?.code || 'STREAM_ERROR'}: ${res?.error || '流式读取失败'}`, 'error')
    endAiStreaming()
    return
  }
  AI_STREAM.offset += res.delta.length
  renderAiSteps(res.steps || [])
  appendAiStream(res.delta)
  const pendingAction = res.action_authorization || null
  const pendingActionId = pendingAction?.action?.action_id || ''
  AI_DRAFT.awaitingAction = Boolean(pendingAction)
  if (pendingAction && AI_STREAM.shownAction !== pendingActionId) {
    AI_STREAM.shownAction = pendingActionId
    renderAiActionAuthorization(pendingAction)
    aiSetNote('发现一个需要单独授权的页面动作；未答复前不会执行。', 'warn')
  } else if (!pendingAction) {
    AI_STREAM.shownAction = ''
  }
  if (!res.done) {
    setTimeout(pumpAiStream, 250)
    return
  }
  AI_STREAM.done = true
  const draftId = res.draft_id
  endAiStreaming()
  if (res.error) {
    renderAiFailure(res.error)
    aiSetNote(`${res.error.code}: ${res.error.error}`, 'error')
    return
  }
  AI_DRAFT.id = draftId
  if (res.authorization) {
    AI_DRAFT.awaitingProbe = true
    renderAiProbeAuthorization(res.authorization)
    aiSetNote('等待你授权探页；未授权不会打开页面或生成步骤。', 'warn')
    return
  }
  if (res.clarification) {
    AI_DRAFT.awaitingClarify = true
    renderAiClarification(res.clarification)
    aiSetNote('等待你补充信息；回答后从当前等待点继续。', 'warn')
    return
  }
  AI_DRAFT.awaitingClarify = false
  AI_DRAFT.candidates = {}
  AI_DRAFT.review = res.review
  renderAiReview(res.review)
  aiSetNote(
    `草稿已更新 · ${res.review.provider}/${res.review.model}`,
    res.review.status === 'ready' ? 'ok' : 'warn',
  )
}

function aiActionButton(text, cls, onClick) {
  const btn = mk('button', `aiActionBtn ${cls || ''}`.trim(), text)
  btn.type = 'button'
  btn.addEventListener('click', onClick)
  return btn
}

function renderAiProbeAuthorization(info) {
  const previous = document.querySelector('#aiDraftReview')
  if (previous) previous.removeAttribute('id')
  const card = mk('div', 'aiChatMsg assistant')
  const bubble = mk('div', 'aiChatBubble aiAssistantBubble aiProbeAuthorization')
  bubble.id = 'aiDraftReview'
  card.append(bubble)
  el.aiChatLog.append(card)
  el.aiDraftReview = bubble
  AI_DRAFT.probePolicy = {
    interaction_level: 'guided', hover_limit: 50, click_limit: 50, ...(info.policy || {}),
  }
  const head = mk('div', 'aiDraftCardHead')
  head.append(
    mk('span', 'aiDraftAgent', 'AI 助手'),
    mk('span', 'aiDraftBadge blocked', '需要探页授权'),
  )
  const rows = [
    aiRow('下一步动作：按所选层级探页，先弄清真实页面和可达路径，再生成步骤。'),
    aiRow(`目标页面：${info.url || ''}`),
  ]
  const scope = info.scope || []
  if (scope.length) rows.push(aiBlock('探页范围', scope.map((item) => aiRow(item))))

  const config = mk('div', 'aiProbeConfig')
  const levelLabel = mk('label', 'aiProbeConfigRow', '探索层级')
  const level = mk('select', 'aiProbeLevel')
  for (const [value, text] of [
    ['guided', '引导探索：安全交互，风险动作逐项授权'],
    ['safe', '安全探索：只悬浮、展开、页签和关闭弹窗'],
    ['read_only', '只读：不悬浮、不点击'],
  ]) {
    const option = mk('option', '', text)
    option.value = value
    level.append(option)
  }
  level.value = AI_DRAFT.probePolicy.interaction_level
  level.addEventListener('change', () => {
    AI_DRAFT.probePolicy.interaction_level = level.value
  })
  levelLabel.append(level)
  config.append(levelLabel)
  for (const [key, text] of [['hover_limit', '悬浮上限'], ['click_limit', '点击总上限']]) {
    const label = mk('label', 'aiProbeConfigRow', text)
    const input = mk('input', `aiProbeLimit ${key}`)
    input.type = 'number'
    input.min = '0'
    input.max = '50'
    input.value = String(AI_DRAFT.probePolicy[key])
    input.addEventListener('input', () => {
      AI_DRAFT.probePolicy[key] = Number(input.value)
    })
    label.append(input)
    config.append(label)
  }
  rows.push(config)
  rows.push(aiRow('未授权前不会打开页面，也不会调用模型生成网页步骤。'))
  const actions = mk('div', 'aiDraftActionsInline')
  actions.append(
    aiActionButton('按此配置授权探页', 'primary aiActProbeAuthorize', () => authorizeAiProbe()),
    aiActionButton('取消', 'aiActProbeCancel', () => {
      resetAiChat()
      aiSetNote('已取消探页，没有执行网页动作。', 'warn')
    }),
  )
  bubble.replaceChildren(head, ...rows, actions)
  card.scrollIntoView({ block: 'nearest' })
}

async function authorizeAiProbe() {
  if (!AI_DRAFT.id || AI_DRAFT.probeBusy) return
  AI_DRAFT.probeBusy = true
  aiSetNote('正在等待探页授权恢复…')
  try {
    const started = await ppx.call('rpa.aiDraftAuthorize', {
      draft_id: AI_DRAFT.id,
      path: AI_DRAFT.path || currentPath,
      policy: AI_DRAFT.probePolicy,
    })
    if (!started || !started.ok) {
      aiSetNote(`${started?.code || 'AI_ERROR'}: ${started?.error || '授权失败'}`, 'error')
      return
    }
    aiSetNote('授权已确认：正在按配置探页；风险动作仍会逐项询问。')
    AI_DRAFT.awaitingProbe = false
    beginAiStreaming()
    AI_STREAM.turnId = started.turn_id
    AI_STREAM.offset = 0
    AI_STREAM.done = false
    await pumpAiStream()
  } catch (error) {
    aiSetNote(`${error?.code || 'AI_ERROR'}: ${error?.message || error}`, 'error')
  } finally {
    AI_DRAFT.probeBusy = false
  }
}

const AI_RISK_LABEL = {
  form_submit: '表单提交', login: '登录或注册', download: '下载或导出', delete: '删除',
  payment: '支付或购买', follow: '关注/点赞/收藏/分享', trade: '买入卖出或交易',
  navigate: '导航链接', other_sensitive: '敏感页面操作',
}

function renderAiActionAuthorization(info) {
  const previous = document.querySelector('#aiDraftReview')
  if (previous) previous.removeAttribute('id')
  const action = info.action || {}
  const card = mk('div', 'aiChatMsg assistant')
  const bubble = mk('div', 'aiChatBubble aiAssistantBubble aiActionAuthorization')
  bubble.id = 'aiDraftReview'
  card.append(bubble)
  el.aiChatLog.append(card)
  el.aiDraftReview = bubble
  AI_STREAM.actionBusy = false
  const head = mk('div', 'aiDraftCardHead')
  head.append(
    mk('span', 'aiDraftAgent', 'AI 助手'),
    mk('span', 'aiDraftBadge blocked', '风险动作 · 需要单独授权'),
  )
  const rows = [
    aiRow(`动作类别：${AI_RISK_LABEL[action.category] || action.category || '敏感操作'}`),
    aiRow(`控件文本：${action.text || '(无文本)'}`),
    aiRow(`选择器：${action.selector || ''}`),
    aiRow(`当前页面：${action.url || info.url || ''}`),
  ]
  if (action.target_url) rows.push(aiRow(`目标链接：${action.target_url}`))
  const path = action.path || []
  if (path.length) {
    const details = mk('details', 'aiActionPath')
    details.append(mk('summary', '', `到达路径（${path.length} 步）`))
    for (const [index, step] of path.entries()) {
      details.append(aiRow(`${index + 1}. ${step.kind} · ${step.text || step.selector}`))
    }
    rows.push(details)
  }
  rows.push(aiRow('只会执行当前动作一次；不代表授权后续动作。验证码和异常跳转仍会停止。'))
  const actions = mk('div', 'aiDraftActionsInline')
  const allowButton = aiActionButton('仅授权执行这一次', 'primary aiActActionAuthorize', () => {
    authorizeAiAction(action.action_id, true)
  })
  const denyButton = aiActionButton('拒绝并停止风险动作', 'aiActActionDeny', () => {
    authorizeAiAction(action.action_id, false)
  })
  AI_STREAM.actionButtons = [allowButton, denyButton]
  actions.append(allowButton, denyButton)
  bubble.replaceChildren(head, ...rows, actions)
  card.scrollIntoView({ block: 'nearest' })
}

async function authorizeAiAction(actionId, authorized) {
  if (!AI_STREAM.turnId || !actionId || AI_STREAM.actionBusy) return
  AI_STREAM.actionBusy = true
  const buttons = AI_STREAM.actionButtons
  for (const button of buttons) button.disabled = true
  try {
    const result = await ppx.call('rpa.aiDraftAuthorizeAction', {
      turn_id: AI_STREAM.turnId,
      action_id: actionId,
      authorized,
    })
    if (!result?.ok) {
      aiSetNote(`${result?.code || 'AI_ERROR'}：${result?.error || '动作授权失败'}`, 'error')
      for (const button of buttons) button.disabled = false
      return
    }
    aiSetNote(authorized ? '已授权当前动作一次，正在执行并读取结果。' : '已拒绝，保留现有探页结果。')
  } catch (error) {
    aiSetNote(`${error?.code || 'AI_ERROR'}：${error?.message || error}`, 'error')
    for (const button of buttons) button.disabled = false
  } finally {
    AI_STREAM.actionBusy = false
  }
}

function renderAiClarification(info) {
  const previous = document.querySelector('#aiDraftReview')
  if (previous) previous.removeAttribute('id')
  const card = mk('div', 'aiChatMsg assistant')
  const bubble = mk('div', 'aiChatBubble aiAssistantBubble aiClarification')
  bubble.id = 'aiDraftReview'
  card.append(bubble)
  el.aiChatLog.append(card)
  el.aiDraftReview = bubble
  const head = mk('div', 'aiDraftCardHead')
  head.append(
    mk('span', 'aiDraftAgent', 'AI 助手'),
    mk('span', 'aiDraftBadge blocked', '等待补充信息'),
  )
  const fields = []
  AI_DRAFT.answerFields = fields
  const questions = info.questions || []
  const blocks = [head, mk('p', 'aiDraftParagraph', '还差一点信息才能继续。可以直接选择或填写，提交后会从当前等待点恢复。')]
  if (questions.length) {
    blocks.push(aiBlock('请回答', questions.map((question) => aiChoiceCard(question, fields))))
    blocks.push(aiActionButton('提交全部回答', 'primary aiActAnswerAll', () => submitAiAnswers()))
  } else {
    blocks.push(aiRow(info.description || '请在下方输入补充信息。'))
  }
  bubble.replaceChildren(...blocks)
  card.scrollIntoView({ block: 'nearest' })
}

// 批注式草稿：未决项直接挂在目标/元素/节点旁，输入框就在批注下，最后统一提交。
function aiAnnotationRow(text, fields) {
  const row = mk('div', 'aiDraftAnnotation')
  row.append(mk('div', 'aiDraftAnnotationText', text))
  const input = mk('textarea', 'aiDraftAnswerInput')
  input.rows = 1
  input.placeholder = '填写回答…'
  row.append(input)
  fields.push({ question: text, read: () => String(input.value || '') })
  return row
}

// 选择题卡片：选项可点（单选），也可自定义；与批注一起「提交全部回答」。
function aiChoiceCard(question, fields) {
  const card = mk('div', 'aiChoiceCard')
  card.append(mk('div', 'aiChoiceQuestion', question.question))
  const state = { selected: '' }
  const optionsBox = mk('div', 'aiChoiceOptions')
  let custom = null
  const choose = (value, btn) => {
    state.selected = value
    for (const other of optionsBox.children) other.classList.remove('selected')
    if (btn) btn.classList.add('selected')
    if (custom) custom.value = ''
  }
  for (const opt of question.options || []) {
    const btn = aiActionButton(opt.label, 'aiChoiceOption', () => choose(opt.value, btn))
    btn.dataset.value = opt.value
    optionsBox.append(btn)
  }
  card.append(optionsBox)
  if (question.allow_custom !== false) {
    custom = mk('input', 'aiChoiceCustom')
    custom.placeholder = '或填写其它回答…'
    custom.addEventListener('input', () => {
      state.selected = ''
      for (const other of optionsBox.children) other.classList.remove('selected')
    })
    card.append(custom)
  }
  fields.push({
    question: question.question,
    read: () => String(custom?.value || '').trim() || state.selected,
  })
  return card
}

function submitAiAnswers() {
  const fields = AI_DRAFT.answerFields || []
  const answers = fields.filter((field) => String(field.read() || '').trim())
  if (!answers.length) {
    aiSetNote('至少选择或填写一条回答再提交。', 'error')
    return
  }
  const message = answers
    .map((field) => `${field.question}：${String(field.read()).trim()}`)
    .join('\n')
  sendAiChat(message)
}

// 未决项归位：capture: 由 capture_items 处理；其余按文本里出现的元素名/节点 id/命令 id 挂到草稿上。
function buildAnnotations(review) {
  const targets = []
  for (const item of review.element_requests || []) {
    targets.push({ bucket: 'element', key: item.name })
  }
  for (const change of review.changes || []) {
    targets.push({ bucket: 'node', key: change.node_id })
    if (change.command) targets.push({ bucket: 'node', key: change.command })
  }
  const result = { general: [], byElement: {}, byNode: {} }
  for (const item of review.unresolved || []) {
    const text = String(item)
    if (text.startsWith('capture:')) continue
    const target = targets.find((candidate) => candidate.key && text.includes(candidate.key))
    if (!target) result.general.push(text)
    else if (target.bucket === 'element') (result.byElement[target.key] ||= []).push(text)
    else (result.byNode[target.key] ||= []).push(text)
  }
  return result
}

function aiSummaryParts(review, captureItems, otherItems) {
  const added = (review.changes || []).filter((change) => change.op === 'add').length
  if (review.status === 'ready') {
    return [
      `这版草稿已经通过校验（新增 ${added} 个节点），可以保存了。`,
      '确认后点下方「应用到流程」，我会原子替换当前流程。',
    ]
  }
  const parts = [`我按你的目标起草了一版流程（新增 ${added} 个节点），但还不能直接保存。`]
  if (otherItems.length) {
    parts.push(`还有 ${otherItems.length} 个信息要你确认，已作为批注标在草稿对应位置，填完后统一提交即可。`)
  }
  if (captureItems.length) {
    parts.push(`有 ${captureItems.length} 个元素还没捕获，捕获后在草稿里点「统一重校验」，不用重新生成。`)
  }
  return parts
}

function aiStageHeader(stage) {
  const current = { clarify: 1, capture: 2, review: 3 }[stage] || 3
  const flow = mk('div', 'aiStageFlow')
  flow.append(mk('span', 'aiStageFlowTitle', `第 ${current} 步，共 3 步`))
  const labels = ['回答信息', '逐项捕获', '审阅应用']
  labels.forEach((label, index) => {
    const number = index + 1
    const state = number < current ? 'done' : (number === current ? 'active' : 'pending')
    flow.append(mk('span', `aiStageStep ${state}`, `${number}. ${label}`))
  })
  return flow
}

function aiStageFor(review, captureItems) {
  if (review.status === 'needs_clarification') return 'clarify'
  if (review.status === 'needs_capture' || captureItems.length) return 'capture'
  return 'review'
}

function renderAiClarifyStage(review, otherItems) {
  const card = mk('div', 'aiChatMsg assistant')
  const bubble = mk('div', 'aiChatBubble aiAssistantBubble')
  bubble.id = 'aiDraftReview'
  card.append(bubble)
  el.aiChatLog.append(card)
  el.aiDraftReview = bubble
  const head = mk('div', 'aiDraftCardHead')
  head.append(
    mk('span', 'aiDraftAgent', 'AI 助手'),
    mk('span', 'aiDraftBadge blocked', '先回答，再捕获'),
    mk('span', 'aiDraftModel', `${review.provider || ''}/${review.model || ''}`),
  )
  const fields = []
  AI_DRAFT.answerFields = fields
  const spec = review.goal_spec || {}
  const blocks = [aiStageHeader('clarify'), head]
  const questionCount = otherItems.length + (review.questions || []).length
  blocks.push(mk('p', 'aiDraftParagraph',
    `先集中回答 ${questionCount} 个业务问题。这里不用处理元素，答完后我会按顺序带你逐项捕获。`))
  const questions = review.questions || []
  if (questions.length) {
    blocks.push(aiBlock('选择题', questions.map((question) => aiChoiceCard(question, fields))))
  }
  const annotations = buildAnnotations(review)
  const goalRows = [
    aiRow(spec.goal || ''),
    ...annotations.general.map((text) => aiAnnotationRow(text, fields)),
  ]
  blocks.push(aiBlock('目标', goalRows))
  const elementAnnotations = Object.entries(annotations.byElement || {})
  if (elementAnnotations.length) {
    const rows = elementAnnotations.map(([name, items]) => {
      const row = mk('div', 'aiDraftElementRow')
      row.append(aiRow(name))
      for (const text of items) row.append(aiAnnotationRow(text, fields))
      return row
    })
    blocks.push(aiBlock('中文元素', rows))
  }
  const nodeAnnotations = Object.entries(annotations.byNode || {})
  if (nodeAnnotations.length) {
    const rows = nodeAnnotations.map(([name, items]) => {
      const row = mk('div', 'aiDraftNodeRow')
      row.append(aiRow(name))
      for (const text of items) row.append(aiAnnotationRow(text, fields))
      return row
    })
    blocks.push(aiBlock('节点差异', rows))
  }
  if (fields.length) {
    blocks.push(aiActionButton('提交回答，进入下一步', 'primary aiActAnswerAll', () => submitAiAnswers()))
  } else {
    blocks.push(mk('p', 'aiDraftParagraph', '请在下方补充说明，发送后继续。'))
  }
  bubble.replaceChildren(...blocks)
  card.scrollIntoView({ block: 'nearest' })
}

function aiCapturePlan(review) {
  const plan = review.capture_plan || []
  if (plan.length) return plan
  return (review.capture_items || []).map((item, index) => ({
    name: item.name,
    purpose: '',
    element_kind: 'element',
    capture_after: null,
    order: index,
    captured: Boolean(item.captured),
  }))
}

async function ensureAiCaptureCandidates(item) {
  if (!item || AI_DRAFT.candidates[item.name] !== undefined) return
  AI_DRAFT.candidates[item.name] = []
  const draftId = AI_DRAFT.id
  try {
    const res = await ppx.call('rpa.aiDraftCaptureCandidates', {
      draft_id: draftId,
      name: item.name,
    })
    if (res?.ok && AI_DRAFT.id === draftId && AI_DRAFT.review) {
      AI_DRAFT.candidates[item.name] = res.candidates || []
      const current = aiCapturePlan(AI_DRAFT.review).find((candidate) => !candidate.captured)
      if (current?.name === item.name) renderAiCaptureStage(AI_DRAFT.review)
    }
  } catch {
    // 候选只是减少手工操作的增强；读取失败仍保留手动框选。
  }
}

async function useAiCaptureCandidate(item, candidate) {
  if (AI_DRAFT.captureBusy) return
  AI_DRAFT.captureBusy = item.name
  try {
    const res = await ppx.call('rpa.aiDraftUseCandidate', {
      draft_id: AI_DRAFT.id,
      path: AI_DRAFT.path,
      name: item.name,
      candidate_id: candidate.candidate_id,
    })
    if (!res?.ok) {
      aiSetNote(`${res?.code || 'CANDIDATE_FAILED'}: ${res?.error || '候选入库失败'}`, 'error')
      return
    }
    AI_DRAFT.review = res.review
    AI_DRAFT.captureBusy = ''
    await refreshElements()
    renderAiReview(res.review)
    aiSetNote(`「${item.name}」已使用探页候选入库。`, 'ok')
  } catch (error) {
    aiSetNote(`${error?.code || 'CANDIDATE_FAILED'}: ${error?.message || error}`, 'error')
  } finally {
    AI_DRAFT.captureBusy = ''
  }
}

function renderAiCaptureStage(review) {
  const plan = aiCapturePlan(review)
  const completed = plan.filter((item) => item.captured).length
  const current = plan.find((item) => !item.captured)
  const card = mk('div', 'aiChatMsg assistant')
  const bubble = mk('div', 'aiChatBubble aiAssistantBubble')
  bubble.id = 'aiDraftReview'
  card.append(bubble)
  el.aiChatLog.append(card)
  el.aiDraftReview = bubble
  const head = mk('div', 'aiDraftCardHead')
  head.append(
    mk('span', 'aiDraftAgent', 'AI 助手'),
    mk('span', 'aiDraftBadge blocked', `已捕获 ${completed}/${plan.length}`),
    mk('span', 'aiDraftModel', `${review.provider || ''}/${review.model || ''}`),
  )
  const blocks = [aiStageHeader('capture'), head]
  blocks.push(mk('p', 'aiDraftParagraph',
    current
      ? `现在只处理「${current.name}」。完成后点下一个，不用自己判断顺序。`
      : '元素已经全部捕获。点击统一重校验，确认通过后进入最终审阅。'))
  const rows = plan.map((item, index) => {
    const row = mk('div', `aiCaptureStep ${item.captured ? 'done' : (item === current ? 'active' : 'pending')}`)
    row.append(mk('span', 'aiCaptureStepIndex', String(index + 1)))
    const text = `${item.name}（${item.element_kind === 'group' ? '组' : '单个'}）${item.purpose ? ` · ${item.purpose}` : ''}`
    row.append(aiRow(text))
    if (item.capture_after) row.append(aiRow(`前置条件：${item.capture_after}`))
    if (item.captured) row.append(mk('span', 'aiCaptureBadge ok', '已捕获'))
    else if (item === current) {
      const busy = AI_DRAFT.captureBusy === item.name
      const candidates = AI_DRAFT.candidates[item.name] || []
      if (candidates.length) {
        const box = mk('div', 'aiCandidateList')
        box.append(mk('div', 'aiCandidateTitle', '探页预捕获候选：点选即入库，也可手动框选。'))
        for (const candidate of candidates) {
          const option = aiActionButton(
            `${candidate.text || candidate.tag} · ${candidate.css}`,
            'aiCandidateUse',
            () => useAiCaptureCandidate(item, candidate),
          )
          option.disabled = Boolean(AI_DRAFT.captureBusy)
          box.append(option)
        }
        row.append(box)
      }
      const button = aiActionButton(
        busy ? '正在捕获…' : (index === 0 && completed === 0 ? '开始捕获' : '继续捕获下一个'),
        'primary aiActCapture',
        () => startAiCapture(item),
      )
      button.disabled = Boolean(AI_DRAFT.captureBusy)
      row.append(button)
    } else {
      row.append(mk('span', 'aiCaptureBadge pending', '等待前一项'))
    }
    return row
  })
  blocks.push(aiBlock('按顺序捕获', rows))
  if (!current) {
    blocks.push(aiActionButton('统一重校验并进入审阅', 'primary aiActRevalidate', () => revalidateAiDraft()))
  }
  bubble.replaceChildren(...blocks)
  card.scrollIntoView({ block: 'nearest' })
  if (current) ensureAiCaptureCandidates(current)
}

async function startAiCapture(item) {
  if (AI_DRAFT.captureBusy) return
  AI_DRAFT.captureBusy = item.name
  renderAiCaptureStage(AI_DRAFT.review)
  await startCapture(item.name)
  if (!captureSession && AI_DRAFT.captureBusy === item.name) {
    AI_DRAFT.captureBusy = ''
    renderAiCaptureStage(AI_DRAFT.review)
  }
}

function completeAiCapture(name) {
  const expected = AI_DRAFT.captureBusy
  if (!expected) return
  AI_DRAFT.captureBusy = ''
  if (name === expected) {
    const plan = aiCapturePlan(AI_DRAFT.review)
    const item = plan.find((candidate) => candidate.name === expected)
    if (item) item.captured = true
    const legacy = (AI_DRAFT.review.capture_items || [])
      .find((candidate) => candidate.name === expected)
    if (legacy) legacy.captured = true
    aiSetNote(`「${expected}」已入库，继续下一项。`, 'ok')
  } else {
    aiSetNote(`捕获名「${name}」与计划「${expected}」不一致，请按计划名称重捕获。`, 'warn')
  }
  renderAiCaptureStage(AI_DRAFT.review)
}

function renderAiReview(review) {
  if (!el.aiChatLog) return
  // #aiDraftReview 始终指向最新一条助手气泡；旧气泡保留为对话历史。
  const previous = document.querySelector('#aiDraftReview')
  if (previous) previous.removeAttribute('id')
  if (!review) el.aiChatLog.replaceChildren()
  const card = mk('div', 'aiChatMsg assistant')
  const bubble = mk('div', 'aiChatBubble aiAssistantBubble')
  bubble.id = 'aiDraftReview'
  card.append(bubble)
  el.aiChatLog.append(card)
  el.aiDraftReview = bubble

  if (!review) {
    bubble.replaceChildren(mk(
      'div', 'aiDraftEmpty',
      '我是流程助手。先用一句话描述要做的流程，比如「打开头条，按最新排序抓 30 条标题存成 JSON」。有信息缺口我会逐条问你，元素缺失会告诉你去捕获什么。',
    ))
  } else {
    const spec = review.goal_spec || {}
    const captureItems = review.capture_items || (review.unresolved || [])
      .filter((item) => String(item).startsWith('capture:'))
      .map((item) => ({ name: String(item).slice('capture:'.length), captured: false }))
    const otherItems = (review.unresolved || []).filter((item) => !String(item).startsWith('capture:'))
    const stage = aiStageFor(review, captureItems)
    AI_DRAFT.stage = stage
    if (stage === 'clarify') {
      renderAiClarifyStage(review, otherItems)
      return
    }
    if (stage === 'capture') {
      renderAiCaptureStage(review)
      return
    }
    const annotations = buildAnnotations(review)
    const fields = []
    AI_DRAFT.answerFields = fields
    const captureByName = Object.fromEntries(captureItems.map((item) => [item.name, item]))
    const badge = mk(
      'span',
      `aiDraftBadge ${review.status === 'ready' ? 'ready' : 'blocked'}`,
      AI_STATUS_LABEL[review.status] || review.status,
    )
    const head = mk('div', 'aiDraftCardHead')
    head.append(
      mk('span', 'aiDraftAgent', 'AI 助手'),
      badge,
      mk('span', 'aiDraftModel', `${review.provider || ''}/${review.model || ''}`),
    )
    const blocks = [aiStageHeader('review'), head]
    for (const part of aiSummaryParts(review, captureItems, otherItems)) {
      blocks.push(mk('p', 'aiDraftParagraph', part))
    }
    // 选择题卡片直接放在助手消息里，不用展开草稿就能逐项点选。
    const questions = review.questions || []
    if (questions.length) {
      blocks.push(mk('p', 'aiDraftParagraph',
        `我把 ${questions.length} 个问题做成了选择题，点选项或自定义回答，最后统一提交。`))
      blocks.push(aiBlock('请逐项选择', questions.map((question) => aiChoiceCard(question, fields))))
    }

    // 批注挂在草稿对应位置：整体问题在「目标」，元素问题在元素行，节点问题在节点行。
    const goalRows = [
      aiRow(spec.goal || ''),
      aiRow(`输入：${aiTextList(Object.keys(spec.inputs || {}))}`),
      aiRow(`输出字段：${aiTextList(spec.fields)}`),
      aiRow(`展开后采集：${spec.expand_before_extract ? '是' : '否'} · 保存格式：${spec.output_format || 'json'}`),
      ...annotations.general.map((text) => aiAnnotationRow(text, fields)),
    ]
    const elementRows = (review.element_requests || []).map((item) => {
      const row = mk('div', 'aiDraftElementRow')
      row.append(aiRow(`${item.name}（${item.element_kind === 'group' ? '组' : '单个'}）· ${item.purpose}`))
      const capture = captureByName[item.name]
      if (capture) {
        row.append(mk(
          'span', `aiCaptureBadge ${capture.captured ? 'ok' : 'pending'}`,
          capture.captured ? '已捕获' : '未捕获',
        ))
      }
      for (const text of annotations.byElement[item.name] || []) {
        row.append(aiAnnotationRow(text, fields))
      }
      return row
    })
    if (captureItems.length) {
      elementRows.push(mk('div', 'aiDraftCaptureHint', '在编辑器捕获后点「统一重校验」，已捕获项一次清掉。'))
      elementRows.push(aiActionButton('统一重校验', 'aiActRevalidate', () => revalidateAiDraft()))
    }
    const changes = review.changes || []
    const changeRows = changes.length ? changes.map((change) => {
      const label = change.command || change.kind || change.node_id
      const detail = change.detail ? ` · ${change.detail}` : ''
      const wrapper = mk('div', 'aiDraftNodeRow')
      wrapper.append(aiRow(`${label}（${change.node_id}）${detail}`, change.op))
      const attached = [
        ...(annotations.byNode[change.node_id] || []),
        ...(annotations.byNode[change.command] || []),
      ]
      for (const text of attached) wrapper.append(aiAnnotationRow(text, fields))
      return wrapper
    }) : [aiRow('与当前流程一致')]

    const details = mk('details', 'aiDraftDetails')
    // 有批注/待捕获项时默认展开，不用先点开才知道要答什么。
    details.open = fields.length > 0 || captureItems.length > 0
    details.append(mk('summary', 'aiDraftDetailsSummary', '草稿与批注（目标 / 验收 / 元素 / 差异）'))
    details.append(
      aiBlock('目标', goalRows),
      aiBlock('验收条件', (review.acceptance_spec || []).map((rule) =>
        aiRow(`${rule.target || rule.predicate} · ${rule.predicate}${rule.required ? '' : '（可选）'}`),
      )),
      aiBlock('中文元素', elementRows),
      aiBlock('节点差异', changeRows),
    )
    blocks.push(details)
    if (fields.length) {
      // 统一提交在助手消息层级：选择题和批注一起提交，不藏在折叠块里。
      blocks.push(mk('div', 'aiDraftCaptureHint', '选择题点选项，批注在草稿里填写；最后统一提交。'))
      blocks.push(aiActionButton('提交全部回答', 'primary aiActAnswerAll', () => submitAiAnswers()))
    }
    if (review.status === 'ready') {
      // 保存入口也是对话内选项卡，不再固定在界面底部。
      const actions = mk('div', 'aiDraftActionsInline')
      actions.append(
        aiActionButton('应用到流程', 'primary aiActApply', () => applyAiDraft()),
        aiActionButton('继续修改', 'aiActEdit', () => el.aiDraftMessage?.focus()),
      )
      blocks.push(actions)
    }
    bubble.replaceChildren(...blocks)
  }
  // 发送按钮始终可用（首轮是目标，后续是补充）。
  if (el.aiDraftSend) el.aiDraftSend.disabled = false
  card.scrollIntoView({ block: 'nearest' })
}

function resetAiChat() {
  endAiPending()
  AI_DRAFT.id = ''
  AI_DRAFT.review = null
  AI_DRAFT.stage = 'review'
  AI_DRAFT.captureBusy = ''
  AI_DRAFT.candidates = {}
  AI_DRAFT.awaitingProbe = false
  AI_DRAFT.awaitingClarify = false
  AI_DRAFT.awaitingAction = false
  AI_DRAFT.path = currentPath || ''
  renderAiReview(null)
}

const AI_HISTORY_STATUS = {
  page_probe_authorization: '等待探页授权',
  clarify: '等待回答',
  element_capture: '等待捕获元素',
  draft_review: '等待审阅',
  applied: '已应用',
  stopped: '已停止',
  in_progress: '未停在等待点',
}

function aiHistoryTime(value) {
  if (!value) return '时间未知'
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? String(value) : date.toLocaleString('zh-CN', { hour12: false })
}

async function showAiDraftHistory() {
  if (AI_DRAFT.pending) {
    aiSetNote('请先等当前步骤完成，再查看最近草稿。', 'warn')
    return
  }
  aiSetNote('正在读取最近草稿…')
  try {
    const res = await ppx.call('rpa.aiDraftHistory', {})
    if (!res || !res.ok) {
      aiSetNote(`${res?.code || 'AI_ERROR'}: ${res?.error || '读取草稿历史失败'}`, 'error')
      return
    }
    resetAiChat()
    const card = mk('div', 'aiChatMsg assistant')
    const bubble = mk('div', 'aiChatBubble aiAssistantBubble aiHistoryCard')
    const head = mk('div', 'aiDraftCardHead')
    head.append(mk('span', 'aiDraftAgent', '最近草稿'), mk('span', 'aiDraftBadge', `${(res.drafts || []).length} 条`))
    bubble.append(head)
    if (!(res.drafts || []).length) {
      bubble.append(mk('div', 'aiDraftEmpty', '还没有保存过对话草稿。'))
    }
    const list = mk('div', 'aiHistoryList')
    for (const item of res.drafts || []) {
      const row = mk('div', 'aiHistoryItem')
      const title = mk('div', 'aiHistoryItemHead')
      title.append(
        mk('span', `aiDraftBadge ${item.resumable ? 'blocked' : ''}`, AI_HISTORY_STATUS[item.status] || item.status),
        mk('span', 'aiHistoryTime', aiHistoryTime(item.updated_at)),
      )
      row.append(title)
      row.append(mk('div', 'aiHistoryGoal', item.goal || '（无目标）'))
      row.append(mk('div', 'aiHistoryPath', item.path || '未绑定流程'))
      const action = aiActionButton(
        item.applied ? '打开对应流程' : (item.resumable ? '恢复到当前等待点' : '不可恢复'),
        item.applied || item.resumable ? 'primary aiHistoryRestore' : 'aiHistoryRestore',
        () => restoreAiDraft(item.draft_id),
      )
      action.disabled = !(item.applied || item.resumable)
      row.append(action)
      list.append(row)
    }
    bubble.append(list)
    card.append(bubble)
    el.aiChatLog.replaceChildren(card)
    aiSetNote('恢复只读取本地 checkpoint，不会调用模型或打开页面。')
  } catch (error) {
    aiSetNote(`${error?.code || 'AI_ERROR'}: ${error?.message || error}`, 'error')
  }
}

async function restoreAiDraft(draftId) {
  aiSetNote('正在恢复草稿…')
  try {
    const res = await ppx.call('rpa.aiDraftRestore', { draft_id: draftId })
    if (!res || !res.ok) {
      aiSetNote(`${res?.code || 'AI_ERROR'}: ${res?.error || '恢复草稿失败'}`, 'error')
      return
    }
    if (res.path && res.path !== currentPath) {
      await openFlow(res.path)
      if (currentPath !== res.path) throw new Error('草稿所属流程打开失败')
    }
    if (res.applied) {
      aiSetNote('这份草稿已应用，已打开对应流程。', 'ok')
      showToast('草稿已应用，已打开对应流程')
      return
    }
    if (!res.resumable) {
      aiSetNote(`草稿停在 ${res.stop_code || '非等待状态'}，不能从这里继续。`, 'warn')
      return
    }
    resetAiChat()
    AI_DRAFT.id = res.draft_id
    AI_DRAFT.path = res.path || currentPath || ''
    AI_DRAFT.review = res.review || null
    if (res.authorization) {
      AI_DRAFT.awaitingProbe = true
      renderAiProbeAuthorization(res.authorization)
    } else if (res.clarification) {
      AI_DRAFT.awaitingClarify = true
      renderAiClarification(res.clarification)
    } else if (res.review) {
      renderAiReview(res.review)
    } else {
      throw new Error('草稿等待点缺少可恢复的界面数据')
    }
    aiSetNote(`已恢复到「${AI_HISTORY_STATUS[res.status] || res.status}」。`, 'ok')
  } catch (error) {
    aiSetNote(`${error?.code || 'AI_ERROR'}: ${error?.message || error}`, 'error')
  }
}

async function openAiDraftPanel() {
  if (!currentPath) {
    aiSetNote('请先打开一个流程，再生成草稿。', 'error')
  }
  if (el.aiDraftPanel) el.aiDraftPanel.hidden = false
  // 与首页 AI 配置共用同一份 Provider 注册表，避免这边仍只有 Kimi/DeepSeek。
  try {
    const res = await ppx.call('rpa.aiConfigGet', {})
    if (res?.ok && el.aiDraftProvider) {
      const selected = el.aiDraftProvider.value || 'deepseek'
      el.aiDraftProvider.replaceChildren()
      for (const item of res.providers || []) {
        const option = mk('option', '', item.label)
        option.value = item.id
        el.aiDraftProvider.append(option)
      }
      const ids = (res.providers || []).map((item) => item.id)
      el.aiDraftProvider.value = ids.includes(selected) ? selected : (ids[0] || 'deepseek')
    }
  } catch {
    // 配置读取失败不挡对话：发送时仍会返回明确的 missing_credentials/config_invalid。
  }
}

function closeAiDraftPanel() {
  if (el.aiDraftPanel) el.aiDraftPanel.hidden = true
}

function appendUserMessage(text) {
  if (!el.aiChatLog) return
  const row = mk('div', 'aiChatMsg user')
  const bubble = mk('div', 'aiChatBubble')
  aiFillText(bubble, text)
  row.append(bubble)
  el.aiChatLog.append(row)
  row.scrollIntoView({ block: 'nearest' })
}

// 与真实聊天一致：同一个输入框，首轮是目标、后续是补充/回答；空输入不发请求。
// 也接受表单批量提交的回答文本（overrideText），此时不动输入框。
async function sendAiChat(overrideText = null) {
  // 点击监听器会把 event 传进来：只有字符串才算覆盖文本（表单批量提交）。
  const source = typeof overrideText === 'string' ? overrideText : (el.aiDraftMessage?.value || '')
  const text = String(source).trim()
  if (!text) {
    aiSetNote(AI_DRAFT.id ? '先输入补充或回答。' : '先用一句话描述要做的流程。', 'error')
    return
  }
  if (AI_DRAFT.awaitingAction) {
    aiSetNote('请先授权或拒绝当前风险动作，再继续对话。', 'warn')
    return
  }
  if (AI_DRAFT.awaitingProbe) {
    aiSetNote('请先按当前卡片授权探页，或取消这次探页。', 'warn')
    return
  }
  if (!currentPath) {
    aiSetNote('请先打开一个流程，再开始对话。', 'error')
    return
  }
  const isFirst = !AI_DRAFT.id
  const answeringClarify = AI_DRAFT.awaitingClarify
  if (isFirst) {
    AI_DRAFT.path = currentPath
    AI_DRAFT.review = null
  }
  appendUserMessage(text)
  el.aiDraftMessage.value = ''
  aiSetNote(
    answeringClarify
      ? '正在提交回答并恢复当前等待点…'
      : (isFirst ? '正在流式生成草稿…' : '正在根据补充重新生成…'),
  )
  if (el.aiDraftSend) el.aiDraftSend.disabled = true
  try {
    const provider = el.aiDraftProvider?.value || 'deepseek'
    const started = answeringClarify
      ? await ppx.call('rpa.aiDraftRespond', {
        draft_id: AI_DRAFT.id,
        path: AI_DRAFT.path || currentPath,
        message: text,
      })
      : await ppx.call('rpa.aiDraftStart', {
        path: currentPath,
        message: text,
        provider,
        config_path: '',
        draft_id: AI_DRAFT.id || '',
      })
    if (!started || !started.ok) {
      aiSetNote(`${started?.code || 'AI_ERROR'}: ${started?.error || '生成失败'}`, 'error')
      return
    }
    AI_DRAFT.id = started.draft_id
    AI_DRAFT.awaitingClarify = false
    beginAiStreaming()
    AI_STREAM.turnId = started.turn_id
    AI_STREAM.offset = 0
    AI_STREAM.done = false
    await pumpAiStream()
  } catch (error) {
    aiSetNote(`${error?.code || 'AI_ERROR'}: ${error?.message || error}`, 'error')
  } finally {
    if (el.aiDraftSend) el.aiDraftSend.disabled = false
  }
}

async function revalidateAiDraft() {
  if (!AI_DRAFT.id) return
  beginAiPending('正在本地重校验（不调用模型）…')
  aiSetNote('正在本地重校验（不调用模型）…')
  try {
    const res = await ppx.call('rpa.aiDraftRevalidate', {
      draft_id: AI_DRAFT.id,
      path: AI_DRAFT.path,
    })
    if (!res || !res.ok) {
      aiSetNote(`${res?.code || 'AI_ERROR'}: ${res?.error || '重校验失败'}`, 'error')
      return
    }
    AI_DRAFT.candidates = {}
    AI_DRAFT.review = res.review
    renderAiReview(res.review)
    const cleared = res.cleared || []
    aiSetNote(
      cleared.length
        ? `已清除 ${cleared.length} 个待捕获项 · ${res.review.status === 'ready' ? '可以应用了' : '仍有未决项'}`
        : '没有可清除的捕获项：请先按未决项的中文名捕获元素',
      cleared.length && res.review.status === 'ready' ? 'ok' : 'warn',
    )
  } catch (error) {
    aiSetNote(`${error?.code || 'AI_ERROR'}: ${error?.message || error}`, 'error')
  } finally {
    endAiPending()
  }
}

async function applyAiDraft() {
  if (!AI_DRAFT.id || !AI_DRAFT.review || AI_DRAFT.review.status !== 'ready') return
  if (!window.confirm('把审阅通过的草稿应用到当前流程？原流程会被替换。')) return
  try {
    const res = await ppx.call('rpa.aiDraftApply', {
      draft_id: AI_DRAFT.id,
      path: currentPath,
    })
    if (!res || !res.ok) {
      aiSetNote(`${res?.code || 'AI_ERROR'}: ${res?.error || '应用失败'}`, 'error')
      return
    }
    await openFlow(currentPath)
    aiSetNote('已原子保存并重新打开流程。', 'ok')
    closeAiDraftPanel()
    // 应用成功后开启新一轮对话，避免下一句目标落到「已应用」的旧草稿上。
    resetAiChat()
  } catch (error) {
    aiSetNote(`${error?.code || 'AI_ERROR'}: ${error?.message || error}`, 'error')
  }
}

/* ---- 流程与编译 -------------------------------------------------------- */

async function openFlow(path) {
  const t0 = performance.now()
  try {
    const flow = await ppx.call('rpa.openFlow', { path })
    currentPath = path
    globalsSaved = flow.inputs || {}
    globalsRows = globalsFromInputs(globalsSaved)
    globalsDirty = false
    globalsError = ''
    renderGlobals()
    cards = flow.cards
    breakpoints.clear()
    collapsedFlowNodes.clear()
    RUN.pausedAtNode = null
    selected = null
    fields = []
    groups = []
    outputs = []
    // 换流程 = 换了一整套节点：上一份浮层内容一个字段都不再适用。
    // 后面落到第一张可编辑卡片时会重新打开。
    closeNodeFloat()
    formError = null
    renderForm()
    el.detail.textContent = ''
    setRpcMs(0)
    el.title.replaceChildren(
      mk('span', null, flow.name),
      // 可见只留「路径 · 行数」；sha 和耗时是排查用的，放 tooltip，不占标题的横向预算
      mk('small', null, `${path} · ${flow.cards.length} 行`),
    )
    // 搜索/筛选/全部折叠挪到标题下面那条工具条：它们都是「对这一叠卡片做点什么」，
    // 和「这个流程叫什么」不是一类信息。换流程时搜索词跟着清空（旧关键词对新流程无意义）。
    nodeQuery = ''
    nodeFilter = ''
    if (el.nodeSearch) el.nodeSearch.value = ''
    if (el.cardTools) {
      el.cardTools.hidden = false
      if (!el.cardTools.querySelector('.flowFoldAll')) {
        el.cardTools.append(flowFoldAllButton())
      }
    }
    el.title.title =
      `${path} · ${flow.cards.length} 行 · sha ${flow.sha} · ${(performance.now() - t0).toFixed(1)} ms`
    renderCards()
    el.run.disabled = RUN.running || !currentPath
    // 打开即刷新元素资产：摊开「AI 生成的占位元素」并给出捕获入口
    await refreshElements()
    // 打开流程后只预选第一张可编辑卡片，默认不主动弹出编辑框（双击再展示）。
    // ★ 但**不能抢用户已经做的事**：上面 await refreshElements() 要跑一趟 RPC（约 1s），
    //   这期间用户可能已经点了别的指令、甚至打开了它的编辑窗。这时再自动选中第一张，
    //   选中态被顶掉、编辑窗也被切到第一条指令——所以「没人动过」才预选。
    const untouched = !selected && el.float && el.float.hidden !== false
    const firstEditable = cards.find((card) => card.kind !== 'group' && card.id)
    if (firstEditable && untouched) await selectCard(firstEditable)
    return flow
  } catch (error) {
    const failure = {
      code: error?.code || 'INTERNAL_ERROR',
      message: String(error?.message || error),
    }
    el.title.replaceChildren(mk('span', null, `打开失败：${path}`))
    const reason = mk('div', 'card group', `${failure.code}: ${failure.message}`)
    reason.style.whiteSpace = 'pre-wrap'
    el.cards.replaceChildren(reason)
    // 不能只把原因写在界面上：会话侧（Agent）在等 open-failed 事件。
    // 吞掉异常它只能拿到一句「窗口内打开失败」，拿不到 BAD_PATH 和修法。
    return { ok: false, error: failure }
  }
}

/** 卡片错误态的**唯一定义点**：错误列表 → 节点集合 → 画布。
 *
 *  没有 nodeId 的错误（能力未授予、模型层校验失败）进不了这张表，它们没有卡片可挂，
 *  只能留在浮层列表里当文本——这不是漏了，是「定位不到就别硬挂一张卡」。
 */
function applyCompileErrors(errors) {
  compileErrors = new Map(
    (errors || []).filter((e) => e && e.nodeId).map((e) => [e.nodeId, e.message || '']),
  )
  renderCards()
}

/** 从错误条目跳到出错的那张卡：选中它，并把它滚进视野。
 *
 *  选中走 selectCard（不是直接改 selected）——参数面板要跟着换，否则用户看到的是
 *  上一张卡的参数，会以为错误不在这。滚动的 scrollIntoView 可能不存在（DOM shim），
 *  所以按能力调用，别让一个纯视觉动作把整条链路打断。
 */
async function jumpToErrorNode(nodeId) {
  const card = cards.find((c) => c.id === nodeId)
  if (!card) return
  await selectCard(card)
  const row = el.cards.querySelector(`[data-node-id="${CSS.escape(nodeId)}"]`)
  if (row && typeof row.scrollIntoView === 'function') row.scrollIntoView({ block: 'nearest' })
}

function renderCompile(result) {
  el.compileOut.replaceChildren()
  if (!result) return
  // 回显住在浮层里，浮层关着时它谁也看不见 ⇒ 同时写一句到状态栏。
  // 编译是顶栏按钮触发的，结果落在顶栏附近才对得上「我刚才点了什么」。
  const ms = result.ms != null ? ` · ${result.ms} ms` : ''
  const errors = Array.isArray(result.errors) ? result.errors : []
  applyCompileErrors(errors)
  const first = String(result.error || '').split('\n')[0]
  setStatus(
    result.ok ? `编译通过${ms}` : `编译失败${ms}：${first}`,
    result.ok ? '' : result.error,
  )
  if (result.ok) {
    el.compileOut.append(mk('div', 'ok', `编译通过 · ${result.ms ?? ''} ${result.ms != null ? 'ms' : ''}`.trim()))
    const caps = (result.capabilities || []).join(', ') || '（无）'
    el.compileOut.append(
      mk('pre', null, `workflow  ${result.workflowId}\ndigest    ${result.digest}\ncaps      ${caps}`),
    )
    return
  }
  const count = errors.length ? `${errors.length} 处` : '1 处'
  el.compileOut.append(
    mk('div', 'bad', `编译失败 · ${count} ${result.ms != null ? '· ' + result.ms + ' ms' : ''}`.trim()),
  )
  for (const err of errors) {
    // 「能点」的唯一依据是画布上真有这张卡（错误可能是上一次编译留下的，节点已删）。
    const located = Boolean(err.nodeId) && cards.some((c) => c.id === err.nodeId)
    const row = mk(located ? 'button' : 'div', 'cerr' + (located ? ' located' : ''))
    if (located) {
      row.type = 'button'
      row.title = `跳到卡片 ${err.nodeId}`
      row.addEventListener('click', () => jumpToErrorNode(err.nodeId))
    }
    if (err.nodeId) row.append(mk('span', 'cnode', err.nodeId))
    row.append(mk('span', 'cmsg', err.message || first))
    el.compileOut.append(row)
  }
  // 整段原文留着：贴给 AI 或提 issue 时要有完整上下文，但默认折叠，别让浮层被英文撑爆。
  const raw = mk('details', 'raw')
  raw.append(mk('summary', null, '完整错误文本'), mk('pre', null, result.error))
  el.compileOut.append(raw)
}

/* ---- 元素资产（捕获入库 + 待补元素） --------------------------------------
 * 交互口径（2026-11-12 改版，替换 M66 的六态状态条）：
 * 1. 面板里只有**一个按钮**「捕获元素」：点一下就抓，不预填名字、不选网页/桌面，
 *    也不提供手写选择器入库——那三件事要么系统能推断，要么本来就该抓。
 * 2. 面板里**不显示任何提示**：检环境 / 没连上 / 这次没成 / 删不掉，全部落在桌面
 *    浮窗里（后端 startCapture 先亮浮窗再查环境，见 api.py 的 _show_blocked / _notify）。
 * 3. 抓完**不直接入库**：弹编辑框确认名字（允许中文），点保存才写 elements/<name>.json。
 * 4. 资产行的「详情」打开**同一个**编辑框，对已保存元素改名。
 */

// 用户可见文案的唯一来源。静态判据扫这张表的值：出现实现名词即判红。
// 动态内容一律用 {name} / {step} / {reason} 占位，避免把拼接藏进源码绕过判据。
const ELEM_TEXT = {
  capture: '捕获元素',
  captureSimilar: '捕获相似元素',
  groupBadge: '相似组',
  groupHint: '相似元素组 · 命中 {count} 个',
  missingHead: '待补元素',
  fill: '补一下',
  none: '这个流程还没有元素',
  detail: '详情',
  verify: '校验',
  verifyRunning: '校验中…',
  verifyHit: '校验命中 {count} 个',
  verifyNone: '这次没命中',
  verifyNoTree: '没命中：该窗口没有无障碍树，退出应用重开后再试',
  verifyError: '没校验成：{reason}',
  remove: '删除',
  confirmTitle: '元素编辑器',
  detailTitle: '元素属性',
  nameLabel: '资产名称',
  namePlaceholder: '起个名字，可以用中文',
  save: '保存',
  cancel: '取消',
  close: '关闭',
  nameEmpty: '名字不能为空',
  saveFailed: '没保存上：{reason}',
  detailFailed: '打不开这个元素：{reason}',
  missingMeta: '第 {step} 步 · {where}',
  kindBrowser: '网页',
  kindDesktop: '桌面',
  wherePage: '网页',
  whereApp: '桌面软件',
  matches: '捕获时命中 {count} 个',
  refStep: '第 {step} 步正在用它',
  refDetail: '第 {step} 步 · {param} → {name}',
  refNone: '还没有流程引用它，保存后只是一条库存',
  capturedAt: '捕获时间 {time}',
  stepFallback: '这一步',
  loadFailed: '元素没加载出来：{reason}',
  deleteBlockedTitle: '这个元素删不掉',
  deleteBlockedHint: '流程里还有 {count} 处引用：',
  deleteBlockedRef: '第 {step} 步 · {param} → {name}（点这里去处理）',
  deleteBlockedNote: '点引用跳到节点，解除引用并保存后再删',
  deleteCheckFailed: '没查到引用情况：{reason}',
  deleteFailed: '没删掉：{reason}',
  deleteFailedHint: '删除没成功，元素还在清单里',
  // M93：影刀式分组树 / 右键管理
  ungrouped: '未分组',
  groupNew: '新建分组',
  groupRename: '重命名分组',
  groupDelete: '删除分组',
  groupNameEmpty: '给分组起个名字',
  groupNameTaken: '已经有同名分组了',
  moveTo: '移动到分组',
  copy: '复制一份',
  findRefs: '查找引用',
  selCount: '已选 {count} 项',
  batchMove: '批量移动',
  batchVerify: '批量校验',
  batchDelete: '批量删除',
  clearSel: '取消选择',
  onlyUnused: '只看未使用',
  unusedNone: '没有未使用的元素',
  menuNewHere: '在这里新建元素',
  menuFold: '折叠 / 展开',
  dragHint: '拖到分组上可以移动',
  movedInto: '已把 {count} 项移到「{name}」',
  groupNameMissing: '没有这个分组：{name}',
  refsTitle: '引用了「{name}」的位置',
  refsZero: '没有流程引用它',
  copiedAs: '已复制为「{name}」',
  // M102 S2：右栏详情
  detailPick: '点左边一行，这里显示它的截图和完整定位',
  shotNone: '这个元素还没有截图',
  detailKind: '类型',
  detailWhere: '所属',
  detailGroup: '分组',
  detailSelector: '定位',
  detailRefs: '引用',
  detailCaptured: '捕获时间',
  detailNoRefs: '还没被流程引用',
  // 读不出来的资产：清单里必须与正常资产不同形（影刀对不兼容选择器至少 CanEdit=false）。
  brokenMeta: '资产文件读不出来',
  // M112：右栏的显式退出口。详情不再是「接管整栏」，随时能回列表。
  detailBack: '返回列表',
}

function elemText(key, vars = {}) {
  return (ELEM_TEXT[key] || key).replace(/\{(\w+)\}/g, (_, k) => String(vars[k] ?? ''))
}

let pickMissing = []
let pickElements = []
let pickGroups = [] // M93：element_groups.json 的分组树（含 elementCount/collapsed）
let pickUnused = [] // M93：引用计数为 0 的资产名
let elemFilterText = '' // 只影响显示，不动资产与引用
let elemOnlyUnused = false // M93：「只看未使用」筛选开关
let elemSelected = new Set() // M93：多选资产名（批量操作）
// M102 S2：右栏正在看的资产名 + 缩略图缓存（按「名字|screenshot 路径」做键，
// 重捕或改名后自动失效，不用手动清）。图按需拉，不进 listElements 的批量响应。
let elemActive = null
const elemShotCache = new Map()
const elemThumbNodes = new Map()
let libMenu = null // M93：当前右键菜单节点（点别处收起）
let captureSession = null // { id, name, nodeId } —— 捕获期唯一的状态
let captureTimer = null
// 'pending' | 'editing'：桌面编辑框开着时 Esc 归它自己（IDCANCEL → discarded），
// 网页端不能顺手把整次会话取消掉。
let capturePhase = null
let dialogMode = null // 'capture' | 'detail' | 'blocked'
// 校验进行中：按钮禁用 + 结果不得被「已修改」覆盖
let validateBusy = false
// F10 全局校验热键：后端长轮询（rpa.awaitVerifyHotkey）等按键，不用 setInterval ——
// PPX 窗口被浏览器盖住时 Chromium 会把定时器降频，按 F10 就表现为「没反应」。
let verifyHotkeyArmed = false
let verifyHotkeyRun = 0 // 世代号：关窗/重开时把旧的长轮询循环作废
let verifyHotkeyLast = 0
let verifyHotkeyTimer = null // 老后端（没有 await 接口）时的兜底定时器
let lastHotkeyFireAt = 0 // 系统热键与窗口键盘可能同一次按两遍，去重
let dialogSave = null
let dialogDiscard = null
let dialogSaveContinue = null // 保存后不关框，直接起下一次捕获
let dialogRecapture = null
let dialogSimilar = null
let dialogLevels = null // 网页层级编辑的工作副本（勾选/属性改动只动它）
let dialogNodes = null // 桌面层级/属性编辑的工作副本
let dialogEditorKind = null // 'web' | 'desktop' | null
// 捕获结束时 captureSession 已被 endCapture() 清掉，编辑框要自己留住 id，
// 否则重组/校验都拿不到会话（桌面会丢 candidates、覆盖同名会误报重名）。
let dialogCaptureId = null
let dialogSelectedLevel = -1

function stepOf(nodeId) {
  const card = cards.find((c) => c.id === nodeId)
  return card && card.no != null ? String(card.no) : ELEM_TEXT.stepFallback
}

function whereOf(m) {
  const cmd = String(m.command || '')
  if (cmd.startsWith('browser.')) return elemText('wherePage')
  if (cmd.startsWith('desktop.')) return elemText('whereApp')
  return m.decision && m.decision.target === 'browser' ? elemText('wherePage') : elemText('whereApp')
}

function kindLabel(kind) {
  if (kind === 'browser') return elemText('kindBrowser')
  if (kind === 'desktop') return elemText('kindDesktop')
  return ''
}

async function refreshElements() {
  if (!currentPath) {
    el.elemBody.replaceChildren(mk('div', 'hint', elemText('none')))
    el.elemCount.textContent = ''
    return
  }
  try {
    const [miss, list, groups, unused] = await Promise.all([
      ppx.call('rpa.missingElements', { path: currentPath }),
      ppx.call('rpa.listElements', { path: currentPath }),
      ppx.call('rpa.listElementGroups', { path: currentPath }),
      ppx.call('rpa.findUnusedElements', { path: currentPath }),
    ])
    pickMissing = miss.missing || []
    pickElements = list.elements || []
    // M93：分组/未使用是锦上添花，RPC 缺席（旧宿主）时按空处理，别拖垮清单。
    pickGroups = groups?.groups || []
    pickUnused = unused?.elements || []
    missingNodeIds = new Set(pickMissing.map((m) => m.nodeId).filter(Boolean))
    renderCards()
    renderElementsPanel()
  } catch (error) {
    el.elemBody.replaceChildren(
      mk('div', 'hint', elemText('loadFailed', { reason: `${error.code}: ${error.message}` })),
    )
  }
}

function bindElementTools() {
  el.elemCapture?.addEventListener('click', () => startCapture(null))
  el.elemCaptureImage?.addEventListener('click', () => startCapture(null, true))
  el.elemSearch?.addEventListener('input', () => {
    elemFilterText = String(el.elemSearch.value || '')
    renderElementsPanel()
  })
  el.elemVerifyAll?.addEventListener('click', () => verifyAllAssets())
  el.dialogSave?.addEventListener('click', () => confirmElemDialog())
  el.dialogSaveContinue?.addEventListener('click', () => confirmElemDialog(true))
  el.dialogValidate?.addEventListener('click', () => validateElemDialog())
  el.dialogRecapture?.addEventListener('click', async () => {
    const run = dialogRecapture
    const carry = dialogEditSnapshot()
    closeElemDialog()
    if (run) await run(carry)
  })
  el.dialogSimilar?.addEventListener('click', async () => {
    const run = dialogSimilar
    const carry = dialogEditSnapshot()
    closeElemDialog()
    if (run) await run(carry)
  })
  el.dialogCancel?.addEventListener('click', () => cancelElemDialog())
  el.dialogClose?.addEventListener('click', () => cancelElemDialog())
  el.dialogName?.addEventListener('keydown', (event) => {
    // 中文输入法里回车是「上屏」，不是「保存」：isComposing 为真时绝不抢。
    if (event.key === 'Enter' && !event.isComposing) {
      event.preventDefault()
      confirmElemDialog()
    }
  })
}

/* ---- 捕获：一个按钮 → 浮窗负责全部提示 → 抓完弹编辑框 -------------------- */

async function startCapture(name, image = false, groupFrom = null, carry = null, replace = null) {
  if (!currentPath) return
  let res
  try {
    res = await ppx.call('rpa.startCapture', {
      path: currentPath,
      name: name || null,
      image,
      group_from: groupFrom || null,
      carry: carry || null,
      replace: replace || null,
    })
  } catch (error) {
    // 起捕获失败的原因已经写在桌面浮窗里（后端 _show_blocked），这里不再显示提示。
    return
  }
  if (!res.ok) return // 被挡住 / 起不来：同样只在浮窗里说
  captureSession = {
    id: res.captureId, name: res.name || null, nodeId: res.nodeId || null,
    groupFrom: groupFrom || null,
  }
  capturePhase = 'pending'
  pollCapture()
}

// 主窗的最小化 / 还原由后端同进程的 pywebview 窗口做（最小化后 JS 定时器可能被节流，
// 不能把「还原」押在前端）。这里的 restoreWindow 只是兜底：后端异常没还原时也能拉回来。
// ★ 不走 ppx 的 window.restore：pywebview 的 restore() 无论主窗当前是不是最大化都会
// 设成 Normal —— 详情编辑根本没最小化过主窗，关详情时只要调它，最大化就被取消了。
// 后端 rpa.restoreWindow 只在主窗真被最小化（IsIconic）时才动手，否则 no-op。
async function restoreApp() {
  try { await ppx.call('rpa.restoreWindow') } catch { /* 环境不支持就保持原样 */ }
}

function endCapture() {
  captureSession = null
  capturePhase = null
  if (captureTimer) clearTimeout(captureTimer)
  captureTimer = null
}

// 捕获期 Esc 的网页端一路（另一路是桌面浮窗的全局键状态轮询，两条都幂等）。
// 只在 pending 发：editing 时桌面编辑框自己有 Esc（取消这次入库），别抢。
async function cancelCaptureByEsc() {
  const session = captureSession
  if (!session) return
  endCapture()
  try {
    await ppx.call('rpa.cancelCapture', { path: currentPath, capture_id: session.id })
  } catch { /* 后端已经收场也一样 */ }
  await restoreApp()
}

async function pollCapture() {
  if (captureTimer) clearTimeout(captureTimer)
  const tick = async () => {
    const session = captureSession
    if (!session) return
    let res
    try {
      res = await ppx.call('rpa.capturePoll', { path: currentPath, capture_id: session.id })
    } catch (error) {
      await restoreApp()
      endCapture()
      return
    }
    if (!res.ok) {
      await restoreApp()
      endCapture()
      return
    }
    capturePhase = res.state === 'editing' ? 'editing' : 'pending'
    if (res.state === 'similar') {
      // 编辑框里的「捕获相似元素」：首样本还在会话里，起第二样本做二样本成组；
      // 首个编辑框里改过的名字/定位快照（edited）随第二样本带过去（影刀同口径）。
      const groupFrom = session.id
      const carry = res.edited || null
      await restoreApp()
      endCapture()
      await startCapture(null, false, groupFrom, carry)
      return
    }
    if (res.state === 'recapture') {
      // 编辑框里的「重新捕获(F4)」：带当前编辑快照重起一次捕获，不新建空上下文。
      const carry = res.edited || null
      await restoreApp()
      endCapture()
      try {
        const next = await ppx.call('rpa.recaptureElement', {
          path: currentPath, capture_id: session.id, carry,
        })
        if (next && next.ok) {
          captureSession = {
            id: next.captureId, name: next.name || null, nodeId: next.nodeId || null,
            groupFrom: null,
          }
          capturePhase = 'pending'
          pollCapture()
        }
      } catch { /* 起不来时后端浮窗已经说了原因 */ }
      return
    }
    if (res.state === 'ready') {
      // 非 Windows 兜底：确认框开在页面里（win32 上确认框由 capture_kit 开在桌面，
      // 状态机会走 editing → committed/discarded，这条路不会到）。
      await restoreApp()
      endCapture()
      openCaptureDialog(session.id, res.preview || {})
      return
    }
    if (res.state === 'committed') {
      // 桌面的原生编辑框已完成入库（或详情改名）：刷新资产列表即可。
      // 「保存并继续(F2)」带 continue：接着起下一次捕获（影刀 isContinue 同口径）。
      const keepGoing = Boolean(res.continue)
      const warning = res.warning || ''
      await restoreApp()
      endCapture()
      await refreshElements()
      completeAiCapture(res.name || '')
      if (warning) showToast(warning, 6000)
      if (keepGoing) await startCapture(null)
      return
    }
    // 相似成组失败：后端已把首样本编辑框重新弹出（原因写在框内结果条），
    // 这里切回轮询首样本会话——用户可就地改选择器或再点一次「捕获相似元素」。
    // 首样本 id 就是这次失败会话的 groupFrom。
    if (res.state === 'failed' && res.groupReopened && session.groupFrom) {
      await restoreApp()
      captureSession = {
        id: session.groupFrom, name: session.name, nodeId: session.nodeId,
        groupFrom: null,
      }
      capturePhase = 'editing'
      captureTimer = setTimeout(tick, 800)
      return
    }
    // 非 Windows：后端没原生框可重开，用页面编辑框承接首样本并框内显示原因。
    if (res.state === 'failed' && res.groupReopen) {
      await restoreApp()
      endCapture()
      await openCaptureDialog(
        res.groupReopen.captureId, res.groupReopen.preview || {}, res.groupReopen.reason,
      )
      return
    }
    // 终态：取消 / 放弃 / 离线 / 失败 / 被挡下。原因都不在面板里说，浮窗已经说过。
    if (['cancelled', 'discarded', 'offline', 'failed', 'blocked'].includes(res.state)) {
      await restoreApp()
      endCapture()
      return
    }
    // 'pending' / 'editing'（桌面编辑框开着）都继续等。
    captureTimer = setTimeout(tick, 1000)
  }
  captureTimer = setTimeout(tick, 800)
}

/* ---- 编辑框（抓完确认 + 详情改名共用同一个） ------------------------------ */

function setDialogNote(text, tone = '') {
  if (!el.dialogNote) return
  // 兼容老调用方传的 true（= 错误）；新代码用 'ok' / 'warn' / 'error' 三态
  const kind = tone === true ? 'error' : (tone || '')
  el.dialogNote.textContent = text || ''
  el.dialogNote.classList.remove('error', 'ok', 'warn')
  if (text && kind) el.dialogNote.classList.add(kind)
}

let toastTimer = null

/** 屏幕中间提示条：``holdMs>0`` 时自动收起（保存后的非阻断提醒用），默认常驻到显式 hideToast。 */
function showToast(text, holdMs = 0) {
  if (!el.toast) return
  if (toastTimer) {
    clearTimeout(toastTimer)
    toastTimer = null
  }
  el.toast.textContent = text || ''
  el.toast.hidden = false
  if (holdMs > 0) {
    toastTimer = setTimeout(() => {
      toastTimer = null
      hideToast()
    }, holdMs)
  }
}

function hideToast() {
  if (toastTimer) {
    clearTimeout(toastTimer)
    toastTimer = null
  }
  if (el.toast) el.toast.hidden = true
}

function showDialogShot(shot) {
  if (!el.dialogShot || !el.dialogShotImg) return
  const url = shot && shot.dataUrl
  if (!url) {
    // 只藏不置空 src：img[src=""] 在部分浏览器会去请求当前页地址
    el.dialogShot.hidden = true
    return
  }
  el.dialogShotImg.src = url
  el.dialogShot.hidden = false
}

/** 选择器一改，上一轮校验结论就过期了——旧的截图也不能留着。 */
function invalidateDialogCheck() {
  if (validateBusy) return
  const note = el.dialogNote
  if (!note?.classList.contains('ok') && !note?.classList.contains('warn')) return
  setDialogNote('已修改，点「校验元素」重新检查', '')
  showDialogShot(null)
}

/* ---- 影刀式编辑区 -------------------------------------------------------
 * 层级/属性/定位三者共用后端给的一份模型；前端只改工作副本。网页勾层级让后端
 * rpa.elementCompose(levels) 重组 css；桌面勾层级/属性让它 compose(nodes) 重组
 * selector 字典（含命中候选）。重组侧唯一权威在内核，前端不拼字符串。
 * 没有层级模型时退回单一定位文本框——旧资产走这条。
 */

function elemLevelLabel(level) {
  const bits = [String(level.tag || '*')]
  if (level.id && level.id.value) bits.push(`id="${level.id.value}"`)
  const classes = (level.classes || []).map((c) => c.value).filter(Boolean).join(' ')
  if (classes) bits.push(`class="${classes}"`)
  if (level.nth && level.nth.value) bits.push(`index="${level.nth.value}"`)
  return `<${bits.join(' ')}>`
}

function renderElemEditor(model) {
  dialogLevels = null
  dialogNodes = null
  dialogEditorKind = null
  dialogSelectedLevel = -1
  if (!el.dialogEditor) return
  const levels = model && Array.isArray(model.levels) && model.levels.length ? model.levels : null
  const nodes = model && Array.isArray(model.nodes) && model.nodes.length ? model.nodes : null
  if (!model || (!levels && !nodes && model.selector == null)) {
    el.dialogEditor.hidden = true
    if (el.dialogPreviewField) el.dialogPreviewField.hidden = true
    return
  }
  el.dialogEditor.hidden = false
  if (levels || nodes) {
    if (levels) {
      dialogEditorKind = 'web'
      dialogLevels = levels.map((lv) => JSON.parse(JSON.stringify(lv)))
      dialogSelectedLevel = levels.length - 1
    } else {
      dialogEditorKind = 'desktop'
      dialogNodes = nodes.map((n) => JSON.parse(JSON.stringify(n)))
      dialogSelectedLevel = nodes.length - 1
    }
    if (el.dialogTreePane) el.dialogTreePane.hidden = false
    if (el.dialogAttrPane) el.dialogAttrPane.hidden = false
    if (el.dialogSimplePane) el.dialogSimplePane.hidden = true
    if (el.dialogPreviewField) el.dialogPreviewField.hidden = false
    if (el.dialogPreview) {
      el.dialogPreview.value = String(model.selector || '')
      el.dialogPreview.title = String(model.selector || '')
    }
    if (dialogEditorKind === 'web') {
      renderElemLevels()
      renderElemAttrs()
    } else {
      renderDesktopLevels()
      renderDesktopAttrs()
    }
  } else {
    if (el.dialogTreePane) el.dialogTreePane.hidden = true
    if (el.dialogAttrPane) el.dialogAttrPane.hidden = true
    if (el.dialogSimplePane) el.dialogSimplePane.hidden = false
    if (el.dialogPreviewField) el.dialogPreviewField.hidden = true
    if (el.dialogSelector) el.dialogSelector.value = String(model.selector || '')
  }
}

// 层级勾选口径：目标级（链尾）永远参与；与内核 selector_tree 的同名纯函数一致。
function levelIncludedAfterToggle(count, index, wanted) {
  return count > 0 && index === count - 1 ? true : Boolean(wanted)
}

// 层级勾选是唯一的参与门禁（M109）：属性勾选只决定「这层用哪些字段」，
// 绝不把已取消的层拉回来——否则用户取消层级后选择器里又冒出这一层。
// 层没勾上时属性区整片只读，属性值保留，重新勾上这层即可继续编辑。

function renderElemLevels() {
  if (!el.dialogLevels || !dialogLevels) return
  const container = el.dialogLevels
  // replaceChildren 会把滚动容器的 scrollTop 夹回 0：多层级链里点一行看属性，
  // 视图就跳回顶部，用户以为「没法滚动查看」。重绘前后自己守住滚动位置。
  const keepTop = container.scrollTop
  container.replaceChildren(...dialogLevels.map((level, index) => {
    const row = mk('div', `elemLevel${index === dialogSelectedLevel ? ' selected' : ''}`)
    const box = mk('input')
    box.type = 'checkbox'
    box.checked = Boolean(level.included)
    box.addEventListener('change', () => {
      // 目标级必须参与定位：点掉弹回，但方框保持可点（点行文字只选中看属性）
      level.included = levelIncludedAfterToggle(dialogLevels.length, index, box.checked)
      box.checked = level.included
      // 属性区的可编辑态跟着这层走：取消勾选后整片只读，属性值本身保留。
      if (index === dialogSelectedLevel) renderElemAttrs()
      refreshElemCompose()
    })
    row.append(box, mk('span', '', elemLevelLabel(level)))
    row.addEventListener('click', (event) => {
      if (event && event.target === box) return
      dialogSelectedLevel = index
      // 只挪选中态，不重建整棵树——重建会把容器滚动位置带走。
      for (let i = 0; i < container.children.length; i += 1) {
        container.children[i].classList.toggle('selected', i === index)
      }
      renderElemAttrs()
    })
    return row
  }))
  container.scrollTop = keepTop
}

function renderElemAttrs() {
  if (!el.dialogAttrs || !dialogLevels) return
  const level = dialogLevels[dialogSelectedLevel]
  if (!level) {
    el.dialogAttrs.replaceChildren()
    return
  }
  const rows = []
  // ★ 层级没勾 ⇒ 这层的属性一律不生效，整片只读（值保留，重新勾上可改）。
  const levelOn = Boolean(level.included)
  const addRow = (label, obj, withMode) => {
    const row = mk('div', 'elemAttr')
    const on = mk('input')
    on.type = 'checkbox'
    on.checked = Boolean(obj.on)
    on.disabled = !levelOn
    on.addEventListener('change', () => {
      obj.on = on.checked
      // 只改「这层用哪些字段」，不改「这层参不参与」（M109）。
      refreshElemCompose()
    })
    const value = mk('input')
    value.value = String(obj.value || '')
    value.readOnly = !levelOn
    value.addEventListener('input', () => {
      obj.value = value.value
      refreshElemCompose()
    })
    row.append(on, value)
    if (withMode) {
      const mode = mk('select')
      for (const option of ['精确', '包含']) {
        const opt = mk('option', '', option)
        opt.value = option
        mode.append(opt)
      }
      mode.value = obj.mode || '精确'
      mode.disabled = !levelOn
      mode.addEventListener('change', () => {
        obj.mode = mode.value
        refreshElemCompose()
      })
      row.append(mode)
    } else {
      row.append(mk('span', 'modalLabel', label))
    }
    rows.push(row)
  }
  addRow('id', level.id, false)
  for (const cls of level.classes || []) addRow('class', cls, true)
  if (level.nth) addRow('序号', level.nth, false)
  // 组代表路径带出来的通用属性（data-testid / role / src …）：勾选 / 运算符 / 值
  for (const attr of level.attrs || []) {
    const row = mk('div', 'elemAttr attr')
    const on = mk('input')
    on.type = 'checkbox'
    on.checked = Boolean(attr.on)
    on.disabled = !levelOn
    on.addEventListener('change', () => {
      attr.on = on.checked
      refreshElemCompose()
    })
    const name = mk('span', 'modalLabel', String(attr.name || ''))
    const op = mk('select')
    for (const [value, label] of [['=', '='], ['*=', '*='], ['exists', '存在']]) {
      const option = mk('option', '', label)
      option.value = value
      op.append(option)
    }
    const labelOf = {
      '=': '=', '*=': '*=', '*': '*=', '包含': '*=', exists: '存在', '存在': '存在',
    }
    op.value = labelOf[String(attr.op || '=')] || '='
    op.disabled = !levelOn
    op.addEventListener('change', () => {
      attr.op = ({ '=': '=', '*=': '*=', '存在': 'exists' })[op.value] || '='
      refreshElemCompose()
    })
    const value = mk('input')
    value.value = String(attr.value || '')
    value.readOnly = !levelOn
    value.addEventListener('input', () => {
      attr.value = value.value
      refreshElemCompose()
    })
    row.append(on, name, op, value)
    rows.push(row)
  }
  el.dialogAttrs.replaceChildren(...rows)
}

/** 桌面节点标签：<控件类型 "名称">，与影刀层级树同形。 */
function desktopNodeLabel(node) {
  const bits = [String(node.type || '?')]
  if (node.name) bits.push(`"${node.name}"`)
  return `<${bits.join(' ')}>`
}

function renderDesktopLevels() {
  if (!el.dialogLevels || !dialogNodes) return
  const container = el.dialogLevels
  const keepTop = container.scrollTop
  container.replaceChildren(...dialogNodes.map((node, index) => {
    const row = mk('div', `elemLevel${index === dialogSelectedLevel ? ' selected' : ''}`)
    const box = mk('input')
    box.type = 'checkbox'
    box.checked = Boolean(node.selected)
    // 窗口信息行只读；目标级恒参与（勾掉会让 locator 没有身份字段）。
    box.disabled = Boolean(node.readonly) || index === dialogNodes.length - 1
    box.addEventListener('change', () => {
      node.selected = box.checked
      // 属性区的可编辑态跟着节点走：取消勾选后整片只读，属性值保留。
      if (index === dialogSelectedLevel) renderDesktopAttrs()
      refreshElemCompose()
    })
    row.append(box, mk('span', '', desktopNodeLabel(node)))
    row.addEventListener('click', (event) => {
      if (event && event.target === box) return
      dialogSelectedLevel = index
      for (let i = 0; i < container.children.length; i += 1) {
        container.children[i].classList.toggle('selected', i === index)
      }
      renderDesktopAttrs()
    })
    return row
  }))
  container.scrollTop = keepTop
}

function renderDesktopAttrs() {
  if (!el.dialogAttrs || !dialogNodes) return
  const node = dialogNodes[dialogSelectedLevel]
  if (!node) {
    el.dialogAttrs.replaceChildren()
    return
  }
  const isTarget = dialogSelectedLevel === dialogNodes.length - 1
  // ★ 节点没勾 ⇒ 这层属性不参与定位，整片只读（值保留）。
  const nodeOn = Boolean(node.selected)
  const rows = []
  for (const attr of node.attributes || []) {
    const row = mk('div', 'elemAttr desk')
    const on = mk('input')
    on.type = 'checkbox'
    on.checked = Boolean(attr.required)
    on.disabled = Boolean(attr.readonly) || !nodeOn
    on.addEventListener('change', () => {
      attr.required = on.checked
      // 只改「这一层用哪些字段」，不改「这一层参不参与」（M109）。
      refreshElemCompose()
    })
    const label = mk('span', 'modalLabel', String(attr.label || attr.field || ''))
    const value = mk('input')
    value.value = String(attr.value || '')
    value.readOnly = Boolean(attr.readonly) || !nodeOn
    value.addEventListener('input', () => {
      attr.value = value.value
      refreshElemCompose()
    })
    const mode = mk('select')
    // 运行期 matchMode 是 locator 的单个字段，只作用于 name / automationId
    // （controlType 恒等值）⇒ 其它行给只读「精确」，不给点了不生效的假下拉。
    const canFuzzy = nodeOn && !attr.readonly && isTarget
      && (attr.field === 'name' || attr.field === 'automationId')
    for (const option of ['精确', '包含', '正则']) {
      const opt = mk('option', '', option)
      opt.value = option
      mode.append(opt)
    }
    mode.value = attr.operator || '精确'
    mode.disabled = !canFuzzy
    if (canFuzzy) {
      mode.addEventListener('change', () => {
        attr.operator = mode.value
        refreshElemCompose()
      })
    }
    row.append(on, label, mode, value)
    rows.push(row)
  }
  el.dialogAttrs.replaceChildren(...rows)
}

async function refreshElemCompose() {
  if (dialogEditorKind === 'desktop') {
    if (!dialogNodes || !el.dialogPreview) return
    try {
      const res = await ppx.call('rpa.elementCompose', {
        nodes: dialogNodes,
        path: currentPath,
        capture_id: dialogCaptureId,
      })
      if (res && res.ok && typeof res.selector === 'string') {
        el.dialogPreview.value = res.selector
        el.dialogPreview.title = res.selector
        invalidateDialogCheck()
      } else if (res && res.error) setDialogNote(res.error, true)
    } catch {
      // 桥异常时保留上一次预览，不把用户已勾的层级丢掉。
    }
    return
  }
  if (dialogEditorKind !== 'web' || !dialogLevels || !el.dialogPreview) return
  try {
    const res = await ppx.call('rpa.elementCompose', { levels: dialogLevels })
    if (res && res.ok && typeof res.selector === 'string') {
      el.dialogPreview.value = res.selector
      invalidateDialogCheck()
    } else if (res && res.error) setDialogNote(res.error, true)
  } catch {
    // 桥异常时保留上一次预览，不把用户已勾的层级丢掉。
  }
}

function elemEditorSelector() {
  if ((dialogLevels || dialogNodes) && el.dialogPreview) return el.dialogPreview.value
  return el.dialogSelector ? el.dialogSelector.value : ''
}

function elemEditorState() {
  if (dialogEditorKind === 'web' && dialogLevels) return { levels: dialogLevels }
  if (dialogEditorKind === 'desktop' && dialogNodes) return { nodes: dialogNodes }
  return null
}

/** 当前编辑框快照（名字 / 定位 / 勾选）：重捕与转相似交回捕获上下文，不丢已编辑内容。 */
function dialogEditSnapshot() {
  // 详情编辑框（元素属性）也能重捕：只带当前名字（定位由这次重捕重新抓），
  // 提交时按 replace 替换原资产，不能因为模式是 detail 就交空快照丢名字。
  if (dialogMode === 'detail') {
    return { name: String(el.dialogName?.value || '').trim(), selector: '', editState: null }
  }
  if (dialogMode !== 'capture') return null
  return {
    name: String(el.dialogName?.value || '').trim(),
    selector: elemEditorSelector(),
    editState: elemEditorState(),
  }
}

/* F10 全局校验：后端轮询系统按键，这里只等累计次数变化。
 * 用「比上次大」而不是布尔，重开会话时游标从 start 的 fired 重新对齐。 */
function hotkeyTrace(mark, extra) {
  // 诊断通道：失败绝不能影响校验
  try {
    ppx.call('rpa.logVerifyHotkey', Object.assign({ mark: String(mark) }, extra || {}))
  } catch {}
}

function setHotkeyHint(text, tone) {
  const node = el.hotkeyHint
  if (!node) return
  node.textContent = text || ''
  node.dataset.tone = tone || ''
  node.hidden = !text
}

async function armVerifyHotkey() {
  if (verifyHotkeyArmed) return
  verifyHotkeyArmed = true
  const run = ++verifyHotkeyRun
  hotkeyTrace('arm_begin', { mode: dialogMode || '' })
  let res
  try {
    res = await ppx.call('rpa.startVerifyHotkey')
  } catch (error) {
    res = { ok: false, error: error?.message || String(error) }
  }
  if (run !== verifyHotkeyRun) return
  if (!res || !res.ok) {
    verifyHotkeyArmed = false
    hotkeyTrace('arm_fail', { error: String((res && (res.error || res.code)) || 'unknown') })
    setHotkeyHint('F10 不可用', 'error')
    setStatus(`F10 热键起不来：${(res && res.error) || '后端没重启？'}（按钮仍可点）`)
    return
  }
  verifyHotkeyLast = res.fired || 0
  hotkeyTrace('arm_ok', { fired: verifyHotkeyLast, session: res.sessionId || '' })
  setHotkeyHint('F10 已就绪', 'ok')
  loopVerifyHotkey(run)
}

async function loopVerifyHotkey(run) {
  let misses = 0
  let beats = 0
  let idle = 0
  while (verifyHotkeyArmed && run === verifyHotkeyRun) {
    if (!dialogMode) break
    const startedAt = Date.now()
    let res
    try {
      res = await ppx.call('rpa.awaitVerifyHotkey', {
        since: verifyHotkeyLast, timeout_ms: 3000,
      })
      misses = 0
    } catch (error) {
      // 后端没有这个接口（没重启）/桥断了：退回定时器轮询，仍能用，只是迟钝
      if (++misses >= 2) {
        hotkeyTrace('await_missing', { error: error?.message || String(error) })
        verifyHotkeyTimer = setInterval(pollVerifyHotkey, 200)
        return
      }
      await new Promise((resolve) => setTimeout(resolve, 300))
      continue
    }
    if (!res || !res.ok) return
    beats += 1
    // 心跳 5 次记一条（约 15s）：定时器被降频时这条会明显变稀，是排障指纹
    if (beats % 5 === 1) hotkeyTrace('beat', { fired: res.fired || 0, beats })
    const changed = (res.fired || 0) > verifyHotkeyLast
    if (changed) {
      verifyHotkeyLast = res.fired
      hotkeyTrace('fire', { fired: res.fired, beats })
      triggerHotkeyVerify('await')
      idle = 0
    } else if (Date.now() - startedAt < 250 && ++idle > 3) {
      // 秒回且没变化 ⇒ 这个后端不像在「挂着等」（老接口 / 替身），退回定时器，别空转
      hotkeyTrace('await_nonblocking', { beats })
      verifyHotkeyTimer = setInterval(pollVerifyHotkey, 200)
      return
    }
    if (res.active === false) return
  }
}

function disarmVerifyHotkey() {
  const was = verifyHotkeyArmed
  verifyHotkeyArmed = false
  verifyHotkeyRun += 1
  if (verifyHotkeyTimer) clearInterval(verifyHotkeyTimer)
  verifyHotkeyTimer = null
  setHotkeyHint('')
  if (!was) return
  hotkeyTrace('disarm')
  try {
    ppx.call('rpa.stopVerifyHotkey')
  } catch {}
}

/* 三个入口（长轮询 / 兜底定时器 / 窗口键盘）都收在这里：
 * 一条路径判定「该不该校验」，顺便吃掉同一次按键的重复触发。 */
function triggerHotkeyVerify(via) {
  if (!dialogMode || validateBusy) return false
  if (!el.dialogValidate || el.dialogValidate.disabled) return false
  const now = Date.now()
  if (now - lastHotkeyFireAt < 500) return false
  lastHotkeyFireAt = now
  hotkeyTrace('trigger', { via: via || '' })
  validateElemDialog()
  return true
}

async function pollVerifyHotkey() {
  if (!dialogMode) {
    disarmVerifyHotkey()
    return
  }
  try {
    const res = await ppx.call('rpa.pollVerifyHotkey')
    if (!res || !res.ok) return
    if ((res.fired || 0) > verifyHotkeyLast) {
      verifyHotkeyLast = res.fired
      triggerHotkeyVerify('poll')
    }
  } catch {}
}

/* 编辑层隐藏期（ms）：src/rpa_core/capture_kit/edit_check.py 的 FLASH_HOLD_SECONDS 同口径。
 * 网页黄框总展示 2.8s、主动闪烁 2.5s（extension/content.js），都比这里长——编辑层回来时
 * 最后一下仍在闪，用户看得到「命中在哪」。校验回包往往早于闪烁，所以先继续藏着。 */
const VERIFY_FLASH_HOLD_MS = 2300

async function validateElemDialog() {
  if (!dialogMode || validateBusy) return
  const name = String(el.dialogName?.value || '').trim()
  const args = { path: currentPath, name, selector: elemEditorSelector() }
  if (dialogCaptureId) args.capture_id = dialogCaptureId

  // 先本地静态校验（名字/重名/语法）：不过关就没必要藏框闪红框
  try {
    const local = await ppx.call('rpa.elementValidate', args)
    if (!local || !local.ok) {
      setDialogNote((local && local.error) || '名字或定位不合格', 'error')
      return
    }
  } catch (error) {
    setDialogNote(`校验没走通：${error?.message || error}`, 'error')
    return
  }

  validateBusy = true
  if (el.dialogValidate) el.dialogValidate.disabled = true
  setDialogNote('')
  // 影刀同一交互：整个编辑层收起 → 屏幕中间提示条 → 目标被置前闪红框 → 再回来。
  // 不藏起来的话，红框就画在自己的弹层背后，等于没校验。
  const verifyStartedAt = Date.now()
  el.dialog?.classList.add('checking')
  showToast('正在校验元素')
  let res
  try {
    res = await ppx.call('rpa.verifyDraft', args)
    // 后端 flashed 说明网页黄框还在闪（总 2.8s / 主动闪 2.5s）；编辑层按 2.3s 隐藏期回来，
    // 回来时最后几下仍看得见（见上面常量注释）。
    if (res && res.flashed) {
      const remaining = VERIFY_FLASH_HOLD_MS - (Date.now() - verifyStartedAt)
      if (remaining > 0) await new Promise((resolve) => setTimeout(resolve, remaining))
    }
  } catch (error) {
    res = { ok: false, error: `校验没走通：${error?.message || error}` }
  } finally {
    hideToast()
    el.dialog?.classList.remove('checking')
    if (el.dialogValidate) el.dialogValidate.disabled = false
    validateBusy = false
  }

  if (!res || !res.ok) {
    setDialogNote((res && res.error) || '校验没走通', 'error')
    return
  }
  // 命中多个 / 没命中都是「提醒」，不拦保存（弹窗类元素编辑时本来就不在）
  if (res.errorCode && res.errorCode !== 'tree-missing') {
    setDialogNote(res.message || '无法校验', 'error')
  } else if (res.success) {
    setDialogNote(res.message || '已找到 1 个元素', 'ok')
  } else {
    setDialogNote(res.message || '未找到元素', 'warn')
  }
  showDialogShot(res.shot)
}

async function recaptureFromDialog(captureIdArg, carry = null) {
  const old = captureIdArg || captureSession?.id || dialogCaptureId
  if (!old) return
  try {
    const res = await ppx.call('rpa.recaptureElement', {
      path: currentPath, capture_id: old, carry: carry || null,
    })
    if (!res || !res.ok) return
    captureSession = { id: res.captureId, name: res.name || null, nodeId: res.nodeId || null }
    capturePhase = 'pending'
    pollCapture()
  } catch {
    // 起不来时后端浮窗已经说了原因。
  }
}

function showElemDialog(options) {
  dialogMode = options.mode
  dialogSave = options.save || null
  dialogDiscard = options.discard || null
  dialogSaveContinue = options.saveContinue || null
  dialogRecapture = options.recapture || null
  dialogSimilar = options.similar || null
  dialogCaptureId = options.captureId || null
  if (!el.dialog) return
  el.dialog.hidden = false
  el.dialog.classList.add('open')
  if (el.dialogTitle) el.dialogTitle.textContent = options.title || ''
  if (el.dialogName) {
    el.dialogName.value = options.name || ''
    el.dialogName.placeholder = elemText('namePlaceholder')
    el.dialogName.readOnly = Boolean(options.readOnly)
    el.dialogName.focus?.()
    el.dialogName.select?.()
  }
  if (el.dialogMeta) {
    // 引用行是可点的按钮（跳到节点去解除），其余仍是纯文本行。
    el.dialogMeta.replaceChildren(
      ...(options.meta || []).map((line) =>
        typeof line === 'string' || typeof line === 'number'
          ? mk('div', 'modalLine', String(line))
          : line,
      ),
    )
  }
  if (el.dialogSave) el.dialogSave.disabled = !dialogSave
  if (el.dialogValidate) el.dialogValidate.disabled = options.mode === 'detail'
  if (el.dialogRecapture) el.dialogRecapture.disabled = !dialogRecapture
  if (el.dialogSimilar) el.dialogSimilar.disabled = !dialogSimilar
  if (el.dialogSaveContinue) el.dialogSaveContinue.disabled = !dialogSaveContinue
  renderElemEditor(options.model)
  setDialogNote(options.note || '', Boolean(options.error))
  // 弹窗一开就监听 F10：鼠标去目标网页悬停触发 DOM 时，PPX 窗口不在前台也能校验。
  // 详情模式没有草稿可校验，不武装（也不该显示「已就绪」骗人）。
  if (options.mode !== 'detail') armVerifyHotkey()
  else setHotkeyHint('')
}

function closeElemDialog() {
  disarmVerifyHotkey()
  dialogMode = null
  dialogSave = null
  dialogDiscard = null
  dialogSaveContinue = null
  dialogRecapture = null
  dialogSimilar = null
  dialogLevels = null
  dialogNodes = null
  dialogEditorKind = null
  dialogCaptureId = null
  dialogSelectedLevel = -1
  if (!el.dialog) return
  el.dialog.hidden = true
  el.dialog.classList.remove('open', 'checking')
  setDialogNote('')
  // 校验态不能带出这个框：下一轮打开时残留的截图/提示会张冠李戴
  hideToast()
  showDialogShot(null)
}

async function confirmElemDialog(keepOpen = false) {
  if (!dialogSave) return
  const name = String(el.dialogName?.value || '').trim()
  if (!name) {
    setDialogNote(elemText('nameEmpty'), true)
    return
  }
  const selector = elemEditorSelector()
  const editState = elemEditorState()
  let res
  try {
    res = await dialogSave(name, selector, editState)
  } catch (error) {
    setDialogNote(elemText('saveFailed', { reason: error?.message || error }), true)
    return
  }
  if (!res || !res.ok) {
    setDialogNote(elemText('saveFailed', { reason: (res && res.error) || '' }), true)
    return
  }
  // 保存成功但后端给了非阻断提醒（组选择器改完命中 0 / 页面已离开）：
  // 照常关框入库，再用屏幕中间提示条告诉用户，不把编辑框卡住。
  const warning = res.warning || ''
  // 「保存并继续」要先记住回调：closeElemDialog 会把面板状态清空。
  const next = keepOpen ? dialogSaveContinue : null
  closeElemDialog()
  await refreshElements()
  if (warning) showToast(warning, 6000)
  if (next) await next()
}

async function cancelElemDialog() {
  const discard = dialogDiscard
  closeElemDialog()
  if (!discard) return
  try {
    await discard()
  } catch {
    // 丢掉暂存失败也不该再弹一句：用户已经按了取消。
  }
}

async function openCaptureDialog(captureId, preview, note = '') {
  const meta = []
  meta.push(`${kindLabel(preview.kind)} · ${preview.selector || ''}`.trim())
  if (preview.matches) meta.push(elemText('matches', { count: preview.matches }))
  meta.push(
    preview.nodeId
      ? elemText('refStep', { step: stepOf(preview.nodeId) })
      : elemText('refNone'),
  )
  // preview 只带定位字符串；层级树要单独取完整描述符（拿不到就退回简式文本框）。
  let model = { kind: preview.kind, selector: preview.selector || '' }
  try {
    const res = await ppx.call('rpa.elementEditModel', { path: currentPath, capture_id: captureId })
    if (res && res.ok) model = { ...res, selector: res.selector ?? preview.selector ?? '' }
  } catch {
    // 模型 RPC 不可用时保留 preview 的简式形态，捕获确认不能被它卡住。
  }
  showElemDialog({
    mode: 'capture',
    title: elemText('confirmTitle'),
    name: preview.name || '',
    meta,
    model,
    captureId,
    save: (name, selector, editState) => ppx.call('rpa.commitElement', {
      path: currentPath, capture_id: captureId, name, selector, edit_state: editState,
    }),
    discard: () => ppx.call('rpa.discardCapture', { path: currentPath, capture_id: captureId }),
    recapture: (carry) => recaptureFromDialog(captureId, carry),
    // 组态没有「再成组」：组 selector 已经是一条最小路径，不能再从样本 path 重组。
    similar: preview.elementKind === 'group' ? null : (carry) => startCapture(null, false, captureId, carry),
    saveContinue: () => startCapture(null),
    // 相似成组失败回显：原因显示在框内提示条（与校验同位置），不用桌面浮窗。
    note,
    error: Boolean(note),
  })
}

async function openAssetDetail(name) {
  // win32：详情编辑在桌面原生框里做（与捕获确认同一个 ElementEditDialog），
  // 前端只轮询终态；非 Windows / 框不可用才回退下面的页面弹窗。
  try {
    const edit = await ppx.call('rpa.editElement', { path: currentPath, name })
    if (edit && edit.ok && edit.state === 'editing') {
      captureSession = { id: edit.editId, name: null, nodeId: null }
      capturePhase = 'editing' // 桌面详情框的 Esc 归它自己，别在这儿取消会话
      pollCapture()
      return
    }
  } catch (error) {
    // 桥/服务异常也回退页面形态：详情不能打不开
  }
  let res
  try {
    res = await ppx.call('rpa.elementDetail', { path: currentPath, name })
  } catch (error) {
    showBrokenDetail(name, error?.message || error)
    return
  }
  if (!res.ok) {
    showBrokenDetail(name, res.error || res.code || '')
    return
  }
  const doc = res.document || {}
  const meta = []
  meta.push(`${kindLabel(doc.kind)} · ${res.selectorText || ''}`.trim())
  if (doc.verifyCount) meta.push(elemText('matches', { count: doc.verifyCount }))
  if (doc.capturedAt) meta.push(elemText('capturedAt', { time: doc.capturedAt }))
  const refs = res.referencedBy || []
  if (!refs.length) meta.push(elemText('refNone'))
  else {
    // 只说「第 N 步」不够：被引用参数不在 with 里，用户翻参数表找不到。
    // 把「哪一步的哪个字段指向哪个资产」逐条摊开。
    for (const ref of refs) {
      meta.push(
        elemText('refDetail', { step: stepOf(ref.nodeId), param: ref.param, name: ref.name }),
      )
    }
  }
  showElemDialog({
    mode: 'detail',
    title: elemText('detailTitle'),
    name,
    meta,
    save: (newName, _selector, editState) => ppx.call('rpa.saveElement', {
      path: currentPath, name, new_name: newName, edit_state: editState,
    }),
    // 详情里也能重新捕获：新抓的定位直接替换当前资产（replace=当前资产名），
    // 编辑框里刚改的名字随快照带到捕获确认框。
    recapture: (carry) => startCapture(null, false, null, carry, name),
  })
}

function showBrokenDetail(name, reason) {
  showElemDialog({
    mode: 'detail',
    title: elemText('detailTitle'),
    name,
    meta: [],
    readOnly: true,
    error: true,
    note: elemText('detailFailed', { reason }),
  })
}

/* ---- 列表 ---------------------------------------------------------------- */

// 删不掉的说明框：复用页面编辑框的只读形态（有「取消」「关闭」，Esc 也能退）。
// ★ kit 只管捕获和编辑，删除的业务判断与反馈全部留在网页端，不再弹桌面浮窗。
function refLink(ref) {
  const line = mk(
    'button',
    'modalLine refLink',
    elemText('deleteBlockedRef', {
      step: stepOf(ref.nodeId),
      param: ref.param,
      name: ref.name,
    }),
  )
  line.type = 'button'
  line.title = `跳到节点 ${ref.nodeId}`
  line.addEventListener('click', () => {
    closeElemDialog()
    const card = cards.find((c) => c.id === ref.nodeId)
    if (card) {
      openNodeFloat(card)
      selectCard(card)
    }
  })
  return line
}

function showDeleteProblem(name, refs, reason = '') {
  const meta = refs.length
    ? [elemText('deleteBlockedHint', { count: refs.length }), ...refs.map(refLink)]
    : [elemText('deleteFailedHint')]
  showElemDialog({
    mode: 'blocked',
    title: elemText('deleteBlockedTitle'),
    name,
    readOnly: true,
    meta,
    error: true,
    note: reason || (refs.length ? elemText('deleteBlockedNote') : ''),
  })
}

async function deleteAsset(name) {
  // 删之前先查「哪几个节点引用了它」。查到就不发删除，直接在网页端列出节点。
  let detail
  try {
    detail = await ppx.call('rpa.elementDetail', { path: currentPath, name })
  } catch (error) {
    showDeleteProblem(name, [], elemText('deleteCheckFailed', { reason: error?.message || error }))
    return
  }
  const refs = (detail && detail.referencedBy) || []
  if (refs.length) {
    showDeleteProblem(name, refs)
    return
  }
  let res
  try {
    res = await ppx.call('rpa.deleteElement', { path: currentPath, name })
  } catch (error) {
    showDeleteProblem(name, [], elemText('deleteFailed', { reason: error?.message || error }))
    return
  }
  if (!res || !res.ok) {
    // 服务端护栏还在（防绕过界面直调 RPC / 并发改动）：同样只在网页端说。
    showDeleteProblem(name, (res && res.referencedBy) || [], (res && res.error) || '')
    return
  }
  await refreshElements()
}

function missingRow(m) {
  const row = mk('div', 'elemRow missing')
  row.dataset.pickName = m.name
  row.append(mk('span', 'elemName', m.name))
  row.append(
    mk('span', 'elemMeta', elemText('missingMeta', { step: stepOf(m.nodeId), where: whereOf(m) })),
  )
  // 唯一主操作：怎么抓由后端决定，界面不提供技术选择题。
  const fill = mk('button', 'elemFill', elemText('fill'))
  fill.addEventListener('click', () => startCapture(m.name))
  row.append(fill)
  return row
}

/* M102 S2：一个资产行 = 缩略图 + 名字 + 一行元信息 + 悬停动作。
 *
 * 为什么把选择器从「独占一行」收回成单行截断：M93 那版为了看得全让 meta 折行，
 * 行高被撑到 60px 上下，一屏看不到几项。现在完整定位在右栏常驻显示，行里只需要
 * 「能不能认出是哪个」。反过来说，这也是**故意**改回单行——不是没注意到旧反馈。
 *
 * 三个动作仍留在行里（详情/校验/删除），只是默认透明、hover 或聚焦时浮现：
 * 删除依然是最后一个，且要 hover 才现形，避免手滑点掉。
 */
function assetRow(e) {
  const row = mk('div', 'elemRow asset')
  row.dataset.elemName = e.name
  if (e.name === elemActive) row.classList.add('active')
  // 文件读不出来的资产（listElements 的 except 分支只回 name + error）：必须长得跟
  // 正常资产不一样。影刀对不兼容选择器至少把 CanEdit 置 false；我们原来把它渲染成
  // 一行空 meta 的正常资产，看着像「这个元素没信息」，实际是它坏了、点校验也没意义。
  const broken = Boolean(e.error)
  if (broken) row.classList.add('broken')
  // 行首把手（+ 缩略图）是唯一可抓的地方：整行 draggable 会跟点选、勾选框、
  // 行内三个按钮抢事件，画布那边为同一个坑把拖拽收进了 .grip。
  const grip = mk('span', 'elemGrip', '⠿')
  grip.title = elemText('dragHint')
  grip.draggable = true
  grip.addEventListener('dragstart', (event) => beginElemDrag(event, e.name, row))
  row.append(grip)
  const pick = mk('input', 'elemPick')
  pick.type = 'checkbox'
  pick.checked = elemSelected.has(e.name)
  pick.addEventListener('change', () => {
    if (pick.checked) elemSelected.add(e.name)
    else elemSelected.delete(e.name)
    renderBatchBar()
  })
  row.append(pick)
  // 缩略图是第二个抓手：28×28，比 12px 的把手好抓，且它本身没有点击语义。
  const thumb = assetThumb(e)
  thumb.draggable = true
  thumb.title = elemText('dragHint')
  thumb.addEventListener('dragstart', (event) => beginElemDrag(event, e.name, row))
  row.append(thumb)
  row.append(mk('span', 'elemName', e.name))
  // 相似组徽标（ADR 0026 / S6.3）：与「元素分组」是两回事——这里是一个资产命中多个
  // 网页元素，不是元素被收进文件夹。命中数只在 tooltip，不占已经很挤的行宽。
  if (e.elementKind === 'group') {
    const badge = mk('span', 'elemGroupBadge', elemText('groupBadge'))
    badge.title = elemText('groupHint', { count: Number(e.verifyCount) || 0 })
    row.append(badge)
  }
  const bits = []
  if (broken) bits.push(elemText('brokenMeta'))
  if (kindLabel(e.kind)) bits.push(kindLabel(e.kind))
  if (e.processName) bits.push(e.processName)
  if (e.winTitle) bits.push(e.winTitle)
  if (e.selector) bits.push(selectorLine(e.selector))
  const meta = mk('span', 'elemMeta', bits.filter(Boolean).join(' · '))
  // 坏资产的 tooltip 给后端那句原文（它带读盘失败的细节），正常资产给完整定位。
  meta.title = broken ? String(e.error || '') : selectorText(e.selector)
  row.append(meta)
  if (e.refCount) row.append(mk('span', 'elemRefs', `${e.refCount} 处引用`))
  const actions = mk('span', 'elemRowAct')
  const detail = mk('button', 'elemAct', elemText('detail'))
  detail.addEventListener('click', () => openAssetDetail(e.name))
  const verify = mk('button', 'elemAct', elemText('verify'))
  verify.addEventListener('click', () => verifyAsset(e.name, meta, verify))
  const remove = mk('button', 'elemAct danger', elemText('remove'))
  remove.addEventListener('click', () => deleteAsset(e.name))
  // 坏资产只剩「删」有意义：详情打不开、校验必然报同一个读盘错。禁用而不是隐藏，
  // 位置不跳动，用户还能看出「这里本来有这两个动作」。
  if (broken) {
    detail.disabled = true
    verify.disabled = true
    detail.title = elemText('brokenMeta')
    verify.title = elemText('brokenMeta')
  }
  actions.append(detail, verify, remove)
  row.append(actions)
  // 点行本身 = 选中 / 再点取消；行内按钮与勾选框的点击不算「点行」，否则
  // 点「详情/校验/删除」会把刚选中的行顺手取消掉（M112）。
  row.addEventListener('click', (event) => {
    if (event?.target?.closest?.('.elemAct, .elemPick')) return
    selectAssetRow(e.name)
  })
  row.addEventListener('contextmenu', (event) => {
    event.preventDefault?.()
    openLibMenu(event, 'asset', e)
  })
  return row
}

function selectAssetRow(name) {
  // M112：再点同一行 = 取消选中，右栏收起、列表回到全宽。这是「回到列表」的
  // 第二条路径（第一条是右栏的返回按钮），键盘/鼠标都能退出详情，不会被困住。
  elemActive = name && elemActive === name ? null : name
  for (const node of Array.from(el.elemBody.children || [])) {
    if (!node.classList?.contains?.('elemRow')) continue
    if (node.dataset?.elemName && node.dataset.elemName === elemActive) node.classList.add('active')
    else if (node.dataset?.elemName) node.classList.remove('active')
  }
  renderElementDetail()
}

// 元信息里那一小段定位：单行截断用，桌面 locator 也压成一句。
function selectorLine(value) {
  if (typeof value === 'string') return value.replace(/\s+/g, ' ').trim()
  const locator = value && typeof value === 'object' ? value : null
  if (!locator) return ''
  const path = Array.isArray(locator.path) ? locator.path : []
  const last = path[path.length - 1]
  if (last && typeof last === 'object') {
    return String(last.name || last.automationId || last.controlType || '')
  }
  if (locator.driver === 'image') return '图像'
  return String(locator.controlType || locator.control_type || '')
}

// 右栏/详情里要看得全：对象形状直接摊成 JSON，别显示成 [object Object]。
function selectorText(value) {
  if (value == null || value === '') return '—'
  if (typeof value === 'string') return value
  try {
    return JSON.stringify(value, null, 2)
  } catch {
    return String(value)
  }
}

function shotKey(e) {
  return `${e.name}|${e.screenshot || ''}`
}

function assetThumb(e) {
  const box = mk('span', 'elemThumb')
  const key = shotKey(e)
  const url = elemShotCache.get(key)
  if (url) {
    box.classList.add('has')
    const img = mk('img', 'elemThumbImg')
    img.src = url
    img.alt = ''
    box.append(img)
  } else {
    box.append(mk('span', 'elemThumbFallback', String((e.name || '?').slice(0, 1))))
  }
  const nodes = elemThumbNodes.get(key) || new Set()
  nodes.add(box)
  elemThumbNodes.set(key, nodes)
  if (e.screenshot && !elemShotCache.has(key)) loadElementShot(e, key)
  return box
}

// 缩略图按需拉：一次几个 KB，但二十个元素一起塞进 listElements 就是几百 KB。
async function loadElementShot(e, key) {
  elemShotCache.set(key, null) // 先钉住，避免同一次渲染重复发请求
  try {
    const res = await ppx.call('rpa.elementShot', { path: currentPath, name: e.name })
    const url = res && res.shot ? String(res.shot) : ''
    if (!url) return
    elemShotCache.set(key, url)
    for (const node of elemThumbNodes.get(key) || []) {
      // 用 `=== false` 而不是 `!node.isConnected`：真 DOM 里它恒为布尔值，
      // 而最小 DOM shim 里根本没有这个属性——写成取反会让缩略图永远不出现。
      if (node.isConnected === false) continue
      node.classList.add('has')
      const img = document.createElement('img')
      img.className = 'elemThumbImg'
      img.src = url
      img.alt = ''
      node.replaceChildren(img)
    }
    if (elemActive === e.name) renderElementDetail()
  } catch {
    // 没图就是没图：界面显示首字母占位，不弹错。
  }
}

/* 右栏详情：截图 + 完整定位 + 引用/来源。**只读展示**——三个动作仍在行上，
 * 这里不复制第二套按钮（两处按钮必然漂移成两种行为）。 */
function renderElementDetail() {
  const pane = el.elemDetail
  if (!pane) return
  const asset = pickElements.find((e) => e.name === elemActive) || null
  pane.replaceChildren()
  if (pane.hidden !== !asset) pane.hidden = !asset
  if (!asset) {
    pane.append(mk('div', 'elemDetailPick', elemText('detailPick')))
    return
  }
  // 显式退出口：详情只是右栏，不是新的「页面」。点它回到列表并收起右栏。
  const back = mk('button', 'elemDetailBack', elemText('detailBack'))
  back.type = 'button'
  back.addEventListener('click', () => selectAssetRow(null))
  pane.append(back)

  const head = mk('div', 'elemDetailHead')
  head.append(mk('div', 'elemDetailName', asset.name))
  const sub = []
  if (asset.error) sub.push(elemText('brokenMeta'))
  if (kindLabel(asset.kind)) sub.push(kindLabel(asset.kind))
  if (asset.groupName) sub.push(asset.groupName)
  head.append(mk('div', 'elemDetailSub', sub.join(' · ')))
  pane.append(head)
  // 坏资产把后端那句原文摆出来（带读盘失败细节），别只留一个空定位块。
  if (asset.error) pane.append(mk('div', 'elemDetailBroken', String(asset.error)))

  const shotBox = mk('div', 'elemDetailShot')
  const url = elemShotCache.get(shotKey(asset))
  if (url) {
    const img = mk('img', 'elemDetailImg')
    img.src = url
    img.alt = ''
    shotBox.append(img)
  } else {
    shotBox.append(mk('div', 'elemDetailShotNone', elemText('shotNone')))
  }
  pane.append(shotBox)

  const rows = []
  if (asset.winTitle) rows.push([elemText('detailWhere'), asset.winTitle])
  if (asset.refCount) rows.push([elemText('detailRefs'), `${asset.refCount} 处`])
  else rows.push([elemText('detailRefs'), elemText('detailNoRefs')])
  if (asset.capturedAt) rows.push([elemText('detailCaptured'), String(asset.capturedAt)])
  if (rows.length) {
    const info = mk('div', 'elemDetailInfo')
    for (const [label, value] of rows) {
      const line = mk('div', 'elemDetailLine')
      line.append(mk('span', 'elemDetailLabel', label))
      line.append(mk('span', 'elemDetailValue', String(value)))
      info.append(line)
    }
    pane.append(info)
  }

  const block = mk('div', 'elemDetailBlock')
  block.append(mk('div', 'elemDetailLabel', elemText('detailSelector')))
  block.append(mk('pre', 'elemDetailCode', selectorText(asset.selector)))
  pane.append(block)
}

async function verifyAsset(name, meta, button) {
  const original = meta.textContent
  button.disabled = true
  meta.textContent = elemText('verifyRunning')
  try {
    const res = await ppx.call('rpa.verifyElement', { path: currentPath, name })
    if (!res || res.ok === false) {
      meta.textContent = elemText('verifyError', { reason: (res && res.message) || '' })
    } else if (res.error) {
      meta.textContent = elemText('verifyError', { reason: res.error })
    } else if (res.count === 0) {
      // 命中 0 有两种含义，不能都糊成「这次没命中」：目标窗口根本没有无障碍树时，
      // 改选择器怎么改都没用，得让应用重新走一次「首次 UIA 查询」（M98/M100）。
      meta.textContent = res.hint === 'tree-missing'
        ? elemText('verifyNoTree')
        : elemText('verifyNone')
    } else {
      meta.textContent = elemText('verifyHit', { count: res.count })
    }
  } catch (error) {
    meta.textContent = elemText('verifyError', { reason: error?.message || error })
  } finally {
    button.disabled = false
    setTimeout(() => {
      if (meta.isConnected) meta.textContent = original
    }, 4000)
  }
}

/* ---- 拼音检索：中文元素名也能用拼音找 ---------------------------------------
 * 元素名允许中文（`model/expr_tags.IDENTIFIER`），但原来只做子串匹配：输入
 * `shaixuan` 找不到「筛选按钮」。浏览器没有内置汉字转拼音，编辑器又只依赖 ppx-js，
 * 所以词表内联在文件末尾（标记 pinyin-table，生成脚本 .harness/scripts/gen_pinyin_table.py）。
 * 匹配方式是**逐字吃读音前缀**：shai / shaixuan / sx / xuan 都命中「筛选按钮」，
 * 顺带支持边打边窄（`shai` → `shaix` → `shaixuan` 全程命中）。 */
let pinyinMap = null

function readingsOf(ch) {
  if (!pinyinMap) {
    pinyinMap = new Map()
    for (const syllable of Object.keys(PINYIN_GROUPS)) {
      for (const c of PINYIN_GROUPS[syllable]) {
        const list = pinyinMap.get(c)
        if (list) list.push(syllable)
        else pinyinMap.set(c, [syllable])
      }
    }
  }
  const list = pinyinMap.get(ch)
  // 非汉字 / 表外字按字面吃（英文名、数字名照旧可搜）
  return list || [ch]
}

function matchesPinyin(name, q) {
  if (!q) return false
  const chars = Array.from(String(name || '').toLowerCase())
  const m = q.length
  for (let start = 0; start < chars.length; start += 1) {
    let reach = new Array(m + 1).fill(false)
    reach[0] = true // 可以从名字中间开始（子串匹配，与原文搜索同口径）
    for (let i = start; i < chars.length; i += 1) {
      const readings = readingsOf(chars[i])
      const next = new Array(m + 1).fill(false)
      for (let j = 0; j < m; j += 1) {
        if (!reach[j]) continue
        for (const reading of readings) {
          const max = Math.min(reading.length, m - j)
          for (let k = 1; k <= max; k += 1) {
            if (!q.startsWith(reading.slice(0, k), j)) break
            next[j + k] = true
          }
        }
      }
      if (next[m]) return true
      reach = next
      if (!reach.some(Boolean)) break
    }
  }
  return false
}

// 一条资产是否命中搜索词。原文命中优先（名字/定位/分组/进程），再退拼音。
// 拼音只对「纯字母数字」的查询开：带空格、符号、汉字的查询按原文找，
// 免得把中文查询拆成拼音前缀去撞一堆无关命中。
function elementMatchesQuery(e, q) {
  const hay = `${e.name || ''} ${selectorText(e.selector)} ${e.groupName || ''} ${e.processName || ''}`
    .toLowerCase()
  if (hay.includes(q)) return true
  if (!/^[a-z0-9]+$/.test(q)) return false
  return matchesPinyin(e.name, q) || matchesPinyin(e.groupName, q)
}

/* M93：影刀式「分组 + 元素同树」。分组来自 element_groups.json，元素归属用
   顶层 group（组 id）。前端只按 group 分桶，不在前端算引用数/校验状态——那些
   都由 listElements RPC 给。行仍是 elemBody 的**直接子节点**（verifyAllAssets
   按 children 找行），所以树用「分组头行 + 缩进资产行」的扁平形态表达。 */
function visibleAssets() {
  const q = elemFilterText.trim().toLowerCase()
  let assets = q ? pickElements.filter((e) => elementMatchesQuery(e, q)) : pickElements.slice()
  if (elemOnlyUnused) assets = assets.filter((e) => pickUnused.includes(e.name))
  return assets
}

/* ---- 元素库内部拖拽：资产行 → 分组头 -------------------------------------
 * 影刀那边（`DropTargetAdornerBrush`）说明「拖进分组」是基础交互；我们原来只有
 * 右键 →「移动到分组」→ 手打组名，打错一个字就静默不动。
 * ★ 不整行 draggable：整行拖会跟「点行选中 / 勾选框 / 行内三按钮」抢事件——画布
 *   那边已经踩过（见 .grip 的注释）。可抓的是行首把手与缩略图。
 * ★ dragover 阶段读不到 dataTransfer 的数据（浏览器只在 drop 时放开），所以拖拽
 *   中的名字记在模块变量里，与画布 setDragPayload 的处理一致。
 * ★ 用独立 MIME：画布只认 DND_MIME，复用同一个会让「拖元素经过画布」点亮落点提示。 */
let dragElemNames = []

function hasElemDrag(event) {
  const types = (event && event.dataTransfer && event.dataTransfer.types) || []
  return Array.from(types).includes(DND_ELEM_MIME)
}

function beginElemDrag(event, name, row) {
  // 拖「已勾选的一行」= 拖整批；拖没勾选的行 = 只拖这一行（不顺手清掉别人的勾选）。
  dragElemNames = elemSelected.has(name) && elemSelected.size ? Array.from(elemSelected) : [name]
  event.stopPropagation?.()
  if (event.dataTransfer) {
    event.dataTransfer.setData(DND_ELEM_MIME, JSON.stringify({ names: dragElemNames }))
    event.dataTransfer.effectAllowed = 'move'
  }
  row?.classList?.add('dragging')
}

function clearElemDrag() {
  dragElemNames = []
  for (const node of Array.from(el.elemBody?.children || [])) {
    node.classList?.remove('dragging')
    node.classList?.remove('drop')
  }
}

// 分组头既是折叠开关，也是拖拽落点。drop 只认元素库自己的 MIME。
function bindGroupDrop(row, bucket) {
  row.addEventListener('dragover', (event) => {
    if (!hasElemDrag(event)) return
    event.preventDefault()
    if (event.dataTransfer) event.dataTransfer.dropEffect = 'move'
    row.classList.add('drop')
  })
  row.addEventListener('dragleave', (event) => {
    // 光标在组头内部的子节点之间移动也会触发 dragleave；relatedTarget 还在行内就别撤。
    if (row.contains && row.contains(event.relatedTarget)) return
    row.classList.remove('drop')
  })
  row.addEventListener('drop', (event) => {
    if (!hasElemDrag(event)) return
    event.preventDefault()
    row.classList.remove('drop')
    dropElementsInto(bucket, dragElemNames.slice())
  })
}

async function dropElementsInto(bucket, names) {
  if (!currentPath || !names.length) return
  const res = await ppx.call('rpa.moveElementsToGroup', {
    path: currentPath, names, group_id: bucket.id == null ? null : bucket.id,
  })
  if (!res || res.ok === false) {
    notifyLib(res)
    return
  }
  if (names.length > 1) elemSelected.clear()
  // 拖进折叠着的分组 = 元素立刻看不见，用户以为「拖没了」；落进去就展开它。
  if (bucket.collapsed) await toggleGroup(bucket)
  await refreshElements()
  notifyLib(res, elemText('movedInto', { count: names.length, name: bucket.name }))
}

// 纯函数：分组桶顺序 = 服务端分组顺序 + 末尾未分组桶。测试可直接断言，
// 不依赖 DOM。空分组也保留（影刀允许先建组再拖元素进来）。
function elementTreeBuckets(groups, elements) {
  const ids = new Set(groups.map((g) => g.id))
  const buckets = groups.map((g) => ({
    id: g.id, name: g.name, collapsed: !!g.collapsed,
    elements: elements.filter((e) => e.group === g.id),
  }))
  const ungrouped = elements.filter((e) => !e.group || !ids.has(e.group))
  buckets.push({
    id: null, name: elemText('ungrouped'), collapsed: false, elements: ungrouped,
  })
  return buckets
}

function groupHeaderRow(bucket) {
  const row = mk('div', 'elemGroup elemGroupRow')
  row.dataset.groupId = bucket.id == null ? '' : bucket.id
  const caret = mk('span', 'elemGroupCaret', bucket.collapsed ? '▸' : '▾')
  const name = mk('span', 'elemGroupName', bucket.name)
  const count = mk('span', 'elemGroupCount', String(bucket.elements.length))
  const more = mk('button', 'elemGroupMore', '⋯')
  more.type = 'button'
  more.setAttribute('aria-label', elemText('groupRename'))
  row.append(caret, name, count, more)
  row.addEventListener('click', () => toggleGroup(bucket))
  more.addEventListener('click', (event) => {
    event.stopPropagation?.()
    openLibMenu(event, 'group', bucket)
  })
  row.addEventListener('contextmenu', (event) => {
    event.preventDefault?.()
    openLibMenu(event, 'group', bucket)
  })
  // 拖拽落点：往组头上松手 = 把这批元素移进这个分组（未分组桶也接）。
  bindGroupDrop(row, bucket)
  return row
}

function renderElementsPanel() {
  // replaceChildren 会先把内容清空，滚动容器的 scrollTop 随之被夹到 0——与
  // renderCards 是同一个坑（那边早就 keepTop 了，这里漏了）：元素一多，
  // 「翻到第 20 行点一下 / 校验一次」都会在重绘后跳回顶部。
  const keepTop = Number(el.elemBody.scrollTop) || 0
  el.elemBody.replaceChildren()
  el.elemCount.textContent = pickMissing.length ? String(pickMissing.length) : ''
  const assets = visibleAssets()
  if (!pickMissing.length && !assets.length) {
    el.elemBody.append(mk('div', 'hint',
      elemOnlyUnused ? elemText('unusedNone') : (elemFilterText.trim() ? '没有匹配的元素' : elemText('none'))))
    renderElementDetail()
    el.elemBody.scrollTop = keepTop
    return
  }
  if (pickMissing.length) {
    el.elemBody.append(mk('div', 'elemHead', elemText('missingHead')))
    for (const m of pickMissing) el.elemBody.append(missingRow(m))
  }
  if (assets.length || pickGroups.length) {
    // 这里原先还有一行「已有资产」分组标题（M114 删）。分组头已经带了组名 + 数量，
    // 再加一层章节标题只是白吃一行高度——底栏最缺的就是竖向空间。
    for (const bucket of elementTreeBuckets(pickGroups, assets)) {
      el.elemBody.append(groupHeaderRow(bucket))
      if (bucket.collapsed) continue
      for (const e of bucket.elements) el.elemBody.append(assetRow(e))
    }
  }
  // 选中集可能因刷新而失效（资产被删），同步收敛后再决定是否显示批量条。
  const names = new Set(pickElements.map((e) => e.name))
  for (const name of Array.from(elemSelected)) if (!names.has(name)) elemSelected.delete(name)
  // 右栏跟着收敛：元素被删/改名后不能还挂着上一份详情。
  if (elemActive && !names.has(elemActive)) elemActive = null
  renderElementDetail()
  renderBatchBar()
  el.elemBody.scrollTop = keepTop
}

/* ---- M93：影刀式分组树管理（右键菜单 / 多选批量条） -------------------------
 * 菜单与批量条都是动态 DOM（建在 elemBody 之外的 elemLibLayer），不碰
 * editor.html 静态按钮白名单，也不动资产行「详情/校验/删除」三按钮。
 * 所有写操作走 P1 RPC；前端只负责收集参数与刷新，不自己改盘、不算引用。 */

function closeLibMenu() {
  libMenu = null
  if (el.elemLibLayer) el.elemLibLayer.replaceChildren()
  // 菜单收起后若有选中项，批量条重新浮出（两者共用 layer）。
  if (elemSelected.size) renderBatchBar()
}

function libMenuItem(label, action, danger) {
  const b = mk('button', `libMenuItem${danger ? ' danger' : ''}`, label)
  b.type = 'button'
  b.addEventListener('click', async () => {
    closeLibMenu()
    await action()
  })
  return b
}

// 菜单锚点：优先贴触发元素（「⋯」按钮 / 被右键的行），拿不到矩形才回落事件坐标。
// 为什么不能直接用 clientX/clientY：菜单挂在 .elemLibLayer 里，那一层在面板底部、
// 高度为 0，绝对定位的原点是**层**而不是视口 ⇒ 坐标被整体下移一整个底栏的高度，
// 菜单跑到窗口外面去（用户看到的就是「点⋯菜单不知道弹哪去了」）。
function libMenuAnchor(event) {
  const node = (event && (event.currentTarget || event.target)) || null
  const rect = node && typeof node.getBoundingClientRect === 'function'
    ? node.getBoundingClientRect()
    : null
  if (rect && (Number(rect.width) || Number(rect.height))) {
    return {
      left: Number(rect.left) || 0, right: Number(rect.right) || 0,
      top: Number(rect.top) || 0, bottom: Number(rect.bottom) || 0,
    }
  }
  // 右键/键盘/替身环境：没有矩形，就按事件坐标当锚点（点 = 自身四边重合）。
  const x = Number(event && event.clientX) || 0
  const y = Number(event && event.clientY) || 0
  return { left: x, right: x, top: y, bottom: y, point: true }
}

// 落位：贴元素时右对齐、优先向下展开，放不下翻到上方，最后收进视口。
// 视口尺寸取不到（替身环境）时只按锚点定位，不做收敛——判据里量不到就别假装量到了。
function placeLibMenu(menu, anchor) {
  const gap = 4
  const pad = 8
  const vw = Number(window && window.innerWidth) || 0
  const vh = Number(window && window.innerHeight) || 0
  const w = Number(menu.offsetWidth) || 0
  const h = Number(menu.offsetHeight) || 0
  let left = anchor.point ? anchor.left : anchor.right - w
  let top = anchor.point ? anchor.top : anchor.bottom + gap
  if (vh && top + h > vh - pad) top = anchor.point ? vh - h - pad : anchor.top - h - gap
  if (vw) left = Math.min(left, vw - w - pad)
  if (vh) top = Math.min(top, vh - h - pad)
  menu.style.left = `${Math.max(pad, Math.round(left))}px`
  menu.style.top = `${Math.max(pad, Math.round(top))}px`
}

function openLibMenu(event, kind, target) {
  closeLibMenu()
  if (!el.elemLibLayer) return
  const menu = mk('div', 'libMenu')
  if (kind === 'group') {
    menu.append(libMenuItem(elemText('menuNewHere'), () => startCapture(null)))
    menu.append(libMenuItem(elemText('groupNew'), () => createGroupFlow()))
    menu.append(libMenuItem(elemText('onlyUnused'), () => {
      elemOnlyUnused = !elemOnlyUnused
      renderElementsPanel()
    }))
    if (target.id != null) {
      menu.append(libMenuItem(elemText('groupRename'), () => renameGroupFlow(target)))
      menu.append(libMenuItem(elemText('menuFold'), () => toggleGroup(target)))
      menu.append(libMenuItem(elemText('groupDelete'), () => deleteGroupFlow(target), true))
    }
  } else {
    const name = target.name
    menu.append(libMenuItem(elemText('detail'), () => openAssetDetail(name)))
    menu.append(libMenuItem(elemText('copy'), () => copyAssetFlow(name)))
    menu.append(libMenuItem(elemText('moveTo'), () => moveFlow([name])))
    menu.append(libMenuItem(elemText('findRefs'), () => showRefsFlow(name)))
    menu.append(libMenuItem(elemText('remove'), () => deleteAsset(name), true))
  }
  el.elemLibLayer.append(menu)
  libMenu = menu
  // 必须先入层再量：菜单高度取决于条目数，量不到 h 就没法判断「往下放不放得下」。
  placeLibMenu(menu, libMenuAnchor(event))
}

// 文本输入浮层：分组命名、复制命名、查引用结果都在这里（不引入 window.prompt）。
function libPrompt(title, initial, onOk) {
  closeLibMenu()
  if (!el.elemLibLayer) return
  const box = mk('div', 'libPrompt')
  box.append(mk('div', 'libPromptTitle', title))
  const input = mk('input', 'libPromptInput')
  input.type = 'text'
  input.value = initial || ''
  box.append(input)
  const confirm = libMenuItem(elemText('save'), async () => {
    const value = String(input.value || '').trim()
    if (!value) return
    await onOk(value)
  })
  const cancel = libMenuItem(elemText('cancel'), () => {})
  box.append(confirm, cancel)
  input.addEventListener('keydown', (event) => {
    if (event.key === 'Enter' && !event.isComposing) confirm.click()
  })
  el.elemLibLayer.append(box)
  input.focus?.()
  input.select?.()
}

function notifyLib(res, okText) {
  if (!res || !res.ok) setStatus((res && res.error) || elemText('saveFailed', { reason: '' }))
  else if (okText) setStatus(okText)
}

async function createGroupFlow() {
  libPrompt(elemText('groupNew'), '', async (name) => {
    const res = await ppx.call('rpa.createElementGroup', { path: currentPath, name })
    if (res && res.ok) await refreshElements()
    notifyLib(res)
  })
}

async function renameGroupFlow(group) {
  libPrompt(elemText('groupRename'), group.name, async (name) => {
    const res = await ppx.call('rpa.renameElementGroup', {
      path: currentPath, group_id: group.id, name,
    })
    if (res && res.ok) await refreshElements()
    notifyLib(res)
  })
}

async function deleteGroupFlow(group) {
  // 删分组不删元素：组内元素移到未分组（后端 deleteElementGroup 已保证）。
  const res = await ppx.call('rpa.deleteElementGroup', { path: currentPath, group_id: group.id })
  if (res && res.ok) await refreshElements()
  notifyLib(res)
}

async function copyAssetFlow(name) {
  libPrompt(elemText('copy'), `${name} 副本`, async (newName) => {
    const res = await ppx.call('rpa.copyElement', { path: currentPath, name, new_name: newName })
    if (res && res.ok) await refreshElements()
    notifyLib(res, elemText('copiedAs', { name: newName }))
  })
}

async function moveFlow(names) {
  if (!pickGroups.length) {
    setStatus(elemText('groupNameEmpty'))
    return
  }
  // 预填当前分组，省得用户重打一遍；手填「未分组」= 移回未分组桶。
  const current = (pickElements.find((e) => e.name === names[0]) || {}).groupName || ''
  libPrompt(elemText('moveTo'), current, async (groupName) => {
    const wanted = String(groupName || '').trim()
    const ungrouped = wanted === elemText('ungrouped')
    const group = ungrouped
      ? { id: null, name: elemText('ungrouped') }
      : pickGroups.find((g) => g.name === wanted)
    // 早先这里是裸 return：组名打错一个字，界面一声不响，用户以为移动过了。
    if (!group) {
      setStatus(elemText('groupNameMissing', { name: wanted }))
      return
    }
    const res = await ppx.call('rpa.moveElementsToGroup', {
      path: currentPath, names, group_id: group.id,
    })
    if (res && res.ok) {
      elemSelected.clear()
      await refreshElements()
    }
    notifyLib(res)
  })
}

async function showRefsFlow(name) {
  const res = await ppx.call('rpa.elementReferences', { path: currentPath, name })
  const refs = (res && res.references) || []
  const lines = refs.length
    ? refs.map((r) => mk('div', 'modalLine',
        elemText('refDetail', { step: stepOf(r.nodeId), param: r.param, name: r.name })))
    : [elemText('refsZero')]
  showElemDialog({
    mode: 'detail', title: elemText('refsTitle', { name }), name, meta: lines,
    note: '', readOnly: true,
  })
}

async function toggleGroup(bucket) {
  if (bucket.id == null) return // 未分组桶不落盘
  const group = pickGroups.find((g) => g.id === bucket.id)
  if (!group) return
  const collapsed = !group.collapsed
  group.collapsed = collapsed // 先本地翻，刷新后与落盘一致
  renderElementsPanel()
  const res = await ppx.call('rpa.setElementGroupCollapsed', {
    path: currentPath, group_id: group.id, collapsed,
  })
  if (!res || !res.ok) {
    group.collapsed = !collapsed
    renderElementsPanel()
    notifyLib(res)
  }
}

function renderBatchBar() {
  if (!el.elemLibLayer) return
  // 批量条是**单例**：每次重绘先撤掉上一条，再按当前选中集决定要不要浮出。
  // 早先只 append 不清理 ⇒ 勾 N 项叠 N 条；取消最后一项时旧的「已选 N 项」
  // 还会赖着不走。layer 同时承载右键菜单/提示框，只能挑掉批量条，不能整层清空。
  const kept = Array.from(el.elemLibLayer.children).filter(
    (node) => !node.classList?.contains('libBatchBar'))
  el.elemLibLayer.replaceChildren(...kept)
  // 右键菜单开着时批量条让位；两者共用 layer，避免互相覆盖。
  if (libMenu || !elemSelected.size) return
  const bar = mk('div', 'libBatchBar')
  bar.append(mk('span', 'libBatchCount', elemText('selCount', { count: elemSelected.size })))
  const names = Array.from(elemSelected)
  bar.append(libMenuItem(elemText('batchMove'), () => moveFlow(names)))
  bar.append(libMenuItem(elemText('batchVerify'), () => batchVerifyFlow(names)))
  bar.append(libMenuItem(elemText('batchDelete'), () => batchDeleteFlow(names), true))
  bar.append(libMenuItem(elemText('clearSel'), () => {
    elemSelected.clear()
    renderElementsPanel()
  }))
  el.elemLibLayer.append(bar)
}

async function batchVerifyFlow(names) {
  for (const name of names) {
    try {
      await ppx.call('rpa.verifyElement', { path: currentPath, name })
    } catch {
      // 单个失败不挡后面；行内校验会给出细节。
    }
  }
}

async function batchDeleteFlow(names) {
  for (const name of names) await deleteAsset(name)
}

async function verifyAllAssets() {
  if (!currentPath || !pickElements.length) return
  const button = el.elemVerifyAll
  if (button) button.disabled = true
  try {
    const res = await ppx.call('rpa.verifyAllElements', { path: currentPath })
    const byName = new Map((res?.results || []).map((r) => [r.name, r]))
    for (const e of pickElements) {
      const r = byName.get(e.name)
      if (!r) continue
      const row = Array.from(el.elemBody.children || [])
        .filter((n) => n.classList?.contains('elemRow') && n.classList.contains('asset'))
        .find((n) => n.dataset?.elemName === e.name)
      const meta = Array.from(row?.children || []).find((c) => c.classList?.contains('elemMeta'))
      if (!meta) continue
      const original = meta.textContent
      meta.textContent = r.error
        ? `校验失败：${r.error}`
        : r.count
          ? `命中 ${r.count} 个`
          : '没有命中'
      setTimeout(() => { if (meta.isConnected) meta.textContent = original }, 4000)
    }
  } catch {
    // 单个失败已经写在行上；这里是整条桥断了，用户可重试。
  } finally {
    if (button) button.disabled = false
  }
}

document.addEventListener('click', (event) => {
  // 点菜单/浮层之外收起；动态菜单里的按钮自己会先 closeLibMenu 再动作。
  if (!libMenu || !el.elemLibLayer) return
  if (typeof event.target?.closest === 'function' && event.target.closest('.libMenu, .libPrompt, .libBatchBar')) return
  closeLibMenu()
})

document.addEventListener('keydown', (event) => {
  if (event.key !== 'Escape') return
  // 右键菜单先于其它层收起，避免一次 Esc 同时关菜单和整次捕获。
  if (libMenu) {
    closeLibMenu()
    return
  }
  // 捕获等待期：Esc 取消整次捕获（桌面浮窗也在全局轮询，两条路都幂等）。
  // editing 时桌面编辑框自己接 Esc，这里不能抢；页面弹框打开时 Esc 先关它。
  if (captureSession && capturePhase === 'pending' && !dialogMode) {
    event.preventDefault?.()
    cancelCaptureByEsc()
    return
  }
  if (!dialogMode) return
  cancelElemDialog()
})

/* F10 的第三条路：PPX 窗口自己有焦点时，直接吃窗口键盘。
 * 系统热键那条（后端 GetAsyncKeyState）负责「鼠标悬停到网页上」的场景，
 * 两条同时命中时由 triggerHotkeyVerify 的 500ms 去重兜住。 */
document.addEventListener('keydown', (event) => {
  if (event.key !== 'F10' || !dialogMode) return
  if (triggerHotkeyVerify('keydown')) event.preventDefault?.()
})

/* 影刀元素编辑器快捷键（报告 §7）：F2 保存并继续 / F4 重新捕获 / F6 捕获相似元素 /
 * F7 校验。详情编辑保留 F4 重捕；没有「保存并继续 / 捕获相似元素」，对应按钮是
 * 禁用态，这里跟着忽略。 */
document.addEventListener('keydown', (event) => {
  if (!dialogMode) return
  if (event.key === 'F2') {
    if (dialogMode !== 'capture' || !dialogSaveContinue) return
    event.preventDefault?.()
    confirmElemDialog(true)
    return
  }
  if (event.key === 'F4') {
    if (!el.dialogRecapture || el.dialogRecapture.disabled) return
    event.preventDefault?.()
    el.dialogRecapture.click()
    return
  }
  if (event.key === 'F6') {
    if (!el.dialogSimilar || el.dialogSimilar.disabled) return
    event.preventDefault?.()
    el.dialogSimilar.click()
    return
  }
  if (event.key === 'F7') {
    if (!el.dialogValidate || el.dialogValidate.disabled) return
    event.preventDefault?.()
    triggerHotkeyVerify('keydown')
  }
})

el.compile.addEventListener('click', async () => {
  if (!currentPath) return
  el.compile.disabled = true
  try {
    renderCompile(await ppx.call('rpa.compileCheck', { path: currentPath }))
  } catch (error) {
    el.compileOut.replaceChildren(mk('div', 'bad', `${error.code}: ${error.message}`))
  } finally {
    el.compile.disabled = false
  }
})

el.aiDraft?.addEventListener('click', openAiDraftPanel)
el.aiDraftClose?.addEventListener('click', closeAiDraftPanel)
el.aiDraftCancel?.addEventListener('click', closeAiDraftPanel)
el.aiDraftHistory?.addEventListener('click', showAiDraftHistory)
el.aiDraftNew?.addEventListener('click', resetAiChat)
el.aiDraftSend?.addEventListener('click', sendAiChat)
el.aiDraftMessage?.addEventListener('keydown', (event) => {
  // 与真实 AI 对话一致：Enter 发送，Shift+Enter 换行。
  if (event.key === 'Enter' && !event.shiftKey && !event.ctrlKey && !event.metaKey) {
    event.preventDefault()
    sendAiChat()
  }
})

/* ---- 运行 ---------------------------------------------------------------
 * 执行不在页面线程里：后端 spawn `rpa-core run` 子进程，这里只轮询事件流。
 * 三种「结束」必须分开说，混成一个成功/失败会把原因丢掉：
 *   result      —— 有结论（succeeded / failed / paused / indeterminate）
 *   cancelled   —— 我们点的停止，所以没有 result，这不是故障
 *   startupError—— 没有结论就非零退出（编译/加载失败），原因只在 stderr
 */

const EVENT_KIND = {
  runStarted: '运行开始',
  runFinished: '运行结束',
  runPaused: '已暂停',
  runResumed: '已继续',
  stepStarted: '节点开始',
  stepAttemptStarted: '尝试开始',
  stepCompleted: '节点完成',
  stepFailed: '节点失败',
  stepRetried: '准备重试',
  logMessage: '打印日志',
}

function fmtClock(iso) {
  const at = new Date(iso)
  return Number.isNaN(at.getTime()) ? '' : at.toTimeString().slice(0, 8)
}

function eventBody(event) {
  const p = event.payload || {}
  switch (event.type) {
    case 'runStarted':
      return p.workflowId || ''
    case 'stepStarted':
      return p.command || ''
    case 'stepAttemptStarted':
      return `${p.command || ''}${p.attempt ? ` · 第 ${p.attempt} 次` : ''}`
    case 'stepRetried':
      return `第 ${p.attempt} 次失败 → 第 ${p.nextAttempt} 次 · 等 ${p.backoffSeconds}s`
    case 'stepCompleted': {
      const outputs = Object.keys(p.outputs || {}).length
      const effects = (p.effects || []).length
      return [outputs ? `${outputs} 个产出` : '', effects ? `${effects} 个副作用` : ''].join(' · ') || '（无产出）'
    }
    case 'stepFailed':
      return [p.error?.code, p.error?.message].filter(Boolean).join('：')
    // 打印日志（data.log，manifest x-log）：正文就是用户配的那句话，原样放第二列，
    // 不再数「几个产出」——「看不到打印内容」正是从那里来的。
    case 'logMessage':
      return String(p.message ?? '')
    case 'runPaused':
      return `${p.reason || ''}${p.nodeId ? ` @ ${p.nodeId}` : ''}`
    case 'runFinished': {
      if (p.status === 'succeeded') return 'succeeded'
      const failure = `${p.status} · ${p.error?.code || ''} ${p.error?.message || ''}`.trim()
      const nodeId = p.error?.details?.nodeId || ''
      return nodeId ? `${failure} · 失败节点：${nodeLabelOf(nodeId)}` : failure
    }
    default:
      return ''
  }
}

function eventClass(event) {
  if (event.type === 'stepFailed') return ' failed'
  if (event.type === 'stepCompleted') return ' done'
  // 日志级别只影响这一行的底色：warn 琥珀、error 红，info 保持默认。
  // `logMessage` 本身也留成类名——CSS 用它把正文色从 --faint 提到 --text。
  if (event.type === 'logMessage') {
    const level = event.payload?.level
    if (level === 'warn') return ' logMessage warn'
    if (level === 'error') return ' logMessage logError'
    return ' logMessage'
  }
  if (event.type === 'stepStarted' || event.type === 'stepAttemptStarted') return ' started'
  if (event.type === 'runFinished') {
    return ` final${event.payload?.status === 'succeeded' ? ' done' : ' failed'}`
  }
  if (event.type === 'runPaused') return ' final'
  return ''
}

function nodeLabelOf(nodeId) {
  if (!nodeId) return ''
  const card = cards.find((c) => c.id === nodeId)
  return card ? `${card.no} ${card.label}${card.comment ? ` · ${card.comment}` : ''} · ${nodeId}` : nodeId
}

function eventRow(event) {
  const row = mk('div', 'ev' + eventClass(event))
  row.append(mk('span', 't', fmtClock(event.timestamp)))
  row.append(mk('span', 'seq', String(event.seq ?? '')))
  row.append(mk('span', 'kind', EVENT_KIND[event.type] || event.type))
  // 节点列只在事件真的挂在节点上时出现：runStarted/runFinished 没有 node_id，
  // 留一个空列会让整串日志看起来没对齐
  const failureNodeId = event.payload?.error?.details?.nodeId || ''
  const eventNodeId = event.node_id || failureNodeId
  if (eventNodeId) row.append(mk('span', 'node', nodeLabelOf(eventNodeId)))
  const body = eventBody(event)
  if (body) {
    const text = mk('span', 'body', body)
    text.title = body
    row.append(text)
  }
  row.title = `${event.type}${event.node_id ? ` · ${event.node_id}` : ''}`
  const target = eventNodeId && cards.find((c) => c.id === eventNodeId)
  if (target) {
    row.classList.add('clickable')
    row.addEventListener('click', () => selectCard(target))
  }
  return row
}

function appendEvents(events) {
  if (!events || !events.length) return
  // 只在用户本来就贴着底部时才自动滚：否则等于抢走他正在翻的历史
  const atBottom = el.runLog.scrollTop + el.runLog.clientHeight >= el.runLog.scrollHeight - 24
  for (const event of events) {
    // 首轮「尝试开始」和「节点开始」说的是同一件事：事件流分两层是给重试留位置
    // （stepStarted 带输入摘要、stepAttemptStarted 带 attempt/timeout），面板照着画
    // 就变成每条指令两行开头。第 2 次起才画——那时它才带着「重试到了第几次」的信息。
    if (event.type === 'stepAttemptStarted' && (event.payload?.attempt ?? 1) <= 1) continue
    el.runLog.append(eventRow(event))
  }
  while (el.runLog.children.length > 400) el.runLog.firstElementChild.remove()
  if (atBottom) el.runLog.scrollTop = el.runLog.scrollHeight
}

/** 把「正在执行哪个节点」算出来：stepStarted 点亮，同节点的完成/失败熄灭。 */
function syncActiveNode(events) {
  let changed = false
  for (const event of events) {
    // 四个分支互不排斥：同一批事件里 stepStarted 紧跟 runPaused 是正常顺序，
    // 用 else-if 会把「挂在哪个节点」吞掉，卡片就只剩 running 没有 paused。
    if (event.type === 'stepStarted' && event.node_id && RUN.activeNode !== event.node_id) {
      RUN.activeNode = event.node_id
      changed = true
    }
    if (event.type === 'runPaused') {
      const paused = event.node_id || event.payload?.nodeId || ''
      if (paused && RUN.pausedAtNode !== paused) {
        RUN.pausedAtNode = paused
        changed = true
      }
    }
    if (event.type === 'runResumed' && RUN.pausedAtNode) {
      RUN.pausedAtNode = null
      changed = true
    }
    if (
      (event.type === 'stepCompleted' || event.type === 'stepFailed') &&
      event.node_id === RUN.activeNode
    ) {
      RUN.activeNode = null
      changed = true
    }
  }
  if (changed) renderCards()
}

function setRunTitle(text, badge, badgeClass) {
  el.runTitle.replaceChildren(mk('span', null, text))
  if (badge) el.runTitle.append(mk('span', `badge ${badgeClass}`.trim(), badge))
}

function setRunRunning(on) {
  RUN.running = on
  el.run.disabled = on || !currentPath
  el.stop.disabled = !on
}

function renderRunSummary(kind, title, lines) {
  const block = mk('div', 'runSummary')
  block.append(mk('div', kind, title))
  if (lines.length) block.append(mk('pre', null, lines.join('\n')))
  el.runLog.append(block)
  el.runLog.scrollTop = el.runLog.scrollHeight
}

function finishRun(res) {
  setRunRunning(false)
  RUN.activeNode = null
  // paused 是有结论的终态：保留「停在哪」，否则用户关掉日志就找不到位置了。
  if (!res.result || res.result.status !== 'paused') RUN.pausedAtNode = null
  renderCards()
  const total = `${res.total} 条事件`
  if (res.result) {
    const result = res.result
    const ok = result.status === 'succeeded'
    // 不加徽章：标题里已经有 status，再加一个同字徽章等于同一句话说两遍
    setRunTitle(`${res.runId} ${result.status}`)
    const lines = [
      `status   ${result.status}`,
      `workflow ${result.workflowId}`,
      `return   ${result.returnValue ?? '（无）'}`,
    ]
    if (result.error) {
      lines.push(`error    ${result.error.code}：${result.error.message}`)
    }
    const steps = Object.entries(result.outputs || {})
    if (steps.length) {
      lines.push(
        'outputs  ' +
          steps.map(([id, s]) => `${id}(${s.keys.join(',') || '无键'}${s.effects ? ` · ${s.effects} 副作用` : ''})`).join(' '),
      )
    }
    renderRunSummary(ok ? 'ok' : 'bad', `${ok ? '运行成功' : `运行结束：${result.status}`} · ${total}`, lines)
    setStatus(`${res.runId} ${result.status} · ${total} · 返回 ${result.returnValue ?? '（无）'}`)
    return
  }
  if (res.cancelled) {
    setRunTitle(`${res.runId} 已停止`)
    renderRunSummary('bad', `已停止 · 退出码 ${res.exitCode} · ${total}`, [])
    setStatus(`${res.runId} 已停止（退出码 ${res.exitCode}）· ${total}`)
    return
  }
  if (res.startupError) {
    const error = res.startupError
    setRunTitle(`${res.runId} 启动失败`, error.code || '失败', 'dead')
    const lines = error.message ? [error.message] : []
    if (error.tail?.length) lines.push('', ...error.tail)
    renderRunSummary(
      'bad',
      `${error.code || '失败'} · 运行没起来（退出码 ${res.exitCode}）· ${total}`,
      lines,
    )
    setStatus(`${res.runId} 启动失败 ${error.code || ''}：${error.message || '原因见日志'}`)
    return
  }
  setRunTitle(`${res.runId} 结束`, `退出码 ${res.exitCode}`, 'dead')
  renderRunSummary('bad', `进程退出（退出码 ${res.exitCode}）但没有 result.json · ${total}`, res.stderrTail || [])
  setStatus(`${res.runId} 退出码 ${res.exitCode}，没有 result.json`)
}

async function pollRun() {
  if (!RUN.id) return
  let res
  try {
    res = await ppx.call('rpa.runPoll', { run_id: RUN.id, since: RUN.seen })
  } catch (error) {
    setStatus(`轮询失败 ${error.code}：${error.message}`)
    setRunRunning(false)
    return
  }
  if (!res.ok) {
    setStatus(`轮询失败 ${res.code}：${res.error}`)
    setRunRunning(false)
    return
  }
  appendEvents(res.events)
  RUN.seen = res.total
  syncActiveNode(res.events)
  if (res.running) {
    setRunTitle(
      `${res.runId} 运行中`,
      `${res.total} 条 · ${(res.elapsedMs / 1000).toFixed(1)}s`,
      'live',
    )
    RUN.timer = setTimeout(pollRun, 250)
    return
  }
  finishRun(res)
}

async function runFlow() {
  if (!currentPath || RUN.running) return
  if (isDirty() && !window.confirm('参数改动还没保存，运行的是**磁盘上**的版本。继续？')) return
  el.run.disabled = true
  RUN.id = null
  RUN.seen = 0
  RUN.activeNode = null
  RUN.pausedAtNode = null
  el.runLog.replaceChildren()
  el.runBox.hidden = false
  el.runBox.open = true
  activateDockTab('log') // 一跑就把底栏切到日志，省得用户手动找
  const t0 = performance.now()
  try {
    const res = await ppx.call('rpa.startRun', {
      path: currentPath,
      breakpoints: [...breakpoints],
    })
    if (!res.ok) {
      setRunTitle('没起来', res.code, 'dead')
      renderRunSummary('bad', `${res.code}：${res.error}`, [])
      setStatus(`运行失败 ${res.code}：${res.error}`)
      return
    }
    RUN.id = res.runId
    setRunRunning(true)
    setRunTitle(`${res.runId} 启动中`, 'live', 'live')
    // 解释器与 cwd 是「这个运行到底由谁跑、会往哪写」的证据，但塞进状态栏会把按钮挤坏；
    // 放进面板的 tooltip，想看的人鼠标一停就有。
    el.runBox.title = `解释器：${res.python}\ncwd：${res.cwd}\n产物目录：${res.runDir || res.artifacts}`
    setStatus(`${res.runId} 已启动 · pid ${res.pid}`)
    RUN.timer = setTimeout(pollRun, 80)
  } catch (error) {
    setRunTitle('没起来', error.code, 'dead')
    renderRunSummary('bad', `${error.code}：${error.message}`, [])
    setStatus(`${error.code}：${error.message}`)
  } finally {
    setRpcMs(performance.now() - t0)
    if (!RUN.running) el.run.disabled = !currentPath
  }
}

async function stopRun() {
  if (!RUN.id || !RUN.running) return
  el.stop.disabled = true
  clearTimeout(RUN.timer)
  try {
    const res = await ppx.call('rpa.cancelRun', { run_id: RUN.id })
    if (!res.ok) {
      setStatus(`停止失败 ${res.code}：${res.error}`)
      return
    }
    setStatus(`${res.runId} 已请求停止 · 退出码 ${res.exitCode}`)
    await pollRun() // 立刻收口一次，不必等下一个 tick
  } catch (error) {
    setStatus(`${error.code}：${error.message}`)
  }
}

el.run.addEventListener('click', runFlow)
el.stop.addEventListener('click', stopRun)
// 状态栏被省略号截断时，全文得有个地方看：鼠标一停就把它放进 tooltip。
// 用事件而不是在每个写入点同步，是因为 el.status.textContent 的写入点有 20 多处。
el.status.addEventListener('mouseenter', () => {
  el.status.title = el.status.textContent
})

/* 画布是同源 iframe 里的容器：dragover 不 preventDefault 就不会有 drop。 */
el.cards.addEventListener('dragover', (event) => {
  if (!hasDragPayload(event)) return
  event.preventDefault()
  event.dataTransfer.dropEffect = event.dataTransfer.effectAllowed === 'move' ? 'move' : 'copy'
  showDropHint(dragTarget(event))
})
el.cards.addEventListener('drop', async (event) => {
  if (!hasDragPayload(event)) return
  event.preventDefault()
  const payload = readDragPayload(event)
  const target = dragTarget(event)
  clearDropHint()
  if (!payload || !currentPath) return
  if (payload.mode === 'insert') await insertCommand(payload.command, target)
  else if (payload.mode === 'move') await moveCard(payload.nodeId, target)
})
el.cards.addEventListener('dragleave', (event) => {
  if (!el.cards.contains(event.relatedTarget)) clearDropHint()
})
// 拖拽结束（含被 Esc 取消、拖出窗口松手）统一清状态：元素库那套落点高亮与
// 画布那套落点提示共用这一次机会。
document.addEventListener('dragend', () => {
  clearDropHint()
  clearElemDrag()
})

el.nodeSearch?.addEventListener('input', () => {
  nodeQuery = el.nodeSearch.value
  renderCards()
})
el.cardFilters?.addEventListener('click', (event) => {
  const chip = event.target?.closest?.('.cardFilter')
  if (!chip) return
  const key = chip.dataset.filter || ''
  nodeFilter = nodeFilter === key ? '' : key
  renderCards()
})

el.save.addEventListener('click', saveParams)
el.revert.addEventListener('click', revertParams)

el.search.addEventListener('input', () => {
  const q = el.search.value.trim().toLowerCase()
  const list = q
    ? commands.filter((c) =>
      c.id.toLowerCase().includes(q) || c.label.includes(q) || namespaceLabel(c.ns).toLowerCase().includes(q))
    : commands
  renderCommands(list)
})

/* ---- 会话通道（WorkBuddy Agent 把文件推进来）----------------------------
   可选依赖：Agent 侧服务不在就静默离线，不影响本地任何功能。
   协议：workbuddy-suite/skills/workflow-studio/references/protocol.md
   - 轮询 /inbox（经 Python 侧 studio.pollSession），kind=open 就 openFlow
   - 回 opened（带 sha）+ 心跳，让 Agent 知道窗口在线、在编辑哪个文件 */

const SESSION = { since: 0, online: false, handled: new Set() }

async function pollSession() {
  try {
    const res = await ppx.call('studio.pollSession', { since: SESSION.since })
    if (!res?.ok) return
    SESSION.online = Boolean(res.online)
    SESSION.since = res.cursor ?? SESSION.since
    for (const request of res.requests || []) {
      if (request.kind !== 'open' || !request.path || SESSION.handled.has(request.id)) continue
      // 先占位再打开：openFlow 失败时返回 {ok:false, error:{code,message}}。
      // 必须把这份结构化原因回进 open-failed，否则 Agent 侧只能等到超时，原因全丢在窗口里。
      SESSION.handled.add(request.id)
      try {
        const flow = await openFlow(request.path)
        if (!flow || flow.ok === false) {
          const failure = flow?.error
          const reason = new Error(failure?.message || '窗口内打开失败')
          reason.code = failure?.code || 'INTERNAL_ERROR'
          throw reason
        }
        await ppx.call('studio.notify', {
          kind: 'opened',
          payload: { path: request.path, sha: flow.sha },
        })
      } catch (error) {
        SESSION.handled.delete(request.id)
        await ppx.call('studio.notify', {
          kind: 'open-failed',
          payload: {
            path: request.path,
            code: error?.code || null,
            message: String(error?.message || error),
          },
        })
      }
    }
  } catch {
    SESSION.online = false
  }
}

async function heartbeat() {
  if (!SESSION.online || !currentPath) return
  try {
    await ppx.call('studio.notify', { kind: 'heartbeat', payload: { path: currentPath, dirty: isDirty() } })
  } catch {
    /* 心跳失败不影响任何本地功能 */
  }
}

async function boot() {
  const t0 = performance.now()
  try {
    const info = await ppx.call('rpa.bootstrap')
    commands = info.commands
    flows = info.flows
    // 顶栏只放「看一眼就够」的短句：整条诊断串（digest/首帧/耗时）太长，
    // 在 1280 宽下会把流程下拉和按钮往右挤，全文进 tooltip。
    // 顶栏不塞诊断串：这个位置的用户价值是「刚才那步做了什么」，启动时显示
    // `catalog 111 · Python 3.13.13` 既看不懂、一操作又被顶掉。完整诊断进 tooltip。
    setStatus(
      '已就绪',
      `catalog ${info.commands.length} 条 · digest ${info.catalogDigest} · Python ${info.python}` +
        ` · 首帧→数据 ${(performance.now() - t0).toFixed(0)} ms（catalog ${info.catalogMs} ms）`,
    )
    renderCommands(commands)
    el.picker.replaceChildren(
      ...flows.map((f) => {
        const option = document.createElement('option')
        option.value = f.path
        option.textContent = f.label
        return option
      }),
    )
    el.picker.addEventListener('change', () => openFlow(el.picker.value))
    // M118：管理后台「打开流程」带 ?flow=<path> 进来，优先于默认演示流程。
    // 参数值不在列表里时补一项（比如流程是新建的、列表还没刷新），再选中它。
    // 判据沙箱里没有 location，用 globalThis 探测：缺省就当没带参，走原逻辑。
    const query = globalThis.location?.search || ''
    const requested = new URLSearchParams(query).get('flow')
    if (requested) {
      if (!flows.some((f) => f.path === requested)) {
        const option = document.createElement('option')
        option.value = requested
        option.textContent = requested
        el.picker.append(option)
        flows.push({ path: requested, label: requested })
      }
      el.picker.value = requested
      await openFlow(requested)
      return
    }
    const demo = flows.find((f) => f.path.endsWith(DEMO_FLOW_NAME))
    if (demo) {
      el.picker.value = demo.path
      await openFlow(demo.path)
    } else if (flows.length) {
      await openFlow(flows[0].path)
    }
  } catch (error) {
    setStatus(`${error.code}: ${error.message}`)
  }
}

// <pinyin-table —— 生成物，勿手改：改词表请跑 `.harness/scripts/gen_pinyin_table.py`
// 413 个音节 / 9161 条读音 / 6763 个字（GB2312 汉字，一字多音各记一条：重 zhong 与 chong 都在）
const PINYIN_GROUPS = {
  a:'吖呵啊嗄腌锕阿',ai:'乃呃呆哀哎唉嗌嗳噫埃奇嫒挨捱暧爱瑷癌皑矮砹碍艾蔼锿隘霭',an:'俺厂埯安岸干广庵按揞暗案桉氨犴盒胺谙铵鞍鹌黯',ang:'仰昂盎肮腌',
  ao:'傲凹嗷噢嚣坳奥媪岙廒懊拗敖澳熬燠獒翱聱螯袄遨鏊鏖骜鳌',ba:'伯八叭吧坝岜巴扒把拔捌捭杷湃灞爸疤笆粑罢耙芭茇菝萆跋钯霸靶魃鲅',bai:'伯佰呗啡扒拜捭排掰摆擘柏派白百稗薜败鞴',
  ban:'伴办半卑坂彬扮扳拌搬斑板版班瓣瘢癍绊舨般豳辨钣阪颁',bang:'傍帮彭旁梆棒榜浜磅绑膀蒡蚌螃谤邦镑',
  bao:'保刨剥勹包呆堡孢宝报抱暴曝瀑炮煲爆胞苞苴葆薄袍裒褒褓豹趵雹饱鲍鸨龅',bei:'俾倍北卑呗埤备孛怫悖悲惫杯波焙狈碑碚背臂菩萆葡蓓蜚被褙贝跋辈邶鐾钡陂鞴鹎',
  ben:'体坌夯奔本畚笨苯贲锛',beng:'俸傍唪嘣堋崩平抨旁榜泵甏甭绷蚌蹦迸',
  bi:'仳佛俾匕卑吡哔埤壁妣婢媲嬖币幅庇庳弊弼彼必愎拂捭敝服枇檗殍比毕毖毙泌波滗濞狴璧畀痹瞥碧秕秘笔筚箅篦肥脾臂舭芘荜荸萆蓖蔽薜虑被裨襞贲跛跸辟逼避鄙铋闭陂陛陴馥髀鼻',
  bian:'便匾卞变封弁忭扁拚汴煸砭碥稹窆笾缏编苄蝙褊贬辨辩辫边遍鞭鳊',biao:'剽婊嫖彪杓标漂灬瘭膘苞表裱鏖镖镳飑飙飚骠髟鳔',bie:'别憋扒捌撇瘪秘蔽蹩鳖',
  bin:'份傧宾彬摈斌槟殡浜滨濒玢缤膑豳镔髌鬓',bing:'丙兵冫冰屏平并拼摒枋柄槟炳燹病禀秉邴饼',
  bo:'亳伯佛剥勃募博卜啵孛帛怕拍拨搏播擗擘暴服柏檗泊波渤溥潘瀑爆玻番白百礴箔簸簿脖膊般舶艴菠菩蒲蕃薄薜蘖趵跑跛踣钵钹铂饽驳魄鲅鹁',
  bu:'不卜卟哺埔埠堡布怖拊捕晡步溥瓿簿薄补逋部醭钚钸附鞴',ca:'嚓拆擦礤蔡',cai:'彩才材猜睬菜蔡裁财踩采',can:'参孱惨惭掺残灿璨粲蚕餐骖黪',cang:'仓伧沧臧舱苍藏',
  cao:'嘈屮操曹槽漕澡糙艚艹草螬造',ce:'侧册厕恻栅测策赦',cen:'参岑涔',ceng:'僧噌增层曾蹭',cha:'刹叉喳嚓土姹察岔差捷接插搽斜杈查楂槎檫汊猹碴苴茬茶荼衩诧锸镲馇',
  chai:'侪差拆搓查柴瘥茈虿豺钗',chan:'产兔冁单厘婵嬗孱廛忏掺搀沾潺澶禅缠羼苫蒇蝉蟾觇谄谗躔铲镡阐颤馋骣',
  chang:'伥倘倡偿厂唱场娼嫦尚尝常徜怅惝敞昌昶氅淌猖畅肠苌菖裳长阊鬯鲳',chao:'剿吵嘲巢怊抄晁朝潮炒焯绰耖超钞',che:'坼宅尺屮彻扯拆掣撤斥池澈砗车',
  chen:'伧嗔堪填宸尘帘忱抻晨枕榇橙沈沉湛琛疹眈碜称肜胂臣衬谌谶趁辰郴陈龀',cheng:'丞乘净呈噌城埕塍嵊徵惩成承撑敞晟枨柽棱樘橙澄盛盯瞠秤称程蛏裎诚趟逞郢酲醒铖铛骋',
  chi:'侈傺匙叱吃哆哧啻喜嗤坻墀她媸尺弛彳抬拆拖持提搋敕斥柢池沱治炽痴瘛眙眵离移笞篪翅耻胝芪茌茬莉蚩蛇螭褫豉赤踅踟迟郗饬驰魑鸱齿',chong:'僮充冲宠崇忡憧涌潼烛盅舂艟茧茺虫酮重铳',
  chou:'丑仇俦圳妯帱惆愁扭抽揄溴畴瘳瞅稠筹绸臭踌酬雠',chu:'亍储出刍初助厨处怵憷搐杵柠楚楮樗橱涂淑滁畜矗础硫祝絮绌著蜍褚触蹰躇锄除雏黜',chua:'撮',
  chuai:'啐啜嘬揣搋膪踹',chuan:'串传喘巛川惴掾椽氚穿舛舡船踹遄钏',chuang:'创囱幢床怆疮窗舂葱闯',chui:'吹垂捶棰椎槌炊锤陲',
  chun:'唇春朐椿沌淳纯肫莼蝽蠢醇鹑',chuo:'促啜戳斫淖焯簇绰荃蔟趵踔踱躇辍辶醛龊',ci:'伺兹刺司呲嵯差慈措柴次此滋瓷疵磁祠粢糍茈茨蚝螅词赐趑辞雌鹚',
  cong:'丛从偬匆囱枞淙琮璁窗聪苁葱骢',cou:'凑奏揍族楱簇腠蔟趣辏',cu:'且促卒徂戚槭殂猝簇粗蔟趣蹙蹴酢醋',cuan:'撺攒汆爨窜篡蹲蹿镩',
  cui:'体催卒啐察崔悴摧榱毳洒淬璀瘁粹翠脆萃衰隹',cun:'存寸忖村浚皴蹲',cuo:'厝嵯差挫措搓摧撮昔最痤瘥矬磋脞蹉锉错鹾',da:'哒嗒塌塔大妲怛打搭沓疸瘩笪答耷胆褡达迭靼鞑',
  dai:'代傣呆呔埭大岱带待怠戴歹殆毒玳甙绐袋贷迨逮逯隶骀黛',dan:'丹但儋冉单啖弹忱怛惮憾担掸旦檐殚氮淡湛潭澶澹疸瘅眈石箪耽聃胆膻萏蛋蜒詹诞赕郸',
  dang:'党凼宕当挡档砀荡菪裆谠铛',dao:'佻倒刀刂到受叨啁导岛帱忉忑悼惆捣敦氘洮焘盗祷稻纛蹈道陶',de:'地底得德登的锝陟',dei:'得',
  deng:'凳噔嶝戥橙灯登瞪磴等簦蹬邓镫',di:'低勺啻嘀地坻堤娣嫡帝底弟抵提敌杓柢棣氐涤滴狄的睇砥碲笛第籴缔羝翟胝芍荻莜蒂觌诋谛蹄迪逐递逮邸镝隶骶',dia:'嗲',
  dian:'佃典坫垫埝奠巅店惦拈掂殿沾涎淀滇点玷电甸癜癫碘簟蜓踮钿阽靛颠',diao:'佻倜凋刀刁叼吊啁挑掉敦碉稠莜蜩调貂跳踔钓铞铫雕鲷鸟',
  die:'佚叠哆喋嗲垤堞揲涉渫爹牒瓞碟窒耋至蝶褶谍跌踢蹀迭鲽',ding:'丁仃叮啶奠定汀灯玎町疔盯碇耵腚葶订酊钉铤锭顶鼎',diu:'丢铥',
  dong:'东侗冬冻动咚垌岽峒恫懂栋桐氡洞甬硐筒胨胴董酮鸫',dou:'兜投抖斗痘窦窬篼蔸蚪读豆逗逾都钭陡',du:'嘟土堵妒宅度杜椟橐毒渎渡牍犊独督睹碡竺笃纛肚芏蠹读赌都镀顿髑黩',
  duan:'断椴段煅短端簖缎踹锻',dui:'兑堆对怼憝敦槌碓追镦队',dun:'俊吨囤墩敦沌炖盹盾砘礅豚趸蹲遁钝镦顿',
  duo:'兑剁咄哆哚垛堕多夺度惰捶掇揣朵杂柁棰沱缍舵裰跺踱躲酡铎陀隋驮',e:'侉俄厄叱呃哦啊啐噩垩娥婀屙峨庵恶愕扼曷歹猗疴硪胺腭苊莪萼蛤蛾讹谔轭遏邑鄂锇锷阏阿隘颚额饿鬲鳄鹅鹗',
  ei:'诶',en:'恩摁蒽',er:'二佴儿尔洱濡珥而耳贰迩铒饵鲕鸸',fa:'乏伐发垡法泛珐砝筏罚阀',fan:'凡反帆幡拚梵樊泛潘烦燔犯畈番矾繁翻范蕃藩蘩蟠袢贩蹯返钒饭',
  fang:'仿匚坊妨彷房放方枋纺肪舫芳访邡钫防鲂',fei:'匪吠啡妃废怫悱扉拂斐榧沸淝狒痱砩祓篚绯翡肥肺腓芾茇菲蜚裴诽费镄霏非飞鲱',
  fen:'份偾分匪吩坟奋奔忿愍愤扮拚棼氛汾瀵焚燔玢盼粉粪纷芬酚鲼鼢',feng:'丰俸冯凤唪奉封峰捧方枫沣泛烽疯砜缝葑蚌蜂讽逄逢酆锋风',fo:'佛',fou:'不否缶',
  fu:'不仅付伏佛俘俯傅凫副包匐呋咐哺复夫妇孚孵宓富市幅幞府弗彳怀怫扶抚拂拊掊敷斧服桴氟沸浮涪溥滏父甫砩祓福稃符绂绋缚罘肤脯腐腑腹艴芙芾苻茯莆莩菔蚨蜉蝠蝮袱覆讣负赋赙赴趺跗辅辐还郛釜阜阝附鞴馥驸鲋鳆麸黻黼',
  ga:'伽呷咖嘎噶夹尕尜尬戛旮胳轧钆',gai:'丐咳垓戤改核概汽溉盖胲芥该赅钙陔骸',gan:'个乾坩奸尴干感捍擀敢旰杆柑橄汗泔淦澉甘疳矸秆竿绀肝苷赣赶酐',
  gang:'亢伉冈刚岗戆扛抗杠港筻纲缸罡肛肮钢',gao:'告咎搞杲槁槔浩皋睾稿篙糕缟羔膏蒿藁诰郜锆镐高',
  ge:'个介仡假割可各合咯哥哿嗝噶圪塥屹戈搁搿格歌浩疙盖砝硌纥胳膈舸菏葛虼蛤袼铬镉阁隔革颌骼髂鬲鸽',gei:'给',gen:'亘哏根痕艮茛跟',
  geng:'亘亢哽埂庚更梗硬绠羹耕耿赓邢颈鲠',gong:'供公共功咣宫工巩廾弓恭拱攻杠汞珙磺红肱虹蚣蛩觥贡躬龚',gou:'佝勾句垢够媾岣彀拘构枸沟狗笱篝缑苟觏诟购遘钩鞲',
  gu:'估古告呱咕哌嘏固姑孤家崮故枯梏毂汩沽滑牯牿瓠痼皋瞽箍罟股胍臌苦菇菰蛄蛊角觚诂谷贾轱辜酤钴锢雇顾骨骰鲴鸪鹄鹘鼓',gua:'刮剐卦呱寡惴括挂栝瓜聒胍舌褂诖鸹',guai:'乖怪拐掴',
  guan:'串倌关冠官惯掼斡棺涫灌盥矜管纶罐莞菅观贯馆鳏鹳',guang:'光咣广恍桄横潢犷胱逛',
  gui:'傀刽刿匦匮哇圭妫娃宄庋归撅晷柜桂桅桧概洼炅炔瑰癸皈硅祈簋规觖诡贵跪蹶轨闺隗鬼鲑鳜龟',gun:'丨卷棍混滚磙绲衮辊鲧',
  guo:'划呙唬囗国埚崞帼掴果椁活涡猓聒虢蜮蜾蝈蠃裹过郭锅馘',ha:'吓呵哈獬虾蛤铪',hai:'亥咳咴嗨孩害氦海胲还醢骇骸',
  han:'函厂含喊寒嵌悍感憨憾捍撖撼旰旱晗汉汗泔涵淦澉瀚焊焓犴甘矸罕翰菡蚶邗邯酣阚韩顸颔鼾',hang:'吭夯巷杭桁沆炕狠狼珩绗肮航行酐颃',
  hao:'号唬嗥嚆嚎壕好妞昊毫浩濠灏皋皓睾耗蒿薅蚝豪貉郝镐颢',he:'何劾合吓呵呼和哈哧喝嗑嗬壑害揭曷核格河洽涸渴盍盒硅禾纥翮苛荷菏藿蚵蝎褐诃貉贺赫阂阖霍颌鹤',hei:'嗨嘿黑',
  hen:'哏很恨掀狠痕艮',heng:'亨哼恒桁横珩蘅行衡訇',hng:'哼',hong:'共哄宏弘汪泓洚洪港烘红荭蕻薨虹訇讧轰闳鸿黉',hou:'侯候厚后吼喉堠後猴瘊篌糇逅骺鲎',
  hu:'乎互冱呼和唬唿囫壶岵弧忽怙惚戏户戽扈护斛核槲汩沪浒湖滹烀煳狐猢琥瑚瓠祜笏糊羽胍胡芦芴苦葫虍虎蝴觳许轷醐雇鹄鹕鹘鹱',hua:'侉划劐化华叱哇哗找敌桦滑猾画砉稞花话豁铧骅',
  huai:'划喟圳坏坯徊怀槐淮踝',huan:'唤圜垸奂宦寰幻患换援擐桓欢洹浣涣漶灌焕獾环瑗痪皖眩缓缳脘萑豢还逭郇锾鬟鲩',
  huang:'凰幌徨恍惶慌晃横湟潢煌璜癀皇磺篁簧肓芒茫荒蝗蟥谎遑隍鳇黄',hui:'会卉咴哕喙回堕彗徊徽恚恢悔惠慧挥晖晦桧毁汇洄浍涣溃灰烩珲皓眭睢秽绘缋茴荟蕙虫虺蛔蟪讳诙诲贿辉隳麾',
  hun:'婚捆昆昏浑混溷珲荤诨阍馄魂',huo:'伙劐化呵和嚯壑夥惑或扮攉活火灬瓠砉祸耠获藿蠖豁货越钬锪镬霍',
  ji:'丌乩亟伎佶倚偈其冀几击剂剞卟即厝及叽吉咭哜唧圾基墼奇妓姬嫉季寂寄居屐岌嵇嵴己彐忌急悸戟戢技挤掎揖既暨期机极棋棘楫殛汲洁洎济激犄猗玑畸畿疵疾瘠瘵睽瞿矶祭积秸稷稽笄笈箕籍粢系级纪给继绩缉羁肌脊脔芨芰荠萁蒺蓟蕺藉虮蜡觊计讥记诘赍跻跽辑迹郅际隔集霁革饥骥髻鲚鲫鸡麂齐齑',
  jia:'价伽佳假加呷咖嘉嘏夏夹嫁家岬恝戛押拮挈挟揩暇架枷柙浃珈甲痂瘕稼笳胛茄荚葭蛱袈袷贾跏迦郏钾铗镓颊驾骱',
  jian:'件俭健僭兼减前剑剪咸喊囝坚奸孱尖建戋戬拣捡搛枧柬检楗槛歼毽沮浅涧渐湔溅煎牮犍犴监睑硷碱笕笺简箭箴缄缣翦肩腱舰艰茛茧荐菅蒹裥见謇谏谫贱趼践踺蹇鉴锏键间鞯饯鲣鹣',
  jiang:'僵匠奖姜将强桨江洚浆犟疆礓糨绛缰耩茳蒋虹讲豇酱降',jiao:'交佼侥僬剿叫叽咬噍嚼妖姣娇峤徼挢搅教敫校椒浇湫激焦爝狡皎矫礁窖绞缴胶脚艽茭菽蕉蛟觉角跤轿较郊酵醮铰饺骄鲛鹪',
  jie:'亥介价借假偈偕劫卩唧喈嗟圾契她姐婕孑家届差戒截担拮拾捷接揭暨杰桀桔楷概洁渴獬界疖疥皆睫砝碣祖秸竭籍结羯节芥苴藉蚧街袷解讦诘诫阶颉骱髻鲒',
  jin:'仅今劲卺吟噤堇妗尽巾廑斤晋槿津浸湛烬瑾矜禁筋紧缙肋荩衿襟觐谨赆近进金钅锦靳馑',
  jing:'井京儆兢净刭劲境婧弪径惊憬敬旌晟景晶檠氏泾獍痉睛竞竟箐粳精经肼胫腈茎荆菁蜻警迳醒镜阱青靓靖静颈鲸',jiong:'冂坷垧扃炅炯窘迥',
  jiu:'久九僦厩咎啾噍就愁揪救旧柩桕湫灸玖疚究纠臼舅蝤赳蹴酒阄韭鬏鸠鹫',
  ju:'且举仇佝俱倨具剧句告咀姐娶局居屈屦巨惧拒拘拱据掬枸柜桔椐榉榘橘沮渠炬犋狙琚疽瞿矩租窭聚苣苴莒菊菹蘧蛆裾讵趄足距踞踽车遽鄹醵钜锔锯雎鞠鞫飓驹鬻龃',
  juan:'倦卷娟捐擐桊泫涓狷甄眩眷睃绢蕊蜷蠲身鄄锩镌隽鹃',jue:'乙倔决劂厥嗟噘噱嚼孓屈崛抉掘撅攫柽桷梏橛爝爵狂獗珏矍穴绝脚蕞蕨蛙蠼觉角觖觳诀谲蹶镢',
  jun:'俊军匀卷君均峻捃旬浚狻皲睃竣筠菌訇郡钧隽骏麇龟',ka:'佧卡咔咖咯喀胩',kai:'凯剀劾喝垲岂开忾恺慨揩核楷渴溘蒈铠锎锴雉',kan:'侃凵刊勘喊坎堪嵌戡槛看瞰砍莰阚龛',
  kang:'亢伉坑奋康慷扛抗杭沆炕糠荒钪闶',kao:'尻拷搞栲槁烤犒考铐靠',ke:'克刻可呵咳喀嗑坷壳客岢恪柯棵氪渴溘珂疴盍瞌碣磕科稞窠缂苛蚵蝌课轲钶锞颏颗骒髁',kei:'刻',
  ken:'啃垠垦恳狠肯裉龈',keng:'吭坑忐硎铿',kong:'倥孔崆恐控穹空箜腔',kou:'佝刳口叩寇彀扣抠挎眍筘芤蔻',ku:'刳古哭喾圣堀库挎掘枯窟绔苦裤跨酷骷',
  kua:'侉垮夸挎胯跨髁',kuai:'会侩傀哙块快浍狯筷脍蒯郐魁',kuan:'完宽棵款髋',kuang:'兄况匡呈哐圹夼旷枉框湟狂眶矿磺筐纩诓诳贶逛邝',
  kui:'亏傀匮喟喹夔奎岿悝愦愧揆暌溃盔睽窥篑缺聩臾葵蒉蝰觖跬踩逵隗馈馗魁',kun:'卵困坤悃捆昆混琨醌锟阃髡鲲',kuo:'廓扩括栝蛞适阔',la:'剌啦喇垃拉摺旯瘌砬腊落蓝蜡辣邋',
  lai:'崃徕来涞濑癞睐籁莱赉赖铼黧',lan:'兰啉婪岚懒懔拦揽斓栏榄滥漤澜烂篮缆罱蓝褴览谰郴镧阑',lang:'啷廊朗榔浪狼琅稂羹莨蒗螂踉郎锒阆',
  lao:'佬僚劳唠姥崂捞撩栳涝潦烙牢獠痨络老耢落蓼酪醪铑铹',le:'乐了仂勒叻嘞泐肋鳓',lei:'儡勒嘞垒嫘擂檑泪漯磊类累缧羸耒肋蕾诔酹镭雷',len:'啉',leng:'冷塄愣棱楞',
  li:'丽仂位例俐俚俪傈列利力励历厉厘叻吏呖哩唳喱坜娌嫠悝戾捩李枥栎栗梨沥泣溧漓澧犁狸猁珞理璃疠疬痢砬砺砾硌礼离立笠篥篱粒粝缡罹翮苈荔莅莉蓠藜蛎蜊蠡詈跞轹逦郦醴里锂隶雳霾骊鬲鲡鲤鳢鹂黎黧',
  lia:'俩',lian:'令奁帘廉怜恋搛敛楝殓涟潋濂炼琏瞵练羸联脸膦臁苓莲蔹蠊裢裣连链镰零鲢',liang:'两亮俩凉墚惊晾梁椋粮粱良莨谅踉辆量靓魉',
  liao:'了佬僚嘹寥寮尥廖撂撩料潦燎獠疗缭聊蓼辽钌镣鹩',lie:'例冽列劣咧埒捩栗洌烈猎累膊裂趔躐邋鬣',lin:'临任凛吝啉嶙廪懔拎林檩淋琳瞵磷粼膦蔺赁躏辚遴邻霖鳞麟',
  ling:'令伶冷凌另呤囹岭怜拎柃棂棱泠灵玲瓴磷绫羚翎聆苓菱蛉酃铃陵零领鲮龄',liu:'六刘旒柳榴泖泵流浏游溜熘琉留瘤硐硫碌绺聊蓼遛鎏锍镏陆馏骝鹨',lo:'咯',
  long:'咙垄垅弄拢栊泷珑癃砻窿笼聋胧茏陇隆龙',lou:'偻喽娄嵝搂楼漏牢瘘篓耧蒌蝼镂陋露髅',
  lu:'六卢卤噜垆庐录戮掳撸栌橹氇泸渌漉潞炉璐瘳碌禄簏绿胪舻芦蓼虏角谷赂路轳辂辘逯酪镥陆露颅鲁鲈鸬鹭鹿麓',luan:'乱卵娈孪峦挛栾滦脔銮鸾',lun:'仑伦囵抡沦纶论轮',
  luo:'倮咯捋摞格椤橐泺洛漯烙猓猡珞瘰硌碌箩络罗脶荦萝落蜾螺蠃蠡袼裸跞路逻酪锣镙雒骆骡',lv:'侣偻吕屡履律捋旅榈氯滤率稆累绿缕膂虑褛铝闾驴鹿',lve:'掠率略锊',m:'呒唔',
  ma:'么吗唛嘛妈嬷抹摩杩犸玛码蚂蟆貉貊靡马骂麻麽',mai:'买劢卖咪哩唛埋派脉荬迈霾麦',man:'埋墁幔幕慢曼满漫熳瞒缦蔓蛮螨谩镘鞔颟馒鳗',mang:'忙朦氓漭盲瞢硭芒茫莽蟒邙',
  mao:'侔冒勖卯峁帽懋描旄昴毛泖牟牦猫瑁瞀矛耄耗茂茅茆蛑蝥蟊袤貌贸铆锚髦',me:'么末没麽',mei:'味坶墨妹媒媚寐嵋昧枚某梅楣每没浼湄煤猸玫眉糜美莓袂谜酶镁镅霉魅鹛',
  men:'们懑扪汶焖钔门闷鞔',meng:'勐孟懵明朦梦檬氓猛甍盟瞑瞢礞艋艨萌蒙虻蜢蟊蟒蠓锰黾',mi:'冖咪嘧宓密幂幺弥弭摩敉汨泌溟猕眯祢秘米糜糸縻脒芈蘼蜜觅谜谧辟迷醚靡麋',
  mian:'免冕冥勉娩宀棉沔泯渑湎眄眠瞑绵缅腼面黾',miao:'吵喵妙庙描杪淼渺猫眇瞄秒缈缪苗藐蜱邈鹋',mie:'乜咩咪灭篾蔑蠛',min:'岷悯愍抿敏民汶泯玟珉皿眠缗苠闵闽鳘黾',
  ming:'冥名命明暝溟皿盟瞑茗萌螟酩铭鸣',miu:'缪谬',mo:'么伯佰冒勿嘿墨嫫嬷寞帕抹摩摸摹无昧末模殁没沫漠瘼百磨秣耱脉膜茉莫蓦藐蘑蟆袜谟貉貊貌貘镆陌馍魔麽默',
  mou:'件侔厶哞婺某毋牟眸缪蛑袤谋鍪',mu:'亩仫募嘿坶墓姆姥婺幕慕拇暮木模母毪沐牟牡牧目睦穆苜莫钼',n:'哏哽唔嗯',na:'内南呐呶哪娜拿捺箬絮纳肭衲那钠镎',
  nai:'乃佴哪奈奶柰氖耐能艿萘那鼐',nan:'冉南喃囝囡楠男罱腩蝻赧难',nang:'囊囔攮曩馕',nao:'呶垴孬恼挠淖猱瑙硇脑蛲铙闹',ne:'呐呢哪疒疔讷那',nei:'内哪那馁',
  nen:'嫩恁枘',neng:'而耐能',ng:'哽唔嗯',ni:'伲你倪匿呢坭妮尼嶷怩慝拟旎昵泥溺猊睨祢腻逆铌霓鲵',nian:'埝年廿念拈捻撵碾粘蔫趁辇辗鲇鲶黏',niang:'娘酿',
  niao:'嬲尥尿溺脲茑袅鸟',nie:'乜倪哪啮嗫囡埝孽幸捏捻泥涅聂臬蘖蹑镊镍陧颞',nin:'恁您',ning:'佞冰凝咛宁年拧攘柠泞泥狞甯疑聍',niu:'妞忸扭拗牛狃纽蚴钮',
  nong:'侬农咔哝弄浓脓',nou:'耨',nu:'仅努呶奴孥帑弩怒肭胬褥驽',nuan:'暖暧濡',nuo:'傩呐哪喏娜懦挪掉搦濡糯诺那锘需',nv:'女恧狃絮胬衄钕',nve:'疟虐',
  o:'哦喔噢',ou:'偶区呕怄握欧殴沤渥瓯耦藕讴遇鸥',pa:'叭吧啪帕怕扒把杷派爬琶筢耙芭葩趴钯',pai:'俳哌啡徘拍排派湃牌脾蒎迫',
  pan:'伴判半卞叛弁彦扳拌拚攀泮潘爿片畔番皤盘盼磐繁胖般蟠袢襻蹒鄱',pang:'乓仿傍庞彭彷房方旁榜滂磅耪胖膀蒡螃逄逢',pao:'刨包匏咆庖抛抱泡炮狍疱胞脬苞袍趵跑',
  pei:'佩倍呸啡坏培妃帔掊旆沛淠肺胚艴茇蜚裴赔辔配醅锫陪霈',pen:'吩喷汾湓盆',peng:'亨傍嘭堋庄彭怦抨捧旁朋棚榜滂澎烹砰硼碰篷膨苹蓬蟛逢鹏',
  pi:'丕仳俾僻副劈匹卑吡否啤噼圮坏坯埤培媲屁帔庀庇庳扑批披拂擗枇比毗淠濞琵甓番疋疲痞痦癖皮睥砒篦纰罴脾芘苤萆蕃薜蚌蚍蜱被裨譬貔辟邳郫鄱铍陂陴霹鼙',
  pian:'便偏平扁片犏篇缏翩胼蝙褊谝蹁辨骈骗',piao:'剽嘌嫖朴殍漂瓢瞟票缥膘莩螵飘骠髟',pie:'丿撇氕瞥苤蔽',pin:'匕品姘娉嫔拚拼榀泵牝聘贫频颦',
  ping:'乒俜冯凭坪堋娉屏平枰瓶砰秤聘苹萍评鲆',po:'剖叵坡婆朴泊泺泼溥珀番皤破笸粕繁膊跛迫鄱钋钷陂霸颇魄',pou:'剖培抱掊涪瓿裒踣部',
  pu:'仆剥匍卜噗圃埔堡扑扶攴攵普暴曝朴氆浦溥濮瀑璞甫脯苻莆菩葡蒲谱蹼铺镤镨',
  qi:'七丌乞亓亟企伎俟偈其凄切刺勤吃启吱嘁器圻奇契妻宿屺岂岐崎己弃忮忾恝憩戚技抵挈揭支旗期杞柒栖桤棋槭欹欺歧气汔汽沏泣淇溪漆琦琪甭畦畸砌碛示祁祈祺稽綦綮绮缉耆脐芑芪荠萁萋葺蕲蛴蜞讫起趿蹊迄逗颀骐骑鳍麒齐',
  qia:'卡咭客恰挈掐洽疴葜袷髂',qian:'乾仟佥倩凵前千堑寨岍嵌忏悭愆慊扦掮搴撖柑椠欠歉浅涔湔潜牵犍筋签箝纤缱肷腱芊芡茜荨虔褰谦谴赶迁遣钎钤钱钳铅阡骞黔',
  qiang:'丬呛哐墙嫱强戕戗抢控枪樯炝爿箐羌羟腔蔷蜣襁跄跫锖锵镪',qiao:'乔侨俏削劁壳峤峭巧悄愀愁憔招捎搞撬敫敲校桥樵橇毳焦瞧硗硝窍缲翘茭荞蕉诮谯跤跷醮锹雀鞒鞘',
  qie:'且伽切唼喋契妾婕怯惬慊挈捷沏渫漆砌窃箧脞茄蕺趄郄锲',qin:'亲侵勤吣嗪噙堇寝廑揿擒槿檎沁浸溱琴矜禽秦芩芹蓁螓衾衿覃钦锓',
  qing:'亲倩倾卿圊声庆情擎晴檠氢氰清磬箐精綮罄胜苘蜻謦请轻青顷鲭黥',qiong:'琼穷穹筇芎茕蛩跫邛銎鞠',qiu:'丘仇俅囚团巯惆愀楸氽求泅湫犰球秋糗艽虬蚯蝤裘赇逑遒邱邺酋馗鳅鼽龟',
  qu:'劬区去取句娶屈岖巨戌曲朐枸氍渠璩癯瞿磲祛苣蕖蘧蛆蛐蜡蠼衢觑诎趋趣躯遽阒鞠鞫驱鸲麴黢龋',quan:'串全券劝卷圈圳悛拳拴权栓桊泉犬犭獾畎痊筌绻荃蜷诠辁醛铨颧鬈',
  que:'却屈悫攉榷炔猎瘸确缺舄芍觳阕阙雀鹊',qun:'群裙蹲逡遁麇',ran:'冉染然燃苒蚺髯',rang:'嚷壤攘瓤禳穰让',rao:'娆扰桡绕荛饶',re:'偌喏惹热若',
  ren:'人亻仁仞任儿刃壬妊忍恁稔纫荏葚衽认轫韧饪',reng:'仍戎扔穰耳艿',ri:'日',rong:'冗容嵘戎榕溶熔狨绒肜茸荣蓉蝾融隔',rou:'揉柔糅肉蹂鞣',
  ru:'乳儒入嚅如孺月汝洳溽濡缛肉茹蓐薷蠕褥襦辱铷需颥',ruan:'朊濡软阮需',rui:'兑内枘瑞睿芮蕊蕤蚋锐',run:'润闰',ruo:'偌弱惹溺箬芮若',
  sa:'仨卅挲撒檫洒脎萨蔡趿飒',sai:'噻塞思腮赛鳃',san:'三伞叁散毵糁霰馓',sang:'丧嗓搡桑磉颡',sao:'哨埽嫂扫搔梢燥瘙缫缲臊骚鳋',se:'啬塞寨槭泣涩瑟穑色铯',
  sen:'森洒',seng:'僧',sha:'傻刹厦哈唼啥嗄噎挲接杀杉歃沙煞痧砂纱莎裟铩霎鲨',shai:'晒筛色酾',
  shan:'儋删剡单善埏姗嬗山彡扇掸掺擅杉栅檀汕潸澹煽珊疝禅缮膳膻舢芟苫蟮衫讪赡跚邓鄯钐闪陕骟髟鳝',shang:'上伤商垧墒尚晌殇汤熵绱裳觞赏',
  shao:'削劭勺召哨少招捎搜杓梢溲潲烧稍笤筲绍艄芍苕蛸裢邵鞘韶',she:'佘厍奢射慑折拾揲摄歙涉滠猞畲睫碟社舌舍蛇蛞设赊赦邪麝',shei:'谁',
  shen:'什伸信参吲呻哂娠婶审慎抻椹沈深渖渗湛甚申矧砷神糁绅肾胂莘葚蜃诜谂身震',sheng:'丞乘冼剩升圣垩声姓媵嵊晟渑牲生甥甸盛省眚笙绳胜',
  shi:'世事什仕似使侍势匙十史唑嗜嘘噬埘堤士失始实室寺尸屎峙市师式弑彖恃拭拾挈提斯施时是柿殖氏汁液湿炻狮矢石示礻筮耆肢舍舐莳蓍虱蚀螫视誓识试诗谥豉豕贳赫轼适逝郝酾释铈食饣饰驶鲥鲺',
  shou:'兽受售守寿手扌授收熟狩瘦绶艏首',shu:'书俞倏叔售嗽塾墅姝娶孰属庶恕戍抒揄摅数暑曙术朱束杼枢树梳殊殳毹沭涑淑漱澍熟疋疏秫竖纾署腧舒荼菽蔬薯蜀豫赎输述透野除黍鼠',
  shua:'刷唆唰涮耍',shuai:'帅摔率甩蟀衰',shuan:'拴栓汕涮踹闩',shuang:'双孀泷淙爽霜',shui:'水氵睡税说谁',shun:'俊吮巛巡恂盾瞬舜顺',
  shuo:'勺嗍嗽妁搠数朔杓槊溯濯烁硕蒴说铄',si:'丝以伺似俟兕厕厮厶台司咝嗣嘶四姒寺已巳徙思撕斯析死汜泗澌祀祠私笥糸纟缌耜肄肆菥蛳锶雉食饲驷鸶',
  song:'凇宋崧嵩忪怂悚松淞竦耸菘讼诵送颂',sou:'叟嗖嗽嗾搜擞敕族涑溲瞍艘薮螋锼飕馊',su:'俗僳嗉嗖塑夙宿愫搬涑溯稣簌粟素缩肃苏蓿蔌觫诉谡速酥',suan:'撰狻算蒜酸',
  sui:'尿岁彗濉燧眭睢碎祟穗粹绥荽莎蓑虽谇遂邃隋随隧髓',sun:'孙损榫狲笋荪跣隼飧餐',suo:'些唆唢嗍嗦娑所抄挲桫梭沙琐睃索缩羧莎蓑衰逡锁霍',
  ta:'他哈嗒塌塔太她它挞搭榻沓溻漯獭趿踏蹋达遢铊闼鳎',tai:'台呔大太态抬汰泰炱肽胎能苔薹跆邰酞钛骀鲐',
  tan:'但叹坍坛坦弹忐探摊昙檀毯沈淡湛滩潭澹炎炭痰瘫碳胆舔蕈袒覃谈谭贪郯钽锬镡',tang:'倘傥唐堂塘帑惝搪棠樘汤淌溏烫瑭糖羰耥膛螗螳趟躺醣铴镗饧',
  tao:'叨啕套姚挑掏桃洮涛淘滔焘绦萄讨跳逃陶韬饕鼗',te:'匿式忑忒慝特铽',tei:'忒',teng:'滕疼腾藤誊',
  ti:'体倜剃剔啼嚏堤屉弟悌惕折提是替梯涕狄睇绨缇肆荑裼踢蹄达逖醍锑题鹈',tian:'佃典吞嗔填天忝恬掭栝殄沾添滇甜田甸町畋腆舔苫蚕蚺钿阗',
  tiao:'佻啁姚挑条桃眺祧稠窕笤粜苕蜩调超跳踔迢髫鲦龆',tie:'占帖怙萜蝶贴铁餮',ting:'亭停厅听奠婷庭廷挺梃汀烃町艇莛葶蜓铤霆',
  tong:'仝佟侗僮同嗵垌峒彤恫恸恿捅桐桶洞潼痛瞳砼硐童筒统艟茼通酮重铜',tou:'亠偷头愉投透逗钭骰',tu:'余兔凸吐图土堍屠徒杜涂秃突荼菟跌途酴钍',tuan:'团彖抟揣敦湍疃痪税',
  tui:'弟忒推煺税脱腿蜕褪追退颓',tun:'吞吨吴囤屯敦暾氽沌炖窀肫臀褪豚逐饨',tuo:'乇他佗唾坨妥它庹惰托拓拖柁柝椭橐池沱沲砣税箨脱舄蛇跎迤酡铊陀隋驮驼魄鸵鼍',
  wa:'佤哇娃娲挖洼瓦腽蛙袜鞋',wai:'外夭崴歪',wan:'万丸免剜园娩婉完宛弯惋挽晚朊湾烷玩琬畹皖碗箢纨绾脘腕芄莞菀蔓蜿豌顽',wang:'亡匡妄尢往忘惘方旺望枉汪王皇网罔芒辋魍',
  wei:'为于伟伪位倭偎卫危味唯喂囗围圩堤委威娓尉尾崴嵬巍帏帷微惟慰有未机桅沩洧涠渭潍炜煨熨猗猥猬玮畏痿眭睢立纬维胃艉芟苇荽萎葳蔚薇诿谓軎违逶遗闱阢隈隗隹韦韪魏鲔',
  wen:'免刎吻娩愠文昧殁汶温玟璺瘟眼稳笏紊纹蚊问闻阌限雯',weng:'嗡壅瓮翁蓊蕹',wo:'倭卧喔嗌夭媪幄我挝握斡杌沃涡渥瘟硪窝肟莴蜗龌',
  wu:'乌五亡仡仵伍侉侮兀务勿午吴吾呒呜唔喔圬坞妩婺寤屋巫庑忤怃恶悟戊捂於旄无晤杌梧武毋母污浯渥焐物牾痦瞀笏舞芜芴蜈蝥诬误迕邬鋈钨阢雾骛鹉鹜鼯',
  xi:'习僖兮卤吸咦咭唏喜嘻夕奚媳嬉屎屣嵇希席徙息悉惜戏撕既昔晰曦析栖樨檄欷歙汐洒洗浠淅溪烯熄熙熹牺犀猎玺皙矽硒禊禧稀穸粞系细羲翕腊膝舄舾茜菥葸蓰蜥蜴螅蟋袭裼褶西觋蹊郄郗醯铣锡阋隙隰饩鼷',
  xia:'下侠假匣厦吓呀呷呼哧唬嗄嗑夏岈峡押斜暇柙歃毳狎狭瑕瘕瞎硖罅葭虾辖遐霞黠',
  xian:'仙先冼县咸妗娴嫌宪寰岘弦彡慊捍掀探显暹氙洒洗涎濂燹猃献现痫省矣碱祆筅籼纤线羡肩腺舷苋莶藓蚬衔见贤跣跹酰铣锨锬闲限险陷霰馅鲜鹇黹',
  xiang:'乡亨享像厢向响巷庠想攘橡洋湘相祥箱缃翔舡芗葙蟓襄详象镶降项飨饷香骧鲞',
  xiao:'佼俏削叟号呼咻哓哨哮唬啸嚣姣孝宵小崤捎搜效晓枭枵校梢消淆潇爻狡硝笑筱箫绡肖胶芍茭萧蛸逍销霄骁魈',
  xie:'些亵偕写勰协卸叶唏喈契屑廨懈挟接携摺撷斜桔械楔榍榭歇歙汁泄泻渫溉瀣燮獬眭绁缬耶胁苴薤蝎蟹血解谐谢豫跬躞迦邂邪隰鞋颉骱鲑',xin:'信囟寻心忄忻新昕欣款歆芯莘薪衅辛鑫锌镡馨',
  xing:'兴刑型姓幸形性悻惺擤星杏猩省研硎胜腥荇荥行邢醒陉饧',xiong:'兄凶匈宪汹熊胸能芎雄',xiu:'休修咻嗅宿岫庥朽溴煦秀绣羞臭莠袖貅锈馐髹鸺',
  xu:'于休余勖叙吁呼咻嘘圩墟姐婿序徐怵恤戌旭旮朐栩洫浒溆煦畜盱砉糈絮绪续肷胥芋蓄蓿虚许诩邪酗醑雩需须顼馘',
  xuan:'亘儇券喧宣悬揎撰擐旋昕暄暖楦泫洵涓渲滋漩炫煊玄璇痃癣眩碹绚萱谖轩选铉镟',xue:'削哮噱嚯学泶炔穴薛血谑踅雪靴鳕',
  xun:'勋埙寻峋巡巽徇循恂悛旬曛梭殉汛洒洵浔浚潭熏狻獯窨荀荤荨蕈薰训讯询迅逊逡遁郇醺鑫驯鲟',ya:'丫亚伢压吖吾呀哑垭娅岈崖御押揠札桠歇氩涯牙琊疋痖睚砑碣芽蚜衙讶轧迓邪雅鸦鸭',
  yan:'严但俨俺偃兖剡厂厌厣咽唁埏埯堰奄妍嫣宴岩崦巡广庵延彦恹掩揞晏檐殷氤沿洇涎淡淫淹湮滟演炎烟焉焰焱燕狠琰癌盐眼研砚筵罨羡胭腌艳芫菸蔫蜒衍覃言讠谚谳赝趼郾鄢酽铅闫阉阎阏阽雁颜餍验魇鼹',
  yang:'仰佯养央徉怏恙扬昂映杨样殃氧泱洋漾炀烊疡痒秧羊英蛘阳鞅鸯',yao:'么佻侥吆咬夭妖姚尧崤崾幺幼徭徼揄摇曜杳洮淫瀹爻珧瑶由疟窈窑繇约耀肴腰舀药要谣轺遥邀钥铫陶鳐鹞',
  ye:'业也冶叶咽喝噎墅夜射拽掖揞揲揶斜晔曳椰洇涂液烨爷耶腋荼谒邪邺野铘靥页',
  yi:'一丿义乙也亦亿仡以仪伊佗佚佾依倚刈劓医印台叹听呓咦咿嗌噎噫圪圯坨埸壹夕失夷奇奕姨姬它宜射尾屹峄崎嶷已巳异弈弋彝役忆怠怡怿悒意懿抑挹掎揖搋施旖易椅欹殪毅汽沂泄洫渫溢漪焉焱熙熠犄猗疑疙疫痍瘗癔益眙矣硪移绎缢羡羿翊翌翳翼肄胰臆舣艺艾苡荑薏蚁蛇蛾蜴衣衤袂裔议译诒诣谊贻轶迤迭逸遗邑酏钇铱镒镱隶雉颐食饴驿黝黟',
  yin:'众印吟听吲喑因圻垠垦堙壹夤姻寅尹币廴引殷氤沂洇淫湛湮潭烟狺瘾窨胤芩茚茵荫蚓言鄞铟银阴隐霪音饮龈',
  ying:'哩哽嘤央婴媵嬴应影撄映景楹樱滢潆瀛瑛璎甸瘿盈硬缨罂膺英茔荥荧莹莺萤营萦蓥蝇赢迎逞郢颍颖鹦鹰',yo:'哟唷育',
  yong:'佣俑勇咏喁墉壅容庸恿慵拥永泳涌用甬痈臃臾蕹蛹踊遇邕镛雍饔鳙',you:'优佑侑卣又友右叹呦囿坳奥宥尢尤幼幽忧悠扰揄攸有柚油泅游牖犹猷由疣繇聱莜莠莸蚰蚴蝣蝤诱邮酉釉铀铕鱿黝鼬',
  yu:'与予于亏伛余俞俣吁吾唷喁喻噢圄圉圩域奥妤妪娱宇宛寓屿峪崛嵛庾御愈愉愚懊或拗揄於昙昱栩梧榆欤欲毓毹汩浴淤渔渝澳煜煨熨燠狱狳玉王瑜瘀瘐盂禹禺窬窳竽粥纡羽聿肀育腧腴臾舁舆舒芋苑菀菸萸蓣蔚虞蜍蜮蝓衙裕觎誉语谀谕谷豫迂逾遇郁钰阈隅雨雩预饫馀驭鬻鱼鹆鹬龉',
  yuan:'允元冤原员咽园圆圜垣垸塬媛宛怨愿捐掾援橼沅涓渊源爰猿瑗畹眢穿箢缘芫苑螈袁辕远阮院鸢鸳鼋',yue:'乐刖哕囝块妁岳悦曰月栎樾瀹粤约蜕蠖说越跃钥钺阅龠',
  yun:'云允匀员均媪孕宛尹怨恽愠昀晕殒氲温熨狁瘟盾筠纭耘芸苑菀蕴运郓郧酝陨韫韵',za:'匝咂咋咱啐嘁扎拶杂砸籴',zai:'仔再哉在宰崽才栽灾甾载',
  zan:'咱拶攒昝暂涔湔瓒簪糌赞趱錾',zang:'奘戕脏臧葬藏赃驵',zao:'凿唣噪早枣槽澡灶燥皂窖糟草藻蚤躁造遭',ze:'仄侧则咋啧帻择措昃柞泽稷笮箦舴责赜迮',zei:'贼',
  zen:'僭怎谮',zeng:'增憎曾甑综缯罾赠锃',zha:'乍册吒咋咤哆哳喋喳怍扎插揸札柞查栅楂榨渣渫炸痄眨砟笮膪苴蚱蜡诈轧铡闸馇齄',zhai:'侧债宅寨度择摘斋柴疵瘵砦祭窄翟膪豸',
  zhan:'占孱展崭战搌斩旃栈毡沾湔湛澶盏瞻站粘绽蘸袒詹谵躔辗醮颤',zhang:'丈仉仗嫜嶂帐幛张彰掌杖樟涨漳獐璋瘴章胀蟑账鄣障',
  zhao:'佻兆召啁嘲找招昭晁朝桃棹沼淖濯照爪着笊罩肇著蚤诏赵钊',zhe:'乇哲嘀堵庶折摺斥柘浙着磔者耷著蔗蛰蜇螫褚褶谪赭辄辙这遮锗陬鹧',zhei:'这',
  zhen:'侦唇圳坫填帧慎戡振斟朕枕桢椹榛浈溱滇珍甄畛疹真砧祯稹箴缜胗臻蓁诊贞赈趁轸针镇阵震鸩鼎',zheng:'丁丞争奠峥帧征徵怔承拯挣政敞整正狰町症睁瞠筝蒸证诤趟郑钲铮鲭',
  zhi:'之伎侄值制卮只吱咫址埃埴夂峙帙帜彘徵志忮恃执抵指挚掷摭支旨昵智枝枳栀栉桎植止殖氏氐汁治滞炙痔痣直知砥示祁祉祗秩积稚窒絷纸织置耆职肢胝脂膣至致芝芷蛭蜘觯识豸质贽趾跖踬踯轵轾郅酯陟雉骘鸷黹',
  zhong:'中仲众冢夂忠忪潼盅种童终肿舂舯董蚣螽衷踵重钟锺',zhou:'侏倜周咒啁啄喙妯宙州帚扭昼柚注洲皱碡祝籀粥繇纣绉肘育胄舟舳荮诌轴逐酎骤鬻',
  zhu:'丶主之予伫住侏助嘱宁属庶拄斗朝术朱杼柠柱株楮槠橥泞注洙渚潴澍炷烛煮猪珠疰瘃瞩祝竹竺筑箸翥舳苎茁茱著蚰蛀蛛褚诛诸贮躅逐逗邾铢铸阻除驻麈',zhua:'抓挝爪',zhuai:'拽转',
  zhuan:'专传啭巽撰沌湍砖篆赚转颛馔',zhuang:'僮壮奘妆幢庄憧戆撞桩状艟装',zhui:'坠垂惴揣椎槌缀缒致萑赘追锥隧隹骓',zhun:'准屯敦淳盹窀肫胗谆',
  zhuo:'倬勺卓啄啜拙捉擢斫杓桌棹浊浞涿淖濯灼焯琢着禚箸缴肫茁著蕞诼趵踔躅酌镯',zi:'事仔兹吱呲咨姊姿子字孜孳嵫恣柴梓次淄渍滋滓甾疵眦秭笫籽粢紫缁耔自茈觜訾谘赀资趑辎锱髭鲻龇',
  zong:'从偬宗总枞棕粽纵综腙踪鬃',zou:'奏揍族楱诹走趣邹鄹陬驺鲰',zu:'俎卒啐嘁姐族槭沮淬祖租组苴菹诅足蹴镞阻',zuan:'撮攥纂缵赚躜钻',
  zui:'咀嘴堆摧撮最罪羧蕞觜醉',zun:'奠尊撙樽蹲遵鳟',zuo:'乍佐作做凿唑嘬坐左座怍挫撮昨柞琢砟祚笮胙迮酢醋阼',
}
// </pinyin-table>

boot()
// 会话轮询先于首帧数据也无妨：open 请求会等 boot 完成后由 handled/异常路径兜住，
// 更重要的是 Agent 排队的请求最迟 1.4s 后一定会被看到。
setInterval(pollSession, 1400)
setInterval(heartbeat, 5000)
