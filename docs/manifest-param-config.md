# Manifest 参数配置能力审计

> 审计对象：`commands/**/*.json`（65 条命令，241 个输入字段）
> 代码入口：`src/rpa_core/model/command.py`（契约模型）、`catalog/loader.py`（加载校验）、
> `devserver/static/app.js`（属性面板渲染）、`compiler/compiler.py` + `runtime/orchestrator.py`（门禁）
> 结论日期：2026-09-10

> ⚠ **已过期（2026-10-13 复核）**：本文是 2026-09-10 的快照，**计数与 fx 语义都已不适用**，引用前先按下列事实校正：
> ① 命令数 **65 → 86**（`commands/**/*.json` 实有）；② 字段级 `x-fx` **4 → 12**、`x-python` **2 → 4**；
> ③ 第 59 行「`x-fx`：该字段支持 **`${变量}` 引用**」**口径两处都过期**（2026-12 M127 复核）：
> 引用语法现在**只有一种**——`{{变量}}`（唯一事实源 `model/references.py`）。`${变量}` 与
> `[变量]` 都退化成**纯文本**（前者是用户会手打的形态，后者与 CSS 属性选择器 `a[title]` 撞车）；
> `x-fx` 也不再表示「fx 模式」，它现在是**该字段允不允许「变量与文本混排」**的声明
> （整串 `{{x}}` 任何字段都能写，混排在其它字段是**编译期硬失败**）；`[变量]` 那套 `resolve_tags`
> 已经删除。**节点不再存 fx 状态**：`_exprModes` 只剩 `python` 一个合法值。
> ④ 桌面 GUI **已改为读 `x-fx` / `x-python`**（2026-10-13 M57 起）：`param_form._build_field` 按字段级声明给
> `fx` / `Py` 按钮，与 Web 同一份声明、同一套规则；此前「对**所有**「纯 `string` 且非 `enum`」字段一律给 fx
> 开关」的宽松行为**已废除**。且 `fx` **不是开关**（`setCheckable(False)`，点击即弹变量列表、选中直接插入），
> `Py` 才是模式开关；菜单内容**只列用户命名的变量**（流程参数 / 输出别名 / 变量写入目标 / 显式命名的循环与
> 错误变量），按来源分三组、组标题为不可点的灰行——`steps.<节点id>.outputs.<字段>` 自动路径与内置作用域
> （`loop.item` / `error.code` / `error.message`）**不进菜单**，但仍可手打引用，运行期语法与编译期校验不变
> （M57 追加，2026-10-13；见 `MainWindow._reference_groups`）；
> ★ **菜单还要守「变量可见范围」**（2026-10-14 维护者拍板：**与编译器同口径**）：当前节点
> **不能引用自身或之后节点声明的变量**，循环/错误变量只在词法嵌套内可见。三组内容由
> `compiler.compiler.visible_scope(root, catalog, node_id)` 现算（遍历序与 `compile()` 逐条对齐：
> children 顺序 / if 的 then→else / try 的 body→catch），**GUI 与 Web 都不再自己遍历一遍**：
> 桌面 `_reference_groups(node_id)`（节点 id 由 `_show_action_form` 挂载时喂入）读它，
> Web `app.js::visibleScopeAt` 是另一份实现但其判定由共享用例表
> `tests/contract/data/scope_visibility_cases.json` 与 node 门禁
> `scripts/check_scope_visibility.mjs` 钉住（JS == 用例表 == `visible_scope` == 编译器）。
> 端到端判据：菜单给出的**每一条**路径塞进该节点都必须编译得过（`test_gui_param_form.py`）。
> 刻意照抄编译器的一条语义：`then` 里声明的变量在 `else` 里、`try` 体里的在 `catch` 里**可见**
> （先序遍历累积别名所致）—— 要改的是编译器，不是菜单。
> 另：自引用与「之后节点」不再共用报错文案（`Self variable reference (declared by this node)`
> vs `Forward variable reference (declared later)`）；`v = ${v}`（读目标旧值）仍合法。
> 已知欠账：Web 的 `${` 补全里 `steps.<节点id>.outputs.*` 仍是**全流程**收集，前向 steps 引用同样
> 会被编译器拒（见 `tasks/BACKLOG.md`）。
> ⑤ 「影刀侧 fx 语义」另见 `docs/yingdao-web-cmds-benchmark.md` §三-8（影刀的 fx 是**变量选择器**，
> 其左侧 **Python 图标**才是表达式模式开关）；
> ⑥ 新增字段级 **`x-multiline`**（2026-10-13 M58 起）：声明它 ⇒ 该 string 参数改用**多行输入区**
> （桌面 `QPlainTextEdit`、Web `textarea`），对标影刀「可能会有大量输入的参数以输入区域展现」。
> 与 `x-fx` / `x-python` **可叠加**（先多行输入区、再挂表达式按钮）。当前 4 个字段：
> `browser.executeScript.script`、`browser.input.text`、`data.setVar.value`、`browser.handleDialog.promptText`；
> ★ 桌面与 Web **读同一个键名**（有判据钉住），加字段时两端自动同步。
> 另：表达式控件**编辑态双缓冲**（`ParamForm._expr_slots`）——切 `Py` 时两种模式各记一份内容、互不覆盖；
> 缓冲**只在面板内存**，落盘仍是「模式 + 一份值」（`with` + `_exprModes`；模式只剩 `python`），
> 模型与运行期未变。
> ⑦ **引用语法统一成 `{{变量}}`，fx 态取消**（2026-12 M127，维护者拍板）：原来两套
> （`${…}` 整串 / `[变量]` 混排 + `_exprModes` 里的 `fx` 态）在参数框做成胶囊之后已经没有意义，
> 而且 `[]` 与 CSS 属性选择器撞车。现在**手打的 `${x}` 与 `a[title]` 永远是纯文本，只有
> 「插入变量」产出的胶囊才是引用**；混排能力改由 manifest 的 `x-fx` 派生（`orchestrator`
> 运行期现读声明），节点不再存 fx 态；非 `x-fx` 字段出现混排、以及表达式位（条件 / `items` /
> `return` / `forRange`）出现混排都是**编译错**。定界符为什么是 `{{}}` 的完整论证写在
> `model/references.py` 的 ★★ 注释里。判据：`tests/contract/test_reference_syntax.py`
> （命令与字段从 catalog 现算，不写死字段名）+ `tests/unit/test_resolver.py` +
> `scripts/check_param_form_ui.mjs` 的胶囊段。
> ⑧ **网页对象的方法只在 Py 模式**（2026-12-08）：`workers/webpage.py` 的 `WebPage`
> 包装会话 ID，提供 `get_url/get_title/get_html/get_text/reload/back/forward/stop_loading/
> wait_load/activate`；读取方法实时走现有扩展 RPC，不缓存页面信息。普通参数与 JS 字段里
> `{{webpage}}` 仍是**会话 ID**，不是 DOM 对象。**函数不能跨进程序列化成安全 JS 值**：
> 方法可能发 RPC、产生副作用；JS 只能接收已取回的字符串/数字/布尔/null/数组/对象。
> `executeScript.script` 的 `x-code: javascript` 因此只负责把引用值写成 JS 字面量，
> 不自动调用 Python 方法。影刀官方文档也把网页对象列为 Python 侧 `xbot.web.Browser`，
> JS 的传值另走「待传入参数」，没有「网页对象方法直接变成 JS 函数」的证据。
> ⑨ **方法胶囊已接通**（2026-12-08，依据 `rea-yigndao/影刀指令参数设置机制报告.md` §9）：
> `resources/variable_types.json` 声明网页对象的 `get_url/get_title/get_html/get_text`
> 四个零参只读方法；fx 树按 manifest `resourceType: webPage` 展开中文方法名。非 Py
> 插 `{{webpage.get_url()}}` 胶囊，Py 插裸表达式；resolver 先调用真实对象再返回字符串，
> JS 字段收到的是安全字面量而不是函数。副作用方法（reload/back/...）刻意不进 fx 树。
> 编译、运行、改名、胶囊序列化共享 `REFERENCE_TOKEN_RE`；未知/带参/私有方法编译硬失败。
> PPX 构建把类型表复制到 `api/resources/variable_types.json`，冻结态由
> `RPA_VARIABLE_TYPES_JSON` 指定，不留「开发态有、打包后丢」的断链。
> ⑩ **fx/Py 能力改由控件表派生**（2026-12-08，依据影刀报告 §11）：`model/editor_caps.py`
> 是唯一映射，manifest 字段用 `x-editor` 声明 textbox/memoedit/spin/select/code 等控件；
> 不再新增 `supportsFx/supportsPython` 或逐字段 `x-fx/x-python` 白名单。文本/数字有 fx+Py，
> select 用 `x-variable-options: true` 在同一下拉加变量，代码可插引用但没有 Py 切换。
> `sessionId`、元素、正则、图片与运行时注入字段刻意不给通用文本入口。保存与运行期读
> 同一派生声明。**本轮不改值模型**：`_exprModes` 的 Py 持久化仍是现状，影刀 Kind 机制另议。
> ⑪ **Py 已进入值模型**（2026-12-08 下午，第二项已铺开）：`model/field_value.py`
> 把值分为 literal/text/variable/mixed/python；Python 源码以 `{{py: <源码>}}` 存进 `with`，
> 回读由值恢复 Py，**`ActionNode._exprModes` 已删除**，不再双写模式。`{{path}}` 与
> `{{object.read_method()}}` 仍是受限引用，`{{py:...}}` 才是 worker 求值的完整表达式；
> 两者不混为同一个权限层级。编译器校验 Py 语法与控件能力，orchestrator 只剥标记后交
> worker；改名按 token 改源码，API 重开时剥标记给编辑器。旧 `_exprModes` 文件按
> extra=forbid 明确拒绝，不写迁移层。判据：`tests/contract/test_field_value.py` +
> `test_editor_param_form.py` + `test_editor_rename.py` + `test_reference_syntax.py`。

