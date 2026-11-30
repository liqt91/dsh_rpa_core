# M118：管理后台页（console）—— 流程 / 定时任务 / 信息板

Status: `wip`

> 依据：2026-11-30 会话。维护者指出「信息板和流程不是一对一，不该挂在 dock 的 tab 上」，
> 要求单独的管理后台页面，含流程列表、定时任务列表、信息板三个入口。
> 本文件立范围与验收口径；S1/S2 本轮实现，S3 只立边界。

## 0. 与既有决策的关系（先读这段，别重开论证）

**ADR 0017《工作台（首页）+ 编辑器两段式》2026-09-20 已接受，M27 在 Qt 端实现过。**
当时的交付物 `src/rpa_core/gui/home.py`（流程库页签 + 运行历史页签 + 管理动作）随
Qt 退役（`7aaeac2`）一起删除。**决策本身没有作废**，作废的只是宿主。

因此本里程碑 = **把 ADR 0017 在 PPX 端重建**，再加两件当时没有的东西：
信息板（M117 新增的工作区级资产）与定时任务（全新能力）。
不改 ADR 0017 的结论，新增 ADR 0024 记录「PPX 上的落法」与下列新增边界
（0023 已是 selector-optimizer）。

## 1. 已拍板的前提

1. **默认开管理后台页**（维护者 2026-11-30 拍板 A）：`ppx` 起来是后台，点流程进编辑器，
   编辑器顶栏有「← 返回工作台」。与影刀两段式一致。
2. **定时任务用应用内调度器**（拍板「应用内」）：只有编辑器进程活着才触发，关窗即停。
   不做系统级（Windows 任务计划 / cron），不做常驻托盘。
   **PPX 没有托盘**（ADR 0021 §1 实测 `ppx_py` 里 `tray` 零命中），所以「常驻后台」
   这条路在当前宿主上不存在，界面上必须写明「应用关闭后不执行」。
3. **信息板是工作区级资产**（M117 已定）：不属于任何流程，多对多。
   本里程碑只改它的**宿主位置**（dock tab → 后台页），不改存储与 RPC 契约。

## 2. 宿主事实（取证结论，决定实现形态）

| 事实 | 出处 | 对本设计的影响 |
|---|---|---|
| PPX 单窗口：`Application.run` 只调一次 `webview.create_window` | `ppx_py/application.py:87` | 「单独页面」= 同一 WebView 换页，**不是第二个原生窗口** |
| dev 态入口写死 `http://127.0.0.1:<port>/` | 同上 `:79` | 后台要成默认页 ⇒ dev 态必须让 `/` 就是后台，即 **`console.html` 变 `index.html`** |
| 打包态入口 `frontend_dir / "index.html"` | 同上 `:82` | 同上，冻结态也只认 `index.html` |
| 单实例锁 `.instance.lock` | `ppx_py/instance.py:22` | 起不了第二个应用进程当后台 ⇒ 应用内调度器挂在唯一进程上 |
| 退出时 `_purge_runs` 会 terminate 所有运行子进程 | `api.py:3056` | 关窗 = 正在跑的任务被杀，**不能假装还在后台跑** |
| 流程库能力现成 | `flowstore.py:97` `WorkflowDirStore` | list/read/delete_flow/rename_flow/copy_flow/export_flow/import_flow 全有，别在 api.py 重写 |
| 运行历史能力现成 | `run_history.py`（M25） | `list_runs` / `read_run` 直接消费 |

### 2.1 入口改名：两个 html 对调

```
现在                          改后
index.html  → 流程编辑器       index.html   → 管理后台（console）
                             editor.html  → 流程编辑器（原 index.html 平移）
console.html（新建）           不再需要：后台就是 index.html
```

**为什么不用「保留 index.html + 新增 console.html」**：dev 与打包两条入口路径都写死
`index.html`（见上表），多一个 `console.html` 则默认页仍是编辑器，与拍板 A 相反。
要改默认页只能对调文件名。对调的代价是必须同步一批硬编码「index.html」的判据与文档，
见 §5 风险清单。

