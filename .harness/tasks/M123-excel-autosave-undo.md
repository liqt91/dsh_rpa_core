# M123：信息板 Excel 手感 + 自动保存 + 无限撤销

Status: `done`

> 依据：2026-12-04 会话。用户看了舆情日报工具的 handsontable 后要求「Excel 手感」：
> 单击即编辑、方向键导航、填充柄、文本粘贴；另外要自动保存 + 无限撤销。
>
> **不换 handsontable**：它是「表格控件自己管数据」的架构，跟我们「面板 rows 是唯一真值、
> 表格只做投影」相反；且许可证是 non-commercial-and-evaluation。在 VTable 上自己实现。

## 1. S1：Excel 手感

| 能力 | 配置 | 判据 |
| --- | --- | --- |
| 单击即编辑 | `editCellTrigger: ['click', 'keydown']` | 截断用例里加非截断断言 |
| 方向键导航 | `keyboardOptions.moveFocusCellOnTab / editCellOnEnter / moveFocusCellOnEnter / moveEditCellOnArrowKeys / moveSelectedCellOnArrowKeys` | 同上 |
| 填充柄 | `excelOptions.fillHandle: true` | 同上 |
| 文本粘贴 | `keyboardOptions.pasteValueToCell: true`（附件列的粘贴仍走我们自己的 paste 事件） | 同上 |

## 2. S2：自动保存 + 撤销/重做

**自动保存**：`markDirty` 后 800ms 防抖落盘（`AUTO_SAVE_DELAY`）。busy 时不重复排。
冲突时不覆盖（`BOARD_CONFLICT` 弹提示，用户选刷新或强制覆盖）。

**撤销栈**：`undoStack` / `redoStack`，每条记录是 `{undo, redo}` 函数对。
- `writeCell`：改格子压栈（旧值/新值）。
- `attachFiles`：加附件压栈（加前/加后的数组）。
- `deleteAttachment`：删附件压栈。
- `addRow` / `deleteRowById`：增删行压栈。
- 上限 200 条防内存膨胀；切换板子/刷新时清空。
- **撤销后也是一次修改**：标脏 + 自动保存（撤销到任意一点都会再落盘）。

快捷键：Ctrl+Z 撤销、Ctrl+Y 重做（挂在 document 上，只在信息板激活时响应）。

## 3. 验证

- `check_board_panel.mjs`：40 → **42 条**（+2：撤销回退/重做、自动保存触发）。
- 负向 `negative_m123.py`：**6 条注入**全命中并 md5 还原。
- 真实产物探针：**25/25**（+3：Ctrl+Z、Ctrl+Y、自动保存）。
- `FULL GATE PASSED`，rc=0。

## 4. 已知未做

- 填充柄的「拖右下角批量填充」是 VTable 原生行为，没自定义序列（比如「1,2,3」自动递增）。
- 撤销栈不持久化（刷新页面就没了）——要持久化得写进 board.json 或 localStorage，
  但那样「撤销」会变成「改别人的数据」，语义不对。

## 5. 追加：清除视图 bug + 表头顺序可编辑（2026-12-04）

- **清除视图报 `INVALID_INPUT: view 'all' groupBy references unknown column ''`**：
  `clearView` 把 `groupBy` 写成空串，后端只认 `null` 或已知列名。
  修法：`copyView` / `clearView` / 新建视图默认全部改 `groupBy: null`。
- **表头顺序可编辑**：抽屉里每个业务列加「↑ / ↓」按钮，调 `board.columns` 顺序；
  系统列（来源/添加时间）固定在最后，不参与排序。
- 判据 42→44，FULL GATE PASSED。

## 6. 追加：添加时间本地化 + 易读格式（2026-12-04）

- **时区不对**：后端 `_now_iso()` 用 `datetime.now(UTC)` 写 `+00:00`，中国用户看到凌晨 5 点。
  改成 `datetime.now().astimezone()`（本地时区偏移）。
- **不易读**：ISO 原文（`2026-12-04T05:09:23+00:00`）太长。新增 `cells.date` 画法：
  本地时区「MM-DD HH:mm」，今年省掉年份，跨年补上。
- 判据 44→45，FULL GATE PASSED。

## 7. 追加：日期格式统一 + 抽屉调序不跳（2026-12-04）

- **日期格式统一**：所有 `type: 'date'` 的列（含系统列「添加时间」）都走 `cells.date`。
  系统列之前 `kind: ''` 覆盖了 BOARD_KIND，改成 `kind: 'date'`。
- **抽屉调序不跳**：`saveSchema` 成功后不再 `closeFieldEditor()`，而是重开抽屉并停在
  刚才那个字段上。用 `fieldDrawerKey` 变量记当前字段（不读 DOM 的 `.active`，因为
  重建后旧 DOM 引用失效）。
- 判据 45→46，FULL GATE PASSED。

## 8. 追加：上下箭头按钮加大（2026-12-04）

用户报「上下箭头太小了，按不到」。按钮从 11px 字符 + 2px padding 改成
24×24 的点击面积（`display: inline-flex` 居中），字符从 ↑↓ 换成 ▲▼（实心三角更易认）。
判据不变（46 条），FULL GATE PASSED。
