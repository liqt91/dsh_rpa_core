# ADR 0026 / S7：元素对象操作对标影刀补齐（按下标取项 → 操作面 → 关联父元素 → 起止索引）

Status: `done`

> 2026-12-15 维护者拍板「按顺序做」（承接 S6 收口后的官网复核缺口）。本任务是 ADR 0026
> S1–S6 的续片，**旁支推进，不占 `active_plan`**。四片严格按序：S7.1 地基 → S7.2 操作
> → S7.3 scope → S7.4 索引；前一片没关不启下一片。收口同步 PROGRESS.md /
> feature_list.json / BACKLOG.md / 当日 memory。

## 0. 缺口来源（取证，不是印象）

影刀帮助中心《循环相似元素(web)》《获取相似元素列表(web)》《获取元素对象(web)》逐项复核，
登记在 `.harness/tasks/BACKLOG.md`「ADR 0026 尾巴 / 2026-12-14 官网复核新增」。

S1–S6 已补齐主闭环（二样本成组 / 一条 selector / 元素对象值 / getElements / 循环节点 /
click+getText 吃 element / 组徽标）。剩下的缺口与本轮口径：

| # | 影刀 | 我方现状 | 本轮做法 |
|---|---|---|---|
| S7.1 | 刷新场景：For 次数循环 + 每轮重取列表 + 按下标取项 | ★ ADR §1.5 写「现有 forRange + getElements 就能搭」，但引用文法 `_PATH` **没有 `[i]`**；py worker 虽可下标，element 字段 x-python 门控关着 | 补一等命令 `data.itemAt`（保类型取项），刷新场景真跑通；**不改引用文法** |
| S7.2 | 循环项可悬停/设值/改属性/读值/读链接/读源码/读属性 | 只有 click / getText 吃 element | hover / setValue / setAttribute 吃 element；读值/链接/源码/属性复用 getText 扩 `mode` |
| S7.3 | 取列表/取元素对象都有「关联父元素」，只在指定父元素范围内找 | getElements 无 scope | getElements + 取项命令加 `parentSelector`（元素对象或 selector）限定范围 |
| S7.4 | 循环高级：开始位置/结束位置（0 基、含 end、-1 末项） | ForEachElementNode 只有 items + item_var | 加 start_index / end_index（节点字段沿用 item_var 的 snake_case），语义照抄影刀 |

## 1. S7.1 下标取项地基（先做）

### 取证结论（2026-12-15 实测）

- `python_worker._eval_expression` 里 `steps.getX.outputs.elements[loop.index]` **实测拿到正确 ElementValue**
  （`_AttrDict` 同时支持点号与下标），但这是「让用户写 Python」，且 element 字段 `x-python=False`
  会在编译期被拒（`compiler.py:585`）——**不走这条**。
- 引用文法 `references.py::_PATH` 只允许点分隔标识符，`{{steps.getX.outputs.elements[0]}}` 会被
  当成非法引用编译错。改文法是全局改动（resolver / JS REF_SPLIT_RE / 改名覆盖 / 编辑器胶囊），
  **本轮不碰**。
- 影刀的语义是「列表 + 位置 → 第 N 项」，我方已有 `data.limit`（列表 → 前 N 项）可作同构模板：
  新增纯命令 `data.itemAt`，输入 `items`（整格引用保类型）+ `index`（整格引用/字面量），
  输出 `item`（保原类型，ElementValue dict 也能透传）。刷新场景 =
  `forRange` + 每轮 `getElements` + `itemAt(items={{steps.getX.elements}}, index={{loop.index}})` +
  `click(element={{steps.pick.item}})`。

### 验收口径

- manifest `commands/data/itemAt.json`：`items` array + `index` integer（≥0）；
  `output_schema.item` 用 setVar 同款多类型（`string/number/integer/boolean/object/array/null`）保类型。
- worker handler：`index < 0` 或 `>= len(items)` ⇒ `INVALID_INPUT`（fail-closed，不静默取首个，
  对齐 ElementValue 越界口径）；空列表同样报错。
- 用例表 `tests/commands/cases/data.json` 补变体：首项/中间项/末项/越界/空列表/负索引/元素对象保类型。
- 端到端契约：搭 `forRange` + `getElements` + `itemAt` + `click` 的工作流，
  用替身执行器验证「两轮各取一项、每轮 element 拿到正确 index」；`getElements` 每轮重取。
