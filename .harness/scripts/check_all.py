import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
commands = [
    [sys.executable, "-m", "pytest"],
    [sys.executable, "-m", "ruff", "check", "."],
    [sys.executable, str(ROOT / ".harness" / "scripts" / "check_architecture.py")],
    [sys.executable, str(ROOT / ".harness" / "scripts" / "check_tasks.py")],
    # 现役导航文档（AGENTS.md / .harness/README.md / architecture / invariants）里的仓库内
    # 相对路径引用必须真实存在（M62）。**故意不扫历史台账**（PROGRESS / ADR / 已完成任务单）
    # ——那里的引用是历史记录，被指文件后来被删改属正常；扫进来只会让门禁长期恒红。
    [sys.executable, str(ROOT / ".harness" / "scripts" / "check_docs.py")],
    # 台账字段的上限与换行（M63 S5）：title ≤ 120 / notes ≤ 2000 / PROGRESS cutoff 之后
    # evidence ≤ 400 / 三个台账文件必须 LF。**没有这条闸门，存量治理当天做完、下周就长回来**。
    [sys.executable, str(ROOT / ".harness" / "scripts" / "check_ledger.py")],
    # manifest 声明的输入参数必须被实现消费（M29：把「漂移清单」变成机器门禁）
    [sys.executable, str(ROOT / ".harness" / "scripts" / "check_param_consumption.py")],
    # manifest 声明的 errors 必须覆盖实现会返回的错误码（M30 S3：同一种病的另一根轴）
    [sys.executable, str(ROOT / ".harness" / "scripts" / "check_error_contract.py")],
    # 指令测试用例表与 catalog 是否对齐（M38）：**静态层**——只读用例表 JSON 与 manifest、
    # 不执行任何命令，毫秒级。全量参数矩阵本身按需跑（RPA_COMMAND_MATRIX=1），
    # 而「新增命令没补用例 / 参数改了没人改表」这类腐烂必须每次提交就拦住。
    [sys.executable, str(ROOT / ".harness" / "scripts" / "check_command_matrix.py")],
    # 指令中文名同步（2026-12-09）：catalog 每条指令都要有 RPA_I18N.commands 标签，
    # 且双向一致（指向已删指令的名字也算漂移）。字段标签由 test_param_meta 守，
    # 指令名此前没人守——board.update / browser.pressKey 曾长期回退英文 id。
    [sys.executable, str(ROOT / ".harness" / "scripts" / "check_command_labels.py")],
    # 宿主边界（M65）：GUI 冻结基线 + PPX 原型隔离（ADR 0019）。维护者已拍板
    # 「Qt 代码留着不动、也不改」——冻结必须能被机械证明，否则只是一句会过期的话；
    # 原型则不许偷偷 import Qt/gui UI 模块，否则「WebView 壳不靠 Qt」的结论作废。
    [sys.executable, str(ROOT / ".harness" / "scripts" / "check_host_boundary.py")],
    # 元素编排层的**动态**契约（M68）：真跑 resolve_target / 能力闸 / 暂存不落盘 /
    # 中文名入库 / 改名联动引用。只扫源码证明不了「捕获时真的没写文件」这类假绿灯。
    [sys.executable, str(ROOT / ".harness" / "scripts" / "check_element_pick_contract.py")],
    # RPC 线上参数契约（M68 真机事故补闸）：main.js 每处 ppx.call 字面量的参数键必须
    # 与 api.py 签名**逐字绑定**（桥层是 inspect.signature.bind 严格匹配，camelCase 键
    # 配 snake_case 参数会让前端轮询在桥层静默死掉——「捕获完了什么都没发生」）。
    [sys.executable, str(ROOT / ".harness" / "scripts" / "check_rpc_wire_contract.py")],
    # 编辑窗口 ↔ 会话的路径口径（M67）：真跑三种路径形态、桥等价包装、cmd_gui 的 env
    # 注入与 --wait 的失败回传。只扫源码证明不了「中文会话根真能打开」。
    [sys.executable, str(ROOT / ".harness" / "scripts" / "check_editor_workspace_contract.py")],
    # 分支职责边界（2026-11-11 拆分）：两条分支共享同一份契约，越界改动直接红。
    # 事实源 .harness/branch-scope.json；闸门自带接线哨兵，摘掉下面这行它自己会红。
    [sys.executable, str(ROOT / ".harness" / "scripts" / "check_branch_scope.py")],
    # 小红书工作台应用层单测（xhs-workbench 独占域）：默认 pytest 只收 testpaths=["tests"]，
    # 扫不到 apps/ 下，故独立跑 + 哨兵证明测试真被收集/跑过（含 run_live→evaluate_run 接线）。
    [sys.executable, str(ROOT / ".harness" / "scripts" / "check_xhs_workbench_tests.py")],
]