前端仍是**多页**（两个 html + 各自 entry），不引入 SPA 路由与框架。
vite 需显式配置 `build.rollupOptions.input = { console: 'index.html', editor: 'editor.html' }`，
否则只产出默认入口，`editor.html` 在打包态 404。

## 3. 页面结构

### 3.1 管理后台（新 index.html）

左侧导航 + 右侧内容区，四个入口：

- **流程列表**：名称、最近运行状态/时间、信息板写入数、修改时间；
  动作：新建 / 打开 / 复制 / 重命名 / 删除 / 导入 / 导出。
- **运行历史**：全局列表（`run_history.list_runs`），按流程筛选；
  双击 → 打开编辑器并载入该次运行时间线。
- **定时任务**：任务列表（名称、流程、触发规则、启用状态、上次/下次运行、上次结果）；
  动作：新建 / 编辑 / 启停 / 立即运行 / 删除。页头固定一句「仅在应用运行时执行」。
- **信息板**：M117 的面板整体搬过来（左栏板列表 + 右栏 Tabulator + 建板/编辑/保存）。

### 3.2 流程编辑器（editor.html，原 index.html 平移）

- 内容保持不变，顶栏加「← 返回工作台」链到 `/`（即后台）。
- **底栏删掉「信息板」tab**，`DOCK_TABS` 回 4 项（elements/images/globals/log）。
- 保留原有流程下拉（ADR 0017 §2.2 明确保留用于快速切换）。
- 支持带参打开：`editor.html?flow=<path>` 用于后台跳转与运行历史跳转。

## 4. 切片与验收

### S1 后台骨架 + 信息板搬家（本轮）

交付：
- 文件名对调 + vite 多入口配置；后台四入口导航骨架（后三片可先占位，但信息板必须可用）。
- 信息板 UI 从 `main.js` 抽到独立模块 `gui/src/boards/`，由后台页加载；
  `board_store` 与四个 RPC（`listBoards`/`readBoard`/`createBoard`/`saveBoard`）**零改动**。
- 编辑器侧移除 boards tab 与相关绑定。

验收：
- `ppx dev` 打开即后台；信息板列表/读取/新建/整表编辑/乐观锁冲突提示全部可用。
- 编辑器「← 返回工作台」与后台「打开流程」双向跳得通。
- `check_board_panel.mjs` 16 条判据**保留并改读新模块**（不是删掉重写）；
  `check_editor_bottom_dock.mjs` / `check_element_library.mjs` 期望集回 4 项；
  `check_element_pick_ui.mjs` 的 tab key 从 editor.html 解析（现从 index.html，须改指向）。

### S2 流程列表 + 运行历史（本轮）

交付：
- RPC：`rpa.listFlows`（含最近运行摘要）、`rpa.createFlow` / `rpa.deleteFlow` /
  `rpa.renameFlow` / `rpa.copyFlow`，全部薄封装 `WorkflowDirStore`，不另存流程元数据。
- `rpa.listRuns` / `rpa.readRun` 薄封装 `run_history`。
- 删除流程确认框**列出连带范围**（元素 N 个、数据表格、历史运行 M 条），默认「取消」
  （ADR 0017 §2.4）；正在编辑器中打开的流程拒绝删除/重命名。

验收：四个管理动作幂等；删除连带范围与提示一致；运行历史可按流程筛选并跳转。

### S3 定时任务（只立边界，不在本轮）

数据：`WORKSPACE/schedules/<id>.json`，字段含 `flow`、`trigger`（`interval` 或 `daily`）、
`enabled`、`lastRunAt`、`lastRunId`、`nextRunAt`。不引入 cron 表达式解析库——
「每 N 分钟」「每天 HH:MM」两种够首版， cron 留待有真实需求。

