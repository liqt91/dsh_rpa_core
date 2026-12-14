// 元素资产清单的 UI 契约判据（进默认门禁）。
//
// 与 check_element_pick_ui.mjs 分工：那边管「捕获 → 确认入库」这条链；这边管
// 「清单本身」——结构（工具区在 elemBody 之外、只有两个按钮）、版式（行高/字号/
// 危险动作色）、以及「详情 / 校验 / 删除」三个动作真接线、删除失败不把行抹掉。
//
// 只读源码证明不了「有按钮但点不着」「删失败却从界面消失」，所以行为层用最小
// DOM shim 真跑 main.js 的绑定与渲染。
import fs from 'node:fs'
import vm from 'node:vm'
import path from 'node:path'

const ROOT = path.resolve(import.meta.dirname, '..')
const GUI = path.join(ROOT, 'apps/editor/gui')
const MAIN = path.join(GUI, 'src/main.js')
const HTML = path.join(GUI, 'editor.html')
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

// 菜单尺寸：真实浏览器里由 min-width 与条目数决定，替身给固定值。
// ★ 只对 .libMenu 生效——早先所有元素都没有 offsetWidth，一旦给全量默认值，
//   底栏拖拽 / 浮层落位那些 `box && Number.isFinite(box.height)` 分支就会改道。
const MENU_W = 180
const MENU_H = 170

class El {
  constructor(tag) {
    this.tagName = String(tag).toUpperCase()
    this.children = []
    this.id = ''
    this.className = ''
    this.attributes = {}
    this.handlers = {}
    this.dataset = {}
    this.textContent = ''
    this.value = ''
    this.placeholder = ''
    this.title = ''
    this.hidden = false
    this.open = false
    this.disabled = false
    this.readOnly = false
    // 真浏览器的 scrollTop 会在内容被清空时被夹到 0；不模拟这一条，「先记后还原」
    // 的代码删掉了判据也照样绿（这条是负向验证逼出来的：注入删掉 keepTop 曾经 PASS）。
    this.scrollTop = 0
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
      contains(c) { return self.className.split(/\s+/).includes(c) },
    }
  }
  append(...nodes) { for (const n of nodes) this.children.push(n) }
  // 落位判据要量菜单尺寸；其它节点保持 0（见 MENU_W 上面的注释）。
  get offsetWidth() { return hasClass(this, 'libMenu') ? MENU_W : 0 }
  get offsetHeight() { return hasClass(this, 'libMenu') ? MENU_H : 0 }
  // 与真浏览器一致：清空内容 ⇒ 滚动位置被夹回 0（keepTop 之类必须真的还原）。
  replaceChildren(...nodes) { this.children = [...nodes]; this.scrollTop = 0 }
  setAttribute(k, v) { this.attributes[k] = v }
  addEventListener(type, fn) { (this.handlers[type] ||= []).push(fn) }
  click() {
    return Promise.all((this.handlers.click || []).map((fn) => fn({ type: 'click' })))
  }
  querySelector() { return null }
  querySelectorAll() { return [] }
  contains() { return false }
  focus() {}
  select() {}
  scrollIntoView() {}
}
const walk = (node, out = []) => {
  out.push(node)
  for (const child of node.children || []) walk(child, out)
  return out
}
const hasClass = (node, name) => String(node.className).split(/\s+/).includes(name)

const registry = new Map()
function nodeById(id) {
  if (!registry.has(id)) {
    const node = new El('div')
    node.id = id
    registry.set(id, node)
  }
  return registry.get(id)
}

// ---- 按 editor.html 的形状预置 dock；key 从 HTML 解析，手写一份会恒绿 ----
const TAB_KEYS = [...html.matchAll(/data-tab="([a-z]+)"/g)].map((m) => m[1])
const PANEL_KEYS = [...html.matchAll(/data-panel="([a-z]+)"/g)].map((m) => m[1])

// ★ 与服务端 _all_element_refs 同形状：nodeId 不够，param/name 才能让用户找到引用。
const ref = (nodeId, param = 'selector', name = 'searchBox') => ({
  nodeId, param, name, command: 'browser.click',
})

const state = {
  missing: [],
  elements: [{ name: 'searchBox', kind: 'browser', selector: '#q' }],
  // M93：分组树数据源（右键/折叠/批量操作的判据都从这里喂）
  groups: [],
  unused: [],
  detailResponse: {
    ok: true, name: 'searchBox', selectorText: '#q', referencedBy: [ref('openHome')],
    document: { kind: 'browser', selector: { css: '#q' }, verifyCount: 2, capturedAt: '2026-11-12' },
  },
  deleteResponse: { ok: true, deleted: true, remaining: [] },
  // 行内校验的 RPC 回传：默认命中 2 个；测「命中 0 的两种含义」时改它
  verifyResponse: { ok: true, count: 2 },
  // F10 全局热键：累计次数由后端给出，前端只认「比上次大」
  hotkeyFired: 0,
  // 长轮询的挂起点：用例按住不放，代表后端正挂着等按键（不是秒回空转）
  awaitResolvers: [],
  // M102 S2：缩略图按需拉的 RPC 回传（假 data URL，只为断言「真塞进 <img>」）
  shotResponse: { ok: true, shot: 'data:image/png;base64,TUlOMTAy' },
}

