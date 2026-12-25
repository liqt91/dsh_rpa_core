# 网页目标驱动探索 SOP

Status: active（S6A、S6B、S6C 已完成；APA 默认链未切换，`snapshot_mode="dom_semantic"` 试点隔离，feature=false）

## 1. 目的与边界

本 SOP 用于设计期网页探索：从用户目标出发，逐步发现可达路径、页面事实和候选元素，为后续
WorkflowDraft、ElementRequest 和人工审阅提供证据。

它不是通用爬虫，不承诺探尽所有页面，也不直接生成或运行正式流程。验证码、登录、下载、支付、删除、
交易等边界仍由用户授权和 PolicyGate 决定；模型没有放行权限。

核心分工：

- **快照层尽量完整呈现页面**：不得用按钮白名单提前替模型判断哪些元素存在。
- **模型判断目标相关性**：只提议下一步，不执行动作，不自行声明完成。
- **PolicyGate 判断能否执行**：校验节点、授权、预算、风险和恢复状态。
- **系统判断是否真正完成**：模型的 `finish` 只是提议，必须有页面证据支撑。

## 2. 已验证经验与失败教训

| 试验事实 | 教训 | SOP 约束 |
| --- | --- | --- |
| 首次读取标题为空、控件为 0，但页面随后加载完成 | 导航完成不等于动态内容可用 | 首次空观察短窗重读，最终非空观察替换初空 |
| 一步没有新增控件就停止，遗漏后续候选 | 单步无进展不等于目标无进展 | 记录无进展并尝试其他分支，由语义停止条件和预算收敛 |
| 可选 `hover a[title="东方财富"]` 被遮挡拖死整页 | 辅助动作失败不应阻断全部路径 | 可选悬浮留证后跳过；必需点击仍按失败处理 |
| 搜索和个股链接通过 `target=_blank` 打开新页 | 读取旧标签会产生“页面没变化”的假观察 | 每步后跟随当前窗口活动标签，记录前后 tabId 再观察 |
| 硬规则候选没有日K/周K | 模型无法选择采集层漏掉的元素 | 交付有界 DOM 语义快照，普本文本节点也保留 |
| 日K→周K两次真实点击后，周K `class=active` | 完成可由真实 DOM 状态证明 | 完成判定读取选中态等证据，不只看模型理由 |
| 模型 `finish` 返回空 `node_id/operation` | 无动作终态不应被要求伪造节点 | `act` 严格要求节点和动作；`wait/finish` 允许空字段 |
| 页面关闭后仍提示用户手动处理 | 人工接管需要真实现场 | 需要用户操作时保留活动标签，不生成指向已关闭页面的假入口 |
| 小红书两个搜索框完全重叠，placeholder 文案框被稳定 ID 框覆盖 | 文本和 placeholder 不能代表可执行顶层节点 | 快照增加 element_id、occluded、covering_node_id，模型选择真实顶层节点 |
| 搜索按钮无文字，只有 input[type=submit] | 搜索提交不能依赖按钮文案 | 原生 submit 与 press_enter 纳入授权类别，输入后回读验证 |
| 模型把滚动加载写成空 cursor observe | 观察分页与页面滚动是不同语义 | observe 只消费系统 cursor，加载更多必须 scroll，非法游标硬失败 |
| 抖音首屏即 CAPTCHA_REQUIRED | 通用流程必须承认站点风控 | 模型决策和页面动作保持 0，保留现场，不尝试绕过 |
| 抖音实际是正常登录页/首页，隐藏 script 与 nocaptcha iframe 却触发验证码 | 隐藏节点不能参与挑战分类，登录墙也不等于验证码 | 只检测可见挑战，分 LOGIN_REQUIRED/CAPTCHA_REQUIRED/UNKNOWN_CHALLENGE 并截图 |
| 模型按“右上角无文本 div”连续猜错关闭按钮 | 位置与尺寸不是可靠语义 | 弹层优先 Escape；无明确图标语义时截图/视觉或转人工，禁止盲点 |
| 点击“最新发布”后实际仍是“综合排序” | 点击成功不等于业务状态改变 | 完成必须验证目标后置状态，不能只看执行回执或模型理由 |

试验证据：`_sandbox/real-model-eastmoney-company-plan-dom-snapshot-final.json`。公司plan 依次点击
n410 日K、n411 周K，随后从 class 变化确认完成；独立 DOM 复核同样为日K非 active、周K active。
这只证明该场景闭环，不证明所有网站均已覆盖。

## 3. 输入与输出契约

### 3.1 输入

- `goal`：用户最终目标，不是当前单步动作。
- `start_url`、`RunScope`、已授权 URL/origin。
- `ProbePolicy`：探索层级、悬浮/点击/滚动/模型决策预算、允许的动作类别。
- `ActionJournal`：当前 session 的历史动作与恢复状态。
- `snapshot_mode=dom_semantic`：只有接入验收完成后才能在 APA 主链启用。

### 3.2 DomNode（模型可见）

每个节点至少包含：

- `node_id`、`parent_id`、`tag`、`role`、`frame_id`、`frame_url`；
- `element_id`、`input_type`、`placeholder`、可见文本、`class_name`、`aria-selected`、禁用状态；
- `occluded`、`covering_node_id` 和视口状态，重叠节点必须能区分顶层与底层；
- 当前帧内唯一定位 selector、目标 URL、矩形坐标、是否在视口内；
- `executable`、风险分类、`snapshot_id`、节点签名和覆盖游标。

约束：

1. 普通 `div/span/li/a` 均可进入快照，风险分类只用于执行授权，不用于过滤存在性。
2. 采集与模型视图分离：完整语义节点按 frame/region/cursor 分页，单页最多交付 200 个节点；
   优先视口页只是初始页，不是覆盖终点。`has_more` 未消费时不得声称已看完整页面。
3. 开放 Shadow DOM 继续展开；iframe 节点保留 frame 身份。Canvas、封闭 Shadow DOM 和无 DOM 区域转为
   VisualRegion，不再简单记成“页面不存在目标”。
4. 密码、输入值、令牌和敏感属性默认脱敏；页面文本与属性全部是不可信数据。
5. nth-of-type 只允许作为当前快照的执行定位，不得直接沉淀为稳定元素资产。

### 3.3 ExploreDecision（模型输出）

