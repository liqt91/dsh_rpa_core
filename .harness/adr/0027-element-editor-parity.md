# ADR 0027：元素编辑器交互对齐影刀（捕获元素与捕获相似元素复用同一窗口）

状态：**定案（2026-12-15 维护者拍板）**

日期：2026-12-15
关联：ADR 0026（相似元素组，窗口归一到本 ADR）、`影刀元素编辑方式报告.md`（6.4.14 实证）、
`影刀相似元素实现报告.md`

## 0. 维护者拍板

> 「看下影刀元素编辑方式报告，看下捕获元素后的交互是怎么样的，跟影刀对齐。影刀的捕获
> 元素和捕获相似元素是复用一套编辑窗口的。」

## 1. 口径来源

以《影刀元素编辑方式报告》为准，捕获后的元素编辑器不是表单弹窗，而是一套固定窗口：

- **同一个窗口**：捕获元素、捕获相似元素（组）以及已入库资产的详情编辑都走同一个
  `SelectorEditorView` 形态；动作栏（重新捕获 / 捕获相似元素 / 校验元素 / 保存并继续 /
  完成 / 取消）和快捷键一致。
- **动作与快捷键（§7）**：F2 保存并继续（仅新建捕获，编辑模式跳过）、F4 重新捕获、
  F6 捕获相似元素、F7 校验；窗口最小化或会话忙碌时忽略。
- **重捕不丢编辑状态（§5.3）**：进入重捕/相似之前把当前编辑的 Selector 写入捕获上下文
  （影刀 `SpyContext.EditedSelector`），新捕获结果与原编辑合并或替换。
- **校验（§6.2）**：后台执行，编辑器先收起 → 屏幕提示「正在校验元素…」→ 高亮/截图 →
  恢复窗口并回调结构化结果；`ValidateResult.isSuccess = elementCount > 0`（**至少命中
  1 个**，不是必须唯一命中），文案 `已找到{0}个元素`。
- **保存（§9）**：名称/分组校验、清理空属性与无效 XPath、保留原 ID；「完成」关会话，
  「保存并继续」保留捕获会话继续抓下一个。

## 2. 决策与落地

1. **一套外壳**：win32 `ElementEditDialog` 的四种形态（网页层级 / 桌面 / 简式 / 相似组）
   共用 `_build_action_bar`（影刀同款动作集合与快捷键标签）。相似组的客户区尺寸、
   组合预览、结果条、截图区与单元素完全一致（`_GROUP_W == _TREE_W`、
   `_GROUP_BASE_H == _TREE_BASE_H`）；组只留一条 css 不被层级勾选改回单点（**§5 修订**：
   带合并代表路径的组改走层级树，与单元素共用层级+属性面；下文「固定不可勾选节点」仅对
   无 path 的旧组/跨 shadow 组保留）。
   组的「捕获相似元素(F6)」按钮保留但禁用（已是组，不再嵌套成组）。
2. **窗口标题与模型**：`build_edit_model` 标题统一为「元素编辑器」；详情仍带「元素详情」。
3. **快捷键全端接线**：win32 沿用全局按键上升沿 watch 线程，除 F10 全局校验外新增
   F2/F4/F6/F7（wparam 带虚拟键码到 `_on_shortcut`；校验进行中一律忽略；组态忽略 F6；
   详情无 `on_save_continue` 所以 F2 天然跳过）；Web 兜底弹窗 `#elemDialog` 同步挂
   F2/F4/F6/F7 keydown 与对应按钮文案，详情禁用态下按键跟随忽略。
4. **编辑快照 carry**：`ElementEditDialog.edited_snapshot()` 交出 `{name, selector, editState}`；
   控制器 `_handoff_recapture` / `_handoff_similar` 先拍快照再收框（`dismiss` 不丢弃首样本），
   poll 报 `recapture` / `similar` 带 `edited`；`rpa.recaptureElement(carry=...)` 与
   `rpa.startCapture(carry=...)` 把快照存进会话，新编辑框的预填名取快照名。