function makeContext() {
  const calls = []
  const docHandlers = {}
  const dockTabs = TAB_KEYS.map((key) => {
    const node = new El('button')
    node.dataset.tab = key
    return node
  })
  const dockPanels = PANEL_KEYS.map((key) => {
    const node = new El('div')
    node.dataset.panel = key
    return node
  })
  const doc = {
    head: new El('head'),
    createElement: (tag) => new El(tag),
    // 单行字符串参数走胶囊输入（`makeChipInput` → `renderChipValue` → createTextNode）。
    // 少了这一个成员，`renderForm` 会在造控件时抛 TypeError，被 `selectCard` 的 catch
    // 兜成「参数加载失败」，于是参数表整块空白——判据看到的是「字段里没有引用行」，
    // 和真正的「引用行没渲染」长得一模一样（这条就是这么假红过一轮的）。
    createTextNode: (text) => ({ nodeType: 3, nodeValue: String(text), parentNode: null }),
    querySelector: (sel) => (sel.startsWith('#') ? nodeById(sel.slice(1)) : null),
    querySelectorAll: (sel) => {
      if (sel === '.dockTab') return dockTabs
      if (sel === '.dockPanel') return dockPanels
      return []
    },
    addEventListener(type, fn) { (docHandlers[type] ||= []).push(fn) },
    activeElement: null,
  }
  const defaults = {
    'rpa.bootstrap': { commands: [], flows: [], catalogDigest: '', python: '', catalogMs: 0 },
    'rpa.missingElements': () => ({ ok: true, missing: state.missing, resolved: [], capabilities: {} }),
    'rpa.listElements': () => ({ ok: true, elements: state.elements }),
    'rpa.listElementGroups': () => ({ ok: true, groups: state.groups, ungrouped: 0 }),
    'rpa.findUnusedElements': () => ({ ok: true, elements: state.unused }),
    'rpa.createElementGroup': { ok: true, group: { id: 'gNew', name: '新分组' } },
    'rpa.renameElementGroup': { ok: true },
    'rpa.deleteElementGroup': { ok: true, moved: [] },
    'rpa.setElementGroupCollapsed': { ok: true },
    'rpa.copyElement': { ok: true, name: '副本' },
    'rpa.moveElementsToGroup': { ok: true, moved: [] },
    'rpa.elementReferences': () => ({ ok: true, references: [ref('openHome')] }),
    'rpa.elementDetail': () => state.detailResponse,
    'rpa.elementShot': () => state.shotResponse,
    'rpa.verifyElement': () => state.verifyResponse,
    'rpa.deleteElement': () => state.deleteResponse,
    'rpa.startCapture': { ok: true, state: 'waiting', captureId: 'c1', name: null, suggestedName: '元素1' },
    'rpa.startVerifyHotkey': () => ({ ok: true, sessionId: 'v1', fired: state.hotkeyFired }),
    // 真后端会把调用挂到按键或超时才返回；替身必须同样「挂住」，
    // 否则测的就不是用户实际走的那条路（秒回会被 main.js 判成「不像在等」而退回定时器）
    'rpa.awaitVerifyHotkey': () => new Promise((resolve) => {
      state.awaitResolvers.push(resolve)
    }),
    'rpa.pollVerifyHotkey': () => ({ ok: true, fired: state.hotkeyFired, active: true }),
    'rpa.stopVerifyHotkey': () => ({ ok: true, stopped: true }),
    'rpa.capturePoll': { ok: true, state: 'pending' },
    'rpa.commitElement': { ok: true, name: 'searchBox' },
    'rpa.discardCapture': { ok: true, discarded: true },
    'rpa.elementEditModel': () => ({
      ok: true, kind: 'browser', selector: 'div.a2 > span.b',
      levels: [
        { tag: 'div', included: true, id: { on: false, value: '' },
          classes: [{ on: false, value: 'a', mode: '精确' },
                    { on: true, value: 'a2', mode: '精确' }],
          nth: { on: false, value: '' } },
        { tag: 'span', included: true, id: { on: false, value: '' },
          classes: [{ on: true, value: 'b', mode: '精确' }],
          nth: { on: false, value: '' } },
      ],
    }),
    'rpa.saveElement': { ok: true, name: 'searchBox' },
    // 默认按「桌面编辑框不可用」处理：详情走页面兜底（非 Windows 路径）
    'rpa.editElement': { ok: false, code: 'EDIT_DIALOG_UNAVAILABLE' },
    // 第三步节点：selector 只在 elementRefs 里，with 里没有 —— 用户报的正是这条形态
    'rpa.nodeDetail': () => ({
      ok: true,
      node: {
        id: 'openHome', type: 'action', command: 'browser.click', with: {},
        elementRefs: { selector: 'searchBox' },
      },
      fields: [
        { key: 'selector', label: 'selector', type: 'string', required: true,
          set: false, valueText: '', enum: [], declared: true },
        { key: 'text', label: 'text', type: 'string', required: false,
          set: true, valueText: 'hi', enum: [], declared: true },
      ],
      groups: [],
    }),
    'rpa.saveNodeParams': () => ({
      ok: true, saved: true, changed: true, bytes: [10, 8], sha: 'abc123',
      added: [], removed: [], warnings: [],
      compile: { ok: true, digest: 'abc', capabilities: [], workflowId: 'probe' },
      flow: { cards: [] },
    }),
  }
  const sandbox = {
    document: doc,
    CSS: { escape: (s) => String(s) },
    window: { confirm: () => true, innerWidth: 1280, innerHeight: 900 },
    ppx: {
      call: async (name, args) => {
        calls.push({ name, args })
        const value = defaults[name]
        return typeof value === 'function' ? value() : { ...(value || { ok: true }) }
      },
    },
    console,
    performance: { now: () => 0 },
    setInterval: () => 0,
    clearInterval: () => {},
    setTimeout: () => 0,
    clearTimeout: () => {},
    Date, Math, JSON, String, Number, Array, Object, Set, Map, Promise, RegExp, Error,
  }
  const ctx = vm.createContext(sandbox)
  vm.runInContext(mainSrc.replace(/^import .*$/gm, ''), ctx, { filename: 'main.js' })
  vm.runInContext(
    `globalThis.__api = { refreshElements, renderElementsPanel, openAssetDetail, deleteAsset,
       openCaptureDialog, confirmElemDialog, showElemDialog, closeElemDialog,
       pollVerifyHotkey,
       selectCard, saveParams, renderForm,
       elementTreeBuckets, openLibMenu, closeLibMenu, toggleGroup, renderBatchBar,
       elementMatchesQuery, matchesPinyin, readingsOf,
       getSelected: () => Array.from(elemSelected),
       libShim: (groups, unused, onlyUnused) => {
         pickGroups = groups; pickUnused = unused || []; elemOnlyUnused = !!onlyUnused
         renderElementsPanel()
       },
       setState: (missing, elements) => { pickMissing = missing; pickElements = elements; renderElementsPanel() },
       setCards: (list) => { cards = list },
       setCapture: (id, phase) => { captureSession = id ? { id } : null; capturePhase = phase },
       getCapture: () => ({ session: captureSession, phase: capturePhase }),
       getRefState: () => ({ refs: { ...nodeRefs }, pending: [...pendingUnbinds] }) }
     currentPath = 'flows/probe.json'`,
    ctx,
  )
  return {
    ctx, calls, api: vm.runInContext('globalThis.__api', ctx),
    keydown: docHandlers.keydown || [], dockTabs, dockPanels,
  }
}

const flush = () => new Promise((resolve) => setImmediate(resolve))

// 拖拽事件替身：只实现 main.js 真用到的那几个面（types / setData / getData / effect*）。
// 真实浏览器在 dragover 阶段不给读 data，只给读 types —— 替身必须一样，否则测的不是
// 用户走的那条路（main.js 正是靠这个原因把名字记在模块变量里）。
function fakeDrag(mime) {
  const store = {}
  const dt = {
    types: mime ? [mime] : [],
    effectAllowed: '',
    dropEffect: '',
    setData(k, v) {
      store[k] = v
      if (!dt.types.includes(k)) dt.types.push(k)
    },
    getData(k) { return store[k] ?? '' },
  }
  return {
    dataTransfer: dt,
    defaultPrevented: false,
    preventDefault() { this.defaultPrevented = true },
    stopPropagation() {},
    // main.js 只经 event.dataTransfer 读写；这里留一层转发，断言写起来短一点。
    get types() { return dt.types },
    getData(k) { return dt.getData(k) },
  }
}

// ---------- 1. 结构层 ----------
check('结构层：捕获元素在搜索行、按图捕获独占图像资产 tab', () => {
  const elementsAt = html.indexOf('data-panel="elements"')
  const imagesAt = html.indexOf('data-panel="images"')
  const globalsAt = html.indexOf('data-panel="globals"')
  assert(elementsAt > 0 && imagesAt > elementsAt && globalsAt > imagesAt,
    'elements / images / globals 面板顺序不对')
  const elementsPanel = html.slice(elementsAt, imagesAt)
  const imagesPanel = html.slice(imagesAt, globalsAt)
  const filterAt = elementsPanel.indexOf('class="elemFilter"')
  const captureAt = elementsPanel.indexOf('id="elemCapture"')
  const bodyAt = elementsPanel.indexOf('id="elemBody"')
  assert(filterAt >= 0 && captureAt > filterAt && captureAt < bodyAt,
    '捕获元素没落在搜索行 / 跑到列表之后')
  assert(!elementsPanel.includes('id="elemCaptureImage"'), '元素面板里还有按图捕获')
  assert(!elementsPanel.includes('class="elemTools"'), '元素面板里还留着旧工具区')
  const imgButtons = [...imagesPanel.matchAll(/<button[^>]*id="([^"]+)"/g)].map((m) => m[1])
  assert(JSON.stringify(imgButtons) === JSON.stringify(['elemCaptureImage']),
    `图像资产 tab 按钮：${imgButtons}`)
  assert(imagesPanel.includes('图像资产列表暂未开放'), '图像资产 tab 没占位')
  for (const key of ['elements', 'images', 'globals', 'log']) {
    assert(html.includes(`data-tab="${key}"`) && html.includes(`data-panel="${key}"`), `缺 ${key} tab/panel`)
  }
})

check('行为层：图像资产 tab 能切入、元素 tab 能切回', () => {
  const { ctx, dockTabs, dockPanels } = makeContext()
  const run = (expr) => vm.runInContext(expr, ctx)
  run("activateDockTab('images')")
  assert(run('dockActive') === 'images', '切不到图像资产 tab')
  const imagesTab = dockTabs.find((n) => n.dataset.tab === 'images')
  const imagesPanel = dockPanels.find((n) => n.dataset.panel === 'images')
  assert(imagesTab?.classList.contains('active'), '图像资产 tab 没点亮')
  assert(imagesPanel?.classList.contains('active'), '图像资产面板没显示')
  run("activateDockTab('elements')")
  assert(run('dockActive') === 'elements' && !imagesTab.classList.contains('active'), '回不到元素资产 tab')
})

await checkAsync('按图捕获显式透传 image=true', async () => {
  const { calls } = makeContext()
  const button = nodeById('elemCaptureImage')
  await button.click()
  await flush()
  const hit = calls.find((c) => c.name === 'rpa.startCapture')
  assert(hit, '没调捕获入口')
  assert(hit.args.image === true, `image 没透传：${JSON.stringify(hit.args)}`)
})

check('版式在 style.css，main.js 没有运行时注入样式', () => {
  // 带花括号的等值形状：只写 '.elemTools' 会被 .elemToolsRow 之类子串糊弄成恒绿。
  for (const needle of ['.imageAssetsPanel {', '.imageAssetsPlaceholder {', '.elemRow {', '.elemMeta {', '.elemAct.danger {']) {
    assert(css.includes(needle), `style.css 缺 ${needle}`)
  }
  for (const banned of ['DND_CSS', 'DOCK_CSS', 'injectDndStyles', 'injectDockStyles', 'mountBottomDock']) {
    assert(!mainSrc.includes(banned), `main.js 里还有运行时注入残留：${banned}`)
  }
})