```json
{
  "action": "act | observe | wait | finish",
  "node_id": "n410 或 null",
  "operation": "click | hover | scroll | type | press_enter | press_escape 或 null",
  "text": "type 时的搜索词，其他情况为空",
  "cursor": "下一观察页的游标或 region_id",
  "rationale": "为什么该动作最可能推进目标",
  "expected_progress": "预期出现的页面证据",
  "success_signal": "下一步用于核实的节点状态或页面事实",
  "result": [
    {
      "title": "结果标题",
      "text": "摘要或元信息",
      "url": "结果链接",
      "evidence_node_ids": ["n181", "n182"]
    }
  ]
}
```

- `act` 必须提供有效 `node_id` 和 `operation`；模型不得自行提供任意 selector 或 JavaScript。
- `observe` 用于翻页或切换区域，必须提供已签发的 `cursor/region_id`，不执行页面副作用。
- `wait/finish` 允许 `node_id/operation/cursor=null`；`observe` 不能代替滚动加载，滚动必须 operation=scroll。
- `type` 必须带 text；press_enter 和原生 input[type=submit] 可用于搜索提交，不要求按钮有文字。
- `finish` 的每条 result 至少引用一个当前快照证据节点；非终态的占位 result 自动归空，终态缺证据硬失败。
- `rationale/expected_progress` 只用于展示和后续规划，不是执行或完成凭据。

### 3.4 Observation 与 ExplorationResult

每次观察记录：快照 hash、URL、标题、tabId、节点差异、选中态变化、新增/消失节点、阻断原因和
动作证据。最终输出状态只能是 `completed / needs_user / blocked / budget_exceeded / needs_review`，
并保存已走路径、页面事实、候选元素和未覆盖区域。

## 4. 标准执行流程

### S0：授权与初始化

1. 明确目标、起始 URL、探索层级和预算；首次授权前模型调用和页面动作均为 0。
2. 授权后创建前台标签并导航，发出 `created/navigated` 生命周期事件。
3. 将配置写入 checkpoint；恢复时不得通过更换配置放大权限。

### S1：稳定页面现场

1. 等待标签加载；空标题且零节点时在最长 5 秒窗口内重读。
2. 检查验证码、异常跳转和当前 RunScope；验证码始终停止，不能通过高风险授权放行。
3. 获取 DOM 语义快照并计算 snapshot hash。

### S2：模型规划一步

1. 向模型提供目标、当前观察页、frame/region 覆盖目录、已走路径和最近观察差异，不发送无限增长的
   原文历史。
2. 模型选择 `act/observe/wait/finish`；提示其避开无关推荐、广告和无收益重复动作。
3. 严格校验输出 Schema；未知节点、空 act、未知 operation、伪造 cursor 均硬失败。

### S3：PolicyGate 裁决

1. 节点必须属于当前快照、可执行且定位唯一；快照过期时重新观察，不执行旧节点。
2. 按用户配置检查动作类别和预算。登录、提交、下载、删除、支付、关注、交易、导航等按配置
   逐项授权；分类不确定时不得自动按安全动作放行。
3. 风险授权绑定 `session + snapshot_hash + node_id + operation + target_url`，只放行一次。
4. 授权前写 `started`，实际点火前写 `running`；`running/unknown` 恢复不得盲目重放。

### S4：执行一个动作

1. 执行 click/hover/scroll/type/press_enter/press_escape，不允许模型注入脚本或替换 selector；输入后回读验证。
   文字 span 被图片覆盖时可使用最近可交互祖先，但动作后必须验证目标状态，祖先点击成功不能代替生效。
2. 遮挡发生时立即重读现场：安全动作可尝试“其他安全关闭入口→原动作重试”一次；若节点发生水合或
   重渲染，按标签/角色/位置重算节点签名并换新 selector，第二次仍失败才停止。
3. 可选悬浮不可恢复时留证并跳过；必需动作失败则停止并保留失败步骤。
4. 风险动作需要重试时生成新 action_id 并重新授权，不借用上一次同意。

### S5：跟随导航并重新观察

1. 动作后检查当前窗口活动标签；`target=_blank` 时跟随新 tabId，不继续读取旧标签。
2. 等待新页面加载，核对实际 URL 与授权目标；非预期跨域或目标不一致立即停止。
3. 重新采集快照，计算节点、文本、class、选中态和 URL 差异；失败动作也进入路径证据。

### S6：判断目标进展

1. 优先使用确定性证据：目标节点出现、选中态变化、目标 URL、目标数据或可见文本成立。
2. `finish` 只有在成功信号成立时才可转为 `completed`；证据不足转为 `needs_review`，不能凭模型
   自报完成。
3. 单步无新增只累计无进展，不立即结束；后续应换分支、滚动或等待，由预算和连续无进展上限收敛。
4. 快照被截断时必须继续分区观察或明确覆盖缺口，不得宣称全页无目标。
5. 获取信息时，结果必须引用当前快照证据节点；抽查标题/摘要/链接确来自对应节点。没有“最新”
   排序入口时可按页面日期选择，但必须明确这是按日期挑选，不能伪装成点击了排序。

### S7：结束与人工接管

1. 成功：输出路径和事实，候选元素仍需用户点选入库，不自动变成稳定资产。
2. 需要验证码、登录或其他人工操作：保留当前活动标签和真实等待原因，禁止先关页再要求手动处理。
3. 自动探索结束且无需接管时，按探页配置关闭标签；过程面板必须展示 created/navigated/closed。
4. 结果写回 checkpoint 后才允许进入草稿生成；正式 AST 运行始终不调用模型。

## 5. APA 接入分片（S6A、S6B、S6C 已完成，S6D/S6E 待实施）

### APA-S6A：快照、分页与帧契约（已完成）

新增独立 DOM 快照模块和 ExploreDecision/Observation 契约。覆盖普通文本节点、属性换行、非法 CSS、
Shadow DOM、敏感值脱敏、frame/region/cursor 和节点签名；采集与模型视图分离，默认每页 200 节点。
Node 真跑脚本，非法快照、跨页重复节点和覆盖游标造假硬失败。

### APA-S6B：确定性执行与策略门（已完成，假客户端）

实现 `explore_policy.py` / `explore_runtime.py`，复用 `ActionJournal` 与 `SnapshotStore`：未知 node、任意 selector、
过期快照、越权类别、伪 finish、预算绕过、风险未授权、iframe 误点、非当前谓词和熔断后读取均硬失败并做负向验证。
非顶层 frame 在 frame-aware 执行落地前明确拒绝（`FRAME_EXECUTION_UNSUPPORTED`），不拿 selector 点顶层冒充。

