// M116-S3 负向验证：断点按钮接线 / startRun 传参 / paused 状态三处注入。
import fs from 'node:fs'
import path from 'node:path'
import { spawnSync } from 'node:child_process'

const ROOT = path.resolve(import.meta.dirname, '..', '..')
const MAIN = path.join(ROOT, 'apps/editor/gui/src/main.js')
const CHECK = path.join(ROOT, 'scripts/check_card_breakpoint_ui.mjs')
const main0 = fs.readFileSync(MAIN, 'utf8')
if (main0.includes('// NEG')) throw new Error('哨兵命中：源文件已有注入残留')

const anchors = [
  '        toggleBreakpoint(card)\n',
  '      breakpoints: [...breakpoints],\n',
  '        RUN.pausedAtNode = paused\n',
]
for (const anchor of anchors) {
  const count = main0.split(anchor).length - 1
  if (count !== 1) throw new Error(`锚点不唯一（${count}）：${anchor.trim()}`)
}

function expectRed(name) {
  const r = spawnSync(process.execPath, [CHECK], { cwd: ROOT, encoding: 'utf8' })
  const out = (r.stdout || '') + (r.stderr || '')
  if (r.status === 0) throw new Error(`${name}: 注入后仍绿\n${out}`)
  const fails = out.split('\n').filter((line) => line.startsWith('FAIL '))
  if (!fails.length) throw new Error(`${name}: 红了但没有 FAIL 行\n${out}`)
  console.log(`[RED ] ${name} — ${fails[0]}`)
}

try {
  fs.writeFileSync(MAIN, main0.replace('        toggleBreakpoint(card)\n', '        // NEG 不切断点\n'))
  expectRed('交互侧：点按钮不切换断点')

  fs.writeFileSync(MAIN, main0)
  fs.writeFileSync(MAIN, main0.replace('      breakpoints: [...breakpoints],\n', '      // NEG 不送断点\n'))
  expectRed('接线侧：startRun 不带断点')

  fs.writeFileSync(MAIN, main0)
  fs.writeFileSync(MAIN, main0.replace('        RUN.pausedAtNode = paused\n', '        // NEG 不标暂停节点\n'))
  expectRed('状态侧：runPaused 不点亮卡片')

  fs.writeFileSync(MAIN, main0)
  const green = spawnSync(process.execPath, [CHECK], { cwd: ROOT, encoding: 'utf8' })
  if (green.status !== 0) throw new Error(`还原后未复绿\n${green.stdout}`)
  console.log('[GREEN] 三处还原后判据复绿')
} finally {
  fs.writeFileSync(MAIN, main0)
}
