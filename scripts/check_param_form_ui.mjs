// 参数表单「变量引用」的 UI 契约判据（M108 起，M127 换到 `{{…}}` 语法，进默认门禁）。
//
// 为什么必须有这一层：`fx` 按钮、变量菜单、胶囊序列化这三段都只在浏览器里跑。
// Python 侧读源码最多证明「写了 addEventListener」——证明不了「点一下真的插进去了
// 光标处」「点一下真的问了后端作用域」。而这三个交互正是本轮把 `x-fx` / `x-python`
// 从死声明变成能用入口的全部内容。
//
// 三组判据：
//   1. 渲染层：只有 manifest 声明了 x-fx / x-python 的字段才出现对应按钮；
//   2. 行为层：点 fx → 真的走 rpa.variableScopes（键名与后端签名逐字一致）；
//             点菜单项 → 真的把 `{{ref}}` 插进光标处（M127 起不再切任何模式）；
//             文件里遗留的 fx 模式不再被沿用（只认 python）；
//   3. 提交层：保存时 expr_modes 是**整份**（不是补丁），结构表单不带这条通道。
//
// 用最小 DOM shim 真跑 main.js：`vm.runInContext` 把整个模块执行一遍，
// `function` 声明会成为上下文的全局绑定，于是可以直接调 `buildControl` / `saveParams`。
import fs from 'node:fs'
import vm from 'node:vm'
import path from 'node:path'

const ROOT = path.resolve(import.meta.dirname, '..')
const MAIN = path.join(ROOT, 'apps/editor/gui/src/main.js')
const HTML = path.join(ROOT, 'apps/editor/gui/editor.html')
const CSS = path.join(ROOT, 'apps/editor/gui/src/style.css')
const mainSrc = fs.readFileSync(MAIN, 'utf8')

const results = []
// 判据先登记、最后**按顺序 await 全跑**：`checkAsync` 的结论是异步 push 的，
// 边登记边打印会让异步那几条在打印之后才落盘——表现就是「4 条只报 2 条」。
const tasks = []
function check(name, fn) {
  tasks.push({ name, fn })
}
function checkAsync(name, fn) {
  tasks.push({ name, fn })
}
function assert(cond, msg) {
  if (!cond) throw new Error(msg)
}

/** 浏览器 querySelectorAll 是 NodeList：可迭代、有 forEach，但没有数组的 find。
 * 用 Proxy 守住这个差异，别再让 DOM shim 返回 Array 把 WebView 的 TypeError 遮成绿。 */
function asNodeList(nodes) {
  return new Proxy(nodes.filter(Boolean), {
    get(target, key) {
      if (['find', 'map', 'filter', 'some'].includes(key)) return undefined
      const value = Reflect.get(target, key, target)
      return typeof value === 'function' ? value.bind(target) : value
    },
  })
}

/* ---- 最小 DOM：只实现 main.js 走到的成员 ------------------------------- */
class El {
  constructor(tag) {
    this.tagName = String(tag).toUpperCase()
    this.children = []
    this.dataset = {}
    this.style = { setProperty() {} }
    this.attrs = {}
    this.handlers = {}
    this.className = ''
    this.value = ''
    this.disabled = false
    this.parentNode = null
    this.classList = {
      add: (c) => {
        if (!this.classList.contains(c)) this.className = `${this.className} ${c}`.trim()
      },
      remove: (c) => {
        this.className = this.className
          .split(/\s+/)
          .filter((x) => x && x !== c)
          .join(' ')
      },
      contains: (c) => this.className.split(/\s+/).filter(Boolean).includes(c),
      toggle: (c, on) => {
        const want = on === undefined ? !this.classList.contains(c) : Boolean(on)
        if (want) this.classList.add(c)
        else this.classList.remove(c)
      },
    }
    // ★ textContent 必须与真实 DOM 同形：赋值 = 换成一个**文本子节点**，读取 = 拼接
    //   子节点文本。原来它只是个普通属性，于是「div.textContent = 'x{{y}}'」在真机里
    //   有文本节点、在替身里没有子节点——递归序列化那条分支永远走不到（假绿）。
    Object.defineProperty(this, 'textContent', {
      configurable: true,
      get() {
        return this.children
          .map((child) => (child.nodeType === 3 ? child.nodeValue || '' : child.textContent || ''))
          .join('')
      },
      set(value) {
        this.children = []
        const text = value == null ? '' : String(value)
        if (text) this.append({ nodeType: 3, nodeValue: text, parentNode: null })
      },
    })
  }
  append(...nodes) {
    for (const node of nodes) {
      if (node == null) continue
      node.parentNode = this
      this.children.push(node)
    }
  }
  appendChild(node) {
    this.append(node)
    return node
  }
  removeChild(node) {
    this.children = this.children.filter((n) => n !== node)
    node.parentNode = null
    return node
  }
  replaceChildren(...nodes) {
    this.children = []
    this.append(...nodes)
  }
  remove() {
    if (!this.parentNode) return
    this.parentNode.children = this.parentNode.children.filter((n) => n !== this)
    this.parentNode = null
  }
  setAttribute(key, value) {
    this.attrs[key] = String(value)
  }
  getAttribute(key) {
    return this.attrs[key]
  }
  addEventListener(type, fn) {
    ;(this.handlers[type] ||= []).push(fn)
  }
  removeEventListener(type, fn) {
    this.handlers[type] = (this.handlers[type] || []).filter((f) => f !== fn)
  }
  dispatch(type) {
    // 按 DOM 口径：同一个事件对象依次交给监听器，监听器能 preventDefault。
    // 早先每个监听器各收一个新对象，`defaultPrevented` 无处可读——「按 fx 不夺焦点」
    // 这类契约就只能靠源码字符串判断（假判据）。
    const event = {
      type,
      target: this,
      defaultPrevented: false,
      preventDefault() {
        this.defaultPrevented = true
      },
      stopPropagation() {},
    }
    for (const fn of this.handlers[type] || []) fn(event)
    return event
  }
  focus() { this.focused = true }
  select() {}
  scrollIntoView() {}
  setSelectionRange(start, end) {
    this.selectionStart = start
    this.selectionEnd = end
  }
  getBoundingClientRect() {
    return { left: 10, bottom: 20, top: 0, right: 0, width: 100, height: 20 }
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
    return asNodeList(out)
  }
  contains(node) {
    if (node === this) return true
    // 文本节点也要算「在里面」：真实 DOM 的 contains 对 Text 返回 true，而
    // `rememberChipRange` 正是拿光标所在的文本节点去问的——这里若只认元素，
    // 「失焦时别覆盖光标」那条判据会恒绿（压根进不了记录分支）。
    return this.children.some((child) => child === node || (child.contains && child.contains(node)))
  }
}
/** 最小 Range：只实现 `chipRangeFromOffsets` 用到的那几个落点方法。
 *
 * 存在的意义是让「字符偏移 → DOM 位置」这条真实逻辑能被判据跑到——胶囊的光标行为
 * 原来只能靠真机，正是因为它依赖 Range。这里不做 Selection/编辑，只验落点。 */
class MiniRange {
  constructor() {
    this.startContainer = null
    this.startOffset = 0
    this.endContainer = null
    this.endOffset = 0
  }
  indexOf(node) {
    return (node.parentNode ? node.parentNode.children : []).indexOf(node)
  }
  setStart(node, offset) {
    this.startContainer = node
    this.startOffset = offset
  }
  setEnd(node, offset) {
    this.endContainer = node
    this.endOffset = offset
  }
  setStartBefore(node) {
    this.setStart(node.parentNode, this.indexOf(node))
  }
  setStartAfter(node) {
    this.setStart(node.parentNode, this.indexOf(node) + 1)
  }
  setEndBefore(node) {
    this.setEnd(node.parentNode, this.indexOf(node))
  }
  setEndAfter(node) {
    this.setEnd(node.parentNode, this.indexOf(node) + 1)
  }
  /** 折叠判定：真 DOM 是属性，`chipOffset` 的两个调用点都读它。 */
  get collapsed() {
    return this.startContainer === this.endContainer && this.startOffset === this.endOffset
  }
  cloneRange() {
    const copy = new MiniRange()
    copy.startContainer = this.startContainer
    copy.startOffset = this.startOffset
    copy.endContainer = this.endContainer
    copy.endOffset = this.endOffset
    return copy
  }
  selectNodeContents(node) {
    this.startContainer = node
    this.startOffset = 0
    this.endContainer = node
    this.endOffset = (node.childNodes || node.children || []).length
  }
  /** 只服务 `chipOffset`：范围起点恒是 `selectNodeContents(host)`，所以按文档序往下走、
   * 在 end 边界处截断，产出与 DocumentFragment 同形（读 `childNodes`）的结果。
   * 不做跨层节点合并——那层能力本判据用不到，写了也只会多一个会撒谎的替身。 */
  cloneContents() {
    const out = []
    const take = (node) => {
      if (node === this.endContainer) {
        if (node.nodeType === 3) {
          const text = (node.nodeValue || '').slice(0, this.endOffset)
          if (text) out.push({ nodeType: 3, nodeValue: text })
        } else {
          out.push(...(node.childNodes || node.children || []).slice(0, this.endOffset))
        }
        return true
      }
      if (node.nodeType === 3) {
        out.push(node)
        return false
      }
      for (const kid of node.childNodes || node.children || []) {
        if (take(kid)) return true
      }
      return false
    }
    for (const kid of this.startContainer.childNodes || this.startContainer.children || []) {
      if (take(kid)) break
    }
    return { nodeType: 11, childNodes: out }
  }
}

function matches(node, sel) {
  // 文本节点（胶囊容器里的文本片段）不参与选择器：真实 DOM 的 `children` 只含元素，
  // shim 把 childNodes 并进了同一个数组，这里补一道形状判断。
  if (!node || node.nodeType === 3 || !node.dataset) return false
  // 复合类选择器（`.exprBtn.fx`）必须全含：只判第一个类会让「fx 按钮」判据恒真——
  // Py 按钮的类是 `exprBtn py`，一样能过 ⇒ 那就成了假判据。
  //
  // 属性选择器可以**挂在类选择器后面**（`.field[data-field="x"]`）：x-depends 整行
  // 置灰要按 data-field 找行，只支持裸 `[data-...]` 会让那条判据永远走不到。
  const attrMatch = /\[(?:data-([\w-]+)|hidden)(?:="([^"]*)")?\]$/.exec(sel)
  let base = sel
  if (attrMatch) {
    const key = (attrMatch[1] || 'hidden').replace(/-([a-z])/g, (_, c) => c.toUpperCase())
    if (String(node.dataset[key]) !== attrMatch[2]) return false
    base = sel.slice(0, attrMatch.index)
  }
  if (!base) return true
  if (base.startsWith('.')) {
    const wanted = base.slice(1).split('.').filter(Boolean)
    return wanted.every((name) => node.classList.contains(name))
  }
  return false
}

