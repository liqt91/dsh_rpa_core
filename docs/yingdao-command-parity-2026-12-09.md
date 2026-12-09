# 指令全量盘点与影刀对标 v2（2026-12-09，逐参数版）

> v2 与 v1 的差别：影刀侧拿到了**本地全量目录**（ShadowBot 6.3.34 内嵌 blocks.json，
> 426 条指令 / 2188 个输入参数，含中文 label、必填、默认值、控件类型），
> 因此本轮是**逐条参数比对**，不再是抽查。原始差集脚本 `.workbuddy/tmp/compare_params.py`。

## 0. 口径

- 我方：`commands/` 98 份 manifest 现算 + `gui/i18n.js` 中文名。
- 影刀：本地目录 426 条（**仅内置指令，不含市场扩展/自定义指令**）。
- 指令映射由人工按语义认定（`compare_params.py` 的 MAPPING），不做名称猜测；
  参数差集先机器按中文 label 归一匹配，再人工剔除「同一含义、叫法不同」的假差距。

## 1. 总量

| | 我方 | 影刀 |
| --- | --- | --- |
| 指令 | 98（去重后能力点约 80） | 426 |
| 输入参数 | 374 | 2188 |
| 必填参数 | 107 | — |

影刀 426 条里：win32 54（含 SAP 专用 12）、web 48、excel 44、mobile 34、programing 31、
ocr 17、list 15、word 15、workflow 15、dir 13、ftp 12、text 12、dialog 11、web_service 10……
（完整分布见附录 B）。**我方网页/桌面两条腿已接近影刀同域规模，差距主要在其他整个域。**

## 2. 三个结构性差异（比单条缺参数更重要）

### ① 桌面双后端 vs 影刀单指令面
影刀桌面只有**一套** `win32.*` 指令面（54 条），没有 UIA/win32 两套并列。
我方 `desktop.*`（UIA 17）与 `desktop.win32.*`（19）并排，同一能力两个入口。
⇒ 合并方向成立：指令面只留 `desktop.*`，后端降为实现细节（见 §6 与任务单 M128）。

### ② 会话引用 vs 每条指令都能独立定位窗口
影刀的窗口类指令（激活/关闭/移动/缩放/显隐/取信息）每条都带同一组 7 个参数：
`获取窗口方式 / 操作目标 / 窗口句柄 / 窗口标题 / 添加窗口类型 / 窗口类型 / 根据通配符匹配`
——即「不建会话也能直接干活」。我方是「先 attach 拿会话，后续指令只收 sessionId」。
这是**模型差异**，不是漏 7 个参数：我方模型更省重复输入，但「只想对某个窗口做一步操作」时
必须先多插一条 attach。是否要在窗口指令上加「免会话直取」是独立取舍，建议不动现有会话模型。

### ③ 通用参数的覆盖面不齐
影刀几乎每条元素指令都有：执行后延迟(s)、等待元素存在(s)、（部分）运行时不抢占鼠标键盘。
我方 `postDelayMs` 只在部分指令上有（click/input/hover 有，check/select/drag 无），
`timeoutMs` 也有类似参差。**统一通用参数比逐条补业务参数更省，且应该一次做完。**

## 3. 参数级真实差距（人工剔除命名差异后）

| 指令组 | 影刀有、我方没有的参数 |
| --- | --- |
| 点击（web/win） | **目标元素部位（九宫格 sudoku）**、显示鼠标移动轨迹；影刀锚点支持「自定义」档 |
| 输入（web/win） | **输入内容包含快捷键**、**强制加载美式键盘(ENG)**、**焦点超时时间**、驱动输入；锚点/部位/偏移 |
| 悬停 / 拖拽 | 锚点 + 部位 + 偏移（拖拽还分按下/释放两套锚点）、移动速度 |
| 截图（web/win） | 保存文件夹、随机文件名、自定义文件名、存在则覆盖、**保存至剪贴板**；网页另有长截图的最大/单次高度 |
| 批量数据抓取 | **翻页一整套**：下一页按钮、抓取页数、翻页间隔、模拟人工翻页、模拟停顿区间、自动滚到底、保存至数据表格 |
| Cookie 系 | url 指定方式（自动/手动）、secure/session/HttpOnly 筛选与属性、有效期；设置 Cookie 我方是整包 cookies 写入，影刀是单字段逐项 |
| 下拉框 | 匹配模式（模糊/精确）、获取内容（选中项/全部项/索引） |
| 元素查询 | 定位方式（选择器/CSS/XPath 三通道并列）、关联父元素、输出相似元素个数 |
| 获取元素位置 | 相对于（屏幕/窗口/页面）、转为 96 DPI 值 |

