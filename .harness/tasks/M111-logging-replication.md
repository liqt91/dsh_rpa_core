# M111：日志机制复刻（影刀四通道对标）

Status: `done`

> 2026-11-26 维护者读过《影刀日志机制报告》后要求「如何复刻」，确认按正式任务单拆解；
> 同日四片 S1-S4 全部落地并通过全门禁（1259 passed）。
>
> 核心判断：**不照报告从零搭**。影刀最有价值的 `[类别:node_id]` 步骤轨迹，我方已有
> 对应物且格式更强（`events.jsonl`，JSONL 带 `seq/timestamp/node_id/payload`）；真正缺的是
> 落盘的 stderr、统一主日志、进程生命周期与崩溃钩子。

## 来源与立项理由

- 来源：维护者提供的《影刀日志机制报告》（实证；证据含磁盘实物日志、`xbot_interpreter.py`、
  ilspycmd 静态签名与 dumps IL），其 §6 给出「复刻要点」表。
- 立项理由：报告的表方向正确，但**照抄会走弯路**——二进制 tasklog、按日分片 run 日志、
  WER 三项都不适合本仓现状（详见「明确不做」）。需要一个独立任务单把这些取舍
  和每片验收口径钉住，避免后续按报告逐字实施。

## 影刀四通道与我方现状（先取证，2026-11-26）

| 影刀通道 | 影刀实现 | 我方现状 | 定性 |
|---|---|---|---|
| ① 主日志 | C# log4net，`log/YYYYMMDD.<组件>.log`，按日 + 按组件分片 | 三处零散：`apps/editor/api/api.py:188-218` 的 `editor.log`（RotatingFileHandler 1MB×2）、`workers/ext_bridge.py:78-133` 的 `ext-host.log`、`capture/_trace.py:22-46` 的 `%TEMP%\rpa-capture-trace.log` | **缺统一入口** |
| ② 引擎日志 | `locallogging`，`engine.log`，`engine start/end pid:` | run 子进程 stdout/stderr 被 `api.py:2747-2748` 接进内存 PIPE，退出即丢；仅启动失败转 `startupError`，退出回传 `stderrTail` | **缺落盘** |
| ③ 步骤详情 | `tasklog` 二进制 `[变长元数据][4B 小端长度][UTF-8]`，文本带 `[类别:node_id]` | `runtime/events.py:20-55` 的 `EventWriter` 写 `run_artifacts/<run_id>/events.jsonl`；`EventRecord`（`model/runtime.py:19-25`）= `seq/run_id/timestamp/type/node_id/payload`；GUI 按 `since` 增量拉（`api.py:2595-2612`）、`main.js:3526-3556` 渲染 | **已有且更强** |
| ④ 崩溃 / 遥测 | WER + `CopilotTelemetryService` + `MetricWriter` | 无全局异常钩子 / 转储；仅局部 `traceback.print_exc` + `_trace("crashed")`（`capture/desktop_agent.py:1642-1651`） | **缺** |

**已有事件的完整清单**（全部由 `runtime/orchestrator.py` 写入）：
`runStarted` / `runResumed` / `pauseRequested` / `runPaused` / `runIndeterminate` /
`runRecoveryRequired` / `runTimedOut` / `runFinished` / `stepStarted` /
`stepAttemptStarted` / `stepRetried` / `stepFailed` / `stepCompleted`。

**已存在的两个缺口**（本任务单 S1 要补）：
- 输入参数**不进事件**，只在 `checkpoint.scopes["inputs"]`（`orchestrator.py:329-335`）→
  `run_history.read_run()` 返回为 `inputs`；事件里看不到「这个节点喂了什么」。
- 步骤**无耗时字段**，只有 `stepAttemptStarted.payload.timeout`；流程耗时靠
  `run_history._duration_ms()` 从 `result.json` 的 `started_at/ended_at` 反推。

**用户日志已通**：`data.log` 命令（`workers/python_worker.py`）纯透传 message/level 到
`outputs`，经 `stepCompleted` 进事件与界面，不需要另建 `xbot.logging` 通道。

## 范围（四片，按优先级）