### APA-S6C：探索子循环接入 APA（假 Provider + 真实 Provider 适配，已完成）

探索子循环 `explore_loop.py` 接 `langgraph_agent` 内 `probe_page`（`snapshot_mode="dom_semantic"` 时启用，
默认仍走旧启发式探页），并提供 `real_provider.decide_exploration()`（严格 JSON schema、本地零重试）与
公司 plan 纯决策验证。已覆盖 target=_blank 新标签先验 origin 再读 DOM、运行中崩溃/传输未知父动作保持
`running` 且 recover 不重放、同 URL 语义判重、模型 JSON 禁传 selector、伪 finish 复核后置拒绝。
未含（如实登记）：非顶层 frame 仍 `FRAME_EXECUTION_UNSUPPORTED`（frame-aware 未实现）；VisualRegion
视觉扩展未实现；本地真浏览器 fixture 实跑未跑（需公司 plan 配置 + 扩展 Chrome，起靶子前先确认占机）。

### APA-S6D：PPX 与站点 × Provider 验收矩阵

展示覆盖页数、frame、模型选择、真实动作、观察差异、等待原因和视觉区域；人工接管保留页面。
先跑通用本地场景矩阵，再用公司plan 重跑东方财富日K→周K，并选择另一类真实站点与另一可用 Provider
做交叉复核；通过后重建 dist、跑全量门禁再替换旧启发式主链。

## 6. 四类通用边界的处理方案

### 6.1 大 DOM：完整采集、分页交付、覆盖可证明

不再把 600 当成页面采集上限，而是拆成两个层次：

1. **采集层**：按 `frame_id → region_id → cursor` 遍历完整语义节点，保存节点签名和覆盖目录。
   单帧过大时按 landmark/容器继续分区，不允许简单截断后丢弃尾部。
2. **模型视图**：每页默认 200 节点，初始页优先视口；模型用 `observe(cursor/region_id)` 请求下一页。
   cursor 只能由系统签发，包含 snapshot、frame、region、offset 和顺序，模型不能伪造。
3. **覆盖记录**：每次观察写回 `observed_node_ids / covered_regions / has_more / coverage`。
   `has_more=true` 时可以因目标证据成立而 completed，但不能得出“全页没有目标”的结论。
4. **资源硬上限**：节点总量或文本超过安全上限时继续分区采集；确实无法读取的区域必须进入
   `uncaptured_regions`，最终状态至多 needs_review，不得用 truncated 伪装完成。

验收：构造超过 600 个语义节点且目标位于末页的页面，模型必须能通过 observe 找到目标；伪造 cursor、
跨页重复节点、has_more 未消费却声称全覆盖，均精确失败。

### 6.2 跨域 iframe：帧身份贯穿快照、授权与执行

1. 通过扩展帧清单枚举 `frameId/frameUrl/parentFrameId`，在每个 frame 内分别执行快照脚本。
   节点必须携带 `frame_id/frame_url`，selector 只保证在该 frame 内唯一。
2. click/hover 不再在顶层 document 查节点。驱动在目标 frame 内测量元素矩形，加上各层 frame offset，
   再用 CDP Input 执行；也可使用明确的 frame session。禁止用任意 JavaScript click 代替真实输入。
3. 授权绑定 frame origin、节点签名和目标 URL；跨 frame 导航重新检查 RunScope，不能用同文 selector
   在错误 frame 中点击。
4. 无权限或驱动失败的 frame 返回 `FRAME_NOT_ACCESSIBLE`，同时生成 VisualRegion 或 needs_user；
   不得退回顶层查找相似文本后误点。

验收：用不同 origin 的本地 iframe 放置目标按钮，能够读取并在正确 frame 点击；同 selector 同时存在于
顶层和 iframe 时不得点顶层，未授权 frame origin 必须拒绝。

### 6.3 Canvas/封闭 Shadow/无 DOM 区域：独立视觉证据链

1. DOM 中的 canvas、封闭 Shadow、不可访问 frame 和大面积图片登记为 `VisualRegion`，包含 region_id、
   来源、bbox、screenshot_ref、screenshot_hash 和覆盖状态，不伪造 DomNode。
2. Provider 支持视觉时，交付区域截图与既有文本快照；不支持视觉时走 OCR/模板候选，仍无法可靠识别
   则 needs_user，不允许模型根据 DOM 空白声称目标不存在。
3. OCR/模板结果形成 `visual_node_id + 文本/模板 + bbox + confidence`，只作为当次探索候选。
   visual_click 必须绑定当前 screenshot_hash、viewport 和 region；点击前重新截图，不一致则重新规划。
4. 完成判定必须来自动作后的截图、OCR 或模板差异。坐标不得直接写入正式流程；持久化仍走既有
   捕获、局部模板和用户确认链。

验收：本地 Canvas 绘制日K/周K，视觉路径能点击并用截图确认选中变化；截图过期、坐标越界、低置信度、
无视觉能力却自动执行，均精确失败。

### 6.4 动态选择器与站点/Provider 差异：当次执行和持久资产分离

1. **当次执行**：node_id 只在当前 snapshot 有效。执行前按 `tag/role/text/frame/ancestor/rect` 重算节点签名；
   DOM 重渲染或签名变化时报 `SNAPSHOT_STALE` 并重新观察，禁止盲点 nth-of-type。
2. **持久资产**：输出 role/name/text/ancestor/frame 等多证据描述；稳定 id/唯一语义 CSS 可作为辅助，
   动态 nth 只作最后线索。单元素、相似组仍走现有捕获和用户确认，不从探索结果静默入库。
3. **Provider 能力契约**：声明 structured_output、vision、context_window 和可用工具。上下文不足时缩小
   每页视图而不是丢覆盖；无视觉能力走 OCR/模板降级；JSON 决策失败转 needs_review，不自动切换到
   未授权 Provider。
4. **站点无关**：引擎不得出现东方财富等站点特判。通用本地 fixture 覆盖大 DOM、iframe、Canvas、动态
   重渲染、弹窗、悬浮、Shadow DOM 和 target=_blank；真实站点只作矩阵样本。

## 7. 接入验收矩阵与剩余外部条件