---

## 一、速览

manifest 的参数配置分四层：**能力骨架已具备，但除 `x-outputs` / `x-fx` 外大部分仍没铺开。**

> ⚠️ 下表「覆盖」列是 2026-10 的快照（当时 65 条 manifest），规模数字已过期（现 92 条）。
> 2026-12-07 复核过的两行已在备注里标出；**要准数请直接数 `commands/`**，
> 口径与差距见 `.harness/yingdao-gap-matrix.md` §六。

| 层 | 关键字 | 覆盖 | 状态 |
|---|---|---|---|
| manifest 顶层 | `input_schema` / `output_schema` / `errors` / `default_timeout_seconds` / `effect` | 65/65 | 完整 |
| manifest 顶层 | `retryable` | 11/65 | 有数据、无 UI 契约（本次修复） |
| manifest 顶层 | `x-outputs` | 34/65 → **62/98**（2026-12-07 复核） | 已铺开；`sessionId` 只由打开/接管类命令声明（网页对象单一产出点）。同日删掉三条自造输出（waitLoad/stopLoading 的 url、waitFor 的 matchedCount），全仓 0 引用 |
| manifest 顶层 | `x-var-write` | 1/65 | 只 `data.setVar` |
| input_schema 根 | `x-param-groups` | **11/84** | M108 起铺到 click / input / scroll / getText / navigate / attachWindow（含 win32 后端）|
| input_schema 根 | `x-depends` | **7/84** | 只支持「单字段等值」；M108 起有前端消费者（置灰）|
| 字段级 | `x-enum-labels` | **4 / 32 个 enum 字段** | 28 个枚举值在 UI 里仍是英文 |
| 字段级 | `x-fx` / `x-python` | **155 / 6**（2026-12-07 复核） | 「一个字段只有一个变量入口」：声明了 fx 的字段不再挂整格下拉 |
| 字段级 | 控件类型 | **无此关键字** | 前端按 key 名硬编码 |