# 真实桌面 E2E（记事本/WinForms 演示程序/捕获悬浮框，会弹窗抢前台）**默认不进
# 门禁**——跑门禁不该打断维护者手头操作。需要完整覆盖时显式开：
#   uv run python .harness/scripts/check_all.py --with-desktop-e2e
# 或先设环境变量（PowerShell: $env:RPA_DESKTOP_E2E=1）再跑门禁。
# 日常 `uv run pytest` 缺省同样跳过（见 tests/conftest.py）。
gate_env = dict(os.environ)
if "--with-desktop-e2e" in sys.argv:
    sys.argv.remove("--with-desktop-e2e")
    gate_env["RPA_DESKTOP_E2E"] = "1"

# 前端纯函数一致性校验（编辑器渲染逻辑与后端语义共用同一份源码）。
#
# ★ 2026-11-25 清理：清单里曾有 5 条指向 `src/rpa_core/devserver/static/app.js` 的判据
# （param_groups / retry_policy / element_display_helpers / element_name /
# scope_visibility）。那个前端随 Qt 退役（ADR 0021）整体删除，于是这 5 个脚本文件也
# 不在了，而 `if path.exists()` 让它们被静默跳过——一年多里门禁一直在报 PASSED。
# 现在：不存在的登记一律**硬失败**（见文件末尾），这 5 条按「对象已消失」删除登记。
# 参数分组 / 标签 / 表达式模式的判据改由 pytest 承担（tests/contract/test_param_meta.py
# 等），因为它们的事实源在 manifest 与 Python 侧解析，不需要浏览器语义。
PURE_FUNCTION_SCRIPTS = (
    "check_capture_helpers.mjs",
    # 参数表单的变量引用（M108；M127 换到 `{{…}}` 语法并取消 fx 态）：fx 按钮只在声明
    # x-fx 的字段出现、点一下真的走 rpa.variableScopes（键名与桥层签名逐字一致）、
    # 菜单项真的把 `{{ref}}` 插进光标处且不再写任何模式、胶囊只认 `{{…}}`（手打的
    # `${…}` 与 `a[title]` 都是纯文本）、保存真的提交整份 expr_modes。
    # 这几段只在浏览器里跑——Python 侧读源码只能证明「写了 addEventListener」。
    "check_param_form_ui.mjs",
    # 卡片摘要 token（M116-S2）：Python 侧只证明 tokens 算对，证明不了浏览器里
    # 真渲染成可点按钮、点击经 selectCard 带 focusField、焦点落到折叠分组里的控件。
    "check_card_summary_ui.mjs",
    # 卡片断点（M116-S3）：Python 侧只证明 argv 里有 --breakpoints，
    # 证明不了卡片上有点、点了会变红、runPaused 能点亮、点运行真把 id 送出去。
    "check_card_breakpoint_ui.mjs",
    # 编译错误画到卡片上（M117-S1）：Python 侧只证明 `errors[].nodeId` 算对，
    # 证明不了那个 id 真让对应的卡变红、点错误条目真经 selectCard 跳过去、
    # 定位不到节点的错误真没把任何卡染红（「诚实层」——瞎指认比不指认更坏）。
    "check_card_compile_error_ui.mjs",
    # M105 运行期选择器分派（xpath/shadow 前缀）：不扩 page.call 参数面，
    # 所以必须有门禁用真切片证明 domOp.query 真按前缀取到了目标，而不是只写了 if。
    "check_selector_query_kinds.mjs",
    # 元素捕获 UI 判据（M68）：文案禁词 / 样式命中区 / 结构单按钮 /
    # 最小 DOM shim 真跑「点一下→弹编辑框→确认才入库→取消就丢弃→详情改名」。
    "check_element_pick_ui.mjs",
    # 编辑器底栏（元素资产 / 全局参数 / 运行日志）：ADR 0022-R3 后 DOM 在 editor.html
    # （M118 起 index.html 是管理后台）、
    # 版式在 style.css、行为在 main.js；只读源码证明不了三个 tab 真挂上去、
    # 原 details 真搬过去、全局参数真能保存 ⇒ 用最小 DOM shim 真跑一遍绑定与保存。
    "check_editor_bottom_dock.mjs",
    # 设计期 AI 草稿审阅（S3）：Python 侧只证明 RPC 和校验正确，证明不了
    # 「入口点得开、模型输出真渲染、未决草稿点不出保存」；用最小 DOM shim 真跑一遍。
    "check_ai_draft_ui.mjs",
    # 首页 AI 配置：Provider 预设切换、密钥不回显/保存后清空、保存并探测的真实接线。
    "check_ai_config_ui.mjs",
    # 探页候选：真跑 page_probe 的浏览器脚本，隐藏元素不收集，重复语义属性回退 nth-of-type。
    "check_page_probe_candidates.mjs",
    # 有界交互探页：悬浮/页签/弹窗关闭可探，登录/提交/导航链接不进安全点击，验证码先停。
    "check_interactive_probe.mjs",
    # APA-S6A：完整 DOM 快照真跑，覆盖 600+ 节点、非法 CSS、共同容器与边缘遮挡。
    "check_dom_snapshot.mjs",
    # 元素资产清单（单按钮工具区 + 行内详情/删除）：与捕获链判据分开，
    # 只读源码证明不了「有按钮却点不着」「删除失败却把行抹了」。
    "check_element_library.mjs",
    # 信息板（board）面板（M117-S2/S3，M118 起住管理后台）：列声明→表格配置的纯函数
    # + 切 tab 才拉 listBoards / 点行拉 readBoard 的接线。表格控件用替身，
    # 缺控件时的降级提示也要可判——「控件没加载就白屏」是最难查的一类静默失败。
    "check_board_panel.mjs",
    # 管理后台骨架（M118-S1）：入口拓扑（index=后台 / editor=编辑器）+ vite 双入口产物 +
    # 导航↔面板一一对应 + 定时任务「关窗即停」提示 + 切页前的脏数据拦截。
    # 这条和 board_panel 分开：board_panel 管面板内部行为，这条管「页面在不在、跳不跳得通」。
    "check_console_shell.mjs",
    # 后台的流程列表 / 运行历史（M118-S2）：真跑视图模块，验「打开跳对地址」
    # 「删除先预览连带范围」「打开中的流程不许删」「历史按流程筛选」这些接线，
    # 而不是只断言 HTML 里有容器。
    "check_console_views.mjs",
    # 页面刷新后 pywebview 旧线程仍会回传：只兜底失效数字回调，当前回调异常不许吞。
    "check_ppx_bridge_guard.mjs",
    # 捕获高亮框几何（content.js）：框线带必须整条落在元素**之外**、且碰不到指针
    # ±2px 热区（M41「框要躲着鼠标」）。同样是「只在浏览器里跑」的几何——Python
    # 侧读源码只能证明写了 `left - OVERLAY_OUTSET`，证明不了算出来的带落在哪。
    "check_capture_overlay_geometry.mjs",
    # 捕获描述符里的元素矩形**键名**（content.js 的 rectOf，2026-10-09 真机事故）：
    # 捕获回传原写 {x, y}，而 host 的 screen_shot.browser_box_in_window 只读 {left, top}
    # ⇒ 截图恒算不出红框，且异常被 `except (KeyError, ...)` 吞掉，只表现为「截图有、框没有」，
    # 看起来像功能没实现而不是键名对不上。必须**真跑一次求值 + 与 host 换算函数交叉对账**
    # ——Python 读源码只能证明「文件里出现过 left」，证明不了键名真对得上。
    "check_capture_descriptor_rect.mjs",
    # 网页元素缩略图的取图通道（M102 S2b）：content 的取图函数（四种回包真跑）、
    # background 的 viewportShot 透传与 rpa-shot-request 接线、两端 type 常量对账。
    # 2026-11-19 现场「桌面有截图、网页没有」正是这三段各错一点叠出来的——
    # Python 契约测试只管「拿到数据能不能算对」，管不到「数据有没有被带过去」。
    "check_capture_shot.mjs",
    # 捕获脚本的**实例生命周期**（content.js，M42）：可接管守卫（活实例拦人、僵尸实例
    # 先拆干净再接管）、僵尸在 mousemove 下不再留框、失败路径只收框不留残影。
    # 这几个语义只在浏览器里跑：Python 读源码最多证明「写了 if (previous.alive())」。
    "check_capture_lifecycle.mjs",
    # 捕获通道的**可达性**（background.js，M42）：已打开标签页补注入、撤防不补注入、
    # 注入失败不阻断、统一撤防（落盘 + 广播）、host 断开必须撤防、arm 先落盘再广播。
    "check_capture_broadcast.mjs",
    "check_input_helpers.mjs",
    "check_precheck_helpers.mjs",
    # 执行横幅的真实运行元数据（S3）：opMeta 只收白名单四字段、限长、剥控制字符、
    # 拒绝 URL/query/密钥样片段；纯函数切片求值，Python 桩测不到扩展侧的脱敏。
    "check_operation_meta.mjs",
    # 元素对象按 index 取命中项（ADR 0026 S4）：默认取第 0 个、越界未命中不回退——
    # Python 桩测不到 domOp 里 `list[matchIndex]` 的真实取值与早退语义。
    "check_match_index.mjs",
    # 相似元素入口（ADR 0026 / S6.2）：win32 与 HTML 两个编辑框都接了按钮，
    # 且组态不再成组；兜底按钮的 id 在 HTML 与 JS 两端相等。
    "check_similar_capture_button.mjs",
    # 相似元素成组算法（ADR 0026 对齐影刀网页 V2）：content.js::groupBuildSimilar
    # 真跑轻量 DOM——真实查询贪心收缩 / 属性丢样本回滚 / <a> 父节点修正 /
    # 深度不同后代模式 / shadow 分段 / 删除冗余节点且保留语义标签。
    "check_similar_group_algorithm.mjs",
    "check_click_helpers.mjs",
    # 「智能识别并补充地址前缀」（background.js，M53）：「获取元素属性」与补前缀两项
    # 对标影刀「获取元素信息」的参数缺口。补前缀是纯字符串语义、五种形态各有归处，
    # 只在浏览器里跑——Python 读源码证明不了「`/next` 会不会被拼成 `https:///next`」。
    "check_url_prefix_helpers.mjs",
    # 浏览器收尾 op（关标签页 / 终止浏览器）：批量关闭的「逐项记账」语义只有
    # 扩展侧能证明——Python 桩测的是接口形状，一个把 Promise.all 当成功的实现
    # 也能过 Python 测试，却会在真机上把「关了 2/3」报成「全关了」。
    "check_close_ops.mjs",
    # 活体校验（M47）：content.js verify-helpers 纯求值 + background runVerify
    # 调用矩阵（只发活跃页/补注入重试/结构化报错）+ content 应答接线断言。
    "check_verify.mjs",
    # 工作台「商品库」渲染层（帖子详情采集）：流程逐帖抓 赞/藏/评 + 逐条评论，
    # 数据层存得住不等于页面看得见。切出 renderProducts 真跑一遍，并把 Python
    # Product.to_json 的键与前端 it.<key> 双向对账（任一侧漂移都红）。
    "check_xhs_products_view.mjs",
    # 弹层/懒加载采集：真正执行 workflow 的脚本（DOM 夹具），而非只查 selector 字符串。
    "check_xhs_modal_scripts.mjs",
    # queryAll 属性模式：executor 透传 + manifest 声明只能证明接口形状，
    # 扩展侧是否真按 attributeName 取值要切出 queryAll 分支跑一遍。
    "check_query_all_attribute.mjs",
    # pressKey：executor/manifest 只能证明接口形状，「Esc 到底派给谁、是否成对」
    # 只有切出扩展分支真跑才算数。
    "check_press_key.mjs",
)
node = shutil.which("node")
if node is None:
    # 以前是「node 不在就整段跳过」，于是清单里的脚本一条都没跑、门禁照样 PASSED。
    # 这与 `if path.exists()` 是同一类盲区（清单是承诺，跳过了却不说），故改硬失败：
    # 跑门禁的机器必须能跑前端纯函数判据，跑不了就别报绿。
    print(f"[gate] 找不到 node —— 前端纯函数判据（{len(PURE_FUNCTION_SCRIPTS)} 条）无法执行")
    raise SystemExit(127)
missing_scripts = []
for script in PURE_FUNCTION_SCRIPTS:
    path = ROOT / "scripts" / script
    if path.exists():
        commands.append([node, str(path)])
    else:
        # ★ 静默跳过是「门禁绿但判据不存在」的根源：本清单曾有 5 条指向已随 Qt 退役
        # 删掉的 app.js 判据，一年多里一直打印 PASSED。清单里登记却不存在的脚本，
        # 只能有两种处理：重建它，或从清单里删掉。不许 `if exists` 假装没看见。
        missing_scripts.append(script)
if missing_scripts:
    print("[gate] 清单登记的脚本不存在：" + "、".join(missing_scripts))
    print("[gate] 要么补上脚本，要么从 PURE_FUNCTION_SCRIPTS 删掉这条登记")
    raise SystemExit(1)

for command in commands:
    print("$", " ".join(command))
    completed = subprocess.run(command, cwd=ROOT, env=gate_env)
    if completed.returncode:
        raise SystemExit(completed.returncode)
print("FULL GATE PASSED")