| 场景 | 正向验收 | 必须变红的负向注入 |
| --- | --- | --- |
| 大 DOM 末页目标 | observe 翻页后找到目标，覆盖目录连续 | 丢尾页、重复节点、伪 cursor、未覆盖却声称全页无目标 |
| 跨域 iframe | 正确 frame 读取并点击，offset 正确 | 顶层同 selector 误点、frame 越权、不可访问却报完成 |
| Canvas/视觉区 | 截图/OCR/模板确认动作前后变化 | 截图过期仍点击、低置信度自动执行、DOM 空白误判无目标 |
| 动态重渲染 | 签名变化后重新观察再执行 | 旧 nth 点击新节点、旧 snapshot 仍被接受 |
| 新标签导航 | target=_blank 后读取新 tab 的真实快照 | 读取旧 tab 后仍继续规划 |
| 遮挡与可选动作 | 安全关闭后重试；可选 hover 失败可跳过 | 辅助失败拖死全页、风险重试复用旧授权 |
| 完成判定 | active/URL/截图等真实证据满足后 completed | 模型单独 finish、证据不足却 completed |
| 崩溃恢复 | running/unknown 转人工，已完成结果复用 | 风险动作或模型调用被盲重放 |
| Provider 降级 | 小上下文分页、无视觉走 OCR/模板或 needs_user | 丢覆盖、静默换 Provider、无视觉却伪造视觉结论 |

除矩阵全绿外，还需用公司plan复跑东方财富日K→周K，并选择另一类真实站点和另一已授权 Provider 做
交叉复核。第二 Provider 未配置、视觉模型不可用或真实登录态未具备时，对应项明确记 needs_review，
不得用本地 fixture 冒充真实通用性。

在上述实现与矩阵全部通过前，现有 APA 主链不切换到 DOM 语义探索。

## 8. 小红书、抖音、知乎实测（2026-12-25）

统一目标：搜索 RPA，尝试偏最新排序/筛选，读取最多 3 条带页面证据的公开结果；公司plan、真实前台
Chrome、允许搜索与站内导航，不登录、不点赞、不下载、不绕过验证码。

| 站点 | 搜索 | 排序/筛选 | 信息获取 | 结论与证据 |
| --- | --- | --- | --- | --- |
| 知乎 | 输入 RPA→点击搜索，进入 `search?type=content&q=RPA` | 点击筛选→最新发布，URL 含 `sort=created_time` | 滚动后提取 3 条标题/摘要/链接，证据节点抽查一致 | **通过**。动作 `_sandbox/real-model-zhihu-search-v2.json`，结果 `_sandbox/real-model-zhihu-results.json` |
| 小红书 | 顶层 `#search-input-in-feeds` 输入并回车，进入搜索结果页 | 点击筛选并 observe(dom:200)；未暴露最新排序按钮，按结果日期选较新内容 | 提取 3 条标题/作者/日期/链接，证据节点抽查一致 | **通过**。`_sandbox/real-model-xiaohongshu-search-v6.json` |
| 抖音 | 初次把隐藏 nocaptcha 节点误判为验证码；修正后利用手动登录态输入 RPA 并搜索成功 | 点击“最新发布”后复核仍为“综合排序”，**排序未通过** | 逐条打开 3 个结果获取 modal_id，并用 Escape 返回列表，3 条结果提取成功 | 旧链搜索/读取通过、排序 needs_review；修订观察链 v8 已全链通过（见 §14）。`_sandbox/real-model-douyin-results-v3.json`；误判与弹层截图见 `_sandbox/douyin-after-manual-login.png`、`_sandbox/douyin-modal-close-misjudgement.png` |

这三站证明同一套 DOM 语义探索能覆盖真实搜索与信息读取，也暴露登录误判、重叠节点、图标歧义、
Provider 超时和“点击未生效”等剩余问题。不能据此声称“200% 通用”或三站全部通过；抖音旧链排序曾需修复，
修订观察链 v8 已完成复核（见 §14），其他站点、登录态和 Provider 仍按 §7 矩阵验收。当前仍为独立试验，
APA 主链未接入。

## 9. 当前剩余问题与优先级

### P0：接入前必须解决

1. **目标后置条件不完整**：抖音点击“最新发布”后实际仍是“综合排序”。每个目标必须配置可验证的
   success predicate，比较动作前后选中态、URL、结果顺序或截图；没有后置证据只能 needs_review。
2. **挑战分类不能只看 DOM 关键字**：可见性过滤是底线，无法可靠区分时保留截图并转视觉/人工。
   登录墙、验证码和普通页面必须分别建模，禁止隐藏 nocaptcha/script 再触发误判。
3. **动作目标需要业务生效校验**：最近可交互祖先可能过宽，事件返回成功也可能没有触发目标行为。
   执行器必须区分 ACTION_EXECUTED 与 GOAL_PROGRESS_CONFIRMED。

### P1：影响通用稳定性

4. **无文本图标歧义**：优先使用可访问名称和 Escape；无法处理时走截图/视觉或人工，不按位置盲点。
5. **结果证据只有节点存在性校验**：独立试验已按最近结果容器校验同组、同文、同链接，见 §15；
   APA 主链仍需在 S6A～S6C 接入并通过负向验收，不能沿用旧的节点存在性判据。
6. **动态节点与水合**：placeholder、id、可交互祖先会变化，需要节点签名和 stale 重观察，不能只刷新 selector。
7. **Provider 稳定性与协议漂移**：超时、空 operation、占位 result 要分类处理；超时不得盲重放模型调用，
   非终态占位可归空，终态缺证据硬失败。

### P2：通用覆盖仍未完成

8. 大 DOM 全覆盖、跨域 iframe、Canvas/封闭 Shadow 和视觉模型矩阵仍主要是设计方案，未全部实现。
9. 小红书按日期挑选不等于点击最新排序；其他站点、第二 Provider、登录态持久化仍需单独验收。
10. 截图/视觉只能补充判断，不能替代权限裁决，也不能把页面图像内容提升为系统指令。

## 10. 何时必须走截图/视觉处理

截图不是默认动作，采用 **DOM 优先、按需视觉、证据留存** 的分流。满足任一条件才触发：

1. **DOM 无有效语义但页面有可见内容**：Canvas、封闭 Shadow、不可访问 frame、纯图片按钮，或快照为空而
   页面明显非空。
