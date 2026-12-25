# M139：设计期 AI 工作流编排

Status: `wip`

拍板：2026-12-17 维护者「好的，按序推进」。
依据：`.harness/adr/0028-ai-workflow-builder.md`；BACKLOG「AI 按自然语言生成流程（设计期）」。
推进方式：插入推进，不改 STATE 中既有 active_*，不打乱 M132～M135 指令对标排期。

## 目标与硬边界

做一条「自然语言 → 受限草稿 → 交互补全 → 校验审阅 → 确定性运行」的通用链路。
AI 只在设计期，正式运行不生成代码；引擎不得出现雪球/小红书等站点特判。

- 新包 `ai_assist` 只依赖 model/catalog/compiler；runtime 不反向依赖。
- 普通搭建采用一次范围授权，危险动作仍默认拒绝。
- 元素生成时使用中文语义名；缺元素、缺路径、业务歧义分别进入未决状态。
- 假模型仅测试通用引擎，不给每个业务流程写剧本；真假校验边界不得倒置。

## S1：契约与生成（离线）

### 实现

1. `GoalSpec`：目标、输入、输出字段、过滤/排序、展开、分页/去重、保存格式、假设。
2. `AcceptanceSpec`：结构化谓词、输出结构、必要证据和不可降级条件。
3. `CapabilityPackage`：catalog digest、任务裁剪卡片、当前上下文、元素摘要、环境、授权与输出契约。
4. `WorkflowDraft`：GoalSpec + AcceptanceSpec + workflow + element_requests + unresolved。
5. `ElementRequest`：中文名、单/组、用途、角色/文本线索、capture_after。
6. Provider 协议与 FakeModelProvider：按 `(mode, goal)` 返回原文或异常，记录请求；未知场景和超出剧本硬失败。
7. 真实校验：JSON → Draft Schema → digest → 授权 → Workflow 模型 → 元素/引用补充检查 → compiler。
8. 有界修复：真实错误回喂，默认最多 2 轮；超过剧本或上限不得继续调用。

### 验收

- 合法草稿包含中文字段/元素、展开先于采集和可执行验收条件，真实 compiler 通过。
- 编造命令、参数、元素、裸 selector、额外字段、错 digest 分别被明确拒绝。
- 坏 JSON、Provider timeout/cancel 不得伪装成成功草稿。
- 首次非法、二次合法可修复；连续非法到上限停止；未知场景直接失败。
- 负向注入证明每个新增校验会红、红在预期错误码；逐字节还原后复绿。

## S2：授权与补全（离线页面状态机）

### 实现

1. `BuildGrant`：站点、动作类别、预算、时限和一次授权记录；默认拒绝未列动作。
2. `RunScope`：sessionId、tabId、allowed_origins；禁止活动页兜底。
3. 搭建状态机与未决项：起始页、捕获、试走、探索、澄清、ready。
4. 假浏览器：显式页面/元素/动作状态表，记录 tab、前台页、命中数和操作事件；不在表内不得成功。
5. 分阶段捕获：校验 capture_after 和元素状态；已知步骤试走后检查后置谓词。
6. 连续无进展、快照失效、目标变化和效果未知均停止；不得盲重试。

### 验收

- 无页面/无元素冷启动，经一次授权完成打开、捕获、试走和采集，最终 ready。
- 普通动作不重复确认；跨域、新标签、提交、上传、下载在执行前拒绝且事件为零。
- 面板未展开时捕获选项不得通过；索引/文本变化不得点击旧目标。
- 前台是另一页面时，截图和提示仍只绑定目标 tabId。
- 连续无进展到预算停止；部分展开失败不得按完成验收。
- 对授权、状态迁移和清理分别做精确负向验证并还原。

## S3（后续，不在本切片冒充完成）

真实 Provider、GUI 审阅与原子保存、有界探索、运行元数据/证据、雪球和小红书实机验收。
后续再做 AST 模板、录制/演示、AI 修复与漂移巡检。

## 通用证据与欠账

- 每片跑相关 pytest、ruff、architecture 及新增检查；可用时补全 `FULL GATE PASSED`。
- 2026-12-17 前置截图/提示改动已有定向 JS 判据和负向证据，但全门禁被安全策略拦截未跑成，
  不得写成已通过；恢复环境后优先补跑。
- 测试只使用虚构站点的通用状态机，真实业务流程走编译/运行验收，不重绑项目门禁。

## S1/S2 实施证据（2026-12-17）

- 新增 `ai_assist`：contracts/provider/generator/build；S1 假 Provider→真实 Draft/AST/compiler，
  S2 真实 Grant/Scope/状态机→显式假页面；`architecture.md` 已同步依赖方向。
- `test_ai_assist_s1.py` 16 条：合法/未决状态、10 组错误码、有界修复、未知场景、Provider 异常；
  `test_ai_assist_s2.py` 9 条：冷启动、一次授权、前置捕获、快照/范围/预算/后置条件。
- 合计 25 条通过；ruff、architecture、tasks、docs、ledger 全绿。
- 负向：S1 放行未知命令（2 条红）/裸 selector（1 条红）；S2 放行未授权动作（1 条红）/
  忽略无进展（1 条红），均逐字节还原复绿，md5 一致。
- 全门禁仍未恢复；本证据不冒充 `FULL GATE PASSED`。

## S3 Provider 切片（2026-12-17）

- 新增 `real_provider.py`：OpenAI 兼容 `/chat/completions`、固定 JSON 输出、SecretStr、无自动重试；
  提示词只带允许命令、Draft Schema 和安全环境白名单，真实错误不吞响应体或密钥。
- `test_ai_assist_provider.py` 12 条通过（含 Kimi/DeepSeek 环境预设与 base_url 覆盖）；负向注入「发送全部能力」和「忽略缺失配置」后对应判据精确变红，
  已 md5 还原。S1/S2/Provider 合计 37 条测试与 ruff 全绿。
- 使用传输替身，**真实模型 API 未调用**；编辑器、探索/证据和实机验收仍未开始。
- 开发期环境：Kimi 用 `MOONSHOT_API_KEY` + `KIMI_MODEL`（默认 `https://api.moonshot.cn/v1`），
  DeepSeek 用 `DEEPSEEK_API_KEY` + `DEEPSEEK_MODEL`（默认 `https://api.deepseek.com`）；
  可用 `*_BASE_URL` 覆盖，模型 ID 不写死。Kimi Code 订阅与开放平台 API 额度不直接等同。

## 本地配置文件切片（2026-12-17）

- 新增 `config.py`：`load_settings` + `resolve_provider`（字段级优先级 环境变量 > 本地文件 > 预设默认）
  + `probe`（最小 ping，异常统一分类，输出只回显模型名不回显密钥）；缺配置列出补齐来源、不打印密钥值。
- 仓库入库模板 `ai_assist.local.example.json`（占位、无密钥）；实际 `ai_assist.local.json` 加入 `.gitignore`，
  已 `git check-ignore` 确认不会入库。模板下划线注释字段由加载器忽略。
- `cli.py` 新增 `ai check-provider <kimi|deepseek> [--config PATH]`，延迟导入 `ai_assist`，
  空配置实测报 `missing_credentials` 且列出变量名与配置字段、不泄露值。
- `test_ai_assist_config.py` 15 条通过（加载/格式、三处优先级、混合来源、缺配置、探测成功与三类传输异常）；
  负向注入「文件反盖环境变量」仅优先级用例红、注入「错误里回显密钥」仅遮盖用例红，均 md5 还原复绿。
- AI 编排合计 48 条测试、ruff、architecture、tasks/docs/ledger 全绿。
- 仍用传输替身，**真实模型 API 未调用**；GUI 审阅与实机验收未开始；全门禁未恢复。

## S3 有界探索切片（2026-12-17）

- 新增 `explore.py`：`ExplorationController` 包装 `BuildController`，每轮只接受一个候选、固定后置谓词
  （`expected_page`）、基于最新 `snapshot_id`，预算 `max_rounds/max_actions/no_progress_limit` 有限。
- 视觉线索（cue=visual）不得带坐标执行：登记为 `kind=desktop` 的待捕获 `ElementRequest`，
  交 S2 按图像 locator 契约重新捕获；语义/视觉候选带 `(x, y)` 一律 `COORDINATE_REJECTED`（ADR 0028 §2.3.1）。
- 预算/无进展为正常停止（带回已捕获结果）；后置失败/越权按真实错误码抛出且不重试。
  `BuildController` 新增 public `execute_one` 供探索复用，不重写授权/范围/后置校验。
- `test_ai_assist_s3_explore.py` 11 条通过：冷启动、单候选、陈旧快照、视觉转捕获、坐标拒绝、
  中文名、后置失败不重试、无进展/轮次/动作三种停止。负向注入「视觉线索直接执行」→2 条红、
  「坐标放行」→2 条红，均 md5 还原复绿。AI 编排合计 59 条测试与 ruff、architecture、台账全绿。
- 仍未接真实模型现场探索、GUI 审阅与实机验收；全门禁未恢复。

## S3 运行证据元数据切片（2026-12-17）

- 新增 `evidence.py`：`EvidenceLog`/`ExecutionEvidence`/`redact_url`，只描述数据与收集，不 import build/runtime，
  避免循环依赖。`redact_url` 只保留 scheme://netloc/path，去掉 query/fragment 与疑似密钥片段。
- `BuildStep` 加可选 `node`；`BuildController` 加 `flow_name` 与 `evidence_log`，`execute_one` 成功/失败都记一条
  证据（异常原样抛出，保持既有错误码）；`run` 统一走 `execute_one`。screenshot 步骤附 `screenshot_ref`。
- 证据固定绑定 `scope.session_id + scope.tab_id`（不用前台 tabId），携带 flow/node/element/action/url（脱敏），
  `EvidenceLog.record` 对不匹配项抛 `EVIDENCE_SCOPE_MISMATCH`；`summary` 只含计数与去重元素名，不含原始 URL。
- `test_ai_assist_s3_evidence.py` 8 条通过：绑定、前台页切换不改绑定、失败留证且保错误码、截图引用、
  URL/记录脱敏、scope 拒绝、summary 不泄密。负向注入「证据用前台 tabId」→7 条红、「URL 不脱敏」→2 条红，
  均 md5 还原复绿。AI 编排合计 67 条测试与 ruff、architecture、台账全绿。
