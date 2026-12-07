// 小红书弹层/懒加载脚本的 DOM 行为判据：执行 workflow 里的真实函数体，不模拟算法。
// DOM 只支持本流程用到的选择器，选择器扩展时必须同步扩夹具；不是浏览器兼容性证明。
import fs from 'node:fs'
import vm from 'node:vm'
import path from 'node:path'

const ROOT = path.resolve(import.meta.dirname, '..')
const flow = JSON.parse(fs.readFileSync(path.join(
  ROOT, 'apps/xhs-workbench/workflows/xhs_product_search.json'), 'utf8'))
const scripts = {}
function walk(node) {
  if (node.command === 'browser.executeScript') scripts[node.id] = node.with.script
  for (const key of ['children', 'then', 'else', 'catch']) {
    for (const child of node[key] || []) walk(child)
  }
}
walk(flow.root)

let failed = 0
function check(name, fn) {
  try { fn(); console.log(`PASS ${name}`) }
  catch (error) { failed++; console.log(`FAIL ${name} — ${error.message}`) }
}
function assert(ok, msg) { if (!ok) throw new Error(msg) }
function equal(got, want, msg) {
  if (JSON.stringify(got) !== JSON.stringify(want)) {
    throw new Error(`${msg}: got ${JSON.stringify(got)}, want ${JSON.stringify(want)}`)
  }
}
function el(tag, attrs = {}, text = '') {
  return {
    tagName: tag.toUpperCase(), attrs: { ...attrs }, text,
    get innerText() { return this.children.length ? this.children.map(n => n.innerText).join('') : this.text },
    children: [], parent: null, visible: true, clicked: 0,
    currentSrc: attrs.currentSrc || '', src: attrs.src || '', poster: attrs.poster || '',
    scrollHeight: 0, clientHeight: 0, scrollTop: 0,
    getAttribute(name) { return this.attrs[name] ?? null },
    setAttribute(name, value) { this.attrs[name] = value },
    getClientRects() { return this.visible ? [{}] : [] },
    get parentElement() { return this.parent },
    closest(selector) {
      let node = this
      while (node) { if (matches(node, selector)) return node; node = node.parent }
      return null
    },
    querySelectorAll(selector) { return descendants(this).filter(n => matches(n, selector)) },
    querySelector(selector) { return this.querySelectorAll(selector)[0] || null },
    listeners: [],
    addEventListener(type, fn) { this.listeners.push({ type, fn }) },
    removeEventListener(type, fn) {
      this.listeners = this.listeners.filter(entry => entry.fn !== fn)
    },
    // 捕获阶段拦默认导航：与页面真实 click 派发同序，让 openPost 的 listener 真生效
    click() {
      this.clicked++
      const event = { preventDefault() { this.prevented = true }, prevented: false }
      this.listeners.filter(entry => entry.type === 'click').forEach(entry => entry.fn(event))
      this.navPrevented = event.prevented
    },
    scrollIntoView() { this.scrolled = true },
  }
}
function append(parent, ...children) {
  for (const child of children) { child.parent = parent; parent.children.push(child) }
  return parent
}
function descendants(node) {
  return node.children.flatMap(n => [n, ...descendants(n)])
}
function splitSelectors(selector) {
  const result = []
  let start = 0, depth = 0
  for (let i = 0; i < selector.length; i++) {
    if (selector[i] === '[') depth++
    if (selector[i] === ']') depth--
    if (selector[i] === ',' && depth === 0) { result.push(selector.slice(start, i).trim()); start = i + 1 }
  }
  result.push(selector.slice(start).trim())
  return result
}
function matches(node, selector) {
  if (splitSelectors(selector).length > 1) return splitSelectors(selector).some(s => matches(node, s))
  // 只支持本流程用到的后代链：左边逐层找祖先，右边匹配节点本身。
  if (/\s/.test(selector)) {
    const parts = selector.split(/\s+/)
    let ancestor = node.parent
    let index = parts.length - 2
    if (!matches(node, parts.at(-1))) return false
    while (ancestor && index >= 0) { if (matches(ancestor, parts[index])) index--; ancestor = ancestor.parent }
    return index < 0
  }
  if (selector === '[role="dialog"]') return node.attrs.role === 'dialog'
  const taggedClass = selector.match(/^([a-z0-9]+)\.([a-z0-9_-]+)$/i)
  if (taggedClass) return node.tagName.toLowerCase() === taggedClass[1].toLowerCase()
    && (node.attrs.class || '').split(/\s+/).includes(taggedClass[2])
  if (selector.startsWith('.')) return (node.attrs.class || '').split(/\s+/).includes(selector.slice(1))
  if (selector.startsWith('#')) return node.attrs.id === selector.slice(1)
  const attr = selector.match(/^[a-z0-9]+\[([a-z-]+)\*="([^"]+)"\]$/i)
  if (attr) return node.tagName.toLowerCase() === selector.split('[')[0].toLowerCase()
    && String(node.getAttribute(attr[1]) || '').includes(attr[2])
  if (selector === '[data-note-id]' || selector === '[data-id]') return node.attrs[selector.slice(1, -1)] != null
  const classContains = selector.match(/^\[([a-z-]+)\*="([^"]+)"\]$/i)
  if (classContains) return String(node.attrs[classContains[1]] || '').includes(classContains[2])
  if (selector === '[class*="title"]') return /title/.test(node.attrs.class || '')
  if (selector === '[class*="media"]') return /media/.test(node.attrs.class || '')
  if (selector === '[class*="carousel"]') return /carousel/.test(node.attrs.class || '')
  if (selector === '[class*="avatar"], [class*="author"]') return /avatar|author/.test(node.attrs.class || '')
  if (selector === '[class*="author"] .name') return false
  if (selector === '[class*="like"] .count' || selector === '[class*="collect"] .count'
    || selector === '[class*="chat"] .count') return false
  if (selector === '.note-content .title') return false
  if (selector === 'h1' || selector === 'h2') return node.tagName.toLowerCase() === selector
  if (selector === 'a[href]') return node.tagName === 'A' && !!node.getAttribute('href')
  if (selector === 'video source') return node.tagName === 'SOURCE' && node.parent?.tagName === 'VIDEO'
  if (['img', 'span', 'video', 'source'].includes(selector)) return node.tagName.toLowerCase() === selector
  if (selector === 'li[class*="comment"]') return node.tagName === 'LI' && /comment/.test(node.attrs.class || '')
  if (selector === '.content .note-text' || selector === '.content .desc') return false
  if (selector === '.author .name') return node.attrs.class === 'name' && node.parent?.attrs.class === 'author'
  if (selector === '.content' || selector === '.note-text') return (node.attrs.class || '').split(/\s+/).includes(selector.slice(1))
  if (selector === '.like-wrapper .count' || selector === '.collect-wrapper .count' || selector === '.chat-wrapper .count') {
    return node.attrs.class === 'count' && node.parent?.attrs.class === selector.split(' ')[0].slice(1)
  }
  if (selector === '.note-detail' || selector === '#note-container' || selector === '#detail-title'
    || selector === '#detail-desc') return matches(node, selector)
  throw new Error(`DOM 夹具尚不支持选择器：${selector}`)
}
function context(document, session = {}) {
  const store = { __rpa_xhs_processed__: '[]', ...session }
  return {
    document, location: { href: 'https://www.xiaohongshu.com/search_result?keyword=test' },
    sessionStorage: { getItem: k => store[k] ?? null, setItem: (k, v) => { store[k] = v } },
    __RPA_ARGS__: [], console, URL,
  }
}
function execute(name, ctx, args = []) {
  ctx.__RPA_ARGS__ = args
  return new vm.Script(`(function() { ${scripts[name]} })()`).runInNewContext(ctx, { timeout: 2000 })
}
function card(id, title, signature, cover) {
  const a = el('a', { href: `/explore/${id}?xsec_token=${signature}` })
  const result = el('section', { class: 'note-item' })
  append(result, a, el('span', { class: 'title' }, title), el('img', { currentSrc: cover }))
  return { result, a }
}
const first = card('abcdef01', '第一篇', 'old', 'https://img.test/1.jpg')
const duplicate = card('abcdef01', '第一篇的重复节点', 'changed', 'https://img.test/dup.jpg')
const second = card('abcdef02', '第二篇', 'new', 'https://img.test/2.jpg')
const noise = el('a', { href: 'https://evil.test/explore/abcdef03' })
const results = el('div')
append(results, first.result, duplicate.result, second.result, noise)
const documentStub = {
  querySelectorAll(selector) {
    return descendants(results).filter(n => matches(n, selector))
  },
}
check('listPosts：同帖换签名/重复卡片只留一次，过滤域外链接', () => {
  const out = execute('listPosts', context(documentStub), [20])
  equal(out.items.map(x => x.href), [
    'https://www.xiaohongshu.com/explore/abcdef01',
    'https://www.xiaohongshu.com/explore/abcdef02',
  ], '规范化或去重错误')
  equal(out.items.map(x => [x.title, x.cover]), [
    ['第一篇', 'https://img.test/1.jpg'], ['第二篇', 'https://img.test/2.jpg'],
  ], '列表标题/封面错误')
  equal(out, { items: out.items, loaded: 2, fresh: 2, processed: 0 }, '批次统计错误')
})
check('listPosts：已处理链接不再进入下一批', () => {
  const ctx = context(documentStub, {
    __rpa_xhs_processed__: JSON.stringify(['https://www.xiaohongshu.com/explore/abcdef01']),
  })
  const out = execute('listPosts', ctx, [20])
  equal(out.items.map(x => x.href), ['https://www.xiaohongshu.com/explore/abcdef02'], '重复采集')
  equal([out.loaded, out.fresh, out.processed], [2, 1, 1], '去重后统计错误')
})
check('openPost：按规范化链接点当前卡片，不写 location、不碰弹层同链接', () => {
  const dialogA = card('abcdef02', '弹层内同链接', 'modal', '')
  const modal = el('div', { class: 'note-detail-mask' })
  append(modal, dialogA.a)
  const doc = { querySelectorAll: () => [...descendants(results), dialogA.a] }
  const ctx = context(doc)
  const out = execute('openPost', ctx, ['https://www.xiaohongshu.com/explore/abcdef02'])
  equal(out, 'opened-modal:https://www.xiaohongshu.com/explore/abcdef02', '返回目标错误')
  equal([second.a.clicked, dialogA.a.clicked, second.result.scrolled === true], [1, 0, true], '点错节点')
  assert(second.a.navPrevented === true, '整页导航没被拦住（风控入口复活）')
  assert(second.a.listeners.length === 0, '一次性 listener 没自清理')
  equal(ctx.location.href, 'https://www.xiaohongshu.com/search_result?keyword=test', '发生导航')
})
check('openPost：当前 DOM 已卸载目标时显式失败，不取第一个', () => {
  const ctx = context(documentStub)
  let error = ''
  try { execute('openPost', ctx, ['https://www.xiaohongshu.com/explore/ffffffff']) }
  catch (e) { error = e.message }
  assert(error.includes('当前 DOM 找不到帖子'), '目标缺失被静默吞掉')
})
function comment(author, text) {
  const outer = el('div', { class: 'comment-item' })
  const inner = el('div', { class: 'comment-item-inner' })
  const by = el('div', { class: 'author' })
  append(by, el('span', { class: 'name' }, author))
  const content = el('div', { class: 'content' })
  append(content, el('span', { class: 'note-text' }, text))
  append(outer, append(inner, by, content))
  return { outer, inner, content, by }
}
function detailFixture() {
  const outside = el('div', { class: 'note-detail-mask' })
  append(outside, el('h1', {}, '旧弹层不能读'))
  const root = el('div', { class: 'note-detail-mask' })
  const content = el('div', { class: 'note-content' })
  append(content, el('div', { id: 'detail-title' }, '弹层标题'), el('div', { id: 'detail-desc' }, '弹层正文'))
  for (const [cls, num] of [['like-wrapper', '1.2万'], ['collect-wrapper', '345'], ['chat-wrapper', '88']]) {
    const wrap = el('div', { class: cls })
    append(wrap, el('span', { class: 'count' }, num))
    append(content, wrap)
  }
  const media = el('div', { class: 'media-container' })
  append(media,
    el('img', { currentSrc: 'https://img.test/a.jpg' }),
    el('img', { currentSrc: 'https://img.test/a.jpg' }),
    el('video', { currentSrc: 'https://img.test/a.mp4', poster: 'https://img.test/p.jpg' }))
  const avatar = el('div', { class: 'avatar' })
  append(avatar, el('img', { currentSrc: 'https://img.test/avatar.jpg' }))
  const comments = el('div')
  const first = comment('甲', '第一条')
  const duplicate = comment('甲', '第一条')
  append(first.outer, duplicate.outer)
  append(comments, first.outer, comment('', '第二条').outer)
  append(root, content, media, avatar, comments)
  const page = el('div')
  append(page, outside, root)
  return {
    root,
    document: {
      querySelectorAll: selector => descendants(page).filter(n => matches(n, selector)),
      querySelector(selector) { return this.querySelectorAll(selector)[0] || null },
    },
  }
}
check('grabPost：只读可见弹层，媒体去重并排除头像', () => {
  const fixture = detailFixture()
  const out = JSON.parse(execute('grabPost', context(fixture.document), [
    'https://www.xiaohongshu.com/explore/abcdef01', '列表标题',
  ]))
  equal([out.title, out.text, out.likes, out.collects, out.comments], [
    '弹层标题', '弹层正文', '1.2万', '345', '88',
  ], '弹层标题/正文/互动字段错误')
  equal(out.imageList, [
    { type: 'image', url: 'https://img.test/a.jpg', poster: '' },
    { type: 'image', url: 'https://img.test/p.jpg', poster: '' },
  ], '图片去重/头像排除/视频封面错误')
  equal(out.videoList, [{
    type: 'video', url: 'https://img.test/a.mp4', poster: 'https://img.test/p.jpg',
  }], '视频地址/封面丢失')
  equal(new Set(out.mediaList.map(x => JSON.stringify(x))),
    new Set([...out.imageList, ...out.videoList].map(x => JSON.stringify(x))), '媒体总表与分类不一致')
  equal(out.commentList, [], '评论应该由 grabComments 提供')
})
check('grabComments：父子评论不丢、同作者同内容去重', () => {
  const fixture = detailFixture()
  const nodes = fixture.root.querySelectorAll('.comment-item, .comment-item-inner, li[class*="comment"]')
  const selected = nodes.filter(n => !n.querySelector('.comment-item, .comment-item-inner, li[class*="comment"]'))
  equal([nodes.length, selected.length], [6, 3], '评论节点选取错误')
  for (const n of selected) {
    assert(n.querySelector('.author .name, [class*="author"] .name, [class*="name"]'), '作者选择器没命中')
    const body = n.querySelector('.content .note-text, .content .desc, .content, .note-text')
    assert(body, '正文选择器没命中')
    assert((body.innerText || '').trim(), `正文文本为空：${body.attrs.class}`)
  }
  const out = JSON.parse(execute('grabComments', context(fixture.document)))
  equal(out, [{ author: '甲', text: '第一条' }, { author: '', text: '第二条' }], '评论内容错误')
})
check('grabPost：没有可见详情弹层时显式失败', () => {
  const fixture = detailFixture()
  fixture.root.visible = false
  let error = ''
  try { execute('grabPost', context(fixture.document), ['x', '']) } catch (e) { error = e.message }
  assert(error.includes('帖子弹层未出现'), '无弹层却返回空壳')
})

if (!scripts.grabPost.includes('mediaList.push({ type: type, url: url, poster:')) {
  failed++
  console.log('FAIL grabPost 脚本锚点缺失')
}
for (const name of ['grabPost', 'grabComments']) {
  try { new vm.Script(`(function() { ${scripts[name]} })()`); console.log(`PASS ${name} 是合法函数体`) }
  catch (e) { failed++; console.log(`FAIL ${name} 语法：${e.message}`) }
}
console.log(`XHS MODAL SCRIPT CHECK ${failed ? 'FAILED' : 'PASSED'} (${failed} failures)`)
process.exit(failed ? 1 : 0)
