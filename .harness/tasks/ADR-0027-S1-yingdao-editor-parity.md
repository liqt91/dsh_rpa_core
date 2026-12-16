# ADR 0027 / S1：元素编辑器交互对齐影刀

Status: `done`

> 2026-12-15 维护者要求「看捕获元素后的交互，跟影刀对齐；捕获元素和捕获相似元素复用一套
> 编辑窗口」。依据 `rea-yigndao/影刀元素编辑方式报告.md`，落 ADR 0027。

## 1. 缺口

- 相似元素组捕获/详情走独立的简式 `group` 框（780×460、只有多行文本框与校验），
  与单元素层级框的窗口尺寸/动作栏/快捷键/截图区都不一致；
- win32 框缺「重新捕获(F4)」与「保存并继续(F2)」；没有 F2/F4/F6/F7 快捷键（只有 F10）；
- 重捕/转相似把用户刚改的名字/定位丢掉（没有 `EditedSelector` 对应物），Web 兜底重捕
  关闭弹窗后 `dialogCaptureId` 已清空导致点了没反应；
- 校验成功口径是「恰好 1 个」，影刀 `ValidateResult.isSuccess = elementCount > 0`。

## 2. 落地

1. `edit_dialog.py`：新增共用 `_build_action_bar`（重新捕获(F4)/捕获相似元素(F6)/
   校验元素(F7)/保存并继续(F2)/保存/取消），四种形态共用；组客户区同宽同高，
   组内容 = 固定「相似元素组」节点 + 右侧可编辑组 css；全局 watch 线程扩展 F2/F4/F6/F7；
   新增 `edited_snapshot()`、`_on_shortcut`、`_on_recapture_action`、`_try_save(continue_capture)`。
2. `controller.py`：`_handoff_similar`/`_handoff_recapture` 拍快照后 `dismiss`；
   poll 透传 `edited`（similar/recapture）与 `continue`（committed）；
   新增 `_commit_continue_from_dialog`。
3. `api.py` + 前端：`start_capture(carry=...)` / `recapture_element(carry=...)`；
   `capture_poll` 透传 `edited`/`continue`；`main.js` 处理 `recapture` 状态、`committed.continue`、
   重捕/转相似带快照、F2/F4/F6/F7 keydown；`editor.html` 按钮标签带快捷键。
4. `edit_check.py`：单元素成功口径改 `count >= 1`，文案「已找到 N 个元素」。
5. 文档：本任务单、ADR 0027、`element_editing` 标题改「元素编辑器」。

## 3. 验收与门禁

- 全量 `uv run python .harness/scripts/check_all.py` → `FULL GATE PASSED`；
- 负向验证（见当日 memory）：去掉快捷键分派、去掉 carry 透传、把校验成功口径改回
  `count == 1`，三处各自精确红后逐字节还原；
- 真机浏览器/Windows 原生框交互未占机实测，已标待真机确认。

## 4. 续篇 S2（方案 B：组代表路径对齐 `Selector.Path`）

维护者指出组详情窗与单元素详情窗存在「层级 / 属性」差异，选方案 B 彻底对齐：

1. `selector_tree`：`levels_from_path` 透传 `usedClasses`/`classModes`/`compound`/`attrs`，
   `_fragment_for` compound 分支不截断，`compose(levels)` 可逐字重组组 css。
2. `extension/content.js`：成组时记录每层 `applied`，`groupComposePath` canonical 回查
   ≥2 才采用，描述符带 `selector.path`；`group_selector` 新增 `group_path_from_paths`
   静态降级并写入 `selector["path"]`；扩展版本三方同步 `0.17.0`。
3. 界面：`_layout_mode` 改 `desktop → tree → group → simple`，带 path 的组与单元素共用
   层级+属性面（win32 属性栏与 Web `renderElemAttrs` 均加通用属性行 `=` / `*=` / `存在`）；
   `edit_element` 的 group 标记/描述符与形态解耦。