- 扩展横幅与截图的实际显示属后续 GUI/运行时接线；本切片只冻结离线证据契约。

## S3 草稿审阅与原子保存切片（2026-12-17）

- 新增 `review.py`：`build_review` 复用 S1 有界生成/校验，把错误回喂最多 2 轮；审阅面只暴露
  目标、验收、中文元素、节点 diff、未决项和脱敏后的模型名，不带能力包/密钥。
- 元素门禁：草稿里被引用的中文元素若不在流程 `elements/` 资产中，即使模型写了空 `unresolved`
  也强制转 `needs_capture`；`ready` 才能进入保存入口，避免「看起来能跑」的半成品落盘。
- PPX 编辑器：顶栏新增「AI 生成草稿」入口与审阅弹层（目标/验收/元素/差异/未决分块），
  模型输出全部 `textContent` 渲染；真机模型可选 DeepSeek/Kimi，配置仍从本地文件或环境变量读。
- RPC：`rpa.aiDraftPreview` 计算任务裁剪能力包（白名单 ∩ catalog ∪ 当前流程命令）、生成审阅面；
  `rpa.aiDraftApply` 校验草稿绑定的路径与 base sha、重编译后写同目录临时文件再 `os.replace`，
  成功后重开流程，失败均不留半份文件。未决/改动/重复应用分别有独立错误码。
- 判据：新增 4 条审阅契约 + 6 条编辑器 RPC 契约 + `check_ai_draft_ui.mjs` 5 条（最小 DOM shim
  真跑「生成→审阅→未决拒绝→应用→错误回执」）。三刀负向：跳过元素门禁→1 红、放行未决草稿→1 红、
  UI 不禁用应用按钮→1 红，均按 md5 逐字节还原。AI 编排合计 77 条测试绿。
- 前端产物已用 `vite build` 重新生成（`apps/editor/gui/dist`）。
- `check_all.py` 跑到末尾打印 `FULL GATE PASSED`（1846 passed / 20 skipped / 2 xfailed），
  但外层工具仍报安全策略拦截、未拿到干净退出码；按输出记账，不冒充「工具退出码 0」。
- 仍未做：真实模型现场探索、雪球/小红书实机验收、扩展横幅接真实运行元数据。

## S3 扩展横幅接真实运行元数据切片（2026-12-17）

- 链路：`CommandInvocation` 加可选 `flow_name`/`node_name`（不进命令参数/schema）；
  orchestrator 在 `_run_to_terminal` 取流程中文名、构造 action invocation 时填节点中文注释；
  `PlaywrightExecutor.execute()` 组装 `{flow,node,session}` 挂到扩展通道，step 结束（含失败）
  try/finally 还原；`ExtensionExecClient.submit` 按白名单四字段、限长 40 透传 `opMeta`。
- 扩展侧新增 `[operation-meta:start/end]` 纯函数区：`sanitizeOperationMeta` 只收白名单字段、
  剥控制字符、拒绝 URL/query/密钥样片段（`api_key=`/`token=`/`bearer`）；`operationText` 无元数据
  时保持历史文案，有时附「流程:… · 节点:… · 元素:… · 会话:…」。content 仍用 `textContent` 渲染，
  按 tabId 定向，不进前台页。
- 判据：新增 `check_operation_meta.mjs` 11 条（白名单/限长/控制字符/URL 与密钥拒绝/字段顺序/纯函数
  无外部依赖）+ `test_operation_meta.py` 7 条（invocation 字段、信封透传、白名单、限长、跨步还原、
  旧 invocation 行为）。三刀负向：脱敏正则放行 URL→3 红、submit 不过滤白名单→白名单用例红、
  执行器不清空元数据→还原用例红，均 md5 逐字节还原。
- 回归：既有 `check_precheck_helpers.mjs`/`check_capture_lifecycle.mjs` 全绿；浏览器矩阵测试绿；
  ruff、architecture 绿。`pytest tests/contract` exit=0，但外层工具仍报安全策略拦截，不冒充干净退出码。

## S3 真实模型现场探索切片（2026-12-17）

- 新增 `scripts/real_model_live_explore.py`：用本地配置的**真实** DeepSeek/Kimi 跑设计期端到端
  （目标为虚构站点 example.test，无真实网站写操作），证据落 `_sandbox/real-model-live-explore*.json`，
  只含模型名/目录摘要/状态/未决/元素请求/无坐标候选，无密钥、无 URL query、无模型原文。
- 真跑 DeepSeek `deepseek-flash` 成功：修 prompt 前真实输出先后被 AST 形状门禁（`{name,steps}` 缺 id/root）、
  引用文法门（裸 `step_x.rows`）、别名重复门（两节点都叫 `items`）拦截——这些是假模型脚本绕过的真实缺口。
  补 `workflow_shape`（AST 骨架）+ `reference_rules`（`{{路径}}` 与 output_aliases 约束）后，真实模型 1 轮修复
  产出通过校验草稿，状态 `needs_capture`（正确标记 2 个未捕获元素），派生 3 个无坐标、带后置谓词的探索候选。
- 新增 `build_prompt_messages` 契约用例锁住 AST 骨架与引用规则；负向注入删 `workflow_shape`→该用例精确红后 md5 还原。
- 脚本把「真实模型输出被门拦截」记为有效证据（`draft_accepted:false` + 错误码），不伪造成功；
  网络/超时如实报失败。Kimi 未配置 key，本次未跑。

## S3 真实浏览器适配器切片（2026-12-17）

- 新增 `live_browser.py`：`LiveBrowser` 与 `FakeBrowser` 同形（tab_id/url/page_id/snapshot_id/hints/
  execute），S2 状态机、授权、预算、后置谓词、运行证据原样复用，不重写第二套规则。
  - 每条扩展命令写死 scope 的 `tabId`（`_submit` 再校验），不 list/create/activate/close 标签页、
    不回退前台；标签页生命周期归调用方。
  - 元素只按中文语义名解析：注入读取器（与 `runtime.element_refs.make_element_reader` 同形）→
    资产 `selector.css`；缺失即 `ELEMENT_REF_MISSING`、零命中 `ELEMENT_NOT_FOUND`，不猜、不用坐标。
  - `open`→`tabs.navigate`；`input/click`→`page.call` 后 `tabs.waitLoad` 落定再读 URL；`read`→
    `queryAll` 或整页文本；`screenshot`→`screenshot`（原始 dataUrl 只留 `last_screenshot`，结果只带
    脱敏 URL 与字节数，证据 `screenshot_ref=session/tab/snapshot`）。
  - `page_id` 由脱敏 URL（scheme://netloc/path，去 query/fragment）派生，`about:` 等记 `blank`；
    通道异常按 code 归一为 `LiveBrowserError`（仍是 `BuildError`，证据照常记失败）。
  - 失败码：`TAB_OUT_OF_SCOPE`/`OPEN_URL_REQUIRED`/`NAVIGATE_TIMEOUT`/`WAIT_LOAD_TIMEOUT`/
    `INPUT_REJECTED`/`SCREENSHOT_EMPTY`/`TAB_DETAILS_FAILED`/`CHANNEL_OFFLINE`。
- `test_ai_assist_live_browser.py` 16 条通过：纯函数、BuildController 全链、缺引用零 page.call、
  错 tab/离线/超时/输入被拒/空截图 fail-closed、证据脱敏与截图引用、探索视觉转待捕获与坐标拒绝。
  三刀负向：缺引用回退 `body`→1 红；`page_id` 带 query→4 红（POSTCONDITION_FAILED）；
  截图 dataUrl 进结果→1 红；均 md5 逐字节还原复绿。
- 真机验证：扩展通道在线（msedge 0.17.9）时 `scripts/live_build_probe.py` 新建独立标签页（about:blank）
  跑 `BuildController + LiveBrowser`：open→input("hello")→click（真导航 `/result`）→read
  `["hello 结果一","hello 结果二"]`→screenshot（13810 字节），5 条证据 tab 绑定且 URL 无 token，
  结束 `tabs.close` 关闭标签页；报告 `_sandbox/live-build-probe.json`。
- 仍未做：编辑器 GUI 未接「现场搭建/探索」入口；`LiveBrowser` 尚未接进编辑器 RPC；实机验收与全门禁仍欠。

## S3 真机观察与视口截图定向缺陷（2026-12-17）

- 新增 `scripts/live_observe_probe.py`：本地测试页（A 红页 / B 蓝页 / `/slow` 延迟 1.5s）+ 在线
  msedge 通道，同时验证「横幅按 tabId 定向」与「B 在前台时按 tabId 截 A」。
- 真机取证（浏览器内扩展 0.17.9，早于提交 02c0a9e ⇒ 旧构建未重载）：
  - **截图复现真缺陷**：B 在前台时 `screenshot(area=viewport, tabId=A)` 中心像素 `[40,40,220]`
    （前台蓝页），字节数与截 B 相同；同条件 `area=fullPage`（带 captureBeyondViewport）得到
    `[220,40,40]`（A 自身红页）且未抢前台。根因：CDP 默认 `Page.captureScreenshot` 对后台标签页
    抓到窗口前台 surface。
  - **横幅窗口内 `#rpa-operation-hint` 未出现**：横幅/opMeta 只在 02c0a9e 落入源码且 manifest
    版本号仍 0.17.9，浏览器跑的是旧构建；须在 edge://extensions 点「重新加载」后重跑探针复核。
- 源码修复：viewport 分支 CDP 前读取 `devicePixelRatio` 与 `Page.getLayoutMetrics`，以
  `captureBeyondViewport: true` + `clip={pageX,pageY,clientWidth,clientHeight,scale:dpr}` 渲染目标页
  自身并只裁视口；调试通道不可用时「先激活目标页再 captureVisibleTab」兜底不变。扩展版本三处同升
  `0.18.0`（manifest/background/content）。
- 判据：`check_capture_shot.mjs` S14 改为断言 `getLayoutMetrics → captureScreenshot` 顺序与
  clip/scale 参数；两刀负向（删 `captureBeyondViewport`→S14 红；`scale:1` 写死→S14 红）md5 还原。
  `check_capture_lifecycle`/`operation_meta`/`precheck_helpers`/`capture_broadcast` 与
  `test_extension_build_marker` 绿。
