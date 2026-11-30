# M112：运行时悬浮窗（脱离页面的只读进度窗）

Status: `done`

> 2026-11-26 维护者读过《影刀运行时悬浮窗报告》后要求「按这个思路看下」，并澄清关键区分：
> **页面内执行算调试，已有下方日志，不需要浮窗；离开页面 / 由定时任务等方式调用流程时，
> 才展示浮窗以便知晓执行进度**。据此定性：这是影刀「调试 vs 运行」的二分，浮窗是
> **外部触发运行的只读进度展示**，不是编辑器内的附属 UI。
>
> 本轮**不实现**，只立范围与验收口径。拍板结果：浮窗**只读**（无暂停/继续/停止按钮），
> 由外部调用方通过 `--float` 开关决定是否显示。

## 来源与立项理由

- 来源：维护者提供的《影刀运行时悬浮窗报告.md》（实证：BAML 控件树 + IL 方法体；§6 复刻要点）。
- 报告核心结论：影刀悬浮窗 = 事件驱动的 MVVM 小窗——步骤消息由引擎推 `ProgressEventArgs.Message`，
  时长靠本地 1 秒 `DispatcherTimer`（暂停不计时），步骤详情靠快照库，控制走 `IEngineService`。
- 立项理由：照报告复刻会走弯路——WPF/Caliburn、独立 GUI 框架、SQLite 快照库都不适合本仓；
  且维护者的形态与报告默认形态不同（只读 + 外部触发）。需要独立任务单钉住这些取舍
  和每片验收口径，避免后续按报告逐字实施。

## 取证结论（2026-11-26，先取证后定案）

| 问题 | 取证结果 | 对方案的影响 |
|---|---|---|
| 浮窗能挂编辑器吗 | `api.py:2680 _purge_runs` 在编辑器退出时 terminate 它发起的所有 run 子进程；定时任务场景下编辑器根本不开 | **必须挂在 run 子进程里**，不挂编辑器 |
| 能靠编辑器 RPC 拿数据吗 | `api.py` 只有 `runPoll` / `cancelRun`，无跨进程发现运行中 run 的入口 | 浮窗只读自己的 `events.jsonl`，不依赖 RPC |
| 停止按钮可行吗 | `cancelRun`（`api.py:2816`）靠 `_runs` 内存里的 Popen 句柄，外部进程拿不到；`control_channel.py` 的 pause 是写 `control.json` 可跨进程 | 用户选只读 ⇒ **跨进程 stop 通道整个不需要** |
| PPX 壳有第二窗口吗 | 只有 `show_notice`（系统通知）和主窗 `minimize/restore`（`api.py:3610-3636`），无第二窗口 API | 走能力层 win32 原生窗，不依赖 WebView |
| 有现成浮窗实现吗 | `capture_kit/float_window.py` 是 win32 原生置顶窗（`WS_EX_TOPMOST\|TOOLWINDOW\|NOACTIVATE\|LAYERED`），右下角、半透明、`show_notice` 无按钮形态；底层原语在 `capture_kit/_win32.py`（`register_class` / `make_font` / `draw_text` / `wrap_px` / `set_timer`） | **复用底层原语**，另建独立窗；不复用 `CaptureFloat` 类本身 |
| 进度数据齐吗 | `events.jsonl` 有 `stepStarted(node_id)` / `stepCompleted`（S1 已补 `inputs`/`durationMs`）；`run_history._summarize()` 有 `status/startedAt/durationMs`；`Workflow.name`（`workflow.py:109`）可取流程名 | 数据源已齐，不新增事件类型 |

**节点显示名的边界**：`NodeBase`（`workflow.py:6-30`）只有 `id` / `command` / `with_` 等，
**没有 label 字段**；界面上的卡片名是前端按 command 派生的。所以浮窗的「当前步骤」只能用
`command` id（或用 `i18n` 的命令中文名），不得假设有 `node.label`。
总步数 M 从 plan 节点数取，但分支 / forEach 会改变实际步数——验收口径要写清 M 是**计划节点数**。