- [x] **S1 — 补全步骤轨迹语义**（收益最高，不动格式）✅ 已落地 2026-11-26
  - 按事件语义分工：`stepStarted` 记 `inputs` 摘要，`stepCompleted` 记 `durationMs`；
    不在两个事件重复记 inputs（避免 UI 每 250ms 拉取的传输体膨胀）。
  - **输入记摘要不记全量**：标量直记，大对象（截图 / 网页正文 / 长列表）只留键名 + 类型 +
    长度占位。理由：事件文件是 UI 每 250ms 拉取的传输体，全量会把 JSONL 撑到几百 KB。
  - **字段名与形状的唯一权威在 `model/runtime.py` 的 `EventRecord`**，不在 orchestrator
    里手抄字面量；`run_history._read_events()` 的坏行跳过语义保持不变。

- [x] **S2 — run.log 落盘（引擎日志 + stderr 汇聚）** ✅ 已落地 2026-11-26
  - 把 `api.py` 收 stdout/stderr 的那一路同步写进 `run_artifacts/<run_id>/run.log`，
    带 pid、`engine start/end pid:`、完整 stderr traceback。
  - 首行 `{"run_id":...}` 到达前真实目录未知 ⇒ 先缓冲，拿到 `realRunId`
    （`api.py:2563-2577` 的 `_pump`）后再落位。
  - **覆盖两条产出路径**：GUI 走 `api.py` Popen，CLI 直跑 `rpa-core run` 不经过它。
    要么两端写进同一个权威函数，要么加「两端产出同构」的成对判据——只改一条 = 静默断链。

- [x] **S3 — 统一主日志** ✅ 已落地 2026-11-26
  - 新增能力层 `logging_config.py`：`get_logger(component)` +
    `TimedRotatingFileHandler(daily, backupCount=7)`，格式对齐
    `时间,毫秒 [线程] [级别] : 内容`。
  - **收编范围按取证收敛**（不是三处全收）：
    - `ext_bridge._log()` 完整收编：原手写 stamp + 256KB 尾部 trim 退役；
      `RPA_EXT_BRIDGE_LOG` 覆盖路径保留（显式 path 优先）。
    - `api.py` 的 `editor.log` **只统一 formatter**：`ppx_py.bridge` 是框架写死的
      logger 名，handler 也不换（冻结态无控制台，traceback 必须落盘）。
      宿主边界经取证修正：PPX 壳的 RPC 薄层 `api.py` **本来就 import 能力层**
      （门禁只禁 PySide6/gui UI 与反向 `ppx_py`），不是完全隔离。
    - `capture/_trace.py` **明确不收编**：跨 gui/desktop/agent/extension 四侧共写
      一份 JSONL、按 epoch 关联，格式是诊断契约；改文本日志会断诊断。
  - **宿主边界硬约束**仍然成立：`src/rpa_core/gui/` 冻结（ADR 0019），
    能力层不得反向 import `ppx_py`。

- [x] **S4 — 崩溃与卡顿** ✅ 已落地 2026-11-26
  - `sys.excepthook` + `faulthandler` 写 `crash.log`；守护线程做 stuck check
    （对标影刀 `stuck_check.start_stuck_check()`）。
  - 遥测留可插拔接口、**默认关闭**。

## 验收口径（判据 + 负向验证）

> 切片落地时钉具体 nodeid；此处先定**必须有的判据形状**。

- **S1 判据**：一次流程跑完后，每个 `stepStarted` 有 `inputs` 摘要、对应的
  `stepCompleted` 有 `durationMs`；摘要内容写**精确相等**断言（标量直记 / 敏感键打码 /
  大对象只留类型+长度），原文泄漏断言限定在 `stepStarted` 的 payload。
  ★ 落地时实测发现 outputs 回显会绕过 inputs 脱敏 ⇒ 已登记 BACKLOG 另案，**不把判据
  放松成全绿假判据**。坏行仍被 `run_history` 跳过（既有行为，未改）。
- **S2 判据**：制造「一条 `data.log` + 一条失败步骤」的流程，`run.log` 里同时有
  pid/start/end 与完整 stderr traceback；GUI 与 CLI 两条路径产出的 `run.log` 形状同构
  （逐字节比对规范化后的结构，不是比时间戳）。
- **S3 判据**：同一组件两次写入落在同一个当日文件、不同组件互不串台；格式字段齐全；
  `check_architecture.py` 绿（宿主边界不被打破）。
