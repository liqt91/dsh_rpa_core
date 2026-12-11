// 指令卡片与左侧指令库的 UI 契约（M116-S2 起，进默认门禁）。
//
// Python 侧能证明 `summaryTokens` 算对了，但证明不了两件只在浏览器里发生的事：
//   1. 卡片真的把 field token 渲染成可点按钮（而不是纯文本拼回一个字符串）；
//   2. 点击真的经 selectCard 打开浮层、切到对应参数 Tab 并把焦点落进控件。
// 所以这里用最小 DOM shim 真跑 main.js，不靠源码正则。
import fs from 'node:fs'
import vm from 'node:vm'
import path from 'node:path'

const ROOT = path.resolve(import.meta.dirname, '..')
const MAIN = path.join(ROOT, 'apps/editor/gui/src/main.js')
const CSS = path.join(ROOT, 'apps/editor/gui/src/style.css')
const mainSrc = fs.readFileSync(MAIN, 'utf8')
const css = fs.readFileSync(CSS, 'utf8')

const tasks = []
const check = (name, fn) => tasks.push({ name, fn })
function assert(cond, msg) {
  if (!cond) throw new Error(msg)
}

class El {
  constructor(tag) {
    this.tagName = String(tag).toUpperCase()
    this.children = []
    this.dataset = {}
    this.style = { setProperty() {} }
    this.handlers = {}
    this.className = ''
    this.textContent = ''
    this.value = ''
    this.disabled = false
    this.hidden = false
    this.open = false
    this.parentNode = null
    this.focused = false
    this.classList = {
      add: (c) => {
        if (!this.classList.contains(c)) this.className = `${this.className} ${c}`.trim()
      },
      remove: (c) => {
        this.className = this.className.split(/\s+/).filter((x) => x && x !== c).join(' ')
      },
      contains: (c) => this.className.split(/\s+/).filter(Boolean).includes(c),
      toggle: (c, on) => {
        const want = on === undefined ? !this.classList.contains(c) : Boolean(on)
        if (want) this.classList.add(c)
        else this.classList.remove(c)
      },
    }
  }
  append(...nodes) {
    for (const node of nodes) {
      if (node == null) continue
      node.parentNode = this
      this.children.push(node)
    }
  }
  replaceChildren(...nodes) {
    this.children = []
    this.append(...nodes)
  }
  removeChild(node) {
    const index = this.children.indexOf(node)
    if (index < 0) throw new Error('removeChild: 节点不是当前容器的子节点')
    this.children.splice(index, 1)
    node.parentNode = null
    return node
  }
  setAttribute(key, value) {
    this.dataset[key] = String(value)
  }
  getAttribute(key) {
    return this.dataset[key]
  }
  addEventListener(type, fn) {
    ;(this.handlers[type] ||= []).push(fn)
  }
  removeEventListener(type, fn) {
    this.handlers[type] = (this.handlers[type] || []).filter((f) => f !== fn)
  }
  dispatch(type) {
    for (const fn of this.handlers[type] || []) {
      fn({ target: this, preventDefault() {}, stopPropagation() {} })
    }
  }
  focus() {
    this.focused = true
  }
  select() {}
  scrollIntoView() {}
  getBoundingClientRect() {
    return { left: 10, top: 20, width: 460, height: 300 }
  }
  contains(node) {
    if (node === this) return true
    return this.children.some((child) => child.contains && child.contains(node))
  }
  querySelector(sel) {
    return this.querySelectorAll(sel)[0] || null
  }
  querySelectorAll(sel) {
    const out = []
    const walk = (node) => {
      for (const child of node.children || []) {
        if (matches(child, sel)) out.push(child)
        walk(child)
      }
    }
    walk(this)
    return out
  }
}

function matches(node, sel) {
  if (!node.classList) return false
  const attr = /\[data-([\w-]+)="([^"]*)"\]$/.exec(sel)
  let base = sel
  if (attr) {
    const key = attr[1].replace(/-([a-z])/g, (_, c) => c.toUpperCase())
    if (String(node.dataset[key]) !== attr[2]) return false
    base = sel.slice(0, attr.index)
  }
  if (!base) return true
  if (base.startsWith('.')) {
    return base.slice(1).split('.').filter(Boolean).every((c) => node.classList.contains(c))
  }
  return false
}

const byId = new Map()
function nodeById(id) {
  if (!byId.has(id)) {
    const node = new El('div')
    if (id === 'nodeFloat') node.hidden = true
    // 与 editor.html 的初始状态一致：没选中指令时预览区不占位。
    if (id === 'commandPreview') node.hidden = true
    byId.set(id, node)
  }
  return byId.get(id)
}

const calls = []
const FIELD = {
  key: 'selector',
  label: '操作目标',
  type: 'string',
  typeSource: 'declared',
  semantic: 'param',
  declared: true,
  required: true,
  set: true,
  value: '#kw',
  valueText: '#kw',
  default: null,
  hasDefault: false,
  enum: [],
  description: '',
  multiline: false,
  fx: false,
  python: false,
  mode: '',
  varWrite: false,
  depends: [],
  group: '高级',
  hidden: false,
}
const COMMON_FIELD = {
  ...FIELD,
  key: 'url', label: '网址', group: '常规', required: false,
  value: 'https://example.test', valueText: 'https://example.test',
}

