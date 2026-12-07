# M125：小红书弹层详情 + 懒加载分批采集

Status: `done`

> **2026-12-04 立项**。维护者明确现有小红书搜索页是懒加载、点击帖子是页面内弹层，
> 不走详情页导航。本里程碑只改 `apps/xhs-workbench` 及它自己的判据，不改通用浏览器
> 匹配语义（浏览器普通指令仍取第一个匹配；不在本轮新增 index/strict/DOM 句柄）。

## S1 流程重写

- `forRange(eachBatch)` 是有界外层批次循环，默认 `maxBatches=5`、`batchSize=20`；
  不用 `while(true)` 首次无限跑。批次内的卡片以规范化 URL 去重，同一链接的查询参数
  签名/追踪参数不影响身份。
- `listPosts` 每批重新扫描**当前 DOM 里所有帖子卡片**，产出 `{href,title,cover}` 的
  数据快照（不是 DOM 句柄），再排除已成功采集的 URL。**身份键 = origin + pathname**，
  去掉 `xsec_token` 等签名查询参数，否则懒加载刷新后同帖会变“新帖”；URL 不用于导航。
- `eachPost` 每次按规范化 URL 找当前卡片，滚入视口并点击，不写 `location.href`、不调用
  `browser.navigate`。`target=_self` 只作同 tab 防新页保护，不承担打开方式。点击前记录
  列表位置，关闭弹层后恢复；点击后等待弹层内 `#detail-title` 出现。
- 弹层内抓标题/正文/赞藏评；媒体抓 `{type,url,poster}` 数组（图片/视频地址与封面），
  评论沿用多次「滚评论容器 → 等 → 再滚」后一次提取、去重。媒体本轮只保存元数据，
  不承诺 blob:/HLS/DASH/签名媒体文件下载。
- 一篇成功后才 `appendPost`：同时写入结果数组与 `processed` 集合，**不能在打开时标记**。
  每篇结束关闭弹层，并确认详情标题已消失；关闭失败会终止流程，不能继续点错。
- 批次尾部先处理「首批为空/处理数量已满」，否则保存结果页滚动位置、滚一屏、等待；
  `probeBatch` 计算新 URL 数，连续 3 批无新增则 `break`（不强制 `scrollY` 到底：虚拟列表
  可能在原位补数据）；达到批次数正常结束。`batchCount` 记录已处理总数，供诊断/后续限流。
- 结果仍由 `grabItems.outputs.result` 返回 JSON 字符串并写 `xhs-products.json`，不破坏
  `collector.py` / `verify_live.py` 的既有消费面。

## S2 数据与界面

- `Product` 新增 `imageList` / `videoList` / `mediaList`，均为有界、形状归一化的媒体对象
  列表，读旧快照补空数组（不是数据迁移）。
- 商品库展示图片/视频数量和地址列表；不渲染不可信 HTML。媒体字段进现有
  `scripts/check_xhs_products_view.mjs` 的 Python ↔ JS 双向字段对账。

## 判据与验证

- `scripts/check_xhs_modal_scripts.mjs` 用本地 DOM 夹具直接执行真实脚本，验签名变化去重、
  已处理过滤、弹层外精确点击、详情媒体/头像/封面、父子评论与无弹层失败；进默认门禁。
- `test_workflow_contract.py` 增弹层、批次、去重、成功后标记、关闭弹层、媒体与停止条件；
  删除旧「location.href 打开详情」断言，改为明确禁止。
- 扩充 `negative_xhs_workflow.py`，每个新增核心契约都有合法 JSON 的精准破坏 + 期望失败集，
  跑完 sha256 还原；媒体视图判据跑 `negative_xhs_products_view.py` 两个方向。
- `./.venv/Scripts/python.exe .harness/scripts/check_xhs_workbench_tests.py`
- `./.venv/Scripts/python.exe -m rpa_core.cli validate apps/xhs-workbench/workflows/xhs_product_search.json`
- `node scripts/check_xhs_products_view.mjs`
- `./.venv/Scripts/python.exe .harness/scripts/check_all.py`（只认末行 FULL GATE PASSED + rc=0）。

### 已取证

- 应用层 `214` 条通过（含收集与 `run_live→evaluate_run` 接线哨兵）；workflow `valid:true`。
- 全仓 `ruff check .`、架构/任务/文档/台账/参数消费/错误契约/矩阵/宿主/元素/RPC/
  工作区/分支范围检查均通过；登记的 25 条 JavaScript 门禁独立逐条退出码 0。
- 负向验证：流程 20/20、商品视图 5/5、弹层脚本 3/3，均逐字节还原；其中修掉了
  「媒体汇总成空数组仍绿」和「注入锚点变了却无声替换 0 次」两处判据盲区。
- `check_all` 前台两次在 pytest 中途被外部 `SIGTERM`（无失败输出）；改受管后台重跑
  已完成：pytest `1474 passed, 20 skipped, 2 xfailed`，末行 **FULL GATE PASSED**。

## 追加：工作台可见性（2026-12-04）

- 维护者反馈通用 RPA 工作台看不到流程。原因不是缓存：通用端读 `WORKSPACE/workflows/<id>/workflow.json`，
  原改动只在 `apps/xhs-workbench` 旁路目录；且专用端 `_xhs_methods()` 没覆盖 `rpa.bootstrap`，
  实际 RPC 曾返回 `flows=[]`，而直调适配函数的测试却绿。
- 通用端新增 `workflows/xhs-modal-lazy/workflow.json` 与其 `elements/xhs_search_box.json`；
  专用端补同名 `workflows/xhs-modal-lazy.json` 并接通 bootstrap 适配。原 `xiaohongshu` 流程不动。
- 实测通用端 `listFlows` 有条目、`openFlow` 得 64 卡；专用端 dispatch 列出两条流程且
  `compileCheck` 通过，搜索框元素引用实际解析。契约补「通用副本根 AST 与主流程相等」。

## 明确边界 / 欠账

- 没有持久 DOM 对象列表：`forEach` 里是数据快照；每次点击前从当前 DOM 重新定位。
  虚拟列表若卸载已处理卡片，去重由 `sessionStorage` 承担。
- 页面弹层根节点、关闭按钮、图片/视频与评论容器仍按候选选择器 + 文本兜底，
  **待真机校准**；本轮不占机跑真实小红书，也不把结构测试当 DOM 兼容性证据。
- 停止策略是「最多 N 批 + 连续三批无新增」，不是声称抓尽全站所有结果；上限可通过 inputs 调整。