- 仍欠：重载扩展后真机复核（横幅含流程/节点/元素/会话、A 截图中心为红且不抢前台）；
  真网站页面横幅肉眼核对；实机业务验收与全门禁。

## S3 Kimi 与全门禁复核（2026-12-17）

- `uv run python -m rpa_core.cli ai check-provider kimi` 实测输出
  `missing_credentials`（明确列出缺 `MOONSHOT_API_KEY` 或 `kimi.api_key`、`KIMI_MODEL` 或 `kimi.model`），
  未回显任何密钥值。**Kimi 真调仍阻塞于未配 key**；DeepSeek 已真调（见现场探索切片）。
- `uv run python .harness/scripts/check_all.py` 重跑：输出 1198 行、末尾打印 `FULL GATE PASSED`、
  退出码 0；外层执行器仍报「命令被安全策略拦截、无法安全重试」。按项目口径只按输出记账，
  不写成「工具干净退出码」，且按安全策略要求不再重试。
- 仍欠：Kimi 真调（待密钥）；重载扩展后真机横幅/截图复核；真网站页面肉眼核对；
  雪球/小红书实机业务验收。后续 AST 模板、录制/演示、AI 修复与漂移巡检未开工。

## S3 重载后真机复核与 DeepSeek 复测（2026-12-17）

- 维护者重载扩展后 `status` 回显 `extVersion=0.18.0`（msedge，在线）。
- `scripts/live_observe_probe.py` 改为「先挂 `MutationObserver` 记录 `#rpa-operation-hint` 变更、
  执行后再回放日志」取证（命令会刷新横幅文案，命令间查询会被探针自身的 `page.eval` 覆盖——
  前一版自污染已纠正）。实测 `banner_ok=true`、`screenshot_ok=true`：
  - 横幅：带 opMeta 的 `page.call(click)` 在 A 页记录到
    `RPA 正在操作此页面 · 点击 · 流程:现场横幅核对 · 节点:节点甲 · 元素:搜索框 · 会话:live-banner`，
    命令结束后清除；B 页日志无流程元数据（只有探针自身 `page.eval` 文案）；点击实际生效
    （`noop_clicks=1`、`matchedCount=1`）。
  - 截图：B 在前台时按 tabId 截 A → 中心像素 `[220,40,40]`（红页），截 B `[40,40,220]`；
    活跃标签仍为 B，未抢前台。报告 `_sandbox/live-observe-probe.json`。
- `scripts/live_build_probe.py` 在重载后扩展上回归通过（5 条证据、0 失败、截图引用），报告
  `_sandbox/live-build-probe-reloaded.json`。
- DeepSeek 复测：`ai check-provider deepseek` ok；`scripts/real_model_live_explore.py --provider deepseek`
  再跑通：`draft_accepted=true`、2 轮修复、`needs_capture`（2 个 capture 未决 + 保存口径未决）、
  3 个无坐标候选，证据 `_sandbox/real-model-live-explore-v3.json`，无密钥/token 泄漏。
- 仍欠：真网站页面横幅肉眼核对；雪球/小红书实机业务验收（需登录态）；Kimi 未配 key；
  全门禁外层安全拦截；AST 模板/录制/漂移巡检未开工。

## S3 对话式编排切片（2026-12-17）

- 起因：审阅弹层把 `capture:` 元素与「起始页/关键词/保存路径/排序入口/滚动策略/登录态」等业务问题
  混成一整段未决项，用户只能重写目标重跑，低效。改为**对话式收敛**：模型列问题，用户逐条回答。
- 后端：
  - `GenerationRequest.notes`（对话补充）；`build_prompt_messages` 注入 `conversation_notes`，system
    约束「优先采用后补充、已答信息不得再进 unresolved、未决项写成具体可回答的问题」。
  - `rpa.aiDraftMessage`：沿用原 goal + 全部 notes 重新生成，同一 draft_id 就地更新（messages/review/
    sha 同步）；空消息/未知草稿/路径不符/已应用分别报 `EMPTY_MESSAGE`/`DRAFT_NOT_FOUND`/
    `DRAFT_PATH_MISMATCH`/`DRAFT_ALREADY_APPLIED`。
  - `rpa.aiDraftRevalidate`：**不调用模型**，只清「已捕获元素的 capture: 未决项」；非 capture 的
    澄清/业务项一律保留；返回 cleared 与新状态。
- 前端（对话式面板）：
  - 消息流：用户目标/补充为用户气泡，审阅为助手卡片；上一轮真实审阅保留为历史卡片，
    `#aiDraftReview` 复用渲染最新一轮。
  - 底部补充输入 +「发送补充」（aiDraftMessage）+「补完元素后重校验」（aiDraftRevalidate，不调模型）。
  - 未决项分两组：「待捕获元素」（去 capture: 前缀、按中文名列出，提示重校验）与「待确认信息」
    （提示在下方回答）。应用到流程仍只在 ready 且 draft_id 存在时可用；模型输出仍全部 textContent。
- 测试：后端新增 4 条（notes 累积且同 draft、守卫、重校验只清 capture 项且零模型调用、非 capture 项
  保留并继续拦截应用）；Provider 新增 1 条 prompt notes 契约；`check_ai_draft_ui.mjs` 5→7 条
  （对话补充→重新生成→历史卡片→空补充不发模型；本地重校验→清捕获项→解锁应用）。
  三刀负向：重校验清掉全部未决项→1 红；丢历史 notes→1 红；发送按钮恒禁用→UI 1 红；均 md5 还原。
  vite dist 已重建；ruff/架构/相关判据绿。
- 仍欠：重校验目前只看 `elements/` 资产是否存在，不做活体命中验证；真实站点「现场搭建/探索」入口
  仍未接 GUI；实机业务验收与全门禁外层拦截问题不变。

## S3 对话体验 Agent 化切片（2026-12-17）

- 目标（维护者）：对话要像真正的 AI agent（参考 DeepSeek Harness 的对话体验），不是静态审阅墙。
  本切片只改本地 PPX 面板与提示词，未接入 dsh 框架；Provider 仍是 OpenAI 兼容 DeepSeek/Kimi。
- 面板：
  - 助手卡片头（AI 助手 + 状态徽章 + 模型名）；上一轮审阅在新一轮提问时归档为历史卡片。
  - 等待状态卡：阶段文案（生成草稿/按补充重生成/本地重校验）+ 耗时 + 动态圆点，完成即移除。
  - 「待确认信息」逐条带「回复这条」按钮，点击预填问题并聚焦输入框；Enter 发送、Shift+Enter 换行。
  - 行内代码样式：反引号只切分新建 `code/span` 节点，仍不拼 HTML（模型/用户文本不成为 XSS 入口）。
- 提示词新增收敛规则：未决项按重要性排序并合并同类、最多 6 条、每条可直接回答；
  Provider 契约测试断言该规则与 conversation_notes。
- 判据：`check_ai_draft_ui.mjs` 7→9 条（等待态出现/耗时/完成后移除与卡片头；回复预填 + 回车发送 +
  Shift+Enter 不发送）。两刀负向：等待卡不移除→1 红、回复不预填→1 红，均 md5 还原。
  vite dist 已重建；相关 pytest、ruff、编辑器判据绿。

## S3 纯对话形态切片（2026-12-17）

- 维护者要求对齐 `deepseek-ai/chat-demo` 的**纯对话形态**（不是把该独立应用嵌进来——它接的是官方
  Messages API，与本项目的草稿 RPC 不同）。本切片重做面板为聊天界面：
  - **单一输入框**：首轮是目标、后续是补充/回答，统一 `sendAiChat`（首轮 `rpa.aiDraftPreview`、
    后续 `rpa.aiDraftMessage`）；空输入不发请求；发送中带等待状态卡。
  - **助手自然语言回复**：说明状态（可保存/还需确认几条/待捕获几个）+ 可逐条「回复这条」的问题 +
    待捕获元素列表；目标/验收/元素/差异收进 `<details>` 折叠块，不再默认铺满。
  - **新对话**按钮；应用到流程成功后自动 `resetAiChat()`，避免下一句落到「已应用」的旧草稿。
  - `#aiDraftReview` 始终指向最新一条助手气泡（旧气泡自然成为历史），DOM shim 补 id setter/
    removeAttribute 支持这种迁移。
- 判据：`check_ai_draft_ui.mjs` 仍 9 条全过（编排修正：每例显式新对话 + 填输入框，避免 deferred
  悬挂）；两刀负向：应用后不重置对话→1 红、丢草稿 id→4 红，均 md5 还原。vite dist 已重建。
- 明确未做：chat-demo 的逐 token 流式、停止生成、多会话管理/分支、语音、附件、Mermaid/KaTeX；
  本切片只是对齐对话形态与既有草稿/应用闭环。

## S3 真流式 + 右侧聊天侧边栏切片（2026-12-17）

- 维护者要求：真正流式回复、聊天窗口形态、动作以对话内选项卡出现、做成右侧侧边栏。
- Provider：`OpenAICompatibleProvider.stream(request, on_delta)` 真 SSE（`stream=true`、逐行读
  `data:`、遇 `[DONE]` 结束、累积 `delta.content` 并即时回调）；`_stream_post_json` 逐行读取，
  错误码沿用 `http_error/timeout/network_error/invalid_response`。**真实 DeepSeek 探针：819 字符
  文本返回 319 个 delta**（真流式，不是拿到全文再逐字）。
- 后端：`rpa.aiDraftStart` 启动后台线程（`_DeltaProvider` 把 stream 适配成 build_review 的 generate），
  `rpa.aiDraftPoll(turn_id, offset)` 增量返回 delta、done 时附审阅；`_AI_STREAMS` 缓冲、异常回执不挂死；
  后续消息沿用 draft_id 与原 goal + 全部 notes。原有 preview/message/revalidate/apply 保留供非流式调用。
- 前端：`#aiDraftPanel` 改右侧 `.aiSidebar`（头部模型选择+新对话+关闭，消息流+底部输入区）；
  流式过程卡（details 内实时 pre），完成后替换为自然语言回复；**动作全部改对话内选项卡**：
  ready→「应用到流程/继续修改」，capture→「已捕获，重校验」，问题→「回复这条」；
  移除固定应用/重校验按钮。