const sandbox = {
  document: {
    createElement: (tag) => new El(tag),
    createTextNode: (text) => ({ textContent: String(text), parentNode: null }),
    querySelector: (sel) => (sel.startsWith('#') ? nodeById(sel.slice(1)) : null),
    querySelectorAll: () => [],
    addEventListener() {},
    removeEventListener() {},
    activeElement: null,
  },
  ppx: {
    call: async (name, args) => {
      calls.push({ name, args })
      if (name === 'rpa.bootstrap') return { commands: [], flows: [], catalogDigest: '' }
      if (name === 'rpa.nodeDetail') {
        // 个别判据要换一组字段（如落盘的 {{py:}} 值），按需从这里覆盖。
        if (sandbox.__nodeDetail) return sandbox.__nodeDetail
        return {
          fields: [COMMON_FIELD, FIELD],
          groups: [{ label: '常规' }, { label: '高级', fields: ['selector'] }],
          outputs: [],
          node: { id: 'n1' },
        }
      }
      return { ok: true }
    },
  },
  console,
  performance: { now: () => 0 },
  setInterval: () => 0,
  clearInterval: () => {},
  setTimeout: () => 0,
  clearTimeout: () => {},
  window: {
    confirm: () => true,
    innerWidth: 1280,
    innerHeight: 800,
    addEventListener() {},
    removeEventListener() {},
  },
  CSS: { escape: (s) => s },
  URL,
  Date,
  Math,
  JSON,
  String,
  Number,
  Boolean,
  Array,
  Object,
  Set,
  Map,
  Promise,
  RegExp,
  Error,
}
const ctx = vm.createContext(sandbox)
vm.runInContext(mainSrc.replace(/^import .*$/gm, ''), ctx, { filename: 'main.js' })
const run = (expr) => vm.runInContext(expr, ctx)

const CARD = {
  kind: 'action',
  id: 'n1',
  no: 1,
  label: '点击元素',
  command: 'browser.click',
  depth: 0,
  draft: false,
  summary: '左键单击#kw的元素中心',
  summaryTokens: [
    { kind: 'text', text: '左键单击' },
    {
      kind: 'field',
      field: 'selector',
      label: '操作目标',
      text: '#kw',
      fullText: '#kw',
    },
    { kind: 'text', text: '的元素中心' },
  ],
}

check('节点注释与失败定位：注释上卡片，runFinished 可点回失败节点', () => {
  run('cards = []')
  run(`cards.push(${JSON.stringify({
    ...CARD, label: '执行JS脚本', command: 'browser.executeScript',
    comment: '扫描当前已加载帖子并按链接去重', summary: '执行脚本',
    summaryTokens: [{ kind: 'text', text: '执行脚本' }],
  })})`)
  run('renderCards()')
  const row = nodeById('cards').querySelector('.card')
  const note = row?.querySelector('.nodeCommentText')
  assert(note?.textContent.includes('扫描当前已加载帖子'), '备注没有独立显示在指令卡片')
  assert(row.querySelector('.name')?.textContent === '执行JS脚本', '脚本指令名称没有保留')
  assert(!row.querySelector('.actionSummary'), '空泛的「执行脚本」还在重复占用主行')
  const nameIndex = row.children.indexOf(row.querySelector('.name'))
  const noteIndex = row.children.indexOf(note)
  assert(noteIndex === nameIndex + 1, '备注没有紧跟指令名称')
  // 没有摘要时备注直接跟在名称后，不该带分隔线——那会凭空造出一个「有前文」的错觉
  assert(!note.classList.contains('afterSum'), '无摘要的备注被加上了分隔线')
  assert(row.title.includes('执行脚本'), '完整摘要没有留在悬浮提示')
  assert(row.title.includes('browser.executeScript'), '完整指令 id 没有留在悬浮提示')
  const event = {
    type: 'runFinished', node_id: null,
    payload: { status: 'failed', error: {
      code: 'INVALID_INPUT', message: "20 is not of type 'string'",
      details: { nodeId: 'n1' },
    } },
  }
  const body = run(`eventBody(${JSON.stringify(event)})`)
  assert(body.includes('失败节点：') && body.includes('n1'), body)
  const failureRow = run(`eventRow(${JSON.stringify(event)})`)
  assert(failureRow.classList.contains('clickable'), '失败行不可点击')
  assert(failureRow.children.some(n => n.textContent.includes('执行JS脚本')), '缺节点名称')
  assert(failureRow.children.some(n => n.textContent.includes('扫描当前已加载帖子')), '缺用途注释')
  run(`eventRow(${JSON.stringify(event)}).dispatch('click')`)
  assert(run('selected?.id') === 'n1', '点击没有定位到失败卡片')
})