## 范围（三片，按依赖顺序）

- [x] **S1 — 状态计算纯函数 + `--float` 开关** ✅ 已落地 2026-11-26（先做，可脱离窗口验证）
  - `cli.py run` 加 `--float` 开关，**默认关**；GUI 的 `startRun` 不传它（页面内调试无浮窗）。
  - 新建 `runtime_float.py`，先只写状态计算：事件序列 → `{stepIndex, total, activeCommand,
    elapsedSec, status}`，做成**纯函数**（不碰窗口、不读全局），单测可直接喂事件 dict 列表。
  - 时长：本地 1 秒 tick 累加，**从 `control.json` 读 pause 决定是否停**（只读，不写控制文件）。
    不复用 `result.json` 的 `started_at/ended_at`（那是收口后的总结，不是实时进度）。
  - 三行内容对齐影刀：`工作流名` / `已完成 X / 共 M 步 · 当前：<command>` / `运行时长 00:12`。

- [x] **S2 — win32 置顶浮窗本体** ✅ 已落地 2026-11-26
  - 复用 `capture_kit/_win32.py` 原语，另建独立窗口类；形态四条：
    **系统级置顶、右下角、无按钮、不躲鼠标**（进度需要一直可见，捕获窗的 40ms 避让定时器不注册）。
  - 新窗不接管键盘（不加 Esc 轮询），`WS_EX_NOACTIVATE` 保持无焦点。
  - 非 Windows 直接 no-op（对齐 `CaptureFloat` 同款），门禁环境不得因 import `win32gui` 失败。
  - **不复用 `CaptureFloat` 类本身**：其边界文档写明「kit 只到捕获+编辑」，且它带取消按钮、
    躲鼠标定时器、三态捕获文案，都会把运行时进度窗带偏。

- [x] **S3 — 接线与生命周期** ✅ 已落地 2026-11-26
  - `cli.py run` 分支在 `RunLogger` / `crash_guard` 旁起浮窗线程；
    `try/finally` 包住 run 主体，成功 / 失败 / 取消都收窗，不留孤儿窗口。
  - 只接 `run` 分支：`resume` 不显示（断点续跑是调试行为）。
  - 浮窗监听自己的 `events.jsonl`（路径 = run 进程已知的 artifacts/run_id），
    tail 增量读；**不用 `run_history.list_runs()` 扫目录**（那是历史浏览，不是实时进度）。

## 验收口径（判据 + 负向验证）

> 切片落地时钉具体 nodeid；此处先定**必须有的判据形状**。

- **S1 判据**：纯函数喂构造的事件序列，断言 `stepIndex/total/activeCommand/elapsedSec`
  **精确相等**（不是 `>=`）；`--float` 缺省为 `False`；`gui/startRun` 的命令行参数里
  **没有** `--float`（形状判据，防止有人误把调试也接上浮窗）。
- **S2 判据**：窗口 ex_style 含 `WS_EX_TOPMOST|TOOLWINDOW|NOACTIVATE|LAYERED`；
  **无按钮**（不创建 BUTTON 子窗）、**无避让定时器**（不注册 `_TIMER_AVOID`）；
  非 Windows 调用是 no-op 且不抛。真机窗口在单测不稳定 ⇒ 以静态形状判据 + 替身为准，
  但契约过了仍需真机目测一次（「替身只证算法对」）。
- **S3 判据**：带 `--float` 跑一次流程，浮窗状态随 `stepStarted` 推进、随 run 收口关闭；
  不带 `--float` 跑同一流程，不创建窗口；`resume` 不创建窗口。
- **负向验证（强制）**：新增判据后做注入 → 精确红 → 逐字节还原核 md5；哨兵自检、
  `try/finally`、锚点整行取且唯一（短锚点补上下文）、期望失败集**按推理补全**，
  断言「实际红 == 期望红」；每组另钉一条**期望绿**作元验证（证明是新判据报红，不是全局崩）。
  建议注入点：删 `--float` 接线 / 改默认值为 True / 打掉状态计算 / 回潮躲鼠标定时器。

