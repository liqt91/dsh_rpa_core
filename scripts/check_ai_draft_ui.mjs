// AI 流程助手（右侧聊天侧边栏 + 真流式）的 UI 判据（S3，进默认门禁）。
//
// 两层：
//   1. 结构层：侧边栏骨架、单一输入框、start/poll/revalidate/apply RPC 都在；
//      不再有固定的「应用到流程/补完元素重校验」按钮——它们是助手消息里的选项卡。
//   2. 行为层：最小 DOM shim 真跑 main.js，驱动「流式生成→增量上屏→选项卡重校验→应用」，
//      以及补充对话、逐条回复、错误回执、新对话。
import fs from 'node:fs'
import vm from 'node:vm'
import path from 'node:path'

const ROOT = path.resolve(import.meta.dirname, '..')
const GUI = path.join(ROOT, 'apps/editor/gui')
const MAIN = path.join(GUI, 'src/main.js')
const HTML = path.join(GUI, 'editor.html')
const CSS = path.join(GUI, 'src/style.css')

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

// 最小 CSS 级联求值：这类 bug 不是「有没有写颜色」，而是全局按钮规则
// 用更高优先级把它盖掉。只支持本项目按钮用到的类/元素/hover/not(:disabled)。
function cssSpecificity(selector) {
  const ids = (selector.match(/#[\w-]+/g) || []).length
  const classes = (selector.match(/\.[\w-]+/g) || []).length
  const pseudos = (selector.match(/:(?!:)[\w-]+(?:\([^)]*\))?/g) || []).length
  const elements = (selector.match(/(^|[\s>+~])button(?=$|[\s>+~.:#[])/g) || []).length
  return [ids, classes + pseudos, elements]
}
function cssGreater(a, b) {
  for (let i = 0; i < 3; i += 1) {
    if (a[i] !== b[i]) return a[i] > b[i]
  }
  return false
}
function cssMatches(selector, state) {
  if (!state.hover && selector.includes(':hover')) return false
  if (/:disabled/.test(selector) && !selector.includes(':not(:disabled)')) return false
  const ids = (selector.match(/#[\w-]+/g) || []).map((name) => name.slice(1))
  if (ids.some((name) => !(state.ids || []).includes(name))) return false
  const elements = (selector.match(/(^|[\s>+~])([a-zA-Z][\w-]*)/g) || [])
    .map((item) => item.trim().replace(/^[\s>+~]+/, ''))
  if (elements.some((name) => name !== 'button')) return false
  const required = (selector.match(/\.[\w-]+/g) || []).map((name) => name.slice(1))
  return required.every((name) => state.classes.includes(name))
}
function cssCascade(state, properties) {
  const winners = {}
  let order = 0
  for (const match of css.matchAll(/([^{}]+)\{([^{}]*)\}/g)) {
    order += 1
    const selectors = match[1].trim()
    if (selectors.startsWith('@')) continue
    for (const selector of selectors.split(',').map((item) => item.trim())) {
      if (!cssMatches(selector, state)) continue
      const specificity = cssSpecificity(selector)
      for (const part of match[2].split(';')) {
        const colon = part.indexOf(':')
        if (colon < 0) continue
        const name = part.slice(0, colon).trim()
        const value = part.slice(colon + 1).trim()
        for (const prop of properties) {
          if (name !== prop && !(prop === 'background' && name === 'background-color')) continue
          const old = winners[prop]
          if (!old || cssGreater(specificity, old.specificity)
            || (String(specificity) === String(old.specificity) && order >= old.order)) {
            winners[prop] = { value, specificity, order, selector }
          }
        }
      }
    }
  }
  return Object.fromEntries(Object.entries(winners).map(([key, item]) => [key, item.value]))
}

const mainSrc = fs.readFileSync(MAIN, 'utf8')
const html = fs.readFileSync(HTML, 'utf8')
const css = fs.readFileSync(CSS, 'utf8').replace(/\/\*[\s\S]*?\*\//g, '')

// ---- 结构层 --------------------------------------------------------------
check('结构层：右侧聊天侧边栏 + 流式 RPC，动作只在对话内选项卡', () => {
  for (const id of [
    'aiDraftBtn', 'aiDraftPanel', 'aiDraftProvider', 'aiDraftNote', 'aiDraftReview',
    'aiChatLog', 'aiDraftMessage', 'aiDraftSend', 'aiDraftNew', 'aiDraftClose',
  ]) {
    assert(html.includes(`id="${id}"`), `editor.html 缺 #${id}`)
  }
  assert(html.includes('class="aiSidebar"'), '不是右侧聊天侧边栏')
  assert(!html.includes('id="aiDraftApply"'), '仍有固定的应用按钮')
  assert(!html.includes('id="aiDraftRevalidate"'), '仍有固定的重校验按钮')
  for (const rpc of ['rpa.aiDraftStart', 'rpa.aiDraftAuthorize', 'rpa.aiDraftRespond', 'rpa.aiDraftPoll', 'rpa.aiDraftRevalidate', 'rpa.aiDraftApply']) {
    assert(mainSrc.includes(`'${rpc}'`), `没有 ${rpc}`)
  }
  const from = mainSrc.indexOf('/* ---- 设计期 AI 草稿审阅')
  const to = mainSrc.indexOf('/* ---- 流程与编译', from)
  assert(from > 0 && to > from, 'AI 草稿审阅代码块边界找不到')
  const block = mainSrc.slice(from, to)
  assert(!block.includes('innerHTML'), '审阅面用了 innerHTML：模型输出会变成 XSS 入口')
  assert(/\.aiSidebar\s*\{/.test(css), '没有侧边栏样式')
  assert(css.includes('min(560px'), '侧边栏没有加宽')
  assert(/\.aiActionBtn/.test(css), '没有对话内选项卡样式')
  assert(/\.aiDraftAnswerInput/.test(css), '没有批量回答表单样式')
  assert(/\.aiDraftAnnotation/.test(css), '没有草稿批注样式')
  assert(/\.aiChoiceOption/.test(css), '没有选择题卡片样式')
  assert(/\.aiStepRow/.test(css), '没有 APA 过程步骤样式')
})

check('按钮配色：主按钮与选中项在默认/悬停态都保持蓝底白字', () => {
  for (const hover of [false, true]) {
    const primary = cssCascade(
      { classes: ['aiActionBtn', 'primary'], hover }, ['color', 'background'],
    )
    assert(primary.color === '#fff', `主按钮 hover=${hover} 的文字色被覆盖成 ${primary.color}`)
    assert(primary.background === 'var(--info)',
      `主按钮 hover=${hover} 的底色被覆盖成 ${primary.background}`)
    const selected = cssCascade(
      { classes: ['aiActionBtn', 'aiChoiceOption', 'selected'], hover }, ['color', 'background'],
    )
    assert(selected.color === '#fff', `选中项 hover=${hover} 的文字色被覆盖成 ${selected.color}`)
    assert(selected.background === 'var(--info)',
      `选中项 hover=${hover} 的底色被覆盖成 ${selected.background}`)
  }
})

// ---- 行为层：带最小 DOM shim 真跑 main.js -------------------------------
class El {
  constructor(tag) {
    this.tagName = String(tag).toUpperCase()
    this.children = []
    this.parent = null
    this.className = ''
    this.attributes = {}
    this.dataset = {}
    this.handlers = {}
    this.textContent = ''
    this.value = ''
    this.hidden = false
    this.open = false
    this.disabled = false
    this._id = ''
    this.style = { setProperty() {} }
    const self = this
    this.classList = {
      add(c) {
        const set = new Set(self.className.split(/\s+/).filter(Boolean))
        set.add(c)
        self.className = [...set].join(' ')
      },
      remove(c) {
        self.className = self.className.split(/\s+/).filter((x) => x && x !== c).join(' ')
      },
      contains(c) {
        return self.className.split(/\s+/).includes(c)
      },
    }
  }
  set id(value) {
    this._id = String(value || '')
    if (this._id) byId.set(this._id, this)
  }
  get id() { return this._id }
  setAttribute(key, value) {
    this.attributes[key] = value
    if (key === 'id') this.id = value
  }
  removeAttribute(key) {
    delete this.attributes[key]
    if (key === 'id') {
      if (byId.get(this._id) === this) byId.delete(this._id)
      this._id = ''
    }
  }
  append(...nodes) {
    for (const node of nodes) {
      if (node.parent) node.parent.children = node.parent.children.filter((x) => x !== node)
      node.parent = this
      this.children.push(node)
    }
  }
  replaceChildren(...nodes) {
    for (const child of this.children) child.parent = null
    this.children = []
    this.append(...nodes)
  }
  remove() {
    if (this.parent) this.parent.children = this.parent.children.filter((x) => x !== this)
    this.parent = null
  }
  addEventListener(type, fn) { (this.handlers[type] ||= []).push(fn) }
  async click() {
    for (const fn of this.handlers.click || []) await fn({ type: 'click', preventDefault() {} })
  }
  contains(node) {
    return node === this || (this.children || []).some((child) => child.contains?.(node))
  }
  querySelector() { return null }
  querySelectorAll() { return [] }
  focus() {}
  scrollIntoView() {}
}
const hasClass = (node, name) => String(node.className).split(/\s+/).includes(name)
const byId = new Map()
function make(tag, id, cls) {
  const node = new El(tag)
  if (id) { node.id = id; byId.set(id, node) }
  if (cls) node.className = cls
  return node
}
function nodeById(id) {
  if (!byId.has(id)) byId.set(id, make('div', id, ''))
  return byId.get(id)
}
function allText(node) {
  return [node.textContent || '', ...(node.children || []).map(allText)].join('\n')
}
function findByClass(root, cls, out = []) {
  if (hasClass(root, cls)) out.push(root)
  for (const child of root.children || []) findByClass(child, cls, out)
  return out
}

const head = new El('head')
const doc = {
  head,
  createElement: (tag) => new El(tag),
  querySelector: (sel) => {
    if (sel === 'head') return head
    if (sel.startsWith('#')) return nodeById(sel.slice(1))
    return null
  },
  querySelectorAll: () => [],
  addEventListener() {},
  removeEventListener() {},
  activeElement: null,
}

const calls = []
let startResponse = null
let authorizeResponse = null
let respondResponse = null
let pollResponses = []
let revalidateResponse = null
let applyResponse = null
const sandbox = {
  document: doc,
  ppx: {
    call: async (name, args) => {
      calls.push({ name, args })
      if (name === 'rpa.bootstrap') {
        return { commands: [], flows: [], catalogDigest: '', python: '', catalogMs: 0 }
      }
      if (name === 'rpa.aiDraftStart') return startResponse
      if (name === 'rpa.aiDraftAuthorize') return authorizeResponse
      if (name === 'rpa.aiDraftRespond') return respondResponse
      if (name === 'rpa.aiDraftPoll') {
        return pollResponses.length
          ? pollResponses.shift()
          : { ok: true, delta: '', done: false }
      }
      if (name === 'rpa.aiDraftRevalidate') return revalidateResponse
      if (name === 'rpa.aiDraftApply') return applyResponse
      if (name === 'rpa.openFlow') {
        return { name: 'probe', path: args.path, sha: 'abc', cards: [], inputs: {} }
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
  window: { confirm: () => true, addEventListener() {}, innerWidth: 1280, innerHeight: 900 },
  CSS: { escape: (s) => s },
  URL,
  Date, Math, JSON, String, Number, Array, Object, Set, Map, Promise, RegExp, Error,
}
const src = mainSrc.replace(/^import .*$/gm, '')
const ctx = vm.createContext(sandbox)
vm.runInContext(src, ctx, { filename: 'main.js' })
const run = (expr) => vm.runInContext(expr, ctx)
const settle = () => new Promise((resolve) => setImmediate(resolve))
await settle()

const blockedReview = {
  status: 'needs_capture',
  provider: 'fake',
  model: 'fake-draft',
  goal_spec: {
    goal: '抓取最新帖子的作者和正文',
    inputs: { keyword: 'AI' },
    fields: ['作者', '正文'],
    expand_before_extract: true,
    output_format: 'json',
  },
  acceptance_spec: [{ predicate: 'rows_match_output_schema', target: '帖子列表', required: true }],
  element_requests: [{ name: '帖子列表', element_kind: 'group', purpose: '抓正文' }],
  changes: [{ op: 'add', node_id: 'n1', kind: 'action', command: 'browser.navigate' }],
  unresolved: ['capture:帖子列表'],
  capture_items: [{ name: '帖子列表', captured: false }],
}
const readyReview = { ...blockedReview, status: 'ready', unresolved: [], capture_items: [] }

async function drainStream() {
  for (let index = 0; index < 12; index += 1) {
    if (!run('AI_STREAM.turnId')) return
    await run('pumpAiStream()')
    await settle()
  }
  throw new Error('流式没有结束')
}
function startsWith() {
  return calls.filter((c) => c.name === 'rpa.aiDraftStart')
}
async function sendText(text) {
  nodeById('aiDraftMessage').value = text
  await nodeById('aiDraftSend').click()
  await settle()
  await drainStream()
}

await checkAsync('入口可点，空输入不会调模型', async () => {
  run('currentPath = "workflows/probe/workflow.json"')
  await nodeById('aiDraftBtn').click()
  assert(nodeById('aiDraftPanel').hidden === false, '点入口没打开侧边栏')
  nodeById('aiDraftMessage').value = ''
  await nodeById('aiDraftSend').click()
  await settle()
  assert(startsWith().length === 0, '空输入竟然调用了模型')
  assert(allText(nodeById('aiDraftNote')).includes('一句话'), '空输入没有可操作提示')
})

await checkAsync('真流式：增量上屏，完成后出助手回复与对话内选项卡', async () => {
  await nodeById('aiDraftNew').click()
  startResponse = { ok: true, turn_id: 't1', draft_id: 'd1' }
  pollResponses = [
    {
      ok: true, delta: '{"goal":', done: false,
      steps: [{ kind: 'decide', status: 'done', detail: 'generate_draft' },
        { kind: 'generate_draft', status: 'running', detail: '' }],
    },
    { ok: true, delta: '"x"}', done: true, draft_id: 'd1', review: blockedReview },
  ]
  nodeById('aiDraftProvider').value = 'fake'
  nodeById('aiDraftMessage').value = '抓取最新帖子的作者和正文'
  await nodeById('aiDraftSend').click()
  await settle()
  // 第一段 delta 已经上屏（不是拿到全文才显示）。
  assert(allText(nodeById('aiChatLog')).includes('{"goal":'), '流式 delta 没有实时上屏')
  const stepText = allText(nodeById('aiChatLog'))
  assert(stepText.includes('判断下一步') && stepText.includes('生成草稿'), 'APA 真实步骤没有上屏')
  assert(findByClass(nodeById('aiChatLog'), 'aiStepRow').length === 2, '过程步骤数量不对')
  await drainStream()
  const shown = allText(nodeById('aiDraftReview'))
  for (const snippet of ['AI 助手', '中文元素', 'fake/fake-draft']) {
    assert(shown.includes(snippet), `助手回复缺 ${snippet}`)
  }
  assert(findByClass(nodeById('aiDraftReview'), 'aiActApply').length === 0, '未决草稿给了应用选项卡')
  assert(findByClass(nodeById('aiDraftReview'), 'aiActRevalidate').length === 1, '没有统一重校验选项卡')
  const badge = findByClass(nodeById('aiDraftReview'), 'aiCaptureBadge')
  assert(badge.length === 1 && allText(badge[0]).includes('未捕获'), '没有元素捕获状态徽标')
  assert(startsWith()[0].args.draft_id === '', '首轮应该新开 draft')
  assert(allText(nodeById('aiChatLog')).includes('抓取最新帖子的作者和正文'), '用户消息没上屏')
})

await checkAsync('选项卡重校验（不调模型流式），ready 后出现应用选项卡', async () => {
  revalidateResponse = { ok: true, draft_id: 'd1', review: readyReview, cleared: ['capture:帖子列表'], ms: 1 }
  const buttons = findByClass(nodeById('aiDraftReview'), 'aiActRevalidate')
  assert(buttons.length === 1, '找不到重校验选项卡')
  await buttons[0].click()
  await settle()
  const call = calls.find((c) => c.name === 'rpa.aiDraftRevalidate')
  assert(call && call.args.draft_id === 'd1', '重校验 RPC 参数不对')
  assert(allText(nodeById('aiDraftNote')).includes('已清除'), '没有清除提示')
  const applyButtons = findByClass(nodeById('aiDraftReview'), 'aiActApply')
  assert(applyButtons.length === 1, 'ready 后没有对话内应用选项卡')
})

await checkAsync('对话内应用选项卡：写盘后重开流程并自动新对话', async () => {
  applyResponse = { ok: true, saved: true, sha: 'deadbeef' }
  const applyButtons = findByClass(nodeById('aiDraftReview'), 'aiActApply')
  assert(applyButtons.length === 1, '没有应用选项卡可点')
  await applyButtons[0].click()
  await settle()
  const applied = calls.find((c) => c.name === 'rpa.aiDraftApply')
  assert(applied && applied.args.draft_id === 'd1', '应用 RPC 参数不对')
  assert(calls.some((c) => c.name === 'rpa.openFlow'), '保存后没有重开流程')
  assert(nodeById('aiDraftPanel').hidden === true, '应用成功侧边栏没关')
  assert(run('AI_DRAFT.id') === '', '应用后没有开启新对话')
})

await checkAsync('后续补充沿用同一 draft，新对话可重新开始', async () => {
  await nodeById('aiDraftNew').click()
  startResponse = { ok: true, turn_id: 't2', draft_id: 'd5' }
  pollResponses = [{ ok: true, delta: '{}', done: true, draft_id: 'd5', review: blockedReview }]
  await sendText('抓取最新帖子的作者和正文')
  startResponse = { ok: true, turn_id: 't3', draft_id: 'd5' }
  pollResponses = [{ ok: true, delta: '{}', done: true, draft_id: 'd5', review: readyReview }]
  await sendText('补充：保存到 out.json')
  const starts = startsWith()
  assert(starts[starts.length - 1].args.draft_id === 'd5', '补充没有沿用同一 draft')
  assert(allText(nodeById('aiChatLog')).includes('补充：保存到 out.json'), '补充没有上屏')
  await nodeById('aiDraftNew').click()
  assert(run('AI_DRAFT.id') === '', '新对话没有清空草稿 id')
})

await checkAsync('网页目标先列探页动作，点击授权后才继续生成', async () => {
  await nodeById('aiDraftNew').click()
  startResponse = { ok: true, turn_id: 'ta0', draft_id: 'da' }
  pollResponses = [{
    ok: true, delta: '', done: true, draft_id: 'da',
    authorization: {
      kind: 'page_probe_authorization', draft_id: 'da', url: 'https://demo.test/',
      scope: ['新建独立标签页', '读取标题和可交互元素', '读取后关闭标签页'],
    },
  }]
  await sendText('打开 https://demo.test/ 抓标题')
  const shown = allText(nodeById('aiDraftReview'))
  assert(shown.includes('只读探页') && shown.includes('https://demo.test/'), '没有明确列出探页动作和 URL')
  assert(shown.includes('读取标题和可交互元素'), '没有说明探页范围')
  assert(calls.filter((call) => call.name === 'rpa.aiDraftAuthorize').length === 0,
    '未点击就自动授权探页')
  const beforePendingSend = startsWith().length
  nodeById('aiDraftMessage').value = '还没授权就继续'
  await nodeById('aiDraftSend').click()
  await settle()
  assert(startsWith().length === beforePendingSend, '等待授权时仍能绕过卡片发送补充')
  const authorizeButtons = findByClass(nodeById('aiDraftReview'), 'aiActProbeAuthorize')
  assert(authorizeButtons.length === 1, '没有探页授权按钮')
  authorizeResponse = { ok: true, turn_id: 'ta1', draft_id: 'da' }
  pollResponses = [{ ok: true, delta: '{}', done: true, draft_id: 'da', review: readyReview }]
  await authorizeButtons[0].click()
  await settle()
  await drainStream()
  const authorized = calls.find((call) => call.name === 'rpa.aiDraftAuthorize')
  assert(authorized?.args.draft_id === 'da', '授权 RPC 没有沿用草稿会话')
  assert(run('AI_DRAFT.review.status') === 'ready', '授权后没有继续到草稿审阅')
  assert(allText(nodeById('aiChatLog')).includes('需要探页授权'), '授权历史卡片没有保留')
})

await checkAsync('ClarifyInterrupt 显示等待原因，选择题回答恢复原等待点', async () => {
  await nodeById('aiDraftNew').click()
  startResponse = { ok: true, turn_id: 'tc0', draft_id: 'dc' }
  pollResponses = [{
    ok: true, delta: '', done: true, draft_id: 'dc',
    clarification: {
      kind: 'clarify', draft_id: 'dc',
      questions: [{
        id: 'q-start', question: '从哪个页面开始？', allow_custom: true,
        options: [{ value: 'https://demo.test/', label: '示例页' },
          { value: 'https://other.test/', label: '其它页' }],
      }],
    },
  }]
  await sendText('需要采集，但还缺信息')
  assert(allText(nodeById('aiDraftReview')).includes('等待补充信息'), '没有澄清等待原因')
  const options = findByClass(nodeById('aiDraftReview'), 'aiChoiceOption')
  assert(options.length === 2, '澄清选择题没有渲染')
  await options[0].click()
  respondResponse = { ok: true, turn_id: 'tc1', draft_id: 'dc' }
  pollResponses = [{ ok: true, delta: '{}', done: true, draft_id: 'dc', review: readyReview }]
  const beforeRespond = startsWith().length
  await findByClass(nodeById('aiDraftReview'), 'aiActAnswerAll')[0].click()
  await settle()
  await drainStream()
  const responded = calls.find((call) => call.name === 'rpa.aiDraftRespond')
  assert(responded?.args.draft_id === 'dc', '回答没有走 ClarifyInterrupt 恢复 RPC')
  assert(responded.args.message.includes('https://demo.test/'), '选择答案没有提交')
  assert(startsWith().length === beforeRespond, '澄清回答错误地新开了生成轮次')
  assert(run('AI_DRAFT.review.status') === 'ready', '回答后没有继续到审阅')
})

await checkAsync('待确认信息用表单批量回答一次提交，回车发送、Shift+Enter 不发送', async () => {
  await nodeById('aiDraftNew').click()
  startResponse = { ok: true, turn_id: 't4', draft_id: 'd6' }
  const review = {
    ...blockedReview,
    unresolved: ['capture:帖子列表', '保存路径未明确', '排序入口未明确'],
    capture_items: [{ name: '帖子列表', captured: false }],
  }
  pollResponses = [{ ok: true, delta: '{}', done: true, draft_id: 'd6', review }]
  await sendText('抓取最新帖子的作者和正文')
  // 没有逐条「回复这条」按钮，而是表单输入 + 一次提交。
  assert(findByClass(nodeById('aiDraftReview'), 'aiDraftReplyBtn').length === 0, '仍有逐条回复按钮')
  const inputs = findByClass(nodeById('aiDraftReview'), 'aiDraftAnswerInput')
  assert(inputs.length === 2, `批量回答输入框数量不对：${inputs.length}`)
  inputs[0].value = 'out.json'
  inputs[1].value = '顶部标签'
  startResponse = { ok: true, turn_id: 't5', draft_id: 'd6' }
  pollResponses = [{ ok: true, delta: '{}', done: true, draft_id: 'd6', review: readyReview }]
  const before = startsWith().length
  const submit = findByClass(nodeById('aiDraftReview'), 'aiActAnswerAll')
  assert(submit.length === 1, '没有提交全部回答按钮')
  await submit[0].click()
  await settle()
  await drainStream()
  assert(startsWith().length === before + 1, '提交全部回答没有发起生成')
  const sent = startsWith()[startsWith().length - 1]
  assert(sent.args.message.includes('保存路径未明确：out.json'), '第一条回答没有进提交')
  assert(sent.args.message.includes('排序入口未明确：顶部标签'), '第二条回答没有进提交')
  // 输入框 Enter 仍发送、Shift+Enter 不发送。
  nodeById('aiDraftMessage').value = '再补充一点'
  startResponse = { ok: true, turn_id: 't6', draft_id: 'd6' }
  pollResponses = [{ ok: true, delta: '{}', done: true, draft_id: 'd6', review: readyReview }]
  const enterBefore = startsWith().length
  await nodeById('aiDraftMessage').handlers.keydown[0]({ key: 'Enter', shiftKey: false, preventDefault() {} })
  await settle()
  await drainStream()
  assert(startsWith().length === enterBefore + 1, '回车没有发送')
  const shiftBefore = startsWith().length
  await nodeById('aiDraftMessage').handlers.keydown[0]({ key: 'Enter', shiftKey: true, preventDefault() {} })
  await settle()
  assert(startsWith().length === shiftBefore, 'Shift+Enter 也发送了')
})

await checkAsync('批注挂到对应元素与节点，整体问题留在目标块', async () => {
  await nodeById('aiDraftNew').click()
  startResponse = { ok: true, turn_id: 't7', draft_id: 'd7' }
  const review = {
    ...blockedReview,
    unresolved: ['capture:帖子列表', '帖子列表的行选择器待确认', 'n1 的打开地址未给', '保存路径未明确'],
    capture_items: [{ name: '帖子列表', captured: false }],
  }
  pollResponses = [{ ok: true, delta: '{}', done: true, draft_id: 'd7', review }]
  await sendText('抓取最新帖子的作者和正文')
  const blocks = findByClass(nodeById('aiDraftReview'), 'aiDraftBlock')
  const byTitle = {}
  for (const block of blocks) {
    const head = findByClass(block, 'aiDraftBlockHead')[0]
    if (head) byTitle[allText(head).trim()] = block
  }
  assert(allText(byTitle['中文元素']).includes('帖子列表的行选择器待确认'), '元素批注没挂到中文元素块')
  assert(allText(byTitle['节点差异']).includes('n1 的打开地址未给'), '节点批注没挂到节点差异块')
  assert(allText(byTitle['目标']).includes('保存路径未明确'), '整体批注没留在目标块')
  assert(!allText(byTitle['目标']).includes('n1 的打开地址未给'), '节点批注串到目标块')
  // 有批注时草稿默认展开，用户不用先点开才知道要答什么。
  const details = findByClass(nodeById('aiDraftReview'), 'aiDraftDetails')[0]
  assert(details.open === true, '有批注时草稿没有默认展开')
})

await checkAsync('选择题卡片：点选项或自定义，一次提交全部回答', async () => {
  await nodeById('aiDraftNew').click()
  startResponse = { ok: true, turn_id: 't8', draft_id: 'd8' }
  const review = {
    ...blockedReview,
    status: 'needs_clarification',
    unresolved: [],
    capture_items: [],
    questions: [
      {
        id: 'q-save', question: '结果保存到哪里？', allow_custom: true,
        options: [
          { value: '_sandbox/out.json', label: '_sandbox/out.json' },
          { value: 'run_artifacts/out.json', label: 'run_artifacts/out.json' },
        ],
      },
      {
        id: 'q-sort', question: '按什么排序？', allow_custom: true,
        options: [{ value: '最新', label: '最新' }, { value: '最热', label: '最热' }],
      },
    ],
  }
  pollResponses = [{ ok: true, delta: '{}', done: true, draft_id: 'd8', review }]
  await sendText('抓取最新帖子的作者和正文')
  const options = findByClass(nodeById('aiDraftReview'), 'aiChoiceOption')
  assert(options.length === 4, `选项数量不对：${options.length}`)
  await options[0].click()
  assert(hasClass(options[0], 'selected'), '选项没有选中态')
  const customs = findByClass(nodeById('aiDraftReview'), 'aiChoiceCustom')
  customs[1].value = '自定义排序'
  startResponse = { ok: true, turn_id: 't9', draft_id: 'd8' }
  pollResponses = [{ ok: true, delta: '{}', done: true, draft_id: 'd8', review: readyReview }]
  const before = startsWith().length
  const submit = findByClass(nodeById('aiDraftReview'), 'aiActAnswerAll')
  assert(submit.length === 1, '没有统一提交按钮')
  await submit[0].click()
  await settle()
  await drainStream()
  assert(startsWith().length === before + 1, '提交没有发起生成')
  const message = startsWith()[startsWith().length - 1].args.message
  assert(message.includes('结果保存到哪里？：_sandbox/out.json'), '选择题答案没进提交')
  assert(message.includes('按什么排序？：自定义排序'), '自定义答案没进提交')
})

await checkAsync('模型错误回执显示错误码且不误应用', async () => {
  await nodeById('aiDraftNew').click()
  startResponse = { ok: false, code: 'missing_credentials', error: '缺少模型配置' }
  nodeById('aiDraftMessage').value = '重新生成一版'
  await nodeById('aiDraftSend').click()
  await settle()
  const note = allText(nodeById('aiDraftNote'))
  assert(note.includes('missing_credentials') && note.includes('缺少模型配置'), '错误被吞了')
  assert(findByClass(nodeById('aiDraftReview'), 'aiActApply').length === 0, '错误后仍出现应用选项卡')
})

const failed = results.filter((item) => !item.ok)
for (const item of results) {
  console.log(`${item.ok ? 'PASS' : 'FAIL'} ${item.name}${item.ok ? '' : ` :: ${item.detail}`}`)
}
if (failed.length) {
  console.error(`check_ai_draft_ui: ${failed.length}/${results.length} 失败`)
  process.exit(1)
}
console.log(`check_ai_draft_ui: ${results.length}/${results.length} 通过`)