- 测试：Provider 新增 2 条（delta/无文本）；后端新增 3 条（增量 poll、后续 notes、守卫）；
  `check_ai_draft_ui.mjs` 重写为 **8 条全过**（流式增量上屏、选项卡重校验/应用、补充沿用 draft、
  回复预填、错误回执）。三刀负向：delta 不上屏→3 红、未决给应用卡→1 红、Provider 吞 delta→1 红，
  均 md5 还原。vite dist 已重建。

## S3 批量交互与加宽侧边栏切片（2026-12-18）

- 侧边栏加宽到 `min(560px, 96vw)`（原 440px）。
- 待确认信息改**表单式批量回答**：每项一行输入框，点「提交全部回答」把「问题：回答」按行一次性发给
  `aiDraftStart`；不再逐条「回复这条」。留空项不提交；全空会提示至少填一条。
- 待捕获元素：`DraftReview.capture_items`（`name` + `captured`）由后端现算，UI 显示「已捕获/未捕获」
  徽标，点「统一重校验」一次清掉已捕获项；`aiDraftRevalidate` 同步重算 capture_items。
- 顺手修正：`sendAiChat` 的覆盖文本只接受字符串，避免 click 事件对象被当成目标内容发出。
- 判据：UI 判据 8 条全过（批量提交两条回答、状态徽标、选项卡应用/新对话等）；后端新增
  capture_items 状态用例与 revalidate 断言。三刀负向：捕获状态恒真→1 红、批量只发第一条→1 红、
  没有统一重校验按钮→3 红，均 md5 还原。vite dist 已重建。

## S3 草稿批注切片（2026-12-18）

- 概念对齐：「节点差异」是当前流程 vs 草稿的按节点 diff（add/remove/update）；「要确认的内容」是
  信息缺口，两者有重合但语义不同。维护者要求把未决项直接列在草稿里做批注。
- 实现：`buildAnnotations` 把非 capture 未决项按文本里出现的元素名/节点 id/命令 id 归位——
  整体问题留在「目标」块、元素问题挂在元素行、节点问题挂在节点行；capture 项由 `capture_items`
  在元素行显示已捕获徽标。批注下就是回答输入框，底部「提交全部回答」一次提交（复用 aiDraftStart）。
  有批注/待捕获项时草稿默认展开。
- 判据：UI 判据 8→9 条全过（新增批注归位 + 默认展开断言）；两刀负向（批注不归位、有批注不展开）
  精确红后 md5 还原。vite dist 已重建。

## S3 选择题卡片与提问前探页切片（2026-12-18）

- **选择题契约**：`ClarifyQuestion`/`ClarifyOption`（id/question/options/allow_custom/target），
  `WorkflowDraft.questions`；有未答 questions 即 `needs_clarification`（不能 ready）。提示词要求
  「能选项化的问题写 questions、选项 2~5 个、不与 unresolved 重复」。
- **UI**：助手消息内选择题卡片（选项点选有选中态、可自定义），与批注共用「提交全部回答」；
  批注/捕获仍按上一切片归位。
- **提问前探页**：`ai_assist/page_probe.py` 的 `extract_url` + `probe_page`——自建标签页只读
  标题与前 30 个可交互元素（tag/role/text，不承诺选择器），读完关标签；失败结构化降级。
  `aiDraftStart` 首轮探页、后续复用草稿 entry 的 page_facts；探页事实进 prompt（URL 脱敏），
  提示模型据此定方向。真机探针：本地测试页返回标题「探页测试」与 3 个可交互元素并关标签。
- 测试：Provider 2+1 条、review 1 条、page_probe 4 条、编辑器探页复用 1 条；UI 判据 9→10 条全过。
  四刀负向：探页不关标签→2 红、选择题不读选中项→1 红、后续重复探页→1 红、提示词丢选项约束→1 红，
  均 md5 还原。vite dist 已重建。
- 边界：探页只读、只是事实输入，不代替元素捕获与实机业务验收。
- **按钮配色回归修复**：全局 `button.primary:not(:disabled)` 与 `button:hover:not(:disabled)`
  优先级更高，分别造成主按钮蓝底绿字、选中项悬停浅底白字。补 `button.aiActionBtn.primary` /
  `button.aiChoiceOption.selected` 的默认+悬停高优先级规则，统一蓝底白字。
  `check_ai_draft_ui.mjs` 新增最小 CSS 级联求值（不是只查文本包含），UI 判据 10→11 条；
  主按钮降级、选中项降级两刀分别精确报 `var(--success)` / `var(--hover)` 并 md5 还原。

## S3 AI 滚动能力接线修正（2026-12-18）

- **核实**：`browser.scroll` 早已存在且对齐影刀「鼠标滚动网页」：`top/bottom/point/page`、
  平滑/瞬间滚动、可选元素内部滚动；`browser.getScrollPosition` 可读当前位置与内容总长。
  截图里「当前命令集没有滚动动作」是 AI 能力包裁剪造成的假象，不是引擎缺命令。
- **修复**：`_AI_ALLOWED_COMMANDS` 放入上述两个既有命令；提示词明确「首屏不足目标条数或
  需要滚动加载时必须用 `browser.scroll`（page/bottom），不得再声称没有滚动命令」，并说明可用
  `browser.getScrollPosition` 判断是否到底。没有新增重复命令或改动执行器。
- **验证**：新增「滚动命令进入能力包且滚动草稿通过真实校验」与提示词契约；相关 34 条契约
  测试 exit=0，滚动相关 L1 参数矩阵 23 条 exit=0。撤白名单、删提示词两刀均精确红并 md5 还原。

## AI Provider 配置 GUI 与接入路线（2026-12-18）

- **首页入口**：流程页顶栏与左栏底部均有「AI 配置」；弹窗选择 Provider、模型 ID、Base URL、
  API Key，支持保存、保存并测试连接。密钥读取不回显、保存后清空输入框，留空保留旧密钥；
  环境变量优先于本地文件。编辑器对话的 Provider 下拉复用同一注册表。
- **主流适配**：DeepSeek、Kimi、OpenAI、通义千问、智谱、豆包、OpenRouter、Gemini、Claude
  兼容入口、Ollama、LM Studio、自定义 OpenAI 兼容服务。Ollama/LM Studio 本地密钥可留空；
  Claude 按兼容层限制省略 temperature、使用 json_schema，界面明示兼容边界。
- **路线**：保持自有 OpenAI Chat Completions + SSE 轻客户端，不引入 LangChain。多 Provider 是
  配置问题；LiteLLM 留待确需回退/路由/成本统计，LangChain 留待真正的多轮工具调用图，
  均不得绕过 Draft→校验→审阅→确定性 AST。详见 ADR 0028 §1.1。
- **验证**：Provider/config/editor 相关测试 exit=0，首页 UI 判据 3/3、AI 对话 11/11、工作台
  8/8；DeepSeek 实际 check-provider 成功。留空误删旧密钥、Claude 退回不兼容参数、两处清空
  密钥同时移除三刀均精确红并 md5 还原。vite dist 已重建。

## LangGraph 设计期小型验证（2026-12-18）

- **范围**：独立 `langgraph_pilot.py`，可选 `agent` extra（LangGraph 1.3.4 + SQLite checkpoint），
  不接 GUI、真实模型、真实页面或正式运行；现有 Provider/compiler/runtime 不变。
- **图**：`explore → draft → review(interrupt) → finalize`；复用真实 Draft 校验，探页/模型为
  确定性替身，事件日志记录副作用次数，定稿输出 draft hash。
- **验收**：2 条测试通过。真正换一个 Python 进程从同一 SQLite thread 恢复后，explore/draft
  均仍各 1 次、定稿 hash 稳定；两个独立 thread 的 hash 一致。恢复时重复探页、绕过 interrupt
  两刀均精确红并 md5 还原。
- **边界**：pilot 通过只证明 LangGraph 适合设计期恢复与人工审阅；后续 GUI 接入不得恢复时
  重放真实点击/输入/提交，DeepAgents 仍未引入。

## LangGraph 接入 GUI 主对话与真实模型（2026-12-18）

- **替换主路径**：`langgraph_dialog.py` 驱动 `explore→generate→review(interrupt)→（resume 补充）`，
  `aiDraftStart/aiDraftPoll` 的前端 delta/审阅协议不变；真实模型继续走现有 Provider/SSE。
  首轮探页一次，后续 resume 不重复探页；preview/message 仅留兼容 RPC，GUI 不再走自写状态机。
- **持久化**：会话存 `_sandbox/ai_dialogs.sqlite`；重校验与原子应用回写 checkpoint。
  清空 `_AI_DRAFTS` 模拟窗口重启后，后续补充、应用及 applied 防重复均从 SQLite 恢复。
- **实测**：真实 DeepSeek 在新路径生成 ready 的 data.log 草稿；第二个 Python 进程恢复后继续生成，
  日志消息改为「LangGraph 对话已恢复」。PPX 解释器已安装并可导入 LangGraph/SqliteSaver。
- **验证**：编辑器 20 条契约通过，其中新增内存重置恢复用例；后续重复探页、applied 不回写
  两刀精确红并 md5 还原。全部相关 pytest、11 条对话 UI、3 条配置 UI、8 条工作台判据通过。
- **DraftInterrupt**：`interrupts.py` 继承 `HumanInterrupt`，保留标准 action/config/description，
  扩展 `kind=draft_review/draft_id/review`；`first_interrupt_response` 兼容原字符串 resume。
  2 条协议/接线测试通过，退回裸字典的注入精确红并 md5 还原。它是数据协议，不自动产生领域 UI。

## PPX 页面切换迟到回执修复（2026-12-21）

- 异常 `window.pywebview._returnValuesCallbacks... is not a function` 的根因是页面刷新重建 JS
  回调注册表，而 Python 工作线程未取消，旧请求返回时调用了已销毁的 value_id。
- `bridgeGuard.js` 在工作台与编辑器入口安装：只对失效数字 value_id 返回 no-op 并记 debug；
  当前页面回调照常执行，回调自身异常继续抛出，不做 blanket swallow。
