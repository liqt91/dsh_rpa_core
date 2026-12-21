# 任务总表

任务状态使用：`planned`（计划中）、`active`（进行中，**全仓唯一**=主线）、`wip`（**在动但非主线**，M63-④）、
`blocked`（受阻）、`done`（已完成）。

## 当前任务

- [x] **`ppx update` 会覆盖 `ppx_py` 的 180s 端口等待补丁**（`done`，2026-12-10，现场故障）——
  现象：`apps/editor` 下 `ppx dev` **每天首次**报 `[失败] 等待前端开发服务端口 5173 超时`。
  实测同一命令冷启动 29.5s（vite 自报 `ready in 26261 ms`）、热启动 1.5s；删
  `gui/node_modules/.vite` 后仍 236ms ⇒ 慢在**冷文件 I/O**（项目盘 D: 是 5400rpm HDD，
  pnpm store 同在 D:，Defender 实时防护为关），不是依赖预构建。上游 6.0.1 把兜底写死
  30s（`ppx_py/commands/dev.py::_wait_for_port`），现场冷启动正压在门槛上。
  处置：就地改 180s（子进程提前退出仍即时失败）；`apps/editor/tools/run_probe.py::wait_vite`
  同步 60→240s（否则它会先于 ppx 放弃并 `finally` 杀掉冷启动中的 ppx）。
  **已补**：`apps/editor/tools/ensure_ppx_port_wait.py` 随仓存放，`uv run python
  apps/editor/tools/ensure_ppx_port_wait.py` 幂等重补（AST 读真实默认值、只认 30/180、
  `--check` 只读、保持 LF、不碰函数体的 0.2s 轮询），`ppx update` 后重跑一次即可；
  `--file` 可指定别的安装位置。4 项契约测试绿，3 刀负向（30→180 / 幂等 / 45 拒绝且不写盘）
  精确红绿对号。向 pangao1990/PPX 提 issue 属外部动作，仍未做（也不需要了）。

- [ ] **任意类型参数缺「类型化字面量」控件**（`planned`，2026-12-09，M131 实测回填）——
  `list.create.items` / `list.append.elem` / `dict.set.value` / `data.setVar.value` 这类
  `type: [string, number, boolean, object, array]` 的字段，用户在格子里手打 `[1,2]` 或
  `{"a":1}` 得到的是**字符串**（沿用 `data.setVar.value` 的「字面量按文本」口径），不是对象。
  能绕：先存变量再引用变量，或切 Py。跟影刀「填什么是什么」有差距。
  出路：编辑器给这类字段加**类型分档**（文本/数字/布尔/对象/数组），对象/数组档吃 JSON 文本并
  `json.loads`；同时保证对象档下 `{{清单}}` 不再被当「非法 JSON」拒（`x-editor: value` 已解决
  另一半，见 M131 S0 结论）。要动保存链 `save_node_params` 与 `param_form` 的档位判断，需单独设计 + 判据。

- [x] **引用形态：`steps.<id>.outputs.*` 已全清零，`inputs.*` / `loop.*` 无法简写**（`done`，2026-12-07）——
  实测全仓 43 个流程 JSON 共 184 处 `${}`，只有 `steps.<id>.outputs.<键>` 这一类**能**收敛：
  它是「节点 id + 输出键」的自动路径，长度与用户无关。维护者拍板「全部起别名，统一成短名」，
  于是 40 处 → **0**：xhs 三份 AST 9 个输出（`searchProbe`/`aiPanelProbe`/`postList`/
  `riskPageText`/`listScrollY`/`pageScrollY`/`postJson`/`commentsJson`/`itemsJson`）、
  baidu 两个示例 4 个输出（`titles`/`limitedTitles` × 2 份）、以及此前的 `webpage`。
  **另两类在语法上省不掉**：`inputs.<名>`（`resolver._lookup` 的 `parts[0]` 必须命中
  `scopes` 顶层键，`${keyword}` 报 `Unsupported reference root`）、`loop.<名>`（编译器
  只有 `root == "loop"` 分支才去 `loop_vars` 里找下一段）。现状 184 = 裸名 145 + `inputs.*` 27
  + `loop.*` 12。
  ★ 起别名的收益跟**引用次数**成正比：`sessionId` 一处 33 次引用，起名后省 32 段路径；
  而这批多为单次引用，起名等于「多一个名字要维护、只少写一次」——维护者仍选统一，代价是
  参数面板变量下拉多了 11 个名字，且**改引用写法要同步一串测试**（工作台契约 6 处、
  `test_xhs_native_commands`/`test_xhs_risk_probe`/`test_xhs_scroll_commands` 各 1 处、
  负向脚本 `.harness/spike/negative_xhs_workflow.py` 的 2 个锚点）。
  验证：三份 xhs AST root 同 hash、五份流程全编译通过、负向「改坏别名」编译报错 ×2。

- [ ] **编译期不校验 `steps.<id>.outputs.<键>` 是否存在**（`planned`，2026-12-07）——
  `check_reference` 对 `steps` 只判「节点 id 存在、且不是前向引用」（`compiler.py` 里
  `len(parts) < 2 or parts[0] not in step_ids`），**第三段输出键名从不校验**。
  删掉 `waitLoad` / `stopLoading` 的 `url`、`waitFor` 的 `matchedCount` 之后，老流程里
  手写的 `${steps.waitHome.outputs.url}` 仍能编译通过，运行期才 `Unknown reference`。
  收口要让 manifest 的 `x-outputs` 键集参与编译，并先定口径：以 `x-outputs`（输出面，
  进 GUI）还是 `output_schema`（运行期校验面）为准——两者现在允许不等（撤 `sessionId`
  别名入口时就是「schema 有、x-outputs 无」）；`${别名.字段}` 的子路径另算一层。

- [ ] **参数面板变量入口：真机复验 + x-fx 声明继铺**（`planned`，2026-12-07）——
  已收敛（对标影刀「一个字段只有一个变量入口」）：`x-fx` / `x-python` 声明从 29 个字段
  铺到 **155 个**（browser 全部 sessionId / selector / 文本 / 路径类，desktop 全部
  sessionId / title / className / text / value，data 路径 / 模板 / 文本），随后
  `buildVarPick` 在字段声明了 fx / Py 时直接返回 `null` ⇒ 一个参数只会出现**一个**
  变量入口：能混排的走右上角 fx（插到光标），不能的走整格下拉（`${ref}`）。
  刻意**不开** fx 的 37 处：`data.setVar.varName`（变量写入目标）、`*.elementId`
  （元素引用槽位，ADR-002 ref-only）、`browser.executeScript.script`（JS 里 `arr[0]`
  与 `[ref]` 语法冲突）、`classNameRe` / `titlePattern`（正则字符类冲突）、
  6×`data.table.*.table`（固定 default）、`imageBase64` / `imageTemplate`（长串混排无意义）、
  `board.*`（已有 enum-source 下拉）、`data.writeJson.data`（JSON 内容）。
  待做：① 真机（PPX 壳 WebView）看整格下拉宽度与 Windows 原生 `<select>` 弹层在暗色
  主题下的表现；② ~~影刀的「网页对象」是下拉选择，我方只能在 fx 菜单里点变量名~~
  **已做（同日）**：见下方「网页对象下拉」条目；③ 枚举参数仍无变量入口（影刀有）。

- [ ] **网页对象下拉：真机复验 + 桌面侧对齐**（`planned`，2026-12-07）——
  已落地（对标影刀「选择一个之前通过【打开网页】或【获取已打开的网页对象】指令创建的
  网页对象」）：`sessionId` 从「文本框 + fx」改成动态枚举源 `x-enum-source: webpages`，
  选项由 `rpa.listWebpages` 现算（后端取 `compiler.visible_scope.webpages`，只收
  `browser.*` 且 `x-outputs.sessionId.primary` 且被起了别名的），空选项保留「当前网页」
  （运行期缺省兜底），已填但不在清单里的值补一条「当前值，不在清单内」防止静默抹掉。
  **36 个 browser manifest** 同步撤掉 `x-fx`（一个字段一个入口），**32 个 desktop 不动**
  （`desktop.attachWindow` 的 `sessionId` 是窗口实例，不是网页对象）。
  判据：`tests/contract/test_webpage_scope.py` 六条（子集关系 / 只收三类反例 / 时序 /
  未起名不列 / 两条 manifest 声明）+ `check_param_form_ui.mjs` 四条渲染用例；
  7 注入负向验证全部精确红并 md5 还原。
  待做：① 真机（PPX 壳）看下拉在窄浮层里的实际宽度与原生弹层观感；② 桌面窗口实例
  要不要做对称的 `windows` 源（本次刻意不做：混进来会让浏览器命令选到窗口句柄）；
  ③ 编译期仍不校验「这个引用是不是网页对象」（`${inputs.keyword}` 填进 `sessionId`
  编译通过、运行期才报 `SESSION_NOT_FOUND`）——类型约束是下一步。

- [ ] **参数框胶囊：真机复验 + 两处刻意不做**（`planned`，2026-12-07）——
  已落地：单行字符串字段的输入控件换成 contenteditable，`${…}` 渲染成
  `contenteditable="false"` 的 `span.varChip`；`control.value` 上挂了 getter/setter
  做序列化，所以 `currentValues` / `syncSlot` / `applyVarPick` / `buildVarPick`
  整条链路零改动。只在**外部设值**时重渲染（切模式 / 下拉落值 / fx 插入），打字期间
  不碰 DOM（否则中文输入法会在 composition 中途被拆掉），手写的 `${}` 靠 `blur` 归一化。
  刻意不做两处：① **fx 的 `[x]` 仍是字面文本**——`[title]` / `arr[0]` 与 CSS 属性
  选择器语法撞车，按已知变量名去猜会误伤选择器（M57 的既定取舍）；② **多行字段**仍是
  textarea——回车在 contenteditable 里会派生成 `<div>` 或 `<br>` 两种形状，序列化是另一套问题。
  **待真机验（判据覆盖不到）**：a) 光标在胶囊**中间**点击落点、b) 退格能否整体删掉胶囊、
  c) 胶囊落在末尾时光标有没有地方落（代码里插了一个空文本节点兜底，行为要实测）、
  d) 中文输入法在胶囊前打字是否正常、e) 暗色主题下 `--sunken` 底 + `--tag-var` 字的对比度、
  f) 340px 侧栏里长变量名（如 `limitedTitles`）是否把格子撑破。
  ★ 判据盲区：`check_param_form_ui.mjs` 的替身没有 Range/Selection，光标类断言在胶囊上
  验不了，所以那条 fx 插入判据刻意改用多行字段（`FIELD.multiline = true`），否则会验成
  「追加到末尾」的假通过。

- [ ] **网页对象输出收敛：真机复验 + 运行期回带清理**（`planned`，2026-12-07）——
  已按影刀口径收敛：只有 `browser.navigate` / `browser.attach` / `desktop.attachWindow`
  声明 `sessionId` 输出（标签「保存网页对象到 / 窗口实例」，`primary: true`），
  **13 条副作用类浏览器命令**（click/input/executeScript/hover/select/drag/upload/
  dataScraping/cookieRemove/getDetails/getResponses/start|stopMonitorNetwork）的
  `x-outputs.sessionId` 全部撤掉（其中 3 条因此整块 `x-outputs` 移除）⇒ 参数面板不再
  给同一 tab 起第二、第三个名字。判据 `tests/contract/test_browser_session_output.py`
  三条（总集 == 三个产出点 / 产出点是主输出且标签对 / 13 条点名不许回潮）。
  待做：① 真机看「输出变量」列只剩真正产出点后是否够用；② 运行期 `outputs["sessionId"]`
  仍会回带（内部链路与 `test_browser_l2_matrix` 等拿它串会话），若要彻底删需一并改
  那些测试，单独评估；③ 工作台两份流程仍各自带 `output_aliases`，未做「生成器统一产出」。

- [ ] **xhs-modal-lazy 流程收敛：剩余脚本替换 + 真机复验**（`wip`，2026-12-07）——
  已做：① 风控探针落地——`openPost` 后 `browser.getText` 读 body → `if contains`
  「该笔记无法查看」→ `data.log`(error) + `return`，不再干等 `waitPost` 超时；
  ② `openPost` 去掉 `setAttribute('target','_self')`，改捕获阶段 `preventDefault`
  拦默认导航、让页面自己的点击处理器开弹层；③ 滚动位置记忆/恢复从两段脚本换成
  `browser.getScrollPosition` / `browser.scroll`。★ 同一 AST 有**三份**：`workflows/xhs-modal-lazy/workflow.json`、
  `apps/xhs-workbench/workflows/xhs-modal-lazy.json`、`apps/xhs-workbench/workflows/xhs_product_search.json`，
  三份 root 必须逐字节相等（工作台契约钉死），改一处就要同步三处。
  本轮续做（2026-12-07 第二批）：④ `clickFilter`/`clickLatest`/`clickOneDay` 三个
  逐字相同的文本点击脚本 → `browser.click` + `xpath:` 文本匹配（扩展 domOp 已支持）；
  ⑤ `rememberScroll` → `browser.getScrollPosition`，`probeBatch` 改从 args 取上一轮
  滚动位置（不再读 sessionStorage）；⑥ 能力层新增 `browser.queryAll.attributeName`
  （批量取 href）与 `browser.pressKey`（合成键盘事件）。脚本数 20 → 15。
  ★ `attributeName` 的 **manifest 声明当日补齐**：当时只做了执行器 `_phase_d_method_args`、
  扩展 `page.call` 与 i18n 标签，三份 `queryAll.json` 都漏了字段 ⇒ `additionalProperties: false`
  下参数传不进去，`test_query_all_attribute` 第 1 条一直是红的（判据抓到了真缺口，不是误报）。
  剩四件事：a) **真机复验**——弹层是否真开、风控探针是否真命中、滚动恢复是否与原
  `scrollTo` 一致、xpath 文本点击是否真命中（合成事件与页面脚本 `el.click()` 不等价）；
  b) 仍有 15 个 `browser.executeScript`：`grabPost`/`grabComments`/`listPosts`/
  `probeBatch`/`openPost` 的 selector fallback 链是业务知识，做成通用指令等于把脚本
  搬进 manifest，暂留；评论容器滚动、AI 面板关闭要先抓稳定 selector 再换；
  c) `browser.pressKey` **尚未接进流程**——`closePost` 仍用脚本做「优先点关闭按钮、
  否则 Esc」，接指令需用 try/catch 保住兜底语义并真机复验（纯函数层绿 ≠ 接线层绿）；
  d) **sessionStorage 三段（initCollect/appendPost/grabItems）本轮不动**：工作台
  `src/runs.py::_item_count`、`src/snapshots.py::from_outcome`、`scripts/verify_live.py`
  及 4 处测试都钉死 `grabItems.outputs.result` 是 JSON 字符串数组；改成 workflow 变量
  会改输出形态、牵动落库/计数/验证整条消费链，与「少用脚本」收益不匹配，须独立里程碑。
  e) `fallbackNav` **不能用 `browser.navigate(goto)` 替换**：goto 语义是新标签页，
  后续节点全绑 `openHome` 的 sessionId，换掉就断链；保持脚本，除非以后给 navigate
  补「在已有会话内导航」参数。f) 风控命中只记 error 日志、run 仍 `succeeded`——
  要报 `failed` 需新增「主动失败」能力，待拍板。

- [ ] **管理后台页 console（M118）**（`wip`，2026-11-30，S1 已落地）——维护者指出信息板与流程多对多、
  不该挂 dock tab，要求独立管理后台（流程列表 / 定时任务 / 信息板）。**这是 ADR 0017 在 PPX
  端的重建**（M27 的 Qt 版 `gui/home.py` 随 Qt 退役删除，决策未作废），新增 ADR 0024。
  已拍板：默认开后台页、定时任务用应用内调度器（关窗即停，PPX 无托盘）。
  关键约束：PPX 单窗口且 dev/打包入口都只认 `index.html` ⇒ 默认页要换成后台，只能把
  后台命名为 `index.html`、原编辑器平移到 `editor.html`，5 个前端判据脚本同步改指。
  S1 骨架 + 信息板搬家（board_store 与 4 个 RPC 零改动）；S2 流程列表（复用 `WorkflowDirStore`）
  + 运行历史（复用 `run_history`）；S3 定时任务（`WORKSPACE/schedules/<id>.json`，
  走同一 `start_run` 入口，到期有任务在跑记 `skipped`，并给 M112 浮窗接上 `--float` 真实调用方）。
  **S1/S2 已交付**：后台骨架 + 信息板搬入独立模块（board_panel 17 条 + console_shell 7 条，
  负向 9 处注入全命中）；另抓到 xhs 的 `_serve_ppx` 会把后台页当编辑器嵌（已修+身份断言）。
  S2 流程列表 + 运行历史已落地（复用 flowstore/run_history，删除带连带范围预览），
  并把 `check_rpc_wire_contract` 从「只扫 main.js」扩到 console/boards 全部前端源
  （否则新页面的 RPC 参数键没人验）。剩 S3（定时任务）。细则 `M118-workbench-console.md`。

- [ ] **流程改名后运行历史归属不跟随**（`planned`，M118 规划时登记）——`run_history.purge_runs`
  按 `workflowId` 匹配，流程 rename 后旧 run 目录里的 workflowId 不变 ⇒ 改名后的流程
  看不到改名前的历史，删除时也清不掉。M27 Qt 版就存在，当时未修。M118 不重写历史数据
  （开发期硬切约定不管这条，因为 run 目录是用户数据），单独立项评估。

- [x] **流程 JSON 写错键名 `expr_modes` 会被静默忽略**（`done`，2026-11-30 发现并修）——
  pydantic 的 JSON 快路径把「恰好等于 Python 字段名、但别名不同」的键（`with_` / `expr_modes` /
  `element_refs` / `otherwise`）当已知键跳过，`extra="forbid"` 也不判 ⇒ `rpa-core run` exit=0、
  参数等于没填，表现成「fx 不生效」。修法不是加「未知键黑名单」（会连带拒绝编辑器扩展键），
  而是让 `cli._load_workflow`（`run`/`validate`/`compile` 共用）改走 `json.loads` + dict 校验，
  与编辑器 `api.py` 同一条路；`_validation_summary` 再用 `ALIASED_FIELD_NAMES` 补一句「该写的别名」。
  判据 `tests/unit/test_workflow_alias_keys.py`（9 条，含真 CLI 子进程 exit=2 + 结构化错误），
  负向 2 处注入命中并 md5 还原。文档：`docs/api-usage.md` 的加载示例改成同一条路；
  手写键名的正式说明在 plugin-only 的 `references/workflow-format.md`（那目录归它）。

- [x] **`gen_capability_reference.py` 目录搬迁后必崩，且会把邻座改动卷进产物**（`done`，2026-11-30 修）——
  写完文件后 `path.relative_to(CONNECTOR)` 抛 `ValueError`（产物在 `workbuddy-suite/skills/...`），
  退出码 1 而文件其实写成了。改成 `_display()`（相对 `REPO`，仓库外退化成绝对路径）；
  `--check` 报不一致时用 `_dirty_manifests()` 列出 `commands/` 下未提交的 manifest。
  **这个文件是 plugin-only 独占域**，所以修复提交在那条分支（`acb5a14`，与
  `workflow-format.md` 的「键名用别名」一节、2 条契约判据同一笔），本分支不留。

- [ ] **`assembly.md` 的「变量名文法」更新要回落到 plugin-only**（`planned`，2026-12-07 分支闸抓到）——
  `9aeeac8` 把 `workbuddy-suite/skills/workflow-studio/references/assembly.md` 里
  「`inputs` 名字必须匹配 `[A-Za-z_]\w*`」改成「Unicode 标识符 `[^\W\d]\w*`（中文合法）」，
  内容与 `model/expr_tags.IDENTIFIER` 的实现一致、是**正确**的更新，但落在 xhs-workbench ⇒ 越界。
  已按内容还原到 split_point（`5e0cbf0`，分支闸转绿），**代价是文档暂时退回了旧文法**。
  正解：在 plugin-only 分支重做这一行，别在本分支再提交。

- [ ] **`commands-reference.md` 的 xhs 侧改动还没回落到 plugin-only**（`planned`，2026-11-30 分支闸抓到）——
  上一笔 `268e4d2` 把 `workbuddy-suite/skills/workflow-studio/references/commands-reference.md`
  （data.log 的 `${}` 文案更正）提交在了 xhs-workbench，而 `workbuddy-suite/` 归 plugin-only ⇒ 越界。
  已按内容还原（分支闸转绿），正解是在 plugin-only 侧重新生成；但 `commands/data/log.json`
  的 `x-log` 声明与文案改动在本分支，属跨分支数据流 ⇒ 等同步/合并后再生成，别手改生成物。

- [ ] **信息展示架构 board（M117）S4/S5**（`planned`，2026-11-30）——维护者拍板：展示架构做成
  工作区级资产，与流程多对多（节点只存 board id），整表自由编辑，渲染用 Tabulator。
  S1 存储契约（`WORKSPACE/boards/<id>.json`，revision + 原子写 + 坏文件硬失败 + 未知列拒绝）、
  `board.append`、运行期 `workspaceDir` 注入；S2 底栏「信息板」只读面板（listBoards/readBoard/
  createBoard，Tabulator 6）；S3 整表编辑 + revision 乐观锁（BOARD_CONFLICT 不写盘、截断板只读）
  **均已落地**。剩：S4 动态 board 选项（`x-options-from`，让节点参数下拉列出当前工作区的板）+
  列配置界面（类型/宽度/图片列 + `boardAsset` 取 data URL）+ 图片存 `boards/assets/<id>/<hash>`；
  S5 资产 GC（删行/删板后的孤儿图片）。细则 `M117-info-board-s1.md`。

- [x] **指令卡片展示对标影刀（M116）**（`done`，2026-11-30）——依《影刀指令展示机制报告》按序收口三片：S1 `x-comment` 模板切 token（中文标签/枚举中文/长值留全文，旧命令回退）；S2 token 渲染成可点 button，经 `selectCard` 带 `focusField` 展开折叠分组并聚焦控件；S3 卡片断点按钮 → `startRun --breakpoints`，`runPaused` 点亮 paused 态。三套判据各 3 处负向注入命中并逐字节还原；`FULL GATE PASSED`（1358 passed）。细则 `M116-card-display-parity.md`。只铺 3 条高频模板；编译诊断无 nodeId，错误态未做。
- [x] **运行时悬浮窗（M112）**（`done`，2026-11-26）——维护者读过《影刀运行时悬浮窗报告》后
  澄清：**页面内执行算调试，下方日志已够，不要浮窗；离开页面 / 定时任务等方式调用流程时
  才展示浮窗**。据此定性为影刀「调试 vs 运行」二分，浮窗是外部触发运行的**只读进度窗**
  （维护者拍板无暂停/继续/停止按钮）。取证：编辑器退出会 terminate 它发起的 run
  （`api.py _purge_runs`），定时任务场景编辑器不开 ⇒ 浮窗必须挂 run 子进程；现有
  `capture_kit/float_window.py` 是 win32 原生置顶窗可复用底层原语，但 kit 边界只到捕获+编辑，
  另建独立窗。方案：`rpa-core run --float` 开关（默认关，GUI 调试不传），浮窗 tail 自己的
  `events.jsonl` 显示流程名 / 第 N 共 M 步 / 运行时长，try/finally 收窗。**明确不做**：页面内
  浮窗、暂停停止按钮、独立托盘进程、跨进程孤儿发现、WebView 第二窗、改运行生命周期。
  拆三片：S1 状态计算纯函数 + 开关；S2 win32 置顶窗；S3 接线与生命周期。本轮只立范围，
  未实现。细则 `M112-runtime-float.md`。

- [ ] **运行时浮窗缺「正式运行」入口**（`planned`，2026-11-26 实测发现）——
  M112 四片已 done、真机目测也过了（窗起来/刷新/收尾倒计时/收窗全对），但**产品路径上
  浮窗永远不会出现**：`--float` 全仓零真实调用方（`api.py:2719` 的 argv 不带它，
  `main.js:3691` 只有 `rpa.startRun` 一个入口，没有定时任务/后台运行/发布）。
  维护者已定：**入口先不做，等未来做「调用已配置好的流程」时再加参数化开关**
  （届时决定是否展示浮窗）。到那时需要：调用配置的 UI + 传 `--float` + 契约判据。
  备注：同轮已落地「最短展示时长」（run 结束挂 5 秒倒计时），短流程不再一闪而过。
  细则见 `M112-runtime-float.md` 的 S4 记录。

- [ ] **步骤事件的 outputs 原样回显会绕过 inputs 摘要脱敏**（`planned`，2026-11-26 发现）——
  S1 落地时发现：命令把长输入回显进 `stepCompleted.payload.outputs` 时，原文仍落进
  `events.jsonl`，inputs 侧的脱敏等于被绕过。S1 只承诺 inputs 摘要，判据已收回到
  `stepStarted` 的完整 payload（**不放松成假绿灯**）。outputs 是否也要摘要/脱敏需另立切片，
  且必须评估对 UI「输出值」展示与既有 `test_runtime` 断言的影响。

- [x] **日志机制复刻（M111）**（`done`，2026-11-26）——维护者读过《影刀日志机制报告》后
  要求拆解复刻方案。结论：**不照报告从零搭**——步骤轨迹我方已有 `events.jsonl`
  （JSONL + `node_id`，比影刀二进制 tasklog 更强且 GUI 已增量消费），真正缺的是
  stdout/stderr 落盘、统一主日志、进程生命周期与崩溃钩子。S1-S4（`inputs` 摘要与 `durationMs`、
  `run.log` 落盘、`logging_config` 统一主日志、`crash_guard`/`stuck_check`）均已落地并过全门禁。
  **明确不做**：二进制 tasklog、按日分片 run 日志、WER、云端遥测（AGENTS 规则 10）。
  细则 `M111-logging-replication.md`。

- [x] **元素引用就地化（M110）**（`done`，2026-11-26）——维护者看 M109 浮层截图反馈「选择元素的地方是个窄条、选择元素和绑定元素重复」。取证：窄条是 CSS 类名撞车（参数下拉和元素库 checkbox 都叫 `elemPick`，全局 15×15 把下拉压成窄条）；重复的是**展示**不是功能，同一份 `nodeRefs` 出现在顶部面板/字段说明/换绑下拉三处。按「字段内就地」拍板：顶部面板退役，字段内一行 `元素名 + 更换 + 解除`，换绑下拉默认收起；找不到字段的旧引用留底部兜底区（防引用隐身、元素删不掉）。连带修 `refsDirty()`——换绑原本不算脏，保存按钮永远灰。判据 14→18 / 44→45 + 元素库重写；负向 11 组全命中 + md5 还原；FULL GATE PASSED。遗留：实机窗口仍起不来，待真机看 460px 浮层里按钮是否挤、下拉是否被裁。细则 `M110-element-ref-inline.md`。

- [x] **节点详情拆成非模态浮层（M109）**（`done`，2026-11-25）——维护者「作为弹窗来填写会好一点」。右栏 340px 扣掉标签列后控件只剩 ~180px；改成可拖浮层后画布吃宽、ID 零改（`el.form` 仍是唯一渲染容器）。点卡片即开、切换节点只换标题不挪位、clamp 在视口内、保存成功关窗 / 失败留窗、删节点连带关窗。UI 判据 7→14（含结构层 2 条），负向 9 注入各只红一条 + md5 还原；FULL GATE PASSED。遗留：位置不持久化、窄窗会盖住大半画布、**实机窗口起不来**（ppx 写 AppData 被拒）。细则 `M109-node-detail-float.md`。

- [x] **参数机制接线（M108，B+C 档 + 改名联动）**（`done`，2026-11-25）——维护者拍板「B 和 C 一起做，改名联动也补上」。四层全接线：标签走 `i18n.field_label`、fx/Py 双缓冲（标签删光自动撤 fx）、变量菜单接 `visible_scope`、参数与输出变量**同一次写盘**。改名联动覆盖全部引用站点（`${}` / fx `[]` / py 标识符 / 条件 / items / return），py 语法错只报不改。`x-param-groups` 1→11、`x-depends` 1→7 并落地置灰（置灰不隐藏：隐藏会让全量提交缺 `INCOMPLETE_SUBMIT`）。负向 8 注入 + 每条钉一条期望绿、md5 还原；FULL GATE PASSED（1226 passed）。细则 `M108-param-wiring.md`。遗留：47 条命令未分组、`x-depends` 仍只支持等值、`x-widget` 未落地。

- [x] **捕获框界面 A 档改造（M107）**（`done`，2026-11-25）——维护者反馈「原生快但界面土」，给 A/B/C 三档后选 A。窗口按实际层数收缩（4 层 552→360）、截图区折叠到校验拿到图才展开、属性值框统一列、STATIC 去灰底、结果条 `●  找到 N 个` 染色、按钮聚拢右下、层级行挂全文 tooltip。不动模型/消息流/校验逻辑。B 自绘皮肤与 C 换栈明确不做。负向 2/2+元验证、md5 还原；FULL GATE PASSED（1189 passed）。细则 `M107-capture-dialog-skin.md`。

- [x] **影刀筛选器对标收口（M106 / ADR 0023 §5）**（`done`，2026-11-25）——按 B 档落地：属性名降级、`index-of-type` 候选、`svg` 特化进 `content.js` 纯函数层；勾选态经 `selector_tree.preferred_candidates` 在 `element_editing.apply_selector` 回喂候选顺序（原生/Web 同内核，UI 门禁 44/44 成对）；运行期 `matchedCount>1` 走候选唯一化，救援失败写 `resolved:false` 不静默当唯一，不改 `page.call` 签名。EXT_BUILD 三方 `0.11.0`（须重载扩展）。负向 5 注入 + 1 元验证全命中、md5 还原；FULL GATE PASSED（1187 passed）。细则 `M106-selector-optimizer-followup.md`。

