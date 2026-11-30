# M117：信息展示架构（board）S1 —— 工作区级存储与写入指令

Status: `wip`

> 依据：2026-11-30 会话逐轮拍板。方案 A：展示架构做成工作区级资产，流程指令按 id 写入，
> 编辑器用 Tabulator（MIT、零框架）渲染。全里程碑拆五片，本文件只立 S1 的范围与验收口径，
> S2–S5 只记边界，不在本轮实现。

## 已拍板的前提（不要再改）

1. **多对多**：board 是工作区级资产，不属于任何流程；流程节点只存 `board` id + 字段映射。
   解析不到即硬失败，不回落到旧值（照 `ELEMENT_REF_MISSING` 的 fail-closed 语义）。
2. **作用域**：`WORKSPACE/boards/<id>.json`，与 `<flow_dir>/data/` 解耦。
3. **编辑模型**：整表自由增删改（维护者 2026-11-30 拍板）。并发靠 `revision` 乐观锁，S3 落地。
4. **渲染**：Tabulator（单文件、MIT、无框架）。字段类型与视图自研，不引入 React/Vue。
5. **不上数据库 / 新服务**（ADR 0006「artifacts 文件即存储」、AGENTS 规则 10）。

## S1 交付物

### 1. 存储契约 `board.json`

```json
{
  "schema_version": 1,
  "id": "customer",
  "title": "客户台账",
  "revision": 2,
  "columns": [
    {"key": "name", "label": "姓名", "type": "text", "width": 120, "editable": true},
    {"key": "shot", "label": "截图", "type": "image", "width": 160, "editable": false}
  ],
  "rows": [
    {"_id": "r-8f2c1a", "_source": "flowA", "_at": "2026-11-30T06:00:00+00:00", "name": "张三"}
  ],
  "updated_at": "2026-11-30T06:00:00+00:00"
}
```

不变量：

- `id` 只允许 `[A-Za-z0-9_-]`，文件名即 id（照 `data_table.validate_table_name` 防路径穿越）。
- `columns[].key` 非空且唯一；`type ∈ {text, number, boolean, date, select, image}`。
- `rows[]` 每行必须带 `_id` / `_source` / `_at`；`_source` 记录写入方（流程名或 `manual`）。
- **未知列拒绝**：`row` 里出现未声明的 key → `INVALID_INPUT`，不静默丢弃、不自动加列。
- `revision` 每次成功落盘 +1；`updated_at` 同步刷新。
- 上限：单 board 50000 行、单文件 32 MB；超限 `INVALID_INPUT`，不截断。

### 2. 模块 `src/rpa_core/workers/board_store.py`

- 只依赖 stdlib 与 `rpa_core.model`，**不得 import 设计态层**（同 `data_table.py` 的分层）。
- 函数：`board_file(workspace, board_id)` / `load_board` / `save_board` / `append_row`。
- 原子写：mkstemp + `os.replace`，失败清理临时文件。
- **坏文件硬失败**：`BOARD_CORRUPT`。这是与 `data_table.load_table` 的刻意差异——
  数据表是单流程私有资产，坏文件可按空表续跑；board 跨流程共享，按空表会**在下次
  save 时覆盖掉别人的数据**，所以必须停。

### 3. 运行期寻址

- `Orchestrator.__init__`（`src/rpa_core/runtime/orchestrator.py:222`）新增
  `workspace_dir: Path | None = None`。
- `x-runtime.inject` 分支（同文件 `1002-1006`）新增 `workspaceDir`，与 `flowDir` 并列。
- CLI `run` / `resume` 新增 `--workspace`，默认取 `RPA_WORKSPACE`，否则
  `~/.rpa-core/workspace`。
- **不做隐式发现**：能力层不读 `editor.json`、不猜仓库根。编辑器在 S2 显式把
  `WORKSPACE`（`apps/editor/api/api.py:222`）通过 `--workspace` 传给子进程。
- 未注入 `workspaceDir` 时，`board.append` 返回 `INVALID_INPUT`，错误文案写明缺什么。

### 4. 指令 `board.append`

新增 `commands/board/append.json`（manifest 契约，字段以下面为准）：

- `id`: `board.append`，`executor`: `python.worker`，`kind`: `action`
- `effect`: `{"kind": "unsafe-write", "replay": "unsafe", "idempotency": "none"}`
- `input_schema`：
  - `workspaceDir`: string，`x-hidden`，运行时注入
  - `board`: string，必填，board id
  - `row`: object，`x-python`，必填
- `output_schema`: `index`（从 1 开始）、`rowCount`、`revision`
- `x-runtime`: `{"inject": ["workspaceDir"]}`
- `x-comment`: `把一行写入 %board%`（走 M116 的摘要模板机制）
- `errors`: `INVALID_INPUT` / `BOARD_NOT_FOUND` / `BOARD_CORRUPT` / `CAPABILITY_DENIED` /
  `TIMEOUT` / `CANCELLED`