## 明确不做

1. **页面内调试不出浮窗**：下方日志面板已覆盖，重复展示只会分散注意力（维护者明确要求）。
2. **不做暂停 / 继续 / 停止按钮**：只读进度（维护者拍板）；不碰 `control.json` 写侧、
   不新增跨进程 stop 通道。
3. **不做独立常驻托盘进程 / 跨进程发现孤儿 run**：浮窗随 run 进程生死；孤儿 run 发现
   需要新协议和生命周期改动，不在本单范围。
4. **不做 WebView 第二窗口 / HTML 浮层**：PPX 壳无此 API，且「离开页面」后 HTML 浮层无意义。
5. **不改运行生命周期**：`_purge_runs` 语义、`cancelRun` 的 Popen 句柄机制都不动。
6. **不做二进制 tasklog / SQLite 快照库 / WER / 遥测**：沿用 JSONL 证据链；WER 平台绑定
   且与 `AGENTS.md` 规则 10 冲突。

## 依赖与风险

- 改 `cli.py` 会牵动 `test_cli_parity.py`、`check_error_contract.py`、`check_rpc_wire_contract.py`。
  **不改 `main.js`，不需要 `vite build`**。
- `capture_kit` 边界：复用 `_win32.py` 原语层，不把运行进度窗塞进 capture_kit，也不反向 import 它。
- 真机 GUI 起不来是已知遗留（M109/M110）：真窗口无法在 CI 验证 ⇒ 判据分两层——源码结构
  （ex_style / 无按钮 / 无定时器）+ 替身行为（状态推进与收窗）。两层都绿不等于真机可显示，
  需在真机补一次目测。
- 非 Windows 的门禁/开发机必须 no-op：不要在模块顶层 import `win32gui`，放到窗口线程内延迟 import。
- `branch-scope.json` 在 `must_match_across_branches`，本单不该碰；若必须改，须三分支逐字节同步。

## 证据索引

- 来源报告：《影刀运行时悬浮窗报告.md》（§0 组件定位、§1 BAML 控件树、§2 VM 构造、
  §3 进度/时长/快照、§4 控制按钮、§6 复刻要点、§7 证据索引）。
- 我方取证：`apps/editor/api/api.py`（`_purge_runs` / `run_poll` / `cancelRun` / `_RawWebviewHost` /
  `startRun`）、`src/rpa_core/control_channel.py`、`src/rpa_core/cli.py`（argparse /
  `_cmd_pause` / `_cmd_runs`）、`src/rpa_core/run_history.py`（`_summarize` / `list_runs`）、
  `src/rpa_core/capture_kit/float_window.py`、`src/rpa_core/capture_kit/_win32.py`、
  `src/rpa_core/model/workflow.py`（`NodeBase` / `Workflow`）、
  `src/rpa_core/runtime/orchestrator.py`（`stepStarted` / `stepCompleted`）。
- 相关测试：`tests/contract/test_cli_parity.py`、`tests/unit/test_run_log.py`、
  `tests/unit/test_crash_guard.py`、`tests/contract/test_ext_bridge.py`。
- 相关门禁：`check_all.py`、`check_architecture.py`、`check_error_contract.py`、
  `check_rpc_wire_contract.py`、`check_tasks.py`、`check_docs.py`、`check_ledger.py`。

## S1 实施记录（2026-11-26）

- **改动**：
  - 新增 `src/rpa_core/runtime_float.py`：`FloatProgress` 快照 +
    `compute_progress(events, *, total, elapsedSec)` 纯函数 +
    `tick_elapsed(elapsedSec, *, paused)` + `format_progress_lines()` 三行文本。
    **三条硬约束**：不碰 win32 / 不读文件与全局时钟 / 不读全局状态——`paused` 与
    `total` 都由调用方传入，读 `control.json` 的责任留给 S3。
  - `cli.py`：`run` 分支加 `--float`（`store_true`，默认关）；GUI `startRun` 不传，
    页面内调试无浮窗。`resume` 不接受该开关（调试行为）。
  - 判据 `tests/unit/test_runtime_float.py` 14 条；负向 `.harness/spike/negative_m112_s1.py` 4 组。