调度器：进程内单循环，扫描到期任务 → 走与 `rpa.startRun` **同一个入口**，
不复制运行逻辑。约束：
- 同一时刻仍只允许一个运行（沿用 `start_run` 的 `RUN_ACTIVE` 语义），
  到期时若有任务在跑，记 `skipped` 而不是排队堆叠。
- **关窗即停**，界面明示；进程崩溃后的「错过补偿」不做（错过就错过，下次到点再跑）。
- 接上 M112 的运行时浮窗：定时触发传 `--float`，这是 BACKLOG 里那条
  「浮窗零真实调用方」的正主。做 S3 时一并销掉那条账。

## 5. 风险与高危点（漏一处静默断链）

- **入口对调的连带面最大**：已清点，5 个判据脚本把 `apps/editor/gui/index.html`
  当编辑器事实源，全部要改指 `editor.html`：
  `check_board_panel.mjs:18`、`check_editor_bottom_dock.mjs:17`、
  `check_element_library.mjs:16`、`check_element_pick_ui.mjs:16`、
  `check_param_form_ui.mjs:23`（含文件内中文注释里的「index.html」字样，
  注释不改会误导后来者）。漏改的判据会「绿着但没验到」——它读的是后台页，
  找不到编辑器的 id 就整片结构断言失败，或者更糟：碰巧同名 id 命中而断言失效。
- **`check_element_pick_ui.mjs` 的 dock tab 是从 html 解析的**（它注释里写明是为了防
  「新增 tab 时判据不红但用例全哑」）。入口对调后它必须改读 `editor.html`，
  否则它解析到的是后台页的 tab，所有渲染层用例集体失联。
- **vite 多入口**：不配 `rollupOptions.input` 就只产一个 html，打包态编辑器 404。
  这条要有一条静态判据：`dist/` 下两个 html 都在。
- **信息板搬家不是复制**：`main.js` 里的 boards 代码必须**删干净**（el 引用、状态、
  绑定、`bindBoardsPanel` 调用），留一份就是两处都能写同一块板，revision 语义会乱。
- **关窗语义**：`_purge_runs` 会杀子进程，所以「定时任务在后台继续跑」是假话。
  界面文案、任务单、ADR 三处口径必须一致，不许出现「后台运行」这种措辞。
- **运行历史与流程删除的一致性**：`run_history.purge_runs` 按 `workflowId` 匹配，
  流程改名后旧历史的 workflowId 不会跟着变——这是 M27 就存在的边界，本轮如实记录，
  不在本里程碑修（登记 BACKLOG）。

## 6. 明确不做

- 第二个原生窗口 / 每流程一窗（ADR 0017 §2.5 已否，PPX 单窗口也不支持）。
- 系统级定时（任务计划 / cron）、常驻托盘、开机自启。
- 引入 React/Vue/SPA 路由框架。
- 改 `board_store` 存储契约与 board RPC（M117 已定，本轮只搬宿主）。
- 流程改名后运行历史的归属迁移（见 §5，登记 BACKLOG）。

## 7. 验证口径

每片跑 `check_all.py` 全量门禁。新增/修改的判据必须做负向验证（注入 + md5 还原）。
信息板搬家属于「改宿主不改逻辑」，负向重点是**判据有没有跟着搬**：
把 `check_board_panel.mjs` 的源码指向改回旧路径应当变红（旧路径已无 boards 代码）。
真机验证：`ppx dev` 起后台 → 建板 → 编辑器里跑 `board.append` → 回后台看到新行。

## 8. S1 实施记录（2026-11-30，提交 9a73485）

已交付：入口对调（index.html=后台 / editor.html=编辑器）、vite 双入口、
后台四视图导航（流程 / 定时任务 / 信息板 / 运行历史，其中流程与历史是 S2 的占位空态）、
信息板整体搬入并抽成 `src/boards/panel.js`、编辑器顶栏「← 返回工作台」。

实施中的取舍：