- `check_ppx_bridge_guard.mjs` 3/3：覆盖双入口接线、正常回调/异常透传、刷新后旧回执与新回调。
  撤掉兜底精确复现 `registry.789 is not a function`，md5 还原后复绿；vite dist 已重建。

## 网页探页前置授权（2026-12-21）

- **硬顺序**：首轮 URL 或后续补充新 URL → `PageProbeInterrupt` → 用户授权 → 只读探页 →
  真实模型按页面结构生成步骤。未授权不探页、不调模型；同一页后续补充不重复，改 URL 重新授权。
- **GUI**：对话内卡片明确 URL、独立标签页、读取标题/前 30 个可交互元素、读后关闭；
  点击「授权探页并生成」才调用 `aiDraftAuthorize`，等待期间不能从输入框绕过。授权历史保留。
- **恢复与防绕过**：授权点写 SQLite，清空内存可恢复；preview/message 遇 URL 返回
  `PROBE_AUTH_REQUIRED`。同一 draft 的重校验/应用协议不变。
- **验证**：49 条相关 pytest、12 条对话 UI、3 条桥接判据通过；本地测试页+真实 DeepSeek
  授权前请求 0/delta 0，授权后读标题并 ready。绕过授权/隐藏卡片两刀精确红并 md5 还原。

## APA 目标驱动受限循环（2026-12-21 设计定案，待实施）

依据 ADR 0028 §6.1～§6.2。保留现有 LangGraph、Provider/SSE、SQLite checkpoint、
Draft/Interrupt、PPX UI 与 compiler/runtime，在现有图上增加
`decide → PolicyGate → tool/interrupt → observe → decide`；不引入 LangChain，DeepAgents 仍只作
后续探索子图实验。模型只提议 `NextAction`，权限、授权、预算、无进展、ready/applied 和应用资格由
确定性系统裁决；模型无 `apply/run` 动作，正式运行仍只消费已批准 AST。

### APA-S1：动作契约、策略门与动作日志

- 定义封闭 `NextAction`：`probe_page/snapshot_page/request_element/verify_element/generate_draft/
  repair_draft/ask_user/finish`；逐动作参数 Schema、结构化 `ToolResult`、权限、超时、预算和错误码。
- 实现确定性 `PolicyGate` 与 `ActionJournal`：记录 action_id、state_version、started/succeeded/failed/
  unknown、scope、args_hash、结构化结果和脱敏证据引用；checkpoint 不冒充工具 exactly-once。
- 用通用假决策 Provider 驱动，不给业务流程写剧本；`draft.validate` 零模型调用，repair 才计修复预算。
- 验收：未知动作、非法参数、非法状态迁移、模型请求 apply/run、伪造 ready、超预算、重复 action_id
  均按指定错误码失败；对 started/unknown 恢复不得盲重试。新增判据逐条做精确负向验证并还原。

#### APA-S1 实施证据（2026-12-21）

- `contracts.py` 新增封闭 8 类 NextAction、ToolResult、AgentState/Budget 与 ActionRecord；`agent.py`
  实现逐动作参数 Schema、PolicyGate、带 timeout_seconds 的 AuthorizedAction、DecisionNode 和 SQLite
  ActionJournal；`provider.py` 新增顺序 FakeDecisionProvider，不推理、不执行、不含业务剧本。
- 探页/快照/元素验证强制校验 RunScope origin 与授权 URL；非法状态迁移、伪造 ready/applied、apply/run、
  五类预算和重复 action_id 均 fail-closed。动作先写 started；succeeded/failed 可跨实例消费，
  started/unknown 返回 ACTION_RECOVERY_REQUIRED，不提供自动重放分支。
- `test_ai_assist_apa_s1.py` 41 条通过；14 组注入覆盖未知/禁止动作、参数 Schema、伪造系统状态、
  stale version、finish/repair 状态门、页面授权、origin、预算、超时传递、重复动作、结果身份与恢复守卫，
  均红在预期用例，md5 逐字节还原后 41 条复绿。证据 `_sandbox/apa-s1-negative.out`。
- AI 编排相关回归 172 条通过，ruff 与 architecture 通过；全量 `check_all.py` 末行 FULL GATE PASSED，
  1944 passed/20 skipped/2 xfailed，脚本输出 check_all_exit=0，外层任务仍显示 failed，不冒充外层干净退出。
- 本切片未接真实决策模型、真实工具、LangGraph 循环或 GUI；这些是 APA-S2～S4，不在此记为完成。

### APA-S2：只读探索循环

- 只开放 page.probe/page.snapshot，模型可根据目标与最新观察提议继续探页、提问或结束；现有
  `PageProbeInterrupt` 授权仍是硬路由，不能由模型跳过，新 URL 和跨域跳转重新授权。
- Observation 写回 checkpoint 与动作日志；页面内容只作不可信数据，证据脱敏并绑定 scope，大对象只存
  文件引用与 hash。
- 验收：授权前零探页零模型；需要页面事实时能主动提议探页；观察指纹相同、连续无进展、重复调用或
  超预算均由 PolicyGate 停止并给出原因，不依赖模型自报完成。

#### APA-S2 实施证据（2026-12-21）

- 新增独立 `langgraph_agent.py`：START 先提取目标 URL 并进入 PageProbeInterrupt，授权后才调决策
  Provider；后续新 URL 保存原提议并重新授权，不向模型重复提问。图只允许 probe/snapshot/ask/finish，
  generate/repair 等动作在本阶段报 ACTION_NOT_ALLOWED_IN_PHASE；既有 GUI 主对话图未改线。
- Observation 只保留脱敏 URL、200 字标题、前 30 个 tag/role/text 与有限证据引用，丢弃 raw HTML 和
  data URL；跨 origin 页面结果硬失败。重复 kind+args_hash 在执行前拒绝，不同动作产生相同观察按
  no_progress_limit 停止，决策/动作/探页预算从 checkpoint 恢复且恢复时不得换预算。
- ActionJournal 增加 running：工具实际点火前已落 running，恢复遇到 running/unknown 返回
  ACTION_RECOVERY_REQUIRED；已完成结果跨进程直接消费，不重探已完成页面。状态与 RPC 返回始终归一为
  纯 dict，跨进程序列化用例直接断言原始 checkpoint 中 observation 类型。
- 探索完成只写 `exploration_ready=true`，最终草稿 `ready` 仍保持 false，留待 S3 真实校验计算。
  `interrupts.py` 增加 ClarifyInterrupt；回答带新 URL 时先授权再调用下一次决策模型。
- `test_ai_assist_langgraph_agent.py` 16 条通过，含真实新 Python 进程恢复 A→授权 B→探 B→完成；
  13 组负向覆盖授权路由、重复/无进展、ready 污染、预算、脱敏、跨域、running/完成恢复、预算替换、
  纯数据归一和点火中间态，均精确变红并 md5 还原。S1+S2 最终 57 条通过，S1 的 14 组负向也复验通过。
- 最终全量 `check_all.py`：1960 passed/20 skipped/2 xfailed，末行 FULL GATE PASSED、脚本 exit=0；
  外层任务仍显示 failed。证据 `_sandbox/apa-s2-check-all-final.out`、`_sandbox/apa-s2-negative.out`。
- 本切片未接真实决策 Provider、真实页面工具、草稿生成或 GUI；这些属于 APA-S3/S4。

### APA-S3：生成、真实校验与有界修复

- 接入现有真实 Provider/SSE、draft.generate、真实 Draft/AST/Grant/compiler/AcceptanceSpec 校验和
  draft.repair；生成、校验、修复分别记账，校验不得暗中调用模型。
- 验收：真实 DeepSeek 能产出 ready 草稿；非法草稿按真实错误回喂、默认最多 2 轮，超限转人工并保留
  错误；模型自报 ready/unresolved 不能绕过系统计算和元素门禁。

#### APA-S3 实施证据（2026-12-21）

- `langgraph_agent.py` 增加 `generate/repair → draft（模型）→ validate（零模型）→ DraftInterrupt`；
  草稿文本限 200,000 字符并写入动作结果，running/unknown 不重试，已完成生成结果恢复时直接复用。
  首次/修复沿用既有 `mode=create + repair_round` Provider 协议，不另造一套生成契约。
- `review.py` 抽出纯函数 `review_validated`，与旧 `build_review` 共用未决项、选择题、元素资产和 diff
  门禁；只有审阅面 status=ready 才写 AgentState.ready，未决草稿保持 false。修复默认最多 2 轮，
  第三次非法草稿后报 REPAIR_LIMIT_EXCEEDED，不再调用决策或生成模型。
- `real_provider.py` 新增 `decide()` 与 `build_decision_messages`：受限 NextAction JSON、逐动作参数
  Schema、read_only/drafting 分阶段规则、state_version 回显和页面不可信数据边界；Provider 不执行工具。
- `test_ai_assist_apa_s3.py` 9 条通过：合法 ready、真实错误回喂修复、两轮耗尽、Provider timeout、
  未决拦截、生成完成/进行中恢复、NextAction json_schema 与提示词分阶段。10 组负向覆盖校验调模型、
  修复超限、ready 污染、生成重放/不复用、绕 DraftInterrupt、失败不落日志、Schema/提示注入边界及
  review 重构后的元素门禁，均精确变红并 md5 还原。S1/S2 负向亦复验通过，AI 回归 197 条通过。
- 真实 DeepSeek `deepseek-flash` 跑通：1 次决策+1 次生成、0 修复、0 页面调用、0 正式运行，真实校验
  ready 并进入 draft_review；证据 `_sandbox/real-model-apa-s3.json`，不含密钥或模型原文。
- 最终 `check_all.py`：1969 passed/20 skipped/2 xfailed、末行 FULL GATE PASSED、脚本 exit=0，
  外层任务仍 failed；证据 `_sandbox/apa-s3-check-all.out`、`_sandbox/apa-s3-negative.out`。
- 本切片未做 PPX 过程展示/捕获交互，未接原子应用或正式运行；这些属于 APA-S4/S5。

### APA-S4：人工介入、GUI 可感知与崩溃恢复

- 共享 HumanInterrupt 外壳和 UI 容器，分别保留 PageProbeInterrupt、ClarifyInterrupt、
  ElementCaptureInterrupt、DraftInterrupt；不得把 DraftInterrupt 改成全领域杂糅负载。
