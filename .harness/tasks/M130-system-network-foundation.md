# M130：系统与网络地基（process / http / clipboard）

Status: `planned`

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

### S1 进程三件套
- manifest + executor：启动程序（路径/参数/工作目录/启动后等待）、运行命令（命令/工作目录/编码）、
  终止进程（按 Id / 按名称，名称匹配要防止误杀：精确匹配 + 多匹配报错）。
- 用例表 + i18n + 契约：启动一个短命进程验证返回码、终止自己的子进程验证不误杀、
  无效路径报明确错误码。
- 验收：`check_param_consumption` / `check_command_matrix` / `check_command_labels` /
  `check_error_contract` 绿；负向验证至少两刀（按名称多匹配不静默杀第一个 / 无效路径硬报错）。

### S2 HTTP 请求
- `http.request`：方法枚举、URL、自定义头、体、连接/读取超时、返回编码、
  响应体写入变量（x-outputs 唯一声明源）、非 2xx 是否报错的开关。
- 只用标准库；超时必须真的传给 `urlopen`，不写假开关。
- 验收：本地 HTTP 靶子（不起外网）测 GET/POST/超时/非 2xx 四条；负向证明超时参数真生效。

### S3 剪贴板三件套
- `clipboard.getText` / `clipboard.setText` / `clipboard.clear`，复用 `executors.base` 的
  win32clipboard 路径，非 Windows 报 PLATFORM_UNSUPPORTED（不留假实现）。
- 验收：三条契约用例 + 一条真机读写回环（不在默认门禁内，需桌面环境）。

## 风险

- 进程按名称终止是最危险的一条：必须精确匹配 + 多匹配硬报错，绝不「杀第一个」。
- HTTP 的响应体写入变量要遵守 `x-outputs` 唯一声明源；别在多个字段重复声明同一名字。
- 全量门禁既有环境红（`.venv` rc=5 / win32api 缺）不计入本里程碑结论，逐条单列。
