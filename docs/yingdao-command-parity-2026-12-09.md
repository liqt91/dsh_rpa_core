# 指令全量盘点与影刀对标（2026-12-09）

## 0. 口径与来源分档

- **我方**：`commands/` 下 98 份 manifest **现算**（不是抄文档），参数签名见附录；
  中文名取自 `src/rpa_core/gui/i18n.js`。
- **影刀侧**：① 既有基线 `docs/command-optimization-plan.md`（2026-09，网页 44 + 桌面 28 = 72 条）；
  ② 2026-12-09 外部核查的指令域分类（网页/桌面/鼠标键盘/Excel·文件·PDF/数据处理/操作系统/
  AI/消息通知/网络/工程化）。
- **纪律**：参数级结论只在「有影刀参照」的指令上下；没有参照的一律进 §5 未核清单，不猜。
  影刀侧具体参数名若与现网版本有出入，以官方文档复核为准（本轮未逐条开官方文档）。

## 1. 总量与结构

| 域 | 条数 | 说明 |
| --- | --- | --- |
| browser | 38 | 网页自动化主体 |
| desktop（UIA） | 17 | 与 win32 同能力、另一后端 |
| desktop.win32 | 19 | 同上；`hotkey` / `menuSelect` 为 win32 独有 |
| desktop.imageLocate | 1 | 图像定位 |
| data | 17 | 变量 / 文件文本 / 内存表 |
| board | 2 | 信息板 |
| ocr | 3 | 文字识别 / 滑块 |
| workflow | 1 | 延时等待 |

合计 **98 条指令、374 个参数、107 个必填参数**。
去重口径：desktop 双后端是同能力的两套实现，**能力点约 80 个**，不是 98 种能力。
流程控制（如果/循环/异常/跳出）是 workflow AST，**不在这 98 条内**，也不在本文参数对标范围。

## 2. 域级对标

| 影刀域 | 我方覆盖 | 主要缺口 |
| --- | --- | --- |
| 网页自动化 | 38 条，基线新增 14 条（悬停/拖拽/下拉/截图/JS/Cookie/监听/上传下载/对话框）全落地 | 切换标签页未指令化（只有 `WebPage.activate()` 方法）、**iframe 切换无**、「相似元素成组 + 循环相似元素」闭环无、智能录制 / 数据抓取向导无 |
| 桌面软件自动化 | UIA + win32 双后端，基线新增 13 条（窗口管理/数据提取/拖拽/下拉等）全落地 | **打开应用程序 / 运行命令行无**（`process.start` 只是能力位，没有指令）、桌面悬停无、全屏截屏无独立指令 |
| 鼠标键盘 | 仅 `desktop.win32.hotkey` 一条 | 鼠标移动 / 滚轮 / 键盘组合键的跨后端指令集基本空白 |
| Excel / 文件 / PDF | `data.table.*` 是**内存表 + CSV 导出**，不是 xlsx；文本文件读写有 | **真 Excel 读写（启动/区域/保存 xlsx）无**、文件复制/移动/重命名/遍历文件夹/建目录无、PDF 无 |
| 数据处理 | 设置变量、格式化文本、截取前 N 条、打印日志、内存表 | **字符串操作集（分割/替换/截取/正则）无、列表/字典操作集无、JSON 只有写没有读/解析** |
| 操作系统 | 延时等待、获取当前时间 | 剪贴板读写、系统通知、进程管理均无 |
| AI / OCR | 文字识别、滑块匹配、图像检测 3 条 | 大模型调用、表格/卡证/票据识别、等待图像/等待文本无 |
| 消息通知 / 网络 | 无 | **HTTP 请求无**、邮件 / 钉钉 / 飞书 / 企微通知均无 |
| 工程化 | 定时任务（console）、Py 表达式字段 | 子流程调用无、编码模式只有字段级 Py、自定义指令市场无 |

## 3. 参数级对标（有影刀参照的部分）