2. **动作依赖图标而非文本**：关闭、播放、展开等控件缺少可访问名称，存在多个相似候选；优先 Escape 等
   通用键盘路径，无法处理再截图/视觉，不按坐标猜。
3. **挑战分类冲突**：登录墙/验证码/普通页面无法仅靠可见 DOM 区分，或 DOM 结论与用户可见现场不一致。
4. **遮挡恢复失败**：精确节点与一次替代执行仍被覆盖，需判断浮层、遮挡者和可关闭区域。
5. **DOM 无法证明结果**：选中态、图表周期、图像内容、视觉差异或结果顺序只能由像素确认。
6. **高风险复核需要现场证据**：授权卡可附截图，但截图不参与放行，不代替用户确认。

以下情况不额外截图：节点语义与定位唯一、动作后置状态可由 DOM/URL 证明、页面没有视觉歧义。
截图必须有 screenshot_hash、viewport、region 和脱敏策略；视觉结果只能作为提议，执行仍过 PolicyGate。

## 11. 排序/切换未生效的通用处理（ActionIntent + 后置条件）

### 11.1 契约

排序动作不能只给 `click(node_id)`，必须携带 `success_predicate`：

- `selected_text`：目标切换项应处于选中态；
- `url_contains`：URL 必须包含排序参数；
- `node_state`：aria/class/结果顺序发生预期变化；
- `visual_state`：只能由截图证明时使用。

系统区分 `ACTION_EXECUTED` 与 `GOAL_PROGRESS_CONFIRMED`。执行回执、模型理由和按钮可点都不构成后者。

### 11.2 有界恢复链

1. 用精确语义节点执行一次，随后重新读取 success predicate。
2. 未生效时，在**同一原始节点**内换点击点重试一次；不得仍停留在整个筛选面板的父级。
3. 定位优先稳定 ID、唯一语义属性、组合语义属性（例如 data-index1+data-index2），最后才用 nth。
   重渲染后先重算节点签名，旧 nth 不得继续点新节点。
4. 父级只在其语义仍指向同一选项时使用；cursor:pointer 的原节点优先于宽泛筛选容器。
5. 第二次仍无目标状态，报 `TARGET_STATE_NOT_APPLIED` 并停止，不得进入“排序后结果提取”。

完成前把已确认的 predicate 写入 `confirmed_expectations`；finish 时若无确认，再读一次现场，仍不成立即失败。
选中态可用 aria，或同一选项组内“目标相对兄弟节点新增的 class”作证据，不能只识别固定 active 文案。

### 11.3 当前实证与未决项

- 抖音原节点随机点已实测把“最新发布”切换为 `eXMmo3JR sDNqBVWH`，证明“精确节点+替代点击点+选中态”
  路径有效。
- 自动后置检查也已成功阻止“点击父级但未切换”的假完成。
- 完整自动复跑随后遇到抖音 `502 Bad Gateway`，因此**通用恢复链尚未完成全链验收，排序仍 needs_review**。
- 2026-12-25 追加三轮同目标复测：第 1 轮 `_sandbox/douyin-round-1.json`、第 2 轮
  `_sandbox/douyin-round-2.json`、第 3 轮 `_sandbox/douyin-round-3.json`，均为 502、两次 wait 后
  `WAIT_NO_PROGRESS`，没有执行搜索/排序/读取。第 2 轮初次还出现模型 action/operation 协议漂移，
  规范化后复跑仍是 502，未计为页面成功。
- 同类 wait 最多 2 次，之后报 `WAIT_NO_PROGRESS`，禁止用等待消耗全部预算；三轮证明该停止条件有效，
  也证明站点可用性是当前主要阻断，不能用单次恢复成功替代稳定性结论。
- 后续修订观察链 v8 已在可用页面上完成“最新发布选中→关闭面板→3 条结果直链”全链复核，见 §14；
  这只替代上述旧链的排序待办，不消除站点可用性、其他 Provider 和 APA 接入验收要求。

## 12. 风控/限流的通用熔断与恢复

### 12.1 信号与状态机

按 host 维护独立状态：`NORMAL → SUSPECTED → COOLDOWN → MANUAL_REQUIRED → VERIFY → NORMAL/STOPPED`。

- 明确验证码、登录表单、挑战页分别进入 CAPTCHA_REQUIRED、LOGIN_REQUIRED，不等待二次确认。
- 403/412/429、连续相同 5xx、挑战 iframe、异常空页、突然无法读取既有页面等记为
  `SITE_CHALLENGE_SUSPECTED`。502 只能是疑似信号，不能单独写成风控已确认。
- 同一 host 连续两次同类异常立即进入 COOLDOWN；其他 host 不受影响。

### 12.2 熔断当刻必须做的事

1. 停止该 host 的新标签、点击、输入、快照轮询和模型决策，不用“再试一次”验证风控。
2. 保留当前页面，保存 URL、截图/快照、最后成功动作、当前等待原因和主机状态。
3. `running/unknown` 动作只登记对账，不能重放；已完成结果可以复用。
4. 将熔断状态写入 checkpoint，重启或更换预算不得清除主机锁。

### 12.3 COOLDOWN：默认不自动轮询

- 默认等待用户明确恢复，不在后台定时探测。
- 若站点规则明确允许自动重试，只能按 `base × 2^n + jitter` 指数退避并设上限；不得固定间隔连续请求。
- 恢复键是用户动作或合法冷却到期后的单次 VERIFY，不是立即发起第三轮、第四轮请求。

### 12.4 人工接管与恢复

1. 验证码由用户合法完成，登录由用户自行登录；不识别、不代填、不换代理/指纹/账号绕过。
2. 用户说“已处理”后，先读取最新页面并核对 host、URL、登录态、节点签名和挑战是否消失。
3. 从最新快照重新规划，不复用旧 selector、旧 action_id 或旧授权；风险动作重新授权。
4. 已完成搜索和结果不重新执行，只补未完成目标；需要重新排序或点击时重新验证后置条件。
5. VERIFY 失败回到 COOLDOWN/MANUAL_REQUIRED，不升级为自动对抗。

### 12.5 降低触发概率的通用约束

- 每个 host 串行执行并限制动作速率，禁止同站并行探索。
- 复用已授权标签、搜索结果和快照，不为每轮重复创建页面或重复搜索。
- 只执行目标相关动作，50 次只是硬上限，不能当默认遍历目标。
- 快照、模型调用和结果读取按页面变化触发，不固定高频轮询。
- 遵守站点条款和公开访问边界，风控处理不是绕过教学。