- **S4 判据**：注入一个未捕获异常 → `crash.log` 有栈；卡住的子进程 → stuck check 上报；
  遥测默认关闭时无出站调用。
- **负向验证（强制）**：新增/修改判据后必做注入 → 精确红 → 逐字节还原核 md5。
  探针起手 `refresh_backups()` + 哨兵自检、`try/finally` 还原、不接管道；
  **锚点整行取且不带尾随换行**；互为兜底的两层要一次删整对。
  每个注入登记**按推理补全的期望失败集**，断言「实际红 == 期望红」，别照抄实际结果。

## 明确不做

1. **不做二进制 tasklog**。已有 JSONL 两端按行容错读、按 `since` 增量拉；改
   `[len][UTF-8]` 要重写写入端与全部消费端，还失去可读性。复刻价值在
   `node_id` + 类别语义，不在编码方式。
2. **不做按日分片的 run 日志**。`run_artifacts/<run_id>/` 已天然按运行分片；按日分片只对
   跨运行的**组件**日志有意义（S3 范畴），两套并存增加排查歧义。
3. **不做 WER / 云端遥测**。平台绑定，且与 `AGENTS.md` 规则 10（不提前引入遥测、
   安装、调度等关注点）冲突；S4 只留默认关闭的可插拔接口。
4. **不引入 log4net / 新依赖**，用 Python stdlib `logging` 即可。

## 依赖与风险

- 改 events payload 会牵动 `tests/unit/test_runtime*.py`、`test_run_history.py`、
  `check_error_contract.py`，以及 `apps/editor/gui/src/main.js` 的 `EVENT_KIND / eventBody`。
  **改完 `main.js` 必须 `npx vite build`**（`gui/dist` 不入库但门禁验产物）。
- 输入摘要必须脱敏：密码 / token 类参数不得原文进事件；脱敏规则要单一权威，别在
  orchestrator 与 UI 各写一份。
- 子进程/界面相关用例有已知 flaky（QProcess 沙箱、焦点竞争）：判红前先确认沙箱被豁免，
  「后台不真正豁免」，长命令前台 + 豁免跑；rc≠0 / failed==0 / passed>0 才判环境级。
- `branch-scope.json` 在 `must_match_across_branches`，本片不该碰；若发现必须改，
  须三分支逐字节同步。

## 证据索引

- 来源报告：维护者提供的《影刀日志机制报告.md》（§0 四通道、§2 Python 四通道、
  §3 tasklog 格式、§6 复刻要点）。
- 我方：`src/rpa_core/runtime/events.py`、`model/runtime.py`、`runtime/orchestrator.py`、
  `run_history.py`、`apps/editor/api/api.py`、`apps/editor/gui/src/main.js`、
  `workers/ext_bridge.py`、`capture/_trace.py`、`workers/python_worker.py`。
- 相关测试：`tests/unit/test_runtime.py`、`test_runtime_correctness.py`、
  `test_run_history.py`、`test_checkpoint_recovery.py`、`test_effect_contract.py`；
  `tests/contract/test_run_control_channel.py`、`test_procenv.py`、`test_ext_bridge.py`。
- 相关门禁：`check_architecture.py`、`check_docs.py`、`check_tasks.py`、
  `check_error_contract.py`、`check_rpc_wire_contract.py`、`scripts/check_editor_bottom_dock.mjs`。

## S1 实施记录（2026-11-26）

- **改动**：
  - `src/rpa_core/runtime/events.py`：新增 `summarize_inputs()` 作为**唯一权威**——
    敏感键（password / token / secret / credential / api-key / authorization / cookie）
    整值打码，长字符串与 bytes 只留类型+长度，大集合与深层 dict 占位，标量直记。
  - `src/rpa_core/runtime/orchestrator.py`：`stepStarted` 写 `inputs` 摘要；
    `stepCompleted` 写 `durationMs`（`time.monotonic()` 差值，非负整数）。
    两处均是该事件的**唯一写入点**，没有第二路径。
  - `tests/unit/test_event_input_summary.py`：5 条判据（纯函数 3 + 端到端 2）。
  - `.harness/spike/negative_m111_s1.py`：4 组注入负向验证。