const byId = new Map()
function nodeById(id) {
  if (!byId.has(id)) {
    const node = new El('div')
    if (id === 'nodeFloat') node.hidden = true
    byId.set(id, node)
  }
  return byId.get(id)
}
const calls = []
let saveResponse = null
let deleteResponse = null
let webpageResponse = null
let structuralDetailResponse = null
let structuredSaveResponse = null
const doc = {
  createElement: (tag) => new El(tag),
  // 胶囊渲染要往容器里铺文本片段：真实 DOM 是 Text 节点（nodeType 3），
  // shim 里给一个同形状的对象即可（只有 nodeType / nodeValue 被读到）。
  createTextNode: (text) => ({ nodeType: 3, nodeValue: String(text), parentNode: null }),
  querySelector: (sel) => (sel.startsWith('#') ? nodeById(sel.slice(1)) : null),
  querySelectorAll: () => [],
  addEventListener() {},
  removeEventListener() {},
  activeElement: null,
}
const winHandlers = {}
// 文档选区：null = 没有选区（绝大多数用例不关心）。用例要用时自己塞一个假选区进来，
// 这样「失焦时别照抄文档选区」这条能真跑，而不是只靠源码字符串。
const shim = { selection: null }
const sandbox = {
  document: doc,
  ppx: {
    call: async (name, args) => {
      calls.push({ name, args })
      if (name === 'rpa.bootstrap') return { commands: [], flows: [], catalogDigest: '' }
      if (name === 'rpa.nodeDetail') return { fields: [], groups: [], node: {} }
      if (name === 'rpa.elementCandidates') {
        return args && args.param_key
          ? { ok: true, elements: [{ name: '元素B', kind: 'browser' }] }
          : { ok: true, capableKeys: [] }
      }
      if (name === 'rpa.variableScopes') {
        return {
          ok: true,
          groups: [
            { label: '流程参数', items: [{ name: 'who', ref: 'inputs.who', origin: '流程输入' }] },
            {
              label: '变量',
              items: [
                { name: 'alpha', ref: 'alpha', origin: 'set1', type: 'string', children: [
                  { name: '长度', ref: 'alpha.len()', kind: 'method', returns: 'number' },
                ] },
                {
                  name: 'webpage', ref: 'webpage', origin: 'open', type: 'webPage',
                  children: [{
                    name: '该网页的地址', ref: 'webpage.get_url()', kind: 'method', returns: 'string',
                  }],
                },
              ],
            },
          ],
        }
      }
      if (name === 'rpa.listWebpages') {
        // 默认空清单：不设这一条，未知 RPC 会落到下面的兜底返回，
        // 而兜底里没有 webpages ⇒ 下拉静默只剩空选项，用例看着「渲染成功」却什么都没验。
        return webpageResponse || { ok: true, nodeId: 'log1', webpages: [], total: 0 }
      }
      if (name === 'rpa.saveNodeParams') return saveResponse
      if (name === 'rpa.structuralDetail') return structuralDetailResponse
      if (name === 'rpa.saveStructuredParams') return structuredSaveResponse
      if (name === 'rpa.deleteNode') return deleteResponse
      // 用例可按住这笔 RPC 来制造「刷新元素清单要 1 秒」的真实时序
      if (name === 'rpa.listElements' && shim.holdElements) return shim.holdElements
      if (name === 'rpa.openFlow') {
        return {
          ok: true, name: '探针流程', path: args.path, sha: 'sha1', inputs: {},
          cards: [
            { id: 'a', kind: 'action', command: 'data.log', label: '甲', no: 1, depth: 0 },
            { id: 'b', kind: 'action', command: 'data.log', label: '乙', no: 2, depth: 0 },
          ],
        }
      }
      return { ok: true, missing: [], resolved: [], elements: [] }
    },
  },
  console,
  performance: { now: () => 0 },
  setInterval: () => 0,
  clearInterval: () => {},
  setTimeout: () => 0,
  clearTimeout: () => {},
  // 视口尺寸要能被用例改写（模拟最大化 → 还原）；resize 监听收在这里由用例手动触发。
  window: {
    confirm: () => true,
    innerWidth: 1280,
    innerHeight: 800,
    getSelection: () => shim.selection,
    addEventListener(type, fn) { (winHandlers[type] ||= []).push(fn) },
    removeEventListener(type, fn) {
      winHandlers[type] = (winHandlers[type] || []).filter((f) => f !== fn)
    },
  },
  __shim: shim,
  CSS: { escape: (s) => s },
  URL,
  Date,
  Math,
  JSON,
  String,
  Number,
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

/* ---- 夹具：一个声明了 x-fx 的字段、一个只声明 x-python 的、一个都没声明的 ---- */
const FIELD = {
  key: 'msg',
  label: '日志内容',
  type: 'string',
  // ★ 刻意用多行字段：胶囊控件（单行 string）走 contenteditable，光标插入依赖
  //   Range/Selection，而本替身没有这套 API ⇒ 光标类断言在胶囊上验不了（只能真机验）。
  //   这些判据守的是「fx / Py / 下拉」的通用路径，所以让字段留在 textarea 上。
  multiline: true,
  typeSource: 'declared',
  semantic: 'param',
  declared: true,
  required: true,
  set: true,
  value: '你好',
  valueText: '你好',
  default: null,
  hasDefault: false,
  enum: [],
  description: '',
  // 与上面 `multiline: true` 一处即可：这里重复声明会把上面的值覆盖掉（曾经踩过）。
  fx: true,
  python: false,
  mode: '',
  varWrite: false,
  depends: [],
  group: null,
  hidden: false,
}

function primeForm(field) {
  calls.length = 0
  run('currentPath = "workflows/probe/workflow.json"')
  run('selected = { id: "log1", kind: "action", label: "记录日志" }')
  run('panelMode = "param"')
  run('nodeRefs = {}')
  run('outputs = []')
  run('pendingUnbinds = new Set()')
  run('elemCapableKeys = new Set()')
  run('groups = []')
  // 变量清单是**模块级缓存**：不在这里清掉，上一个用例留下的缓存会让「点 fx 会不会
  // 去问后端」这条判据恒绿（缓存命中本来就不发请求）。表达式模式与槽位同理——
  // 漏清会让「Py 模式」从上一个用例漏进下一个，把落值口径判错。
  run('scopeCache = null')
  run('exprModes = {}')
  run('exprSlots = {}')
  run(`fields = [${JSON.stringify(field)}]`)
  // 走**真实渲染路径**（renderForm → buildControl），不是单独调 buildControl：
  // 单独调等于绕开「表单真的挂进面板」这一步，而 fx 菜单正是相对面板定位的。
  run('renderForm()')
  return run('el.form')
}

// ---------- 1. 渲染层 ----------
check('渲染层：声明 x-fx 才有 fx 按钮，声明 x-python 才有 Py', () => {
  const both = primeForm(FIELD)
  const bar = both.querySelector('.exprBar')
  assert(bar, '声明了 x-fx 的字段没渲染模式按钮组')
  assert(bar.querySelector('.exprBtn.fx'), '没有 fx 按钮')
  assert(!bar.querySelector('.exprBtn.py'), '没声明 x-python 却渲染了 Py 按钮')

  const pyOnly = primeForm({ ...FIELD, fx: false, python: true })
  const bar2 = pyOnly.querySelector('.exprBar')
  assert(bar2 && bar2.querySelector('.exprBtn.py'), '声明了 x-python 却没渲染 Py 按钮')
  assert(!bar2.querySelector('.exprBtn.fx'), '没声明 x-fx 却渲染了 fx 按钮')

  const none = primeForm({ ...FIELD, fx: false, python: false })
  assert(!none.querySelector('.exprBar'), '两个能力都没声明却渲染了模式按钮组')
})

// ---------- 1b. 参数分类 Tab ----------
check('DOM 替身：querySelectorAll 没有浏览器 NodeList 不提供的 find/map/filter', () => {
  const form = primeForm(FIELD)
  // 还有一行节点用途注释：这里只看真实参数行，不把注释算进字段数。
  const list = form.querySelectorAll('.field[data-field="msg"]')
  assert(list.length === 1 && typeof list.forEach === 'function', 'NodeList 缺基本遍历能力')
  for (const key of ['find', 'map', 'filter', 'some']) {
    assert(list[key] === undefined, `DOM 替身错误地提供了数组方法 ${key}`)
  }
  assert(Array.from(list).length === 1, 'NodeList 必须可迭代')
})

function primeGroupedForm() {
  const common = { ...FIELD, fx: false, python: false }
  const commonField = { ...common, key: 'message', label: '内容', group: '常规', value: '原文', valueText: '原文' }
  const advancedField = {
    ...common,
    key: 'delay', label: '延时', group: '高级', required: false,
    set: false, value: null, valueText: '',
  }
  primeForm(commonField)
  run(`fields = ${JSON.stringify([commonField, advancedField])}`)
  run('groups = [{ label: "常规", collapsed: false }, { label: "高级", collapsed: true }]')
  run('renderForm()')
  return run('el.form')
}

check('参数分类：manifest 分组渲染为互斥 Tab，保留顺序与已填计数', () => {
  const form = primeGroupedForm()
  const tabs = form.querySelectorAll('.paramTab')
  const panels = form.querySelectorAll('.paramGroup')
  assert(tabs.length === 2 && panels.length === 2, '两组参数没有各自生成 Tab 与面板')
  assert(tabs[0].getAttribute('role') === 'tab', '分类按钮没有 tab 语义')
  assert(tabs[0].querySelector('.paramTabLabel').textContent === '常规', '首个分类不是 manifest 的常规组')
  assert(tabs[1].querySelector('.paramTabLabel').textContent === '高级', '高级组顺序丢失')
  assert(tabs[0].querySelector('.paramTabCount').textContent === '1/1', '常规组已填计数不对')
  assert(tabs[1].querySelector('.paramTabCount').textContent === '0/1', '高级组已填计数不对')
  assert(tabs[0].getAttribute('aria-selected') === 'true', '首个 Tab 没默认选中')
  assert(panels[0].hidden === false && panels[1].hidden === true, '初始不是只显示常规组')
  assert(form.querySelectorAll('.paramTabs').length === 1, '缺参数分类 Tab 容器')
  assert(form.querySelectorAll('details.paramGroup').length === 0, '旧折叠面板不该与 Tab 并存')
})

check('参数分类：切换不清草稿、不移除控件，键盘可切换且提交仍为全量', () => {
  const form = primeGroupedForm()
  const tabs = form.querySelectorAll('.paramTab')
  const panels = form.querySelectorAll('.paramGroup')
  const message = form.querySelector('[data-key="message"]')
  message.value = '尚未保存的草稿'
  tabs[1].dispatch('click')
  assert(panels[0].hidden === true && panels[1].hidden === false, '点击没有互斥切换面板')
  assert(tabs[1].getAttribute('aria-selected') === 'true', '点击后 aria-selected 没跟随')
  assert(form.querySelector('[data-key="message"]') === message, '切 Tab 把原分类控件移除了')
  tabs[1].dispatch('input') // 仅确认无关事件不会误切
  const values = run('currentValues()')
  assert(values.message === '尚未保存的草稿', '隐藏面板的草稿没有进入全量提交')
  assert(values.delay === '', '高级组未设置字段从全量提交里丢失')

  tabs[1].dispatch('keydown') // 无 key：应保持当前分类
  tabs[1].handlers.keydown[0]({ key: 'ArrowLeft', target: tabs[1], preventDefault() {} })
  assert(panels[0].hidden === false && panels[1].hidden === true, 'ArrowLeft 没切回常规组')
  assert(tabs[0].focused === true, '键盘切换后焦点没落到选中 Tab')
  assert(message.value === '尚未保存的草稿', '来回切换后草稿被清了')
})

check('参数分类：字段定位先激活所在 Tab；联动重画保留当前分类', () => {
  const form = primeGroupedForm()
  assert(run('focusFieldControl("delay")') === true, '高级组字段定位失败')
  const panels = form.querySelectorAll('.paramGroup')
  assert(panels[1].hidden === false && panels[0].hidden === true, '定位字段时没有激活高级 Tab')
  assert(form.querySelector('[data-key="delay"]').focused === true, '定位后控件没拿到焦点')
  run('renderForm()')
  assert(run('paramTab') === '高级', '表单重画把当前 Tab 弹回首组')
  const redrawn = run('el.form').querySelectorAll('.paramGroup')
  assert(redrawn[1].hidden === false && redrawn[0].hidden === true, '重画后可见面板与 paramTab 不一致')
})

// ---------- 2. 行为层 ----------
checkAsync('行为层：点 fx 拉清单、点菜单项把 {{ref}} 插进光标处', async () => {
  const form = primeForm(FIELD)
  form.querySelector('.exprBtn.fx').dispatch('click')
  // openScopeMenu 是 async：让微任务队列跑完再看 calls 与菜单
  await new Promise((resolve) => setImmediate(resolve))
  const hit = calls.find((c) => c.name === 'rpa.variableScopes')
  assert(hit, '点 fx 没有请求变量清单（菜单会是空的）')
  assert(
    Object.keys(hit.args).sort().join(',') === 'node_id,path',
    `variableScopes 的参数键必须是 path + node_id（桥层严格绑定），实得 ${JSON.stringify(hit.args)}`,
  )
  assert(hit.args.path === 'workflows/probe/workflow.json', '没带上当前流程路径')
  assert(hit.args.node_id === 'log1', '没带上当前节点 id')

  const menu = form.querySelector('.scopeMenu')
  assert(menu, '菜单没有挂进参数面板')
  const items = menu.querySelectorAll('.scopeItem')
  const rootItems = Array.from(items).filter((item) => !item.classList.contains('scopeMethod'))
  assert(rootItems.length === 3, `根菜单项数量不对（流程参数 1 + 变量 2），实得 ${rootItems.length}`)

  const control = form.querySelector('[data-key="msg"]')
  control.value = '前缀-后缀'
  control.setSelectionRange(3, 3)
  rootItems[0].dispatch('click')
  // ★ 多行字符串现在走胶囊（contenteditable），而替身没有 Range/Selection，
  //   `insertChipAtCaret` 会退化成「追加到末尾」。所以这里只验「值里真的出现了
  //   `{{ref}}`」，不验光标位置——光标位置留给真机。
  assert(control.value.includes('{{inputs.who}}'), `插入后值里没有引用：${control.value}`)
  // M127：插入变量不再写任何模式——「能不能混排」由 manifest 的 x-fx 决定，
  // 节点里存那个状态就会出现「写着 fx、值里一个引用都没有」的中间态。
  assert(!run('exprModes["msg"]'), `插入变量写了表达式模式：${run('exprModes["msg"]')}`)
})

checkAsync('行为层：对象方法平铺在变量下面，点一次就插入方法胶囊', async () => {
  const form = primeForm({ ...FIELD, value: '', valueText: '', set: false })
  form.querySelector('.exprBtn.fx').dispatch('click')
  await tick()
  const menu = form.querySelector('.scopeMenu')
  const control = form.querySelector('[data-key="msg"]')
  const rows = Array.from(menu.querySelectorAll('.scopeItem'))
  const webpageRow = rows.find((node) => node.querySelector('.scopeName')?.textContent === 'webpage')
  assert(webpageRow, '菜单里没有 webpage 变量')
  assert(!webpageRow.querySelector('.scopeExpand'), '对象变量还留着展开按钮（方法应平铺）')
  // 平铺：方法行与变量行是同层兄弟（menu.children 里直接列着），层级只靠 .scopeMethod 缩进
  assert(!menu.querySelector('.scopeChildren'), '方法还被包在折叠容器里（应平铺）')
  const methods = rows.filter((node) => node.classList.contains('scopeMethod'))
  const flat = Array.from(menu.children).filter((node) => node.classList && node.classList.contains('scopeMethod'))
  assert(methods.length > 0, '对象方法没有平铺出来')
  assert(flat.length === methods.length, `方法行不是菜单的同层兄弟（${flat.length}/${methods.length}）`)
  assert(
    methods.some((node) => (node.title || '').includes('webpage.get_url()')),
    'webpage.get_url() 没平铺在菜单里',
  )
  assert(control.value === '', '弹出菜单不该插入任何东西')
  const method = methods.find((node) => (node.title || '').includes('webpage.get_url()'))
  assert(method.querySelector('.scopeName').textContent === '该网页的地址', '方法中文名不对')
  method.dispatch('click')
  assert(control.value === '{{webpage.get_url()}}', `方法胶囊落值不对：${control.value}`)
  assert(control.querySelector('.varChip').dataset.ref === 'webpage.get_url()', '胶囊引用丢了调用')
  assert(!run('exprModes["msg"]'), '非 Py 插方法不该开启 Python 模式')
})

check('行为层：非胶囊控件（数字字段）的光标插入走 selectionStart', () => {
  // 数字字段不走胶囊，insertAtCaret 用 selectionStart——这是替身能验的路径。
  const form = primeForm({ ...FIELD, type: 'integer', value: '5', valueText: '5', fx: true })
  const control = form.querySelector('[data-key="msg"]')
  control.value = '12345'
  control.setSelectionRange(2, 2)
  run(`insertAtCaret(el.form.querySelector('[data-key="msg"]'), '{{x}}')`)
  assert(control.value === '12{{x}}345', `光标插入位置不对：${control.value}`)
})

checkAsync('行为层：在 Py 模式下点 fx 插入裸变量名且保持 Py 态', async () => {
  const form = primeForm({ ...FIELD, fx: true, python: true, value: '', valueText: '', set: false })
  form.querySelector('.exprBtn.py').dispatch('click')
  assert(run('exprModes["msg"]') === 'python', '点 Py 按钮后没有切进 python 态')

  const control = form.querySelector('[data-key="msg"]')
  control.value = 'f"hi {'
  control.setSelectionRange(control.value.length, control.value.length)
  control.dispatch('input')

  form.querySelector('.exprBtn.fx').dispatch('click')
  await new Promise((resolve) => setImmediate(resolve))
  assert(run('exprModes["msg"]') === 'python', '在 Py 模式下点 fx 把模式退回成空了')

  const menu = form.querySelector('.scopeMenu')
  assert(menu, 'Py 模式下点 fx 没弹出变量菜单')
  const items = menu.querySelectorAll('.scopeItem')
  const rootItems = Array.from(items).filter((item) => !item.classList.contains('scopeMethod'))
  assert(rootItems.length === 3, `Py 模式下根菜单项数量不对：${rootItems.length}`)
  rootItems[0].dispatch('click')
  assert(run('exprModes["msg"]') === 'python', '在 Py 模式下插入变量后被强切成了 fx')
  assert(control.value === 'f"hi {inputs.who', `Py 模式不应给变量套方括号：${control.value}`)
})

checkAsync('行为层：结构表单开启 fx 时插入 {{ref}} 且不污染 exprModes', async () => {
  const form = primeForm({
    ...FIELD,
    key: 'items',
    label: '遍历对象',
    type: 'json',
    semantic: 'json',
    value: '[]',
    valueText: '',
    set: false,
    fx: true,
    python: false,
  })
  run('panelMode = "struct"')
  form.querySelector('.exprBtn.fx').dispatch('click')
  await new Promise((resolve) => setImmediate(resolve))
  const menu = form.querySelector('.scopeMenu')
  assert(menu, '结构表单点 fx 没弹出变量菜单')
  const items = menu.querySelectorAll('.scopeItem')
  items[0].dispatch('click')
  const control = form.querySelector('[data-key="items"]')
  assert(control.value === '{{inputs.who}}', `结构表单插入格式不对：${control.value}`)
  assert(!run('exprModes["items"]'), '结构表单不该写入 exprModes')
})

check('行为层：文件里遗留的 fx 模式不再沿用（只认 python），不会带回后端', () => {
  // 旧流程里可能还留着 `_exprModes: {"msg": "fx"}`。后端 `_clean_expr_modes` 只认
  // python，原样提交回去会被判「未知的表达式模式」——用户什么都没改就看到一条红字。
  // 所以载入时就滤掉，且滤完之后不该算「脏」（否则保存按钮无端亮起）。
  primeForm(FIELD)
  run('resetExprState({msg: "fx"})')
  assert(!run('exprModes["msg"]'), `fx 残留没被滤掉：${run('exprModes["msg"]')}`)
  assert(run('modesDirty()') === false, '滤掉遗留模式后不该算脏（保存按钮会无端亮起）')
  run('resetExprState({msg: "python"})')
  assert(run('exprModes["msg"]') === 'python', 'python 模式是合法模式，不该一起滤掉')
})

check('语法层：只有 {{…}} 是引用；手打的 ${…} 与 CSS 选择器都不算', () => {
  // ★ 这条是 M127 换语法的全部理由：`${…}` 是用户会手打的形态（shell / JS 模板串），
  //   而 `a[title]` 是 CSS 属性选择器——120 个 x-fx 字段里 21 个就是 selector。
  assert(run("isDynamic('值={{测试变量}}')") === true, '中文变量名的引用没被识别')
  assert(run("isDynamic('值={{测试变量.字段}}')") === true, '中文变量的子路径引用没被识别')
  assert(run("isDynamic('值=${测试变量}')") === false, '手打的 ${…} 被当成引用了（会被当动态值）')
  assert(run("isDynamic('div[title]')") === false, 'CSS 属性选择器被当成引用了')
  assert(run("isDynamic('第{{loop.index}}项')") === true, '混排里的引用没被识别')
})

// ---------- 3. 提交层 ----------
checkAsync('提交层：保存时 expr_modes 是整份，结构表单不带这条通道', async () => {
  const form = primeForm({ ...FIELD, python: true })
  const control = form.querySelector('[data-key="msg"]')
  control.value = 'alpha.upper()'
  // 走「点 Py」那条真实路径进模式。M127 之后 python 是**唯一**还存进节点的模式，
  // 手动塞 `exprModes[k]` 会绕开后端「字段必须声明 x-python」那一道校验。
  form.querySelector('.exprBtn.py').dispatch('click')
  control.dispatch('input')
  saveResponse = {
    ok: true,
    saved: true,
    changed: true,
    bytes: [10, 20],
    sha: 'abcdef123456',
    added: [],
    removed: [],
    modesCleared: [],
    compile: { ok: true },
    flow: { cards: [] },
  }
  calls.length = 0
  await run('saveParams()')
  const save = calls.find((c) => c.name === 'rpa.saveNodeParams')
  assert(save, '没有发出保存请求')
  assert(
    JSON.stringify(save.args.expr_modes) === JSON.stringify({ msg: 'python' }),
    `expr_modes 不是整份 {msg:"python"}：${JSON.stringify(save.args.expr_modes)}`,
  )
  // 整份 = 「撤销过的也要带上空值」，否则后端会保留上一版里那个已撤销的模式
  // （`_clean_expr_modes` 收的是全量替换，不是补丁）。
  assert(
    JSON.stringify(save.args.params) === JSON.stringify({ msg: 'alpha.upper()' }),
    `参数值没随同一次提交：${JSON.stringify(save.args.params)}`,
  )

  // 结构表单（if / forEach 的参数）没有 _exprModes 通道，带上去就是 INVALID_PARAMS。
  // 重新 prime 一份：上一轮保存后 `fields` 已被 nodeDetail 的响应刷成 []，
  // 不重置的话 saveParams 会在第一行 `!fields.length` 直接 return——那样这条判据
  // 会因为「什么都没发」而绿，等于没验。
  primeForm(FIELD)
  run('panelMode = "struct"')
  calls.length = 0
  await run('saveParams()')
  const structSave = calls.find((c) => c.name === 'rpa.saveStructuredParams')
  assert(structSave, '结构表单没走 saveStructuredParams')
  assert(!('expr_modes' in structSave.args), '结构表单的请求里塞了 expr_modes')
})


checkAsync('提交层：结构节点保存不静默返回，元素引用随保存提交、失败有框内提示', async () => {
  const tick = () => new Promise((resolve) => setImmediate(resolve))
  // 用户在「循环相似元素」第 4 步从元素库选完元素后点保存没反应、也没报错：
  // saveParams 首行只放行 action，结构卡直接 return。这里按真实路径重放。
  primeForm({ ...FIELD, key: 'selector', label: '相似元素选择器', value: '', valueText: '',
    set: false, fx: true })
  run('selected = { id: "fe1", kind: "forEachElement", label: "循环相似元素" }')
  run('panelMode = "struct"')
  run('elemCapableKeys = new Set(["selector"])')
  run('resetRefs({})')
  run('fields[0].valueText = ""')
  run('renderForm()')
  await tick()
  const form = run('el.form')
  const pick = form.querySelector('.elemRefPick')
  assert(pick, '相似元素选择器没渲染「从元素库选」入口')
  await tick()
  // 元素候选下拉：值选中一个元素资产 -> 只写 nodeRefs，不直接写盘
  const target = (pick.children || []).find((opt) => opt.value === '元素B')
  assert(target, '候选元素没进下拉')
  pick.value = target.value
  pick.dispatch('change')
  assert(run('nodeRefs["selector"]') === '元素B', '选中元素没写进 nodeRefs')
  assert(run('isDirty()') === true, '引用变更没判成未保存')
  assert(!calls.some((c) => c.name === 'rpa.saveStructuredParams' && c.args.element_refs?.selector === '元素B'),
    '选中元素就写盘了，应该等保存')

  structuredSaveResponse = {
    ok: true, saved: true, changed: true, bytes: [10, 20], sha: 'abcdef123456',
    added: [], removed: [], warnings: [], compile: { ok: true },
    flow: { cards: [{ id: 'fe1', kind: 'forEachElement', label: '循环相似元素', no: 4 }] },
  }
  structuralDetailResponse = {
    id: 'fe1', kind: 'forEachElement', editable: true, groups: [], outputs: [],
    node: { id: 'fe1', type: 'forEachElement', item_var: 'el',
      elementRefs: { selector: '元素B' } },
    fields: [{ ...FIELD, key: 'selector', label: '相似元素选择器', value: '', valueText: '',
      set: false }],
  }
  calls.length = 0
  await run('saveParams()')
  const saved = calls.find((c) => c.name === 'rpa.saveStructuredParams')
  assert(saved, '结构节点点保存没发 RPC（被静默 return）')
  assert(saved.args.node_id === 'fe1', `保存节点不对：${JSON.stringify(saved.args)}`)
  assert(
    JSON.stringify(saved.args.element_refs) === JSON.stringify({ selector: '元素B' }),
    `结构节点保存没提交元素引用：${JSON.stringify(saved.args)}`,
  )
  assert(!('expr_modes' in saved.args), '结构节点不该带 expr_modes')
  assert(!('aliases' in saved.args) && !('comment' in saved.args),
    '结构节点不该带 aliases/comment（桥层严格绑定签名）')

  // 保存失败：错误必须落到表单上，不能再「点了没反应也没提示」。
  structuredSaveResponse = {
    ok: false, code: 'INVALID_VALUE',
    error: '结构字段不合法，未写盘：selector — 相似元素选择器不能为空', saved: false,
  }
  await run('saveParams()')
  const text = run('el.form').textContent
  assert(text.includes('INVALID_VALUE') && text.includes('相似元素选择器不能为空'),
    `保存失败没在表单显示具体错误：${text}`)
  structuredSaveResponse = null
  structuralDetailResponse = null
})

// ---------- 4. 输出变量列（M108 改名联动的前端一侧） ----------
checkAsync('输出变量列：按 outputs 描述符渲染，改名随参数同一次提交', async () => {
  const form = primeForm(FIELD)
  run(
    `outputs = ${JSON.stringify([
      { key: 'value', label: '格式化时间', primary: true, alias: 'now', declared: true },
      { key: 'iso', label: 'ISO 时间', primary: false, alias: '', declared: true },
    ])}`,
  )
  run('renderForm()')

  const panel = form.querySelector('.outPanel')
  assert(panel, '没有渲染输出变量列（自定义该节点的输出变量名没有入口）')
  const input = panel.querySelector('[data-alias="value"]')
  assert(input, '输出变量行没有输入框')
  assert(input.value === 'now', `别名的当前值没回填：${input.value}`)

  input.value = 'when'
  input.dispatch('input')
  assert(run('isDirty()') === true, '改了别名却没判成「未保存」')

  saveResponse = {
    ok: true,
    saved: true,
    changed: true,
    bytes: [10, 20],
    sha: 'abcdef123456',
    added: [],
    removed: [],
    modesCleared: [],
    aliasesAdded: ['value'],
    aliasesRemoved: [],
    renamed: { now: 'when' },
    refs: [{ nodeId: 'log1', field: 'message', count: 2 }],
    pySkipped: [],
    compile: { ok: true },
    flow: { cards: [] },
  }
  calls.length = 0
  await run('saveParams()')
  const save = calls.find((c) => c.name === 'rpa.saveNodeParams')
  assert(save, '没有发出保存请求')
  assert(
    JSON.stringify(save.args.aliases) === JSON.stringify({ value: 'when', iso: '' }),
    `aliases 必须是整份 {value,iso}：${JSON.stringify(save.args.aliases)}`,
  )
  const status = run('el.status.textContent')
  assert(
    /now→when/.test(status) && /同步 2 处引用/.test(status),
    `回执没说清改了几处引用（用户会以为只改了个名字）：${status}`,
  )
})

// ---------- 5. 参数联动（x-depends） ----------
check('联动层：depends 不满足时置灰，条件变化即时重算，值仍随提交', () => {
  const controller = {
    ...FIELD,
    key: 'mode',
    label: '输入方式',
    value: 'fill',
    valueText: 'fill',
    set: true,
    fx: false,
    python: false,
    enum: [
      { value: 'fill', label: '直接填写' },
      { value: 'type', label: '逐字模拟' },
    ],
  }
  const dependent = {
    ...FIELD,
    key: 'keyIntervalMs',
    label: '按键间隔',
    type: 'integer',
    value: '50',
    valueText: '50',
    set: true,
    fx: false,
    python: false,
    enum: [],
    depends: [{ key: 'mode', value: 'type' }],
  }
  primeForm(controller)
  run(`fields = ${JSON.stringify([controller, dependent])}`)
  run('renderForm()')
  const form = run('el.form')

  const dep = form.querySelector('[data-key="keyIntervalMs"]')
  assert(dep, '依赖字段没渲染出来')
  const wrap = form.querySelector('.field[data-field="keyIntervalMs"]')
  assert(wrap && wrap.classList.contains('depOff'), '条件不满足时整行没有置灰态')
  assert(dep.disabled === true, '条件不满足时控件仍可编辑')
  const hint = wrap.querySelector('.depHint')
  assert(hint && /输入方式 = 逐字模拟/.test(hint.textContent), `提示没写清依赖谁：${hint && hint.textContent}`)

  const ctrl = form.querySelector('[data-key="mode"]')
  ctrl.value = 'type'
  ctrl.dispatch('change')
  assert(dep.disabled === false, '控制字段改成满足条件的值后没有解除置灰')

  ctrl.value = 'fill'
  ctrl.dispatch('change')
  assert(dep.disabled === true, '控制字段改回去后没有重新置灰')

  // ★ 置灰不许把它从提交里摘掉：全量提交少一个键 ⇒ 服务端 INCOMPLETE_SUBMIT
  const values = run('currentValues()')
  assert(values.keyIntervalMs === '50', '置灰后值从提交里消失了')
})

check('联动层：引用型控制值不置灰（静态判不了运行期的值）', () => {
  const controller = {
    ...FIELD,
    key: 'mode',
    label: '输入方式',
    value: '{{inputs.how}}',
    valueText: '{{inputs.how}}',
    set: true,
    fx: false,
    python: false,
    enum: [
      { value: 'fill', label: '直接填写' },
      { value: 'type', label: '逐字模拟' },
    ],
  }
  const dependent = {
    ...FIELD,
    key: 'keyIntervalMs',
    label: '按键间隔',
    type: 'integer',
    value: '',
    valueText: '',
    set: false,
    fx: false,
    python: false,
    enum: [],
    depends: [{ key: 'mode', value: 'type' }],
  }
  primeForm(controller)
  run(`fields = ${JSON.stringify([controller, dependent])}`)
  run('renderForm()')
  const control = run('el.form').querySelector('[data-key="keyIntervalMs"]')
  assert(
    control.disabled === false,
    '控制值是引用（运行期才知道）却把这一格置灰了——用户会以为参数不能用',
  )
})


// ---------- 6. 元素引用就地化（M110） ----------
// 判据必须走 renderForm 真渲染：只查 main.js 里有没有 buildControl 会被
// 「函数还在但没挂进表单」糊弄成恒绿。DOM shim 的 querySelector 不会凭空造节点，
// 所以「顶部面板消失」这种结构断言在这里是可信的。
function primeRefForm({ refs = { msg: '元素A' }, capable = ['msg'], field = FIELD } = {}) {
  primeForm(field)
  run(`savedRefs = ${JSON.stringify(refs)}`)
  run(`nodeRefs = ${JSON.stringify(refs)}`)
  run('pendingUnbinds = new Set()')
  run(`elemCapableKeys = new Set(${JSON.stringify(capable)})`)
  run('renderForm()')
  return run('el.form')
}

check('引用层：元素名只在字段里出现一次，换绑下拉默认收起', () => {
  const form = primeRefForm()
  assert(!form.querySelector('.refPanel'), '顶部那份重复的引用面板还在')
  const row = form.querySelector('.refBoundRow')
  assert(row, '字段里没有引用行')
  const names = Array.from(form.querySelectorAll('.refBoundName'), (n) => n.textContent)
  assert(names.length === 1 && names[0] === '元素A', `元素名出现次数不对：${JSON.stringify(names)}`)
  assert(row.querySelector('.refSwapBtn'), '更换入口丢了')
  assert(row.querySelector('.refUnbind'), '就地解除入口丢了')
  const pick = form.querySelector('.elemRefPick')
  assert(pick && pick.hidden === true, '换绑下拉默认该收起，不要再摆一条窄条')
  const desc = form.querySelector('.desc')
  assert(desc && !desc.textContent.includes('元素A'), `说明里又重复了元素名：${desc?.textContent}`)
})

check('引用层：就地解除算脏，撤销解除回到干净态', () => {
  const form = primeRefForm()
  form.querySelector('.refUnbind').dispatch('click')
  assert(run('pendingUnbinds.has("msg")') === true, '点解除没记下来')
  assert(run('el.save.disabled') === false, '解除后保存按钮还是灰的')
  // shim 的选择器只认单个类，别写 `.refPending .refUnbind`（会漏掉、判据假红）
  const undos = Array.from(run('el.form').querySelectorAll('.refUnbind')).filter((n) => n.textContent === '撤销解除')
  assert(undos.length === 1, '没有就地撤销入口（误点就得重开节点）')
  undos[0].dispatch('click')
  assert(run('pendingUnbinds.size') === 0, '撤销解除没清掉标记')
  assert(run('el.save.disabled') === true, '撤销后还留着假脏')
})

checkAsync('引用层：点更换展开下拉，选新元素写回 refs 并算脏', async () => {
  const form = primeRefForm()
  const pick = form.querySelector('.elemRefPick')
  form.querySelector('.refSwapBtn').dispatch('click')
  assert(pick.hidden === false, '点更换没展开下拉')
  await new Promise((resolve) => setImmediate(resolve))
  assert(pick.children.some((o) => o.value === '元素B'), '候选没回填')
  pick.value = '元素B'
  pick.dispatch('change')
  await new Promise((resolve) => setImmediate(resolve))
  assert(run('nodeRefs["msg"]') === '元素B', `换绑没写回：${run('nodeRefs["msg"]')}`)
  assert(run('el.save.disabled') === false, '换绑后保存按钮还是灰的（点了等于白点）')
})

check('引用层：找不到字段的旧引用只在兜底区出现，且能解除', () => {
  const form = primeRefForm({ refs: { legacyKey: '旧元素' }, capable: [] })
  assert(form.querySelector('.refOrphanPanel'), '孤立引用没有兜底区（元素会一直被当成仍在用）')
  const unbind = form.querySelector('.refOrphanPanel')?.querySelector('.refUnbind')
  assert(unbind, '兜底区没有解除入口')
  unbind.dispatch('click')
  assert(run('pendingUnbinds.has("legacyKey")') === true, '兜底区解除没记下来')
  assert(run('el.save.disabled') === false, '兜底区解除不算脏')
})

// ---------- 7. 浮层（M109：右栏拆成非模态浮层） ----------
// 判据分两层：纯函数（clamp 关系）与行为（开合/标题/落位/关窗时机）。
// 位置断言里的 1160 / 768 来自 shim 固定的 rect(100x20)，测的是「算出来的关系」，
// 不是真实像素——真实宽度由 CSS 给，测试不该硬编码 460。
// ★ 这条必须走 selectCard：直接调 openNodeFloat 只能证明「函数本身会开」，
//   证明不了「点卡片真的会调到它」——注入掉 selectCard 里那行调用，判据照样绿。
//   M109 第一版就是这么写的，负向验证当场把它打回原形。
checkAsync('浮层：默认关闭且单击不弹，双击指令卡片才打开（真实卡片 dblclick + selectCard）', async () => {
  run('closeNodeFloat()')
  assert(run('el.float.hidden') === true, '浮层默认应隐藏')

  run('cards = [{ id: "log1", kind: "action", command: "data.log", label: "记录日志", no: 1, depth: 0 }]')
  run('renderCards()')
  const cardEl = run('el.cards.children.find((n) => n.dataset && n.dataset.nodeId === "log1")')
  assert(cardEl, '没有渲染出指令卡片')

  // 单击只选中，不弹出编辑框
  cardEl.dispatch('click')
  assert(run('el.float.hidden') === true, '单击卡片不应该默认弹出编辑框')

  // 双击才展示编辑框，并**贴着这张卡片**落位（不是固定右上角）。
  // rect 要打在 El 原型上：selectCard 会 renderCards() 重建卡片节点，预先挂在
  // cardEl 实例上的 getBoundingClientRect 会被新实例顶掉（判据当场退化成默认 rect）。
  const cardRect = { left: 400, right: 900, top: 120, bottom: 158, width: 500, height: 38 }
  const baseRect = El.prototype.getBoundingClientRect
  El.prototype.getBoundingClientRect = function () {
    return this.dataset && this.dataset.nodeId === 'log1' ? cardRect : baseRect.call(this)
  }
  try {
    cardEl.dispatch('dblclick')
    assert(run('el.float.hidden') === false, '双击指令卡片后浮层没打开')
    assert(run('el.floatTitle.textContent') === '记录日志', `标题没跟随节点：${run('el.floatTitle.textContent')}`)
    // 关系断言，不写死绝对像素：浮层右缘与卡片右缘留 12px 对齐、顶部与卡片齐平。
    // 退回「固定右上角」时 left 会变成 1160（与卡片无任何关系），这两条立刻报红。
    const spotLeft = parseFloat(run('el.float.style.left'))
    const spotTop = parseFloat(run('el.float.style.top'))
    const floatW = run('el.float.getBoundingClientRect().width')
    assert(
      Math.abs(spotLeft + floatW - (cardRect.right - 12)) <= 1,
      `浮层没跟卡片右缘对齐：left=${spotLeft} width=${floatW}`,
    )
    assert(Math.abs(spotTop - cardRect.top) <= 1, `浮层没跟卡片顶对齐：${spotTop}`)
  } finally {
    El.prototype.getBoundingClientRect = baseRect
  }
})

checkAsync('浮层：已展开时切换节点只换标题，不把用户拖到的位置弹回去', async () => {
  run('openNodeFloat({ id: "a", label: "甲" })')
  run('setFloatPos(200, 240)')
  await run('selectCard({ id: "b", kind: "action", label: "乙" })')
  assert(
    run('el.float.style.left') === '200px' && run('el.float.style.top') === '240px',
    `换了个节点就把浮层挪走了（${run('el.float.style.left')},${run('el.float.style.top')}）——连续核对要反复拽`,
  )
  assert(run('el.floatTitle.textContent') === '乙', '换了节点，标题还是上一个')
})

checkAsync('编辑窗是模态的：打开时黑色遮罩罩住其它区域', async () => {
  // 2026-12-08 用户反馈：编辑指令属性时点别的指令会反复弹「未保存」提示。
  // 改成编辑期间其它区域不可点，而不是靠每次弹窗问一遍。
  run('openNodeFloat({ id: "a", label: "甲" })')
  assert(run('el.float.hidden') === false, '浮层没打开')
  assert(run('el.floatMask.hidden') === false, '打开编辑窗没有罩住其它区域')
  const html = fs.readFileSync(HTML, 'utf8')
  const css = fs.readFileSync(CSS, 'utf8')
  assert(html.includes('id="floatMask"'), 'editor.html 里没有遮罩元素（光有 JS 开关等于没装）')

  // 遮罩必须铺满全屏、且压在浮层**之下**：盖错层级就连保存按钮都点不到了
  const maskCss = /\.floatMask\s*\{([^}]*)\}/.exec(css)
  const floatCss = /\.nodeFloat\s*\{([^}]*)\}/.exec(css)
  assert(maskCss && /inset:\s*0/.test(maskCss[1]), '遮罩没铺满全屏（还有区域点得到）')
  assert(/background:\s*rgba\(/.test(maskCss[1]), '遮罩不是半透明黑色层')
  const maskZ = Number(/z-index:\s*(\d+)/.exec(maskCss[1])[1])
  const floatZ = Number(/z-index:\s*(\d+)/.exec(floatCss[1])[1])
  assert(maskZ < floatZ, `遮罩(${maskZ})盖在浮层(${floatZ})之上：保存/关闭按钮会被它挡住`)
})

