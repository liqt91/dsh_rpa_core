# M131：数据处理集（文本 / 列表 / 字典 / JSON）

Status: `planned`

拍板：2026-12-09 维护者「p0、p1 评估要补哪些，p2 先不做」；任务清单序 4。
依据：`docs/yingdao-command-parity-2026-12-09.md` §5 P0；影刀本地目录
（`text` 12 / `list` 15 / `dictionary` 6 / `json` 2 = 35 条）。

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

## 切片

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