- **判据**：5/5 绿。负向 N1（删 inputs）/ N2（删 durationMs）/ N3（关打码）/
  N4（放大阈值）分别精确红 2/1/2/2 条；每组另跑 `test_runtime.py` 全绿作元验证，
  证明红是新判据报的而非系统整体崩；md5 还原一致。
- **遗留**（不塞进本片装已清）：
  1. `stepFailed` 没有 `durationMs`（失败路径未补，S1 余项）。
  2. outputs 原样回显绕过 inputs 脱敏（已登记 BACKLOG 另案，见上）。
  3. UI `eventBody` 未显示新字段——本片只补事件数据，避免改 `main.js` 带来的
     `vite build` + UI 门禁连带风险。
- **全门禁**：首跑在 `test_workflow_timeout_awaits_active_executor_cleanup` 红
  （0.2 秒计时窗口里 executor 未启动）；对同一代码单跑该用例 5/5 绿、全量复跑
  `FULL GATE PASSED`（1231 passed, 20 skipped, 2 xfailed，退出码 0）⇒ 定性为负载 flaky，
  非本片回归。

## S2 实施记录（2026-11-26）

- **改动**：
  - 新增 `src/rpa_core/run_log.py`：`RunLogger` tee `sys.stderr` 到 `run.log`，
    落 `engine start/end pid:` 与 `run status: ...`；stdout 是 CLI 的 JSON 协议，绝不写入。
  - `src/rpa_core/cli.py`：`run` 与 `resume` 两条分支都包进 `RunLogger`，写 status 结论。
    **权威落盘点选在 `cli.py run`——GUI（api.py Popen）与 CLI 直跑都走到这里**，
    一次写入覆盖两条路径，不需要在 `api.py` 另写一份（宿主边界也不允许它 import 能力层）。
  - 判据 `tests/unit/test_run_log.py` 5 条：直跑落盘 / Popen 同构 / stderr tee /
    未捕获异常 traceback / status 带错误。
  - 负向 `.harness/spike/negative_m111_s2.py`：5 组注入。
- **判据抓到真问题**：`orchestrator.start()` 同步返回时 run 目录由异步任务创建、尚未落地，
  CLI 紧接着开 `run.log` 就 `FileNotFoundError`。修在 `RunLogger.__enter__` 自己
  `mkdir(parents=True, exist_ok=True)`，不依赖 EventWriter 时序。
- **负向**：N1（删接线）/ N2（删 start）/ N3（删 end）/ N4（关 tee）/ N5（删 status）
  分别精确红 2/3/4/1/1，每组 `test_runtime.py` 元验证绿，md5 还原。
  首轮哨兵还抓到 `sys.stderr = self` 是 `sys.stderr = self._original` 的子串（锚点不唯一），
  补上下文后才跑——短锚点必须带上下文这条纪律又应验了一次。
- **全门禁**：首轮跑到 `check_branch_scope.py` 后被工具 10 分钟上限 SIGTERM
  （pytest 472s 属环境波动；新用例实测只占 ~5s），复跑 `FULL GATE PASSED`
  （1236 passed, 20 skipped, 2 xfailed，退出码 0）。
- **遗留**：① 编译/启动失败发生在 `RunLogger` 之前，没有 run 目录，仍由 `api.py`
  的 `startupError` 承接；② fd 级别的 worker 子进程 stderr 不在本模块范围；
  ③ `resume` 是 append，一次会话会有两段 start/end 生命周期行。

## S3 实施记录（2026-11-26）

- **改动**：
  - 新增 `src/rpa_core/logging_config.py`：`get_logger(component, *, path=None)`
    唯一权威——按 `(component, resolved path)` 幂等缓存，handler 为
    `TimedRotatingFileHandler(when=MIDNIGHT, backupCount=7)`，格式
    `LOG_FORMAT` / `LOG_DATEFMT`；路径可由 `RPA_CORE_LOG_DIR` 整体改根，
    显式 `path` 优先；落盘 OSError 静默降级为空 logger。
  - `src/rpa_core/workers/ext_bridge.py`：`_log()` 改走统一 logger，
    删除 `_trim_log` 与 `_LOG_MAX_BYTES`（轮转取代）。
  - `apps/editor/api/api.py`：顶层静态 import `LOG_FORMAT / LOG_DATEFMT`，
    `_install_bridge_logging()` 只换 formatter（PyInstaller 静态可收集）。
