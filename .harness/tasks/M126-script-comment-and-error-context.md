# M126：脚本节点注释与运行错误定位

Status: `done`

> **2026-12-04 立项**。维护者看不懂大量「执行 JS 脚本」卡片；最近一次运行只看到英文参数错误。

## S1 真机失败定位与修复

- 证据：`_sandbox/runs/run-49/artifacts/ea7f6af2-e9d1-49a8-b67d-772b1121049a/result.json`，
  `error.details.nodeId=listPosts`、`commandId=browser.executeScript`、`path=["args",0]`，
  `INVALID_INPUT: 20 is not of type 'string'`。失败在扫描列表的**参数校验**，尚未开帖。
- `listPosts` 的 `args[0]` 由直接 `${inputs.batchSize}`（数字 20）改为文本输入
  `${inputs.batchSizeText}`（默认 `"20"`）；`args` manifest 没声明 x-fx，不能硬加 fx。
  不放宽通用 schema 把 args 偷换成任意类型。
- 回归测试使用 jsonschema 对**解析后的 args** 做校验，而不只断言源码里写了 String。

## S2 节点注释与错误上下文

- `NodeBase` 新增可选 `_comment`：节点级中文用途注释，与命令 manifest 的 `x-comment`
  （指令级摘要模板）分开；它是编辑器/流程元数据，不进入命令参数，不执行。
- `_Flattener` 在 action 有注释时用注释作为卡片摘要；仍保留指令名与 nodeId，不伪装成别的命令。
- 卡片渲染注释为不可误点参数的纯文本；节点详情可编辑注释，保存与节点参数/别名同一次写盘，
  避免保存脚本时注释被整份覆盖。注释变化算未保存编辑。
- 运行 `runFinished` 失败时，`error.details.nodeId` 必须转成可见的「失败节点：序号 指令名 ·
  注释 · nodeId」；失败行可点击定位节点。不得用注释代替原始 nodeId。

## 判据 / 验证

- 结构契约：两份工作流每个 executeScript 都有非空 `_comment`；run-49 失败节点注释是
  「扫描当前已加载帖子，按链接去重并排除已采集项」。
- Python：模型接受 `_comment` 且运行时 inputs 不吃它；openFlow 摘要、节点保存与注释保留。
- JS：卡片摘要真跑显示注释，runFinished 真跑显示失败节点、支持点击定位。
- 新增/修改判据做负向验证（去注释 / 数字 args 回归 / 去掉错误定位）+ sha256 还原。
- 应用层测试、ruff、workflow validate、完整 `check_all.py` 后台跑，认末行 FULL GATE PASSED。

## 已取证

- 局部模型/编辑器/流程契约 `48 passed`；应用层 `216 passed`（收集哨兵与 run_live 接线正常）。
- UI 7/7；负向验证 UI 2/2 + 工作流 2/2，均还原；`vite build` 通过。
- 本机 `.venv` 启动器在本会话异常退出 5，`uv sync --all-groups --extra gui` 与
  `uv venv --allow-existing` 未恢复。改用基础 Python 3.12 + 同一份 `.venv` 依赖与
  Win32 DLL 路径跑门禁，失败记录只按实际日志登记，不冒充原生启动器已恢复。
- 子测试 Python 新增 `RPA_TEST_PYTHON` 覆盖（默认仍 `.venv`），临时启动器不再改测试源码。
- 最终 `1475 passed, 20 skipped, 2 xfailed`，末行 **FULL GATE PASSED**；未重跑真实小红书页面。