分派落在 `src/rpa_core/workers/python_worker.py` 的**显式 `if command_id == "board.append"`
链**（不用 `_X_HANDLERS` 注册表）：显式链零解释成本，且错误契约能正常切片，不必进
`UNSLICED_DECLARED`。

S1 只做 `append`。`update` / `delete` / `clear` 等整表编辑能力在 S4 随 UI 一起定，
避免先造一套没人用的写接口。

### 5. 判据

- `tests/contract/test_board_store.py`：往返读写、revision 递增、非法 id、重复列 key、
  未知列拒绝且文件 md5 不变、坏文件 `BOARD_CORRUPT`、行数上限、原子写无临时文件残留。
- `tests/commands/cases/board.json` + `tests/commands/test_board_matrix.py`：
  ≥3 变体（正常 / 未知列 / 非法 id）+ ≥1 negative，函数名 `test_command_variant`。
- `tests/contract/test_board_runtime_inject.py`：真 `Orchestrator` 注入 `workspaceDir`；
  缺省时 `INVALID_INPUT`。
- S1 无 UI，不写前端判据。

### 6. 负向验证

`.harness/spike/negative_m117_s1.py`，三处注入各只红一条，外加一条期望绿钉住：

1. `append_row` 不递增 `revision` → 期望红「revision 单调」一条。
2. 未知列静默丢弃 → 期望红「未知列必须拒绝」一条。
3. 不注入 `workspaceDir` → 期望红「缺寻址必须 INVALID_INPUT」一条。
4. 对照跑：不改源码时全绿。

注入前后逐字节 `md5` 还原；脚本不接管道（避免 `BrokenPipe` 打断还原）。

### 7. 门禁登记

- `check_param_consumption.EXECUTOR_FILES`：`board.` 走 `python.worker`，已有映射；
  只有改成独立 executor 才需要新增登记。
- `check_command_matrix.PENDING_NAMESPACES`：保持空，直接建 `cases/board.json`。
- `check_error_contract.UNSLICED_DECLARED`：显式 if 链可切片，**不登记**。
- `check_param_consumption`：`board` / `row` 必须在实现里被真实读取，否则判死参数。
- i18n：`src/rpa_core/gui/i18n.js` 的 `commands` 块加 `board.append`，`fields` 块加
  `board` / `row` 中文标签。
- S1 不新增 RPC，`check_rpc_wire_contract` 不涉及。

### 8. 验收口径（机械可核验）

1. 用 `tests/fixtures/` 下的最小流程连跑两次 `board.append` 同一 board →
   `boards/<id>.json` 有 2 行、`revision == 2`。
2. 非法 board id → `INVALID_INPUT`，磁盘无新文件。
3. `row` 带未声明列 → `INVALID_INPUT`，文件 md5 前后一致。
4. 不传 `workspaceDir` → `INVALID_INPUT`，文案含缺失项名称。
5. `uv run python .harness/scripts/check_all.py` 末行 `FULL GATE PASSED`。

## 明确不做（S1 边界）

- 编辑器界面（S2：第 5 个 dock tab + Tabulator 只读）。
- UI 编辑与 revision 冲突处理（S3）。
- 动态 board 选项、列配置界面、图片列插入（S4）。
- 数据表 `data.table.*` 的改造或迁移（两条存储并存，语义不同：表格是流程私有，
  board 是工作区共享）。
- schema 迁移器（开发期硬切，ADR 0016 之后的一贯约定）。
- 资产 GC、多视图（看板 / 画廊）、权限与多用户（S5 或 BACKLOG）。

## S2–S5 路线（只列标题）

| 片 | 内容 |
|---|---|
| S2 | 第 5 个 dock tab + Tabulator 只读；`rpa.listBoards` / `rpa.readBoard` |
| S3 | 整表自由编辑 + `revision` 冲突（`BOARD_CONFLICT`）+ `rpa.saveBoard` |
| S4 | 动态 board 选项（`x-options-from`）+ 列配置 + 图片列（assets 目录 / data URL） |
| S5 | 资产 GC、孤儿图片清理、按需多视图 |

## 风险与待验证

- 仓库里没有现成的「两次 append」示例流程，S1 用 `tests/fixtures/` 造一个，不污染
  `examples/` 与 `workflows/`。
- `--workspace` 与 `--artifacts` 语义不同：前者是共享资产根，后者是单次运行产物根；
  命令行帮助里要写清，避免混用。
