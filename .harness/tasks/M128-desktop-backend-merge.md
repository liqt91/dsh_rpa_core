# M128：desktop 双后端合并成单指令面

Status: `planned`

进度：S1 已完成（2026-12-09），S2 待做。
（全仓只允许一个 active 任务单，M52 仍占用；本片完成事实以本节记录为准。）

拍板：2026-12-09 维护者「desktop 的 uia/win32 合并吧，对标影刀」。
依据：`docs/yingdao-command-parity-2026-12-09.md` §2-①——影刀桌面只有**一套** `win32.*`
指令面（54 条），没有 UIA/win32 两套并列；我方同能力两个入口是多余的认知负担。

## 目标

指令面只留 `desktop.*`（17 条现有 + `hotkey` / `menuSelect` 两条 win32 独有能力上提 = 19 条），
UIA / Win32 降为实现细节，用户在指令面板和流程里只看到一份。

## 非目标

- 不改元素捕获与元素库的 locator 模型（那是另一层）。
- 不做旧流程迁移（`invariants.md` #15 开发期硬切）：旧文件里的 `desktop.win32.*`
  在编译期给**明确错误**，不静默改名。

## 切片

### S1 独有能力上提 ✅ 已完成（2026-12-09）
- 新增 `desktop.hotkey`、`desktop.menuSelect` 两份 manifest（executor 仍走 win32 实现）。
- i18n 中文名去掉「（Win32）」后缀；`check_command_labels` 保持双向绿。
- 验收：两条新指令有用例表变体；`desktop.win32.hotkey/menuSelect` 此时仍在（S3 才删）。
- **实测**：`tests/unit/test_desktop_unified_commands.py` 4 条（catalog 路由、两 id 同走
  send_keys / menu_select、会话错误不变）；`test_desktop_contract.py` 的共享清单加入这两条，
  并改为「两集合必须完全相等」；桌面相关 45 项用例全绿；param_consumption / command_matrix /
  error_contract / host_boundary 绿。两条负向（执行器分支删掉新 id、删 manifest）实测红并还原。

### S2 后端分派层 ✅ 已完成（2026-12-09）
- `desktop.*` 的 executor 指到分派层：**UIA 优先，仅在后端能力缺失时回退 Win32**，
  回退必须留证据事件（`backend_fallback`）；**执行失败不回退**（与「能退让就退让（留证据），
  互斥就报错」的既有口径一致，避免把真错误伪装成成功）。
- 两后端实现文件不动，只动注册与分派。
- 验收：同一 `desktop.click` 分别在 UIA 可用 / UIA 能力缺失两种情形下各跑一次，
  断言落到的后端与证据事件；回退不发生在外部效果已执行之后。
- **落地**：新增 `executors/desktop_auto.py`（`AutoDesktopExecutor`）+ `cli.py` 注册
  `desktop.auto`；19 份 `commands/desktop/*.json` 的 executor 全部指向它；
  `attachWindow` 新增 `backend`（auto/uia/win32，默认 auto）。
- **实测**：`tests/unit/test_desktop_auto_dispatch.py` 7 条（独有能力静态路由、UIA 优先、
  找不到才回退、执行失败不回退、显式 backend、未知会话走 UIA 报错、**省略 sessionId 跟随最近后端**）。
- 证据写在 `result.diagnostics`：`desktopBackend` / `desktopBackendFallback`。
- 门禁修复：`EXECUTOR_FILES` 补 `desktop.auto`（分派层 + 两后端三份文件），
  否则 19 条会「无实现文件映射」被跳过——**skipped ≠ passed**；用例表补 backend 三个枚举变体。
- 两条负向（任何失败都回退 / 不回记最近后端）实测红并逐字节还原。

### S3 删除 win32 指令面
- 删 `commands/desktop_win32/` 19 份 manifest；`param_consumption` / `command_matrix` /
  `check_command_labels` / 编辑器 i18n 同步。
- 编译器对 `desktop.win32.*` 报 `UNKNOWN_COMMAND`（或等价明确错误），不许静默通过。
- 验收：19 份文件删除后门禁绿；含旧指令 id 的流程在编译期硬报错（一条负向用例）。

### S4 文档收口
- `docs/desktop_backends.md` 改为「单指令面 + 后端分派」口径；
  对标报告 §2-① 标记为已闭环；PROGRESS / feature_list 同步。

## 风险

- 分派层的回退语义是本里程碑唯一的设计风险：回退范围只限「能力缺失」，
  任何「执行了但没成功」都不得回退重试（防重复点击/重复输入）。
- 全量门禁当前受 `.venv` 损坏影响有既有红，S3 的「门禁绿」以**非环境红**为准，
  环境红逐条列在验收记录里，不混入本次结论。
