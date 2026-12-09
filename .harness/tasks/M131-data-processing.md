# M131：数据处理集（文本 / 列表 / 字典 / JSON）

Status: `done`

拍板：2026-12-09 维护者「p0、p1 评估要补哪些，p2 先不做」；任务清单序 4。
依据：`docs/yingdao-command-parity-2026-12-09.md` §5 P0；影刀本地目录
（`text` 12 / `list` 15 / `dictionary` 6 / `json` 2 = 35 条）。

落地：**23 条**（text 6 / list 8 / dict 6 / json 2 / data.readJson 1），指令总数 88 → 111。
影刀 35 条里没做的按原计划暂缓，清单与理由写在
`docs/yingdao-command-parity-2026-12-09.md` §5 的「数据处理集落地情况」（pad / changeCase /
toNumber / numberToText / get_text_length / append_text_in_newline / shuffle / reverse /
extend / intersection / difference / indexOf / 列表插入方式合并档）。

## 为什么这一片是 P0

流程里「把上一步的字符串切开、拼回去、塞进字典、转成 JSON」是每天都发生的动作。
现在缺这一层，用户只能整段写 Python —— 那是「能力有但不给用」，而且绕开了取消传播与
错误码（用户 Python 跑在 worker 子进程里，返回值形状也不受 manifest 约束）。

## 与既有能力的关系（先查，不重复造）

- `data.formatText` / `data.log` / `data.setVariable` 已在 `commands/data/`；
  文本域新增指令**必须**先核这几条覆盖了什么，能扩参数就不新增指令。
- `data.table.*` 是「内存表 + CSV」，列表/字典**不是**它的别名：
  表是有列与筛选的二维结构，列表是有序标量集，别用表去模拟列表。
- `data.writeJson` 已存在（只有写）；本片补「读 + 解析」。

## 值模型约束（动手前必须确认，可能出 S0 探针）

这些指令大量进出「列表」「字典」这类**对象值**：

1. 变量能存对象（`{{var}}` resolve 回原对象）——要先实测确认，不能假定；
2. manifest 的 `type: array` / `type: object` 参数配 `x-fx` 时，编辑器胶囊与执行期解析
   是否同一口径（`model/field_value.py` 的 resolve / resolve_mixed 两种口径）；
3. 对象值**不进** `x-python`（Py 源码返回对象虽可序列化，但类型契约会漂）。
   若发现吃不下，宁可先只支持 `{{var}}` 引用，不硬塞。

> 这一节是硬门槛：S1 之前先跑一个探针确认 1 与 2，结论写回本节。探针结论错了，
> 后面 35 条指令会集体长在错的地基上。

## 值模型结论（S0 实测，2026-12-09）

三条都来自真跑，不是读代码推出来的；每条都有常驻用例，删掉那条用例就等于把结论退回传闻。

1. **对象值能当值传，且不会被文本化**。变量里存 `[1, "a", {"k": 2}]`，`{{清单}}` 整串引用在
   `resolve` / `resolve_mixed` 两个口径下都返回**原对象**；`_coerce_string_fields` 只收敛
   `type == "string"` 的字段，所以 array/object 字段的值原样过 `input_schema` 校验、原样进
   worker 子进程（JSON 往返不变形）、经 `x-var-write` 原样写回 variables。
   用例：`tests/unit/test_runtime.py::test_object_values_survive_as_values_not_text`
   （setVar 定义 → limit 读 `{{清单}}` → checkpoint 里比对；`items` 现在**没有** `x-fx`
   也照样成立，这条顺带证明「array 参数不靠 x-fx 也能取值」）。
2. **编辑器保存链另有一道门：`type: array` 的参数必须带 `x-editor`（取 `value`）才可能写引用**。
   `save_node_params` 的 `is_expr` 分叉靠字段的 `x-fx` 能力，而能力只从 `x-editor` 派生
   （`model/editor_caps.py`）；没有它，`{{清单}}` 会走进 `_coerce` 的 `json.loads` 并报
   「不是合法 JSON」。所以本片所有 array/object 参数一律 `x-editor: value`，
   `data.limit.items` 是第一个落点。用例：
   `test_editor_param_form.py::test_array_param_takes_a_variable_reference_not_only_a_json_literal`
   （同时钉住「引用原样落盘」与「非引用的坏值仍被拒」两个方向）。