5. **保存并继续**：win32 动作栏新增「保存并继续(F2)」→ 控制器以 `continue=True` 落
   `committed`；`capturePoll` 透传 `continue`，前端刷新资产后立即起下一次捕获。
6. **校验口径**：`edit_check.check_draft` 单元素 `success = count >= 1`（对齐
   `ValidateResult.IsSuccess`），文案改「已找到 N 个元素」；相似组当时仍要求 ≥2（ADR 0026）
   ——**2026-12-15 §C 已修订为 ≥1，对标影刀**。

## 3. 有意不做

- AI 修复（`AutoFixSelector` / `UseAiFixed`）、锚点（F9）、语义校验：本产品尚无对应能力，
  不放假开关；`ValidateSemantic` 继续如实返回 `unsupported`。
- 只读远程元素的本地副本：当前只有本地元素库，无 remote store。
- 「元素预览」独立页签：截图预览沿用校验后展开的截图区；不另做一套平行预览页。
- 修复（F8 / InspectWay.Repair）：无自动修复器，不提供空按钮。

## 4. 门禁

- 新增 `tests/unit/test_edit_dialog_capture_flow.py`（快捷键分派/忙碌忽略/组屏蔽 F6/详情
  屏蔽 F2/快照内容/控制器 recapture+similar+continue）；
- 新增 `tests/contract/test_capture_carry.py`（`start_capture(carry)` 预填名、
  `capture_poll` 透传 edited/continue、`recapture_element` 转发 carry）；
- `check_element_pick_ui.mjs` 增 Web 端 F2/F4/F6/F7 行为用例与共享外壳断言；
  `test_edit_dialog_layout.py` 钉住同宽同高与动作栏 4 处共用；
  `check_similar_capture_button.mjs` 改认共用动作栏。
- 负向注入逐项确认精确红后逐字节还原，全量 `FULL GATE PASSED`。

## 5. §B 修订（2026-12-15，方案 B 拍板）

> 「这是相似元素的详情窗，这是单个元素的详情窗，你看下为啥有层级和属性这块的差异」→ 选方案 B。

差异根因：组资产只存一条 css、没有 `selector.path`，且 `_layout_mode` 里 `group` 优先于
`tree`，组整体绕开层级+属性面。现按影刀 `Selector.Path` 口径彻底对齐：

1. **组代表路径**：`groupBuildSimilar` 成组时逐层记录 `applied`（id/class/attr 及其
   mode/op），经 `groupComposePath` 与 `selector_tree.compose` 同口径重组成 canonical css，
   回查覆盖样本且 ≥2 才采用；describe 回传 `path`，组描述符 `selector = {css, candidates, path?}`。
   静态降级用 `group_path_from_paths`（公共前缀剥 nth + 差异层 tag，止于组末级）。
2. **层级模型**：`levels_from_path` 透传 `usedClasses`（空列表不回退首类）、`classModes`、
   `compound`、`attrs`；`_fragment_for` 的 compound 分支不截断 tag/id/class/nth/attrs，
   `compose(levels)` 逐字重组组 css。
3. **界面统一**：`_layout_mode` 顺序 `desktop → tree → group → simple`，带 path 的组与
   单元素共用层级+属性面；win32 与 Web 属性栏新增通用属性行（`=` / `*=` / `存在`）。
   旧组资产与跨 shadow 组无 path 仍退回 `group` 简面；`edit_element` 的 group 标记/描述符
   与形态解耦（组走层级树仍禁用 F6、校验 ≥2）。
4. 扩展 `0.17.0` 三方同步；门禁：`test_selector_tree` / `test_edit_dialog_layout` /
   `test_editor_group_capture`、`check_similar_group_algorithm.mjs`（用例 1/5/6/10）、
   `check_similar_capture_button.mjs`、`check_element_pick_ui.mjs`（50/50）。

