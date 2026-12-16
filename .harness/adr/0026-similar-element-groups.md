# ADR 0026：相似元素（对标影刀：命中集 + 元素对象循环，仅网页）

状态：**定案**（2026-12-11，维护者逐点签字：值模型传值 / 组存 elements 标记 / element 先铺 click+getText / 新增循环节点）
日期：2026-12-11
关联：ADR-001（元素引用模型）、ADR-002（ref-only 去快照）、ADR-0023（选择器优化/M106 运行期唯一性）、
`docs/yingdao-gap-catchup.md` D4、`docs/adr-001-element-reference-model.md`；
影刀信源：`rea-yigndao/影刀指令与参数参考.html`（`web.element.get_all_elements` / `web.element.foreach_element` 的 handler 配置、
inputs/outputs 全量定义）、影刀官方帮助中心《循环相似元素(web)》《网页相似元素循环常见场景及解决方案》、
`影刀元素库与流程编辑器逆向报告.md`、`影刀网页元素筛选器优化报告.md` §5.2 `makePathMinimal`

## 0. 拍板与问题

维护者先拍 C 档全量、只做网页；复看后追加 **"再看下影刀的情况，按对标影刀的来"**。
本版按影刀实测改写，v1 里"组内每元素独立资产 + 模式派/样本派双轨"的设计**作废**——那是我按 C 档字面推的，
影刀不是这么做。

场景：① 取搜索结果列表的所有标题；② 依次点击所有标题。

### 0.1 影刀真相（取证，不是印象）

| 影刀机制 | 实证 |
|---|---|
| 相似元素组 = **一条 selector**，不是 N 个独立元素资产 | `get_all_elements` / `foreach_element` 的 `selector` 参数类型 `WebElement`，`editor: uitarget, onlySelector:true, selectorType:simple`；定位方式可选"默认（捕获元素）/ CSS选择器 / XPath选择器" |
| 捕获是**二样本成组**：抓第 1 个 → "捕获相似元素" → 抓第 2 个 → 系统用合并算法产出一条组 selector | 官方 FAQ《如何捕获相似元素组》；逆向报告 `SelectorNode.Merge/SameAs` / `SelectorBridgeSimilarTransformByElementIdsRequest` / `Tools.Spy.SelectorBuilder.BuildSimilarSelectorV2`；JS 侧 `makePathMinimal`（真实查询贪心收缩：命中数严格减少且保留全部样本，**不是**要求命中集恰等于样本集） |
| 运行期把组 selector 展开成 **WebElement 对象列表**，不是文本、不是 selector 字符串 | `get_all_elements` outputs: `element_list : list<xbot._web.element.WebElement>` + `element_count`；`foreach_element` outputs: `loop_item : WebElement` + `loop_index : int` |
| 循环项可**直接作为点击等操作的目标** | 官方《循环相似元素(web)》："获取元素对象：对象本身，可执行点击、悬停等操作"；`operation` 选项 element/text/value/href/html/attr |
| 循环输出可按位置切片 | `foreach_element` 高级参数 `loop_start_index`（默认 0）、`loop_end_index`（默认 -1） |
| 刷新/新标签页场景的官方解法 | 《常见场景》：不刷新直接循环；新标签页另取网页对象；**页面刷新则用 For次数循环 + 每轮重新获取列表 + 下标取项**；元素操作后从列表消失则每轮点第一项、长度为 0 退出 |

一句话：**影刀的核心不是"元素组资产"，是"元素对象（WebElement）+ 命中集"值模型**——
捕获产出一条组 selector，运行期展开成对象列表，循环把对象直接喂给点击/悬停/取文本。

### 0.2 我们的现状与本版要补的

| 现状 | 证据 |
|---|---|
| 元素库单元素一等资产：`elements/<name>.json`，selector.css + candidates + path | `model/capture.py::ElementDescriptor`；`apps/editor/api/api.py::_do_commit` |
| 引用是单值 `elementRefs: {参数键: 元素名}` → 解析成一条 css 注入 selector 参数 | `runtime/element_refs.py::_VALUE_BY_KEY`；ref-only（ADR-002） |
| 多命中被自愈修成唯一（ADR-0023/M106：`matchedCount>1` 走唯一化） | 组 selector 若不显式授权，会当失败救援 |
| selector 字段非 x-fx，禁变量文本混排 | `compiler/compiler.py::_validate_action` |
| **无任何"元素对象"值类型**：变量只能是 scalar/list/dict，native 值模型里没有 DOM 句柄 | `runtime` 变量作用域（orchestrator scopes）；`resolve` 只认整串引用 |
| 读多命中已有 `queryAll`（文本列表）、`dataScraping`（二维行表） | `commands/browser/*.json` |
| 循环已有 `forEach` / `forRange`，loop 变量 `{{loop.item}}` / `{{loop.index}}` | `model/workflow.py`；`orchestrator._run_loop_iteration` |

**结论：对标影刀的真正缺口是"元素对象"这个值类型**，不是"元素组资产"这个文档。
上一版草案把组资产当主体是抓错了重点——影刀的组就存一条 selector，没存 N 个样本。