- **判据**：`tests/unit/test_logging_config.py` 11 条（同组件同文件 / 组件隔离 /
  格式字段 / 幂等 / 轮转配置 / env 覆盖 / 显式 path 优先 / 失败静默 /
  ext_bridge 收编形状 / editor formatter 形状 / capture trace 未被替换）。
  负向 `.harness/spike/negative_m111_s3.py` 4 组注入精确红 1/2/1/1，
  每组 `test_ext_bridge.py` 契约元验证绿，逐字节 md5 还原。
- **负向脚本迭代中修的三个自身问题**（都属"注入/检查写错"，非产品缺陷）：
  ① N1 期望集多写了 `same_component`（该用例只调一次 get_logger，不受缓存影响）；
  ② 收集错误检查用 `"ERROR" in out` 误命中断言正则里的 `[ERROR]`，改成只认
  `ERROR tests/` 开头的行；③ N3 用 `print(stderr)` 代替落盘，连契约的"必须落盘"
  都破坏 ⇒ 元验证红，改成回退到收编前手写格式（消息仍在、格式不统一）。
- **全门禁**：`FULL GATE PASSED`（1247 passed, 20 skipped, 2 xfailed，退出码 0）。
- **遗留**：S3 只统一了格式与落盘入口，UI 日志面板不显示组件主日志（仍是
  `events.jsonl` 一路）。

## S4 实施记录（2026-11-26）

- **改动**：
  - 新增 `src/rpa_core/crash_guard.py`：`install_crash_guard(path)` 幂等安装
    `sys.excepthook`（链式交还原 hook）+ `faulthandler`（C 级信号栈写同一文件），
    crash.log 随 run 分片；遥测只有 `TelemetrySink` 协议 + `NoopTelemetrySink`
    默认实现，**零出站调用**，`set_sink()` 可注入。
  - 新增 `src/rpa_core/stuck_check.py`：`StuckWatcher` 独立守护线程观察
    `events.jsonl` 字节数，停滞只写 `STUCK` 诊断、**不改 run 结果**；暂停
    （`control.json pause:true`）与终态（`result.json`）豁免，边沿触发只报一次。
  - `cli.py` run/resume 两分支都在 `RunLogger` 旁装钩子 + watcher（覆盖 GUI Popen
    与 CLI 直跑两条路径）。
- **关键取舍**：workflow deadline / node timeout 已覆盖「超时失败」，stuck check
  不重复造干预机制——只补「事件循环被同步代码卡死时 asyncio 超时救不了」这一类现场。
- **判据**：`tests/unit/test_crash_guard.py` 12 条（钩子落盘 / 真子进程未捕获异常 /
  faulthandler 形状 / stuck 三态 / 遥测默认与可插拔 / CLI 两分支接线形状）。
  负向 `.harness/spike/negative_m111_s4.py` 6 组注入精确红 2/1/1/1/1/1，
  每组 `test_cli_parity.py` 元验证绿，逐字节 md5 还原。
- ★ **负向过程挖出两个假绿判据并修掉**：① stuck 测试 patch 了 `crash_guard.report_stuck`，
  但 `stuck_check` 在 import 时就绑定了引用，patch 打不中 ⇒ `seen` 恒空；修成 patch
  真实调用点后立刻暴露一条测试数据错误（初始 `"start"`5 字节、首轮写 2 字节反而变小，
  增长判据不成立）。② 没有任何判据钉 crash 遥测事件（只有 stuck 被钉）⇒ N5 注入后
  全绿；补 sink 断言后精确红。
- **全门禁**：首跑 ruff import 排序红（`stuck_check` 应排 `runtime.checkpoint` 之后），
  调整后 `FULL GATE PASSED`（1259 passed, 20 skipped, 2 xfailed，退出码 0）。
- **遗留**：WER / 云端遥测仍不做（平台绑定 + AGENTS 规则 10）；crash.log 的 C 级信号
  栈只有静态形状判据（真 SIGSEGV 单测不稳定）；stuck 默认阈值 120s，可用
  `RPA_CORE_STUCK_SECONDS` 覆盖。