## 6. §C 修订（2026-12-15，相似元素组命中数量口径对标影刀）

> 维护者问「影刀在相似元素数量为 1 的时候是怎么处理的」→ 结论：影刀不设「至少 2 个」门槛，
> 按影刀口径统一。本文 §2.6「相似组仍要求 ≥2」与 ADR 0026 表内 `verifyCount ≥ 2` 由本节取代。

影刀 6.4.14 证据（`reworkx_bundle.js` + 逆向报告）：`buildSimilar` 只校验同标签/公共祖先，
`isValidPath = 命中严格减少且保留全部样本`、`needUnique=false`，构建后不查命中数下限；
编辑校验 `ValidateResult.isSuccess = elementCount > 0`、文案「已找到{0}个元素」；
保存校验 `SelectorValidator` 只查名称 / Path 非空 / XPath 非空 / 属性名，不查命中数；
运行期 `find_all` 命中 1 个即返回长度 1 列表。

修订落地：

1. `model/capture.py::_group_errors`：`verifyCount ≥ 1`（0 才拒；旧记录仍合法）。
2. `edit_check.py`：`check_draft` 组与单元素统一 `enough = count >= 1`，文案「已找到 N 个元素」；
   0 命中仍回「未找到相似元素，请确认页面已打开」。
3. `api.py`：`_recheck_group_selector` 改 `count < 1` 才拒（编辑/保存命中 1 个放行并回写
   `verifyCount`）；捕获成组复核仍保留 `count < 2` 拦截（两个样本成组却只命中 1 个 = 校验页签
   不对/页面已变），但文案改诊断：「成组结果只命中 N 个（两个样本没全命中），可能校验页签不对
   或页面已变化，请重新捕获」，不再说「至少要 2 个」。
4. `edit_dialog.py`：组节点标签「相似元素组（至少 2 个）」→「相似元素组」。

门禁与负向：`test_edit_check`（1 命中通过）、`test_element_group`（1 合法 / 0 拒）、
`test_editor_group_capture`（保存 1 命中回写、0 命中拒绝、捕获复核诊断文案）；
负向注入 4 处（`edit_check` 阈值、模型阈值、`_recheck` 阈值、捕获诊断文案）各自精确红后
md5 逐字节还原。

## 7. §D 修订（2026-12-15，校验命中视觉反馈：多停留 + 闪烁）

维护者：「点击校验元素后，可以在命中的页面上多待一两秒，命中元素的框闪烁下，视觉上让用户知道命中了」。

落地：

1. `extension/content.js`：`flash` 模式黄框由「静态 1.6s」改为「停留 2.3s + 前 2s 闪 4 下」
   （`VERIFY_FLASH_MS=2300` / `VERIFY_BLINK_MS=500` / `VERIFY_BLINK_ITERATIONS=4`，
   keyframes `1 → 0.15 → 1` 用 WAAPI `node.animate`，不受页面 CSP 限制；清场时 `anim.cancel()`）。
   仅非 `persist` 生效：`preview` 驻留与截图（`keepFlash`）保持静态，避免截图拍到淡框。
2. `capture/desktop_highlight.py`：桌面 `flash` 红框同步改为 2.3s 停留、前 2s 每 0.5s
   亮(`200`)/淡(`40`) 交替 4 个周期后常亮收尾，再销毁窗口（`_alpha_at` 纯函数）。
3. `capture/verify.py` 文案同步；扩展版本三方升 `0.17.2`。
4. 门禁：`scripts/check_verify.mjs` 新增 V5（2.3s / 4×500ms / 0.15）与 C4（WAAPI 闪烁接线、
   `anim.cancel()` 清场），旧 `1600` 定时断言改 `VERIFY_FLASH_MS`；`test_desktop_highlight.py`
   新增 `_alpha_at` 曲线与闪烁调用序列单测（4 次 OFF、末次 ON、销毁窗口）。