## 1. 决策

### 1.1 值模型：新增"元素引用值"（web element value）

不传 DOM 句柄跨进程（Python ↔ 扩展，禁止动态句柄）。元素是**带会话身份的定位值**：

```
ElementValue = {
  "kind": "browser",
  "sessionId": "<webpage session>",
  "selector": "<css/xpath 串，命中该项>",
  "index": 0,                      # 命中集里的位置
  "matchedCount": 10,              # 展开时的命中总数（诊断用）
}
```

- 它是**一等变量值**：可存进 loop 变量（`{{el}}`）、可作为 action 输出（`element`）、
  可整格引用传入任何"接受元素对象"的参数（新参数键 `element`，不是 `selector`）。
- 元素对象**不携带 DOM 节点**，扩展侧按 `selector` + `index` 现场 `querySelectorAll` 后取第 index 个 ——
  影刀的 `WebElement` 也是这个语义（对象可被传递，但操作前重新定位）。
- **失效语义**：命中数不足或 index 越界 → 硬失败（对齐 ref-only `ELEMENT_REF_MISSING` 的 fail-closed 口径），
  不静默取第一个。这条比影刀严格（影刀文档允许"点第一项"作为刷新场景的解法，
  那由用户在流程里显式写 `forRange` + 固定 index=0，不靠本值模型降级）。

### 1.2 数据模型：元素组 = 一条组 selector（不存 N 个样本）

复用单元素资产载体，新增 `elementKind: "group"`（或独立 `elementSets.json`，二选一由签字定）：

```json
{
  "id": "<stable-id>",
  "name": "搜索结果标题",
  "kind": "browser",
  "elementKind": "group",
  "selector": {"css": "<二样本成组产出的一条 css>", "candidates": []},
  "selectType": "selector | css_selector | xpath_selector",
  "verifyCount": 10,
  "metadata": {"captureSamples": 2}
}
```

- **不存成员样本**：影刀的组就是一条 selector；样本是捕获过程原料，不是资产。
- 组 selector 命中数可 >1，这是**合法状态**——需要一处显式开关让自愈不把它"修"成唯一（见 §1.4）。
- 元素组是独立资产，与元素库单元素并列展示，用图标/标签区分；M92/M93 的"元素分组"是 UI 文件夹，
  与"元素组"名字相近但语义不同，UI 文案须分开。

### 1.3 捕获交互：二样本成组

影刀产 `buildSimilarSelectorV2`；我们由 `extension/content.js` 纯函数区 `groupBuildSimilar`
（S8，2026-12-15 对齐影刀 6.4.14 网页 V2 实际代码路径）实现：

1. **样本校验与 `<a>` 修正**：要求同 tag；不同时把其中的 `<a>` 替换为父节点，去重后数量
   不变且 tag 一致才继续，否则拒绝（「指定元素与当前元素不属于同类型」）；
2. **公共祖先**：祖先链跨 shadow host，取最深公共元素；公共祖先就是唯一样本 ⇒ 拒绝；
3. **从叶到根真实查询贪心收缩**：在真实 DOM 上执行 `selectBySelector`（CSS/XPath/shadow），
   接受条件是 `isValidPath`：**命中数严格减少且命中集仍覆盖全部样本**（不要求恰好等于样本集）；
4. **属性规则**：`class` 逐个累加（过滤状态类/哈希后缀）；普通属性先试 `=值`、失败降级为
   `[attr]` 存在；`useText=false` 排除 `innerText/title/href/aria-label`；文本/链接算子不参与；
5. **删除冗余节点**：非叶、非语义标签（保护 `table/form/button/tr/td/ul/li/img/a/textarea/select/input`）、
   未挂已选属性的节点逐个删；命中元素引用与顺序完全不变才永久删；
6. **shadow 分段**：`shadow:` + `::shadow` 段（与 runtime `domOp` / verify 同款前缀协议）；
7. **输出与实测**：产出 css 回查覆盖两样本且 ≥2；能力层复核命中数、写 `verifyCount` 与
   `metadata.diagnostics`（算法、命中数、采取约束、删除节点）；只留一条组 selector，不存样本 path。

条件不具备时（扩展未带回组结果、页面已刷新）能力层退回 `group_selector.py::group_css_from_paths`
的路径级静态前缀合并（仅保留路径的降级路径，不是主算法）。公共祖先为样本本身/深度结构不同
且跨 shadow 等无法可靠收缩的情形 fail-closed 返回 `GROUP_NOT_SIMILAR`，不静默退化。

### 1.4 命令面：两条指令 + 循环项直喂

对标影刀 `get_all_elements` / `foreach_element`：

| 指令 | 输入 | 输出 | 对标 |
|---|---|---|---|
| `browser.getElements` | `selector`（相似元素的组选择器） | `elements`（ElementValue[]）+ `count` | 影刀 `web.element.get_all_elements` |
| `browser.forEachElement`（**节点**，不是命令） | `items`（整格引用 `{{steps.getX.elements}}`）+ `item_var` | 循环体每轮注入 `{{loop.<item_var>}}`（ElementValue）+ `{{loop.index}}` | 影刀 `web.element.foreach_element` |

