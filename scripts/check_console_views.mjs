// 管理后台流程列表 / 运行历史判据（M118-S2，进默认门禁）。
//
// 这两个视图的风险不在「长什么样」，在**接线**：
//   - 打开流程跳错地址 ⇒ 编辑器载入失败，用户只看到一个空画布；
//   - 删除不先预览连带范围 ⇒ 用户以为只删一个 json，实际连历史与元素一起没了；
//   - 改名/删除不拦「正在编辑器中打开」⇒ 编辑器保存时写出旧名字的残留副本；
//   - 历史按流程筛选 ⇒ 定时任务跑没跑成全靠这里，筛选键错了就永远查不到。
// 因此本判据真跑视图模块（剥 export 后进 vm），用假 ppx 记录每一次调用与参数。
import fs from 'node:fs'
import vm from 'node:vm'
import path from 'node:path'

const ROOT = path.resolve(import.meta.dirname, '..')
const GUI = path.join(ROOT, 'apps/editor/gui')
const consoleHtml = fs.readFileSync(path.join(GUI, 'index.html'), 'utf8')
const css = fs.readFileSync(path.join(GUI, 'src/style.css'), 'utf8')
const apiSrc = fs.readFileSync(path.join(ROOT, 'apps/editor/api/api.py'), 'utf8')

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

class El {
  constructor(tag) {
    this.tagName = String(tag).toUpperCase()
    this.children = []
    this.className = ''
    this.dataset = {}
    this.handlers = {}
    this.textContent = ''
    this.value = ''
    this.title = ''
    this.disabled = false
    this.type = ''
    const self = this
    this.classList = {
      add(c) { self.className = [...new Set([...self.className.split(/\s+/), c])].filter(Boolean).join(' ') },
      remove(c) { self.className = self.className.split(/\s+/).filter((x) => x && x !== c).join(' ') },
      contains(c) { return self.className.split(/\s+/).includes(c) },
    }
  }
  append(...nodes) { this.children.push(...nodes) }
  replaceChildren(...nodes) { this.children = []; this.append(...nodes) }
  addEventListener(type, fn) { (this.handlers[type] ||= []).push(fn) }
  click() { for (const fn of this.handlers.click || []) fn({}) }
  dblclick() { for (const fn of this.handlers.dblclick || []) fn({}) }
  change() { for (const fn of this.handlers.change || []) fn({}) }
}
function walk(node, out = []) {
  out.push(node)
  for (const child of node.children || []) walk(child, out)
  return out
}
const textOf = (node) => walk(node).map((n) => n.textContent).filter(Boolean).join(' ')
const buttonsOf = (node) => walk(node).filter((n) => n.tagName === 'BUTTON')
const buttonByText = (node, label) => buttonsOf(node).find((b) => b.textContent === label)

function makeView(module, factory, ids, { calls, responses = {}, confirms = [], prompts = [], statuses = [], promptReply = null }) {
  const nodes = new Map()
  for (const id of ids) {
    const node = new El(id === 'runsFilter' ? 'select' : 'div')
    node.id = id
    nodes.set(id, node)
  }
  const location = { href: '' }
  // 定时器改成手动队列：轮询测试要逐拍触发，真等 1s 既慢又会叠请求。
  const timers = []
  const fakeSetTimeout = (fn) => { timers.push(fn); return timers.length }
  const sandbox = {
    document: {
      querySelector: (sel) => (sel.startsWith('#') ? nodes.get(sel.slice(1)) || null : null),
      createElement: (tag) => new El(tag),
      defaultView: {
        location,
        setTimeout: fakeSetTimeout,
        confirm: (text) => { confirms.push(text); return true },
        prompt: (text, def) => { prompts.push(text); return promptReply ?? def },
      },
    },
    setTimeout: fakeSetTimeout,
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
    confirm: (text) => { confirms.push(text); return true },
    onStatus: (text) => statuses.push(text),
    Date, JSON, String, Number, Array, Object, Set, Map, Promise, console,
    encodeURIComponent,
  }
  const src = fs
    .readFileSync(path.join(GUI, `src/console/${module}`), 'utf8')
    .replace(/^export\s+/gm, '')
  const ctx = vm.createContext(sandbox)
  vm.runInContext(src, ctx, { filename: module })
  vm.runInContext(
    `globalThis.view = ${factory}({ document, ppx, onStatus, confirm })`,
    ctx,
  )
  return { view: sandbox.view, nodes, location, confirms, prompts, statuses, timers }
}