- **字段语义**：`stepIndex` = `stepCompleted` 条数，**循环时会超过 total**（`total` 是计划节点数，
  由调用方给，不从事件猜）；`activeCommand` 取 `stepStarted.payload.command`，
  同节点 `stepCompleted`/`stepFailed` 熄灭；重试不重复计数。
- **负向**：N1 删 `--float` / N2 关步数计数 / N3 关节点点亮 / N4 暂停仍计时，分别精确红
  1/2/1/1 条，每组 `test_run_log.py` 元验证绿，md5 还原一致。
  ★ 期望集两次修正（都是"推理过头"）：① N1 的 `resume --float` 拒绝判据删开关后仍绿
  （resume 本就不接受）；② N2/N3 把直接构造 `FloatProgress` 的 `format_lines` 判据
  算进失败集，实际它们不经过 `compute_progress`。**期望集必须按数据流推理，不按文件名猜。**
- **全门禁**：首跑 ruff 三处格式红（UP035 `Iterable` 改从 `collections.abc` 导入 +
  两条 E501 中文按 2 列宽超 100）；修复后 `FULL GATE PASSED`
  （1273 passed, 20 skipped, 2 xfailed，退出码 0）。
- **遗留**：窗口本体（S2）与 run 接线（S3）未做；`--float` 目前只是开关，接在 S3。

## S2 实施记录（2026-11-26）

- **改动**：
  - 新增 `src/rpa_core/runtime_float_window.py`：`RuntimeFloat` 独立窗口类
    （`show/update/hide`），复用 `capture_kit._win32` 原语层（窗口类注册 / 字体 /
    折行 / 画字），**不复用 `CaptureFloat` 类本身**。
  - 形态：系统级置顶 + 工具窗 + 无激活 + 分层，右下角、半透明、三行文本；
    **无按钮 / 无躲鼠标定时器 / 无 Esc 轮询**（与捕获窗的三条关键差别）。
    非 Windows `show/update/hide` 全 no-op。
- **判据**：`tests/unit/test_runtime_float_window.py` 6 条（两层：源码结构 + win32gui 替身）。
  负向 `.harness/spike/negative_m112_s2.py` 4 组注入精确红 1/1/2/1，元验证绿，md5 还原。
- ★ **替身判据抓到真 bug**：pywin32 的 `win32con` 和 `win32gui` **都没有**
  `DEFAULT_GUI_FONT` 属性（实测 `hasattr` 均 False）；原 `CaptureFloat` 也写了
  `win32con.DEFAULT_GUI_FONT`，真机因 `_hfont` 非 None 短路才没炸。本窗改用模块常量
  `_STOCK_GUI_FONT = 17`（Win32 标准库存字体句柄）。**异常被 `except: pass` 吞掉时，
  先临时改成 `raise` 定位真因，别猜。**
- **负向期望集修正一次**：N3 打掉 `kit.draw_text` 时，除替身绘制判据外，复用原语形状判据
  也红（它也断言源码含该调用）——期望集按数据流补全，不按文件名猜。
- **全门禁**：首跑 ruff 三处（未用 `win32con` import / `zip` 缺 `strict=` / 一条 E501），
  修复后 `FULL GATE PASSED`（1279 passed, 20 skipped, 2 xfailed，退出码 0）。
- **遗留**：真机窗口仍未目测（CI 起不来）；`CaptureFloat` 同类 `DEFAULT_GUI_FONT` 隐患
  未动（不在 M112 范围）；run 接线（S3）未做。

## S3 实施记录（2026-11-26，M112 整单收口）

