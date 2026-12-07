// 真实产物探针：证明「打包之后，表格真的能编辑」。
//
// 为什么必须有它：`check_board_panel.mjs` 用的是假表格替身，只能证明「代码这么写」。
// M118-S4 就漏在这一步——Tabulator 的 core 版表格画得出来、按钮点得动，但单元格
// 进不了编辑器，且不报任何错。M119 换 VTable 后同样的坑仍然存在（编辑器接口签名
// 不对、预建元素挡住双击），所以必须用真产物 + 真鼠标跑一遍。
//
// 用法：
//   1) npm --prefix apps/editor/gui run build
//   2) 起一个静态服务指向 apps/editor/gui/dist（例：python -m http.server 5291 --directory dist）
//   3) node .harness/spike/ppx/vtable_probe.mjs http://127.0.0.1:5291/index.html
//
// 需要 puppeteer-core；本仓不装它（几十 MB 的浏览器驱动不该进门禁依赖），
// 用 PUPPETEER_DIR 指向一个已装它的目录，缺省去同级演示项目找。

import { createRequire } from 'node:module'
import path from 'node:path'

const URL = process.argv[2] || 'http://127.0.0.1:5291/index.html'
const PUPPETEER_DIR =
  process.env.PUPPETEER_DIR || 'D:/Users/Administrator/Documents/代码/smarttable_demo/package.json'
const EDGE = process.env.EDGE_PATH || 'C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe'

const require = createRequire(PUPPETEER_DIR)
const puppeteer = require('puppeteer-core')

const results = []
const check = (name, ok, detail = '') => {
  results.push({ name, ok, detail })
  console.log(`${ok ? 'PASS' : 'FAIL'}  ${name}${detail ? '  → ' + detail : ''}`)
}

const TINY_PNG =
  'data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=='
const BOARD = {
  schema_version: 2,
  id: 'board-0001',
  title: '测试板',
  revision: 5,
  columns: [
    { key: 'name', label: '姓名', type: 'text' },
    { key: 'count', label: '数量', type: 'number' },
    { key: 'state', label: '状态', type: 'select', options: ['待付款', '已付款', '已完成'] },
    { key: 'ok', label: '合格', type: 'boolean' },
    { key: 'shot', label: '截图', type: 'image' },
  ],
  views: [
    { id: 'all', name: '全部', filter: '', groupBy: '', hidden: [], sort: [] },
    { id: 'byState', name: '按状态', filter: '', groupBy: 'state', hidden: [], sort: [] },
  ],
  activeView: 'all',
  // 假桥要用的素材：真 PNG 的 data URL（拼不进 BOARD 的列/行里，单独挂一个键）。
  __tiny: TINY_PNG,
  rows: [
    {
      _id: 'r-1',
      _source: 'flowA',
      _at: '2026-12-01T02:00:00+00:00',
      name: '张三',
      count: 3,
      state: '已完成',
      ok: true,
      shot: ['abc1234567890abc.png'],
    },
    { _id: 'r-2', _source: 'flowA', _at: '2026-12-01T02:01:00+00:00', name: '李四', count: 7, state: '待付款', ok: false },
    { _id: 'r-3', _source: 'flowB', _at: '2026-12-01T02:02:00+00:00', name: '王五', count: 1, state: '已付款', ok: true },
  ],
}

const browser = await puppeteer.launch({
  executablePath: EDGE,
  headless: 'new',
  args: ['--disable-gpu', '--no-sandbox', '--window-size=1440,900'],
  defaultViewport: { width: 1440, height: 900 },
  // 真机桌面忙时 CDP 的 Input.dispatchMouseEvent 会排队几十秒，不设上限就只能干等。
  protocolTimeout: 30000,
})