check('节点注释：有参数摘要仍保留，且备注排在摘要后', () => {
  run('cards = []')
  run(`cards.push(${JSON.stringify({ ...CARD, comment: '确认筛选条件已展开' })})`)
  run('renderCards()')
  const row = nodeById('cards').querySelector('.card')
  const note = row.querySelector('.nodeCommentText')
  const action = row.querySelector('.actionSummary')
  assert(note && action, '有参数信息的摘要被备注吞掉了')
  assert(row.children.indexOf(note) > row.children.indexOf(action), '备注没有排到动作摘要后')
  // 摘要 + 备注同在一条 38px 行里，靠一道竖线才分得开「动作」与「人写的说明」
  assert(note.classList.contains('afterSum'), '摘要后的备注没有加分隔线标记')
})

check('渲染层：摘要 field token 落成可点按钮，文字段落仍是文本', () => {
  run('cards = []')
  run(`cards.push(${JSON.stringify(CARD)})`)
  run('selected = null')
  run('renderCards()')
  const row = nodeById('cards').querySelector('.card')
  assert(row, '卡片没渲染出来')
  assert(row.querySelector('.name')?.textContent === '点击元素', '卡片缺少中文指令名称')
  assert(!row.querySelector('.badge'), '英文命名空间徽标仍占着主行')
  assert(row.title.includes('点击元素（browser.click）'), '悬浮提示缺指令中文名与完整 id')
  assert(row.title.includes('左键单击#kw的元素中心'), '默认参数没有保留在完整摘要里')
  const sum = row.querySelector('.sum')
  assert(sum, '摘要容器没渲染出来')
  assert(sum.children.map(n => n.textContent || '').join('').includes('的元素中心'), '默认参数从主摘要里消失了')
  const chips = sum.querySelectorAll('.sumToken')
  assert(chips.length === 1, `field token 数量不对：${chips.length}`)
  assert(chips[0].tagName === 'BUTTON', 'token 不是 button，键盘用户 Tab 不到')
  assert(chips[0].dataset.field === 'selector', 'token 没带 data-field')
  assert(chips[0].textContent === '#kw', 'token 文案不对')
  assert(chips[0].title === '操作目标：#kw', 'tooltip 没带字段中文标签')
})

check('控制节点：摘要只有条件时仍保留「如果」名称', () => {
  run('cards = []')
  run(`cards.push(${JSON.stringify({
    ...CARD, kind: 'if', label: '如果', command: 'if', summary: '数量 大于 0', summaryTokens: [],
  })})`)
  run('renderCards()')
  const row = nodeById('cards').querySelector('.card')
  assert(row.querySelector('.name')?.textContent === '如果', '控制节点名称被动作摘要规则误删')
  assert(row.querySelector('.sum')?.textContent === '数量 大于 0', '控制条件没有显示')
})

check('行为层：点 token 经 selectCard 打开浮层并带 focusField', () => {
  run('cards = []')
  run(`cards.push(${JSON.stringify(CARD)})`)
  run('selected = null')
  run('renderCards()')
  run('globalThis.__origSelectCard = selectCard')
  run('globalThis.__selArgs = null')
  run('selectCard = (card, opts) => { globalThis.__selArgs = [card.id, opts] }')
  try {
    const chip = nodeById('cards').querySelector('.sumToken')
    chip.dispatch('click')
    const args = run('globalThis.__selArgs')
    assert(args && args[0] === 'n1', `没把卡片传下去：${JSON.stringify(args)}`)
    assert(args[1].openFloat === true, '点 token 没有打开浮层')
    assert(args[1].focusField === 'selector', '点 token 没有带字段名')
  } finally {
    // 断言失败也必须把真函数放回去，否则下一条接线判据会假红（状态污染）。
    run('selectCard = globalThis.__origSelectCard')
  }
})

check('接线层：focusField 激活所在参数 Tab 并把焦点落进真实控件', async () => {
  run('currentPath = "workflows/probe/workflow.json"')
  run('selected = { id: "n1", kind: "action", label: "点击元素" }')
  run('panelMode = "param"')
  run('nodeRefs = {}')
  run('outputs = []')
  run('pendingUnbinds = new Set()')
  run('elemCapableKeys = new Set()')
  run('fields = []')
  run('groups = []')
  run('formError = null')
  run('globalThis.__isDirty = isDirty')
  run('isDirty = () => false')
  await run('selectCard({ id: "n1", kind: "action", label: "点击元素" }, { openFloat: true, focusField: "selector" })')
  run('isDirty = globalThis.__isDirty')

  const form = nodeById('paramForm')
  const panels = form.querySelectorAll('.paramGroup')
  assert(panels.length === 2, '双组夹具没渲染出来，证明不了目标 Tab 被切换')
  assert(panels[0].dataset.group === '常规' && panels[0].hidden === true, '默认常规组还占着可见面板')
  assert(panels[1].dataset.group === '高级' && panels[1].hidden === false, '目标字段所在高级 Tab 没被激活')
  const tabs = form.querySelectorAll('.paramTab')
  assert(tabs[1].getAttribute('aria-selected') === 'true', '高级 Tab 的选中态没同步')
  assert(tabs[0].getAttribute('aria-selected') === 'false', '常规 Tab 还留着选中态')
  const control = form.querySelector('[data-key="selector"]')
  assert(control, '参数控件没渲染出来')
  assert(control.focused === true, '控件没拿到焦点')
  const detailCall = calls.find((c) => c.name === 'rpa.nodeDetail')
  assert(detailCall && detailCall.args.node_id === 'n1', '没走真实节点详情 RPC')
})

