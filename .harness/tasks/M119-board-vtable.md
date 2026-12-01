# M119：信息板渲染层换 VTable（canvas）

Status: `done`

> 依据：2026-12-01 会话。维护者在独立 demo 页上比对 VTable 与 Tabulator 的手感后拍板
> 「换成 vtable」。本文件记录决策口径、换库踩到的坑，以及判据/负向验证的范围。

## 1. 决策：换的是渲染层，不是再引一套系统

对标过 Grist / Baserow / NocoDB / Teable / Univer / Luckysheet，都要求独立服务或框架，
与 `boards/<id>.json` + RPC 契约冲突。smart_table 那套是 Vue3 + Element Plus + Flask + SQL，
搬进来等于重写整个后台。

真正值得拿的是它画表格的那一层：`@visactor/vtable`（canvas 渲染，MIT，纯 JS 库，
不依赖 Vue/后端）。所以这次只替换渲染层，`panel.js` 的数据真值、视图模型、RPC 全不动。

**代价**：`console` 产物 477KB → 2.05MB（gzip 516KB）。可接受的理由是 canvas 渲染、
冻结列、分组、十万行滚动这些不再自己写；不可接受的场景（首屏预算）目前不存在——
后台页是懒加载的，只有点进信息板才建表。

## 2. 结构变化：数据真值从控件搬到面板

Tabulator 时代数据活在控件里，筛选/排序/分组都让控件算。换 VTable 后：

- **真值 = 面板里的 `rows` 数组**，表格只是它的投影（`projectRows()`）；
- 筛选/排序状态进 `view`，切视图绝不碰 `rows`（判据里有一条专门盯这个）；
- 分组是**构造参数**，换分组必须重建表格实例（`renderedGroupBy` 记着这张表按什么建的）；
- 隐藏列只能重建（没有 `hideColumn`），所以显隐开关做进字段抽屉，点一次重建一次。

## 3. 换库实测到的四个坑（都会伪装成「看起来正常」）

1. **行索引把表头算进去**：`row=0` 是表头，数据行从 `columnHeaderLevelCount` 起；
   `getCellRect` 返回带滚动偏移的坐标，视口内坐标要用
   `getCellRangeRelativeRect(getCellRange(c, r))`。算错一行 = 点在表头上、以为点了单元格。
2. **`change_cell_value` 事件参数是旧值**：派发时表格内部已更新
   （`getCellOriginValue` 读到新值），但 `rawValue`/`currentValue` 传的是改之前那个。
   照参数写回 = 每次编辑都写回原值，界面看着成功、存盘什么都没变，且不报错。
3. **自定义编辑器的 `prepareEdit` 必须透明**：它在**单击**（选中）时就建好元素，
   不设 `opacity:0 + pointerEvents:none` 会挡住双击的第二下，`dblclick_cell` 永不触发，
   症状是「单击能选、双击没反应」。
4. **双击判定靠自己数的两次 click**：puppeteer 的 `clickCount:2` 它不认，探针要连发两次
   `mouse.click`；`editCellTrigger` 含 `keydown` 时单击会预建一个 `opacity:0` 的隐藏输入框，
   判「单击不进编辑」要看 opacity，不能看 `activeElement`。

## 4. 判据与验证

- `scripts/check_board_panel.mjs` 重写为 25 条：纯函数层（列声明）/ 结构层（容器与样式）/
  接线层（列表→读板→投影、编辑回写、勾选、新增行、视图、字段、保存冲突、截断只读、
  缺控件降级）/ 产物层（dist 里真有 `getCellOriginRecord`、`rowSeriesNumber`）。
  替身 `FakeTable` **刻意复刻「事件参数是旧值」**，否则判据永远绿。
- 负向验证 `.harness/spike/negative_m119.py`：6 处注入（写回旧值 / 勾选不认 / 新增行失效 /
  截断仍可编辑 / 换分组不重建 / 保存不带 base_revision）逐条红在预期断言上，md5 逐字节还原。
- 真实产物探针 `.harness/spike/ppx/vtable_probe.mjs`（headless Edge + 真 dist）：15/15，
  含双击进编辑、编辑写回、单选弹选项、勾选出批量条、筛选、分组重建、保存内容一致。

## 5. 本轮同时修掉的

- 判据替身的实例账本跨用例累积（`FakeTable.instances` 从不重置），导致 13 条接线用例
  集体红且红的不是实现——**替身自己错了**，先把账本按上下文隔离才看得见真信号。
- `panel.js` / `console.js` / 探针文件被 Python `write_text` 写成 CRLF（1391 行），
  违反全仓 LF 约定，已归一。
- `check_console_shell.mjs` 的沙箱还留着旧的 `Tabulator` 空壳，缺 `ListTable` 等名字 ⇒
  `console.js` 顶层组装 `tableKit` 时 ReferenceError。换库要改的引用串里，这条最容易漏。

## 6. 遗留（不在本里程碑）

看板/日历/甘特视图、行高按行单独设、字段拖拽排序、列冻结手选、CSV 自定义 parser、
图片资产上传 UI。`@visactor/vtable-editors` 只用到 `InputEditor`，其余编辑器未接。

## 7. 第二轮：版式对齐演示页 + 分组回归「显式功能」

维护者看完换库后的实际界面，提了三条：画风不对（像老数据台账）、视图那套 UI 保留、
默认不该分组。落点如下。

- **默认不分组**：视图里残留的 `groupBy` 指向首列，打开就按第一列拆成组头。
  `boards/<id>.json` 的视图值已清空；判据新增「默认不分组：打开板子就是平铺」，
  钉住三件事——下拉停在空串、构造参数里没有 `groupConfig`、控件不点亮。
- **分组是独立功能**：裸 select 看不出用途，改成 `.boardsGroupField` 复合控件
  （图标 + 下拉），生效时整块点亮。结构层与 DOM 层各一条判据，负向验证证明
  「退回裸控件」会红。
- **画风对齐**：两处实证原因是列少时表格只画内容宽度（右侧留大片空白）＋
  溯源列 `_source`/`_at` 占掉一半宽度。前者开 `autoFillWidth`；后者从表格列里移除，
  信息不丢——记录卡底部本来就有「来源 · 写入时间」。版式整体改成演示页那套：
  顶栏面包屑、视图 tab 带下划线、动作按钮靠右、批量条独立一行、底部状态栏
  （行数 · 选中数 · 操作提示），删掉空着也占位的 `consoleFootBar`。
- **判据/负向**：`check_board_panel` 26 条（新增默认不分组、状态栏口径、分组控件结构、
  autoFillWidth 四条）；负向 `.harness/spike/negative_m119b.py` 5 处注入全部命中
  （塞回溯源列 / 默认按首列分组 / 关掉铺满 / 分组退回裸控件 / 状态栏不跟数据走），
  md5 逐字节还原。真实产物探针 17/17。
- 判据替身又踩一次「没复刻真实行为」：假 DOM 的 `classList` 缺 `toggle`，
  面板一点亮分组态就 TypeError。已补，与「事件参数是旧值」是同一类坑。
