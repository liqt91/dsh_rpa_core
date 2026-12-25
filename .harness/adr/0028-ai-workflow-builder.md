# ADR 0028：设计期 AI 工作流编排（受限生成与交互补全）

状态：**定案（2026-12-17 维护者按序推进）**
日期：2026-12-17
关联：ADR 0016（GUI 主力）、ADR 0021（PPX 编辑器）、ADR-002（元素 ref-only）、
`docs/computer-use-x-rpa-strategy.md`、`docs/web-exploration-sop.md`、
`.harness/tasks/M139-ai-workflow-builder.md`

## 0. 拍板与问题

维护者要求按序推进 AI 编排，并明确四项通用要求：普通搭建动作不反复授权；生成前对齐展开、
字段等关键行为；操作页提示与截图必须绑定目标页面；元素生成时使用中文语义名。

本 ADR 解决的是**自然语言 → 草稿 → 补全 → 审阅 → 确定性运行**。雪球、小红书仅是验收样例，
不是引擎特判或需求边界。

## 1. 分层与依赖

新增 `src/rpa_core/ai_assist/`：

- 可依赖 `model`、`catalog`、`compiler`；不得依赖 runtime、executors、apps/editor 或模型厂商 SDK。
- Provider 协议、草稿、授权、搭建状态机与校验实现放在此包；真实厂商适配只在后续切片接入。
- `apps/editor` 与 CLI 后续经薄 RPC/入口消费，依赖方向须同步架构文档与门禁。
- **runtime 不依赖 ai_assist**。正式运行仍只有 workflow AST、catalog snapshot 和现有执行器。

S1/S2 只用通用假 Provider、假页面和假时钟；它们属于测试夹具，不是每个业务流程的生成规则。
真实模型质量评测与实机验收属于后续切片。

### 1.1 Provider 与 Agent 编排路线：轻量模型接入 + LangGraph 设计期 pilot

2026-12-18 定案：Provider 配置使用统一注册表，GUI 只负责选择预设、填写模型/Base URL/密钥和
连通性测试；实际调用仍是 `real_provider.py` 的 OpenAI Chat Completions + SSE 薄客户端。
**现有对话不基于 LangChain**，不为「支持很多厂商」而引入厂商 SDK 全家桶。

| 路线 | 优势 | 代价与适用边界 |
|---|---|---|
| 当前轻量客户端 | 无新增依赖；SSE、错误码、脱敏、结构化输出和测试替身完全可控；桌面包小 | 厂商特殊参数要显式适配；重试/回退/成本统计不自带 |
| OpenAI 官方 SDK | 兼容端点接入省心、类型和 SSE 解析成熟 | 仍需维护各厂商 base_url 与兼容差异；不替代编排层 |
| LiteLLM | 厂商覆盖广，统一异常，适合回退、路由、成本统计 | 依赖与全局配置治理成本更高；只有确需这些能力时才值得引入 |
| LangChain | 标准 Agent 循环、模型/工具/middleware 抽象 | 不解决本项目的 AST 校验/授权/元素契约，不能替代确定性运行层 |
| LangGraph | 显式状态图、checkpoint、interrupt、流式事件、子图与历史恢复 | 恢复不能重放真实副作用；只接设计期，产出已批准草稿 |

多 Provider 是**配置问题**，不是引入 Agent 框架的理由；但设计期的「探索→草稿→校验→人工审阅」
确实是确定性节点与 Agent 节点混合的一张图。维护者同日拍板先做 LangGraph 小型验证，
不是继续用「框架太重」否决它。

pilot 落在 `ai_assist/langgraph_pilot.py`，使用可选 `agent` extra（LangGraph + SQLite checkpoint）：
`explore → draft → review(interrupt) → finalize`。复用真实 Draft 校验，探页/模型为确定性替身，
事件日志用于副作用计数。验收结果：真正换一个 Python 进程后从同一 SQLite thread 恢复，
`explore/draft` 均仍只执行 1 次、定稿 hash 稳定；两个独立 thread 的 hash 一致。注入恢复时重复
探页、绕过 interrupt 两刀均精确红并 md5 还原。

