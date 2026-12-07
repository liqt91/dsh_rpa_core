/* 定时任务管理（M118-S3）。所有状态来自服务端 schedules/*.json，
 * 这里不维护第二份调度真值；编辑保存带 revision 乐观锁。 */

export function createSchedulesView({ document, ppx, onStatus, confirm }) {
  const el = {
    list: document.querySelector('#schedulesList'),
    refresh: document.querySelector('#schedulesRefresh'),
    create: document.querySelector('#schedulesNew'),
  }
  let items = []
  let flows = []
  let editing = null
  let busy = false

  function mk(tag, cls, text) {
    const node = document.createElement(tag)
    if (cls) node.className = cls
    if (text != null) node.textContent = text
    return node
  }

  function field(labelText, input) {
    const label = mk('label', 'scheduleField')
    label.append(mk('span', 'scheduleFieldLabel', labelText), input)
    return label
  }

  function input(type, value) {
    const node = mk('input', 'scheduleInput')
    node.type = type
    if (value !== undefined) node.value = value
    return node
  }

  function triggerText(trigger) {
    if (trigger?.kind === 'interval') return `每 ${trigger.minutes} 分钟`
    if (trigger?.kind === 'daily') return `每天 ${trigger.at}`
    return '触发规则无效'
  }

  function timeText(value) {
    if (typeof value !== 'number') return '—'
    const date = new Date(value * 1000)
    return date.toLocaleString('zh-CN', { hour12: false })
  }

  function statusText(item) {
    if (item.error) return '配置错误'
    if (!item.enabled) return '已停用'
    if (item.lastStatus === 'running') return '已触发'
    if (item.lastStatus === 'skipped') return '本次跳过'
    return '等待触发'
  }

  function openEditor(item = null) {
    if (busy) return
    editing = {
      item,
      name: item?.name || '',
      flow: item?.flow || flows[0]?.path || '',
      kind: item?.trigger?.kind || 'interval',
      minutes: item?.trigger?.minutes || 30,
      at: item?.trigger?.at || '09:00',
      enabled: item?.enabled ?? true,
    }
    render()
    el.list.querySelector('.scheduleEditName')?.focus()
  }

  function fillFlowOptions(select, current) {
    const paths = [...new Set([...flows.map((flow) => flow.path), ...(current ? [current] : [])])]
    for (const path of paths) {
      const flow = flows.find((item) => item.path === path)
      const option = mk('option', '', flow ? `${flow.title}（${flow.id}）` : `${path}（文件已不存在）`)
      option.value = path
      select.append(option)
    }
    select.value = current
  }

  function editForm(item) {
    const form = mk('div', 'scheduleEdit')
    const title = mk('div', 'scheduleEditTitle', item ? `编辑任务 · ${item.id}` : '新建定时任务')
    form.append(title)
    const grid = mk('div', 'scheduleEditGrid')
    const name = input('text', editing.name)
    name.classList.add('scheduleEditName')
    name.maxLength = 120
    const flow = mk('select', 'scheduleInput')
    fillFlowOptions(flow, editing.flow)
    const kind = mk('select', 'scheduleInput')
    for (const [value, label] of [['interval', '每 N 分钟'], ['daily', '每天 HH:MM']]) {
      const option = mk('option', '', label)
      option.value = value
      kind.append(option)
    }
    kind.value = editing.kind
    const minutes = input('number', editing.minutes)
    minutes.min = '1'
    minutes.max = '10080'
    minutes.step = '1'
    const at = input('time', editing.at)
    const enabled = input('checkbox')
    enabled.checked = editing.enabled
    const syncKind = () => {
      minutes.disabled = kind.value !== 'interval'
      at.disabled = kind.value !== 'daily'
    }
    kind.addEventListener('change', syncKind)
    syncKind()
    grid.append(
      field('任务名称', name),
      field('流程', flow),
      field('触发方式', kind),
      field('间隔分钟（1–10080）', minutes),
      field('每天时间（本机时区）', at),
      field('启用任务', enabled),
    )
    form.append(grid)
    const error = mk('div', 'scheduleEditError')
    const actions = mk('div', 'scheduleEditActions')
    const save = mk('button', 'primary', '保存任务')
    save.type = 'button'
    save.addEventListener('click', async () => {
      const trigger = kind.value === 'interval'
        ? { kind: 'interval', minutes: Number(minutes.value) }
        : { kind: 'daily', at: at.value }
      const payload = {
        id: item?.id || '',
        revision: item?.revision,
        name: name.value,
        flow: flow.value,
        trigger,
        enabled: enabled.checked,
      }
      await act(
        () => ppx.call('rpa.saveSchedule', { schedule: payload }),
        () => `已保存「${payload.name}」`,
      )
    })
    const cancel = mk('button', '', '取消')
    cancel.type = 'button'
    cancel.addEventListener('click', () => { editing = null; render() })
    actions.append(save, cancel, error)
    form.append(actions)
    return form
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
      editing = null
      return res
    } catch (error) {
      onStatus?.(String(error?.message || error))
      return null
    } finally {
      busy = false
      await refresh(false)
    }
  }

  function rowFor(item) {
    const row = mk('div', `scheduleRow${item.error ? ' error' : ''}`)
    const main = mk('div', 'scheduleMain')
    const title = mk('div', 'scheduleTitle', item.name || item.id)
    title.title = item.id
    const badge = mk('span', `scheduleState ${item.enabled && !item.error ? 'on' : ''}`, statusText(item))
    title.append(badge)
    main.append(title)
    const meta = [
      triggerText(item.trigger),
      item.flow || '流程缺失',
      item.enabled && !item.error ? `下次 ${timeText(item.nextRunAt)}` : null,
      item.lastRunAt ? `上次 ${item.lastRunAt}` : '尚未触发',
    ].filter(Boolean)
    main.append(mk('div', 'scheduleMeta', meta.join(' · ')))
    if (item.lastError) main.append(mk('div', 'scheduleError', item.lastError))
    if (item.error) main.append(mk('div', 'scheduleError', item.error))
    row.append(main)
    const actions = mk('div', 'scheduleActions')
    const add = (label, handler, cls = '') => {
      const button = mk('button', cls, label)
      button.type = 'button'
      button.disabled = busy || Boolean(item.error && label !== '删除')
      button.addEventListener('click', handler)
      actions.append(button)
    }
    add('编辑', () => openEditor(item))
    add(item.enabled ? '停用' : '启用', async () => {
      await act(
        () => ppx.call('rpa.saveSchedule', {
          schedule: { ...item, enabled: !item.enabled },
        }),
        () => `已${item.enabled ? '停用' : '启用'}「${item.name}」`,
      )
    })
    add('立即运行', async () => {
      await act(
        () => ppx.call('rpa.runScheduleNow', { id: item.id }),
        (res) => `已触发「${item.name}」 · ${res.runId || ''}（结果看运行历史）`,
      )
    }, 'primary')
    add('删除', async () => {
      const yes = confirm?.(`确定删除定时任务「${item.name}」？\n\n只删除任务配置，不删除流程和已有运行历史。`)
      if (!yes) return
      await act(() => ppx.call('rpa.deleteSchedule', { id: item.id }), () => `已删除「${item.name}」`)
    }, 'danger')
    row.append(actions)
    return row
  }

  function render() {
    if (!el.list) return
    el.list.replaceChildren()
    el.list.classList.remove('consoleEmpty')
    if (editing) {
      el.list.append(editForm(editing.item))
      return
    }
    if (!items.length) {
      el.list.classList.add('consoleEmpty')
      el.list.textContent = '还没有定时任务。新建后选择「每 N 分钟」或「每天 HH:MM」。应用关闭后不会执行，也不会补跑。'
      return
    }
    for (const item of items) el.list.append(rowFor(item))
  }

  async function refresh(loadFlows = true) {
    try {
      if (loadFlows) {
        const response = await ppx.call('rpa.listFlows', {})
        flows = response?.flows || []
      }
      const response = await ppx.call('rpa.listSchedules', {})
      if (!response || response.ok === false) {
        onStatus?.(`${response?.code || 'FAILED'}：${response?.error || '任务读取失败'}`)
        return []
      }
      items = response.schedules || []
    } catch (error) {
      onStatus?.(`定时任务读取失败：${error?.message || error}`)
      items = []
    }
    render()
    return items
  }

  el.refresh?.addEventListener('click', () => refresh())
  el.create?.addEventListener('click', () => openEditor())
  render()
  return { refresh, render }
}