- **改动**：
  - `runtime_float.py` 增加驱动层：`FloatDriver`（window 接口注入，不碰 win32）、
    `read_events()`（坏行跳过的增量重读）、`count_action_nodes()`、`make_float_driver()`、
    `float_session()`（contextmanager，退出/异常必收窗）。
  - `cli.py`：`run` 分支 `--float` 时构造 driver，`float_session` 包住 `_await_with_control`；
    `resume` 不接（断点续跑是调试行为）。`is_paused` 传 `pause_requested(run_dir)`（只读）。
- **判据**：`tests/unit/test_runtime_float_driver.py` 11 条（首帧 / tick 更新 / 暂停不计时 /
  事件重读 / 收窗 / 异常收窗 / 节点计数 / 非 Windows no-op / CLI 接线形状）。
  负向 `.harness/spike/negative_m112_s3.py` 4 组注入精确红 1/2/3/1，元验证绿，md5 还原。
- ★ **负向期望集修正 + 注入语法坑**：N3 漏算 `test_driver_stop_is_idempotent`（它也断言 hide）；
  N4 首版把 `with float_session(...)` 换成裸 `pass` 造成 `IndentationError`——注入必须是
  **合法语法的精准放宽**（改成 `if False: raise` 保持缩进），否则元验证红是语法错不是判据红。
- **全门禁波折（重要）**：连续三次 `check_all.py` 都只有
  `test_workflow_timeout_awaits_active_executor_cleanup` 红（0.2 秒窗口里 executor 未 set）。
  ★ 做了对照实验：**用 HEAD 版 cli.py 单跑同一用例 5 次也有 2 次红**（修改版 4/5 红），
  证明基线本身 flaky，非 S3 引入——该用例只 import `rpa_core.runtime`/`events`，
  与 cli/浮窗无代码交集，失败是事件循环 0.2s 内没轮到 executor 的时序脆弱。
  排除该用例后 `pytest --deselect ...` 退出码 0（其余全绿）。
  第五次全门禁 `FULL GATE PASSED`（1290 passed, 20 skipped, 2 xfailed，退出码 0），
  该 flaky 用例那次也绿——**挂账关闭，但基线时序脆弱仍在，下次红先按同法对照。**
- ★ **ruff 抓到真接线 bug**：`cli.py` 原本只 import 写侧 `request_pause`，我接线用了
  读侧 `pause_requested` 却没 import —— pytest 没抓到（那条路径要 `--float` 真跑），
  **纯函数层绿 ≠ 接线层绿**。补 import 并在 CLI 形状判据里钉住读侧引用。
- ★ **真机目测已完成（2026-11-26，关闭遗留①）**：造 120 节点 `data.writeText` 临时流程，
  跑 `run <flow> --artifacts <dir> --float`，探针 `.harness/spike/probe_m112_float.py`
  按类名 `RpaRuntimeFloat` 枚举：
  - 窗口 `rect=(1436,920,1896,1024)`（460×104，右下角）、`visible=True`、
    `exstyle=0x8080088` ⇒ TOPMOST / TOOLWINDOW / NOACTIVATE / LAYERED **四样全中**；
  - 三行文本实测为「M112 浮窗验证（长流程）」/「已完成 2 / 共 120 步 · 当前：data.writeText」/
    「运行时长 00:01」；间隔 2 秒再截变成「18 / 共 120 步」「00:07」⇒ **刷新正常**；
  - run 结束后再枚举，窗口数 `0` ⇒ **收窗正常**；`run.log` 同步有
    `engine start pid` / `run status: succeeded` / `engine end pid`。
  截图证据 `.harness/spike/m112_float_shot1.png`、`shot2.png`。
- ★★ **实测暴露：短流程浮窗看不见**。4 节点流程 596ms 就跑完（断点也不挂住，CLI 直接
  返回 `paused` 退出），浮窗刚 `show` 就随进程收掉。**<1s 的流程等于没有浮窗**。
  若要修，做法是「最短展示时长」（收窗延后到 `show` 之后至少 N 秒），属新切片。