check('编辑窗关闭就收遮罩（开着不关画布就点不动）', () => {
  // 与「打开」那条分开：合在一条里时，开头那句 closeNodeFloat() 会先把后面的断言
  // 顶掉，负向注入就说不清是哪一条报的（实测踩到）。
  run('el.floatMask.hidden = false')
  run('closeNodeFloat()')
  assert(run('el.floatMask.hidden') === true, '关掉编辑窗后遮罩还留着（画布再也点不动）')
})

checkAsync('打开流程：没人动过才预选第一张可编辑卡片', async () => {
  run('closeNodeFloat()')
  run('selected = null')
  await run('openFlow("workflows/probe/workflow.json")')
  assert(run('selected && selected.id') === 'a', `打开后没预选第一条：${run('selected && selected.id')}`)
  assert(run('el.float.hidden') === true, '预选不该顺手弹出编辑窗')
})

checkAsync('打开流程：自动预选不抢走用户已打开的编辑窗', async () => {
  // 2026-12-09 真机反馈：打开流程约 1s 后跳到第一条指令，连正在看的编辑窗也被切走。
  // 时序根因：openFlow 末尾的预选排在 await refreshElements() 之后，那段 RPC 期间
  // 用户已经能点别的指令。这里就模拟这个交错——openFlow 挂起时用户选中了乙。
  run('closeNodeFloat()')
  run('selected = null')
  // 把「刷新元素清单」按住：openFlow 已经重置完状态、正等这笔 RPC —— 这才是真机上
  // 用户能插进来点别的指令的时间窗（若不等它就点，测到的是 openFlow 响应未回的阶段）。
  let release = null
  shim.holdElements = new Promise((res) => { release = () => res({ ok: true, elements: [] }) })
  try {
    const pending = run('openFlow("workflows/probe/workflow.json")')
    await tick()
    await run('selectCard({ id: "b", kind: "action", label: "乙" }, { openFloat: true })')
    release()
    await pending
  } finally {
    shim.holdElements = null
  }
  assert(run('selected && selected.id') === 'b', `自动预选把用户选中的指令挤掉了：${run('selected && selected.id')}`)
  assert(run('el.floatTitle.textContent') === '乙', `编辑窗被切到第一条指令：${run('el.floatTitle.textContent')}`)
})