命名不同但**语义已覆盖**（不算缺口）：操作目标↔选择器/元素 ID、新网址↔网址、
执行后延迟(s)↔postDelayMs、模拟人工点击↔simulateHuman、按键输入间隔↔keyIntervalMs、
输入验证+验证内容+重试次数↔verifyInput+retryCount、剪切板输入↔mode=clipboard。

## 4. 指令级缺口（影刀有、我方无）

**web 域**（48 条里我方映射 36 条）：自动处理弹框、激活浏览器用户/环境、填写密码框、
获取元素对象（一等元素对象）、**循环相似元素**、获取关联元素、IF 网页包含 / IF 元素可见、
提取网页对话框内容；下载/上传的**系统对话框**在影刀是独立指令，我方合并在 download/upload 内。
（web.get_cookies_v2 属版本重复，不计。）

**win 域**（剔除 SAP 专用 12 条）：锁屏/解锁 3、设置/获取输入法 2、开启/结束模拟真人操作 2、
最小化所有窗口、**鼠标键盘坐标级 5 条**（移动/点击/滚轮/键盘输入/取鼠标位置）、
填写密码框、循环相似元素、获取关联元素、**等待窗口 / IF 窗口存在 / IF 窗口包含**、
获取窗口信息（多字段，我方只有取标题）。

**整域缺失**：excel 44、word 15、mobile 34、programing 31（编码/子流程/模块调用）、
list 15、dictionary 6、dir 13、file 9、text 12、dialog 11、web_service 10、system 9、
process 7、clipboard 4、json 2、csv 2、pdf 5、ai 8、chatgpt 6、nlp 4、database 4、
ftp 12、image 4、workqueue 4、resourcesfile 4、xzip 2、base64 2、asset 1。

## 5. P0 / P1 评估（P2 本期不做）

### P0：通用地基（平台包搭什么都要用）

| 要补的 | 影刀参照 | 说明 |
| --- | --- | --- |
| `process.start` / `process.kill` | process 7 条 | 打开程序、运行命令行、结束进程；桌面自动化的入口 |
| `http.request` | web_service 10 条 | 方法/URL/请求头/请求体/超时/结果入变量；通知与 API 集成全靠它 |
| 文本操作集 | text 12 条 | **已落地 6 条**（M131 S1）：分割/聚合/替换/正则提取/去空白/截取；大小写与补齐暂缓 |
| 列表 + 字典操作集 | list 15 + dictionary 6 | **已落地 8 + 6 条**（M131 S2/S3）：创建/追加/按位读写/删除/长度/排序/去重；字典建/设/取/键/值/删 |
| `json.parse` / `json.stringify` + `data.readJson` | json 2 条 | **已落地**（M131 S4）：解析（失败带行列号）/序列化（indent）/读文件，与 writeJson 闭环 |
| 文件/目录操作集 | file 9 + dir 13 | 复制/移动/重命名/遍历文件夹/建目录 |
| 剪贴板读/写 | clipboard 4 条 | 与输入模式、截图入剪贴板联动 |
| Excel 最小闭环 | excel 44 条里的 6 条 | 打开/读区域/写单元格/追加行/另存/关闭；采集结果的主输出格式 |
| 桌面鼠标键盘坐标级 5 条 | win32.move_mouse 等 | 元素抓不到时的兜底通道 |
| **通用参数统一** | 影刀全指令通用 | 执行后延迟、等待元素存在铺满所有元素操作；锚点+部位+偏移作为一组共享参数 |

### 数据处理集落地情况（M131，2026-12-09）

共 **23 条**：`text.*` 6、`list.*` 8、`dict.*` 6、`json.parse` / `json.stringify`、
`data.readJson`。参数级对齐按影刀的同名档位做，差异只有下面三条，都是**刻意的**：

