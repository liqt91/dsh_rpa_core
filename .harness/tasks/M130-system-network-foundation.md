# M130：系统与网络地基（process / http / clipboard）

Status: `planned`

进度：S1 / S2 / S3 均已完成（2026-12-09），里程碑整体收口。

拍板：2026-12-09 维护者「p0、p1 评估要补哪些，p2 先不做」；任务清单序 3。
依据：`docs/yingdao-command-parity-2026-12-09.md` §5 P0 + 影刀本地目录
（`web_service` 10 / `system` 9 / `clipboard` 4 条）。

## 口径修正（对标报告里的一个偏差）

报告把「打开程序/结束进程」归到影刀 `process` 域（7 条），实际本地目录里那是
**流程控制/存储**；启动程序、运行命令行、终止进程在影刀 **`system` 域**：
`system.run_application`（应用路径 / 命令行参数 / 工作目录 / 启动后动作 / 等待时间）、
`system.run_dos_command`（命令 / 工作目录 / 编码）、`system.terminal_process`
（终止方式 id|name / 进程 Id / 进程名称）。本任务按真实域对标。

## 目标

补三类地基指令，让平台包（ADR 0025）不再缺最底层的「起进程 / 发请求 / 读写剪贴板」：
- 启动程序 / 运行命令 / 终止进程（id 前缀与现有命名空间对齐，见 S1）；
- `http.request`（方法 / URL / 头 / 体 / 超时 / 编码 / 响应写入变量）；
- `clipboard.getText` / `clipboard.setText` / `clipboard.clear`。

## 非目标

- 不做邮件 / 钉钉 / 飞书 / 企微通知（P2，影刀 `web_service` 里的通知类）。
- 不做验证码识别（P2，含付费）。
- 不做 `system` 域的屏保类 4 条、截屏（已有 `desktop.screenshot`）、`run_or_open`。
- 不引入新依赖：HTTP 用标准库 `urllib`，剪贴板复用 `executors.base` 已有的
  `win32clipboard` 路径（与 `desktop.input(mode=clipboard)` 同一实现）。
- 用户 Python 仍不进编排器进程（AGENTS.md #5）；命令执行走既有 executor 模型。

## 切片

### S1 进程三件套 ✅ 已完成（2026-12-09）
- **落地**：新增 `executors/system.py` + 3 条 manifest（`system.runApplication` /
  `runCommand` / `terminateProcess`），cli 注册 `system` 执行器，门禁 `EXECUTOR_FILES` 登记。
- **按名称终止不在本片**：没有 psutil，枚举 + 精确匹配 + 多匹配报错的实现要单独做；
  先只按 PID，且拒绝当前进程 / 父进程 / 0~4（Windows 系统进程）。按名称档登记 BACKLOG。
- **实测 bug**：`shlex.split` 默认 posix=True 在 Windows 上吃掉路径反斜杠
  （`C://Users//...` → `C:Users...`），CreateProcess FileNotFoundError；新增 `split_command`
  用 `shlex.split(posix=False)` + 剥配对引号，负向实测红（退回 posix=True 即红）。
- **用例表**：terminateProcess 正路径标 `knownGap`——`tests/commands/conftest.py` 的 autouse
  守卫禁止矩阵用例真杀进程（M36 误杀 21 个浏览器进程的教训），受控子进程终止改在单测里验。
- **实测**：8 条单测（短命进程退出码、非零退出是输出而非错误、无效路径/工作目录、
  受保护 PID、终止自己起的子进程）；11 条静态闸门全绿——其中 `check_editor_workspace_contract`
  抓出 risk 枚举写错（`process-control` 不存在，应为 `process-start`），提交前修掉。
- **负向教训**：删保护 PID 守卫后测试真的杀了当前进程（rc=15），证明守卫有牙；
  判定脚本按「rc=15」识别这种特殊红。

### S2 HTTP 请求 ✅ 已完成（2026-12-09）
- **落地**：`executors/http.py` + `commands/http/request.json`（8 个参数：url/method/headers/
  body/timeoutSeconds/encoding/save/failOnError），只用标准库 urllib，cli 注册 `http` 执行器。
- **效果声明取保守值**：方法由用户给、POST/PUT 会改远端，所以整条命令按
  `unsafe-write` + `replay=unsafe` 声明（GET 的只读性写在 method 的 description 里）。
  用 `read/safe` 等于允许崩溃后自动重放，保不住「只发一次」。
