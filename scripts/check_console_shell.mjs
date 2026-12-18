// 管理后台页骨架判据（M118-S1，进默认门禁）。
//
// 后台页本身没有复杂逻辑，但它承载三条「不写就会静默坏」的约定：
//   1. 入口拓扑：index.html = 后台、editor.html = 编辑器，两个都进 vite 的
//      rollupOptions.input（漏配 ⇒ 打包态 editor.html 404，点「打开流程」白屏）；
//   2. 导航与面板一一对应：console.js 按 data-view 找 #panel-<view>，
//      少一个面板 ⇒ 点导航没反应，而这是**静默**的（classList.toggle 拿到 null 就跳过）；
//   3. 定时任务页必须写明「仅在应用运行时执行」：_purge_runs 在退出时杀子进程，
//      不写这句就是骗用户。
import fs from 'node:fs'
import vm from 'node:vm'
import path from 'node:path'

const ROOT = path.resolve(import.meta.dirname, '..')
const GUI = path.join(ROOT, 'apps/editor/gui')
const read = (p) => fs.readFileSync(path.join(GUI, p), 'utf8')

const consoleHtml = read('index.html')
const editorHtml = read('editor.html')
const consoleSrc = read('src/console.js')
const css = read('src/style.css')
const viteConfig = read('vite.config.js')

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

check('入口拓扑：index.html 是后台、editor.html 是编辑器，各加载自己的 entry', () => {
  assert(consoleHtml.includes('src/console.js'), 'index.html 没加载 console.js')
  assert(consoleHtml.includes('id="consoleNav"'), 'index.html 没有后台导航')
  assert(editorHtml.includes('src/main.js'), 'editor.html 没加载 main.js')
  assert(editorHtml.includes('id="cards"'), 'editor.html 没有流程画布')
  assert(!consoleHtml.includes('src/main.js'), '后台页不该加载编辑器 entry')
  assert(!editorHtml.includes('src/console.js'), '编辑器不该加载后台 entry')
})

check('vite 双入口：两个 html 都进 rollupOptions.input', () => {
  assert(viteConfig.includes('rollupOptions'), 'vite.config.js 没配 rollupOptions')
  for (const name of ['index.html', 'editor.html']) {
    assert(viteConfig.includes(`'${name}'`), `rollupOptions.input 缺 ${name}`)
  }
  // 打包产物两个 html 都在才算数：配错路径时构建照样成功，只是少一个文件。
  const dist = path.join(GUI, 'dist')
  if (fs.existsSync(dist)) {
    for (const name of ['index.html', 'editor.html']) {
      assert(fs.existsSync(path.join(dist, name)), `dist/ 缺 ${name}（重新 build）`)
    }
  }
})

check('导航项与面板一一对应（缺面板 = 点了没反应，且不报错）', () => {
  const views = [...consoleHtml.matchAll(/data-view="([a-z]+)"/g)].map((m) => m[1])
  // 期望集写死：从 HTML 解析再反查 HTML 是恒绿。加入口时这里同步。
  const expected = ['flows', 'schedules', 'boards', 'runs']
  assert(
    JSON.stringify(views) === JSON.stringify(expected),
    `导航项是 ${views.join('/')}，应为 ${expected.join('/')}`,
  )
  for (const view of expected) {
    assert(consoleHtml.includes(`id="panel-${view}"`), `缺 #panel-${view}`)
    assert(consoleSrc.includes(`#panel-${view}`) || consoleSrc.includes('panel-'), 'console.js 没按 view 找面板')
  }
})

check('定时任务页明示「仅在应用运行时执行」（关窗即停，不许让用户以为能无人值守）', () => {
  const start = consoleHtml.indexOf('id="panel-schedules"')
  assert(start >= 0, '缺定时任务面板')
  const end = consoleHtml.indexOf('id="panel-boards"')
  const section = consoleHtml.slice(start, end > start ? end : undefined)
  assert(section.includes('仅在应用运行时执行'), '没写明关窗即停')
  assert(section.includes('consoleNotice'), '提示不该藏在正文里，要是固定提示条')
})