check('样式层：token 有独立 hover/focus 规则，备注弱于动作主文案', () => {
  assert(/\.card\s+\.sumToken\s*\{/.test(css), 'style.css 没有 .sumToken 规则')
  assert(/\.card\s+\.sumToken:hover/.test(css), 'token 没有 hover 反馈')
  assert(/\.card\s+\.sumToken:focus-visible/.test(css), 'token 没有键盘焦点反馈')
  assert(/\.card\s+\.name\s*\{[^}]*font-weight:\s*600/.test(css), '指令名称没有加粗到 600')
  assert(/\.card\s+\.actionSummary\s*\{[^}]*font-weight:\s*500/.test(css), '动作主文案没有主层级')
  assert(/\.card\s+\.nodeCommentText\s*\{[^}]*color:\s*var\(--muted\)/.test(css), '备注没有次级颜色')
  assert(/\.card\s+\.del\s*\{[^}]*margin-left:\s*auto/.test(css), '无摘要卡片的删除按钮没有右对齐')
  assert(/\.card\s+\.sum\s*\{[^}]*flex:\s*0 1 auto/.test(css), '摘要仍撑满余宽，备注无法贴近自然语义')
})

check('渲染层：token 的 tag 变成类别 class，老数据仍能渲染', () => {
  // 类别是「值从哪来」（后端 `_token_tag` 给的 element/variable/expr/python/enum）。
  const tagged = (tag) => ({
    ...CARD,
    summaryTokens: [{ kind: 'field', field: 'selector', label: '操作目标', text: '搜索框', fullText: '搜索框', tag }],
  })
  run('cards = []')
  run(`cards.push(${JSON.stringify(tagged('element'))})`)
  run('selected = null')
  run('renderCards()')
  const chip = nodeById('cards').querySelector('.sumToken')
  assert(chip.classList.contains('t-element'), '元素引用 token 没带 t-element')
  assert(chip.title.startsWith('元素引用 · '), `tooltip 没带类别文字：${chip.title}`)
  assert(/\.card\s+\.sumToken\.t-element\s*\{/.test(css), 'style.css 没有 .sumToken.t-element 规则')

  // 老数据（没有 tag）必须还能渲染 —— 后端升级前落盘的流程不该变成一片「无类别」怪样式。
  run('cards = []')
  run(`cards.push(${JSON.stringify(CARD)})`)
  run('renderCards()')
  const legacy = nodeById('cards').querySelector('.sumToken')
  assert(legacy && !/\bt-/.test(legacy.className), '没有 tag 的旧 token 渲染坏了')
})

check('形态层：非法 tag 不拼 class（前端不抄枚举，也不许造野 class）', () => {
  const tagged = (tag) => ({
    ...CARD,
    summaryTokens: [{ kind: 'field', field: 'selector', label: '操作目标', text: '搜索框', fullText: '搜索框', tag }],
  })
  // 大写 / 带空格 / 带引号的 tag 都不许拼进 class：认不出的来源就当普通值，
  // 而不是造出一个谁都没定义的 class（后半句是「别在 JS 里再抄一份枚举」的兜底）。
  for (const bad of ['Element', 'bad tag', 'a"b', '']) {
    run('cards = []')
    run(`cards.push(${JSON.stringify(tagged(bad))})`)
    run('renderCards()')
    const row = nodeById('cards').querySelector('.sumToken')
    assert(!/\bt-/.test(row.className), `非法 tag ${JSON.stringify(bad)} 拼出了 class：${row.className}`)
  }
})

check('指令库：同一棵树原地展开收起，数量可见且搜索跨分类', () => {
  const palette = [
    { id: 'browser.click', label: '点击元素', ns: 'browser' },
    { id: 'data.log', label: '记录日志', ns: 'data' },
  ]
  run(`globalThis.__palette = ${JSON.stringify(palette)}`)
  run('commands = globalThis.__palette')
  run('el.search.value = ""; expandedCommandGroups.clear(); selectedCommandId = ""; renderCommands(commands)')
  let groups = nodeById('cmds').querySelectorAll('.nsTreeGroup')
  const browserGroup = () => groups.find((group) => group.dataset.ns === 'browser')
  assert(nodeById('cmds').dataset.view === 'tree', '默认不是指令树')
  assert(groups.length === 3, `两个指令域 + 流程控制应为 3 组：${groups.length}`)
  assert(nodeById('cmds').querySelectorAll('.commandRow').length === 0, '树默认应全部收起')
  assert(groups[0].dataset.ns === 'control', '流程控制没有放在指令分类最前面')
  // ★ 数量从 `CONTROL_NODES` 源码现算，不写死字面量：这条判据曾经钉死「8 条」，
  // 结果 ADR 0026 加了一个控制节点（循环相似元素）就红——而红的是**判据自己过期**，
  // 不是产品坏了。写死计数等于每次加节点都要来改门禁，且改的人极易顺手把数字改大
  // 而不去想「该不该显示数量」。
  const controlCount = (mainSrc.match(/^\s*\{ id: '[a-zA-Z]+', label: '[^']+', control: true/gm) || []).length
  // 数不出来（0）时下面那条比较自然就红，不需要再钉一个人为下限。
  assert(controlCount > 0, `没能从 CONTROL_NODES 源码里数出控制节点数（数到 ${controlCount}）`)
  assert(
    groups[0].querySelector('.nsCount').textContent === `${controlCount} 条`,
    `流程控制数量没有显示（期望 ${controlCount} 条，实得 ${groups[0].querySelector('.nsCount').textContent}）`,
  )
  assert(browserGroup().querySelector('.nsLabel').textContent === '网页', 'browser 没显示成中文「网页」')
  assert(browserGroup().querySelector('.nsCount').textContent === '1 条', '分类数量没有显示')
  browserGroup().querySelector('.nsEntry').dispatch('click')
  groups = nodeById('cmds').querySelectorAll('.nsTreeGroup')
  assert(groups.length === 3, '展开分类后其他分类消失了，退化成跳转页')
  assert(run('expandedCommandGroups.has("browser")') === true, '分类展开状态没有记录')
  const children = browserGroup().querySelector('.nsTreeChildren')
  assert(children, '单击分类没有原地展开子指令')
  const command = children.querySelector('.commandRow')
  assert(command.title.includes('browser.click'), '指令完整 id 没留在悬浮提示')
  assert(command.draggable === true, '树形改造破坏了拖拽入口')

  run('el.search.value = "点击"; el.search.dispatch("input")')
  assert(nodeById('cmds').dataset.view === 'search', '搜索没有切到跨分类结果页')
  assert(nodeById('cmds').querySelectorAll('.nsEntry').length === 0, '搜索结果仍被分类树包住')
  assert(nodeById('cmds').querySelector('.commandRow').querySelector('.cmdNs'), '搜索结果缺少所属分类')
  run('el.search.value = ""; el.search.dispatch("input")')
  groups = nodeById('cmds').querySelectorAll('.nsTreeGroup')
  assert(nodeById('cmds').dataset.view === 'tree', '清空搜索没有回到指令树')
  assert(browserGroup().querySelector('.nsTreeChildren'), '搜索后丢失了原展开状态')
  browserGroup().querySelector('.nsEntry').dispatch('click')
  groups = nodeById('cmds').querySelectorAll('.nsTreeGroup')
  assert(!browserGroup().querySelector('.nsTreeChildren'), '再次单击分类没有原地收起')
  assert(groups.length === 3, '收起分类后其他分类消失了')
})

check('指令库：单击只选中查看，双击才插入原指令', () => {
  run('el.search.value = ""; expandedCommandGroups.clear(); selectedCommandId = ""; renderCommands(globalThis.__palette)')
  run('globalThis.__insertOriginal = insertCommand; globalThis.__inserted = null')
  run('insertCommand = (command) => { globalThis.__inserted = command.id }')
  try {
    nodeById('cmds').querySelectorAll('.nsTreeGroup')
      .find((group) => group.dataset.ns === 'browser')
      .querySelector('.nsEntry')
      .dispatch('click')
    const row = nodeById('cmds').querySelectorAll('.nsTreeGroup')
      .find((group) => group.dataset.ns === 'browser')
      .querySelector('.commandRow')
    row.dispatch('click')
    assert(run('globalThis.__inserted') === null, '单击查看指令就修改了流程')
    assert(row.classList.contains('selected'), '单击没有显示选中态')
    assert(run('selectedCommandId') === 'browser.click', '单击没有记录查看中的指令')
    assert(run('el.status.textContent').includes('点击元素'), '选中后没有给出操作提示')
    row.dispatch('dblclick')
    assert(run('globalThis.__inserted') === 'browser.click', '双击没有调到原指令插入路径')
  } finally {
    run('insertCommand = globalThis.__insertOriginal')
  }
})

check('指令预览：单击后显示用途/必填/输出，未选中时不占位', () => {
  const palette = [
    {
      id: 'browser.screenshot', label: '网页截图', ns: 'browser',
      description: '截取当前网页的当前可见区，保存到【保存路径】',
      required: ['保存路径'], outputs: ['截图路径'],
    },
    { id: 'data.log', label: '记录日志', ns: 'data', description: '写一条日志', required: [], outputs: [] },
  ]
  run(`globalThis.__previewPalette = ${JSON.stringify(palette)}`)
  run('commands = globalThis.__previewPalette')
  run('el.search.value = ""; expandedCommandGroups.clear(); selectedCommandId = ""; renderCommands(commands)')
  const preview = nodeById('commandPreview')
  // 替身的初始 hidden 是照页面写的；页面这边也得真带这个属性，否则首屏会空占一块。
  const html = fs.readFileSync(path.join(ROOT, 'apps/editor/gui/editor.html'), 'utf8')
  assert(/id="commandPreview"[^>]*hidden/.test(html), 'editor.html 里预览区没有初始 hidden')
  // 上一条判据点过指令，这里先回到「没有选中」的状态，才能验收起行为。
  run('renderCommandPreview(null)')
  assert(preview.hidden === true && preview.children.length === 0, '没有选中指令时预览没有收起')

  const group = (ns) => nodeById('cmds').querySelectorAll('.nsTreeGroup').find((g) => g.dataset.ns === ns)
  group('browser').querySelector('.nsEntry').dispatch('click')
  group('browser').querySelector('.commandRow').dispatch('click')
  assert(preview.hidden === false, '单击指令后没有显示预览')
  const text = preview.children.map((n) => n.textContent).join('\n')
  assert(preview.querySelector('.commandPreviewTitle').textContent === '网页截图', '预览缺指令名称')
  assert(preview.querySelector('.commandPreviewMeta').textContent.includes('browser.screenshot'), '预览缺分类/指令 id')
  assert(text.includes('截取当前网页的当前可见区'), '预览没有把默认值读成一句话')
  assert(text.includes('必填：保存路径'), '预览缺必填参数')
  assert(text.includes('输出：截图路径'), '预览缺输出')
  assert(text.includes('双击或拖入流程添加'), '预览缺添加方式提示')

  // 换一条指令：内容是替换而不是叠加，且没有必填/输出时不编造。
  group('data').querySelector('.nsEntry').dispatch('click')
  group('data').querySelector('.commandRow').dispatch('click')
  const second = preview.children.map((n) => n.textContent).join('\n')
  assert(second.includes('记录日志') && !second.includes('网页截图'), '切换指令后预览残留了上一条')
  assert(!second.includes('必填：'), '没有必填参数时仍显示「必填：」')

  // 预览必须脱离文档流：它还占着 flex 位置时，一选中指令列表就矮一截，
  // 刚看到的分类被推到滚动区外（「点一下整列跳了一下」）。这里只查这一条结构事实，
  // 能不能真浮起来由真机截图确认。
  assert(
    /\.commandPreview\s*\{[^}]*position:\s*absolute/.test(css),
    '指令预览回到文档流里了（会挤压指令列表高度）',
  )

  // 浮起来就会盖住列表底部几行，所以必须能关：再点一次同一条收起。
  group('data').querySelector('.commandRow').dispatch('click')
  assert(preview.hidden === true, '再点一次同一条指令，预览没有收起（挡住了下面的指令）')
})

check('全局参数提示：引用语法与模型一致（{{inputs.名称}}）', () => {
  const html = fs.readFileSync(path.join(ROOT, 'apps/editor/gui/editor.html'), 'utf8')
  // 旧语法 `${inputs.x}` 现在是纯文本，照着它写只会得到一串不生效的字面量。
  assert(html.includes('{{inputs.名称}}'), '全局参数提示没有写当前引用语法')
  assert(!html.includes('${inputs.'), '全局参数提示还留着旧语法 ${inputs.}')
})

check('流程折叠：只收起内部步骤，定位到内部节点时自动展开', async () => {
  const loop = {
    kind: 'forEach', id: 'loop1', no: 1, label: '循环每一项', depth: 0,
    command: 'forEach', summary: '逐项处理网页列表，当前项作为item',
    summaryTokens: [{ kind: 'text', text: '逐项处理网页列表' }],
  }
  const make = (id, parentId, no, depth, label) => ({
    kind: 'action', id, parentId, no, depth, label, command: 'browser.click',
    summary: '左键单击的元素中心', summaryTokens: [{ kind: 'text', text: '左键单击' }],
  })
  run('cards = []')
  run(`cards.push(${JSON.stringify(loop)})`)
  run(`cards.push(${JSON.stringify(make('in1', 'loop1', 2, 1, '点击元素'))})`)
  run(`cards.push(${JSON.stringify(make('in2', 'loop1', 3, 1, '填写输入框'))})`)
  run(`cards.push(${JSON.stringify(make('out1', '', 4, 0, '打开网页'))})`)
  run('collapsedFlowNodes.clear(); selected = null; renderCards()')
  assert(nodeById('cards').querySelectorAll('.card').length === 4, '夹具没渲染出 4 行')

  nodeById('cards').querySelector('.cardFold').dispatch('click')
  const rows = nodeById('cards').querySelectorAll('.card')
  assert(rows.length === 2, `折叠后仍渲染了内部步骤：${rows.length} 行`)
  assert(run('collapsedFlowNodes.has("loop1")') === true, '折叠状态没有记录')
  assert(rows[0].classList.contains('collapsed'), '折叠的卡片没有 collapsed 样式钩子')
  assert(rows[0].querySelector('.foldCount')?.textContent === '包含 2 步', '折叠后没显示内部步数')
  // 同级节点不受牵连：折叠只按父子关系算，不按「这一行之后全隐藏」。
  assert(rows[1].dataset.nodeId === 'out1', '折叠把同级节点也吞了')
  // 折叠后的行宽按可见内容排，删除按钮仍靠右（沿用卡片行规则）。
  assert(rows[0].querySelector('.cardFold').getAttribute('aria-expanded') === 'false', '折叠按钮没有 aria-expanded=false')

  // 从失败定位/选中进入折叠内部时，必须先展开祖先，否则目标行根本不存在。
  run('globalThis.__isDirtyFold = isDirty')
  run('isDirty = () => false')
  try {
    await run('selectCard(cards.find((c) => c.id === "in1"))')
  } finally {
    run('isDirty = globalThis.__isDirtyFold')
  }
  assert(run('collapsedFlowNodes.has("loop1")') === false, '定位到折叠内部节点时没有展开祖先')
  assert(nodeById('cards').querySelectorAll('.card').length === 4, '展开后内部步骤没有回来')

  // 全部折叠 / 全部展开按钮：文案和 disabled 都要跟着状态走。
  // 按钮现在归属卡片区工具条（和搜索、筛选一组），不再挂在流程标题行上。
  run('el.cardTools.replaceChildren(flowFoldAllButton()); renderCards()')
  const foldAll = nodeById('cardTools').querySelector('.flowFoldAll')
  assert(foldAll, '工具条里没有「全部折叠」入口')
  assert(!nodeById('flowTitle').querySelector('.flowFoldAll'), '「全部折叠」又跑回流程标题行了')
  assert(foldAll.textContent === '全部折叠' && foldAll.disabled === false, '有容器时按钮状态不对')
  foldAll.dispatch('click')
  assert(run('collapsedFlowNodes.has("loop1")') === true, '全部折叠没有收起容器')
  assert(foldAll.textContent === '全部展开', '折叠后按钮文案没有变成「全部展开」')
  foldAll.dispatch('click')
  assert(run('collapsedFlowNodes.size') === 0, '全部展开没有清空折叠状态')
  // 没有控制节点时按钮不该可点（点了也没意义，还会让人以为流程被折叠了）。
  run('cards = []; renderCards()')
  assert(foldAll.disabled === true, '没有控制节点时「全部折叠」仍可点')
})

check('控制节点：条件与循环参数落成可点 token，点到对应字段', () => {
  const gate = {
    kind: 'if', id: 'gate', no: 1, label: '如果', depth: 0, command: 'if',
    summary: 'staleBatches 大于等于 3',
    summaryTokens: [
      { kind: 'field', field: 'left', label: '左值', text: 'staleBatches', fullText: 'staleBatches', tag: 'variable' },
      { kind: 'text', text: ' ', fullText: ' ' },
      { kind: 'field', field: 'op', label: '条件操作符', text: '大于等于', fullText: '大于等于', tag: 'enum' },
      { kind: 'text', text: ' ', fullText: ' ' },
      { kind: 'field', field: 'right', label: '右值', text: '3', fullText: '3', tag: 'plain' },
    ],
  }
  run('cards = []')
  run(`cards.push(${JSON.stringify(gate)})`)
  run('selected = null; renderCards()')
  const chips = nodeById('cards').querySelectorAll('.sumToken')
  assert(chips.length === 3, `控制卡片只有 ${chips.length} 个可点参数（期望 3）`)
  assert(chips[0].classList.contains('t-variable'), '变量左值没有变量样式')
  assert(chips[0].title.includes('左值'), `token 没带字段名：${chips[0].title}`)

  run('globalThis.__origSelectCardCtrl = selectCard')
  run('globalThis.__selArgsCtrl = null')
  run('selectCard = (card, opts) => { globalThis.__selArgsCtrl = [card.id, opts] }')
  try {
    chips[2].dispatch('click')
    const args = run('globalThis.__selArgsCtrl')
    assert(args && args[0] === 'gate', `没把控制节点传下去：${JSON.stringify(args)}`)
    assert(args[1].openFloat === true, '点参数没有打开浮层')
    assert(args[1].focusField === 'right', '点参数没有落到对应字段')
  } finally {
    run('selectCard = globalThis.__origSelectCardCtrl')
  }
})

check('参数面板：落盘的 {{py:}} 值重新打开后 Py 是亮的', async () => {
  run('currentPath = "workflows/probe/workflow.json"')
  run('globalThis.__isDirtyPy = isDirty')
  run('isDirty = () => false')
  // nodeDetail 把 `{{py: …}}` 的字段标成 mode=python（模式只存在值里，没有 _exprModes）。
  sandbox.__nodeDetail = {
    fields: [
      {
        ...FIELD, key: 'value', label: '变量值', type: 'string', multiline: true,
        fx: true, python: true, required: true, value: '{{py: 1 + 1}}', valueText: '1 + 1',
        mode: 'python', description: '要赋给变量的值',
      },
    ],
    groups: [{ label: '常规' }],
    outputs: [],
    node: { id: 'n9' },
  }
  try {
    await run('selectCard({ id: "n9", kind: "action", label: "设置变量" }, { openFloat: true })')
  } finally {
    delete sandbox.__nodeDetail
    run('isDirty = globalThis.__isDirtyPy')
  }
  assert(run('exprModes.value') === 'python', '落盘的 {{py:}} 没有恢复成 Py 模式')
  const py = nodeById('paramForm').querySelector('.exprBtn.py')
  assert(py, '变量值字段没有 Py 按钮')
  assert(py.classList.contains('on'), 'Py 按钮没亮，用户会以为这是普通文本')
  // 只是打开节点，什么都没改：不许立刻变成「有未保存改动」。
  assert(run('modesDirty()') === false, '恢复 Py 模式后立刻被判脏')

  // 「打开 → 直接保存」是最危险的路径：这次保存必须仍带上 python 模式，
  // 否则服务端会把整段表达式当字面量写回文件（语义被静默改掉）。
  const before = calls.filter((call) => call.name === 'rpa.saveNodeParams').length
  await run('saveParams()')
  const save = calls.filter((call) => call.name === 'rpa.saveNodeParams')[before]
  assert(save, '保存没有发请求')
  assert(save.args.expr_modes.value === 'python', '保存时没带上恢复出来的 Py 模式')
})

check('长流程导航：搜索穿透折叠、筛选按集合过滤、末尾有插入落点', () => {
  const roster = [
    { id: 'a1', kind: 'action', command: 'data.log', label: '记录日志', no: 1, depth: 0, parentId: '', branch: '', index: 0, summary: '写一条日志', summaryTokens: [] },
    { id: 'if1', kind: 'if', label: '如果', no: 2, depth: 0, parentId: '', branch: '', index: 1, summary: '条件为真', summaryTokens: [] },
    { id: 'in1', kind: 'action', command: 'browser.click', label: '点击元素', no: 3, depth: 1, parentId: 'if1', branch: 'then', index: 0, summary: '左键单击筛选按钮', summaryTokens: [] },
    { id: 'out1', kind: 'action', command: 'data.log', label: '记录日志', no: 4, depth: 0, parentId: '', branch: '', index: 2, summary: '写一条日志', summaryTokens: [] },
  ]
  run(`cards = ${JSON.stringify(roster)}`)
  run('selected = null; compileErrors.clear(); collapsedFlowNodes.clear()')
  run('nodeQuery = ""; nodeFilter = ""; renderCards()')
  const ids = () => nodeById('cards').querySelectorAll('.card').map((n) => n.dataset.nodeId)
  assert(ids().length === 4, `前置条件：四行都该渲染出来，实际 ${ids()}`)
  assert(nodeById('cards').querySelector('.cardTail'), '末尾没有插入落点提示')

  run('collapsedFlowNodes.add("if1"); renderCards()')
  assert(!ids().includes('in1'), '折叠没生效（这条判据的前置条件不成立）')

  // 1) 搜索必须穿透折叠：否则藏在折叠分支里的那一步永远搜不出来
  run('nodeQuery = "筛选"; renderCards()')
  assert(ids().includes('in1'), '搜索没有穿透折叠')
  assert(!nodeById('cards').querySelector('.cardTail'), '搜索态不该再渲染末尾落点')

  // 2) 搜索无结果要说人话，不能显示成「这个流程还没有节点」
  run('nodeQuery = "不存在的词"; renderCards()')
  const empty = nodeById('cards').querySelector('.cardEmpty')
  assert(empty && empty.textContent.includes('没有匹配'), '搜索无结果时没有提示')

  // 3) 筛选按集合过滤；按钮只在真有这类节点时出现
  run('nodeQuery = ""; nodeFilter = "error"; compileErrors.set("a1", "boom"); renderCards()')
  assert(ids().join() === 'a1', `只看报错没按集合过滤：${ids()}`)
  const chips = nodeById('cardFilters').querySelectorAll('.cardFilter')
  assert(chips.length === 1, `只该有一个筛选按钮，实际 ${chips.length}`)
  assert(chips[0].textContent === '报错 1', `筛选按钮文案不对：${chips[0].textContent}`)
  assert(chips[0].classList.contains('on'), '选中的筛选按钮没有高亮')

  run('nodeFilter = ""; compileErrors.clear(); collapsedFlowNodes.clear(); renderCards()')
})

const results = []
for (const task of tasks) {
  try {
    await task.fn()
    results.push({ name: task.name, ok: true })
  } catch (error) {
    results.push({ name: task.name, ok: false, detail: String(error.message || error) })
  }
}
for (const item of results) {
  console.log(`${item.ok ? 'PASS' : 'FAIL'} ${item.name}${item.ok ? '' : ' — ' + item.detail}`)
}
const failed = results.filter((item) => !item.ok)
if (failed.length) {
  console.log(`CARD SUMMARY UI CHECK FAILED (${results.length - failed.length}/${results.length})`)
  process.exit(1)
}
console.log(`CARD SUMMARY UI CHECK PASSED (${results.length}/${results.length})`)