★ 实施时对影刀的 `operation`（element/text/value/href/html/attr）**刻意只做 element 一项**：
`operation` 在影刀上是「同一条指令取什么」，而我们从 `getElements` 只产元素对象，
文本/属性读取已由 `queryAll` / `dataScraping` / `getText` 承担。留一个没有产出源的枚举
＝假开关（勾了不生效），比缺功能更坏；因此 `forEachElement` **只遍历元素对象列表**，
混入标量项直接 `INVALID_INPUT`（要遍历文本列表用 `forEach`）。
`forEachElement` 也从显式循环指令改成**控制流节点**（见 §1.5），理由同既有 `forEach`：
控制流是 workflow AST，不是命令插件（AGENTS.md 规则 1）。

- **`browser.click` 等元素操作命令新增 `element` 参数**（ElementValue 整格引用），与 `selector` 互斥；
  传 `{{loop.item}}` 时执行器按 ElementValue 现场定位，**跳过唯一化自愈**，按 index 取项。
  这是"循环项直接点击"的落点——与影刀"元素对象可直接点击"同构，且不碰 selector 非 x-fx 的禁令
  （`element` 是独立参数键，整格引用合法）。
- `queryAll` / `dataScraping` 保持原样（文本/表格读取是另一档需求，影刀也有文本操作选项）。

### 1.5 循环节点 vs 循环指令

影刀把"循环相似元素"做成**指令**（`isLoop:true`），不是通用 forEach 节点的一个变体。
 ours 已有 `ForEachNode` 通用节点。两种接法：

- **A（贴影刀）**：新增 `ForEachElementNode` 节点，`items` 整格引用前置 `getElements.elements`，
  每轮把 ElementValue 写进 loop 变量。**本版选这条**——参数面板能照抄影刀，且不需要把
  ElementValue 塞进 `forEach.items` 的类型约束。
  实施时把原方案里的「组引用 + operation + 起止索引」收窄成「items 引用 + item_var」：
  索引切片的真实用法是「for 次数循环 + 每轮重取」（页面刷新场景，见下），做进节点内部
  会变成第二套定位语义；operation 收窄理由见 §1.4 的 ★。
- **B（复用）**：`forEach(items = {{steps.getX.elements}})` 先展开再循环。保留为"用户可手搭"的路径，
  不额外做节点。

页面刷新场景：影刀官方解法是"For次数循环 + 每轮重新获取列表 + 下标取项"，用现有 `forRange` +
`getElements` 就能搭，**不做特殊自动重取**（保持与影刀同构）。

## 2. 实施切片与落地状态（2026-12-11）

| 切片 | 内容 | 状态 |
|---|---|---|
| S1 值模型 | `model/element_value.py`：`ElementValue` 校验（键集封闭 / index 越界 fail-closed）+ `expand_element_inputs` 唯一展开点 | **已落地**（`tests/unit/test_element_value.py` 26 条 + 三刀负向） |
| S2 组资产 | `ElementDescriptor.elementKind: group` + 组语义校验（browser-only / `verifyCount ≥ 1`，2026-12-15 对标影刀修订，见 ADR 0027 §C）+ 二样本成组纯函数 `capture_kit/group_selector.py` | **模型与纯函数已落地**；★ **捕获交互未接线**（见 §N1） |
| S3 命令面 | `browser.getElements`（三份 manifest + 用例表 5 变体 + 执行器）+ `ForEachElementNode`（模型/编译/运行/面板） | **已落地**（矩阵 + 契约 + 单元，含 fail-closed 负向） |
| S4 元素对象直喂 | `click`/`getText` 的 `element` 参数（`selector` 的替代入口）+ 扩展 `matchIndex` 取值 + 跳过唯一化 | **已落地**（编排器层契约 + JS 判据 + 矩阵 269 变体） |
| S5 编辑器 | 循环相似元素节点（模板/面板/卡片/容器/改名）+ 指令中文名 + 门禁 | **节点已落地**；★ **元素库组展示未做**（见 §N1） |

每片 `check_all.py` 末行 `FULL GATE PASSED` + rc=0；新判据负向验证 + 逐字节还原（本 ADR 的 S1/S3/S4/S5 均做过注入→红→还原）。

### N1. 明确未接线（不假装完成）

- **二样本捕获交互**：`capture_kit/group_cursor` 的 `group_css_from_paths` 只有单测消费者，
  **没有生产调用点**。缺口是「捕获第 1 个 → 点『捕获相似元素』→ 捕获第 2 个 → 预览 N 个命中
  → 命名入库」这条交互，以及它需要的捕获会话状态机（一个会话里攒两个描述符）。