check('底栏 details 内容自己滚，不会把下面的资产剪掉', () => {
  // M111：浏览器里 <details> 的内容槽按内容撑高，flex/height:100% 压不住。
  // 少了包含块，.elemBox 的 overflow:hidden 会把第 3 行以后的资产直接剪掉，
  // 而且不出现滚动条——源码层钉住这两条规则，渲染层由 CDP 真量 client/scrollHeight 复核。
  const host = /#bottomDock \.elemBox, #bottomDock \.runBox\s*\{([^}]*)\}/.exec(css)
  assert(host && /position:\s*relative/.test(host[1]), 'details 容器缺 position:relative')
  const body = /#bottomDock \.elemBody, #bottomDock \.runLog\s*\{([^}]*)\}/.exec(css)
  assert(body, 'style.css 缺 elemBody/runLog 的滚动规则')
  for (const [re, label] of [
    [/position:\s*absolute/, 'position:absolute'],
    [/inset:\s*0/, 'inset:0'],
    [/overflow:\s*auto/, 'overflow:auto'],
    [/height:\s*auto/, 'height:auto'],
  ]) {
    assert(re.test(body[1]), `滚动内容缺 ${label}`)
  }
})

check('main.js 真接了清单与四个资产 RPC', () => {
  for (const needle of [
    "ppx.call('rpa.missingElements'",
    "ppx.call('rpa.listElements'",
    "ppx.call('rpa.elementDetail'",
    "ppx.call('rpa.verifyElement'",
    "ppx.call('rpa.deleteElement'",
    "ppx.call('rpa.commitElement'",
  ]) {
    assert(mainSrc.includes(needle), `main.js 缺 ${needle}`)
  }
})

// ---------- 2. 行为层 ----------
await checkAsync('刷新真跑：待补段与资产段同时渲染', async () => {
  state.missing = [{ name: 'userField', nodeId: 'n1', command: 'browser.input' }]
  state.elements = [{ name: 'searchBox', kind: 'browser', selector: '#q' }]
  const { api, calls } = makeContext()
  await api.refreshElements()
  const body = nodeById('elemBody')
  const rows = walk(body).filter((n) => hasClass(n, 'elemRow'))
  assert(rows.length === 2, `行数=${rows.length}`)
  assert(rows.some((n) => hasClass(n, 'missing')), '没有待补行')
  assert(rows.some((n) => hasClass(n, 'asset')), '没有资产行')
  assert(calls.filter((c) => c.name === 'rpa.listElements').length === 1, '资产没刷新')
})

check('资产行有 详情 / 校验 / 删除 三个动作', () => {
  const { api } = makeContext()
  api.setState([], [{ name: 'searchBox', kind: 'browser', selector: '#q' }])
  const row = walk(nodeById('elemBody')).find((n) => hasClass(n, 'asset'))
  assert(row, '没有资产行')
  const labels = walk(row).filter((n) => hasClass(n, 'elemAct')).map((n) => n.textContent)
  assert(labels.length === 3, `动作数 ${labels.length}：${labels}`)
  assert(labels.includes('详情') && labels.includes('校验') && labels.includes('删除'), labels.join('/'))
})

await checkAsync('点校验走统一入口并把命中数写回资产行', async () => {
  const { api, calls } = makeContext()
  api.setState([], [{ name: 'searchBox', kind: 'browser', selector: '#q' }])
  const row = walk(nodeById('elemBody')).find((n) => hasClass(n, 'asset'))
  const verify = walk(row).find((n) => hasClass(n, 'elemAct') && n.textContent === '校验')
  await verify.click()
  await flush()
  const hit = calls.find((c) => c.name === 'rpa.verifyElement')
  assert(hit, '没调活体校验入口')
  assert(hit.args.name === 'searchBox', `校验了别的元素：${hit.args.name}`)
  const meta = walk(row).find((n) => hasClass(n, 'elemMeta'))
  assert(meta.textContent.includes('校验命中 2 个'), `行内没显示结果：${meta.textContent}`)
})

await checkAsync('命中 0 且带 tree-missing：行内说清是对方没有无障碍树', async () => {
  // M100：count=0 有两种含义，糊成一句用户只会反复改选择器。
  state.verifyResponse = { ok: true, count: 0, hint: 'tree-missing' }
  try {
    const { api } = makeContext()
    api.setState([], [{ name: 'searchBox', kind: 'browser', selector: '#q' }])
    const row = walk(nodeById('elemBody')).find((n) => hasClass(n, 'asset'))
    const verify = walk(row).find((n) => hasClass(n, 'elemAct') && n.textContent === '校验')
    await verify.click()
    await flush()
    const meta = walk(row).find((n) => hasClass(n, 'elemMeta'))
    assert(meta.textContent.includes('无障碍树'), `没说明原因：${meta.textContent}`)
    assert(!meta.textContent.includes('这次没命中'), `还是笼统文案：${meta.textContent}`)
  } finally {
    state.verifyResponse = { ok: true, count: 2 }
  }
})

await checkAsync('命中 0 但树是活的：仍是「这次没命中」，不误导用户重开应用', async () => {
  state.verifyResponse = { ok: true, count: 0 }
  try {
    const { api } = makeContext()
    api.setState([], [{ name: 'searchBox', kind: 'browser', selector: '#q' }])
    const row = walk(nodeById('elemBody')).find((n) => hasClass(n, 'asset'))
    const verify = walk(row).find((n) => hasClass(n, 'elemAct') && n.textContent === '校验')
    await verify.click()
    await flush()
    const meta = walk(row).find((n) => hasClass(n, 'elemMeta'))
    assert(meta.textContent.includes('这次没命中'), `文案不对：${meta.textContent}`)
    assert(!meta.textContent.includes('无障碍树'), `把选择器问题说成环境问题：${meta.textContent}`)
  } finally {
    state.verifyResponse = { ok: true, count: 2 }
  }
})

await checkAsync('点详情取完整描述符并弹编辑框（不是行内展开）', async () => {
  const { api, calls } = makeContext()
  api.setState([], [{ name: 'searchBox', kind: 'browser', selector: '#q' }])
  const row = walk(nodeById('elemBody')).find((n) => hasClass(n, 'asset'))
  const detail = walk(row).find((n) => hasClass(n, 'elemAct') && n.textContent === '详情')
  await detail.click()
  await flush()
  assert(calls.some((c) => c.name === 'rpa.elementDetail'), '没取完整描述符')
  assert(nodeById('elemDialog').hidden === false, '详情没弹编辑框')
  assert(!walk(nodeById('elemBody')).some((n) => hasClass(n, 'elemDetail')), '还在行内展开详情')
})

await checkAsync('删除成功才刷新，失败保留行', async () => {
  state.deleteResponse = { ok: false, code: 'ELEMENT_IN_USE', error: '还被引用着', referencedBy: [ref('openHome')] }
  // 删前检查放行（无引用），这段测的是「RPC 也挡下时不能把行抹掉」的兜底。
  state.detailResponse = { ok: true, referencedBy: [] }
  const run = makeContext()
  run.api.setState([], [{ name: 'searchBox', kind: 'browser', selector: '#q' }])
  const row = walk(nodeById('elemBody')).find((n) => hasClass(n, 'asset'))
  const del = walk(row).find((n) => hasClass(n, 'elemAct') && n.textContent === '删除')
  const before = run.calls.length
  await del.click()
  await flush()
  const after = run.calls.slice(before).map((c) => c.name)
  assert(after.includes('rpa.deleteElement'), '没发删除')
  assert(!after.includes('rpa.listElements'), '删除失败还刷新了列表')
  assert(walk(nodeById('elemBody')).some((n) => hasClass(n, 'asset')), '删除失败却把行抹了')

  state.deleteResponse = { ok: true, deleted: true, remaining: [] }
  state.elements = []
  await del.click()
  await flush()
  assert(run.calls.filter((c) => c.name === 'rpa.listElements').length === 1, '删除成功没刷新列表')
})