| 影刀 | 我们 | 为什么 |
| --- | --- | --- |
| 列表/字典指令**原地改**传入的对象 | 函数式：返回新列表/新字典 + `varName` 写回 | 原地改会让回放与分支看到「半改状态」，同一变量在两个分支各改一次就没法复现 |
| 文本分割默认「过滤空白项」勾选 | `removeEmpty` 默认**不**过滤 | 空项是真实存在的第 N 项；静默丢会让「按序号取第 4 项」整体错位 |
| `json.to_text` 等没有说明字面量口径 | 明确写「数字/对象请引用变量或切 Py」 | 任意类型参数的**字面量按文本写入**是既有值模型的口径（`data.setVar.value` 同源）；不写清楚就是安静的类型漂移 |

尚未落地（按维护者「P2 先不做 / 先跑顺再补」）：`text.pad_text`、`change_case`、
`text_to_number`、`number_to_text`、`get_text_length`、`append_text_in_newline`、
`list.shuffle`、`reverse`、`extend`、`get_duplicate`、`remove_list`、`get_index`、
`list.clear`、`list.append_or_insert` 的「指定位置」档（我们拆成 `append` + 无插入档）。

### P1：体验与覆盖

- 切换标签页指令化、iframe 切换、**循环相似元素（web/win）**、获取关联元素（锚点/父子）。
- 窗口：等待窗口、IF 窗口存在/包含、获取窗口信息（多字段）。
- 流程控制：退出流程、**子流程调用**。
- 填写密码框（与资产/凭证联动）、下载/上传的对话框参数组、批量抓取的翻页套件。
- 系统通知、全屏截屏、下拉框匹配模式。

### P2（本期明确不做）
mobile、word、pdf、ftp、database、workqueue、ai/chatgpt/nlp、SAP 专用、锁屏/输入法、
OCR 扩展（表格/卡证/票据）、resourcesfile/xzip/base64、自定义指令市场。

## 6. desktop 双后端合并

方向已由维护者拍板（2026-12-09）：**指令面只留 `desktop.*`，后端降为实现细节**。
**已闭环（2026-12-09，M128 S1~S4）**：统一面 19 条、旧 `desktop.win32.*` 已整份硬切，
执行器注册名为 `desktop.uia` / `desktop.win32`，由 `desktop.auto` 分派；细节见
`docs/desktop_backends.md`。切片与验收见 `.harness/tasks/M128-desktop-backend-merge.md`。要点：

- S1：补 `desktop.hotkey` / `desktop.menuSelect`（win32 独有能力提到统一面）；
- S2：分派层按后端能力选择（UIA 优先，能力缺失才回退 win32，留证据；执行失败不回退）；
- S3：删除 `commands/desktop_win32/` 19 份 manifest，门禁与 i18n 同步；
  开发期硬切不迁移旧流程，旧文件里的 `desktop.win32.*` 给明确错误。
- 与 §3 的通用参数补齐**一起做更省**：同一批 manifest 只改一遍。

## 7. 机检与未核说明

- `check_param_consumption.py`：98 checked / 0 豁免 / 0 跳过（无「声明不读」的假参数）。
- 新发现并已修：`board.update`、`browser.pressKey` 在 `RPA_I18N.commands` 缺中文名；
  已补，并给指令名加了同步判据（原门禁只守字段标签）。
- 本报告的差异结论基于影刀 **6.3.34 本地内置目录**；市场扩展与自定义指令不在其内。
  参数语义以中文 label + tips 判定，个别近义参数若判错，以官方文档复核为准。

## 附录 A：我方 98 条指令全量参数签名

（`commands/` 现算；`*` = 必填，`{a/b}` = 枚举。）

### browser（38 条）