- **元素库组展示**：`listElements` 现在会把 `elementKind=group` 的资产当普通元素列出来
  （没有分组徽标/命中数提示）。元素库工具区目前是刻意的「单按钮」形态
  （`check_element_library.mjs` 钉着），加按钮属于改既有设计取向 ⇒ 需维护者单独拍板。
- 影响：手工写 `elementKind: "group"` 的资产**能用**（`getElements` 只认 selector，
  不读 elementKind），但用户界面上**造不出**组资产。也就是「能力齐、入口缺」。

下一片（S6）建议顺序：捕获交互状态机 → 预览命中数（复用 `rpa-capture-verify` 活体通道）
→ 元素库徽标。这三步都不动值模型与命令面。

### N2. S6 拍板与任务单（2026-12-14）

维护者签字：① 入口放**捕获后编辑框的按钮**（跟影刀一致，不是浮窗、不是元素库面板）；
② 组 path 跟影刀对齐 —— 只留一条组 selector，不存两样本 path；③ S6.3 元素库组徽标照做，
但仍按影刀信息架构、**不新增捕获按钮**（面板单按钮形态保留）。
任务单：`.harness/tasks/ADR-0026-S6-similar-element-capture.md`（旁支，不占 active 位）。
2026-12-14 收口：三片全落，§N1 的前两条缺口已清；仅剩真机浏览器二样本走通待验。

## 3. 代价与已知不做

- **代价**：值模型 + 组资产 + 两条指令 + 循环节点 + 编辑器，跨 5 片；比上一版草案更聚焦（不建样本资产双轨）。
- **不做桌面**：`win32.element.get_all_elements` 影刀也有，但桌面 elementId/locator 语义不同，另立 ADR。
- **不做 iframe 跨文档**；shadow DOM 已在 S8 用 `::shadow` 分段覆盖（同文档 shadow root 内样本）。
- **不做组级活体批量校验**（C4，依赖会话保活）；只做捕获时实测命中数。
- **不做自动重取**：刷新场景由用户用 `forRange + getElements` 显式搭（影刀同款）。

## 4. 维护者拍板（2026-12-11，四点逐项签字）

1. **值模型**：ElementValue（带 sessionId/selector/index），传值不传 DOM 句柄。理由：跨进程边界只能传值。
2. **组资产落点**：`elements/` 里加 `elementKind: "group"` 标记（复用现有读写/引用对账），不另建 `elementSets.json`。
3. **`element` 参数铺开范围**：先 `click` + `getText`（覆盖"点击所有标题"与"取所有标题"两例），其余命令验证后再铺。
4. **循环节点**：新增 `ForEachElementNode`，不复用 `ForEachNode` 的新 items 形态（贴影刀指令参数面板）。

## N3. S7：操作面对标影刀补齐（2026-12-15）

任务单：`.harness/tasks/ADR-0026-S7-element-ops-parity.md`（旁支，`done`）。四片按序落地：

1. **下标取项地基**：新增一等命令 `data.itemAt`（列表 + 位置 → 保类型 item，越界
   fail-closed）。**没有改引用文法、也没有放开 element 字段的 x-python 门控**——
   py worker 里 `steps.X.outputs.elements[i]` 虽实测可用，但那是「让用户写 Python」，
   不是影刀的一等「获取列表项」。刷新场景 = `forRange` + 每轮 `getElements` +
   `itemAt(items={{steps.X.elements}}, index={{loop.index}})` + `click(element={{item}})`，
   端到端契约真跑通过。
2. **元素操作扩面**：hover / setValue / setAttribute 的 `element` 入口（manifest +
   `_expand_element_input` + `_phase_d_method_args` 的 matchIndex 注入）。
   ★ `getText.infoType` 的 text/html/outerHTML/value/href/attribute 六项在 M53 已落地，
   无需重复造 operation 枚举——上一轮盘点把「六项读取」误记成缺四项，此处更正。
3. **关联父元素**：`getElements.scopeSelector`，扩展 domOp 在 css/xpath/shadow 三条
   定位路径都限定在父元素子树内；父元素找不到返回空集（不退化全文档）。
   EXT_BUILD 0.14.0 → 0.15.0（background/content/manifest 三方同步）。
4. **循环起止索引**：`ForEachElementNode.start_index/end_index`（0 基、含 end、-1 末项、
   支持整格引用），切片在合法性校验之前，范围外的坏项不挡范围内的正常项；
   `loop.index` 是循环内位置（0 基），不是原列表下标。

每片 `FULL GATE PASSED` + 注入→精确红→md5 还原。真机浏览器场景未占机实测，待确认。

## N4. S8：成组算法对齐影刀网页 V2（2026-12-15）

任务单：`.harness/tasks/ADR-0026-S8-yingdao-group-algorithm.md`（旁支，`done`）。

- **算法迁到扩展侧真实查询**：`extension/content.js::groupBuildSimilar` 按
  `影刀相似元素实现报告.md` §3 实现样本校验（含 `<a>` 父节点修正）、跨 shadow 公共祖先、
  从叶到根真实查询驱动贪心收缩（`isValidPath`：严格减少且覆盖全部样本）、class 逐个累加、
  属性 `=值→存在` 降级、`useText=false` 排除文本/标题/href/aria-label、受保护语义标签的
  冗余节点删除（结果引用与顺序不变才删）、shadow `::shadow` 分段。