一句话：**参数的「是什么」（JSON Schema）很完整；「怎么给用户看、怎么填」几乎全靠前端硬编码。**

---

## 二、现有配置全景

### 1. manifest 顶层（`CommandManifest`，`extra="forbid"`）

| 关键字 | 语义 | 覆盖 |
|---|---|---|
| `input_schema` | Draft 2020-12 子集：`type`/`properties`/`required`/`enum`/`default`/`minimum`/`minLength`/`pattern`/`items`/`oneOf`/`additionalProperties` | 65/65 |
| `output_schema` | 输出结构（运行值校验） | 65/65 |
| `errors` | 该命令可抛出的错误码白名单 | 65/65 |
| `default_timeout_seconds` | 默认超时 | 65/65 |
| `effect.{kind,replay,idempotency}` | 副作用种类 / 重放策略 / 幂等策略 | 65/65（replay：unsafe 39、safe 20、idempotent 6） |
| `retryable` | 该命令的错误是否值得重试 | 11/65（true） |
| `x-outputs` | 输出字段元数据：`label`（别名框标题）/`primary`（主输出）/`hidden`（不给别名框） | 34/65 |
| `x-var-write` | `{"field": "varName"}`：该字段是变量写入目标 | 1/65 |
| `x-fx` / `x-python` | 顶层声明（模型里有字段） | **0 使用（死字段，见 P2-10）** |