- [x] **网页元素筛选器优化（M105 / ADR 0023）**（`done`，2026-11-25）——按维护者「全量复刻」拍板：生成侧补齐影刀的属性过滤/优先级、逐属性贪心试到唯一、class 累加与状态类/哈希清洗、文本剥动态数字、URL 去 query、冗余层级剪枝、shadow 分段；主 CSS 改选「最能消歧 class」，不稳定 id 不主锚（`usedClasses` 与编辑器勾选同步）。运行期 `domOp.query` 按 `xpath:` / `shadow:` 前缀分派，**不改 page.call 签名**。新门禁 `check_selector_query_kinds.mjs` + 负向 5 注入/元验证全命中；FULL GATE PASSED（1183 passed）。★ 用户必须**重新加载扩展**（版本 0.9.7 → 0.10.0），Load unpacked 是快照。

- [x] **分支治理同步：`apps/editor` 迁移要在另两条分支重做一遍**（`done`，2026-11-25）——
  ADR 0021 把编辑器从 `.harness/demo/ppx_probe/app` 迁到 `apps/editor`，同时把
  `branch-scope.json` 改成「编辑器整棵共享 + `ppx-only` 独占收窄为 `apps/editor/build/`」。
  该文件在 `must_match_across_branches` 里 ⇒ `ppx-only` / `plugin-only` 必须同步到逐字节一致，
  而它们的树还是老结构（`apps/editor` 不存在，`shared_runtime` 的目录前缀存在性检查会红）。
  **在同步完成前，本分支的门禁只证明「不是本分支改坏的」。** 主分支 `main` 同理（它不在
  `branches` 里、走 `inactive` 分支只跑契约校验，但一旦合回去就得跟上）。
  ★ 同步时**必须另外跑一次 `grep -rn "demo/ppx_probe"`**：住址判据只查目录，查不出文档与
  代码字符串里的旧地址（本分支就漏了 11 个文件，其中 `main.js` 的 `DEMO_FLOW` 与
  `_layout/probe.html` 的默认 `?flow=` 是可执行路径）。详见 ADR 0021 §3「门禁盲区」。
  ★ 这里的 `grep` 要用 `git grep`（含隐藏目录）—— 实际还有第 13 处 `.github/workflows/
  editor-release.yml`，第一次用编辑器 Grep 工具搜时被隐藏目录规则跳过了。
  **2026-11-25 收口**：`ppx-only`（`e560318`）与 `plugin-only`（`eea4c95`/`11ac347`）已各自完成
  迁移并 `FULL GATE PASSED`，三分支 `branch-scope.json` blob 一致（`ed220b5b`）。
  另分支**保留本分支编辑器版本**（能力层函数名与 xhs 不同，整棵覆盖会让 `api.py` import 失败），
  只做路径搬迁 + E501/闪测阈值修复；`workbuddy-suite/` 由 plugin-only 独占域自行修正。

- [x] **编辑器端转正**（`done`，2026-11-24）——维护者「ppx 这个端可以转正了」。编辑器物理迁到
  `apps/editor`（`ppx.toml` + `api/` + `gui/` + `ppx/` + `tools/run_probe.py`），探针归
  `.harness/spike/ppx/`；`api.py` 首次进 ruff（修 14 条：12 E501 / 1 I001 / 1 B018，仅 I001
  豁免）；`check_host_boundary.py` 改判「i18n 冻结 + 编辑器隔离 + 编辑器住址」，新增住址判据
  负向 4/4（含元验证）；收尾补扫掉 12 个文件的旧路径引用（门禁查不出，见上一条 ★）。细则见
  `adr/0021-editor-graduation.md`。**欠**：托盘（`ppx_py` 无原生
  支持，需 `Shell_NotifyIcon`）、Inno 安装包、`gui.i18n` 位置债、`gui/_layout/mock.json` 待重生。

- [x] **PPX i18n 副本落后主源一条命令名**（`done`）——已将 `src/rpa_core/gui/i18n.js`
  全量同步至本机 `apps/editor/api/resources/i18n.js`（补齐 `desktop.imageLocate` 与 M108 字段标签）。

- [x] **M87 无障碍唤醒要能反复唤醒**（`done`，2026-11-17）——用户报「有几秒钟可以捕获微信
  控件，之后又失效，只能捕获外框」。trace 里 18:20 那次 `reason=activated before=0` 证明
  **微信自己把 gate 关回去了**，而 M86 的 `_WAKE_ATTEMPTED` 是「每进程只写一次」⇒ 之后永久
  不重试。另两处：唤醒写在 `_hover_hit` 的 `try` 里、`ElementFromPoint` 之后（休眠时它抛
  `E_ACCESSDENIED` ⇒ 跳进 `except` ⇒ 唤醒永远轮不到，形成死锁）；hover 只在 `moved` 时
  hit-test（鼠标一停，救活了也不重画）。改用节流重试（1s；按下捕获键 `force`）+ 唤醒前置
  到 hit-test 之前 + 与移动无关的保活块，救活后 `force_hit` 立刻重画。详见
  `.harness/tasks/M87-accessibility-keepalive.md`。

- [x] **M86 无障碍树唤醒（微信 4.x 的 QAccessible gate）**（`done`，2026-11-17）——复刻影刀
  捕获微信控件的通道。实测链路：微信 4.2.0.13（Qt 静态链接、无 `platforms` 目录）冷启动时
  UIA 主窗只有 1 个 `MMUIRenderSubWindowHW`、MSAA `accChild` 全 `E_INVALIDARG`、
  `QueryInterface(IAccessible2)` = `E_NOINTERFACE`；**树不是不存在，是 gate 关着**。
  影刀官方微信活动源码（`xbot_extensions/activity_weixin_v4/wechat.py`，明文）给出真相：
  真正的 UIA 类名是 `mmui::MainWindow`，热写 `Weixin.dll` 里 `QAccessible` 的 active byte
  再发 `WM_GETOBJECT` 即可，**无需重启**。本机 gate = `0xB50ABC8`（磁盘 1 / 内存 0），
  写 1 后主窗 `Descendants` **1 → 118**，出现 `mmui::MainTabBar`(aid=`MainView.main_tabbar`)
  等节点。新增 `capture/accessibility.py`（PE 扫描 + 单字节读写 + 休眠判定 + 可还原）、
  agent `--wake-accessibility` 两处接入、session 默认下发。20 判据绿 / 负向两注入失败集
  精确相等 + md5 还原 / 真实 dll 回归 rva 不变 / 全量 992-0 / 门禁 PASS。见 `M86-accessibility-gate.md`。
- [x] **M84 图像红框与模板同源 + 让位按进程名**（`done`，2026-11-17）——真机两问：
  「微信没有更细的粒度」与「WorkBuddy 连窗口都认不出」。真因都不在捕获算法：图像模式真正截的
  是光标周围 32×32，而红框画的是**语义元素矩形**（自绘控件没有控件树 ⇒ 退化到整窗）；
  让位判据只看 `Chrome_RenderWidgetHostHWND` 类名，Electron 客户端的渲染子窗同名 ⇒
  整片被当成网页内容区、高亮与手势被忽略。修法：`image_proposal.clip_template_rect()` 作唯一
  几何权威（红框与 `sourceRect` 同源）、`foreground_window.is_browser_content()` 按类名+进程名
  判定（agent 与 click hook 共用）、图像模式只画模板框且不查 UIA、图像主定位的 `metadata.rect`
  改为模板框、PPX 文案显示「图像 32×32 @ (x,y)」。13 测绿 / 负向 5-5 / 全量 969-0 / 门禁 PASS。
- [x] **M83 桌面捕获子进程起不来**（`done`，2026-11-17）——维护者报「捕获元素和按图捕获都只在
  网页框选，微信、桌面都没有框选，也无法捕获」。真因：PPX 后端用 `sys.path.insert` 挂 `src/`，
  而 `sys.path` 不出进程 ⇒ 桌面腿 `python -m rpa_core.capture.desktop_agent` 子进程
  `ModuleNotFoundError` 秒退；扩展腿（浏览器插件）不经过 Python 子进程，所以只有网页能用。
  次生问题：桌面腿出局而扩展腿还活着时 `_exhausted` 不成立，浮窗照样写「桌面：就绪」，
  用户按 F9 干等到超时也看不到原因。新增 `rpa_core/procenv.py`（`child_env()` 唯一权威，
  四处 `-m rpa_core.*` spawn 统一接线），`HybridCaptureSession.desktop_failure` +
  `desktop_status()` 报真实原因。判据 8 测绿、负向 4/4 集合相等 + md5 还原、全量 962 / 0 failed。
  见 `M83-child-env.md`。
  **欠**：① 本机鼠标注入被拦（`SetCursorPos` 返回 0 不移动），「F9 真捕一次」只能人工验；
  ② `_BROWSER_CONTENT_CLASSES` 只登记 `Chrome_RenderWidgetHostHWND`，新内核类名变化时
  hybrid 让位会失效（网页区被桌面腿抢）；③ 桌面腿仍无启动期健康探针，只是不再静默。

- [x] **M82 图像元素执行面**（`done`，2026-11-17）——维护者问「没集成到当前的捕获功能中吗」，
  查接线后确认两个洞：① 捕获/落盘/校验都接了图像，但 `CaptureController` 没有 `image` 参数、
  `build_hybrid_session(image=)` 全仓无一处传 `True`（死参数），宿主 UI 也没有开关；
  ② 更硬的是执行侧——`desktop.findElement` 只走 `DesktopLocator.model_validate`（backend 限
  uia/win32、`driver` 被 `extra=forbid` 判非法），图像元素「捕得到、存得下、校验得过却点不动」。
  本轮补 ②：新增 `executors/image_target.py`（定位复用 `ImageElementVerifier`、落点复用
  `random_point_in_rect`、辅助键复用 `modifier_key_sequences`，零匹配实现），uia/win32 两后端同一份
  分派（win32 先于窗口解析，句柄失效不再先炸 `InvalidWindowHandle`）。判据 23 测绿、负向 5/5 集合相等
  + md5 还原、全量 954 / 0 failed。见 `M82-image-element-execution.md`。
  **欠**：① 的宿主侧未接（PPX 编辑窗口不在本仓，Qt 面板在 `main`）；`desktop.input` 对图像元素
  （先点后打字）未做，当前给显式 `INVALID_INPUT`。
- [x] **M81 微信自绘真机复验**（`done`，2026-11-17）——M79 的微信项原本是 SKIP，真因是探针只认
  `WeChatMainWndForPC`/标题「微信」，而微信 4.x 是 Qt 窗口（`Qt51514QWindowIcon`）、可执行文件叫
  `Weixin.exe`，于是开着的主窗口被判成「不存在」。改为按进程路径识别后真机全绿：**12 pass / 0 fail / 0 skip**。
  关键证据是 Qt 窗口 UIA `descendants` 的 `controlType` 为空、无任何交互控件 ⇒ 语义定位在微信上不可能成立；
  显式图像捕获 → V2 proposal → 命中 `(904,138,32,32)` → `usedScale=1.0`；1.25 倍模板重采样到 `usedScale=0.8`
  矩形不变；对照组（不重采样）`count=0`。顺带修掉 M79 探针同一处识别 bug。见 `M81-wechat-real-verification.md`。
  **欠**：本机系统 DPI 只有 96，跨 DPI 是「真机像素 + 模拟 captureScale」；真 125%/150% 环境未验；
  聊天区内部控件（气泡/输入框）模板精度未覆盖。

- [x] **M80 模板 V2 + DPI 自适应重采样**（`done`，2026-11-17）——图像模板此前只存 base64 与尺寸，
  不知道在什么 DPI/缩放下截的，匹配也只按原尺寸跑一次 ⇒ 100% 缩放捕获的微信图标到 125% 上直接失配。
  维护者拍板「DPI provenance + 多尺度」「旧模板不迁移、显式报错重捕获」。落地 `capture/dpi.py`（统一取数）、
  `grab_window` 回 `dpi`/`scale`、`image_proposal` 写 `templateSchema=2`/`templateHash`/`captureDpi`/`captureScale`/`sourceRect`、
  `image_locator` 单一重采样函数 + `usedScale`、V1 模板在静态与 `verify_element` 两条路径都显式拒绝。
  判据全绿、负向 5/5 精确红、FULL GATE PASSED ×2（909 passed）。见 `M80-template-v2-dpi.md`。
  **欠**：真机 125%/150% 缩放环境、多显示器 per-monitor 混合 DPI 未验。

- [x] **M79 捕获/校验真机复验**（`done`，2026-11-17）——M74~M78 首次占机跑出 `3 pass / 5 fail`，暴露三处替身看不见的接线缺陷：locator dict 未归一化成 `DesktopLocator`（全窗口 `find-failed`）、`metadata.windowHandle` 没交给默认桌面 verifier（遮挡时命中盖子窗口）、微信自绘区 UIA 拒绝访问阻断显式图像 proposal。三处修复 + 真机复跑 `8 pass / 0 fail / 1 skip`，负向 3/3。S1~S4 见 `M79-real-machine-verification.md`。
  **欠**：微信自绘区已由 M81 真机取证（12 pass / 0 skip：Qt 窗口空 UIA 树 + 图像命中 + 跨 DPI 重采样）；
  真 125% 缩放环境与聊天区内部控件仍未覆盖。

- [x] **M78 执行层前置 + 桌面校验可见反馈**（`done`，2026-11-17）——M74 只给了 hit 时置前、没有可见框；click/input 的元素 set_focus 不等于窗口前置。补 `capture/desktop_highlight.py`（瞬时置顶穿透红框，flash 才画）、`--shot` 桌面截图回执、uia/win32 两执行器 click/input/getText 动作前置。观感失败一律吞掉。判据 34 测绿、负向 6/6、FULL GATE PASSED。S1~S4 见 `M78-front-and-highlight.md`。
  **欠**：preview 长驻高亮未做；视觉/DPI/多窗口遮挡已由 M79 占机复验（8 pass / 1 skip）。

- [x] **M77 捕获期显式图像 proposal**（`done`，2026-11-17）——M75 只给运行期图像定位，捕获期仍只产 UIA 三属性候选，微信自绘控件进不了元素库。补 `capture/image_proposal.py` + CLI `--image` / PPX「按图捕获」按钮，显式开关端到端透传；proposal 标 `matchedCount=0/proposed=true`，不冒充实测、不静默降级（ADR 0003）。判据 17 测绿、UI 14/14、负向 8/8、FULL GATE PASSED。S1~S4 见 `M77-capture-time-image-proposal.md`。
  **欠**：DPI/遮挡已由 M79 占机复验通过；微信自绘区本机离屏且禁移动，模板精度仍未取证；模板版本与自适应重采样未做。

- [x] **M76 统一校验的用户入口**（`done`，2026-11-17）——M74 的 `verify_element` 此前只有测试调用，用户点不到。CLI `elements verify --live`（默认静态校验不变）+ PPX 原型 `rpa.verifyElement` 薄 RPC 与资产行「校验」按钮，两端都只调同一门面；Qt 源码冻结未动。判据 CLI 5 测绿、负向 7/7、UI 13/13、FULL GATE PASSED 两次。S1~S3 见 `M76-verification-user-entry.md`。
  **欠**：桌面侧可见高亮/截图回执、执行层操作前置仍未做；PPX 原型需占机点一次按钮确认（当前只到 RPC/静态判据）。

- [x] **M75 图像/OCR 定位后端**（`done`，2026-11-16）——承接 M74 欠账：自绘/微信控件
  UIA 语义全空 ⇒ `_locator_candidates` 候选为空。维护者拍板**路线 A + GUI 走 ppx 分支**。
  落地：`capture/image_locator.py`（复用 ocr_worker 模板匹配/检测，替身可测）、`image_guard.py`
  （ADR 0003 禁静默降级，显式 driver=image + usedLayer 证据）、`image_verification.py`（接 M74
  verify_element 门面）、`executors/desktop_image.py` + `commands/desktop_image/imageLocate.json`
  （executor/manifest/cases/参数·错误门禁/i18n 标签全同步）、文档补第 4 层。判据 77 测绿、
  负向 9 条精确红、FULL GATE PASSED。
  **欠**：GUI 侧接线（命令卡片/属性面板字段 + i18n.js 同步）需在 `ppx-only` 分支 cherry-pick
  并留证；真机图像定位精度（DPI/遮挡/微信自绘区）未占机复验，台账见正文第七节。
  S0~S5 见 `M75-image-ocr-locator-backend.md`。

- [x] **M74 统一元素校验编排**（`done`，2026-11-16）——看影刀逆向后定调：桌面/浏览器
  捕获无缝衔接、校验能在桌面所有窗口找到元素并前置、粒度到微信控件是目标效果，
  **不许拿「技术栈不同」当不做的理由**。本任务只做编排层：统一校验入口（按 kind 分派）+
  Z 序跨窗口搜索 + 命中窗口置前 + 桌面侧活体校验（现在只有 Web 一条 `ElementVerifier`，
  桌面无等价校验、执行 click/input 不自动前置）。S1~S5 见 `M74-unified-element-verification.md`。
  **欠（能力层，另立里程碑）**：微信/自绘/Qt 控件细粒度定位——影刀靠 `HLayFrontend.dll`
  （造 DOM 树）+ Java hook + CV/OCR；我们 `_locator_candidates` 只依赖
  controlType/automationId/name，自绘控件为空⇒候选空。需 image/OCR 定位后端或注入式控件树。
  另：操作前自动前置目标窗口（执行层，S4 后可单列）。

- [x] **M73 捕获确认框保存接线的双参数回归**（`done`，2026-11-13）——维护者实测
  「入库失败：start capture.<locals>.<lambda>() takes 1 positional argument but 2 were given」。
  根因：M69 把控制器回调升成 `(name, selector)`、宿主 `_commit_from_dialog` 也收 selector，
  唯独 `start_capture` 的接线 lambda 还停在单参数；旧判据只验「on_commit 这个 key 存在」
  是恒绿判据。落地见 `M73-save-hook-two-args.md`。
  **欠**：真机保存链路（点保存 → 落盘 → 列表刷新）未占机复验，当前验到真调 hook + 真文件写回。

- [ ] **M73 附带：层级编辑器的编辑态不复现**（`planned`，2026-11-13）——只读取证：
  `edit_dialog._try_save` 用 `selector_tree.compose(levels)` 只写 `selector.css`，
  不回写 `selector.path` 各层的 `inCss` / 属性值；下次打开详情框时
  `levels_from_path(path)` 拿旧 path 重建层级，用户改过的勾选与属性看不见。
  运行期定位读 css 所以**不影响执行**，只影响编辑态复现。要不要让编辑器成为
  path 的写入侧、或另存一份编辑态模型，属于既有设计取向改动，先给取舍再动手。

- [x] **M72 元素引用在网页端可见 / 可解除**（`done`，2026-11-13）——维护者实测
  「删除元素，提示第三步引用它，但第三步 selector 是空的」。取证：ref-only 下
  `elementRefs.selector` 是真值、`with.selector` 故意不存在，删除护栏没误报；
  缺的是界面。落地见 `M72-element-refs-visible.md`。
  **欠**：①真机链路（点删除 → 跳节点 → 解除 → 保存 → 再删）未占机复验，当前只有
  DOM shim 行为判据 + 服务端真文件写回 case；②只有「解除引用」，没有「改绑到
  另一条资产」的下拉入口，解除后参数要自己填或重捕获。

- [ ] **M70 七步流程的真机选择器校准**（`wip`，2026-11-13）——流程重写已交付
  （细则 `M70-xhs-seven-step-workflow.md`），但帖子详情的标题/正文/赞藏评、评论区
  容器、点点 AI 框关闭按钮、筛选弹层用的都是**通用候选 + 可见文本兜底**，未在真机
  验过。首次真机跑需逐个校准：优先用 M69 的元素编辑器抓一次真实元素，把选择器换成
  元素引用；校准后补一条真机 E2E 证据（默认门禁不占机）。**2026-12-04 M125 追加**：
  已改为「有界批次扫描 → 按规范化链接去重 → 弹层抓详情/媒体/评论 → 关弹层 → 滚屏」，
  新弹层根节点/关闭按钮/媒体容器也待同次真机校准。详见 `M125-xhs-modal-lazy-batch.md`。

- [ ] **M69 影刀式元素编辑器**（`wip`，2026-11-13）——维护者「这是我想要的元素编辑器」
  （影刀截图：层级树 + 每级属性 + XPath）。S1 已落地（层级+属性 css 编辑，
  `selector_tree.compose` 为重组唯一权威）。**欠**：S2 XPath（编辑器 toggle + 运行时
  `document.evaluate` 执行，契约成对落地，不许先上 toggle 留假开关）；S3 校验元素 /
  锚点 / 捕获相似元素（需重开轻量扩展会话）。细则 `M69-element-editor-tree.md`。

- [x] **M71 捕获 Esc 取消 + kit 边界重划**（`done`，2026-11-13）——维护者口径
  「kit 只管理捕获和编辑，其他逻辑放在网页端」：捕获期 Esc 改由全局键状态轮询
  （浮窗无焦点、桌面 agent 只在 hover 时 spawn 是原失效根因）；删除前引用检查与
  「删不掉」说明全部迁到网页端可关闭弹框，桌面浮窗不再被业务提示借用。
  服务端 `_element_references` 护栏保留。细则 `M71-kit-boundary-and-esc-cancel.md`。
  **欠**：真机全局按键注入未跑（会抢用户前台窗口，需占机时补），当前只验到
  「真窗口 + 真定时器 + 回调」与本机 `GetAsyncKeyState` 可读。

- [x] **M68 元素捕获收成「一个按钮 + 确认弹窗」**（`done`，2026-11-12）——
  起因：维护者「简化为单个按钮……捕获完成后弹出一个 GUI 用于编辑元素属性而非直接入库，
  资产名称支持中文输入，用户确认后才保存」。细则见 `M68-capture-single-button.md`。
  核心：面板只剩「捕获元素」、过程提示全走桌面浮窗 `show_notice`（面板零提示）、
  捕获先进会话暂存由用户确认才 `commitElement`、详情复用同一个弹窗改中文名、改名联动
  `elementRefs`。顺带修浮窗三个真机坑（同类多实例 WNDPROC、中文不折行、`DrawText` 的 rect
  语义写成 width/height 导致叠字），浮窗判据从「暗像素数」改成「行带结构」。

- [ ] **M66 元素拾取交互重设计**（`wip`，2026-11-06）——
  起因：维护者「一个好的 AI 产品，是怎么定义这两条线的交互逻辑的」。细则见
  `M66-element-pick-interaction.md`。核心：技术两条线（CLI / 会话、browser / desktop）
  收进编排层，用户只看见「补一下」一个入口；能力探测前置、状态说真话、
  落盘即绑定。P0 改 PPX 原型 + SKILL.md 第四节 + 新增判据；P1 登记键盘等价
  路径（需动 `src/rpa_core/cli.py`）与 5 个死参数。不占 active 位。

- [ ] **M65 宿主边界冻结 + PPX 实验基座**（`wip`，2026-10-28）——
  起因：维护者「Qt 的代码留着不动、也不改，这个写入项目要求」，同时继续推进 PPX 壳。细则见
  `M65-host-boundary-freeze.md`，决策见 ADR 0019。
  - **落地**：①`.harness/gui-freeze.json`（`src/rpa_core/gui/` 22 个 `.py` 的逐文件 sha256）+
    新增 `.harness/scripts/check_host_boundary.py` 进默认门禁——GUI 冻结（集合 + 逐哈希）、
    原型不得 import `PySide6` / gui UI 模块（豁免 `rpa_core.gui.i18n`）、能力层不得依赖 `ppx_py`；
    ②项目要求写进 `AGENTS.md`（产品方向 + 规则 14）与 `invariants.md`（#16）；
    ③PPX 原型已用真实能力层跑通三栏编辑器（89 条命令 / 8 个样例流程全编译通过）。
  - **判据教训**：白名单首版用精确相等，把 `from rpa_core.gui.i18n import ...` 判红——**判据自己
    被自己的合法用法打中**，改按模块前缀放行；删除场景只在临时树里造（探针成批 `unlink` 会撞
    删除守卫，守卫 fail-closed 会把真结论掩盖掉）。负向验证 14 条全中（含真仓库注入 + md5 还原复绿）。
  - **S4 覆盖层已实证**（`overlay_probe.py`，四轮读数见 ADR 0019 §2.4）：`transparent=True` 只透
    WebView 层，Form 仍是 `#F0F0F0` 灰板（98.09% 像素）⇒ 假透明；`TransparencyKey` 抠洋红后
    灰/洋红 **0.0%** ⇒ 真透明（截图看得到下层终端文字）；抠色区在 `WindowFromPoint` 直接落到下层
    窗口，连红框采样点也不命中自身 ⇒ **覆盖层收不到点击，交互控件须另开非穿透窗口**；穿透时页面
    `mousemove` **0 次**（不穿透 3 次）⇒ 只能轮询 `GetCursorPos`，实测红框 (0,0)→(412,252) 跟随可用。
  - **S5 保存闭环已实证**（`save_probe.py` 15 条 + 真实窗口端到端）：改 `timeoutMs` 20000→4500 →
    保存 → `1924→1923 B`、`sha 6ab2bcea1460`、27 ms、编译通过，磁盘 `diff` 只有那一行。
    ★ 决定性读数：`model_dump(by_alias=True)` 对 8 个样例流程 **0 个无损**（会灌进
    `elementRefs`/`retry_*`/`_exprModes` 等默认值）⇒ 保存改为「原始 dict 定点改键 + 模型复校 +
    Qt 同款编码」；★ 另一坑：未声明参数若按 string 兜底，`headless: true` 会被存成 `"true"`
    （保存成功、编译通过、运行期才炸）⇒ 未声明参数按既有值推断类型且改完类型必须一致。
    负向验证：关掉类型转换 ⇒ 探针 9 条变红，还原后 md5 一致复绿。
  - **启动器 `run_probe.py`（多屏感知，已更正一次）**：初版把「窗口 `top = -932`」当成
    「PPX 开在屏幕外」，于是按 `SPI_GETWORKAREA`（只认主屏）每秒把窗口拉回主屏 ——
    **实际是这台机器外接了屏，副屏在主屏上方（work `(0,-1080,1920,-40)`）**，PPX 居中到副屏
    算出 `y≈-929` 完全正确。结果是我的守窗**把用户拖到副屏的窗口抢回主屏**。
    改为 `EnumDisplayMonitors` + 合并可见面积 ≥35%（或标题栏可抓）才不动，全是屏外才救回
    交集最大那块屏；`--primary` 显式开关，默认不干预。实测：拖到副屏 6 秒纹丝不动；
    跑到 `(320,-3000)` 1~2 秒救回 `(320,131)` 且尺寸保真。
  - **未决**：S6 新增参数/节点未做（要移植 `param_form.py` 的 require/default/oneOf 语义）；
    打包分发 / 桌面集成（单实例·热键·托盘）未碰；轮询频率与 CPU 占用未测。
  - **S6a/S6b/S6c/S7 已落地**（细则见 `M65-host-boundary-freeze.md` §七·五 / §七·六 / §七·七）：
    参数面板补全（声明的全字段 + 未设置三态 + 分组）、结构化节点表单、插入/删除节点、
    **运行接线**（`rpa.startRun/runPoll/cancelRun` 三个 RPC + 界面「▶ 运行 / ■ 停止」+ 中栏底部
    日志抽屉 + 正在执行的卡片描边）。运行 = `subprocess` 起 `rpa-core run`（ADR 0011），
    进度读 `events.jsonl` 增量、结论读 `result.json`；**停止 / 启动失败 / 有结论**三种结束分开判。
    判据：`exec_probe.py` 30 条 + `ui_probe.py` 26 条（后者走 pywebview harness + `evaluate_js`
    点击，不再依赖 PostMessage），负向验证 2 注入全中。
  - **S7 遗留**：run 产物不清理（`_sandbox/runs/` 每次 +1）；事件流里的 `outputs` 未做体积保护；
    没有输入参数对话框（一律用 `workflow.json` 的默认 inputs）；暂停/单步/续跑（`control.json`
    通道）未接。

- [x] **M62 harness / 文档层梳理（AI 协作视角）**（`done`，2026-10-14）——
  起因：审计「harness 层与文档层从 AI 协作角度需要哪些梳理」。细则见
  `M62-harness-docs-hygiene.md`。
  - **S1–S4 全部落地**：`.harness/README.md` 三处漂移修正 + 四处计数去硬编码；新增
    `.harness/scripts/check_docs.py`（现役导航文档引用存在性 + `STATE.md` 与
    `project_state.json` 一致性 + 防空转自检），已登记 `check_all.py` 与 README 清单；
    新增 `.harness/STATE.md` 开机入口，`AGENTS.md` / README 的开机指示改指向它；
    负向验证 5 注入全中（含一处首轮 MISS：判据用 `in text`，被 `M52-selector-advisor.md`
    兜底 ⇒ 改锚定表格单元格）。
  - **S4（一层 `glob` → `rglob`）由 M63-S1 一并清掉**，且**不是**照原登记直接改：实测发现
    直接加宽会给错误门禁塞 6 条零覆盖假计数 ⇒ 必须连**第三条切片策略**一起落地。

- [ ] **M63 台账治理（M62 审计决策落地）**（`wip`，2026-10-14）——
  细则见 `M63-ledger-governance.md`；⑤ 的两次实测反转见其 §七。
  - **已落地**：①`WORKLOG.md` 归档冻结 → `docs/archive/WORKLOG-2026H1.md`；②`.harness/BACKLOG.md`
    改名 `commands-plan.md`（消歧，5 处引用同步）；③新增 `.harness/scripts/check_ledger.py`
    （`title ≤ 120` / `notes ≤ 2000` / `PROGRESS` cutoff 之后 `evidence ≤ 400`）+ 存量治理
    （46 条超长 title、35443 字符 notes，**原文存档** → `feature-titles-archive.md` /
    `notes-archive.md`）；④`check_tasks.py` 增 `wip` 状态；⑤第三条切片策略 + `rglob`
    （两条门禁真覆盖 89 条，错误门禁把 6 条 `unsliced` 如实报出）。
  - **未决**：提交策略（工作区仍混着 M60 未提交改动；`workflows/test/` 两处删除未处理）。