checkAsync('删除确认：气泡贴着删除按钮，取消不发删除，确认才发', async () => {
  // 原来是 window.confirm：系统对话框落在窗口正中，离刚点的「×」很远。
  run('closeNodeFloat()')
  run('currentPath = "workflows/probe/workflow.json"')
  run('cards = [{ id: "log1", kind: "action", command: "data.log", label: "记录日志", no: 1, depth: 0 }]')
  run('renderCards()')
  calls.length = 0
  const del = run('el.cards.children.find((n) => n.dataset && n.dataset.nodeId === "log1").querySelector(".del")')
  assert(del, '卡片上没有删除按钮')
  // 给一个贴近真机的按钮位置，验证气泡的锚定算式（替身默认 rect.right=0，锚不到右缘）
  del.getBoundingClientRect = () => ({ left: 600, right: 624, top: 200, bottom: 224, width: 24, height: 24 })

  del.dispatch('click')
  await tick()
  let pop = run('el.cards.querySelector(".confirmPop")')
  assert(pop, '点删除没弹确认气泡（退回系统 confirm 了？）')
  assert(pop.style.left === '360px', `气泡右缘没对齐删除按钮：left=${pop.style.left}`)
  assert(pop.style.top === '230px', `气泡没贴在按钮下方：top=${pop.style.top}`)
  assert(calls.filter((c) => c.name === 'rpa.deleteNode').length === 0, '还没确认就发了删除')

  pop.querySelector('.confirmPopCancel').dispatch('click')
  await tick()
  assert(!run('el.cards.querySelector(".confirmPop")'), '点取消后气泡还在')
  assert(calls.filter((c) => c.name === 'rpa.deleteNode').length === 0, '点了取消仍然发了删除')

  // 再点一次并确认，这次必须真的发删除
  deleteResponse = {
    ok: true, flow: { cards: [] }, removed: { id: 'log1', ids: ['log1'] }, bytes: [10, 8], ms: 1,
  }
  del.dispatch('click')
  await tick()
  pop = run('el.cards.querySelector(".confirmPop")')
  assert(pop, '第二次点删除没弹气泡')
  pop.querySelector('.confirmPopOk').dispatch('click')
  await tick()
  const sent = calls.filter((c) => c.name === 'rpa.deleteNode')
  assert(sent.length === 1 && sent[0].args.node_id === 'log1', `确认后删除请求不对：${JSON.stringify(sent)}`)
  assert(!run('el.cards.querySelector(".confirmPop")'), '确认后气泡没关')
  deleteResponse = null
})

