import asyncio
import base64
import io
import json
import math
import os
import re
import shutil
import signal
import subprocess
import sys
import time
import uuid
from pathlib import Path
from typing import Any

from rpa_core.extension_exec import ChannelMetrics, ExtensionChannelError
from rpa_core.extension_launch import (
    BrowserLaunchError,
    find_extension_dir,
    launch_browser,
)
from rpa_core.model.command import (
    CommandInvocation,
    CommandResult,
    EffectKind,
    EffectRecord,
)
from rpa_core.model.element_value import (
    expand_element_inputs,
    make_element_value,
)
from rpa_core.model.errors import ErrorCode
from rpa_core.model.selector_ranking import rank_web_candidates

from .base import CommandExecutor, resolve_session_id
from .browser_ext import ExtensionExecSession

# 不依赖已有会话的命令（与 desktop 的 attachWindow/getWindowList 同口径）：
# attach 自己新建会话（绑定已有标签页），listPages 只列全部标签页——
# 二者在「还没有任何会话」时也必须可用，否则只能先开网页才能列举/附着。
#
# closeBrowser（M32 S1）也在列：它是**进程级**操作（按进程名终止浏览器），
# 与扩展通道和会话都无关——恰恰在扩展已经掉线（浏览器卡死、就是它该被杀的场景）
# 时最需要它可用，因此绝不能先被会话门拦下。
_NO_SESSION_COMMANDS = ("browser.attach", "browser.listPages", "browser.closeBrowser")

# 扩展通道：命令 → page.call 原语（DOM 操作走扩展注入函数，规避页面 CSP 对 eval 的限制）
_EXT_PAGE_METHODS = {
    "browser.click": "click",
    "browser.hover": "hover",
    "browser.input": "input",
    "browser.scroll": "scroll",
    "browser.select": "select",
    "browser.check": "check",
}


def _injection_mode(inputs: dict[str, Any]) -> str:
    """注入通道（manifest 的 `injection`）：只有显式 cdp 才走调试协议。

    点击与悬停共用（`browser.click` / `browser.hover`）：两条通道都必须由用户
    显式选择，缺省/脏值一律 dom。**不做静默降级**：cdp 不可用时如实报错，
    否则用户会以为已经绕过了风控，实际仍在派发合成事件——那是最坏的一种假绿。
    """
    return "cdp" if str(inputs.get("injection") or "").strip().lower() == "cdp" else "dom"


# `injection=cdp` 需要的**最低扩展版本**：`debugger` 权限与 `cdp.click` 从 0.9.7 起才有。
# 为什么在 host 侧对账而不是等扩展报错：旧扩展面对未知 op 只会回一句
# `unsupported op: cdp.click`，里面既没有「哪个浏览器」也没有「装的哪一版」——
# 实测就是这样把一次版本不同步误读成「CDP 通道坏了」，白查一轮。
_CDP_MIN_EXT_VERSION = (0, 9, 7)
_CDP_REQUIRED = ".".join(str(part) for part in _CDP_MIN_EXT_VERSION)


def _version_tuple(raw: Any) -> tuple[int, ...]:
    """``"0.9.7"`` → ``(0, 9, 7)``；遇到解析不出的段就停（``"0.9.7-beta"`` 也能比）。"""
    parts: list[int] = []
    for chunk in str(raw or "").split("."):
        digits = "".join(ch for ch in chunk if ch.isdigit())
        if not digits:
            break
        parts.append(int(digits))
    return tuple(parts)


def _ext_outdated(version: str | None) -> bool:
    """扩展版本是否**明确**低于 `injection=cdp` 的要求。

    ``None``（探测不到）与解析不出的一律按「不落后」处理——宁可放行让它去试，
    也不要因为一次状态探测抖动把本来能跑的流程拦下来。
    """
    parsed = _version_tuple(version)
    return bool(parsed) and parsed < _CDP_MIN_EXT_VERSION


def _outdated_message(target_host: str, version: str | None) -> str:
    """告诉用户「哪个浏览器、装的哪版、要哪版、怎么修」——少一样他就得回来问一遍。"""
    return (
        f"{target_host} 里加载的插件是 {version}，「调试协议真事件」需要 ≥ {_CDP_REQUIRED}："
        f"请到 {target_host} 的扩展管理页对 rpa_core 插件点一次「重新加载」，"
        "或把节点的「浏览器类型」改成插件已更新的那个（两个浏览器各装一份、版本常常不同步）。"
    )


# 已带 scheme（http(s)/file/data/about 等）则原样保留；否则默认补 https（对用户友好）
_SCHEME_RE = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.-]*:")

# 首次创建标签页时的等待下限：待覆盖插件 MV3 service worker 的唤醒周期（约 30s），
# 否则刚进入休眠的插件会在等待窗口内无人领取，被误判「离线」而去拉起新浏览器。
_EXT_SW_WAKE_SECONDS = 45.0


_SESSION_RESOURCE_PREFIX = "browser.session:"


# 浏览器进程名（按操作系统）。终止浏览器（browser.closeBrowser）用它做进程匹配。
# chromium 系在同一 exe 下会派生多个 helper 进程（renderer/gpu/utility），
# 按名字匹配会**一起**命中——这是想要的：只杀主进程会留下一堆孤儿 renderer，
# 它们仍占着用户数据目录，重启时浏览器会报「配置目录已被使用」。
_BROWSER_PROCESS_NAMES: dict[str, tuple[str, ...]] = {
    "msedge": ("msedge.exe", "msedge"),
    "chrome": ("chrome.exe", "chrome"),
}

# 控制台命令输出的解码方式：Windows 上 `tasklist` 走的是控制台代码页，
# 中文系统是 GBK/CP936——不显式给编码，subprocess 会按 UTF-8 解并抛错。
_CONSOLE_ENCODING = "mbcs" if sys.platform == "win32" else "utf-8"