- 冻结态（PyInstaller）的 `WORKSPACE` 可写性未在本轮验证，S2 接编辑器前先确认。
- Tabulator 的体积与离线打包表现未实测；S2 开工前先 `npm i` + `vite build` 记录产物大小。
- 本任务单只登记计划，未改 `project_state.json` 的排期字段；S1 实现完成时再用
  `set_feature.py` 登记 feature，并同步 `PROGRESS.md` 与当日 memory。

## 实施进度（2026-11-30）

已落地：

- `src/rpa_core/workers/board_store.py`：create / load / save / append；原子写、
  坏文件 `BoardCorrupt`、未知列与保留前缀拒绝、`revision` 单调。
- `commands/board/append.json` + `python_worker.py` 的显式 `if command_id == "board.append"`
  分派。
- `Orchestrator` 新增 `workspace_dir`，`x-runtime.inject` 支持 `workspaceDir`；
  CLI `run` / `resume` 新增 `--workspace`（默认 `RPA_WORKSPACE` 或 `~/.rpa-core/workspace`）。
- i18n：`board.append` / `board` / `row` 中文标签。
- 判据：`tests/contract/test_board_store.py`（12 条）、`tests/commands/cases/board.json`
  + `test_board_matrix.py`（5 变体，3 条负路径）。
- 端到端冒烟：CLI 跑两个 `board.append` 节点 → `succeeded`，`rows=2`、`revision=2`、
  `_source` 取流程目录名。

仍未落地（S1 收口前必须补）：

- `.harness/spike/negative_m117_s1.py`：三处注入各红一条 + 逐字节 md5 还原。
- 全量 `check_all.py`（本轮只跑了静态门禁与相关 pytest）。
- `test_board_runtime_inject.py`：真 `Orchestrator` 注入路径的独立判据；当前由端到端冒烟覆盖。

与任务单的偏差（实现时定，记录原因）：

- **没有新增 `BOARD_NOT_FOUND` / `BOARD_CORRUPT` 错误码**：`ErrorCode` 是封闭枚举，
  为一条新命令加两个码会扩散到前端映射与错误契约门禁。改用 `INVALID_INPUT`
  （board 不存在 / 非法 id / 未知列）与 `PERSISTENCE_FAILED`（坏文件 / 写盘失败），
  文案里带 board id，用户仍能定位。
- `board.create` 只落在 `board_store.create_board()`，没有单独 manifest：S1 的流程只负责
  填数据，建板归 S2/S4 的界面；现在用测试夹具与 CLI 冒烟脚本建板。

## S2 实施进度（2026-11-30）

- 底栏第 5 个 tab `boards`「信息板」：左栏板列表（纯 DOM）+ 右栏表格（Tabulator 6.7.1，
  `dist` 打包后 JS 237KB→241KB / CSS 65KB）。**含 S3 的编辑能力**，见下。
- RPC：`rpa.listBoards`（块级容错，坏板单条带 `error`）、`rpa.readBoard`（超 5000 行截断 +
  显式 `truncated`/`rowTotal`）、`rpa.createBoard`（已存在即拒绝、不覆盖）。
- 建板入口：左栏「新建」→ 内联表单（板 id + 列名逗号分隔，中英文逗号都认、重名去重）。
  没有这个入口面板永远是空的——只读面板没法自证。
- 单元格全部 `plaintext`：board 值可能来自抓取的网页文本，当 HTML 渲染就是 XSS 入口。
- 编辑器 `start_run` 显式传 `--workspace WORKSPACE`（S1 遗留的接线缺口：不传就落到
  `~/.rpa-core/workspace`，表现为「流程写了、面板里没有」）。

## S3 实施进度（2026-11-30）

- `board_store.replace_rows`：整表替换，`base_revision` 不匹配抛 `BoardConflict` 且**不写盘**；
  老行的 `_id`/`_source`/`_at` 留住，新行生成 id 且 `_source=manual`。
- `rpa.saveBoard`：冲突回 `BOARD_CONFLICT` + `expected`/`actual` 两个版本，**不替用户合并**。
- 表格列按 `type` 给编辑器（text→input / number→number / boolean→tickCross / select→list+values）；
  `image` 与 `editable:false` 的列只读，来源/写入时间不给编辑器。
- 编辑只置本地脏标记，落盘要用户点「保存」；「撤销」= 按磁盘重读（不另存原始快照）。
- **截断的板整体只读**：保存会把「没显示的那一半」整段删掉，这是最危险的一条。
- 判据 `scripts/check_board_panel.mjs`（16 条，已进 `PURE_FUNCTION_SCRIPTS`）：纯函数层
  （列配置/编辑器/plaintext/列名解析）+ 接线层（假 Tabulator 记录 columns/rows/保存参数）+
  降级层（控件缺失、坏板、截断、冲突）。