4. 验收：定向 pytest 全绿、三个 node 门禁脚本全绿、ruff 清零、全量 `FULL GATE PASSED`；
   负向注入 6 处（compound 分支、`_layout_mode` 顺序、`groupSelector.path` 写入、
   `show_args["group"]`、Web 属性行、`selector["path"]` 落盘）各自精确红并 md5 还原。
   真机重载 0.17.0 后实测待确认。

## 5. 续篇 S3（相似元素组命中数量对标影刀）

维护者问「影刀在相似元素数量为 1 时怎么处理」：影刀 `ValidateResult.isSuccess = elementCount > 0`、
保存校验不查命中数、`isValidPath` 只要求严格缩窄且保留样本。按此口径调整：

1. `model/capture.py`：组语义 `verifyCount ≥ 1`（0 才拒）。
2. `edit_check.py`：组校验与单元素统一 `count >= 1`，文案「已找到 N 个元素」。
3. `api.py`：编辑/保存复核（`_recheck_group_selector`）改 0 命中才拒、命中 1 个允许保存并回写
   `verifyCount`；捕获成组复核仍拦两样本只命中 1 个，但文案改为诊断指向（校验页签/页面变化）。
4. `edit_dialog.py`：组节点标签去掉「（至少 2 个）」。
5. 验收：定向 pytest 全绿、ruff 清零、负向注入 4 处精确红并 md5 还原、全量 `FULL GATE PASSED`。
   扩展版本不变（仍 0.17.1），无扩展行为改动。

## 6. 续篇 S4（校验命中视觉反馈：多停留 + 闪烁）

维护者：「点击校验元素后，可以在命中的页面上多待一两秒，命中元素的框闪烁下」。

1. `extension/content.js`：`flash` 黄框停留 1.6s → 2.3s，前 2s 用 WAAPI 闪烁 4 下
   （`VERIFY_BLINK_KEYFRAMES`，`clearVerifyFlash` 取消动画）；`preview`/截图仍静态。
2. `capture/desktop_highlight.py`：桌面红框同步 2.3s、前 2s 亮/淡交替 4 次（`_alpha_at`）。
3. `capture/verify.py` docstring、扩展版本三方 0.17.2；`check_verify.mjs` 与桌面单测同步。
4. 验收：定向 pytest / node 门禁全绿、ruff 清零、负向注入 3 处精确红并 md5 还原、全量 `FULL GATE PASSED`。

## 7. 续篇 S5（闪烁期间编辑窗先别看回来）

维护者：「元素编辑器出现太早了，闪烁的 1.6 秒的时候，元素编辑器可以隐藏，效果会好一点」。

1. `edit_check.py`：`FLASH_HOLD_SECONDS=2.3`、`flashed()`、`wait_flash_done()`。
2. `edit_dialog.py`：`_check_worker` 等闪完再交结果回主线程；`api.py::verify_draft` 回 `flashed`。
3. `main.js`：`VERIFY_FLASH_HOLD_MS=2300`，`validateElemDialog` 按 `res.flashed` 等剩余再放回编辑层。
4. 验收：定向 pytest / node 门禁全绿、ruff 清零、负向注入 3 处精确红并 md5 还原、全量 `FULL GATE PASSED`。
   扩展版本不变（仍 0.17.2，扩展侧无改动）。

## 8. 续篇 S6（相似成组失败回编辑框提示）

维护者：「交互上看看有没有优化空间，提示放在哪里更合适」→ 选方案 A：回到编辑框内提示。

1. `controller.py`：`reopen_edit_dialog` 重弹首样本框并清回 editing；`_open_edit_dialog(note=)` 返回 bool。
2. `edit_dialog.py`：`show(note=)` 把原因写进 F7 同款结果条（`_apply_initial_note`）。
3. `api.py::capture_poll`：组失败先回编辑框（原生重开 / Web 回传 preview），浮窗仅兜底。
4. `main.js::pollCapture`：切回首样本会话或重开页面框，框内显示原因。
5. 验收：定向 pytest / node 门禁全绿、ruff 清零、负向注入 4 处精确红并 md5 还原、全量 `FULL GATE PASSED`。
   扩展版本不变（仍 0.17.2，扩展侧无改动）。