check('浮层：拖到视口外会被夹回来（fixed 元素拖出去就再也抓不到）', () => {
  const b = run('floatBounds(1280, 800, 460, 600)')
  assert(b.maxLeft === 808 && b.maxTop === 188, `边界算错：${JSON.stringify(b)}`)

  run('setFloatPos(-9999, 9999)')
  assert(run('el.float.style.left') === '12px', `左边界没夹住：${run('el.float.style.left')}`)
  assert(run('el.float.style.top') === '768px', `下边界没夹住：${run('el.float.style.top')}`)

  run('setFloatPos(99999, -9999)')
  assert(run('el.float.style.left') === '1168px', `右边界没夹住：${run('el.float.style.left')}`)
  assert(run('el.float.style.top') === '12px', `上边界没夹住：${run('el.float.style.top')}`)

  // 窗口比浮层还窄：max < min，必须让 min 赢，否则左上角被推出去、整个框不可见
  const tiny = run('floatBounds(300, 100, 460, 600)')
  assert(tiny.maxLeft === 12 && tiny.maxTop === 12, `窄窗口下边界反了：${JSON.stringify(tiny)}`)
})

// M115：最大化里把浮层拖到最右，还原窗口后必须自己夹回视口内。
// 不夹的后果是「整块留在新视口右侧之外」——fixed 元素不会跟着视口缩放，用户抓不回来。
// 期望值同上一组：shim 的 rect 固定 100×20，所以是 视口宽−100−12 / 视口高−20−12。
check('浮层：最大化时拖到最右，还原窗口后自动夹回视口内', () => {
  // ① 本来就夹得住的，resize 不许顺手挪位置（连续核对几个节点时位置要稳）
  run('window.innerWidth = 1280; window.innerHeight = 800')
  run('openNodeFloat({ id: "log1", label: "记录日志" })')
  run('setFloatPos(200, 240)')
  for (const fn of winHandlers.resize || []) fn({ type: 'resize' })
  assert(
    run('el.float.style.left') === '200px' && run('el.float.style.top') === '240px',
    `视口没变小也把浮层挪了：${run('el.float.style.left')},${run('el.float.style.top')}`,
  )

  // ② 最大化（1920×1080）时拖到最右下
  run('window.innerWidth = 1920; window.innerHeight = 1080')
  run('setFloatPos(99999, 99999)')
  assert(run('el.float.style.left') === '1808px', `最大化时没贴到最右：${run('el.float.style.left')}`)
  assert(run('el.float.style.top') === '1048px', `最大化时没贴到最下：${run('el.float.style.top')}`)

  // ③ 还原成 1280×800：不重新夹的话 left/top 还是 1808/1048，整块落在视口外
  run('window.innerWidth = 1280; window.innerHeight = 800')
  for (const fn of winHandlers.resize || []) fn({ type: 'resize' })
  assert(
    run('el.float.style.left') === '1168px',
    `还原后仍在视口外：left=${run('el.float.style.left')}（应 1280−100−12）`,
  )
  assert(
    run('el.float.style.top') === '768px',
    `还原后仍在视口外：top=${run('el.float.style.top')}（应 800−20−12）`,
  )

  // ④ 最小化时个别宿主会报 0×0：这种退化视口不能拿来算边界，否则浮层被甩到左上角，
  //    还原后「夹得住」就再也回不到原处了。
  run('window.innerWidth = 0; window.innerHeight = 0')
  for (const fn of winHandlers.resize || []) fn({ type: 'resize' })
  assert(
    run('el.float.style.left') === '1168px' && run('el.float.style.top') === '768px',
    `0×0 视口把浮层甩到左上角了：${run('el.float.style.left')},${run('el.float.style.top')}`,
  )
  run('window.innerWidth = 1280; window.innerHeight = 800')

  // ⑤ 关着的时候更不该被 resize 摆位置：下次打开要按当时的视口重新贴右上。
  //    视口要真能挤动它（240×200 ⇒ 上限 128/168），否则「没挪」不能证明守卫生效。
  run('closeNodeFloat()')
  run('window.innerWidth = 240; window.innerHeight = 200')
  for (const fn of winHandlers.resize || []) fn({ type: 'resize' })
  assert(
    run('el.float.style.left') === '1168px' && run('el.float.style.top') === '768px',
    `浮层关着也被 resize 摆了位置：${run('el.float.style.left')},${run('el.float.style.top')}`,
  )
  run('window.innerWidth = 1280; window.innerHeight = 800')
})

checkAsync('浮层：保存成功关窗，保存失败必须留着', async () => {
  primeForm(FIELD)
  run('openNodeFloat({ id: "log1", label: "记录日志" })')
  saveResponse = { ok: false, code: 'INVALID_VALUE', error: '取值不合法' }
  await run('saveParams()')
  assert(
    run('el.float.hidden') !== true,
    '保存失败了却把窗口关掉——用户既看不到报错，也不知道该改哪一格',
  )

  primeForm(FIELD)
  run('openNodeFloat({ id: "log1", label: "记录日志" })')
  saveResponse = {
    ok: true,
    saved: true,
    changed: true,
    bytes: [10, 20],
    sha: 'abcdef123456',
    added: [],
    removed: [],
    modesCleared: [],
    aliasesAdded: [],
    aliasesRemoved: [],
    renamed: {},
    refs: [],
    pySkipped: [],
    compile: { ok: true },
    flow: { cards: [] },
  }
  await run('saveParams()')
  assert(run('el.float.hidden') === true, '保存成功后没关窗（用户还得自己点 ×）')
})

