# M120：信息板表头收敛 + 图片列（粘贴 / 缩略图 / 小叉删除）

Status: `done`

> 依据：2026-12-01 会话。用户对着界面逐条提要求，核心一句是「填表的人不该看见存储细节」：
> 新建只填表名、列 key 自动生成不展示、列宽不填数字而是表头拖、选项只在单选/多选出现、
> 「字段」改叫「编辑表头」。另外要给图片列补上真实的粘贴与缩略图。

## 1. 六条要求 → 落点

| 要求 | 落点 | 判据 |
| --- | --- | --- |
| 新建只填表名 | `index.html` 删 `#boardsNewColumns`；`submitNew` 只传 `title`，起点列由后端给 | 结构层「新建表单没有列名输入框」+ 接线「createBoard 不带 columns」 |
| 列 key 自动生成、不展示 | `autoColumnKey(label, taken)`：去空白/标点、中文保留、重名加 `-2`；表单里没有 key 输入 | 纯函数 6 条 + 表头「表单不出 key/列宽」 |
| 类型加「多选」 | `multiselect`（`BOARD_KIND.multiTag`），值存**数组** | 列描述 + `cells.multiTag` + 表头「多选落成数组」 |
| 选项只在单选/多选出现 | `OPTION_TYPES`；抽屉里 `optionsRow.row.hidden` 跟着类型走 | 表头「选项只在单选/多选出现」 |
| 列宽表头拖、不填 | 删列宽输入框；`resize_column_end` → 写回列声明 → `saveBoardSchema` | 接线「拖完就落盘」 |
| 「字段」→「编辑表头」 | 工具条按钮文案 + 抽屉标题「表头字段编辑」+ 列表末项「＋ 表头字段」 | 结构层认按钮文字 |
| 图片粘贴 / 缩略图 / 小叉删除 | `saveBoardAsset` + `readBoardAssets` + `hitImageDelete` + cells 画缩略图与小叉 | 接线 3 条 + 产物层 `createImage`/`✕` |

## 2. 三个设计取舍

**key 从列名派生，而不是随机哈希。** 行数据是 `key → 值` 的对象，key 改一次那列值就没了
（后端也硬拒改名）。派生规则让「用户看到的列名」≈「流程 `board.append` 要写的键名」，
否则自动生成的 `col-a3f9` 会让流程作者无从下手。重名加序号；`_` 开头被剥掉（保留前缀）。

**多选值存数组，不拼逗号串。** 选项名里可能本身带逗号，拼回去就串味。`cells.multiTag`
两种都认（数组 / 逗号串），因为流程 `board.append` 仍可能写串。

**图片存文件，不存 base64。** 剪贴板只给 Blob，落盘走 `boards/assets/<board>/<sha1前16>.<ext>`，
格子里存文件名。一张截图 400KB 起，塞进 `board.json` 就是几十 MB 的 JSON，每次读写都要搬一遍；
文件名由内容哈希派生，同一张图粘两次只落一份。

## 3. canvas 里的交互怎么算命中

图片格的小叉没有 DOM 元素可点（整张表是一个 canvas），所以：

- 小叉画在格子左上角 `(9,9)` 半径 7 的圆里；
- 命中区是左上角 **18×18**，由纯函数 `hitImageDelete(rect, event)` 算，
  `rect` 取 `getCellRangeRelativeRect(getCellRange(col,row))`（`getCellRect` 带滚动偏移，不能直接用）；
- 事件坐标用 `MouseEvent.offsetX/Y`（相对画布，和上面的 rect 同源）。

两侧必须一起改：改 `cells.js` 的圆心/半径而不动 `hitImageDelete` 的 18，就是
「点了没反应」或「点格子中间把图删了」。负向验证里专门有一条把命中区放大到整格。

## 4. 缩略图为什么先预载成 `<img>`

canvas 里给 URL 要等异步加载，画的时候图还没到，格子就是空的。所以 `open()` 里
`preloadAssets()` 按名批量取 data URL（`readBoardAssets` 一次最多 200 张）并解码成
`HTMLImageElement`，`cells.image` 拿到的是**已解码元素**，同步画得出来。取不到就画占位，
不让一张缩略图把整块板拖成读不出来。

粘贴时先落值 + 标脏，再解码缩略图：解码慢（大图几十毫秒）不该拖着「能不能保存」。

## 5. 验证

- `scripts/check_board_panel.mjs`：26 → **35 条**。新增：`autoColumnKey` / `parseOptions` /
  `hitImageDelete` / `firstImageFile` 四条纯函数；表头三条（只填列名、选项显隐、多选数组）；
  图片三条（批量取图、粘贴写回、小叉误删与二次确认）；列宽一条；
  外加「面板调的每个 `rpa.*` 都在 api.py 里注册过」——RPC 名漂移是静默失败。
- `.harness/spike/negative_m120.py`：**14 条注入**逐条命中并 md5 逐字节还原。
  其中两条抓到了判据本身的松：`/createImage/` 会命中 import 行、
  `/✕/` 会命中注释 —— 都改成认注入点（`cells: createCells({..., createImage})` / `text: '✕'`）。
- `check_console_shell.mjs` 的沙箱补 `createImage`（M119 的 ListTable 坑同型）。
- `tests/contract/test_board_store.py`：+7 条（多选选项、options 只在选项列落盘、
  资产落盘/幂等/坏负载/路径穿越/缺图回 None）。
- 真实产物探针 `vtable_probe.mjs` 加了粘贴与缩略图落像素两条（需手动起静态服务 + Edge）。

## 6. 已知未做

- 图片资产**不随板删除而清理**（删行/删格只清值）。开发期够用；要回收得先有
  「引用计数」或「定期扫孤儿」的明确策略。
- 粘贴只认图片；文本粘贴仍交给浏览器（不接管）。
- 记录卡里图片只读展示，改图统一走「点格子 → 粘贴」，不做第二套上传入口。
