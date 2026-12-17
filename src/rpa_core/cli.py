import argparse
import asyncio
import contextlib
import json
import os
import sys
from importlib import metadata as importlib_metadata
from pathlib import Path

from pydantic import ValidationError

# 延迟导入说明：executors 与 capture 顶层包会在 __init__ 中导入 Win32DesktopExecutor，
# 继而触发 pywinauto 的 COM CoInitialize（MTA）。若 QApplication 在这之后创建，
# Qt 无法再把主线程初始化为 STA，OLE 拖放将彻底失效（CanDrop/Drop 永远收不到）。
# 因此把这两类导入移到各自子命令内部，保证 GUI 路径（rpa-core gui）经过的
# 模块链完全不触碰 pywin32 / pywinauto 的 COM 初始化。
from rpa_core.catalog import load_catalog
from rpa_core.catalog.agent_view import build_agent_view
from rpa_core.compiler import WorkflowCompiler
from rpa_core.compiler.compiler import WorkflowCompileError
from rpa_core.control_channel import (
    pause_requested,
    request_pause,
    reset_control,
    watch_control_file,
)
from rpa_core.crash_guard import install_crash_guard
from rpa_core.model.runtime import RunResult
from rpa_core.model.workflow import ALIASED_FIELD_NAMES, Workflow
from rpa_core.run_log import RunLogger
from rpa_core.runtime import Orchestrator, RunHandle
from rpa_core.runtime.checkpoint import CheckpointError
from rpa_core.runtime.events import RunPersistenceError
from rpa_core.runtime_float import (
    count_action_nodes,
    float_session,
    make_float_driver,
)
from rpa_core.stuck_check import StuckWatcher


def _load_workflow(path: Path) -> Workflow:
    """流程反序列化的**唯一入口**（`run` / `validate` / `compile` 都从这里进）。

    为什么不用 `model_validate_json`：pydantic 的 JSON 快路径把「恰好等于 Python 字段名、
    但别名不同」的键（`with_` / `element_refs` / `otherwise`）当已知键跳过，
    `extra="forbid"` 也不判 ⇒ 手写流程写成 `with_` 会**静默丢弃**（流程跑成功、参数没填）。
    改走 dict 校验后与编辑器
    `api.py` 同一条路：未知键直接 `extra_forbidden`；JSON 语法错仍交给 pydantic 报，
    错误文案与既有契约一致。
    """
    text = path.read_text(encoding="utf-8")
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        return Workflow.model_validate_json(text)
    return Workflow.model_validate(data)


def _cli_fail(code: str, message: str) -> None:
    """用法/编译类失败：结构化错误打到 stderr（devserver 会原样取出展示），不甩 traceback。"""
    print(
        json.dumps({"error": code, "message": message}, ensure_ascii=False),
        file=sys.stderr,
    )


def _validation_summary(exc: ValidationError) -> str:
    """把 pydantic 校验错误压成人类可读的一行摘要（取前 3 条：位置 + 原因）。"""
    parts = []
    for error in exc.errors()[:3]:
        location = ".".join(str(item) for item in error.get("loc", ())) or "<root>"
        message = f"{location}: {error.get('msg', 'invalid')}"
        # 额外字段的末级键正好是 Python 字段名 ⇒ 手写流程写错了键名，把正确别名一起说出来
        # （只说 extra_forbidden 的话，用户仍然不知道该写 `with` / `elementRefs`）。
        if error.get("type") == "extra_forbidden":
            hint = ALIASED_FIELD_NAMES.get(str(error.get("loc", ("",))[-1]))
            if hint:
                message += f"（JSON 键名应写成 `{hint}`）"
        parts.append(message)
    return "；".join(parts) or "工作流 JSON 不符合 schema"


def _commands_root() -> Path:
    """命令目录解析：pip 安装后读包内打包的 commands/，开发态读仓库根。"""
    packaged = Path(__file__).resolve().parent / "commands"
    if packaged.is_dir():
        return packaged
    return Path(__file__).resolve().parents[2] / "commands"


def _compile(path: Path):
    catalog = load_catalog(_commands_root())
    workflow = _load_workflow(path)
    plan = WorkflowCompiler(catalog).compile(
        workflow,
        {
            "browser.read",
            "browser.control",
            "desktop.control",
            "process.start",
            "workspace.write",
        },
    )
    return catalog, plan


def _browser_capture_factory(**kwargs):
    """浏览器捕获工厂：已统一收敛到自研扩展单通道（无独立浏览器进程）。"""
    from rpa_core.capture import ExtensionCaptureSession  # 延迟导入，避开 GUI 路径 COM

    kwargs["transport"] = "extension"
    return ExtensionCaptureSession(**kwargs)


def _desktop_capture_factory(**kwargs):
    """桌面捕获工厂：hybrid=True → 混合会话（桌面 hover + 扩展双通道）。"""
    from rpa_core.capture import (  # 延迟导入，避开 GUI 路径 COM
        DesktopCaptureSession,
        HybridCaptureSession,
    )

    if kwargs.pop("hybrid", False):
        return HybridCaptureSession(desktop_factory=DesktopCaptureSession, **kwargs)
    return DesktopCaptureSession(**kwargs)