- [x] **M64 测试套件 slow 分层**（`done`，2026-10-14）——
  起因：维护者「每次变更后跑验证要很久，验证了什么？为什么跑这么久」→「给慢测试打标记，日常跳过」。
  细则见 `M64-test-suite-slow-marker.md`。
  - **实测**：门禁 28 条命令共 ≈215s，其中 `pytest` **214.37s（占 99%）**、1687 收集
    （`contract` 1419 / `unit` 252 / `e2e` 16）；其余 27 条命令合计仅 ≈5s。`--durations`
    显示慢因**全是「等真实时间」**：idle 退出阈值 4s + 观察窗 8s（4 条）、`closeBrowser`
    真 `taskkill` 后在最长 10s 内轮询等进程退出、`win32.attachWindow` 等真实超时。**不是算力**。
  - **落地**：`pyproject.toml` 注册 `slow` marker（此前全仓只有内建 `parametrize`/`skipif`/`xfail`，
    **零自定义 marker**）；6 处打标；`conftest.py` 加 `pytest_deselected` + 收尾提示
    （排除时**显式报出**「它们本次没有被验证」——否则 `-m "not slow"` 就是个**静默的判据削弱**）；
    `check_all.py` 的 pytest **刻意不带 `-m`**，门禁永远是全集。
  - **验收**：三个文件收集数 **67 → 61 恰好差 6**；`-m "not slow"` 打印排除提示；
    ruff / docs / ledger / tasks 全绿。
  - ★ **与 BACKLOG「宿主级瞬态慢窗」（2026-09-28 M41 段，584 行起）的界限**：那条是**瞬态
    开合**（同代码全量 177~330s，**不由仓库代码决定**）且**仍未结**；本任务的 214s 落在其分布
    **之内**，处理的是**结构性必然等待**。两者**正交**，本任务**未触及**那条欠账——后人查那条时
    别拿本任务的资料当「已归因」。
  - **未做**：GUI 端到端那批（≈60s）**故意不标**——GUI 是高频改动区，日常跳过等于在最常改的
    地方撤掉保护（见 M64 §七）。

- [x] **M38 指令测试 L1 契约矩阵**（`done`）——已入表：浏览器通道 32 条命令 / 180 个变体、
  数据+工作流 18 条 / 88 个变体（S3）；覆盖率静态校验 `check_command_matrix.py` 已进默认门禁
  （`PENDING_NAMESPACES` 只剩 `desktop`）；**S1.2 工作台「指令测试」页签已交付**
  （运行/停止 + 覆盖率校验 + 进度条 + 结果树 + 日志；结果走被测方自己的 JSONL 钩子，不解析 pytest
  输出）；**S3 数据/工作流通道已交付**——插桩点与前两片不同（`PythonWorkerExecutor` **真起子进程**，
  真子进程就是真机，一次测到行为/outputs 形状/磁盘状态三面）、抽公共驱动层 `tests/commands/matrix.py`
  统一 `expect` 语义、新增**执行前安全阀** `tests/commands/guard.py`（这条通道真会
  `deletePath + recursive`，用例表写错就会删到目录外；契约测试已进默认门禁）；**S2.1 已交付**
  （2026-09-22，维护者定案**走真桌面 fixture**）：靶子加非幂等计数器、装配抽成
  `tests/e2e/desktop_fixture.py` 共用、桌面通道「暂停/继续」的真机证据补上（跨进程 `resume`
  续接同一窗口 / 会话与元素都接回 / 零重跑，两处缺口都是探针实测逼出来的，实装
  `base.desktop_sessions_from_scopes` + 两后端 `restore_from_scopes`，契约测试进默认门禁）。
  **S2 已完成（2026-09-22）**：`cases/desktop.json`（UIA 17 条 / 78 变体）+ `cases/desktop_win32.json`
  （Win32 19 条 / 81 变体）+ 两个驱动 + 共享装配 `tests/commands/desktop_harness.py`
  （每变体自建会话跑完即弃、每变体前重新抢前台、`{session}`/`{element:名字}`/`{appTitle}`/`{pid}`/`{handle}`
  占位符物化），`PENDING_NAMESPACES` 清空——**86 条命令全部有表**，且**建表即自动出现在页签里**，
  不用改页面。  **S2 补靶子 + 执行层首跑已完成（2026-09-22，S2.2）**：靶子补上原生菜单栏（`MainMenu`，**不是**
  `MenuStrip`——托管控件 `GetMenu(hwnd)` 拿不到）、ListBox/ComboBox、可拖 Label、只读 Edit；
  两条旧判因当场被推翻（win32 的 `title` 其实可用、`menuSelect` 正路径真机通过）；**159 个变体首次
  上真机**，30 处「读代码猜的期望」逐类校正；新增变体级 `knownGap`（严格 xfail，缺口一修就 XPASS
  转红）与 `expect.outputListContains`（治「枚举被拒 → pywinauto 静默返回空列表」与「真没匹配窗口」
  同形）；**172 个变体 → 170 passed + 2 xfailed / exit 0**（**2026-09-23 订正：桌面两表经尾巴 #1
  加变体后当前真值是 190（UIA 85 / Win32 105），实测 `190 passed / exit 0`**——当日数字见
  M38 任务单 §1.14），四驱动全量 440 项 → 438 passed + 2 xfailed。
  产品侧剩余缺口已逐条转入「后续任务」（`screenshot` 依赖、`select`/`getText` 实现、`className`/
  `controlId`、`getWindowList` 的会话声明与静默空列表）；**S2.3（2026-09-23）清掉其中大半**：
  `screenshot` 加 Pillow、uia `select`/`getText` 修复、win32 `select`/`getSelectedText` 显式失败、
  `controlId` 过滤修活、`getWindowList` 会话声明对齐；**尾巴 #1（win32 原生消息）同日实现完**。
  剩余两条：「className 动态名」（**判因已订正**：哈希段实为机器 + 运行时级常量，不是
  「随编译产物变」；出路待拍板）、「枚举被拒静默空列表」。**S4 L2 真机冒烟已完成
  （2026-09-23，§1.8–§1.12）**：浏览器 32 条命令全部有了 L2 处置——109 个 l2 块
  （`l2` = page/inputs/expect/pre/verify/session），真机 110 passed；过程中修复
  3 个真机才可见的产品 bug（check 三操作反转 / goBack API 不可靠 / timeoutMs
  不进 args）+ 1 处 onTimeout 对称性缺口。closeBrowser 显式不收（杀真进程，
  超出测试可隔离面）。L2 显式开关：`RPA_BROWSER_L2=1`。
  - 计划：`M38-command-matrix.md`

- [x] **M40 GUI 响应性：启动阻塞 / 切页无响应 / 捕获静默等待**（`done`，2026-09-28 第二轮收口）
  - 计划：`M40-gui-responsiveness.md`
  - 触发：维护者三句报障「冷启动很慢，启动后，内部切换标签也很慢，捕获元素第一次点击没有红框
    出现，但再次点击提示已有捕获任务进行中」——归因后是**两个 bug + 一个误导性判据**。
  - ① 启动/切页：`HomeWindow.__init__` → `refresh_flows()` → `list_runs()` 在**关键路径上同步全量
    扫** `run_artifacts/`（且 `refresh_history()` 又扫一遍），窗口等扫完才出现、期间主线程不响应
    输入。真机分段实测合计 ~2.4 s、**切页仅 5.6/15.4/8.1 ms（QTabWidget 本身不慢）**。修法：
    `list_runs` 结果复用 + `defer_refresh=True` + `show()` 后 `QTimer.singleShot(0, …)` + 表格冻结重绘。
  - ② 捕获静默等待：判活只看「端点能连上」，而端点是 host 持有的——残留 host 照样连得上，扩展
    收不到 arm、页面永不出高亮框，桌面腿又在浏览器内容区让位 → 静默等满 90 s。**ack 早在协议里**
    （扩展回 `capture_armed`，host 的 `ext_bridge` 一律 broadcast），只是父端把它丢了。修法：记 ack +
    `pick()` ⓪ 段「已连接但超期未 ack」判死（3 s 宽限 / 30 s 降级预算 / 文案含「未响应」）。
  - ③ 捕获零反馈无出口：主窗已最小化、状态栏不可见、二次点击只拒绝（而 Esc 是腿内部手势）。
    修法：新建 `gui/capture_float.py` 置顶浮窗（两腿分列状态 + 倒计时 + 取消按钮），**第二次点击＝取消**。
  - 顺带修两个静默 bug：`work()` 无保底 emit（pick 抛异常 → `finished` 永不 emit → 会话永不复位、
    主窗永不还原）；桥/会话非一对一（取消后立刻重开，旧线程收尾会清掉新会话）。
  - 门禁：**负向验证 8 处**（探针 `.harness/spike/probe_m40_negative.py`）全部「对照绿 → 注入精确红
    → 逐字节还原」；过程中抓到**两处我自己的判据缺陷**——①首版探针只判 `returncode != 0`（假绿灯机）
    且期望 nodeid 打偏（注入后仍绿，实测出两条 ack 用例的分工）；②一条用例被注入后**挂住**（走到
    真模态对话框）而非干净变红，桩掉对话框才修好。
  - FULL GATE PASSED（见 `.harness/PROGRESS.md` 的 M40 条目）
  - **第二轮（同日追加报障，重开为 active）**：「内部标签切换第一次点击很明显 / 点击元素库第一次
    也会卡一下、关掉重开就好多了 / 重启 gui 再测就不卡了」。① 维护者指认「内部标签」= 工作台三页签
    （全仓 `grep QTabWidget` 只此一处；元素库是**编辑器**的 dock）。② **第一轮的修复只是把阻塞搬了
    位置**：三臂 A/B 实测第一下点页签被推迟 202.3 ms（旧整段 `refresh_flows`）→ 8.9 ms（新分片），
    `none` 地板臂 −1.4 ms——原来阻塞在窗口出现**之前**（用户点不到，感觉是启动慢），defer 之后
    窗口先出现、紧接着那一轮被占住，正好压在用户第一下手上。③ 四条候选（惰性 import 2.6/4.4 ms、
    页签切换 0.1–3 ms、冷磁盘、show 后阻塞段）在同一份数据里逐条排除，只有最后一条命中。
    ④ 「重启就不卡」= **OS 文件缓存**：`list_runs` 本机 157 条/464 文件冷盘 400.2 ms（open 自耗
    274.9 ms）→ 热盘 121.7–141 ms，与第一轮修复无关（第一轮修的是阻塞位置，没减读取量）。
  - 修法：`run_history` 抽出 `iter_run_summaries()`+`sort_runs()`（`list_runs` 同源组合）＋
    `home.start_refresh()` 先廉价填流程库再用零延时 QTimer 链分片扫（6 ms/轮、每轮至少一条）＋
    待读期间运行列显示 `…`（还没读到 ≠ 确实没有）＋ `refresh_flows()` 入口取代进行中的分片
    （否则旧扫描后到覆盖新结果）＋ `run_gui` 接 `start_refresh` ＋ 编辑器 `showEvent` 首显预热元素库
    dock（首开 65.2 ms / 二次 20.3 ms）。
  - 门禁：**负向验证 15 处**（8 → 15，新增 7 处覆盖分片/占位/取代两条入口/接线/预热）全部「对照绿 → 注入
    精确红 → 逐字节还原」。**事故**：探针按「备份目录里有这个文件」自愈，用陈旧备份把本轮已改好的
    `app.py`/`home.py` 盖回 HEAD；改为**哨兵式自愈**（注入处留 `# [M40-NEGATIVE-INJECTED] idx=N`，
    只还原带哨兵的文件）并实测该自愈机制本身。**收尾重跑又抓到两处「注入本身」的缺陷**：① #12 摘掉
    `refresh_flows` 入口的 abort 后用例如样绿——`refresh_flows()` 结尾无条件调 `refresh_history(runs)`，
    被后者的 abort 兜住了；判据改为**中间态**（spy 记下「这一次同步读开始时旧分片是否已死」，取代必须
    发生在新读**之前**）。② #15 锚点从一行中间切一刀，哨兵把原行剩余部分顶到下一行 → 注入语法坏掉；
    锚点改整行取，并加前置检查 `_anchor_ends_at_line_end`（第一次误用「`new` 不以换行结尾」，把 7 处
    合法的删除型/行尾型注入一起判失败，当场改成边界判据）。