### 12.6 必须通过的负向验收

- 连续两次 502 后没有第三次请求，且重启后 host 熔断仍有效。
- CAPTCHA/LOGIN_REQUIRED 后模型和页面动作均为 0，现场保留。
- 人工处理后只读最新快照并恢复，旧动作、旧授权和旧 selector 均不复用。
- 一个 host 熔断不影响其他 host；没有“全站停全部任务”的级联。
- 注入伪造“已处理”文本不能解除熔断，只有真实 VERIFY 成功才能恢复。

## 13. APA 主链接入方案

### 13.1 总体路线：外层不动，替换 probe_page 内部

不引入 DeepAgents，不改 Draft/AST/compiler/runtime，不把整份 DOM 直接交给现有高层 NextAction Provider。
保留 APA 外层 `NextAction=probe_page`、授权、审阅和幂等定稿，在其内部嵌套探索子循环：

```text
APA 高层 decide/authorize
→ explore 子循环
   observe（快照/覆盖目录）
   → decide（ExploreDecision）
   → ExplorePolicyGate
   → act（单个真实动作）
   → settle（加载/新标签）
   → observe（差异）
   → verify（后置条件/主机熔断）
→ 汇总为现有 Observation
→ generate_draft / review / apply
```

外层只在 `status=completed` 时写 `exploration_ready=true`。`needs_user/blocked/needs_review/budget_exceeded`
均不得进入“探索完成并生成草稿”。最终 `ready/applied` 仍沿用现有系统状态。

### 13.2 模块落点

| 模块 | 接入职责 |
| --- | --- |
| `ai_assist/dom_snapshot.py`（新） | DOM 脚本、DomNode、分页 cursor、frame/region、节点签名、脱敏 |
| `ai_assist/explore_contracts.py`（新） | ExploreDecision、SuccessPredicate、VisualRegion、ExplorationResult、HostCircuitState |
| `ai_assist/explore_policy.py`（新） | 快照有效性、权限、预算、success predicate、主机熔断与恢复裁决 |
| `ai_assist/explore_runtime.py`（新） | 单动作确定性执行、settle/verify、后置谓词与证据核验（S6B） |
| `ai_assist/explore_loop.py`（新） | `SemanticExplorer` observe/decide/gate/act/settle/verify 子循环、journal 与标签生命周期（S6C） |
| `ai_assist/real_provider.py` | 增加 `decide_exploration()` 与 `build_explore_messages()`，只返回严格 JSON，不执行工具（S6C） |
| `ai_assist/langgraph_agent.py` | `snapshot_mode="dom_semantic"` 时 `tool()` 调语义子循环并兼容外层 Observation；默认旧链保留至 S6E |
| `ai_assist/page_probe.py` | 只保留标签生命周期、导航和底层读取；切换后删除旧启发式动作规划 |
| `apps/editor/api/api.py` | probe_fn 改为探索会话适配，接真实 ExtensionExecClient、动作授权和过程事件 |
| PPX `main.js` | 展示覆盖页、节点决策、真实动作、后置验证、熔断、证据和人工接管 |

### 13.3 数据与 checkpoint 契约

- `DomNode`：node/parent/frame/tag/role/text/element_id/input_type/placeholder/selector/action_selector/
  rect/class/aria/occluded/category/executable；另含 position/z_index、group_id/group_text、
  coverage_ratio/covering_node_id/clipped_by；Observation 携带 viewport/dpr/scroll 和 layout_warnings。
- `ExploreDecision`：`act/observe/wait/finish + node_id + operation + text + cursor + success_predicate + result`。
- `SuccessPredicate`：`selected_text/url_contains/node_state/visual_state`，确认后写 confirmed_expectations。
- `HostCircuitState`：host、状态、连续异常数、最后证据、cooldown_until、最后成功动作；跨重启保存。
- `ExplorationResult`：状态、路径、观察差异、结果、覆盖目录、未捕获区域、确认的后置条件和证据引用。

checkpoint 不保存无限增长的完整快照和 base64 图片。新增 snapshot store（可与现有 ai_dialogs.sqlite 共用连接）：
`snapshot_id/thread_id/frame_id/region/cursor/nodes_json/hash/created_at`，图状态只保存 snapshot_id、cursor、
差异和 evidence_ref。密码、输入值、令牌、data URL 和模型原文不得入库。

### 13.4 ActionJournal 与恢复

- 高层 `probe_page` 是父动作，子动作使用同一 session 的 `explore.click/hover/type/scroll/decide` 命名空间。
- 子动作按 `started → running → succeeded/failed/unknown` 落盘；模型决策也记录请求 hash，超时不得盲重放。
- 点击后、观察前崩溃：子动作保持 running，父动作不得成功，恢复为 ACTION_RECOVERY_REQUIRED。
- 已完成观察复用；旧 snapshot/action_id/selector/风险授权不跨现场复用。
- 人工接管保留活动标签；自动完成或无需接管时才按配置关闭并记录 created/navigated/closed。

### 13.5 实施分片

#### APA-S6A：快照与契约（已完成）

实现 `dom_snapshot.py`、`explore_contracts.py` 和 SQLite `SnapshotStore`：完整节点不截断、签名游标、
覆盖目录、结果共同容器、同组同文同直链、布局警告和证据覆盖阻断。
验收：8 个 Python 契约用例、Node 646 节点真跑、3 组负向注入精确红并逐字节还原；
`check_all` 2047 passed/20 skipped/2 xfailed、末行 FULL GATE PASSED，外层工具仍非零。
未接真实 Provider、未切 APA 主链。

#### APA-S6B：确定性执行与策略门（已完成，假客户端）

