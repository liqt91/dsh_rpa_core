# M124：信息板指令增强（board.append / board.update）

Status: `done`

> 依据：2026-12-04 会话。用户要「指令可以选择用哪个信息板、编辑模式是新增行或修改单元格、
> 新增行展开行映射表、修改填序号+选字段、列被编辑后的处理方案」。

## 1. S1：指令分离（本轮完成）

- **`board.append`**：新增行（现有）。
- **`board.update`**：修改单元格（新增）。只动指定列，其他列原样保留；
  系统列（_source/_at）不许被流程改——它们是「这行哪来的」的证据。

## 2. S2：行映射控件 + 选板下拉（下轮做）

- `board` 字段加下拉选板（`x-enum-source: 'rpa.listBoards'`）。
- `row` / `cells` 字段加自定义控件 `board-row-editor`（逐字段输入 + 图片路径/剪贴板）。
- 这需要扩展 manifest 的 `x-custom-widget` 与表单渲染器。

## 3. 列被编辑后的处理方案

目前系统列只读、业务列随便改。如果用户要「来源列被改了就拒绝」或「改了就记日志」，
需要再加 `onEdit` 策略（本轮未做，登记 BACKLOG）。

## 4. 验证

- 契约 `test_board_store.py`：+5 条（update_cells 只改指定列、未知列拒、系统列拒、
  行不存在拒、冲突不写盘）。
- 指令矩阵 `board.json`：board.update 3 变体（成功改状态、系统列拒、未知列拒）。
- i18n 字段标签补齐。
- `FULL GATE PASSED`，rc=0。

## 5. S2：行映射控件 + 选板下拉（2026-12-04 完成）

- **`board` 字段下拉选板**：`x-enum-source: 'boards'`，表单渲染器调 `rpa.listBoards`
  拿工作区里已有的板，显示「板名（行数）」。
- **行映射控件**：`x-custom-widget: 'board-row-editor'`，从 `rpa.readBoard` 读列，
  逐字段生成输入：
  - 文本/数字/日期：普通输入框
  - 图片/文件：路径输入 + 「选文件」（`rpa.pickFile`）+ 「粘贴」（navigator.clipboard）
  - 单选/多选：下拉/多选
  - 勾选：是/否下拉
- 值写回隐藏 input（`currentValues()` 会收），格式 `{列 key: 值}`。
- 新增 RPC `rpa.pickFile`（tkinter 文件对话框，无对话框环境降级为手填路径）。
- 判据不变（46 条），FULL GATE PASSED。