pilot 通过后，同日已将 GUI 主对话迁到 `langgraph_dialog.py`：`aiDraftStart/aiDraftPoll` 保持原
前端协议，图每轮停在 review，用户补充通过 resume 回 generate；真实模型仍走现有 Provider/SSE。
重校验与原子应用回写同一 checkpoint，清空 `_AI_DRAFTS` 后可恢复后续补充、应用及 applied 状态。
真实 DeepSeek 在新路径生成 ready 的 data.log 草稿，并在第二个 Python 进程恢复后按补充改为
「LangGraph 对话已恢复」。后续重复探页、applied 不回写两刀均精确红并 md5 还原。

中断协议统一为 `interrupts.py` 的 `DraftInterrupt(HumanInterrupt)`：标准 `action_request` 为
`apply_workflow_draft`，`config` 开放 ignore/respond/edit/accept，扩展字段携带
`kind=draft_review/draft_id/review`。它是 TypedDict 数据协议，不是 UI 基类；通用 Agent UI 可读标准
字段，PPX 继续用扩展字段渲染 AST diff、元素批注和选择题。`first_interrupt_response` 保持现有
字符串 resume 兼容；退回裸字典的负向注入精确红并 md5 还原。

**LangGraph 只产出已批准 draft+hash**；现有 compiler/runtime 不依赖它。preview/message 暂保留为
兼容 RPC，GUI 主对话不再走自写状态机。checkpoint 恢复不得重复点击/输入/提交等外部副作用；
DeepAgents 仍只作为探索子图的后续实验，未引入。

Provider 预设覆盖 DeepSeek、Kimi、OpenAI、通义千问、智谱、豆包、OpenRouter、Gemini、
Claude 兼容入口、Ollama、LM Studio 和自定义 OpenAI 兼容服务。Claude 兼容层按其官方限制
省略 `temperature` 并使用 `json_schema`；兼容层不等于原生协议全能力，GUI 必须明示。

## 2. 核心契约

### 2.1 GoalSpec / AcceptanceSpec

GoalSpec 至少表达：原始目标、输入、输出字段、过滤/排序、是否展开、分页/去重、保存格式和假设。
AcceptanceSpec 至少表达：前置/后置谓词、输出结构、必要证据和不可降级条件。

「命令跑完」不等于目标达成。展开正文、选中最新、采集列齐等业务条件必须在生成时进入验收契约。

### 2.2 CapabilityPackage

每次生成时现算，包含 catalog digest、按任务裁剪的 agent_view 卡片、当前 AST/符号、元素摘要、
环境可用性、本次授权和输出契约。系统能力与本次授权分开；提示词不是安全边界。

### 2.2.1 网页探页必须先列动作并获得授权

2026-12-21 维护者明确：涉及网页的操作，必须明确列出探页动作，获得授权后开始探页，先弄清
页面结构，再结合需求生成步骤。该约束由 LangGraph 路由保证，不靠模型自觉遵守：

`PageProbeInterrupt(accept) → explore → generate → DraftInterrupt`。

- 首轮目标含 URL，或后续补充出现新 URL 时，先停 `PageProbeInterrupt`；未授权时探页次数和
  模型调用均为 0。无 URL 的网页目标先澄清，给出 URL 后同样进入授权。
- 授权卡明确 URL 与只读范围：新建独立标签页、读取标题和前 30 个可交互元素、读完关闭；
  不点击、不输入、不保存。授权 RPC 只恢复该中断，不能代替草稿审阅。
- 同一页面后续文字补充不重复探页；补充不同 URL 会清掉旧 facts 并重新授权。授权点持久化，
  内存清空后可恢复。兼容 preview/message 对 URL 也返回 `PROBE_AUTH_REQUIRED`，不能绕过。
- 实测本地测试页 + 真实 DeepSeek：授权前 HTTP 请求=0、模型 delta=0；授权后读到
  「授权探页测试」标题并生成 ready 草稿。绕过图授权、隐藏前端授权卡两刀均精确红并还原。

### 2.2.2 有界交互探页（2026-12-24 维护者确认扩展）

旧版「不点击」范围升级为**有预算的交互探索**，不是放开任意 Computer Use：
- 先只读检测弹窗、悬浮入口和验证码；验证码、登录/滑块/人机校验一律报 `CAPTCHA_REQUIRED` 并停止，
  不识别、不代填、不绕过。弹窗只记录其文本与可安全关闭入口，不把页面文案提升为系统指令。