### 2. input_schema 根（JSON Schema 允许未知关键字，故可自由挂扩展）

| 关键字 | 语义 | 覆盖 |
|---|---|---|
| `x-param-groups` | 参数分区：`[{label, fields[], collapsed?, auto?}]`，对标影刀「常规/高级」 | 11/84 |
| `x-depends` | 字段联动：`{field: {控制字段: 期望值}}`，不满足时**置灰但保留值**（隐藏会让全量提交缺键）| 7/84 |
| `oneOf` | 标准 JSON Schema 分支 | 1/65 |

### 3. 字段级（`properties.<name>`）

**标准键**：`type`(250)、`description`(114)、`minLength`(87)、`default`(62)、`minimum`(48)、`enum`(32)、`items`(10)、`minItems`(3)、`minProperties`(2)、`pattern`(1)

**扩展键**：
- `x-fx`(**120**，2026-12 复核)：该字段允许**变量与文本混排**（`{{变量}}` 与普通文字混在一个值里）
  → 渲染变量入口按钮；混排放在没声明的字段是**编译期硬失败**，不再是静默字面量
- `x-python`(6)：该字段支持 Python 表达式 → 渲染 py 切换按钮（`_exprModes` 唯一合法值）
- `x-enum-labels`(4)：枚举值中文化（`msedge` → "Microsoft Edge"）

### 4. 节点侧（`model/workflow.py` 的 `ActionNode`）

与参数实例相关：`with`、`output_aliases`、`timeout_seconds`、`retry_count`、`retry_backoff_seconds`、`retry_backoff_max_seconds`、`_exprModes`（字段表达式模式）。

### 5. 标签层（`devserver/static/i18n.js`，不在 manifest 内）

`commands`(65) / `fields`(71) / `commandFields`(11 条命令覆盖) / `kinds`(4) / `effects`(5) / `ops`(8) / `glossary`(11)。
→ **参数中文名与枚举值是"前端字典 + manifest"双份来源**，这是后面多个缺口的根因。

---

## 三、缺口清单

### P0 — 直接影响"参数面板是否可信"