| 指令 | 中文名 | 参数（* = 必填，{} = 枚举） |
| --- | --- | --- |
| `browser.attach` | 获取已打开的网页 | sessionId、pattern、matchBy{url/title/active}、useRegex |
| `browser.check` | 设置复选框 | sessionId*、selector*、operation{check/uncheck/toggle}、timeoutMs |
| `browser.click` | 点击元素 | sessionId、selector*、timeoutMs、clickType{single/double}、button{left/right/middle}、modifiers、simulateHuman、clickPosition{center/random}、injection{dom/cdp}、hoverMode{before/none}、pressDelayMs、detachAfter、postDelayMs、offsetX、offsetY |
| `browser.close` | 关闭网页 | sessionId |
| `browser.closeBrowser` | 终止浏览器 | browserType{msedge/chrome}、force、timeoutMs |
| `browser.closeTabs` | 关闭标签页 | sessionId、tabIds、all、ignoreBeforeUnload、timeoutMs |
| `browser.cookieGet` | 读取 Cookie | sessionId*、name* |
| `browser.cookieGetAll` | 获取 Cookie 列表 | sessionId*、name、domain、path |
| `browser.cookieRemove` | 删除 Cookie | sessionId*、name |
| `browser.cookieSet` | 设置 Cookie | sessionId*、cookies* |
| `browser.dataScraping` | 批量数据抓取 | sessionId、selector*、rowSelector、colSelectors、maxRows、timeoutMs |
| `browser.download` | 下载文件 | sessionId、url、selector、saveDir*、filename、overwrite、timeoutMs |
| `browser.drag` | 拖拽元素 | sessionId、selector*、targetSelector、offsetX、offsetY、timeoutMs |
| `browser.executeScript` | 执行JS脚本 | sessionId、selector、script*、args、executionWorld{MAIN/ISOLATED}、timeoutMs |
| `browser.getDetails` | 获取网页信息 | sessionId、infoType{url/title/html/text}、timeoutMs |
| `browser.getPosition` | 获取元素位置 | sessionId、selector*、timeoutMs |
| `browser.getResponses` | 获取监听结果 | sessionId、url、useWildcard、resourceType{All/XHR/Fetch/Script/Stylesheet/Image/Media/Font/Document/WebSocket/Other}、clearAfterRead、timeoutMs |
| `browser.getScrollPosition` | 获取滚动条位置 | sessionId、selector、direction{vertical/horizontal}、position{current/bottom}、timeoutMs |
| `browser.getSelectOptions` | 获取下拉框选项 | sessionId、selector*、timeoutMs |
| `browser.getText` | 读取元素文本 | sessionId、selector*、infoType{text/html/outerHTML/value/href/attribute}、attributeName、completeUrlPrefix、timeoutMs |
| `browser.handleDialog` | 处理对话框 | sessionId、action{accept/dismiss}、promptText、timeoutMs |
| `browser.hover` | 鼠标悬停 | sessionId、selector*、timeoutMs、injection{dom/cdp}、postDelayMs |
| `browser.input` | 输入文本 | sessionId、selector*、text*、timeoutMs、mode{fill/type/clipboard}、append、pressEnter、keyIntervalMs、clickBeforeInput、verifyInput、retryCount、postDelayMs |
| `browser.listPages` | 获取网页列表 | sessionId |
| `browser.navigate` | 打开网页 | browserType*{msedge/chrome}、action{goto/back/forward/reload}、url、timeoutMs、onTimeout{error/stop}、commandLineArgs |
| `browser.pressKey` | browser.pressKey | sessionId、keys*、selector |
| `browser.queryAll` | 抓取列表文本 | sessionId、selector*、attributeName |
| `browser.screenshot` | 网页截图 | sessionId、area{viewport/element/fullPage}、selector、savePath*、timeoutMs |
| `browser.scroll` | 滚动网页 | sessionId*、position*{top/bottom/point/page}、selector、x、y、smooth、timeoutMs |
| `browser.select` | 设置下拉框 | sessionId、selector*、value*、selectBy{value/label/index}、timeoutMs |
| `browser.setAttribute` | 设置元素属性 | sessionId、selector*、name*、value*、timeoutMs |
| `browser.setValue` | 设置元素值 | sessionId、selector*、setWay{value/innerText/innerHTML}、value*、timeoutMs |
| `browser.startMonitorNetwork` | 开始监听网络请求 | sessionId、url、useWildcard、resourceType{All/XHR/Fetch/Script/Stylesheet/Image/Media/Font/Document/WebSocket/Other}、maxEntries |
| `browser.stopLoading` | 停止网页加载 | sessionId、timeoutMs |
| `browser.stopMonitorNetwork` | 停止监听网络请求 | sessionId |
| `browser.upload` | 上传文件 | sessionId、selector*、files*、timeoutMs |
| `browser.waitFor` | 等待元素出现 | sessionId、selector*、state{visible/hidden/detached/attached}、timeoutMs |
| `browser.waitLoad` | 等待页面加载 | sessionId*、timeoutMs |

