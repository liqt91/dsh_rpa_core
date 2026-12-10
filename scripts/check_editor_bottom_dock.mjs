// 编辑器底栏（元素资产 / 图像资产 / 全局参数 / 运行日志）的 UI 契约判据（进默认门禁）。
//
// 分两层，缺一层都会漏：
//   1. 结构层 —— editor.html 里四个模块各就各位、id 齐全、版式在 style.css 里，
//      且 HTML 的 tab/panel key 与 main.js 的 DOCK_TABS 不漂移；
//   2. 行为层 —— 用带父子关系的 DOM shim **真跑 main.js 的绑定**，再驱动 tab、
//      折叠、全局参数增删改与保存 RPC。只扫源码证明不了「结构在但点不着」。
//
// ADR 0022-R3 之后原型目录是三分支共享，DOM/样式不再从 main.js 运行时注入。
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

// ---- 按 editor.html 的形状预置 DOM（真实浏览器里由 HTML 解析器生成） ----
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

const head = new El('head')
const mainHost = new El('main')
const dock = make('section', 'bottomDock', 'bottomDock')
const tabBar = make('div', '', 'dockTabs')
const panelsWrap = make('div', '', 'dockPanels')
const labels = { elements: '元素资产', images: '图像资产', globals: '全局参数', log: '运行日志' }
// shim 的 key **从 editor.html 解析**，不手写一份：否则 HTML 改了 key 时动态判据
// 还在跑旧的替身结构，静态层会红而行为层假装没事（判据覆盖不到用户走的那条路）。
const htmlTabKeys = [...html.matchAll(/data-tab="([a-z]+)"/g)].map((m) => m[1])
const htmlPanelKeys = [...html.matchAll(/data-panel="([a-z]+)"/g)].map((m) => m[1])
for (const key of htmlTabKeys) {
  const button = make('button', '', `dockTab${key === 'globals' ? ' active' : ''}`, { tab: key })
  button.append(make('span', '', ''))
  button.children[0].textContent = labels[key] || key
  tabBar.append(button)
}
for (const key of htmlPanelKeys) {
  const panel = make('div', '', `dockPanel${key === 'globals' ? ' active' : ''}`, { panel: key })
  panelsWrap.append(panel)
}
// 按 key 找 tab，不按 children 下标：新增图像资产 tab 后下标会平移。
const tabOf = (key) => tabBar.children.find((n) => n.dataset?.tab === key)
for (const [id, key] of [['elemCount', 'elements'], ['globalsCount', 'globals'], ['runTitle', 'log']]) {
  const host = tabOf(key)
  assert(host, `shim 缺 ${key} tab`)
  make('span', id, '').parent = host
  host.children.push(byId.get(id))
}
const fold = make('button', '', 'dockFold')
fold.textContent = '收起'
tabBar.append(fold)
const dockResize = make('div', 'dockResize', 'dockResize')
dock.append(dockResize, tabBar, panelsWrap)
mainHost.append(dock)

const panelByKey = (key) => walk(panelsWrap).find((n) => hasClass(n, 'dockPanel') && n.dataset.panel === key)
const tabByKey = (key) => walk(tabBar).find((n) => hasClass(n, 'dockTab') && n.dataset.tab === key)

const elemBox = make('details', 'elemBox', 'elemBox')
elemBox.append(make('div', 'elemBody', 'elemBody'))
panelByKey('elements').append(elemBox)
const runBox = make('details', 'runBox', 'runBox')
runBox.append(make('div', 'runLog', 'runLog'))
panelByKey('log').append(runBox)
const globalsPanel = make('div', '', 'globalsPanel')
globalsPanel.append(
  make('div', '', 'globalsHint'),
  make('div', 'globalsRows', 'globalsRows'),
  make('div', '', 'globalsBar'),
)
panelByKey('globals').append(globalsPanel)
for (const id of ['globalsAdd', 'globalsSave', 'globalsRevert', 'globalsNote']) {
  const node = make('button', id, '')
  node.parent = globalsPanel
  globalsPanel.children.push(node)
}
// globalsRows 已注册成 div，renderGlobals 会往它里面写行