- **旧静态算法降级为兜底**：`group_selector.py::group_css_from_paths` 仅在扩展没带回组结果
  （或页面刷新丢引用）时使用；其文档已更正 `makePathMinimal` 口径（不再说「恰等于目标集」）。
- **协议扩展**：`capture_arm` 可携带首样本定位 `group`（同页用 content 缓存引用，刷新按
  `fullPath` 找回首样本）；`rpa-capture-arm` 广播与 `rpa-capture-state` 查态同步携带；
  EXT_BUILD 0.15.0 → 0.16.0（background/content/manifest 三方同步）。
- **捕获期诊断**：组描述符 `verifyCount` 为真实命中数，`metadata.diagnostics` 记录算法、
  命中数、采取的约束、删除的节点、shadow 标记；`group_document` 保持两参旧形状，仅在
  调用方有诊断时写入。
- **门禁**：新增 `scripts/check_similar_group_algorithm.mjs`（轻量 DOM 真跑 8 类用例 + 接线），
  `check_capture_broadcast.mjs` 增 group 下发/撤防清理断言；负向注入均先确认精确红再逐字节还原。

## N5. S9：埋点 / 序列化值不进组（2026-12-16）

任务单：`.harness/tasks/ADR-0026-S8-yingdao-group-algorithm.md` §4（同任务续片，`done`）。

- **现象**：百度结果页捕获相似标题得
  `#content_left h3[card-show-log="{\"temp_type\":\"text\",\"tplname\":\"www_index\"}"] > a > span > span`；
  首样本页校验正常，换一个搜索结果页就匹配不到标题。
- **根因（过拟合）**：`card-show-log` 是埋点属性，值只有 41 字符、仅含双引号，绕过了
  `extractAttributes` 的「≥50 字符 / 双引号混用」过滤；同页两样本值恰好相同，
  `tryFragment` 的「命中数严格减少且仍覆盖样本」判据把它当优质约束收下。真实查询只在
  捕获页成立，跨页模板 / 埋点值一变整条 css 失配。**两个同页样本无法证伪动态属性。**
- **判据口径（维护者 2026-12-16 拍板「不能只针对百度修复」）**：不用「以 `{/[` 起手」这类
  站点/形态特判，**统一复用影刀 `isStableValue`**——按 `-/_` 切分后每段须全字母，
  含数字 / JSON / 符号 / 中文一律视为运行期生成值，普通属性试探前 `continue`（含 `[name]`
  存在降级）。这样埋点 JSON、时间戳、会话 id、递增序号、哈希、中文动态值一次全覆盖；
  代价是 `data-level="1"` 这类含数字的合法固定值也不进组（已拍板接受）。
  只收紧成组推断，不动单元素捕获路径（那条由用户看着具体元素确认，以 class/id 为主）。
  `src` 仍走原特化（去 query 后取路径子串 `[src*=…]`），不在本次范围。
  EXT_BUILD 0.17.3 → 0.17.4（窄判据版，已作废）→ **0.17.5（通用判据，三方同步）**。
- **门禁**：`check_similar_group_algorithm.mjs` 用例 11 由单 JSON 扩成 6 形态（埋点 JSON /
  时间戳 / 会话 id / 序号 / 哈希 / 中文），各放一个无该属性的同结构干扰项令「加它能减少命中」
  成立；另有用例 10 + 11g 钉住稳定字母值仍进组（判据未过严）。负向删掉 `isStableValue`
  拦截 ⇒ 5/5 可命中形态精确红（纯数字时间戳由 `extractAttributes` 更早剔除，属预期）、
  md5 逐字节还原。
- **待真机**：重载 0.17.5 后重新捕获相似标题，确认新搜索页能匹配全部标题（本轮只做静态 +
  桩 DOM 真跑，未占机实测）。

## P. 单卡自带 selector：编译期降糖（2026-12-16）

**问题**：§1.4/§1.5（2026-12-11）把指令拆成两段——`browser.getElements(selector)` 出元素列表 →
`forEachElement(items=引用)` 只遍历列表。维护者 2026-12-16 指出：这样「循环相似元素」和
「循环每一项」差别不大——selector（「找谁」的语义）藏在前置节点里，循环卡只剩「照名单念」，
与影刀 `web.element.foreach_element`「一条指令自带 selector、进循环查命中集逐项给 loop_item」
不同构。

**推翻 §1.5 的取舍**：影刀原版参数类型 `WebElement (editor: uitarget, onlySelector:true)`
证明 selector 本就在循环指令上。当初拆两段是为绕开「编排器不 import executors」（COM 初始化
阻断 GUI）的硬约束，但解法选错了层——正确做法是把翻译放到**编译期**而非暴露给用户。

**拍板方案（编译期降糖）**：