| 指令 | 影刀参照参数 | 我方现状 |
| --- | --- | --- |
| browser.click（15 参） | 点击方式 / 鼠标按钮 / 辅助按键 / 点击位置 / 模拟人工 / 执行后延迟 | **已对齐且实装**（M29）：clickType、button、modifiers、clickPosition、simulateHuman、postDelayMs；另有 injection(dom/cdp)、hoverMode、offsetX/Y 等超出影刀的项 |
| desktop.click / win32.click（各 9 参） | 点击方式 / 鼠标按钮 | 已对齐（M30，两后端共用 `plan_click_for_element`） |
| browser.input（12 参） | 输入模式 / 追加输入 / 输入后回车 / 清空原有内容 | 已对齐：mode、append、pressEnter、verifyInput 等；**枚举值已演化成 fill/type/clipboard**，旧对标文档里的 setValue/simulateHuman 是历史口径 |
| desktop.input（9 参） | 输入模式 / 追加输入 | 已对齐：mode、append；**「输入后按 Enter」无独立参数**（待确认是否要补） |
| desktop.attachWindow / win32（7/8 参） | 匹配方式 | 已对齐：matchMode(exact/contains/regex)；并统一了「matchMode 只作用于 title、className 恒等值」的两后端口径 |
| browser.close | 终止浏览器进程 / 忽略确认离开 | **定案不做**（M29）：扩展单通道下 close=本地解绑，两个参数已从 manifest 删除，避免假开关；真缺口是「关闭标签页 / 终止我们拉起的浏览器进程」 |
| 通用 | 等待元素存在(s) / 执行后延迟 / 错误处理方式 | 超时保留毫秒（与系统 API 一致）；`postDelayMs` 的**统一化仍欠**；错误处理走节点级 errorPolicy，不逐指令加参数 |

## 4. 机检结论（本轮实跑）

- **纸面对齐**：`check_param_consumption.py` → **98 checked / 0 豁免 / 0 跳过**。
  即静态层面目前**没有「manifest 声明了但执行器不读」的假参数**（M29 那类事故的死法被闸门看着）。
  注意它只证「读没读」，不证「读了对不对」——行为正确性仍靠契约/真机。
- **i18n 漂移（新发现）**：`board.update`、`browser.pressKey` 在 `RPA_I18N.commands` 里**没有中文名**，
  面板/卡片上会回退成英文 id。现有 i18n 门禁只守**字段标签**、不守指令名清单，所以没拦住。
  修法：补两条中文名 + 给指令名也加一条同步判据。

## 5. 未逐项核的清单（诚实标注）

除 §3 列出的 8 组外，其余约 80 条指令本轮只核了「我方参数签名」（附录），
**没有逐条拿到影刀同名的最新参数表**。下一轮若要补，优先核：
`browser.dataScraping`（批量抓取的列/行选择器口径）、`browser.upload/download`（系统对话框处理参数）、
`browser.getResponses`（监听过滤项）、`ocr.recognize`（识别类型枚举）。

## 6. 缺口优先级建议

- **P0（高频地基，缺了流程就写不出来）**：打开程序 / 运行命令行（process 域）、HTTP 请求、
  字符串操作集、列表/字典操作集、JSON 读取解析、文件复制/移动/重命名/遍历、剪贴板读写。
- **P1（体验与覆盖）**：真 Excel 读写（xlsx）、切换标签页与 iframe 指令化、
  循环相似元素闭环、桌面悬停、desktop.input 的「输入后回车」。
- **P2（生态与增值）**：邮件 / IM 通知、PDF、AI 大模型、子流程调用、智能录制。

> 与 ADR 0025 的方向关系：平台包（小红书/抖音/微博）会消耗这些通用指令，
> P0 缺口越早补，平台包越好搭；但补指令不改变「壳先打磨好」的顺序。

## 附录：98 条指令全量参数签名

（由 `commands/` 现算生成；`*` = 必填，`{a/b}` = 枚举取值。）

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

