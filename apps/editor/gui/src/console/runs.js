/* 运行历史视图（M118-S2）：全局列表 + 按流程筛选 + 跳编辑器看时间线。
 *
 * 这是「定时任务到底跑没跑成」的唯一查看处，所以状态列必须显色、失败要能看到原因，
 * 不能只显示一行「有记录」。数据来自 run_history（M25），本文件不做任何持久化。
 */

const STATUS_LABEL = {
  succeeded: '成功',
  failed: '失败',
  cancelled: '已取消',
  paused: '已暂停',
  abandoned: '已放弃',
  unknown: '未知',
}

export function createRunsView({ document, ppx, onStatus }) {
  const el = {
    list: document.querySelector('#runsList'),
    refresh: document.querySelector('#runsRefresh'),
    filter: document.querySelector('#runsFilter'),
  }
  let items = []
  let flows = []
  let filter = ''

  function mk(tag, cls, text) {
    const n = document.createElement(tag)
    if (cls) n.className = cls
    if (text != null) n.textContent = text
    return n
  }

  function formatTime(value) {
    if (!value) return '—'
    const date = new Date(value)
    return Number.isNaN(date.getTime()) ? String(value) : date.toLocaleString()
  }

  function formatDuration(ms) {
    if (ms == null) return '—'
    return ms < 1000 ? `${ms}ms` : `${(ms / 1000).toFixed(1)}s`
  }

  function rowFor(item) {
    const row = mk('div', 'runRow')
    row.dataset.runId = item.runId
    const status = mk('span', `runStatus ${item.status}`, STATUS_LABEL[item.status] || item.status)
    row.append(status)
    row.append(mk('span', 'runFlow', item.workflowId || '—'))
    row.append(mk('span', 'runTime', formatTime(item.endedAt || item.startedAt)))
    row.append(mk('span', 'runDuration', formatDuration(item.durationMs)))
    row.append(mk('span', 'runSteps', item.completedSteps ? `${item.completedSteps} 步` : ''))
    if (item.errorMessage) {
      const reason = mk('span', 'runError', item.errorMessage)
      reason.title = item.errorMessage
      row.append(reason)
    }
    // 双击进编辑器看时间线：带着 runId，编辑器据此载入该次运行的事件。
    row.addEventListener('dblclick', () => {
      const path = `workflows/${item.workflowId}/workflow.json`
      document.defaultView.location.href =
        `./editor.html?flow=${encodeURIComponent(path)}&run=${encodeURIComponent(item.runId)}`
    })
    row.title = '双击在编辑器中打开这次运行'
    return row
  }

  function render() {
    if (!el.list) return
    el.list.replaceChildren()
    el.list.classList.remove('consoleEmpty')
    if (!items.length) {
      el.list.classList.add('consoleEmpty')
      el.list.textContent = filter ? '这个流程还没有运行记录。' : '还没有运行记录。'
      return
    }
    const head = mk('div', 'runRow runHead')
    for (const label of ['状态', '流程', '时间', '耗时', '步数', '']) {
      head.append(mk('span', '', label))
    }
    el.list.append(head)
    for (const item of items) el.list.append(rowFor(item))
  }

  function renderFilter() {
    if (!el.filter) return
    el.filter.replaceChildren()
    const all = document.createElement('option')
    all.value = ''
    all.textContent = '全部流程'
    el.filter.append(all)
    for (const id of flows) {
      const option = document.createElement('option')
      option.value = id
      option.textContent = id
      el.filter.append(option)
    }
    el.filter.value = filter
  }

  async function refresh() {
    try {
      const res = await ppx.call('rpa.listRuns', { workflow_id: filter, limit: 200 })
      items = (res && res.runs) || []
    } catch (error) {
      onStatus?.(`运行历史读取失败：${error?.message || error}`)
      items = []
    }
    render()
    return items
  }

  async function loadFlows() {
    try {
      const res = await ppx.call('rpa.listFlows', {})
      flows = ((res && res.flows) || []).map((f) => f.id)
      renderFilter()
    } catch {
      /* 筛选器拉不到就只剩「全部」，不影响历史本身可读 */
    }
  }

  el.refresh?.addEventListener('click', () => refresh())
  el.filter?.addEventListener('change', () => {
    filter = el.filter.value
    refresh()
  })

  render()
  return { refresh, loadFlows }
}
