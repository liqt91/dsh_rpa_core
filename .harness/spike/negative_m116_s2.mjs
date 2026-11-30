// M116-S2 负向验证：token 渲染 / 点击接线 / 样式反馈三处注入，逐字节还原。
import fs from 'node:fs'
import path from 'node:path'
import { spawnSync } from 'node:child_process'

const ROOT = path.resolve(import.meta.dirname, '..', '..')
const MAIN = path.join(ROOT, 'apps/editor/gui/src/main.js')
const CSS = path.join(ROOT, 'apps/editor/gui/src/style.css')
const CHECK = path.join(ROOT, 'scripts/check_card_summary_ui.mjs')
const main0 = fs.readFileSync(MAIN)
const css0 = fs.readFileSync(CSS)

if (main0.includes('// NEG') || css0.includes('/* NEG */')) {
  throw new Error('哨兵命中：源文件已有注入残留')
}

const anchors = [
  [main0, "        const chip = mk('button', 'sumToken', token.text)\n", 'button chip'],
  [main0, '          selectCard(card, { openFloat: true, focusField: token.field })\n', 'focusField'],
  [css0, '.card .sumToken:focus-visible { outline: 2px solid var(--info); outline-offset: 1px; }\n', 'focus css'],
]
for (const [buf, anchor, name] of anchors) {
  const count = buf.toString('utf8').split(anchor).length - 1
  if (count !== 1) throw new Error(`${name} 锚点不唯一：${count}`)
}

function expectRed(name) {
  const r = spawnSync(process.execPath, [CHECK], { cwd: ROOT, encoding: 'utf8' })
  const out = (r.stdout || '') + (r.stderr || '')
  if (r.status === 0) throw new Error(`${name}: 注入后仍绿\n${out}`)
  const fails = out.split('\n').filter((line) => line.startsWith('FAIL '))
  if (fails.length !== 1) throw new Error(`${name}: 期望单条失败，实得 ${fails.length}\n${out}`)
  console.log(`[RED ] ${name} — ${fails[0]}`)
}

try {
  fs.writeFileSync(
    MAIN,
    main0.toString('utf8').replace(
      "        const chip = mk('button', 'sumToken', token.text)\n",
      "        const chip = mk('span', 'sumToken', token.text) // NEG\n",
    ),
  )
  expectRed('渲染侧：button 改 span')

  fs.writeFileSync(MAIN, main0)
  fs.writeFileSync(
    MAIN,
    main0.toString('utf8').replace(
      '          selectCard(card, { openFloat: true, focusField: token.field })\n',
      '          selectCard(card, { openFloat: true }) // NEG\n',
    ),
  )
  expectRed('接线侧：点击不再带 focusField')

  fs.writeFileSync(MAIN, main0)
  fs.writeFileSync(
    CSS,
    css0.toString('utf8').replace(
      '.card .sumToken:focus-visible { outline: 2px solid var(--info); outline-offset: 1px; }\n',
      '/* NEG */\n',
    ),
  )
  expectRed('样式侧：去掉键盘焦点规则')

  fs.writeFileSync(MAIN, main0)
  fs.writeFileSync(CSS, css0)
  const green = spawnSync(process.execPath, [CHECK], { cwd: ROOT, encoding: 'utf8' })
  if (green.status !== 0) throw new Error(`还原后未复绿\n${green.stdout}`)
  console.log('[GREEN] 三处还原后判据复绿')
} finally {
  fs.writeFileSync(MAIN, main0)
  fs.writeFileSync(CSS, css0)
}