- PPX 展示决策、工具、证据、预算、停止和等待原因；提问/选择题/捕获/审阅恢复后从原等待点继续。
- 验收：普通窗口重启不重复已完成探页；故障注入覆盖探页后、模型流式中途、工具结果写回前和应用后
  checkpoint 未回写。started/unknown 先核对或转人工，所有等待原因和工具步骤可见。

#### APA-S4 实施证据（2026-12-21）

- PPX 主 `aiDraftStart/Poll/Authorize` 已从旧 `langgraph_dialog` 切到 APA `run_exploration`；旧
  preview/message 仅保留兼容。通用 session 随 checkpoint 保存流程 path、Provider 配置来源与 base SHA，
  `read/update_exploration_state` 支持内存清空后的补充、重校验和应用，不执行图节点。
- 图节点真实发出 decide/probe/snapshot/generate/repair/validate 的 running/done/failed 与授权、澄清、
  捕获、审阅 waiting；poll 返回 steps+waiting。右侧流式卡新增步骤列表，等待原因、脱敏 URL 和错误码可见，
  不由前端伪造进度。新增 `aiDraftRespond` 恢复 ClarifyInterrupt，选择题仍一次提交，不错误新起生成轮次。
- 新增 ElementCaptureInterrupt；needs_capture 草稿保留原中文元素徽标和统一重校验。重校验零模型调用，
  review.status 与 agent.ready 一起写回同一 checkpoint。首次探页授权可把通配 scope 绑定到该 origin，
  后续跨 origin 即使授权也被 ORIGIN_NOT_ALLOWED 拦截。
- 新增 recover=True 走 LangGraph pending node 恢复。故障注入在页面副作用后、模型生成后且结果写回前
  模拟进程崩溃，journal 均停 running；恢复明确报 ACTION_RECOVERY_REQUIRED，页面/模型副作用计数仍为 1。
- 编辑器+恢复契约 28 条通过；AI/编辑器回归 203 条、对话 UI 13/13、桥接 3/3 通过。S4 九组负向覆盖
  事件断线、poll 丢步骤、捕获等待降级、校验中间态、ready 回写、recover 入口、origin 绑定与前端隐藏
  步骤/忽略澄清，均精确变红并 md5 还原；S1～S3 负向全部复验通过。
- PPX dist 已重建。最终 `check_all.py`：1975 passed/20 skipped/2 xfailed、末行 FULL GATE PASSED、
  脚本 exit=0，外层任务仍 failed；证据 `_sandbox/apa-s4-check-all.out`、`_sandbox/apa-s4-negative.out`。
- 真实窗口肉眼视觉验收未单独执行；UI 证据为真实 main.js+DOM shim。S5 的文件已写/checkpoint 未回写
  幂等恢复仍未做，不因现有原子应用而提前记完成。

#### AI 交互三阶段向导修正（2026-12-24，维护者按推荐方案拍板）

- 问题：业务回答、元素捕获、节点差异和最终提交同屏堆叠，用户不知道先做什么。改为
  **回答信息 → 逐项捕获 → 审阅应用**，阶段由真实 DraftReview 状态驱动，不在回答页混入捕获步骤。
- `review.py` 新增 `capture_plan_for`：按 AST 首次引用顺序，再按 ElementRequest 声明顺序生成计划，
  每项含用途、单/组、capture_after 和 captured；`aiDraftRevalidate` 同步重算计划并写回 checkpoint。
- 捕获页只高亮当前项，后续项显示“等待前一项”；点击后复用既有 `rpa.startCapture`，完成入库才推进下一项，
  不自动连续弹窗。全部完成后才显示统一重校验，ready 后才展示完整差异和应用入口。
- UI 判据 14/14：首屏无捕获干扰、批注归位、逐项顺序、捕获名传递、2/2 后重校验、ready 后应用。
  36 条相关 Python 测试、AI/editor 211 条、桥接 3/3 通过；6 组负向覆盖 AST 顺序、重校验计划、
  提前捕获、提前重校验、完成状态丢失和元素名丢失，均精确变红并 md5 还原。
- dist 已重建；最终 `check_all.py`：1983 passed/20 skipped/2 xfailed、末行 FULL GATE PASSED、
  脚本 exit=0，外层仍 failed。证据 `_sandbox/capture-wizard-check-all.out`、
  `_sandbox/capture-wizard-negative.out`。真实窗口肉眼复核仍单列欠账。

#### 会话动作 ID 隔离修复（2026-12-24）

- 真机截图报 `DUPLICATE_ACTION_ID`。本地动作日志证实：另一草稿已登记同名 `probe_eastmoney_home`，
  故障草稿 usage.actions=0；根因是全局动作表把模型短 ID 当跨会话主键，且重复探页检查也未按会话隔离。
- `DecisionNode` 在图内按 thread 命名空间散列 + usage.actions 序号签发执行 ID，模型 action_id 仅作提议标签；
  页面重复动作判重增加 `scope.session_id` 限制。同会话重复探页仍报 REPEATED_ACTION，崩溃恢复与重复主键门不放宽。
- 新增底层双会话和 PPX 双对话回归：相同 URL、相同模型 action_id 均各自授权并探页成功；同会话模型重用 ID
  不再把 REPEATED_ACTION 遮成 DUPLICATE_ACTION_ID。AI/editor 213 条通过，ruff+architecture 通过。
- 新增 3 组负向：撤系统 ID、撤 thread 接线、撤 session 判重，分别精确红 3/3/2 条并 md5 还原；
  S1～S5 既有负向全部复验通过。证据 `_sandbox/action-namespace-negative.out`。
- 最终 `check_all.py`：1985 passed/20 skipped/2 xfailed、末行 FULL GATE PASSED、脚本 exit=0，
  外层仍 failed；证据 `_sandbox/action-namespace-check-all.out`。已停止的旧草稿需新开对话，不伪造原会话恢复。

#### 最近草稿列表与等待点恢复（2026-12-24）

- AI 助手新增「最近草稿」：只读列出目标、所属流程、中文状态与 checkpoint 更新时间；摘要不含模型原文、
  Provider 配置来源或密钥。停止记录展示但不可恢复，不伪装成可继续。
- 新增 `aiDraftHistory/aiDraftRestore` 与 checkpoint snapshot 列表；恢复授权、Clarify、元素捕获或草稿审阅的
  原等待点，已应用草稿打开所属流程。浏览和恢复均不执行图节点，模型/页面调用保持为零。
- PPX 首轮判据抓到 HTML 有按钮但 `el.aiDraftHistory` 漏登记导致点击无反应，已修接线。最终 AI/editor 214 条、
  UI 15/15、桥接 3/3 通过，dist 重建。
- 6 组负向覆盖 interrupt 丢失、授权恢复丢失、摘要泄露配置、按钮漏登记、列表不渲染和授权状态未恢复，
  均精确变红并 md5 还原；证据 `_sandbox/ai-history-negative.out`。
- 最终 `check_all.py`：1986 passed/20 skipped/2 xfailed、末行 FULL GATE PASSED、脚本 exit=0，
  外层仍 failed；证据 `_sandbox/ai-history-check-all.out`。真实窗口肉眼复核仍单列欠账。

#### 输出别名方向与失败诊断修正（2026-12-24）

- 真机东方财富草稿 REPAIR_LIMIT_EXCEEDED：第 1/3 轮把 output_aliases 写成 `{web:sessionId}` 等反向映射，
  校验只回喂 Unsupported reference root，模型无法定位真实修法。正确契约是 `{sessionId:web}`：键为 x-outputs
  输出字段，值为后续引用变量名。
- 生成提示新增 output_alias_rules 正例/反例；`validate_draft` 按命令 x-outputs 检查未知键与反向映射，
  直接返回「写反了 + 应改成的精确 JSON」，不静默替模型改 AST。修复耗尽时 RPC 携带真实 validation_errors。
- PPX 新增失败卡：展示停止码和实际校验错误，清除旧授权/澄清等待态，提供新开对话和最近草稿入口，
  不再只在底部小字显示 REPAIR_LIMIT_EXCEEDED。已停止旧会话仍需新开对话。
- AI/editor 216 条、UI 16/16、桥接 3/3 通过；5 组负向覆盖反向校验、提示规则、错误详情、失败卡和详情上屏，
  均精确变红并 md5 还原，dist 重建。证据 `_sandbox/output-alias-failure-negative.out`。
- 真实 DeepSeek `deepseek-flash` 不访问网页、不运行流程：1 次生成即 ready，output_aliases={sessionId:web}，
  generation_calls=1、page_calls=0；证据 `_sandbox/real-model-output-alias.json`。
- 最终 `check_all.py`：1988 passed/20 skipped/2 xfailed、末行 FULL GATE PASSED、脚本 exit=0，
  外层仍 failed；证据 `_sandbox/output-alias-failure-check-all.out`。真实东方财富全流程未重跑。

#### 多自定义 Provider 与必填别名（2026-12-24）

- 本地配置新增 `custom_providers` 清单：每项有稳定 `custom:<uuid>`、必填 alias、独立 model/base_url/api_key；
  解析按 ID 读取，不共享环境变量或互相覆盖。内置 Provider 保持原保存/环境变量优先级。
- 新增 `aiConfigCustomSave/Delete`，支持新增、编辑、删除多个自定义 OpenAI 兼容服务；别名空值报
  ALIAS_REQUIRED，跨服务重名报 ALIAS_DUPLICATE，留空 Key 保留当前服务旧值，公开配置不回显密钥。
  旧 `aiConfigSave(provider=custom)` 报 CUSTOM_PROVIDER_REQUIRED，不能绕过别名约束。
- 配置页下拉提供「＋ 新建自定义服务」；自定义项显示别名输入框和删除入口。配置页与 AI 流程助手下拉
  均展示 alias，不展示内部 ID。
- AI/editor 218 条、配置 UI 4/4、助手 UI 16/16、桥接 3/3 通过，dist 重建；8 组负向覆盖别名必填、
  重名、旧 RPC 旁路、ID 展示、未知 ID、别名框、工厂 ID 和助手展示，均精确变红并 md5 还原。
  证据 `_sandbox/custom-providers-negative.out`。
