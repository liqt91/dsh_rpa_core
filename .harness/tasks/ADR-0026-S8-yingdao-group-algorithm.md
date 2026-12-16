# ADR 0026 / S8：相似元素成组算法对齐影刀网页 V2

Status: `done`

> 2026-12-15 维护者要求「按影刀相似元素实现报告，都要做、要对齐影刀」。
> 本任务是 ADR 0026 的续片（不占 `active_plan`），主改 `extension/content.js` 与捕获协议，
> 收口时同步 PROGRESS / feature_list / ADR §N4 / 当日 memory。

## 1. 缺口（对比 `rea-yigndao/影刀相似元素实现报告.md` §3 / §8）

旧实现（`group_selector.py::group_css_from_paths`）只是两条 `selector.path` 的静态最长公共前缀：
不做真实查询、不利用 class/属性、不删冗余节点、不处理 `<a>` 修正、不支持 shadow DOM；
且旧文档把 `makePathMinimal` 写成「命中集恰等于目标集」，与影刀 6.4.14 实际代码不符。

## 2. 落地

1. **扩展侧真实查询成组**：`content.js::groupBuildSimilar`（纯函数区内，轻量 DOM 可测）：
   - 样本校验：同 tag；不同时把 `<a>` 替换为父节点，去重后数量不变且 tag 一致才继续；
   - 公共祖先：祖先链跨 shadow host，公共祖先即样本本身 ⇒ 拒绝；
   - 从叶到根贪心收缩：真实 `selectBySelector`（CSS/XPath/shadow），接受条件为
     命中数严格减少且仍覆盖全部样本（`isValidPath`）；
   - 属性：`class` 逐个累加（过滤状态类/哈希），普通属性 `=值` 失败降级为存在；
     `useText=false` 排除 `innerText/title/href/aria-label`；`src` 走 contains；
   - 冗余节点：非叶、非语义标签（保护 table/form/button/tr/td/ul/li/img/a/textarea/select/input）、
     未挂已选属性，删除后命中引用与顺序完全不变才永久删；删除导致邻接关系变后代连接；
   - shadow：`shadow:` + `::shadow` 分段（同 runtime/verify 前缀协议）；
   - 输出短前缀（与单元素 `cssSelectorFor` 同口径）前用真实查询校验命中集等量且覆盖样本，
     否则退回完整结构前缀；返回 `{css, matchedCount, diagnostics}`。
2. **协议**：`startCapture(group_from=...)` 生成首样本定位（`css` + `fullPath`）→
   `build_hybrid_session(group_sample=...)` → `ExtensionCaptureSession` 的 `capture_arm` 带 `group`
   → background 存储并随 `rpa-capture-arm` 广播 / `rpa-capture-state` 查态下发 → content
   第二样本捕获时调用 `groupBuildSimilar`，成功回传 `elementKind=group`（只留 css）、
   `verifyCount` 与 `metadata.group` 诊断；失败把原因 `groupFailure` 带回，能力层可降级。
   EXT_BUILD 0.15.0 → 0.16.0 三处同步。
3. **能力层**：`_compose_group_capture` 优先接受扩展组结果并复核命中数 ≥2；
   无扩展结果时退回路径静态前缀并标记 `algorithm=static-prefix`。`group_document` 增可选
   `diagnostics`（两参旧形状不变）。
4. **文档**：ADR 0026 §0.1/§1.3/§3/§N4、`group_selector.py` 文档更正过时口径；
   旧版 `Selector.Merge` 为兼容路径，不作为 V2 算法实现。

## 3. 验收

- 新增 `scripts/check_similar_group_algorithm.mjs`（登记进 `check_all.py`）：轻量 DOM 真跑
  8 类用例（列表项/属性回滚/`<a>` 修正/异 tag/深度不同/shadow/删冗余节点/公共祖先即样本）
  + 捕获接线断言；`check_capture_broadcast.mjs` 增 group 下发与撤防清理；
  `test_editor_group_capture.py` 增扩展组结果与 `_group_sample_for` 用例；
  `test_similar_arm.py` 钉 arm 消息形状；`test_group_selector.py` 钉诊断元数据。
- 负向验证：对 `content.js` 贪心覆盖判据、`background.js` group 传递、`api.py` 诊断/组结果
  分支注入 → 精确红 → 逐字节还原（md5 核对）。