checkAsync('浮层：删掉正在看的节点会一并关窗', async () => {
  primeForm(FIELD)
  run('cards = [{ id: "log1", kind: "action", label: "记录日志" }]')
  run('openNodeFloat({ id: "log1", label: "记录日志" })')
  deleteResponse = {
    ok: true,
    bytes: [10, 5],
    ms: 3,
    removed: { id: 'log1', ids: ['log1'] },
    flow: { cards: [] },
    compile: { ok: true },
  }
  const pending = run('removeCard({ id: "log1" })')
  await tick()
  // 删除要先在气泡里确认：这里点「删除」按钮走完真实确认路径
  const okBtn = run('el.cards.querySelector(".confirmPopOk")')
  assert(okBtn, '删除前没有弹确认气泡')
  okBtn.dispatch('click')
  await pending
  assert(
    run('el.float.hidden') === true,
    '节点已删、浮层还挂着旧参数：下一次「保存」就是 NODE_NOT_FOUND',
  )
  assert(run('el.floatMask.hidden') === true, '删掉正在看的节点后遮罩还留着，画布点不动')
})

// ---------- 8. 结构层（浮层是 CSS/DOM 定的，行为判据看不见） ----------
// 前面 7 条都跑在 shim 里：shim 的 `querySelector('#nodeFloat')` 会**凭空造一个节点**，
// 所以「浮层到底在不在 HTML 里」它证明不了 —— 把 `#nodeFloat` 整段删掉，行为判据照样绿。
// 这一层只看源码结构，钉住「右栏已退役 / 参数区确实挂在浮层里 / 浮层是 fixed」。
check('结构层：右栏已退役，参数区挂在浮层里（不是 body 直属）', () => {
  const html = fs.readFileSync(HTML, 'utf8')
  assert(!/id="right"/.test(html), 'id="right" 又回来了：右栏与浮层两套入口会互相打架')
  assert(!/<aside[^>]*id="right"/.test(html), '右栏 aside 还在')

  const at = html.indexOf('id="nodeFloat"')
  assert(at > -1, 'editor.html 里没有 #nodeFloat')
  const close = html.indexOf('</section>', at)
  assert(close > at, '#nodeFloat 没有收尾的 </section>')
  const block = html.slice(at, close)
  for (const id of ['paramForm', 'saveBtn', 'revertBtn', 'detail', 'compileOut', 'nodeFloatClose']) {
    assert(block.includes(`id="${id}"`), `浮层里缺 #${id}：搬漏了，界面就少一块`)
  }
})

check('结构层：删除确认不走系统 confirm，遮罩排在浮层之前', () => {
  // 系统 confirm 的位置由宿主说了算（窗口正中），这正是「确认框太别扭」的来源。
  const body = mainSrc.slice(mainSrc.indexOf('async function removeCard'), mainSrc.indexOf('function toggleBreakpoint'))
  assert(!body.includes('window.confirm'), '删除节点又退回 window.confirm：确认框会落在窗口正中')
  const html = fs.readFileSync(HTML, 'utf8')
  const maskAt = html.indexOf('id="floatMask"')
  const floatAt = html.indexOf('id="nodeFloat"')
  assert(maskAt > -1, 'editor.html 缺 #floatMask')
  assert(maskAt < floatAt, '遮罩必须排在浮层之前：同 z-index 层级下DOM顺序才不会打架')
})

check('结构层：浮层是 fixed 定位、比原右栏宽、带拖动手柄', () => {
  const css = fs.readFileSync(CSS, 'utf8')
  const block = /\.nodeFloat\s*\{([^}]*)\}/.exec(css)
  assert(block, 'style.css 里没有 .nodeFloat 主规则')
  const body = block[1]
  assert(/position:\s*fixed/.test(body), '浮层不是 fixed：会挤进 grid，把画布压窄')
  assert(/z-index:\s*30/.test(body), '浮层层级变了：要么盖住元素编辑弹窗，要么被画布吃掉')
  assert(/width:\s*min\(460px/.test(body), '浮层宽度不再是 460：宽一档正是拆右栏的理由')
  assert(
    /\.nodeFloatHead[\s\S]*?cursor:\s*grab/.test(css),
    '头部没有 grab 光标：用户不知道这块能拖',
  )
  assert(
    /\.nodeFloat\s*>\s*\.astBox\[open\]/.test(css),
    'AST 限高规则缺 [open]：会被更靠后的 .astBox[open]{flex:1} 覆盖，参数区被挤没',
  )
})

// ---------- 9. 变量入口：fx 与下拉**二选一** ----------
// 变量路径（`inputs.keyword` / `webpage1`）靠记记不住，手打 `${…}` 又多一层转义。
// 一个字段只给一个变量入口：声明了 x-fx / x-python 的走右上角 fx（能混排到光标），
// 其余能写字符串的挂一格下拉（整格 `${ref}`）。两个都挂时用户会问「有什么区别」——
// 它们落的本就是同一个值，所以这里同时钉「有 fx 就没有下拉」和「没有 fx 才有下拉」，
// 只钉一边的话，把下拉全删掉也能过。
function scopeRequests() {
  return calls.filter((c) => c.name === 'rpa.variableScopes')
}
function webpageRequests() {
  return calls.filter((c) => c.name === 'rpa.listWebpages')
}
const tick = () => new Promise((resolve) => setImmediate(resolve))

function pickVar(form, ref) {
  const pick = form.querySelector('.varPick')
  assert(pick, '没有「选变量」下拉')
  pick.value = ref
  pick.dispatch('change')
  return pick
}

checkAsync('入口层：声明 fx / Py 的字段只留 fx，不再挂下拉（一个字段一个入口）', async () => {
  // 这条钉的是「合并」本身：两个入口落同一个值，并排放只会让人问「有什么区别」。
  const fxForm = primeForm(FIELD)
  await tick()
  assert(
    fxForm.querySelectorAll('.varPick').length === 0,
    '声明了 x-fx 的字段还挂着下拉：同一格两个等价入口',
  )
  assert(fxForm.querySelector('.exprBtn.fx'), 'fx 按钮也没了：该字段失去了变量入口')

  const pyForm = primeForm({ ...FIELD, fx: false, python: true })
  await tick()
  assert(pyForm.querySelectorAll('.varPick').length === 0, '声明了 x-python 的字段还挂着下拉')
})

checkAsync('入口层：非 fx 字符串参数有下拉，选项来自同一份清单；数字/枚举/引用态都没有', async () => {
  // ★ 夹具必须显式关掉 fx：否则 fx 门先把它拦掉，下面的类型判断一条都测不到（假绿）。
  const plain = { ...FIELD, fx: false, python: false }
  const form = primeForm(plain)
  await tick()
  const picks = form.querySelectorAll('.varPick')
  assert(picks.length === 1, `非 fx 的字符串参数应有且只有一个下拉，实得 ${picks.length}`)
  // 两条都要查：`dataset.x` 与 `setAttribute('data-x')` 在替身里是两份存储，
  // 只查一种时另一种写法会静默通过（负向验证里就这么漏过一次）。
  assert(
    picks[0].dataset.key === undefined && picks[0].getAttribute('data-key') === undefined,
    '下拉不许带 data-key（会被当参数值提交）',
  )
  const labels = Array.from(picks[0].children).map((o) => o.textContent)
  assert(labels.length === 4, `占位 + 3 个变量应为 4 项，实得 ${JSON.stringify(labels)}`)
  assert(labels[1] === 'who · 流程输入', `选项没带来源：${JSON.stringify(labels)}`)
  assert(scopeRequests().length === 1, `一个字段只该拉一次清单，实得 ${scopeRequests().length}`)

  const enumForm = primeForm({ ...plain, enum: [{ value: 'a', label: 'A' }] })
  await tick()
  assert(enumForm.querySelectorAll('.varPick').length === 0, '枚举参数不该挂变量下拉')

  const numForm = primeForm({ ...plain, type: 'integer', value: '5', valueText: '5' })
  await tick()
  assert(
    numForm.querySelectorAll('.varPick').length === 0,
    '数字参数不该挂变量下拉（写进 ${ref} 会被当字符串，选完必红）',
  )

  const jsonForm = primeForm({ ...plain, type: 'array', value: '[]', valueText: '[]' })
  await tick()
  assert(
    jsonForm.querySelectorAll('.varPick').length === 0,
    '数组/JSON 参数在普通模式下不该挂变量下拉（塞引用就是坏 JSON）',
  )

  const refForm = primeRefForm()
  await tick()
  assert(refForm.querySelectorAll('.varPick').length === 0, '元素引用态不该挂变量下拉')
})

checkAsync('下拉层：空字段选变量写整串 {{ref}}，且不写 exprModes', async () => {
  const form = primeForm({ ...FIELD, fx: false, python: false, value: '', valueText: '', set: false })
  await tick()
  const pick = pickVar(form, 'inputs.who')
  const control = form.querySelector('[data-key="msg"]')
  assert(control.value === '{{inputs.who}}', `空字段应写整串引用：${control.value}`)
  assert(!run('exprModes["msg"]'), '只装一条引用却写了模式（下次打开面板没人解释得清）')
  assert(pick.value === '', '选完没回到占位项：下次选同一个变量会不触发 change')
  assert(run('exprSlots["msg"].text') === '{{inputs.who}}', '槽没同步：切到 Py 再切回来会丢')

  pickVar(form, 'alpha')
  assert(control.value === '{{alpha}}', `二次选择应整格替换而不是叠加：${control.value}`)
})

// 曾经有两条用例钉「下拉在有文本时借 fx 插到光标」「Py 模式下插裸名」。
// 那两个场景现在不存在了：有 fx / Py 声明的字段根本不挂下拉（见上面的入口层用例），
// 混排插入只剩 fx 菜单一条路，由 4xx 段「点 fx 菜单项插到光标」的用例覆盖。

checkAsync('下拉层：结构表单选变量写 {{ref}} 且不写 exprModes', async () => {
  primeForm({
    ...FIELD,
    fx: false,
    python: false,
    key: 'items',
    label: '遍历对象',
    type: 'json',
    value: '[]',
    valueText: '',
    set: false,
  })
  // panelMode 决定下拉给不给（JSON 参数在 param 模式下不给）：必须**先**切模式再渲染。
  run('panelMode = "struct"')
  run('renderForm()')
  await tick()
  const form = run('el.form')
  pickVar(form, 'alpha')
  const control = form.querySelector('[data-key="items"]')
  assert(control.value === '{{alpha}}', `结构表单应写整串引用：${control.value}`)
  assert(!run('exprModes["items"]'), '结构表单不该写 exprModes')
})

checkAsync('下拉层：不声明 fx 的字段被整格替换时会明说，不静默吞掉已打的内容', async () => {
  const form = primeForm({ ...FIELD, fx: false, python: false, value: '已有文本', valueText: '已有文本' })
  await tick()
  pickVar(form, 'alpha')
  const control = form.querySelector('[data-key="msg"]')
  assert(control.value === '{{alpha}}', `应整格替换：${control.value}`)
  assert(
    /不支持与文本混排/.test(run('el.status.textContent')),
    `替换没有提示：${run('el.status.textContent')}`,
  )
})

checkAsync('入口层：select 固定选项不混对象变量，不开 fx/Py', async () => {
  const form = primeForm({
    ...FIELD, fx: false, python: false, type: 'string', multiline: false,
    enum: [{ value: 'msedge', label: 'Edge' }], variableOptions: true,
    value: 'msedge', valueText: 'msedge', set: true,
  })
  await new Promise((resolve) => setImmediate(resolve))
  const select = form.querySelector('[data-key="msg"]')
  assert(!Array.from(select.children).some((node) => node.tagName === 'OPTGROUP'), '变量类型未声明，不该盲加变量组')
  assert(!form.querySelector('.exprBar'), 'select 不该多一个 fx/Py 按钮组')
})

check('下拉层：枚举只列真实选项并选中默认值，初始不算未保存', () => {
  const form = primeForm({
    ...FIELD,
    key: 'button', label: '鼠标按键', fx: false, python: false,
    value: '', valueText: '', set: false,
    hasDefault: true, default: 'left',
    enum: [{ value: 'left', label: '左键' }, { value: 'right', label: '右键' }],
  })
  run('resetRefs({}); resetExprState({}); nodeComment = ""; savedComment = ""')
  const select = form.querySelector('[data-key="button"]')
  const labels = Array.from(select.children, (option) => option.textContent)
  assert(JSON.stringify(labels) === JSON.stringify(['左键', '右键']), `选项有重复占位：${labels}`)
  assert(select.value === 'left', `没有选中真实默认值：${select.value}`)
  assert(
    run('isDirty()') === false,
    `只是展示默认值就被误判成未保存：live=${run('currentValues().button')} initial=${run('initialControlText(fields[0])')}`,
  )
  select.value = 'right'
  select.dispatch('change')
  assert(run('isDirty()') === true, '改成右键后没有判成未保存')

  const noDefault = primeForm({
    ...FIELD,
    key: 'button', fx: false, python: false,
    value: '', valueText: '', set: false, hasDefault: false, default: null,
    enum: [{ value: 'left', label: '左键' }, { value: 'right', label: '右键' }],
  })
  assert(noDefault.querySelector('[data-key="button"]').value === 'left', '无默认值时没选第一项')
})