- 编辑器：`data.itemAt` 入参数组字段带 `x-editor: value`（data.limit 的先例），中文标签进 i18n。
- 负向验证：① 去掉 `index >= len` 判据 → 越界测试由红转绿才算打中；② 把输出写死成 string 类型
  → 元素对象透传测试红；逐字节还原 + md5。

## 2. S7.2 元素操作扩面

- `hover` / `setValue` / `setAttribute` 三个 manifest 加 `element` 参数（object，同 click/getText），
  required 保持 selector 不动；执行器复用 `_expand_element_inputs` + `_matchIndex`。
- 读值/链接/源码/属性：给 `getText` 加 `mode`（text/value/url/html/attribute）+ 可选 `attributeName`，
  manifest 中文标签 + 枚举标签；执行器按 mode 从扩展 payload 取对应字段（缺字段报明确错，不静默空串）。
  扩展侧若需新 domOp 方法则 bump EXT_BUILD 三份同步。
- 命令矩阵补 element 变体；i18n 中文；负向：某命令 element 展开没接上 → 矩阵红。

## 3. S7.3 关联父元素 scope

- `getElements` 加 `parentSelector`（可选，元素对象或 selector）：命中父元素后只在其子树内取组。
- 执行器把 scope 传给扩展 queryAll（复用 M52 关联父元素的已有通道；无则另开最小 domOp 参数）。
- 契约 + 矩阵变体 + 负向：传了 parentSelector 却没缩小范围就红。

## 4. S7.4 循环起止索引

- `ForEachElementNode` 加 `start_index: Any = 0` / `end_index: Any = -1`（-1 末项，含 end；Any 支持整格引用，同 ForRange 的 start/end）。
- 运行期切片在 items 展开之后、`loop.index` 注入之前；越界按影刀口径（起点>长度 ⇒ 零轮，
  end 超过长度 ⇒ 截到末项）。
- 编译器可见性 / 编辑器面板 / 卡片摘要 / 改名覆盖 / i18n（若有文案）同步。
- 负向：去掉含 end 的 `+1` ⇒ 末项漏一轮就红；逐字节还原。

## 5. 全局验收

- 每片 `uv run python .harness/scripts/check_all.py` 末行 `FULL GATE PASSED` + rc=0；
  每片做注入 → 精确红 → 逐字节还原（md5 核对）。
- 真机（手工，另记）：刷新页面场景 forRange + 每轮重取 + itemAt + click 走通；无浏览器会话标
  「待真机确认」，不冒充已验。
- 本轮不做：桌面腿相似元素、AI 优化/辅助定位、懒加载变体、动态元素（属性值绑全局变量）、
  捕获期就地收窄组路径——均为已拍板或另有欠账，见 BACKLOG。

## 6. 进度

- 2026-12-15：任务单落地，四片口径定稿；S7.1 取证完成（`data.itemAt` 方案），开工。
- 2026-12-15 收口：四片全落。
  - S7.1：`data.itemAt`（保类型取项 + 越界 fail-closed），刷新场景端到端契约真跑
    （forRange 每轮 getElements + itemAt + click）；负向两刀（越界判据、输出类型）。
  - S7.2：hover/setValue/setAttribute 吃 element（manifest + 执行器 + 矩阵变体）；
    ★ 复核发现 getText 的 `infoType` 早有 text/html/outerHTML/value/href/attribute 六项
    （M53），本轮不重复造 mode——上一轮盘点那句「六种读取缺四种」是错的，已修正口径。
  - S7.3：getElements.scopeSelector（关联父元素），扩展 domOp 在 css/xpath/shadow 三条
    定位路径都限定 scope；父元素找不到 ⇒ 空集，不退化全文档。EXT_BUILD 0.14→0.15 三方同步。
  - S7.4：ForEachElementNode.start_index/end_index（0 基、含 end、-1 末项、支持引用），
    编译/运行/编辑器表单/改名覆盖全接线。
  - 每片全门禁 `FULL GATE PASSED` + 注入→精确红→逐字节还原（md5）。
  - 真机浏览器刷新场景（forRange + 每轮重取 + itemAt + click）未占机实测，标待真机确认。
