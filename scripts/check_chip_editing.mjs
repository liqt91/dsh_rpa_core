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
console.log('CHIP EDITING CHECK PASSED (7 source contracts)')