check('下拉层：布尔只列是/否并选中真实默认值', () => {
  const form = primeForm({
    ...FIELD,
    key: 'headless', label: '无头模式', type: 'boolean', fx: false, python: false,
    value: '', valueText: '', set: false, hasDefault: true, default: false,
  })
  run('resetRefs({}); resetExprState({}); nodeComment = ""; savedComment = ""')
  const select = form.querySelector('[data-key="headless"]')
  const values = Array.from(select.children, (option) => option.value)
  assert(JSON.stringify(values) === JSON.stringify(['true', 'false']), `布尔含空占位：${values}`)
  assert(select.value === 'false', `布尔默认值没有选中：${select.value}`)
  assert(
    run('isDirty()') === false,
    `布尔默认值被误判成未保存：live=${run('currentValues().headless')} initial=${run('initialControlText(fields[0])')}`,
  )
})

checkAsync('变量树：数字字段保留普通变量，非数字项置灰并右标类型', async () => {
  const form = primeForm({
    ...FIELD, type: 'integer', value: '', valueText: '', set: false,
    python: true, fx: true,
  })
  form.querySelector('.exprBtn.fx').dispatch('click')
  await tick()
  const menu = form.querySelector('.scopeMenu')
  const items = menu.querySelectorAll('.scopeItem')
  const root = Array.from(items).filter((item) => !item.classList.contains('scopeMethod'))
  assert(root.length === 3, `普通变量被错误隐藏：${root.length}`)
  const labels = Array.from(root, (item) => item.querySelector('.scopeType').textContent)
  assert(labels.every((label) => label), '变量树没有类型标签')
  const stringItem = root.find((item) => item.querySelector('.scopeType').textContent === 'string')
  assert(stringItem.classList.contains('scopeDisabled'), 'string 在数字字段里没置灰')
  stringItem.dispatch('click')
  assert(form.querySelector('[data-key="msg"]').value === '', '置灰变量仍被插入')
  // 平铺：方法行本来就在菜单里，不再有展开按钮（数字字段仍能直接点它的 number 方法）
  assert(!stringItem.querySelector('.scopeExpand'), '还留着展开按钮（方法应平铺）')
  const methodRows = Array.from(menu.querySelectorAll('.scopeMethod'))
  assert(
    methodRows.some((row) => (row.title || '').includes('alpha.len()')),
    '字符串变量没有平铺出 len 方法行',
  )
  const lenRow = methodRows.find((row) => (row.title || '').includes('alpha.len()'))
  assert(
    !methodRows.some((row) => /alpha\.get_(url|title)/.test(row.title || '')),
    '字符串变量挂上了网页对象的方法（编译能过，运行期把会话 ID 当 URL）',
  )
  assert(lenRow.querySelector('.scopeType').textContent === 'number', 'len 的返回类型不是 number')
  lenRow.dispatch('click')
  // 置灰只挡「把整串文本塞进数字参数」，不挡它派生出的 number 方法（数字字段唯一的数字入口）
  const inserted = form.querySelector('[data-key="msg"]').value
  assert(inserted === '{{alpha.len()}}', `数字方法没插进去：${inserted}`)
  run('closeScopeMenu()')
})

checkAsync('入口层：有 fx 的字段渲染时不预拉清单，点 fx 只拉一次', async () => {
  const form = primeForm({ ...FIELD, value: '', valueText: '' })
  await tick()
  // 没有下拉就不该在渲染期为它拉清单——否则「渲染慢」与「有没有下拉」两件事会被掩盖。
  assert(scopeRequests().length === 0, `有 fx 的字段不该预拉清单，实得 ${scopeRequests().length}`)
  form.querySelector('.exprBtn.fx').dispatch('click')
  await tick()
  assert(scopeRequests().length === 1, `点 fx 该拉一次清单，实得 ${scopeRequests().length}`)
  // 替身只支持单类/复合类选择器，后代选择器写不得（写了会静默零命中）。
  const menu = form.querySelector('.scopeMenu')
  assert(menu, '点 fx 没弹菜单')
  const titles = Array.from(menu.querySelectorAll('.scopeItem'), (item) => item.title)
  for (const ref of ['inputs.who', 'alpha', 'webpage', 'webpage.get_url()', 'alpha.len()']) {
    assert(titles.some((title) => title.includes(ref)), `菜单缺 ${ref}`)
  }
  run('closeScopeMenu()')
})

checkAsync('提交层：下拉不进全量提交（键集合与参数一一对应）', async () => {
  const form = primeForm({ ...FIELD, fx: false, python: false, value: '', valueText: '', set: false })
  await tick()
  pickVar(form, 'alpha')
  const values = run('currentValues()')
  assert(Object.keys(values).join(',') === 'msg', `提交键集合不对：${Object.keys(values)}`)
  assert(values.msg === '{{alpha}}', `提交值不对：${values.msg}`)
})

checkAsync('联动层：参数被置灰时下拉一起禁用，条件满足后恢复', async () => {
  const controller = {
    ...FIELD,
    key: 'mode',
    label: '输入方式',
    value: 'fill',
    valueText: 'fill',
    fx: false,
    python: false,
    enum: [
      { value: 'fill', label: '直接填写' },
      { value: 'type', label: '逐字模拟' },
    ],
  }
  const dependent = {
    ...FIELD,
    key: 'msg2',
    label: '内容',
    type: 'string',
    fx: false,
    python: false,
    depends: [{ key: 'mode', value: 'type' }],
  }
  primeForm(controller)
  run(`fields = ${JSON.stringify([controller, dependent])}`)
  run('renderForm()')
  await tick()
  const form = run('el.form')
  const pick = form.querySelector('.varPick')
  assert(pick, '依赖字段没有变量下拉')
  assert(pick.disabled === true, '条件不满足时下拉仍可点（点进去也落不进值）')
  const ctrl = form.querySelector('[data-key="mode"]')
  ctrl.value = 'type'
  ctrl.dispatch('change')
  assert(pick.disabled === false, '条件满足后下拉没恢复')
})

// ---------- 10. 网页对象下拉（sessionId） ----------
// 影刀口径：网页对象只能选、不能手打（官方文档「填写输入框(web)」原文「选择一个之前
// 通过【打开网页】或【获取已打开的网页对象】指令创建的网页对象」）。四条用例各对应一个
// 真实故障：少空选项 ⇒ 单 tab 流程被迫写死对象；不补「不在清单内」⇒ 打开面板看似为空、
// 一保存就抹掉原值；请求不带 node_id ⇒ 后端退化成「全流程的网页对象」而不是「这一步之前可见的」；
// 挂上 fx ⇒ 又变回两个入口。
const WEBPAGE_FIELD = {
  ...FIELD,
  key: 'sessionId',
  label: '网页对象',
  fx: false,
  python: false,
  enumSource: 'webpages',
  value: '{{webpage}}',
  valueText: '{{webpage}}',
  set: true,
  required: false,
  description: '目标网页会话（留空默认作用于当前激活网页）',
}

checkAsync('网页对象：sessionId 渲染成下拉，选项值用整串引用且带来源', async () => {
  webpageResponse = {
    ok: true,
    nodeId: 'log1',
    webpages: [
      { ref: 'webpage', nodeId: 'openHome', label: 'webpage（openHome）' },
      { ref: 'webpage2', nodeId: 'open2', label: 'webpage2（open2）' },
    ],
    total: 2,
  }
  const form = primeForm(WEBPAGE_FIELD)
  await tick()
  const control = form.querySelector('[data-key="sessionId"]')
  assert(control, '网页对象字段没渲染控件')
  assert(control.tagName === 'SELECT', `网页对象该是下拉，实得 ${control.tagName}`)
  const opts = Array.from(control.children).map((o) => [o.value, o.textContent])
  assert(opts.length === 3, `空选项 + 2 个对象应为 3 项，实得 ${JSON.stringify(opts)}`)
  assert(opts[0][0] === '', `第一项应是空值（当前网页），实得 ${JSON.stringify(opts[0])}`)
  assert(opts[0][1].includes('当前网页'), `空选项文案不对：${opts[0][1]}`)
  // 存盘格式：sessionId 是普通字符串参数，值是整串 `{{ref}}`，不是裸名
  assert(opts[1][0] === '{{webpage}}', `选项值应是整串引用，实得 ${opts[1][0]}`)
  assert(opts[1][1] === 'webpage（openHome）', `选项没带来源：${opts[1][1]}`)
  assert(control.value === '{{webpage}}', `没回显当前值：${control.value}`)
  // 入口唯一：不能同时给 fx 或「变量▾」
  assert(!form.querySelector('.exprBtn.fx'), '网页对象字段不该有 fx 按钮（下拉才是入口）')
  assert(form.querySelectorAll('.varPick').length === 0, '网页对象字段不该再挂「变量▾」')
})

checkAsync('网页对象：清单按「本节点」取，不是全流程', async () => {
  webpageResponse = { ok: true, webpages: [{ ref: 'webpage', nodeId: 'openHome', label: 'webpage（openHome）' }] }
  primeForm(WEBPAGE_FIELD)
  await tick()
  const req = webpageRequests()
  assert(req.length === 1, `该拉一次网页对象清单，实得 ${req.length}`)
  assert(req[0].args && req[0].args.node_id === 'log1', `请求没带节点 id：${JSON.stringify(req[0].args)}`)
  assert(
    String((req[0].args || {}).path || '').includes('workflow.json'),
    `请求没带流程路径：${JSON.stringify(req[0].args)}`,
  )
  assert(scopeRequests().length === 0, '渲染网页对象下拉不该顺手拉变量清单')
})

checkAsync('网页对象：值不在清单里时补一条，不把原值显示成空', async () => {
  webpageResponse = { ok: true, webpages: [{ ref: 'webpage', nodeId: 'openHome', label: 'webpage（openHome）' }] }
  // 手写的裸名（旧流程里真实存在过）：直接 select.value = 会落空 ⇒ 看似没设、
  // 一保存就把「webpage」换成空串，而用户什么都没动。
  const form = primeForm({ ...WEBPAGE_FIELD, value: 'webpage', valueText: 'webpage' })
  await tick()
  const control = form.querySelector('[data-key="sessionId"]')
  const texts = Array.from(control.children).map((o) => o.textContent)
  assert(
    texts.some((t) => t.includes('不在清单内')),
    `没补「当前值」提示项：${JSON.stringify(texts)}`,
  )
  assert(control.value === 'webpage', `原值被抹掉了：${control.value}`)
})

checkAsync('网页对象：一个都没有时明说「先加打开网页」，不是空白下拉', async () => {
  webpageResponse = { ok: true, webpages: [] }
  const form = primeForm({ ...WEBPAGE_FIELD, value: '', valueText: '', set: false })
  await tick()
  const control = form.querySelector('[data-key="sessionId"]')
  const first = control.children[0].textContent
  assert(first.includes('没有可选对象'), `空清单的提示不对：${first}`)
  assert(control.value === '', `空清单时不该默认选中什么：${control.value}`)
})

/* ---- 引用胶囊：切分/序列化/渲染 -------------------------------------------
 * 编辑层（光标、退格删块、输入法）只能真机验——这里守的是「值不会丢、形状对」。
 */
check('胶囊切分：文本与引用分段，引用记 ref 不记原文', () => {
  const parts = run("splitRefs('x{{a}}y{{b}}z')")
  assert(parts.length === 5, `段数不对：${JSON.stringify(parts)}`)
  assert(parts[0].type === 'text' && parts[0].value === 'x', parts[0])
  assert(parts[1].type === 'ref' && parts[1].ref === 'a', parts[1])
  assert(parts[4].type === 'text' && parts[4].value === 'z', parts[4])
})

check('胶囊切分：未闭合的花括号不被当成引用，手打的 ${…} 也不算', () => {
  const broken = run("splitRefs('a{{b')")
  assert(broken.length === 1 && broken[0].type === 'text', JSON.stringify(broken))
  // ★ 手打的 `${x}` 必须是**一段纯文本**：它就是这条语法换掉 `${}` 的全部理由，
  //   拆成引用会让运行期去查一个不存在的变量。
  const dollar = run("splitRefs('a${b}c')")
  assert(dollar.length === 1 && dollar[0].type === 'text', JSON.stringify(dollar))
})