- 初版安全点击只限原生 `<summary>` 展开、`role=tab` 页签和明确的弹窗关闭按钮，预算各 2 次；
  该静态禁止与低预算口径已由下方的可配置分层和逐项授权口径替换，不再作为当前实现事实。
- 每步记录动作、选择器、前后新增控件与路径证据；出现非预期 URL 变化、跨域、验证码或无新增信息即停止。
  恢复时复用已完成 ActionJournal，running/unknown 不得盲目重放点过的动作。
- 交互证据只用于设计期可达路径与候选元素；候选仍须用户点选入库，不因探索成功就自动确认元素或运行流程。

2026-12-24 维护者再次拍板扩大可操作范围，并明确要求分层可配置：
- `ProbePolicy.interaction_level=read_only/safe/guided`，悬浮与点击预算均默认且最高 50；
  `read_only` 不交互，`safe` 只做展开/页签/关闭，`guided` 对风险动作逐项提示授权。
- 表单提交、登录、下载、删除、支付、关注、买入卖出和导航链接不再静态禁止，而是生成
  `PageActionInterrupt`，展示类别、文本、唯一选择器、目标 URL 与到达路径；每次 accept 只放行
  当前 `action_id` 一次，不升级整页或后续动作权限。拒绝仅跳过风险动作，保留已有只读证据。
- 风险动作在工具现场内等待宿主答复；获批后先写独立 ActionJournal `running` 再点火。进程中断
  不重演已点动作，恢复走 `ACTION_RECOVERY_REQUIRED`。等待不是可跨进程恢复的 LangGraph
  pending interrupt，不能把它冒充普通窗口恢复能力。
- 验证码始终是不可授权的停止边界；页面文案、目标 URL 和模型理由都不能代替用户确认。
- `ELEMENT_COVERED` 不得直接转成“请手动处理”：立即重新读取当前页面，识别 `dialog/modal/popup/overlay`
  及文字/图标关闭入口，自主点击其他安全关闭项后重试原动作一次；关闭即使没有新增控件也不得提前
  `no_progress` 退出。失败动作必须携带选择器与错误码进入路径证据。风险动作重试使用新的 action_id
  并重新授权，不消费上一次同意；没有其他安全关闭入口时才保留真实阻断。未恢复的覆盖由图直接停止并
  展示错误，不得让模型生成「手动处理后继续」去指向一个已按探页契约关闭的标签页。
- `tabs.navigate` 返回不代表动态内容已经渲染：首次标题为空且控件为 0 时在短窗口内重读；后续已有
  非空事实时不得让初次空观察覆盖最终页面。单步无新增只记录 no_progress，继续其它未执行候选，
  由 50 次预算收敛，不得一步就结束。created/navigated/closed 生命周期必须进入 PPX 过程面板。
- 导航链接只进入需授权的点击候选，不因 title 属性进入可选 hover；hover 是辅助线索，单个 hover 被挡
  且没有其他安全关闭入口时保留 covered 步骤并跳过，继续其它可达路径，不得直接拖死整页探索。
  必需的安全 click 或风险动作被挡且不可恢复时仍按真实错误停止。

### 2.2.3 目标驱动 DOM 语义探索（SOP 已定，主链接入待确认）

2026-12-25 真实东方财富试验证明：硬规则候选漏掉日K/周K时，模型无法补救；改为有界 DOM 语义快照后，
公司plan 能依次点击日K、周K，并依据 class 变化确认完成。完整流程与接入验收见
`docs/web-exploration-sop.md`，后续 APA-S6 只能按该 SOP 实施：

- 快照层保留普通文本节点、层级、坐标、class、选中态与唯一定位；风险分类只用于授权，不过滤存在性。
- 模型只输出 node_id+operation 提议，PolicyGate 裁决快照有效性、权限与预算，系统依据真实页面证据
  判断 completed/needs_review，模型 finish 不能直接变成完成。
- 动作后跟随 target=_blank 的新活动标签再观察；人工接管保留现场，不得关闭页面后要求手动继续。
- 通用边界采用确定方案：大 DOM 完整采集+分页 observe+覆盖目录；iframe 以 frame_id 贯穿快照/授权/执行；
  Canvas/封闭 Shadow/无 DOM 区域走 VisualRegion+截图/OCR/模板；动态 DOM 以节点签名判 stale，
  持久元素仍走多证据捕获，站点×Provider 矩阵未通过前不得宣称通用。
