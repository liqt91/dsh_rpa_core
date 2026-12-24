/* 首页 AI 配置：预设只提供地址，密钥永远由后端保管，前端不回显。 */

export function createAiConfig({ document, ppx, onStatus }) {
  const el = {
    modal: document.querySelector('#aiConfigModal'),
    open: document.querySelector('#aiConfigOpen'),
    openNav: document.querySelector('#aiConfigOpenNav'),
    close: document.querySelector('#aiConfigClose'),
    provider: document.querySelector('#aiConfigProvider'),
    aliasField: document.querySelector('#aiConfigAliasField'),
    alias: document.querySelector('#aiConfigAlias'),
    model: document.querySelector('#aiConfigModel'),
    baseUrl: document.querySelector('#aiConfigBaseUrl'),
    apiKey: document.querySelector('#aiConfigApiKey'),
    toggleKey: document.querySelector('#aiConfigToggleKey'),
    note: document.querySelector('#aiConfigPresetNote'),
    path: document.querySelector('#aiConfigPath'),
    save: document.querySelector('#aiConfigSave'),
    probe: document.querySelector('#aiConfigProbe'),
    customDelete: document.querySelector('#aiConfigCustomDelete'),
    status: document.querySelector('#aiConfigStatus'),
  }
  const NEW_CUSTOM = '__new_custom__'
  let providers = []
  let settings = {}
  let loading = false

  const preset = () => {
    if (el.provider?.value === NEW_CUSTOM) {
      return {
        id: NEW_CUSTOM, custom: true, label: '新建自定义服务', base_url: '',
        model_placeholder: '填写模型 ID', requires_key: false,
        note: '服务必须实现 OpenAI Chat Completions 兼容接口；别名用于下拉展示。',
      }
    }
    return providers.find((item) => item.id === el.provider?.value) || providers[0]
  }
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
    if (el.aliasField) el.aliasField.hidden = !current.custom
    if (el.alias) el.alias.value = current.custom ? (saved.alias || current.alias || '') : ''
    if (el.customDelete) el.customDelete.hidden = !(current.custom && current.id !== NEW_CUSTOM)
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

  function fillProviders(preferred = '') {
    if (!el.provider) return
    const currentId = preferred || el.provider.value
    el.provider.replaceChildren()
    for (const item of providers) {
      const option = document.createElement('option')
      option.value = item.id
      option.textContent = item.label
      el.provider.append(option)
    }
    const create = document.createElement('option')
    create.value = NEW_CUSTOM
    create.textContent = '＋ 新建自定义服务'
    el.provider.append(create)
    const ids = providers.map((item) => item.id)
    el.provider.value = ids.includes(currentId)
      ? currentId
      : (ids.includes('deepseek') ? 'deepseek' : (ids[0] || NEW_CUSTOM))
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
      const current = preset()
      const res = current?.custom
        ? await ppx.call('rpa.aiConfigCustomSave', {
          provider_id: current.id === NEW_CUSTOM ? '' : current.id,
          alias: el.alias.value,
          model: el.model.value,
          base_url: el.baseUrl.value,
          api_key: el.apiKey.value,
        })
        : await ppx.call('rpa.aiConfigSave', {
          provider: el.provider.value,
          model: el.model.value,
          base_url: el.baseUrl.value,
          api_key: el.apiKey.value,
        })
      if (!res?.ok) {
        say(`${res?.code || 'SAVE_FAILED'}：${res?.error || '保存失败'}`, 'error')
        return null
      }
      providers = res.providers || providers
      settings = res.settings || settings
      el.apiKey.value = ''
      fillProviders(res.saved || el.provider.value)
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

  async function deleteCustom() {
    const current = preset()
    if (!current?.custom || current.id === NEW_CUSTOM || loading) return
    loading = true
    try {
      const res = await ppx.call('rpa.aiConfigCustomDelete', { provider_id: current.id })
      if (!res?.ok) {
        say(`${res?.code || 'DELETE_FAILED'}：${res?.error || '删除失败'}`, 'error')
        return
      }
      providers = res.providers || providers
      settings = res.settings || settings
      fillProviders('deepseek')
      fillProvider()
      say('自定义服务已删除。', 'ok')
    } catch (error) {
      say(String(error.message || error), 'error')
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
  el.customDelete?.addEventListener('click', deleteCustom)
  el.toggleKey?.addEventListener('click', () => {
    const show = el.apiKey.type === 'password'
    el.apiKey.type = show ? 'text' : 'password'
    el.toggleKey.textContent = show ? '隐藏' : '显示'
  })
  return { open, save, testConnection, deleteCustom, fillProvider }
}