check('胶囊往返：splitRefs → joinRefs 逐字节复原', () => {
  const cases = [
    '',
    'plain',
    '{{a}}',
    'x{{a}}y{{b}}z',
    '{{a.b.c}}',
    '{{中文名}}',
    '前{{中文}}{{a.b}}后',
    'a{{b',
    '{{}}',
    '{{ inputs.x }}',
    '${a}',
    'div[title]',
  ]
  for (const text of cases) {
    const back = run(`joinRefs(splitRefs(${JSON.stringify(text)}))`)
    assert(back === text, `往返不一致：${JSON.stringify(text)} → ${JSON.stringify(back)}`)
  }
})

check('胶囊渲染：每个引用成一个 data-ref 块，文本仍可读', () => {
  const host = run("(() => { const h = document.createElement('div'); renderChipValue(h, '前{{a.b}}后'); return h })()")
  assert(host.children.length === 3, `节点数不对：${host.children.length}`)
  assert(host.children[0].nodeType === 3, '首段应是文本节点')
  const chip = host.children[1]
  assert(chip.classList.contains('varChip'), '中段应是胶囊')
  assert(chip.dataset.ref === 'a.b', `胶囊 ref 不对：${chip.dataset.ref}`)
  assert(chip.getAttribute('contenteditable') === 'false', '胶囊必须不可编辑')
  assert(chip.textContent === 'a.b', `胶囊显示文本不对：${chip.textContent}`)
})

check('胶囊渲染：手打的 ${…} 与 a[title] 不生成胶囊（只是文字）', () => {
  const host = run(
    "(() => { const h = document.createElement('div'); renderChipValue(h, '${a} 与 div[title]'); return h })()",
  )
  assert(host.children.length === 1, `不该拆出胶囊，节点数：${host.children.length}`)
  assert(host.children[0].nodeType === 3, '应只剩一个文本节点')
  assert(host.children[0].nodeValue === '${a} 与 div[title]', `文本被改了：${host.children[0].nodeValue}`)
})

check('胶囊序列化：渲染结果读回原文（含多引用、中文变量名与方法调用）', () => {
  const original = '前{{中文}}中{{a.b}}后{{webpage.get_url()}}'
  const text = run(
    `(() => { const h = document.createElement('div'); renderChipValue(h, ${JSON.stringify(original)}); return readChipValue(h) })()`,
  )
  assert(text === original, `读回不一致：${text}`)
})

check('胶囊序列化：多行字段的 <div> 与 <br> 都归一成换行', () => {
  // contenteditable 里回车派生 <div>（Chromium）或 <br>；两者都必须读成 \n，
  // 否则保存到 workflow.json 的字符串会丢换行。
  const text = run(
    `(() => {
      const h = document.createElement('div')
      h.append(
        document.createTextNode('第一行'),
        document.createElement('br'),
        document.createTextNode('第二行'),
        (() => { const d = document.createElement('div'); d.textContent = '第三行{{x}}'; return d })(),
      )
      return readChipValue(h)
    })()`,
  )
  assert(text === '第一行\n第二行\n第三行{{x}}', `多行序列化不对：${JSON.stringify(text)}`)
})

check('胶囊序列化：块级容器里的胶囊仍是 {{…}}，不退化成纯文本', () => {
  // 2026-12-08 真机回归：粘贴出来的胶囊落在 <div> 里（Chromium 粘贴/回车都会包块），
  // 失焦时按 `textContent` 读回只剩胶囊的显示字 ⇒ 引用被悄悄改成纯文本。
  const text = run(`(() => {
    const h = document.createElement('div')
    const d = document.createElement('div')
    d.append(document.createTextNode('前'), makeChip('webpage.get_url()'), document.createTextNode('后'))
    h.append(d)
    return readChipValue(h)
  })()`)
  assert(text === '前{{webpage.get_url()}}后', `块内胶囊丢了引用：${JSON.stringify(text)}`)
})

check('胶囊偏移：atom 表与序列化逐格对齐（文本/胶囊/换行/块）', () => {
  // `chipRangeFromOffsets` 靠这张表把字符偏移落回 DOM。只要它与 readChipValue 的
  // 口径有一格分歧，插入点就会整体漂一位（实测表现是插到行首/末尾）。
  const [text, atoms] = run(`(() => {
    const h = document.createElement('div')
    const d = document.createElement('div')
    d.append(document.createTextNode('行二'))
    h.append(document.createTextNode('ab'), makeChip('x.y'), document.createElement('br'), d)
    const atoms = chipAtoms(h.children, { len: 0, lastChar: '' }, [])
    return [readChipValue(h), atoms.map((a) => [a.kind, a.start, a.end])]
  })()`)
  assert(text === 'ab{{x.y}}\n行二', `序列化基准不对：${JSON.stringify(text)}`)
  const last = atoms[atoms.length - 1]
  assert(last[2] === text.length, `atom 表长度 ${last[2]} 与序列化长度 ${text.length} 不一致`)
  assert(atoms[1][0] === 'chip' && atoms[1][2] - atoms[1][1] === '{{x.y}}'.length, '胶囊在图里占的格数不是 {{ref}} 的长度')
})

check('胶囊偏移：字符偏移按 atom 表落回具体的 DOM 节点/位置', () => {
  // 这条真跑 `chipRangeFromOffsets`：替身平时没有 Range，这里临时给一个最小的。
  // 它守的是「点 fx 插入位置」——偏移算错 idx，插入点就整体漂。
  const saved = doc.createRange
  doc.createRange = () => new MiniRange()
  try {
    const [atChipStart, insideChip, inTail, atEnd, beforeLeadChip] = run(`(() => {
      const h = document.createElement('div')
      const head = document.createTextNode('ab')
      const chip = makeChip('x.y')
      const tail = document.createTextNode('cd')
      h.append(head, chip, tail)
      const pick = (off) => {
        const r = chipRangeFromOffsets(h, off, off)
        return [r.startContainer === head, r.startContainer === chip, r.startOffset,
                r.startContainer === h, r.startContainer === tail]
      }
      // 头一个子节点就是胶囊：偏移 0 必须落在它**之前**（before），不能落到之后
      const h2 = document.createElement('div')
      const chip2 = makeChip('lead')
      h2.append(chip2, document.createTextNode('zz'))
      const r0 = chipRangeFromOffsets(h2, 0, 0)
      return [pick(2), pick(5), pick(10), pick(11),
              [r0.startContainer === h2, r0.startOffset, r0.startContainer === chip2]]
    })()`)
    // 'ab' 0..2 | {{x.y}} 2..9 | 'cd' 9..11
    assert(atChipStart[4] === false && atChipStart[0] === true && atChipStart[2] === 2, `偏移 2 没落在 head 末尾：${JSON.stringify(atChipStart)}`)
    assert(insideChip[3] === true && insideChip[2] === 2, `偏移 5（胶囊内部）应夹到胶囊之后：${JSON.stringify(insideChip)}`)
    assert(inTail[4] === true && inTail[2] === 1, `偏移 10 没落在尾文本里：${JSON.stringify(inTail)}`)
    // 末尾：落在尾文本的末尾或 host 的最后一个子节点之后，两者都等价
    assert(
      (atEnd[4] === true && atEnd[2] === 2) || (atEnd[3] === true && atEnd[2] === 3),
      `偏移 11（末尾）没落到内容末尾：${JSON.stringify(atEnd)}`,
    )
    assert(beforeLeadChip[0] === true && beforeLeadChip[1] === 0, `偏移 0 没落在首个胶囊之前：${JSON.stringify(beforeLeadChip)}`)
  } finally {
    doc.createRange = saved
  }
})

check('胶囊光标：输入框失焦后不许照抄文档选区（「插到行首」的真正来源）', () => {
  // 2026-12-08 真机第二次复现：光标放中间 → 点 fx → 选变量，胶囊还是落在行首。
  // 根因不在「没存光标」，而在**存完又被盖掉**：点 fx 让 contenteditable 失焦，
  // Chromium 此时把文档选区收回到宿主开头（offset 0），而控件在 `selectionchange`
  // 和 `insertTag` 里都会再记一次——照抄这份退化选区，光标就被钉在 0 上了。
  const savedCreate = doc.createRange
  const savedActive = doc.activeElement
  const savedSelection = shim.selection
  doc.createRange = () => new MiniRange()
  try {
    const host = run(`(() => {
      const h = document.createElement('div')
      h.chipInput = true
      h.append(document.createTextNode('abcdef'))
      return h
    })()`)
    ctx.__host = host
    const text = host.children[0]
    const caretAt = (offset) => {
      const range = new MiniRange()
      range.setStart(text, offset)
      range.setEnd(text, offset)
      shim.selection = { rangeCount: 1, getRangeAt: () => range, removeAllRanges() {}, addRange() {} }
    }

    // ① 正例：输入框自己握着焦点 ⇒ 偏移照常记下来
    doc.activeElement = host
    caretAt(4)
    host.caretRange = { start: 0, end: 0 }
    run('rememberChipRange(__host)')
    assert(host.caretRange.start === 4, `输入框有焦点时没记下光标：${host.caretRange.start}`)

    // ② 反例：焦点已到 fx 按钮上，文档选区被收成 host 开头 ⇒ 不许覆盖
    doc.activeElement = new El('button')
    caretAt(0)
    run('rememberChipRange(__host)')
    assert(
      host.caretRange.start === 4,
      `失焦后的退化选区把光标盖成了行首（${host.caretRange.start}）——插入变量就会落在这里`,
    )
  } finally {
    doc.createRange = savedCreate
    doc.activeElement = savedActive
    shim.selection = savedSelection
    ctx.__host = undefined
  }
})

checkAsync('胶囊光标：fx 按钮与菜单项按下不夺焦点（夺了输入框就丢光标）', async () => {
  // 第二层：连「失焦」都别发生。按钮一旦默认拿到焦点，输入框就 blur、光标随之消失，
  // 后面再怎么补也只是在猜位置。
  const form = primeForm(FIELD)
  const fxBtn = form.querySelector('.exprBtn.fx')
  assert(fxBtn.dispatch('mousedown').defaultPrevented, '按下 fx 没拦 mousedown：输入框会先失焦')
  assert(fxBtn.dispatch('click').defaultPrevented === false, 'click 不该被拦——菜单要靠它弹出来')
  fxBtn.dispatch('click')
  await tick()
  const menu = form.querySelector('.scopeMenu')
  const row = Array.from(menu.querySelectorAll('.scopeItem')).find((node) =>
    node.querySelector('.scopeName')?.textContent === 'alpha',
  )
  assert(row, '菜单里没有 alpha 行')
  assert(row.dispatch('mousedown').defaultPrevented, '点菜单项没拦 mousedown：插入前光标就被夺走了')
})

check('胶囊往返：多行含 {{}} 的值渲染后再读回，一字节不少', () => {
  // ★ 这条是 2026-12-07 真机抓到的回归：`renderChipValue` 原来把含 `\n` 的整段文本
  //   直接塞给 `createTextNode`，Chromium 重排成 <div> 时把 `{{webpage}}` 拆碎，
  //   读回来就只剩 `webpage` 纯文本。现在显式按 `\n` 拆 `<br>`，必须往返一致。
  const original = 'console.log(123)\nconsole.log({{webpage}})'
  const text = run(
    `(() => { const h = document.createElement('div'); renderChipValue(h, ${JSON.stringify(original)}); return readChipValue(h) })()`,
  )
  assert(text === original, `多行往返丢内容：${JSON.stringify(text)}`)
})

check('胶囊控件：value 访问器读写一致，dataset.key 可被表单找到', () => {
  const round = run(
    "(() => { const c = makeChipInput({ key: 'kw', valueText: '{{x}}y', hasDefault: false }); const first = c.value; c.value = 'z{{w}}'; return [first, c.value, c.dataset.key, c.chipInput === true] })()",
  )
  assert(round[0] === '{{x}}y', `初始值不对：${round[0]}`)
  assert(round[1] === 'z{{w}}', `回写不对：${round[1]}`)
  assert(round[2] === 'kw', `dataset.key 丢了（currentValues 会漏这个键）：${round[2]}`)
  assert(round[3] === true, 'chipInput 标记丢了（insertAtCaret 会走错分支）')
})

check('胶囊适用面：字符串（含多行）走胶囊，非字符串仍用原生控件', () => {
  assert(run("chipEligible({type: 'string'})") === true, 'string 单行应走胶囊')
  assert(run("chipEligible({type: ''})") === true, '未声明类型的单行按 string 处理')
  assert(run("chipEligible({type: 'string', multiline: true})") === true, '多行字符串也应走胶囊')
  assert(run("chipEligible({type: 'number'})") === false, '数字不该走胶囊')
})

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
  console.log(`PARAM FORM UI CHECK FAILED (${results.length - failed.length}/${results.length})`)
  process.exit(1)
}
console.log(`PARAM FORM UI CHECK PASSED (${results.length}/${results.length})`)