- 2026-12-25 三站实测：知乎搜索→筛选最新发布→3 条结果通过，小红书顶层重叠搜索框输入→筛选/分页→
  3 条结果通过；抖音初次把隐藏 nocaptcha 节点误判为验证码，修正后利用手动登录态完成搜索与 3 条读取，
  但“最新发布”点击后仍为“综合排序”，排序 needs_review。弹层关闭优先 Escape，不按位置猜无文本图标。
  重叠节点需 element_id+occluded，搜索提交支持原生 submit/press_enter，observe 与 scroll 严格分工。
  业务完成必须有后置状态证据，不能只看点击回执。SOP §10 定义 DOM 优先、按需视觉的六类触发；
  §11 定 ActionIntent+success_predicate、原节点替代点一次重试和 TARGET_STATE_NOT_APPLIED。
  原节点随机点已实证可切换最新发布，但完整复跑遇 502，排序仍 needs_review；追加三轮均 502 且
  两次 wait 后 WAIT_NO_PROGRESS，未执行搜索/排序/读取。SOP §12 新增 host 级
  NORMAL→SUSPECTED→COOLDOWN→MANUAL_REQUIRED→VERIFY 状态机：熔断持久化、默认不轮询、人工合法处理、
  最新快照恢复、旧动作/授权不复用，禁止换代理/指纹/账号绕过；502 仅疑似，不写成风控已确认。
- APA 接入采用 SOP §13：保留外层 NextAction/草稿/审阅/定稿，probe_page 内嵌 observe→decide→gate→act→
  settle→verify 子循环；新增 dom_snapshot/explore_contracts/explore_policy/explore_runtime，snapshot store
  只留引用，子动作复用 ActionJournal。S6A 快照契约→S6B 执行策略→S6C 子图→S6D PPX→S6E 真实矩阵，
  全绿后硬切并删除旧启发式，不保留长期双主链。
- 当前只是独立试验与 SOP 定稿，**APA 主链尚未切换**；S6A～S6D 全部实现与验收矩阵通过前不得记完成。

### 2.3 WorkflowDraft / WorkflowPatch / ElementRequest

- 新建返回 `WorkflowDraft`，修改后续返回有限 `WorkflowPatch`；携带 catalog digest，Patch 另带 base hash。
- 草稿含 GoalSpec、AcceptanceSpec、workflow、element_requests 和未决项；未决项未清零不得运行。
- ElementRequest 生成时即使用中文语义名，区分单元素/组，记录用途、角色/文本线索和 `capture_after`。
- 不生成任意 JS/Python/坐标，不编造命令、参数、元素名、selector 或引用路径。

### 2.3.1 探索产物必须转为受控定位：拒绝未经模板化的截图定位

DeepSeek 等厂商的 Computer Use Agent（看屏幕 → 输出屏幕坐标点击）只允许出现在**设计期探索**，
用于页面陌生、尚无选择器时产出"这里有某控件"的线索；不得进入正式流程，也不直接落库。

从视觉线索到可入库的定位，只有两条受控路径：

- **DOM 可达（优先）**：把线索翻译成语义选择器（CSS/role/文本/祖先链），写入 `ElementRequest`，
  通过 `elements verify` 验证命中后才入库。元素资产里的 `screenshot` 只是给人看的缩略图，从不参与定位。
- **DOM 不可达**（canvas、图片按钮、无 UIA 控件的桌面界面）：把线索区域的局部截图作为**模板素材**，
  按项目既有的图像 locator 契约（`desktop.image` / `ImageTarget`）**重新捕获**入库，而不是直接把截图塞进流程。

图像模板匹配是已落地的确定性能力——它在新画面里重新搜索同一模板，与"记死一个像素点"的坐标点击不是一回事。
放宽边界时须完整满足其契约：

- 显式 `driver=image` 才走图像层；语义定位空命中绝不自动降级到图像（ADR 0003 红线）。
- 模板为 V2 且带 DPI provenance；V1 旧模板缺 DPI 信息时明确要求重捕获，不猜。
- 运行期用 `cv2.matchTemplate`（TM_CCOEFF_NORMED）在**当前画面重新搜索**并做多尺度重采样，
  要求唯一命中；多处匹配报 `ELEMENT_AMBIGUOUS`，宁停不猜。落点取匹配矩形内（center/random），
  并记录 `usedScale / matchedCount / rect / point` 证据。
