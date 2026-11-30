# M114：元素资产面板两处版式修正（冗余章节标题 / 「⋯」菜单落位）

Status: `done`

> 2026-11-26 维护者截图指出两处：①列表上方那行「已有资产」多余、白吃高度；②点分组头
> 右侧的「⋯」后，菜单弹出的位置不对。两者都是纯前端版式问题，不改 RPC、不改数据。

## 根因

| 现象 | 根因 | 取证 |
|---|---|---|
| 「已有资产」白占一行 | `renderElementsPanel` 在资产段前插了一条章节标题，而分组头（`未分组 4`）已经带组名和数量，信息重复 | `main.js` 原 `el.elemBody.append(mk('div','elemHead',elemText('doneHead')))` |
| 「⋯」菜单弹到窗口外 | 菜单是 `position: absolute`，挂在 `.elemLibLayer` 里；那一层在面板底部、高度 0 且 `position: relative` ⇒ 绝对定位原点是**层**，而代码写进去的是 `clientX/clientY`（视口坐标），整体被底栏高度顶下去 | `.elemLibLayer{position:relative;flex:0 0 auto}`（零高）+ `.libMenu{left:0;top:0}` |

数值推演：底栏高 ~440px、面板在窗口底部，点第 2 行按钮（视口 y≈340）时菜单位于
`340 + 面板顶偏移`≈窗口下方 ⇒ 用户看到「点了没反应 / 出现在别处」。

## 改法

1. 删掉资产段前的章节标题与 `ELEM_TEXT.doneHead`（`待补元素` 保留——那一节是另一类东西）。
2. 菜单改 `position: fixed`（与参数面板 fx 菜单同一套做法），落位改「贴触发元素」：
   `libMenuAnchor` 取 `currentTarget/target` 的矩形（拿不到才回落事件坐标），
   `placeLibMenu` 右对齐展开、优先向下、放不下上翻、最后收进视口。
   先入层再量尺寸——菜单高度取决于条目数。

## 判据（`scripts/check_element_library.mjs`，DOM shim 真跑）

- 章节标题等值断言：只允许 `['待补元素']`，且 `main.js` 不再出现 `doneHead`。
- 「⋯」后 `menu.style.left === '1040px'`（按钮右边 1220 − 菜单宽 180）、`top === '366px'`（下沿 362 + 4）。
- 贴底 `top === '626px'`（上翻）、贴右 `left === '1092px'`（视口 1280 收敛）。

## 负向验证（`.harness/spike/negative_m114_menu.py`）

三条注入各精确红一条、无连带全红，逐字节还原后复绿：
左对齐、去掉上翻出口、把章节标题塞回去。md5 `c15e2c7a…` 前后一致。

## 遗留

- 真机观感待维护者在 `ppx dev` 窗口里确认（本机枚举不到编辑器窗口，无法自动截屏）。
- 元素段与分组头之间仍由 CSS 间距分隔；若之后觉得顶部太挤，改 `.elemGroupRow` 的上内边距，不要再加标题行。