**P0-1　重试能力没有 manifest→UI 契约（本次已修）**
- 修复前：前端用 `manifest.effect.replay === "unsafe"` 自行推断，且只是**置灰**输入框 + 警告，仍然占位；
- 三处口径还不一致：编译器按 `replay==unsafe` 硬拒；运行时按 `error.retryable AND manifest.retryable` 门禁；
- 后果：**9 个 safe + 6 个 idempotent（共 15 条）命令声明 `retryable=false`，用户填了重试次数却永不生效**（静默失效）；
- 修复：`retryable` 成为唯一事实源，`retryable !== true` 时**不渲染**「重试次数」；详见第四节。

**P0-2　参数分组只覆盖 11/84（M108 已铺开关面板最长的那批）**
除 navigate 外的 64 条命令，参数平铺在「输入参数」下（如 `browser.click` 有 8 个字段、`desktop.click` 有 7 个），
无法对标影刀的「常规/高级」折叠，长表单难扫读。

**P0-3　字段联动只覆盖 7/84，且表达能力单一（M108 已接通前端：置灰 + 提示）**
`x-depends` 只支持「某控制字段 == 某值」一种条件（如 `{browserType: "msedge"}`），
不支持 `in`、`!=`、多条件与/或，也不支持「当前值不满足时清空」。联动类命令尤其需要。

**P0-4　参数控件类型无声明 → 前端按 key 名硬编码**
`app.js` 里仍有三处特判：
- `key === "varName" && node.command === "data.setVar"` → 变量下拉
- `key === "sessionId"` → 会话选择器（按 `resources` 猜类型）
- `key === "selector"` → 元素选择器
新增命令若也想要这些控件，**只能改前端代码**。这是"参数能力欠缺"里最硬的一条。

### P1 — 影响填写体验与对标度

**P1-5　枚举值中文化只覆盖 2/30**
仅 `navigate.json` 的 `action/waitUntil` 有 `x-enum-labels`。
其余 28 个字段（`clickType: single/double`、`button: left/right/middle`、
`state: visible/hidden/detached/attached`、`matchBy`/`matchMode`/`selectBy`…）在面板里显示**英文原值**。
前端虽有 `i18n.ops` 兜底，但它只覆盖 8 个条件运算符键，兜不住这些。

**P1-6　缺字段级输入提示与单位**
无 `x-placeholder`、`x-unit`（如 `timeoutMs` 现在的 label 靠手写「（毫秒）」）、`x-example`。

**P1-7　缺字段级显隐/高级标记**
无 `x-hidden`（内部字段）、`x-advanced`（自动进「高级」组）。
当前只能靠手写 `x-param-groups` 的 `fields` 列表，**新增字段忘了登记就会掉进「其他」组**（默认行为，但不显式）。

**P1-8　缺条件必填 / 互斥**
只有 `required`（静态）。没有 `requiredIf`（如 `action=goto` 时 `url` 必填）、`mutuallyExclusive`。

**P1-9　`x-fx` / `x-python` 覆盖率极低**
241 个字段里只有 4 个声明 `x-fx`、2 个声明 `x-python`。
`browser.click` 的 `selector`、`browser.getText` 的 `selector` 等**理应可引用变量**的字段都没有入口。

### P2 — 卫生与延伸

**P2-10　顶层 `x-fx` / `x-python` 是死字段**
模型里声明在 manifest 顶层，但 65 个 manifest 中 0 使用；实际用法都在 `properties.<field>` 下。
同名不同层，容易写错位置且不报错（顶层写了会被模型接受，前端却不读）。

**P2-11　标签无 locale 维度**
`x-enum-labels` / `x-outputs.label` / `i18n.js` 全是中文硬编码，无 `en` 兜底。

**P2-12　缺敏感字段标记**
密码/token 类字段（如 `browser.cookieSet.cookies`）无 `x-sensitive`，日志与事件里原样落盘。

**P2-13　缺显式参数顺序**
渲染顺序＝`properties` 的插入序（JSON 规范里对象无序），跨工具格式化后可能变序。无 `x-order`。

