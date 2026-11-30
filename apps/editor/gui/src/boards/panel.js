/* 信息板（board）面板：左栏板列表 + 右栏 Tabulator 表格（M117-S2/S3，M118 搬家）。
 *
 * board 是**工作区级**资产：`WORKSPACE/boards/<id>.json`，多个流程可写同一块，
 * 流程节点只存 board id。M118 起它住在管理后台页，不再是编辑器底栏的 tab——
 * 「不属于任何流程」的东西不该寄生在「编辑单个流程」的界面里。
 *
 * 模块边界：本文件不 import 任何东西，DOM / ppx / Tabulator 全部由调用方注入。
 * 这样判据脚本可以用最小 DOM shim + 假 Tabulator 真跑全部交互（含保存冲突、
 * 截断只读），不必装真控件，也不必把 5000 行的编辑器 main.js 灌进沙箱。
 *
 * 两条硬约定：
 * - 所有单元格一律 `plaintext`：board 里的值可能来自抓取的网页文本，当 HTML 渲染
 *   就是 XSS 入口。图片列返回固定占位文案，不回显用户内容。
 * - 截断的板整体只读：后端超 5000 行会截断，此时保存等于把没显示的那一半整段删掉。
 */

/** 行结构键的前缀：写入方 / 写入时间，由后端生成，界面只读。 */
export const BOARD_ALIGN = { number: 'right', boolean: 'center', date: 'center' }
// 列类型 → Tabulator 编辑器。没列在这里的（image）不给编辑器 = 只读。
export const BOARD_EDITOR = { text: 'input', number: 'number', boolean: 'tickCross', date: 'input' }

/** board.json 的列声明 → Tabulator 列配置（纯函数，判据直接调）。 */
export function boardColumns(columns) {
  const out = (columns || []).map((col) => {
    const item = {
      title: col.label || col.key,
      field: col.key,
      width: col.width,
      hozAlign: BOARD_ALIGN[col.type],
      sorter: col.type === 'number' ? 'number' : 'string',
      formatter: 'plaintext',
    }
    // 图片列目前只占位：真正的缩略图要 boardAsset + assets 目录，在 M117-S4。
    if (col.type === 'image') {
      item.formatter = () => '[图片]'
    } else if (col.editable !== false) {
      // `editable: false` 是板自己的声明（比如流程算出来的只读列），界面不许绕过。
      item.editor = col.type === 'select' ? 'list' : BOARD_EDITOR[col.type] || 'input'
      if (col.type === 'select' && Array.isArray(col.options)) {
        item.editorParams = { values: col.options }
      }
    }
    return item
  })
  // 下划线开头的是行结构键（写入方 / 写入时间），排在业务列之后，方便核对来源；
  // 不给 editor = 不可编辑，溯源字段被手改就没意义了。
  out.push({ title: '来源', field: '_source', width: 110, formatter: 'plaintext' })
  out.push({ title: '写入时间', field: '_at', width: 170, formatter: 'plaintext' })
  return out
}

/** 「姓名, 年龄」→ 列声明；中文逗号也认，重名去重（后端会拒重复 key）。 */
export function boardColumnsFromText(text) {
  const keys = String(text || '')
    .split(/[,，]/)
    .map((item) => item.trim())
    .filter(Boolean)
  const unique = [...new Set(keys)]
  if (!unique.length) return [{ key: 'content', label: '内容', type: 'text' }]
  return unique.map((key) => ({ key, label: key, type: 'text' }))
}

/**
 * 建面板。`host` 里必须已有一组 #boardsXxx 节点（HTML 骨架负责）。
 *
 * @param {object} options
 * @param {Document} options.document 页面 document（判据给 shim）
 * @param {object} options.ppx RPC 客户端，只需 `call(name, args)`
 * @param {object} [options.tabulator] Tabulator 构造器；缺省时走降级提示
 * @param {(text: string) => void} [options.onStatus] 保存成功等简报的回吐口
 */