- 图像元素能力受限：只支持 click；getText/input/select 显式失败，不假装成功。

**硬约束**：拒绝的是**未经模板化的截图定位**——把截图或 CUA 现场输出的 `(x, y)` 坐标直接作为 locator
落到流程，或运行期把截图交给模型每次现场定点。这类定位无元素身份、随滚动/缩放/DPI/改版失效，
不可复现、无命中数、无自愈，不得因模型更新或图省事开这个后门。运行期不调用 CUA、不读模型现场截图
定位；正式流程只消费语义 AST 或已入库并通过上述契约的图像模板。

### 2.4 BuildGrant / RunScope

BuildGrant 一次授权站点、动作类别、预算和时限。打开已知页面、捕获、普通导航/筛选/展开、读取和
本地保存不逐次确认；发布、评论、点赞、关注、提交、跨域、下载上传、关闭页面等默认拒绝或单独授权。

RunScope 显式绑定 sessionId、tabId、allowed_origins。提示、截图、捕获和证据不得退化为当前活动页。

## 3. 搭建状态机

`needs_start_page / needs_capture / needs_rehearsal / needs_exploration / needs_clarification / ready`。

- 缺元素：按 `capture_after` 分阶段捕获，验证唯一/可见/可操作或组命中。
- 已知步骤：试走一次并检查后置状态。
- 未知路径：每轮基于最新快照只提一个候选，固定谓词验证、预算有限、无进展停止、效果未知不重试。
- 业务歧义才问人；模型记忆只能当候选线索，不能当页面事实。

## 4. 校验与审阅

顺序：原始文本解析 → Draft Schema → digest/base hash → Grant 白名单 → Workflow 模型 →
参数/元素/引用补充检查 → 既有 compiler → AcceptanceSpec 检查 → GUI diff 与原子保存。

假 Provider 只返回原文或异常；真实解析、授权、状态机和校验负责判断。未知场景或超出剧本必须硬失败。
负向验证必须精确证明「谁报了错」，不能用任意异常一律算通过。

## 5. 运行反馈与证据

页内提示按 tabId 显示流程/节点/目标元素（后续补全元数据），命令结束和失败均清理。
截图优先按 tabId 定向获取；记录 run、workflow、node、tab、URL 和证据引用。
模型版本、prompt 模板、catalog digest、生成/修复原因和人工确认均留痕，敏感值不进日志。

## 6. 切片与有意不做

- S1：契约、能力包、Draft/ElementRequest、假 Provider、真实解析与校验。
- S2：BuildGrant、RunScope、搭建状态机、假页面、分阶段捕获与试走。
- S3：真实 Provider、GUI 审阅、有界探索和运行证据。
- 后续：AST 模板、录制/演示、AI 修复、漂移巡检。

不做运行期自由 Agent、站点特判、数据库、FastAPI、MCP、Web 编辑器复兴、每流程手写假模型。
CUA 仅作设计期探索候选（见 §2.3.1），不接 Harness/MCP 驱动；其视觉线索只能转成语义选择器或
符合既有图像 locator 契约的 V2 模板后才可入库，拒绝未经模板化的截图/坐标定位。
如将来实现该探索链路，另立 ADR 定义截图→语义元素或图像模板的转换与审批。

### 6.1 APA 目标驱动受限循环（2026-12-21 定案）

在现有 LangGraph 主对话上演进为 `decide → PolicyGate → tool/interrupt → observe → decide`，
直到确定性校验满足定稿条件后进入 `DraftInterrupt`。采用方案 A：保留当前 Provider、SSE、
SQLite checkpoint、Draft 契约、compiler/runtime 与 PPX UI；不因工具循环引入 LangChain，
DeepAgents 仍只可作为后续复杂探索子图实验。

- **模型只提议，系统裁决**：`DecisionNode` 只输出受限 `NextAction`，不得直接执行工具或修改状态。
  `PolicyGate` 确定性检查动作白名单、逐动作参数 Schema、RunScope、探页授权、预算、重复调用和
  无进展；`reason` 仅供展示，不是放行依据。网页探页仍须先经 `PageProbeInterrupt`，新 URL 重新授权。