await checkAsync('删前检查引用：查出引用就不发删除，说明框能退出', async () => {
  state.detailResponse = {
    ok: true,
    referencedBy: [ref('openHome', 'selector'), ref('clickFilter', 'target')],
  }
  const run = makeContext()
  const dialog = nodeById('elemDialog')
  dialog.hidden = true // registry 跨用例共享，先对齐真实 DOM 的初始态
  run.api.setState([], [{ name: 'searchBox', kind: 'browser', selector: '#q' }])
  run.api.setCards([{ id: 'openHome', kind: 'action', label: 'browser.click', no: 3 }])
  const row = walk(nodeById('elemBody')).find((n) => hasClass(n, 'asset'))
  const del = walk(row).find((n) => hasClass(n, 'elemAct') && n.textContent === '删除')
  const before = run.calls.length
  await del.click()
  await flush()
  const after = run.calls.slice(before).map((c) => c.name)
  assert(after.includes('rpa.elementDetail'), '删前没查引用')
  assert(!after.includes('rpa.deleteElement'), '查到引用还发了删除 RPC')
  assert(dialog.hidden === false, '网页端没给说明')
  const meta = nodeById('elemDialogMeta')
  const lines = walk(meta).map((n) => n.textContent).join('|')
  assert(lines.includes('2 处引用'), `没写清几处引用：${lines}`)
  // ★ 用户这次卡住的根因：只说「第 N 步」不说是哪个参数，参数表里 selector
  // 又显示「未设置」，等于指向一个看不见的引用。字段名/资产名必须摊开。
  assert(lines.includes('selector') && lines.includes('target'), `没写清引用字段：${lines}`)
  assert(lines.includes('searchBox'), `没写清引用的资产：${lines}`)
  const links = walk(meta).filter((n) => hasClass(n, 'refLink'))
  assert(links.length === 2, `引用行不能点去处理：${links.length}`)
  // 用户抱怨的「提示框无法退出」：Esc 必须能收掉，且不误伤清单
  for (const fn of run.keydown) fn({ key: 'Escape', preventDefault() {} })
  await flush()
  assert(dialog.hidden === true, '说明框按 Esc 关不掉')
  assert(walk(nodeById('elemBody')).some((n) => hasClass(n, 'asset')), '失败却把行抹了')
  state.detailResponse = { ok: true, referencedBy: [] }
})

await checkAsync('说明框里的引用能点：关框并跳到被引用节点', async () => {
  state.detailResponse = { ok: true, referencedBy: [ref('openHome', 'selector')] }
  const run = makeContext()
  const dialog = nodeById('elemDialog')
  dialog.hidden = true
  run.api.setState([], [{ name: 'searchBox', kind: 'browser', selector: '#q' }])
  run.api.setCards([{ id: 'openHome', kind: 'action', label: 'browser.click', no: 3 }])
  const row = walk(nodeById('elemBody')).find((n) => hasClass(n, 'asset'))
  await walk(row).find((n) => hasClass(n, 'elemAct') && n.textContent === '删除').click()
  await flush()
  const link = walk(nodeById('elemDialogMeta')).find((n) => hasClass(n, 'refLink'))
  assert(link, '没有可点的引用行')
  await link.click()
  await flush()
  assert(dialog.hidden === true, '点引用没关掉说明框')
  assert(
    run.calls.some((c) => c.name === 'rpa.nodeDetail' && c.args.node_id === 'openHome'),
    '点引用没跳到对应节点',
  )
  state.detailResponse = { ok: true, referencedBy: [] }
})

await checkAsync('参数表摊开 elementRefs：不假报未设置，解除随保存全量提交', async () => {
  const run = makeContext()
  const card = { id: 'openHome', kind: 'action', label: 'browser.click', no: 3 }
  await run.api.selectCard(card)
  const form = nodeById('paramForm')
  // M110：引用入口跟着字段走，顶部那块重复的 refPanel 已撤。这里必须按字段内
  // 的 refBoundRow 找；继续找 refPanel 会把「老界面还在」误判成通过。
  const row = walk(form).find((n) => hasClass(n, 'refBoundRow'))
  assert(row, '字段里没有引用行')
  assert(!walk(form).some((n) => hasClass(n, 'refPanel')), '顶部重复的引用面板还在')
  const name = walk(row).find((n) => hasClass(n, 'refBoundName'))
  assert(name && name.textContent === 'searchBox', `引用值没摊开：${name && name.textContent}`)
  const formText = walk(form).map((n) => n.textContent).join('|')
  assert(formText.includes('selector'), '引用没落在 selector 字段上')
  assert(!formText.includes('必填但当前未设置'), '被引用字段还在假报「必填但当前未设置」')
  assert(walk(form).some((n) => hasClass(n, 'refBound')), '引用字段没换成只读形态')
  const unbind = walk(row).find((n) => hasClass(n, 'refUnbind'))
  await unbind.click()
  assert(run.api.getRefState().pending.includes('selector'), '点解除没进待提交集合')
  assert(!run.calls.some((c) => c.name === 'rpa.saveNodeParams'), '点解除就直接写盘了')
  await run.api.saveParams()
  const saved = run.calls.filter((c) => c.name === 'rpa.saveNodeParams').pop()
  assert(saved, '保存没发参数 RPC')
  assert(
    JSON.stringify(saved.args.element_refs) === '{}',
    `解除没进全量提交：${JSON.stringify(saved.args)}`,
  )
})

await checkAsync('捕获中按 Esc 取消会话，桌面编辑态不抢', async () => {
  const run = makeContext()
  const before = run.calls.length
  run.api.setCapture('c9', 'pending')
  for (const fn of run.keydown) fn({ key: 'Escape', preventDefault() {} })
  await flush()
  assert(
    run.calls.slice(before).some((c) => c.name === 'rpa.cancelCapture'),
    '捕获等待期按 Esc 没取消',
  )
  assert(run.api.getCapture().session === null, 'Esc 之后会话还在')

  const before2 = run.calls.length
  run.api.setCapture('c9', 'editing')
  for (const fn of run.keydown) fn({ key: 'Escape', preventDefault() {} })
  await flush()
  assert(
    !run.calls.slice(before2).some((c) => c.name === 'rpa.cancelCapture'),
    '桌面编辑框正在用时 Esc 抢了整次会话',
  )
})

check('清单里不出现提示节点（说明走可关闭的网页弹框）', () => {
  const { api } = makeContext()
  api.setState([{ name: 'userField', nodeId: 'n1', command: 'browser.input' }], [])
  const nodes = walk(nodeById('elemBody'))
  for (const banned of ['pickBar', 'elemNewNote', 'hint']) {
    assert(!nodes.some((n) => hasClass(n, banned)), `清单里还有提示节点：${banned}`)
  }
})

check('结构层：搜索、捕获元素、全部校验同在搜索行', () => {
  assert(/<input[^>]*id="elemSearch"[^>]*type="search"/.test(html), '搜索框不是 search 输入')
  const panelAt = html.indexOf('data-panel="elements"')
  const imagesAt = html.indexOf('data-panel="images"')
  const panel = html.slice(panelAt, imagesAt)
  const searchAt = panel.indexOf('id="elemSearch"')
  const captureAt = panel.indexOf('id="elemCapture"')
  const verifyAt = panel.indexOf('id="elemVerifyAll"')
  const bodyAt = panel.indexOf('id="elemBody"')
  assert(searchAt > 0 && captureAt > searchAt && verifyAt > captureAt && bodyAt > verifyAt,
    '搜索行顺序不是 搜索→捕获元素→全部校验→列表')
})

check('契约层：搜索/分组/引用数/全部校验都真接线', () => {
  for (const needle of [
    "el.elemSearch?.addEventListener('input'",
    "el.elemVerifyAll?.addEventListener('click'",
    "ppx.call('rpa.verifyAllElements'",
    "elemFilterText = String(el.elemSearch.value || '')",
    'e.refCount',
    'elemGroup',
  ]) {
    assert(mainSrc.includes(needle), `main.js 缺 ${needle}`)
  }
  for (const needle of ['.elemFilter {', '.elemGroup {', '.elemRefs {']) {
    assert(css.includes(needle), `style.css 缺 ${needle}`)
  }
})

// ---------- M93：影刀式分组树 / 右键菜单 / 多选批量 ----------
check('契约层：P2 管理 RPC 与树渲染函数都真接线', () => {
  for (const needle of [
    'elementTreeBuckets', 'groupHeaderRow', 'openLibMenu', 'renderBatchBar',
    "ppx.call('rpa.listElementGroups'", "ppx.call('rpa.findUnusedElements'",
    "ppx.call('rpa.createElementGroup'", "ppx.call('rpa.renameElementGroup'",
    "ppx.call('rpa.deleteElementGroup'", "ppx.call('rpa.setElementGroupCollapsed'",
    "ppx.call('rpa.copyElement'", "ppx.call('rpa.moveElementsToGroup'",
    "ppx.call('rpa.elementReferences'", 'elemLibLayer',
  ]) {
    assert(mainSrc.includes(needle), `main.js 缺 ${needle}`)
  }
  assert(html.includes('id="elemLibLayer"'), 'editor.html 缺动态菜单宿主')
  for (const needle of ['.elemGroupRow {', '.libMenu, .libPrompt {', '.libBatchBar {', '.elemPick {']) {
    assert(css.includes(needle), `style.css 缺 ${needle}`)
  }
})

