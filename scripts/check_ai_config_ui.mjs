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
  'aiConfigProvider', 'aiConfigAliasField', 'aiConfigAlias',
  'aiConfigModel', 'aiConfigBaseUrl', 'aiConfigApiKey',
  'aiConfigToggleKey', 'aiConfigPresetNote', 'aiConfigPath', 'aiConfigSave',
  'aiConfigProbe', 'aiConfigCustomDelete', 'aiConfigStatus',
]
const nodes = new Map(ids.map((id) => [id, new El(id.includes('Provider') ? 'select' : 'div')]))
nodes.get('aiConfigApiKey').type = 'password'
const documentShim = {
  querySelector: (selector) => nodes.get(selector.slice(1)) || null,
  createElement: (tag) => new El(tag),
}
const customA = `custom:${'1'.repeat(32)}`
const customC = `custom:${'3'.repeat(32)}`
let providers = [
  { id: 'deepseek', label: 'DeepSeek', base_url: 'https://api.deepseek.com',
    model_placeholder: '模型 ID', requires_key: true, note: '' },
  { id: 'ollama', label: 'Ollama', base_url: 'http://localhost:11434/v1',
    model_placeholder: 'qwen3:8b', requires_key: false, note: '本地服务' },
  { id: customA, label: '内部推理 A', alias: '内部推理 A', custom: true,
    base_url: 'https://a.test/v1', model_placeholder: '模型 ID', requires_key: false, note: '' },
]
const baseSettings = {
  deepseek: { model: 'deepseek-flash', base_url: '', api_key_configured: true, api_key_source: 'file' },
  ollama: { model: '', base_url: '', api_key_configured: false, api_key_source: '' },
  [customA]: {
    alias: '内部推理 A', model: 'model-a', base_url: 'https://a.test/v1',
    api_key_configured: true, api_key_source: 'file',
  },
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
    if (name === 'rpa.aiConfigCustomSave') {
      if (!args.alias.trim()) return { ok: false, code: 'ALIAS_REQUIRED', error: '请填写别名' }
      const id = args.provider_id || customC
      if (!providers.some((item) => item.id === id)) {
        providers.push({
          id, label: args.alias, alias: args.alias, custom: true,
          base_url: args.base_url, model_placeholder: '模型 ID', requires_key: false, note: '',
        })
      }
      baseSettings[id] = {
        alias: args.alias, model: args.model, base_url: args.base_url,
        api_key_configured: Boolean(args.api_key), api_key_source: args.api_key ? 'file' : '',
      }
      return { ok: true, providers, settings: baseSettings, saved: id }
    }
    if (name === 'rpa.aiConfigCustomDelete') {
      providers = providers.filter((item) => item.id !== args.provider_id)
      delete baseSettings[args.provider_id]
      return { ok: true, providers, settings: baseSettings, deleted: args.provider_id }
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
  assert(nodes.get('aiConfigProvider').children.length === 4, 'Provider 与新建入口没进下拉框')
  assert(nodes.get('aiConfigAliasField').hidden === true, '内置 Provider 不该显示别名框')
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

await check('多个自定义服务必须填别名展示，并可独立新增与删除', async () => {
  nodes.get('aiConfigProvider').value = '__new_custom__'
  await nodes.get('aiConfigProvider').change()
  assert(nodes.get('aiConfigAliasField').hidden === false, '自定义服务没有别名输入框')
  assert(nodes.get('aiConfigCustomDelete').hidden === true, '未保存的新服务不该有删除按钮')
  nodes.get('aiConfigAlias').value = ''
  await view.save()
  assert(nodes.get('aiConfigStatus').textContent.includes('ALIAS_REQUIRED'), '空别名没有被拒绝')
  nodes.get('aiConfigAlias').value = '测试服务 C'
  nodes.get('aiConfigModel').value = 'model-c'
  nodes.get('aiConfigBaseUrl').value = 'https://c.test/v1'
  nodes.get('aiConfigApiKey').value = 'SECRET_C'
  await view.save()
  const saved = calls.filter((call) => call.name === 'rpa.aiConfigCustomSave').at(-1)
  assert(saved.args.alias === '测试服务 C' && saved.args.provider_id === '', '新增自定义参数不对')
  assert(nodes.get('aiConfigProvider').value === customC, '保存后没选中新的自定义服务')
  const labels = nodes.get('aiConfigProvider').children.map((item) => item.textContent)
  assert(labels.includes('内部推理 A') && labels.includes('测试服务 C'), '多个别名没有同时展示')
  assert(nodes.get('aiConfigAlias').value === '测试服务 C', '保存后别名没有回填')
  assert(nodes.get('aiConfigCustomDelete').hidden === false, '已保存自定义服务没有删除入口')

  nodes.get('aiConfigProvider').value = customA
  await nodes.get('aiConfigProvider').change()
  assert(nodes.get('aiConfigAlias').value === '内部推理 A', '切换自定义服务没带回各自别名')
  assert(nodes.get('aiConfigModel').value === 'model-a', '自定义服务之间模型配置串了')
  await nodes.get('aiConfigCustomDelete').click()
  const remaining = nodes.get('aiConfigProvider').children.map((item) => item.textContent)
  assert(!remaining.includes('内部推理 A') && remaining.includes('测试服务 C'), '删除影响了其他自定义服务')
})

let failed = 0
for (const result of results) {
  console.log(`${result.ok ? 'PASS' : 'FAIL'} ${result.name}${result.ok ? '' : ` :: ${result.detail}`}`)
  if (!result.ok) failed += 1
}
console.log(`check_ai_config_ui: ${results.length - failed}/${results.length} 通过`)
process.exitCode = failed ? 1 : 0
