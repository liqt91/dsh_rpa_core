// 「捕获相似元素」入口的跨端契约（ADR 0026 / S6.2，进默认门禁）。
//
// 覆盖用户实际走的那条路：Windows 上确认框由 capture_kit 的 win32 框接管，
// 非 Windows 才走 #elemDialog 兜底——两边都必须有按钮，且组态不能再成组。
// 行为层（点按钮不丢首样本会话）由 tests/unit/test_similar_handoff.py 真跑。
// gui/dist/ 被 ignore，干净 clone 没有产物，故只验源码两端 id 相等，不验 dist。
import fs from 'node:fs'
import path from 'node:path'

const ROOT = path.resolve(import.meta.dirname, '..')
const read = (rel) => fs.readFileSync(path.join(ROOT, rel), 'utf8')
const results = []
const check = (name, fn) => {
  try {
    fn()
    results.push({ name, ok: true })
  } catch (error) {
    results.push({ name, ok: false, detail: String(error.message || error) })
  }
}
const has = (text, needle, label) => {
  if (!text.includes(needle)) throw new Error(`${label} 缺少：${needle}`)
}
const countIs = (text, needle, expected, label) => {
  const actual = text.split(needle).length - 1
  if (actual !== expected) throw new Error(`${label}：${needle} 出现 ${actual} 次，期望 ${expected}`)
}

const win = read('src/rpa_core/capture_kit/edit_dialog.py')
const ctrl = read('src/rpa_core/capture_kit/controller.py')
const api = read('apps/editor/api/api.py')
const group = read('src/rpa_core/capture_kit/group_selector.py')
const html = read('apps/editor/gui/editor.html')
const main = read('apps/editor/gui/src/main.js')

check('win32 确认框有独立按钮 id 与让出控制权的方法', () => {
  has(win, '_ID_SIMILAR = 212', 'edit_dialog.py')
  has(win, 'def dismiss(self)', 'edit_dialog.py')
  has(win, 'self._on_close = None', 'edit_dialog.py')
})

check('win32 四种形态共用同一条动作栏放「捕获相似元素(F6)」', () => {
  // 影刀捕获元素与捕获相似元素复用一套编辑窗口：按钮只在共用动作栏里建一次。
  countIs(win, '"BUTTON", "捕获相似元素(F6)"', 1, 'edit_dialog.py')
  countIs(win, 'self._build_action_bar(hwnd', 4, 'edit_dialog.py')
  has(win, 'if self._on_capture_similar is not None:', 'edit_dialog.py')
  has(win, 'if self._group:', 'edit_dialog.py')
  has(win, 'win32gui.EnableWindow(btn, False)', 'edit_dialog.py')
})

check('控制器交回状态而不是丢弃首样本', () => {
  has(ctrl, 'def _handoff_similar(self)', 'controller.py')
  has(ctrl, 'dialog.dismiss()', 'controller.py')
  has(ctrl, '"state": "similar"', 'controller.py')
  has(
    ctrl,
    'on_capture_similar=self._on_capture_similar or self._handoff_similar',
    'controller.py',
  )
})

check('组态确认框不再提供成组按钮', () => {
  has(ctrl, 'doc.get("elementKind") == "group"', 'controller.py')
})

check('RPC 接住 similar 状态与 group_from 入参', () => {
  has(api, 'elif state["state"] == "similar"', 'api.py')
  has(api, 'payload["groupFrom"] = capture_id', 'api.py')
  has(api, 'group_from: str | None = None', 'api.py')
  has(api, '"groupFrom": group_from', 'api.py')
})

check('组资产留一条 selector + 合并代表 path（ADR 0027 §B）', () => {
  const at = group.indexOf('def group_document(')
  if (at < 0) throw new Error('group_selector.py 缺少 group_document')
  const tail = group.slice(at)
  has(group, '"elementKind": "group"', 'group_selector.py')
  has(group, '"captureSamples": 2', 'group_selector.py')
  has(tail, 'path: list[dict[str, Any]] | None = None', 'group_selector.py')
  has(tail, 'selector["path"] = [dict(entry) for entry in path]', 'group_selector.py')
  has(group, 'def group_path_from_paths(', 'group_selector.py')
})

check('非 Windows 兜底弹窗有同形态按钮', () => {
  countIs(html, 'id="elemDialogSimilar"', 1, 'editor.html')
  has(main, "captureSimilar: '捕获相似元素'", 'main.js')
  has(main, 'dialogSimilar = options.similar || null', 'main.js')
  has(main, "res.state === 'similar'", 'main.js')
  has(main, 'group_from: groupFrom || null', 'main.js')
  has(main, "preview.elementKind === 'group' ? null : (carry) => startCapture", 'main.js')
})

check('兜底按钮的 id 在 HTML 与 JS 两端相等', () => {
  // apps/editor/.gitignore 忽略 gui/dist/，干净 clone 没有产物可查——只验源码双端接线，
  // 否则这条判据在本机能过、CI 上因目录不存在而红（假绿/假红都不行）。
  const id = 'elemDialogSimilar'
  countIs(html, `id="${id}"`, 1, 'editor.html')
  countIs(main, `querySelector('#${id}')`, 1, 'main.js')
})

const failed = results.filter((item) => !item.ok)
for (const item of results) {
  console.log(`${item.ok ? '  ok  ' : ' FAIL '} ${item.name}${item.detail ? ` — ${item.detail}` : ''}`)
}
console.log(`SIMILAR CAPTURE BUTTON CHECK ${results.length - failed.length}/${results.length}`)
process.exit(failed.length ? 1 : 0)