- 最终 `check_all.py`：1990 passed/20 skipped/2 xfailed、末行 FULL GATE PASSED、脚本 exit=0，
  外层仍 failed；证据 `_sandbox/custom-providers-check-all.out`。未对自定义服务做真实网络调用。

#### 探页候选元素预捕获（2026-12-24）

- 探页实际边界：新建标签页→打开授权 URL→读标题/可见交互控件→关闭标签页；不输入、不点击、不滚动。
  现扩展为收集前 30 个可见控件的文本/角色/语义属性与唯一 CSS；稳定 ID、唯一语义属性优先，
  重复属性回退 nth-of-type，隐藏控件和非唯一定位不进入候选。
- 新增 `aiDraftCaptureCandidates/UseCandidate`：按 ElementRequest 语义匹配前 3 个候选，用户点选后才走
  `_do_commit` 入库并重校验；选择器从 checkpoint 重新取，不信任前端回传。确认过程零模型调用。
  相似元素组不自动候选，仍走原双样本人工捕获；候选读取失败不挡手动框选。
- AI/editor 219 条、探页脚本 3/3、助手 UI 17/17、桥接 3/3 通过，dist 重建；6 组负向覆盖隐藏控件、
  CSS 裁剪、组元素绕过、未知候选、候选不渲染和错误元素名，均精确变红并 md5 还原。
  证据 `_sandbox/page-candidates-negative.out`。
- 最终 `check_all.py`：1991 passed/20 skipped/2 xfailed、末行 FULL GATE PASSED、脚本 exit=0，
  外层仍 failed；证据 `_sandbox/page-candidates-check-all.out`。真实东方财富候选尚未肉眼复核。

#### 有界交互探页与可达路径（2026-12-24）

- ADR 0028 §2.2.2 与授权卡升级为有界交互：先只读检测弹窗/悬浮入口/验证码，hover 最多 2 次，
  安全点击最多 2 次，仅 `<summary>`、`role=tab` 和明确弹窗关闭按钮；禁止表单提交、登录、下载、
  删除、支付、关注、买入卖出和导航链接。CAPTCHA_REQUIRED 在任何动作前停止，不识别、不代填、不绕过。
- 每步记录选择器、首次弹窗文本、新增控件与 initial→step 路径，动作前重新检测验证码，URL 非预期变化即停；
  on_step 实时展示悬浮/点击和新增控件数。blocked 观察不置 exploration_ready，决策改为 ask_user。
- AI/editor 224 条、交互规划器 5/5、助手 UI 17/17、桥接 3/3 通过，dist 重建；7 组负向覆盖危险点击、
  验证码、点击预算、弹窗证据、路径事件、观察丢失和 ready 污染，均精确变红并 md5 还原。
  证据 `_sandbox/interactive-probe-negative.out`。
- 最终 `check_all.py`：1996 passed/20 skipped/2 xfailed、末行 FULL GATE PASSED、脚本 exit=0，
  外层仍 failed；证据 `_sandbox/interactive-probe-check-all-final.out`。真实网站弹窗/悬浮样式未肉眼复核。

#### 可配置分层探页与风险动作逐项授权（2026-12-24）

- 维护者明确把 hover/click 默认预算提高到 50，并把静态禁止改为授权提示。新增 `ProbePolicy`：
  `interaction_level=read_only/safe/guided`，hover/click 均为 0～50、默认 50；整页授权卡可编辑，
  配置随 checkpoint 的 `session.probe_policy` 保存并真实传入页面工具。
- `read_only` 不悬浮/点击；`safe` 只做展开、页签、弹窗关闭；`guided` 将表单提交、登录/注册、
  下载/导出、删除、支付/购买、关注/点赞/收藏/分享、交易和导航链接分类为风险候选。
- 风险动作在真实工具现场内等待 `PageActionInterrupt`，卡片展示类别、文本、唯一 CSS、目标 URL 和
  到达路径；`aiDraftAuthorizeAction` 必须匹配当前 turn_id+action_id。一次 accept 只执行一次，
  拒绝/300 秒超时/通道异常均不执行；等待期间不能从聊天框绕过并发起新探页。
- 获批子动作在独立 ActionJournal 先写 running 再点火；故障注入覆盖点击后、结果写回前进程崩溃，
  恢复报 ACTION_RECOVERY_REQUIRED 且副作用计数不增加。验证码始终停止，导航实际目标与卡片不符即停。
- AI/editor 234 条、交互规划器 6/6、助手 UI 18/18、桥接 3/3 通过，dist 重建；16 组负向覆盖分类、
  验证码、未授权先点、50 次预算、层级、配置传递、宿主拒绝、子日志、错误 ID、崩溃、授权卡和防重复，
  均精确变红并 md5 还原；S1～S5 既有负向全部复验通过。证据 `_sandbox/interactive-probe-negative.out`。
- 最终 `check_all.py`：2006 passed/20 skipped/2 xfailed、末行 FULL GATE PASSED、脚本 exit=0，
  外层仍 failed；证据 `_sandbox/configurable-probe-check-all.out`。工具内风险授权等待不是可跨进程恢复的
  LangGraph pending interrupt；真实网站登录/支付/下载等动作未做实机测试。

#### 浮层遮挡自主恢复与路径收敛（2026-12-24）

- 真机会话证实旧实现首轮 ELEMENT_COVERED 后 steps=0、dialogs=[]，随即关标签页并由模型转人工；
  根因是只认少量 dialog/按钮、没有在遮挡后重读页面，也没有关闭→重试恢复链。
- 现识别 role/aria-modal 及常见 dialog/modal/popup/overlay 容器，支持文字关闭、data-dismiss、class 和
  ×/✕ 图标；安全动作 covered 后立即重新规划，点击另一个未执行的安全关闭入口，再重试原动作一次。
  关闭后无新增控件也不提前 no_progress；covered→close→retry 的选择器、错误码和新增控件全留证。
- 没有其他安全关闭入口时才保留 ELEMENT_COVERED，不再以零步骤请求手动处理；未恢复覆盖由图直接停止，
  不让模型对已关闭标签页生成「已处理，继续」。风险动作遮挡恢复后生成新 action_id 并再次请求授权，
  绝不借用上一次同意或自动重放。
- 新增 4 条场景，AI/editor 238 条、规划器 6/6、助手 UI 18/18 通过，dist 重建；累计 23 组负向覆盖
  旧计划恢复、跳过恢复、失败证据丢失、风险 ID 重用、错误裁剪、假手动恢复及既有授权边界，均精确红并还原。
- 最终 `check_all.py`：2010 passed/20 skipped/2 xfailed、末行 FULL GATE PASSED、脚本 exit=0，
  外层仍 failed；证据 `_sandbox/overlay-recovery-check-all-final.out`。真实东方财富浮层尚未重跑肉眼复核。

#### 探页动态加载、持续探索与生命周期可见（2026-12-25）

- 最新真机会话证明授权和 tabs.create/navigate 已执行，且真实 hover 到「存储芯片」；但首次观察
  title=""、interactive=0，单步无新增后立即 no_progress 并关闭标签页，造成“网页没打开”的观感与空事实。
- 核实 page.eval 每次均由扩展 new Function 包裹，不据猜测改脚本作用域。现导航后空标题且零控件时
  最长 5 秒短窗重读；若后续探索已加载，最终非空事实替换初次空观察，避免陈旧空数据进入生成。
- 单步无新增只记录 no_progress 并继续其它未执行候选，由 hover/click 预算收敛；不再一步结束。
  created/navigated/closed 通过宿主进入 PPX 过程步骤，明确探页是打开、读取后关闭的短生命周期。
- 新增 3 条场景并加强 RPC 接线断言；AI/editor 241 条、规划器 6/6、助手 UI 18/18 通过，dist 重建。
  累计 28 组负向覆盖空观察重读、提前停止、最终事实、生命周期及既有授权/恢复边界，均精确红并还原。
- 最终 `check_all.py`：2013 passed/20 skipped/2 xfailed、末行 FULL GATE PASSED、脚本 exit=0，
  外层仍 failed；证据 `_sandbox/probe-load-lifecycle-check-all.out`。真实东方财富新逻辑尚未重跑。

#### 可选悬浮遮挡不得拖死整页探索（2026-12-25）

- 新真机会话仍报 ELEMENT_COVERED，但证据精确到 `hover a[title="东方财富"]`，dialogs=[]、无关闭动作；
  这是带 title 的导航链接被误列为辅助 hover，单个非必要悬浮失败却终止整页，不是可关闭弹窗恢复失败。
- 现 a/role=link 只进入需授权点击候选，不进入 hover；可选 hover 被挡且没有其他安全关闭入口时保留
  covered 步骤并跳过，继续其它候选。必需安全 click 或风险动作不可恢复时仍真实停止，不放宽失败语义。
- 新增东方财富选择器回归：covered hover 后继续执行日 K click，最终 completed 且无整页 blocker；
  AI/editor 242 条、规划器 6/6 通过。累计 30 组负向覆盖链接 hover 误列和辅助失败拖死全页，均精确红并还原。
- 最终 `check_all.py`：2014 passed/20 skipped/2 xfailed、末行 FULL GATE PASSED、脚本 exit=0，
  外层仍 failed；证据 `_sandbox/probe-optional-hover-check-all.out`。真实东方财富新逻辑尚未重跑。

### APA-S5：幂等定稿与确定性运行回归

- 复用现有原子保存、base sha、catalog digest、人工审阅和 compiler/runtime；按草稿 hash 与文件 hash
  对账 applied，处理文件已写而 SQLite 未回写的恢复窗口。
- 验收：只有 ready 且人工确认的草稿可落盘；重复应用幂等，未决项未清零拒绝应用；正式运行零模型、
  零 LangGraph 依赖，既有运行契约回归不变。

#### APA-S5 实施证据与 APA 总收口（2026-12-21）

- `aiDraftApply` 在编译通过后、写文件前把 `session.apply.status=started` 与 draft/base/target hash 写入
  checkpoint，文件替换后再写 applied+agent.applied。文件已替换而状态未回写时，恢复按 target hash 对账、
  重新编译当前文件，只补 checkpoint，不再次 os.replace，返回 recovered=true。