def _cmd_catalog(args) -> int:
    """能力层 catalog 摘要（ADR 0006 §6 通道对齐：CLI 与编辑端同权）。

    `--view agent` 是 AI 语义投影（tool card）：将全部 manifest 按 (域, 动作名)
    聚类合并，后端选择内建，供 LLM 生成 workflow.json 消费。
    """
    catalog = load_catalog(_commands_root())
    if getattr(args, "view", "raw") == "agent":
        from rpa_core.runtime.element_refs import element_capable_keys

        print(
            json.dumps(
                build_agent_view(catalog, element_capable_keys()),
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0
    commands = [
        {
            "id": manifest.id,
            "version": manifest.version,
            "kind": manifest.kind.value,
            "effect": manifest.effect.model_dump(mode="json"),
        }
        for manifest in (catalog[command_id] for command_id in sorted(catalog))
    ]
    print(
        json.dumps({"digest": catalog.digest, "commands": commands},
                   ensure_ascii=False, indent=2)
    )
    return 0


def _version() -> str:
    try:
        return importlib_metadata.version("rpa-core-runtime")
    except importlib_metadata.PackageNotFoundError:
        return "0.1.0"


def _cmd_auth() -> int:
    """WorkBuddy 连接器 auth：本连接器无认证（本地工具），固定返回就绪。"""
    print(json.dumps({
        "status": "ready",
        "auth": "none",
        "note": "本连接器无需登录（本地运行）",
    }, ensure_ascii=False))
    return 0


def _cmd_status() -> int:
    """WorkBuddy 连接器 status：无副作用状态检查（幂等，读持久化状态）。"""
    print(json.dumps({
        "status": "ready",
        "version": _version(),
        "auth": "none",
    }, ensure_ascii=False))
    return 0


def _cmd_unauth() -> int:
    """WorkBuddy 连接器 unAuth：无凭证可清理，正常返回。"""
    print(json.dumps({"status": "ok", "note": "无登录态需要清理"}, ensure_ascii=False))
    return 0


def _save_flow_element(workflows_root: Path, flow: str, name: str, descriptor: dict) -> dict:
    """描述符存入流程元素资产（与 devserver `_save_element` 同一能力，store 层复用）。"""
    from rpa_core.capture_kit.element_editing import is_valid_name
    from rpa_core.flowstore import WorkflowDirStore, WorkflowStore
    from rpa_core.model.capture import ElementDescriptor

    folder = WorkflowDirStore(workflows_root).directory(flow)
    element = ElementDescriptor(
        kind=descriptor["kind"],
        selector=descriptor["selector"],
        verifyCount=descriptor.get("verifyCount", 0),
        metadata=descriptor.get("metadata", {}),
    )
    WorkflowStore(folder / "elements", name_validator=is_valid_name).write(name, element.document())
    return {"savedAs": name, "flow": flow}


def _cmd_capture(args) -> int:
    """一次性捕获会话：start → pick（阻塞至用户手势/超时）→ 可选落库 → close。"""
    if args.target == "browser":
        session = _browser_capture_factory(
            transport=args.transport,
            start_url=args.start_url,
            user_data_dir=args.user_data_dir,
            headless=args.headless,
            browser_type=args.browser_type,
            page_url=args.page_url,
        )
        start = session.start
        pick = lambda timeout: session.pick(timeout_seconds=timeout, click_css=args.click_css)  # noqa: E731
    else:
        # 桌面捕获：走工厂，保证延迟导入 capture 包
        session = _desktop_capture_factory(
            hotkey=args.hotkey,
            timeout_seconds=args.timeout,
            point=_parse_point(args.point),
            window_handle=args.window_handle,
            hover=args.hover,
            # hover 默认混合捕获（网页走扩展、桌面走 UIA），与 devserver 同口径
            hybrid=args.hover,
            image=getattr(args, "image", False),
        )
        # 混合会话的扩展腿需显式 arm（与 devserver 同口径；纯桌面会话无 start）
        if getattr(session, "is_extension_capture", False):
            start = session.start
        else:
            start = lambda: None  # noqa: E731
        pick = lambda timeout: session.pick(timeout_seconds=timeout)  # noqa: E731
    try:
        start()
        try:
            result = pick(args.timeout)
        except KeyboardInterrupt:
            print(json.dumps({"cancelled": True, "reason": "keyboard interrupt"}))
            return 130
        if result.get("kind") and args.save_as:
            if not args.flow:
                print(json.dumps({"error": "BAD_REQUEST", "message": "--save-as 需要 --flow"}))
                return 2
            result.update(_save_flow_element(args.workflows, args.flow, args.save_as, result))
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    finally:
        try:
            session.cancel()
        except Exception:
            pass
        try:
            session.close()
        except Exception:
            pass


def _parse_point(raw: str | None) -> dict | None:
    if not raw:
        return None
    parts = [part.strip() for part in raw.split(",")]
    if len(parts) != 2:
        raise ValueError(f"坐标格式应为 x,y，实际为 {raw!r}")
    return {"x": int(parts[0]), "y": int(parts[1])}


def _cmd_install_extension(args) -> int:
    """扩展安装引导。

    默认（无旗标）= **开发者模式 Load unpacked 引导**：本地扩展源码目录即可加载，
    无需打包/商店上架，持久可用（影刀同款；Chrome/Edge 152 实测外部注册表本地 CRX
    未上架会在启用后约 30s 被商店校验判损坏，故不作为默认路线，见
    docs/extension-install.md §6.5 修订）。输出源码目录路径与分步指引。

    --status 只检测不写；--unblock 清除浏览器卸载记忆；--registry 走旧的外部注册表
    路线（仅商店上架后可靠）；--policy 走 forcelist（受管环境强制安装；HKCU 被拒时
    单次 UAC 提权写 HKLM 自动降级）。
    """
    from rpa_core.extension_installer import (
        DEFAULT_DEVSERVER_ORIGIN,
        UPDATE_MANIFEST_PATH,
        ExtensionInstallError,
        clear_uninstall_block,
        default_build_dir,
        detect_browsers,
        extension_root,
        extension_status,
        install_elevated,
        install_external_guided,
        install_policy_entry,
        load_packed_extension,
        native_host_status,
        open_browser,
        open_path_in_explorer,
        pack_extension,
        remove_external_registry_entries,
        remove_policy_entries,
        unregister_native_host,
    )

    build_dir = args.build_dir or default_build_dir()
    update_url = args.update_url or f"{DEFAULT_DEVSERVER_ORIGIN}{UPDATE_MANIFEST_PATH}"
    browsers = ("chrome",) if args.browser == "chrome" else (
        ("edge",) if args.browser == "edge" else ("chrome", "edge")
    )
    source_dir = extension_root()
    try:
        if args.elevated:
            return _install_extension_elevated(args, update_url)
        if args.remove:
            packed = load_packed_extension(build_dir)
            removed: dict[str, int] = {"chrome": 0, "edge": 0}
            if packed is not None:
                for browser, count in remove_external_registry_entries(
                    packed.extension_id
                ).items():
                    removed[browser] += count
            for browser, count in remove_policy_entries(
                extension_id=packed.extension_id if packed else None,
                update_url=update_url,
            ).items():
                removed[browser] += count
            native_hosts = {
                browser: unregister_native_host(browser) for browser in browsers
            }
            print(json.dumps(
                {"removed": removed, "nativeHost": native_hosts},
                ensure_ascii=False, indent=2,
            ))
            return 0
        if args.status:
            status = extension_status("", build_dir, extension_dir=source_dir)
            status["_browsers"] = browsers
            status["_extension_dir"] = str(source_dir)
            status["_enable_hint"] = {
                "chrome": "chrome://extensions", "edge": "edge://extensions",
            }
            status["_note"] = (
                "安装方式：开发者模式 → Load unpacked 选择源码目录（本地目录，持久可用）"
            )
            status["nativeHost"] = {
                browser: native_host_status(browser) for browser in browsers
            }
            print(json.dumps(status, ensure_ascii=False, indent=2))
            return 0
        if args.unblock:
            packed = load_packed_extension(build_dir)
            if packed is None:
                print(json.dumps(
                    {"status": "not-packed",
                     "note": "扩展尚未打包；先运行 rpa-core install-extension 打包并安装"},
                    ensure_ascii=False, indent=2))
                return 0
            cleared = clear_uninstall_block(packed.extension_id)
            print(json.dumps({
                "unblocked": cleared,
                "note": "已从浏览器 external_uninstalls 移除本扩展 ID；"
                        "需关闭浏览器后执行（运行中会被覆写），再冷启动浏览器生效",
            }, ensure_ascii=False, indent=2))
            return 0
        if args.guide or not (args.policy or args.registry):
            # 默认 / --guide：Load unpacked 引导（打开目录 + 给出路径与步骤）
            opened = open_path_in_explorer(source_dir)
            opened_browsers = []
            for browser in browsers:
                if open_browser(browser):
                    opened_browsers.append(browser)
            guide = {
                "mode": "load-unpacked",
                "extensionDir": str(source_dir),
                "openedExplorer": opened,
                "openedBrowsers": opened_browsers,
                "steps": [
                    "复制上方 extensionDir 路径",
                    "打开浏览器（本命令已尝试启动）",
                    "在地址栏输入扩展页并回车：chrome://extensions / edge://extensions"
                    "（扩展页无法从外部直接打开，需手动输入）",
                    "开启「开发者模式」",
                    "点击「加载已解压的扩展程序」，粘贴/选择 extensionDir 目录",
                    "完成后重开本对话框确认状态为「已启用」",
                ],
                "note": "开发者模式加载本地源码目录，持久可用（无需打包/商店上架）。"
                        "旧注册表路线在商店上架前不可靠（启用后约 30s 被判损坏），"
                        "保留 --registry 供上架后使用。",
            }
            # Native Messaging host 注册（ADR 0015）：扩展按需拉起 bridge host 的
            # 前置条件；与 Load unpacked 是配套两步，这里一并注册（幂等）。
            guide["nativeHost"] = _register_native_hosts(browsers, source_dir, build_dir)
            print(json.dumps(guide, ensure_ascii=False, indent=2))
            return 0
        packed = pack_extension(extension_root(), build_dir)
        if args.policy:
            hive = "HKCU"
            try:
                installed = install_policy_entry(packed.extension_id, update_url)
            except ExtensionInstallError as exc:
                if exc.code != "REGISTRY_DENIED":
                    raise
                installed = install_elevated(packed.extension_id, update_url)
                hive = "HKLM"
            payload = {
                "extensionId": packed.extension_id,
                "version": packed.version,
                "updateUrl": update_url,
                "crx": str(packed.crx_path),
                "mechanism": "policy",
                "policyHive": hive,
                "browsers": installed,
                "detected": detect_browsers(),
                "note": "重启 Chrome/Edge 后静默安装（不可手动卸载）；未加域机器仅接受商店来源；"
                        "需自行托管 update manifest 与 CRX 并经 --update-url 提供",
            }
        else:
            guided = install_external_guided(
                packed.extension_id, packed.crx_path, packed.version, browsers=browsers
            )
            payload = {
                "extensionId": packed.extension_id,
                "version": packed.version,
                "crx": str(packed.crx_path),
                "mechanism": "external-registry",
                "browsers": guided["installed"],
                "unblocked": guided["unblocked"],
                "runningBrowsers": guided["runningBrowsers"],
                "detected": detect_browsers(),
                "enableHint": {
                    "chrome": "chrome://extensions",
                    "edge": "edge://extensions",
                },
                "note": guided["note"] + " 外部注册表路线仅商店上架后可靠；"
                        "未上架本地 CRX 启用后约 30s 会被商店校验判损坏"
                        "（docs/extension-install.md §6.5 修订）",
            }
        # 三条安装路线都要注册 native host（ADR 0015）：CRX/商店路线用 pem 派生 ID，
        # Load unpacked 用路径派生 ID，能力层已合并放行（否则换路线即 connectNative forbidden）
        payload["nativeHost"] = _register_native_hosts(browsers, source_dir, build_dir)
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0
    except ExtensionInstallError as exc:
        print(json.dumps({"error": exc.code, "message": str(exc)}, ensure_ascii=False))
        return 1


def _register_native_hosts(browsers, source_dir, build_dir=None) -> dict:
    """逐浏览器注册 native messaging host（幂等自愈；单浏览器失败不影响其余）。

    `allowed_origins` 由能力层合并「unpacked 路径派生 ID + 打包/商店 pem 派生 ID」，
    因此 Load unpacked 与 CRX/商店两种安装方式都能连上同一个 host。
    """
    from rpa_core.extension_installer import ExtensionInstallError, ensure_native_host

    result: dict[str, dict] = {}
    for browser in browsers:
        try:
            result[browser] = ensure_native_host(browser, source_dir, build_dir=build_dir)
        except ExtensionInstallError as exc:
            result[browser] = {"error": exc.code, "message": str(exc)}
    return result


def _install_extension_elevated(args, update_url: str) -> int:
    """提权子进程：写 HKLM 策略并把结果 JSON 落到 --result-file（父进程回读）。"""
    from rpa_core.extension_installer import install_policy_entry

    result_path = Path(args.result_file)
    try:
        results = install_policy_entry(args.extension_id, update_url, elevated=True)
        result = {"status": "ok", "browsers": results}
    except Exception as exc:  # 提权子进程的任何失败都必须回传给父进程
        code = getattr(exc, "code", "ELEVATION_FAILED")
        result = {"status": "error", "code": code, "message": str(exc)}
    result_path.write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
    return 0 if result["status"] == "ok" else 1


def _cmd_ai(args) -> int:
    """`ai check-provider <name>`：验证本地模型配置连通性（设计期工具）。

    读取环境变量/本地配置，发一条最小请求；输出只回显模型名，不回显密钥。
    """
    # 延迟导入：ai_assist 是设计期包，不进入 runtime/executors 的导入链
    from rpa_core.ai_assist import ProviderError, probe, resolve_provider

    config_path = (
        Path(args.config) if getattr(args, "config", None)
        else Path("ai_assist.local.json")
    )
    try:
        provider = resolve_provider(args.provider, config_path=config_path)
        result = probe(provider)
    except ProviderError as exc:
        print(json.dumps({
            "ok": False,
            "error": exc.code,
            "message": str(exc),
        }, ensure_ascii=False, indent=2))
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


def _cmd_env_status() -> int:
    """`env-status`：环境诊断，输出与 devserver `/api/env/status` 同一份结构。

    纯静态部分（浏览器安装×运行×插件安装×安装途径×引擎版本）由
    extension_installer.env_status_base 计算；在线状态由本机 bridge 端点探测
    （ADR 0015：端点存在即在线），无需 devserver 在跑。
    """
    from rpa_core.extension_exec import ExtensionExecClient
    from rpa_core.extension_installer import env_status_base

    result = env_status_base()
    try:
        status = ExtensionExecClient().status()
    except Exception:  # noqa: BLE001 - 探测失败按离线处理
        status = {"online": False, "instances": []}
    online = {
        str(inst.get("browser"))
        for inst in status.get("instances", [])
        if inst.get("browser")
    }
    hub_to_installer = {"msedge": "edge", "chrome": "chrome"}
    for name, info in (result.get("browsers") or {}).items():
        hub_name = {v: k for k, v in hub_to_installer.items()}.get(name)
        info["online"] = bool(hub_name and hub_name in online)
    result["_online"] = "live" if status.get("online") else "offline"
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


def _cmd_runs(args) -> int:
    """`runs list|show`（M25）：只读浏览 run_artifacts 里的历史运行。

    输出为 JSON（与其它子命令一致，便于脚本消费）；`show` 额外带事件时间线、
    历史输入与检查点里的调试信息（断点/已消费断点/暂停原因）。
    """
    from rpa_core.run_history import RunNotFoundError, list_runs, read_run

    if args.runs_action == "list":
        runs = list_runs(args.artifacts, limit=args.limit)
        print(json.dumps({"artifacts": str(args.artifacts), "runs": runs},
                         ensure_ascii=False, indent=2))
        return 0
    try:
        detail = read_run(args.artifacts, args.run_id)
    except RunNotFoundError as exc:
        print(json.dumps({"error": "RUN_NOT_FOUND", "message": str(exc)},
                         ensure_ascii=False, indent=2))
        return 2
    print(json.dumps(detail, ensure_ascii=False, indent=2))
    return 0


def _cmd_pause(args) -> int:
    """`pause`：请求暂停一个正在运行的 run（跨进程，写控制文件）。

    这里是**请求**不是状态：真正生效点由 ADR 0005 定在下一个节点边界，run 是否
    已经停下要看 result.json 是否落成 `paused`。默认 artifacts 与 `run` 一致。
    """
    run_dir = args.artifacts / args.run_id
    payload = request_pause(run_dir)
    print(json.dumps(
        {"runId": args.run_id, "runDir": str(run_dir), "pauseRequested": True,
         "requestedAt": payload["requestedAt"],
         "note": "暂停在下一个节点边界生效；状态见该目录的 result.json"},
        ensure_ascii=False, indent=2,
    ))
    return 0


def _parse_breakpoints(raw: str | None) -> list[str]:
    """解析 `--breakpoints a,b,c`；空/缺省返回空列表（容忍空格与空段）。"""
    if not raw:
        return []
    return [item.strip() for item in raw.split(",") if item.strip()]


async def _await_with_control(run_dir: Path, handle: RunHandle) -> RunResult:
    """等 run 结束，同时把控制文件的暂停请求镜像到 `handle`（M21 跨进程控制通道）。

    watcher 本身永不结束，因此 run 一收口就取消它——否则 `asyncio.run` 会一直等它。
    """
    watcher = asyncio.create_task(watch_control_file(run_dir, handle))
    try:
        return await handle.wait()
    finally:
        watcher.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await watcher


def _cmd_elements(args) -> int:
    from rpa_core.capture_kit.element_editing import is_valid_name
    from rpa_core.flowstore import (
        WorkflowDirStore,
        WorkflowNameError,
        WorkflowNotFoundError,
        WorkflowStore,
        WorkflowStoreError,
    )
    from rpa_core.model.capture import (
        ElementDocumentError,
        selector_errors,
        validate_element_document,
    )

    try:
        folder = WorkflowDirStore(args.workflows).directory(args.flow)
    except WorkflowNameError as exc:
        print(json.dumps({"error": "FORBIDDEN", "message": str(exc)}))
        return 3
    store = WorkflowStore(folder / "elements", create=False, name_validator=is_valid_name)
    try:
        if args.elements_action == "list":
            print(json.dumps({"elements": store.list()}, indent=2))
            return 0
        document = store.read(args.name)
        if args.elements_action == "show":
            print(json.dumps(document, ensure_ascii=False, indent=2))
            return 0
        # verify：默认仍是静态文档校验（M10 口径不变）；--live 才走活体门面（M76）。
        if getattr(args, "live", False):
            from rpa_core.capture.verification import verify_element

            result = verify_element(
                document,
                mode=args.mode,
                want_shot=args.shot,
            )
            print(json.dumps(result.to_dict(), ensure_ascii=False, indent=2))
            return 0
        try:
            element = validate_element_document(document)
            errors = selector_errors(element)
        except ElementDocumentError as exc:
            errors = [{"path": exc.path, "message": exc.message}]
        print(json.dumps({"valid": not errors, "errors": errors}, ensure_ascii=False, indent=2))
        return 0
    except WorkflowNotFoundError as exc:
        print(json.dumps({"error": "NOT_FOUND", "message": str(exc)}))
        return 1
    except WorkflowNameError as exc:
        print(json.dumps({"error": "FORBIDDEN", "message": str(exc)}))
        return 3
    except WorkflowStoreError as exc:
        print(json.dumps({"error": "BAD_REQUEST", "message": str(exc)}))
        return 2


def main() -> int:
    # 子进程/管道场景 stdout 可能是 cp936——统一 UTF-8，保证 JSON 输出可解码
    # （desktop_agent 同款处理；WorkBuddy statusMatch 契约依赖可解析输出）
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass
    parser = argparse.ArgumentParser(prog="rpa-core")
    subparsers = parser.add_subparsers(dest="action", required=True)
    # devserver 子命令已随 Web 编辑器形态退役（ADR 0020 §4）：store/app 库保留供
    # 冻结期 GUI 进程内复用，HTTP 服务与静态 UI 不再提供用户入口。
    for action in ("validate", "run", "resume", "catalog", "capture",
                   "elements", "auth", "status", "unauth", "install-extension",
                   "env-status", "pause", "runs", "ai"):
        sub = subparsers.add_parser(action)
        if action == "ai":
            ai_sub = sub.add_subparsers(dest="ai_action", required=True)
            check = ai_sub.add_parser("check-provider")
            check.add_argument("provider", help="模型提供方：kimi 或 deepseek")
            check.add_argument(
                "--config", type=Path, default=None,
                help="本地配置文件路径（默认 ai_assist.local.json）",
            )
            continue
        if action == "catalog":
            sub.add_argument(
                "--view",
                choices=("raw", "agent"),
                default="raw",
                help="raw=原始摘要（默认）；agent=AI 语义投影（tool card，"
                     "同语义后端对合并成语义能力，分歧对拆开并上报）",
            )
            continue
        if action in ("auth", "status", "unauth", "env-status"):
            continue
        if action == "pause":
            sub.add_argument("--run-id", required=True,
                             help="run 的 UUID（即 run_artifacts 下的目录名）")
            sub.add_argument("--artifacts", type=Path, default=Path("run_artifacts"))
            continue
        if action == "install-extension":
            sub.add_argument("--remove", action="store_true",
                             help="移除外部扩展注册表与强制安装策略条目")
            sub.add_argument("--status", action="store_true",
                             help="只检测安装/启用状态，不写入")
            sub.add_argument("--guide", action="store_true",
                             help="开发者模式 Load unpacked 引导（默认行为，可省略）")
            sub.add_argument("--registry", action="store_true",
                             help="走外部注册表路线（仅商店上架后可靠；默认改为引导）")
            sub.add_argument("--unblock", action="store_true",
                             help="从浏览器 external_uninstalls 移除本扩展 ID"
                                  "（装不上/被跳过时用；需先关浏览器再冷启动）")
            sub.add_argument("--browser", choices=("chrome", "edge"),
                             help="仅处理指定浏览器（默认 Chrome+Edge）")
            sub.add_argument("--policy", action="store_true",
                             help="走 ExtensionInstallForcelist 策略路线（受管环境强制安装）")
            sub.add_argument("--update-url",
                             help="覆盖 update manifest URL"
                                  "（devserver 本地托管已退役，策略安装需自行托管）")
            sub.add_argument("--build-dir", type=Path, help="覆盖 CRX/pem 产物目录")
            sub.add_argument("--elevated", action="store_true", help=argparse.SUPPRESS)
            sub.add_argument("--extension-id", help=argparse.SUPPRESS)
            sub.add_argument("--result-file", help=argparse.SUPPRESS)
            continue
        if action == "capture":
            cap_sub = sub.add_subparsers(dest="target", required=True)
            browser = cap_sub.add_parser("browser")
            browser.add_argument("--transport", choices=["extension"],
                                 default="extension",
                                 help="浏览器捕获通道：自研扩展单通道")
            browser.add_argument("--browser-type", default="edge")
            browser.add_argument("--start-url")
            browser.add_argument("--page-url")
            browser.add_argument("--user-data-dir")
            browser.add_argument("--headless", action="store_true")
            browser.add_argument("--timeout", type=float, default=60.0)
            browser.add_argument("--click-css", help="自动化验收：CDP 合成 Ctrl+Click")
            browser.add_argument("--save-as")
            browser.add_argument("--flow")
            browser.add_argument("--workflows", type=Path, default=Path("workflows"))
            desktop = cap_sub.add_parser("desktop")
            desktop.add_argument("--hotkey", default="F9")
            desktop.add_argument("--timeout", type=float, default=90.0)
            desktop.add_argument("--point", help="测试模式：x,y 坐标直接捕获")
            desktop.add_argument("--window-handle", type=int)
            desktop.add_argument("--hover", action="store_true",
                                 help="hover 模式：鼠标移动实时高亮，热键或 Ctrl+Click 捕获")
            desktop.add_argument("--image", action="store_true",
                                 help="显式图像捕获：把光标附近截图作为 image locator 候选")
            desktop.add_argument("--save-as")
            desktop.add_argument("--flow")
            desktop.add_argument("--workflows", type=Path, default=Path("workflows"))
            continue
        if action == "elements":
            el_sub = sub.add_subparsers(dest="elements_action", required=True)
            for elements_action in ("list", "show", "verify"):
                el = el_sub.add_parser(elements_action)
                el.add_argument("--flow", required=True)
                el.add_argument("--workflows", type=Path, default=Path("workflows"))
                if elements_action != "list":
                    el.add_argument("name")
                if elements_action == "verify":
                    el.add_argument(
                        "--live",
                        action="store_true",
                        help="活体校验：连接真实浏览器/桌面窗口（默认只做静态文档校验）",
                    )
                    el.add_argument(
                        "--mode",
                        choices=("flash", "preview", "clear"),
                        default="flash",
                        help="活体校验模式：flash 闪框 / preview 驻留高亮 / clear 清场",
                    )
                    el.add_argument(
                        "--shot",
                        action="store_true",
                        help="活体校验时索取截图元数据（桌面/Web 都支持，拍不到不影响命中数）",
                    )
            continue
        if action == "runs":
            # 运行历史（M25）：只读 run_artifacts
            runs_sub = sub.add_subparsers(dest="runs_action", required=True)
            runs_list = runs_sub.add_parser("list")
            runs_list.add_argument("--artifacts", type=Path, default=Path("run_artifacts"))
            runs_list.add_argument("--limit", type=int, default=50,
                                   help="最多返回多少条（0 表示不限制）")
            runs_show = runs_sub.add_parser("show")
            runs_show.add_argument("run_id")
            runs_show.add_argument("--artifacts", type=Path, default=Path("run_artifacts"))
            continue
        sub.add_argument("workflow", type=Path)
        sub.add_argument("--artifacts", type=Path, default=Path("run_artifacts"))
        sub.add_argument(
            "--workspace",
            type=Path,
            default=None,
            help=(
                "工作区根（展示板 board 等跨流程资产）；"
                "默认 RPA_WORKSPACE 或 ~/.rpa-core/workspace"
            ),
        )
        if action == "run":
            sub.add_argument("--inputs", type=str, default=None,
                             help="JSON 字符串，覆盖 workflow 默认输入")
            sub.add_argument(
                "--run-id", type=str, default=None,
                help=(
                    "宿主预分配的 run id（可选）：传入后产物直接落在 "
                    "<artifacts>/<run-id>/，编辑器据此在启动前就知道产物目录"
                ),
            )
            sub.add_argument(
                "--breakpoints", type=str, default=None,
                help="逗号分隔的节点 id：执行到这些节点**之前**暂停（M24 断点）",
            )
            sub.add_argument(
                "--float", action="store_true",
                help="运行时显示桌面置顶进度浮窗（M112；默认关，页面内调试不传）",
            )
        if action == "resume":
            sub.add_argument("--run-id", required=True)
            sub.add_argument("--allow-indeterminate", action="store_true")
            sub.add_argument(
                "--step", action="store_true",
                help="单步：只执行一个节点，然后在下一个节点边界再次暂停（M24）",
            )
    args = parser.parse_args()
    if args.action == "catalog":
        return _cmd_catalog(args)
    if args.action == "capture":
        return _cmd_capture(args)
    if args.action == "elements":
        return _cmd_elements(args)
    if args.action == "auth":
        return _cmd_auth()
    if args.action == "status":
        return _cmd_status()
    if args.action == "unauth":
        return _cmd_unauth()
    if args.action == "install-extension":
        return _cmd_install_extension(args)
    if args.action == "env-status":
        return _cmd_env_status()
    if args.action == "pause":
        return _cmd_pause(args)
    if args.action == "runs":
        return _cmd_runs(args)
    if args.action == "ai":
        return _cmd_ai(args)
    try:
        catalog, plan = _compile(args.workflow)
    except FileNotFoundError as exc:
        _cli_fail("WORKFLOW_NOT_FOUND", f"工作流文件不存在：{exc}")
        return 2
    except WorkflowCompileError as exc:
        # 编译失败是用法问题，不该甩 traceback：结构化输出便于 devserver 原样呈现给用户
        _cli_fail("COMPILE_FAILED", str(exc))
        return 2
    except ValidationError as exc:
        _cli_fail("INVALID_WORKFLOW", _validation_summary(exc))
        return 2
    if args.action == "validate":
        print(json.dumps({"valid": True, "catalogDigest": catalog.digest}, indent=2))
        return 0

    # 流程目录 = workflow.json 所在目录（同步上下文计算，供运行时 data.table.* 命令定位表格文件）
    flow_dir = Path(args.workflow).resolve().parent

    async def run() -> int:
        # 延迟导入 executors：仅在实际跑工作流时加载，保证 GUI/catalog/validate
        # 等子命令的导入链不触碰 pywinauto → COM 初始化。
        from rpa_core.executors import (
            AutoDesktopExecutor,
            ClipboardExecutor,
            DesktopExecutor,
            DesktopImageExecutor,
            ExecutorRegistry,
            HttpExecutor,
            OcrExecutor,
            PlaywrightExecutor,
            PythonWorkerExecutor,
            SystemExecutor,
        )
        # 元素自愈（M28 S1）：执行器需要流程目录来反查 <flowDir>/elements/*.json 的候选
        browser = PlaywrightExecutor(flow_dir=flow_dir)
        desktop_uia = DesktopExecutor()
        executors = {
            "browser.playwright": browser,
            "desktop.uia": desktop_uia,
            # 桌面图像定位（M75 S4）：显式 driver=image 的第 4 层定位，不静默降级
            "desktop.image": DesktopImageExecutor(),
            "python.worker": PythonWorkerExecutor(),
            # M130 S1：系统进程指令（起程序 / 运行命令）
            "system": SystemExecutor(),
            # M130 S2：HTTP 请求（标准库 urllib）
            "http": HttpExecutor(),
            # M130 S3：剪贴板三件套（仅 Windows，非 Windows 报 PLATFORM_UNSUPPORTED）
            "clipboard": ClipboardExecutor(),
            # OCR 指令族（M60）：常驻 worker 承载 ddddocr，首次调用才拉起子进程
            "ocr.ddddocr": OcrExecutor(),
        }
        # Win32DesktopExecutor仅在Windows上可用
        desktop_win32 = None
        if sys.platform == "win32":
            from rpa_core.executors import Win32DesktopExecutor  # noqa: PLC0415 延迟导入

            desktop_win32 = Win32DesktopExecutor()
            executors["desktop.win32"] = desktop_win32
        # M128 S2：`desktop.*` 指令面统一走分派层（UIA 优先，仅「找不到窗口」回退）。
        # 两后端保留各自的注册名，供分派层按 backend 选路；旧指令 id 已硬切。
        executors["desktop.auto"] = AutoDesktopExecutor(desktop_uia, desktop_win32)
        registry = ExecutorRegistry(executors)
        try:
            workspace_dir = args.workspace or Path(
                os.environ.get("RPA_WORKSPACE")
                or (Path.home() / ".rpa-core" / "workspace")
            )
            orchestrator = Orchestrator(
                catalog,
                registry,
                args.artifacts,
                flow_dir=flow_dir,
                workspace_dir=workspace_dir,
            )
            inputs = None
            if getattr(args, "inputs", None):
                try:
                    inputs = json.loads(args.inputs)
                except json.JSONDecodeError as exc:
                    _cli_fail("INVALID_INPUT", f"--inputs 不是合法 JSON：{exc}")
                    return 2
                if not isinstance(inputs, dict):
                    _cli_fail("INVALID_INPUT", "--inputs 必须是 JSON 对象")
                    return 2
            if args.action == "resume":
                run_dir = args.artifacts / args.run_id
                # 跨进程控制通道：先重置控制文件，否则上一次暂停留下的 pause:true
                # 会让新进程一启动就再次暂停（见 runtime/control.py）。
                reset_control(run_dir)
                # 与 run 同款早期 run_id 标记行（resume 的 run_id 来自参数）
                print(json.dumps({"run_id": args.run_id}), flush=True)
                install_crash_guard(run_dir / "crash.log")
                with RunLogger(run_dir) as log, StuckWatcher(run_dir):
                    result = await _await_with_control(
                        run_dir,
                        orchestrator.resume(
                            plan,
                            args.run_id,
                            allow_indeterminate=args.allow_indeterminate,
                            step=bool(getattr(args, "step", False)),
                        ),
                    )
                    log.status(result.status.value, result.error)
            else:
                # start() 同步返回 RunHandle：先打早期 run_id 标记行，宿主
                # （devserver RunManager / GUI）据此在运行中即可读 events.jsonl，
                # 支撑运行中悬浮窗/事件流实时显示。最终 RunResult JSON 仍在末尾。
                handle = orchestrator.start(
                    plan,
                    inputs=inputs,
                    breakpoints=_parse_breakpoints(getattr(args, "breakpoints", None)),
                    run_id=getattr(args, "run_id", None),
                )
                print(json.dumps({"run_id": handle.run_id}), flush=True)
                run_dir = args.artifacts / handle.run_id
                install_crash_guard(run_dir / "crash.log")
                # M112-S3：--float 才起运行时浮窗；GUI 页面内调试不传 ⇒ 无浮窗。
                # 浮窗随 run 进程生死，只读进度，不碰控制通道写侧。
                float_driver = None
                if getattr(args, "float", False):
                    float_driver = make_float_driver(
                        run_dir=run_dir,
                        workflowName=plan.workflow.name,
                        total=count_action_nodes(plan.workflow.root),
                        is_paused=lambda: pause_requested(run_dir),
                    )
                with RunLogger(run_dir) as log, StuckWatcher(run_dir):
                    with float_session(float_driver):
                        result = await _await_with_control(run_dir, handle)
                    log.status(result.status.value, result.error)
            print(result.model_dump_json(indent=2))
            return 0 if result.status.value == "succeeded" else 1
        except CheckpointError as exc:
            print(json.dumps({"error": "CHECKPOINT_FAILED", "message": str(exc)}, indent=2))
            return 2
        except RunPersistenceError as exc:
            print(json.dumps({"error": "PERSISTENCE_FAILED", "message": str(exc)}, indent=2))
            return 2
        finally:
            await registry.close()

    return asyncio.run(run())


if __name__ == "__main__":
    raise SystemExit(main())