- 全量 `uv run python .harness/scripts/check_all.py` 末行 `FULL GATE PASSED` + rc=0。
- 真机浏览器二样本捕获（带新扩展 0.16.0 重载后）未占机实测，标待真机确认。

## 4. 续片 S9：埋点 / 序列化值不进组（2026-12-16）

- 现象：百度结果页相似标题组 css 带
  `h3[card-show-log="{\"temp_type\":\"text\",\"tplname\":\"www_index\"}"]`，首样本页校验好，
  换搜索页匹配不到。根因是 `tryFragment` 采纳属性只看「命中数严格减少且覆盖样本」，
  没有值稳定性这一关——同页两样本上恰好相同的动态值会被当成稳定特征。
- 判据（维护者拍板「不能只针对百度修复」）：统一复用影刀 `isStableValue`（按 `-/_` 切分后
  每段须全字母），普通属性值含数字 / JSON / 符号 / 中文一律 `continue`，不进组（含存在降级）。
  覆盖埋点 / 时间戳 / 会话 id / 序号 / 哈希 / 中文；代价是含数字的合法固定值也不进组（已接受）。
  只收紧成组，不改单元素捕获；`src` 仍走原特化。
- 版本：0.17.3 → 0.17.4（窄判据，作废）→ **0.17.5（通用判据，三方同步）**。
- 验收：`check_similar_group_algorithm.mjs` 用例 11 覆盖 6 形态（各带无属性干扰项令
  「加它能减少命中」成立）+ 用例 10/11g 钉稳定值仍进组；负向删拦截 → 5/5 可命中形态精确红
  （纯数字由 extractAttributes 更早剔除）并 md5 还原。全量 `FULL GATE PASSED`。
- 待真机：重载 0.17.5 后重新捕获相似标题，确认新搜索页命中全部标题（本轮未占机）。

## §P 独立切片：单卡自带 selector + 编译期降糖（2026-12-16）

> 与上面 S8 成组算法不同源，是同一 ADR 下另一处设计取舍回退，记在此便于溯源。

- 背景：维护者指出两段式（getElements → forEachElement(items)）让「循环相似元素」退化成
  「循环每一项」——selector 藏在前置节点，循环卡名不副实。对标影刀 `foreach_element`
  一条指令自带 selector。
- 拍板：用户态回到单卡（`selector` 字面串 / `elementRefs.selector` 二选一、ref-only），
  `compiler/desugar.py` 在 `compile()` 最前面展开成
  `sequence(browser.getElements → forEachElement(items=steps.<gen>.outputs.elements))`；
  编排器 / 运行时零改动，磁盘仍单卡。不暴露 sessionId。
- 实现：模型加 selector/elementRefs、items 降为内部字段；selector 校验放编译期
  （编辑中允许空卡片）；生成 id 确定性 + 全树避冲突 + children 递归（含 if/try）；
  编辑器四处（模板/摘要/字段/保存）+ 改名联动 + main.js 描述改 selector。
- 旧资产：`workflows/baidu-similar-titles/workflow.json` 删除前置 grabTitles，元素引用
  `百度搜索结果标题` 搬到循环卡 elementRefs（保留 q 未提交的手测改动实质）。
- 验收：test_desugar 8 条 + test_for_each_element（selector 单卡 + 替身 executor）
  + test_editor_element_loop 四处；负向注入「降糖跳过」2/2 精确红并 md5 还原；
  全量 `FULL GATE PASSED`。

## §P 修复：循环相似元素选元素引用无法保存（2026-12-16）

- 现场：百度流程第 4 步「循环相似元素」选中元素库资产后点保存无反应、无提示。
- 根因三处：① `saveParams` 只放行 `kind==='action'`，结构卡静默 return；② 结构保存
  链路不带/不接 `element_refs`，引用落不了盘；③ `structuralDetail` 不返回 `node`，
  前端载入不到 `elementRefs`，重开保存会覆盖引用。
- 修法：放行结构节点（仅拦 group）；`saveStructuredParams` 接 `element_refs`，
  `forEachElement` selector 支持字面串或引用二选一（引用态删字面、解除则回字面）；
  `structuralDetail` 补 `node`；字段 valueText 只读字面 selector；失败落 `formError`。
- 验收：`test_editor_element_loop` +4 条、`check_param_form_ui` +1 条；负向 3 刀
  （改回 action-only / 引用态仍拒空 selector / 详情不返 node）精确红并 md5 还原；
  全量 `FULL GATE PASSED`。