- [x] **M41 捕获高亮「躲着鼠标」/ 启动加载提示**（`done`，2026-09-28）
  - 计划：`M41-capture-affordance-and-startup.md`
  - 触发：维护者两条体验要求「捕获元素的框跟影刀的一样，躲着鼠标，否则影响其他元素的捕捉」＋
    「启动前如果要初始化，可以有个加载提示」。两条都**不是**崩溃类缺陷，是观感与反馈。
    **第二轮澄清**（同日）：第一句的真意是「捕获期的**桌面悬浮窗**在鼠标即将移到它上面时翻到屏幕
    另一侧」，而不是「框线压住指针像素」——故切片是三条（S1 字面理解 / S2 启动卡片 / S3 澄清落点）。
  - ①（S1）红框压鼠标（**纯视觉，不影响命中**）：`_HoverOverlay` 的 region 挖空区是元素 rect 的**内缩**版，
    3px 框线带因此占住元素最外 3px——指针贴边（小元素/格子/窗口边）时框线正好压在指针上。真机取证：
    §3 A/B 证 overlay **不参与** UIA 命中（13 个采样点差异 0/13，先排掉功能面）；§6 把真实指针移到
    采样点上截图判定，改前 **6/13** 点的指针 ±2px 内有红色框线像素（最近距离 0）→ 改后 **0/13**。
    修法：框线带整条移到元素**之外** [2,5)——外移量 = 框线宽 3 + 指针热区 2 = 5（§7 净外移扫描
    0/3/5/8 → 压线 6/2/0/0，精确命中解析解）；浏览器页内框同款几何并**去掉 12% 红填充**
    （填充把元素内容整片染色）。两通道几何完全一致。
  - ②（S2）冷启动「窗口出现前」约 1 秒无任何反馈：分段**首次**采样 ≈976 ms（`load_catalog` 420.5 ms 含
    惰性 import + `build_application` 275.8 ms + 窗口构造 68.5 ms + 首帧 211.3 ms）。**注：3 次取中位
    只有 60.6 ms，据此会得出「提示会闪、没必要」的错误结论**（一次性成本要看首次）。
    修法：新建 `gui/splash.py`（卡片无边框/置顶/**不收焦点**）+ `startup_splash()` contextmanager
    （异常路径也撤卡），`run_gui` 用 `with` 包住 load_catalog → 窗口构造 → `show()`，并把
    `singleShot(0)` 的预热/分片首轮挪到 `app.processEvents()` 之前——首帧与预热都在卡片在场时消化。
  - ③（S3，第二轮澄清的落点）**捕获悬浮窗挡住鼠标路径**：先定性——`CaptureFloatWindow` 是
    `Qt.Tool|WindowStaysOnTop|Frameless` 的**真实窗口**（无 `WS_EX_TRANSPARENT`、不吃穿透），压在
    鼠标路径上时**同时挡住视觉与点击**（用户会「点不中」它下方的元素）；而高亮红框必须框住元素、
    几何上**不可能**「移到另一侧」——澄清的落点只能是这个浮窗。修法：新增**纯函数**
    `capture_float_origin(area, size, cursor)`（默认贴右下角，鼠标落入「默认位置矩形外扩
    `AVOID_PAD=80`」即翻到左上角）；**判定基准恒为默认位置**、与浮窗当前所在处无关 ⇒ 无状态、
    不抖动，「走开自动回位」天然成立；`avoid_cursor()` 取代 `place_bottom_right()`，新增
    `user_positioned`（用户拖过就不再自动挪）；`app.py` 用 **40ms（≈25Hz）** 避让节拍——比 500ms 的
    状态节拍快得多，否则快速甩动的鼠标会追上浮窗（`AVOID_PAD=80` 取「~1500 px/s × 40ms ≈ 60px」下限）。
  - 门禁：**负向验证 12/12（S1+S2）＋ 11/11（S3）**（探针 `.harness/spike/probe_m41_negative.py` 与
    `probe_m41b_negative.py`，支持 pytest 与 node 两类判据的判绿/判红口径）。新判据：
    `tests/unit/test_desktop_overlay_geometry.py`(10) + `tests/contract/test_gui_splash.py`(6) +
    `scripts/check_capture_overlay_geometry.mjs`(27 项，已进 `PURE_FUNCTION_SCRIPTS`)、
    `tests/unit/test_capture_float_geometry.py`(11) + `tests/contract/test_gui_capture.py` 新增 3 项
    （行为 / 用户接管 / 四处接线）。**首轮即抓到 2 处判据缺口**（都是我自己的）：`show_rect` 没有任何
    判据钉住（纯函数全绿也拦不住「执行器没用上」）→ 补接线判据；「泵没泵事件」offscreen 下不可观测
    → 补 monkeypatch 记录器判据。S3 同理：`avoid_cursor` 是否真被节拍与初始定位调用，只能用
    `inspect.getsource` 断言（纯函数正确 ≠ 接上了）。
  - 实测纠正两处想当然：PySide6 `Qt.WindowType.SplashScreen` 枚举**不含** `WindowDoesNotAcceptFocus`
    （契约测试首跑即红）；overlay **不参与** UIA 命中（曾以为会被命中）。
  - 残留（登记不修）：**元素命中粒度**——鼠标贴窗口边界时命中退化为「窗口本身」、框会铺满整窗
    （那是命中语义问题，改框治不了）；页内提示条仍跟元素不跟鼠标（在元素外侧，压不到指针）；
    **`RunFloatWindow`（运行浮窗）不避让**（同样是右下角真实窗口，本轮只做捕获链路）；
    **避让只按主屏几何**（多显示器下即便浮窗被拖到副屏仍按主屏算）；**避让是「翻到对角」而非连续跟随**。
  - **S1 如实交代**：它是第一句话的**字面理解**产物，不是第二轮澄清要的东西。它是探针实测支持的
    改进（框线不再压指针、不吃元素内容），本轮**保留**；若维护者不要这个视觉变化，改动隔离在
    `overlay_bounds` / `overlayBoxRect` 两处，可单独回退。

- [x] **M42 网页捕获：已打开页面不生效 / 捕获后红框残留**（`done`，2026-09-28）
  - 计划：`M42-capture-extension-lifecycle.md`
  - 触发：维护者「捕获网页元素时，不会在已经打开的网页上生效，捕获网页元素后，网页上红框还在」。
  - 同源根因：**声明式 content_scripts 只在页面加载时注入**。扩展（重新）加载之后，已经打开的
    标签页要么没有捕获脚本、要么只剩一个**僵尸**脚本（`chrome.runtime.id` 已消失、
    `sendMessage` 抛 `Extension context invalidated`）。`broadcast()` 此前**只发消息并把失败静默
    吞掉**（注释只提「chrome:// 等受保护页面」），于是 `capture_arm` 永远送不到这些页面 = 「不生效」；
    僵尸仍按自己那份 `armed` 画框，却收不到 `capture_disarm`，而 `capture()` 失败路径又**刻意
    不清框**（只在提示条上说一句）⇒ 红框永久赖在页面上 = 「红框还在」。
  - 修法必须**成对**（只做一侧都无效）：`background.js` 对 `sendMessage` 失败的标签页
    **补注入** `content.js`（仅 http(s)/file、**仅 arm 时**）后重发；`content.js` 的守卫由
    「装过就一律拒绝」换成**实例注册表** `{alive, teardown}`（活实例拦人 / 僵尸先拆干净再接管），
    并加 `onMove` 自愈（上下文没了就不再画框）与失败路径收框（`hideBox` + 保留提示条）。
    顺带堵同族两条：**host 断开兜底撤防**（推送模型没有心跳，丢一次 `capture_disarm` 即永久
    停在捕获态）、**`capture_arm` 先落盘再广播**（补注入的脚本启动时查 `storage.session`）。
  - 判据：新增两条 node 门禁进 `check_all.py`——`check_capture_lifecycle.mjs`（28 项，桩环境整文件
    求值 content.js）+ `check_capture_broadcast.mjs`（23 项，切片 + 送达模型：只有页面有可用脚本
    时 `sendMessage` 才成功）。**顺带把一条弱断言搬了家**：`test_capture_extension.py` 里那两条
    `addEventListener(...)` 源码断言在注册改走 `on(...)` 辅助函数后当场变红——它只能证明「写了
    这行字」，现已由 node 门禁用桩事件真求值（S6–S10）覆盖，Python 侧只留接线。
  - 负向验证 **13/13**（`.harness/spike/probe_m42_negative.py`，content 5 + background 8），
    四条防假绿灯齐备（对照跑 / 失败类型判定**排除脚本自崩的假红** / 挂住判定 / 逐字节还原核 md5）。
  - 残留（登记不修）：**维护者需要重新加载扩展**（版本 `0.4.0` → `0.4.1`）才生效；
    **跨 isolated world 的僵尸脚本拆不掉**（两种 world 模型下行为都正确，但不同 world 时旧实例
    的框要等页面重载才消失，本轮无条件实测 world 归属）；`_BROWSER_CONTENT_CLASSES` 只有
    `Chrome_RenderWidgetHostHWND`，Firefox 的 `MozillaWindowClass` 在 hybrid 下不让位（与本条无关）。

## 后续任务

- [x] **样例流程与 catalog 漂移：3 个样例带着未声明参数、且缺必填参数**（`done`，2026-10-28 发现并处置）
  - **证据**：`examples/baidu-news-top10/workflow.json` 的 `openHome`（`browser.navigate`）带
    `headless` / `userAgent`，而 `commands/browser/navigate.json` 的 `input_schema` 里
    **没有任何 manifest 声明这两个键**（`grep -rln '"headless"' commands/` 为空），且缺
    `required` 的 `browserType`。用 `Draft202012Validator` 直校验该节点 `with`：**2 条错误**
    （`'browserType' is a required property` / `Additional properties are not allowed
    ('headless','userAgent' were unexpected)`）。同现象见 `examples/search-and-save/` 的两个流程。
  - **后果**：`runtime/orchestrator.py:798` 在 `stepStarted` 前按 `input_schema` 校验
    （`additionalProperties: false`）⇒ 这些样例真跑会被 `INVALID_INPUT` 拦下；也就是说
    「样例能编译通过」**不等价于**「样例能跑」——编译期只 `check_schema`，不校验节点参数。
  - **已实测（2026-10-28，不再是推断）**：`python -m rpa_core.cli run examples/baidu-news-top10/workflow.json`
    ⇒ `rc=1`、`status: failed`、`error.code: INVALID_INPUT`、`message: 'browserType' is a required
    property`（第一个节点即红，因为是**全量** schema 校验，不是逐条报）。好消息：校验位置在
    `executor = self.executors.get(...)` **之前** ⇒ 这类流程不会真的拉起浏览器再失败。
    对照组 `examples/api-usage/workflow.json` 同命令 `rc=0`、`status: succeeded`（0.7 s，
    两个 `idempotent-write` 都 `committed`）⇒ 说明 run 通路本身是好的，红的就是样例数据。
  - **处置（2026-10-28）**：先查执行器——`grep -rn "headless" src/ --include=*.py` 只命中
    `cli.py` 的 `capture browser --headless` 与 GUI 冒烟测试注释，**`browser.navigate` 从不读它**；
    `userAgent` 只作为扩展上报的浏览器信息出现；`transport` 只是 `cli.py` 内部选通道的细节。
    三者都是 playwright 时代（ADR 0013 前）的死键 ⇒ **删键、不补声明**，并补 `browserType: msedge`
    （三个流程：`baidu-news-top10`、`search-and-save/workflow.json`、
    `search-and-save/workflow-headed-demo.json`）。编译期判据已加（见 `compiler._validate_node_inputs`）。
    复跑：`examples/` + `workflows/` 共 9 份流程编译全绿；`api-usage` 实跑 `succeeded`。
    ★ `workflow-headed-demo.json` 的「有头模式」前提随 playwright 一起消失（扩展必然在用户
    真实浏览器里开标签页），文件保留是因为它走 `${steps.*.outputs.*}` 引用风格、覆盖不重叠；
    `name` 暂未改，属可选清理。

- [ ] **catalog 参数文档覆盖率 46%：投影卡片里 133/283 个参数没有 description**（`planned`，2026-11-05 实测发现）
  - **来源**：做「实测消费」时照 `catalog --view agent` 手写 workflow.json，`data.writeText` 的
    `workspace`/`path`/`lines`/`text` **四个参数一个 description 都没有**——`workspace` 的真实语义
    （绝对路径，`path` 必须落在其内，否则 `CAPABILITY_DENIED`）只能去读 `workers/python_worker.py`
    才知道。manifest 没有 intent/description 字段，投影器无从补，属上游数据债。
  - **量化**（80 条语义卡片现算）：283 个参数里 133 个无 description（46%）；重灾区
    `data.writeText` / `data.appendText`（各 4/4）、`browser.input`（4/10）、`desktop.input`（4/9）、
    `browser.click`（3/9）。
  - **影响**：AI 生成流程时这些参数只能猜值——**结构猜不错、语义会错**，而编译器只查键集合，
    猜错要到运行期才炸，正是「静默错误」的高发面。
  - **下一步**：优先补那几个 4/4 的落盘类命令，模板照 `data.setVar`（有完整中文 description 的
    正面例子）；补一条就降低一分生成流程的运行期失败率。

- [ ] **`test_retry_backoff_cannot_exceed_workflow_deadline` 是计时脆弱用例：0.05s 预算在本机会误红**（`planned`，2026-11-05 实测）
  - **现象**：单独连跑 5 次 0 次通过，失败形态是 `executor.calls == 0`——第一次调用都还没发生；
    而同一次会话里把 pytest 的临时目录换到系统盘就 100% 通过。所以红的是「首调落在 50ms 之外」，
    不是编排器把截止时间判早了。
  - **成因**：本仓的 agent 沙箱把 Python 的 `tempfile.gettempdir()` 指到**仓库根**（`TMPDIR` 环境变量
    明明是系统 temp，`gettempdir()` 却返回 cwd），pytest 的 `tmp_path` 于是落在仓库盘上；首次事件
    写盘实测 102ms，已经超过 50ms 预算。`--basetemp` 指到系统 temp 后立刻转绿。
  - **旁证**：整轮门禁带 `PYTEST_ADDOPTS="--basetemp=<系统 temp>"` 跑 = 763 passed / `FULL GATE PASSED`。
  - **下一步**：把该用例的预算改到本机安全的量级（如 timeout 0.5s + backoff 5s，语义仍是「回退期间
    被截止」），或者按「事件是否真的写过盘」断言，而不是赌 50ms。**别只加 `--basetemp` 了事**：
    换台慢机器照样红，而这条红会被下一个人误读成编排器回归（本轮就查了一轮）。

- [ ] **GUI 的「缺少必填参数」与编译器的 `Missing required parameter(s)` 重复报**（`planned`，2026-10-28 发现）
  - **来源**：编译期新增参数**键**校验（`compiler._validate_node_inputs`）后，`gui/app.py:_validate`
    里那段自查（`缺少必填参数：...`，含同样的 `elementRefs` 豁免）在语义上已经冗余——同一个缺口
    会在错误面板出现两条：一条带节点 id 的中文、一条来自编译器的英文。
  - **为什么没顺手删**：`src/rpa_core/gui/` 在 ADR 0019 下**逐文件哈希冻结**（`gui-freeze.json`），
    删它要走 `--update-freeze` 显式签字；且解冻后要一并处理「GUI 自己那条带 nodeId 的定位信息
    比编译器文案更有用」这件事（编到 issue 里带 `nodeId` 而不是拼进字符串）。
  - **下一步**：解冻 GUI 时删掉 `_validate` 的必填自查，改为让编译错误结构化成
    `(message, nodeId)`；顺带把 `missing_element_param_hint` 的「元素型参数缺失」提示接进去。

- [ ] **`examples/api-usage` 开箱跑不起来：默认 `"workspace": ""` 被 `minLength=1` 拦死**（`planned`，2026-10-28 发现）
  - **来源**：写运行接线探针时想用「空 workspace 落到 cwd」验 cwd 隔离，结果实跑报
    `INVALID_INPUT: '' should be non-empty`（`data.writeText` 的 `workspace` 有 `minLength: 1`）。
    即 `rpa-core run examples/api-usage/workflow.json` **不带 `--inputs` 必红**，而它是仓库里
    唯一一个「不碰浏览器/桌面、纯文件」的样例，最容易被拿来做冒烟。
  - **为什么没顺手改**：改默认值等于替样例作者选语义（相对路径？临时目录？），且
    `workflows/` 下的真实流程与 GUI 的输入对话框都依赖「空 = 用户必须填」这个约定。
  - **下一步**：三选一 —— 默认值写成显式相对路径（如 `"."`，但要写清相对谁）、删掉这个输入
    让路径写死、或给样例补一个 `README` 说明必须先给 `--inputs`。倾向第一条 + 在样例里注释。

- [x] **M54 GUI 参数呈现补完（字段中文化 + 元素槽位口径）**（`planned` → `done`，**2026-10-12 立项 → 同日重评估 → 同日拍板落地 G1~G4 → 同日收口**）
  - 起因：维护者问「填写输入框(web) 的 `selector` 参数为什么还在？如果是引用，那元素参数就够了呀？」
    → 选定「模型层大改，先出方案」→ 维护者拍板「**web 的不用改，重点做 GUI**」→ **重评估**。
  - **★ 重评估后的真缺口（原方案取向错误）**：**GUI 参数面板的字段标签是裸英文键名**
    （`gui/param_form.py::_attach` 的 `label_text = f"{name} *"`），实测**全仓 86/86 命令、
    88 个去重键名、302 处**；出现最多 `sessionId`(62) / `timeoutMs`(32) / `selector`(16) /
    `elementId`(14)。而 Web 侧有完整中文层（`i18n.js` 的 `fields` 82 键 + `commandFields` 13 命令），
    **GUI 一个都没消费**（`command_palette.py` 只用 `commands` 块取命令名）。
    ⇒ 维护者看到的「还带着 `selector`」在 GUI 上是字面事实（Web 显示「选择器」）。
  - **原方案三项处置**：① 补完 Web 前端引用模型 → **作废**（与 ADR 0016「Web 编辑器冻结、
    不再为它补能力」冲突）；② 槽位键统一 → **作废**（`selector` 同名字执行器接口
    `browser.py inputs.get("selector")` + 扩展线协议 + Web 硬编码 `app.js:1798/2690/2692` 三处
    ⇒ 改键名必然改 Web，与「web 不改」冲突；差别改「显示层」即可）；③ 浏览器句柄层
    `browser.findElement → elementId` → **保留，另立里程碑**（纯新增，不碰 Web）。
  - 计划：`M54-gui-param-presentation.md`（G1 字段中文化 / G2 元素槽位口径对齐影刀「操作目标」/
    G3 枚举值中文化扩容（现仅 3/86 manifest 有 `x-enum-labels`）/ G4 ops 标签去重
    （GUI 硬编码 `CONDITION_OP_LABELS` 手抄 `i18n.js` 的 `ops`）+ 实施切片 S0~S3 + 5 个待拍板点）。
  - **G1 覆盖缺口（已现算）**：`fields`+`commandFields` 对全仓 300 处「命令 × 字段」覆盖 282，
    剩 18 处空白（`data.table.*` 的 `flowDir`/`table` 12、`browser.closeTabs` 3、
    `browser.closeBrowser.force` 1、`desktop*.attachWindow.operationTimeoutMs` 2）⇒ 落地时补。
  - 连带面：`test_required_field_label_has_star` 现断言 `startswith("browserType")`，改中文化后需同步
    （其本意只是「必填带星号」）。
  - 明确不动：**Web 编辑器**（`devserver/static/*`，ADR 0016 冻结）、槽位键名、扩展线协议
    （⇒ **不 bump `EXT_BUILD`**）、ADR-002 ref-only 口径、元素文档的 `selector{...}` 字段、
    `model/selector_ranking.py` 与桌面定位模型。
  - **原方案取证存档**（仍成立，但按拍板降为**已知差异**）：ADR-002 ref-only 只落地在 PySide 一条腿上
    ——`devserver/static/app.js` 里 `elementRefs` 出现 0 次，三条写入路径（`:1828` 字段下拉 /
    `:2690,2692` 元素库插入 / `:2873` 捕获）全部写值快照；Web 端产出的「快照 + 引用」并存数据会被
    `devserver/app.py:234` 的 `model_validate` 拒绝（该保护本身正确，只是 Web 端没有摘引用入口）；
    `insertElement`/`element-pick` 在 `tests/` 与 `.harness/` 里命中 0 次。
  - **✅ 实施结果（2026-10-12 当日）**：拍板 = G1 做 / 中文口径**跟影刀「操作目标」** /
    G2+G3+G4 全做 / 元素槽位按「**元素都是引用态**」为准（不为非引用态重排行结构）。
    落地：新增 `gui/i18n.py`（`i18n.js` 的**唯一解析入口**——commands/fields/commandFields/ops
    四块 + 三级回退）、`_attach` 的 label 走中文化（英文键名降 tooltip）、元素行两态
    （引用态「操作目标」+ 元素名 / 非引用态「元素库」）、`CONDITION_OP_LABELS` 改读 `ops`、
    `command_palette` 改同名 re-export；`i18n.js` 补 **7 个**公共键；**24 个 manifest 共 31 处**
    `x-enum-labels`（G3）。判据新增 `tests/contract/test_gui_i18n.py` **9 条**——含两条漂移闸：
    「每个 manifest 的每个字段都有中文标签」与「enum ⇄ `x-enum-labels` 键集合**相等**」。
    负向验证 `probe_m54_gui_i18n_negative.py` **7 注入全部精确命中**（I1 中文化层失效→6 红 /
    I2 口径改回「选择器」→3 / I3 ops 脱钩→1 / I4 面板不接线→2 / I5 少字段标签→1 /
    I6 枚举多死标签→1 / I7 枚举少键→1），逐字节还原核 md5、复绿 **150 passed**。
    **探针抓到我自己判据的假绿灯**：`test_param_form_labels_come_from_i18n` 首版期望值与实际值
    同源（都经 `field_label`）⇒ 中文化层整体失效时两边一起退化成裸键名、判据恒真，补**字面锚点**
    后才精确命中。门禁：pytest **1590 passed / 0 failed / 21 skipped / 2 xfailed**（收尾崩溃
    rc=127 与 139、两次 passed 数一致 ⇒ **退出阶段环境级崩溃**）；ruff + 5 组 Python 静态门禁 +
    15 个 `check_*.mjs` **逐条单跑全 rc=0**（`check_command_matrix` 必须单跑——它排在 `check_all.py`
    第 7 条，被 pytest 那步的收尾崩溃遮住）。
  - **收口追加确认（2026-10-12 同日）**：台账置 `done`；`desktop` 的 `elementId` 文案
    **对标影刀 ⇒「操作目标」**（只加 `GUI_LABEL_OVERRIDES` 一项，**不动** `i18n.js` 的
    `fields.elementId` ⇒ Web 不受影响）；原方案③ 句柄层 **另立 M55**（下条）；三项欠账一并处置
    （`yingdao-gap-matrix.md` 数字校正 77→86 / `check_all.py` 登记第 15 个 mjs /
    清掉 `.harness/spike/_probe_2560.png`）。

- [ ] **M55 浏览器元素句柄层（影刀式「元素对象」链）**（`planned`，2026-10-12 立项；**未开工**）
  - 来源：M54 原方案③，经维护者 2026-10-12 拍板「**另立里程碑**」（M54 方案 §八 C）。
  - 目标：对齐影刀的**句柄式元素链**——`browser.findElement` 产出元素句柄，后续命令
    （click / input / getText / 取属性…）以句柄操作，而不是每次重写定位器。
    现状：本项目浏览器腿**没有句柄概念**，每次调用都要传 `selector`（M53 的 `browser.findElement`
    只做「查找并计数」）。
  - 与已有设计的关系：桌面腿**已有**同形能力（`desktop.findElement → elementId`，
    后续 `desktop.click/input/getText/...` 收 `elementId`）⇒ 本里程碑是**照桌面腿的形状**补浏览器腿，
    属「两端形态对齐」而非新发明。
  - 关键难点（**先取证再定，勿先下结论**）：
    ① 浏览器腿的句柄必须**跨命令存活**——页面跳转/重载后句柄失效要有明确错误码，
    不许静默重定位（否则「引用了旧元素」会变成操作到错误目标）；
    ② 与现有 `selector` 自愈机制（`_element_assets_cache` = `normalize(css) → candidates`）的关系：
    并存还是句柄优先？（自愈当前以 CSS 串为查表键，见 M54 §2.5）
    ③ 扩展线协议要加新 op（查找 + 句柄传递）⇒ **须 bump `EXT_BUILD`**（与 M54 不同，
    M54 只动展示层、未 bump）；改动后**必须重载扩展**才生效。
    ④ Web 编辑器**不跟**（ADR 0016 冻结）⇒ 浏览器句柄只在 GUI 可用，须登记为**有意分歧**。
  - 状态：**未开工、未排期**（不占用 active 位；`project_state.next_milestone` 仍为 M51）。

- [x] **M56 GUI 画布中文化（i18n 中文名接入）**（`done`，**2026-10-13 当日立项 → 当日落地**）
  - 起因：维护者问「画布中的指令，能显示成中文名吗」。**能**——`build_item` /
    `build_model_from_workflow` 本来就带 `label: 命令 id → 显示名` 参数，只是
    `app.py:2012` 调用时没传，画布一直在画裸 id（`browser.input`）。
  - **这同时是 ADR 0014 §9「后续切片边界」里那项「i18n 中文名接入」的收口**
    （该 ADR 是历史决策记录，不改写，只在 M56 文档里登记落地）。
  - 做法：新增 `flow_model.command_label()`（走 `gui/i18n`，**不另建映射表**），
    `build_item` 的 `label` **缺省**改走它 ⇒ 装载 / 新增 / 粘贴三条产出路径**自动一致**；
    `summarize_args` 增加 `command_id`，键名走 `field_label`（命令级覆盖 → 公共键 → 原文），
    并给 `app.py` 的两处摘要重算点（元素引用 / 参数应用）补上 `command_id`。
  - 判据 7 条（`tests/contract/test_gui_canvas_i18n.py`），含 **AST 闸**（每处
    `summarize_args` 调用必须喂 `command_id`）与 **三路逐字节相等 + 字面独立证人**；
    连带同步既有判据 6 处。负向验证 8 注入全命中（首轮 3 处「多红」经取证为**期望集漏项**、
    非缺陷，已修正）。全量 pytest **1597 passed**、ruff + 5 静态 + 15 个 mjs 逐条全 rc=0。
  - 计划：`M56-gui-canvas-i18n.md`。**未动 Web 一行**（`i18n.js` 本次零改动）。
  - 遗留（未做、用户未要求）：摘要的**枚举值**仍是原值（`点击方式=single`）——
    `x-enum-labels` 在 manifest 里，`summarize_args` 拿不到；卡片**无英文副标**
    （维护者选「只中文名，跟 Web」，英文 id 靠搜索与 Ctrl+P tip 可达）。

- [ ] **M52 选择器优选（唯一 · 稳定 · 短）**（`active`，2026-10-10 立项；**S1 已落地**）
  - **S1（2026-10-10）已落地**：桌面 penalty 引擎（`model.desktop.choose_best_locator` /
    `locator_penalty`，字典序唯一硬门）+ `capture_at` 接线（`_pick_best_candidate`）；
    判据 11 条；负向验证 6 注入全命中。判据 `tests/contract/test_desktop_locator_ranking.py`。
  - 计划：`M52-selector-advisor.md`。对标影刀「智能元素」（捕获期挑唯一/稳定/短的选择器）。
  - 本质＝候选生成 × 唯一性实测 × 打分排序，**可确定性实现、不需 LLM**（守 `AGENTS.md` 规则 6）。
  - 与 M51 分界：**M51 = 候选「供给」**（XPath / 候选扩容），**M52 = 候选「优选」**
    （三因子打分 唯一/稳定/长度 + 排序落盘 + 推荐 UI）。软依赖 M51-B；编辑期优选与运行期
    自愈共用同一份排序候选。**未动 `project_state` 排期字段**（`next_milestone` 仍 M51）。

- [x] **M60 验证码识别指令族（ddddocr）**（`planned`，2026-10-13 维护者口径插入；
  **S1 + S2 + S3 已落地**，S4 未启动）
  - **S1（2026-10-13）已落地**：依赖进 **required** 档（`pyproject.toml` + `uv.lock`，不做
    optional extra）· `workers/ocr_worker.py`（**常驻** worker，一行一 JSON）· `executors/ocr.py`
    （子进程生命周期 / 取消 / 关闭）· `commands/ocr/recognize.json` · `cli.py` registry 接线 ·
    `i18n.js` 标签 · `tests/commands/cases/ocr.json` · 契约测试 9 条。
    代价已实测登记：解包 **258MB**（ddddocr 84.3 + cv2 112.4 + onnxruntime 41.6 + numpy 19.6）。
  - **S2 + S3（2026-10-14）已落地**：维护者报障「验证码识别有点弱，感觉就是个 ocr？」⇒
    拍板 **补齐原切片**（`ocr.detect` + `ocr.slideMatch`，**不做**组合命令、**不接**第三方打码平台）。
    catalog 87 → **89** 条；用例表 7 → **18 变体**；契约测试 9 → **16 条**。
    ★ 同时**订正 S1 的一条错结论**：`charsetRange` **不是不存在**，真名是 `compat/v1` 的
    **`set_ranges`**（S1 查的 `set_charset_range` 确实是错的名称）——详见 `M60` §8.3 ①。
    ★ 新登记两条库事实：`det=True` **忽略** `import_onnx_path` ⇒ `ocr.detect` 不声明 `modelPath`；
    `slide_match` 恒返回**最佳猜测**（**没有失配分支**，纯色底图也报 `confidence 1.0`）
    ⇒ 新增 `minConfidence` 当唯一闸门（默认为 0 = 透传）。
  - **两条静态门禁的漏检被 S1 撞出来并修掉**：`ocr.ddddocr` 原先不在 `EXECUTOR_FILES` 里，
    参数消费 / 错误契约两条门禁都把它算成 `skipped`（**「跳过」不是「通过」**）；补登记后
    `checked 77→78、skipped 1→0`。同时发现门禁判「本期未实现」用了 `ast.unparse(整条 If)`——
    **把 `orelse` 也算了进去**，于是 `if cmd == "x": … else: return COMMAND_NOT_FOUND` 这种
    最自然的分派写法会让 x 被**静默豁免**（门禁照报 PASS、覆盖归零）；改为**只看分支体**。
    四向负向验证见 `.harness/spike/probe_m60_ocr_gates_negative.py`（逐字节还原核 md5）。
  - **★ S2/S3 又撞出第三条同类漏检：一层 `glob` 漏扫深目录**。`check_param_consumption.py` /
    `check_error_contract.py` 枚举 manifest 用的是 `commands/<dir>/*.json` —— **只扫一层**，
    于是 `commands/data/table/*.json` 里那 **6 条 `data.table.*` 从未被这两条门禁检查过**
    （汇总行自称 `= 83 条命令`，而 catalog 是 **89**；两条门禁 docstring 写的都是「全部命令」）。
    本片用副本改 `rglob` 试算：**`86 checked / 3 exempt / 0 skipped = 89 条命令`，rc=0 全绿**
    —— ★ **「零代价、纯增益」这个结论当场被推翻**：`data.table.*` 走
    `python_worker._TABLE_HANDLERS` **注册表分派**（非 `if command ==` 字面量），**直接**加宽
    扫描口径会让错误门禁把它们记成 `checked` 而**覆盖为零**（假计数）。
    ⇒ **已由 M63-S1 正确修掉**：加宽扫描口径的**同时**落地**第三条切片策略**（按 handler
    **函数体**逐命令切参数、dispatcher 体算公共读取），错误门禁另把这 6 条单列 `unsliced`、
    **不计 `checked`**。现行读数：参数门禁 `86 checked / 3 exempt = 89`、错误门禁
    `80 checked / 6 unsliced / 3 exempt = 89`。负向验证 **5 向全中**（含「跨命令掩蔽必须红」
    这个复发点），见 `M63-ledger-governance.md` §七 与
    `.harness/spike/probe_m63_registry_negative.py`。
    ★ **教训一（这条欠账的成因）**：登记时写的「试算 89/89 全绿、零代价」是**推理**不是**实测**
    —— 照抄登记就动手，等于亲手往门禁里塞 6 条假计数。
    ★ **教训二（比漏扫本身更重要）**：全量门禁里读到的那次 `… = 89 条命令`，是 M63-S1 试改
    **恰好还在工作区**时的**瞬时值**，却被当成稳定真值写进了台账与提交信息
    ⇒ **共享工作区里，一次门禁读数可能混入邻座尚未定稿的实验态**；要引用数字，先确认被测
    脚本自身没被别人改动（`git status <script>`），或直接 `git show HEAD:<script>` 复核。
  - **★ S2/S3 又撞出第四条同族漏检**：`check_error_contract.py` 的判据是
    **单向包含** `returned ⊆ declared`（`returned |= per_command.get(command_id, set())` 后算
    `missing = returned - declared`）⇒ **把某条命令的分派分支整个拿掉，`returned = ∅`、
    `missing = ∅`，门禁照报 PASS**。负向验证里 ⑦ 向（把 `if command_id == "ocr.detect":`
    改成 `… "ocr.detect-lost":`）实测：参数门禁**红**（声明了参数没人读），错误门禁**绿**（空过）。
    ⇒ 「命令从分派器里消失 / 压根没接线」这件事**只有参数门禁看得见**。
    **〔2026-10-14 已修，M63 S7〕**：判据改为**接线哨兵** —— 命令 id 必须能定位到**一个分派点**
    （`if command == "<id>"` 字面量分支，或 `check_param_consumption._command_tables` 从
    **模块级命令表**里收出的 id）；判不出即 `unwired` 报错。登记时给的候选
    「要求 `returned` 非空」**被实测证否**：80 条 `checked` 里 **53 条的 `returned` 本来就是空的**
    （错误码由不带命令字面量的辅助函数返回）⇒ 硬加会造出 53 条假红。
    这一向的负向验证就是 ⑦ 本身（`M63-ledger-governance.md` §九、
    `spike/probe_m63b_error_wiring_negative.py`，含**元验证**）。
  - 计划：`M60-ocr-captcha.md`（S1–S4）。承接维护者「评估下，能否增加 dddd 验证码识别相关指令」；
    拍板三项：**完整档**能力 / 依赖进 **required** / **不做组合指令**。
  - **与打包调研的关系**：`M61-standalone-runner-packaging.md`（纯运行器打包，`planned`）
    本轮先做了「dddd 集成是否打破打包结论」的复核——**不打破，但把体积权衡反转了**
    （见 M61 §4：纯运行器口径下带 dddd 会**比现在带编辑器的完整包还大**），
    并落了一条可执行建议：M60 写 worker 时就把子进程启动方式做成 **exe 兼容形态**
    （`_worker_argv()` 已按 `sys.frozen` 分支），将来打包该处零改动。
  - **排期字段未动**（`active_milestone` / `active_plan` / `active_feature` 仍 M52，沿用上一条先例）：
    M60 是维护者口径下的**插入推进**，是否让它占 active 位待拍板。
  - 已知偏离（详见 M60 §8.3）：~~ddddocr 1.6.1 **没有** `set_charset_range` ⇒ S2 的「字符集收敛」
    接口需重设计~~ 〔**2026-10-14 订正**：能力存在，真名 `set_ranges`，S2 已按真名实现〕；
    `ocr.recognize` 的 `effect.kind` 实取 `pure`（方案稿写的 `read`）。
  - **S4 剩余**：`modelPath` 覆盖默认模型的**判据**；`docs/ocr-commands.md` 用户面文档
    （坐标是**中心**、`confidence` 是**相关系数不是概率**这两条目前只写在 manifest `description` 里）；
    真实滑块图的坐标精度验收（合成图证不了，M60 §9.3 给了机制）；编排层 `resume` 真机路径。

- [x] **里程碑编号口径定案：M48 = 桌面契约一片，M49 = GUI 体验**（`done`，**已拍板**，2026-10-08）
  - **冲突曾存在**：`docs/yingdao-gap-catchup.md` §4 里 M48 = 桌面契约一片（D1+D2+D3）、
    M49 = 系统层 + 新能力立项（E1/D4/E2/E3）；而实际执行的 M49 是「GUI 体验 P0–P3」，
    同号不同内容，且 M48 从未执行。
  - **定案（维护者 2026-10-08 拍板，选「不重编号」）**：**M48 保持「桌面契约一片」原定义**
    ——理由是 2026-09-29 已授权「M48 破戒（locator 可加 path 等字段）」，该授权锚点、
    `M45-editor-ui-l1.md` 的「契约层，M48」引用、`.workbuddy/memory/2026-09-29.md` 的记录
    全部依赖这个编号，重编号会让它们失去锚点。**M49 = GUI 体验 P0–P3**（已落地，不再改动，
    实际执行即成事实口径）。E1/D4/E2/E3 顺延为后续里程碑（编号待排，不占用 M48）。
  - 已同步：`docs/yingdao-gap-catchup.md` §4 表下说明改为定案；本文件 M48 条目去掉「待拍板」。

- [ ] **`classify_offline_reason` 的 `host-not-reachable` 判据与注释不符**（`planned`，2026-09-28
  M40 §4 自挖；本片未顺手改）
  - 注释写的是「扩展加载着**却没端点**」，实现里**根本没有端点这一项**——只要
    `running and extensionLoaded` 就报 `host-not-reachable`。于是「插件装了但没注入」（`extensionInjected=false`）
    与「host 没上线」这两种成因被合并成同一句文案，用户分不清该重开浏览器还是重装插件。
  - 为什么没顺手改：它不是本次报障的现场（M40 已用 ack 判活把用户侧体验与它解耦），而改它要同时
    动判据、文案与既有断言，属独立小片。
  - 证据：M40 任务单 §1.2（本机通道实测 `endpoints:[...]` 存在 + `reason: host-not-reachable`）。

- [ ] **残留 `rpa-core-ext-host.exe` 占着端点**（`planned`，2026-09-28 M40 §4 自挖）
  - 实测 2026-09-28：两个残留 host 进程（8:53 起）持续占着 `rpa_core_ext_*` 端点，导致「端点存在
    但扩展不在」。M40 的 ack 判活已让**用户体验**不受影响（会被判死并如实提示「未响应」），进程侧
    靠 M34 的空闲自杀（30 分钟）收敛。
  - 之所以只登记：它属宿主生命周期，不在本片范围；若后续观察到「残留超过空闲阈值仍不退」，应转
    M34 的机制复查而不是在捕获链路打补丁。

- [x] **「内部切换标签很慢」待维护者指认具体界面**（`done`，2026-09-28 M40 第二轮——**已结案**）
  - 维护者第二轮指认：就是**工作台三个页签**（全仓 `grep QTabWidget` 只此一处；「元素库」是**编辑器**
    的 dock，不是页签）。真正的原因不是页签本身（首次显示实测 5.6 / 15.4 / 8.1 ms），而是第一轮
    `defer_refresh` 把产物扫描**搬到了 `show()` 之后那一轮**，正好压在用户第一下手：三臂实测第一下
    点页签被推迟 **202.3 ms → 8.9 ms**（分片后）。已按根因修，详见 M40 任务单 §10。

- [ ] **运行历史的读取总量没减（冷盘 400 ms 仍是全量读）**（`planned`，2026-09-28 M40 §10 自挖）
  - M40 第二轮改的是「**谁在什么时候读**」（分片，不阻塞输入），**没有减读取量**：`list_runs` 在本机
    157 条运行 / 464 个文件下冷盘 400.2 ms（其中 `open` 自耗 274.9 ms）、热盘 121.7–141 ms。分片把这段
    摊到多轮、输入照常被派发，但用户从启动到「运行状态列全部填上」仍然要等 ~0.3 s（冷盘更久）。
  - 候选做法：按目录 `mtime`/`result.json` 大小做**增量或缓存索引**（只在产物目录变动时重读）。
  - 为什么本片不做：本次报障是「**卡输入**」而不是「填得慢」，且缓存引入失效面（运行产物是**外部**写入
    的目录，`run` 子进程随时会新增），属独立切片，需要先定「谁是失效判据」。
  - 证据：M40 任务单 §10.2（同进程冷→热对 400.2 → 128.2 ms，差异来自文件读取而非解析）。

- [ ] **门禁偶发红：`test_extension_capture_offline_without_endpoint` 间歇失败**（`planned`，待归因）
  - 观测（2026-09-22，M38 S1.2 收口期间）：当天 **5 次全量运行里 1 次**该用例红——
    `pick` 返回 `{'cancelled': True}` 而不是 `{'offline': True}`；其余 4 次全绿。隔离验证：
    单独跑该文件 3 次、只跑 `tests/contract` 2 次、红后全量复跑 1 次（1088 passed / 12 skipped /
    2 xfailed = 1102 项），均稳定绿。
  - 线索：失败的返回体形状与**同一文件前一条用例**打 `/api/capture/browser/cancel` 的响应
    完全一致，所以方向有两个——① cancel 的取消标记跨 session 残留，被下一条用例新开的 session
    消费掉；② 启动瞬间存在**半死的 bridge 端点**（`start` 因此判定为「在线」而不是 offline），
    arm 后端点消失，于是 pick 以 cancelled 收场。当天该次失败前有一次不当的 `taskkill`
    误杀了别的 python 进程，②的可能性因此上升，但**没有复现证据，不下结论**。
  - 为什么要登记：它打在「退出码即门禁结论」这条纪律上——**间歇红最容易被当成无关噪声忽略**，
    而 M38 §4.2 已经证明过「全绿的用例数」与「门禁通过」是两件事。归因前遇到该红，
    请先复跑确认，不要直接改断言放宽（会把真实缺陷一起放掉）。

- [ ] **门禁偶发红：桌面 E2E 记事本切片在整目录运行时失败**（`planned`，待归因；
  **已用干净对照排除与 M38 S2.1 改动相关**）
  - 观测（2026-09-22，M38 S2.1 收口期间）：`RPA_DESKTOP_E2E=1 pytest tests/e2e`（整目录）
    **连跑三次都红在同一处**——`test_windows_desktop.py::test_windows_desktop_vertical_slice`
    （三次进度行都是 `.....F.`，即那三次是**稳定复现**而非随机），而同文件单跑、两两组合、
    本次新增的两个文件单独跑均绿。缺省门禁不含该目录（`--with-desktop-e2e` 才跑）。
  - 取证：pytest 的 `tmp_path` 保留最近三次，失败运行的 `events.jsonl` 还在盘上，配合探针
    `.harness/spike/probe_win32_notepad_slice.py`（含 `--dump <events.jsonl>` 模式，用例本身
    只断言 status、拿不到细节）取出**三个不同失败签名**，全部落在**本次改动未触及的节点**：
    ① `attachMain` / `desktop.win32.attachWindow` → `ELEMENT_NOT_FOUND`
       `details={"title": "无标题 - 记事本", "matchedCount": 0}`。该节点按 title **精确匹配**，
       而 fixture 期望的是**全新未命名**的记事本——怀疑与 Windows 11 记事本「重启恢复上次
       标签页」（标题变成 `test.txt - 记事本`）有关，即**跨运行状态累积**；
    ② `openDialog` / `desktop.win32.menuSelect` 或 `inputPath` / `desktop.win32.input`
       → `EXECUTOR_FAILED` `(0, 'SetForegroundWindow', 'No error message is available')`；
    ③ `attachOpened` / `desktop.win32.attachWindow` → `EXECUTOR_FAILED`
       `Handle <n> is not a vaild window handle`（打开对话框已被 Enter 关掉、句柄已失效）。
    ②③ 都是**真实桌面焦点/时序竞态**，①更像跨运行状态累积。
  - **对照实验（排除与本次改动的相关性）**：从 `HEAD` 建干净 worktree
    （`git worktree add --detach`）并用**同一探针**跑，先确认导入的确是改动前的代码
    （`hasattr(Win32DesktopExecutor, "restore_from_scopes") is False`）。结果：HEAD **14 次红 4 次**
    （①×1、②×1、③×2），本仓库 **14 次红 5 次**（同三款签名）；为进一步排掉「环境随时间漂移」，
    又做**交替 A/B 六轮**（HEAD、本仓库轮流跑）——HEAD 六次红 2 次、本仓库六次**全绿**。
    结论：**既有抖动，与本里程碑 diff 无关**（4/14 vs 5/14 无差别；此前看到的「本仓库红得多」
    是时间聚集造成的假象）。结构上也不该相关：该切片**不走 resume 路径**，本次新增的
    `restore_from_scopes` 在此根本不会被调用，另一处改动只是给 effect 的 `details` 多写一个
    `locator` 键（纯数据）。
  - 线索/候选（**未验证，不下结论**）：① `attachMain` 改按 `processId` 定位（测试侧本就
    `Popen` 拿得到 pid，且下游 `attachDialog`/`attachOpened` 已是按 pid/类名定位），可去掉
    「标题随记事本状态变」这个变量；② `SetForegroundWindow` 返回 0 是 Windows 的前台权限语义，
    可能要在实现层重试或走 `AttachThreadInput`；③ `attachOpened` 前应对句柄做轮询等待。
    **三者修法互相独立，且②③不是用例侧能修的**——先登记，等 M38 S2 真要把桌面通道进 L1
    矩阵时一并处理（届时这片的稳定性就是前提）。
  - 为什么要登记：缺省门禁不含桌面 E2E，**最容易在需要它的时候才发现它抖**；且
    `tests/e2e/test_uia_desktop.py` 的 `force_foreground` 注释早记过「门禁内抖、单跑即过」的
    同类现象，本条可能是同一根因的另一个面。归因前遇到该红，先复跑确认，不要直接改断言或
    放宽 fixture。

> 已完成并移出本清单（2026-09-21）：**两套「可见」口径对齐**——扩展侧已统一为
> 单一严格判定 `isElementVisible`（`opacity:0`/视口外/零尺寸均判不可见），`waitFor` 的
> `count` 与执行前预检**复用同一个函数**，并由 `check_precheck_helpers.mjs` 的反漂移断言
> 钉住（禁止再出现第二份可见性判定）。

- [ ] **M31 GUI 跨平台观感诊断（macOS vs Windows）**（`planned`，诊断型——**先诊断，不写代码**）
  - 计划：`M31-gui-crossplatform-audit.md`
  - 由来：维护者在 macOS 上使用 GUI 后反馈「控件样式、字体大小、控件的显示/隐藏行为与 Windows
    不一致」。**当前是主观感受，不能直接立项**——它可能指向三种成本量级完全不同的根因：
    **H1** 本项目单位混用（改代码，小）· **H2** Qt 平台抽象层太薄（换宿主，中）·
    **H3** 前端自绘成本（重写 Web 前端，大）。三者的处置互相排斥。
  - 已读出的静态线索（**假设，待实测验证**）：
    ① `apply_theme` 用 `QFont(family, 9)`（**pt**），而 QSS 里散落 `font-size: 12/13/14px`——
     **同一界面两套单位**，换算依赖 DPI，两端基准不同；
    ② 候选字体表 **Windows 优先**（`Microsoft YaHei` 排第一），macOS 落到 `PingFang SC`——
     两端**字体族不同**，同字号下字面高度与行宽也不同；
    ③ `canvas.py` 行高是硬编码 **46px**、字号是 **pt 相对偏移**（`pointSizeF() - 0.5`），
     两者比例随平台变；`_GUTTER_ERROR_X = 46` 与 `_ROW_HEIGHT = 46` 数值巧合耦合；
    ④ GUI 全模块 **零平台分派**（`sys.platform`/`darwin` 命中 0 次）——而 `cli.py`/`executors/`/
     `capture/`/`local_transport.py` 都有认真分派（M22 甚至处理了 macOS `AF_UNIX` 104 字节上限）。
     **即 GUI 是唯一没做跨平台分派的模块**，属欠账而非技术选择；
    ⑤ `WindowStaysOnTop` 在 macOS 不保证置顶（层级由 WindowServer 管）、`hide()` 与
     `showMinimized()` 在 macOS 语义不同——这类是**系统约束，换 Tauri 也修不掉**。
  - 交付物：表 A（环境数据，两端各一份）· 表 B（15 项控件观感）· 表 C（8 项窗口行为）·
    表 D（把每条差异打成 `[U]单位` / `[F]字体` / `[Q]皮肤` / `[W]系统约束` 四类）。
    **`[U]+[F]+[Q]` 与 `[W]` 的比例就是「要不要迁 Tauri」的量化判据**。
  - 判据：若绝大多数是 `[U]/[F]/[Q]` → Tauri 收益极低（换壳照样要修，甚至以 CSS 单位问题复发）；
    若 `[W]` 占主导 → Tauri 也帮不上（约束在系统层）。诊断结论直接决定下一个里程碑的形态。
  - 注意：诊断**必须两端同 PySide6 版本**（`>=6.7,<7` 可能装到不同 minor，差异会来自 Qt 而非平台）；
    且必须记录 `devicePixelRatio`——Retina 下 `=2`，本身就能解释一部分「看起来不一致」。
- [ ] **整页/元素截图**（`planned`）——M29 S3 从 `browser.screenshot` 删掉 `fullPage`/`selector` 后
  留下的能力缺口：`chrome.tabs.captureVisibleTab` 只能截可见区，整页要滚动分段拼接、元素要按 rect
  裁剪，都需要在扩展里解码图像（MV3 service worker 无 `Image`/`FileReader`）→ 走 offscreen document
  或 CDP `Page.captureScreenshot(captureBeyondViewport/clip)`；另需处理 sticky/fixed 元素在分段里的重复
- [x] **桌面 `screenshot` 的依赖缺口**（`done`，2026-09-23 M38 S2.3 维护者定案**加 Pillow**）——
  `pyproject.toml` 增 `pillow>=10,<12; sys_platform == 'win32'`；`capture_as_image()` 内部就是 PIL，
  加依赖即修复，两后端正路径真机落盘 PNG（实测文件头 `\x89PNG`）。曾评估的 BitBlt 方案
  （零依赖但要自写 GDI 截屏 + PNG 编码）否决。原 `knownGap` 标记已摘除。
- [x] **桌面 `select` / `getSelectedText` / uia `getText` 的实现缺口**（`done`，2026-09-23 M38 S2.3）
  ——uia `select` 改按列表项 `SelectionItemPattern.Select()`（label/value 按列表项文本匹配；
  读侧是 effect details 的 `selectedItem` 读回——**UIA Select 不触发** WinForms 的
  SelectedIndexChanged，状态回显 Label 不是有效读侧，实测 round5）；uia `getText` 改
  ValuePattern 优先（comtypes 只有 `CurrentValue` **属性**，`GetCurrentValue()` 方法不存在，
  实测 AttributeError）；win32 `select`/`getSelectedText` 按「别静默成功」定案改为**显式
  `EXECUTOR_FAILED`**（details 带 operation）。e2e 两条 xfail 已转正。
- [x] **win32 `select` / `getSelectedText` 的原生消息实现**（`done`，2026-09-23 M38 尾巴 #1）
  ——S2.3 的显式失败只是止血；真正的能力走 `LB_SETCURSEL` / `CB_SETCURSEL` +
  `LB_GETCURSEL` / `LB_GETTEXT`（pywinauto 的 ListBox/ComboBox 包装类已封装
  RemoteMemoryBlock 跨进程缓冲区，**不用自己写 VirtualAllocEx**）。实施要点：
  - `_find` 拿到的元素**自动包装**成 `ListBoxWrapper` / `ComboBoxWrapper`（pywinauto 的
    `windowclasses` 正则里就写着 `WindowsForms\d*\.LISTBOX\..*`），直接
    `element.select(...)` 即可，不必手工构造包装对象。
  - **读侧必须显式取索引再判 `>= 0`**：`selected_text()` 内部是
    `item_texts()[selected_index()]`，无选中时 `CB_GETCURSEL` / `LB_GETCURSEL` 返回 -1，
    Python 负索引会把它静默变成**最后一项**（实测不加判断时 ComboBox 回 `'three'`、
    ListBox 回 `'gamma'`，加了才是空串）。
  - **一处原判断被实测推翻**：旧注释写「原生消息同样**不触发** `LBN_SELCHANGE`」——
    原生消息本身确实不发通知，但 pywinauto 的 `select()` 在设完 curs 之后会
    `notify_parent(LBN_SELCHANGE / CBN_SELCHANGE)`（post 一个 WM_COMMAND），
    所以**走包装类的实现会让 UI 真的反应**：实测 `listStatus` 逐步
    `none → list:1:beta → list:2:gamma → list:0:alpha`。这比 uia 侧强（那边的
    `SelectionItemPattern.Select()` 确实不触发 SelectedIndexChanged）。
- [ ] **`desktop.win32` 的 `className` 定位字段名不副实**（`planned`；`controlId` 部分已由
  M38 S2.3 修复，见下）
  - ~~`control_id` 的过滤完全不生效~~（**已修**，S2.3：`_find` 拿到 descendants 后按
    ElementInfo 的 control_id（GetDlgCtrlID）手工补滤——pywinauto 的 children 只读
    class_name/title/control_type，`control_id` 被静默忽略；且包装元素上的 `control_id`
    在 0.6.9 是 deprecated **方法**而非属性，必须走 `element_info.control_id`。用例表以
    「错误 id 排除 title 命中」负路径钉住，停用补滤该行即红，负向验证已做）
  - **判因订正（2026-09-23 尾巴 #1 取证时实测）**：本节此前写 `className` 的哈希段
    「随编译产物变」——**错**。它既不是产物级也不是应用级，而是**机器 + 运行时级常量**：
    实测同一 exe 连跑 3 次、同路径重编译、不同路径/文件名重编译、纯注释改动、真实 IL
    改动（改控件文本）——五轴下哈希段全部恒定；另一个**完全不同的** WinForms 程序拿到的
    也是同一段 `34f5582_r8_ad1`（探针 `.harness/spike/probe_win32_stability.py`、
    `probe_win32_classname_rebuild.py`、`probe_win32_classname_content.py`、
    `probe_win32_classname_other_app.py`）。换机器或换 CLR/WinForms 版本会变，所以仍
    不能硬编码进仓库，但它不是「每次编译都变」。
  - 另一处相应订正：`control_id` 的漂移粒度是**每次进程启动**（同一个 exe 连跑三次拿到
    三个不同值），不是「每次编译」。
  - 真正的麻烦不是「哈希会变」，而是**类的可区分性太粗**：两个 Edit 撞同一个类名，且
    「无窗口文本」的控件（ListBox / ComboBox）在 win32 侧**只能**靠 className /
    controlId 定位——这正好把尾巴 #1 的新能力和它绑在一起（不解决本条的**可用性**，
    尾巴 #1 的能力在实践中够不着）。
  - 出路（**已拍板：选 ③，2026-09-23，已实现**）：① `className` 改**子串/包含**匹配
    ——否决（治不了「用稳定前缀跨机器筛选」的需求）；② 按 `GetClassNameW` 精确化文档口径、
    保持现状（用户必须粘贴含哈希的完整串，跨机器失效）——否决（只是描述现状）；
    **③ 新增 `classNameRe` 字段（动 manifest 契约）——采用**。
  - **实现落地（M38 §1.16）**：`classNameRe` 与等值 `className` **互斥**（等值 vs 正则两种
    语义，同给报 `INVALID_INPUT`），两后端 + 三处 manifest + i18n + 契约测试 + 各 3 条变体。
    模型层 `DesktopLocator.require_identity` 与执行器前置检查双落地；`ValidationError`
    显式映射 `INVALID_INPUT`（原会被 catch-all 吞成 `EXECUTOR_FAILED`）。uia 侧 exact +
    `classNameRe` 走 EnumWindows（`FindWindowW` 只收字面类名）。**该条从「可用性缺口」转正：
    无窗口文本的控件现在能用稳定前缀定位了。**
  - **测试侧**：L1 驱动仍按运行期读回的完整类名注入 `{listBoxClass}` / `{comboBoxClass}`
    占位符（换机器照样跑）；新增的正则变体判据用**实测类名**写——主窗口实测
    `WindowsForms10.Window.8.app.0.34f5582_r8_ad1`（比子控件**多一段窗体序号 `.8`**），
    所以正则写 `WindowsForms10\.Window\.[0-9]+\.app`（探针
    `.harness/spike/probe_win32_target_classes.py`）。
  - **注意**：`title` 是好的（它比的是控件窗口文本，实测 `Submit`/`Count`/`note-ready`
    都唯一命中），别一起误删。
- [ ] **`desktop.getWindowList`：枚举被拒时静默返回空列表**（`等复现`，2026-09-23 维护者
  拍板**不改代码**——见任务单 §1.16 末节）
  （「声明与实现不一致」部分已由 M38 S2.3 修复——`getWindowList` 已从
  `_no_session_commands` 名单移除，声明对齐实现：它需要会话，两后端同改）
  - 静默空列表：本命令走 pywinauto 的 `uia_element_info._get_elements`，那里
    `except (COMError, ValueError): return []`——全桌面枚举被 COM 拒绝时**返回空列表而不是报错**
    （实测的 `0x8001010d` = `RPC_E_CANTCALLOUT_ININPUTSYNCCALL` 就是这条路径，pywinauto 内部吞掉、
    进程继续；注意 pytest ≥5 默认的 faulthandler 会把它渲染成 `Windows fatal exception`，**那是
    噪声不是崩溃**）。于是「枚举失败」与「本机真没有匹配窗口」在 outputs 上完全同形。
  - 现状：已用 `expect.outputListContains`（锚点是靶子窗口标题）把两后端 8 条正路径从形状断言
    变成真判据；探针 `.harness/spike/probe_desktop_window_list.py` 连跑 8×2 次枚举**没撞上**
    （本机稳定 11 / 13 项），所以登记的是「路径存在、本轮未复现」。
  - 可选加固（未定）：枚举失败时**区分**「空」与「被拒绝」，或对 COM 拒绝做一次短重试
    （M7 对同类 `RPC_E_SERVERCALL_RETRYLATER` 已有处置先例）。**S2.3 追记（2026-09-23）**：
    四驱动连跑时 uia 侧 `getWindowList` 前两条出现过**一次** `Desktop operation timed out`
    （15s 默认操作预算被全桌面枚举冷启动吃满；单跑与复跑均过、win32 侧从未红）——
    候选修法多一条：给 `getWindowList` 的 schema 加 `operationTimeoutMs`（需动契约，与
    上面的「区分空与被拒」一起做产品决策）。
  - **拍板（2026-09-23，M38 §1.16）：等复现，不改代码。** 维护者定案——无可复现输入时
    预先改产品代码只能靠猜：把「枚举被拒」改成抛错，反而可能把「本机真没有匹配窗口」
    误判成失败（两态在实现侧同形）。保留上述观测证据，**复现后按当时的现场再决策**
    （届时优先做的仍是「区分两态」，`operationTimeoutMs` 作为独立候选）。
- [x] **两个死参数的处置**（`done`，2026-09-22 维护者定案**删除**，M38 S1.1）——删除「声明」
  而非「能力」：两项从未被消费过（`closeTabs` 的路由由会话绑定的浏览器决定、扩展的
  `tabs.waitLoad` 只收 `tabId`/`timeoutMs`），删掉后行为不变、`KNOWN_DEAD_PARAMS` 已清空
  （台账机制保留给 S2/S3）。对标文档同步更正：影刀「等待网页加载完成」本身也只传
  网页对象 + 超时，故与影刀的差距**没有**扩大
- [ ] **技术路线（ADR 0016）**：GUI 为唯一主力形态——新增能力优先落 GUI；Web 编辑器（devserver）
  `devserver/static/` 冻结演进（不删除、不再补齐 GUI 已有能力）
- [ ] UI、DSH、MCP、调度器和安装器集成（`planned`）——见远期任务

- [ ] **QProcess 型 GUI 用例在「全量套件跑完后」会 30s 超时**（`planned`，2026-09-28 M41 收口实测，
  S4 轮订正描述）
  - 现场：`tests/contract/test_gui_command_matrix.py::test_panel_streams_jsonl_into_rows` 与
    `::test_shutdown_kills_running_child`，两条各有 **30s 固定超时**（分别等「子进程出第一行结果」
    与「子进程起来」）。**红窗内**整文件跑 62–72s → `2 failed`；**红窗外**整文件 4.5–6.2s 全绿。
  - **红窗怎么来的（S4 轮实测，可复现）**：门禁**前**单跑那两条 = `2 passed in 1.25s` →
    跑完一次全量门禁（292s）**后立刻**单跑 = `2 failed in 62.21s` → 再隔几分钟单跑 =
    `2 passed in 1.27s`。⇒ **「跑完一次全量套件」本身就把这两条推入红窗**，随后自行恢复。
    与上午的对比一致：上午 `FULL GATE PASSED` 那轮全量 **177s**，现在 **292–330s**——
    套件变慢与这两条变红**同现**。
  - **不是 M41 改动引入**（对照实验）：把 `app.py` / `capture_float.py` 还原到 HEAD 再跑同组合
    → 同样 `2 failed, 111 passed in 94.14s`；且 pytest 总数 `1203 = 1202 + 1`（本轮新增判据全绿）。
  - **已否证的机制（后人别重走）**：① **不是「子进程启动慢」**——红窗内实测
    `.venv/Scripts/python.exe -c pass` = 0.82–0.93s、`node -e 0` = 0.66s、
    `uv run python -c pass` = 1.32s，`rc` 全 0；② **不是调用口径**——
    `.venv\Scripts\python.exe -m pytest` 与 `uv run pytest` 同绿同红；③ 已排除并发、
    `%TEMP%` 累积、随机顺序插件（未安装）、pytest 版本；六轮二分一度指向
    `test_browser_precheck.py`，但**它自己只花 1.12s**（同一份会话里当过 64s 的「受害者」）；
    `PYTHONPATH` 与 `tests.commands.desktop_harness` 的 import 也被怀疑过，**补了空对照插件后
    同样被推翻**。**教训（2026-09-28 最大一条）**：这条红/绿**随时间开合**，任何「单次实验的
    相关性」都不成立，必须带对照。
  - **S5 轮再否证三条（2026-09-28，都带对照）**：
    ① **不是沙箱删除守卫**（这是首轮与 S4 轮一直挂着的机制）——`sitecustomize.py` 的
    `_check_bulk_delete_guard` 确实「每删除一次就起一个 Node 进程」（阈值
    `CODEBUDDY_SAFE_DELETE_BULK_THRESHOLD=50`，`.lock` 目录锁 2s 超时），但用
    `CODEBUDDY_TOOL_CALL_ID`（守卫的唯一开关）做 **A/B 交替**实测：守卫开 `4385 / 4650 / 5307 ms`
    vs 守卫关 `4510 / 4605 / 5140 ms` —— **无差别**。
    ② **不是进程启动 / 导入 / 收集**：同一窗口内 `python -c pass` = 166–281 ms、
    `import rpa_core.gui.app` = 1004 ms、`pytest --collect-only` = 792–836 ms，**跑完 209s 全量套件后
    依然如此**。
    ③ **不是 Qt 初始化**：`QApplication([])` + import PySide6 = **97 ms**，20 个 QLabel 建+show = **1 ms**。
    同时**不是纯 CPU**（20×(5×10^5) 求和 = 116–223 ms）⇒ 五层基线全稳，慢的是**测试执行期**的某个
    等待路径，不是「机器整体变慢」。
  - **同一份代码、同一条命令的实测分布（S5 轮）**：32 项捕获判据 `3.40s / 4.45s / 4.92s / 5.37s /
    6.73s / 159.6s`；全量套件 `177s / 209s / 292s / 314s / 330s`。**159.6s 与 209s 这两笔否掉了
    S4 轮那条「跑完全量套件就会进红窗」的规则**——这次跑完 209s 的全量后，捕获判据仍是 4.4s（未进红窗）。
    ⇒ 准确表述只能是「**存在会开合的宿主级窗口，且不由仓库代码决定**」，**任何单次测量都不足以归因**。
  - **下一步方向（不在本轮范围）**：用**守候探针**
    `.harness/spike/probe_slow_window_sentinel.sh` 抓窗口——循环探测到金丝雀（这两条）变红，
    同一轮里把五层耗时（CPU / 进程启动 / 收集 / Qt 初始化 / 测试执行）一并记下，判定慢落在哪一层。
    （2026-09-28 首轮守候 25 轮全绿、未抓到窗口 ⇒ 该瞬态**出现频率不高**，需要更长守候或
    在门禁进程内直接埋点。）
  - 候选做法：把「等子进程起来」与「计时」分开（先等起来再开始计时）；或按机器负载自适应超时。
    **但不许用「放宽断言」消红**——那会把真实缺陷一起放掉（M41 §5.2 的既定口径）。
  - 证据：M41 任务单 §5.2（首轮）· §5.3（S4 轮订正）· §5.4（S5 轮三条否证 + A/B 对照）。

- [ ] **参数 Python 模式的「运行前校验」缺口**（`planned`，2026-10-13 立）
  - 起因：维护者跑 `xiaohongshu` 流程报 `SCRIPT_FAILED · 节点 n1` /
    `Python expression failed in field 'value': NameError: name 'www' is not defined`。
    归因 = **用户数据**：n1（`data.setVar`）的 `with.value = "www.xiaohongshu.com"` 被标了
    `_exprModes: {"value": "python"}` ⇒ 编排器把该字段交子进程求值，而 `www.xiaohongshu.com`
    是「`www` 的属性链」⇒ 根名未定义。**不是 M58/M59 引入**：`_probe_xhs_bug.py` 六项实测
    （不传模式不会凭空造 / 普通态输入文本不置 python / 点 Py 可撤销无粘滞 / 界面只照实读文件 /
    文件里只有 n1 是 python / 按钮与标签间有 26px 空隙不存在误触）。
  - **缺口本身**：`www.xiaohongshu.com` 在 Python 里**语法完全合法**，所以面板不报错、也不拦
    「应用参数」，一直到运行期才炸。叠加 M58 的「切到 Py 时**首次继承**内容」⇒ **切模式后内容
    一字不变**（只有按钮底色由灰变彩），用户很难察觉自己已进 python 态——本次事故正是这条路径。
    即：**从「点错一下」到「运行报错」之间没有任何一道拦网。**
  - 候选（从轻到重，均未开工）：(a) python 模式编辑器加 placeholder + 更醒目的模式标识；
    (b) 点「应用参数」时对 python 字段做 `ast.parse` 编译校验（只抓语法错，抓不到本次这种）；
    (c) 再用 `ast` 检查表达式里的 `Name` 节点是否都在已知变量集合（流程入参 / 输出别名 /
    `x-var-write` 目标 / 内置作用域）里 ⇒ 能在**应用时**直说「`www` 不是已知变量」。
    (c) 必须与运行期 `python_worker` 的 `namespace` **同源**，否则会造出**假拦网**。
  - 佐证：`.workbuddy/memory/2026-10-13.md` §二十六（诊断方法、实测数字与结论已全量抄录；
    该轮的一次性只读探针 `.harness/spike/_probe_xhs_bug.py` 按 `/_probe_*` 约定不入库）·
    `workers/python_worker.py:209`（报错文案来源）· `gui/param_form.py::_swap_expr_slot`（切模式继承内容）。
  - 明确不动：**不改维护者的 `workflows/xiaohongshu/workflow.json`**（他选择自己在界面上点掉
    n1 的 Py 开关）；**不动运行期求值语义**（子进程隔离执行是本条的前提，不是问题）。
  - ★ 补（2026-10-14）：(c) 要的「已知变量集合」现在有了权威函数——`compiler.visible_scope`
    （按**当前节点**算可见范围，见下一条）；开工时从这里取，别再各写一份。

- [ ] **Web 的 `${` 补全仍列全流程的 `steps.<节点id>.outputs.*`**（`planned`，2026-10-14 立）
  - 形状与「变量可见范围」（同日落地）**同类**：`app.js::computeReferencePaths` 的自动路径部分
    遍历全流程收集 `steps.*`，而编译器对**前向**引用同样拒绝
    （`Unknown or forward step reference`）⇒ 菜单给出编译器不放行的选项，只是它列的不是「变量」。
  - 本轮**只收口了用户变量**：`visibleScopeAt` 给出「别名/赋值目标」+ 词法内的 `loop.*` / `err.*`
    三类判定，`steps.*` 未动——要收口它得让同一条遍历再吐一个「该节点之前出现过的节点 id 序列」，
    影响的是 fx 浮层的「内置作用域」分组与 `${` 补全候选两个消费面。
  - 相关：`compiler.visible_scope`（可见范围的权威函数，2026-10-14 新增）·
    `docs/manifest-param-config.md` ④ 的追加说明 · 判据在
    `tests/contract/test_variable_scope_visibility.py` + `scripts/check_scope_visibility.mjs`。

- [ ] **`browser_viewport_in_window` 把「横向 chrome」当边框用，左侧竖排标签栏的窗口算出负的视口原点**（`planned`，2026-11-19 实测）
  - **现象**：真机窗口 `outerWidth/innerWidth = 1607/1299`、`outerHeight/innerHeight = 922/862`
    （`GetWindowRect` 给出 `[44,-1014,1651,-92]`，Edge **左侧竖排标签栏** + 8px resize border），
    `browser_viewport_in_window` 算出 `border=(1607-1299)/2=154`、`origin_x=154`、
    `origin_y = 922-862-154 = **-94**`。负的 `origin_y` 意为「视口顶在窗口顶之上」，
    任何按它换算的窗口图裁剪都会整体**偏上 94px、横向偏右 146px**。
  - **成因**：函数把 `(outerWidth-innerWidth)/2` 当成**边框**，并把同一个数**同时用在两轴**
    （`origin_y = oh - vh - border`）。对称窗口下它恰好是 8px 因而看不出问题；一旦横向 chrome
    不对称（Edge/Chrome 左侧竖排标签栏、左侧停靠的侧边栏），这个数变成「侧栏宽度的一半」，
    两轴一起被污染。docstring 里「左右对称、跨窗口稳定」那条前提只在无侧栏窗口成立。
  - **影响面**：`screen_shot.py:550` 与 `:798` 两条**窗口图**腿（元素缩略图的 browser 路径）；
    视口图那条腿走 `viewport_box_in_image`，不受影响。目前缩略图优先走视口图，所以是
    「特定窗口形态 + 退到窗口图」才发作的暗坑，**不是必现**——这也是它一直没被发现的原因。
  - **判据缺口**：`tests/contract/test_screen_shot.py` 的 `REAL_VIEWPORT` 是 `ow-vw=16` 的对称
    窗口，**这个形态永远覆盖不到**（与 §2 那四类门禁盲区同形：判据绿 ≠ 覆盖到了真实形态）。
  - **候选**（从轻到重，均未开工）：(a) `origin_y` 不再复用 `border`，改用**下边框**独立常量
    （Windows resize border 实测 8px）⇒ 负值消失，横向仍偏；(b) 检测**非对称 chrome**
    （如 `ow-vw > 24`）时**返回 `None`**，宁可不出窗口图也不给错图（与「缺 `outerWidth` 时返回
    `None`」同一条既有取向）；(c) 窗口图这条腿整体退场，统一走 `captureVisibleTab` 的视口图——
    M107 探针已验证视口图能直接裁出元素模板、并能在另一图源里匹配回来，`origin` 这个概念随之
    消失，代价是多一次页面截图。
  - **佐证**：`.harness/spike/probe_m107_trusted_click.py`（`windowFacts.chromeImplied` 与
    `geometry.viewport` 都打进报告，复现只需跑一次）· `.workbuddy/memory/2026-11-19.md`。

## 远期任务

- [ ] **AI 按自然语言生成流程（设计期）**（`planned`）——自然语言 → 流程草稿 AST（catalog 命令 +
  元素资产引用 + 变量别名）→ compiler 静态校验 + M28 预检 → 用户在 GUI 审阅后保存；**运行时
  永不生成代码**（规则 6）。调研结论：jev 的**模型**价值低（托管付费、浏览器通用动作空间、无
  流程 AST），但「受限动作空间 + 观测表 grounding + 执行前校验」的模式价值高；详见
  `docs/element-self-healing-plan.md` §6
  - **2026-11-05 进展**：生成侧的两个前提件已落地 —— ①`rpa-core catalog --view agent` 把 89 条
    manifest 投影成 80 条语义卡片（参数契约 / 元素参数 / 输出键 / 跨字段约束 / 三份契约说明）；
    ②`workbuddy-suite/skills/workflow-studio/references/assembly.md` 把组装规范抽成**宿主无关**
    文档（节点形状 / 三套数据流语法 / 元素引用 / 编译器兜不住什么）。已用「照卡片写流程 + 真跑」
  实测一轮（`workflows/ai-baidu-top5`、`.harness/spike/probe_{datachain,control,expr}`），
  结论：卡片决定「选什么命令、传什么键」，组装规范决定「怎么拼、数据怎么流」，两者缺一不可。
  - **2026-12-17 立项**：ADR `.harness/adr/0028-ai-workflow-builder.md`，任务单
    `.harness/tasks/M139-ai-workflow-builder.md`（插入推进，不改既有 active_*）。S1 契约与生成、
    S2 授权与补全均先做离线纵切片；S3 才接真实 Provider、GUI 与实机验收。普通搭建一次范围授权、
    关键行为先对齐、提示/截图绑定目标页、元素生成时使用中文语义名。
  - **验证欠账**：前置截图/提示改动有定向 JS 与负向证据，但全门禁被安全策略拦截未跑成，
    不记通过；恢复后优先补跑。
  - **S1/S2 已落地**：`ai_assist` 契约/假 Provider/真实校验与 Grant/Scope/搭建状态机完成，
    25 条契约测试、ruff、architecture、tasks/docs/ledger 全绿；四组负向精确红后 md5 还原。
    S3 Provider 适配器、Kimi/DeepSeek 环境预设与本地配置（`ai_assist.local.json` 已 gitignore）
    完成 12+15 条传输替身测试，`ai check-provider` 可验连通且不回显密钥；
    S3 有界探索 11 条：每轮单候选/后置谓词/预算/视觉转捕获/坐标拒绝，负向两刀还原；
    S3 运行证据 8 条：按 session/tab 绑定、流程/节点/元素名、URL 脱敏、失败留证，负向两刀还原；
    S3 草稿审阅与原子保存：review.py 有界修复/节点 diff/元素资产门禁，PPX 顶栏 AI 入口与审阅弹层，
    aiDraftPreview/aiDraftApply 以路径+base sha 重查、临时文件+os.replace 原子替换，4+6 条 pytest
    与 5 条 UI 判据、三刀负向红后还原，合计 77 条测试绿，vite 产物已重建。
    真实模型现场探索与扩展横幅接线已完成：横幅把流程/节点/会话名按白名单脱敏后按 tabId 定向显示
    （11 条 JS 判据+7 条 pytest、三刀负向还原）；现场探索用真 DeepSeek 跑通并暴露三处真实校验缺口、
    补 prompt AST 骨架与引用规则后产出 needs_capture 合规草稿，证据脱敏落 _sandbox。
    真实浏览器适配器 `LiveBrowser` 已落地（显式 tabId、语义名→selector.css、waitLoad 落定、
    错误归一，16 条测试+三刀负向还原），并在在线 msedge 通道对本地测试页新建/关闭独立标签页
    真跑通 open→input→click→read→screenshot（证据脱敏、无 token）；编辑器尚未接现场搭建/探索入口。
    真机观察探针复现「后台标签页 viewport 截图抓到前台页」真缺陷，已修 background CDP 视口截图
    （captureBeyondViewport+clip(scale=dpr)、扩展升 0.18.0、S14 判据与两刀负向）；横幅因浏览器内
    扩展是旧构建未重载未显形，重载 edge://extensions 后待复核。
    **重载后真机复核双过**：扩展 0.18.0 时 live_observe_probe 以 MutationObserver 取证，
    横幅含流程/节点/元素/会话且只在目标 tab、命令后清除；后台 A 截图中心红页、B 保持前台。
    live_build_probe 回归 5 证据；DeepSeek 复测 check-provider ok、现场探索 needs_capture。
    **对话式编排**：aiDraftMessage 累积补充重生成（同 draft 就地更新）、aiDraftRevalidate 本地
    清捕获项（不调模型）；审阅面板改消息流、未决项分「待捕获元素/待确认信息」，应用到流程仍
    只在 ready 可用；后端 4+Provider 1 条、UI 判据 7 条、三刀负向还原，vite dist 已重建。
    **对话 Agent 化**：助手卡片头、等待状态卡（阶段+耗时+动态圆点）、逐条「回复这条」预填、
    回车发送；提示词未决项收敛为最多 6 条可答问题；UI 判据 9 条、两刀负向还原。
    **纯对话形态（chat-demo）**：单一输入框 sendAiChat（首轮 preview/后续 message）、自然语言
    摘要+折叠详情、新对话按钮、应用后自动 resetAiChat；UI 判据 9 条、两刀负向还原。
    **真流式+右侧聊天侧边栏**：Provider.stream 真 SSE（实测 819 字符返回 319 delta），后端
    aiDraftStart/aiDraftPoll 增量轮询；前端右侧 aiSidebar、流式过程卡，应用/重校验/回复全部
    改为对话内选项卡；Provider 2+后端 3 条、UI 判据 8 条全过，三刀负向还原。
    **批量交互（2026-12-18）**：确认问题表单一次提交全部回答、捕获元素状态徽标+统一重校验、
    侧边栏加宽 560px；UI 判据 8 条全过、三刀负向还原。
    **草稿批注（2026-12-18）**：未决项按元素/节点/目标归位、批注下就地回答并统一提交，
    有批注默认展开；UI 判据 9 条、两刀负向还原。
    **选择题卡片+提问前探页（2026-12-18）**：ClarifyQuestion 契约（未答即 needs_clarification）、
    卡片点选/自定义统一提交；page_probe 真实只读探页进 prompt、首轮探后续复用；真机探针通过；
    UI 判据 10 条、四刀负向还原。
    **AI 滚动能力接线（2026-12-18）**：既有 `browser.scroll`/`getScrollPosition` 加入 AI 白名单，
    提示词明确首屏不足/滚动加载必须用 scroll；34 条契约+23 条滚动 L1、两刀负向还原。
    **AI 配置 GUI（2026-12-18）**：首页双入口，12 类 Provider 预设+密钥遮盖+连通测试，对话共用
    注册表；ADR 0028 §1.1 明确轻量客户端非 LangChain、OpenAI SDK/LiteLLM/LangChain 路线对比；
    三刀负向还原，DeepSeek 实测成功。
    **LangGraph 设计期 pilot（2026-12-18）**：可选 agent extra，SQLite interrupt 跨进程恢复，
    探页/草稿不重复、hash 稳定；2 测试+两刀负向还原。未接 GUI/真实模型/正式运行，DeepAgents 未引入。
    **LangGraph GUI 主对话（2026-12-18）**：start/poll 已迁图并接真实 DeepSeek，SQLite 恢复补充/
    重校验/应用，第二进程续聊成功；20 契约+两刀负向还原。preview/message 仅留兼容 RPC。
    **DraftInterrupt（2026-12-18）**：继承 HumanInterrupt，标准四操作+draft_id/review 扩展，
    兼容字符串 resume；2 测试+裸字典负向还原。
    **PPX 迟到回执（2026-12-21）**：页面刷新后旧 value_id no-op+debug，当前回调异常不吞；
    3 判据+负向复现还原，vite 重建。
    **网页探页授权（2026-12-21）**：PageProbeInterrupt→授权→只读探页→生成，首轮/新 URL 都触发；
    未授权零探页零模型，授权卡列 URL/范围，SQLite 恢复；49 测试+12 UI+两刀负向，真 DeepSeek 实测。
    Kimi 检查实测 `missing_credentials`（缺 key，未泄密），真调仍阻塞；`check_all.py` 重跑输出末尾
    FULL GATE PASSED（外层工具仍报安全策略拦截）。
    **仍欠**：雪球/小红书实机验收需真机浏览器+站点登录态+占机操作，当前环境不具备、未执行；
    可复现步骤：装扩展→登录站点→`rpa-core run` 两流程→核对输出 JSON/截图/页内横幅绑定目标标签页。
    `check_all.py` 输出 FULL GATE PASSED（1846 passed/20 skipped/2 xfailed），外层工具仍报安全策略拦截。
- [ ] 后台标签页焦点模拟（`planned`，**待证**——影刀无此设计且我们无 CDP；仅当后台标签页
  可靠性成为实际问题时再评估）
- [ ] 画布缩放 / 缩略导航（`planned`——树形画布长流程纵深远超影刀自由画布；M23 切片外）
- [ ] 节点禁用/启用（`blocked`——需 AST 增加 `disabled` 字段，属后端契约扩展，不单是 GUI）
- [ ] Web 编辑器前端化暂停/继续（`planned`——M21 只做了 PySide6 GUI；ADR 0006 §6 的
  通道对齐要求未落到 devserver HTTP 端点与 `static/app.js`）
- [ ] 主题切换入口（`planned`——QDarkStyle 深浅 palette 已在依赖，`apply_theme` 固定浅色）
- [ ] 窗口布局记忆（`planned`——dock 开合/宽度 QSettings 持久化）
- [ ] 元素捕获后截图缩略图（`blocked`——待捕获链路具自动截屏能力；M19 切 C 同源）
- [ ] 编辑器元素截图灯箱 + 上传 + 缩略图（`blocked`——待捕获链路具自动截屏能力；M19 切 C 后置项）
- [x] **元素「校验」按钮语义错位：GUI 侧只做结构校验，文案却像活体验证**（`done`，2026-09-23
  M39 ① 取处置②「对齐 Web 侧」；元素捕获链路调研发现）
  - 现状：GUI `app.py:_verify_element` → `model/capture.py:selector_errors()`，只判「browser 有
    非空 css / desktop 的 locator 是合法 JSON」，**完全不查页面**；状态栏文案「元素 X 校验通过」，
    按钮 tooltip 无限定语。
  - 对照：**Web 侧同一能力已澄清**——按钮字符「验」+ `title="结构校验"`，devserver
    `verify_element` 返回 `note`:「结构校验；活体验证（命中数）需在捕获会话内完成」。
    → 两形态口径不一致，且 GUI 是弱的那一侧。
  - 为什么算缺陷：影刀的「校验元素」是**活体**的（点击后页面高亮闪烁、报「没有找到任何元素」/
    「已经找到元素」）。从影刀迁来的用户点「校验」看到「通过」，会以为元素在当前页面定位得到，
    实际只证明 JSON 合法——**「以为校验了、其实没校验」正是本项目最在意的静默错误**。
  - **实装（M39 ①）**：按钮文案 `校验` → `结构校验` + tooltip 写明「不连接页面，活体验证在
    捕获时完成」；状态栏消息改成「结构校验通过（仅校验结构与 selector，未验证页面命中）」。
    判据钉在**限定语**上（不只是「包含校验通过」），负向验证 2 处注入各自精确变红。
  - **处置①（做活体）仍未做**——能力已存在（内容脚本动作路径里就有命中数 + 预检），缺的是
    通道：`_capture_element` 在对话框弹出前就 `session.close()`。见 `M39-element-editor.md` §5.1。
- [x] **ElementDialog 不展示已捕获的 candidates 与语义特征（有数据、无界面）**（`done`，2026-09-23
  M39 ②；元素捕获链路调研发现）
  - 现状：`content.js:buildDescriptor` 捕获了 `selector.candidates[]`（含每条 `matchedCount`）与
    `metadata` 的 `role`/`accessibleName`/`placeholder`/`label`/`containerText`/`url`/`title`；
    而 `gui/element_panel.py:_metadata_text` 只展示 tag/id/classes/text/rect（desktop 另加
    controlType/automationId/windowTitle），Web 侧同源（`static/app.js` 的 `metaEl`）。
  - 已确认是**有意**保留不展示（`element_panel.py` 与 `static/app.js` 两处注释都写「selector 里
    还有界面上不展示的键（捕获时收集的 candidates 备选定位），重建会让用户编辑一次就把它们静默
    抹掉」）——即**保住数据**解决了、**暴露数据**没做。
  - 代价：用户不知道自愈能力存在、无法查看/干预候选顺序；`accessibleName`/`label`/`containerText`
    本是「命中多个时人工消歧」最有用的信息，收集了却看不到。
  - **实装（M39 ②）**：确认框加只读候选区块（kind + selector + 实测命中数，`>1` 标「不唯一」）
    与语义特征/页面指纹行；`matchedCount` 缺席如实写「命中未实测」。**同时实测补上一个漏展示**：
    桌面 metadata 的 `className` / `name`（`className` 是 win32 侧定位无窗口文本控件的唯一手段、
    也是 `classNameRe` 的输入）。刻意**不展示** `windowHandle`/`point`（运行期值，摆出来会诱导
    用户粘进 locator）。展示是只读的，写回仍是「以原 selector 为基底覆盖一个键」，candidates 原样保留。
  - **两端同步（M39 收尾，2026-09-23）**：Web 侧 `static/app.js` 的同源展示也补上了——只读区块
    改走新增的纯函数区（`element-display-helpers` 锚点），两端 **17 个字段标签逐字相同**（契约
    测试钉死），渲染行为由 node 门禁 `scripts/check_element_display_helpers.mjs` 按真实捕获载荷
    验。不再存在「同一个元素两端显示不同事实」。
  - **后续（M39 ③）**：候选从「只能看」变成「可选中提升为主定位」（GUI 已做；Web 侧见下一条）。
- [ ] **元素编辑器的 Web 侧未同步（③ 只在 GUI 落地）**（`planned`，2026-09-23 M39 收尾）
  - 现状：GUI 有离线元素编辑器（`gui/element_editor.py`：候选**提升**为主定位 + 桌面 locator
    **字段勾选** + **就地**结构校验）；Web 侧 `openElementDialog` 仍是「selector 单行输入 +
    桌面 locator 手写 JSON」，与捕获确认框共用一套简化界面。
  - **卡点只有一个：草稿校验通道**。GUI 的就地校验直接调 pydantic 模型（`DesktopLocator`），
    浏览器侧够不着。要在 Web 上做同一个「改 → 校验 → 再改」回路，只有两条路：① 加一个
    **不落盘**的草稿校验端点（如 `POST /api/workflows/{flow}/elements/validate`，复用
    `selector_errors` / `_validate_element_document`）；② 在 JS 里再抄一份规则——**② 直接违背
    本项目既有的「判据权威唯一、两套规则必然漂移」结论，不建议**。即「要不要新增这层 HTTP
    接口面」需要维护者拍板，**未擅自决定**。
  - 其余部分落地成本不高：候选提升、按 backend 分的字段集（uia: controlType/automationId/name；
    win32: title/className/classNameRe/controlId）都是纯客户端逻辑，且字段集与执行器消费面的
    一致性可以照 GUI 那条**自维护判据**（AST 扫 `locator.<字段>` ↔ 界面字段表）同法钉死。
  - 参考：`M39-element-editor.md` §6 / §7。
- [ ] **`menuPath` 作为 locator 身份字段：声明与实现不一致**（`planned`，2026-09-23 M39 ③ 实测发现）
  - 事实：`grep -o 'locator\.[a-z_]*'` 逐个核过——**两个执行器都不读 locator 里的 `menuPath`**
    （`desktop.py::_find` 读 automation_id/control_type/name；`desktop_win32.py::_find` 读
    title/class_name/class_name_re/control_id/found_index）。`menuPath` 只作为
    `desktop_win32.menuSelect` 的**命令输入**被读。
  - 为什么算缺陷：`DesktopLocator.require_identity` 把 `menu_path` 算作 **win32 的合法身份字段**
    → 可以写出一个「模型校验通过、执行器永远找不到」的 locator，且没有任何地方报错。
    与 M38 查处的那批「声明与实现不一致」同类。
  - 处置（未定，二选一）：① 让 win32 `_find` 真的消费它（菜单项按路径查找，语义要额外定）；
    ② 把它从模型的身份字段清单里去掉（动作小，但要确认没有存量数据依赖它）。
    ③ 的编辑器已按「不提供没人消费的字段」处理：字段表里没有 `menuPath`，且 locator 里出现它
    会在界面**如实提示**「当前 backend 不消费，保存会移除」（不静默改用户文件）。
- [ ] **元素编辑器 ③-2：活体校验 / DOM 节点树**（`planned`，**待维护者拍板**——2026-09-23 M39 ③）
  - 现状：③-1 的离线编辑器已落地（候选可提升为主定位 / 桌面 locator 字段勾选 / 就地结构校验，
    见 `M39-element-editor.md` §2.3）。**活体校验（打一次真实命中数）仍未做**。
  - 关键事实：**能力已经存在**——内容脚本动作路径里本来就有 `document.querySelectorAll(selector).length`
    与遮挡 / 可见性预检；缺的是**通道**：`app.py::_capture_element` 在 `work()` 的 finally 里
    `session.close()`（disarm + 关全部 bridge 通道），而对话框在那之后才弹出。
  - 三个选项与建议见 `M39-element-editor.md` §5.1（建议 A：把会话生命周期延到对话框关闭后，
    范围限在「捕获确认框内」，先只做「改选择器 → 打一次命中数」）。
  - 连带项（**2026-09-28 更正**）：**Web 侧 DOM 节点树不属此列**——它既不需活通道，也不需新增
    `page.outline` 类 op：`content.js::cssSelectorFor`（L127）**已经在生成**带层级的 CSS 路径
    （逐级 tag + 首类名 + `:nth-of-type`，`join(" > ")`，上限 6 级），节点树就是把它拆开显示、
    逐级勾选后拼回去（见 `M39-element-editor.md` §9.2-1）。**真正需要活通道的只有「预览高亮」与
    「活体校验」两项**。**桌面侧**节点树是另一回事：`_dfs_smallest_at` / `_drill_to_leaf` 已走完
    祖先链但 uia/win32 的 locator 是扁平字段、不支持层级 ⇒ 要动模型 + 执行器（§9.3-7）。
    相似元素成组与 AI 修复元素都是**新命令能力**，另立里程碑。

- [ ] **捕获确认框：字段勾选前置 + 「重新捕获」按钮 + 相对定位/锚点**（`planned`，2026-09-28
  M39 §8 保存界面对标）
  - 现状：确认框对桌面元素给的是**一行 locator JSON**（实测
    `{"backend": "win32", "title": "记事本", "controlId": 3}`），字段勾选这件能力我们有、但放在
    **保存之后**的 `element_editor.py` 里；确认框只有 保存/放弃，没有影刀那样的「重新捕获元素」
    「修复元素」入口（全仓 `grep 重新捕获` 无实现）。
  - 改法（UI 侧，无需新通道）：把 `LOCATOR_FIELDS_BY_BACKEND` + `locator_problems` **复用**进
    `ElementDialog`，让确认框就能勾字段、就地校验；加一个「重新捕获」回调（复用
    `_capture_element` 入口）。相对定位 / 锚点是**模型层新字段**，要单独定 schema，别混在这一片。
  - 证据：`M39-element-editor.md` §8.1（实测渲染）/ §8.4-①。

- [ ] **元素编辑器对齐影刀：P1–P5 分期总纲**（P1 已落地 M44；P2–P5 `planned`，2026-09-28 M39 §9 逐控件复核）
  - **追赶方案 v2（2026-09-28，P1 落地后重排）**：`docs/yingdao-gap-catchup.md`——差距台账按
    交互/语义/通道/契约/系统五层重排 + 里程碑序 M45–M49（先地基后功能：B1 值拷贝决策最先推，
    C1 会话保活是四项共用地基，D1+D2+D3 合并一次契约改动）。外部核查补四条官方事实
    （锚点自动推荐规则、修复元素=AI+引用自动更新、AI 辅助定位是运行期兜底、相似元素=成组+循环指令闭环），
    新增矩阵外缺口「父子元素捕获」（并入 D3）。
  - **P1 done（M44-capture-edit-in-place）**：捕获即编辑（确认框内嵌 `ElementEditorForm`）＋
    `保存并继续` / `重新捕获`（`intent()` 三出口）＋ Web 节点树（勾层级拼回 css，离线版）＋
    网页侧 Ctrl 光标变蓝。判据与负向验证见该任务单；P2 以下仍按分期推进。
  - 触发：维护者给出影刀**真实截图**（桌面 / Web 各一张）并问「以上我们能做吗」。§9.3 是
    15 项的逐条判定矩阵；§9.6 是分期建议；**本轮只调研 + 登记，未改 src**。
  - **结构判断（§9.4）**：差距有一半在**流程位置**——影刀是「捕获即编辑」（控件与捕获同一窗口），
    我方是「捕获确认框 → 保存 → 元素库点编辑」两步 ⇒ P1 先修流程位置，否则逐个补控件的收益被流程打折。
  - **P1**（不动执行器契约）：捕获即编辑 ＋ `保存并继续` ＋ `重新捕获` ＋ Web 节点树与属性表
    （「包含」编译成 `[class*="…"]`，执行器照旧 `querySelector`）＋ **网页侧 Ctrl 光标变蓝**。
  - **P2**（动执行器契约）：桌面节点树层级 locator ＋ 控件级匹配方式。
  - **P3**（生命周期改造，多项共用地基）：会话保活 → 活体校验 / 预览 / 相似元素。
  - **P4**（系统级副作用）：**桌面** Ctrl 光标变蓝（`SetSystemCursor` 换 `OCR_NORMAL`，四条恢复
    路径都要还原，否则光标永久变蓝；Windows-only）。有利条件：桌面 agent **已在轮询
    `GetAsyncKeyState(VK_CONTROL)`**（`desktop_agent.py` L21/L608），触发条件零成本。
  - **P5**（立项）：锚点 / AI 智能定位 / XPath 切换。
  - **一处现状更正（§9.2-2）**：`matchMode`（exact/contains/regex）**不是新能力**，执行器里已有
    （`desktop.py` L142/L233、`desktop_win32.py` L124/L242），i18n 也有标签（L156）；
    但它**只作用于窗口 title**、且只作 `attachWindow` 的**命令参数**暴露，**不是 element locator
    字段**（`desktop.py` L773 写死了这条口径）⇒ 影刀属性表那种「控件级匹配方式」仍需扩执行器。

- [ ] **元素资产是「值拷贝 + 按 css 反查」，改主 css 会让已插入指令静默变差**（`planned`，
  **待产品决策**——2026-09-28 M39 §8 实测）
  - 实测（`M39-element-editor.md` §8.4-②）：节点里存的是值（`app.py::_insert_element` 的
    `holder.args[key] = value`，不含元素名）；资产只被 `browser.py::_element_candidates` 按
    **归一化 css 字符串**建索引反查。于是在元素库里把主定位从 `#q` 改成 `#q2` 之后，节点里仍是
    `#q` 的指令：**主定位不变**（用户以为会跟着变）**且自愈候选变成 0 条**（用户看不到）。
  - 与影刀相反（影刀指令引用元素名，「修复完成后引用处自动更新」）。界面上**没有任何提示**，
    迁来的用户必然误解——正属本项目最忌讳的一类静默错误。
  - 三选一（本轮未擅自定）：① UI 明说「元素库是捕获档案，改它不更新已插入的指令」；
    ② 索引键换成元素名（则节点必须存引用，动流程 schema）；③ 改主 css 时同步更新引用该 css 的节点。

- [ ] **元素库列表侧：搜索 / 多选 / 批量结构校验 + 默认名两端不一致**（`planned`，2026-09-28
  M39 §8 对标）
  - 影刀元素库支持搜索、分组、改名、验证、**批量验证**（Ctrl·Shift 多选，页面改版后一次筛出坏
    元素）；我们只有 列表 + 6 按钮（刷新/捕获/编辑/结构校验/插入参数/删除）。
  - 默认名不一致：GUI `el_{tag}`（`app.py`）/ Web `{tag}_{Date.now()%100000}`（`app.js`），
    desktop 在 Web 侧退化成 `element_*`。属 §7 那类跨端一致性缺陷（同一元素两处不同）。
  - 证据：`M39-element-editor.md` §8.3 第 7/8 行。

- [ ] **桌面腿没有元素自愈，也没有「修复元素」入口**（`planned`，2026-09-28 M39 §8.3 第 11 行）
  - `flow_dir` / `_element_candidates` 只在 `executors/browser.py`；`desktop.py` /
    `desktop_win32.py` 全无资产反查 ⇒ 桌面元素改版后**只能重新捕获**，与影刀「网页/桌面对称修复」
    不对等。
  - 要做的话先定：桌面 locator 的候选从哪来（capture agent 现在不回传备选），以及重试的代价
    （桌面上「换一个控件」比网页更危险）。

- [ ] 编辑器多 tab 属性表单（`planned`——单命令 schema 字段显著增多（>~8）时按「常规/参数/…」划分；M19 切 E 留接口）
- [ ] UI、DSH、MCP、调度器和安装器集成（`planned`）
  - 逐项放行与否以 ADR 0006 结论为准；操控型 HTTP 推迟不变。

- [x] **元素资产面板没有「捕获资产入库」的入口**（`done`，2026-11-12）
  - 取证：`renderElementsPanel()` 的 `pickRow()`（含「补一下」「手动填写」）**只为 `pickMissing` 生成**；
    工作台默认流程只有 1 个 `elementRefs`（`xhs_search_box`），`elements/xhs_search_box.json` 已在盘上
    ⇒ 缺口为空，界面只剩离线横幅 + 一行只读资产，一个捕获按钮都没有。后端 8 个 RPC 里也没有
    任何资产管理的写接口（详情 / 删除 / 重捕入口都缺）。上一轮解释给的「待补元素行 → 补一下」
    路径在这个流程上根本不存在。
  - **维护者拍板**：做「新建入口 + 资产管理」；新资产为**预置资产**（ref-only 契约下不改写工作流、
    不自动绑节点，要用时在节点参数里写 `elementRefs`）。
  - **已落地**：`api.py` 加 `rpa.elementDetail`（完整描述符 + 引用节点清单）、`rpa.deleteElement`
    （仍被引用时 `ELEMENT_IN_USE` 拒绝且不删；引用扫描按 `_NESTED` 递归 then/else/catch/children）；
    `startCapture` 记起跑前 mtime、`capturePoll` 改判「这一轮真重写过盘」——修掉重捕一个已存在
    资产时 `elem.is_file()` 恒真造成的假成功。`index.html` 加常驻 `.elemTools`（在 `elemBody` 之外，
    刷新不会被清）、`style.css` 加版式、`main.js` 加新建捕获 / 手填写入库 / 详情 / 重捕 / 删除，
    离线横幅改为只在真有缺口时播；`retry` / `view` 补上「新建或重捕的资产不在缺口里」的路径。
  - 判据：`scripts/check_element_library.mjs` 12/12（结构层 + 最小 DOM shim 真跑按钮）、
    `tests/test_editor_element_library.py` 20 条、`probe_element_library.py` 8 项、
    `.harness/spike/negative_element_library.py` 14/14（11 红 + 3 元验证绿）逐字节还原、
    HTTP 冒烟 6 项、应用层 collected=180、全门禁 rc=0 / 765 passed / `FULL GATE PASSED`。
  - **判据教训**：① DOM shim 没设 `currentPath`、没触发首次 `refreshElements()`，工具条 handler
    第一行 `if (!currentPath) return` 静默退出 ⇒ 5 条行为判据「假红」其实是夹具没造对；
    ② `css.includes('.elemTools')` 会被 `.elemToolsRow` 子串糊弄成恒绿 ⇒ 收紧成 `.elemTools {`；
    ③ 哨兵按「new 是否已存在」查残留，`return True` / `captured = elem.is_file()` 这类自然代码会
    误报，注入值要带不自然的注释尾巴；④ 注入锚点缩进必须照抄原文（写成 4 空格会 old=0）。
  - **构建环境**：本机 pnpm 12 与 `package.json` 的 `packageManager: pnpm@11.25.0` 冲突，
    用 `COREPACK_ENABLE_STRICT=0 pnpm --pm-on-fail=ignore --dir .harness/demo/ppx_probe/app run build`；
    `ppx build` 末尾会因缺 Inno Setup 6 报 rc=1，但前端 `gui/dist` 在此之前已生成（判据按产物核）。
  - **仍欠**：浏览器真机点一遍「新建 → 捕获/手填 → 详情 → 重捕 → 删除」，以及下面控制流 / 拖拽 /
    全局参数真机链路与「编辑器点运行 → 采集 → 落库」E2E（需 Chrome 常开）。

- [x] **PPX 原型 / 工作台编辑器缺全局参数界面，底栏三模块散落**（`done`，2026-11-12）
  - 取证：`workflow.inputs` 是全局参数唯一真值源（`${inputs.<name>}` 引用、编译期校验在
    `src/rpa_core/model/inputs.py`）；原型 `api.py` 只有节点类写入口，**没有写 inputs 的 RPC**；
    `index.html` 里元素资产 `<details>` 在右栏、运行日志 `<details>` 在中栏，全局参数没有界面。
    用户要求「三个模块放在下方区域」。
  - **治理前置（维护者拍板，ADR 0022-R3）**：R2 只放行 `api.py` / `main.js`，底栏 DOM 与
    拖拽样式只能从 `main.js` 运行时注入 ⇒ 维护者要求放宽：`.harness/demo/ppx_probe/` 整棵改
    `shared_runtime` 目录前缀，`ppx-only` 只留客户端打包配置独占；`owner_of()` 必须改成
    「精确声明 > 目录前缀」，否则 `app/ppx.toml` 会被目录前缀误判成共享。三分支同步提交
    `8183a01` / `a046fc3` / `d4c5100`，契约 blob 一致。DOM 回 `index.html`、版式回
    `style.css`，`main.js` 里 `DND_CSS` / `DOCK_CSS` / `injectXxx` / `mountBottomDock` 全删。
  - **已落地**：`api.py` 加 `rpa.saveFlowInputs(path, values)`——全量替换声明、复用
    `declaration_from_entries` 的权威校验（非法名 / 保留名 / 坏 JSON 一律拒绝）、sha 乐观锁、
    `Workflow.model_validate` + 编译回显、编码比对后才写盘；`main.js` 加三 tab / 折叠 /
    参数行（文本·数字·布尔·JSON）/ 保存·撤销 / 脏标记，运行自动切日志 tab，openFlow 刷新基线。
    dist 已重建。
  - 判据：`scripts/check_editor_bottom_dock.mjs` 11/11（结构层 + 最小 DOM shim 真跑绑定与保存，
    tab/panel key 从 HTML 现解析，防替代结构恒绿）、`tests/test_editor_globals.py` 14 条、
    `.harness/spike/negative_globals_dock.py` 11/11（9 红 + 2 元验证绿）逐字节还原、
    `negative_drag_drop.py` 15/15 复跑、HTTP 冒烟 5 项全通、collected=160、
    全门禁 rc=0 / 765 passed / `FULL GATE PASSED`。
  - **仍欠**：浏览器里真机点一遍「全局参数改值 → 保存 → 重开流程 → 编译通过」，以及下面
    控制流 / 拖拽两条的真机链路与「编辑器点运行 → 采集 → 落库」E2E（需 Chrome 常开）。
  - **判据教训**：给 DOM shim 手写 tab key = 恒绿（HTML 改了 key，行为层还跑旧替代结构），
    必须从被测 HTML 现解析；静态接线判据会被注释里的 RPC 名骗过，要断言真实调用串
    `ppx.call('rpa.saveFlowInputs'`；pyproject 已有 `-q`，脚本别再传一次 `-q`（`-qq` 会吞汇总行）。

- [x] **PPX 原型编辑器（含工作台复用版）缺「控制流」插入入口**（`done`，2026-11-12）
  - 引擎不缺：`IfNode(then/else)`、`ForEachNode`、`TryNode(children/catch)`、`ReturnNode` 都是一等工作流
    AST 节点，compiler 与 orchestrator 都执行；`AGENTS.md` 规则 1 与 `compiler.py:353` 明令控制流
    **不得**做成 manifest 命令。所以指令栏按设计只有 `browser/data/desktop/ocr/workflow` 五组 89 条。
  - 回归点：旧 Web 编辑器 M11 曾有「控制流」分组，可拖入 `sequence/if/forEach/try/return` 并自动带
    标准子结构（`M11-editor-tree.md:19,25-26,32,41`）；换到 PPX 原型后只迁了「显示 + 编辑已有节点」
    （`api.py:541-628` 摊平画布、`_structural_fields` 属性表单），**新建节点的唯一 RPC
    `rpa.insertNode` 硬编码 `type:"action"` 且校验 `command in catalog`（`api.py:993-1029`）**，
    物理上产不出控制流节点。ADR 0022-R1 的「含 if/forEach/try 结构编辑」措辞未登记这个回归。
  - 工作台默认主流程 `workflows/xhs_product_search.json` 是 11 action + 1 sequence，一个控制流节点都没有
    ⇒ 用户打开编辑器看不到「如果/尝试」，观感上像「少了指令」。
  - **2026-11-12 已落地（维护者拍板「改原型」）**：`api.py` 加 `rpa.insertControlNode`
    （if/forEach/try/return 带标准空分支）、`_insert_plan` 支持 branch、虚拟组行空分支也出
    且带 `parentId`/`branch`；`main.js` 加「流程控制 · 4」分组 + 组行可点选。dist 已重建。
    10 条负向验证全红且逐字节还原（`.harness/spike/negative_control_flow.py`），全门禁
    `FULL GATE PASSED`，HTTP 冒烟（`.harness/spike/probe_editor_http.py`）三项全通。
  - **入库已解决**：原型路径原本归 `ppx-only` 独占，暂存实测 `BRANCH SCOPE CHECK FAILED`；
    按下面「分支治理」条改契约后已本地提交 `216950d`（ADR 0022-R2）。
  - **仍欠**：浏览器里真机点一遍「流程控制 → 插入 if → 选中否则组行 → 插指令 → 运行」，
    以及下面拖拽条的「左栏拖入 → grip 排序 → 运行」全链路未做（需 Chrome 常开）；
    后端 RPC / HTTP / 负向验证都已覆盖。

- [x] **PPX 原型 / 工作台编辑器缺拖拽（拖入 + 排序）**（`done`，2026-11-12）
  - 取证：`main.js` 零 `dragstart/dragover/drop`，dist 产物搜不到 `dataTransfer`；后端只有
    `insertNode/insertControlNode/deleteNode`，`_insert_plan` 明写「落点由分支末尾决定」，
    **没有移动 / 排序 RPC** ⇒ 插进来的节点永远追加到分支末尾。旧 Web 编辑器 M9.1 有 HTML5 DnD
    （拖入上/下半区落点 + 画布拖拽排序）、M11 有 grip 拖子树；ADR 0016 冻结、ADR 0020 移走
    devserver 后没迁到原型。`M65-host-boundary-freeze.md:439` 的「未决」也挂着「拖拽重排」。
  - **2026-11-12 已落地（维护者选「拖入 + 排序」）**：`api.py` 加 `rpa.moveNode`（防环、目标
    容器/分支合法性、同分支 pop 后下标修正、写回前 `Workflow.model_validate`、sha 乐观锁），
    `insertNode` 与 `insertControlNode` 加 `explicit + parent_id + index` 精确落点（点击通道
    保持原语义）；`_Flattener` 每张卡片下发 `parentId/branch/index`，虚拟组行也是分支落点。
    `main.js` 加左栏 draggable、卡片 grip、dragover 落点三态、drop 双通道；样式从 main.js
    运行时注入（当时 style.css 仍归 ppx-only 独占）。**ADR 0022-R3 已撤回**：原型目录整棵
    共享后，版式回 style.css、DOM 回 index.html，main.js 的运行时注入全删（见上面底栏条）。
    dist 已重建。
  - 判据：`tests/test_editor_drag_drop.py` 7 条（语义 + 源码接线 + dist 产物同步）；
    `.harness/spike/negative_drag_drop.py` 15 条（13 注入全红且期望集精确、2 条元验证：
    把判据放宽后同一注入必须变绿），逐字节还原核 md5。collected=146、`FULL GATE PASSED`
    （rc=0，basetemp 用系统 temp 避开 50ms 计时用例假红）、HTTP 冒烟四项全通。
  - **仍欠**：浏览器里真机拖一遍（见上条，需 Chrome 常开）。

- [x] **`workflow_doc.flatten_steps` 会把真实控制流的分支体丢掉**（`done`，2026-11-12）
  - `apps/xhs-workbench/src/workflow_doc.py:97` 只递归 `children`，但真实 AST 里 `if` 的分支体在
    `then`/`else`、`try` 的捕获体在 `catch` ⇒ 控制台「流程」只读面板会**整段漏显示**；`forEach`
    又不在 `CONTAINER_TYPES` 里，会被拍平而不缩进。不影响运行（面板只读）。
  - `tests/test_workflow_doc.py:39-58` 的 fixture 把 `if` 写成带 `children` 的假节点，与真实 AST 不符，
    恰好把这条行为盖住了 ⇒ 修的时候先按 `model/workflow.py` 的真实形状重写 fixture 并做负向验证。
  - **2026-11-12 已修**：`CONTAINER_BRANCHES` 按真实 AST 列各容器的子列表键（if→then/else、
    try→children/catch、forEach→children），步骤新增 `branch` 字段；fixture 改真实形状并加
    `Workflow.model_validate` 判据钉住真实性，另补四种控制流全覆盖用例。负向验证 A/B/C 三条均红。
  - **顺手修**：`xhs.createFlow` 全中文名会写出 `xhs-控制流探针` 这种非 ASCII id，导致
    openFlow/保存/编译一律 ValidationError；id 改 ASCII slug（全中文名用 uuid5 前 8 位）。
    负向验证 G 打中它。

- [x] **分支治理与「工作台复用原型」结构矛盾**（`done`，2026-11-12）
  - `.harness/branch-scope.json` 把 `.harness/demo/ppx_probe/` 整目录划给 `ppx-only` 独占，
    而 ADR 0022-R1 让 `xhs-workbench` 在运行时直接装载原型的 `api.py` + `gui/dist`。
    拆分点的原型够用时没矛盾；一旦工作台要**增强**原型，就会撞墙：在 xhs-workbench 分支
    提交原型路径 ⇒ `check_branch_scope.py` 红（实测 staged 两条越界）。
  - 另外 `xhs-workbench` 分支上根本没有 `apps/xhs-workbench/`（在 ppx-only 分支上没有），
    所以「改原型 + 修工作台」这两件事按现行契约无法落在同一次提交里。
  - 两条路：① 把「被工作台复用的编辑面」从独占域移到 `shared_runtime`（治理文件三分支
    同步提交，一次性解掉结构矛盾）；② 原型改动只入 ppx-only，本机工作区保留未提交副本，
    换机器/换分支后工作台会退回旧编辑器。
  - **维护者选 ①，已落地**：`shared_runtime` 精确放行 `app/api/api.py` + `app/gui/src/main.js`
    （整目录仍归 ppx-only），契约三分支同步提交 `ecc720e` / `f48b5d0` / `216950d`，
    blob 一致；决策记录 ADR 0022-R2，说明见 `docs/branch-ownership.md`。
    `check_branch_scope.py` 提交后复跑 PASSED（committed=50 / matched=4）。
  - **2026-11-12 R3 更正（本条结论以此为准）**：逐文件放行被证明是纯噪声——底栏 DOM 与
    拖拽样式马上又撞独占墙，被迫塞进 `main.js` 运行时注入。维护者拍板「当前分支也能编辑
    ppx 分支文件」⇒ 整个 `.harness/demo/ppx_probe/` 移出 `ppx-only.exclusive`，改列
    `shared_runtime` 目录前缀；`ppx-only` 只留 `ppx.toml` / `package.json` / lock 等打包配置。
    `check_scope_sanity()` 补目录前缀存在性，`owner_of()` 改为「精确声明 > 目录前缀」
    （否则 `app/ppx.toml` 会被误判成共享）。契约三分支同步提交 `8183a01` / `a046fc3` /
    `d4c5100`；提交后 `BRANCH SCOPE CHECK PASSED (committed=53 / matched=4)`。见 ADR 0022-R3。

> 已删除条目：原「桌面客户端编辑器薄壳（ADR 0010 重估条件）」——ADR 0016 已定 GUI 为唯一
> 主力形态，该条目（「确认非开发者用户为主力后再立项薄壳」）不再适用。

## 已完成

- [x] **M49 GUI 体验 P0–P3**（`done`，2026-09-30）——颜色 token 唯一来源 `gui/theme.py`（AST 扫
  字符串常量 + must-have 名单）· 状态栏徽标图标化（点+文字，同状态不重写 setText）· 尺寸持久化
  `gui/persist.py`（IniFormat/UserScope，坏值回落出厂）· 视图菜单统一五个懒创建 Dock + 恢复默认
  布局 · 知会型弹框降级 `hint.setText`（白名单门禁比正文不比标题）· 往返导航只 close 一次 +
  `gui/motion.py` 过渡动画（`RPA_GUI_ANIMATIONS=0` 可关、失败安全）· 字号像素口径唯一来源
  `gui/fonts.py` + Ctrl+P 命令面板 `gui/palette.py`。计划：`M49-gui-experience.md`。
  23 个负向验证注入全命中并逐字节还原核 md5；pytest 1356 passed / 2 failed（QProcess 沙箱挂账）/
  21 skipped / 2 xfailed；ruff 全绿；静态五组 + 13 个 node 切片全过。提交 `f681f8f`（本地未 push）。

- [x] **M48 桌面契约一片（D1+D2+D3）**（`planned`，**待开工**，2026-10-08 编号定案）——D1 桌面节点树 ·
  D2 控件级 matchMode 扩到 `automationId`/`name` · D3 锚点起步。差距方案 §4 排定；**破戒授权已于
  2026-09-29 获得**（locator 可加 path 等字段）。任务单：`M48-desktop-contract.md`（本轮新建）。

- [x] **M47.8 双浏览器「都闪框」修复（非前台不应答）**（`done`，2026-10-08）——计划：
  `M47.8-verify-dual-browser.md`。真机报障「Chrome 与 Edge 同开同样页面，校验时两个页面
  都闪黄框，但命中数只算 1 个」。根因**本机实测**：host 侧 `ElementVerifier._exchange` 把
  `capture_verify` 广播给**全部在线端点**（端点=一个浏览器实例，本机实测 chrome + msedge 两个），
  故两个浏览器都闪；命中数只算 1 是 `read_loop` 只认首个回传。修法＝扩展自判「是否 OS 级前台」
  （`windows.getLastFocused().focused`），**非前台不闪框**（`silent`）**且延后 120ms 应答**，
  把首个应答让给前台那个。fail-open + 不假超时两条线钉住。EXT_BUILD 0.6.3（**两个浏览器都要重载**）。

- [x] **M47.7 校验取页口径（真前台窗口优先）**（`done`，2026-10-08）——计划：
  `M47.7-verify-target-tab.md`。真机报障「校验元素命中数 0/1 抖动」；trace 实锤**计数抖动
  其实是「打到了哪一页」在抖**（count 0 全来自 explore 页、count 1 全来自 search_result 页，
  交替），根因是 `runVerify` 用 `tabs.query({active:true,lastFocusedWindow:true})` 取页——
  `lastFocusedWindow` 是**窗口**级记忆，GUI 抢焦点/多窗口下会失准。修法＝新纯函数
  `pickVerifyTab()`（真前台窗口 → 最近聚焦兜底 → 任一活跃页）。EXT_BUILD 0.6.2（**须重载扩展**）。

- [x] **M47.2–M47.6 校验元素补丁轮次**（`done`，2026-09-29）——合并记录在任务单
  `M47-element-verify-live.md`：M47.2 verify-timeout 根因（bridge 透传白名单漏
  `capture_verify`，跨端对账判据断根）· M47.3 真机三连修（吞钩子结构加固 / 预览黄框跟随滚动 /
  编辑区空间放开）· M47.4 Ctrl+Click 吞钩子 `SetEvent` 落错 DLL（kernel32 非 user32，AST 归属判据）
  · M47.5 离线提示按「缺哪一环」分支 · M47.5b 良性离线不弹框 · M47.6 中途开浏览器补 arm 守望。

- [x] **M47 / M47.1 校验元素与预览**（`done`，2026-09-29）——计划：`M47-element-verify-live.md` /
  `M47.1-live-preview.md`。改道**按需短连接校验通道**（放弃会话保活），`capture_verify` 信封 +
  `mode`（flash/preview/clear）；feature：`element-verify-live` / `live-preview`。

- [x] **M46 元素引用模型（B1 定稿 + S1 落地）**（`done`，2026-09-29）——计划：
  `M46-element-reference-model.md`，决策 ADR-001。节点双写 `elementRefs` + `with`；运行期从
  `flow_dir/elements` 解析；缺元素回落快照 + `elementRefFallback` 事件；feature：
  `element-reference-model`。**（2026-10-12 M52 S6 收口：去快照 ref-only——节点只存引用，
  缺元素改 `ELEMENT_REF_MISSING` 硬失败，ADR-002。）**

- [x] **M45 编辑界面交互收尾（L1：A1–A4）**（`done`，2026-09-30）——计划：
  `M45-editor-ui-l1.md`。A1 Web 属性表 · A2 R1/R2 残留修复 · A3 默认名三端统一（共享用例表）·
  A4 元素库搜索；feature：`editor-ui-l1`。

- [x] **M44 捕获即编辑 P1**（`done`，2026-09-28）——计划：`M44-capture-edit-in-place.md`。
  确认框内嵌 `ElementEditorForm` + 三出口（保存/保存并继续/重新捕获）+ Web 节点树 +
  网页 Ctrl 光标变蓝；feature：`capture-edit-in-place`。

- [x] **捕获排障与扩展对账**（`done`，2026-09-29–09-30，无独立里程碑号）——冷启动红框延迟归因 ·
  Ctrl+Click 穿透拦截（WH_MOUSE_LL + 专职子进程 `desktop_click_hook.py`）· 钩子卡顿二次架构级修复
  （阻塞 `GetMessageW` 泵 + 命中测试降频）· 扩展过期对账（`EXT_BUILD` 三方一致 + host 落
  `arm_stale`；根因是 Load unpacked「载入即快照」）。

- [x] **M43 捕获 Esc 会话级取消**（`done`，2026-09-28）——feature：`capture-esc-cancel`。

- [x] **M42 扩展与已开页捕获态同步（补注入 + 接管）**（`done`，2026-09-28）——feature：
  `capture-extension-lifecycle`。

- [x] **M37 closeTabs 增加 `ignoreBeforeUnload`：remove 前注入抑制 beforeunload 弹窗**（`done`，2026-09-21）
  - 计划：`M37-ignore-before-unload.md`
  - 实装：manifest 参数（默认 true 对齐影刀）；Python「显式才转发」（None 不进
    args，缺省语义由扩展 `!== false` 单点兜底）；扩展 remove 前向目标页 MAIN world
    注入清 `window.onbeforeunload`，best-effort——注入失败（chrome:// 等）不阻断
    关闭；`addEventListener` 形式的拦截清不掉、仍弹窗则如实进 `failedTabIds`。
  - 门禁：check_close_ops 29→37 项（先注入后关闭的事件序矩阵 / false 不注入 /
    注入失败不阻断记账 / MAIN world+injectImmediately 反漂移 / manifest default），
    三条负向验证全过；MAIN world 正则切进 closeMany case 切片（全文件正则被
    page.call/eval 的同款注入喂出假绿灯，负向验证实测抓到）。
  - FULL GATE PASSED（收集实测 1086 = M36 后 1083 + 新增 3；契约文件 18→21 项）

- [x] **M36 门禁测试泄漏全局输入：clipboard 用例往维护者前台粘贴 "hi"**（`done`，2026-09-21）
  - 计划：`M36-test-input-leak.md`
  - 根因：M30 S2 的 `test_input_command_shares_the_same_wait_semantics` 只桩了
    `_find`，`desktop.input` clipboard 模式的「写剪贴板 + `send_keys("^v")`」走了
    真实全局路径——每跑一次套件清空一次剪贴板、向前台聚焦的输入框粘贴一次 "hi"。
  - 修复：①肇事用例剪贴板与键击全打桩（断言「调度了粘贴」而非真实效果）；
    ②conftest autouse 守卫 `_block_global_input` 钉死默认测试进程的全局输入面
    （`send_keys`/`desktop_win32.send_keys` 早绑定名/`win32clipboard` 写入口），
    `RPA_DESKTOP_E2E=1` 时让位。负向验证：探针直接调真实 send_keys → 拦红。
  - 教训：打桩边界沿**真实副作用面**划，不沿参数传递面划。FULL GATE PASSED
    （1069 passed / 2 xfailed / 12 skipped；用例数与 M35 持平）

- [x] **M35 closeBrowser 语义收敛：移除 scope，直接杀指定浏览器的全部进程**（`done`，2026-09-21）
  - 计划：`M35-closebrowser-kill-all.md`
  - 维护者定案：「没有 scope 的问题，是直接杀某个浏览器的所有进程」。M32 的
    `launchedByUs`/`byProcessName` 两档删除——授权由执行命令本身给出；「我们拉起过」
    的水位判据跨进程（GUI 重启 / resume）必然丢失，保守默认把该关的报成
    `no_launched_process`；只解绑会话的正确工具是 `browser.close`。
  - 变更：manifest 删 `scope`；`browser.py` 删 `_launched_marks`/`_scope_processes`，
    `_close_browser` 直线化，`_list_browser_processes` 删 `startedAt`（唯一消费者消失，
    POSIX etimes 换算简化）；feature `browser-teardown` 标题同步。保留 force/逐进程
    记账/等真退出/幂等 0 匹配/离线可用/GBK 修复/整树终止。
  - 测试 -3 项（2 个 scope 专测 + 1 个参数化用例），契约文件 18 项全绿；
    FULL GATE PASSED（收集实测 1083 项 = 1069 passed / 2 xfailed / 12 skipped）

- [x] **M34 宿主生命周期：扩展宿主空闲自杀，根治 uv run 锁文件**（`done`，2026-09-21）
  - 计划：`M34-host-lifecycle.md`；文档：`docs/extension-channel-baseline.md` §6
  - 触发：`uv run rpa-core gui` 报 `os error 5`（无法删除 `rpa-core-ext-host.exe`）。
    根因：console-script shim（`.exe` launcher）与真 `python.exe` 宿主**都握 exe 句柄**，
    宿主因扩展关闭 stdin 退出后孤儿 shim 偶发残留不退（日志特征：宿主侧日志全结束、
    shim 侧零条目）；而 `uv run` 每次重装项目都要重写 console scripts，exe 被占用即失败。
  - 修复：宿主**空闲自杀**——无客户端连接且空闲超过阈值（默认 1800s，
    `RPA_CORE_HOST_IDLE_EXIT_SECONDS` 可调、`0` 禁用）→ 监视线程置 `_closed` 信号
    accept_loop 自行退出后 `os._exit(0)`；**不调 `shutdown()`**（从监视线程调会在
    `_PipeServer._lock` 上与 accept_loop 死锁）。活动追踪 `_touch()` 覆盖扩展消息/
    客户端接入/有活客户端三种刷新。
  - 实现教训（任务单 §6）：① **合成单线程测试给假绿灯**——`os.close` 宿主自己这端读 fd
    唤不醒阻塞的 `read()`（EOF 要靠写端关闭），据此放弃 `_wake_extension_loop` 机制；
    ② 清理孤儿 shim 时 `taskkill /T` 级联杀掉了活宿主（任务单 §4）。
  - 测试：`test_ext_bridge.py` +10（阈值解析 6 + 集成 4：到点退出/禁用/客户端抑制/
    消息流抑制）；真机观察：穿越阈值后 rc=0 退出。FULL GATE PASSED
    （1072 passed / 2 xfailed / 12 skipped）

- [x] **M32 浏览器收尾：关标签页与终止浏览器进程**（`done`，2026-09-21）
  - 计划：`M32-browser-teardown.md`
  - 兑现 M29 S3 留下的那句话（「缺口属独立命令」）。两条命令**都是独立命令**不是
    `browser.close` 的新参数：`close` 是会话生命周期（`effect=session`，语义是解绑、
    不碰用户浏览器），关标签/终止进程是**对用户浏览器的破坏性操作**（`unsafe-write`）——
    风险等级、声明面、默认策略三者全不同。
  - `browser.closeTabs`：显式 `tabIds` / `all=true`（当前窗口全部）**二选一**（`oneOf` +
    互斥校验）；扩展侧 `tabs.closeMany` **逐项记账**（`closedTabIds`/`failedTabIds`），
    不是一个布尔；关掉当前会话所属标签页时会话随之解绑。
  - `browser.closeBrowser`：`scope` 参数对齐影刀形态——`launchedByUs`（**默认保守**，
    只杀本执行器拉起过的实例）/ `byProcessName`（按名全杀，含用户自开窗口）。
    **默认保守是硬要求**：判据「哪些是我们拉起的」在没有记录时无法从外部推断，默认全杀
    会让一次普通流程收尾把用户手上正在填的表单一起关掉。
  - **根因修复**：`launch_browser` 此前 fire-and-forget，无任何「我们启动过它」的记录——
    这正是该能力此前无法实现、只能退化成按名全杀的原因。现记 `_launched_marks` 水位，
    且记在「等到插件上线」之后（失败的拉起不记水位，否则事后会去杀用户的浏览器）。
    保守默认 + 无记录时**刻意不静默成功**（报 `reason=no_launched_process` 并指向出口）。
  - 顺手修掉两个真 bug：`tasklist` 的 GBK 编码（异常藏在 subprocess 读线程里）、
    `os.kill(pid, 0)` 在 Windows 上不可用作存活探测。
  - 新门禁 `scripts/check_close_ops.mjs`（28 项断言）——「逐项记账 / `all` 严格 `=== true` /
    空 `tabIds` 不退化成全关」这类语义**只有扩展侧能证明**：Python 桩测的是接口形状，
    一个 `Promise.all` 一把梭的实现能过全部 Python 测试，却会在真机上把「关了 2/3」
    报成「全关了」。负向验证 3 例（第 2 例第一次是假绿灯，已补用例并记教训）。
  - 真机未覆盖：终止动作未对真实浏览器执行（会关掉维护者手头窗口）；POSIX 侧解析未在
    mac 真机跑过。**剩余缺口**：`closeTabs` 的 `all=true` 不区分「我们创建的」与「用户自己的」
    标签页（与 `byProcessName` 同级杀伤），要做需在 `tabs.create` 时记 tabId。

- [x] **M26 流程 inputs 声明编辑 UI**（`done`，2026-09-21）
  - 计划：`M26-flow-inputs-editor.md`；口径文档：`docs/flow-inputs.md`
  - 结果：**feature_list 56/56 全部 `passes=true`，无未完成 feature**。
  - 真实形状（开工核实）：`Workflow.inputs` 是 `dict[str, Any]`，语义为 **`{名称: 默认值}`
    扁平映射**——**没有** `type`/`required`/`description`。故只做**两列**；
    加那三个字段是形状变更（要动 `${inputs.<名>}` 文法），属 ADR 级决定，未夹带。
  - S1 能力层 `model/inputs.py`：读取宽松（历史非法声明也要能打开）/ 保存严格；
    名称 `[A-Za-z_]\w*` **不含点号**（点号是 `${...}` 路径分隔符 → 带点名字「声明在册但
    永远引用不上」，静默失败比报错更坏）；默认值文本 `sort_keys=True` 规范化；
    并接入 `WorkflowCompiler.compile`，保证校验真拦得住。
  - S2 `gui/inputs_dialog.py`：两列表格，**校验在「确定」之前且不产出半成品**；
    只写 `_workflow_meta["inputs"]` 不碰文件（落盘走既有保存链路，脏标记一致）。
  - S3 联动：三个消费方本就都读 `_workflow_meta["inputs"]`，故 S3 的实质是**证明**联动
    成立——用跨层一致性（补全产出的 `inputs.<名>` 必须被 `compiler._REFERENCE` 匹配）
    加「声明→引用→编译通过」端到端；并补 M25 边界：**声明不是运行输入的过滤器**。
  - S4 文档 `docs/flow-inputs.md` + 测试 115 项 + **负向验证 4 处**。

- [x] **M30 桌面通道命令参数漂移收口**（`done`，缺陷等级，2026-09-21）
  - 计划：`M30-desktop-param-drift.md`
  - 立项第一件事是**纠正 M29 留在 BACKLOG 的归因**：原先写「桌面/数据通道分派不是
    `command == "<id>"` 字面量形状，静态切片不适用」——**错的**。三类实现都是字面量
    （`desktop.py` / `desktop_win32.py` 用 `command ==`，`python_worker.py` 用
    `invocation.command_id ==`，只是载体名不同）；真实原因是当时门禁只登记了 `browser.` 前缀。
    泛化载体名后**四类通道 78 条命令全部可切片、跳过 0 条**，一次挖出 12 条命令的参数漂移。
  - 进度：**S1–S5 全部完成**。106 项契约测试（13+64+29）；`KNOWN_GAPS` 清零；
    FULL GATE PASSED（925 passed / 2 xfailed / 12 skipped）。
  - 数据通道结论：`python.worker` 12 条命令**零漂移**（`data.*` 与 `workflow.sleep` 全部
    参数都有真实读取）——原条目里「`data.*` 读取方式也需纳入方法设计」已由 S1 的载体泛化解决。
  - S3 追加发现（不在原审计清单里，已在片内修掉）：① 双击写 `click_input(click_count=2)` 而该参数
    不存在 → 一直 `TypeError`；② 辅助键写 `pywinauto.keyboard.key_down(...)` 而该函数不存在 →
    一直 `AttributeError`。两者都是**参数被读了、读完调用的 API 是错的**，参数消费门禁结构上查不出
    （已写进代码注释与 `docs/desktop_backends.md`，作为该门禁的已知盲区）。
  - S3 新增门禁：`.harness/scripts/check_error_contract.py`——manifest 的 `errors` 必须覆盖实现会返回的
    错误码（只做单向要求，不反向卡防御性声明）。统计口径下只有 3 条命令缺声明（全部 `INVALID_INPUT`），
    已补齐；负向验证 2 例全红。
  - S3 未收（已登记，属独立切片）：`simulateHuman` 归一化四端不一致——执行器 `bool(inputs.get(...))`
    把 `"simulateHuman": "false"` 当 true、把 `null` 当 false，扩展侧是
    `String(raw ?? "").trim().toLowerCase() !== "false"`。统一会牵动 `browser.py` 与
    `scripts/check_click_helpers.mjs` 的反漂移断言；现由 `xfail(strict=True)` 钉住（统一后会 xpass 报红）。
  - S4 追加发现：① `attachWindow` 的**必填口径两后端不同**（uia 的 `title` 是 `required`、win32 不是），
    已统一为「都可省 + 一个筛选条件都不给则 `INVALID_INPUT`」（原先会退化成「枚举全桌面 →
    `ELEMENT_AMBIGUOUS`」，把输入错误伪装成「窗口不唯一」）。② **exact 路径不报歧义**：
    `FindWindowW` 只返回第一个句柄，故同标题同类名的多窗口静默附着第一个——**有意取舍**（exact 的价值
    是绕开全桌面 UIA 枚举，慢 provider 可达 ~60s），要歧义检测请用 `matchMode=contains`。
    这条与 S1/S3 同源：**声明面与实现面的偏差要逐条写清，而不是留成「用户自己会发现」**。
  - S4 教训（门禁负向验证的方向）：`check_error_contract.py` 是**单向**门禁，其负向验证必须打在
    「注入未声明的码」这个方向上。用「删掉已声明的返回点」验证不会报红（声明比实现多是设计允许的），
    容易被误读成「门禁失效」——**这比不验证更危险**。

- [x] M29 浏览器命令参数漂移收口（`done`，2026-09-21）
  - 计划：`M29-browser-command-param-drift.md`；口径与门禁：`docs/element-mvp-boundaries.md` §3
  - 处置 **7 处**「声明了不生效」+ 更正 1 处文档记录错误：**实装** `click.simulateHuman`（`false`=
    最短路径 `el.click()`，仅普通左键单击）、`click.clickPosition`（random 随机点裁剪进「元素 ∩ 视口」，
    且**遮挡预检用同一个点**——此前预检看中心、事件坐标恒 0）、`modifiers` 的 `Ctrl`/`Win`
    （与扩展里比的 `"Control"`/`"Meta"` 对不上，勾了等于没勾）；**补传导** `cookieGetAll` 的
    `name`/`domain`/`path` 过滤器（此前一个都没转发 → 浏览器级全量）与四个 cookie 命令的 `tabId`
    （从未传 → 空 url 调 Chrome API），并按 Chrome 真实语义改正「支持子串匹配」的错误说明；
    **删除** `screenshot.fullPage`/`selector`（`captureVisibleTab` 只能截可见区；裁剪/拼接需解码图像，
    MV3 SW 无 `Image`/`FileReader`）与 `close.forceKill`/`ignoreUnload`（close=本地解绑）；
    **更正** `waitFor` 四态「`hidden`≡`detached`」的记录错误（代码本来是对的）。
  - **门禁**：`.harness/scripts/check_param_consumption.py` 进全门禁——AST 按 `command == "<id>"`
    切片，声明参数必须被该命令分支读取或属通用读取；返回 `COMMAND_NOT_FOUND` 的未实现命令整表豁免
    （实现后自动纳入）；**负向验证**：临时插假开关立刻红。覆盖 27 条扩展通道命令，范围外 48 条如实
    打印跳过条数。
  - 证据：`scripts/check_click_helpers.mjs`（38）+ `check_precheck_helpers.mjs`（+4）+
    `test_browser_input_params.py`（3→6）；FULL GATE PASSED

- [x] M28 元素自愈与执行前预检（`done`，2026-09-21）
  - 计划：`M28-element-self-healing.md`；调研依据：`docs/element-self-healing-plan.md`
  - **S1**（2026-09-20）运行期消费 `selector.candidates`：主选择器失效时按稳定性顺序回退，
    命中的候选与顺位进执行证据（不改命令参数、不写工作流文件——候选仍以元素资产为单一事实来源）
  - **S2**（2026-09-20）执行前预检与错误分类：扩展侧 `scrollIntoView` → `isConnected`/禁用/
    `<inert>`/`checkVisibility`/rect/视口内/`elementFromPoint` 遮挡，失败以结构化 `precheck`
    回传并翻成 `ELEMENT_COVERED`/`ELEMENT_DISABLED`/`ELEMENT_NOT_VISIBLE`（details 带 blockedBy）；
    **主选择器命中但预检不过时不试候选**（换候选＝换一个元素点，比失败更危险）；drag 一并统一
  - **S3**（2026-09-20）参数漂移修复：`keyIntervalMs` 真正逐字间隔、`clipboard` 实装（粘贴注入 +
    未被接受时显式失败），补 `clickBeforeInput`/`postDelayMs`
  - **S4**（2026-09-21）度量与边界文档：传输层唯一计数点 `ChannelMetrics`（ops/statusProbes/
    roundTrips/retries/channelMs/byOp）→ 每步并进 `CommandResult.diagnostics.extension` 随
    checkpoint 落库；耗时改用 `perf_counter`（`monotonic` 在 Windows 上粒度 15.6ms，会把常见命令
    记成 0ms）；基线文档 `docs/extension-channel-baseline.md`（每命令信封数表由测试机器校验 +
    真实 bridge 实测耗时 + 合法变化/回归判别）与边界文档 `docs/element-mvp-boundaries.md`
    （iframe/shadow DOM/canvas/不可信事件/上传下载/原生对话框/新标签页/嵌套滚动/截图口径/
    `:hover` 待验证 + 参数漂移清单）
  - 附（非 M28 切片，2026-09-20 done）：**扩展通道诊断可见性**——状态栏徽标离线时给出
    「bridge 注册 / 插件安装 / 浏览器运行 / 当前实例是否加载」，而不是一句「离线」
  - 不做（已定案）：新增 `mode: "insert"`；后台标签页焦点模拟
  - 证据：`test_browser_channel_metrics.py`（40）+ `test_browser_precheck.py`（10）+
    `test_browser_element_fallback.py` + `test_ext_bridge.py::test_channel_round_trip_baseline`；
    FULL GATE PASSED

- [x] M27 工作台（首页）+ 编辑器两段式（`done`，2026-09-20）
  - 计划：`M27-workbench-home.md`；决策：ADR 0017
  - 交付：独立工作台窗口 `gui/home.py`（流程库页签：列表含最近运行状态/时间/元素数/修改时间 +
    新建/打开/复制/重命名/删除/导入/导出 + 运行入口与状态轮询；运行历史页签：全局列表 + 按流程筛选 +
    双击在编辑器打开时间线）；`app.open_editor_window` 编辑器单例；`run_gui` 默认开工作台、
    `--workflow X` 仍直开编辑器
  - 能力层：`WorkflowDirStore` 增 delete_flow(purge)/rename_flow/copy_flow/export_flow/import_flow；
    `run_history.purge_runs`（该模块唯一写操作，用于删除流程时清理其运行历史）
  - 决策落地：运行控制只在编辑器；删除流程确认框列出连带范围（元素/数据表格/运行历史）且默认取消；
    正在编辑器打开的流程拒绝删除/重命名
  - 证据：`test_gui_home.py`（7）+ `test_gui_home_management.py`（12）；FULL GATE PASSED

- [x] M25 运行历史浏览与回放（`done`，2026-09-20）
  - 计划：`M25-run-history.md`
  - 交付：顶层零依赖 `run_history.py`（`list_runs` 摘要按时间倒序 + limit、`read_run` 详情带
    inputs/断点调试字段/事件时间线，全程容错——损坏 result 记 unknown、坏事件行跳过）；
    CLI `runs list [--limit]` / `runs show <run_id>`；GUI 底部「运行历史」面板（列表 +
    查看时间线复用运行面板格式化 + 跳到节点 + 用同样输入再跑 + 继续/单步）；
    `RunManager.resume_run` 支持恢复**不由本进程托管**的历史运行（GUI 重启后也能续）
  - 约束遵守：不新增持久化格式、不建数据库（AGENTS 规则 10）、GUI 不承载 runtime（ADR 0011）
  - 证据：`tests/unit/test_run_history.py`（8）+ `tests/contract/test_gui_run_history.py`（5）；
    实机 `rpa-core runs list` 对真实 run_artifacts 输出正常；FULL GATE PASSED

- [x] M24 断点与单步调试（`done`，2026-09-20）
  - 计划：`M24-debugger.md`；决策：ADR 0005 增补「断点与单步（M24 增补）」
  - 交付：`RunControl`（暂停开关 + 断点集合 + 已消费断点 + 单步预算）在递归执行链上传递；
    节点执行前统一判定「用户暂停 / 单步 / 命中断点」；`PauseSignal` 带 reason；检查点新增
    可选字段 `breakpoints` / `consumedBreakpoints` / `pauseReason` / `pausedAtNode`（向后兼容）；
    CLI `run --breakpoints` / `resume --step`；GUI 编号栏红点 + 行首点击切换 + 右键菜单 +
    工具栏/浮窗「单步」+ 命中原因与跳转定位
  - 关键取舍：断点随检查点持久化（resume 是新进程、控制文件会被 reset）；命中即计入
    consumed 防「resume 后同断点反复命中」；单步用「放行本节点 + 下个边界返回 step」
    （初版立刻置暂停位会被同节点内的重试边界检查提前拦下）
  - 证据：新增 `tests/unit/test_debugger_breakpoints.py`（8）与
    `tests/contract/test_gui_breakpoints.py`（7，含真子进程断点运行与单步链路）；
    API v1 契约同步登记；FULL GATE PASSED

- [x] M23 GUI 体验对齐（`done`，2026-09-20）——G1–G5 全部完成
  - 计划：`M23-gui-ux-parity.md`；分析依据：2026-09-17 GUI 代码审计 + `docs/yingdao-web-commands-benchmark.md`
    + `.harness/yingdao-gap-matrix.md`
  - 交付：G1 单入口混合捕获（+ 平台退化修正 / macOS 手势与窗口层级）；G2 画布交互（多选/批量移动删除/
    右键菜单/Ctrl+F）；G3 属性面板追平 Web（分组折叠/输出别名/重试超时防呆）；G4 失败定位闭环
    （跳转失败节点/结构化错误/日志耗时与输出值）；次级项（变量面板/菜单栏/卡片摘要）
  - G5 维护者实测反馈批次（9 项，2026-09-20）：打开网页重复标签页、地址栏全选高亮、切换浏览器类型
    保存两次才生效、指令树拖不进画布、删除后点其他指令崩溃隐患、参数面板残影、fx 指令小框闪现
    （真因：无父级 QToolButton 被 setVisible 当顶层窗口）、首次点复杂指令卡顿、新增「打印日志」
    `data.log` + 运行日志显示输出值
  - 诊断沉淀：`RPA_GUI_DEBUG=1` 窗口 Show 监听（`debug_log.install_window_show_watch`）+
    `.harness/demo/` 可复用 GUI 交互/拖拽诊断脚本
  - 验收：维护者确认真实平台观感与交互 ok；`gui-ux-parity` 通过；FULL GATE PASSED

- [x] M21 GUI 运行控制进阶：暂停/继续 + 恢复人工确认（`done`，2026-09-19）
  - 计划：`M21-run-control-advanced.md`（含「实施结果」与计划修正说明）
  - 决策：ADR 0005 新增「跨进程暂停信号（M21 增补）」；ADR 0004 就地修订浏览器会话
    跨进程表述；ADR 0011 §4 两条「后置」标记为已补齐；手册 `docs/gui-run-control.md`
  - 交付：顶层零依赖 `control_channel.py`（控制文件 `control.json` + 轮询镜像到
    `RunHandle`）、`RunHandle.resume()`（撤销未生效请求）、`rpa-core pause`、
    `RunManager.pause/continue_run/resume(allow_indeterminate=)`、GUI 工具栏+浮窗
    「暂停/继续」与两种终态的确认框、**浏览器会话跨进程续接**
    （`session_bindings_from_scopes` + `restore_from_scopes` 恢复钩子）
  - 证据：真机（macOS+Edge 153）`navigate → 暂停 → resume → reload + getText` 全部作用在
    暂停前那个 `tabId` 上、已完成节点零重跑；新增 24 项测试（7 控制通道含真子进程 +
    9 会话续接 + 8 GUI 暂停链路含「不确认绝不恢复」）

- [x] M22 macOS/Linux 传输层真机验证（`done` —— macOS 侧完成，2026-09-19；Linux 仍未真机）
  - 计划：`M22-crossplatform-transport.md`；决策：ADR 0015（§6 平台差异、§7 平台验证状态）
  - 证据：macOS + Edge 153 + 扩展 0.3.1 完成 S1–S3 真机 —— 端点 `/tmp/rpa_core-501/rpa_core_ext/`
    （0700、属主=euid、pathBytes=72 ≤ 103）、`status()` 报 online、`env-status` 的 edge 五项全 true、
    host 单进程保活 **11h23m** 且零断连、扩展 reload 与浏览器退出**均即时回收 host 并删除端点
    socket 文件**（无残留）、`browser.navigate` `succeeded`（1760ms、`transport: "extension"`）、
    扩展 ID「发现=推导=manifest 放行」三者一致；S4 文档口径更正（§1.2 加平台验证状态表并显式
    标注 bsk 时代旧句失效、ADR 0015 加 §7、README 补 macOS manifest 路径与 host 生命周期语义、
    修「`browser.navigate` 不再暴露」歧义）+ launcher/`pgrep` 路径表核对（16 个 Helper 零误判）
  - 未完成：Linux 全线未真机（`$XDG_RUNTIME_DIR` 回退、`pgrep` 命中待验）——
    **维护者定案（2026-09-20）：只记录不测试**（无 Linux 环境）；待有 Linux 真机时按
    任务单「未完成」清单复验

- [x] M20 扩展通道迁移 Native Messaging（`done`）
  - 计划：`M20-native-messaging.md`；决策：ADR 0015
  - 证据：S0 真机四项（Edge+Chrome：SW 保活 15s 心跳零空洞 / reload 与完全退出回收 /
    重连 ≤0.4s / unpacked ID 推导与预注册）+ S1 传输层（命名管道 overlapped + Unix socket，
    15 单测）+ S2 host（stdio↔端点中继，9 合同）+ S3 安装注册（三平台 + ID 双路 + CLI，13 单测）
    + S4 扩展改造（native port + 串行化，真机捕获回传）+ S5/S6/S7（执行器/捕获/接线全量切换，
    客户端 7 合同 + 捕获 8 合同）+ S8 文档/前端路由收尾；真机 `browser.navigate` 端到端 succeeded；
    FULL GATE PASSED；feature `native-messaging-bridge` 通过

- [x] M19 编辑器交互补强（`done`）
  - 计划：`M19-editor-interactions.md`
  - 证据：面板可拖分栏+记忆 / 元素库底部 dock / 捕获自动刷新 / 运行参数+离开警告 / selector 从元素库选；技术栈决策=继续 vanilla；切 C 截图后置、切 E 留接口；full gate 通过

- [x] M18 运行控制（`done`）
  - 计划：`M18-run-control.md`
  - 证据：ADR 0011 子进程 run host；/api/runs start/status/events/cancel；前端 ▶运行/■取消/事件流面板；190 tests 全门禁。
- [x] M17 编辑器进阶（`done`）
  - 计划：`M17-editor-advanced.md`
  - 证据：变量补全/全屏画布/运行状态高亮（/api/runs/latest-events）；184 tests 全门禁。
- [x] M15 WorkBuddy 连接器入驻（`done`）
  - 计划：`M15-workbuddy-connector.md`
  - 证据：CLI auth/status/unauth 三件套 + statusMatch 契约；workbuddy-connector/ 目录（meta type:cli + cli.json runtime python + icon.svg + skills/rpa-automation/SKILL.md + references 三件套）；修真实部署缺口（commands/ 打进 wheel + 包内优先解析）；干净 venv 本地路径安装验证；181 tests 全门禁。
- [x] M16 混合捕获 auto 模式（`done`，由 M14 HybridCaptureSession 覆盖核心后关闭）
  - 证据：M14 混合捕获实机验收（插件腿网页 Ctrl+Click + UIA 腿桌面 F9 + 让位）；剩余 DPI 坐标换算边界降级为已知边界。
- [x] M14 浏览器捕获（bsk 执行 + 自研扩展捕获 + 混合捕获 + 桌面 hover）（`done`）
  - 计划：`M14-extension.md`
  - 证据：bsk 执行传输（M14a）+ content-script 扩展无缝捕获 + HybridCaptureSession + 桌面 hover 细粒度钻取 + 元素编辑确认 + 「＋捕获」入口；实机验收（登录态小红书、跨浏览器无缝、混合双通道）；175 tests 全门禁。
- [x] M14.5 CLI 通道对齐（`done`）
  - 计划：`M14.5-cli-parity.md`
  - 证据：`catalog`/`capture browser|desktop`/`elements list|show|verify` 子命令与 devserver 同权；元素校验下沉能力层；cli_parity 合同 7 项；138 tests 全门禁。
- [x] M13.1 流程目录化与元素即流程资产（`done`）
  - 计划：`M13.1-flow-dir-assets.md`
  - 证据：每流程一个目录 `<name>/workflow.json` + 元素资产 `<name>/elements/*.json`（可入版本库）；元素端点嵌套 `/api/workflows/{name}/elements[/{el}[/verify]]`；capture pick saveAs 需 flow；前端元素库按当前流程；122 tests 全门禁。
- [x] M13 编辑器元素库（`done`）
  - 计划：`M13-element-library.md`
  - 证据：元素库面板 + 插入到节点 + 删除 + 结构校验（verify）+ selector 捕获按钮；POST/DELETE/verify 端点；110 tests 全门禁。

- [x] M12 编辑器美化与中文化（`done`）
  - 计划：`M12-editor-polish.md`
  - 证据：i18n 映射层 + 防漂移门禁、命令面板两行卡片（滚动条根除）、节点卡片中文重构、属性面板中文 + 术语表、悬浮操作条；99 tests 全门禁。
- [x] M10 元素捕获（`done`）
  - 计划：`M10-capture.md`
  - 证据：桌面 UIA 窗口作用域 hit-test（免疫覆盖层劫持）+ 浏览器 persistent/chrome-inspect-ws 双传输、ElementDescriptor 落库、真实 E2E（浏览器合成点击 + 桌面执行器回验 matchedCount == 1）、M10c 立项设计；105 tests 全门禁。
- [x] M11 编辑器交互升级：结构化树形画布（`done`）
  - 计划：`M11-editor-tree.md`
  - 证据：维护者确认切片 1 拖拽体验；切片 2-5（控制节点表单、多选批量、复制粘贴 id 重映射、快照撤销）；93 tests 全门禁。

## 已完成（早期）

- [x] M9 编辑器 v1：零构建单页（`done`）
  - 计划：`M9-editor.md`
  - 证据：ADR 0008 放行 + `devserver/static/index.html` 单页（命令面板/线性画布/schema 表单/编译回显/打开保存闭环）+ `GET /` 唯一静态路由 + Playwright Chromium E2E 与 3 项合同测试；87 tests + 全门禁。

- [x] M8 设计期服务与编辑器架构决策（`done`）
  - 计划：`M8-devserver.md`
  - 证据：ADR 0007（devserver 隔离边界/捕获契约/待定问题结案）+ `rpa_core.devserver` 骨架（catalog/compile/workflows CRUD + 捕获 501 占位，零新依赖）+ CLI devserver 子命令 + 架构检查隔离断言 + 11 项合同测试；curl 全流程实测；83 tests + 全门禁。S1 验证移入 `M10-capture.md`。

- [x] M7 命令面小扩展（`done`）
  - 计划：`M7-command-surface.md`
  - 证据：win32 timeoutMs 对称（findElement 此前声明未实现一并修复）、data.format fail-fast 模板渲染、UIA COM 繁忙容错；S0 实验确认 Chrome 152 封锁默认 profile CDP；72 tests × 3 轮 + 全门禁。

- [x] M6 API 调用方入门契约（`done`）
  - 计划：`M6-api-usage.md`
  - 证据：`docs/api-usage.md` + `examples/api-usage/` 可运行示例（run/pause/resume 全链路实测）+ README 链接；70 tests + 全门禁通过。

- [x] M5 API 面决策（`done`）
  - 计划：`M5-api-decision.md`
  - 证据：ADR 0006（进程内 API 先行、HTTP 推迟、排除清单结论）+ 公开签名冻结契约测试 4 项；69 tests + 全门禁通过。

- [x] M4.5 数据命令补齐（`done`）
  - 计划：`M4.5-data-commands.md`
  - 证据：`data.writeText` + `data.limit` 契约与合同测试、百度示例纯文本产物（limit 10）；65 tests + 全门禁通过。

- [x] M2.2 Windows 桌面 UIA 主线验证（`done`）
  - 计划：`M2.2-uia-winforms.md`
  - 证据：WinForms 测试应用全链路 E2E（含对话框 + 双 session、3 连跑一致）、timeoutMs 轮询 + EnumWindows 兜底、manifest 对称合同测试、`docs/desktop_backends.md` 分工文档。
- [x] M4 暂停与继续（`done`）
  - 计划：`M4-pause-resume.md`
  - 证据：ADR 0005 + `RunStatus.PAUSED` + action 边界暂停/恢复契约 + 7 项边界测试；AGENTS.md 规则 8 修订；55 项测试与完整门禁通过。
- [x] M3 检查点与恢复语义（`done`）
  - 计划：`M3-recovery.md`
  - 证据：版本化 checkpoint + 路径键完成集合 + `indeterminate` / `recovery_required` 终态 + 崩溃注入测试；ADR 0004；48 项测试与完整门禁通过。
- [x] M2.1 旧元素库导入器（`done`）
  - 计划：`M2.1-element-importer.md`
  - 证据：静态旧元素盘点 + `LegacyElementImporter` + provenance/diagnostic 模型 + 确定性 fixture 测试完成；全门禁通过。
- [x] M2 Windows 桌面自动化垂直切片（`done`）
  - 计划：`M2-desktop.md`
  - 证据：`desktop.uia` + `desktop.win32` 双后端、Win32 记事本 E2E、合同测试、完整 harness 门禁通过。

- [x] M1.2 副作用契约（`done`）
  - 计划：`M1.2-effects.md`
  - 证据：类型化副作用、重放和幂等 policy、unsafe retry 双层拒绝、真实 E2E effect 证据，以及 30 项测试通过。
- [x] M1.1 Runtime 正确性（`done`）
  - 计划：`M1.1-runtime.md`
  - 证据：稳定错误分类、任务与子进程清理、有界重试、可靠运行证据，以及 24 项测试通过。
- [x] M1.0 确定性浏览器与 Python worker 垂直切片（`done`）
  - 证据：`../PROGRESS.md`


## M124：信息板指令增强（2026-12-04）

- **S1 已完成**：`board.append`（新增行）与 `board.update`（修改单元格）分离；
  `update_cells` 只动指定列，系统列（_source/_at）不许被流程改。
- **S2 待做**：`board` 字段加下拉选板（`x-enum-source: 'rpa.listBoards'`）；
  `row` / `cells` 字段加自定义控件 `board-row-editor`（逐字段输入 + 图片路径/剪贴板）。
  这需要扩展 manifest 的 `x-custom-widget` 与表单渲染器。
- **列被编辑后的处理方案**：目前系统列只读、业务列随便改。如果用户要「来源列被改了
  就拒绝」或「改了就记日志」，需要再加 `board.append` / `board.update` 的 `onEdit` 策略。

## 2026-12-09 顺手发现的红（当日已清两条）

- [x] `test_gui_start_run_does_not_pass_float_flag` → 已改。`--float` 是 `show_float` 的 opt-in
  （q 拍板保留这个开关），旧断言写于该参数还不存在的时候，一加就恒红。改为行为断言：
  默认不传 / `show_float=True` 必传（`tests/contract/test_editor_breakpoints.py`，真 handler +
  替身子进程）；`test_runtime_float.py` 只守结构层的「开关在、且挂在 if 分支下」。
  两条负向（无条件传 / 永不传）实测红并还原。
- [x] `check_console_shell.mjs` 第 8 条 → 已修：沙箱补 `createSchedulesView`，import 名单改为从
  console.js 现算、缺 stub 直接报「哪个名字没补」。**更正**：它在 `check_all.py` 的前端判据清单里
  （之前误判「没被引用」是 Grep 默认跳过 `.harness` 隐藏目录所致），所以它红着 = 全门禁红。
  另做一条行为负向（console.js 去掉信息板脏时拦跳页）确认接线判据仍有牙齿。
- [ ] `test_xhs_*.py::test_copy_matches_main`：主 `workflows/` 与 `apps/xhs-workbench/workflows/`
  副本不一致，疑似来自 q 未提交的 `workflows/xhs-modal-lazy/workflow.json` 改动，是否同步由 q 定。
- 环境级老问题仍在：`.venv` 坏 ⇒ 子进程用例报 `No module named 'pydantic'` / `.venv/Scripts/python.exe` rc=5。

## 方向记录（未排期）

- **通用工作台做壳、平台能力做成包**（小红书/抖音/微博复用同一侧边栏）：见
  `.harness/adr/0025-platform-packs-on-generic-workbench.md`。前提是 ppx dev 通用壳先打磨好，
  且壳里要先补「导航/视图注册点」；小红书作第一个包，不同时开抖音/微博。

## 指令对标（2026-12-09 盘点）

- 报告：`docs/yingdao-command-parity-2026-12-09.md`（98 条全量参数签名 + 域级缺口 + 已核参数表）。
  P0 候选：process 域（打开程序/运行命令行）、HTTP 请求、字符串/列表/字典操作集、JSON 读解析、
  文件复制/移动/重命名/遍历、剪贴板读写。P1：真 Excel 读写、切换标签页/iframe 指令化、循环相似元素闭环。
- [x] 小修已清：`board.update`、`browser.pressKey` 补中文名；新增 `check_command_labels.py`
  （双向：缺名/指向已删指令都红）并挂进 `check_all.py`。
- 报告已升 v2（逐参数版，影刀 426 条本地目录）。desktop 双后端合并由 q 拍板，
  任务单 `.harness/tasks/M128-desktop-backend-merge.md`（S1 独有能力上提 → S2 分派层 →
  S3 删 win32 面 → S4 文档），未开工。

## 任务清单（2026-12-09 排定）

顺序前提：ppx dev 通用壳继续打磨（方向 ADR 0025）；指令侧按下列顺序，
核心是「同一批 manifest 只改一遍」。

| 序 | 里程碑 | 内容 | 状态 |
| --- | --- | --- | --- |
| 1 | M128 | desktop 双后端合并成单指令面 | **已收口**（S1-S4，见 `M128-desktop-backend-merge.md`） |
| 2 | M129 | 窗口免会话直取（会话为主 + 可选直取），依赖 M128 | **已收口**（S1-S3，见 `M129-window-direct-targeting.md`） |
| 3 | M130 | 系统与网络地基：process.start/kill、http.request、clipboard 读写 | **已收口**（S1-S3；无独立任务单，证据见 `PROGRESS.md` 三条 + 本文「M130 尾巴」） |
| 4 | M131 | 数据处理集：text 操作、list/dictionary 操作、json.parse/stringify + data.readJson | **已收口**（S0-S4，见 `M131-data-processing.md`） |
| 5 | M132 | 文件与目录：复制/移动/重命名/遍历/建目录 | 待建任务单 |
| 6 | M133 | Excel 最小闭环 6 条（打开/读区域/写单元格/追加行/另存/关闭，输出接 data.table） | 待建任务单 |
| 7 | M134 | 桌面坐标级鼠标键盘 5 条（移动/点击/滚轮/键盘输入/取位置） | 待建任务单 |
| 8 | M135 | 通用参数统一：执行后延迟、等待元素、锚点+九宫格+偏移一组共享参数 | 待建任务单 |

P1（P0 之后再评开工）：M136 网页闭环（切换标签页/iframe/循环相似元素/关联元素）、
M137 窗口与流程（等待窗口/IF 窗口存在/退出流程/子流程）、M138 输入与对话框参数组 + 抓取翻页套件。
P2 不做，清单见 `docs/yingdao-command-parity-2026-12-09.md` §5。

## M129 尾巴（2026-12-09）

- 桌面 `sessionId` 仍是普通文本字段，没有网页那样 `enumSource: webpages` 的会话下拉。
  要做真「会话下拉」需新增 `rpa.listDesktopSessions` RPC（按流程节点可见范围列会话）
  + 前端 enumSource 通道 + 判据；本轮按任务单「UI 只做呈现」不扩范围。
- 直取样例 `examples/windows-desktop/workflow-direct-target.json` 只过 `cli validate`，
  元素定位语义未在靶机实跑；起靶机时补一轮 E2E（不在默认门禁内）。

## M130 尾巴（2026-12-09）

- `system.terminateProcess` 目前只支持按 PID。按名称终止需要先枚举进程（无 psutil 依赖），
  且必须精确匹配 + 多匹配硬报错，防止误杀；另立切片，不与应用层进程管理混在一起。

## M130 S3 尾巴（2026-12-09）

- **剪贴板 OS 层真回环未验**：`tests/commands/conftest.py` 的 M36 防线禁止测试进程碰真实剪贴板，
  所以矩阵驱动用进程内替身（证明接线与语义），但「`clipboard.setText` 写完记事本能粘贴出来」
  没有实测。出路：写进 `RPA_DESKTOP_E2E=1` 的桌面 E2E（跑完还原用户剪贴板），另立小任务。
- 顺带记录一个既有盲区：`check_param_consumption.py` 对**零参数命令**直接 `continue`
  （不计 checked 也不计 skipped），所以 `clipboard.getText` / `clipboard.clear` 不出现在计数里。
  零参数命令没有「声明了不读」的风险，暂不改；但计数对不上（88 manifests vs 86 checked）时
  别误判成有命令被跳过。

## ADR 0026 尾巴（2026-12-11，相似元素组）

> 2026-12-14 收口：**前两条已由 S6 三片清掉**（二样本捕获交互 / 元素库组徽标），任务单
> `.harness/tasks/ADR-0026-S6-similar-element-capture.md`。下列原描述保留作缺口取证。
> 剩余缺口只有「浏览器真机二样本走通」——本轮是 RPC/UI 契约与替身验证，未占机实测。

- **捕获交互未接线**：`capture_kit/group_selector.group_css_from_paths` 只有单测消费者，
  没有生产调用点。缺的是「捕获第 1 个 → 捕获相似元素 → 捕获第 2 个 → 预览 N 个命中 → 命名入库」
  这条交互 + 它需要的捕获会话状态机（一个会话攒两个描述符）。能力层（值模型 / getElements /
  循环节点 / `element` 参数）已全通，手工写 `elementKind: "group"` 的资产也能用，
  **但界面上造不出组资产**——「能力齐、入口缺」。下一步 S6 见 `adr/0026-similar-element-groups.md` §N1。
- **元素库组展示未做**：`listElements` 把 `elementKind=group` 当普通元素列出（无徽标/命中数）。
  元素库工具区是刻意的「单按钮」形态（`check_element_library.mjs` 钉着），加按钮属于改既有
  设计取向 ⇒ 动手前先问维护者。
- **桌面腿**：影刀 `win32.element.get_all_elements` 有对应能力，`desktop.click` 走
  elementId/locator，多命中语义不同，另立 ADR（本轮按拍板只做网页）。

### 2026-12-14 官网复核新增（2026-12-15 S7 收口：1/2/3/4/5 已清，6/7 未清）

> S7 四片已落：① 下标取项 = `data.itemAt`（不是改引用文法也未放开 py 门控）；
> ② 关联父元素 = `getElements.scopeSelector` + 扩展 domOp 全路径限定；
> ③ 起止索引 = `ForEachElementNode.start_index/end_index`；
> ④ 元素操作扩面 = hover/setValue/setAttribute 吃 element。
> ★ 复核修正：第 1 条里「值/链接/源码/属性没有入口」是**错的**——`getText.infoType`
> 早有 text/html/outerHTML/value/href/attribute 六项（M53），且 S4 已让它吃 element，
> 实际缺的只有 hover/setValue/setAttribute 三条（已清）。
> 真机浏览器刷新场景与 scope 未占机实测，标待真机确认。下方第 6/7 两条仍未清。

对照影刀帮助中心《循环相似元素(web)》《获取相似元素列表(web)》《获取元素对象(web)》
逐项复核，S1–S6 之外仍有：

1. **元素操作六选一只覆盖 2 项**：影刀 operation = 对象/文本/值/链接/源码/属性；
   我方 `getElements` 只产对象、`getText` 吃 `element`，值/链接/源码/属性没有
   `element` 入口（`queryAll` 只认 selector，`setValue`/`setAttribute`/`hover` 都不吃 element）。
2. **关联父元素（scope）**：影刀两个列表取数指令都有该参数，我方 `getElements` 没有；
   官方「两列表长度不同 → 先循环共同父元素」场景走不通。
3. **循环起止索引**：影刀高级参数 start/end（0 基、含 end、-1 末项），
   `ForEachElementNode` 只有 items + item_var。
4. **★ ADR §1.5 口径漏洞**：ADR 写「页面刷新用现有 `forRange` + 每轮重取 + 下标取项即可搭」，
   但引用文法（`model/references.py::_PATH`）只有点分隔标识符，**没有 `[i]` 下标**；
   `{{py: …}}` 的 worker 作用域含 `steps`，理论上可下标（本轮未实测）。⇒ 在补一等下标
   语法或实测 py 路径前，不要把该场景记成「已覆盖」。
5. **元素对象可喂的命令太少**：只 `click`/`getText`；影刀对象可直接悬停/设值/设属性。
6. **懒加载相似元素列表变体**、**动态元素（属性值绑全局变量按文本定位）**：均无；
   我方 selector 静态且禁变量混排，属有意取舍，但官方把它当刷新/错位场景通用解。
7. **捕获期闪烁预览 + 编辑路径收窄**：我方组态刻意退到简单面（防层级勾选把组改回单点），
   抓多了只能重捕，不能就地收窄；校验期有命中数/截图（`verifyDraft`），非同款交互。

有意不做（已拍板，勿当缺口）：operation 假开关、组存 N 个样本、桌面腿相似元素、
元素库新增捕获按钮。

### 2026-12-15 真机测试流程挖出（已清）

> 来源：`workflows/baidu-similar-titles/`（getElements → forEachElement → getText → data.log）真机跑通时顺带发现；
> 经维护者拍板后当日修复。

- [x] **组资产静态校验与 S6 落盘形状自相矛盾**（`done`，2026-12-15）——`model/capture.py::_group_errors`
  删掉 `selector.path` 必填（S6 拍板组只留一条 selector，`group_document` 本来就不写 path）；
  `_path_errors` 对「一旦出现就校验形状」保留。`test_element_group.py` 改为
  `test_group_without_path_passes` + `test_group_with_path_still_validates_path_shape`；
  `rpa-core elements verify --flow baidu-similar-titles baidu_title_group` 现为 valid。
- [x] **`{{steps.<id>.<输出>}}` 简写编译放行、运行期不认**（`done`，2026-12-15）——编译器
  `check_reference` 对 `steps` 收严为必须 `steps.<id>.outputs.<key>`（少一层直接编译错，不再拖到
  运行期 `INVALID_REFERENCE`）；`test_editor_element_loop.py` 示例改用规范写法并补
  `test_save_rejects_shorthand_step_reference` 负向用例。
