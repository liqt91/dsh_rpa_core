# ADR 0026 / S6：相似元素捕获入口（对标影刀，网页腿）

Status: `done`

> 2026-12-14 维护者拍板：① 入口放**捕获后编辑框里的按钮**（不是浮窗、不是元素库面板）；
> ② 组资产只留**一条组 selector**（影刀 `makePathMinimal` 口径），不存两个样本的 path；
> ③ S6.3 元素库组徽标照做，仍按影刀信息架构，但**不新增捕获按钮**。
>
> 本任务是 ADR 0026 S1–S5 的续片（值模型 / getElements / 循环节点 / element 参数 / 编辑器均已落地），
> 是旁支推进，**不占 `active_plan`**。收口时同步 PROGRESS.md / feature_list.json / BACKLOG.md / 当日 memory。

## 1. 影刀对齐口径（取证，不是印象）

来源：`docs/yingdao-gap-catchup.md` §2-4 / §7.1、`.harness/adr/0026-similar-element-groups.md` §0.1。

| 项 | 影刀 | 我方 S6 口径 |
|---|---|---|
| 入口 | 捕获 1 个 → 点「捕获相似元素」→ 选第 2 个 → 界面闪烁 | **确认框**加按钮；Windows 实际走 win32 `ElementEditDialog`（`capturePoll` 的 `editing` 态），非 Windows 才走 `#elemDialog` 兜底 —— 两条都要接，主次不能反 |
| 组资产 | 一条 selector，定位方式「默认/CSS/XPath」；`makePathMinimal` 求命中集最小路径 | 一条 css（`group_css_from_paths` 产出），**不存 N 个样本、不存单样本 path**；`elementKind=group` + 实测 `verifyCount` |
| 编辑 | 组是整体，不做逐层勾选 | 组资产只走编辑框的**简单面**（css 文本 + 名字）；层级勾选对组隐藏——勾选会用样本 path 重组，静默把组降级回单点 |
| 元素库 | 分组 + 元素同树；相似组与单元素并列展示，可区分 | 资产行加**组徽标 + 命中数**；面板仍只有「捕获元素」一个按钮（该形态是刻意设计，判据保留） |

## 2. 切片

### S6.1 后端：二样本捕获 → 组资产入库

- `rpa.startCapture(path, ..., group_from: str | None)`：指向**同一流程里尚未提交**的首样本会话；
  只接受 `kind=browser`，桌面腿在组模式直接挡下（明确错误码，不静默退化）。
- 第二样本到达时：`group_css_from_paths(path_a, path_b)` → css；不同 tag / 根不同 ⇒ `GROUP_NOT_SIMILAR`。
- 命中数实测：复用 `_verify_element_doc` 的 browser 通道取 `count`；**< 2 ⇒ `GROUP_TOO_SMALL`，不入库**。
  （`success` 口径是「恰好命中 1 个」，组必然 false，只读 `count`。）
- 组装 doc：`selector={css: group_css, candidates: []}`、`elementKind="group"`、`verifyCount=N`、
  `metadata.captureSamples=2`；**去掉样本 path**，编辑框据此只显示简单面。截图沿用首样本。
- `commitElement` / `_do_commit` 不丢组字段；组 css 被手改后保存前必须重新实测，仍 <2 则拒绝。
- 测试：RPC 单元（正常成组 / 不同 tag / 命中 1 / desktop 拒绝 / 手工改 css 后重测）+ 契约；
  负向：① `_same_level` 去掉 nth 比较 → 组 css 只命中 1；② 去掉 `<2` 判据 → 单点被存成组；逐字节还原 + md5。

### S6.2 编辑框：按钮 + 组 path 接线

- **主路径（Windows）**：`capture_kit/edit_dialog.py` 的确认框加「捕获相似元素」按钮，仅 browser
  且未入库时显示；点击保留首样本会话、起 `group_from` 二次捕获。组态框显示「命中 N 个」，
  隐藏层级勾选（勾选会用样本 path 重组，把组静默降级成单点）。
- **兜底路径（非 Windows）**：`editor.html` 的 `#elemDialog` 同形态按钮（文案进 `ELEM_TEXT`），
  `main.js` 接 `group_from`、二次捕获态与失败回填；重建 `dist`（门禁验产物）。
- 扩 `check_editor_element_*` / `check_element_library.mjs` 判据。
- 负向：组态仍显示层级勾选就红；按钮文案泄漏实现名词就红。

### S6.3 元素库：组徽标（不改面板按钮形态）

- `listElements` 已返回 `verifyCount`，补 `elementKind`；资产行对组显示徽标 + 命中数。
- `check_element_library.mjs` 现有的「面板只有一个捕获按钮」判据**保持**（入口在编辑框，不在面板）；
  新增徽标判据与负向：删掉徽标渲染就红。

## 3. 验收口径

- 每片 `uv run python .harness/scripts/check_all.py` 末行 `FULL GATE PASSED` + rc=0；
  新判据做注入 → 精确红 → 逐字节还原（md5 核对）。
- 真机（手工，另记）：抓两个同类标题 → 成组命中数 >1 → 入库 → `getElements` + `forEachElement`
  依次点击全部标题。无浏览器会话时标「待真机确认」，不冒充已验。
- 本轮不做：桌面腿、XPath 组、组级活体批量校验（ADR §3 的既有「不做」清单不动）。

## 4. 进度

- 2026-12-14：任务单落地，三片拍板完成；S6.1 开工。
- 2026-12-14 收口：S6.1/S6.2/S6.3 全落。全门禁 `FULL GATE PASSED`；三片负向验证各
  注入→精确红→逐字节还原。真机浏览器二样本未占机实测（BACKLOG 已登记待验）。
  过程中修掉一处假绿：`check_element_library.mjs` 对 `elementKind` 用整文件 `includes`，
  而 preview 也有同名字段，删掉 listElements 的返回仍全绿；已收敛到 `list_elements` 函数体切片。