check('编辑器有「← 返回工作台」链接，且用相对路径（打包态 file:// 下 / 会指到盘根）', () => {
  assert(editorHtml.includes('id="backToConsole"'), '编辑器没有返回后台的入口')
  const link = editorHtml.slice(editorHtml.indexOf('id="backToConsole"') - 40)
  assert(link.includes('href="./"'), `返回链接不是相对路径 ./：${link.split('\n')[0]}`)
  assert(css.includes('.backLink'), 'style.css 缺 .backLink')
})

check('后台导航与面板有样式（.active 不显式 display 的话四页会叠在一起）', () => {
  assert(/\.consolePanel\s*\{[^}]*display:\s*none/.test(css), '.consolePanel 默认没隐藏')
  assert(/\.consolePanel\.active\s*\{[^}]*display:\s*flex/.test(css), '.consolePanel.active 没显示')
  assert(/#console\s*\{[^}]*height:\s*100vh/.test(css), '#console 没撑满窗口')
  assert(/\.consoleBody\.boardsBody\s*\{[^}]*padding:\s*0/.test(css), '信息板内容区留着 padding，表格顶不到边')
})

check('导航项文字垂直居中（全局 button{height:26px} 会把文字挤到上缘）', () => {
  // 规则体里有中文注释、注释里还写着 `button { height: 26px }` 这种代码，
  // 所以用 [^}]* 会被注释里的 } 提前截断。先剥掉注释再取声明。
  const bare = css.replace(/\/\*[\s\S]*?\*\//g, '')
  const rule = bare.match(/\.consoleNavItem\s*\{([^}]*)\}/)
  assert(rule, '缺 .consoleNavItem 规则')
  const body = rule[1]
  assert(/display:\s*flex/.test(body), '导航项不是 flex，文字无法垂直居中')
  assert(/align-items:\s*center/.test(body), '没 align-items:center，带徽标的项会和别项不齐')
  const height = body.match(/height:\s*(\d+)px/)
  assert(height && Number(height[1]) >= 30, '导航项高度没显式覆盖全局 26px')
  // 徽标必须紧跟文字：全局 .count 是 margin-left:auto，会把某项撑得和别项不齐。
  const count = bare.match(/\.consoleNavItem \.count\s*\{([^}]*)\}/)
  assert(count && /margin-left:\s*0/.test(count[1]), '徽标没覆盖全局 margin-left:auto')
})