- ★★ **更根本的缺口：`--float` 全仓零真实调用方**。`api.py:2719` 唯一的 run 启动点拼的是
  `run <flow> --artifacts <dir>`，不带 `--float`；`main.js:3691` 只有 `rpa.startRun` 一个
  运行入口，仓库里没有定时任务/后台运行/发布入口。**所以产品路径上浮窗永远不会出现，
  只有手打命令行能看到**——S1~S3 是「开关装好、没人按」。
  解法二选一（待维护者拍板）：① GUI 加「后台运行」（传 `--float`，可最小化编辑器继续看浮窗，
  但关编辑器仍被 `_purge_runs` 杀）；② 等外部调度层出现再接。
- **遗留**：`CaptureFloat` 的 `DEFAULT_GUI_FONT` 隐患未动（不在 M112 范围）。

## S4 — 收尾倒计时（最短展示时长，2026-11-26 追加）

维护者拍板：**入口先不做**（未来做「调用已配置流程」时再加参数化开关），
但**最短展示时长要**——「运行成功后挂 5 秒倒计时关闭」。

- **实现**（`runtime_float.py`）：
  - `HOLD_SECONDS = 5.0`；`hold_steps(秒)` 纯函数给「格数 + 每格秒数」
    （5 秒 → `(5, 1.0)`，0.3 秒 → `(1, 0.3)`，`<=0` 不挂）；
  - `status_label()` / `format_hold_line()`：终态文案
    `运行成功 / 运行失败 / 已取消 / 已暂停`，没见过的状态退回「运行结束」；
  - `FloatDriver.finish()`：先停 tick 线程，再从事件读终态（`runFinished.payload.status`），
    逐秒刷新第三行为 `运行成功 · N 秒后关闭`，倒数完才 `stop()`；
  - `_closed` 让 `finish` / `stop` 都幂等（重复 finish 不会再挂 5 秒）；
  - `float_session` 退出改走 `finish()`（原来直接 `stop()`，所以短流程一闪而过）。
- ★ **终态取自事件，不是调用方传入**：`orchestrator.py:451` 的 `runFinished` 带 `status`；
  异常/崩溃路径没有该事件 ⇒ 显示「运行结束」，**不谎报成功**。
- ★ **hold 必须用独立 `Event`**：`_stop` 在 `finish` 里已 `set()`，拿它 `wait()` 会立刻返回、
  倒计时被整段跳过（这是最容易写错的一处）。
- **判据**：`tests/unit/test_runtime_float_hold.py` 14 条（文案精确值 / 格数换算 /
  递减序列 / 只换第三行 / 事件取终态 / 无终态不谎报 / hold=0 直收 / finish 幂等 /
  session 走倒计时 / 收尾阶段不出现「运行时长」/ 背景 tick 已停）。
- **负向**：`.harness/spike/negative_m112_hold.py` 6 组注入精确红 5/2/4/2/1/1，
  元验证（S1 判据）绿，md5 还原。
- **真机复验**：4 节点流程（596ms）跑 `--float`，探针 `.harness/spike/probe_m112_hold.py`
  在 0s / 1.5s / 3s 各截一张：`运行成功 · 5 秒后关闭` → `3 秒后关闭` → `2 秒后关闭`，
  6 秒后窗口数 `0`。截图 `m112_hold_shot1..3.png`。
- **全门禁**：`FULL GATE PASSED`（1304 passed, 20 skipped, 2 xfailed，退出码 0）。
- ★ **代价（必须知道）**：`--float` 时 CLI 退出会**延后 hold 秒数**（默认 5 秒），
  即 run 本身 0.6 秒、命令 5.6 秒才返回。调用方若按退出码计时要算上这 5 秒。
  GUI 不传 `--float`，不受影响。
- **已知观感瑕疵（未改，待维护者定）**：收尾阶段第二行仍是
  `已完成 4 / 共 4 步 · 当前：（无）`——「当前：（无）」在终态下多余，
  容易被误读成还有节点没跑完。改法是一条分支（`status != "running"` 时不拼「当前」段），
  但会动 S1 已定的判据 `test_format_progress_lines_no_active_command`，故未擅自改。
