# M115：还原窗口后节点详情浮层被遮挡（resize 后重新夹回视口）

Status: `done`

> 2026-11-27 维护者实测：**最大化窗口 → 把「指令编辑窗口」（节点详情浮层 `#nodeFloat`）
> 拖到最右侧 → 还原（取消最大化）**，浮层被遮挡。
> 不是层级问题，是**坐标还停在最大化时的视口**里。

## 根因

浮层是 `position: fixed` + 像素 `left/top`（`setFloatPos`）。fixed 元素不跟着视口缩放：

- 最大化时视口 1920，拖到最右 ⇒ `left ≈ 1448`（1920−460−12）；
- 还原成 1280 ⇒ `left` 仍是 1448，浮层整块落在新视口右侧之外；
- 而夹取只在「打开」与「拖动」时做（`openNodeFloat` / `bindNodeFloatDrag`），
  **窗口尺寸变化没有任何人重算**，于是它一直待在视口外，看着就是「被画布/窗口边挡掉、抓不回来」。

## 改法（`main.js`）

- 新增 `clampFloatIntoView()`：按当前 `left/top` 再走一遍 `setFloatPos`——还在视口里就原地不动
  （`setFloatPos` 只往下夹），出去了就夹回来。
- 新增 `bindNodeFloatResize()`，在启动时单独绑 `window.resize`：
  不依赖拖拽用的头部节点，也不进 `bindBottomDock` 的「tab/panel 数量对不上就 return」守卫。
  绑之前先 `typeof window === 'undefined'` 兜一下——`check_element_pick_ui` 那套最小 shim
  **只给 document、不给 window**，启动期直接引用 window 会让它 43 条全红（本轮全门禁当场抓到）。
- 两道前置跳过：浮层关着（`hidden === true`）不摆位置；视口退化成 0×0（个别宿主最小化会这么报）
  时不算边界——否则会被甩到左上角，还原后「夹得住」就再也回不到原处。

## 判据（`scripts/check_param_form_ui.mjs`，同一 check 内四段）

shim 的 rect 固定 100×20，所以期望值是 `视口宽−100−12` / `视口高−20−12`：

1. 夹得住时 resize 不许挪位置：`setFloatPos(200,240)` + resize ⇒ 仍 200/240。
2. 最大化 1920×1080 拖到右下 ⇒ 1808/1048。
3. 还原 1280×800 ⇒ **1168/768**（不夹就是 1808/1048）。
4. 0×0 退化视口 ⇒ 保持 1168/768。
5. 关着 + 240×200（上限 128/168，真能挤动它）⇒ 保持 1168/768。

## 负向验证（`.harness/spike/negative_m115_float_resize.py`）

四条注入，各自红在**对应的那句断言**上（同一个 check 里五条断言，只看 check 名不够）：

| 注入 | 红在哪句 |
|---|---|
| 拆掉 `window.resize` 监听 | 还原后仍在视口外：left=1808px |
| 拆掉 `hidden` 守卫 | 浮层关着也被 resize 摆了位置：128px,168px |
| 每次 reset 到左上角 | 视口没变小也把浮层挪了：12px,64px |
| 去掉 0×0 守卫 | 0×0 视口把浮层甩到左上角了：12px,12px |

逐字节还原（md5 `17445bdd…`）+ 复跑复绿。

## 遗留

- 真机观感仍待维护者在 `ppx dev` 里复验（本机枚举不到编辑器窗口，无法自动截屏）。
- 只夹浮层；`libMenu` / fx 菜单是瞬态层（点外面就收），不做 resize 处理。