const FLOWS = {
  ok: true,
  flows: [
    {
      id: 'demo', path: 'workflows/demo/workflow.json', title: '演示流程',
      nodeCount: 12, elementCount: 3, boardCount: 1, error: null,
      lastRun: { status: 'succeeded', runId: 'r1', endedAt: '2026-12-09T10:30:00Z' },
    },
    {
      id: 'broken', path: 'workflows/broken/workflow.json', title: 'broken',
      elementCount: 0, boardCount: 0, error: 'workflow file is not valid JSON', lastRun: null,
    },
  ],
}

// ---------- 结构层 ----------
check('结构层：流程/历史面板的容器与筛选器在 HTML 里', () => {
  for (const id of ['flowsList', 'flowsRefresh', 'flowsNew', 'runsList', 'runsRefresh', 'runsFilter']) {
    assert(consoleHtml.includes(`id="${id}"`), `index.html 缺 #${id}`)
  }
  assert(!consoleHtml.includes('S2 落地'), '还留着占位文案（说明视图没接上）')
  for (const needle of ['.flowRow', '.flowActions', '.runRow', '.runStatus.failed', '#runsFilter']) {
    assert(css.includes(needle), `style.css 缺 ${needle}`)
  }
})

check('一档结构：卡片压到 44px、操作收进 ⋯、导航有选中色条', () => {
  const rowRule = css.slice(css.indexOf('.flowRow {'), css.indexOf('.flowRow.error'))
  assert(/\bmin-height:\s*44px\b/.test(rowRule), '卡片没压到 44px')
  assert(!css.includes('.flowActions button.danger'), '删除按钮还染红，和「打开」同权重')
  assert(css.includes('.flowMenu.open'), '⋯ 菜单没有展开态')
  const titleRule = css.slice(css.indexOf('.flowRow .flowTitle'), css.indexOf('.flowMeta'))
  assert(/position:\s*static/.test(titleRule) && /background:\s*none/.test(titleRule), '流程标题继承了编辑器卡片的 sticky 灰底')
  assert(/\.consoleNavItem\.active::before[\s\S]{0,180}var\(--info\)/.test(css), '导航选中态没有色条')
})

check('二档结构：搜索/排序控件与空态都有样式', () => {
  for (const id of ['flowsSearch', 'flowsSort']) {
    assert(consoleHtml.includes(`id="${id}"`), `index.html 缺 #${id}`)
  }
  for (const needle of ['.flowSearch', '.flowSort', '.flowEmpty']) {
    assert(css.includes(needle), `style.css 缺 ${needle}`)
  }
})