def _list_browser_processes(names: tuple[str, ...]) -> list[dict[str, Any]]:
    """列出进程名命中 `names` 的进程（`[{"pid": int, "name": str}]`）。

    跨平台：Windows 用 `tasklist`，POSIX 用 `ps`。都不引入第三方依赖——`psutil`
    不在依赖里，为了一个「关闭浏览器」去加一个二进制依赖不划算。

    M35 起不再带 `startedAt`（启动时刻）：它唯一的消费者是 closeBrowser 的
    `launchedByUs` 水位筛选，该语义已删（维护者定案：直接杀指定浏览器的全部
    进程）。Windows 的 tasklist 本来就拿不到启动时间（恒记 0），POSIX 的
    etimes 换算随之删除。
    """
    if sys.platform == "win32":
        # 编码必须显式给：`tasklist` 在中文 Windows 上输出 GBK，按 UTF-8 解会抛
        # UnicodeDecodeError（且异常发生在 subprocess 的读线程里，表现为 stdout 为 None）。
        completed = subprocess.run(
            ["tasklist", "/FO", "CSV", "/NH"],
            capture_output=True, text=True, timeout=20, check=False,
            encoding=_CONSOLE_ENCODING, errors="replace",
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        rows: list[dict[str, Any]] = []
        wanted = {name.lower() for name in names}
        for line in completed.stdout.splitlines():
            cells = [cell.strip().strip('"') for cell in line.split('","')]
            if len(cells) < 2:
                continue
            image = cells[0].strip('"').lower()
            if image not in wanted:
                continue
            try:
                pid = int(cells[1])
            except ValueError:
                continue
            rows.append({"pid": pid, "name": image})
        return rows
    completed = subprocess.run(
        ["ps", "-eo", "pid=,comm="],
        capture_output=True, text=True, timeout=20, check=False,
    )
    rows = []
    wanted = {name.lower() for name in names}
    for line in completed.stdout.splitlines():
        parts = line.split(None, 1)
        if len(parts) < 2:
            continue
        try:
            pid = int(parts[0])
        except ValueError:
            continue
        command = parts[1].strip()
        base = command.rsplit("/", 1)[-1].lower()
        if base not in wanted and command.lower() not in wanted:
            continue
        rows.append({"pid": pid, "name": base})
    return rows


def _terminate_process(pid: int, force: bool) -> None:
    """终止一个进程：force=True 立即强杀；否则先请它正常退出。"""
    if sys.platform == "win32":
        command = ["taskkill", "/PID", str(pid), "/T"]
        if force:
            command.append("/F")
        subprocess.run(
            command, capture_output=True, timeout=30, check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return
    signal_number = signal.SIGKILL if force else signal.SIGTERM
    os.kill(pid, signal_number)


def _wait_processes_exit(pids: list[int], timeout_s: float) -> bool:
    """轮询等待 `pids` 全部退出；超时返回 False。

    存活探测**不能**用 `os.kill(pid, 0)`：Windows 上它会调 `TerminateProcess`，
    传信号 0 直接抛 `OSError [WinError 87] 参数错误`（POSIX 才有「信号 0 = 只探测」
    的语义）。Windows 侧改用 `OpenProcess` 拿句柄——拿不到句柄即进程已不存在。
    """
    deadline = time.monotonic() + max(timeout_s, 0.0)
    pending = {int(pid) for pid in pids if int(pid) > 0}
    while pending:
        pending = {pid for pid in pending if _process_alive(pid)}
        if not pending:
            return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.15)
    return True


def _process_alive(pid: int) -> bool:
    """进程是否仍存在（跨平台存活探测，不发送任何信号）。"""
    if sys.platform == "win32":
        import ctypes

        # PROCESS_QUERY_LIMITED_INFORMATION(0x1000)：权限要求最低的查询权限，
        # 足以判断「还在不在」，且对受保护进程也能拿到句柄。
        process_query_limited_information = 0x1000
        kernel32 = ctypes.windll.kernel32
        handle = kernel32.OpenProcess(process_query_limited_information, False, int(pid))
        if not handle:
            return False
        kernel32.CloseHandle(handle)
        return True
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:  # 存在但不属于我们 → 仍在
        return True
    return True


def session_bindings_from_scopes(
    scopes: Any,
) -> tuple[dict[str, str], dict[str, str], str | None]:
    """从 checkpoint 快照还原浏览器会话绑定（M21 跨进程续接）。

    返回 `(sessionId → tabId, sessionId → 浏览器实例, 最后活跃的 sessionId)`。

    快照里两处信息互补（写入点见 `_open_extension` 与 `browser.attach`）：
    - `effects`：`resource = "browser.session:<sid>"`；`details.tabId` 非空即绑定；
      `details.operation = "detach"` 表示会话已解绑（`browser.close`），不再还原；
    - `outputs.browserInstance`：会话所属浏览器实例，多实例并存时用于路由。
    """
    if not isinstance(scopes, dict):
        return {}, {}, None
    steps = scopes.get("steps")
    if not isinstance(steps, dict):
        return {}, {}, None

    tabs: dict[str, str] = {}
    hosts: dict[str, str] = {}
    last_sid: str | None = None
    for step in steps.values():
        if not isinstance(step, dict):
            continue
        outputs = step.get("outputs")
        if isinstance(outputs, dict):
            sid = outputs.get("sessionId")
            if isinstance(sid, str) and sid:
                last_sid = sid
                instance = outputs.get("browserInstance")
                if isinstance(instance, str) and instance:
                    hosts[sid] = instance
        for effect in step.get("effects") or []:
            if not isinstance(effect, dict):
                continue
            resource = effect.get("resource")
            if not isinstance(resource, str) or not resource.startswith(_SESSION_RESOURCE_PREFIX):
                continue
            sid = resource[len(_SESSION_RESOURCE_PREFIX):]
            if not sid:
                continue
            details = effect.get("details")
            details = details if isinstance(details, dict) else {}
            if str(details.get("operation") or "") == "detach":
                tabs.pop(sid, None)
                hosts.pop(sid, None)
                continue
            tab_id = details.get("tabId")
            if isinstance(tab_id, str) and tab_id:
                tabs[sid] = tab_id
    if last_sid is not None and last_sid not in tabs:
        last_sid = None
    return tabs, hosts, last_sid


def _ensure_scheme(url: str) -> str:
    stripped = url.strip()
    if not stripped:
        return url
    if _SCHEME_RE.match(stripped):
        return stripped
    return f"https://{stripped}"


def _as_number(value: Any) -> float:
    """数值归一：扩展回的几何量一律当 float，取不到/脏数据按 0.0（不因缺字段抛错）。"""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return 0.0
    return number if math.isfinite(number) else 0.0


def _scroll_position_value(direction: str, measure: str, metrics: dict[str, Any]) -> float:
    """「滚动条位置」的取值口径（对标影刀「获取滚动条位置」）。

    - `direction`：`vertical`（纵向，默认）/ `horizontal`（横向）——只决定取哪根轴；
    - `position`：`current`（当前位置，默认）/ `bottom`（底部位置）。

    **bottom 口径 = 可滚动内容总长**（`scrollHeight` / `scrollWidth`）：影刀原文是
    「底部位置：滚动条的底部位置，即滚动条的长度」，不是「最大滚动距离」
    （`scrollHeight - clientHeight`）。这是**刻意选定的口径**，改它等于改契约语义。

    扩展只如实上报 `scrollX/scrollY/scrollWidth/scrollHeight`（四条路径的唯一权威），
    轴向与口径的选取只在这里做一次——避免「扩展算一半、执行器算一半」的两套权威。
    """
    horizontal = str(direction) == "horizontal"
    if str(measure) == "bottom":
        return _as_number(metrics.get("scrollWidth" if horizontal else "scrollHeight"))
    return _as_number(metrics.get("scrollX" if horizontal else "scrollY"))


def _fallback_details(fallback: dict[str, Any] | None) -> dict[str, Any]:
    """元素自愈命中时，把「哪条候选救回来的」并进执行证据（便于事后归因）。"""
    return {"fallback": fallback} if fallback else {}


# 执行前预检（M28 S2）的稳定错误码：扩展侧 domOp 在返回值里带 `precheck`
_PRECHECK_CODES = (
    ErrorCode.ELEMENT_COVERED,
    ErrorCode.ELEMENT_DISABLED,
    ErrorCode.ELEMENT_NOT_VISIBLE,
)


def _describe_blocker(blocked_by: Any) -> str:
    """把扩展回的遮挡者描述拼成可读标签（tag#id.class，便于在 DevTools 里比对）。"""
    if not isinstance(blocked_by, dict):
        return str(blocked_by or "")
    return "".join(
        [
            str(blocked_by.get("tag") or ""),
            f"#{blocked_by['id']}" if blocked_by.get("id") else "",
            "." + ".".join(str(blocked_by.get("className") or "").split())
            if blocked_by.get("className")
            else "",
        ]
    )


def _precheck_result(
    payload: dict[str, Any], *, candidates_tried: int = 0
) -> CommandResult | None:
    """把扩展侧的执行前预检失败翻成 `CommandResult`；通过（或无 precheck）返回 None。

    预检失败的 `blockedBy`（谁挡住了）必须原样进入 details——「报错可定位」是这一
    切片的验收标准之一，只给一句「被遮挡」等于没报。
    """
    precheck = payload.get("precheck")
    if not isinstance(precheck, dict):
        return None
    code = str(precheck.get("code") or "")
    try:
        error_code = ErrorCode(code)
    except ValueError:
        return None
    details: dict[str, Any] = {"channel": "extension", "precheck": True}
    if payload.get("matchedCount") is not None:
        details["matchedCount"] = payload.get("matchedCount")
    details.update({k: v for k, v in precheck.items() if k not in ("code", "message")})
    if details.get("blockedBy") and not details.get("blockedByLabel"):
        details["blockedByLabel"] = _describe_blocker(details["blockedBy"])
    if candidates_tried:
        details["candidatesTried"] = candidates_tried
    return CommandResult.failure(
        error_code,
        str(precheck.get("message") or code),
        details=details,
    )


def _session_metrics(session: Any) -> ChannelMetrics | None:
    """取扩展会话上的通道度量器；测试桩没有该属性时返回 None（度量静默跳过）。"""
    metrics = getattr(session, "metrics", None)
    return metrics if isinstance(metrics, ChannelMetrics) else None


class PlaywrightExecutor(CommandExecutor):
    def __init__(self, ext_session=None, flow_dir: Path | None = None):
        # 自研扩展单通道：会话 = 用户真实浏览器里的一个标签页句柄
        self._ext = ext_session or ExtensionExecSession()
        self._ext_sessions: dict[str, str] = {}  # sessionId -> tabId
        # sessionId -> 宿主浏览器（创建会话时绑定），后续元素操作据此路由到正确浏览器实例
        self._ext_session_hosts: dict[str, str] = {}
        # 最近激活的会话：sessionId 可省略时按「最近激活 > 唯一会话」回退（同 desktop）
        self._last_session_id: str | None = None
        # 流程目录：元素自愈（M28 S1）据此反查本流程的元素资产（<flowDir>/elements/*.json）
        self._flow_dir = Path(flow_dir) if flow_dir else None
        self._element_assets_cache: tuple[float, dict[str, list[dict[str, Any]]]] | None = None

    # ---- 元素自愈：运行期按失败的 selector 反查元素资产候选（M28 S1） ----------
    @staticmethod
    def _normalize_selector(selector: str) -> str:
        """比较用归一化：折叠空白（资产里的 selector 与节点参数可能只差空格）。"""
        return " ".join(str(selector or "").split())

    def _element_candidates(self, selector: str) -> list[dict[str, Any]]:
        """按 selector 反查元素资产的备选候选（稳定性顺序）。

        契约（M28 S1 定案）：**不改命令参数、不写工作流文件**——候选仍以元素资产
        （`<flowDir>/elements/*.json`，M10 捕获时落盘）为单一事实来源，运行期用失败的
        selector 去反查取用；资产缺失/不匹配时行为与今天完全一致（不做任何猜测）。
        """
        if self._flow_dir is None:
            return []
        elements_dir = self._flow_dir / "elements"
        try:
            files = sorted(elements_dir.glob("*.json"))
        except OSError:
            return []
        if not files:
            return []
        try:
            stamp = max(path.stat().st_mtime for path in files)
        except OSError:
            return []
        cached = self._element_assets_cache
        if cached is None or cached[0] != stamp:
            index: dict[str, list[dict[str, Any]]] = {}
            for path in files:
                try:
                    document = json.loads(path.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    continue
                if not isinstance(document, dict):
                    continue
                raw_selector = document.get("selector")
                if not isinstance(raw_selector, dict):
                    continue
                css = raw_selector.get("css")
                candidates = raw_selector.get("candidates")
                if not isinstance(css, str) or not css:
                    continue
                if not isinstance(candidates, list):
                    continue
                usable = [
                    candidate
                    for candidate in candidates
                    if isinstance(candidate, dict)
                    and isinstance(candidate.get("selector"), str)
                    and candidate.get("selector")
                ]
                if usable:
                    # M52 S2：候选按「唯一优先、其次稳定」排序后落进索引——运行期自愈
                    # （``_page_call_with_fallback``）按此序逐个 try。排序引擎与桌面腿
                    # 共用 ``model.selector_ranking.rank_candidates``（只有一份权威）。
                    index[self._normalize_selector(css)] = rank_web_candidates(usable)
            self._element_assets_cache = (stamp, index)
        return self._element_assets_cache[1].get(self._normalize_selector(selector), [])

    async def _page_call_with_fallback(
        self,
        tab_id: str,
        selector: str,
        method: str,
        *,
        args: dict[str, Any],
        timeout_s: float,
        target_host: str,
    ) -> tuple[dict[str, Any], dict[str, Any] | None]:
        """先按 selector 定位；未命中或**命中多个**时按元素资产候选依次重试（元素自愈）。

        返回 `(payload, fallback)`；`fallback` 非空表示发生过候选救援，含所用候选与顺位
        （写进执行证据，便于事后判断「这次是哪条候选生效」）。

        M106 S5（影刀报告 §8 的运行期唯一性 Stats）：`matchedCount > 1` 不再当成
        唯一命中直接返回——先按候选顺序找「恰好一条命中」的写法；找不到时**不静默
        当唯一**，仍返回原 payload，但 fallback 里记 `resolved: False`，让执行证据
        如实暴露歧义。候选全部保留两条路径：偏好候选在前（S3）、其余在后。

        两处「不重试」的判定（M28 S2）：
        - 主选择器**命中但预检不过**（被遮挡/隐藏/禁用）→ 直接返回该 payload：元素找到了，
          按候选重试只会把「点错地方」换成「点到另一个元素」，比失败更危险。
        - 候选**命中但预检不过** → 继续试下一条候选（候选本就是为了绕开改版失效的定位）。
        候选全部未命中时返回最后一次 payload（调用方照旧报 ELEMENT_NOT_FOUND，并带上
        尝试过的候选数）。
        """
        payload = await asyncio.to_thread(
            self._ext.page_call, tab_id, selector, method,
            args=args, timeout_seconds=timeout_s, target_host=target_host,
        )
        count = int(payload.get("matchedCount") or 0)
        # ADR 0026 S4：元素对象直喂时 matchIndex 已明确指定命中集里的哪一项，
        # 组 selector 故意多命中（count>1）是合法状态——跳过唯一化自愈，
        # 否则候选救援会把"点第 i 个标题"换成"点唯一匹配的那一个"，静默点错。
        if "matchIndex" in args:
            return payload, None
        if count == 1:
            return payload, None
        not_unique = count > 1  # M106 S5：歧义也要走 Stats + 候选唯一化
        candidates = self._element_candidates(selector)
        last_precheck = payload
        for index, candidate in enumerate(candidates, start=1):
            candidate_selector = str(candidate["selector"])
            try:
                retry = await asyncio.to_thread(
                    self._ext.page_call, tab_id, candidate_selector, method,
                    args=args, timeout_seconds=timeout_s, target_host=target_host,
                )
            except ExtensionChannelError as exc:
                # 候选命中了但预检失败：换下一条候选（「不唯一」时换个更稳的定位）
                if exc.code in _PRECHECK_CODES:
                    last_precheck = {
                        "matchedCount": 1,
                        "precheck": {"code": exc.code, "message": str(exc), **exc.details},
                    }
                    continue
                raise
            retry_count = int(retry.get("matchedCount") or 0)
            # 唯一性救援只接受「恰好一条」：候选自己还歧义就继续找下一条，
            # 不能把主选择器的歧义换成候选的歧义还当成功。
            if retry_count != 1 and not_unique:
                continue
            if retry_count > 0:
                if isinstance(retry.get("precheck"), dict):
                    last_precheck = retry
                    continue
                return retry, {
                    "mainSelector": selector,
                    "usedSelector": candidate_selector,
                    "kind": candidate.get("kind"),
                    "index": index,
                    "candidateCount": len(candidates),
                    **({"reason": "not-unique"} if not_unique else {}),
                }
        if not_unique:
            # 歧义没救回来：行为照旧（不凭空报新错误码），但证据必须说出来。
            return payload, {
                "mainSelector": selector,
                "usedSelector": "",
                "kind": None,
                "index": 0,
                "candidateCount": len(candidates),
                "reason": "not-unique",
                "resolved": False,
                "matchedCount": count,
            }
        return last_precheck, None

    async def execute(
        self, invocation: CommandInvocation, cancellation: asyncio.Event
    ) -> CommandResult:
        """命令边界（M28 S4）：把本步的扩展通道往返数与耗时并进执行证据。

        度量在**这一步**内累计（进入即 `reset()`），随 `diagnostics` 落进
        `scopes.steps.<node>.diagnostics` 与 checkpoint，形成「每步往返数 + 耗时」
        基线；将来任何改动让某条命令的往返数悄悄上升（例如无意中多打一次探测、
        自愈候选退化成逐条重试），都能从运行证据里直接看出来，不必靠肉眼比对代码。

        只统计**真走过通道**的命令：一步里往返数为 0（纯参数校验失败、关闭会话等
        不需要扩展的路径）就不写这段，免得证据里全是空壳。
        """
        metrics = _session_metrics(self._ext)
        if metrics is not None:
            metrics.reset()
        # S3 横幅元数据：把「谁在跑、跑到哪个节点」挂到扩展通道，页内浮层展示。
        # 只放中文流程名/节点名与 run_id，不放 URL/选择器；测试桩无 client 时跳过。
        client = getattr(self._ext, "client", None)
        op_meta = {
            "flow": invocation.flow_name,
            "node": invocation.node_name,
            "session": invocation.run_id,
        }
        had_meta = hasattr(client, "op_meta") if client is not None else False
        previous_meta = getattr(client, "op_meta", None) if had_meta else None
        if client is not None:
            client.op_meta = op_meta
        # perf_counter（非 monotonic）：Windows 上 monotonic 的粒度约 15.6ms，比一步
        # 命令还粗——用它计时会把常见命令记成 0ms，度量直接失去意义。
        started = time.perf_counter()
        try:
            result = await self._execute_command(invocation, cancellation)
        finally:
            # 无论成败都还原，避免后续步骤借用本步的元数据。
            if client is not None:
                if had_meta:
                    client.op_meta = previous_meta
                else:
                    try:
                        del client.op_meta
                    except AttributeError:
                        pass
        if metrics is None or not metrics.round_trips:
            return result
        step_ms = (time.perf_counter() - started) * 1000.0
        # 合并而不是覆盖：navigate 自己已经写了 durationMs
        return result.model_copy(
            update={
                "diagnostics": {
                    **result.diagnostics,
                    "extension": metrics.as_diagnostics(step_ms=step_ms),
                }
            }
        )

    def _expand_element_input(self, command: str, inputs: dict[str, Any]) -> str | None:
        """把 ElementValue 参数展开成 selector/sessionId/_matchIndex；返回错误文案或 None。

        ADR 0026 S4：**只有声明了 `element` 参数的命令**才消费它（click/getText）——
        按命令字面量分支读取，既让参数消费门禁能按命令切片识别，也避免把
        "任意命令塞 element" 静默放过。

        展开规则**不在这里复制一份**：调用 `model.element_value.expand_element_inputs`
        （运行期 schema 校验前走同一函数）。两份实现分叉过一次就会出现「编排器认 element、
        执行器不认」的半截契约——这比没有实现更难查。

        ★ 编排器路径下 `element` 已被同一函数展开过（selector 已写回），这里是**幂等重放**：
        只补 `_matchIndex`（运行期不能在校验前写它，`additionalProperties: false` 会拒绝）。
        """
        element_value = None
        # ADR 0026 / S7.2：逐条命令字面量分支（不是 `in (...)` 元组）——
        # check_param_consumption 按命令切片识别，元组 membership 对它隐形。
        if command == "browser.click":
            element_value = inputs.get("element")
        elif command == "browser.getText":
            element_value = inputs.get("element")
        elif command == "browser.hover":
            element_value = inputs.get("element")
        elif command == "browser.setValue":
            element_value = inputs.get("element")
        elif command == "browser.setAttribute":
            element_value = inputs.get("element")
        if element_value is None:
            return None
        index, error = expand_element_inputs(element_value, inputs)
        if error is not None:
            return error
        inputs["_matchIndex"] = index
        return None

    async def _execute_command(
        self, invocation: CommandInvocation, cancellation: asyncio.Event
    ) -> CommandResult:
        if cancellation.is_set():
            return CommandResult(status="cancelled")
        # 与 execute() 的度量同源：perf_counter 才有 Windows 上的亚毫秒分辨率
        started = time.perf_counter()
        command = invocation.command_id
        inputs = dict(invocation.inputs)
        # ADR 0026 S4：元素对象（ElementValue）直喂——从循环项解包出 selector + index，
        # 覆盖会话与选择器，并把 index 注入 `_matchIndex` 供 page.call 按位置取项。
        element_error = self._expand_element_input(command, inputs)
        if element_error is not None:
            return CommandResult.failure(ErrorCode.INVALID_INPUT, element_error)
        try:
            explicit = str(inputs.get("sessionId") or "")
            # attach/listPages 不依赖已有会话：直接进扩展通道（会话缺失时不得被会话门拦下）
            if command in _NO_SESSION_COMMANDS:
                return await self._execute_extension(
                    command, invocation, inputs, "", started, cancellation
                )
            # 打开网页（action=goto）且尚无会话 → 在用户真实浏览器里新建标签页会话
            if (
                command == "browser.navigate"
                and str(inputs.get("action") or "goto") == "goto"
                and (not explicit or explicit not in self._ext_sessions)
            ):
                if not inputs.get("url"):
                    return CommandResult.failure(
                        ErrorCode.INVALID_INPUT, "url is required when action=goto"
                    )
                return await self._open_extension(invocation, inputs, started)
            # 其余命令（含既有会话上的 navigate goto/back/forward/reload）走扩展会话；
            # sessionId 可省略：显式指定 > 最近激活 > 唯一会话（缺省会话解析，与 desktop 同口径）
            ext_session_id = resolve_session_id(
                explicit, self._ext_sessions, self._last_session_id
            )
            if ext_session_id and ext_session_id in self._ext_sessions:
                self._last_session_id = ext_session_id
                return await self._execute_extension(
                    command, invocation, inputs, ext_session_id, started, cancellation
                )
            # 无有效扩展会话：优先给「扩展离线」的可操作错误，其次报「缺少会话」
            offline = await self._extension_preflight(inputs)
            if offline is not None:
                return offline
            return CommandResult.failure(
                ErrorCode.EXECUTOR_FAILED,
                f"browser 命令 {command} 缺少有效会话：请先执行 browser.navigate 打开网页，"
                "并确保自研扩展在线。",
                details={
                    "requiredField": "sessionId",
                    "sessionId": explicit or None,
                },
            )
        except ExtensionChannelError as exc:
            return self._ext_channel_failure(exc)
    def _ext_offline_result(self) -> CommandResult:
        """扩展通道离线：给出可照着做的排查步骤（不白等 timeoutMs）。"""
        hint = (
            "请依次确认 ① 目标浏览器（Chrome/Edge）已打开；② 扩展已加载并启用"
            "（edge://extensions 或 chrome://extensions 里点「重新加载」）；"
            "③ devserver 正在运行且扩展指向的端口一致"
        )
        return CommandResult.failure(
            ErrorCode.EXECUTOR_FAILED,
            f"浏览器执行通道当前离线：没有检测到浏览器里的自研插件在轮询命令。{hint}。"
            "浏览器执行已统一收敛到自研扩展单通道，请确认扩展已安装并启用。",
            details={"reason": "channel_offline"},
        )

    async def _extension_preflight(self, inputs: dict[str, Any]) -> CommandResult | None:
        """扩展通道前置检查：扩展必须在线（离线立即失败，不白等整段命令超时）。

        为什么必须前置：扩展通道的命令是「入队等扩展来领」，扩展不在线时命令会在队列里
        躺满 timeoutMs（默认 30s）才以 TIMEOUT 返回。用户看到的现象只是「执行后没有打开
        浏览器」，完全无从判断是插件没装、浏览器没开。这里提前 <1s 给出可操作的失败原因。
        """
        try:
            status = await asyncio.to_thread(self._ext.status)
        except Exception:  # noqa: BLE001 - 探测失败一律按离线处理
            status = {"online": False}
        if status.get("online"):
            return None
        return self._ext_offline_result()

    async def _fresh_hosts(self) -> list[str]:
        """获取当前在线浏览器清单（非缓存，供自启后轮询）。"""
        try:
            status = await asyncio.to_thread(self._ext.client.status)
        except Exception:  # noqa: BLE001 - 探测失败一律按离线处理
            status = {}
        hosts = status.get("hosts")
        return [str(h) for h in hosts] if isinstance(hosts, list) else []

    async def _is_any_extension_active(self) -> bool:
        """近窗口内是否有任意浏览器插件在轮询（含 SW 休眠中的活跃宿主）。"""
        try:
            status = await asyncio.to_thread(self._ext.client.status)
        except Exception:  # noqa: BLE001 - 探测失败一律视为无活跃宿主
            return False
        if status.get("online"):
            return True
        hosts = status.get("hosts")
        return isinstance(hosts, list) and bool(hosts)

    async def _create(
        self, url: str, timeout_s: float, target_host: str | None,
        timeout_ms: int | None = None,
    ) -> dict[str, Any] | CommandResult:
        """发一次 tabs.create；通道错误收敛为可读 CommandResult（含失败）。"""
        try:
            return await asyncio.to_thread(
                self._ext.tabs_create, url,
                timeout_ms=timeout_ms,
                timeout_seconds=timeout_s, target_host=target_host,
            )
        except ExtensionChannelError as exc:
            return self._ext_channel_failure(exc)

    async def _launch_then_create(
        self, target_host: str, inputs: dict[str, Any], url: str, timeout_s: float
    ) -> dict[str, Any] | CommandResult:
        """裸拉起目标浏览器 → 等待插件上线 → tabs.create 创建标签页。

        设计（维护者定案）：拉起**不带 URL**，目标页一律由 tabs.create 创建——
        创建即返回 tabId，程序创建的标签页地址栏不聚焦，也不需要任何「探测哪个
        标签页是我们的」逻辑。冷启动时浏览器自己打开的默认启动页（空白 NTP 或
        恢复的上次会话）**原样保留、不导航也不关闭**（与影刀一致：那是「指令
        以外的操作」，发生在用户眼前观感差；且绝不动用户已有页面）。
        """
        launched = await self._launch_target(target_host, inputs)
        if isinstance(launched, CommandResult):
            return launched
        return await self._create(
            url, timeout_s, target_host,
            timeout_ms=int(inputs.get("timeoutMs", 30_000)),
        )

    async def _open_with_launch(
        self, target_host: str | None, inputs: dict[str, Any], url: str, timeout_s: float
    ) -> dict[str, Any] | CommandResult:
        """命令级驱动地创建标签页：直接把 tabs.create 入队由目标插件领取。

        不用 hosts「在线窗口」预判放弃（插件 MV3 SW 休眠约 30s，窗口判在线/离线会抖动）。
        分两条路：
        - 完全无插件在跑（online False）→ 无对象可唤醒，直接离线失败或拉起浏览器（不空等）。
        - 有活跃宿主（其中可能有闲置到休眠的目标插件）→ 命令入队等其领取，等待覆盖 SW
          唤醒周期；只有确实无人领取（TIMEOUT）且指定了 browserType 才拉起后重试一次。
        """
        if not await self._is_any_extension_active():
            if not target_host:
                return self._ext_offline_result()
            return await self._launch_then_create(target_host, inputs, url, timeout_s)
        first_wait = max(timeout_s, _EXT_SW_WAKE_SECONDS)
        try:
            return await asyncio.to_thread(
                self._ext.tabs_create, url,
                timeout_ms=int(inputs.get("timeoutMs", 30_000)),
                timeout_seconds=first_wait, target_host=target_host,
            )
        except ExtensionChannelError as exc:
            # 仅「无人领取（超时）或目标不在线」才值得尝试拉起；其它错误原样上抛
            if exc.code not in ("TIMEOUT", "TARGET_HOST_OFFLINE"):
                return self._ext_channel_failure(exc)
        if not target_host:
            return self._ext_offline_result()
        return await self._launch_then_create(target_host, inputs, url, timeout_s)

    async def _launch_target(
        self, target_host: str, inputs: dict[str, Any]
    ) -> CommandResult | None:
        """裸拉起目标浏览器（不带 URL）并等待其插件上线；成功返回 None，否则返回可操作报错。

        不带 URL 的原因：目标页统一由拉起后的 tabs.create 创建（创建即返回 tabId、
        地址栏不聚焦）；浏览器冷启动自己打开的启动页原样保留（与影刀一致），
        不做任何「指令以外的操作」。
        """
        browser = target_host
        command_line_args = inputs.get("commandLineArgs")
        if not isinstance(command_line_args, list):
            command_line_args = []
        argv_extra = [str(a) for a in command_line_args if isinstance(a, str)]
        # 是否显式走了独立用户数据目录（临时注入插件），决定拉起失败后如何引导
        isolated_dir = any(a.startswith("--user-data-dir") for a in argv_extra)
        extension_dir = find_extension_dir()
        try:
            await asyncio.to_thread(
                launch_browser, browser, None,
                extension_dir=extension_dir, argv_extra=argv_extra,
            )
        except BrowserLaunchError as exc:
            return CommandResult.failure(
                ErrorCode.EXECUTOR_FAILED,
                f"目标浏览器 {browser} 离线且自动拉起失败：{exc}",
                details={"reason": "browser_launch_failed", "browser": browser},
            )
        # 拉起后轮询目标浏览器上线。窗口必须覆盖 MV3 最慢唤醒路径：浏览器
        # 已在运行时，扩展 service worker 处于休眠，靠 chrome.alarms 兜底
        # 重拉（平台最小间隔 30s）——15s 的窗口会系统性错过这种场景。
        if await self._wait_target_online(browser, _EXT_SW_WAKE_SECONDS):
            return None
        if isolated_dir:
            msg = (
                f"已用独立目录临时拉起 {browser}，但在限时内仍未检测到其自研插件上线。"
                "请确认 ①--user-data-dir=<目录> 可写；②自研扩展已被注入（--load-extension 生效）；"
                "③扩展通道宿主端口与插件一致（默认 127.0.0.1:8765）。"
            )
        else:
            msg = (
                f"已尝试自动拉起 {browser}（默认配置），但在限时内未检测到其自研插件在线。"
                "若该浏览器已装自研插件，多为扩展后台休眠唤醒慢——直接重试一次通常即可；"
                "否则需在目标浏览器默认配置里预装并启用自研插件："
                f"打开 edge://extensions 或 chrome://extensions，开启「开发者模式」加载扩展目录；"
                "或在本指令「命令行参数」里传 --user-data-dir=<独立目录> 以独立目录临时加载插件。"
            )
        return CommandResult.failure(
            ErrorCode.EXECUTOR_FAILED,
            msg,
            details={
                "reason": "browser_launch_no_host",
                "browser": browser,
                "isolatedDir": isolated_dir,
            },
        )

    async def _wait_target_online(self, target: str, timeout_s: float) -> bool:
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            if target in await self._fresh_hosts():
                return True
            await asyncio.sleep(0.4)
        return False

    async def _open_extension(
        self, invocation: CommandInvocation, inputs: dict[str, Any], started: float
    ) -> CommandResult:
        """打开网页（扩展通道）= 在目标浏览器里新建标签页；目标浏览器离线时先自动拉起。"""
        url = _ensure_scheme(str(inputs["url"]))
        timeout_s = int(inputs.get("timeoutMs", 30_000)) / 1000.0
        target_host = str(inputs.get("browserType") or "").strip().lower() or None
        # 命令级驱动：把 tabs.create 入队由目标插件领取（含等待 SW 唤醒），
        # 命令确实无人领取且指定了 browserType 时才自动拉起新浏览器。
        opened = await self._open_with_launch(target_host, inputs, url, timeout_s)
        if isinstance(opened, CommandResult):
            return opened
        on_timeout = str(inputs.get("onTimeout") or "error").strip().lower()
        # 页面未在 timeoutMs 内加载完成时，按影刀「加载超时后执行」策略处理：
        # stop=停止网页加载并继续；error（默认）=视为加载超时失败，走引擎错误处理。
        if bool(opened.get("timedOut")):
            if on_timeout == "stop":
                await asyncio.to_thread(
                    self._ext.stop_loading, str(opened.get("tabId") or ""),
                    target_host=target_host,
                )
            else:
                return CommandResult.failure(
                    ErrorCode.TIMEOUT,
                    f"页面加载超时（timeoutMs={int(inputs.get('timeoutMs', 30_000))}ms）："
                    "网页未在限时内加载完成。可设「加载超时后」为停止网页加载，或调大 timeoutMs。",
                    details={"reason": "navigate_load_timeout", "url": url},
                )
        session_id = str(uuid.uuid4())
        tab_id = str(opened.get("tabId") or "")
        self._ext_sessions[session_id] = tab_id
        self._last_session_id = session_id  # 新建即激活：后续省略 sessionId 的命令默认作用于此
        # 绑定会话所属实例：优先取「实际创建该标签页的浏览器实例」的 instanceId（由 Hub 补带），
        # 拿不到才回退浏览器名（browserType / 自动）；后续元素操作按实例精确路由。
        instance_id = str(opened.get("instanceId") or "") or ""
        self._ext_session_hosts[session_id] = instance_id or (target_host or "")
        browser_type = str(inputs.get("browserType") or "").strip().lower() or "msedge"
        final_url = str(opened.get("url") or url)
        return CommandResult.success(
            outputs={
                "sessionId": session_id,
                "url": final_url,
                "resourceType": "webPage",
                "browserInstance": instance_id or None,
                "browserType": browser_type,
                "tabId": tab_id,
            },
            effects=[
                EffectRecord.committed(
                    invocation,
                    kind=EffectKind.SESSION,
                    resource=f"browser.session:{session_id}",
                    details={
                        "operation": "navigate",
                        "transport": "extension",
                        "tabId": tab_id,
                        "url": final_url,
                    },
                )
            ],
            diagnostics={"durationMs": int((time.perf_counter() - started) * 1000)},
        )

    async def _execute_extension(
        self,
        command: str,
        invocation: CommandInvocation,
        inputs: dict[str, Any],
        session_id: str,
        started: float,
        cancellation: asyncio.Event,
    ) -> CommandResult:
        """扩展会话内的命令执行（Phase 1 命令集）。"""
        tab_id = self._ext_sessions.get(session_id, "")
        selector = str(inputs.get("selector") or "")
        timeout_s = int(inputs.get("timeoutMs", 30_000)) / 1000.0
        # 无会话命令（attach/listPages）不带会话：resource 退化到浏览器级标签页
        resource = f"browser.session:{session_id}" if session_id else "browser.tabs"
        # 会话所属浏览器：后续每个 tab/浏览器级操作都路由到它，多浏览器并存时不串台
        host = self._ext_session_hosts.get(session_id, "")
        try:
            if command == "browser.close":
                # 扩展会话的「关闭」= 解绑：用户浏览器里的标签页留给用户，不代关
                # M29 S3：manifest 不再声明 `forceKill`/`ignoreUnload`——我们不拥有用户的浏览器
                # 进程（也没有它的句柄），`chrome.tabs.remove` 本身也不弹 beforeunload 对话框，
                # 两个参数在单通道下没有对应物。缺口（关标签页/终止进程）见 BACKLOG，属独立命令。
                self._ext_sessions.pop(session_id, None)
                self._ext_session_hosts.pop(session_id, None)
                if self._last_session_id == session_id:
                    self._last_session_id = None
                return self._ext_success(
                    invocation, EffectKind.SESSION, resource, {"operation": "detach"},
                    outputs={},
                )
            if command == "browser.closeTabs":
                # 关标签页（M32 S1）：tabIds 显式列表 / all=当前窗口全部，二者互斥。
                # 为什么是独立命令而不是 browser.close 的参数：`close` 是**会话生命周期**
                # 命令（解绑，资源语义是 session），关标签是**对用户浏览器的破坏性操作**
                # （会动到用户自己开的页面）——两者的风险等级与 effect 种类都不同，
                # 混在一个命令里会让「关闭会话」这种无害操作带上关页面的杀伤力。
                tab_ids = inputs.get("tabIds")
                close_all = bool(inputs.get("all"))
                # M37：None = 未指定，不进 args——缺省语义由扩展兜底（!== false 视为
                # true），与 all/windowId 同款「显式给才转发」风格，避免双份默认值漂移。
                ignore_before_unload = inputs.get("ignoreBeforeUnload")
                if tab_ids is not None and not isinstance(tab_ids, list):
                    return CommandResult.failure(
                        ErrorCode.INVALID_INPUT,
                        "tabIds 必须是整数数组（取 browser.listPages 返回的 index 对应 tabId）。",
                        details={"field": "tabIds", "receivedType": type(tab_ids).__name__},
                    )
                if bool(tab_ids) == close_all:
                    return CommandResult.failure(
                        ErrorCode.INVALID_INPUT,
                        "tabIds 与 all 必须二选一：要么给 tabIds 列表指定要关的标签页，"
                        "要么 all=true 关闭当前窗口所有标签页（含用户自己打开的）。",
                        details={
                            "field": "tabIds/all",
                            "tabIdsProvided": bool(tab_ids),
                            "all": close_all,
                        },
                    )
                parsed_tab_ids: list[int] | None = None
                if tab_ids:
                    try:
                        parsed_tab_ids = [int(tab_id) for tab_id in tab_ids]
                    except (TypeError, ValueError):
                        return CommandResult.failure(
                            ErrorCode.INVALID_INPUT,
                            "tabIds 必须是整数数组"
                            "（取 browser.listPages 返回的 index 对应 tabId）。",
                            details={"field": "tabIds"},
                        )
                payload = await asyncio.to_thread(
                    self._ext.tabs_close_many,
                    tab_ids=parsed_tab_ids,
                    close_all=close_all,
                    ignore_before_unload=ignore_before_unload,
                    timeout_seconds=timeout_s,
                    target_host=host,
                )
                closed = [int(t) for t in (payload.get("closedTabIds") or [])]
                failed = [int(t) for t in (payload.get("failedTabIds") or [])]
                # 关掉的就是当前会话所属标签页 → 会话随之失效，主动解绑免得后续步骤
                # 拿着一个死 tabId 去操作（报 TIMEOUT 而不是「页面已关闭」）。
                try:
                    current_tab_id = int(tab_id) if tab_id else None
                except (TypeError, ValueError):
                    current_tab_id = None
                if current_tab_id is not None and current_tab_id in closed:
                    self._ext_sessions.pop(session_id, None)
                    self._ext_session_hosts.pop(session_id, None)
                    if self._last_session_id == session_id:
                        self._last_session_id = None
                return self._ext_success(
                    invocation, EffectKind.UNSAFE_WRITE,
                    f"browser.session:{session_id}" if session_id else "browser.tabs",
                    {
                        "operation": "closeTabs",
                        "transport": "extension",
                        "scope": "all" if close_all else "tabIds",
                        "ignoreBeforeUnload": (
                            True if ignore_before_unload is None else bool(ignore_before_unload)
                        ),
                        "closedCount": len(closed),
                        "failedCount": len(failed),
                    },
                    outputs={
                        "closedCount": len(closed),
                        "closedTabIds": closed,
                        "failedTabIds": failed,
                    },
                )
            if command == "browser.closeBrowser":
                return await self._close_browser(
                    invocation, inputs, timeout_s, host
                )
            # 关闭（解绑）不依赖扩展在线；其余命令前先确认扩展还在轮询，
            # 否则会白等 timeoutMs（默认 30s）才报 TIMEOUT。
            offline = await self._extension_preflight(inputs)
            if offline is not None:
                return offline
            if command == "browser.navigate":
                action = str(inputs.get("action") or "goto")
                timeout_ms = int(inputs.get("timeoutMs", 30_000))
                if action == "goto":
                    result = await asyncio.to_thread(
                        self._ext.tabs_navigate, tab_id, str(inputs["url"]),
                        timeout_ms=timeout_ms,
                        timeout_seconds=timeout_s, target_host=host,
                    )
                else:
                    result = await asyncio.to_thread(
                        self._ext.tabs_history, tab_id, action,
                        timeout_ms=timeout_ms,
                        timeout_seconds=timeout_s, target_host=host,
                    )
                final_url = str(result.get("url") or "")
                # 已有会话路径同样要按 onTimeout 处置加载超时（此前只在新标签页
                # 路径做，换会话导航会静默吞掉 timedOut——M38 S4.4 补齐对称性）。
                if bool(result.get("timedOut")):
                    on_timeout = str(inputs.get("onTimeout") or "error").strip().lower()
                    if on_timeout == "stop":
                        await asyncio.to_thread(
                            self._ext.stop_loading, tab_id, target_host=host,
                        )
                    else:
                        return CommandResult.failure(
                            ErrorCode.TIMEOUT,
                            f"页面加载超时（timeoutMs={timeout_ms}ms）："
                            "网页未在限时内加载完成。可设「加载超时后」为停止网页加载，"
                            "或调大 timeoutMs。",
                            details={"reason": "navigate_load_timeout", "url": final_url},
                        )
                return self._ext_success(
                    invocation, EffectKind.SESSION, resource,
                    {"operation": action, "transport": "extension", "url": final_url},
                    outputs={
                        "sessionId": session_id, "url": final_url, "resourceType": "webPage"
                    },
                )
            if command == "browser.listPages":
                tabs = await asyncio.to_thread(self._ext.tabs_list, timeout_seconds=timeout_s)
                pages = [
                    {
                        "index": index,
                        "url": str(tab.get("url") or ""),
                        "title": str(tab.get("title") or ""),
                    }
                    for index, tab in enumerate(tabs)
                ]
                return self._ext_success(
                    invocation, EffectKind.READ, resource,
                    {"operation": "listPages", "count": len(pages)},
                    outputs={"pages": pages, "count": len(pages)},
                )
            if command == "browser.attach":
                match_by = str(inputs.get("matchBy") or "url")
                pattern = str(inputs.get("pattern") or "")
                use_regex = bool(inputs.get("useRegex", False))
                if match_by != "active" and not pattern:
                    return CommandResult.failure(
                        ErrorCode.INVALID_INPUT,
                        "attach 按 url 或 title 匹配时必须提供 pattern",
                        details={"field": "pattern", "matchBy": match_by},
                    )
                matched = await asyncio.to_thread(self._match_ext_tab, inputs, timeout_s)
                if matched is None:
                    return self._ext_not_found(inputs)
                new_session = str(uuid.uuid4())
                new_tab = str(matched.get("id") or "")
                self._ext_sessions[new_session] = new_tab
                self._ext_session_hosts[new_session] = ""  # attach 页签所在浏览器未知，按任意路由
                self._last_session_id = new_session  # 附着即激活
                matched_url = str(matched.get("url") or "")
                return self._ext_success(
                    invocation, EffectKind.SESSION, f"browser.session:{new_session}",
                    {
                        "operation": "attach",
                        "matchBy": match_by,
                        "useRegex": use_regex,
                        "tabId": new_tab,
                        "url": matched_url,
                    },
                    outputs={
                        "sessionId": new_session,
                        "url": matched_url,
                        "resourceType": "webPage",
                    },
                )
            if command == "browser.executeScript":
                script = str(inputs["script"])
                script_args = list(inputs.get("args") or [])
                raw_world = str(inputs.get("executionWorld") or "MAIN").strip().upper()
                exec_world = "ISOLATED" if raw_world == "ISOLATED" else "MAIN"
                target_selector = str(inputs.get("selector") or "")
                payload = await asyncio.to_thread(
                    self._ext.page_eval, tab_id, script,
                    args=script_args,
                    world=exec_world if exec_world != "MAIN" else None,
                    selector=target_selector or None,
                    timeout_seconds=timeout_s, target_host=host,
                )
                if target_selector and (
                    payload.get("elementNotFound")
                    or ("matchedCount" in payload and int(payload.get("matchedCount") or 0) == 0)
                ):
                    return self._ext_not_found(
                        inputs,
                        candidates_tried=len(self._element_candidates(target_selector)),
                    )
                result_value = payload.get("result")
                return self._ext_success(
                    invocation, EffectKind.UNSAFE_WRITE, resource + ":script",
                    {"operation": "executeScript", "executionWorld": exec_world},
                    outputs={"result": result_value, "sessionId": session_id},
                    value=result_value,
                )
            if command == "browser.getText":
                info_type = str(inputs.get("infoType") or "text")
                # M53：新增两个参数（对标影刀「获取元素信息」的「获取元素属性」与
                # 「智能识别并补充地址前缀」）。**必须在命令分支内按字面量读取**——
                # `.harness/scripts/check_param_consumption.py` 只认命令分支里的字面量键。
                attribute_name = str(inputs.get("attributeName") or "")
                complete_url_prefix = bool(inputs.get("completeUrlPrefix", False))
                get_text_args = {
                    "infoType": info_type,
                    "attributeName": attribute_name,
                    "completeUrlPrefix": complete_url_prefix,
                }
                # ADR 0026 S4：ElementValue 直喂时指定命中集里的第 i 项
                if "_matchIndex" in inputs:
                    get_text_args["matchIndex"] = inputs["_matchIndex"]
                payload, fallback = await self._page_call_with_fallback(
                    tab_id, selector, "getText",
                    args=get_text_args,
                    timeout_s=timeout_s, target_host=host,
                )
                precheck = _precheck_result(payload)
                if precheck is not None:
                    return precheck
                count = int(payload.get("matchedCount") or 0)
                if count == 0:
                    return self._ext_not_found(
                        inputs,
                        candidates_tried=len(self._element_candidates(selector)),
                    )
                value = payload.get("result")
                return self._ext_success(
                    invocation, EffectKind.READ, resource + f":selector:{selector}",
                    {
                        "operation": "getText",
                        "infoType": info_type,
                        "attributeName": attribute_name,
                        "completeUrlPrefix": complete_url_prefix,
                        "matchedCount": count,
                        **_fallback_details(fallback),
                    },
                    outputs={"value": "" if value is None else str(value)},
                    value=value,
                )
            if command == "browser.waitFor":
                return await self._ext_wait_for(
                    invocation, inputs, session_id, tab_id, selector,
                    timeout_s, host, cancellation,
                )
            return await self._ext_phase_d(
                command, invocation, inputs, session_id, tab_id, selector, timeout_s, host
            )
        except ExtensionChannelError as exc:
            return self._ext_channel_failure(exc)

    async def _ext_page_command(
        self,
        command: str,
        invocation: CommandInvocation,
        inputs: dict[str, Any],
        session_id: str,
        tab_id: str,
        selector: str,
        timeout_s: float,
        target_host: str,
    ) -> CommandResult:
        # CDP 真事件点击走独立通道（M107 第 2 层）：事件由浏览器生成，不经页面 dispatchEvent
        #
        # ★ 这里刻意写成**两层 if**而不是 `command == "browser.click" and cdp`：
        # `check_error_contract` 的 `_command_names` 只认裸 `Compare` 的 `if` 测试，
        # `and` 会构成 BoolOp、整条分支对它隐形 ⇒ `EXTENSION_OUTDATED` 的声明面从此
        # 无人校验（那条门禁的 docstring 里把这种形状记为已知盲区）。嵌套后字面量
        # 仍是裸比较、分支体也被整棵收集。
        if command == "browser.click":
            if _injection_mode(inputs) == "cdp":
                # ★ 版本对账**故意内联**在这里，不抽 helper：抽走后 ErrorCode 归属会落到
                # 公共函数，`check_error_contract` 切不到 `EXTENSION_OUTDATED`，manifest
                # 的 errors 声明就没人守了（负向验证实测过：删声明门禁仍绿）。
                ext_version = await asyncio.to_thread(self._ext.ext_version, target_host)
                if _ext_outdated(ext_version):
                    return CommandResult.failure(
                        ErrorCode.EXTENSION_OUTDATED,
                        _outdated_message(target_host, ext_version),
                        details={
                            "channel": "extension",
                            "browser": target_host,
                            "extVersion": ext_version,
                            "requiredVersion": _CDP_REQUIRED,
                            "reason": "extension_outdated",
                        },
                    )
                return await self._ext_cdp_click(
                    invocation, inputs, session_id, tab_id, selector, timeout_s, target_host,
                )
        if command == "browser.hover":
            if _injection_mode(inputs) == "cdp":
                # 同上：对账内联，保证错误契约门禁能把它归到 browser.hover
                ext_version = await asyncio.to_thread(self._ext.ext_version, target_host)
                if _ext_outdated(ext_version):
                    return CommandResult.failure(
                        ErrorCode.EXTENSION_OUTDATED,
                        _outdated_message(target_host, ext_version),
                        details={
                            "channel": "extension",
                            "browser": target_host,
                            "extVersion": ext_version,
                            "requiredVersion": _CDP_REQUIRED,
                            "reason": "extension_outdated",
                        },
                    )
                return await self._ext_cdp_hover(
                    invocation, inputs, session_id, tab_id, selector, timeout_s, target_host,
                )
        method = _EXT_PAGE_METHODS[command]
        resource = f"browser.session:{session_id}:selector:{selector}"
        payload, fallback = await self._page_call_with_fallback(
            tab_id, selector, method,
            args=self._ext_method_args(command, inputs),
            timeout_s=timeout_s, target_host=target_host,
        )
        count = int(payload.get("matchedCount") or 0)
        # 预检失败优先于「0 命中」判定：元素被遮挡/隐藏/禁用时扩展回的是带 precheck 的
        # payload（matchedCount 仍 > 0），必须按具体原因报错而不是静默继续。
        precheck = _precheck_result(
            payload, candidates_tried=len(self._element_candidates(selector))
        )
        if precheck is not None:
            return precheck
        if command != "browser.scroll" and count == 0:
            if payload.get("targetMissing"):
                return CommandResult.failure(
                    ErrorCode.ELEMENT_NOT_FOUND,
                    "Target drop element did not match",
                    details={"targetSelector": inputs.get("targetSelector"), "matchedCount": 0},
                )
            return self._ext_not_found(
                inputs,
                candidates_tried=len(self._element_candidates(selector)),
            )
        # 扩展显式拒绝（如 clipboard 粘贴注入未被接受，或 verifyInput 回读校验失败）：如实失败
        if payload.get("inputRejected"):
            reason = (
                "input_verify_failed"
                if payload.get("inputVerifyFailed")
                else "input_mode_not_accepted"
            )
            return CommandResult.failure(
                ErrorCode.EXECUTOR_FAILED,
                str(payload.get("message") or "输入未被元素接受"),
                details={"reason": reason},
            )
        await self._post_delay(inputs)
        if command == "browser.scroll":
            scroll_y = payload.get("result")
            return self._ext_success(
                invocation, EffectKind.UNSAFE_WRITE, resource,
                {"operation": "scroll", "scrollY": scroll_y},
                outputs={"scrollY": float(scroll_y or 0)},
            )
        if command == "browser.check":
            return self._ext_success(
                invocation, EffectKind.UNSAFE_WRITE, resource,
                {"operation": "check", "matchedCount": count, **_fallback_details(fallback)},
                outputs={"checked": bool(payload.get("result")), "matchedCount": count},
            )
        # 指针/键盘类原语（click/input/select/hover）统一 unsafe-write：hover 会触发页面
        # mouseover 处理器，同样不可安全重放——必须与各自 manifest 的 effect.kind 严格一致
        return self._ext_success(
            invocation, EffectKind.UNSAFE_WRITE, resource,
            {
                "operation": command.rsplit(".", 1)[-1],
                "matchedCount": count,
                **_fallback_details(fallback),
            },
            outputs={"matchedCount": count, "sessionId": session_id},
        )

    async def _ext_cdp_hover(
        self,
        invocation: CommandInvocation,
        inputs: dict[str, Any],
        session_id: str,
        tab_id: str,
        selector: str,
        timeout_s: float,
        target_host: str,
    ) -> CommandResult:
        """`browser.hover` + `injection=cdp`：只派发 mouseMoved 真事件。

        与 dom 通道（mouseover/mouseenter/mousemove 合成事件）的区别是
        `isTrusted=true` 且能触发 CSS `:hover`——用于「先悬停展开、再点击」的编排。
        坐标仍取页面侧 `actionPoint`，与点击同源（同一遮挡预检口径）。
        """
        args = {
            "clickPosition": inputs.get("clickPosition") or "center",
        }
        payload, fallback = await self._cdp_hover_with_fallback(
            tab_id, selector, args=args, timeout_s=timeout_s, target_host=target_host
        )
        candidates_tried = len(self._element_candidates(selector))
        precheck = _precheck_result(payload, candidates_tried=candidates_tried)
        if precheck is not None:
            return precheck
        count = int(payload.get("matchedCount") or 0)
        if count == 0:
            return self._ext_not_found(inputs, candidates_tried=candidates_tried)
        await self._post_delay(inputs)
        result = payload.get("result") or {}
        return self._ext_success(
            invocation, EffectKind.UNSAFE_WRITE,
            f"browser.session:{session_id}:selector:{selector}",
            {
                "operation": "hover",
                "injection": "cdp",
                "matchedCount": count,
                "point": {"x": result.get("x"), "y": result.get("y")},
                "cdpVersion": result.get("cdpVersion"),
                **_fallback_details(fallback),
            },
            outputs={"matchedCount": count, "sessionId": session_id},
        )

    async def _cdp_hover_with_fallback(
        self,
        tab_id: str,
        selector: str,
        *,
        args: dict[str, Any],
        timeout_s: float,
        target_host: str,
    ) -> tuple[dict[str, Any], dict[str, Any] | None]:
        """CDP 悬停的元素自愈：与 `_cdp_click_with_fallback` 同语义。"""
        payload = await asyncio.to_thread(
            self._ext.cdp_hover, tab_id, selector,
            args=args, timeout_seconds=timeout_s, target_host=target_host,
        )
        if int(payload.get("matchedCount") or 0) > 0:
            return payload, None
        candidates = self._element_candidates(selector)
        last_precheck = payload
        for index, candidate in enumerate(candidates, start=1):
            candidate_selector = str(candidate["selector"])
            try:
                retry = await asyncio.to_thread(
                    self._ext.cdp_hover, tab_id, candidate_selector,
                    args=args, timeout_seconds=timeout_s, target_host=target_host,
                )
            except ExtensionChannelError as exc:
                if exc.code in _PRECHECK_CODES:
                    last_precheck = {
                        "matchedCount": 1,
                        "precheck": {"code": exc.code, "message": str(exc), **exc.details},
                    }
                    continue
                raise
            if int(retry.get("matchedCount") or 0) > 0:
                if isinstance(retry.get("precheck"), dict):
                    last_precheck = retry
                    continue
                return retry, {
                    "mainSelector": selector,
                    "usedSelector": candidate_selector,
                    "kind": candidate.get("kind"),
                    "index": index,
                    "candidateCount": len(candidates),
                }
        return last_precheck, None

    async def _ext_cdp_click(
        self,
        invocation: CommandInvocation,
        inputs: dict[str, Any],
        session_id: str,
        tab_id: str,
        selector: str,
        timeout_s: float,
        target_host: str,
    ) -> CommandResult:
        """`injection=cdp`：经 chrome.debugger 派发真事件（``isTrusted=true``）。

        元素自愈与预检口径与 dom 通道一致：主选择器预检不过就直接报（元素已经找到了，
        换候选只会把「点错地方」换成「点到另一个元素」）；主选择器未命中才按候选重试。

        `simulateHuman` 在这里不生效——CDP 派发的本来就是完整真事件链
        （mouseMoved → mousePressed → mouseReleased），没有「最短路径」可走。

        版本对账不在这里做：`ErrorCode.EXTENSION_OUTDATED` 的返回点必须留在
        `_ext_page_command` 的 `command == "browser.click"` 分支里，否则
        `check_error_contract` 看不见它（见那边的注释）。
        """
        args: dict[str, Any] = {
            "clickPosition": inputs.get("clickPosition") or "center",
            "button": inputs.get("button") or "left",
            "clickType": inputs.get("clickType") or "single",
            "modifiers": inputs.get("modifiers") or [],
            # 拟人参数：默认值与 manifest 严格一致（before / 0 / true）。
            # detachAfter 是布尔值，**不能**用 `or True` 兜底——显式 false 会被吞掉。
            "hoverMode": inputs.get("hoverMode") or "before",
            "pressDelayMs": inputs.get("pressDelayMs", 0),
            "detachAfter": (
                inputs["detachAfter"] if inputs.get("detachAfter") is not None else True
            ),
        }
        offset_x = int(inputs.get("offsetX") or 0)
        offset_y = int(inputs.get("offsetY") or 0)
        if offset_x != 0:
            args["offsetX"] = offset_x
        if offset_y != 0:
            args["offsetY"] = offset_y
        payload, fallback = await self._cdp_click_with_fallback(
            tab_id, selector, args=args, timeout_s=timeout_s, target_host=target_host
        )
        candidates_tried = len(self._element_candidates(selector))
        precheck = _precheck_result(payload, candidates_tried=candidates_tried)
        if precheck is not None:
            return precheck
        count = int(payload.get("matchedCount") or 0)
        if count == 0:
            return self._ext_not_found(inputs, candidates_tried=candidates_tried)
        await self._post_delay(inputs)
        result = payload.get("result") or {}
        return self._ext_success(
            invocation, EffectKind.UNSAFE_WRITE,
            f"browser.session:{session_id}:selector:{selector}",
            {
                "operation": "click",
                "injection": "cdp",
                "matchedCount": count,
                "point": {"x": result.get("x"), "y": result.get("y")},
                "dispatched": result.get("dispatched"),
                "cdpVersion": result.get("cdpVersion"),
                # 回显实际生效的 hover 决策：扩展未重载时 hoverMode 会被忽略，
                # 日志里看到 hoverFirst=true 就能立刻定位「参数没到扩展」。
                "hoverFirst": result.get("hoverFirst"),
                **_fallback_details(fallback),
            },
            outputs={"matchedCount": count, "sessionId": session_id},
        )

    async def _cdp_click_with_fallback(
        self,
        tab_id: str,
        selector: str,
        *,
        args: dict[str, Any],
        timeout_s: float,
        target_host: str,
    ) -> tuple[dict[str, Any], dict[str, Any] | None]:
        """CDP 点击的元素自愈：与 `_page_call_with_fallback` 同语义，只是换了通道。"""
        payload = await asyncio.to_thread(
            self._ext.cdp_click, tab_id, selector,
            args=args, timeout_seconds=timeout_s, target_host=target_host,
        )
        if int(payload.get("matchedCount") or 0) > 0:
            return payload, None
        candidates = self._element_candidates(selector)
        last_precheck = payload
        for index, candidate in enumerate(candidates, start=1):
            candidate_selector = str(candidate["selector"])
            try:
                retry = await asyncio.to_thread(
                    self._ext.cdp_click, tab_id, candidate_selector,
                    args=args, timeout_seconds=timeout_s, target_host=target_host,
                )
            except ExtensionChannelError as exc:
                # 候选命中了但预检失败：换下一条（与 dom 通道同一处理）
                if exc.code in _PRECHECK_CODES:
                    last_precheck = {
                        "matchedCount": 1,
                        "precheck": {"code": exc.code, "message": str(exc), **exc.details},
                    }
                    continue
                raise
            if int(retry.get("matchedCount") or 0) > 0:
                if isinstance(retry.get("precheck"), dict):
                    last_precheck = retry
                    continue
                return retry, {
                    "mainSelector": selector,
                    "usedSelector": candidate_selector,
                    "kind": candidate.get("kind"),
                    "index": index,
                    "candidateCount": len(candidates),
                }
        return last_precheck, None

    async def _ext_phase_d(
        self,
        command: str,
        invocation: CommandInvocation,
        inputs: dict[str, Any],
        session_id: str,
        tab_id: str,
        selector: str,
        timeout_s: float,
        target_host: str,
    ) -> CommandResult:
        """阶段 D：扩展补齐命令路由（DOM 读取/写入原语 + cookie + 浏览器级原语）。

        原 13 条（_EXT_PAGE_METHODS）仍复用 _ext_page_command；未实现的 upload/download/
        handleDialog 落「该能力扩展暂未实现」的显式错误（保留 manifest 字段，不硬失败）。
        """
        if command in _EXT_PAGE_METHODS:
            return await self._ext_page_command(
                command, invocation, inputs, session_id, tab_id, selector,
                timeout_s, target_host,
            )
        resource = f"browser.session:{session_id}"
        # -- DOM 读取/写入原语（page.call） -----------------------------------
        page_methods = {
            "browser.queryAll": ("queryAll", EffectKind.READ),
            # ADR 0026：元素对象列表复用 queryAll 的 page.call 取命中列表，
            # 执行器把它包装成 ElementValue[]（不碰扩展、不 bump EXT_BUILD）。
            "browser.getElements": ("queryAll", EffectKind.READ),
            "browser.pressKey": ("pressKey", EffectKind.UNSAFE_WRITE),
            "browser.getPosition": ("getPosition", EffectKind.READ),
            "browser.getScrollPosition": ("getScrollPosition", EffectKind.READ),
            "browser.getSelectOptions": ("getSelectOptions", EffectKind.READ),
            "browser.setValue": ("setValue", EffectKind.UNSAFE_WRITE),
            "browser.setAttribute": ("setAttribute", EffectKind.UNSAFE_WRITE),
            "browser.drag": ("drag", EffectKind.UNSAFE_WRITE),
            "browser.dataScraping": ("dataScraping", EffectKind.READ),
        }
        if command in page_methods:
            method, effect = page_methods[command]
            # M28 S2：drag 也走自愈 + 预检那条路（S1 遗留的「drag 定位另起 page.call」）。
            # drag 的源元素同样会「改版失效」和「被遮挡」，与 click/input 同理；
            # 目标元素（targetSelector）由扩展侧按参数直接取，不在这一层的自愈范围内。
            if command == "browser.drag":
                drag_target = str(inputs.get("targetSelector") or "")
                drag_ox = inputs.get("offsetX")
                drag_oy = inputs.get("offsetY")
                if not drag_target and drag_ox is None and drag_oy is None:
                    return CommandResult.failure(
                        ErrorCode.INVALID_INPUT,
                        "browser.drag 需要提供 targetSelector 或 offsetX/offsetY",
                        details={"field": "targetSelector"},
                    )
                payload, fallback = await self._page_call_with_fallback(
                    tab_id, selector, method,
                    args=self._phase_d_method_args(command, inputs),
                    timeout_s=timeout_s, target_host=target_host,
                )
            else:
                fallback = None
                payload = await asyncio.to_thread(
                    self._ext.page_call, tab_id, selector, method,
                    args=self._phase_d_method_args(command, inputs),
                    timeout_seconds=timeout_s, target_host=target_host,
                )
            precheck = _precheck_result(
                payload, candidates_tried=len(self._element_candidates(selector))
            )
            if precheck is not None:
                return precheck
            count = int(payload.get("matchedCount") or 0)
            if count == 0:
                if payload.get("targetMissing"):
                    return CommandResult.failure(
                        ErrorCode.ELEMENT_NOT_FOUND,
                        "Target drop element did not match",
                        details={"targetSelector": inputs.get("targetSelector"), "matchedCount": 0},
                    )
                return self._ext_not_found(inputs)
            result = payload.get("result")
            op = command.rsplit(".", 1)[-1]
            if command == "browser.queryAll":
                items = [str(v) for v in result] if isinstance(result, list) else []
                return self._ext_success(
                    invocation, effect, resource + f":selector:{selector}",
                    {"operation": op, "matchedCount": count},
                    outputs={"items": items, "count": count},
                )
            if command == "browser.getElements":
                # ADR 0026 S3：把命中集展开成 ElementValue[]——每项携带会话身份 +
                # 组 selector + 位置索引。扩展只回命中列表（queryAll），元素对象在此构造。
                # count>1 是合法状态（组 selector 故意多命中），故走直连 page.call，
                # 不经唯一化 fallback（与 queryAll 同一条路径）。
                matched = [str(v) for v in result] if isinstance(result, list) else []
                elements = [
                    make_element_value(
                        session_id=session_id, selector=selector, index=i, matched_count=count
                    )
                    for i in range(len(matched))
                ]
                return self._ext_success(
                    invocation, effect, resource + f":selector:{selector}",
                    {"operation": op, "matchedCount": count},
                    outputs={"elements": elements, "count": count},
                )
            if command == "browser.pressKey":
                return self._ext_success(
                    invocation, effect, resource + f":selector:{selector}",
                    {"operation": op, "matchedCount": count, "keys": inputs.get("keys")},
                    outputs={"matchedCount": count},
                )
            if command == "browser.dataScraping":
                rows = result if isinstance(result, list) else []
                return self._ext_success(
                    invocation, effect, resource + f":selector:{selector}",
                    {"operation": op, "matchedCount": count, "rowCount": len(rows)},
                    outputs={"rows": rows, "rowCount": len(rows), "sessionId": session_id},
                )
            if command == "browser.getPosition":
                # M53：扩展只回带 x/y/width/height（`getBoundingClientRect` 的四个原始量），
                # 右边距/底部边距/中心点由这里派生——影刀「获取元素位置」的八项输出
                # （左边距、右边距、顶部边距、底部边距、中心点横坐标、中心点纵坐标、宽、高）。
                # 坐标基准 = **浏览器页面左上角**（客户区域）；「相对屏幕左上角」未支持
                # （已知欠账）。
                box = dict(result) if isinstance(result, dict) else {}
                pos_x = _as_number(box.get("x"))
                pos_y = _as_number(box.get("y"))
                size_w = _as_number(box.get("width"))
                size_h = _as_number(box.get("height"))
                return self._ext_success(
                    invocation, effect, resource + f":selector:{selector}",
                    {"operation": op, "matchedCount": count},
                    outputs={
                        "x": pos_x,
                        "y": pos_y,
                        "width": size_w,
                        "height": size_h,
                        "right": pos_x + size_w,
                        "bottom": pos_y + size_h,
                        "centerX": pos_x + size_w / 2,
                        "centerY": pos_y + size_h / 2,
                    },
                )
            if command == "browser.getScrollPosition":
                # M53：`direction`/`position` 只在这里读一次（命令分支内按字面量读，
                # 参数消费门禁要求如此）。scrollX/scrollY 恒按各自轴返回，**不受两个新参数影响**
                # ——旧流程读这两个键的行为逐字节不变。
                pos = dict(result) if isinstance(result, dict) else {}
                direction = str(inputs.get("direction") or "vertical")
                measure = str(inputs.get("position") or "current")
                return self._ext_success(
                    invocation, effect, resource + f":selector:{selector}",
                    {
                        "operation": op,
                        "direction": direction,
                        "position": measure,
                        "matchedCount": count,
                    },
                    outputs={
                        "scrollX": _as_number(pos.get("scrollX")),
                        "scrollY": _as_number(pos.get("scrollY")),
                        "scrollPosition": _scroll_position_value(direction, measure, pos),
                    },
                )
            if command == "browser.getSelectOptions":
                data = dict(result) if isinstance(result, dict) else {}
                options = data.get("options") if isinstance(data.get("options"), list) else []
                return self._ext_success(
                    invocation, effect, resource + f":selector:{selector}",
                    {"operation": op, "matchedCount": count},
                    outputs={"options": options, "count": int(data.get("count") or len(options))},
                )
            # outputs 与 manifest 严格对齐：setValue/setAttribute 只声明 matchedCount；
            # drag 与 click/input/select 同属指针类原语，manifest 额外声明回带 sessionId。
            outputs: dict[str, Any] = {"matchedCount": count}
            if command == "browser.drag":
                outputs["sessionId"] = session_id
            return self._ext_success(
                invocation, effect, resource + f":selector:{selector}",
                {"operation": op, "matchedCount": count, **_fallback_details(fallback)},
                outputs=outputs,
            )
        # -- Cookie（chrome.cookies，作用域 url 由扩展按 tab 当前页推导） -------
        # M29 S2：这一段此前有两个「声明了不生效」——
        # (1) `cookieGetAll` 的 `name`/`domain`/`path` 过滤器一个都没转发（浏览器作用域全量返回）；
        # (2) 四个命令都没把会话绑定的 `tabId` 传给扩展，于是 `tabUrl(undefined)` → `""`，
        #     `chrome.cookies.get/set/remove` 拿着空 url 调 API（拿不到作用域 URL）。
        if command == "browser.cookieGetAll":
            # 逐个显式取值（而不是循环一个 tuple）：静态门禁 `check_param_consumption.py` 按
            # 字面量判定「声明的参数是否真被消费」，用循环变量会让它看不见——那就等于把漂移藏回去。
            filters: dict[str, str] = {}
            if inputs.get("name"):
                filters["name"] = str(inputs["name"])
            if inputs.get("domain"):
                filters["domain"] = str(inputs["domain"])
            if inputs.get("path"):
                filters["path"] = str(inputs["path"])
            cookies = await asyncio.to_thread(
                self._ext.cookies_get_all, filters=filters or None, tab_id=tab_id,
                timeout_seconds=timeout_s, target_host=target_host,
            )
            return self._ext_success(
                invocation, EffectKind.READ, resource,
                {"operation": "cookieGetAll", "count": len(cookies), "filters": sorted(filters)},
                outputs={"cookies": cookies, "count": len(cookies)},
            )
        if command == "browser.cookieGet":
            value = await asyncio.to_thread(
                self._ext.cookies_get, str(inputs["name"]), tab_id=tab_id,
                timeout_seconds=timeout_s, target_host=target_host,
            )
            return self._ext_success(
                invocation, EffectKind.READ, resource,
                {"operation": "cookieGet", "name": inputs.get("name")},
                outputs={"value": value if value is not None else ""},
            )
        if command == "browser.cookieSet":
            count = await asyncio.to_thread(
                self._ext.cookies_set, list(inputs.get("cookies") or []), tab_id=tab_id,
                timeout_seconds=timeout_s, target_host=target_host,
            )
            return self._ext_success(
                invocation, EffectKind.IDEMPOTENT_WRITE, resource,
                {"operation": "cookieSet", "count": count},
                outputs={"count": count},
            )
        if command == "browser.cookieRemove":
            await asyncio.to_thread(
                self._ext.cookies_remove, str(inputs.get("name") or ""), tab_id=tab_id,
                timeout_seconds=timeout_s, target_host=target_host,
            )
            return self._ext_success(
                invocation, EffectKind.UNSAFE_WRITE, resource,
                {"operation": "cookieRemove"},
                outputs={"sessionId": session_id},
            )
        # -- 浏览器级原语 ------------------------------------------------------
        if command == "browser.stopLoading":
            await asyncio.to_thread(
                self._ext.stop_loading, tab_id,
                timeout_seconds=timeout_s, target_host=target_host,
            )
            return self._ext_success(
                invocation, EffectKind.UNSAFE_WRITE, resource,
                {"operation": "stopLoading"},
            )
        if command == "browser.waitLoad":
            await asyncio.to_thread(
                self._ext.wait_load, tab_id,
                timeout_ms=int(inputs.get("timeoutMs", 30_000)),
                timeout_seconds=timeout_s, target_host=target_host,
            )
            return self._ext_success(
                invocation, EffectKind.READ, resource,
                {"operation": "waitLoad"},
            )
        if command == "browser.screenshot":
            save_path = str(inputs["savePath"])
            area = str(inputs.get("area") or "viewport").strip()
            if area not in ("viewport", "element", "fullPage"):
                area = "viewport"
            shot_selector = str(inputs.get("selector") or "")
            shot_timeout_raw = inputs.get("timeoutMs")
            if shot_timeout_raw is not None:
                timeout_s = max(0.1, int(shot_timeout_raw) / 1000.0)
            if area == "element" and not shot_selector:
                return CommandResult.failure(
                    ErrorCode.INVALID_INPUT,
                    "browser.screenshot 在 area=element 时必须提供 selector",
                    details={"field": "selector", "area": area},
                )
            result = await asyncio.to_thread(
                self._ext.screenshot, tab_id,
                area=area if area != "viewport" else None,
                selector=shot_selector or None,
                timeout_seconds=timeout_s, target_host=target_host,
            )
            if (
                area == "element"
                and shot_selector
                and "matchedCount" in result
                and int(result.get("matchedCount") or 0) == 0
            ):
                return self._ext_not_found(
                    inputs,
                    candidates_tried=len(self._element_candidates(shot_selector)),
                )
            tiles = result.get("tiles")
            if area == "fullPage" and isinstance(tiles, list) and tiles:
                raw = await asyncio.to_thread(
                    self._stitch_screenshot_tiles,
                    tiles,
                    int(result.get("totalHeight") or 0),
                    int(result.get("viewportWidth") or 0),
                    int(result.get("viewportHeight") or 0),
                )
            else:
                raw = self._decode_data_url(str(result.get("dataUrl") or ""))
                if raw and area == "element" and isinstance(result.get("crop"), dict):
                    raw = await asyncio.to_thread(
                        self._crop_screenshot,
                        raw,
                        result["crop"],
                        result.get("viewport") if isinstance(result.get("viewport"), dict) else {},
                    )
            if not raw:
                return CommandResult.failure(
                    ErrorCode.EXECUTOR_FAILED,
                    "screenshot: 扩展未返回有效截图数据",
                    details={"channel": "extension", "area": area},
                )
            file_path = await asyncio.to_thread(self._write_screenshot, save_path, raw)
            # effect 必须与 manifest 声明严格一致（orchestrator 校验 kinds 相等）：
            # screenshot 的 effect.kind = idempotent-write（同 savePath 重放覆盖同一文件）
            return self._ext_success(
                invocation, EffectKind.IDEMPOTENT_WRITE, resource + ":screenshot",
                {"operation": "screenshot", "area": area, "filePath": file_path},
                outputs={"filePath": file_path},
            )
        if command == "browser.getDetails":
            info_type = str(inputs.get("infoType") or "url").strip()
            if info_type not in ("url", "title", "html", "text"):
                info_type = "url"
            details_timeout = inputs.get("timeoutMs")
            if details_timeout is not None:
                timeout_s = max(0.1, int(details_timeout) / 1000.0)
            payload = await asyncio.to_thread(
                self._ext.tabs_details, tab_id,
                info_type=info_type, timeout_seconds=timeout_s, target_host=target_host,
            )
            value = str(payload.get("value") or "")
            return self._ext_success(
                invocation, EffectKind.READ, resource + ":details",
                {"operation": "getDetails", "infoType": info_type},
                outputs={"value": value, "sessionId": session_id},
                value=value,
            )
        if command == "browser.upload":
            upload_sel = str(inputs.get("selector") or "")
            raw_files = inputs.get("files") or []
            upload_timeout = inputs.get("timeoutMs")
            if upload_timeout is not None:
                timeout_s = max(0.1, int(upload_timeout) / 1000.0)
            if not upload_sel or not isinstance(raw_files, list) or not raw_files:
                return CommandResult.failure(
                    ErrorCode.INVALID_INPUT,
                    "browser.upload 需要非空 selector 与 files 文件路径列表",
                    details={"field": "files"},
                )
            resolved_files: list[str] = []
            for raw_item in raw_files:
                item_str = str(raw_item or "").strip()
                if not item_str:
                    return CommandResult.failure(
                        ErrorCode.INVALID_INPUT,
                        "browser.upload 的 files 列表包含空路径",
                        details={"field": "files"},
                    )
                resolved = await asyncio.to_thread(
                    lambda item_str=item_str: Path(item_str).expanduser().resolve()
                )
                if not await asyncio.to_thread(resolved.is_file):
                    return CommandResult.failure(
                        ErrorCode.INVALID_INPUT,
                        f"上传文件不存在或不是常规文件：{resolved}",
                        details={"field": "files", "path": str(resolved)},
                    )
                resolved_files.append(str(resolved))
            # 版本对账保留内联（与 click/hover 同口径，保证 check_error_contract 扫得到）
            ext_version = await asyncio.to_thread(self._ext.ext_version, target_host)
            if _ext_outdated(ext_version):
                return CommandResult.failure(
                    ErrorCode.EXTENSION_OUTDATED,
                    _outdated_message(target_host, ext_version),
                    details={
                        "channel": "extension",
                        "browser": target_host,
                        "extVersion": ext_version,
                        "requiredVersion": _CDP_REQUIRED,
                        "reason": "extension_outdated",
                    },
                )
            payload, fallback = await self._cdp_upload_with_fallback(
                tab_id, upload_sel, resolved_files,
                timeout_s=timeout_s, target_host=target_host,
            )
            candidates_tried = len(self._element_candidates(upload_sel))
            precheck = _precheck_result(payload, candidates_tried=candidates_tried)
            if precheck is not None:
                return precheck
            count = int(payload.get("matchedCount") or 0)
            if count == 0:
                return self._ext_not_found(inputs, candidates_tried=candidates_tried)
            if payload.get("inputRejected"):
                return CommandResult.failure(
                    ErrorCode.EXECUTOR_FAILED,
                    str(payload.get("message") or "目标元素不接受文件上传"),
                    details={"reason": "upload_target_not_file_input"},
                )
            return self._ext_success(
                invocation, EffectKind.UNSAFE_WRITE, resource + f":upload:{upload_sel}",
                {
                    "operation": "upload",
                    "fileCount": len(resolved_files),
                    "matchedCount": count,
                    **_fallback_details(fallback),
                },
                outputs={"matchedCount": count, "sessionId": session_id},
            )
        if command == "browser.download":
            save_dir_raw = str(inputs.get("saveDir") or "").strip()
            if not save_dir_raw:
                return CommandResult.failure(
                    ErrorCode.INVALID_INPUT,
                    "browser.download 需要提供保存目录 saveDir",
                    details={"field": "saveDir"},
                )
            dl_url = str(inputs.get("url") or "").strip() or None
            dl_selector = str(inputs.get("selector") or "").strip() or None
            custom_filename = str(inputs.get("filename") or "").strip()
            overwrite = bool(inputs.get("overwrite", True))
            dl_timeout_raw = inputs.get("timeoutMs")
            dl_timeout_ms = int(dl_timeout_raw) if dl_timeout_raw is not None else 60_000
            timeout_s = max(timeout_s, dl_timeout_ms / 1000.0 + 2.0)
            payload = await asyncio.to_thread(
                self._ext.downloads_save, tab_id,
                url=dl_url, selector=dl_selector,
                timeout_ms=dl_timeout_ms, timeout_seconds=timeout_s, target_host=target_host,
            )
            if dl_selector:
                precheck = _precheck_result(
                    payload, candidates_tried=len(self._element_candidates(dl_selector)),
                )
                if precheck is not None:
                    return precheck
                if "matchedCount" in payload and int(payload.get("matchedCount") or 0) == 0:
                    return self._ext_not_found(
                        inputs, candidates_tried=len(self._element_candidates(dl_selector)),
                    )
            final_path = await asyncio.to_thread(
                self._finalize_download_path,
                save_dir_raw,
                str(payload.get("filename") or payload.get("filePath") or ""),
                custom_filename,
                overwrite,
            )
            if not final_path:
                return CommandResult.failure(
                    ErrorCode.EXECUTOR_FAILED,
                    "download: 扩展未返回有效下载文件名",
                    details={"channel": "extension"},
                )
            return self._ext_success(
                invocation, EffectKind.UNSAFE_WRITE, resource + ":download",
                {
                    "operation": "download",
                    "filePath": final_path,
                    "url": payload.get("url") or dl_url,
                },
                outputs={"filePath": final_path},
            )
        if command == "browser.handleDialog":
            action = str(inputs.get("action") or "accept").strip().lower()
            if action not in ("accept", "dismiss"):
                action = "accept"
            prompt_text = inputs.get("promptText")
            dialog_timeout_raw = inputs.get("timeoutMs")
            dialog_timeout_ms = (
                int(dialog_timeout_raw) if dialog_timeout_raw is not None else 10_000
            )
            timeout_s = max(timeout_s, dialog_timeout_ms / 1000.0 + 2.0)
            ext_version = await asyncio.to_thread(self._ext.ext_version, target_host)
            if _ext_outdated(ext_version):
                return CommandResult.failure(
                    ErrorCode.EXTENSION_OUTDATED,
                    _outdated_message(target_host, ext_version),
                    details={
                        "channel": "extension",
                        "browser": target_host,
                        "extVersion": ext_version,
                        "requiredVersion": _CDP_REQUIRED,
                        "reason": "extension_outdated",
                    },
                )
            payload = (
                await asyncio.to_thread(
                    self._ext.cdp_handle_dialog, tab_id,
                    action=action,
                    prompt_text=None if prompt_text is None else str(prompt_text),
                    timeout_ms=dialog_timeout_ms,
                    timeout_seconds=timeout_s,
                    target_host=target_host,
                )
                or {}
            )
            msg = str(payload.get("message") or "")
            dialog_type = str(payload.get("dialogType") or "")
            return self._ext_success(
                invocation, EffectKind.UNSAFE_WRITE, resource + ":dialog",
                {"operation": "handleDialog", "action": action, "dialogType": dialog_type},
                outputs={
                    "handled": bool(payload.get("handled", True)),
                    "message": msg,
                    "dialogType": dialog_type,
                },
            )
        if command == "browser.startMonitorNetwork":
            mon_url = str(inputs.get("url") or "")
            use_wildcard = bool(inputs.get("useWildcard", False))
            res_type = str(inputs.get("resourceType") or "All")
            max_entries = int(inputs.get("maxEntries") or 200)
            ext_version = await asyncio.to_thread(self._ext.ext_version, target_host)
            if _ext_outdated(ext_version):
                return CommandResult.failure(
                    ErrorCode.EXTENSION_OUTDATED,
                    _outdated_message(target_host, ext_version),
                    details={
                        "channel": "extension",
                        "browser": target_host,
                        "extVersion": ext_version,
                        "requiredVersion": _CDP_REQUIRED,
                        "reason": "extension_outdated",
                    },
                )
            await asyncio.to_thread(
                self._ext.network_start, tab_id,
                url=mon_url, use_wildcard=use_wildcard,
                resource_type=res_type, max_entries=max_entries,
                timeout_seconds=timeout_s, target_host=target_host,
            )
            return self._ext_success(
                invocation, EffectKind.SESSION, resource + ":network",
                {"operation": "startMonitorNetwork", "url": mon_url, "resourceType": res_type},
                outputs={"sessionId": session_id},
            )
        if command == "browser.getResponses":
            res_url = str(inputs.get("url") or "")
            use_wildcard = bool(inputs.get("useWildcard", False))
            res_type = str(inputs.get("resourceType") or "All")
            clear_after = bool(inputs.get("clearAfterRead", False))
            res_timeout = inputs.get("timeoutMs")
            if res_timeout is not None:
                timeout_s = max(0.1, int(res_timeout) / 1000.0)
            payload = await asyncio.to_thread(
                self._ext.network_get_responses, tab_id,
                url=res_url, use_wildcard=use_wildcard,
                resource_type=res_type, clear_after_read=clear_after,
                timeout_seconds=timeout_s, target_host=target_host,
            )
            items = list(payload.get("responses") or [])
            return self._ext_success(
                invocation, EffectKind.READ, resource + ":network",
                {"operation": "getResponses", "count": len(items), "clearAfterRead": clear_after},
                outputs={"responses": items, "count": len(items), "sessionId": session_id},
                value=items,
            )
        if command == "browser.stopMonitorNetwork":
            await asyncio.to_thread(
                self._ext.network_stop, tab_id,
                timeout_seconds=timeout_s, target_host=target_host,
            )
            return self._ext_success(
                invocation, EffectKind.SESSION, resource + ":network",
                {"operation": "stopMonitorNetwork"},
                outputs={"sessionId": session_id},
            )
        return CommandResult.failure(
            ErrorCode.COMMAND_NOT_FOUND,
            f"Unsupported command on extension channel: {command}",
        )

    async def _cdp_upload_with_fallback(
        self,
        tab_id: str,
        selector: str,
        files: list[str],
        *,
        timeout_s: float,
        target_host: str,
    ) -> tuple[dict[str, Any], dict[str, Any] | None]:
        """CDP 文件上传的元素自愈：主选择器未命中时按候选重试。"""
        payload = await asyncio.to_thread(
            self._ext.cdp_upload, tab_id, selector, files,
            timeout_seconds=timeout_s, target_host=target_host,
        )
        if int(payload.get("matchedCount") or 0) > 0:
            return payload, None
        candidates = self._element_candidates(selector)
        last_precheck = payload
        for index, candidate in enumerate(candidates, start=1):
            candidate_selector = str(candidate["selector"])
            try:
                retry = await asyncio.to_thread(
                    self._ext.cdp_upload, tab_id, candidate_selector, files,
                    timeout_seconds=timeout_s, target_host=target_host,
                )
            except ExtensionChannelError as exc:
                if exc.code in _PRECHECK_CODES:
                    last_precheck = {
                        "matchedCount": 1,
                        "precheck": {"code": exc.code, "message": str(exc), **exc.details},
                    }
                    continue
                raise
            if int(retry.get("matchedCount") or 0) > 0:
                if isinstance(retry.get("precheck"), dict):
                    last_precheck = retry
                    continue
                return retry, {
                    "mainSelector": selector,
                    "usedSelector": candidate_selector,
                    "kind": candidate.get("kind"),
                    "index": index,
                    "candidateCount": len(candidates),
                }
        return last_precheck, None

    @staticmethod
    def _finalize_download_path(
        save_dir_raw: str,
        raw_downloaded: str,
        custom_filename: str,
        overwrite: bool,
    ) -> str:
        """将浏览器默认下载目录下的真实文件落位到用户指定的 saveDir。"""
        if not raw_downloaded.strip():
            return ""
        src = Path(raw_downloaded).expanduser()
        save_dir = Path(save_dir_raw).expanduser()
        target_name = custom_filename or src.name
        if not target_name:
            return ""
        dest = save_dir / target_name
        if src.is_file():
            save_dir.mkdir(parents=True, exist_ok=True)
            if not overwrite and dest.exists() and dest.resolve() != src.resolve():
                stem, suffix = dest.stem, dest.suffix
                idx = 1
                while dest.exists():
                    dest = save_dir / f"{stem} ({idx}){suffix}"
                    idx += 1
            if dest.resolve() != src.resolve():
                if overwrite and dest.exists():
                    dest.unlink()
                shutil.move(str(src), str(dest))
        return str(dest)

    @staticmethod
    def _decode_data_url(data_url: str) -> bytes:
        try:
            b64 = data_url.split(",", 1)[1] if "," in data_url else ""
            return base64.b64decode(b64) if b64 else b""
        except Exception:  # noqa: BLE001 - 扩展截图失败按落盘失败处理
            return b""

    @staticmethod
    def _crop_screenshot(raw: bytes, crop: dict[str, Any], viewport: dict[str, Any]) -> bytes:
        """按元素 rect 与视口尺寸裁剪 PNG（复用实测缩放比例，容忍 fractional DPI）。"""
        from PIL import Image

        with Image.open(io.BytesIO(raw)) as img:
            vp_w = float(viewport.get("width") or 0)
            vp_h = float(viewport.get("height") or 0)
            scale_x = (img.width / vp_w) if vp_w > 0 else float(viewport.get("dpr") or 1.0)
            scale_y = (img.height / vp_h) if vp_h > 0 else float(viewport.get("dpr") or 1.0)
            x1 = max(0, min(img.width, round(float(crop.get("x") or 0) * scale_x)))
            y1 = max(0, min(img.height, round(float(crop.get("y") or 0) * scale_y)))
            crop_x = float(crop.get("x") or 0)
            crop_y = float(crop.get("y") or 0)
            x2 = max(
                x1, min(img.width, round((crop_x + float(crop.get("width") or 0)) * scale_x))
            )
            y2 = max(
                y1, min(img.height, round((crop_y + float(crop.get("height") or 0)) * scale_y))
            )
            if x2 <= x1 or y2 <= y1:
                return raw
            buf = io.BytesIO()
            img.crop((x1, y1, x2, y2)).save(buf, format="PNG")
            return buf.getvalue()

    @classmethod
    def _stitch_screenshot_tiles(
        cls,
        tiles: list[dict[str, Any]],
        total_height: int,
        viewport_width: int,
        viewport_height: int,
    ) -> bytes:
        """整页滚动截图拼接（fullPage 降级路径：当调试器不可用时由分片纵向合成）。"""
        from PIL import Image

        decoded: list[tuple[int, bytes]] = []
        for tile in tiles:
            if not isinstance(tile, dict):
                continue
            raw = cls._decode_data_url(str(tile.get("dataUrl") or ""))
            if raw:
                decoded.append((int(tile.get("y") or 0), raw))
        if not decoded:
            return b""
        with Image.open(io.BytesIO(decoded[0][1])) as first:
            img_w, img_h = first.size
            scale = (img_h / float(viewport_height)) if viewport_height > 0 else 1.0
            canvas_h = max(img_h, round(total_height * scale)) if total_height > 0 else img_h
            canvas = Image.new("RGBA", (img_w, canvas_h))
        for y_css, raw in decoded:
            with Image.open(io.BytesIO(raw)) as part:
                py = max(0, round(y_css * scale))
                canvas.paste(part, (0, py))
        buf = io.BytesIO()
        canvas.save(buf, format="PNG")
        return buf.getvalue()

    def _write_screenshot(self, save_path: str, raw: bytes) -> str:
        """截图落盘（同步，经 asyncio.to_thread 调用；返回绝对路径字符串）。"""
        target = Path(save_path).expanduser()
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(raw)
        return str(target)

    def _phase_d_method_args(self, command: str, inputs: dict[str, Any]) -> dict[str, Any]:
        """阶段 D DOM 命令参数 → 扩展 page.call 参数。"""
        # ADR 0026 / S7.2：element 直喂时 `_matchIndex` 由 `_expand_element_input` 写入，
        # 扩展 domOp 所有 DOM 方法统一按 matchIndex 取命中项（background.js 唯一的 el 取值点）。
        # 这里统一追加，setValue/setAttribute 两个分支不必各自处理。
        match_index = (
            {"matchIndex": inputs["_matchIndex"]} if "_matchIndex" in inputs else {}
        )
        if command == "browser.queryAll":
            attribute_name = str(inputs.get("attributeName") or "")
            return {"attributeName": attribute_name} if attribute_name else {}
        # ADR 0026 / S7.3：关联父元素——getElements 的 scopeSelector 转发到扩展 domOp，
        # 扩展在所有定位方式（css/xpath/shadow）里都只在父元素子树内取命中集。
        if command == "browser.getElements":
            scope = str(inputs.get("scopeSelector") or "")
            return {"scopeSelector": scope, **match_index} if scope else {**match_index}
        if command == "browser.pressKey":
            return {"keys": str(inputs.get("keys") or "")}
        if command == "browser.setValue":
            return {"setWay": inputs.get("setWay") or "value",
                    "value": "" if inputs.get("value") is None else str(inputs["value"]),
                    **match_index}
        if command == "browser.setAttribute":
            return {"name": str(inputs.get("name") or ""),
                    "value": "" if inputs.get("value") is None else str(inputs["value"]),
                    **match_index}
        if command == "browser.drag":
            args: dict[str, Any] = {"targetSelector": str(inputs.get("targetSelector") or "")}
            ox = inputs.get("offsetX")
            oy = inputs.get("offsetY")
            if ox is not None and float(ox) != 0:
                args["offsetX"] = float(ox)
            if oy is not None and float(oy) != 0:
                args["offsetY"] = float(oy)
            return args
        if command == "browser.dataScraping":
            ds_args: dict[str, Any] = {}
            row_sel = inputs.get("rowSelector")
            col_sels = inputs.get("colSelectors")
            max_rows = inputs.get("maxRows")
            if row_sel:
                ds_args["rowSelector"] = str(row_sel)
            if col_sels:
                ds_args["colSelectors"] = [str(c) for c in col_sels]
            if max_rows is not None and int(max_rows) > 0:
                ds_args["maxRows"] = int(max_rows)
            return ds_args
        return {}

    async def _ext_wait_for(
        self,
        invocation: CommandInvocation,
        inputs: dict[str, Any],
        session_id: str,
        tab_id: str,
        selector: str,
        timeout_s: float,
        target_host: str,
        cancellation: asyncio.Event,
    ) -> CommandResult:
        """元素状态等待：扩展侧按「命中数 ± 可见性」轮询（visible/hidden/attached/detached）。"""
        state = str(inputs.get("state") or "visible")
        want_visible = state in ("visible", "hidden")
        want_present = state in ("visible", "attached")
        deadline = time.monotonic() + timeout_s
        last_count = 0
        polled = False
        while True:
            try:
                payload = await asyncio.to_thread(
                    self._ext.page_call, tab_id, selector, "count",
                    args={"visible": want_visible},
                    timeout_seconds=min(10.0, timeout_s), target_host=target_host,
                )
            except ExtensionChannelError as exc:
                if exc.code == "TARGET_HOST_OFFLINE" and polled:
                    # 端点是在等待途中丢的（此前已有成功往返）：此刻用户该处理的是
                    # 「目标元素一直没出现」，而不是去装插件——风控页就是这样被通道
                    # 文案截胡的。通道错误留进 details，排障时仍看得到。
                    return CommandResult.failure(
                        ErrorCode.TIMEOUT,
                        f"waitFor({state}) 未等到目标元素（bridge 端点在等待途中丢失）",
                        details={
                            "selector": selector,
                            "state": state,
                            "matchedCount": last_count,
                            "reason": "endpoint_lost_during_wait",
                            "channelCode": exc.code,
                            "channelMessage": str(exc),
                        },
                    )
                raise
            polled = True
            last_count = int(payload.get("matchedCount") or 0)
            hit = last_count > 0 if want_present else last_count == 0
            if hit:
                return self._ext_success(
                    invocation, EffectKind.READ,
                    f"browser.session:{session_id}:selector:{selector}",
                    {"operation": "waitFor", "state": state, "matchedCount": last_count},
                )
            if cancellation.is_set():
                return CommandResult(status="cancelled")
            if time.monotonic() >= deadline:
                return CommandResult.failure(
                    ErrorCode.TIMEOUT,
                    f"waitFor({state}) 未在时限内等到目标元素（最后命中数 {last_count}）",
                    details={"selector": selector, "state": state, "matchedCount": last_count},
                )
            await asyncio.sleep(0.3)

    @staticmethod
    async def _post_delay(inputs: dict[str, Any]) -> None:
        """`postDelayMs`（manifest 声明）：动作后等待指定毫秒。

        放在执行器侧而不是扩展里：纯等待不必占着扩展通道，且与桌面执行器同口径
        （桌面侧一直支持该参数，浏览器侧此前声明了却没生效）。
        """
        raw = inputs.get("postDelayMs")
        try:
            delay_ms = int(raw or 0)
        except (TypeError, ValueError):
            return
        if delay_ms > 0:
            await asyncio.sleep(min(delay_ms, 60_000) / 1000.0)

    def _ext_method_args(self, command: str, inputs: dict[str, Any]) -> dict[str, Any]:
        """命令参数 → 扩展 page.call 参数（元素对象的 index 在此注入）。

        ADR 0026 S4：element 参数展开时会在 inputs 里放 `_matchIndex`，
        扩展 domOp 据它取命中集的第 i 项（默认 0 保持既有行为）。这里统一追加，
        各命令分支不必各自处理。
        """
        args = self._ext_method_args_inner(command, inputs)
        if "_matchIndex" in inputs:
            args["matchIndex"] = inputs["_matchIndex"]
        return args

    def _ext_method_args_inner(self, command: str, inputs: dict[str, Any]) -> dict[str, Any]:
        """命令参数 → 扩展 page.call 参数（未支持的字段在扩展侧忽略）。"""
        if command == "browser.click":
            out_click: dict[str, Any] = {
                "button": inputs.get("button") or "left",
                "clickType": inputs.get("clickType") or "single",
                "modifiers": inputs.get("modifiers") or [],
                # M29：这两个此前**声明了却没转发**——点击事件连坐标都没有（clientX/clientY 恒 0），
                # simulateHuman 则完全是摆设。默认值与 manifest 严格一致（true / center）。
                "simulateHuman": bool(inputs.get("simulateHuman", True)),
                "clickPosition": inputs.get("clickPosition") or "center",
            }
            offset_x = int(inputs.get("offsetX") or 0)
            offset_y = int(inputs.get("offsetY") or 0)
            if offset_x != 0:
                out_click["offsetX"] = offset_x
            if offset_y != 0:
                out_click["offsetY"] = offset_y
            return out_click
        if command == "browser.input":
            verify_input = bool(inputs.get("verifyInput", False))
            retry_raw = inputs.get("retryCount")
            out_input: dict[str, Any] = {
                "text": "" if inputs.get("text") is None else str(inputs["text"]),
                # 默认值与 manifest 一致（fill）——此前默认 type 且扩展只认 "set"，
                # 导致 fill/type/clipboard 三种模式实际落到同一条逐字分支（漂移）
                "mode": inputs.get("mode") or "fill",
                "append": bool(inputs.get("append", False)),
                "pressEnter": bool(inputs.get("pressEnter", False)),
                # 以下两个此前**声明了但没转发**：逐字间隔（风控场景核心参数）与输入前点击
                "keyIntervalMs": inputs.get("keyIntervalMs"),
                "clickBeforeInput": bool(inputs.get("clickBeforeInput", False)),
            }
            if verify_input:
                out_input["verifyInput"] = True
                retries = 3 if retry_raw is None else int(retry_raw)
                out_input["retryCount"] = max(0, min(retries, 10))
            return out_input
        if command == "browser.scroll":
            return {
                "position": inputs.get("position") or "bottom",
                "x": inputs.get("x"),
                "y": inputs.get("y"),
                "smooth": bool(inputs.get("smooth", False)),
            }
        if command == "browser.select":
            return {
                "value": "" if inputs.get("value") is None else str(inputs["value"]),
                "selectBy": inputs.get("selectBy") or "value",
            }
        if command == "browser.check":
            return {"operation": inputs.get("operation") or "check"}
        return {}

    def _match_ext_tab(self, inputs: dict[str, Any], timeout_s: float) -> dict[str, Any] | None:
        """attach：在用户浏览器全部标签页里按 url/title 子串或正则匹配，或直连当前活动标签页。"""
        import re

        pattern = str(inputs.get("pattern") or "")
        match_by = str(inputs.get("matchBy") or "url")
        use_regex = bool(inputs.get("useRegex", False))
        tabs = self._ext.tabs_list(timeout_seconds=timeout_s)
        if match_by == "active":
            active_tabs = [tab for tab in tabs if tab.get("active")]
            for tab in active_tabs:
                if tab.get("focusedWindow"):
                    return tab
            return active_tabs[0] if active_tabs else None
        for tab in tabs:
            field = str(tab.get("title") if match_by == "title" else tab.get("url") or "")
            if use_regex:
                try:
                    hit = re.search(pattern, field) is not None
                except re.error:
                    hit = False
            else:
                hit = pattern in field
            if hit:
                return tab
        return None

    def _ext_success(
        self,
        invocation: CommandInvocation,
        kind: EffectKind,
        resource: str,
        details: dict[str, Any],
        *,
        outputs: dict[str, Any] | None = None,
        value: Any = None,
    ) -> CommandResult:
        return CommandResult.success(
            value=value,
            outputs=outputs or {},
            effects=[
                EffectRecord.committed(
                    invocation, kind=kind, resource=resource, details=details
                )
            ],
        )

    async def _close_browser(
        self,
        invocation: CommandInvocation,
        inputs: dict[str, Any],
        timeout_s: float,
        host: str,
    ) -> CommandResult:
        """终止指定类型浏览器的全部进程（M35 定案，取代 M32 的 scope 两档）。

        维护者定案（2026-09-21）：**不做范围区分，语义就是「直接杀某个浏览器的
        所有进程」**——按进程名匹配该类型的全部进程并终止，包含用户自己打开的
        窗口；执行这条命令本身就是显式的破坏性授权，不需要再用第二个参数确认。

        为什么删掉 M32 的 `launchedByUs`/`byProcessName` 两档：保守默认的判据
        「哪些是我们拉起的」依赖本进程内存里的启动时间水位（`_launched_marks`），
        流程跨进程执行（GUI 重启 / resume 换进程）后水位必然丢失，随即把明明该关
        的浏览器报成 `no_launched_process`——保护没兑现几次，误报先来了；而「只
        解绑会话、不碰进程」的正确工具本来就是 `browser.close`，不在本命令职责里。

        保留（M32 的有效部分）：`force` 决定终止方式；逐进程记账
        （`killedProcessIds`/`failedProcessIds`）；终止后等进程真正退出——不然
        上层紧接着的「重新拉起」会拿旧进程的插件端点当在线（同一浏览器被判定为
        「还在」）。
        """
        browser = str(inputs.get("browserType") or "msedge").strip().lower()
        if browser not in _BROWSER_PROCESS_NAMES:
            return CommandResult.failure(
                ErrorCode.INVALID_INPUT,
                f"不支持的浏览器类型：{browser!r}（只支持 msedge / chrome）",
                details={"field": "browserType", "received": browser},
            )
        force = bool(inputs.get("force"))
        process_names = _BROWSER_PROCESS_NAMES[browser]
        try:
            matched = await asyncio.to_thread(_list_browser_processes, process_names)
        except OSError as exc:
            return CommandResult.failure(
                ErrorCode.PLATFORM_UNSUPPORTED,
                f"无法枚举浏览器进程（{exc}）——终止浏览器依赖操作系统的进程列表接口，"
                "当前平台或权限下不可用。",
                details={"browser": browser, "platform": sys.platform},
            )
        killed: list[int] = []
        failed: list[int] = []
        for info in matched:
            pid = int(info.get("pid") or 0)
            if pid <= 0:
                continue
            try:
                await asyncio.to_thread(_terminate_process, pid, force)
                killed.append(pid)
            except OSError:
                failed.append(pid)
        # 进程终止不是瞬时的：等它们真正退出，不然上层紧接着的「重新拉起」会
        # 拿旧进程的插件端点当在线（同一浏览器被判定为「还在」）。
        exited = True
        if matched:
            exited = await asyncio.to_thread(
                _wait_processes_exit,
                [info["pid"] for info in matched],
                min(timeout_s, 10.0),
            )
        return self._ext_success(
            invocation, EffectKind.SESSION, f"browser.process:{browser}",
            {
                "operation": "closeBrowser",
                "browser": browser,
                "force": force,
                "matchedCount": len(matched),
                "killedCount": len(killed),
                "failedCount": len(failed),
                "allExited": exited,
            },
            outputs={
                # 「已终止」= 目标状态已达成：没有任何匹配进程（本来就不存在）也算达成——
                # 收尾步骤的语义是「确保它不在跑」，而不是「我刚杀了几个」。
                # 有匹配却没能全杀掉 → 不算是（failedProcessIds 里能看出是哪些）。
                "terminated": not failed,
                "matchedCount": len(matched),
                "killedProcessIds": killed,
                "failedProcessIds": failed,
            },
        )

    @staticmethod
    def _ext_not_found(
        inputs: dict[str, Any], *, candidates_tried: int = 0
    ) -> CommandResult:
        details: dict[str, Any] = {
            "selector": inputs.get("selector"),
            "matchedCount": 0,
        }
        if candidates_tried:
            # 自愈失败也要可诊断：告诉用户「主选择器 + N 条候选全都没命中」
            details["candidatesTried"] = candidates_tried
        return CommandResult.failure(
            ErrorCode.ELEMENT_NOT_FOUND,
            "Target element did not match"
            + (f"（含 {candidates_tried} 条备选候选）" if candidates_tried else ""),
            details=details,
        )

    def _ext_channel_failure(self, exc: ExtensionChannelError) -> CommandResult:
        """扩展通道错误整形：把协议码翻译成用户能照着做的说明。"""
        # 执行前预检（M28 S2）：遮挡/隐藏/禁用是「找到但不可安全操作」，必须显式失败，
        # 并把「谁挡住了」带出来（只给一句「被遮挡」等于没报）。
        if exc.code in _PRECHECK_CODES:
            try:
                error_code = ErrorCode(exc.code)
            except ValueError:  # pragma: no cover - 白名单与枚举应当一致
                error_code = ErrorCode.EXECUTOR_FAILED
            details: dict[str, Any] = {"channel": "extension", "code": exc.code}
            if isinstance(exc.details, dict):
                details.update(exc.details)
                blocked_by = exc.details.get("blockedBy")
                label = exc.details.get("blockedByLabel")
                if blocked_by and not label:
                    details["blockedByLabel"] = _describe_blocker(blocked_by)
            return CommandResult.failure(
                error_code,
                str(exc).split(": ", 1)[-1] or exc.code,
                details=details,
            )
        if exc.code == "TIMEOUT":
            return CommandResult.failure(
                ErrorCode.TIMEOUT,
                "extension channel: 命令已下发但扩展未在时限内回应——浏览器可能已关闭、"
                "扩展被禁用，或浏览器被挂起（MV3 service worker 休眠）。"
                "请确认目标浏览器仍在运行且扩展已启用后重试。",
                details={"channel": "extension", "code": exc.code, "reason": "no_response"},
            )
        if exc.code == "CHANNEL_OFFLINE":
            return CommandResult.failure(
                ErrorCode.EXECUTOR_FAILED,
                "extension channel: 连不上本机 devserver 的命令端点（RPA_EXT_HUB_URL）——"
                "请确认 devserver 正在运行；重启过端口变化时需一并重启 devserver，"
                "让 run 子进程拿到正确端口。",
                details={"channel": "extension", "code": exc.code, "reason": "hub_unreachable"},
            )
        if exc.code == "TARGET_HOST_OFFLINE":
            return CommandResult.failure(
                ErrorCode.EXECUTOR_FAILED,
                f"目标浏览器/实例的 bridge 端点暂时不可达（{exc}）——可能是扩展正在重连、"
                "浏览器已关闭，或插件未安装/未启用；请确认目标浏览器仍在运行且扩展已启用后重试。",
                details={"channel": "extension", "code": exc.code, "reason": "target_host_offline"},
            )
        return CommandResult.failure(
            ErrorCode.EXECUTOR_FAILED,
            f"extension channel: {exc}",
            details={"channel": "extension", "code": exc.code},
        )

    def restore_from_scopes(self, scopes: Any) -> None:
        """resume 时按快照重建会话绑定（M21 跨进程续接，由 `ExecutorRegistry` 调用）。

        扩展通道的会话 = 用户浏览器里的标签页句柄，**不随 run 进程退出而消失**
        （`close()` 只解绑、不代关用户标签页），所以 resume 起来的新进程只要把
        `sessionId → tabId` 接回来，就能接着操作同一批标签页——不然「暂停后继续」
        会以「缺少有效会话」失败（暂停 = 干净收口 + 进程退出，见 ADR 0005）。

        不在这里校验标签页是否仍存在：那要一次扩展往返，而「跑起来才发现页面被
        用户关了」和恢复期判定是同一种错误，交给真去用的那条命令报 not found 更直接。
        """
        tabs, hosts, last_sid = session_bindings_from_scopes(scopes)
        self._ext_sessions.update(tabs)
        self._ext_session_hosts.update(hosts)
        if last_sid is not None:
            self._last_session_id = last_sid

    async def close(self) -> None:
        # 扩展单通道（M15）：只解绑，不动用户浏览器里的标签页（默认整浏览器权限≠代管生命周期）
        self._ext_sessions.clear()
