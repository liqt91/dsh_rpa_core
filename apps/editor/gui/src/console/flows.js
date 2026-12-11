/* 流程列表视图（M118-S2）。纯 DOM，不引入表格控件：
 * 这里是「管理动作 + 状态一览」，不是数据网格，用不上 Tabulator。
 *
 * 打开流程 = 跳 editor.html?flow=<相对路径>。相对路径由后端给（workflows/<id>/workflow.json），
 * 前端不自己拼——拼错一次就是「点了打开却载入失败」。
 */

const STATUS_LABEL = {
  succeeded: '成功',
  failed: '失败',
  cancelled: '已取消',
  paused: '已暂停',
  abandoned: '已放弃',
  unknown: '未知',
}

function runTime(value) {
  if (!value) return ''
  const d = new Date(value)
  if (Number.isNaN(d.getTime())) return ''
  const pad = (n) => String(n).padStart(2, '0')
  return `${d.getMonth() + 1}/${d.getDate()} ${pad(d.getHours())}:${pad(d.getMinutes())}`
}

export function createFlowsView({ document, ppx, onStatus, confirm }) {
  const el = {
    list: document.querySelector('#flowsList'),
    refresh: document.querySelector('#flowsRefresh'),
    create: document.querySelector('#flowsNew'),
    search: document.querySelector('#flowsSearch'),
    sort: document.querySelector('#flowsSort'),
  }
  let items = []
  let busy = false
  let query = ''
  let sortBy = 'recent'
  let openMenu = null
  // 同一时刻只允许一个运行（后端 startRun 也这么拦）。记录 flowId 是为了
  // 渲染时知道哪一行该显示「停止」、其余行的「运行」该禁用。
  let activeRun = null

  // 同时只开一个 ⋯ 菜单：多个菜单展开时会互相盖住，且不知道点的是哪行的操作。
  function closeMenu() {
    if (openMenu) openMenu.classList.remove('open')
    openMenu = null
  }

  function mk(tag, cls, text) {
    const n = document.createElement(tag)
    if (cls) n.className = cls
    if (text != null) n.textContent = text
    return n
  }

  function open(path) {
    // 相对跳转到编辑器；`./editor.html` 在 dev 与 file:// 两种形态下都成立。
    document.defaultView.location.href = `./editor.html?flow=${encodeURIComponent(path)}`
  }

  async function act(fn, successText) {
    if (busy) return
    busy = true
    render()
    try {
      const res = await fn()
      if (!res || res.ok === false) {
        onStatus?.(`${res?.code || 'FAILED'}：${res?.error || '操作失败'}`)
        return null
      }
      if (successText) onStatus?.(successText(res))
      return res
    } catch (error) {
      onStatus?.(String(error?.message || error))
      return null
    } finally {
      busy = false
      await refresh()
    }
  }

  async function onDelete(item, host) {
    const preview = await ppx.call('rpa.flowDeletePreview', { name: item.id })
    if (!preview || preview.ok === false) {
      onStatus?.(`${preview?.code || 'FAILED'}：${preview?.error || '读取失败'}`)
      return
    }
    if (preview.open) {
      onStatus?.('这个流程正在编辑器中打开，先关闭再删除')
      return
    }
    // 连带范围写进确认文案（ADR 0017 §2.4）：用户得知道删掉的不只是一个 json。
    const detail = [
      `流程目录 workflows/${item.id}/（含 ${preview.elements ?? 0} 个元素资产${preview.hasData ? '、数据表格' : ''}）`,
      `该流程的 ${preview.runs ?? 0} 条运行历史`,
    ].join('\n')
    const text = `确定删除流程「${item.title}」？\n\n将一并删除：\n${detail}\n\n此操作不可恢复。`
    // 与编辑器删节点同一个气泡形态：贴着操作按钮就地确认，不用居中的系统框。
    const box = mk('div', 'confirmPop flowConfirmPop')
    box.setAttribute?.('role', 'alertdialog')
    box.append(mk('div', 'confirmPopText', text))
    const actions = mk('div', 'confirmPopActions')
    const cancel = mk('button', 'confirmPopCancel', '取消')
    const ok = mk('button', 'confirmPopOk', '删除')
    cancel.type = ok.type = 'button'
    cancel.addEventListener('click', () => box.classList.add('hidden'))
    ok.addEventListener('click', () => {
      box.classList.add('hidden')
      return act(
        () => ppx.call('rpa.deleteFlow', { name: item.id }),
        (res) => `已删除 ${item.id}（元素 ${res.removed.elements} 个、历史 ${res.removed.runs} 条）`,
      )
    })
    actions.append(cancel, ok)
    box.append(actions)
    // 一行只留一个确认气泡：旧气泡不关掉，点删除时会出现两份「确定删除」。
    for (const old of host.querySelectorAll?.('.flowConfirmPop') || []) old.classList.add('hidden')
    host.append(box)
  }

  function rowFor(item) {
    const row = mk('div', 'flowRow')
    if (item.error) row.classList.add('error')

    const main = mk('div', 'flowMain')
    const title = mk('div', 'flowTitle', item.title)
    title.title = item.id
    main.append(title)
    const last = item.lastRun
    const meta = [
      item.id,
      item.nodeCount != null ? `${item.nodeCount} 节点` : null,
      item.elementCount ? `${item.elementCount} 元素` : null,
      item.boardCount ? `写入 ${item.boardCount} 块信息板` : null,
    ].filter(Boolean)
    main.append(mk('div', 'flowMeta', meta.join(' · ')))
    if (item.error) main.append(mk('div', 'flowError', item.error))
    row.append(main)

    // 状态是独立固定列，不再塞在 flowMain 的 flex 行里：
    // 标题/meta 每行长短不一，混排时「尚未运行」的 x 位置随行漂移，扫列表对不齐。
    const state = mk('div', 'flowState')
    if (activeRun && activeRun.flowId === item.id) {
      state.append(mk('span', 'flowStatus running', '运行中…'))
    } else if (last) {
      state.append(mk('span', 'flowStateLabel', '最近运行 '))
      state.append(mk('span', `flowStatus ${last.status || 'unknown'}`,
        STATUS_LABEL[last.status] || last.status || '未知'))
      const when = runTime(last.endedAt || last.startedAt)
      if (when) state.append(mk('span', 'flowWhen', ` · ${when}`))
    } else {
      state.append(mk('span', 'flowNever', '尚未运行'))
    }
    row.append(state)

    const bar = mk('div', 'flowActions')
    const add = (label, cls, handler, titleText, host = bar) => {
      const b = mk('button', cls || '', label)
      b.type = 'button'
      if (titleText) b.title = titleText
      b.disabled = busy
      b.addEventListener('click', handler)
      host.append(b)
      return b
    }

    const menu = mk('div', 'flowMenu')
    const running = activeRun && activeRun.flowId === item.id
    if (running) {
      add('停止', 'flowStop', () => stopRun(), '终止这次运行')
    } else {
      // startRun 不收 inputs：这里用流程声明的默认参数直接跑，要填参数请进编辑器。
      const runBtn = add('运行', 'flowRun', () => startRun(item), '用流程默认参数直接运行（要填参数请打开编辑器）')
      runBtn.disabled = busy || Boolean(activeRun)
    }
    add('打开', 'primary', () => { closeMenu(); open(item.path) })
    const more = add('⋯', 'flowMore', () => {
      const wasOpen = openMenu === menu
      closeMenu()
      if (!wasOpen) {
        menu.classList.add('open')
        openMenu = menu
      }
    }, '更多操作')
    more.setAttribute?.('aria-label', '更多操作')
    add('复制', '', async () => {
      closeMenu()
      const name = document.defaultView.prompt?.('复制为（流程 id，英文/数字/-_）', `${item.id}-copy`)
      if (!name) return
      await act(() => ppx.call('rpa.copyFlow', { name: item.id, new_name: name }), () => `已复制为 ${name}`)
    }, null, menu)
    add('改名', '', async () => {
      closeMenu()
      const name = document.defaultView.prompt?.('新流程 id', item.id)
      if (!name || name === item.id) return
      await act(() => ppx.call('rpa.renameFlow', { name: item.id, new_name: name }), () => `已改名为 ${name}`)
    }, null, menu)
    add('删除', '', () => { closeMenu(); return onDelete(item, bar) }, null, menu)
    bar.append(menu)
    row.append(bar)
    return row
  }

  // 搜索只看名称/id：meta 里「尚未运行」这类状态词不是流程身份，搜它只会误导。
  // 排序的「最近修改」用后端给的 modifiedAt，不拿 lastRun 冒充——跑过的老流程不该排到前面。
  function visibleItems() {
    const q = query.trim().toLocaleLowerCase()
    const matched = items.filter((item) =>
      !q || String(item.title || '').toLocaleLowerCase().includes(q)
        || String(item.id || '').toLocaleLowerCase().includes(q),
    )
    const byName = (a, b) => String(a.title || a.id || '').localeCompare(String(b.title || b.id || ''), 'zh-CN')
    const comparers = {
      recent: (a, b) => (b.modifiedAt || 0) - (a.modifiedAt || 0) || byName(a, b),
      name: byName,
      elements: (a, b) => (b.elementCount || 0) - (a.elementCount || 0) || byName(a, b),
    }
    return matched.sort(comparers[sortBy] || comparers.recent)
  }

  function createFlow() {
    const name = document.defaultView.prompt?.('新流程 id（英文开头，英文/数字/-_）', '')
    if (!name) return
    return act(() => ppx.call('rpa.createFlow', { name }), () => `已创建 ${name}`).then((res) => {
      if (res) open(res.path)
    })
  }

  // 在列表里直接跑：show_float=true，与「定时任务立即运行」同口径——离开页面也该看得见。
  // 轮询只问状态（since=0 的事件在列表页没人消费，不取），结束后刷新列表让 lastRun 回连。
  async function startRun(item) {
    if (activeRun || busy) return
    const res = await ppx.call('rpa.startRun', { path: item.path, show_float: true })
    if (!res || res.ok === false) {
      onStatus?.(`${res?.code || 'FAILED'}：${res?.error || '启动失败'}`)
      return
    }
    activeRun = { runId: res.runId, flowId: item.id }
    onStatus?.(`已开始运行「${item.title}」（运行中可停止）`)
    render()
    pollRun(res.runId)
  }

  async function pollRun(runId) {
    // 用 setTimeout 而不是 setInterval：上一次没回就不再叠请求，慢机器上不会积压。
    const timer = (fn, ms) => (document.defaultView.setTimeout || setTimeout)(fn, ms)
    const tick = async () => {
      if (!activeRun || activeRun.runId !== runId) return
      const res = await ppx.call('rpa.runPoll', { run_id: runId, since: 0 })
      if (!res || res.ok === false) {
        activeRun = null
        onStatus?.(`${res?.code || 'FAILED'}：${res?.error || '运行状态读取失败'}`)
        render()
        return
      }
      if (res.running) {
        timer(tick, 1000)
        return
      }
      const status = res.result?.status || (res.cancelled ? 'cancelled' : 'unknown')
      activeRun = null
      onStatus?.(`运行结束：${STATUS_LABEL[status] || status}`)
      await refresh()
    }
    timer(tick, 500)
  }

  async function stopRun() {
    if (!activeRun) return
    const runId = activeRun.runId
    await ppx.call('rpa.cancelRun', { run_id: runId })
    // 状态交给轮询收尾：cancelRun 返回时子进程未必已退出，立刻刷新会显示「仍在运行」。
  }

  function render() {
    if (!el.list) return
    closeMenu()
    el.list.replaceChildren()
    el.list.classList.remove('consoleEmpty')
    const shown = visibleItems()
    if (!shown.length) {
      el.list.classList.add('consoleEmpty')
      const box = mk('div', 'flowEmpty')
      box.append(mk('div', '', items.length
        ? `没有匹配「${query.trim()}」的流程。换个名称或 id 试试。`
        : '工作区里还没有流程。创建一条，或在 workflows/ 下放入流程目录。'))
      if (!items.length) {
        const btn = mk('button', 'primary', '新建流程')
        btn.type = 'button'
        btn.disabled = busy
        btn.addEventListener('click', createFlow)
        box.append(btn)
      }
      el.list.append(box)
      return
    }
    for (const item of shown) el.list.append(rowFor(item))
  }

  async function refresh() {
    try {
      const res = await ppx.call('rpa.listFlows', {})
      items = (res && res.flows) || []
    } catch (error) {
      onStatus?.(`流程列表读取失败：${error?.message || error}`)
      items = []
    }
    render()
    return items
  }

  el.refresh?.addEventListener('click', () => refresh())
  el.create?.addEventListener('click', createFlow)
  el.search?.addEventListener('input', () => {
    query = el.search.value || ''
    render()
  })
  el.sort?.addEventListener('change', () => {
    sortBy = el.sort.value || 'recent'
    render()
  })

  render()
  return { refresh, render }
}
