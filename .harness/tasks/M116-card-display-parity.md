# M116：指令卡片展示对标影刀（摘要 token + 断点态）

Status: `done`

> 依据《影刀指令展示机制报告》：最值得借的是「comment 模板 → token 分段 → 卡片摘要 →
> 点击直达参数」这条链；WPF 自绘、像素常量与 Recommend/Comment 模板进 AST 不借。
> 三个切片按序推进，各自全门禁通过后才进入下一片。

## S1：摘要 token 契约（commit `90e55dd`）

- `apps/editor/api/api.py` 新增唯一权威 `_summary_tokens(command, with_)`：
  - manifest 的 `input_schema.x-comment` 用 `%field%` 切成 text/field token；
  - 字段标签走 `field_label`，枚举值走 `x-enum-labels`，模板值截 50 字并留 `fullText`；
  - 未声明模板的旧命令回退「中文标签=枚举中文」，不再露裸键名；
  - `rpa.openFlow` 下发的 action 卡片同时带 `summary` 与 `summaryTokens`。
- 三条高频指令声明模板：`browser.navigate` / `browser.click` / `browser.input`。
- 判据 `tests/contract/test_editor_card_summary.py`（5 条）：模板字段必须已声明、真实
  `openFlow` 路径、长值截断与原文保留、回退标签、组行空 token。
- 负向 `.harness/spike/negative_m116_card_summary.py`：写侧（模板引用未声明字段）/
  读侧（声明了但不读）/ 回退侧（裸键名）三处注入各红一条，逐字节还原后复绿。

## S2：token 直达参数（commit `9db1170`）

- `renderCards()` 把 field token 渲染为 `<button class="sumToken" data-field="…">`，
  点击 `stopPropagation` 后走 `selectCard(card, { openFloat: true, focusField })`；
  `selectCard` 把 `pendingFocusField` 交给 `renderForm()`，展开折叠分组、滚到可见处、
  焦点落进真实控件——异步重画也会补回焦点。
- 判据 `scripts/check_card_summary_ui.mjs`（4 条）用最小 DOM shim 真跑 main.js：
  渲染层 / 点击接线 / 折叠分组聚焦 / CSS 反馈。登记进 `check_all.py`。
- 负向 `.harness/spike/negative_m116_s2.mjs`：button→span、点击不带 focusField、
  去掉键盘焦点样式三处注入各红一条，逐字节还原后复绿。

## S3：断点卡片接运行参数（commit `26e27db`）

- 卡片新增断点按钮（设了常亮、未设悬停显形），点击切换会话内 `breakpoints` Set；
  换流程清空、删节点后按当前卡片剪枝。设断点不写流程文件，不另造调试模型。
- `rpa.startRun(path, breakpoints)` 把 id 去重后追加 `--breakpoints a,b` 给 CLI
  （runtime/CLI 仍是执行期事实源）；`runPaused` 事件点亮卡片 paused 态，`runResumed`
  与终态清除（paused 终态保留停在哪）。
- 判据 `tests/contract/test_editor_breakpoints.py`（2 条，真 handler + 替身子进程）+
  `scripts/check_card_breakpoint_ui.mjs`（4 条 DOM 真跑）登记进 `check_all.py`。
- 负向 `.harness/spike/negative_m116_s3.mjs`：点按钮不切换 / startRun 不带断点 /
  runPaused 不点亮三处注入各红一条，逐字节还原后复绿。

## 基线整理

- `fdcb000` 先把邻座 120+ 未提交文件本地提交成基线（用户选择），不 push。
- `ffbcc0d` 修基线 45 条 ruff 债务；其中 `ruff --fix` 误删 `image_guard.py` 的
  re-export，已恢复并加 `# noqa: F401  # 跨模块 re-export`——自动修复也要负向看后果。

## 证据

S1/S2/S3 各自 `FULL GATE PASSED`；最终门禁 `1358 passed, 20 skipped, 2 xfailed`。
前端 `npx vite build` 两次成功（`dist` 不入库，门禁验产物）。
S4 首次最终门禁里 `test_extension_eof_shuts_host_down_and_removes_endpoint` 子进程
rc=3221226505（0xC0000409）非零，单跑即绿、下一次全门禁 `FULL GATE PASSED`——
属环境偶发，不是本次改动引入。

## S4：元素引用进摘要（用户截图反馈，随后提交）

- 用户截的 `workflows/xiaohongshu/workflow.json` 里第 3/6/8 行摘要只有「在输入 东方财富」
  「点击：左键单击（元素中心）」——ref-only 契约下 `selector` 不在 `with_`，只在
  `elementRefs.selector`；摘要函数只读 `with_`，把操作对象整个丢了。
- `_field_token` 增 `element_refs`：模板字段取引用名；`_summary_tokens` 回退分支把
  elementRefs 摆成首个 token（覆盖 waitFor/hover 这类没声明 `x-comment` 的命令）；
  `openFlow` 构造卡片时传 `node["elementRefs"]`。仍是同一个权威函数，没开第二条摘要路径。
- 真实流程复跑：3→「在小红书输入框1输入东方财富」、5→「AI搜索框关闭按钮 元素状态=可见」、
  6→「点击AI搜索框关闭按钮：左键单击（元素中心）」、8→「筛选按钮（无删选条件） 超时（毫秒）=1000」。
- 判据 +1（模板/回退两条路径都见元素）；负向 3 注入（不传 / 不读 / 回退不摆）各精确红一条，
  另钉一条模板路径期望绿，逐字节还原后复绿。`FULL GATE PASSED`。

## 遗留

- `x-comment` 只铺 3 条高频命令，其余走兼容摘要；不批量改 86 条 manifest。
- 编译诊断仍未带 nodeId，卡片错误态（影刀 ValidationError）需另立切片。
- 真机观感（token chip 在 460px 浮层里是否挤、断点按钮是否顺手）未自动截屏复验。
