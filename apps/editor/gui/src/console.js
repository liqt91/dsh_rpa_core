/* 管理后台入口（M118，ADR 0024）：流程 / 定时任务 / 信息板 / 运行历史。
 *
 * 与编辑器（editor.html + main.js）是两个独立入口，共享 style.css 与 boards 模块。
 * 不引 SPA 路由：四个视图就是四个 <section>，切换只改 class。
 *
 * 信息板懒加载：第一次切到那一页才建面板、拉列表（和 M117 在 dock 里的口径一致）。
 * 切走前若有未保存编辑，先问一句——panel.isDirty() 就是给这里用的。
 */
import { ppx } from 'ppx-js'
import { Tabulator } from 'tabulator-tables'
import 'tabulator-tables/dist/css/tabulator_simple.min.css'
import './style.css'
import { createBoardsPanel } from './boards/panel.js'
import { createFlowsView } from './console/flows.js'
import { createRunsView } from './console/runs.js'

const navItems = [...document.querySelectorAll('.consoleNavItem')]
const panels = {}
for (const item of navItems) {
  panels[item.dataset.view] = document.querySelector(`#panel-${item.dataset.view}`)
}

const statusEl = document.querySelector('#consoleStatus')
let statusTimer = null
function setStatus(text) {
  if (!statusEl) return
  statusEl.textContent = text
  statusEl.classList.toggle('show', Boolean(text))
  if (statusTimer) clearTimeout(statusTimer)
  if (text) statusTimer = setTimeout(() => setStatus(''), 6000)
}

let boardsPanel = null
let flowsView = null
let runsView = null
const loaded = { boards: false, runs: false }
let active = 'flows'

function show(view) {
  if (view === active) return
  // 信息板里改了一半就点别的入口，编辑会悄悄没掉——先确认。
  if (active === 'boards' && boardsPanel?.isDirty()) {
    if (!window.confirm('信息板还有未保存的编辑，离开会丢掉。继续？')) return
  }
  active = view
  for (const item of navItems) item.classList.toggle('active', item.dataset.view === view)
  for (const [key, panel] of Object.entries(panels)) {
    panel?.classList.toggle('active', key === view)
  }
  // 每个视图第一次被打开才拉数据：首屏只拉流程列表，别一进后台就打四轮 RPC。
  if (view === 'boards' && !loaded.boards) {
    loaded.boards = true
    boardsPanel?.refresh().catch((error) => setStatus(`信息板读取失败：${error.message || error}`))
  }
  if (view === 'runs' && !loaded.runs) {
    loaded.runs = true
    runsView?.loadFlows().then(() => runsView.refresh())
  }
}

for (const item of navItems) item.addEventListener('click', () => show(item.dataset.view))

boardsPanel = createBoardsPanel({ document, ppx, tabulator: Tabulator, onStatus: setStatus })
flowsView = createFlowsView({
  document,
  ppx,
  onStatus: setStatus,
  confirm: (text) => window.confirm(text),
})
runsView = createRunsView({ document, ppx, onStatus: setStatus })
// 流程是默认页，进后台就看到列表；其余视图等点过去再拉。
flowsView.refresh()

// 顶栏只放工作区路径：它是「这些流程/板到底在哪」的唯一答案，排错时第一句就问它。
ppx
  .call('rpa.bootstrap', {})
  .then((info) => {
    const target = document.querySelector('#consoleWorkspace')
    if (target) {
      target.textContent = info.workspace || ''
      target.title = info.workspace || ''
    }
  })
  .catch((error) => setStatus(`连接失败：${error.code || ''} ${error.message || error}`))
