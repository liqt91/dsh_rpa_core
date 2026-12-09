# M129：桌面窗口指令支持「免会话直取」（会话为主 + 可选直取）

Status: `planned`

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

### S1 助手抽取 + 单条试点
抽共享 `attach_window()`；`desktop.click` 一条跑通直取路径。
验收：直取成功 / 找不到（ELEMENT_NOT_FOUND）/ 多匹配（ELEMENT_AMBIGUOUS）/
两来源并存（INVALID_INPUT）四种路径各一条用例；**临时会话不写回最近激活、用完 detach、
会话表无残留**（断言 `_sessions` 与 `_last_session_id` 前后一致）；效果记录标 `temporary`。

### S2 全量铺开
19 条指令接入同一参数组（manifest + 用例表变体 + i18n 中文标签）。
验收：`check_param_consumption` / `check_command_matrix` / `check_command_labels` 绿；
至少 click / input / activateWindow / closeSession 四条有直取契约用例，其余走共享路径的静态判据。

### S3 编辑器「目标窗口」分组
参数面板加分组：会话下拉 / 直取表单二选一（互斥由 S1 的校验兜底，UI 只做呈现）。
验收：选直取时不显示会话下拉为必填；保存后的 workflow.json 里两种形态各落一份样例。

## 风险

- 直取失败**不得**静默回退到最近激活会话（会把操作打到错误的窗口上）。
- 临时会话的清理失败要留证据，不吞掉。
- 全量门禁的既有环境红（`.venv` 损坏）不计入本里程碑结论，逐条单列。