check('四档结构：状态独立固定列、末尾落点已移除、运行按钮有样式钩子', () => {
  assert(/\.flowState\s*\{[\s\S]{0,200}flex:\s*0 0 \d+px/.test(css), '状态没抽成固定宽列（会随标题长短漂移）')
  assert(!css.includes('.flowTail'), '末尾新建落点的样式还留着')
  const flowsSrc = fs.readFileSync(path.join(GUI, 'src/console/flows.js'), 'utf8')
  assert(!flowsSrc.includes('flowTail'), 'flows.js 还在渲染末尾新建落点')
  assert(flowsSrc.includes("'rpa.startRun'") && flowsSrc.includes("'rpa.runPoll'"), '运行按钮没接 startRun/runPoll')
  assert(flowsSrc.includes("'rpa.cancelRun'"), '停止按钮没接 cancelRun')
  assert(flowsSrc.includes('show_float: true'), '列表直接运行该带 show_float（与定时任务同口径）')
  assert(flowsSrc.includes('默认参数'), '运行按钮没注明「用默认参数」，会让人以为能填 inputs')
})

check('三档结构：节点数现算、状态显色、删除气泡复用编辑器形态', () => {
  assert(css.includes('.flowStatus.succeeded') && css.includes('.flowStatus.failed'), '卡片状态没按结果显色')
  assert(/\.flowConfirmPop\s*\{[\s\S]{0,220}position:\s*absolute/.test(css), '删除气泡没贴流程行')
  assert(css.includes('confirmPopText') && css.includes('confirmPopActions'), '删除气泡没复用编辑器形态')
  const summary = apiSrc.slice(apiSrc.indexOf('def _flow_summary'), apiSrc.indexOf('def _walk_nodes'))
  assert(summary.includes('"nodeCount"') && summary.includes('_walk_nodes('), '节点数没从 AST 现算')
})

check('后端 RPC：七个方法都注册，且删除/改名要拦「正在编辑器中打开」', () => {
  for (const method of ['listFlows', 'createFlow', 'copyFlow', 'renameFlow', 'deleteFlow', 'listRuns', 'readRun', 'flowDeletePreview']) {
    assert(apiSrc.includes(`@api_method("rpa.${method}")`), `api.py 没注册 rpa.${method}`)
  }
  const rename = apiSrc.slice(apiSrc.indexOf('def rename_flow'), apiSrc.indexOf('def delete_flow'))
  assert(rename.includes('FLOW_OPEN'), '改名没拦正在打开的流程（编辑器会写出旧名残留）')
  const del = apiSrc.slice(apiSrc.indexOf('def delete_flow'), apiSrc.indexOf('def flow_delete_preview'))
  assert(del.includes('FLOW_OPEN'), '删除没拦正在打开的流程')
  assert(del.includes('purge_runs'), '删除没清该流程的运行历史')
  assert(!apiSrc.includes('def list_flows()') || apiSrc.includes('WorkflowDirStore'), '流程列表没走 WorkflowDirStore')
})

// ---------- 接线层 ----------
await checkAsync('流程列表：渲染行 + 点「打开」跳到 editor.html?flow=<path>', async () => {
  const calls = []
  const { view, nodes, location } = makeView('flows.js', 'createFlowsView',
    ['flowsList', 'flowsRefresh', 'flowsNew'], { calls, responses: { 'rpa.listFlows': FLOWS } })
  await view.refresh()
  const list = nodes.get('flowsList')
  const rows = list.children.filter((n) => n.className.includes('flowRow'))
  assert(rows.length === 2, `应有 2 行，实际 ${rows.length}`)
  assert(textOf(rows[0]).includes('演示流程'), '没显示流程标题')
  assert(textOf(rows[0]).includes('12 节点'), '主 meta 没显示流程节点数')
  assert(/最近运行\s+成功/.test(textOf(rows[0])), '最近运行没翻成中文')
  assert(/\d+\/\d+ \d{2}:\d{2}/.test(textOf(rows[0])), '最近运行没有时间，只说「成功」不可信')
  const status = walk(rows[0]).find((n) => n.className.includes('flowStatus'))
  assert(status && status.textContent === '成功' && status.className.includes('succeeded'), '状态没按结果显色')
  assert(rows[1].className.includes('error'), '坏流程没标 error')
  assert(textOf(rows[1]).includes('not valid JSON'), '坏流程没显示原因')

  buttonByText(rows[0], '打开').click()
  assert(
    location.href === './editor.html?flow=workflows%2Fdemo%2Fworkflow.json',
    `跳转地址不对：${location.href}`,
  )
  assert(!location.href.startsWith('/'), '跳转用了绝对路径，打包态 file:// 会指到盘根')
})

await checkAsync('一档接线：常驻只有打开 + ⋯，菜单互斥展开，菜单项真能触发', async () => {
  const calls = []
  const { view, nodes } = makeView('flows.js', 'createFlowsView',
    ['flowsList', 'flowsRefresh', 'flowsNew'], {
      calls,
      responses: {
        'rpa.listFlows': FLOWS,
        'rpa.copyFlow': { ok: true, id: 'demo-copy' },
      },
      promptReply: 'demo-copy',
    })
  await view.refresh()
  const rows = nodes.get('flowsList').children.filter((n) => n.className.includes('flowRow'))
  const barOf = (row) => row.children.find((n) => n.className.includes('flowActions'))
  const menuOf = (row) => barOf(row).children.find((n) => n.className.includes('flowMenu'))
  for (const row of rows) {
    const direct = barOf(row).children.filter((n) => n.tagName === 'BUTTON').map((b) => b.textContent)
    assert(direct.join(',') === '运行,打开,⋯', `常驻按钮不对：${direct.join(',')}`)
    assert(!menuOf(row).classList.contains('open'), '菜单默认就该收起')
  }
  buttonByText(rows[0], '⋯').click()
  assert(menuOf(rows[0]).classList.contains('open'), '点 ⋯ 没展开菜单')
  buttonByText(rows[1], '⋯').click()
  assert(!menuOf(rows[0]).classList.contains('open'), '两个菜单同时展开，不知道点的是哪行')
  assert(menuOf(rows[1]).classList.contains('open'), '换一行点 ⋯ 没展开')
  buttonByText(rows[1], '⋯').click()
  assert(!menuOf(rows[1]).classList.contains('open'), '再点 ⋯ 没收起')

  buttonByText(menuOf(rows[0]), '复制').click()
  await new Promise((r) => setImmediate(r))
  await new Promise((r) => setImmediate(r))
  assert(calls.some((c) => c.name === 'rpa.copyFlow' && c.args.name === 'demo'), '菜单里的复制没接上 RPC')
})

const FLOWS_SORTED = {
  ok: true,
  flows: [
    { ...FLOWS.flows[0], modifiedAt: 100 },
    { ...FLOWS.flows[1], modifiedAt: 300, elementCount: 0 },
    { id: 'xhs-flow', path: 'workflows/xhs-flow/workflow.json', title: 'zz-元素最多',
      elementCount: 9, modifiedAt: 200, error: null, lastRun: null },
  ],
}
const flowIds = ['flowsList', 'flowsRefresh', 'flowsNew', 'flowsSearch', 'flowsSort']

await checkAsync('二档接线：搜索过滤 + 无命中解释 + 排序按字段现算', async () => {
  const calls = []
  const { view, nodes } = makeView('flows.js', 'createFlowsView', flowIds, {
    calls, responses: { 'rpa.listFlows': FLOWS_SORTED },
  })
  await view.refresh()
  const list = nodes.get('flowsList')
  const titles = () => list.children
    .filter((n) => n.className.includes('flowRow'))
    .map((n) => textOf(n).split(' ')[0])
  // 默认「最近修改」：modifiedAt 最大的 broken 排第一。
  assert(titles()[0] === 'broken', `默认排序不对：${titles().join('/')}`)

  nodes.get('flowsSearch').value = '元素最多'
  nodes.get('flowsSearch').handlers.input[0]({})
  assert(titles().length === 1 && titles()[0] === 'zz-元素最多', `搜索没过滤：${titles().join('/')}`)

  nodes.get('flowsSearch').value = '不存在的流程'
  nodes.get('flowsSearch').handlers.input[0]({})
  const empty = list.children.find((n) => n.className.includes('flowEmpty'))
  assert(empty && textOf(empty).includes('没有匹配'), '无命中没解释，还是空态「还没有流程」')

  nodes.get('flowsSearch').value = ''
  nodes.get('flowsSearch').handlers.input[0]({})
  nodes.get('flowsSort').value = 'elements'
  nodes.get('flowsSort').handlers.change[0]({})
  assert(titles()[0] === 'zz-元素最多', `按元素数排序没把 9 个元素的排前面：${titles().join('/')}`)
  nodes.get('flowsSort').value = 'name'
  nodes.get('flowsSort').handlers.change[0]({})
  assert(titles().length === 3, '换排序把流程弄丢了')
})

await checkAsync('二档接线：空态有新建入口；列表末尾不再有新建落点', async () => {
  const calls = []
  const { view, nodes, location, prompts } = makeView('flows.js', 'createFlowsView', flowIds, {
    calls,
    responses: {
      'rpa.listFlows': { ok: true, flows: [] },
      'rpa.createFlow': { ok: true, id: 'from-empty', path: 'workflows/from-empty/workflow.json' },
    },
    promptReply: 'from-empty',
  })
  await view.refresh()
  const list = nodes.get('flowsList')
  const empty = list.children.find((n) => n.className.includes('flowEmpty'))
  assert(empty && textOf(empty).includes('还没有流程'), '真·空态文案丢了')
  const emptyBtn = buttonsOf(empty)[0]
  assert(emptyBtn, '空态里没有新建按钮')
  emptyBtn.click()
  await new Promise((r) => setImmediate(r))
  await new Promise((r) => setImmediate(r))
  assert(calls.filter((c) => c.name === 'rpa.createFlow').length === 1, '空态新建没调 createFlow')
  assert(location.href.includes('from-empty'), '空态新建完没打开')

  const calls2 = []
  const other = makeView('flows.js', 'createFlowsView', flowIds, {
    calls: calls2,
    responses: {
      'rpa.listFlows': FLOWS,
      'rpa.createFlow': { ok: true, id: 'from-tail', path: 'workflows/from-tail/workflow.json' },
    },
    promptReply: 'from-tail',
  })
  await other.view.refresh()
  assert(!other.nodes.get('flowsList').children.some((n) => n.className.includes('flowTail')),
    '列表末尾的新建落点还在（顶栏已有新建，末尾那条是重复入口）')
})

await checkAsync('新建流程：调 createFlow 并直接打开它', async () => {
  const calls = []
  const { view, nodes, location, prompts } = makeView('flows.js', 'createFlowsView',
    ['flowsList', 'flowsRefresh', 'flowsNew'], {
      calls,
      responses: {
        'rpa.listFlows': FLOWS,
        'rpa.createFlow': { ok: true, id: 'demo-copy', path: 'workflows/demo-copy/workflow.json' },
      },
      promptReply: 'demo-copy',
    })
  await view.refresh()
  nodes.get('flowsNew').click()
  await new Promise((r) => setImmediate(r))
  await new Promise((r) => setImmediate(r))
  const created = calls.filter((c) => c.name === 'rpa.createFlow')
  assert(created.length === 1, `createFlow 调了 ${created.length} 次`)
  assert(prompts.length === 1, '没问新流程 id')
  assert(location.href.includes('demo-copy'), '建完没打开新流程')
})

await checkAsync('删除：先预览连带范围，就地气泡确认（不再系统框）', async () => {
  const calls = []
  const { view, nodes, confirms } = makeView('flows.js', 'createFlowsView',
    ['flowsList', 'flowsRefresh', 'flowsNew'], {
      calls,
      responses: {
        'rpa.listFlows': FLOWS,
        'rpa.flowDeletePreview': { ok: true, id: 'demo', elements: 3, runs: 12, hasData: true, open: false },
        'rpa.deleteFlow': { ok: true, id: 'demo', removed: { elements: 3, runs: 12 } },
      },
    })
  await view.refresh()
  const row = nodes.get('flowsList').children[0]
  await buttonByText(row, '删除').click()
  await new Promise((r) => setImmediate(r))
  await new Promise((r) => setImmediate(r))

  const preview = calls.filter((c) => c.name === 'rpa.flowDeletePreview')
  assert(preview.length === 1, '删除前没先取连带范围预览')
  assert(confirms.length === 0, '还在用居中的 window.confirm')
  const pop = walk(row).find((n) => n.className.includes('flowConfirmPop'))
  assert(pop, '删除没有就地确认气泡')
  const text = textOf(pop)
  assert(text.includes('将一并删除'), `确认文案没说清「连带删除」：${text}`)
  assert(text.includes('3 个元素'), `确认文案没写元素数量：${text}`)
  assert(text.includes('12 条运行历史'), '确认文案没写历史数量')
  assert(text.includes('不可恢复'), '确认文案没说明不可恢复')
  assert(!pop.classList.contains('hidden'), '气泡默认就该可见')
  buttonByText(pop, '取消').click()
  assert(pop.classList.contains('hidden'), '点取消没关掉气泡')
  assert(!calls.some((c) => c.name === 'rpa.deleteFlow'), '点取消竟然删了流程')

  buttonByText(row, '删除').click()
  await new Promise((r) => setImmediate(r))
  await new Promise((r) => setImmediate(r))
  const pop2 = walk(row).filter((n) => n.className.includes('flowConfirmPop')).pop()
  buttonByText(pop2, '删除').click()
  await new Promise((r) => setImmediate(r))
  await new Promise((r) => setImmediate(r))
  const del = calls.filter((c) => c.name === 'rpa.deleteFlow')
  assert(del.length === 1 && del[0].args.name === 'demo', '点气泡里的删除参数不对')
})

await checkAsync('正在编辑器中打开的流程：删除被拦下，不调 deleteFlow', async () => {
  const calls = []
  const { view, nodes, statuses } = makeView('flows.js', 'createFlowsView',
    ['flowsList', 'flowsRefresh', 'flowsNew'], {
      calls,
      responses: {
        'rpa.listFlows': FLOWS,
        'rpa.flowDeletePreview': { ok: true, id: 'demo', elements: 0, runs: 0, open: true },
      },
    })
  await view.refresh()
  await buttonByText(nodes.get('flowsList').children[0], '删除').click()
  await new Promise((r) => setImmediate(r))
  assert(!calls.some((c) => c.name === 'rpa.deleteFlow'), '打开中的流程被删了')
  assert(statuses.some((s) => s.includes('正在编辑器中打开')), '没告诉用户为什么删不了')
})

await checkAsync('运行/停止：状态独立列 + startRun→runPoll 轮询→结束刷新回连', async () => {
  const calls = []
  let polls = 0
  const { view, nodes, timers, statuses } = makeView('flows.js', 'createFlowsView', flowIds, {
    calls,
    responses: {
      'rpa.listFlows': FLOWS,
      'rpa.startRun': { ok: true, runId: 'run-1' },
      'rpa.runPoll': () => {
        polls += 1
        return polls === 1
          ? { ok: true, running: true }
          : { ok: true, running: false, result: { status: 'succeeded' } }
      },
      'rpa.cancelRun': { ok: true, cancelled: true },
    },
  })
  await view.refresh()
  const rows = () => nodes.get('flowsList').children.filter((n) => n.className.includes('flowRow'))
  // 状态是 row 的直接子列：混在 flowMain 里时 x 位置随标题长短漂移（q 截图里的「没对齐」）。
  assert(rows()[0].children.some((n) => n.className.includes('flowState')), '状态没有独立列')
  const main = rows()[0].children.find((n) => n.className.includes('flowMain'))
  assert(!walk(main).some((n) => n.className.includes('flowStatus')), '状态还混在标题行里，位置会漂移')
  assert(textOf(rows()[1]).includes('尚未运行'), '没跑过的流程没显示「尚未运行」')

  buttonByText(rows()[0], '运行').click()
  await new Promise((r) => setImmediate(r))
  const start = calls.find((c) => c.name === 'rpa.startRun')
  assert(start && start.args.path === 'workflows/demo/workflow.json' && start.args.show_float === true,
    `startRun 参数不对：${JSON.stringify(start)}`)
  assert(buttonByText(rows()[0], '停止'), '运行中该行没变成「停止」')
  assert(buttonByText(rows()[1], '运行').disabled, '有运行时其它行的「运行」没禁用')
  assert(textOf(rows()[0]).includes('运行中'), '运行中状态没显示')

  await timers.shift()() // 第一拍：仍在运行 → 必须再排下一拍
  assert(polls === 1 && timers.length === 1, 'running 后没排下一拍轮询')
  await timers.shift()() // 第二拍：结束 → 刷新列表回连 lastRun
  assert(statuses.some((s) => s.includes('运行结束')), '结束没提示')
  const runBtn = buttonByText(rows()[0], '运行')
  assert(runBtn && !runBtn.disabled, '结束后「运行」没恢复')
  assert(calls.filter((c) => c.name === 'rpa.listFlows').length >= 2, '结束没刷新列表回连 lastRun')

  buttonByText(rows()[0], '运行').click()
  await new Promise((r) => setImmediate(r))
  buttonByText(rows()[0], '停止').click()
  await new Promise((r) => setImmediate(r))
  assert(calls.some((c) => c.name === 'rpa.cancelRun' && c.args.run_id === 'run-1'), '停止没调 cancelRun')
})

await checkAsync('运行历史：状态显色、失败原因可见、双击带 runId 进编辑器', async () => {
  const calls = []
  const { view, nodes, location } = makeView('runs.js', 'createRunsView',
    ['runsList', 'runsRefresh', 'runsFilter'], {
      calls,
      responses: {
        'rpa.listFlows': FLOWS,
        'rpa.listRuns': {
          ok: true,
          runs: [
            { runId: 'r1', workflowId: 'demo', status: 'failed', endedAt: '2026-11-30T08:00:00Z', durationMs: 1200, completedSteps: 4, errorMessage: 'ELEMENT_REF_MISSING: shot' },
            { runId: 'r2', workflowId: 'demo', status: 'succeeded', endedAt: '2026-11-30T07:00:00Z', durationMs: 300, completedSteps: 5 },
          ],
        },
      },
    })
  await view.refresh()
  const list = nodes.get('runsList')
  const rows = list.children.filter((n) => n.className.includes('runRow') && !n.className.includes('runHead'))
  assert(rows.length === 2, `应有 2 行，实际 ${rows.length}`)
  assert(textOf(rows[0]).includes('失败'), '状态没翻成中文')
  assert(textOf(rows[0]).includes('ELEMENT_REF_MISSING'), '失败原因没显示出来')
  assert(textOf(rows[0]).includes('1.2s'), '耗时没格式化')
  assert(rows[0].children[0].className.includes('failed'), '失败状态没显色')

  rows[0].dblclick()
  assert(location.href.includes('run=r1'), `双击没带 runId：${location.href}`)
  assert(location.href.includes('flow=workflows%2Fdemo'), '没带流程路径')
})

await checkAsync('按流程筛选：下拉来自流程列表，选中后 listRuns 带 workflow_id', async () => {
  const calls = []
  const { view, nodes } = makeView('runs.js', 'createRunsView',
    ['runsList', 'runsRefresh', 'runsFilter'], {
      calls,
      responses: { 'rpa.listFlows': FLOWS, 'rpa.listRuns': { ok: true, runs: [] } },
    })
  await view.loadFlows()
  await view.refresh()
  const filter = nodes.get('runsFilter')
  assert(filter.children.length === 3, `下拉应有「全部」+2 个流程，实际 ${filter.children.length}`)
  filter.value = 'demo'
  filter.change()
  await new Promise((r) => setImmediate(r))
  const last = calls.filter((c) => c.name === 'rpa.listRuns').pop()
  assert(last.args.workflow_id === 'demo', `筛选没传 workflow_id：${JSON.stringify(last.args)}`)
})

await checkAsync('编辑器认 ?flow= 参数：后台「打开流程」依赖它，丢了就载入默认流程', async () => {
  const mainSrc = fs.readFileSync(path.join(GUI, 'src/main.js'), 'utf8')
  const bootStart = mainSrc.indexOf('async function boot()')
  assert(bootStart >= 0, 'main.js 里没有 boot()')
  // 只看 boot 的开头一段：参数处理必须在「选演示流程」之前，否则会被默认分支盖掉。
  const head = mainSrc.slice(bootStart, bootStart + 2600)
  assert(head.includes("URLSearchParams(query).get('flow')"), 'boot 没读 ?flow= 参数')
  assert(
    head.indexOf("get('flow')") < head.indexOf('DEMO_FLOW_NAME'),
    '?flow= 处理排在默认演示流程之后，会被盖掉',
  )
  assert(head.includes('globalThis.location?.search'), '没做 location 缺省探测：判据沙箱里会 ReferenceError')
  // 参数值不在下拉列表里时必须补一项：新建的流程列表里可能还没有。
  assert(head.includes('flows.some((f) => f.path === requested)'), '没处理「参数不在列表里」的情况')
})

let failed = 0
for (const item of results) {
  if (item.ok) console.log(`PASS ${item.name}`)
  else {
    failed += 1
    console.log(`FAIL ${item.name} — ${item.detail}`)
  }
}
if (failed) {
  console.log(`CONSOLE VIEWS CHECK FAILED (${failed}/${results.length})`)
  process.exit(1)
}
console.log(`CONSOLE VIEWS CHECK PASSED (${results.length}/${results.length})`)