5. 负向注入 3 处：时长改 1200 → V5 红；删 WAAPI 循环 → C4 红；桌面 `_alpha_at` 恒亮 →
   桌面单测 2 条红；均 md5 逐字节还原。

## 8. §E 修订（2026-12-15，闪烁期间编辑窗先别看回来）

维护者：「元素编辑器出现太早了，闪烁的 1.6 秒的时候，元素编辑器可以隐藏，效果会好一点」。
原实现里编辑器在 `verifyDraft` / 校验回包**一到**就恢复显示，而命中框还要闪约 2.3s，
编辑窗正好把刚闪的命中框盖住。

落地（统一口径 `FLASH_HOLD_SECONDS = 2.3` = 扩展 `VERIFY_FLASH_MS = 2300` = 桌面 `_FLASH_SECONDS`）：

1. `edit_check.py`：新增 `flashed(result, kind)`（有框可闪：browser 命中≥1；桌面须有
   `rect`——`DesktopElementVerifier._flash` 只在 rect 非空时画；图像腿不画）与
   `wait_flash_done(started, result, kind=...)`（按 `FLASH_HOLD_SECONDS - elapsed` 等剩余；
   桌面高亮本身同步阻塞 2.3s，剩余≈0，不叠加；0 命中/报错/取消/无 rect 立即返回）。
2. `edit_dialog.py`：`_check_worker` 记录 `started`，`check_draft` 后调 `wait_flash_done`
   （worker 线程里等，窗口线程照旧泵消息）——结果晚 2.3s 才回主线程恢复编辑框。
3. `api.py::verify_draft`：返回加 `flashed` 布尔（前端据此决定等不等）。
4. `main.js::validateElemDialog`：`VERIFY_FLASH_HOLD_MS = 2300`，记录 `verifyStartedAt`，
   `rpa.verifyDraft` 回来若 `res.flashed` 则 `await setTimeout(remaining)`，之后再走原
   `finally`（`hideToast` + `classList.remove('checking')`）回编辑层并显示结果。

门禁与负向：`test_edit_check`（`flashed`/`wait_flash_done` 矩阵、桌面不叠加等待）、
`test_edit_dialog_capture_flow`（worker 等过再交结果）、`test_editor_group_capture`
（`verify_draft` 的 `flashed`）、`check_verify.mjs` H1（四处数值同口径）/H2（前端等待顺序）/
H3（worker 等待）、`check_element_pick_ui.mjs` 契约下标（`flashed`→等待→finally 放回）与
渲染用例（闪烁期间 `checking` 仍在、提示条未收，timer 到点后才回框）。负向注入 3 处
（main.js 去掉等待、edit_dialog 去掉 `wait_flash_done`、edit_check `flashed` browser 恒 False）
均精确红并 md5 逐字节还原。

## 9. §F 修订（2026-12-15，相似成组失败回编辑框提示）

维护者：「文字不用对齐，就是交互上看看我们的有没有优化空间，提示放在哪里更合适」（选方案 A：回到编辑框内提示）。
原行为：组捕获失败只在桌面浮窗飘「这次没成…」，而转组时首样本编辑框已被 dismiss、失败后不恢复——用户丢失上下文、无处就地重试。

落地：

1. `controller.py`：`_open_edit_dialog(doc, note="")` → bool（原生框不可用返回 False）；新增
   `reopen_edit_dialog(doc, note="")`：清 `_result`、置 `_editing`，重弹首样本框。
2. `edit_dialog.py`：`show(note="")` 存 `_initial_note`，窗口线程 `_apply_initial_note()` 复用
   `_result_static` + `_COLOR_ERROR`（与 F7 校验同控件同错误色），框一开就显示原因。