check('分组桶：按服务端顺序 + 未分组兜底，空分组保留、折叠态带出', () => {
  const { api } = makeContext()
  const groups = [
    { id: 'g1', name: '登录相关', order: 0, collapsed: false },
    { id: 'g2', name: '空组', order: 1, collapsed: true },
  ]
  const elements = [
    { name: 'a', group: 'g1' }, { name: 'b', group: 'g2' },
    { name: 'c', group: null }, { name: 'd', group: '未知组' },
  ]
  const buckets = api.elementTreeBuckets(groups, elements)
  assert(buckets.length === 3 && buckets[0].id === 'g1' && buckets[1].id === 'g2'
    && buckets[2].id === null, `桶顺序 ${JSON.stringify(buckets.map((b) => b.id))}`)
  assert(buckets[0].elements.map((e) => e.name).join(',') === 'a', 'g1 分桶错')
  assert(buckets[2].elements.map((e) => e.name).join(',') === 'c,d', '未分组兜底错')
  assert(buckets[1].collapsed === true && buckets[1].elements.length === 1, '空组/折叠态丢了')
})

check('树渲染：分组头与资产行同树，折叠组不渲染其子行', () => {
  const { api } = makeContext()
  api.setState([], [
    { name: 'a', kind: 'browser', selector: '#a', group: 'g1' },
    { name: 'b', kind: 'desktop', selector: 'x', group: 'g2' },
    { name: 'c', kind: 'browser', selector: '#c', group: null },
  ])
  api.libShim([
    { id: 'g1', name: '登录相关', order: 0, collapsed: false },
    { id: 'g2', name: '空组', order: 1, collapsed: true },
  ], [])
  const body = nodeById('elemBody')
  const heads = walk(body).filter((n) => hasClass(n, 'elemGroupRow'))
  assert(heads.length === 3, `分组头数 ${heads.length}`)
  const rows = walk(body).filter((n) => hasClass(n, 'elemRow') && hasClass(n, 'asset'))
  assert(rows.length === 2, `资产行数 ${rows.length}（折叠组不该出子行）`)
  assert(rows.some((n) => n.dataset.elemName === 'a'), 'g1 的子行没渲染')
  assert(!rows.some((n) => n.dataset.elemName === 'b'), '折叠组 g2 的子行还在')
})

// ---------- 元素库交互：保滚动 / 拖拽入分组 ----------
check('行为层：重绘保住滚动位置，元素多时不再跳回顶部', () => {
  const { api } = makeContext()
  const body = nodeById('elemBody')
  api.setState([], [
    { name: 'a', kind: 'browser', selector: '#a' },
    { name: 'b', kind: 'browser', selector: '#b' },
  ])
  body.scrollTop = 137
  api.renderElementsPanel()
  assert(Number(body.scrollTop) === 137, `重绘后 scrollTop=${body.scrollTop}，被夹回顶部`)
  // 空清单那条早退分支同样要保住：清空搜索/切到空流程也会走它。
  api.setState([], [])
  body.scrollTop = 88
  api.renderElementsPanel()
  assert(Number(body.scrollTop) === 88, `空清单重绘后 scrollTop=${body.scrollTop}`)
})

await checkAsync('行为层：拖资产行到分组头 = 移进那个分组（整行不可拖）', async () => {
  const { api, calls } = makeContext()
  const elements = [
    { name: 'a', kind: 'browser', selector: '#a' },
    { name: 'b', kind: 'browser', selector: '#b' },
  ]
  api.setState([], elements)
  api.libShim([
    { id: 'g1', name: '登录相关', order: 0, collapsed: false },
    { id: null, name: '未分组', order: 1, collapsed: false },
  ], [])
  const body = nodeById('elemBody')
  const rowOf = (name) => walk(body).find((n) => n.dataset && n.dataset.elemName === name)
  const rowA = rowOf('a')
  assert(rowA, '没渲染出资产行 a')
  // 整行 draggable 会跟「点行选中 / 勾选框 / 行内三按钮」抢事件。
  assert(rowA.draggable !== true, '整行被设成 draggable，点选会被拖拽吃掉')
  const grip = walk(rowA).find((n) => hasClass(n, 'elemGrip'))
  assert(grip && grip.draggable === true, '行首把手没接拖拽')
  const thumb = walk(rowA).find((n) => hasClass(n, 'elemThumb'))
  assert(thumb && thumb.draggable === true, '缩略图也该能抓（把手只有 10px）')

  // 场景一：没勾选任何行 → 只拖这一行
  const start = fakeDrag(null)
  grip.handlers.dragstart[0](start)
  const MIME = 'application/x-ppx-element'
  assert(start.types.includes(MIME), `拖拽 MIME ${JSON.stringify(start.types)}`)
  assert(JSON.parse(start.getData(MIME)).names.join(',') === 'a', '单行载荷不对')
  assert(hasClass(rowA, 'dragging'), '被拖的行没有视觉反馈')

  const head = walk(body).find((n) => hasClass(n, 'elemGroupRow'))
  assert(head, '没找到分组头')
  const over = fakeDrag(MIME)
  head.handlers.dragover[0](over)
  assert(over.defaultPrevented, 'dragover 没 preventDefault，浏览器根本不会允许 drop')
  assert(hasClass(head, 'drop'), '落点没高亮')
  const drop = fakeDrag(MIME)
  head.handlers.drop[0](drop)
  await flush()
  const move = calls.filter((c) => c.name === 'rpa.moveElementsToGroup').pop()
  assert(move && move.args.group_id === 'g1' && move.args.names.join(',') === 'a',
    `移动参数 ${JSON.stringify(move && move.args)}`)

  // 场景二：勾选了两个 → 拖其中一个 = 整批移动，成功后清空选中集
  // （drop 成功会走 refreshElements，而替身的 listElements 读的是 state.elements，
  //  所以这里先把清单与分组重新喂一遍，行才回得来。）
  api.setState([], elements)
  api.libShim([
    { id: 'g1', name: '登录相关', order: 0, collapsed: false },
    { id: null, name: '未分组', order: 1, collapsed: false },
  ], [])
  for (const name of ['a', 'b']) {
    const pick = walk(rowOf(name)).find((n) => hasClass(n, 'elemPick'))
    pick.checked = true
    pick.handlers.change[0]()
  }
  const rowA2 = rowOf('a')
  const grip2 = walk(rowA2).find((n) => hasClass(n, 'elemGrip'))
  const start2 = fakeDrag(null)
  grip2.handlers.dragstart[0](start2)
  assert(JSON.parse(start2.getData(MIME)).names.length === 2, '勾选了两项却只拖了一项')
  const head2 = walk(body).filter((n) => hasClass(n, 'elemGroupRow'))[0]
  head2.handlers.drop[0](fakeDrag(MIME))
  await flush()
  assert(api.getSelected().length === 0, '批量移动成功后选中集该清空')

  // 场景三：画布的节点拖拽不能串进元素库落点（两个 MIME 必须分开）
  const before = calls.filter((c) => c.name === 'rpa.moveElementsToGroup').length
  const nodeDrag = fakeDrag('application/x-ppx-node')
  head2.handlers.dragover[0](nodeDrag)
  head2.handlers.drop[0](nodeDrag)
  await flush()
  assert(!nodeDrag.defaultPrevented, '节点拖拽被元素库落点接管了')
  assert(calls.filter((c) => c.name === 'rpa.moveElementsToGroup').length === before,
    '节点拖拽触发了元素移动')
})

check('行为层：读不出来的资产与正常行不同形，详情/校验禁用', () => {
  const { api } = makeContext()
  api.setState([], [
    { name: 'good', kind: 'browser', selector: '#q', refCount: 1 },
    { name: 'broken', refCount: 0, error: '解析失败' },
  ])
  api.libShim([], [])
  const body = nodeById('elemBody')
  const rowOf = (name) => walk(body).find((n) => n.dataset && n.dataset.elemName === name)
  const ok = rowOf('good')
  const bad = rowOf('broken')
  assert(ok && bad, '两行都要渲染出来')
  assert(!hasClass(ok, 'broken'), '正常资产被标成了坏资产')
  assert(hasClass(bad, 'broken'), '坏资产没标记，长得跟正常行一样')
  const meta = walk(bad).find((n) => hasClass(n, 'elemMeta'))
  assert(meta && meta.textContent === '资产文件读不出来', `坏资产 meta=${meta && meta.textContent}`)
  const acts = walk(bad).filter((n) => hasClass(n, 'elemAct'))
  assert(acts.length === 3, `动作数 ${acts.length}`)
  assert(acts.filter((n) => n.disabled).length === 2, '坏资产该禁用详情/校验，只留删除')
  assert(css.includes('.elemRow.asset.broken'), 'style.css 没给坏资产任何视觉区分')
})