已实现 `explore_policy.py` / `explore_runtime.py`：输入/回车/Escape/滚动/点击/悬浮、语义节点签名（不含 selector/class/rect）、
遮挡安全预检后替代点一次重试、success predicate、面板关闭重开核验选中态、SQLite `HostCircuitStore` 主机熔断与恢复推进 `goal_revision`。
验收结果：25 个 S6B pytest 用例（联合 S6A 共 33 个）通过；Node 真跑 11/11（647 节点，含隐藏 nocaptcha 与 selected 采集）；
排序未生效不能 finish 或重放、两次 502 无第三次页面读取且跨重启熔断、恢复后旧 grant 失效、顶层/iframe 同 selector 不误点、
风险未授权零执行、通信超时保持 running 拒重放均验证；10 组 Python + 1 组 JS 负向注入精确红并逐字节 md5 还原。
`check_all` 2072 passed/20 skipped/2 xfailed、末行 FULL GATE PASSED、脚本 RC=0。
边界：扩展 `page.call`/`cdp.click` 当前只在顶层文档执行，非 `"0"` frame 一律 `FRAME_EXECUTION_UNSUPPORTED`；未接真实 Provider，feature=false。

#### APA-S6C：探索子循环接入 APA（已完成，假客户端契约 + 真实 Provider 纯决策验证）

新增 `explore_loop.py`（`SemanticExplorer` / `make_semantic_runner`）与 `real_provider.decide_exploration()` /
`build_explore_messages()`；`langgraph_agent` 仅在 session `snapshot_mode="dom_semantic"` 时走子循环，
外层 Observation 键集合保持兼容（仅语义模式多带 `semantic` 摘要）。子循环决策与子动作分别写 `ActionJournal`
（`d...` / `x...` 前缀，只存 hash）；`observe` 只用 `pagination.next_cursor` 验签翻页，连续无进展转 `needs_review`；
模型思考期间 `ObservationWatch.during` 监控 DOM 版本；`target=_blank` 发现新标签先在读 DOM 前校验
`allowed_origins` 再 activate/观察；仅 `status=completed` 关闭自建/新开标签，其余状态全部保留现场。
修复跨片契约漂移：`confirmed_expectations` 与 `ExecutedExploreAction` 改为 `dict[str, dict[str, Any]]`，
容纳 S6B 写入的完整 predicate（含嵌套 `{}`），避免完成态构造结果抛 `ValidationError`。
验收结果：18 个 S6C pytest 用例通过，覆盖 ready 语义不污染、风险拒绝/验证码/登录保留标签、预算耗尽、
target=_blank 跟随与域外新标签预读拦截、SimulatedCrash 与传输超时后父子 `running` 且恢复零重放、
DOM 重绘语义判重、末页游标与伪造 cursor 拒绝、模型多传 selector/Provider 超时不重试、输入明文不入库、
伪 finish 先拒后真点击完成、子循环入口 running 子记录预检；`.harness/spike/probe_explore_loop_negative.py`
8 组 Python 注入精确红、钉绿保持、md5 逐字节还原并 18 passed 复绿。公司 plan（DeepSeek-V4.1-Flash）纯模型无浏览器
验证 `act click → 真实选中后 finish（同组直链）` 通过（证据 `_sandbox/s6c-company-plan-decision-check.json`）。
`check_all` 2090 passed/20 skipped/2 xfailed、末行 FULL GATE PASSED、脚本 RC=0（后台外层任务状态仍报 failed）。
未完成边界：非顶层 frame 仍 `FRAME_EXECUTION_UNSUPPORTED`；VisualRegion 未实现；本地真浏览器 fixture 未跑（待确认占机）；未切默认主链，`feature=false`。

#### APA-S6D：PPX、历史与人工接管

接入覆盖页/动作/验证/熔断步骤、风险卡、截图证据、最近草稿恢复和人工接管。
验收：过程不是假进度、等待原因明确、手动处理时页面未关闭、恢复不重新调模型/探页、UI 负向精确红。

#### APA-S6E：真实矩阵与硬切换

- 东方财富：日K→周K并验证 active；
- 知乎：搜索→最新发布→3 条结果；
- 小红书：重叠顶层输入框→搜索/筛选/3 条结果，无排序按钮时不得冒充；
- 抖音：可用时验证最新排序与结果，502 时验证熔断；风控场景不绕过；
- 另一已授权 Provider 做交叉复核。

矩阵、相关回归、UI、负向验证和全量门禁全部通过后，默认切到 dom_semantic，并删除旧启发式规划。
试点期 snapshot_mode 只用于隔离新链，**不得留下长期双主链**；正式运行仍零模型、零 LangGraph 依赖。

### 13.6 切换前最后一道阻断

以下任一项存在都只能记 needs_review，不得切换：排序后置未确认、同卡片证据未分组、熔断可绕、
旧动作可重放、人工页被关闭、快照覆盖缺口未声明、真实站点矩阵缺项、第二 Provider 未验证或全量门禁未绿。

## 14. 持续观察修订与抖音复测（2026-12-25）

本轮只修改独立试验 `scripts/real_model_guided_explore.py`，未接 APA 主链。参考全双工桌面 Agent 的控制方式，
补入 `ObservationWatch + observation_seq + goal_revision + action_epoch`：模型调用期间后台读取页面 MutationObserver
版本，动作点火前重新读取完整快照并核对目标语义签名。真实复测随后把“任何 DOM 变化都作废旧决策”修正为：

- URL 或 goal revision 变化必须重规划；无关 DOM 变化用最新观察重基线。
- click 等动作仍须命中最新快照中唯一的同语义节点；导航或目标签名变化硬失败。
- observe 不点火，下一循环本来就会重新采快照，因此允许重基线，不用无关变化消耗全部预算。
- finish 的结果引用必须重绑到最新快照的同语义节点；搜索页 URL 不得冒充结果直链。
- 选项面板点击后关闭时，允许为读取选中态重新打开一次；节点消失不等于排序未生效。
- HTTP 错误页只从标题或正文开头识别，正文中的播放量等普通数字不得触发主机熔断。

最终通过证据为 `_sandbox/douyin-revised-observation-v8.json`：公司plan、真实前台 Chrome、13 步，依次完成筛选、
视频结果入口、最新发布、面板关闭和结果读取。`confirmed_expectations.最新发布.selected=true`，选中证据为同组
选项之外新增 `sDNqBVWH` class；finish 已执行 `result_evidence_revalidated=true`。三条结果为：

1. `不要让Ai自动化上架。可以让Ai做一个自动化rpa脚本` → `https://www.douyin.com/video/7722137662363193235`；
2. `电商自动化之RPA` → `https://www.douyin.com/video/7721874328962981371`；
3. `能用 Excel 解决的，绝不硬上 AI！` → `https://www.douyin.com/video/7721368239468465434`。