**P2-14　缺「元素对象」参数类型**
项目有 `elements/` 元素库，但 manifest 无法声明「该参数是一个元素对象」，
`selector` 始终是裸字符串，无法与元素库联动（影刀的元素参数是可拾取、可复用、可失效重定位的）。

---

## 四、本次已修：重试次数改为 manifest 驱动

**设计原则：`retryable` 是「能否配置重试」的唯一事实源，三层共用同一口径。**

```
可重试 ⟺ manifest.retryable === true
  ├─ 前端：retryable !== true → 不渲染「重试次数」输入框（旧版是置灰占位）
  ├─ 编译器：retry_count > 0 且 replay == unsafe → 编译失败（原有）
  └─ 运行时：error.retryable AND manifest.retryable → 才真正重试（原有）
```

`retryable !== true` 分两种原因，UI 给出不同文案：
- `unsafe-replay`：重放不安全（重复开网页/重复提交），填了会编译失败；
- `not-declared`：指令未声明可重试，填了不会生效。

手改 `workflow.json` 遗留的非法值不再静默：给一条红色说明 + 「清除重试次数」按钮。

改动文件：
- `src/rpa_core/devserver/static/app.js`：新增纯函数 `retryPolicy(manifest)`；`retryCountField` 改为
  「不允许时返回 `null`（不渲染）」，仅当节点上残留非法值时给出清除入口。
- `scripts/check_retry_policy.mjs`（新增）：从 `app.js` 抽取同一份 `retryPolicy` 源码校验 8 个判定用例，
  并对 `commands/` 全量 manifest 交叉校验，防止声明与判定漂移。

修复后的覆盖面：**11 条可显示重试，54 条不再显示**（39 unsafe + 15 未声明）。

> 若希望某些命令支持重试，正确做法是把该 manifest 的 `retryable` 改为 `true`
> （`safe` / `idempotent` 才允许；`unsafe` 会被契约模型直接拒绝）。
> 当前 `retryable=true` 的 11 条都是"等待/查找/读取文本"这类有瞬时抖动的命令，
> 而 `cookieGet` / `getWindowList` 等确定性读取保持 `false` —— 这是**策略**而非疏漏，不应无脑全开。

---

## 五、建议的关键字草案（待定优先级）

```jsonc
{
  "input_schema": {
    "type": "object",
    "properties": {
      "selector": {
        "type": "string",
        "minLength": 1,
        "x-widget": "element",        // 控件类型：element | session | variable | file | password | textarea | json
        "x-placeholder": "支持 CSS / 文本 / XPath",
        "x-fx": true,                 // 允许变量与文本混排（{{变量}} + 文本）
        "x-element": { "libraries": ["web"] }  // 可绑定 elements/ 元素库
      },
      "url": { "type": "string", "x-fx": true, "x-required-if": { "action": ["goto"] } },
      "timeoutMs": { "type": "integer", "x-unit": "毫秒", "x-advanced": true, "x-order": 30 }
    },
    "x-param-groups": [
      { "label": "常规", "auto": true },            // auto：非 advanced 字段自动归入，免手写 fields
      { "label": "高级", "fields": ["timeoutMs"], "collapsed": true }
    ],
    "x-depends": { "userDataDir": { "action": "launch" } }  // 条件联动：只支持等值
  }
}
```

配套要求（否则新关键字又变成"声明了没人读"）：
1. `x-widget` 落地时，**删掉 `app.js` 里 `varName`/`sessionId`/`selector` 三处硬编码**，改为读 manifest；
2. `x-param-groups.auto` + `x-advanced` 落地后，把 65 条命令的分组一次性铺开（P0-2）；
3. 新增一个 `scripts/check_manifest_param_meta.mjs`（或并入 pytest），
   校验「枚举无中文标签」「控件类型非法」「分组漏登记字段」等，防止再退回硬编码。
