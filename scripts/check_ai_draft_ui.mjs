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
    'aiChatLog', 'aiDraftMessage', 'aiDraftSend', 'aiDraftNew', 'aiDraftHistory', 'aiDraftClose',
  ]) {
    assert(html.includes(`id="${id}"`), `editor.html 缺 #${id}`)
  }
  assert(html.includes('class="aiSidebar"'), '不是右侧聊天侧边栏')
  assert(!html.includes('id="aiDraftApply"'), '仍有固定的应用按钮')
  assert(!html.includes('id="aiDraftRevalidate"'), '仍有固定的重校验按钮')
  for (const rpc of ['rpa.aiDraftStart', 'rpa.aiDraftAuthorize', 'rpa.aiDraftAuthorizeAction', 'rpa.aiDraftRespond', 'rpa.aiDraftPoll', 'rpa.aiDraftRevalidate', 'rpa.aiDraftApply', 'rpa.aiDraftHistory', 'rpa.aiDraftRestore']) {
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
  assert(/\.aiHistoryItem/.test(css), '没有最近草稿列表样式')
  assert(/\.aiProbeConfig/.test(css), '没有探页分层配置样式')
  assert(/\.aiActionAuthorization/.test(css), '没有风险动作授权卡样式')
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
let historyResponse = null
let restoreResponse = null
let candidateResponse = null
let candidateUseResponse = null
const aiConfigResponse = {
  ok: true,
  providers: [
    { id: 'deepseek', label: 'DeepSeek' },
    { id: `custom:${'1'.repeat(32)}`, label: '内部推理 A', custom: true },
  ],
}
const sandbox = {
  document: doc,
  ppx: {
    call: async (name, args) => {
      calls.push({ name, args })
      if (name === 'rpa.bootstrap') {
        return { commands: [], flows: [], catalogDigest: '', python: '', catalogMs: 0 }
      }
      if (name === 'rpa.aiConfigGet') return aiConfigResponse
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
      if (name === 'rpa.aiDraftHistory') return historyResponse
      if (name === 'rpa.aiDraftRestore') return restoreResponse
      if (name === 'rpa.aiDraftCaptureCandidates') return candidateResponse
      if (name === 'rpa.aiDraftUseCandidate') return candidateUseResponse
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
  const providerLabels = nodeById('aiDraftProvider').children.map((item) => item.textContent)
  assert(providerLabels.includes('内部推理 A'), 'AI 助手没有显示自定义服务别名')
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
  for (const snippet of ['AI 助手', '按顺序捕获', 'fake/fake-draft']) {
    assert(shown.includes(snippet), `助手回复缺 ${snippet}`)
  }
  assert(findByClass(nodeById('aiDraftReview'), 'aiActApply').length === 0, '未决草稿给了应用选项卡')
  const captureSteps = findByClass(nodeById('aiDraftReview'), 'aiCaptureStep')
  assert(captureSteps.length === 1 && allText(captureSteps[0]).includes('开始捕获'), '没有当前捕获步骤')
  await findByClass(nodeById('aiDraftReview'), 'aiActCapture')[0].click()
  run("completeAiCapture('帖子列表')")
  assert(findByClass(nodeById('aiDraftReview'), 'aiActRevalidate').length === 1, '捕获后没有统一重校验')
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
  assert(shown.includes('按所选层级探页') && shown.includes('https://demo.test/'), '没有明确列出探页动作和 URL')
  assert(shown.includes('读取标题和可交互元素'), '没有说明探页范围')
  assert(run('AI_DRAFT.probePolicy.hover_limit') === 50, '悬浮默认预算不是 50')
  assert(run('AI_DRAFT.probePolicy.click_limit') === 50, '点击默认预算不是 50')
  const level = findByClass(nodeById('aiDraftReview'), 'aiProbeLevel')[0]
  const limits = findByClass(nodeById('aiDraftReview'), 'aiProbeLimit')
  level.value = 'guided'
  limits[0].value = '37'
  limits[1].value = '38'
  limits[0].handlers.input[0]()
  limits[1].handlers.input[0]()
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
  assert(authorized?.args.policy.hover_limit === 37, '自定义悬浮预算没有提交')
  assert(authorized?.args.policy.click_limit === 38, '自定义点击预算没有提交')
  assert(authorized?.args.policy.interaction_level === 'guided', '探索层级没有提交')
  assert(run('AI_DRAFT.review.status') === 'ready', '授权后没有继续到草稿审阅')
  assert(allText(nodeById('aiChatLog')).includes('需要探页授权'), '授权历史卡片没有保留')
})

await checkAsync('风险动作在探页进行中显示详情，仅授权当前 action_id 一次', async () => {
  await nodeById('aiDraftNew').click()
  startResponse = { ok: true, turn_id: 'trisk0', draft_id: 'drisk' }
  pollResponses = [
    {
      ok: true, delta: '', done: false, draft_id: 'drisk',
      action_authorization: {
        kind: 'page_action_authorization', draft_id: 'drisk', url: 'https://demo.test/',
        action: {
          action_id: 'risk-login-ui', category: 'login', text: '登录', selector: '#login',
          url: 'https://demo.test/', target_url: 'https://demo.test/login',
          path: [{ kind: 'hover', text: '更多筛选', selector: '#more' }],
        },
      },
    },
    { ok: true, delta: '{}', done: true, draft_id: 'drisk', review: readyReview },
  ]
  nodeById('aiDraftMessage').value = '打开 https://demo.test/ 抓标题'
  await nodeById('aiDraftSend').click()
  await settle()
  const card = nodeById('aiDraftReview')
  const text = allText(card)
  assert(hasClass(card, 'aiActionAuthorization'), '风险动作没有接管授权卡')
  for (const snippet of ['登录或注册', '#login', 'https://demo.test/login', '到达路径']) {
    assert(text.includes(snippet), `风险卡缺少 ${snippet}`)
  }
  assert(run('AI_STREAM.done') === false, '等待风险授权时流式被误标完成')
  const beforeWaitingSend = startsWith().length
  nodeById('aiDraftMessage').value = '绕过当前动作继续'
  await nodeById('aiDraftSend').click()
  await settle()
  assert(startsWith().length === beforeWaitingSend, '等待风险授权时仍能发起新探页')
  const button = findByClass(card, 'aiActActionAuthorize')[0]
  assert(button, '没有单次授权按钮')
  await button.click()
  await settle()
  const decision = calls.find((call) => call.name === 'rpa.aiDraftAuthorizeAction')
  assert(decision?.args.turn_id === 'trisk0', '风险动作没有绑定当前 turn')
  assert(decision?.args.action_id === 'risk-login-ui', '授权了错误 action_id')
  assert(decision?.args.authorized === true, '同意没有传给后端')
  assert(button.disabled === true, '答复后按钮没有禁用，可能重复执行')
  await drainStream()
  assert(run('AI_DRAFT.review.status') === 'ready', '风险动作答复后没有继续编排')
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

await checkAsync('逐项捕获按顺序推进，全部完成后才出现统一重校验', async () => {
  await nodeById('aiDraftNew').click()
  startResponse = { ok: true, turn_id: 'tw0', draft_id: 'dw' }
  const guidedReview = {
    ...blockedReview,
    capture_plan: [
      {
        name: '雪球搜索框', purpose: '输入股票代码', element_kind: 'element',
        capture_after: null, order: 0, captured: false,
      },
      {
        name: '帖子列表', purpose: '读取结果', element_kind: 'group',
        capture_after: 'latest_selected', order: 1, captured: false,
      },
    ],
  }
  pollResponses = [{ ok: true, delta: '{}', done: true, draft_id: 'dw', review: guidedReview }]
  await sendText('抓取最新帖子')
  let steps = findByClass(nodeById('aiDraftReview'), 'aiCaptureStep')
  assert(steps.length === 2, '捕获计划没有按项展示')
  assert(allText(steps[0]).includes('开始捕获'), '第一项不是当前操作')
  assert(allText(steps[1]).includes('等待前一项'), '第二项没有等待前一项')
  assert(findByClass(nodeById('aiDraftReview'), 'aiActApply').length === 0, '捕获阶段提前出现应用按钮')
  const startButtons = findByClass(nodeById('aiDraftReview'), 'aiActCapture')
  assert(startButtons.length === 1, '当前只能有一个捕获按钮')
  await startButtons[0].click()
  const captureCall = calls.findLast((call) => call.name === 'rpa.startCapture')
  assert(captureCall?.args.name === '雪球搜索框', '捕获没有按计划传给既有捕获链')
  run("completeAiCapture('雪球搜索框')")
  steps = findByClass(nodeById('aiDraftReview'), 'aiCaptureStep')
  assert(allText(steps[1]).includes('继续捕获下一个'), '第一项完成后没有推进第二项')
  assert(findByClass(nodeById('aiDraftReview'), 'aiActRevalidate').length === 0, '未全部捕获就允许重校验')
  await findByClass(nodeById('aiDraftReview'), 'aiActCapture')[0].click()
  run("completeAiCapture('帖子列表')")
  assert(findByClass(nodeById('aiDraftReview'), 'aiActRevalidate').length === 1, '全部完成后没有统一重校验')
  assert(allText(nodeById('aiDraftReview')).includes('已捕获 2/2'), '捕获进度没有更新')
})

await checkAsync('探页候选可点选入库，组元素仍只走人工捕获', async () => {
  await nodeById('aiDraftNew').click()
  startResponse = { ok: true, turn_id: 't-candidate', draft_id: 'd-candidate' }
  const candidateReview = {
    ...blockedReview,
    capture_items: [{ name: '帖子列表', captured: false }],
  }
  pollResponses = [{ ok: true, delta: '{}', done: true, draft_id: 'd-candidate', review: candidateReview }]
  candidateResponse = {
    ok: true,
    candidates: [{
      candidate_id: 'c0-0', text: '雪球搜索框', css: '#search', score: 100,
    }],
  }
  await sendText('打开 https://demo.test/ 抓帖子')
  await settle()
  const uses = findByClass(nodeById('aiDraftReview'), 'aiCandidateUse')
  assert(uses.length === 1, `探页候选没有上屏：${uses.length}`)
  candidateUseResponse = { ok: true, review: readyReview }
  await uses[0].click()
  await settle()
  const call = calls.find((item) => item.name === 'rpa.aiDraftUseCandidate')
  assert(call && call.args.candidate_id === 'c0-0' && call.args.name === '帖子列表', '候选确认参数不对')
  assert(run('AI_DRAFT.review.status') === 'ready', '候选入库后没有进入审阅')
  const grouped = {
    ...candidateReview,
    element_requests: [{ name: '帖子列表', element_kind: 'group', purpose: '抓正文' }],
  }
  candidateResponse = { ok: true, candidates: [] }
  pollResponses = [{ ok: true, delta: '{}', done: true, draft_id: 'd-candidate', review: grouped }]
  await sendText('补充')
  assert(findByClass(nodeById('aiDraftReview'), 'aiCandidateUse').length === 0, '组元素被自动候选替代')
  assert(findByClass(nodeById('aiDraftReview'), 'aiActCapture').length === 1, '组元素没有人工捕获入口')
})

await checkAsync('待确认信息用表单批量回答一次提交，回车发送、Shift+Enter 不发送', async () => {
  await nodeById('aiDraftNew').click()
  startResponse = { ok: true, turn_id: 't4', draft_id: 'd6' }
  const review = {
    ...blockedReview,
    status: 'needs_clarification',
    unresolved: ['capture:帖子列表', '保存路径未明确', '排序入口未明确'],
    capture_items: [{ name: '帖子列表', captured: false }],
  }
  pollResponses = [{ ok: true, delta: '{}', done: true, draft_id: 'd6', review }]
  await sendText('抓取最新帖子的作者和正文')
  // 没有逐条「回复这条」按钮，而是表单输入 + 一次提交。
  assert(findByClass(nodeById('aiDraftReview'), 'aiDraftReplyBtn').length === 0, '仍有逐条回复按钮')
  const inputs = findByClass(nodeById('aiDraftReview'), 'aiDraftAnswerInput')
  assert(inputs.length === 2, `批量回答输入框数量不对：${inputs.length}`)
  assert(findByClass(nodeById('aiDraftReview'), 'aiCaptureStep').length === 0, '回答阶段混入了捕获步骤')
  assert(allText(nodeById('aiDraftReview')).includes('第 1 步，共 3 步'), '没有阶段向导提示')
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
    status: 'needs_clarification',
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
  // 回答阶段直接显示批注，不再混入完整草稿折叠块。
  assert(findByClass(nodeById('aiDraftReview'), 'aiDraftDetails').length === 0, '回答阶段仍混入完整草稿')
  assert(findByClass(nodeById('aiDraftReview'), 'aiCaptureStep').length === 0, '回答阶段混入捕获步骤')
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

await checkAsync('失败卡片展示真实校验错误并接管旧授权等待点', async () => {
  await nodeById('aiDraftNew').click()
  run("AI_DRAFT.id = 'd-repair-failed'; AI_DRAFT.path = currentPath; AI_DRAFT.awaitingProbe = true")
  run("renderAiProbeAuthorization({url: 'https://quote.eastmoney.com/', scope: []})")
  authorizeResponse = { ok: true, turn_id: 't-repair-failed', draft_id: 'd-repair-failed' }
  pollResponses = [{
    ok: true,
    delta: '',
    done: true,
    draft_id: 'd-repair-failed',
    error: {
      code: 'REPAIR_LIMIT_EXCEEDED',
      error: 'APA 编排停止：REPAIR_LIMIT_EXCEEDED',
      details: ['compile_error: 参数 sessionId（节点 wait_search_box）：Unsupported reference root: web'],
    },
  }]
  await run('authorizeAiProbe()')
  await settle()
  await drainStream()
  assert(hasClass(nodeById('aiDraftReview'), 'aiFailureCard'), '旧授权卡没有切换成失败卡')
  const text = allText(nodeById('aiDraftReview'))
  assert(text.includes('实际校验错误') && text.includes('Unsupported reference root: web'), '真实校验错误没有上屏')
  assert(run('AI_DRAFT.awaitingProbe') === false, '失败后仍保留探页等待状态')
  assert(findByClass(nodeById('aiDraftReview'), 'aiFailureNew').length === 1, '失败卡没有新开对话入口')
})

await checkAsync('最近草稿列出状态并恢复授权等待点与审阅草稿', async () => {
  historyResponse = {
    ok: true,
    drafts: [
      {
        draft_id: 'old-auth', goal: '打开东方财富抓行情', path: 'workflows/probe/workflow.json',
        status: 'page_probe_authorization', resumable: true, applied: false,
        updated_at: '2026-12-24T04:00:00+00:00',
      },
      {
        draft_id: 'old-ready', goal: '抓取最新帖子', path: 'workflows/probe/workflow.json',
        status: 'draft_review', resumable: true, applied: false, review_status: 'ready',
        updated_at: '2026-12-24T03:00:00+00:00',
      },
      {
        draft_id: 'old-applied', goal: '已保存的流程', path: 'workflows/applied/workflow.json',
        status: 'applied', resumable: false, applied: true,
        updated_at: '2026-12-24T02:00:00+00:00',
      },
    ],
  }
  restoreResponse = {
    ok: true, draft_id: 'old-auth', path: 'workflows/probe/workflow.json',
    status: 'page_probe_authorization', resumable: true, applied: false,
    authorization: { kind: 'page_probe_authorization', url: 'https://demo.test/', scope: [] },
  }
  const before = startsWith().length
  await nodeById('aiDraftHistory').click()
  await settle()
  const items = findByClass(nodeById('aiChatLog'), 'aiHistoryItem')
  assert(items.length === 3, `最近草稿数量不对：${items.length}`)
  assert(allText(nodeById('aiChatLog')).includes('等待探页授权'), '历史状态没有中文标签')
  assert(allText(nodeById('aiChatLog')).includes('打开东方财富抓行情'), '历史目标没有上屏')
  await findByClass(nodeById('aiChatLog'), 'aiHistoryRestore')[0].click()
  await settle()
  assert(run('AI_DRAFT.id') === 'old-auth', '没有恢复授权会话 ID')
  assert(run('AI_DRAFT.awaitingProbe') === true, '没有恢复探页等待状态')
  assert(allText(nodeById('aiDraftReview')).includes('https://demo.test/'), '授权 URL 没有恢复')

  restoreResponse = {
    ok: true, draft_id: 'old-ready', path: 'workflows/probe/workflow.json',
    status: 'draft_review', resumable: true, applied: false, review: readyReview,
  }
  await nodeById('aiDraftHistory').click()
  await settle()
  await findByClass(nodeById('aiChatLog'), 'aiHistoryRestore')[1].click()
  await settle()
  assert(run('AI_DRAFT.id') === 'old-ready', '没有恢复审阅会话 ID')
  assert(findByClass(nodeById('aiDraftReview'), 'aiActApply').length === 1, 'ready 草稿恢复后没有应用入口')

  restoreResponse = {
    ok: true, draft_id: 'old-applied', path: 'workflows/applied/workflow.json',
    status: 'applied', resumable: false, applied: true,
  }
  await nodeById('aiDraftHistory').click()
  await settle()
  await findByClass(nodeById('aiChatLog'), 'aiHistoryRestore')[2].click()
  await settle()
  const opened = calls.filter((call) => call.name === 'rpa.openFlow')
  assert(opened[opened.length - 1].args.path === 'workflows/applied/workflow.json', '已应用草稿没有打开所属流程')
  assert(startsWith().length === before, '浏览或恢复历史不应重新调用模型')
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