const calls = []
const docHandlers = {}
let saveInputsResponse = null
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
const sandbox = {
  document: doc,
  ppx: {
    call: async (name, args) => {
      calls.push({ name, args })
      if (name === 'rpa.bootstrap') {
        return { commands: [], flows: [], catalogDigest: '', python: '', catalogMs: 0 }
      }
      if (name === 'rpa.openFlow') {
        return {
          name: '夹具流程', path: args.path, sha: 'abc', cards: [],
          inputs: { keyword: 'AI效率工具', limit: 20, enabled: true },
        }
      }
      if (name === 'rpa.saveFlowInputs') {
        if (saveInputsResponse && saveInputsResponse.fail) throw saveInputsResponse.fail
        return saveInputsResponse || {
          ok: true,
          inputs: { keyword: 'AI效率工具', limit: 20, enabled: true },
          compile: { ok: true },
        }
      }
      return { ok: true, missing: [], resolved: [], elements: [] }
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
}
const src = mainSrc.replace(/^import .*$/gm, '')
const ctx = vm.createContext(sandbox)
vm.runInContext(src, ctx, { filename: 'main.js' })
const run = (expr) => vm.runInContext(expr, ctx)

// ---------- 1. 结构层 ----------
check('editor.html 里四个模块各就各位，折叠面板都搬进底栏', () => {
  assert(html.includes('id="bottomDock"'), 'editor.html 没有底栏')
  // 期望集是设计规格，不能从 HTML 自己解析出来的 key 反查 HTML（那样恒绿）。
  for (const key of ['elements', 'images', 'globals', 'log']) {
    assert(html.includes(`data-tab="${key}"`), `缺 ${key} tab`)
    assert(html.includes(`data-panel="${key}"`), `缺 ${key} panel`)
  }
  for (const id of [
    'elemBox', 'elemBody', 'elemCount', 'runBox', 'runLog', 'runTitle',
    'globalsRows', 'globalsAdd', 'globalsSave', 'globalsRevert', 'globalsNote', 'globalsCount',
  ]) {
    assert(html.includes(`id="${id}"`), `editor.html 缺 #${id}`)
  }
  const dockPart = html.slice(html.indexOf('id="bottomDock"'))
  for (const id of ['elemBox', 'runBox']) {
    assert(dockPart.includes(`id="${id}"`), `${id} 没搬进底栏`)
  }
  // 引用语法只有 `{{...}}` 一种（`model/references.py` 是唯一事实源）；`${...}` 是纯文本，
  // 面板提示一旦退回旧写法就是在教用户写死字符串。两个方向都钉：新写法必须在、旧写法必须不在。
  assert(html.includes('{{inputs.名称}}'), '全局参数面板没写 {{inputs.名称}} 引用提示')
  assert(!html.includes('${inputs.名称}'), '全局参数面板还留着 ${inputs.名称} 旧提示')
})

check('HTML 的 tab/panel key 与 main.js 的 DOCK_TABS 不漂移', () => {
  const htmlTabs = [...html.matchAll(/data-tab="([a-z]+)"/g)].map((m) => m[1])
  const htmlPanels = [...html.matchAll(/data-panel="([a-z]+)"/g)].map((m) => m[1])
  // ★ 只在 `const DOCK_TABS = [...]` 块里抓 key：main.js 别处也有 `key: 'xxx'`
  //   （boardColumnsFromText 的列声明就是），全文 grep 会把它当成第 6 个 tab。
  const block = /const DOCK_TABS = \[([\s\S]*?)\n\]/.exec(mainSrc)
  assert(block, 'main.js 里找不到 DOCK_TABS 定义块')
  const jsKeys = [...block[1].matchAll(/key: '([a-z]+)'/g)].map((m) => m[1])
  // 顺序也是规格：写死期望集（不数长度，也不拿 HTML 反查），加 tab 时这里同步。
  const expected = ['elements', 'images', 'globals', 'log']
  assert(
    JSON.stringify(jsKeys) === JSON.stringify(expected),
    `DOCK_TABS 是 ${jsKeys.join('/')}，应为 ${expected.join('/')}`,
  )
  assert(JSON.stringify(htmlTabs) === JSON.stringify(jsKeys), 'tab key 与 DOCK_TABS 不一致')
  assert(JSON.stringify(htmlPanels) === JSON.stringify(jsKeys), 'panel key 与 DOCK_TABS 不一致')
})

check('版式在 style.css，main.js 不再运行时注入样式或 DOM', () => {
  for (const needle of [
    'grid-template-rows: minmax(0, 1fr) auto',
    'grid-column: 1 / -1',
    '.dockTab.active',
    '#bottomDock .elemBox > summary',
    '.globalRow',
    '.card.drop-before',
  ]) {
    assert(css.includes(needle), `style.css 缺 ${needle}`)
  }
  for (const banned of ['DND_CSS', 'DOCK_CSS', 'injectDndStyles', 'injectDockStyles', 'mountBottomDock']) {
    assert(!mainSrc.includes(banned), `main.js 里还有运行时注入残留：${banned}`)
  }
  assert(mainSrc.includes('bindBottomDock()'), 'main.js 没在顶层绑定底栏')
})

// ---------- 2. 行为层 ----------
check('真跑绑定：四个 tab / panel 都接上，默认展示全局参数', () => {
  assert(run('Object.keys(dockTabs).length') === run('DOCK_TABS.length'), 'dockTabs 没绑满')
  assert(run('Object.keys(dockPanels).length') === run('DOCK_TABS.length'), 'dockPanels 没绑满')
  assert(run('dockActive') === 'globals', '默认 tab 不是全局参数')
  assert(tabByKey('globals').classList.contains('active'), 'globals tab 没激活')
  assert(panelByKey('globals').classList.contains('active'), 'globals panel 没激活')
  assert(runBox.open === true && runBox.hidden === false, 'runBox 没被强制展开')
  assert(elemBox.open === true, 'elemBox 没被强制展开')
  assert(byId.get('elemCount').parent === tabByKey('elements'), '元素计数不在 elements tab')
  assert(byId.get('runTitle').parent === tabByKey('log'), '运行徽标不在 log tab')
})

check('tab 切换与折叠按钮真的改变状态', () => {
  tabByKey('images').click()
  assert(run('dockActive') === 'images', '点图像资产 tab 没切过去')
  assert(panelByKey('images').classList.contains('active'), '图像资产面板没显示')
  assert(!panelByKey('globals').classList.contains('active'), '切到图像资产后全局参数还没隐藏')
  tabByKey('log').click()
  assert(run('dockActive') === 'log', '点日志 tab 没切过去')
  assert(panelByKey('log').classList.contains('active'), '日志 panel 没显示')
  assert(!panelByKey('globals').classList.contains('active'), '全局参数 panel 没隐藏')
  tabByKey('globals').click()
  assert(run('dockActive') === 'globals', '点回全局参数 tab 没切过去')
  fold.click()
  assert(dock.classList.contains('collapsed'), '折叠没生效')
  fold.click()
  assert(!dock.classList.contains('collapsed'), '展开没生效')
})

check('inputs → 编辑行：类型推断与 JSON 编码和后端同口径', () => {
  const rows = run('globalsFromInputs({ s: "中文", n: 3, b: false, o: { a: 1 }, z: null })')
  assert(rows.map((r) => r.kind).join(',') === 'string,number,boolean,json,json', '类型推断错')
  assert(rows[0].text === '中文', '字符串不该带引号展示')
  assert(run('encodeGlobalRow({ kind: "string", text: "AI效率工具" })') === '"AI效率工具"', '字符串没编码成 JSON 文本')
  assert(run('encodeGlobalRow({ kind: "number", text: "3" })') === '3', '数字不该加引号')
  assert(run('encodeGlobalRow({ kind: "json", text: "  " })') === 'null', '空 JSON 没落成 null')
})

check('渲染出行、增删行、非法值拦在保存前', () => {
  run('globalsRows = globalsFromInputs({ keyword: "AI效率工具", limit: 20 }); globalsDirty = false; globalsError = ""; renderGlobals()')
  const rowsNode = run('el.globalsRows')
  assert(rowsNode.children.length === 2, `渲染行数 ${rowsNode.children.length} != 2`)
  for (const row of rowsNode.children) {
    assert(row.children.length === 4, '一行不是「名称/类型/值/删除」四列')
    assert(row.children[1].children.length === 4, '类型下拉没有四种类型')
  }
  byId.get('globalsAdd').click()
  assert(rowsNode.children.length === 3, '添加参数没加行')
  assert(run('globalsDirty') === true, '添加后没标脏')
  assert(run('globalsProblems().length') === 1, '空名不该通过预检')
  run('globalsRows = [{ name: "bad", kind: "number", text: "abc" }]; globalsDirty = true; globalsError = ""')
  assert(run('globalsProblems()[0]').includes('JSON'), '非法数字没被拦')
  run('globalsRows = [{ name: "a", kind: "string", text: "x" }, { name: "a", kind: "string", text: "y" }]')
  assert(run('globalsProblems()[0]').includes('重复'), '重名没被拦')
})

await checkAsync('全局参数预检失败时不发 RPC', async () => {
  const before = calls.length
  run('globalsRows = [{ name: "", kind: "string", text: "" }]; globalsDirty = true; globalsError = ""; currentPath = "f.json"')
  await run('saveGlobals()')
  assert(calls.length === before, '预检失败却发了保存 RPC')
  assert(String(run('globalsError')).includes('参数名'), '没把预检原因显示出来')
})

await checkAsync('保存走 rpa.saveFlowInputs，values 是整份声明且按类型编码', async () => {
  run('globalsRows = globalsFromInputs({ keyword: "AI效率工具", limit: 20, enabled: true }); globalsDirty = true; globalsError = ""; currentPath = "f.json"; renderGlobals()')
  await run('saveGlobals()')
  const call = calls.filter((c) => c.name === 'rpa.saveFlowInputs').at(-1)
  assert(call, '没调用 rpa.saveFlowInputs')
  assert(call.args.path === 'f.json', 'path 不对')
  assert(Object.keys(call.args.values).join(',') === 'keyword,limit,enabled', '不是整份声明')
  assert(call.args.values.keyword === '"AI效率工具"', '文本没编码成 JSON 字符串')
  assert(call.args.values.limit === '20' && call.args.values.enabled === 'true', '数字/布尔被加引号了')
  assert(run('globalsDirty') === false, '保存后还是脏的')
  assert(run('globalsRows.length') === 3, '保存后没按服务端返回重建行')
})

await checkAsync('保存失败时保留编辑态与错误文案', async () => {
  saveInputsResponse = { fail: { code: 'INVALID_DECLARATION', message: '输入名不合法' } }
  run('globalsRows = [{ name: "a.b", kind: "string", text: "x" }]; globalsDirty = true; globalsError = ""')
  await run('saveGlobals()')
  assert(String(run('globalsError')).includes('INVALID_DECLARATION'), '没显示服务端错误码')
  assert(run('globalsDirty') === true, '失败后不该清脏标记')
  assert(run('globalsRows.length') === 1, '失败后把用户编辑丢了')
  saveInputsResponse = null
})

await checkAsync('openFlow 真的把 inputs 刷进编辑行，runFlow 会切到日志 tab', async () => {
  run('refreshElements = async () => {}')
  await run('openFlow("f.json")')
  assert(run('globalsRows.length') === 3, 'openFlow 没刷新全局参数')
  assert(run('el.globalsRows').children.length === 3, 'openFlow 后表格没重渲染')
  assert(run('globalsDirty') === false, 'openFlow 后不该是脏的')
  const flowSrc = mainSrc.slice(mainSrc.indexOf('async function runFlow()'), mainSrc.indexOf('async function runFlow()') + 900)
  assert(/^\s*activateDockTab\('log'\)/m.test(flowSrc), '运行时没自动切到日志 tab')
})

check('运行日志：打印日志一行显示正文与级别，不是「N 个产出」', () => {
  // 用户报的缺口：配了「打印日志」，面板只有「节点完成 · 2 个产出」。
  // 静态层先钉样式落点（只有类名没有规则 = 上了色但看不见差异）。
  for (const needle of [
    '.runLog .ev.logMessage .body',
    '.runLog .ev.warn',
    '.runLog .ev.logError',
  ]) {
    assert(css.includes(needle), `style.css 缺 ${needle}`)
  }
  run('el.runLog.replaceChildren()')
  run(`appendEvents([
    { seq: 1, type: 'stepStarted', node_id: 'n1', payload: { command: 'data.log' } },
    { seq: 2, type: 'logMessage', node_id: 'n1', payload: { message: '抓到的标题是 东方财富', level: 'warn', command: 'data.log' } },
    { seq: 3, type: 'logMessage', node_id: 'n2', payload: { message: '炸了', level: 'error', command: 'data.log' } },
    { seq: 4, type: 'logMessage', node_id: 'n3', payload: { message: '普通信息', level: 'info', command: 'data.log' } },
    { seq: 5, type: 'stepCompleted', node_id: 'n1', payload: { attempt: 1, outputs: { message: 'x', level: 'warn' }, effects: [], durationMs: 3 } },
  ])`)
  const rows = run('el.runLog.children')
  assert(rows.length === 5, `事件行数 ${rows.length} != 5`)
  const colText = (row, cls) => (row.children.find((node) => hasClass(node, cls))?.textContent ?? '')
  const logRows = rows.filter((row) => hasClass(row, 'logMessage'))
  assert(logRows.length === 3, `打印日志行 ${logRows.length} != 3（事件类型没认出 logMessage）`)
  // kind 列是中文名，不是原始事件类型
  assert(colText(logRows[0], 'kind') === '打印日志', `kind 列是「${colText(logRows[0], 'kind')}」`)
  // body 列必须就是用户配的那句话
  assert(colText(logRows[0], 'body') === '抓到的标题是 东方财富', `正文丢了：「${colText(logRows[0], 'body')}」`)
  // 级别决定底色：warn / error 各自一类，info 不带级别类
  assert(hasClass(logRows[0], 'warn'), 'warn 级别没上色')
  assert(hasClass(logRows[1], 'logError'), 'error 级别没上色')
  assert(!hasClass(logRows[2], 'warn') && !hasClass(logRows[2], 'logError'), 'info 级别被误上色')
  // 完成行的「N 个产出」保持原样：正文行与完成行各说各的，别互相顶替
  const doneBody = colText(rows[4], 'body')
  assert(doneBody.includes('产出'), `节点完成行被改成了「${doneBody}」`)
})

check('运行日志：首轮「尝试开始」不重复画，重试的第 2 次起才单列', () => {
  // 用户反馈：每条指令都留下「节点开始」+「尝试开始」两行，看着重复。
  // 事件流保留两层（stepStarted 带输入摘要、stepAttemptStarted 带 attempt/timeout），
  // 面板只折叠首轮，重试的第 2 次起照画——那里才带着「重试到第几次」的信息。
  run('el.runLog.replaceChildren()')
  run(`appendEvents([
    { seq: 1, type: 'stepStarted', node_id: 'n1', payload: { command: 'browser.click', inputs: {} } },
    { seq: 2, type: 'stepAttemptStarted', node_id: 'n1', payload: { command: 'browser.click', attempt: 1, timeout: 15 } },
    { seq: 3, type: 'stepCompleted', node_id: 'n1', payload: { attempt: 1, outputs: {}, effects: [], durationMs: 2 } },
    { seq: 4, type: 'stepStarted', node_id: 'n2', payload: { command: 'browser.type', inputs: {} } },
    { seq: 5, type: 'stepAttemptStarted', node_id: 'n2', payload: { command: 'browser.type', attempt: 1, timeout: 15 } },
    { seq: 6, type: 'stepFailed', node_id: 'n2', payload: { attempt: 1, error: { code: 'TIMEOUT', message: '超时' } } },
    { seq: 7, type: 'stepRetried', node_id: 'n2', payload: { attempt: 1, nextAttempt: 2, backoffSeconds: 0.2 } },
    { seq: 8, type: 'stepAttemptStarted', node_id: 'n2', payload: { command: 'browser.type', attempt: 2, timeout: 15 } },
    { seq: 9, type: 'stepCompleted', node_id: 'n2', payload: { attempt: 2, outputs: {}, effects: [], durationMs: 2 } },
  ])`)
  const rows = run('el.runLog.children')
  const kindOf = (row) => (row.children.find((node) => hasClass(node, 'kind'))?.textContent ?? '')
  const bodyOf = (row) => (row.children.find((node) => hasClass(node, 'body'))?.textContent ?? '')
  const kinds = rows.map(kindOf)
  // 9 条事件里只有「第 2 次尝试」那一条该留下
  assert(rows.length === 7, `${kinds.join('|')} —— 事件行数 ${rows.length} != 7（首轮尝试被折叠掉两条？）`)
  const attempts = rows.filter((row) => kindOf(row) === '尝试开始')
  assert(attempts.length === 1, `「尝试开始」行 ${attempts.length} != 1`)
  assert(bodyOf(attempts[0]).includes('第 2 次'), `留下的尝试行是「${bodyOf(attempts[0])}」，不是第 2 次`)
  // 折叠不能把「节点开始」也吃掉：两个节点各留一行
  assert(kinds.filter((kind) => kind === '节点开始').length === 2, `节点开始行数不对：${kinds.join('|')}`)
})


check('M94 底栏默认高随视口给足，顶边拖拽真改高度、折叠时不拖', () => {
  assert(css.includes('height: clamp(300px, 34vh, 440px)'), '底栏默认高还是钉死的 228px')
  assert(css.includes('.dockResize {'), 'style.css 没有拖拽条样式')
  assert(html.includes('id="dockResize"'), 'editor.html 缺 #dockResize')
  assert(mainSrc.includes('\n  bindDockResize()\n'), 'main.js 没在 bindBottomDock 里接拖拽')
  const grip = byId.get('dockResize')
  assert(grip && grip.parent === dock, 'shim 里拖拽条没挂在底栏')
  assert((grip.handlers.mousedown || []).length === 1, '拖拽条 mousedown 没绑正好一次')
  dock.getBoundingClientRect = () => ({ height: 300 })
  grip.handlers.mousedown[0]({ clientY: 200, preventDefault() {} })
  assert(grip.classList.contains('dragging'), '按下没进拖拽态')
  const move = (docHandlers.mousemove || [])[0]
  assert(move, '没绑 document mousemove')
  move({ clientY: 120 })
  assert(parseFloat(dock.style.height) === 380, `上拖后高 ${dock.style.height} != 380px`)
  move({ clientY: 220 })
  assert(parseFloat(dock.style.height) === 280, `下拖后高 ${dock.style.height} != 280px`)
  ;(docHandlers.mouseup || [])[0]?.()
  assert(!grip.classList.contains('dragging'), '松开没退拖拽态')
  assert((docHandlers.mousemove || []).length === 0, '松开没解绑 mousemove')
  dock.classList.add('collapsed')
  grip.handlers.mousedown[0]({ clientY: 200, preventDefault() {} })
  assert(!grip.classList.contains('dragging'), '折叠态还在响应拖拽')
  dock.classList.remove('collapsed')
})

for (const result of results) {
  console.log(`${result.ok ? 'PASS' : 'FAIL'} ${result.name}${result.ok ? '' : ` — ${result.detail}`}`)
}
const failed = results.filter((r) => !r.ok).length
console.log(`EDITOR BOTTOM DOCK CHECK ${failed ? 'FAILED' : 'PASSED'} (${results.length - failed}/${results.length})`)
if (failed) process.exitCode = 1