3. **对象值不进 Py 这条不额外开孔**（与任务单原议「若吃不下就先只支持 `{{var}}`」一致）：
   新字段统一 `x-editor: value / memoedit`，Py 能力随控件派生，与 `board.append.row`、
   `data.setVar.value` 同源。类型契约仍在分派前由 `input_schema` 校验，Py 返回形状不对会
   明确 `INVALID_INPUT`，不存在静默漂移；真要禁止 Py 得先改 `EDITOR_CAPS`，那是另一片。

## 切片（全部收口）

- **S0 探针**：见上。`data.limit.items` 补 `x-editor: value`（此前该参数在编辑器里根本
  没法引用变量——写 `{{清单}}` 会被 JSON 强转拒掉）。
- **S1 文本 6 条**：`text.split` / `join` / `replace` / `extract` / `trim` / `substring`。
  `separator` 枚举（空格/制表/换行/自定义）+ `isRegex` + `removeEmpty`；
  自定义分隔符支持 `\n` `\t` 转义（单行控件没法敲换行）。
- **S2 列表 8 条**：`create` / `append` / `setByIdx` / `getByIdx` / `length` / `remove` /
  `sort` / `dedupe`。**函数式**：返回新列表 + `varName` 写回，不原地改（原地改会让回放与
  分支看到半改状态）。位置 0 起、负数从末尾数、越界硬报错。
- **S3 字典 6 条**：`create` / `set` / `get` / `keys` / `values` / `remove`。
  `get` 的「键不存在时」两档（报错 / 默认值），**没有静默返空这一档**；报错消息带现有键名。
- **S4 JSON 3 条**：`json.parse`（失败带行列号）、`json.stringify`（`indent=0` 紧凑档，
  用 `separators` 去掉多余空格）、`data.readJson`（与 `readText` 同 workspace 约束 / UTF-8 /
  `effect=read`）。

## 验收证据

- 四条矩阵真跑：text 39 + list 35 + dict 25 + json/readJson 38 变体全绿（真子进程）。
- 静态闸门：`check_param_consumption` 109 条 0 缺口（28 条走注册表逐命令切片）、
  `check_command_matrix` 111 条全表覆盖、`check_command_labels` 双向一致、
  `check_error_contract` 97 checked / 14 unsliced（4 条 table + 8 条「码在入参守卫里」，
  已逐条写进 `UNSLICED_DECLARED` 台账）、architecture / docs / host-boundary /
  editor-workspace / rpc-wire / ledger / tasks / branch-scope 全绿。
- 负向：S0 两刀（读侧能力 / 写侧强转）、S1 两刀（掏空过滤 + 塞未消费参数点名称红）、
  S2~S4 四刀（去重 / 缺键报错 / 紧凑分隔符 / readJson 不解析），八刀实测红且逐字节还原。
- 环境备注：本轮 `.venv/Lib/site-packages` 的 `.py` 被清空（只剩 `.pyd`/`dist-info`），
  测试改走 `uv run --no-project --with ...`；用 HEAD 基线复核过，17 条环境/历史红与
  本轮改动无关（OCR 缺 ddddocr、CLI 脚本未安装、XHS 副本、`_exprModes` 旧夹具、
  `browser.waitFor` 桩缺 effect 证据）。

## 原切片计划（已完成，保留供追溯）

### S0 值模型探针（半天量级）
- 在 `tests/unit/` 里写一条最小用例：变量存 `[1, "a", {"k": 2}]`，命令读 `{{list}}`
  拿回同一对象（不是字符串化）；`type: array` 参数声明后编辑器/执行期都接受。
- 产出：结论 + 一条常驻用例（它是「对象值可传」的唯一事实源）。

