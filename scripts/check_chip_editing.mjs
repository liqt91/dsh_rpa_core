// 胶囊编辑器的**代码路径**判据：真实 Range/Selection 的逐格行为留给真机验收。
// 这里守住「没有当前 Selection 时仍使用 savedRange」「撤销接管」「select 不盲加变量」。
import fs from 'node:fs'
import assert from 'node:assert/strict'

const source = fs.readFileSync('apps/editor/gui/src/main.js', 'utf8')
assert(source.includes('if ((!selection && !host.savedRange)'), '无 Selection 时不该直接 fallback 到末尾')
assert(source.includes('if (host.savedRange && host.contains(host.savedRange.startContainer))'), '没优先使用保存的 Range')
assert(source.includes('host.savedRange = range.cloneRange()'), '插入后没有保存新的光标位置')
assert(source.includes("if (event.inputType === 'historyUndo')"), '没有接管 contenteditable 撤销')
assert(source.includes('pushChipUndo(control)'), 'fx 插入没有进撤销历史')
assert(!source.includes("group.label = '变量（字符串）'"), 'select 仍在盲加未分类型变量')
assert(source.includes("const numeric = field.type === 'integer' || field.type === 'number'"), '数字字段没有类型分支')
assert(source.includes("childCompatible = !numeric || child.returns === 'number'"), '数字方法没有按返回类型置灰')
assert(source.includes("row.append(mk('span', 'scopeType'"), '变量树没有右侧类型标签')
assert(source.includes("clipboard.setData('text/plain', text)"), '复制/剪切没有把引用写进剪贴板')
assert(source.includes("host.addEventListener('copy'"), '没有接管胶囊复制')
// 2026-12-08 三处回归的源码契约（真机手感仍要人验）：
// ① 变量树平铺——不再有展开按钮/折叠容器
assert(!source.includes("'scopeExpand'"), '变量树还留着展开按钮（应平铺列出方法）')
assert(!source.includes("'scopeChildren'"), '变量树还留着折叠容器（应平铺列出方法）')
// ② 插入点走字符偏移：Range 会随 blur 重渲染失效，退化后常落在 host 的 offset 0（行首）
assert(source.includes('host.caretRange'), '插入点没有记字符偏移')
assert(
  source.includes('chipRangeFromOffsets(host, host.caretRange.start'),
  '插入时没有按字符偏移重建 Range',
)
assert(source.includes('host.savedRange = chipRangeFromOffsets(host, caret.start, caret.end)'), 'blur 重渲染后没有按偏移恢复光标')
// ③ 块级容器必须递归序列化：textContent 会把胶囊压成不带花括号的纯文本
assert(!source.includes("out += node.textContent || ''"), '块级容器仍在用 textContent 序列化（胶囊会退化成纯文本）')
assert(source.includes('out = serializeChipNodes(chipChildren(node), out)'), '序列化没有递归进块级容器')
// ④ 光标「存完又被盖掉」：输入框失焦时 Chromium 把文档选区收回宿主开头，此时不许记
assert(
  source.includes('if (active && active !== host) return'),
  '失焦时仍会照抄文档选区（光标会被盖成行首）',
)
// ⑤ 连失焦都别发生：fx 按钮与菜单项按下不夺焦点
assert(
  source.includes("parts.fxBtn.addEventListener('mousedown', (event) => event.preventDefault())"),
  'fx 按钮按下会夺焦点，输入框先 blur',
)
assert(
  source.includes("row.addEventListener('mousedown', (event) => event.preventDefault())"),
  '变量行按下会夺焦点，插入前光标就没了',
)
assert(
  source.includes("childRow.addEventListener('mousedown', (event) => event.preventDefault())"),
  '方法行按下会夺焦点，插入前光标就没了',
)
console.log('CHIP EDITING CHECK PASSED (23 source contracts)')