## 9. 续篇 S7（2026-12-16，网页闪烁长于编辑窗隐藏）

维护者：「校验元素的时候，网页的闪烁时间应该比元素编辑器的隐藏时间要长」。

1. `extension/content.js`：`VERIFY_FLASH_MS=2800`、`VERIFY_BLINK_ITERATIONS=5`（`5×500=2500ms`），
   两项均严格大于编辑窗隐藏 `2300ms`；扩展三方版本升 `0.17.3`。
2. `main.js` / `edit_check.py` / `verify.py` 只改注释口径，隐藏期常量保持 `2300`。
3. `check_verify.mjs`：V5 期望 `2800 / 5×500`；H1 拆成数值口径 + H1b 关系断言
   （网页总展示、主动闪烁都 > 编辑窗隐藏）。
4. 验收：负向回退总展示 / 闪烁次数均精确红并 md5 还原，全量 `FULL GATE PASSED`。

## 10. 续篇 S8（2026-12-16，browser 校验别走截图驻留分支）

真机：「点校验元素后网页只黄框框一下，没闪烁，约 0.5s 消失」。

1. `edit_check.py`：browser 分支 `want_shot=False`，桌面仍按调用方的 `want_shot`。
   `check_draft` 默认 True 会让扩展走 `flashForShot`（静态框 700ms 自清），掐掉 WAAPI 闪烁。
2. `test_edit_check.py`：同一替身断言 browser/desktop 的 `want_shot` 依次为 `[False, True]`。
3. `check_verify.mjs` H4：钉住 `effective_want_shot` 收口。
4. 验收：还原旧写法精确红后 md5 还原，全量 `FULL GATE PASSED`。

## 11. 续篇 S9（2026-12-16，详情编辑也能重新捕获）

维护者：「编辑元素的时候，也需要可以重新捕获」。

1. `api.py::edit_element`：详情框传 `on_recapture`（拍 `edited_snapshot` → `dismiss` 摘
   on_close → `handoff_recapture(snapshot)` 落 `state='recapture'` 带 `edited`）。
2. `api.py::recapture_element`：详情会话取原资产名作 `replace` 传 `start_capture`；
   会话记 `replace` 允许替换；`_hold_captured` 预填名优先编辑快照；`_do_commit` 同名覆盖
   并保留旧资产分组、改名则写新文件/联动 elementRefs/删旧文件；`element_validate` 放行
   替换原名。
3. `main.js`：`startCapture` 透传 `replace`；详情 Web 兜底框支持 F4 重捕（带当前名字与
   原资产名）；`dialogEditSnapshot` 在 detail 模式也交名字。
4. 验收：`test_capture_carry` + `test_edit_dialog_capture_flow` + `check_element_pick_ui.mjs`
   全绿；负向注入精确红并 md5 还原；全量 `FULL GATE PASSED`。

## 12. 续篇 S10（2026-12-16，网页捕获框左上角显示层级与 id）

维护者：「网页元素捕获的时候，框左上角显示dom层级信息和当前元素的id信息」。

1. `extension/content.js`：纯函数 `capturePathLabel` / `captureIdLabel` /
   `captureOverlayLabel` 生成 `DOM: 根 > … > 当前元素` 与 `ID: 原始 id|（无）`；
   `show()` 把标签锚在框左上角外侧（左沿对齐框外沿、底边贴框顶，顶不下翻下方），
   操作提示保留为第三行；`hideOverlay` 清空标签；`white-space:pre` + 最大宽度。
2. `extension/background.js` / `manifest.json`：版本同步 `0.17.9`。
3. 验收：`check_capture_helpers.mjs`（层级/原始 id/无 id/长链截断）与
   `check_capture_lifecycle.mjs` S13（两行信息 + 提示 + 左上角定位）全绿；
   负向注入 4 处精确红并 md5 还原；全量 `FULL GATE PASSED`。