### desktop（18 条）

| 指令 | 中文名 | 参数（* = 必填，{} = 枚举） |
| --- | --- | --- |
| `desktop.activateWindow` | 激活窗口（UIA） | sessionId |
| `desktop.attachWindow` | 附着窗口（UIA） | title、className、classNameRe、processId、matchMode{exact/contains/regex}、timeoutMs、operationTimeoutMs |
| `desktop.click` | 点击控件（UIA） | sessionId、elementId*、timeoutMs、clickType{single/double}、button{left/right}、modifiers、simulateHuman、clickPosition{center/random}、postDelayMs |
| `desktop.closeSession` | 关闭会话（UIA） | sessionId、forceKill |
| `desktop.drag` | 拖拽元素（UIA） | sessionId、elementId*、targetX*、targetY* |
| `desktop.findElement` | 查找控件（UIA） | sessionId、locator*、timeoutMs |
| `desktop.getSelectedText` | 获取选中文本（UIA） | sessionId、elementId* |
| `desktop.getText` | 读取控件文本（UIA） | sessionId、elementId*、timeoutMs |
| `desktop.getWindowList` | 获取窗口列表（UIA） | titlePattern、matchMode{exact/contains/regex} |
| `desktop.getWindowTitle` | 获取窗口信息（UIA） | sessionId |
| `desktop.input` | 控件输入（UIA） | sessionId、elementId*、text*、timeoutMs、mode{simulateHuman/clipboard/automation}、append、keyIntervalMs、clickBeforeInput、postDelayMs |
| `desktop.moveWindow` | 移动窗口（UIA） | sessionId、x*、y* |
| `desktop.resizeWindow` | 调整窗口大小（UIA） | sessionId、width*、height* |
| `desktop.screenshot` | 元素截图（UIA） | sessionId、elementId*、savePath* |
| `desktop.select` | 设置下拉框（UIA） | sessionId、elementId*、value*、selectBy{value/label/index} |
| `desktop.setWindowState` | 设置窗口状态（UIA） | sessionId、state{maximized/minimized/normal} |
| `desktop.setWindowVisible` | 设置窗口显隐（UIA） | sessionId、visible |
| `desktop.imageLocate` | 图像定位控件（显式） | windowHandle*、imageTemplate、imageKeyword、templateSize、minConfidence |

### desktop_win32（19 条）

| 指令 | 中文名 | 参数（* = 必填，{} = 枚举） |
| --- | --- | --- |
| `desktop.win32.activateWindow` | 激活窗口（Win32） | sessionId |
| `desktop.win32.attachWindow` | 附着窗口（Win32） | title、className、classNameRe、handle、processId、matchMode{exact/contains/regex}、timeoutMs、operationTimeoutMs |
| `desktop.win32.click` | 点击控件（Win32） | sessionId、elementId*、timeoutMs、clickType{single/double}、button{left/right}、modifiers、simulateHuman、clickPosition{center/random}、postDelayMs |
| `desktop.win32.closeSession` | 关闭会话（Win32） | sessionId、forceKill |
| `desktop.win32.drag` | 拖拽元素（Win32） | sessionId、elementId*、targetX*、targetY* |
| `desktop.win32.findElement` | 查找控件（Win32） | sessionId、locator*、timeoutMs |
| `desktop.win32.getSelectedText` | 获取选中文本（Win32） | sessionId、elementId* |
| `desktop.win32.getText` | 读取控件文本（Win32） | sessionId、elementId*、timeoutMs |
| `desktop.win32.getWindowList` | 获取窗口列表（Win32） | titlePattern、matchMode{exact/contains/regex} |
| `desktop.win32.getWindowTitle` | 获取窗口信息（Win32） | sessionId |
| `desktop.win32.hotkey` | 组合按键（Win32） | sessionId、keys* |
| `desktop.win32.input` | 控件输入（Win32） | sessionId、elementId*、text*、timeoutMs、mode{simulateHuman/clipboard/automation}、append、keyIntervalMs、clickBeforeInput、postDelayMs |
| `desktop.win32.menuSelect` | 菜单选择（Win32） | sessionId、menuPath* |
| `desktop.win32.moveWindow` | 移动窗口（Win32） | sessionId、x*、y* |
| `desktop.win32.resizeWindow` | 调整窗口大小（Win32） | sessionId、width*、height* |
| `desktop.win32.screenshot` | 元素截图（Win32） | sessionId、elementId*、savePath* |
| `desktop.win32.select` | 设置下拉框（Win32） | sessionId、elementId*、value*、selectBy{value/label/index} |
| `desktop.win32.setWindowState` | 设置窗口状态（Win32） | sessionId、state{maximized/minimized/normal} |
| `desktop.win32.setWindowVisible` | 设置窗口显隐（Win32） | sessionId、visible |