- 用户态回到单卡：`forEachElement` 自带 `selector`（字面 CSS 串 `{{引用}}` 或
  `elementRefs.selector` 元素资产引用，二选一、ref-only），不再填 `items`。
- `compiler/desugar.py` 在 `compile()` 最前面把单卡展开成内存树
  `sequence(action(browser.getElements, selector) → forEachElement(items={{steps.<gen>.outputs.elements}}))`。
  生成的 id 确定性（原 id + `__getElements`/`__seq`，全树避冲突），children 递归（含 if/try 分支）。
- 编排器 / 运行时**零改动**：拿到的是展开后的树，原遍历、fail-closed、起止索引逻辑照跑。
  编排器仍不 import executors——DOM 查询走 ActionNode → executor，符合架构硬约束。
- 磁盘上的 workflow.json 保持单卡形态；降糖只在内存，编辑器展示、别名/元素引用对账按单卡口径。

**取舍**：

- selector 校验（必填、二选一）放**编译期**而非模型层：编辑器插入的空卡片（selector=""）
  要能落盘，「能编辑」与「能编译」是两件事。编译期缺 selector 或双写即
  `WorkflowCompileError`，错误带 node_id 可画到卡片。
- 不暴露 sessionId（沿用 getElements 默认 = 当前激活网页）；起止索引仍保留（影刀高级参数）。
- 开发期硬切、不做前向兼容：旧 `items` 形态节点编译期拒。本仓唯一旧资产
  `workflows/baidu-similar-titles/workflow.json` 已迁移到 selector 形态（前置 getElements 节点删除，
  其元素引用 `百度搜索结果标题` 原样搬到循环卡 `elementRefs`）。

**验证**：

- `tests/unit/test_desugar.py`：树形状 / 引用路径 / id 确定性与避冲突 / ref-only / children 递归 /
  if-try 分支 / 无循环零拷贝 / compile 见展开树，8 条。
- `tests/unit/test_for_each_element.py` 改 selector 单卡 + 替身 executor（`browser.getElements`
  吐 `inputs.els`），端到端覆盖降糖+遍历+fail-closed+起止索引；新增编译期 selector 校验 3 条。
- `tests/contract/test_editor_element_loop.py` 四处改 selector 形态（模板/字段/保存/卡片摘要）。
- 负向：注入「desugar 直接返回原树」⇒ 形状 + compile 两用例 2/2 精确红，md5 逐字节还原。
- 全量 `FULL GATE PASSED`（见 PROGRESS）。

## Q. §P 修复：结构节点保存通道（2026-12-16）

真机反馈：百度搜索「相似元素取标题」流程第 4 步（循环相似元素 `eachTitle`）选了元素后
点保存没反应、无错误提示。三处断链：

1. `apps/editor/gui/src/main.js::saveParams` 首行 `selected.kind !== 'action' → return`：
   结构卡（`forEachElement`/`if`/`forEach`…）点保存**静默返回**，连请求都没发——这就是
   「存不了也没提示」的直接原因。改为只拦 `group` 虚拟行。
2. 结构卡保存请求原本不带 `element_refs`、`saveStructuredParams` 也没这个参数：元素引用
   即便进了 `nodeRefs` 也落不了盘。`saveStructuredParams` 增 `element_refs`（与
   `saveNodeParams` 同款全量语义：None 不碰 / 空 dict 清空），`forEachElement` 的 selector
   校验改看「字面串或引用至少一个」；引用态删字面 `selector`（二选一），解除引用则清
   `elementRefs` 并要求字面 `selector`。只给 action 的 `expr_modes/aliases/comment` 仍不带。
3. `structuralDetail` 不回传 `node`：前端 `resetRefs(res.node?.elementRefs)` 永远是空，
   重开引用态节点看不到引用，再保存会把已有 `elementRefs` 当空覆盖。补 `"node": node`
   （与 `nodeDetail` 同口径）；`_structural_fields` 的 selector 只读字面值，避免解除引用后
   把元素名当 CSS 预填。

失败路径：`res.ok=false` 写 `formError` 并 `renderForm`，框内显示 `CODE：错误`；空 selector
等拒绝信息现在可见。门禁：`test_editor_element_loop` 增 4 条（详情回传 node、引用态保存、
旧字面+引用收口、解除引用回字面）；`check_param_form_ui.mjs` 增 1 条真跑「选元素→保存→
提交 element_refs→失败显示错误」。负向 3 刀（放宽回 action-only / 引用态仍拒空 selector /
详情去 node）均精确红并 md5 逐字节还原。全量 `FULL GATE PASSED`。

## Q. 跨模板标题成组失败：样本标题层归一（2026-12-16）

真机反馈：百度搜索结果页「相似元素捕获标题」，一张普通/百科卡片与一张阿拉丁卡片（集微网）
都显示成结果卡片，第二样本点击后报「结构差异太大」——即扩展返回 `reason: "not-similar"`，
能力层文案「这两个元素不像同一类（标签或结构差太多）」。

**取证**（`%TEMP%\rpa-capture-trace.log`，14:16~14:17 两条 `group.extension_failed`）：