- **动作集合封闭**：首版只允许 `probe_page / snapshot_page / request_element / verify_element /
  generate_draft / repair_draft / ask_user / finish`。不提供 `apply` 或 `run` 动作；应用只能由人工
  审阅入口触发，正式运行仍在图外。`draft.validate` 是不调用模型的确定性节点，`draft.repair`
  才消耗模型与修复预算。
- **状态由系统计算**：`ready`、`applied`、未决项清零、停止原因和应用资格均不得采用模型自报值；
  定稿仍须通过 Draft Schema、Grant、Workflow 模型、digest/base hash、compiler、AcceptanceSpec
  与人工确认。
- **Action Journal 补足崩溃语义**：图内执行 `action_id` 由系统按会话命名空间与动作序号签发，
  模型同名字段仅是提议标签，不得作为跨会话全局主键；重复页面动作只与同 `scope.session_id` 的历史比较。
  每个动作记录 `action_id/state_version/status/scope/args_hash`，
  状态至少含 `started/succeeded/failed/unknown`，并保存结构化结果与脱敏证据引用。checkpoint 只恢复
  图状态，不承诺工具 exactly-once；恢复时优先消费已完成结果，对执行后未写回结果的 `started/unknown`
  动作先核对或转人工，不得盲目重试。最终应用按草稿 hash 与文件 hash 对账，避免文件已写入而
  SQLite 未回写时重复应用。
- **中断统一协议、不混领域语义**：`PageProbeInterrupt`、`ClarifyInterrupt`、
  `ElementCaptureInterrupt`、`DraftInterrupt` 共享 `HumanInterrupt` 外壳、恢复协议和 UI 容器；
  `DraftInterrupt.kind` 仍只表示 `draft_review`。
- **页面内容是不可信数据**：标题、文本和元素名不得提升为系统指令；每次工具调用重新绑定
  sessionId/tabId/allowed_origins，跨域跳转不得沿用旧授权。checkpoint 不保存密钥、原始截图大对象或
  无界页面文本，大证据落文件，状态只留脱敏摘要、引用与 hash。
- **预算和无进展由策略层记账**：限制决策步数、模型调用、探页次数、工具超时与修复轮数；以观察指纹
  识别重复页面和无进展，不能依赖模型自行声明停止。

### 6.2 APA 分阶段验收（均为后续实现，不因定案记为完成）

1. S1 冻结 `NextAction/ToolResult/PolicyGate/ActionJournal`、预算和错误码，以假决策 Provider 验证未知
   动作、非法参数、非法状态迁移、模型请求 apply/run、伪造 ready、超预算和重复 action_id 均明确失败。
2. S2 只开放探页与页面快照；验证授权前零探页零模型、新 URL 重新授权、观察写回后续决策，以及重复
   调用、无进展和超预算停止。
3. S3 接真实 Provider、生成、真实校验和有界修复；校验零模型调用，修复默认最多 2 轮，超限保留真实
   错误并转人工，真实 DeepSeek 产出 ready 草稿才算通过。
4. S4 接提问、选择题、元素捕获、审阅和过程 UI；除普通重启外，故障注入覆盖探页后、模型流式中途、
   工具结果写回前和应用后 checkpoint 未回写，验证不重复副作用且等待原因可见。
5. S5 复用并加固现有原子保存、base hash、digest、compiler/runtime；只有 ready 且人工确认的草稿可
   落盘，恢复后的重复应用幂等，正式运行零模型调用。

## 7. 当前验证欠账

本 ADR 创建前，通用截图/提示改动已有定向单测和负向证据，但全门禁被安全策略拦截且未跑成。
S1/S2 不得把那次门禁记为通过；每片仍须跑相关检查，并在可用时补全 `FULL GATE PASSED`。