3. `api.py::capture_poll` failed 分支：组捕获（`groupFrom`）失败时——
   - 原生框重开成功：回 `groupReopened=True`，不再弹浮窗；
   - 原生框不可用（非 Windows）：回 `groupReopen={captureId, preview, reason}` 交前端开页面框，也不弹浮窗；
   - 首样本会话已丢 / 非组失败：仍弹浮窗兜底。
4. `main.js::pollCapture`：`groupReopened` → 切回首样本会话（editing）继续轮询；`groupReopen` →
   `openCaptureDialog(..., note)` 重开页面框，note 显示在框内提示条（错误态）。

浮窗仅兜底：主提示回到与 F7 同一位置，用户可就地改选择器或再点「捕获相似元素」。

门禁与负向：`test_editor_group_capture`（重开传 note 不弹浮窗 / Web 回传 preview / 首样本丢了仍兜底）、
`test_edit_dialog_capture_flow`（reopen 清状态传 note、无原生框返 False、初始 note 落结果条）、
`check_element_pick_ui.mjs`（两条渲染用例：切回首样本会话 / Web 兜底框内显示原因）。
负向注入 4 处（api 失败回显分支、controller reopen、edit_dialog _apply_initial_note、main 切会话）
均精确红后 md5 逐字节还原。

## 10. §D/§E 再修订（2026-12-16，网页闪烁必须长于编辑窗隐藏）

维护者：「校验元素的时候，网页的闪烁时间应该比元素编辑器的隐藏时间要长」。
§7/§8 把网页黄框与编辑窗隐藏都定成 2.3s，边界上编辑窗回来时闪烁正好结束；
§8 的原意是「别盖住刚开始的闪烁」，这里再收一层：**编辑窗回来时最后一下还得在闪**。

落地（编辑窗隐藏不动，只拉长网页侧）：

1. `extension/content.js`：`VERIFY_FLASH_MS=2800`（总展示），`VERIFY_BLINK_ITERATIONS=5`
   （`5×500=2500ms` 主动闪烁）；两项都严格大于 `2300ms`。扩展三方版本升 `0.17.3`。
2. `main.js` / `edit_check.py` / `verify.py` 注释改为「网页更长」口径；
   `VERIFY_FLASH_HOLD_MS` 与 `FLASH_HOLD_SECONDS` 保持 `2300`。
3. 门禁 `check_verify.mjs`：V5 期望改 `2800 / 5×500`；H1 不再叫「四处同口径」，
   新增 H1b 直接断言 `VERIFY_FLASH_MS > VERIFY_FLASH_HOLD_MS` 且
   `VERIFY_BLINK_MS × VERIFY_BLINK_ITERATIONS > VERIFY_FLASH_HOLD_MS`——
   只改任意一侧让它相等/倒挂都必须红。

负向验证：网页总展示与主动闪烁分别回退到 `2300` / `4` 次，H1b 均精确红，
md5 逐字节还原；H2/H3 等待链路不变，无需重注入。

## 11. §D 再修订（2026-12-16，browser 校验别走截图驻留分支）

真机反馈：「点校验元素后网页只黄框框一下，没有闪烁，约 0.5s 就没了」。
链路追到 `edit_check.py::check_draft` 默认 `want_shot=True`：**browser** 校验也申请截图，
扩展据此走 `flashForShot`——静态框 + 700ms 自清，把刚落地的 2.8s / 5 下闪烁整段掐掉
（这与 web 编辑器弹回时机无关，前端等待 2.3s 是对的）。

落地：

1. `edit_check.py`：按 kind 收口 `effective_want_shot = False if browser else want_shot`，
   `verify_element(..., want_shot=effective_want_shot)`。浏览器截图本就不由 verify 回传
   （M47.12 起 host 另走桌面坐标截屏），所以关掉不影响预览；桌面腿保持 True。
2. `test_edit_check.py`：同一替身连续跑 browser / desktop，断言 `want_shot` 依次为
   `[False, True]`——修 browser 时不能顺手把桌面截图预览也关掉。
