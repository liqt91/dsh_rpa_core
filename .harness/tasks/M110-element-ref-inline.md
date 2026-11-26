# M110：元素引用就地化（字段内展示/解除/换绑）

Status: `done`

> 起因：维护者看 M109 浮层截图反馈「引用元素的设置看着好别扭：一是选择元素的地方是个窄条，
> 二是除了选择元素，还有个绑定元素，这两个重复了」。

## 取证结论（先读后问）

1. **窄条不是设计，是 CSS 类名撞车**：`buildElemPick()` 的 `<select class="elemPick">`
   （main.js:982）与元素库资产行的 `<input type="checkbox" class="elemPick">`（main.js:2826）
   同名。全局 `.elemPick { width:15px; height:15px }`（style.css:904）把参数下拉压到 15px 高，
   文字裁成「A…」。
2. **重复的是展示，不是功能**：同一份 `nodeRefs[field.key]` 出现三处——顶部 `buildRefPanel()`
   的 `selector → 元素名` + 解除、字段内 `.refBoundValue` 的「已引用元素」、字段内下拉的
   「换一个元素…」。功能分别是解除/提示/换绑，但元素名写了两遍。
3. **连带真 bug**：`isDirty()` 只比 `fields` 值、`pendingUnbinds`、`exprModes`、`outputs`，
   没有引用基准快照 ⇒ 下拉换绑只改 `nodeRefs`，保存按钮一直是灰的（点了等于白点）。

## 取舍（维护者拍板）

- **字段内就地**：删顶部引用面板；字段里一行「元素名 + 更换 + 解除」，换绑下拉平时收起。
- 顶部另给「未在当前参数表中」小兜底区，只放 manifest 找不到字段的旧引用，保证不隐身
  （M72 的老问题：引用看不到 → 元素删不掉）。
- 记录：维护者只选了合并位置；窄条修复与换绑算脏是取证后发现的缺陷，随本单一起收。

## 改动

- `apps/editor/gui/src/main.js`
  - 新增 `savedRefs` / `resetRefs()` / `refsDirty()`；`isDirty()` 接入引用比较；
    `selectCard` 三处、保存成功后、`revertParams()` 都走 `resetRefs()`。
  - `buildElemPick()` 换类名 `elemRefPick`，去掉 `data-key`（认隐藏 input 的落盘值），
    支持 `hidden` 参数；换绑时 `nodeRefs` 写入 + 清解除标记 + 判脏。
  - `buildControl()` 引用态改成 `refBoundRow`：`◈ 元素名` + `更换`（展开下拉）+ 解除；
    待解除态给「撤销解除」就地入口；说明文案不再重复元素名。
  - `buildRefPanel()` → `buildOrphanRefs()`，只收 `!known.has(param)` 的引用，挂表单末尾。
- `apps/editor/gui/src/style.css`
  - 删 `.refBoundValue`；新增 `.refBoundRow` / `.refBoundName` / `.refSwapBtn` /
    `.refPending` / `.refOrphanPanel`；按钮命中区 ≥24px。
  - `.field .elemRefPick` 显式 `width:100%; height:28px`，与元素库 checkbox 的 `.elemPick`
    彻底分开；两边尺寸都进判据。
- 判据：`scripts/check_param_form_ui.mjs` 14→18（渲染/行为 4 条）；
  `scripts/check_element_pick_ui.mjs` 44→45（样式层类名/尺寸 + 契约层重写）；
  `scripts/check_element_library.mjs` 那条改按字段内 `refBoundRow` 找。
- 负向：`.harness/spike/negative_m110.py`，11 组注入全命中、组内级联允许、组外零红，
  md5 前后一致（`5cd3f791...`）。

## 遗留

- **实机未验证**：本会话 PPX 窗口仍起不来（`ppx dev` 写 `%APPDATA%\...\.instance.lock`
  被拒）。真窗口首跑看三件事：元素名+两个按钮在 460px 浮层里是否挤、换绑下拉展开后
  是否被 `.nodeFloat` 的 `overflow` 裁掉、孤立引用兜底区是否出现在预期位置。
- 引用行的 `更换` 按钮目前只切换下拉显隐，没有做「点外部自动收起」。
- 浮层位置仍不持久化（M109 遗留，未在本次范围）。