- 首样本 CSS：`#content_left > div.c-container.new-pmd.result-op.xpath-log:nth-of-type(13) > div > div.bk_polysemy_1Ef6j > h3.c-title > a`
  ⇒ 点在百度百科类卡片的标题链接 `<a>` 上；
- 第二样本在阿拉丁卡片，标题结构是 `h3.click-area-exp-title > a.cosc-title-a > span.cosc-title-slot > span.cos-line-clamp-1`
  （此前 trace 记录过同卡点击落点 `span.cos-line-clamp-1`），点在文本 `<span>` 上。

**根因**：`groupBuildSimilar` 的样本校验 `groupFixSamples` 只在标签不同时把 `<a>` 换为
`parentElement`：首样本 `<a> → h3.c-title`，第二样本 `<span>` 保持 `<span>` ⇒ 仍不同标签 →
返回 `null` → `not-similar`。这是不同结果模板（百科 / 阿拉丁）标题 DOM 层级与落点标签不一致，
而用户视觉上都只是「标题」。原算法沿用影刀「同 tag」口径，未覆盖跨模板标题。

**修法（通用，不针对百度）**：`groupFixSamples` 在标签不同时先尝试标题层归一——
两样本各自向上找最近的 `h1-h6`（`groupHeadingOf`），若都存在、不是同一个标题且标签同名，
就以两个标题元素作为样本继续后续真实查询（收缩/删冗余/回查校验均不变）。否则仍走原
`<a> → parent` 与原来的拒绝逻辑（不同结构且无同名标题祖先仍 `not-similar`）。
效果：本例两样本归一到两个 `h3`，跨模板深度不同由后代模式起手，生成 `#content_left h3` 覆盖两个标题，
不会退化成宽泛的 `#content_left a` / `span`（不把正文链接、摘要收进组）。扩展三方同步 0.17.6。

**验证**：

- `scripts/check_similar_group_algorithm.mjs` 新增用例 12：两种卡片模板（`h3 > a` vs
  `h3 > a > span > span`）、摘要里混 `span`；断言成组成功、`css === "#content_left h3"`、命中 2。
- 负向注入：删掉标题层归一段落 ⇒ 用例 12 三条精确红（`ok:false`），md5 逐字节还原。
- 既有用例 3/4/5 不受影响（`<a>` 父修正、无标题祖先的 `a` vs `span` 仍拒、深度不同同 tag 仍成组）。
- 全量 `FULL GATE PASSED`。

## R. 跨层重叠样本：结构对应归一（2026-12-16）

真机追问：页面元素重叠时（如重复卡片 `div > div > h1`），首样本点中 `h1` 层级、第二样本
鼠标稍偏点中包裹它的 `div`，相似元素怎么算？实测当前直接 `not-similar`（标签不同且
`groupHeadingOf(div)` 无标题祖先；`<a>→parent` 也不适用）。同标签跨层（外层 `div` vs 内层
`div`）则走「深度不同后代模式」可能生成 `#content_left div` 宽泛组，把内层 wrapper 也收进去。

**修法（通用）**：`groupFixSamples` 在标题层归一、`<a>→parent` 都不成立后，新增
`groupAlignCounterpart` 结构对应归一：

1. 取两样本绝对祖先链的公共祖先（跨 shadow 沿用 `groupAbsoluteLevels`）。
2. 公共祖先就是样本之一（同一卡片内一深一浅）⇒ 不归一，保持原有 `nested-sample` 拒绝。
3. 以**首样本层级为准**：比较两样本「相对公共祖先的标签链」（含 shadow 边界标记）：
   - 第二样本更深：沿其祖先链取与首样本同深度的一层，标签链完全一致才算对应；
   - 第二样本更浅：要求标签链前缀一致后，只向其后代做精确深度下探，标签后缀完全一致
     且**唯一匹配**才采用（多个候选不猜）；同深度不同标签（如兄弟卡片里的 `a` vs `span`）不猜。
4. 对齐后的两个样本仍走原真实查询驱动的收缩/回查校验，不会绕过命中验证。

**结果**：首样本 `h1` + 次样本外层 `div` ⇒ 归一为另一张卡片的 `h1`，生成 `#content_left h1.title`
标题组；首样本外层 `div` + 次样本 `h1` ⇒ 归一为两张卡片 `div`；同标签跨层也按首样本层级对齐，
不再退化成宽泛 `#content_left div`；同一卡片内 `h1` 与自身外层 `div` 仍拒绝。

**验证**：`check_similar_group_algorithm.mjs` 新增用例 13/14/15/16（跨层 h1→div、div→h1、
同卡片嵌套仍拒、同标签跨层对齐含反向）；负向 2 刀（关闭异标签归一分支持 / 关闭同标签归一）
精确红并 md5 逐字节还原；全量 `FULL GATE PASSED`；扩展三方同步 `0.17.7`。

## S. 重叠误判补查：区域兼容 + 覆盖锚点（2026-12-16）