- **新增 `risk: network`**：`CommandRisk` 原先没有网络取值，硬塞进 `read` 会让风险声明说谎；
  全仓无消费者按 risk 取值分支（仅字段透传），所以加一个枚举值是安全的。
- **两个前置校验**（都在请求发出前）：encoding 查 `codecs.lookup`、save 只认
  variable/discard。理由一致——字符集写错不该先改完远端再报错；save 写错不许静默退化成
  「不写 body」。
- **用例表改成真跑得起来的样子**：原先 16 个变体全标 `knownGap`（URL 指向 127.0.0.1:1，
  没有靶子），静态闸门直接判红——**knownGap 不许用来凑覆盖率**，这是它该有的行为。
  改为 `{baseUrl}` 占位符 + 新增 `tests/commands/test_http_matrix.py`（本地
  `ThreadingHTTPServer` 随机端口，四个端点 /ok /echo /missing /slow），16 个变体真跑全绿。
- **实测 bug**：`asyncio.to_thread(urllib.request.urlopen, request, timeout_s)` 把 float
  当**第二个位置参数**传给了 urlopen 的 `data`（URLError: unknown url type），真 bug；
  改关键字 `timeout=`。
- **判据覆盖面**：`check_error_contract` 抓出「找不到分派点」——我用了反向守卫
  `if invocation.command_id != "http.request"`，闸门只认 `command == "<id>"` 字面量切片。
  改回正向分派；`check_editor_workspace_contract` 抓出 `effect.kind=read` 必须配
  `replay=safe` 的模型约束。两处都是提交前跑全闸门抓到的。
- **负向**：两刀实测红并还原——丢掉请求头（靶子回显 X-Test 变 None）、删掉 encoding
  码表前置校验（错误码从 INVALID_INPUT 漂走）。

### S3 剪贴板三件套 ✅ 已完成（2026-12-09）
- **落地**：`executors/clipboard.py` + 3 条 manifest。独立执行器而不塞进 desktop——
  剪贴板不属于任何窗口/会话，塞进去会逼它带一个无关的 sessionId（假参数）。
- **平台口径**：只做 Windows（`win32clipboard`）；非 Windows 报 `PLATFORM_UNSUPPORTED`，
  不写 xclip/pbcopy 的假实现。平台判定走模块常量 `SUPPORTED`，测试能 monkeypatch——
  否则「非 Windows 报错」这条判据在 Windows 上永远跑不到。
- **两个环境错误分开报**：剪贴板被其它程序占用（10 × 50ms 重试后报「held by another process」）
  与 pywin32 没装（报「clipboard requires pywin32」，别混成平台不支持）。
- **打开必须关闭**：`_opened_clipboard()` 上下文管理器包 `CloseClipboard`——漏关会把整机剪贴板锁住。
- **测试分层（关键取舍）**：`tests/commands/conftest.py` 的 M36 防线**禁止测试进程碰真实剪贴板**
  （会落到开发者当前聚焦的窗口上）。守卫自己给的两条路是「打桩」或「移进 RPA_DESKTOP_E2E=1」。
  本轮走打桩：矩阵驱动装进程内模拟剪贴板，证明接线与语义（先清空再写、写后读得到、
  清空后无文本、占用重试）；**OS 层真回环（写完记事本能粘贴）不算已验**，已登记 BACKLOG。
- **语义钉开**：`setText("")` 是「有空文本格式」而不是「没有任何格式」，后者要 `clear`；
  用例表把两种语义各钉一条（原先我把它们混成一条，矩阵直接红出来）。
- **实测**：10 条单测（假后端，含 pywin32 缺失、重试耗尽、非字符串 text）+ 9 条矩阵变体全绿；
  `check_param_consumption` / `error_contract` / `command_matrix` / `command_labels` /
  `editor_workspace_contract` / `architecture` 全绿。三刀负向实测红并还原
  （去平台守卫 / clear 不清 / 写前不清空）。

## 风险

- 进程按名称终止是最危险的一条：必须精确匹配 + 多匹配硬报错，绝不「杀第一个」。
- HTTP 的响应体写入变量要遵守 `x-outputs` 唯一声明源；别在多个字段重复声明同一名字。
- 全量门禁既有环境红（`.venv` rc=5 / win32api 缺）不计入本里程碑结论，逐条单列。
