# M129：桌面窗口指令支持「免会话直取」（会话为主 + 可选直取）

Status: `done`

（S1-S3 均已完成，见文末分节；收口时把 Status 从 `planned` 补成 `done`——`done` 不占 M52 的 active 位。）

拍板：2026-12-09 维护者确认做「影刀式每条指令可独立定位窗口」，方案选**并存**而非推翻会话模型。
依赖：**M128（desktop 双后端合并）之后开工**——否则同一组定位参数要在两套 manifest 各写一遍。
依据：`docs/yingdao-command-parity-2026-12-09.md` §2-②。

## 目标

桌面窗口类指令在「没给 sessionId、但给了定位条件」时，现场 attach 一个**临时会话**再复用原路径。
影刀那 7 个参数里的「获取窗口方式 = 窗口对象」证明对方也是混合模型，我方补齐的是另一半。

## 非目标

- 不移除会话模型，不改 attachWindow 的既有行为与输出。
- 不改 browser 侧（网页对象的等价需求另立，不在本里程碑）。
- 不做旧流程迁移。

## 关键既有事实（决定工作量）

- 会话解析已收口：每后端只有一处 `_resolve_session(inputs.get("sessionId"), …)`，所有指令共用。
  合并后只剩分派层一处。
- attach 逻辑现成但写在 `_execute_sync` 的 `desktop.attachWindow` 分支里，需抽成共享函数
  （筛选 → 唯一性校验 → 建会话），两后端各一份抽取。

## 参数口径

定位条件复用 attachWindow 已有参数名：`title` / `className` / `classNameRe` / `processId` /
`matchMode`（exact/contains/regex，**已覆盖影刀「通配符匹配」语义，不再另加 useWildcard**），
另加可选 `handle`（窗口句柄）。指令上新增的是「目标窗口」参数组，不是七个新名字。

## 与「缺省会话」的边界（必须先钉死）

- **显式给了定位条件** → 直取（现场 attach）。
- **什么都没给** → 维持现状：最近激活 > 唯一会话；一个都没有才报错。
- 两者都给（sessionId + 定位条件）→ `INVALID_INPUT`：两种目标来源不许同时存在，防歧义。

## 切片

### S1 助手抽取 + 单条试点 ✅ 已完成（2026-12-09）
**实现取向调整**：M128 合并后分派层已是唯一入口，不抽两后端共享函数（那会在两处各写一遍）；
改为在 `desktop_auto.py` 包装临时会话——合成 `desktop.attachWindow` 走 `_attach(track=False)`，
两后端实现不动，真收口到一处。
- **落地**：`DIRECT_TARGET_COMMANDS` 字面量元组（S1 仅 `desktop.click`，门禁按字面量审计）；
  `DIRECT_TARGET_PARAMS` 复用 attachWindow 的 7 个定位参数名；`_execute_direct` 建/清临时会话，
  诊断写 `desktopDirectTarget=temporary` / `temporarySessionCleanup=detached`。
- **实测**：13 条假后端单测（直取成功、两后端都找不到不回退、两来源并存拒、只给
  backend/timeoutMs 不误触发）+ 4 条新增直取用例表变体（title/handle/className/processId 等，
  数值参数补边界值）；`{windowClass}` 占位符按 HWND 现取类名，不写死机器级哈希段。
  参数消费 / 用例表 / 参数面板 / 卡片摘要判据全绿。
- **三刀负向**实测红并还原：不清理临时会话、两来源并存不报错、临时 attach 污染最近激活。
- **坑**：只让 UIA attach 失败会触发 M128 的合法回退（直取「成功」在 win32 上），
  测「直取失败」必须两后端都失败；参数消费门禁只认字面量 `inputs.get("x")`，
  字典推导 + 变量键会判「从未读取」。

### S2 全量铺开 ✅ 已完成（2026-12-09）
**16 条**（S1 的 click + 本片 16 = 17 条收 sessionId 的指令）接入同一参数组；
`attachWindow` / `getWindowList` 不需要会话——给它们加定位参数是假开关，刻意不加。
- **落地**：manifest 加 7 参数 + 「目标窗口（免会话直取）」分组；分派层字面量元组内联 17 条
  （引用常量会让参数消费门禁瞎）；用例表每指令 4 变体（title / className+processId /
  classNameRe+handle / 数值边界），数值边界与 matchMode=regex 取值一次覆盖。
- **实测**：`check_param_consumption` / `check_command_matrix` / `check_command_labels` 全绿；
  新增 `test_direct_target_params_cover_every_session_command` 从 manifest 现算覆盖集合，
  新指令漏接或给无会话指令硬加都会红；相关 90 项 pytest 绿。
- **负向**：删掉 moveWindow 的 title 参数，新判据实测红并还原。
- **口径修正**：`classNameRe: '.*'` 与 `handle` 同给时 Win32 走 handle 直连分支，
  其余筛选被忽略——变体只证「字段被消费 + 不误触发」，不据此宣称组合匹配语义。

### S3 编辑器「目标窗口」分组 ✅ 已完成（2026-12-09）
- **落地**：S2 的 `x-param-groups` 已由编辑器既有分组机制自动渲染成 Tab（无需改 main.js）；
  `depends` 机制只表达「等于某值才生效」，不适合「非空即互斥」，故不强套置灰——
  互斥由 S1 执行层硬拒兜底，UI 只做分组呈现（与任务单一致）。
- **判据**：新增 `test_desktop_direct_target_group_reaches_the_param_form` 走真 `node_detail`，
  断言「目标窗口（免会话直取）」组内 7 字段逐项到齐、`sessionId` 仍在常规组。
  一份样例编译通过即算形态可落盘；负向（分组标签漂移）实测红并还原。
- **落地文件**：`examples/windows-desktop/workflow-direct-target.json`（直取形态）与
  现有 `workflow.json`（会话形态）并列；README 说明两形态不能同时给。
- **未做（已登记）**：桌面 sessionId 没有 `enumSource` 下拉（不像网页有 `rpa.listWebpages`），
  要真正做「会话下拉」需新增 `rpa.listDesktopSessions` RPC + 前端枚举通道，另立任务。
  样例直取流程通过 `cli validate`，**未真机跑过**——元素定位语义待靶机验证。

## 风险

- 直取失败**不得**静默回退到最近激活会话（会把操作打到错误的窗口上）。
- 临时会话的清理失败要留证据，不吞掉。
- 全量门禁的既有环境红（`.venv` 损坏）不计入本里程碑结论，逐条单列。