await checkAsync('接线：console.js 真按 data-view 切 active，并在信息板脏时拦住跳页', async () => {
  const classListOf = (node) => ({
    toggle(c, on) {
      const set = new Set(node.className.split(/\s+/).filter(Boolean))
      if (on) set.add(c)
      else set.delete(c)
      node.className = [...set].join(' ')
    },
  })
  const nodes = new Map()
  const make = (id, cls, dataset = {}) => {
    const n = {
      id,
      className: cls,
      dataset,
      handlers: {},
      textContent: '',
      addEventListener(t, fn) { (this.handlers[t] ||= []).push(fn) },
      click() { for (const fn of this.handlers.click || []) fn({}) },
    }
    n.classList = classListOf(n)
    nodes.set(id, n)
    return n
  }
  const navs = ['flows', 'schedules', 'boards', 'runs'].map((v) =>
    make(`nav-${v}`, 'consoleNavItem', { view: v }),
  )
  for (const v of ['flows', 'schedules', 'boards', 'runs']) make(`panel-${v}`, 'consolePanel')
  make('consoleStatus', 'consoleStatus')
  make('consoleWorkspace', 'consoleWorkspace')

  const calls = []
  const copied = []
  const sandbox = {
    document: {
      querySelectorAll: (sel) => (sel === '.consoleNavItem' ? navs : []),
      querySelector: (sel) => (sel.startsWith('#') ? nodes.get(sel.slice(1)) || null : null),
    },
    ppx: { call: async (name, args) => { calls.push(name); return { workspace: '/ws' } } },
    createBoardsPanel: () => ({ refresh: async () => {}, isDirty: () => true }),
    // S2 起后台还建流程/历史两个视图。它们的内部行为由 check_console_views.mjs 管，
    // 这里只验导航切换，所以给空壳；refresh/loadFlows 必须存在，否则切页时会抛。
    createFlowsView: () => ({ refresh: async () => {}, render: () => {} }),
    createRunsView: () => ({ refresh: async () => {}, loadFlows: async () => {} }),
    createSchedulesView: () => ({ refresh: async () => {}, render: () => {} }),
    createAiConfig: () => ({}),
    // import 被剥掉后，顶层引用只能靠沙箱给：console.js 在模块顶部就把表格控件
    // 组装成 tableKit 注入给面板。这里**不真建表格**（本判据只验导航切换），
    // 但名字必须齐全——少给一个，顶层就 ReferenceError，整条接线判据直接失败。
    // （M119 换库时就漏在这里：旧的 Tabulator 空壳留着，ListTable 没补上。）
    ListTable: function ListTable() {},
    themes: { DEFAULT: { extends: (patch) => ({ ...patch }) } },
    InputEditor: function InputEditor() {},
    createGroup: () => null,
    createRect: () => null,
    createText: () => null,
    createCircle: () => null,
    // M120：图片列的缩略图靠 vrender 的 createImage 画。少给一个就是顶层 ReferenceError，
    // 跟 M119 的 ListTable 一样——替身要跟着 console.js 的 import 名单一一补齐。
    createImage: () => null,
    createCells: () => ({}),
    typeIcon: () => '',
    navigator: { clipboard: { writeText: async (text) => { copied.push(text) } } },
    window: { confirm: () => false },
    setTimeout: () => 0,
    clearTimeout: () => {},
    console,
  }
  const src = consoleSrc
    .replace(/^import .*$/gm, '')
    .replace(/from '\.\/boards\/panel\.js'/g, '')
  // 名单从 console.js 的 import 现算，不手抄：拆模块 / 换库后漏补 stub 是这条判据
  // 最常见的死法（M119 漏 ListTable、2026-12 漏 createSchedulesView），
  // 与其等 ReferenceError，不如直接报「哪个名字没补」。
  const imported = [...consoleSrc.matchAll(/^import\s*(?:\{([^}]*)\}|(\w+))\s+from\s/gm)]
    .flatMap((m) => (m[1] ? m[1].split(',') : [m[2]]))
    .map((s) => s.trim().split(/\s+as\s+/).pop().trim())
    .filter(Boolean)
  for (const name of imported) {
    assert(name in sandbox, `console.js import 了 ${name}，但沙箱没补 stub`)
  }
  const ctx = vm.createContext(sandbox)
  vm.runInContext(src, ctx, { filename: 'console.js' })

  navs[2].click() // 点信息板：当前在 flows，应切过去
  assert(nodes.get('panel-boards').className.includes('active'), '点信息板没切页')
  navs[0].click() // 信息板脏 + confirm 返 false ⇒ 不许切走
  assert(
    nodes.get('panel-boards').className.includes('active'),
    '信息板有未保存编辑、用户选了取消，却还是跳走了',
  )
  assert(!nodes.get('panel-flows').className.includes('active'), 'flows 被错误点亮')

  // 工作区路径被省略号截断，点一下要把全文写进剪贴板（不是只报成功）。
  await new Promise((r) => setImmediate(r))
  nodes.get('consoleWorkspace').click()
  await new Promise((r) => setImmediate(r))
  assert(copied.length === 1 && copied[0] === '/ws', `工作区路径没复制全文：${JSON.stringify(copied)}`)
  assert(
    nodes.get('consoleStatus').textContent.includes('已复制'),
    '复制成功没有状态回执',
  )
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
  console.log(`CONSOLE SHELL CHECK FAILED (${failed}/${results.length})`)
  process.exit(1)
}
console.log(`CONSOLE SHELL CHECK PASSED (${results.length}/${results.length})`)