export function createBoardsPanel({ document, ppx, tabulator, onStatus }) {
  const el = {}
  for (const id of [
    'boardsCount', 'boardsRefresh', 'boardsNew', 'boardsNewForm', 'boardsNewId',
    'boardsNewColumns', 'boardsNewConfirm', 'boardsNewCancel', 'boardsList',
    'boardsTitle', 'boardsGrid', 'boardsNote', 'boardsAddRow', 'boardsDeleteRow',
    'boardsSave', 'boardsRevert',
  ]) {
    el[id] = document.querySelector(`#${id}`)
  }

  let items = []
  let activeId = null
  let error = ''
  let busy = false
  let grid = null
  // 表格实例认的是**容器**：容器换掉（重建面板）时必须跟着重建，否则数据写进旧节点。
  let gridHost = null
  let revision = null
  let dirty = false
  let selectedId = null
  let locked = false

  function mk(tag, cls, text) {
    const n = document.createElement(tag)
    if (cls) n.className = cls
    if (text != null) n.textContent = text
    return n
  }

  function renderNote() {
    if (el.boardsNote) {
      el.boardsNote.className = error ? 'boardsNote error' : 'boardsNote'
      el.boardsNote.textContent = busy ? '读取中…' : error
    }
    if (el.boardsCount) el.boardsCount.textContent = items.length ? String(items.length) : ''
    if (el.boardsRefresh) el.boardsRefresh.disabled = busy
  }

  function renderList() {
    if (!el.boardsList) return
    el.boardsList.replaceChildren()
    if (!items.length) {
      el.boardsList.append(
        mk(
          'div',
          'boardsEmpty',
          '工作区里还没有信息板。点「新建」造一块，或在流程里用 board.append 写入。',
        ),
      )
      renderNote()
      return
    }
    for (const item of items) {
      const row = mk('button', 'boardRow')
      row.type = 'button'
      row.dataset.boardId = item.id
      if (item.id === activeId) row.classList.add('active')
      if (item.error) row.classList.add('error')
      row.append(mk('span', 'boardRowTitle', item.title || item.id))
      row.append(
        mk(
          'span',
          'boardRowMeta',
          item.error ? '读取失败' : `${item.rowCount} 行 · ${item.columnCount} 列`,
        ),
      )
      // 坏板也能点：点了看具体报错，比「列表里静默少一条」好查。
      row.addEventListener('click', () => open(item.id))
      el.boardsList.append(row)
    }
    renderNote()
  }

  function showEmpty(text) {
    if (grid) {
      grid.destroy?.()
      grid = null
      gridHost = null
    }
    if (el.boardsGrid) el.boardsGrid.replaceChildren(mk('div', 'boardsEmpty', text))
  }

  function ensureGrid() {
    if (!el.boardsGrid) return null
    if (grid && gridHost === el.boardsGrid) return grid
    const Ctor = tabulator
    // 控件不可用时给一条明确提示，不留白屏——静默失败最难查。
    if (!Ctor) return null
    grid = new Ctor(el.boardsGrid, {
      height: '100%',
      layout: 'fitDataStretch',
      index: '_id',
      placeholder: '这块板还没有数据',
      reactiveData: false,
      selectableRows: true,
    })
    // 编辑与选中只改本地脏标记，落盘要用户点「保存」：运行时可能正在往同一块板追加，
    // 边改边存会把刚追加的行覆盖掉。
    grid.on?.('cellEdited', () => markDirty())
    grid.on?.('rowSelected', (row) => {
      selectedId = row?.getData?.()._id || null
      renderDirty()
    })
    grid.on?.('rowDeselected', () => {
      selectedId = null
      renderDirty()
    })
    gridHost = el.boardsGrid
    return grid
  }

  function renderDirty() {
    const live = Boolean(grid) && activeId !== null && !locked
    if (el.boardsSave) el.boardsSave.disabled = !live || !dirty || busy
    if (el.boardsRevert) el.boardsRevert.disabled = !live || !dirty || busy
    if (el.boardsAddRow) el.boardsAddRow.disabled = !live || busy
    if (el.boardsDeleteRow) el.boardsDeleteRow.disabled = !live || !selectedId || busy
    if (el.boardsTitle) {
      if (dirty) el.boardsTitle.classList.add('dirty')
      else el.boardsTitle.classList.remove('dirty')
    }
  }

  function markDirty() {
    // 截断的板不许改：本地改了也存不下去（保存会删掉没显示的那一半）。
    if (locked) return
    dirty = true
    renderDirty()
  }

  function apply(res) {
    const board = res.board || {}
    const total = res.rowTotal ?? (board.rows || []).length
    // revision 与界面显示的同源：保存时原样带回做乐观锁，别从别处推。
    revision = typeof board.revision === 'number' ? board.revision : null
    dirty = false
    selectedId = null
    // 截断的板只读：保存会把「没显示的那一半」整段删掉。
    locked = Boolean(res.truncated)
    if (el.boardsTitle) {
      const bits = [board.title || board.id, `${total} 行`, `r${board.revision}`]
      // 截断必须写在脸上：少显示一半却不说，比慢更糟。
      if (res.truncated) bits.push(`只显示前 ${(board.rows || []).length} 行（只读）`)
      el.boardsTitle.textContent = bits.join(' · ')
      el.boardsTitle.className = res.truncated ? 'boardsTitle warn' : 'boardsTitle'
    }
    const table = ensureGrid()
    if (!table) {
      showEmpty('表格控件未加载：重新构建前端产物后再试。')
      renderDirty()
      return
    }
    table.setColumns(boardColumns(board.columns))
    table.setData(board.rows || [])
    renderDirty()
  }

  async function open(id) {
    if (busy) return
    // 切走会丢掉没保存的编辑，先问一句——「点了另一块板，改的东西没了」最招骂。
    if (dirty && id !== activeId) {
      const go = document.defaultView?.confirm?.('当前编辑还没保存，切换会丢掉。继续？')
      if (go === false) return
    }
    activeId = id
    error = ''
    renderList()
    busy = true
    renderNote()
    try {
      const res = await ppx.call('rpa.readBoard', { board_id: id })
      if (!res || res.ok === false) {
        error = `${res?.code || 'READ_FAILED'}：${res?.error || '读取失败'}`
        showEmpty(error)
        renderList()
        return
      }
      apply(res)
    } catch (err) {
      error = `${err?.code || '读取失败'}：${String(err?.message || err)}`
      showEmpty(error)
    } finally {
      busy = false
      renderNote()
    }
  }

  async function refresh() {
    if (busy) return
    busy = true
    error = ''
    renderNote()
    let target = null
    try {
      const res = await ppx.call('rpa.listBoards', {})
      items = (res && res.boards) || []
      if (!items.some((item) => item.id === activeId)) {
        activeId = items.length ? items[0].id : null
      }
      target = activeId
      renderList()
    } catch (err) {
      error = `${err?.code || '读取失败'}：${String(err?.message || err)}`
      renderList()
    } finally {
      busy = false
      renderNote()
    }
    if (target) await open(target)
    else if (!error) showEmpty('工作区里还没有信息板。')
  }

  function toggleNew(show) {
    if (!el.boardsNewForm) return
    el.boardsNewForm.hidden = !show
    if (!show) return
    error = ''
    renderNote()
    if (el.boardsNewId) el.boardsNewId.value = ''
    if (el.boardsNewColumns) el.boardsNewColumns.value = ''
    el.boardsNewId?.focus?.()
  }

  async function submitNew() {
    if (busy) return
    const id = String(el.boardsNewId?.value || '').trim()
    if (!id) {
      // 本地先拦：id 格式由后端 `validate_board_id` 判，空值没必要走一趟 RPC。
      error = '板 id 不能为空'
      renderNote()
      return
    }
    busy = true
    error = ''
    renderNote()
    try {
      const res = await ppx.call('rpa.createBoard', {
        board_id: id,
        columns: boardColumnsFromText(el.boardsNewColumns?.value),
      })
      if (!res || res.ok === false) {
        error = `${res?.code || 'CREATE_FAILED'}：${res?.error || '创建失败'}`
        return
      }
      toggleNew(false)
      activeId = res.board?.id || id
    } catch (err) {
      error = `${err?.code || '创建失败'}：${String(err?.message || err)}`
    } finally {
      busy = false
      renderNote()
    }
    // 失败时表单留在原地（改个名再试）；成功才重拉列表。
    if (!error) await refresh()
  }

  async function save() {
    if (!grid || !activeId || busy || locked) return
    if (revision === null) {
      error = '这块板的版本未知（读取不完整），先刷新再改'
      renderNote()
      return
    }
    const rows = typeof grid.getData === 'function' ? grid.getData() : []
    busy = true
    error = ''
    renderNote()
    renderDirty()
    try {
      const res = await ppx.call('rpa.saveBoard', {
        board_id: activeId,
        rows,
        base_revision: revision,
      })
      if (!res || res.ok === false) {
        // 冲突说得具体：用户要知道磁盘上是第几版、自己基于第几版。
        error =
          res?.code === 'BOARD_CONFLICT'
            ? `BOARD_CONFLICT：这块板已被其他流程改过（磁盘 r${res.actual}，你基于 r${res.expected}）。点「刷新」看最新数据再决定。`
            : `${res?.code || 'SAVE_FAILED'}：${res?.error || '保存失败'}`
        renderNote()
        return
      }
      revision = res.revision
      dirty = false
      items = items.map((item) =>
        item.id === activeId ? { ...item, rowCount: res.rowCount, revision: res.revision } : item,
      )
      renderList()
      const item = items.find((entry) => entry.id === activeId)
      if (el.boardsTitle) {
        el.boardsTitle.textContent = `${item?.title || activeId} · ${res.rowCount} 行 · r${res.revision}`
      }
      onStatus?.(`信息板已保存 · ${res.rowCount} 行 · r${res.revision}`)
    } catch (err) {
      error = `${err?.code || '保存失败'}：${String(err?.message || err)}`
    } finally {
      busy = false
      renderDirty()
      renderNote()
    }
  }

  async function revert() {
    if (!activeId || busy) return
    // 撤销 = 放弃本地编辑、按磁盘重读；不走「记住原始快照」那条路，省一份状态。
    dirty = false
    await open(activeId)
  }

  function addRow() {
    if (!grid || busy || locked) return
    if (typeof grid.addRow !== 'function') return
    grid.addRow({})
    markDirty()
  }

  function deleteRows() {
    if (!grid || busy || locked) return
    if (typeof grid.getSelectedRows !== 'function') return
    const picked = grid.getSelectedRows() || []
    for (const row of picked) grid.deleteRow?.(row)
    if (picked.length) {
      selectedId = null
      markDirty()
    }
  }

  el.boardsRefresh?.addEventListener('click', () => refresh())
  // 再点一次收起：同一个按钮既开也关，省一个「取消」按钮的心智负担。
  el.boardsNew?.addEventListener('click', () => toggleNew(el.boardsNewForm?.hidden !== false))
  el.boardsNewCancel?.addEventListener('click', () => toggleNew(false))
  el.boardsNewConfirm?.addEventListener('click', () => submitNew())
  el.boardsSave?.addEventListener('click', () => save())
  el.boardsRevert?.addEventListener('click', () => revert())
  el.boardsAddRow?.addEventListener('click', () => addRow())
  el.boardsDeleteRow?.addEventListener('click', () => deleteRows())
  renderList()
  renderDirty()

  return {
    refresh,
    open,
    /** 面板当前是否有未保存编辑：后台切页面前据此提示。 */
    isDirty: () => dirty,
  }
}