- **boards 抽成「全注入」模块**而不是继续塞在 main.js：原判据是把 5000 行 main.js
  灌进 vm 跑的，搬家后这么做会连编辑器一起拖进后台的判据里。改成 DOM/ppx/Tabulator
  全由调用方注入后，判据只跑 panel.js 一个文件（剥 `export ` 前缀），
  17 条用例原样保留，还多拿到一个 `isDirty()` 给后台切页拦截用。
- **新增「防倒退」判据**：编辑器 HTML/JS 里不许再留 boards tab、容器、绑定、
  saveBoard 调用。少了这条，搬家很容易退化成「两处都能写同一块板」，revision 会乱。
- **`check_console_shell.mjs`（7 条）进 `PURE_FUNCTION_SCRIPTS`**：入口拓扑、
  vite 双入口产物（`dist/` 下两个 html 都在）、导航↔面板一一对应、
  定时任务「仅在应用运行时执行」提示、返回链接相对路径、切页前脏数据拦截。
- 5 个判据脚本的编辑器事实源改指 `editor.html`（含中文注释里的旧入口名，
  注释不改会误导后来者）；`docs/desktop_backends.md` 的按图捕获入口同步更正。

验证：
- 负向 `.harness/spike/negative_m118_s1.py`：9 处注入（XSS formatter / 丢 base_revision /
  截断板放开编辑 / 编辑器偷留 boards 状态 / 后台删信息板面板 / vite 漏 editor 入口 /
  返回链接改绝对路径 / 删掉关窗提示 / 切页不再问脏数据）全部命中、无语法错假红、
  md5 逐字节还原，前后各一次对照跑均绿。
- 真机 `ppx dev` 起到 pywebview `loaded`；`/` 与 `/editor.html` 内容分别正确，
  `console.js`、`boards/panel.js` 均可加载。
- 四个 board RPC 真实链路（建→列→读→存→过期存冲突→不存在）逐项通过。
- 构建产物：编辑器 JS 241KB → 108KB（Tabulator 归后台），后台 130KB。
- 全量门禁：pytest 1433 passed / 20 skipped / 2 xfailed；ruff 全绿；12 条静态门禁全绿；
  xhs 工作台 213 条 collected + wiring ok；node 判据 board_panel 17 / console_shell 7 /
  bottom_dock 14 / element_library 48 / pick_ui 45 / param_form 22 全绿。

偏差与备注：
- 流程列表/运行历史在 S1 是**带说明的空态**，不是可点死的按钮；定时任务的「新建任务」
  按钮 disabled，避免用户点了没反应。S2/S3 填实现。
- `ppx dev` 若报「端口 5173 已被占用」，多半是上一轮 timeout 留下的 vite 残留
  （`--strictPort` 不会自动换端口）：`netstat -ano | grep :5173` 找 PID 杀掉再跑。

## 9. 连带面补漏（2026-11-30，提交 f8b60a2）

第一笔只改了 `scripts/` 下 5 个判据，全量门禁抓到 `apps/xhs-workbench/` 里还有一批：
`server.py:_serve_ppx` 与三个 `test_editor_*`。这说明**入口改名的影响面不能只靠
「我记得哪些文件读它」**——必须 `grep -rn "index.html"` 全仓扫，含 apps/ 下别的子应用。

其中最危险的是 `_serve_ppx`：它把 PPX dist 嵌进小红书工作台，继续读 index.html 会把
**管理后台**当编辑器嵌进去，页面看起来正常、画布却不在。已改读 editor.html，
并在 `test_server.py` 加身份断言（必须有 #cards、不得有 #consoleNav）——只断言标题不够，
标题是两页都能替换的。

### 全量门禁的假红（本轮反复出现，登记备查）

