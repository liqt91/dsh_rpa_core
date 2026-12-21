// pywebview 页面切换回调守卫：旧页面迟到回执不再炸 Python 线程，当前回调不吞错。
import fs from 'node:fs'
import path from 'node:path'
import { pathToFileURL } from 'node:url'

const ROOT = path.resolve(import.meta.dirname, '..')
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

const { installPpxBridgeGuard } = await import(pathToFileURL(
  path.join(ROOT, 'apps/editor/gui/src/bridgeGuard.js'),
).href)

function fakeWindow() {
  const debug = []
  const target = {
    pywebview: { _returnValuesCallbacks: { call: {} } },
    console: { debug: (...args) => debug.push(args) },
    addEventListener() {},
  }
  installPpxBridgeGuard(target)
  return { target, debug }
}

await check('两个入口都安装桥接守卫', async () => {
  for (const file of ['main.js', 'console.js']) {
    const src = fs.readFileSync(path.join(ROOT, `apps/editor/gui/src/${file}`), 'utf8')
    assert(src.includes("import './bridgeGuard.js'"), `${file} 未安装桥接守卫`)
  }
})

await check('当前页面正常回调照常执行，回调自身异常不被吞', async () => {
  const { target } = fakeWindow()
  const registry = target.pywebview._returnValuesCallbacks.call
  let value = 0
  registry['123'] = (result) => { value = result.value }
  registry['123']({ value: 7 })
  assert(value === 7, '正常回调没有执行')
  registry['456'] = () => { throw new Error('REAL_CALLBACK_ERROR') }
  let message = ''
  try { registry['456']({ value: 1 }) } catch (error) { message = error.message }
  assert(message === 'REAL_CALLBACK_ERROR', '真实回调异常被守卫吞掉')
})

await check('页面刷新后旧 value_id 回执变 no-op 并记 debug，新回调仍可用', async () => {
  const { target, debug } = fakeWindow()
  let oldCalls = 0
  target.pywebview._returnValuesCallbacks.call['789'] = () => { oldCalls += 1 }

  // 刷新会重建整张 pywebview 注册表；旧 Python 线程仍可能拿 789 回传。
  target.pywebview._returnValuesCallbacks = { call: {} }
  installPpxBridgeGuard(target)
  const registry = target.pywebview._returnValuesCallbacks.call
  registry['789']({ value: 'late' })
  assert(oldCalls === 0, '旧页面回调被错误执行')
  assert(debug.length === 1 && debug[0][1] === '789', '迟到回执没有 debug 证据')

  let current = 0
  registry['790'] = () => { current += 1 }
  registry['790']({ value: 'current' })
  assert(current === 1, '刷新后的新回调也不可用')
  registry.__rpaOther = 'unchanged'
  assert(registry.__rpaOther === 'unchanged', '普通注册表属性被改写')
})

let failed = 0
for (const result of results) {
  console.log(`${result.ok ? 'PASS' : 'FAIL'} ${result.name}${result.ok ? '' : ` :: ${result.detail}`}`)
  if (!result.ok) failed += 1
}
console.log(`check_ppx_bridge_guard: ${results.length - failed}/${results.length} 通过`)
process.exitCode = failed ? 1 : 0
