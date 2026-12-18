/* 首页 AI 配置：预设只提供地址，密钥永远由后端保管，前端不回显。 */

export function createAiConfig({ document, ppx, onStatus }) {
  const el = {
    modal: document.querySelector('#aiConfigModal'),
    open: document.querySelector('#aiConfigOpen'),
    openNav: document.querySelector('#aiConfigOpenNav'),
    close: document.querySelector('#aiConfigClose'),
    provider: document.querySelector('#aiConfigProvider'),
    model: document.querySelector('#aiConfigModel'),
    baseUrl: document.querySelector('#aiConfigBaseUrl'),
    apiKey: document.querySelector('#aiConfigApiKey'),
    toggleKey: document.querySelector('#aiConfigToggleKey'),
    note: document.querySelector('#aiConfigPresetNote'),
    path: document.querySelector('#aiConfigPath'),
    save: document.querySelector('#aiConfigSave'),
    probe: document.querySelector('#aiConfigProbe'),
    status: document.querySelector('#aiConfigStatus'),
  }
  let providers = []
  let settings = {}
  let loading = false

  const preset = () => providers.find((item) => item.id === el.provider?.value) || providers[0]
  const say = (text, tone = '') => {
    if (el.status) {
      el.status.textContent = text
      el.status.dataset.tone = tone
    }
    if (tone === 'error') onStatus?.(text)
  }

  function fillProvider() {
    const current = preset()
    if (!current) return
    const saved = settings[current.id] || {}
    if (el.model) {
      el.model.value = saved.model || ''
      el.model.placeholder = current.model_placeholder || '填写模型 ID'
    }
    if (el.baseUrl) el.baseUrl.value = saved.base_url || current.base_url || ''
    if (el.apiKey) {
      el.apiKey.value = ''
      el.apiKey.placeholder = saved.api_key_configured
        ? `已保存（${saved.api_key_source === 'environment' ? '环境变量' : '本地文件'}），留空保持不变`
        : (current.requires_key ? '输入 API Key' : '本地服务可留空')
    }
    if (el.note) el.note.textContent = current.note || '使用 OpenAI Chat Completions 兼容接口。'
  }

  function fillProviders() {
    if (!el.provider) return
    el.provider.replaceChildren()
    for (const item of providers) {
      const option = document.createElement('option')
      option.value = item.id
      option.textContent = item.label
      el.provider.append(option)
    }
    el.provider.value = providers.some((item) => item.id === 'deepseek') ? 'deepseek' : providers[0]?.id
  }

  async function load() {
    const res = await ppx.call('rpa.aiConfigGet', {})
    if (!res?.ok) throw new Error(`${res?.code || 'CONFIG_ERROR'}：${res?.error || '读取失败'}`)
    providers = res.providers || []
    settings = res.settings || {}
    fillProviders()
    fillProvider()
    if (el.path) el.path.textContent = res.config_path || ''
  }

  async function open() {
    if (el.modal) el.modal.hidden = false
    say('')
    try {
      await load()
    } catch (error) {
      say(String(error.message || error), 'error')
    }
  }

  async function save() {
    if (loading) return null
    loading = true
    say('正在保存…')
    try {
      const res = await ppx.call('rpa.aiConfigSave', {
        provider: el.provider.value,
        model: el.model.value,
        base_url: el.baseUrl.value,
        api_key: el.apiKey.value,
      })
      if (!res?.ok) {
        say(`${res?.code || 'SAVE_FAILED'}：${res?.error || '保存失败'}`, 'error')
        return null
      }
      settings = res.settings || settings
      el.apiKey.value = ''
      fillProvider()
      say('配置已保存。', 'ok')
      return res
    } catch (error) {
      say(String(error.message || error), 'error')
      return null
    } finally {
      loading = false
    }
  }

  async function testConnection() {
    const saved = await save()
    if (!saved) return
    say('正在测试连接…')
    try {
      const res = await ppx.call('rpa.aiConfigProbe', { provider: el.provider.value })
      if (!res?.ok) {
        say(`${res?.code || 'PROBE_FAILED'}：${res?.error || '连接失败'}`, 'error')
        return
      }
      say(`连接成功：${res.provider}/${res.model}`, 'ok')
    } catch (error) {
      say(String(error.message || error), 'error')
    }
  }

  el.open?.addEventListener('click', open)
  el.openNav?.addEventListener('click', open)
  el.close?.addEventListener('click', () => { el.modal.hidden = true })
  el.provider?.addEventListener('change', fillProvider)
  el.save?.addEventListener('click', save)
  el.probe?.addEventListener('click', testConnection)
  el.toggleKey?.addEventListener('click', () => {
    const show = el.apiKey.type === 'password'
    el.apiKey.type = show ? 'text' : 'password'
    el.toggleKey.textContent = show ? '隐藏' : '显示'
  })
  return { open, save, testConnection, fillProvider }
}