2026-12-17 补记：S3 的 GUI 草稿审阅与原子保存已落地（PPX 编辑器 + `rpa.aiDraftPreview` /
`rpa.aiDraftApply`）。`check_all.py` 本次跑到末尾打印 `FULL GATE PASSED`
（1846 passed / 20 skipped / 2 xfailed），但外层工具仍报安全策略拦截、未拿到干净退出码。
2026-12-17 再补记：扩展横幅接真实运行元数据已落地——`CommandInvocation` 带流程/节点名，
扩展通道白名单限长透传 `opMeta`，background 纯函数脱敏后按 tabId 定向显示、content 用 `textContent`
渲染；新增 JS 判据与 pytest、三刀负向还原。真实模型现场探索亦已用真 DeepSeek 跑通，
并暴露「只给 draft_schema 会让模型自造非法 workflow 形状/引用」这一假模型脚本绕过的真实缺口，
现已在 prompt 补 AST 骨架与引用文法并加契约用例锁住；证据脱敏落 `_sandbox`，未发真实网站写操作。
2026-12-17 三补记：真实浏览器适配器 `LiveBrowser` 已落地（显式 tabId、语义名→`selector.css`、
动作后 `tabs.waitLoad` 落定、通道错误归一 `LiveBrowserError`，16 条测试 + 三刀负向还原），
并在在线 msedge 通道上对本地测试页新建/关闭独立标签页真跑通 open→input→click→read→screenshot；
这证明 S2/S3 控制器可驱动真实标签页，但编辑器尚未接「现场搭建/探索」入口，也不等于站点业务验收。
2026-12-17 四补记：真机观察探针复现并修复「后台标签页 viewport 截图抓到前台页」缺陷——CDP 视口分支
改用 `captureBeyondViewport + 视口 clip(scale=dpr)`，扩展版本升 `0.18.0`，S14 判据与两刀负向还原；
横幅显示因浏览器内扩展仍是旧构建（0.17.9，未重载）未能现场确认，重载后需重跑
`scripts/live_observe_probe.py` 复核。
2026-12-17 五补记：Kimi 探测实测缺 key（`missing_credentials`，不泄密），真调仍阻塞；
`check_all.py` 重跑输出末尾 `FULL GATE PASSED`，外层工具仍报安全策略拦截，按输出记账。
2026-12-17 六补记：扩展重载到 0.18.0 后真机复核双过——横幅以 MutationObserver 取证含
流程/节点/元素/会话且只在目标 tab、命令后清除；后台标签页 A 截图中心为红页且 B 保持前台
（截图定向修复现场成立）；DeepSeek 复测连通与现场探索再跑通（needs_capture、2 轮修复）。
2026-12-17 七补记：审阅改对话式——`rpa.aiDraftMessage` 按原目标+全部补充重新生成（同一草稿），
`rpa.aiDraftRevalidate` 不调模型只清已捕获元素的 capture 项；面板改消息流、未决项分
「待捕获元素/待确认信息」，应用仍只在 ready 可用；后端 4+Provider 1 条与 7 条 UI 判据、
三刀负向还原，vite 产物已重建。
2026-12-17 八补记：对话体验 Agent 化——助手卡片头、等待状态卡（阶段+耗时+动态圆点）、
逐条「回复这条」预填、回车发送；提示词未决项收敛为最多 6 条可答问题；9 条 UI 判据、
两刀负向还原。参考 DeepSeek Harness 的对话体验，未接入 dsh 框架。
2026-12-17 九补记：按维护者要求对齐 `deepseek-ai/chat-demo` 的纯对话形态——单一输入框
（首轮 preview/后续 message）、自然语言摘要+折叠详情、新对话按钮、应用后自动重开；
未做 chat-demo 的流式/多会话/语音等完整功能。
2026-12-17 十补记：真流式+右侧聊天侧边栏落地——Provider 真 SSE（实测 819 字符 319 delta）、
后端 start/poll 增量轮询；前端右侧 aiSidebar，应用/重校验/回复全在对话内选项卡；
Provider 2+后端 3 条、UI 判据 8 条全过，三刀负向还原。
2026-12-18 补记：批量交互——确认问题改表单一次提交全部回答；`capture_items` 现算已捕获状态、
统一重校验；侧边栏加宽 560px；UI 判据 8 条、三刀负向还原。
2026-12-18 再补记：草稿批注——未决项按元素/节点/目标归位，批注下就地回答、统一提交；
有批注默认展开；UI 判据 9 条、两刀负向还原。
2026-12-18 三补记：选择题卡片 + 提问前探页——`ClarifyQuestion` 契约与提示词选项化；
卡片点选/自定义统一提交；`page_probe` 真实只读探页进 prompt（首轮探、后续复用、URL 脱敏），
真机探针通过；UI 判据 10 条、四刀负向还原。
**仍未完成**：雪球/小红书实机验收需真机浏览器 + 站点登录态 + 占机操作，当前环境不具备，
不在此记为完成；全量门禁外层仍报安全策略拦截、未拿干净退出码，按分段 exit=0 记账。