### data（17 条）

| 指令 | 中文名 | 参数（* = 必填，{} = 枚举） |
| --- | --- | --- |
| `data.appendText` | 追加写入文本 | workspace*、path*、text、lines |
| `data.datetimeNow` | 获取当前时间 | format |
| `data.deletePath` | 删除路径/文件 | workspace*、path*、recursive |
| `data.fileExists` | 判断文件是否存在 | workspace*、path* |
| `data.format` | 格式化文本 | template*、values* |
| `data.limit` | 截取前 N 条 | items*、count* |
| `data.log` | 打印日志 | message*、level{info/warn/error} |
| `data.readText` | 读取文本文件 | workspace*、path* |
| `data.setVar` | 设置变量 | varName*、varType{string/number/boolean/object/array}、value* |
| `data.table.appendRow` | 追加表格行 | flowDir、table、row* |
| `data.table.clear` | 清空数据表格 | flowDir、table |
| `data.table.deleteRow` | 删除表格行 | flowDir、table、row* |
| `data.table.exportCsv` | 导出表格 CSV | flowDir、table、path |
| `data.table.getCell` | 读取表格单元 | flowDir、table、row*、column*、varName* |
| `data.table.setCell` | 写入表格单元 | flowDir、table、row*、column*、value* |
| `data.writeJson` | 写入 JSON 文件 | workspace*、path*、data* |
| `data.writeText` | 写入文本文件 | workspace*、path*、text、lines |

### board（2 条）

| 指令 | 中文名 | 参数（* = 必填，{} = 枚举） |
| --- | --- | --- |
| `board.append` | 写入展示板 | workspaceDir、flowDir、board*、row* |
| `board.update` | board.update | workspaceDir、flowDir、board*、rowId*、cells* |

### ocr（3 条）

| 指令 | 中文名 | 参数（* = 必填，{} = 枚举） |
| --- | --- | --- |
| `ocr.detect` | 识别验证码目标位置 | imagePath、imageBase64 |
| `ocr.recognize` | 识别验证码 | imagePath、imageBase64、withProbability、charsetRange、modelPath |
| `ocr.slideMatch` | 识别滑块缺口位置 | templateImagePath、templateImageBase64、backgroundImagePath、backgroundImageBase64、simpleTarget、minConfidence |

### workflow（1 条）

| 指令 | 中文名 | 参数（* = 必填，{} = 枚举） |
| --- | --- | --- |
| `workflow.sleep` | 延时等待 | seconds* |

## 附录 B：影刀 426 条指令的模块分布（ShadowBot 6.3.34 本地目录）

| 模块 | 条数 | 模块 | 条数 |
| --- | --- | --- | --- |
| win32 | 54 | web | 48 |
| excel | 44 | mobile | 34 |
| programing | 31 | ocr | 17 |
| list | 15 | word | 15 |
| workflow | 15 | dir | 13 |
| ftp | 12 | text | 12 |
| dialog | 11 | web_service | 10 |
| file | 9 | system | 9 |
| ai | 8 | datetime | 8 |
| process | 7 | chatgpt | 6 |
| dictionary | 6 | pdf | 5 |
| clipboard | 4 | database | 4 |
| image | 4 | nlp | 4 |
| resourcesfile | 4 | workqueue | 4 |
| base64 | 2 | csv | 2 |
| email | 2 | json | 2 |
| xzip | 2 | asset | 1 |
| dynamic | 1 | programming | 1 |

