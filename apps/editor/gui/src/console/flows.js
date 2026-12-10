/* 流程列表视图（M118-S2）。纯 DOM，不引入表格控件：
 * 这里是「管理动作 + 状态一览」，不是数据网格，用不上 Tabulator。
 *
 * 打开流程 = 跳 editor.html?flow=<相对路径>。相对路径由后端给（workflows/<id>/workflow.json），
 * 前端不自己拼——拼错一次就是「点了打开却载入失败」。
 */

export function createFlowsView({ document, ppx, onStatus, confirm }) {
  const el = {
    list: document.querySelector('#flowsList'),
    refresh: document.querySelector('#flowsRefresh'),
    create: document.querySelector('#flowsNew'),
  }
  let items = []
  let busy = false
  let openMenu = null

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

  async function onDelete(item) {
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
      `流程目录 workflows/${item.id}/（含 ${preview.elements} 个元素资产${preview.hasData ? '、数据表格' : ''}）`,
      `该流程的 ${preview.runs} 条运行历史`,
    ].join('\n')
    const yes = confirm?.(`确定删除流程「${item.title}」？\n\n将一并删除：\n${detail}\n\n此操作不可恢复。`)
    if (!yes) return
    await act(
      () => ppx.call('rpa.deleteFlow', { name: item.id }),
      (res) => `已删除 ${item.id}（元素 ${res.removed.elements} 个、历史 ${res.removed.runs} 条）`,
    )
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
      `${item.elementCount} 元素`,
      item.boardCount ? `写入 ${item.boardCount} 块信息板` : null,
      last ? `最近运行 ${last.status}` : '尚未运行',
    ].filter(Boolean)
    main.append(mk('div', 'flowMeta', meta.join(' · ')))
    if (item.error) main.append(mk('div', 'flowError', item.error))
    row.append(main)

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
    add('删除', '', () => { closeMenu(); return onDelete(item) }, null, menu)
    bar.append(menu)
    row.append(bar)
    return row
  }

  function render() {
    if (!el.list) return
    closeMenu()
    el.list.replaceChildren()
    el.list.classList.remove('consoleEmpty')
    if (!items.length) {
      el.list.classList.add('consoleEmpty')
      el.list.textContent = '工作区里还没有流程。点「新建流程」造一个，或在 workflows/ 下放入流程目录。'
      return
    }
    for (const item of items) el.list.append(rowFor(item))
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
  el.create?.addEventListener('click', async () => {
    const name = document.defaultView.prompt?.('新流程 id（英文开头，英文/数字/-_）', '')
    if (!name) return
    const res = await act(() => ppx.call('rpa.createFlow', { name }), () => `已创建 ${name}`)
    if (res) open(res.path)
  })

  render()
  return { refresh, render }
}