3. `check_verify.mjs` H4：钉住 `effective_want_shot` 这层收口，防止再被默认 True 吃掉。

负向验证：还原成 `want_shot=want_shot` 时 H4 与 browser 单测都应红，md5 逐字节还原。

## 12. §G 修订（2026-12-16，详情编辑也支持重新捕获）

维护者：「编辑元素的时候，也需要可以重新捕获」。

原实现只有捕获确认框有「重新捕获(F4)」：win32 详情框 `edit_element` 不传
`on_recapture`（按钮不建、F4 空转），Web 兜底详情框 `showElemDialog(mode='detail')`
也把按钮禁用；且详情没有捕获会话可提交，重捕后若按普通新建走会撞同名资产。

落地：

1. `api.py::edit_element`：详情框传 `on_recapture`——先取 `edited_snapshot()`，再
   `dialog.dismiss()`（摘掉 `on_close`，不把重捕当取消），由 `_EditSession.handoff_recapture`
   落 `state='recapture'` 带 `edited`；`capture_poll` 既有 recapture 分支原样透传。
2. `api.py::recapture_element`：识别详情会话（`kind == 'edit'`）把原资产名作为 `replace`
   传给 `start_capture`；新捕获会话记 `replace` 且允许覆盖；`_hold_captured` 预填名优先
   用编辑快照（被清空才退回原资产名）；`_do_commit` 提交时同名覆盖原资产（保留旧资产
   分组归属），改名则写新文件、联动 `elementRefs`、再删旧文件；`element_validate` 同步
   放行「替换原资产名」不报 NAME_TAKEN。
3. `main.js`：`startCapture` 透传可选的 `replace`；详情 Web 兜底框提供
   `recapture: startCapture(null, false, null, carry, 原资产名)`；`dialogEditSnapshot`
   在 `detail` 模式也交出当前名字；快捷键注释更新（详情保留 F4，F2/F6 仍忽略）。
4. `edit_dialog.py` 仅更新注释（详情回调为空不建按钮不变，传了 on_recapture 就建）。

门禁：`test_capture_carry`（详情重捕交快照、同名覆盖保留分组、改名搬迁并改引用）、
`test_edit_dialog_capture_flow`（详情 F4 可用/F2 仍跳过）、`check_element_pick_ui.mjs`
（详情 Web 框 F4 带名字与 replace 起捕获；桌面详情 recapture 态走 recaptureElement）。
负向注入逐项精确红后 md5 还原，全量 `FULL GATE PASSED`。

## 13. §H 网页捕获框左上角显示层级与 id（2026-12-16）

维护者：「网页元素捕获的时候，框左上角显示 dom 层级信息和当前元素的 id 信息」。

1. `extension/content.js` 纯函数区新增 `capturePathLabel` / `captureIdLabel` /
   `captureOverlayLabel`：层级按 `tag#原始id`（无 id 用 `tag.首个class`）从根拼到当前
   元素，超过 6 层保留首两级 + `…` + 尾 4 级（当前元素永远在末尾可见）；id 行展示
   页面原始 id（不做定位用的稳定性过滤），无 id 显示 `（无）`。标签两行
   `DOM: …` / `ID: …`，操作/诊断提示保留在第三行（`setHint` 只改提示行不丢元素信息）。
2. `show(el)`：标签改为贴框**左上角外侧**——左边与框外沿对齐、底边压框顶，顶不下时
   翻到元素下方；`white-space:pre` 保留多行并限制最大宽度。`hideOverlay` 清空标签信息。
3. 扩展三方版本升 `0.17.9`。
4. 门禁：`check_capture_helpers.mjs` 增加层级/原始 id/无 id/长链截断断言；
   `check_capture_lifecycle.mjs` 新增 S13（DOM 层级行、ID 行、操作提示行、标签相对
   框左上角定位）。负向注入 4 处精确红并 md5 逐字节还原；全量 `FULL GATE PASSED`。