### S1 文本域（12 条 → 先做 6 条高频）
- 必做：`text.split`（分割）、`text.join`（聚合）、`text.replace`（替换，含正则档）、
  `text.extract`（正则提取，含「全部匹配」）、`text.trim`（去两端空白）、
  `text.substring`（按位置/按标记截取）。
- 暂缓并登记：`pad`（补齐）、`changeCase`、`toNumber`、`numberToText`、`length`、`appendNewline`
  —— 前四个高频、后两个用现有 `data.formatText` 能凑；等前 6 条跑顺再补。

### S2 列表域（15 条 → 先做 8 条）
- 必做：`list.create` / `append` / `getByIdx` / `setByIdx` / `remove` / `length` /
  `sort` / `dedupe`。
- 暂缓：`insert` 的四种插入方式合并为一档、`shuffle`、`reverse`、`extend`、
  `intersection`、`difference`、`indexOf`（用 `list.create` + 变量循环可凑）。

### S3 字典域（6 条 → 全做）
- `dict.create` / `set` / `get` / `keys` / `values` / `remove`。
- 键不存在时的行为要显式：`get` 带「键不存在时」档（报错 / 用默认值），不许静默返空。

### S4 JSON 域（2 条 + 补 readJson）
- `json.parse`（文本 → 对象，解析失败报 `INVALID_INPUT` 且带出错位置）、
  `json.stringify`（对象 → 文本，`indent` 可选）、`data.readJson`（文件 → 对象，
  与 `data.writeJson` 对称）。
- 编码口径与 `data.readText` 一致（同一编码参数与默认值），别另起一套。

## 通用验收（每片都要过）

- manifest 声明即被读：`check_param_consumption` 0 缺口；参数变体覆盖
  （`check_command_matrix`：每参数至少一个变体、枚举全档、数值两取值、≥1 负路径）。
- 用例表可执行：能真跑的必须有驱动（对象值用变量传入），跑不了的标 `knownGap` 并写清出路，
  不许整表标缺口。
- i18n：指令名 + 新字段中文标签（`check_command_labels` / `test_param_meta`）。
- 负向验证：每片至少两刀（例如「正则编译失败被当空匹配」「去重把顺序打乱」），
  实测红并逐字节还原。
- 错误码：解析/类型错误一律 `INVALID_INPUT`，不混 `EXECUTOR_FAILED`。

## 风险

- **安静的类型漂移**：`"1"` 与 `1`、`["a"]` 与 `"a"`。宁可硬报错也不猜——
  用户的流程在半夜跑，错类型静默通过比报错更贵。
- **正则能力**：影刀的「提取方式」有内置档（数字/邮箱/URL…）。别照抄成 12 个枚举值，
  先用「自定义正则 + 全匹配开关」两档，内置档按真实需求再补。
- **列表原地修改 vs 返回新值**：本仓的值模型是函数式返回，`append` 类指令应当
  「返回新列表并写回变量」，而不是原地改（否则回放/分支会看到半改状态）。
  `x-var-write` 的口径要在 S2 定死并写进 manifest 说明。

### 实测后回填

- 类型漂移的第一现场**不在运行期，在编辑器保存链**：`type: array` 参数没 `x-editor` 时，
  用户写 `{{清单}}` 直接被 `json.loads` 拒掉（「不是合法 JSON」），连跑都跑不到。
  所以「参数能引用变量」这件事必须由字段声明证明，不能让用户猜。
- `elem` / `value` 这类「任意类型」参数的**字面量一律按文本写入**（继承 `data.setVar.value`
  的口径）：这是值模型里唯一还带点「猜」的地方，已在 manifest 的 description 里写明
  「数字/对象请引用变量或切 Py」。要根治得给编辑器加类型化字面量控件 —— **已登记**到
  `BACKLOG.md`「任意类型参数缺『类型化字面量』控件」。
- 排序混类型的报错**已换成中文**并说清「先统一类型」：`_list_sort` 捕获 `sorted()` 的
  `TypeError` → `INVALID_INPUT`，文案点名「数字与文本混在一起」并给出两条出路，
  不再是 Python 原文把排查方向带偏。