`test_ext_bridge.py::test_extension_eof_shuts_host_down_and_removes_endpoint` 在全量跑时
报 `proc.wait(timeout=10)` 返回 3221226505（0xC0000409，Windows 快速失败），
**单跑 33 条全绿**；`test_desktop_contract.py::test_win32_attach_timeout_reports_element_not_found`
同类。两者都是子进程/计时敏感型，与本里程碑的改动面（纯前端 + xhs 路由）无关。

**后果要知道**：`check_all.py` 首条 pytest 非零会遮住后面全部静态门禁，
所以「全量红了」不等于「只有红的这几条要管」——必须逐条补跑静态门禁与 node 判据。
本轮已逐条补跑并全绿。

## 10. S2 实施记录（2026-11-30，提交 15ba1ac）

交付：流程列表（`src/console/flows.js`）+ 运行历史（`src/console/runs.js`），
后端 8 个 RPC 薄封装 `WorkflowDirStore` / `run_history`，不重写第二套流程清单。

关键决定：
- **流程库根 = `WORKSPACE/workflows`**，`WorkflowDirStore` 为唯一事实源。
  目录名即流程 id（与 `run_history` 按 `workflowId` 匹配的口径一致）。
  `bootstrap` 的 flows 暂未改从它派生（还扫 examples/_sandbox），登记为后续收敛项。
- **删除/改名拦「正在编辑器中打开」**（`FLOW_OPEN`）：编辑器按旧路径持有 `_flows[path]`
  的句柄与 sha，改名后它再保存会写出旧名字的残留副本。
- **删除先预览连带范围**：`rpa.flowDeletePreview` 回元素数/历史条数/是否打开，
  确认文案逐项列出并写明不可恢复（ADR 0017 §2.4）。
- 编辑器 `boot` 认 `?flow=<path>`，处理排在默认演示流程**之前**；参数值不在下拉里
  就补一项再选中（新建的流程列表里可能还没有）。`location` 用 `globalThis` 探测，
  判据沙箱里没有它。

### 本轮修掉的两个真问题

1. **导航文字错位**（用户截图）：全局 `button { height: 26px }` 把导航锁成 26px，
   padding 被挤掉、中文贴上缘。改 `height:34px` + `display:flex; align-items:center`，
   并覆盖全局 `.count` 的 `margin-left:auto`（徽标紧跟文字）。
   判据教训：**CSS 断言要先剥 `/* */` 注释再取声明**——注释里写着 `button { height:26px }`
   这种代码，`[^}]*` 会被注释里的 `}` 提前截断，报出「不是 flex」这种假失败。
2. **`check_rpc_wire_contract` 只扫 main.js**：M118 新增的 console.js / console/*.js /
   boards/panel.js 里 RPC 参数键写错完全没人管。扩成 `FRONTEND_SOURCES` 多文件扫描，
   输出按文件列出覆盖数（main.js=50 / flows=6 / runs=2 / panel=4）。
   负向验证：`flows.js` 里 `new_name`→`newName` 注入被抓、md5 还原。

### 负向验证

`.harness/spike/negative_m118_s2.py`：9 处注入全命中。**第一轮有 1 处没红**
（确认框文案「将一并删除」没人断言）——这是判据真缺口，已补 `assert(text.includes(...))`。
另一处 NOTE（编辑器 `?flow=`）也补上了判据，不再留「本判据不含此面」。

### 验证

`FULL GATE PASSED`（1433 passed / 20 skipped / 2 xfailed），rc=0。
真机 `ppx dev` 起到 loaded，后台页容器与三个视图模块均可加载。
RPC 真实链路：建→重名拒→复制→列→改名→删除预览→删除→列表收敛→非法 id 拒，逐项通过。

### 留给 S3 之外的两个收敛项

- `bootstrap.flows` 与 `rpa.listFlows` 目前是两个来源（前者还扫 examples/_sandbox）。
  后台用后者、编辑器下拉用前者，短期不冲突，长期应收敛到 `WorkflowDirStore`。
- 流程的导入/导出 RPC 未暴露（`WorkflowDirStore` 有实现）。需要时加，不预先铺。