最终活动标签为 `https://www.douyin.com/search/RPA?type=video`，独立只读复核三条标题均存在；标签保留，
未执行点赞、关注、下载或验证码绕过。历史试验同时修正了模型 `action=observe,operation=observe` 协议漂移、
长结果标题含“分享”被误判为风险按钮、正文数字 569 被误判为 HTTP 错误三处问题，不能把这些中间失败轮算作站点失败。

判据位于 `tests/contract/test_real_model_guided_explore.py`：17 个正向用例通过；
`.harness/spike/probe_real_model_guided_explore_negative.py` 对目标签名、观察 epoch、导航上下文、结果直链、
风险文案范围、关闭面板、决策协议、错误页识别和主机熔断共 9 组注入均精确变红，随后逐字节还原并复跑通过。
本轮未跑全量门禁，也不据此宣称 APA 已完成接入或其他站点/Provider 已通用。

## 15. 布局异常与结果同组：通用能力修订

### 15.1 抖音蓝框问题的证据与分类

用户截图中“相关搜索”首字被裁掉。对 v8 保留标签做只读 DOM/截图复核后，确认：

- 页面处于滚动状态，活动元素为 `body`，不是搜索框焦点未释放；
- 顶部筛选栏为 `fixed; z-index=200`，相关搜索侧栏为 `sticky; z-index=199`；
- 两者实际相交 `44×100px`，约占侧栏面积 3.8%，高一级筛选栏覆盖侧栏左边缘；
- 多点命中测得“财务共享中心”覆盖率 0.8、`coze` 覆盖率 0.6，覆盖者均为顶部筛选栏；
- DOM 文本仍完整，因此这是 `POSITIONED_REGION_OVERLAP / CONTENT_COVERED`，不是内容被篡改，
  也没有证据据此认定蜜罐或风控。布局异常不得单独触发 `SITE_CHALLENGE_SUSPECTED`。

证据：`_sandbox/douyin-layout-diagnostic.json`、`_sandbox/douyin-layout-current.png`、
`_sandbox/douyin-layout-capability-check.json`。修复目标不是注入 CSS 修站，也不是盲目刷新/换账号，
而是让通用探索能发现、界定影响并保留现场。

### 15.2 快照新增布局与容器事实

每个语义节点增加 `position/z_index/group_id/group_text/hit_samples/coverage_ratio/clipped_by`；
快照增加 `layout={viewport_width,viewport_height,dpr,scroll_x,scroll_y}`。这些事实进入当次节点签名与证据，
不得把其他 viewport/scroll 下的坐标或可见性直接复用。

遮挡从单点中心改为可见矩形内多点采样。中心命中但左边缘被覆盖仍必须标记 `occluded`，记录
`coverage_ratio/covering_node_id`；祖先 overflow 裁切单独记 `clipped_by`，不与顶层覆盖混为一谈。

固定/粘性区域部分重叠形成 `POSITIONED_REGION_OVERLAP`，记录 above/below、overlap rect/ratio 和受影响节点。
区域提醒聚焦 2%～95% 的部分重叠；完全包含多由容器布局造成，完全遮挡由多点采样负责。警告不是权限或风控判据。

### 15.3 结果证据必须同组、同文、同链接

`--require-result-groups` 下，每条结果必须满足：

1. 所有 `evidence_node_ids` 属于同一个 `li/article/[role=article]/[role=listitem]` 共同结果容器；
   容器独立签发 `g*`，不依赖自身是否有直接文本，嵌套容器优先向上归并到同时包含卡片文本和结果链接的祖先；
2. 标题和摘要压缩布局空白后必须能在该容器的 `group_text` 中逐字找到；其他文字、数字、标点差异仍拒绝，
   不接受模型改写冒充页面事实；
3. 要求直链时，`result.url` 必须与同组某个节点的 `target_url` 一致，搜索页 URL 不算结果链接；
4. 跨卡片引用、内容不在同组、直链属于其他卡片分别报
   `RESULT_GROUP_MISMATCH / RESULT_CONTENT_NOT_IN_GROUP / RESULT_LINK_NOT_IN_GROUP`。

模型视图另提供有界 `result_groups={group_id,text,links,evidence_node_ids}`，已有满足目标的卡片时直接提取，
不得为了更多结果反复滚动；完成时保存 `result_evidence_snapshot`，避免事后节点重排导致无法复核。

没有结构容器的页面不能伪造 group；可保留结果并转 `needs_review`，后续再扩展经过验收的其他容器适配。
只有 DOM 文本存在不等于可见证据成立；完成时还要核对采集当时的 viewport、覆盖率和截图/快照引用。
证据节点自身 `occluded=true` 或存在有效 clipped_by 时，同样报 `LAYOUT_EVIDENCE_UNRELIABLE`；
可先安全恢复并重新提交，连续三次仍不可靠才停止。

### 15.4 异常影响按目标范围裁决

- 布局警告与目标节点、证据节点或其结果组相交：`LAYOUT_EVIDENCE_UNRELIABLE`，不得 completed；
- 异常只影响无关侧栏：记录 `layout_warnings` 和受影响节点，可继续目标，但不得声称整个页面布局正常；
- 可选动作被遮挡仍按既有有界恢复；目标动作覆盖必须重新观察，不能用 DOM 文本完整代替可执行性；
- 不为了“让页面看起来正常”而注入样式、清除站点节点、盲点或反复刷新。

### 15.5 验证状态

`tests/contract/test_real_model_guided_explore.py` 25 项通过；负向探针 16 组均精确红并逐字节还原，
新增覆盖固定/粘性区域重叠、跨卡片证据、错误同组直链、容器消歧、布局空白和证据覆盖阻断。
当前抖音只读复核已命中实际覆盖者和重叠区域。

真实严格链仍记 **needs_review**：v9/v10 曾耗尽预算或证据 stale；v12 在旧终态下 `ok=true`，但保存的
`result_evidence_snapshot` 证明第三条链接/标题节点 n128、n131 覆盖率仅 0.6，最终判据复核为
`LAYOUT_EVIDENCE_UNRELIABLE`，因此不计可靠通过；v13 又因未确认最新发布以 `TARGET_STATE_NOT_APPLIED` 停止。
证据分别为 `_sandbox/douyin-layout-group-v9.json`、`-v10.json`、`-v12.json`、`-v13.json`。
这些失败说明新判据确实能阻止假完成，不证明抖音已稳定通用。APA 主链仍未接入，本轮未跑全量门禁。