按「还有没有别的元素重叠会误判」做了一轮系统探测（同卡片/跨卡片、同标签/异标签、覆盖锚点、
嵌套卡片、同 class 区块），发现并修复三类误判：

1. **不同区块被误配成组**：卡片里 `div.title` 与 `div.summary`（同为 div、同深度但 class
   互不相干）——同卡片两区块会被钉成 `div.card:nth-of-type(1) > div` 收两个区块；跨卡片
   `div.title` vs 摘要 `p/span` 会被结构对齐误归到摘要容器，产出 `#content_left > div > div`
   命中 4 个区块。新增 `groupCompatibleRegions`：两侧都有稳定 class 时至少共享一个基名
   （去哈希后缀）；仅一侧有 class 也视为不同区域；两侧都是标题（h1-h6）放行（跨模板标题
   类名天然不同，标题层归一已保证语义）；两侧都无 class 仍只看标签链。校验落在两处：
   对齐候选先过滤、`groupBuildSimilar` 在嵌套/单样本判定之后对最终两样本再校验。
2. **多候选回退宽泛组**：首样本 `div.title`、次样本外层 `div.card`（卡片内 title/summary
   两个同标签子 div）原先多候选直接放弃对齐，回退后代模式产出 `#content_left div` 命中 6；
   现在多候选按区域兼容收窄（只剩 `div.title`）再对齐，产出 `#content_left div.title` 命中 2。
3. **覆盖锚点误拒**：标题容器里 h1 旁有覆盖整块区域的 `<a class="hit">`（或整卡覆盖 `<a>`），
   鼠标偏移点到锚点；`<a>` 换父节点后仍与 h1 异标签，原先直接 not-similar。现在若两样本
   都在标题区域（`groupHeadingOf` 命中），用父节点修正后的两元素再走结构对应归一：
   h1 + 锚点 → 标题层组 `#content_left h1`；锚点 + h1 → 首样本父层标题区块
   `#content_left div.title`；同卡片 h1 与其覆盖锚点仍拒绝；摘要里的 span/锚点不会被误对齐。

**验证**：`check_similar_group_algorithm.mjs` 新增用例 17（同/跨卡片标题 vs 摘要四形态拒绝）、
18（多候选按类名收窄）、19（覆盖锚点双向 + 同卡片拒绝 + 摘要 span 不误对齐）；负向 3 刀
（区域兼容恒真 / 多候选不过滤 / 关闭覆盖锚点归一）均精确红并 md5 逐字节还原；全量
`FULL GATE PASSED`；扩展三方同步 `0.17.8`。

**已知边界**（结构上不可区分，不在本次硬猜）：同卡片内两个区块标签与 class 完全一致时
仍可能成组；非 `<a>` 的空覆盖层（如 `div.cover`）不自动对齐；嵌套卡片外层 h1 与内层 h1
会一并命中（都是 h1，按标题组处理）。

## T. 组选择器改完命中 0 只提醒不拦保存（2026-12-16）

维护者：「改完这个提示挺好的，但是阻止保存不太好，因为有可能离开页面了」。

`_recheck_group_selector` 原先在改过的组 css 命中 0 个或校验通道报错（页面关闭/跳走）时
返回错误，`commitElement` / win32 确认框 `_commit_from_dialog` / win32 详情 `_save`
据此拦下保存——用户离开页面后连改好的选择器都存不下来。

修法（提醒与保存解耦）：

1. `_recheck_group_selector` 保留命中实测，但返回值语义改为**非阻断提醒**：命中 0 个回
   「改完没命中任何元素，检查一下选择器或页面是否已变化」，通道报错回通道原因；不回写
   `verifyCount`。命中 ≥1 仍回写命中数。
2. `commitElement`：照常 `_do_commit`，成功结果带 `warning`，不再回 `GROUP_INVALID`。
3. win32 确认框 `_commit_from_dialog`：提醒写 `entry["commitWarning"]`，照常入库关框；
   `capturePoll(committed)` 把 `entry["commitWarning"]` / `_EditSession` 的 `warning`
   透传到响应。
4. win32 详情 `_save`：照常改名/回写定位，提醒写进 `committed` 状态的 `warning`。
5. `main.js`：`showToast` 支持 `holdMs` 自动收起；Web 确认框保存成功若带 `warning`，
   关框刷新后弹 6s 提示条；`pollCapture` 的 committed 分支同样弹提示条（覆盖桌面确认框与
   桌面详情编辑）。

**验证**：`test_editor_group_capture.py` 更新 0 命中用例并新增通道报错警告、Web
`commitElement` 入库带 warning、win32 确认框入库 + 轮询带 warning、win32 详情改名入库 +
`committed` 带 warning；`check_element_pick_ui.mjs` 新增 Web 确认框与桌面轮询两条非阻断
提示条渲染用例；负向注入 6 处（三处回退阻断 / 截断轮询 warning / 两处不弹提示条）均精确
红并 md5 逐字节还原；全量 `FULL GATE PASSED`。扩展版本不变（扩展侧无改动）。