try {
  const page = await browser.newPage()
  const errors = []
  page.on('pageerror', (e) => errors.push(String(e)))
  page.on('console', (m) => {
    const text = m.text()
    if (m.type() === 'error' && !/favicon|404 \(File not found\)/.test(text)) errors.push(text)
  })
  // 假 PPX Bridge：ppx-js 只认 window.pywebview.api.call，且会解包 result.data。
  await page.evaluateOnNewDocument((board) => {
    window.__CALLS__ = []
    const wrap = (data) => ({ ok: true, data })
    window.pywebview = {
      api: {
        call: async (method, args) => {
          window.__CALLS__.push({ method, args })
          if (method === 'rpa.bootstrap') return wrap({ workspace: 'D:/probe' })
          if (method === 'rpa.listFlows') return wrap({ flows: [] })
          if (method === 'rpa.listRuns') return wrap({ runs: [] })
          if (method === 'rpa.listBoards')
            return wrap({
              boards: [
                {
                  id: board.id,
                  title: board.title,
                  rowCount: board.rows.length,
                  columnCount: board.columns.length,
                  revision: board.revision,
                },
              ],
            })
          if (method === 'rpa.readBoard') return wrap({ board, rowTotal: board.rows.length, truncated: false })
          if (method === 'rpa.saveBoard') return wrap({ rowCount: args?.rows?.length ?? 0, revision: board.revision + 1 })
          if (method === 'rpa.saveBoardView') return wrap({ views: board.views, activeView: board.activeView, revision: board.revision })
          if (method === 'rpa.saveBoardSchema') return wrap({ columns: board.columns, views: board.views, revision: board.revision + 1 })
          // 图片列：粘贴后按内容哈希回一个名字，缩略图用 1×1 的真 PNG（data URL）。
          if (method === 'rpa.saveBoardAsset') {
            // 每张图给一个不同的名字（内容寻址的真实行为），用来证明「多张都进去了」。
            board.__n = (board.__n || 0) + 1
            return wrap({ name: `${board.__n}00facefeedface`.padStart(16, '0') + '.png', bytes: 70, dataUrl: board.__tiny })
          }
          if (method === 'rpa.readBoardAssets') {
            const assets = {}
            for (const name of args?.names || []) assets[name] = board.__tiny
            return wrap({ assets })
          }
          return wrap({})
        },
      },
    }
  }, BOARD)

  await page.goto(URL, { waitUntil: 'networkidle2', timeout: 30000 })
  await page.waitForFunction(() => !!window.__boardsPanel, { timeout: 15000 })
  await page.click('.consoleNavItem[data-view="boards"]')
  await page.waitForFunction(() => !!window.__boardsPanel.table(), { timeout: 15000 })
  await new Promise((r) => setTimeout(r, 600))

  const meta = await page.evaluate(() => {
    const t = window.__boardsPanel.table()
    return {
      canvases: document.querySelectorAll('#boardsGrid canvas').length,
      rowCount: t.rowCount,
      colCount: t.colCount,
      dataRows: window.__boardsPanel.rows().length,
      addDisabled: document.getElementById('boardsAddRow').disabled,
    }
  })
  check('表格真的画出来了', meta.canvases > 0 && meta.colCount > 1, `canvas=${meta.canvases} 列=${meta.colCount} 行=${meta.rowCount}`)
  check('数据真值进了面板', meta.dataRows === 3, `rows=${meta.dataRows}`)
  check('加载完成后按钮可用', meta.addDisabled === false, `addRow.disabled=${meta.addDisabled}`)

  // 默认不分组：打开就是平铺，分组要用户显式选（这里还没选，表格不该带 groupConfig）
  const groupDefault = await page.evaluate(() => ({
    select: document.getElementById('boardsGroupBy').value,
    config: window.__boardsPanel.table().options?.groupConfig ?? null,
    lit: document.getElementById('boardsGroupField').classList.contains('on'),
  }))
  check(
    '默认不分组',
    groupDefault.select === '' && groupDefault.config === null && groupDefault.lit === false,
    JSON.stringify(groupDefault),
  )

  // 状态栏（演示页同款版式的一部分）：行数用数据真值，未选中时写「未选择」。
  const status = await page.evaluate(() => ({
    rows: document.getElementById('boardsStatusRows').textContent,
    sel: document.getElementById('boardsStatusSel').textContent,
  }))
  check('状态栏显示行数与选中数', status.rows.includes('3 条记录') && status.sel === '未选择', JSON.stringify(status))

  // 单元格坐标：用 getCellRangeRelativeRect（getCellRect 带滚动偏移，不能直接当屏幕坐标）
  const cellPoint = (col, row) =>
    page.evaluate(
      (c, r) => {
        const t = window.__boardsPanel.table()
        const rect = t.getCellRangeRelativeRect(t.getCellRange(c, r + t.columnHeaderLevelCount))
        const box = document.querySelector('#boardsGrid canvas').getBoundingClientRect()
        return { x: box.left + rect.left + rect.width / 2, y: box.top + rect.top + rect.height / 2 }
      },
      col,
      row,
    )

  // 字段抽屉：面板规定「有未保存编辑时不许改字段定义」，所以趁刚加载（dirty=false）先测
  await page.click('#boardsFieldNew')
  await new Promise((r) => setTimeout(r, 400))
  const field = await page.evaluate(() => ({
    hidden: document.getElementById('boardsField').hidden,
    items: document.querySelectorAll('#boardsField .boardsFieldItem').length,
    types: [...document.querySelectorAll('#boardsField .boardsFieldType')].map((n) => n.textContent).join('/'),
  }))
  // 5 个业务字段 + 来源/添加时间（M122 系统列）+ 「＋ 表头字段」。
  check('字段抽屉列出全部字段', field.hidden === false && field.items === 8, JSON.stringify(field))
  // 留一张抽屉的现场图：文案（表头字段编辑）与「只填列名」这件事实在图上一眼能对。
  await page.screenshot({ path: '.harness/spike/ppx/_m120_header_drawer.png' })
  await page.evaluate(() => {
    document.getElementById('boardsField').hidden = true
  })

  // 双击进编辑（VTable 认的是两次独立 click，clickCount:2 它不认）
  const p1 = await cellPoint(1, 0)
  const before = await page.evaluate(() => window.__boardsPanel.rows()[0].name)
  await page.mouse.click(p1.x, p1.y)
  await page.mouse.click(p1.x, p1.y)
  await new Promise((r) => setTimeout(r, 500))
  const editing = await page.evaluate(() => document.activeElement?.tagName === 'INPUT')
  check('双击进入编辑', editing, `activeElement=${await page.evaluate(() => document.activeElement?.tagName)}`)
  if (editing) {
    await page.keyboard.down('Control')
    await page.keyboard.press('KeyA')
    await page.keyboard.up('Control')
    await page.keyboard.type('赵六')
    await page.keyboard.press('Enter')
    await new Promise((r) => setTimeout(r, 500))
  }
  const after = await page.evaluate(() => window.__boardsPanel.rows()[0].name)
  check('编辑写回数据真值', after === '赵六' && before !== after, `${before} → ${after}`)
  const saveOn = await page.evaluate(() => document.getElementById('boardsSave').disabled === false)
  check('编辑后保存按钮点亮', saveOn === true)

  // M123：撤销（Ctrl+Z 回退到张三，Ctrl+Y 重做回赵六）
  await page.keyboard.down('Control')
  await page.keyboard.press('KeyZ')
  await page.keyboard.up('Control')
  await new Promise((r) => setTimeout(r, 400))
  const undone = await page.evaluate(() => window.__boardsPanel.rows()[0].name)
  check('Ctrl+Z 撤销', undone === '张三', `undo=${undone}`)
  await page.keyboard.down('Control')
  await page.keyboard.press('KeyY')
  await page.keyboard.up('Control')
  await new Promise((r) => setTimeout(r, 400))
  const redone = await page.evaluate(() => window.__boardsPanel.rows()[0].name)
  check('Ctrl+Y 重做', redone === '赵六', `redo=${redone}`)

  // 单选列：双击弹选项，点一个即改
  const p2 = await cellPoint(3, 0)
  await page.mouse.click(p2.x, p2.y)
  await page.mouse.click(p2.x, p2.y)
  await new Promise((r) => setTimeout(r, 500))
  const opts = await page.evaluate(() => document.querySelectorAll('.boardCellOption').length)
  check('单选编辑器弹出选项', opts >= 4, `选项数=${opts}`)
  if (opts) {
    await page.evaluate(() => {
      const list = [...document.querySelectorAll('.boardCellOption')]
      const target = list.find((n) => n.textContent === '已付款')
      target?.dispatchEvent(new MouseEvent('mousedown', { bubbles: true, cancelable: true }))
    })
    await new Promise((r) => setTimeout(r, 500))
  }
  const stateAfter = await page.evaluate(() => window.__boardsPanel.rows()[0].state)
  check('点选项即改值', stateAfter === '已付款', `state=${stateAfter}`)

  // 图片列（M121）：点中格子 → 一次粘两张真 PNG → 都进同一格 → 缩略图画得出来 → 点开预览。
  // 这些只能在真产物上跑：`createImage` 要拿到已解码的 <img>，假表格证明不了。
  // 注意位置：① 必须在「编辑表头」之前（粘贴会标脏，脏了就不许改表头）；
  // ② 必须在分组视图之前（分组后行号是组头，点不到数据行）。
  const p4 = await cellPoint(5, 1)
  await page.mouse.click(p4.x, p4.y)
  await page.evaluate(async (tiny) => {
    const bin = await (await fetch(tiny)).blob()
    const dt = new DataTransfer()
    dt.items.add(new File([bin], 'p1.png', { type: 'image/png' }))
    dt.items.add(new File([bin], 'p2.png', { type: 'image/png' }))
    document.dispatchEvent(new ClipboardEvent('paste', { clipboardData: dt, bubbles: true }))
  }, TINY_PNG)
  await page.waitForFunction(() => window.__boardsPanel.rows()[1].shot?.length === 2, { timeout: 15000 })
  await new Promise((r) => setTimeout(r, 500))
  const paste = await page.evaluate(() => ({
    value: window.__boardsPanel.rows()[1].shot,
    call: [...window.__CALLS__].filter((c) => c.method === 'rpa.saveBoardAsset').length,
    dirty: window.__boardsPanel.isDirty(),
  }))
  check(
    '一次粘贴多张图片：都追加进同一格',
    Array.isArray(paste.value) && paste.value.length === 2 && paste.call === 2 && paste.dirty,
    JSON.stringify(paste),
  )

  // 缩略图是否真画出来：取这一格中间的像素，不能还是空白底。
  const painted = await page.evaluate(() => {
    try {
      const t = window.__boardsPanel.table()
      const rect = t.getCellRangeRelativeRect(t.getCellRange(5, 1 + t.columnHeaderLevelCount))
      const canvas = document.querySelector('#boardsGrid canvas')
      const ctx = canvas.getContext('2d', { willReadFrequently: true })
      if (!ctx) return { error: 'no-2d-context' }
      const scale = canvas.width / canvas.clientWidth
      const px = ctx.getImageData(
        Math.round((rect.left + 22) * scale),
        Math.round((rect.top + rect.height / 2) * scale),
        1,
        1,
      ).data
      return { r: px[0], g: px[1], b: px[2], a: px[3] }
    } catch (err) {
      return { error: String(err && err.message) }
    }
  })
  check('缩略图真的画在格子里', !painted.error && !(painted.r > 240 && painted.g > 240 && painted.b > 240), JSON.stringify(painted))

  // 点开预览：点缩略图中心（避开左上角小叉），应弹出预览层，Esc 关掉。
  // 坐标用面板的 cellViewportRect（=画布坐标系，含表头）+ 画布在页面里的位置。
  const probeHit = await page.evaluate(() => {
    const t = window.__boardsPanel.table()
    const r = 1 + t.columnHeaderLevelCount
    const rect = t.getCellRangeRelativeRect(t.getCellRange(5, r))
    const box = document.querySelector('#boardsGrid canvas').getBoundingClientRect()
    // rect 是 Rect 对象：left/top/width/height（top 含表头）。
    return {
      x: box.left + rect.left + 22,
      y: box.top + rect.top + rect.height / 2,
    }
  })
  await page.mouse.click(probeHit.x, probeHit.y)
  await new Promise((r) => setTimeout(r, 500))
  const viewer = await page.evaluate(() => ({
    shown: !!document.querySelector('.boardsViewer'),
    img: !!document.querySelector('.boardsViewerImage'),
    title: document.querySelector('.boardsViewerTitle')?.textContent || '',
    meta: document.querySelector('.boardsViewerMeta')?.textContent || '',
  }))
  check('点缩略图弹出大图预览', viewer.shown && viewer.img, JSON.stringify(viewer))
  await page.screenshot({ path: '.harness/spike/ppx/_m121_viewer.png' })
  await page.keyboard.press('Escape')
  await new Promise((r) => setTimeout(r, 300))
  const closed = await page.evaluate(() => !document.querySelector('.boardsViewer'))
  check('Esc 关掉预览', closed === true)

  // 勾选：点行号列的复选框，批量条要出来
  const p3 = await cellPoint(0, 1)
  await page.mouse.click(p3.x, p3.y)
  await new Promise((r) => setTimeout(r, 500))
  const bulk = await page.evaluate(() => ({
    hidden: document.getElementById('boardsBulk').hidden,
    text: document.getElementById('boardsBulkCount').textContent,
  }))
  check('勾选行后批量条出现', bulk.hidden === false, `bulk=${JSON.stringify(bulk)}`)

  // 筛选：只留一行
  await page.evaluate(() => {
    const input = document.getElementById('boardsFilter')
    input.value = '李四'
    input.dispatchEvent(new Event('input', { bubbles: true }))
  })
  await new Promise((r) => setTimeout(r, 600))
  const filtered = await page.evaluate(() => window.__boardsPanel.table().rowCount)
  check('筛选后行数变化', filtered < meta.rowCount, `${meta.rowCount} → ${filtered}`)
  await page.click('#boardsClearView')
  await new Promise((r) => setTimeout(r, 600))

  // 分组：切到「按状态」视图，表格要重建出组头
  await page.evaluate(() => {
    document.querySelector('[data-view-id="byState"]').click()
  })
  await new Promise((r) => setTimeout(r, 800))
  const grouped = await page.evaluate(() => ({
    rowCount: window.__boardsPanel.table().rowCount,
    canvases: document.querySelectorAll('#boardsGrid canvas').length,
  }))
  check('切分组视图后表格重建', grouped.canvases > 0 && grouped.rowCount > 3, JSON.stringify(grouped))

  // M122：分组头要真的染上底色（theme.groupTitleStyle），否则「分组了」看不出来。
  // 分组头是第 1 行（表头之后），取它中间一行的像素。
  const groupTint = await page.evaluate(() => {
    try {
      const t = window.__boardsPanel.table()
      const canvas = document.querySelector('#boardsGrid canvas')
      const ctx = canvas.getContext('2d', { willReadFrequently: true })
      if (!ctx) return { error: 'no-2d-context' }
      const scale = canvas.width / canvas.clientWidth
      // 表头高 40，分组头在 y≈60 一带（分组头行高 40）
      const px = ctx.getImageData(Math.round(200 * scale), Math.round(58 * scale), 1, 1).data
      return { r: px[0], g: px[1], b: px[2] }
    } catch (err) {
      return { error: String(err && err.message) }
    }
  })
  check(
    '分组头染上底色（蓝灰底）',
    !groupTint.error && groupTint.b > groupTint.r && groupTint.b > 230,
    JSON.stringify(groupTint),
  )
  await page.screenshot({ path: '.harness/spike/ppx/_m122_group.png' })

  // 保存：上传的应该是数据真值（3 行，不含「新增记录」占位行）
  await page.click('#boardsSave')
  await new Promise((r) => setTimeout(r, 600))
  const saved = await page.evaluate(() => {
    const call = [...window.__CALLS__].reverse().find((c) => c.method === 'rpa.saveBoard')
    return call ? { rows: call.args.rows.length, names: call.args.rows.map((r) => r.name) } : null
  })
  check('保存上传的是数据真值（不含占位行）', saved && saved.rows === 3, JSON.stringify(saved))
  check('保存的行内容与编辑一致', Boolean(saved && saved.names.includes('赵六')), JSON.stringify(saved?.names))

  // M123：自动保存——改完停手 800ms 后应该已经落盘（上面手动保存后 dirty 清了，
  // 这里再改一格，等自动保存触发）。
  const p5 = await cellPoint(1, 1)
  // 单击进编辑（editCellTrigger: ['click']），但第一次单击可能只是选中。
  // 等编辑器真的出现再打字。
  await page.mouse.click(p5.x, p5.y)
  await new Promise((r) => setTimeout(r, 300))
  const editingAuto = await page.evaluate(() => document.activeElement?.tagName === 'INPUT')
  if (!editingAuto) await page.mouse.click(p5.x, p5.y)
  await new Promise((r) => setTimeout(r, 300))
  await page.keyboard.down('Control')
  await page.keyboard.press('KeyA')
  await page.keyboard.up('Control')
  await page.keyboard.type('自动保存测试')
  await page.keyboard.press('Enter')
  await new Promise((r) => setTimeout(r, 1200))
  const autoSaved = await page.evaluate(() => {
    const calls = window.__CALLS__.filter((c) => c.method === 'rpa.saveBoard')
    // p5 = cellPoint(1, 1) 是**第 1 行**（赵六那行），所以查 rows[0]。
    return { count: calls.length, last: calls.at(-1)?.args?.rows?.[0]?.name }
  })
  check('自动保存触发', autoSaved.count >= 2 && autoSaved.last === '自动保存测试', JSON.stringify(autoSaved))

  check('全程无脚本错误', errors.length === 0, errors.slice(0, 3).join(' | '))
  await page.screenshot({ path: '.harness/spike/ppx/_vtable_probe.png' })
} finally {
  await browser.close()
}

const failed = results.filter((r) => !r.ok)
console.log(`\n${results.length - failed.length}/${results.length} 通过${failed.length ? '  ★ 有失败项' : '  FULL PROBE PASSED'}`)
process.exit(failed.length ? 1 : 0)
