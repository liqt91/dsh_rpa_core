// 首页 AI 配置弹窗判据：真跑 console/aiConfig.js，验证预设切换、密钥遮盖与保存/探测。
import fs from 'node:fs'
import path from 'node:path'
import { pathToFileURL } from 'node:url'

const ROOT = path.resolve(import.meta.dirname, '..')
const HTML = fs.readFileSync(path.join(ROOT, 'apps/editor/gui/index.html'), 'utf8')
const results = []
function assert(cond, msg) { if (!cond) throw new Error(msg) }
async function check(name, fn) {
  try {
    await fn()
    results.push({ name, ok: true })
  } catch (error) {
    results.push({ name, ok: false, detail: String(error.message || error) })
  }
}

class El {
  constructor(tag = 'div') {
    this.tagName = tag.toUpperCase()
    this.children = []
    this.value = ''
    this.textContent = ''
    this.placeholder = ''
    this.hidden = false
    this.dataset = {}
    this.handlers = {}
    this.type = tag === 'input' ? 'text' : ''
  }
  addEventListener(type, fn) { (this.handlers[type] ||= []).push(fn) }
  append(...nodes) { this.children.push(...nodes) }
  replaceChildren(...nodes) { this.children = [...nodes] }
  async click() { for (const fn of this.handlers.click || []) await fn({}) }
  async change() { for (const fn of this.handlers.change || []) await fn({}) }
}

const ids = [
  'aiConfigModal', 'aiConfigOpen', 'aiConfigOpenNav', 'aiConfigClose',
  'aiConfigProvider', 'aiConfigModel', 'aiConfigBaseUrl', 'aiConfigApiKey',
  'aiConfigToggleKey', 'aiConfigPresetNote', 'aiConfigPath', 'aiConfigSave',
  'aiConfigProbe', 'aiConfigStatus',
]
const nodes = new Map(ids.map((id) => [id, new El(id.includes('Provider') ? 'select' : 'div')]))
nodes.get('aiConfigApiKey').type = 'password'
const documentShim = {
  querySelector: (selector) => nodes.get(selector.slice(1)) || null,
  createElement: (tag) => new El(tag),
}
const providers = [
  { id: 'deepseek', label: 'DeepSeek', base_url: 'https://api.deepseek.com',
    model_placeholder: '模型 ID', requires_key: true, note: '' },
  { id: 'ollama', label: 'Ollama', base_url: 'http://localhost:11434/v1',
    model_placeholder: 'qwen3:8b', requires_key: false, note: '本地服务' },
  { id: 'custom', label: '自定义', base_url: '',
    model_placeholder: '模型 ID', requires_key: false, note: '' },
]
const baseSettings = {
  deepseek: { model: 'deepseek-flash', base_url: '', api_key_configured: true, api_key_source: 'file' },
  ollama: { model: '', base_url: '', api_key_configured: false, api_key_source: '' },
  custom: { model: '', base_url: '', api_key_configured: false, api_key_source: '' },
}
const calls = []
const ppx = {
  call: async (name, args) => {
    calls.push({ name, args })
    if (name === 'rpa.aiConfigGet') {
      return { ok: true, providers, settings: baseSettings, config_path: '/ws/ai_assist.local.json' }
    }
    if (name === 'rpa.aiConfigSave') {
      return { ok: true, providers, settings: baseSettings, saved: args.provider }
    }
    if (name === 'rpa.aiConfigProbe') return { ok: true, provider: 'ollama', model: 'qwen3:8b', reply: 'pong' }
    throw new Error(`unexpected RPC ${name}`)
  },
}
const { createAiConfig } = await import(pathToFileURL(
  path.join(ROOT, 'apps/editor/gui/src/console/aiConfig.js'),
).href)
const view = createAiConfig({ document: documentShim, ppx, onStatus: () => {} })

await check('首页有两个 AI 配置入口，密钥框默认 password 且不回显', async () => {
  for (const id of ['aiConfigOpen', 'aiConfigOpenNav', 'aiConfigModal', 'aiConfigProvider',
    'aiConfigModel', 'aiConfigBaseUrl', 'aiConfigApiKey', 'aiConfigSave', 'aiConfigProbe']) {
    assert(HTML.includes(`id="${id}"`), `首页缺 #${id}`)
  }
  assert(HTML.includes('type="password"'), '密钥输入框不是 password')
  assert(HTML.includes('留空保留旧密钥'), '没有说明留空保留旧密钥')
  await view.open()
  assert(nodes.get('aiConfigModal').hidden === false, '入口没有打开配置弹窗')
  assert(nodes.get('aiConfigProvider').children.length === 3, 'Provider 预设没进下拉框')
  assert(nodes.get('aiConfigModel').value === 'deepseek-flash', '没载入已保存模型')
  assert(nodes.get('aiConfigBaseUrl').value === 'https://api.deepseek.com', '没套 DeepSeek 预设地址')
  assert(nodes.get('aiConfigApiKey').value === '', '读取配置时密钥被回显')
  assert(nodes.get('aiConfigApiKey').placeholder.includes('已保存'), '没有说明旧密钥已保存')
})

await check('切换本地 Provider 自动改地址与密钥要求，保存后清空密钥框', async () => {
  nodes.get('aiConfigProvider').value = 'ollama'
  await nodes.get('aiConfigProvider').change()
  assert(nodes.get('aiConfigBaseUrl').value === 'http://localhost:11434/v1', 'Ollama 地址没切换')
  assert(nodes.get('aiConfigApiKey').placeholder.includes('可留空'), '本地服务仍强制要 Key')
  nodes.get('aiConfigModel').value = 'qwen3:8b'
  nodes.get('aiConfigApiKey').value = 'TEMP_SECRET'
  await view.save()
  const saved = calls.filter((call) => call.name === 'rpa.aiConfigSave').at(-1)
  assert(saved.args.provider === 'ollama' && saved.args.api_key === 'TEMP_SECRET', '保存参数不对')
  assert(nodes.get('aiConfigApiKey').value === '', '保存后密钥仍留在输入框')
  assert(nodes.get('aiConfigStatus').textContent.includes('已保存'), '没有保存成功回执')
})

await check('保存并测试连接复用同一 Provider，显示/隐藏只改输入框类型', async () => {
  await view.testConnection()
  const names = calls.slice(-2).map((call) => call.name)
  assert(JSON.stringify(names) === JSON.stringify(['rpa.aiConfigSave', 'rpa.aiConfigProbe']),
    `测试连接没有先保存再探测：${names}`)
  assert(nodes.get('aiConfigStatus').textContent.includes('连接成功'), '没有连接成功回执')
  await nodes.get('aiConfigToggleKey').click()
  assert(nodes.get('aiConfigApiKey').type === 'text', '显示密钥没有切到 text')
  await nodes.get('aiConfigToggleKey').click()
  assert(nodes.get('aiConfigApiKey').type === 'password', '隐藏密钥没有切回 password')
})

let failed = 0
for (const result of results) {
  console.log(`${result.ok ? 'PASS' : 'FAIL'} ${result.name}${result.ok ? '' : ` :: ${result.detail}`}`)
  if (!result.ok) failed += 1
}
console.log(`check_ai_config_ui: ${results.length - failed}/${results.length} 通过`)
process.exitCode = failed ? 1 : 0
