// 设计期 AI 草稿审阅的 UI 判据（S3，进默认门禁）。
//
// 两层：
//   1. 结构层：editor.html 有入口/审阅面，main.js 真的接了两个 RPC，
//      且审阅面没有 innerHTML（模型输出只能 textContent 写入）；
//   2. 行为层：最小 DOM shim 真跑 main.js 的绑定，驱动「生成→审阅→拒绝未决→应用」，
//      证明按钮不是摆设、未决草稿点不出保存、错误回执会显示且不误应用。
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

const mainSrc = fs.readFileSync(MAIN, 'utf8')
const html = fs.readFileSync(HTML, 'utf8')
const css = fs.readFileSync(CSS, 'utf8')

// ---- 结构层 --------------------------------------------------------------
check('结构层：入口、审阅面与两个 RPC 都在，模型输出不走 innerHTML', () => {
  for (const id of [
    'aiDraftBtn', 'aiDraftPanel', 'aiDraftProvider',
    'aiDraftApply', 'aiDraftNote', 'aiDraftReview',
    'aiChatLog', 'aiDraftMessage', 'aiDraftSend', 'aiDraftRevalidate', 'aiDraftNew',
  ]) {
    assert(html.includes(`id="${id}"`), `editor.html 缺 #${id}`)
  }
  assert(mainSrc.includes("'rpa.aiDraftPreview'"), '没有预览 RPC')
  assert(mainSrc.includes("'rpa.aiDraftApply'"), '没有应用 RPC')
  assert(mainSrc.includes("'rpa.aiDraftMessage'"), '没有对话补充 RPC')
  assert(mainSrc.includes("'rpa.aiDraftRevalidate'"), '没有本地重校验 RPC')
  const from = mainSrc.indexOf('/* ---- 设计期 AI 草稿审阅')
  const to = mainSrc.indexOf('/* ---- 流程与编译', from)
  assert(from > 0 && to > from, 'AI 草稿审阅代码块边界找不到')
  const block = mainSrc.slice(from, to)
  assert(!block.includes('innerHTML'), '审阅面用了 innerHTML：模型输出会变成 XSS 入口')
  assert(/\.aiDraftBadge\.ready\s*\{/.test(css), '审阅面没有可应用的视觉状态')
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
let previewResponse = null
let applyResponse = null
let messageResponse = null
let revalidateResponse = null
let previewDeferred = null
function deferred() {
  let resolve
  const promise = new Promise((res) => { resolve = res })
  return { promise, resolve }
}
const sandbox = {
  document: doc,
  ppx: {
    call: async (name, args) => {
      calls.push({ name, args })
      if (name === 'rpa.bootstrap') {
        return { commands: [], flows: [], catalogDigest: '', python: '', catalogMs: 0 }
      }
      if (name === 'rpa.aiDraftPreview') {
        if (previewDeferred) return previewDeferred.promise
        return previewResponse
      }
      if (name === 'rpa.aiDraftApply') return applyResponse
      if (name === 'rpa.aiDraftMessage') return messageResponse
      if (name === 'rpa.aiDraftRevalidate') return revalidateResponse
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
}
const readyReview = { ...blockedReview, status: 'ready', unresolved: [] }

await checkAsync('入口可点，空目标不会调模型', async () => {
  run('currentPath = "workflows/probe/workflow.json"')
  await nodeById('aiDraftBtn').click()
  assert(nodeById('aiDraftPanel').hidden === false, '点入口没打开审阅面')
  nodeById('aiDraftMessage').value = ''
  const before = calls.filter((c) => c.name === 'rpa.aiDraftPreview').length
  await nodeById('aiDraftSend').click()
  await settle()
  assert(calls.filter((c) => c.name === 'rpa.aiDraftPreview').length === before, '空目标竟然调用了模型')
  assert(allText(nodeById('aiDraftNote')).includes('一句话'), '空目标没有可操作提示')
})

await checkAsync('生成后展示目标/验收/元素/差异，未决草稿不能应用', async () => {
  await nodeById('aiDraftNew').click()
  previewResponse = { ok: true, draft_id: 'd1', review: blockedReview, ms: 1 }
  nodeById('aiDraftMessage').value = '抓取最新帖子的作者和正文'
  nodeById('aiDraftProvider').value = 'fake'
  await nodeById('aiDraftSend').click()
  await settle()
  const preview = calls.find((c) => c.name === 'rpa.aiDraftPreview')
  assert(preview && preview.args.goal === previewResponse.review.goal_spec.goal, '预览参数串了')
  const shown = allText(nodeById('aiDraftReview'))
  for (const snippet of ['抓取最新帖子的作者和正文', '帖子列表', 'browser.navigate', '待补齐元素']) {
    assert(shown.includes(snippet), `审阅面缺 ${snippet}`)
  }
  assert(nodeById('aiDraftApply').disabled === true, '未决草稿竟然可以应用')
  const before = calls.filter((c) => c.name === 'rpa.aiDraftApply').length
  await run('applyAiDraft()')
  await settle()
  assert(calls.filter((c) => c.name === 'rpa.aiDraftApply').length === before, '未决草稿走了应用 RPC')
})

await checkAsync('校验通过后可应用，写盘后重开流程并关闭审阅面', async () => {
  await nodeById('aiDraftNew').click()
  previewResponse = { ok: true, draft_id: 'd2', review: readyReview, ms: 2 }
  applyResponse = { ok: true, saved: true, sha: 'deadbeef' }
  nodeById('aiDraftMessage').value = '抓取最新帖子的作者和正文'
  await nodeById('aiDraftSend').click()
  await settle()
  assert(nodeById('aiDraftApply').disabled === false, '可应用草稿的按钮仍是禁用')
  await nodeById('aiDraftApply').click()
  await settle()
  const applied = calls.find((c) => c.name === 'rpa.aiDraftApply')
  assert(applied && applied.args.draft_id === 'd2', '应用 RPC 参数不对')
  assert(calls.some((c) => c.name === 'rpa.openFlow'), '保存后没有重开流程')
  assert(nodeById('aiDraftPanel').hidden === true, '应用成功后审阅面没关')
  assert(run('AI_DRAFT.id') === '', '应用成功后没有开启新对话')
})

await checkAsync('对话补充：发送后按补充重新生成，旧审阅保留为历史卡片', async () => {
  await nodeById('aiDraftNew').click()
  previewResponse = { ok: true, draft_id: 'd3', review: blockedReview, ms: 1 }
  messageResponse = { ok: true, draft_id: 'd3', review: readyReview, messages: ['补充：保存到 out.json'], ms: 3 }
  nodeById('aiDraftMessage').value = '抓取最新帖子的作者和正文'
  await nodeById('aiDraftSend').click()
  await settle()
  assert(nodeById('aiDraftApply').disabled === true, '未决草稿竟然可应用')
  assert(nodeById('aiDraftSend').disabled === false, '生成后发送补充仍禁用')
  assert(nodeById('aiDraftRevalidate').disabled === false, '生成后重校验仍禁用')
  assert(allText(nodeById('aiDraftReview')).includes('待捕获元素'), '未决项没按待捕获元素分组')
  nodeById('aiDraftMessage').value = '补充：保存到 out.json'
  await nodeById('aiDraftSend').click()
  await settle()
  const sent = calls.find((c) => c.name === 'rpa.aiDraftMessage')
  assert(sent && sent.args.draft_id === 'd3' && sent.args.message === '补充：保存到 out.json', '补充 RPC 参数不对')
  assert(nodeById('aiDraftApply').disabled === false, '补充后 ready 仍不可应用')
  const log = nodeById('aiChatLog')
  assert(allText(log).includes('补充：保存到 out.json'), '用户补充没有进入消息流')
  const assistants = log.children.filter((c) => hasClass(c, 'aiChatMsg') && hasClass(c, 'assistant'))
  assert(assistants.length >= 2, '旧回复没有保留为历史消息')
  assert(allText(log).includes('待捕获元素'), '旧回复内容没有保留')
  // 空补充不发模型请求
  const before = calls.filter((c) => c.name === 'rpa.aiDraftMessage').length
  nodeById('aiDraftMessage').value = '   '
  await nodeById('aiDraftSend').click()
  await settle()
  assert(calls.filter((c) => c.name === 'rpa.aiDraftMessage').length === before, '空补充竟然调用了模型')
})

await checkAsync('补完元素后本地重校验，只清捕获项并解锁应用', async () => {
  await nodeById('aiDraftNew').click()
  previewResponse = { ok: true, draft_id: 'd4', review: blockedReview, ms: 1 }
  revalidateResponse = { ok: true, draft_id: 'd4', review: readyReview, cleared: ['capture:帖子列表'], ms: 1 }
  nodeById('aiDraftMessage').value = '抓取最新帖子的作者和正文'
  await nodeById('aiDraftSend').click()
  await settle()
  await nodeById('aiDraftRevalidate').click()
  await settle()
  const call = calls.find((c) => c.name === 'rpa.aiDraftRevalidate')
  assert(call && call.args.draft_id === 'd4', '重校验 RPC 参数不对')
  assert(nodeById('aiDraftApply').disabled === false, '重校验后 ready 仍不可应用')
  assert(allText(nodeById('aiDraftNote')).includes('已清除'), '重校验没有清除提示')
})

await checkAsync('生成中有等待状态卡，完成后移除并显示助手卡片头', async () => {
  await nodeById('aiDraftNew').click()
  previewDeferred = deferred()
  nodeById('aiDraftMessage').value = '抓取最新帖子的作者和正文'
  const clickPromise = nodeById('aiDraftSend').click()
  await settle()
  const pendingText = allText(nodeById('aiChatLog'))
  assert(pendingText.includes('正在生成草稿'), '没有显示生成中状态')
  assert(pendingText.includes('0.0s'), '没有耗时指示')
  previewDeferred.resolve({ ok: true, draft_id: 'd5', review: readyReview, ms: 5 })
  previewDeferred = null
  await clickPromise
  await settle()
  assert(!allText(nodeById('aiChatLog')).includes('正在生成草稿（模型调用中）'), '完成后等待卡没有移除')
  assert(allText(nodeById('aiDraftReview')).includes('AI 助手'), '没有助手卡片头')
  assert(allText(nodeById('aiDraftReview')).includes('fake/fake-draft'), '卡片头没有模型标识')
})

await checkAsync('待确认信息可点「回复这条」预填，回车直接发送', async () => {
  previewResponse = {
    ok: true, draft_id: 'd6',
    review: { ...blockedReview, unresolved: ['capture:帖子列表', '保存路径未明确'] }, ms: 1,
  }
  messageResponse = { ok: true, draft_id: 'd6', review: readyReview, messages: ['关于「保存路径未明确」：out.json'], ms: 2 }
  await nodeById('aiDraftNew').click()
  nodeById('aiDraftMessage').value = '抓取最新帖子的作者和正文'
  await nodeById('aiDraftSend').click()
  await settle()
  const replyButtons = []
  const walk = (node) => {
    if (hasClass(node, 'aiDraftReplyBtn')) replyButtons.push(node)
    ;(node.children || []).forEach(walk)
  }
  walk(nodeById('aiDraftReview'))
  assert(replyButtons.length === 1, `待确认信息的回复按钮数量不对：${replyButtons.length}`)
  await replyButtons[0].click()
  assert(nodeById('aiDraftMessage').value.includes('保存路径未明确'), '回复这条没有预填问题')
  const before = calls.filter((c) => c.name === 'rpa.aiDraftMessage').length
  await nodeById('aiDraftMessage').handlers.keydown[0]({ key: 'Enter', shiftKey: false, preventDefault() {} })
  await settle()
  assert(calls.filter((c) => c.name === 'rpa.aiDraftMessage').length === before + 1, '回车没有发送补充')
  const shiftBefore = calls.filter((c) => c.name === 'rpa.aiDraftMessage').length
  await nodeById('aiDraftMessage').handlers.keydown[0]({ key: 'Enter', shiftKey: true, preventDefault() {} })
  await settle()
  assert(calls.filter((c) => c.name === 'rpa.aiDraftMessage').length === shiftBefore, 'Shift+Enter 也发送了')
})

await checkAsync('模型错误回执显示错误码且不误应用', async () => {
  // 开新对话，避免上一轮的草稿 id 让错误用例走成「补充」而不是「首轮生成」。
  await nodeById('aiDraftNew').click()
  previewResponse = { ok: false, code: 'missing_credentials', error: '缺少模型配置' }
  nodeById('aiDraftMessage').value = '重新生成一版'
  await nodeById('aiDraftSend').click()
  await settle()
  const note = allText(nodeById('aiDraftNote'))
  assert(note.includes('missing_credentials') && note.includes('缺少模型配置'), '错误被吞了')
  assert(nodeById('aiDraftApply').disabled === true, '失败后应用按钮没有回到禁用')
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