## 跨模板标题层归一（2026-12-16）

- 现场：百度结果页取标题，百科/普通卡片（点中 `h3.c-title > a`）与阿拉丁卡片（点中
  `h3... > a > span > span.cos-line-clamp-1`）混合时第二样本报 not-similar。
- 根因：`groupFixSamples` 仅 `<a>→parent`，归一后 `h3` vs `span` 仍不同标签 → 拒绝。
- 修法：标签不同时先找两样本各自的最近 `h1-h6` 标题祖先，同名且非同一标题 ⇒ 以标题元素
  为样本继续真实查询；无同名标题祖先保持原行为（仍拒）。
- 验收：`check_similar_group_algorithm.mjs` 用例 12（跨模板 a vs span → `#content_left h3`，
  命中 2、不收摘要 span）；负向删归一判据 3 条精确红 + md5 还原；全量 `FULL GATE PASSED`；
  扩展版本 0.17.6（content/background/manifest 三方同步）。

## 跨层重叠样本结构对应归一（2026-12-16）

- 现场：重复卡片 `div > div > h1`，首样本点中 h1、次样本鼠标偏移点中包裹它的 div，
  捕获相似元素报「结构差异太大」；同标签跨层 div vs 内层 div 还可能产出宽泛 `#content_left div`。
- 根因：`groupFixSamples` 只做标题层归一与 `<a>→parent`；h1 vs div 都不成立 ⇒ not-similar；
  同标签跨层走后代模式，叶标签无稳定属性约束时会收进内层 wrapper。
- 修法：新增 `groupAlignCounterpart` 结构对应归一——以首样本层级为准，在次样本祖先/后代找
  「相对公共祖先标签链」完全一致的唯一对应元素；同卡片嵌套（公共祖先即样本）不归一；
  多个候选/同深度不同标签不猜；对齐后仍走真实查询收缩与覆盖校验。
- 验收：`check_similar_group_algorithm.mjs` 用例 13（h1 + 外层 div → `#content_left h1.title`，
  命中 2 排除摘要/干扰卡）、14（外层 div + h1 → 两张卡片）、15（同卡片嵌套仍拒）、
  16（同标签跨层含反向）；负向 2 刀精确红 + md5 还原；全量 `FULL GATE PASSED`；
  扩展 0.17.7（content/background/manifest 同步）。

## 重叠误判补查：区域兼容 + 覆盖锚点（2026-12-16）

- 探测范围：同/跨卡片的同标签与异标签跨层、同卡片不同区块、多候选、覆盖锚点、嵌套卡片、同 class 区块。
- 发现误判：① 卡片标题区块与摘要区块（同为 div、class 不同）被误配成组（同卡片钉 nth-of-type(1)、
  跨卡片命中 4 个区块）；② 多候选回退产出 `#content_left div` 命中 6；③ 覆盖锚点 `<a>` 与标题
  h1 误拒。
- 修法：`groupCompatibleRegions`（共享稳定 class 基名 / 标题例外 / 两侧无 class 放行）用于对齐
  候选过滤与最终样本校验；多候选按兼容性收窄；`<a>` 换父后若两样本都在标题区域再走结构对齐。
- 验收：用例 17-19；负向 3 刀（兼容恒真 / 不过滤 / 关锚点归一）精确红 + md5 还原；全量
  `FULL GATE PASSED`；扩展 0.17.8。
- 已知边界：同标签同 class 的不同区块不可区分；非 `<a>` 空覆盖层不自动对齐；嵌套卡片 h1 一并命中。

## 续篇：组选择器改完命中 0 只提醒不拦保存（2026-12-16）

1. `api.py::_recheck_group_selector`：返回提醒文案（0 命中/通道报错），不拦保存；命中 ≥1
   仍回写 `verifyCount`。
2. `commitElement` 成功响应带 `warning`；win32 确认框记 `entry["commitWarning"]`，
   `capturePoll(committed)` 透传 warning（详情 `_EditSession` 的 `state.warning` 同路）；
   详情 `_save` 照常入库并把提醒写进 committed 状态。
3. `main.js`：`showToast` 支持定时收起；Web 确认框保存后与 `pollCapture` committed 各弹
   6s 非阻断提示条。
4. 验收：定向 pytest / `check_element_pick_ui.mjs` 全绿；负向注入 6 处精确红并 md5 还原；
   全量 `FULL GATE PASSED`。