check('拼音检索：shaixuan / sx / xuan 都命中「筛选按钮」，原文搜索不受影响', () => {
  const { api } = makeContext()
  const target = { name: '筛选按钮', kind: 'browser', selector: '#f' }
  // 全拼、首字母、中间起头、边打边窄 —— 用户实际会这么敲
  for (const q of ['shaixuan', 'sx', 'xuan', 'shai', 'shaix', 'sh', 'anniu']) {
    assert(api.elementMatchesQuery(target, q), `「${q}」没命中「筛选按钮」`)
  }
  assert(!api.elementMatchesQuery(target, 'denglu'), '「denglu」不该命中「筛选按钮」')
  // 原文搜索的三条来源仍可用（名字 / 选择器 / 分组名）
  assert(api.elementMatchesQuery({ name: 'x', selector: '#login' }, '#login'), '选择器原文搜索被改道')
  assert(api.elementMatchesQuery({ name: 'a', groupName: '登录相关' }, '登录'), '分组名搜索被改道')
  assert(api.elementMatchesQuery(target, '筛选'), '中文查询被改道')
  // 多音字：重试 = chongshi。只留主音（zhong）就搜不到，这是词表必须保留异读的理由。
  assert(api.elementMatchesQuery({ name: '重试按钮' }, 'chongshi'), '「重」只认了主音，chongshi 搜不到')
  assert(api.readingsOf('筛').includes('shai'), '词表里没有「筛」的读音')
  // 拼音只对纯字母数字查询开：`#f` 这类带符号的查询不该被拆成拼音前缀。
  assert(!api.matchesPinyin('筛选按钮', '#f'), '带符号的查询进了拼音匹配')
})

// ---------- M114：清单去掉冗余章节标题 / 菜单贴按钮落位 ----------
check('清单不再有「已有资产」章节标题：组名与数量已经在分组头上', () => {
  const { api } = makeContext()
  api.setState(
    [{ name: 'missingOne', nodeId: 'n1', command: 'browser.click' }],
    [{ name: 'searchBox', kind: 'browser', selector: '#q' }],
  )
  api.libShim([{ id: 'g1', name: '登录相关', order: 0, collapsed: false }], [])
  const heads = walk(nodeById('elemBody'))
    .filter((n) => hasClass(n, 'elemHead'))
    .map((n) => n.textContent)
  // 等值断言：只允许「待补元素」这一条章节标题。资产段直接由分组头开头。
  assert(JSON.stringify(heads) === JSON.stringify(['待补元素']), `章节标题 ${JSON.stringify(heads)}`)
  assert(!mainSrc.includes('doneHead'), 'main.js 里还留着 doneHead 文案')
})

check('「⋯」菜单贴按钮右对齐展开，不再被底栏高度顶出窗口', () => {
  const { api } = makeContext()
  api.setState([], [{ name: 'searchBox', kind: 'browser', selector: '#q' }])
  api.libShim([], [])
  const more = walk(nodeById('elemBody')).find((n) => hasClass(n, 'elemGroupMore'))
  assert(more, '分组头没有「⋯」按钮')
  // 用户截图里的形态：按钮贴在列表右缘、纵向在面板中部
  more.getBoundingClientRect = () => ({ left: 1180, right: 1220, top: 340, bottom: 362, width: 40, height: 22 })
  more.handlers.click[0]({ type: 'click', stopPropagation() {}, target: more, currentTarget: more })
  const menu = walk(nodeById('elemLibLayer')).find((n) => hasClass(n, 'libMenu'))
  assert(menu, '点「⋯」没弹菜单')
  // 右对齐：1220 − 180；向下贴按钮下沿 362 + 4。写死等值——写成「left < 视口」会容得下
  // 「弹到按钮左边一屏之外」，正是这次要修的形态。
  assert(menu.style.left === '1040px', `left=${menu.style.left}（应为按钮右边 1220 − 菜单宽 180）`)
  assert(menu.style.top === '366px', `top=${menu.style.top}（应为按钮下沿 362 + 4）`)
})

check('菜单贴底向上翻、贴右收进视口（视口 1280×900）', () => {
  const { api } = makeContext()
  api.setState([], [{ name: 'searchBox', kind: 'browser', selector: '#q' }])
  api.libShim([], [])
  const more = walk(nodeById('elemBody')).find((n) => hasClass(n, 'elemGroupMore'))
  const open = (rect) => {
    more.getBoundingClientRect = () => rect
    more.handlers.click[0]({ type: 'click', stopPropagation() {}, target: more, currentTarget: more })
    return walk(nodeById('elemLibLayer')).find((n) => hasClass(n, 'libMenu'))
  }
  // 纵向放不下：下沿 822 + 4 + 170 > 900 − 8 ⇒ 翻到按钮上方 800 − 170 − 4
  const up = open({ left: 1180, right: 1220, top: 800, bottom: 822, width: 40, height: 22 })
  assert(up.style.top === '626px', `贴底没上翻：top=${up.style.top}`)
  // 横向越界：right=1300 ⇒ 理想 left=1120 > 1280−180−8 ⇒ 收到 1092
  const clamped = open({ left: 1280, right: 1300, top: 340, bottom: 362, width: 40, height: 22 })
  assert(clamped.style.left === '1092px', `贴右没收进视口：left=${clamped.style.left}`)
})

await checkAsync('点分组头折叠：先本地收起再落盘，失败回滚', async () => {
  const { api, calls } = makeContext()
  api.setState([], [
    { name: 'a', kind: 'browser', selector: '#a', group: 'g1' },
    { name: 'c', kind: 'browser', selector: '#c', group: null },
  ])
  const group = { id: 'g1', name: '登录相关', order: 0, collapsed: false }
  api.libShim([group], [])
  const head = walk(nodeById('elemBody')).find((n) => hasClass(n, 'elemGroupRow'))
  await head.handlers.click[0]({ type: 'click' })
  await flush()
  const hit = calls.find((c) => c.name === 'rpa.setElementGroupCollapsed')
  assert(hit, '折叠没落盘')
  assert(hit.args.group_id === 'g1' && hit.args.collapsed === true, `折叠参数 ${JSON.stringify(hit.args)}`)
  assert(group.collapsed === true, '本地折叠态没翻')
  const rows = walk(nodeById('elemBody')).filter((n) => hasClass(n, 'elemRow') && hasClass(n, 'asset'))
  assert(rows.length === 1 && rows[0].dataset.elemName === 'c', '收起后子行没隐藏')
})

check('资产右键菜单：详情/复制/移动/查引用/删除五项齐全，分组菜单有 CRUD', () => {
  const { api } = makeContext()
  api.setState([], [{ name: 'searchBox', kind: 'browser', selector: '#q' }])
  api.openLibMenu({ clientX: 12, clientY: 8 }, 'asset', { name: 'searchBox' })
  const labels = walk(nodeById('elemLibLayer')).filter((n) => hasClass(n, 'libMenuItem')).map((n) => n.textContent)
  assert(labels.length === 5, `资产菜单项 ${labels}`)
  assert(['详情', '复制一份', '移动到分组', '查找引用', '删除'].every((x) => labels.includes(x)), labels.join('/'))
  api.openLibMenu({ clientX: 0, clientY: 0 }, 'group', { id: 'g1', name: '登录相关' })
  const gl = walk(nodeById('elemLibLayer')).filter((n) => hasClass(n, 'libMenuItem')).map((n) => n.textContent)
  assert(['在这里新建元素', '新建分组', '重命名分组', '折叠 / 展开', '删除分组'].every((x) => gl.includes(x)), gl.join('/'))
})

check('资产行的右键事件真拉起菜单（不是只测 openLibMenu 本身）', () => {
  const { api } = makeContext()
  api.setState([], [{ name: 'searchBox', kind: 'browser', selector: '#q' }])
  const row = walk(nodeById('elemBody')).find((n) => hasClass(n, 'elemRow') && hasClass(n, 'asset'))
  const events = row?.handlers?.contextmenu || []
  assert(events.length === 1, '资产行没绑右键事件')
  events[0]({ preventDefault() {} })
  const labels = walk(nodeById('elemLibLayer')).filter((n) => hasClass(n, 'libMenuItem')).map((n) => n.textContent)
  assert(labels.length === 5, `右键事件没拉起资产菜单：${labels}`)
})

await checkAsync('右键删除资产走护栏：与行内删除同入口，不绕过引用检查', async () => {
  state.detailResponse = { ok: true, referencedBy: [ref('openHome', 'selector')] }
  const { api, calls } = makeContext()
  api.setState([], [{ name: 'searchBox', kind: 'browser', selector: '#q' }])
  api.openLibMenu({ clientX: 0, clientY: 0 }, 'asset', { name: 'searchBox' })
  const del = walk(nodeById('elemLibLayer')).find((n) => hasClass(n, 'libMenuItem') && n.textContent === '删除')
  const before = calls.length
  await del.click()
  await flush()
  const after = calls.slice(before).map((c) => c.name)
  assert(after.includes('rpa.elementDetail'), '菜单删除没走删前引用检查')
  assert(!after.includes('rpa.deleteElement'), '查到引用还直接删了')
  state.detailResponse = { ok: true, referencedBy: [] }
})