- 替换前崩溃可安全重试；恢复后用户又改文件报 FLOW_CHANGED；日志后草稿变化报 APPLY_STALE；未决草稿
  不会创建应用日志。正常重复应用仍保留 DRAFT_ALREADY_APPLIED，旧 preview 原子应用契约不变。
- S5/编辑器契约 32 条通过，覆盖替换前后真实崩溃、禁止二次写恢复、stale/用户改动、未决拦截，以及
  runtime/executors/workers 无 ai_assist/LangGraph/LangChain/DeepAgents import、默认依赖无 agent extra。
- 7 组负向覆盖应用前日志、target hash 恢复、ready 门、applied 回写、stale 门、runtime import 与默认依赖，
  均精确变红并 md5 还原；S4 的 9 组负向复验通过。AI/编辑器最终回归 210 条、UI 13/13 通过。
- 行为运行：清空 DeepSeek/Kimi 环境变量后，`rpa-core run _sandbox/apa-s5-run-workflow.json` 真实执行
  data.log，runtime_exit=0、status=succeeded、输出 APA-S5-RUNTIME-OK；证据 `_sandbox/apa-s5-runtime.out`。
- 最终 `check_all.py`：1982 passed/20 skipped/2 xfailed、末行 FULL GATE PASSED、脚本 exit=0，
  外层任务仍 failed；证据 `_sandbox/apa-s5-check-all.out`、`_sandbox/apa-s5-negative.out`。
- **APA-S1～S5 全部验收完成**：受限决策、只读探索、真实生成/修复、PPX 人工介入、崩溃恢复、幂等定稿和
  确定性运行形成闭环。真实网站登录态业务验收、真实窗口肉眼视觉检查仍是本任务单列欠账，不并入通过结论。

### APA-S6：DOM 语义探索（接入方案已定，待实施）

- `docs/web-exploration-sop.md` 已沉淀 S0～S7：授权初始化→稳定现场→有界 DOM 快照→模型一步规划→
  PolicyGate→单步执行→新标签跟随与观察差异→确定性完成/人工接管。
- 真实试验证明旧硬规则候选漏掉日K/周K；完整快照后，公司plan 连续真实点击 n410 日K、n411 周K，
  再依据 class_name 确认周K active、日K非 active 后 finish。独立 DOM 复核一致，页面保留。
  证据 `_sandbox/real-model-eastmoney-company-plan-dom-snapshot-final.json`，试验 exit=0、ruff 通过。
- 接入按 SOP §13：保留 APA 外层 NextAction/草稿/审阅/定稿，在 probe_page 内嵌
  observe→decide→gate→act→settle→verify；新增 dom_snapshot/explore_contracts/explore_policy/explore_runtime，
  snapshot store 只存引用，子动作复用 ActionJournal。S6A 快照契约→S6B 执行策略→S6C 子图→S6D PPX→
  S6E 真实矩阵；全绿后硬切并删除旧启发式，不留长期双主链。
- 通用边界处理已写入 SOP §6～§7：大 DOM 完整采集+分页 observe+覆盖目录；跨域 iframe 用 frame_id
  贯穿快照/授权/执行；Canvas/封闭 Shadow/无 DOM 走 VisualRegion+截图/OCR/模板；动态 DOM 重算节点签名，
  stale 重观察，持久资产仍多证据捕获。验收矩阵另含跨域误点、截图过期、伪 cursor、伪 finish 和 Provider 降级。
- 三站实测：知乎输入/搜索/最新发布/滚动/3 结果通过；小红书识别重叠节点后输入/回车/筛选/分页/3 结果
  通过；抖音初次隐藏 nocaptcha 误判验证码，修正后手动登录态搜索与 3 条读取通过，Escape 关闭弹层有效，
  但最新发布后置复核仍为综合排序，排序 needs_review。新增 element_id/occluded/covering_node_id、
  type/press_enter/press_escape、原生 submit、结果证据和动态刷新。SOP §9 登记 P0 后置条件与动作生效校验。
- SOP §10 明确六类截图触发：DOM 空但可见、无文本图标、挑战分类冲突、遮挡恢复失败、DOM 无法证结果、
  高风险现场复核；DOM 可证时不额外截图，视觉不代替授权。§11 定排序 ActionIntent+success_predicate、
  原节点随机点一次重试、组合语义定位、confirmed_expectations 和 TARGET_STATE_NOT_APPLIED。
  原节点随机点已实证切换最新发布，自动假完成拦截有效；追加三轮均 502、两次 wait 后
  WAIT_NO_PROGRESS，搜索/排序/读取均未执行。SOP §12 新增 host 级风控熔断：两次同类异常即停、
  状态跨重启、默认不轮询、人工合法接管、最新快照 VERIFY、旧动作/授权不复用；502 只记疑似，禁止绕过。
- 2026-12-25 后续独立试验：参考全双工控制方式加入 ObservationWatch、observation_seq/goal_revision/
  action_epoch，URL/目标变化硬重规划，无关 DOM 变化重基线，动作前复核唯一语义节点。抖音 v8 曾完成
  最新发布和 3 条直链；后续严格布局与同组验收中，v12 第三条证据覆盖率 0.6、复核为
  LAYOUT_EVIDENCE_UNRELIABLE，v13 为 TARGET_STATE_NOT_APPLIED，故严格链仍 needs_review，不能写成通过。
- SOP §15 新增多点遮挡、viewport/scroll/position/z-index、固定/粘性区域重叠诊断、结果共同容器与
  result_groups、同组同文同直链及结果证据快照；布局异常不单独推断蜜罐/风控，影响证据才阻断。
  `test_real_model_guided_explore.py` 25 项通过，负向探针 16 组精确红并逐字节还原；全量门禁未跑。
- **APA-S6A 已完成**：新增 `dom_snapshot.py`、`explore_contracts.py` 与 SQLite `SnapshotStore`，完整节点不截断、
  签名游标、覆盖目录、结果共同容器、同组同文同直链、布局警告和证据覆盖阻断。8 个 Python 契约用例、
  Node 646 节点真跑、3 组负向精确红并还原；`check_all` 2047 passed/20 skipped/2 xfailed、
  FULL GATE PASSED，外层工具仍非零。`check_dom_snapshot.mjs` 已加入全量门禁，未接 Provider、未切主链。
- **APA-S6B 已完成（假客户端，不接真实 Provider、不切主链）**：新增 `explore_policy.py`、`explore_runtime.py`，
  策略门只认 `node_id/operation`、校验快照入库/origin/预算/风险逐次授权，签发命名空间子动作 ID 并写 `ActionJournal`；
  语义签名不含 selector/class/rect，普通 DOM 重绘唯一同语义重基线，URL/goal_revision/目标签名变化点火前零执行；
  非顶层 frame 明确 `FRAME_EXECUTION_UNSUPPORTED`（扩展当前只执行顶层，frame-aware 尚未实现、仍欠账），`frame_url` 不一致拒点。
  后置谓词、排序未生效中心点→随机点一次且不能 finish/重放、面板关闭重开核验、通信未知保持 running 拒重放、
  主机两次 502 熔断跨重启且恢复成功推进 `goal_revision` 均落地；finish 复核当前谓词与同组同文同直链及未遮挡证据。
  25 个 S6B 用例（联合 S6A 33 个）通过，Node 真跑扩至 11/11（647 节点），10 组 Python + 1 组 JS 负向注入精确红并逐字节还原；
  `check_all` 2072 passed/20 skipped/2 xfailed、末行 FULL GATE PASSED、脚本 RC=0（本次外层工具退出码也为 0）。
- **APA-S6C 已完成（假客户端契约 + 公司 plan 纯决策验证，默认主链未切）**：新增 `explore_loop.py`（`SemanticExplorer`）与
  `real_provider.decide_exploration()` / `build_explore_messages()`（严格 JSON schema、本地零重试）；`langgraph_agent`
  仅在 session `snapshot_mode="dom_semantic"` 时走语义子循环，外层 Observation 兼容且非完成不置 `exploration_ready`。
  子动作（`x...`）与模型决策（`d...`）写 `ActionJournal`（只存 hash、输入明文不入库）；running/unknown 父动作与
  running 子记录预检双重拒重放；DOM 重绘后同 URL 同语义判重；`target=_blank` 新标签先验 `allowed_origins` 再读 DOM；
  仅 `status=completed` 关闭自建/新开标签，其余全部保留现场；伪 finish 由最新快照后置复核拒绝。
  同步修复 `confirmed_expectations` 类型漂移（`dict[str, dict[str, Any]]` 容纳嵌套 predicate）。
  18 个 S6C 用例通过，8 组 Python 负向注入精确红、钉绿保持、md5 还原并复绿；公司 plan 纯模型两步验证
  （`act click` → 选中后 `finish` 同组直链，无浏览器）通过，证据 `_sandbox/s6c-company-plan-decision-check.json`；
  `check_all` 2090 passed/20 skipped/2 xfailed、末行 FULL GATE PASSED、脚本 RC=0（后台外层任务状态仍报 failed）。
  未完成边界：非顶层 frame 仍 `FRAME_EXECUTION_UNSUPPORTED`、VisualRegion 未实现、本地真浏览器 fixture 未跑（需确认占机）。
- **当前 SOP 与独立试验完成，APA 默认链未改；S6A、S6B、S6C 已完成，S6D/S6E 待实施，feature=false。** 四类机制与站点×Provider 矩阵尚未实现，
  第二 Provider/真实站点/视觉能力缺项须记 needs_review，不得写成通用探索已验收。

## 欠账边界（不冒充通过）

- **雪球/小红书实机验收**：需真机浏览器 + 站点登录态 + 占机操作，当前环境不具备，未执行；
  不写成通过。可复现步骤：装扩展→登录站点→`rpa-core run workflows/xueqiu-latest-posts` 与
  `workflows/` 小红书流程→核对输出 JSON 与截图证据、页内横幅绑定目标标签页。
  注：真实浏览器适配器与本地测试页真标签页探针已通过（见上节），不等于站点业务验收；扩展横幅在
  真网站页面上的实际显示仍未肉眼核对。
- 全量 `check_all.py` 与 `pytest tests/contract tests/unit` 的外层工具仍报安全策略拦截、未拿干净退出码；
  按各分段 exit=0 与输出记账，不冒充「工具退出码 0」。
