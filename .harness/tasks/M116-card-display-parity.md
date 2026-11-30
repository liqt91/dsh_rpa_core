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

## S5：高频指令摘要语序（用户「高频 20 条」拍板）

- 用户问「用 Chrome」这类小词能否推广，还是收益不大。取证：95 条命令仅 3 条有模板；
  抽样回退摘要是「搜索框 超时（毫秒）=1000」「变量名=测试变量 变量值=42」，且
  `direction` / `amount` / `ms` 没进中文标签表会漏裸键名。结论：架构成本已沉没，
  剩下是逐条写文案的内容活；通用连接词规则会造病句（悬停在／把…写入／按下各不同），
  不采用。用户选「高频 20 条」。
- 实际铺 21 条命令（含 `desktop.activateWindow`，见下面对称坑），desktop 与 win32 共用
  同一模板文本：悬停在/等待…变为/滚动到/在…选择/读取…的/截图保存到/把…上传到/
  处理弹窗/点击…/在…输入/按下/激活窗口/设…=/记录日志/读取文件/把…写入文件/
  获取当前时间/等待…秒。
- 纯动词模板（「激活窗口」「获取当前时间」）没有 `%field%`，判据从「必须有占位符」
  放宽成「有字段则必须声明、无字段必须真有文案」，并钉两条纯动词命令防空过。
- ★ `agent_view` 的 divergent 审计把所有 manifest 字段都算进去：只给
  `desktop.win32.activateWindow` 加模板会让 desktop/win32 从 8 组变 9 组红。
  补 `desktop.activateWindow` 同文案后对称回 8 组——**同一语义的后端必须同步加模板**。
- 判据：20+1 条逐字钉死样例摘要（走真实 `openFlow`）；负向
  `.harness/spike/negative_m116_s5_templates.py` 三处注入（文案漂移 / `%field%` 未声明 /
  纯动词形态消失）各精确红一条，另钉一条模板路径期望绿，md5 还原一致。`FULL GATE PASSED`。

## S6：编译错误画到卡片上（对标影刀 `ValidationError`）

- 缺口：`rpa.compileCheck` 只有一整段 `error` 文本。顶栏点「编译」失败后唯一的线索是浮层里
  一段英文，画布上哪一行坏了得自己拿它去找。影刀那条路是 `BlockViewModel.set_ValidationError`
  → 错误 Adorner + 定位浮层：错误**挂在块上**。
- 能力层：`WorkflowCompileError` 增可选 `node_id`；`walk` 在**遍历上下文**兜一层
  「错误没有归属节点就补成当前节点」，下层已归好的不覆盖 ⇒ 归到最深那个节点。
  引用类错误从 `check_reference` 深处抛，那里拿不到 node —— 比给 5 处 raise 逐个加参数稳。
- 接线层：`_compile` 返回 `errors: [{nodeId, message}]`，构造收敛到 `_compile_error`
  一个出口（模型层错误与编译错误共用「空 = 定位不到」的定义，否则改一处只影响一半）。
- 前端：`compileErrors` 表 → 卡片 `.invalid`（**左缘红条**，与「待补元素」的外发光红区分：
  「还没做」和「做了但错了」要采取的动作不同）；错误列表里能定位的做成按钮，点了经
  `selectCard` 选中并滚进视野（不是直接改 `selected`——参数面板得跟着换）。
- 探针实测 7/7 类错误可定位（缺参数 / 未知参数 / 未知引用 / break 越界 / 未知命令 /
  fx 标签 / 重复 id）。模型层校验失败刻意**留空**——瞎指认比不指认更坏。
- 判据：`tests/contract/test_editor_compile_errors.py`（6 类错误 + 诚实性 + 空列表）+
  `scripts/check_card_compile_error_ui.mjs`（渲染 / 接线 / 诚实 / 负向 / 样式）。负向 5 注入
  （删兜底 / 把空值填成 root / 删 class / 删过滤 / 砍红条）各精确命中并逐字节还原。

## S7：摘要 token 按「值从哪来」上色 + 元素类模板全覆盖

- token 增 `tag`：element / variable / expr / python / enum / plain。分类轴与影刀
  `SpanType`（图标 / 文本 / 底色 / 可点击 / 截断，纯视觉）**不同**——我们分的是值的来源：
  排错时第一眼要知道「这一步点的是死选择器还是运行期才定的变量」。
- 判定次序：元素引用（ref-only 下值根本不在 `with_` 里）→ `_exprModes`（运行期唯一真值）
  → 文本形状（`${`）→ 枚举 → 字面量。前端只约束形态 `/^[a-z]+$/`，不在 JS 里抄一份枚举。
- 元素操作类 23 条补 `x-comment`（browser 11 + desktop/win32 各 6；同语义两后端**逐字相同**，
  否则 agent_view 的 divergent 审计会把 8 组合法差异拆成 9 组）。清单从 manifest 自算
  （参数含 elementId/selector 或 resources 声明 `*.element`），不手抄 id —— 手抄的清单在
  新增命令那天就过期。这是守住「卡片会丢操作对象」的那一类，不是推翻 S5「不批量铺」的拍板。
- 判据 +4：tag 全等表、fx 模式优先于文本形状、元素类覆盖率（自维护）、四条语序样例
  （读取 / 写入 / 状态变更 / 带坐标拖动）。负向 4 注入（分类失效 / 删元素分支 /
  前端不拼 class / 去掉形态约束）+ 元素类 2 注入（拿掉模板 / 打乱语序）均精确命中并还原。

## 遗留

- `x-comment` 现铺 47 条（原 24 + 元素类 23），非元素类 48 条仍走兼容摘要；
  低频/调试命令不批量铺（S5 拍板）。
- 编译错误只报**首条**（编译器首错即抛）。影刀能一次列出多个块的问题；要做需把 20 处
  `raise` 改成收集式，会动 CLI 报错行为，属另一个量级。
- 真机观感（token chip 在 460px 浮层里是否挤、断点按钮是否顺手、错误红条是否够显眼）
  未自动截屏复验。
- `.harness/spike/` 下 5 个探针（`probe_compile_errloc` / `fill_element_comments` 与三个
  `nv_*`）留作取证，未进门禁。