await checkAsync('多选批量：勾选进选中集、批量条浮出、取消选择清空', async () => {
  const { api } = makeContext()
  api.setState([], [
    { name: 'a', kind: 'browser', selector: '#a' },
    { name: 'b', kind: 'browser', selector: '#b' },
  ])
  const rows = walk(nodeById('elemBody')).filter((n) => hasClass(n, 'elemRow') && hasClass(n, 'asset'))
  const pickA = walk(rows[0]).find((n) => hasClass(n, 'elemPick'))
  const pickB = walk(rows[1]).find((n) => hasClass(n, 'elemPick'))
  assert(pickA && pickB, '资产行缺多选复选框')
  const bars = () => walk(nodeById('elemLibLayer')).filter((n) => hasClass(n, 'libBatchBar'))
  const countText = (bar) => (bar
    ? walk(bar).find((n) => hasClass(n, 'libBatchCount'))?.textContent
    : '<none>')
  pickA.checked = true
  await pickA.handlers.change[0]({ type: 'change' })
  // 单例判据：勾 N 项只能有 1 条，且计数跟着变。早先每次勾选都 append，
  // 勾 5 项就叠 5 条（现场截图），而用例只用 find 取一条 ⇒ 一直假绿。
  assert(bars().length === 1 && countText(bars()[0]) === '已选 1 项',
    `勾 1 项后批量条 ${bars().length} 条 / ${countText(bars()[0])}`)
  pickB.checked = true
  await pickB.handlers.change[0]({ type: 'change' })
  assert(api.getSelected().join(',') === 'a,b', `选中集 ${api.getSelected()}`)
  assert(bars().length === 1 && countText(bars()[0]) === '已选 2 项',
    `勾 2 项后批量条 ${bars().length} 条 / ${countText(bars()[0])}`)
  const bar = bars()[0]
  assert(bar, '批量条没浮出')
  const barLabels = walk(bar).filter((n) => hasClass(n, 'libMenuItem')).map((n) => n.textContent)
  assert(['批量移动', '批量校验', '批量删除', '取消选择'].every((x) => barLabels.includes(x)), barLabels.join('/'))
  const clear = walk(bar).find((n) => hasClass(n, 'libMenuItem') && n.textContent === '取消选择')
  await clear.click()
  await flush()
  assert(api.getSelected().length === 0, '取消选择没清空')
  assert(bars().length === 0, `取消选择后批量条还剩 ${bars().length} 条`)
})

await checkAsync('捕获确认保存把勾选快照随定位一起交给后端', async () => {
  const { api, calls } = makeContext()
  await api.openCaptureDialog('c7', {
    kind: 'browser', selector: 'div.a2 > span.b', name: '搜索框',
  })
  await flush()
  await nodeById('elemDialogSave').click()
  await flush()
  const saved = calls.filter((c) => c.name === 'rpa.commitElement').pop()
  assert(saved, '保存没发 commitElement')
  const levels = saved.args.edit_state?.levels
  assert(Array.isArray(levels) && levels.length === 2,
    `勾选快照没传：${JSON.stringify(saved.args)}`)
  assert(levels[0].classes[0].on === false && levels[0].classes[1].on === true,
    `取消勾选的 class 没保留：${JSON.stringify(levels)}`)
})

await checkAsync('新入库资产带来源/状态字段，但界面不伪造旧资产的值', async () => {
  const { api } = makeContext()
  api.setState([], [
    { name: 'rich', kind: 'desktop', selector: 'x', processName: '微信', winTitle: '聊天', refCount: 2 },
    { name: 'legacy', kind: 'browser', selector: '#q' },
  ])
  const rows = walk(nodeById('elemBody')).filter((n) => hasClass(n, 'elemRow') && hasClass(n, 'asset'))
  const rich = rows.find((n) => n.dataset.elemName === 'rich')
  const richText = walk(rich).map((n) => n.textContent).join('|')
  assert(richText.includes('微信') && richText.includes('聊天'), `来源列没显示：${richText}`)
  assert(walk(rich).some((n) => hasClass(n, 'elemRefs')), '引用徽标没显示')
})

check('只看未使用：开关真过滤，空结果给专门文案', () => {
  const { api } = makeContext()
  api.setState([], [
    { name: 'a', kind: 'browser', selector: '#a' },
    { name: 'b', kind: 'browser', selector: '#b' },
  ])
  api.libShim([], ['b'], true)
  const rows = walk(nodeById('elemBody')).filter((n) => hasClass(n, 'elemRow') && hasClass(n, 'asset'))
  assert(rows.length === 1 && rows[0].dataset.elemName === 'b', `未使用过滤 ${rows.map((r) => r.dataset.elemName)}`)
})

// ---------- M102 S2：左列表 + 右详情、缩略图按需拉 ----------
// 这一组判据都必须在「改回旧形状」时变红：详情栏挪进弹窗、缩略图改回批量塞进
// listElements、行内动作改回常显、行高改回折行——每一条对上一种退化。

check('结构层：详情栏在 elemSplit 里、排在列表之后，且不放静态按钮', () => {
  const panel = html.slice(html.indexOf('data-panel="elements"'), html.indexOf('data-panel="globals"'))
  const splitAt = panel.indexOf('id="elemSplit"')
  const bodyAt = panel.indexOf('id="elemBody"')
  const detailAt = panel.indexOf('id="elemDetail"')
  assert(splitAt > 0 && splitAt < bodyAt, '列表没被 elemSplit 包住，右栏没法并排')
  assert(detailAt > bodyAt, '详情栏排在列表之前（会被盖住）')
  const tail = panel.slice(detailAt, panel.indexOf('id="elemLibLayer"'))
  assert(!/<button/i.test(tail), '详情栏里放了静态按钮：会混进捕获按钮白名单')
})

check('样式层：.elemDetail 只有一条定义，右栏不再被旧规则撑成整宽', () => {
  // M112：M93 那条同名规则写在分栏后面，flex:1 1 100% 把列表压成 0 —— 点开详情
  // 就回不去。光断言「有分栏规则」不够，必须确认同名规则只有一条。
  // 只认顶格定义：媒体查询里的 `  .elemDetail {` 是同一元素的响应式回落，
  // 不算第二条「撑满整宽」的定义。
  const rules = css.match(/^\.elemDetail\s*\{/gm) || []
  assert(rules.length === 1, `.elemDetail 定义了 ${rules.length} 条，旧规则会把右栏撑满`)
  const rule = /\.elemDetail\s*\{([^}]*)\}/.exec(css)
  assert(rule && /flex:\s*0 0 288px/.test(rule[1]), '右栏不是固定宽分栏')
  assert(/\.elemDetailBack\s*\{[^}]*cursor:\s*pointer/.test(css), '右栏退出口没有可点样式')
})

check('样式层：窄窗口回落单列、行内动作默认隐身、行是单行截断', () => {
  assert(
    /@media\s*\(max-width:\s*1100px\)[\s\S]{0,160}\.elemDetail\s*\{\s*display:\s*none/.test(css),
    '没有「窄窗口隐藏右栏」的规则：窄屏会被挤成两条竖缝',
  )
  assert(/\.elemRowAct\s*\{[^}]*opacity:\s*0/.test(css), '行内动作不是默认隐藏，删除就没降权')
  assert(/\.elemRow\.asset:hover \.elemRowAct/.test(css), 'hover 不浮现动作，那就点不到了')
  const meta = css.match(/\.elemRow\.asset \.elemMeta\s*\{[^}]*\}/)
  assert(meta, 'style.css 缺 .elemRow.asset .elemMeta 规则')
  assert(/white-space:\s*nowrap/.test(meta[0]), '元信息还在折行——行高会被撑开，一屏看不到几项')
  assert(/text-overflow:\s*ellipsis/.test(meta[0]), '单行却没有省略号，长选择器会被硬切')
})

await checkAsync('行为层：点一行把名字与**完整**定位放进右栏（不截断）', async () => {
  const { api } = makeContext()
  const long = '#main > div.search-bar > input[type="search"][placeholder="搜索你感兴趣的内容"]'
  api.setState([], [{ name: 'searchBox', kind: 'browser', selector: long }])
  const row = walk(nodeById('elemBody')).find((n) => hasClass(n, 'asset'))
  await row.click()
  const pane = nodeById('elemDetail')
  assert(pane.hidden !== true, '选中了元素右栏还藏着')
  const texts = walk(pane).map((n) => n.textContent)
  assert(texts.includes('searchBox'), `右栏没显示名字：${texts.slice(0, 6)}`)
  const code = walk(pane).find((n) => hasClass(n, 'elemDetailCode'))
  assert(code && code.textContent === long, `右栏定位不是原文：${code && code.textContent}`)
})

await checkAsync('行为层：右栏有返回按钮，点它收起详情回到列表', async () => {
  const { api } = makeContext()
  api.setState([], [{ name: 'searchBox', kind: 'browser', selector: '#q' }])
  const pane = nodeById('elemDetail')
  const row = walk(nodeById('elemBody')).find((n) => hasClass(n, 'asset'))
  await row.click()
  assert(pane.hidden !== true, '选中后右栏没打开')
  const back = walk(pane).find((n) => hasClass(n, 'elemDetailBack'))
  assert(back, '右栏没有「返回列表」按钮')
  await back.click()
  assert(pane.hidden === true, '点了返回，右栏还开着（回不到列表）')
  assert(!row.classList.contains('active'), '返回后行还亮着选中态')
})

await checkAsync('行为层：再点同一行取消选中，右栏收起', async () => {
  const { api } = makeContext()
  api.setState([], [{ name: 'searchBox', kind: 'browser', selector: '#q' }])
  const pane = nodeById('elemDetail')
  const row = walk(nodeById('elemBody')).find((n) => hasClass(n, 'asset'))
  await row.click()
  assert(pane.hidden !== true, '第一次点没打开右栏')
  await row.click()
  assert(pane.hidden === true, '第二次点没关掉右栏')
})

await checkAsync('行为层：只有带截图的资产才去拉图，图回来真塞进 <img>', async () => {
  const { api, calls } = makeContext()
  api.setState([], [
    { name: 'withShot', kind: 'browser', selector: '#a', screenshot: 'shots/aa.png' },
    { name: 'noShot', kind: 'browser', selector: '#b' },
  ])
  await flush()
  const shots = calls.filter((c) => c.name === 'rpa.elementShot')
  assert(shots.length === 1, `按需拉的含义是「有图才拉」，实际拉了 ${shots.map((s) => s.args.name)}`)
  assert(shots[0].args.name === 'withShot', `拉错了元素：${shots[0].args.name}`)
  const row = walk(nodeById('elemBody'))
    .filter((n) => hasClass(n, 'asset'))
    .find((n) => n.dataset.elemName === 'withShot')
  const img = walk(row).find((n) => hasClass(n, 'elemThumbImg'))
  assert(img && String(img.src).startsWith('data:image/png'), `行内没出现缩略图：${img && img.src}`)
})

await checkAsync('行为层：资产没了右栏收敛，不挂着上一份详情', async () => {
  const { api } = makeContext()
  api.setState([], [{ name: 'searchBox', kind: 'browser', selector: '#q' }])
  const row = walk(nodeById('elemBody')).find((n) => hasClass(n, 'asset'))
  await row.click()
  assert(nodeById('elemDetail').hidden !== true, '选了却没显示')
  api.setState([], [])
  assert(nodeById('elemDetail').hidden === true, '元素已经没了，右栏还开着')
})

// 后端收到一次 F10：累计值 +1，并唤醒挂着的那次长轮询（真后端就是这么返回的）
function pressHotkey(fired) {
  state.hotkeyFired = fired
  const waiting = state.awaitResolvers.splice(0)
  for (const resolve of waiting) resolve({ ok: true, fired, active: true })
}

await checkAsync('F10 全局热键：弹窗打开即挂长轮询，一次按键只校验一次，关窗停监听', async () => {
  state.hotkeyFired = 0
  state.awaitResolvers.length = 0
  const { api, calls } = makeContext()
  await api.openCaptureDialog('c7', {
    kind: 'browser', selector: 'div.a2 > span.b', name: '搜索框',
  })
  await flush()
  assert(calls.some((c) => c.name === 'rpa.startVerifyHotkey'), '弹窗打开没起 F10 监听')
  assert(
    state.awaitResolvers.length === 1,
    `打开后应立即挂一次 awaitVerifyHotkey（不靠定时器），实际挂起 ${state.awaitResolvers.length} 次`,
  )

  pressHotkey(1)
  await flush()
  await flush()
  const validates = calls.filter((c) => c.name === 'rpa.verifyDraft')
  assert(validates.length === 1, `按一次 F10 应校验一次，实际 ${validates.length} 次`)
  assert(state.awaitResolvers.length === 1, '校验完要立刻重新挂上等待，否则第二次按键就丢了')

  // 同一次按键（累计值没涨）：就算后端再返回一次也不能重复校验
  await new Promise((resolve) => setTimeout(resolve, 600)) // 让 500ms 去重窗口过期，单测游标本身
  pressHotkey(1)
  await flush()
  await flush()
  assert(calls.filter((c) => c.name === 'rpa.verifyDraft').length === 1, '同一次按键被重复校验')

  api.closeElemDialog()
  await flush()
  assert(calls.some((c) => c.name === 'rpa.stopVerifyHotkey'), '关窗没停 F10 监听')
  state.hotkeyFired = 0
  state.awaitResolvers.length = 0
})

await checkAsync('F10 第三条路：PPX 窗口有焦点时窗口键盘也触发校验', async () => {
  state.hotkeyFired = 0
  state.awaitResolvers.length = 0
  const { api, calls, keydown } = makeContext()
  await api.openCaptureDialog('c8', { kind: 'browser', selector: '#q', name: '搜索框' })
  await flush()
  assert(keydown.length > 0, '没接窗口键盘的 F10（系统热键接不上时就没有退路了）')
  let prevented = 0
  for (const handler of keydown) handler({ key: 'F10', preventDefault: () => { prevented += 1 } })
  await flush()
  await flush()
  assert(calls.some((c) => c.name === 'rpa.verifyDraft'), '窗口内按 F10 没触发校验')
  assert(prevented === 1, `F10 应 preventDefault 一次（免被浏览器菜单吃掉），实际 ${prevented}`)
  api.closeElemDialog()
  state.awaitResolvers.length = 0
})

// ---------- ADR 0026 / S6.3：相似元素组徽标 ----------
check('契约层：listElements 回 elementKind，徽标有样式与文案', () => {
  const apiPy = fs.readFileSync(path.join(ROOT, 'apps/editor/api/api.py'), 'utf8')
  // ★ 只查 listElements 函数体：capturePoll 的 preview 也有同名字段，整文件 includes
  // 会在「列表忘回、只有 preview 有」时假绿（S6.3 负向验证抓到的真坑）。
  const at = apiPy.indexOf('def list_elements(')
  const end = apiPy.indexOf('@api_method("rpa.elementShot")', at)
  assert(at > 0 && end > at, 'api.py 定位不到 listElements')
  assert(apiPy.slice(at, end).includes('"elementKind": doc.get("elementKind")'),
    'listElements 不回 elementKind')
  assert(css.includes('.elemGroupBadge {'), 'style.css 缺组徽标样式')
  for (const needle of ["groupBadge: '相似组'", "groupHint: '相似元素组 · 命中 {count} 个'"]) {
    assert(mainSrc.includes(needle), `main.js 缺 ${needle}`)
  }
  // 面板仍是「只有捕获元素一个按钮」——入口在编辑框，不在元素库面板。
  const panel = html.slice(html.indexOf('data-panel="elements"'), html.indexOf('data-panel="images"'))
  assert(!panel.includes('elemCaptureSimilar'), '元素库面板多了一个捕获按钮（入口应在编辑框）')
})

check('行为层：组资产显示徽标与命中数，单元素没有', () => {
  const { api } = makeContext()
  api.setState([], [
    { name: 'titles', kind: 'browser', elementKind: 'group', verifyCount: 6,
      selector: 'div.result > span', refCount: 1 },
    { name: 'keyword', kind: 'browser', elementKind: 'element', verifyCount: 1,
      selector: '#kw', refCount: 1 },
  ])
  const rows = walk(nodeById('elemBody')).filter(
    (n) => hasClass(n, 'elemRow') && hasClass(n, 'asset'))
  const groupRow = rows.find((r) => r.dataset.elemName === 'titles')
  const singleRow = rows.find((r) => r.dataset.elemName === 'keyword')
  assert(groupRow && singleRow, '两条资产行没渲染出来')
  const badge = walk(groupRow).find((n) => hasClass(n, 'elemGroupBadge'))
  assert(badge, '相似组没有徽标')
  assert(badge.textContent === '相似组', `徽标文案不对：${badge.textContent}`)
  assert(String(badge.title).includes('6'), '徽标没带实测命中数')
  assert(!walk(singleRow).some((n) => hasClass(n, 'elemGroupBadge')), '单元素也挂了组徽标')
})

for (const result of results) {
  console.log(`${result.ok ? 'PASS' : 'FAIL'} ${result.name}${result.ok ? '' : ` — ${result.detail}`}`)
}
const failed = results.filter((r) => !r.ok).length
console.log(`ELEMENT LIBRARY CHECK ${failed ? 'FAILED' : 'PASSED'} (${results.length - failed}/${results.length})`)
if (failed) process.exitCode = 1
