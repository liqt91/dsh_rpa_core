"""PPX 原型后端：把 rpa_core 的真实能力层挂到 PPX 的 RPC 上。

职责——读 catalog 快照、把 workflow AST 摊平成卡片、给节点算出可编辑字段、
保存一个节点的参数（走与 Qt 完全一致的编码口径）、跑一次编译校验、
把「运行」spawn 成子进程并按行读事件流。
它**不承载** run（ADR 0011：编辑进程不承载运行），也不复制任何能力层逻辑：
运行 = `subprocess` 起 `rpa-core run`，进度来自 `events.jsonl`，结论来自 `result.json`。

★ 保存**不走 `model_dump`**：实测 8 个样例流程里 0 个无损——`model_dump` 会把
`elementRefs`/`output_aliases`/`retry_*`/`_exprModes` 等默认值全灌进文件。
所以采用「在原始 dict 上定点改一个键」+ `Workflow.model_validate` 复校 + Qt 同款编码。
"""

from __future__ import annotations

import atexit
import copy
import ctypes
import hashlib
import json
import logging
import os
import re
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path
from typing import Any, get_args

from ppx_py import BridgeError, api_method
# PPX 以 api.api 包加载；同目录模块必须相对导入，绝对导入会在启动时 ModuleNotFoundError。
from .scheduler import (
    ScheduleConflict,
    ScheduleError,
    ScheduleNotFound,
    ScheduleScheduler,
)


def _find_repo_root() -> Path | None:
    """源码树形态的仓库根（向上找 src/rpa_core）；冻结态（PyInstaller 打出的 exe）没有。

    有这个根就保持原有开发态行为（工作区 = 仓库）；没有就走「工作区 + 包内 commands」
    —— 这条是让窗口能脱离仓库运行的前提，不然打包出来的 exe 一启动就找不到 rpa_core。
    """
    for parent in Path(__file__).resolve().parents:
        if (parent / "src" / "rpa_core").is_dir():
            return parent
    return None


REPO = _find_repo_root()
if REPO is not None and str(REPO / "src") not in sys.path:
    sys.path.insert(0, str(REPO / "src"))

def _frozen_resources() -> Path | None:
    """冻结态（PyInstaller）里业务资源的落地目录 `_MEIPASS/resources`；开发态 None。

    ppx 的 spec 只收三样 data：前端产物、ppx.toml、`api/resources`。所以 rpa_core 的
    数据文件（commands 目录、i18n.js）一律由构建脚本复制进 `api/resources`，
    运行时从这里读——包内的 `rpa_core/commands` 在冻结态是不存在的。
    """
    base = getattr(sys, "_MEIPASS", None)
    return (Path(base) / "resources") if base else None


FROZEN_RES = _frozen_resources()
if FROZEN_RES is not None:
    # i18n.js 的路径在 import 时就定死了，必须赶在 import rpa_core 之前指过去。
    os.environ.setdefault("RPA_I18N_JS", str(FROZEN_RES / "i18n.js"))
    os.environ.setdefault("RPA_VARIABLE_TYPES_JSON", str(FROZEN_RES / "variable_types.json"))

import rpa_core  # noqa: E402
from rpa_core.capture._trace import trace as _capture_trace  # noqa: E402
from rpa_core.logging_config import LOG_DATEFMT, LOG_FORMAT  # noqa: E402
from rpa_core.capture.screen_shot import (  # noqa: E402
    element_shot_from_descriptor,
    element_shot_payload,
    store_element_shot,
)
from rpa_core.capture_kit.group_selector import (  # noqa: E402
    group_css_from_paths as _group_css_from_paths,
    group_document as _group_document,
    group_path_from_paths as _group_path_from_paths,
)
from rpa_core.capture_kit import (  # noqa: E402
    CaptureController,
    CaptureFloat,
    ElementEditDialog,
    apply_selector as _kernel_apply_selector,
    build_edit_model as _kernel_build_edit_model,
    build_hybrid_session,
    compose as _kernel_compose,
    compose_selector as _kernel_compose_selector,
    edit_text_for as _kernel_edit_text_for,
    is_valid_name,
    validate_name,
    validate_selector,
    MaximizedAwareHost,
)
from rpa_core.ai_assist import (  # noqa: E402
    DEFAULT_CONFIG_PATH,
    PROVIDER_PRESETS,
    CaptureItem,
    DraftReview,
    DraftValidationError,
    FakeModelError,
    GenerationRequest,
    ProviderConfig,
    ProviderError,
    ReviewError,
    WorkflowDraft,
    build_capability_package,
    build_review,
    capture_plan_for,
    extract_url,
    load_settings,
    probe,
    probe_page,
    provider_presets,
    resolve_provider,
)
from rpa_core.extension_exec import ExtensionExecClient  # noqa: E402
from rpa_core.catalog import load_catalog  # noqa: E402
from rpa_core.compiler.compiler import (  # noqa: E402
    RESERVED_ALIAS_ROOTS,
    WorkflowCompileError,
    WorkflowCompiler,
    visible_scope,
)
from rpa_core.gui.i18n import _I18N_PATH, _block  # noqa: E402  分支文案（原型侧解析，冻结区不改）
from rpa_core.gui.i18n import (  # noqa: E402
    field_label,
    load_command_display_names,
    load_op_labels,
)
from rpa_core.model.capture import ElementDescriptor  # noqa: E402
from rpa_core.model.editor_caps import declared_capabilities  # noqa: E402
from rpa_core.model.field_value import (  # noqa: E402
    as_python_value,
    is_python_value,
    python_source,
)
from rpa_core.model.references import IDENTIFIER, REFERENCE_RE, has_refs  # noqa: E402
from rpa_core.model.variable_types import method_declarations  # noqa: E402
from rpa_core.model.inputs import (  # noqa: E402
    InputDeclarationError,
    InputEntry,
    declaration_from_entries,
)
from rpa_core.model.ref_rename import rename_python, rename_value  # noqa: E402
from rpa_core.flowstore import WorkflowDirStore, WorkflowStoreError  # noqa: E402
from rpa_core.model.command import CommandManifest  # noqa: E402
from rpa_core.model.workflow import Condition, Workflow  # noqa: E402
from rpa_core import run_history  # noqa: E402
from rpa_core.runtime.element_refs import (  # noqa: E402
    element_capable_keys,
    element_kind_for_param_key,
)
from rpa_core.workers import board_store  # noqa: E402

# 捕获的会话 / 浮窗 / 「无超时」全在 rpa_core.capture_kit 里，ppx 只负责 RPC 与落盘。


def _caps_dir() -> Path:
    """能力目录（每个命令一个 json）的三条来路，按形态选：

    - 冻结态：构建脚本复制进 `_MEIPASS/resources/commands` 的那份；
    - 源码树：仓库根 `commands/`（pyproject 的 force-include 只在打 wheel 时才把它
      映射成包内 `rpa_core/commands`，源码树里没有这一层）；
    - pip 形态：wheel 里的包内 `rpa_core/commands`。
    """
    if FROZEN_RES is not None:
        return FROZEN_RES / "commands"
    if REPO is not None:
        return REPO / "commands"
    return Path(rpa_core.__file__).resolve().parent / "commands"


CAPS = _caps_dir()


def _launcher() -> dict[str, str]:
    """窗口外部的运行时清单：安装器写 `~/.rpa-core/editor.json`（也可用 env 覆盖）。

    键：`rpa-core`（可执行文件）、`python`（解释器）、`workspace`（工作区根）、
    `editor`（窗口自己的 exe，只给 studio.py 用）。
    冻结态**只能**靠它找到 rpa-core —— 窗口包里没有 Python，sys.executable 是
    `RPA Probe.exe` 自己，拿去跑 `-m rpa_core.cli` 会变成「再开一个窗口」。

    定义在这里而不是用到的地方：`_workspace_root()` 在模块顶层就要读它。
    """
    data: dict[str, str] = {}
    # 注意不是 RPA_CORE_HOME：那个名字在技能侧（scripts/_runtime.py）表示「源码根」。
    # 一个变量两种含义会互相打脸。三处必须对齐：这里、bin/rpa-skill.mjs 的 coreHome()、
    # studio.py 的 _core_home()。
    home = Path(os.environ.get("RPA_HOME") or (Path.home() / ".rpa-core"))
    explicit = os.environ.get("RPA_EDITOR_MANIFEST")
    for path in ([Path(explicit)] if explicit else []) + [home / "editor.json"]:
        try:
            data.update(json.loads(path.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            continue
    for env_key, key in (
        ("RPA_CORE_EXE", "rpa-core"),
        ("RPA_CORE_PYTHON", "python"),
        ("RPA_WORKSPACE", "workspace"),
    ):
        if os.environ.get(env_key):
            data[key] = os.environ[env_key]
    return data


def _workspace_root() -> Path:
    """工作区根：放 workflows/ 与 _sandbox/，也是界面上「流程路径」的相对基准。

    优先级：`RPA_WORKSPACE` → 源码树仓库根（开发态行为不变）→ 安装器写进
    `editor.json` 的 `workspace` → `~/.rpa-core/workspace`。
    冻结态没有仓库，写包内目录也写不进去（_MEIPASS 是临时的），所以必须落到用户目录。
    """
    explicit = os.environ.get("RPA_WORKSPACE")
    if explicit:
        return Path(explicit).expanduser()
    if REPO is not None:
        return REPO
    recorded = _launcher().get("workspace")
    if recorded:
        return Path(recorded).expanduser()
    home = Path(os.environ.get("RPA_HOME") or (Path.home() / ".rpa-core"))
    return home / "workspace"


def _install_bridge_logging() -> Path | None:
    """把桥层的异常日志落到用户目录 —— 冻结态没有控制台，traceback 不能丢。

    `ppx_py/bridge.py` 对任何 Python 异常只做一次 `LOGGER.exception(...)`，然后给 JS 回
    `INTERNAL_ERROR: Python API 执行失败`。exe 没有控制台、框架也没配 FileHandler，
    于是现场只剩「无日志的内部错误」。这里给那个 logger 单独挂滚动文件，不改 ppx 代码；
    幂等（同一个文件不重复挂），失败也不影响窗口启动。
    """
    from logging.handlers import RotatingFileHandler

    home = Path(os.environ.get("RPA_HOME") or (Path.home() / ".rpa-core"))
    path = Path(os.environ.get("RPA_EDITOR_LOG") or (home / "editor.log"))
    logger = logging.getLogger("ppx_py.bridge")
    for handler in logger.handlers:
        if (
            isinstance(handler, RotatingFileHandler)
            and Path(handler.baseFilename) == path.resolve()
        ):
            return path
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        handler = RotatingFileHandler(path, maxBytes=1 << 20, backupCount=2, encoding="utf-8")
        # 格式与能力层统一（M111-S3）：ppx_py.bridge 是框架写死的 logger 名，
        # 这里只统一 formatter，不换 handler（冻结态无控制台，traceback 必须落盘）。
        handler.setFormatter(logging.Formatter(LOG_FORMAT, datefmt=LOG_DATEFMT))
        logger.addHandler(handler)
        logger.setLevel(logging.DEBUG)
        logger.propagate = False
        return path
    except OSError:
        return None


WORKSPACE = _workspace_root()
EDITOR_LOG = _install_bridge_logging()
if EDITOR_LOG is not None:
    logging.getLogger("ppx_py.bridge").info(
        "editor start · workspace=%s · log=%s · frozen=%s",
        WORKSPACE,
        EDITOR_LOG,
        bool(getattr(sys, "_MEIPASS", None)),
    )

_BOOT = time.perf_counter()
_catalog = None
_labels: dict[str, str] | None = None
_flows: dict[str, dict[str, Any]] = {}

# 设计期 AI 草稿：预览在进程内留一份已校验草稿，确认后才原子写盘。
# 不放临时文件：草稿里可能有未决元素，落盘就变成「看起来能跑」的半成品。
_AI_DRAFTS: dict[str, dict[str, Any]] = {}
_AI_TEST_PROVIDER: Any = None  # 只在契约测试里注入；真机永远走 resolve_provider。
# 本次生成允许的命令白名单：只读/普通搭建动作，危险动作（下载、脚本、系统命令、桌面控制）不在内。
# 当前流程里已有的命令会并入白名单（改自己的流程不该先被白名单卡住），但仍与 catalog 取交集。
_AI_ALLOWED_COMMANDS = (
    "browser.navigate",
    "browser.input",
    "browser.click",
    "browser.waitFor",
    "browser.scroll",
    "browser.getScrollPosition",
    "browser.getText",
    "browser.queryAll",
    "browser.dataScraping",
    "browser.screenshot",
    "data.limit",
    "data.format",
    "data.setVar",
    "data.log",
    "data.writeJson",
    "data.writeText",
    "text.extract",
    "text.join",
    "list.dedupe",
)

# 保存试验台：复制一份样例进来改，绝不碰 examples/ 与 workflows/ 里的既有流程。
# 放工作区里而不是包内：_MEIPASS 每次启动都是新的临时目录，存那儿等于存到垃圾桶。
SANDBOX = WORKSPACE / "_sandbox"


def _catalog_snapshot():
    global _catalog
    if _catalog is None:
        _catalog = load_catalog(CAPS)
    return _catalog


def _display_names() -> dict[str, str]:
    global _labels
    if _labels is None:
        _labels = load_command_display_names()
    return _labels


def _all_capabilities() -> set[str]:
    """原型简化：把 catalog 里声明过的能力全部视为已授予。

    真正的授权来源（用户勾选 / 流程声明）属 M 系列未落地的部分，这里只求编译链路能跑通。
    """
    granted: set[str] = set()
    for manifest in _catalog_snapshot().values():
        granted.update(getattr(manifest, "capabilities", ()) or ())
    return granted


def _session_root() -> Path | None:
    """会话服务在 endpoint.json 里声明的 `--root`；没声明就是 None。

    会话侧 `check_path` 按这个根放行绝对路径，窗口侧原先只认自己的 `WORKSPACE`，
    于是同一条路径在桥里必然越界。把它列为第二个允许根，两边才共用一个真值源；
    窗口独立启动（不经过 `studio.py gui`）时这条是唯一的对齐路径。
    """
    home = Path(
        os.environ.get("STUDIO_HOME")
        or (Path(os.environ.get("TEMP") or "/tmp") / "workbuddy-studio")
    )
    try:
        meta = json.loads((home / "endpoint.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    raw = meta.get("root")
    return Path(raw).expanduser().resolve() if raw else None


def _allowed_roots() -> list[Path]:
    roots = [WORKSPACE.resolve()]
    sandbox = SANDBOX.resolve()
    if sandbox not in roots and not any(sandbox.is_relative_to(root) for root in roots):
        roots.append(sandbox)
    session = _session_root()
    if session is not None and session not in roots:
        roots.append(session)
    return roots


def _bad_path_message(path: str, roots: list[Path], why: str) -> str:
    expected = " 或 ".join(str(root) for root in roots)
    return (
        f"打开流程失败（{why}）：{path}\n"
        f"窗口认的根：{expected}\n"
        "把文件放进 <窗口根>/workflows/ 后从窗口下拉框选；或让会话服务用 "
        "studio.py serve --root <流程所在目录> / studio.py gui --root <流程所在目录> "
        "起，再重新 open。"
    )


def _flow_path(rel: str) -> Path:
    """把界面/会话给的 path 落到磁盘，并守住工作区边界。

    两种合法口径，共用同一组允许根：
    - 相对路径：相对 `WORKSPACE`（窗口下拉框与 listFlows 用的就是这套）；
    - 绝对路径：只要落在 `WORKSPACE` 或会话声明的 `--root` 内。
      `Path(root) / absolute` 在 pathlib 里直接返回 absolute，所以下面不必分叉。

    ★ 越界/不存在不能抛裸 ValueError：桥层会把任意异常吞成
    `INTERNAL_ERROR: Python API 执行失败`，Agent 只拿到一句没有原因的话。
    抛 BridgeError，桥才会把 `BAD_PATH` 和上面那段可照抄的修法原样带回去。
    """
    target = (WORKSPACE / rel).resolve()
    roots = _allowed_roots()
    if not any(target.is_relative_to(root) for root in roots):
        raise BridgeError("BAD_PATH", _bad_path_message(rel, roots, "路径越界"))
    if not target.is_file():
        raise BridgeError("BAD_PATH", _bad_path_message(rel, roots, "文件不存在"))
    return target


# ---------------------------------------------------------------------------
# 保存：读 → 定点改 → 复校 → 编码落盘（与 Qt `save_workflow` 同口径）
# ---------------------------------------------------------------------------


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _read_document(path: Path) -> tuple[dict[str, Any], bytes]:
    raw = path.read_bytes()
    return json.loads(raw.decode("utf-8")), raw


def _encode_document(document: dict[str, Any]) -> bytes:
    """Qt `save_workflow()` 的编码：UTF-8、indent=2、ensure_ascii=False、末尾换行。"""
    return (json.dumps(document, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


_NESTED = ("children", "then", "else", "catch")


def _find_node(document: dict[str, Any], node_id: str) -> dict[str, Any] | None:
    """在**原始 dict**（不是模型）上按 id 找节点，改完才能保持未触碰部分逐字节不变。"""

    def walk(node: dict[str, Any]) -> dict[str, Any] | None:
        if not isinstance(node, dict):
            return None
        if node.get("id") == node_id:
            return node
        for key in _NESTED:
            for child in node.get(key) or []:
                found = walk(child)
                if found is not None:
                    return found
        return None

    return walk(document.get("root") or {})


def _json_ready(value: Any) -> str:
    return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)


_TYPE_CHECKS = {
    "string": lambda value: isinstance(value, str),
    "integer": lambda value: isinstance(value, int) and not isinstance(value, bool),
    "number": lambda value: isinstance(value, (int, float)) and not isinstance(value, bool),
    "boolean": lambda value: isinstance(value, bool),
    "array": lambda value: isinstance(value, list),
    "object": lambda value: isinstance(value, dict),
}


def _infer_type(value: Any) -> str:
    """manifest 没声明时的兜底：按磁盘上现有值的类型定契约。"""
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int):
        return "integer"
    if isinstance(value, float):
        return "number"
    if isinstance(value, str):
        return "string"
    if isinstance(value, list):
        return "array"
    if isinstance(value, dict):
        return "object"
    return ""


def _type_contract(declared: dict[str, Any], current: Any, *, present: bool) -> tuple[str, str]:
    """返回 (类型契约, 来源)。

    manifest 有声明就以声明为准；否则按节点里既有值的类型推断；两者都没有
    （声明缺失 + 键不存在）只能回落到 string。

    ★ 声明里的 `type` **可能是列表**（`data.setVar.value` 是
    `["string","number","integer","boolean","object","array","null"]`）——直接 `str()`
    会得到 `"['string', 'number', ...]"` 这种垃圾契约，校验必然失败。取第一个非
    `null` 的候选，与 Qt `_effective_type()` 同口径。

    ★ 不区分「声明优先」就会静默降级：`headless: false` 在 manifest 里没声明，若统一按
    string 处理，用户输入 `true` 会被存成 `"true"`——保存成功、编译通过、运行期才炸。
    """
    raw = declared.get("type")
    if isinstance(raw, list):
        for candidate in raw:
            if candidate != "null":
                return str(candidate), "manifest"
        return "string", "manifest"
    if raw:
        return str(raw), "manifest"
    if present:
        return _infer_type(current) or "string", "existing"
    return "string", "absent"


def _coerce(declared: str, text: str) -> Any:
    """按类型契约把用户输入变成 JSON 值；不合型就报错，绝不静默转字符串。"""
    if declared in ("", "string", None):
        return text
    try:
        value = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ValueError(
            f"不是合法 JSON（{declared} 类型需要字面量，如 5 / true / [1,2]）"
        ) from exc
    check = _TYPE_CHECKS.get(declared)
    if check is not None and not check(value):
        raise ValueError(f"类型不符：声明 {declared}，输入解析成 {type(value).__name__}")
    return value


def _is_reserved(key: str) -> bool:
    """`_` 前缀 = 编辑器私有键（`_exprModes` 之类），不是命令参数，不进表单也不许改。"""
    return key.startswith("_")


# manifest 里「不给用户填」的字段声明。`flowDir` 由运行期注入、`varName` 由插入器分配，
# 让用户手填等于给他一个改了也没用的假入口。
_HIDDEN_FLAGS = ("hidden", "x-hidden")

# 字段表达式模式：python = 子进程求值的表达式。M127 起没有 fx 态了——「能不能把变量
# 与文本混排」由 manifest 的 `x-fx` 直接决定（运行期从命令声明派生，不从节点数据派生）。
_EXPR_MODES = {"python": "x-python"}

# 输出别名 = 流程里可见的变量名，运行期按 `{{名}}` 解析，所以与引用文法同源
# （Unicode 字母/下划线开头，不含点号）。保留名常量与 compiler 共用一份：
# 抄了就会有一边先改、另一边静默放过。
_ALIAS_NAME = re.compile(IDENTIFIER)


def _clean_expr_modes(
    modes: dict[str, Any],
    values: dict[str, Any],
    properties: dict[str, Any],
) -> tuple[dict[str, str], list[dict[str, str]], list[str]]:
    """把前端提交的模式整理成「可以落盘的那一份」。

    返回 ``(要写的模式, 拒绝项, 被撤销的字段)``。三条规则各有理由：

    1. **只允许 python**。别的字符串在运行期会被当成普通模式（`resolve_inputs` 只认
       ``"python"``），于是「我明明开了表达式模式」变成一句无从查证的话。
    2. **必须被字段声明**（`x-python`）。入口的能力由 manifest 决定，前端不该能造出
       一个声明里没有的模式；这条同时挡住手改 workflow.json。
    3. **值被清空 ⇒ 撤销**。模式挂在值上，值没了就没有可求值的东西。

    ★ fx 不在这张表里（M127）：能不能把变量与文本混排，由**命令声明**的 `x-fx`
    决定，节点不再存这个状态——存了就会出现「写着 fx、值里其实一个引用都没有」这种
    没人解释得清的中间态。
    """
    accepted: dict[str, str] = {}
    rejected: list[dict[str, str]] = []
    revoked: list[str] = []
    for key, raw in modes.items():
        key, mode = str(key), str(raw or "")
        if not mode:
            revoked.append(key)
            continue
        if mode not in _EXPR_MODES:
            rejected.append({"key": key, "reason": f"未知的表达式模式 {mode!r}"})
            continue
        declared = dict(properties.get(key) or {})
        if not declared_capabilities(declared)["x-python"]:
            rejected.append(
                {"key": key, "reason": f"该字段没有声明 {_EXPR_MODES[mode]}，不能用 {mode} 模式"}
            )
            continue
        if key not in values:
            revoked.append(key)  # 值被清空 ⇒ 模式无处可挂
            continue
        accepted[key] = mode
    return accepted, rejected, revoked




def _field_order(
    schema: dict[str, Any],
) -> tuple[list[tuple[str, str | None]], list[dict[str, Any]]]:
    """字段渲染顺序 + 分组定义。

    返回 ([(key, group_label|None), ...], [{label, collapsed}, ...])。
    顺序以 manifest 声明为准——**不是**以节点里已有的键为准：Qt 的 `ParamForm`
    遍历的就是 `properties`，「空 = 未设置」。只渲染已有键会让「可以设但还没设」
    的参数根本没有入口。

    分组声明允许一条 ``{"label": "常规", "auto": true}``：它的字段集是「所有显式组
    没认领的字段」，位置按它**在声明里的次序**算（通常放第一个）。这样给一条命令加
    分区只需写出「哪几个算高级」，不必把常规字段再抄一遍——抄一遍必然漏，漏了就掉进
    「其他」，而「其他」这个词用户读不懂是分组、还是警告。
    """
    properties = dict(schema.get("properties") or {})
    groups = schema.get("x-param-groups")
    if not (isinstance(groups, list) and groups):
        return [(key, None) for key in properties], []

    claimed: set[str] = set()
    slots: list[dict[str, Any]] = []
    for group in groups:
        is_auto = bool(group.get("auto"))
        label = str(group.get("label") or ("常规" if is_auto else "参数"))
        # 不认识的键**静默丢**是刻意的：`fields` 写错一个键名不该让整张表单渲染不出来。
        # 但那是声明错误，`tests/contract/test_param_meta.py` 会把它判红。
        fields = (
            []
            if is_auto
            else [k for k in (group.get("fields") or []) if k in properties and k not in claimed]
        )
        claimed.update(fields)
        slots.append(
            {
                "label": label,
                "collapsed": bool(group.get("collapsed")),
                "auto": is_auto,
                "fields": fields,
            }
        )

    rest = [key for key in properties if key not in claimed]
    auto_slot = next((slot for slot in slots if slot["auto"]), None)
    if auto_slot is not None:
        auto_slot["fields"] = rest
        rest = []

    plan: list[tuple[str, str | None]] = []
    group_defs: list[dict[str, Any]] = []
    for slot in slots:
        if not slot["fields"]:
            continue  # 空组不渲染一个点开也没东西的折叠条
        group_defs.append({"label": slot["label"], "collapsed": slot["collapsed"]})
        plan.extend((key, slot["label"]) for key in slot["fields"])
    if rest:
        group_defs.append({"label": "其他", "collapsed": False})
        plan.extend((key, "其他") for key in rest)
    return plan, group_defs


def _field_descriptors(command: str, node: dict[str, Any]) -> dict[str, Any]:
    """把 manifest 声明 × 节点当前值摊成前端可渲染的字段表。

    覆盖**声明了但节点里没写**的参数（`set=False`），前端据此渲染「未设置」态。
    反过来，节点里有、manifest 没声明的键也保留（归入「未声明」组）——它们是既有
    文件里的真实内容，藏起来用户就改不了，也看不见自己踩了什么。

    字段标签走 ``gui.i18n.field_label``（命令级覆盖 → 公共键 → 键名原文）。此前这里
    写死 ``label = key``，于是「中文标签层」在整个仓库里**没有任何 UI 消费者**——
    i18n.js 的 fields/commandFields 块只有生成脚本在读，缺一条标签完全无症状。
    """
    manifest = _catalog_snapshot().get(command)
    schema = dict(getattr(manifest, "input_schema", None) or {})
    properties = {
        key: {**dict(value or {}), **declared_capabilities(dict(value or {}))}
        for key, value in (schema.get("properties") or {}).items()
    }
    required = set(schema.get("required") or ())
    current = {k: v for k, v in dict(node.get("with") or {}).items() if not _is_reserved(k)}
    modes = {
        key: "python"
        for key, value in current.items()
        if is_python_value(value)
    }
    depends = dict(schema.get("x-depends") or {})
    var_write_field = str(((getattr(manifest, "x_var_write", None) or {}).get("field")) or "")
    plan, group_defs = _field_order(schema)

    fields: list[dict[str, Any]] = []
    for key, group in plan:
        declared = dict(properties.get(key) or {})
        if any(declared.get(flag) for flag in _HIDDEN_FLAGS):
            continue
        present = key in current
        contract, source = _type_contract(declared, current.get(key), present=present)
        labels = dict(declared.get("x-enum-labels") or {})
        fields.append(
            {
                "key": key,
                "label": field_label(key, command),
                "type": contract,
                "typeSource": source,
                "semantic": "param",
                "declared": True,
                "required": key in required,
                "set": present,
                "value": current.get(key) if present else None,
                "valueText": (
                    python_source(current[key])
                    if present and is_python_value(current[key])
                    else _json_ready(current[key]) if present else ""
                ),
                "default": declared.get("default"),
                "hasDefault": "default" in declared,
                "enum": [
                    {"value": option, "label": str(labels.get(option, option))}
                    for option in (declared.get("enum") or [])
                ],
                "description": str(declared.get("description") or ""),
                "multiline": bool(declared.get("x-multiline")),
                # 表达式能力只认字段级声明：顶层 x-fx/x-python 是历史死字段（0 使用），
                # 这里刻意不读它们——读了就等于承认「声明位置可以随便写」。
        "fx": bool(declared.get("x-fx")),
        "python": bool(declared.get("x-python")),
        "editor": declared.get("x-editor"),
        "fxMode": declared.get("x-fx-mode"),
        "variableOptions": bool(declared.get("x-variable-options")),
                "mode": modes.get(key, ""),
                # 「这个字段是变量写入目标」的唯一判据是 manifest 的 x-var-write，
                # 不许在界面上按命令 id 硬编码（data.setVar 换个 id 就失效）。
                "varWrite": bool(var_write_field) and key == var_write_field,
                "depends": _depends_of(depends, key),
                "group": group,
                "hidden": False,
                # M124-S2：自定义控件（如 board-row-editor）。
                "customWidget": declared.get("x-custom-widget") or "",
                "enumSource": declared.get("x-enum-source") or "",
            }
        )

    # 节点里有、manifest 没声明（或已声明为 hidden）的键 → 兜底组，仍然可改
    planned = {key for key, _ in plan}
    leftovers = [key for key in current if key not in planned]
    for key in leftovers:
        value = current[key]
        contract, source = _type_contract({}, value, present=True)
        fields.append(
            {
                "key": key,
                "label": key,
                "type": contract,
                "typeSource": source,
                "semantic": "param",
                "declared": key in properties,
                "required": False,
                "set": True,
                "value": value,
                "valueText": _json_ready(value),
                "default": None,
                "hasDefault": False,
                "enum": [],
                "description": "该参数不在命令声明里：类型按文件里的现有值推断，改动请谨慎",
                "multiline": False,
                "fx": False,
                "python": False,
                "mode": modes.get(key, ""),
                "varWrite": False,
                "depends": [],
                "group": "未声明",
                "hidden": False,
                # 与声明字段保持同一套键：少一个键，前端就读到 undefined，
                # 「字段形状一样」这件事得由后端保证，不能靠前端到处写 `|| ''`。
                "customWidget": "",
                "enumSource": "",
            }
        )
    if leftovers:
        group_defs.append({"label": "未声明", "collapsed": False})

    return {"fields": fields, "groups": group_defs}


def _depends_of(depends: dict[str, Any], key: str) -> list[dict[str, Any]]:
    """``x-depends`` 里属于 ``key`` 的条件，摊成 ``[{key, value}]``（空表 = 无条件）。

    声明形态是 ``{受控字段: {控制字段: 期望值}}``，只支持「控制字段 == 期望值」这一种。
    不放宽成 ``in`` / ``!=`` / 多条件与或：一个没人用的扩展语法比没有更糟——真正需要
    复杂联动时应该改 schema，而不是让前端猜。
    """
    condition = depends.get(key)
    if not isinstance(condition, dict):
        return []
    return [{"key": str(k), "value": v} for k, v in condition.items()]


# 指令摘要的展示契约：manifest 声明 `input_schema.x-comment` 模板，形如
#   "点击%selector%：%button%%clickType%"
# 按 `%field%` 切成 text/field token。字段 token 带 `field`，前端才能从摘要直达参数面板。
# 没声明的命令走兼容摘要（中文标签 + 枚举中文），不批量改 86 条 manifest。
_COMMENT_FIELD = re.compile(r"%([A-Za-z_][A-Za-z0-9_]*)%")
_SUMMARY_TEMPLATE_LIMIT = 50
_SUMMARY_FALLBACK_LIMIT = 16


def _summary_value(prop: dict[str, Any], value: Any) -> str:
    """把参数值摊成展示文本：枚举走 `x-enum-labels`，数组逐项取标签。"""
    labels = prop.get("x-enum-labels") or {}
    if isinstance(value, list):
        return "、".join(str(labels.get(str(item), item)) for item in value)
    if value is None or value == "":
        return ""
    if isinstance(value, str):
        if is_python_value(value):
            # 「这一格是 Python」由 token 的 tag（配色 + tooltip）表达；正文再挂
            # `{{py: …}}` 外壳，卡片上就只剩一串语法噪点，还挤掉真正要看的那截代码。
            return python_source(value)
        reference = REFERENCE_RE.fullmatch(value)
        if reference:
            # 卡片已经有紫色「变量」胶囊，正文再写 {{webpage}} 只会增加噪音。
            return reference.group(1)
    return str(labels.get(str(value), value))


# 定位器摘要：xpath/css 超长时硬截断会截在最没信息量的地方。2026-12-10 实测 xhs
# 流程：`xpath:(//*[normalize-space(.)='筛选' and not(.//*[normalize-space(.)='筛选'])])[1]`
# 截成 `xpath:(//*[normalize-space(.)='筛选' and not(.//*[normalize-s…`，一行里全是对
# 方括号，而「筛选 / 最新 / 一天内」这三个真正能区分它们的词全被切掉了，六张卡片看
# 起来一模一样。这里改成提语义锚点：文本谓词 > 属性 > 末级选择器 > 原样截断（不发明）。
_XPATH_LITERALS = (
    re.compile(r"normalize-space\(\s*\.?\s*\)\s*=\s*['\"]([^'\"]{1,40})['\"]"),
    re.compile(r"(?:text|string)\s*\(\s*\)\s*=\s*['\"]([^'\"]{1,40})['\"]"),
    re.compile(r"contains\s*\([^,]{1,80}?,\s*['\"]([^'\"]{1,40})['\"]"),
)
_XPATH_ID = re.compile(r"@id\s*=\s*['\"]([^'\"]{1,40})['\"]")
_XPATH_ATTR = re.compile(r"@([A-Za-z-]+)\s*=\s*['\"]([^'\"]{1,40})['\"]")
_CSS_LAST_SEGMENT = re.compile(r"(?:^|[\s>~+])([#.]?[A-Za-z][\w.#-]*)\s*$")


def _split_candidates(body: str) -> list[str]:
    """按**顶层**逗号切多候选定位器。

    不能直接 ``body.split(",")``：`contains(text(),'确定')` 的逗号在括号里，切开会
    把函数参数当成第二个候选，于是字面量提取失配、退到属性锚点，显示出 `文本「x」`
    这种莫名其妙的短语（2026-12-10 实测踩到）。
    """
    parts: list[str] = []
    buf: list[str] = []
    depth = 0
    for char in body:
        if char in "([":
            depth += 1
        elif char in ")]":
            depth = max(0, depth - 1)
        if char == "," and depth == 0:
            parts.append("".join(buf).strip())
            buf = []
            continue
        buf.append(char)
    parts.append("".join(buf).strip())
    return [part for part in parts if part]


def _brief_selector(text: str) -> str:
    """长定位器 → 短语；认不出就返回空串，调用方退回原样截断（绝不编造）。"""
    body = text.strip()
    lower = body.lower()
    for prefix in ("xpath:", "css:", "uia:"):
        if lower.startswith(prefix):
            body = body[len(prefix) :].strip()
            break
    if not body:
        return ""
    # `a, b, c` 是同一字段的多个候选定位器，报第一个 + 剩余数量（点开才知道全部）
    parts = _split_candidates(body)
    extra = len(parts) - 1
    suffix = f" +{extra}" if extra > 0 else ""
    first = parts[0] if parts else body
    for pattern in _XPATH_LITERALS:
        found = pattern.search(first)
        if found:
            return f"文本「{found.group(1)}」{suffix}"
    found_id = _XPATH_ID.search(first)
    if found_id:
        return f"#{found_id.group(1)}{suffix}"
    found_attr = _XPATH_ATTR.search(first)
    if found_attr:
        return f"@{found_attr.group(1)}={found_attr.group(2)}{suffix}"
    if " > " in first or "//" in first or first.startswith((".", "#")):
        tail = _CSS_LAST_SEGMENT.search(first)
        if tail:
            return f"{tail.group(1)}{suffix}"
    return ""


def _brief(value: str, limit: int) -> str:
    if len(value) <= limit:
        return value
    brief = _brief_selector(value)
    if brief:
        # 缩出来的锚点还是超限时，截**锚点**而不是退回原串：`@placeholder=请…` 比
        # `xpath://input[@pl…` 有用得多。
        return brief if len(brief) <= limit else brief[: limit - 1] + "…"
    return value[: limit - 1] + "…"


def _token_tag(
    prop: dict[str, Any],
    field: str,
    raw: Any,
    modes: dict[str, str] | None,
    element_refs: dict[str, str] | None,
) -> str:
    """摘要 token 的**语法类别**：卡片按它上色，一眼看出这个值是死的还是活的。

    这是影刀 `SpanType` 的对应物，但分类轴不同——影刀分的是「图标 / 文本 / 带底色 /
    可点击 / 截断」（纯视觉），我们分的是**值的来源**：元素引用、整串引用、混排、
    Python 源码、枚举、字面量。排错时最想立刻知道的正是这个：这一步点的是写死的
    选择器，还是运行期才定的变量。

    判定次序：元素引用最先（它的值不在 `with_` 里，只是个名字），然后 python 模式
    （`_exprModes` 只剩这一档），最后看值里有没有引用。
    """
    if element_refs and field in element_refs:
        return "element"
    mode = (modes or {}).get(field)
    if mode == "python":
        return "python"
    if isinstance(raw, str) and "{{" in raw:
        # 整串一个引用 = 这格就是那个变量；与文本混排 = 拼出来的文本（只有 x-fx 字段能这么写）
        return "variable" if REFERENCE_RE.fullmatch(raw) else "expr"
    if prop.get("x-enum-labels"):
        return "enum"
    return "plain"


def _field_token(
    command: str,
    properties: dict[str, Any],
    field: str,
    with_: dict[str, Any],
    *,
    limit: int,
    prefix: str = "",
    element_refs: dict[str, str] | None = None,
    modes: dict[str, str] | None = None,
) -> dict[str, str]:
    prop = properties.get(field) or {}
    raw = with_.get(field)
    value = raw
    # ref-only：被引用参数不进 with_，元素名只存在 elementRefs。摘要必须认这个
    # 唯一真值源，否则「在输入框输入」这类卡片会把操作对象整个丢掉。
    if value is None and element_refs and field in element_refs:
        value = element_refs[field]
    if value is None and "default" in prop:
        value = prop.get("default")
    if value is None and prop.get("x-enum-source") == "webpages":
        value = "当前网页"
    full = _summary_value(prop, value)
    text = _brief(full, limit)
    label = field_label(field, command)
    return {
        "kind": "field",
        "field": field,
        "label": label,
        # 类别取自**原始** with_ 值（raw），不是回填后的：被引用的字段回填的是元素名，
        # 拿它去判「是不是变量引用」会把元素误标成变量。
        "tag": _token_tag(prop, field, raw, modes, element_refs),
        "text": f"{prefix}{text}",
        "fullText": f"{prefix}{full}",
    }


def _summary_tokens(
    command: str,
    with_: dict[str, Any],
    element_refs: dict[str, str] | None = None,
    modes: dict[str, str] | None = None,
) -> tuple[list[dict[str, str]], str]:
    """返回 `(tokens, summary)`；这条函数是卡片摘要的唯一事实源。

    `element_refs` 是节点的 `elementRefs`（参数名 → 元素资产名）：ref-only 契约下
    被引用字段不在 `with_` 里，展示层必须从同一份引用取回操作对象。
    `modes` 是节点的 `_exprModes`（字段 → fx/python）：token 的语法类别要靠它，
    否则 `[变量]` 会和字面量长得一样。
    """
    manifest = _catalog_snapshot().get(command)
    schema = dict(getattr(manifest, "input_schema", None) or {})
    properties = dict(schema.get("properties") or {})
    template = schema.get("x-comment")

    if isinstance(template, str) and template.strip():
        tokens: list[dict[str, str]] = []
        cursor = 0
        for match in _COMMENT_FIELD.finditer(template):
            literal = template[cursor : match.start()]
            if literal:
                tokens.append({"kind": "text", "text": literal, "fullText": literal})
            field = match.group(1)
            token = _field_token(
                command,
                properties,
                field,
                with_,
                limit=_SUMMARY_TEMPLATE_LIMIT,
                element_refs=element_refs,
                modes=modes,
            )
            # 可选字段没填就整段省掉，别把「待设置」拼进自然语言摘要。
            if token["text"]:
                tokens.append(token)
            cursor = match.end()
        literal = template[cursor:]
        if literal:
            tokens.append({"kind": "text", "text": literal, "fullText": literal})
        summary = re.sub(r"\s+", " ", "".join(t["text"] for t in tokens)).strip()
        return tokens, summary

    parts: list[dict[str, str]] = []
    keys = [k for k in with_ if not str(k).startswith("_")]
    # 没声明 x-comment 的元素操作（waitFor/hover 等）也得看见操作对象；
    # 元素 token 放最前，后面仍是最多两个参数 + 余数，别让元素把参数挤掉。
    for field in element_refs or {}:
        token = _field_token(
            command,
            properties,
            str(field),
            with_,
            limit=_SUMMARY_TEMPLATE_LIMIT,
            element_refs=element_refs,
            modes=modes,
        )
        if token["text"]:
            parts.append(token)
    for key in keys[:2]:
        token = _field_token(
            command,
            properties,
            str(key),
            with_,
            limit=_SUMMARY_FALLBACK_LIMIT,
            prefix=f"{field_label(str(key), command)}=",
            element_refs=element_refs,
            modes=modes,
        )
        parts.append(token)
    fallback: list[dict[str, str]] = []
    for index, token in enumerate(parts):
        if index:
            fallback.append({"kind": "text", "text": " ", "fullText": " "})
        fallback.append(token)
    if len(keys) > 2:
        tail = f"  +{len(keys) - 2}"
        fallback.append({"kind": "text", "text": tail, "fullText": tail})
    return fallback, "".join(t["text"] for t in fallback)


def _compact(value: Any, limit: int = 18) -> str:
    text = (
        _summary_value({}, value)
        if isinstance(value, str)
        else json.dumps(value, ensure_ascii=False)
    )
    return _brief(text, limit)


def _control_token(
    field: str, label: str, raw: Any, text: str, tag: str = "plain"
) -> dict[str, str]:
    """控制节点的参数 token：与指令卡片同构，点一下就能落到对应参数。

    `tag` 与指令摘要共用一套词汇（plain / variable / expr / enum），前端只按它上色，
    不在这里另造类别。
    """
    return {
        "kind": "field",
        "field": field,
        "label": label,
        "text": text,
        "fullText": text,
        "tag": tag,
    }


def _control_tag(raw: Any) -> str:
    """控制字段的语法类别：整串 `{{x}}` 是变量，混排是表达式，其余是字面量。"""
    if isinstance(raw, str) and "{{" in raw:
        return "variable" if REFERENCE_RE.fullmatch(raw) else "expr"
    return "plain"


def _text_token(text: str) -> dict[str, str]:
    return {"kind": "text", "text": text, "fullText": text}


def _condition_tokens(condition: dict[str, Any]) -> list[dict[str, str]]:
    # 新插入的 if 条件左值留空（不能编造 {{inputs.xxx}}，编译期会查引用是否存在），
    # 卡片上要直说「待设置」，别显示成 " truthy" 这种像坏了的样子。
    left = condition.get("left")
    if left in (None, ""):
        return [_text_token("待设置条件")]
    op = str(condition.get("op") or "")
    tokens = [
        _control_token("left", "左值", left, _compact(left), _control_tag(left)),
        _text_token(" "),
        _control_token("op", "条件操作符", op, load_op_labels().get(op, op), "enum"),
    ]
    right = condition.get("right")
    if right not in (None, ""):
        tokens.extend(
            [
                _text_token(" "),
                _control_token("right", "右值", right, _compact(right), _control_tag(right)),
            ]
        )
    return tokens


# 分支组行文案的唯一事实源是 i18n.js 的 branchLabels 块（冻结区只读，原型侧解析）。
# 不能复用 i18n._parse_flat：它的键字符类不含冒号，会把 "try:children" 错配成
# children:"尝试执行"，反过来覆盖真正的 children:"主体"。
_BRANCH_KV = re.compile(r'"?([\w:$.-]+)"?\s*:\s*"((?:[^"\\]|\\.)*)"')


def _branch_labels() -> dict[str, str]:
    """读 branchLabels；读不到回退空表，组行显示键名原文（缺中文看得见）。"""
    try:
        text = _I18N_PATH.read_text(encoding="utf-8")
    except OSError:
        return {}
    return {
        m.group(1): m.group(2)
        for m in _BRANCH_KV.finditer(_block(text, "branchLabels"))
    }


class _Flattener:
    """AST → 卡片行。容器节点占一行，if/try 的 then/catch 用虚拟组行表示。"""

    def __init__(self, labels: dict[str, str]) -> None:
        self.labels = labels
        self.branch_labels = _branch_labels()
        self.cards: list[dict[str, Any]] = []
        self._seq = 0

    def branch_label(self, key: str) -> str:
        """分支文案：i18n 的 branchLabels → 键名原文缺中文时看得见。"""
        return self.branch_labels.get(key) or key

    def add(
        self, parent_id: str = "", branch: str = "", index: int = 0, **card: Any
    ) -> None:
        """每张卡片都带上自己在 AST 里的位置，拖拽落点才不用前端去猜树形。"""
        if card.get("kind") != "group":
            self._seq += 1
            card.setdefault("no", self._seq)
        card.setdefault("parentId", parent_id)
        card.setdefault("branch", branch)
        card.setdefault("index", index)
        card.setdefault("summaryTokens", [])
        self.cards.append(card)

    def group(
        self,
        label: str,
        depth: int,
        parent_id: str = "",
        branch: str = "",
        index: int = 0,
    ) -> None:
        """虚拟组行同时是「往这条分支插节点」的锚点：前端选中它后把 parentId+branch 传回来。

        文案来自 i18n.js 的 branchLabels；steps 让前端区分「空分支落点卡」和
        「已有一个节点还挂着标题」——后者要压成细色带，不能继续顶着标题。

        index 取该分支当前长度：拖到组行上一律插在这条分支的末尾。
        """
        self.add(
            parent_id,
            branch,
            index,
            kind="group",
            label=label,
            steps=index,
            depth=depth,
            command="",
            summary="",
            id=f"{parent_id}::{branch}" if parent_id and branch else "",
            parentId=parent_id,
            # branch 已由 add 的位置参数 setdefault，这里不能再传同名关键字
        )

    def walk(
        self,
        node: dict[str, Any],
        depth: int,
        parent_id: str = "",
        branch: str = "",
        index: int = 0,
    ) -> None:
        """parent_id / branch / index 是这张卡片在 AST 中的落点，递归时逐层往下带。"""
        kind = node.get("type")
        node_id = node.get("id", "")

        def emit(**card: Any) -> None:
            self.add(parent_id, branch, index, **card)

        def children(key: str, child_depth: int) -> None:
            for i, child in enumerate(node.get(key) or []):
                self.walk(child, child_depth, node_id, key, i)

        if kind == "action":
            command = node.get("command", "")
            tokens, summary = _summary_tokens(
                command,
                node.get("with") or {},
                node.get("elementRefs") or {},
                {
                    key: "python" for key, value in (node.get("with") or {}).items()
                    if is_python_value(value)
                },
            )
            note = str(node.get("_comment") or "").strip()
            emit(
                kind="action",
                id=node_id,
                depth=depth,
                command=command,
                label=self.labels.get(command, command),
                comment=note,
                # 备注回答「为什么做」，摘要回答「做什么」；两者分别下发，
                # 写了备注也不能把实际操作对象与参数从卡片上抹掉。
                summary=summary,
                summaryTokens=tokens,
            )
        elif kind == "return":
            value = node.get("value")
            tokens: list[dict[str, str]] = []
            if value not in (None, ""):
                tokens = [
                    _control_token(
                        "value", "返回值", value, _compact(value, 24), _control_tag(value)
                    )
                ]
            emit(
                kind="return",
                id=node_id,
                depth=depth,
                command="return",
                label="返回",
                summary="".join(token["text"] for token in tokens),
                summaryTokens=tokens,
            )
        elif kind == "sequence":
            children("children", depth)
        elif kind == "if":
            cond = node.get("condition") or {}
            cond_tokens = _condition_tokens(cond)
            emit(
                kind="if",
                id=node_id,
                depth=depth,
                command="if",
                label="如果",
                summary="".join(token["text"] for token in cond_tokens),
                summaryTokens=cond_tokens,
            )
            self.group(
                self.branch_label("then"),
                depth + 1,
                node_id,
                "then",
                len(node.get("then") or []),
            )
            children("then", depth + 1)
            self.group(
                self.branch_label("else"),
                depth + 1,
                node_id,
                "else",
                len(node.get("else") or []),
            )
            children("else", depth + 1)
        elif kind in ("forEach", "forEachElement", "forRange", "while"):
            if kind == "forEach":
                label = "循环每一项"
                items = node.get("items")
                tokens = [
                    _text_token("逐项处理"),
                    _control_token(
                        "items", "遍历对象", items, _compact(items, 24), _control_tag(items)
                    ),
                    _text_token("，当前项作为"),
                    _control_token(
                        "item_var",
                        "循环变量名",
                        node.get("item_var"),
                        str(node.get("item_var") or ""),
                        "plain",
                    ),
                ]
            elif kind == "forEachElement":
                label = "循环相似元素"
                # §P：单卡自带 selector（字面串或元素引用）；items 是降糖内部字段，
                # 磁盘上不再出现，摘要只展示 selector。兼容旧资产里残留的 items。
                selector = node.get("selector") or (node.get("elementRefs") or {}).get("selector")
                tokens = [
                    _text_token("查找相似元素"),
                    _control_token(
                        "selector", "选择器", selector,
                        _compact(selector, 28), _control_tag(selector)
                    ),
                    _text_token("，逐个作为"),
                    _control_token(
                        "item_var",
                        "循环变量名",
                        node.get("item_var"),
                        str(node.get("item_var") or ""),
                        "plain",
                    ),
                ]
            elif kind == "forRange":
                label = "次数循环"
                start, end = node.get("start", 0), node.get("end", 24)
                step = node.get("step", 1)
                tokens = [
                    _text_token("从"),
                    _control_token(
                        "start", "开始值", start, _compact(start, 12), _control_tag(start)
                    ),
                    _text_token("到"),
                    _control_token("end", "结束值", end, _compact(end, 24), _control_tag(end)),
                    _text_token("（不含），步长"),
                    _control_token("step", "步长", step, _compact(step, 12), _control_tag(step)),
                    _text_token("，当前值作为"),
                    _control_token(
                        "item_var",
                        "循环变量名",
                        node.get("item_var", "i"),
                        str(node.get("item_var", "i")),
                        "plain",
                    ),
                ]
            else:
                label = "条件循环"
                tokens = _condition_tokens(node.get("condition") or {})
            emit(
                kind=kind,
                id=node_id,
                depth=depth,
                command=kind,
                label=label,
                summary="".join(token["text"] for token in tokens),
                summaryTokens=tokens,
            )
            self.group(
                self.branch_label("children"),
                depth + 1,
                node_id,
                "children",
                len(node.get("children") or []),
            )
            children("children", depth + 1)
        elif kind == "break":
            emit(
                kind="break", id=node_id, depth=depth, command="break", label="跳出循环", summary=""
            )
        elif kind == "continue":
            emit(
                kind="continue",
                id=node_id,
                depth=depth,
                command="continue",
                label="继续下次循环",
                summary="",
            )
        elif kind == "try":
            emit(kind="try", id=node_id, depth=depth, command="try", label="尝试", summary="")
            self.group(
                self.branch_label("try:children"),
                depth + 1,
                node_id,
                "children",
                len(node.get("children") or []),
            )
            children("children", depth + 1)
            self.group(
                self.branch_label("catch"),
                depth + 1,
                node_id,
                "catch",
                len(node.get("catch") or []),
            )
            children("catch", depth + 1)
        else:
            emit(
                kind="unknown",
                id=node_id,
                depth=depth,
                command=kind or "?",
                label=f"未知节点 {kind}",
                summary="",
            )


def _preview_description(cid: str, schema: dict[str, Any]) -> str:
    """预览里的「这条做什么」：模板按默认值渲染，缺值的参数显示成【字段名】。

    直接摊模板会读成「【鼠标按钮】【点击方式】【操作目标】的【点击位置】」——默认值
    本来是已知的（左键单击 / 元素中心），把它渲染出来才像一句话；剩下真正需要用户
    填的格子仍标成字段名，和右侧参数面板的标签一一对应。
    """
    template = str(schema.get("x-comment") or "")
    if not template.strip():
        return ""
    properties = dict(schema.get("properties") or {})

    def fill(match: re.Match[str]) -> str:
        field = match.group(1)
        prop = properties.get(field) or {}
        value = prop.get("default")
        if value is None and prop.get("x-enum-source") == "webpages":
            value = "当前网页"
        if value is None or value == "":
            return f"【{field_label(field, cid)}】"
        return _summary_value(prop, value)

    return re.sub(r"%([^%]+)%", fill, template)


def _command_overview(
    cid: str, manifest: CommandManifest, labels: dict[str, str]
) -> dict[str, Any]:
    """左栏选中预览：复用 manifest，不在前端另抄 111 条说明。"""
    schema = manifest.input_schema or {}
    description = _preview_description(cid, schema) or labels.get(cid, cid)
    required = [
        field_label(key, cid) for key in schema.get("required") or []
    ]
    outputs = [
        str(meta.get("label") or key)
        for key, meta in (getattr(manifest, "x_outputs", None) or {}).items()
        if not meta.get("hidden")
    ]
    return {
        "id": cid,
        "label": labels.get(cid, cid),
        "ns": cid.split(".")[0],
        "description": description,
        "required": required,
        "outputs": outputs,
    }


def _flow_label(path: Path, fallback: str) -> str:
    """顶栏下拉里显示流程名，而不是目录路径。

    以前 label 直接是 `examples/api-usage`，而画布标题写的是流程自己的 name
    （`API usage caller demo`）——同一个流程两个称呼，挑流程时对不上号。
    读不出 name（新文件还没填、或 json 坏了）才退回目录名。
    """
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return fallback
    name = str(data.get("name") or "").strip() if isinstance(data, dict) else ""
    return name or fallback


@api_method("rpa.bootstrap")
def bootstrap() -> dict[str, Any]:
    started = time.perf_counter()
    _scheduler_instance().start()
    catalog = _catalog_snapshot()
    labels = _display_names()
    commands = [
        _command_overview(cid, catalog[cid], labels)
        for cid in sorted(catalog)
    ]
    flows: list[dict[str, str]] = []
    # 一律相对 **WORKSPACE**：开发态它就是仓库根（行为与以前一致），冻结态是用户目录。
    # 以前这里写死 REPO/examples|workflows，打包后这两个目录不在包里 ⇒ 界面流程列表永远空。
    ws_root = WORKSPACE.resolve()
    sandbox_root = SANDBOX.resolve()
    for base in (ws_root / "examples", ws_root / "workflows", sandbox_root):
        if not base.is_dir():
            continue
        if base == sandbox_root:
            for wf in sorted(base.glob("*.json")):
                rel = (
                    wf.relative_to(ws_root).as_posix()
                    if wf.is_relative_to(ws_root)
                    else str(wf)
                )
                flows.append(
                    {
                        "path": rel,
                        "label": _flow_label(wf, f"sandbox/{wf.stem}"),
                    }
                )
            continue
        for wf in sorted(base.glob("*/workflow.json")):
            flows.append(
                {
                    "path": wf.relative_to(ws_root).as_posix(),
                    "label": _flow_label(
                        wf, f"{base.name}/{wf.parent.name}"
                    ),
                }
            )
    return {
        "commands": commands,
        "flows": flows,
        "catalogDigest": catalog.digest[:12],
        "catalogMs": round((time.perf_counter() - started) * 1000, 1),
        "bootMs": round((time.perf_counter() - _BOOT) * 1000, 1),
        "python": sys.version.split()[0],
        # 原型进程与「跑流程的子进程」是两个解释器，界面上必须能看出这一点。
        # 冻结态没有 python，只能走 rpa-core 可执行文件（见 _rpa_argv）。
        "runnerPython": str(_runner_python() or "未配置（用 rpa-core 可执行文件）"),
        "runsRoot": str(RUNS),
        "workspace": str(WORKSPACE),
        # 保留旧键：外部脚本按 `repo` 认工作区，冻结态它为空（没有仓库）。
        "repo": str(REPO) if REPO is not None else None,
    }


@api_method("rpa.openFlow")
def open_flow(path: str) -> dict[str, Any]:
    started = time.perf_counter()
    target = _flow_path(path)
    data, raw = _read_document(target)
    workflow = Workflow.model_validate(data)
    dumped = workflow.root.model_dump(mode="json", by_alias=True)
    flattener = _Flattener(_display_names())
    flattener.walk(dumped, 0)

    index: dict[str, Any] = {}

    def collect(node: dict[str, Any]) -> None:
        if node.get("id"):
            index[node["id"]] = node
        for key in _NESTED:
            for child in node.get(key) or []:
                collect(child)

    collect(dumped)
    # SHA 用于「保存前发现文件被别处改过」——打不开这个闸门就等于允许覆盖别人的编辑
    _flows[path] = {"nodes": index, "sha": _sha256(raw)}
    return {
        "id": workflow.id,
        "name": workflow.name,
        "inputs": workflow.inputs,
        "path": path,
        "sha": _sha256(raw)[:12],
        "cards": flattener.cards,
        "ms": round((time.perf_counter() - started) * 1000, 1),
    }


@api_method("rpa.nodeDetail")
def node_detail(path: str, node_id: str) -> dict[str, Any]:
    started = time.perf_counter()
    entry = _flows.get(path)
    if entry is None:
        open_flow(path)
        entry = _flows[path]
    node = entry["nodes"].get(node_id)
    described: dict[str, Any] = {"fields": [], "groups": []}
    outputs: list[dict[str, Any]] = []
    if node and node.get("type") == "action":
        described = _field_descriptors(node.get("command", ""), node)
        outputs = _output_descriptors(str(node.get("command") or ""), node)
    return {
        "id": node_id,
        "node": node,
        "fields": described["fields"],
        "groups": described["groups"],
        # 输出变量列与参数列一起回来：两者是同一张表单的两半，分两个 RPC 就会
        # 「参数先到、别名后到」，面板先画一次再抖一下。
        "outputs": outputs,
        "editable": bool(described["fields"]),
        "rpcMs": round((time.perf_counter() - started) * 1000, 2),
    }


def _is_in_loop(node: Any, target_id: str, in_loop: bool = False) -> bool:
    """判断 target_id 是否位于任意循环容器（forEach / forRange / while）内部。"""
    if not isinstance(node, dict):
        return False
    if node.get("id") == target_id:
        return in_loop
    child_in_loop = in_loop or node.get("type") in (
        "forEach", "forEachElement", "forRange", "while"
    )
    for key in _NESTED:
        for child in node.get(key) or []:
            if _is_in_loop(child, target_id, child_in_loop):
                return True
    return False


def _variable_type_items(workflow: Workflow, node_id: str) -> dict[str, str]:
    """变量静态类型：设置变量读 varType，输出别名读产出 manifest 的 output_schema。"""
    result: dict[str, str] = {}
    def walk(node: Any) -> None:
        if not isinstance(node, dict):
            return
        if node.get("type") == "action":
            with_map = dict(node.get("with") or {})
            manifest = _catalog_snapshot().get(str(node.get("command") or ""))
            write_field = str(((getattr(manifest, "x_var_write", None) or {}).get("field")) or "")
            name = str(with_map.get(write_field) or "") if write_field else ""
            # 「是不是变量写入目标」认 x-var-write；缺省 varType 按 manifest 默认（string）记，
            # 否则这类变量在树里退化成 unknown，`len():number` 就看不到了。
            if name:
                result[name] = str(with_map.get("varType") or "string")
            output_props = dict(
                (getattr(manifest, "output_schema", None) or {}).get("properties") or {}
            )
            for key, alias in dict(node.get("output_aliases") or {}).items():
                declared = dict(output_props.get(key) or {})
                typ = declared.get("type")
                if isinstance(typ, list):
                    typ = next((item for item in typ if item != "null"), "unknown")
                result[str(alias)] = str(typ or "unknown")
        for child_key in ("children", "then", "else", "catch"):
            for child in node.get(child_key) or []:
                walk(child)
    walk(workflow.root.model_dump(by_alias=True))
    return result


def _reference_children(name: str, type_name: str) -> list[dict[str, str]]:
    """fx 树里某一项可展开的零参方法（按该类型自己的声明）。

    ★ 不能写成「有方法就能展开」：字符串变量曾因此挂上网页对象的 `get_url()/get_title()`
    ——引用能编译过，运行期把会话 ID 当 URL 返回。
    """
    if type_name not in ("webPage", "string"):
        return []
    return [
        {
            "name": str(decl["label"]),
            "ref": f"{name}.{method}()",
            "kind": "method",
            "returns": str(decl["returns"]),
        }
        for method, decl in method_declarations(type_name).items()
        if decl.get("readOnly")
    ]


def _variable_item(
    name: str, scope: Any, origins: dict[str, str], value_types: dict[str, str]
) -> dict[str, Any]:
    type_name = "webPage" if name in scope.webpages else value_types.get(name, "unknown")
    item: dict[str, Any] = {
        "name": name,
        "ref": name,
        "origin": origins.get(name, ""),
        "type": type_name,
    }
    children = _reference_children(name, type_name)
    if children:
        item["children"] = children
    return item


@api_method("rpa.variableScopes")
def variable_scopes(path: str, node_id: str) -> dict[str, Any]:
    """该节点上能插入的变量清单。唯一权威是 `compiler.visible_scope`。

    插入文本的**语法口径**必须与编译器逐字一致，否则「点一下就插入」会立刻编译红：

    - 流程参数 → ``inputs.<名>``；
    - 用户变量 → 裸 ``<名>``（output_aliases 与 x-var-write 目标都算）；
    - 循环变量 → **只有** ``loop.<名>`` 这一种形态。编译器的 ``root == "loop"`` 分支
      才去 ``loop_vars`` 里找下一段，裸 ``<名>`` 会报 ``Unsupported reference root``。
      这一点极容易写错（本仓第一版判据就写错过）；
    - 错误变量 → 裸 ``<名>``（只在 catch 的词法范围内可见）。

    刻意**不列** ``steps.<节点 id>.outputs.<字段>``：那是自动路径，用户在菜单里点了也
    记不住节点 id；跨节点取输出应当给它起别名——别名可改、可联动（见
    ``rpa.saveNodeAliases``），自动路径两者都不行。

    每条只带 ``ref``（如 ``loop.row``），**不带**美元花括号或方括号：同一份清单要被
    普通模式与 fx 模式两种语法消费，语法由前端按当前模式决定。分组顺序固定为
    流程参数 → 变量 → 循环/错误变量，空组不返回。
    """
    target = _flow_path(path)
    document, _raw = _read_document(target)
    workflow = Workflow.model_validate(document)
    scope = visible_scope(workflow.root, _catalog_snapshot(), node_id)
    if scope is None:
        return {
            "ok": False,
            "code": "NODE_NOT_FOUND",
            "error": f"节点不存在：{node_id}",
            "nodeId": node_id,
            "groups": [],
        }
    origins = dict(scope.sources)
    value_types = _variable_type_items(workflow, node_id)
    loop_items = [
        {"name": name, "ref": f"loop.{name}", "origin": "循环", "type": "unknown"}
        for name in scope.loop_vars
    ]
    has_loop_scope = scope.loop_vars or _is_in_loop(document.get("root") or {}, node_id)
    if has_loop_scope and "index" not in scope.loop_vars:
        loop_items.append({"name": "index", "ref": "loop.index", "origin": "循环下标"})
    candidates: list[tuple[str, list[dict[str, str]]]] = [
        (
            "流程参数",
            [
                {"name": name, "ref": f"inputs.{name}", "origin": "流程输入", "type": "unknown"}
                for name in workflow.inputs
            ],
        ),
        (
            "变量",
            [_variable_item(name, scope, origins, value_types) for name in scope.variables],
        ),
        ("循环变量", loop_items),
        (
            "错误变量",
            [
                {"name": name, "ref": name, "origin": "catch", "type": "object"}
                for name in scope.error_vars
            ],
        ),
    ]
    groups = [{"label": label, "items": items} for label, items in candidates if items]
    return {
        "ok": True,
        "nodeId": node_id,
        "groups": groups,
        "total": sum(len(group["items"]) for group in groups),
    }


@api_method("rpa.listWebpages")
def list_webpages(path: str, node_id: str) -> dict[str, Any]:
    """该节点可引用的**网页对象**清单，供 `sessionId` 参数渲染成下拉。

    影刀口径（官方文档「填写输入框(web)」原文）：网页对象是「选择一个之前通过
    【打开网页】或【获取已打开的网页对象】指令创建的网页对象」——只能选、不能手打。
    所以这里返回的是**候选值**，不是提示清单；前端把它填成 `<select>`。

    ``webpages`` 直接取自 ``visible_scope``（编译期可见性的唯一权威），于是
    「下拉里能选到的」⊆「编译期认为存在的」天然成立，不会出现选中即编译红的项。
    判定「是不是网页对象」在 ``compiler._webpage_aliases`` 里，本函数不重复实现
    ——两处各写一份的话，一边放宽就会造出「下拉有、运行期说没有」的分裂。

    返回的 ``ref`` 是**裸名**（如 ``webpage``），不带花括号：语法由调用方决定，
    与 ``variableScopes`` 同口径。
    """
    target = _flow_path(path)
    document, _raw = _read_document(target)
    workflow = Workflow.model_validate(document)
    scope = visible_scope(workflow.root, _catalog_snapshot(), node_id)
    if scope is None:
        return {
            "ok": False,
            "code": "NODE_NOT_FOUND",
            "error": f"节点不存在：{node_id}",
            "nodeId": node_id,
            "webpages": [],
            "total": 0,
        }
    origins = dict(scope.sources)
    pages = [
        {
            "ref": name,
            # 来源节点 id 给界面显示「这个对象是哪一步开的」；缺失时留空，不编造。
            "nodeId": origins.get(name, ""),
            "label": f"{name}（{origins[name]}）" if origins.get(name) else name,
        }
        for name in scope.webpages
    ]
    return {
        "ok": True,
        "nodeId": node_id,
        "webpages": pages,
        "total": len(pages),
    }


def _compile(document: dict[str, Any]) -> dict[str, Any]:
    """编译并给出**可定位**的结论。

    `error` 是给人读的整段文本（CLI 同款口径，不改）；`errors` 是给画布用的结构化
    列表：每条 `{nodeId, message}`，`nodeId` 为空表示这条错误归不到具体节点（能力
    未授予、inputs 声明非法、模型层校验失败）。

    ★ 必须有这个字段：过去只有 `error` 文本，顶栏点「编译」失败后唯一的线索是浮层里
    一整段英文，用户还得自己拿它去流程里找是哪一行。结构性错误一条都定位不到时，
    前端就退化成只显示文本——但不能因为「有的错误定位不了」就不给能定位的那些。
    """
    try:
        workflow = Workflow.model_validate(document)
        plan = WorkflowCompiler(_catalog_snapshot()).compile(workflow, _all_capabilities())
    except WorkflowCompileError as exc:
        return {"ok": False, "error": str(exc), "errors": [_compile_error(str(exc), exc.node_id)]}
    except Exception as exc:  # noqa: BLE001 - 模型校验失败也是结论，不能吞
        text = f"{type(exc).__name__}: {exc}"
        return {"ok": False, "error": text, "errors": [_compile_error(text, None)]}
    return {
        "ok": True,
        "digest": plan.catalog_digest[:12],
        "capabilities": sorted(plan.required_capabilities),
        "workflowId": plan.workflow.id,
        "errors": [],
    }


def _compile_error(message: str, node_id: str | None) -> dict[str, str]:
    """错误条目构造的**唯一出口**：模型层错误与编译错误共用同一套「空 = 定位不到」。

    两条路径各写一份的代价是「改一处默认值只影响一半」，那样「把定位不到的错误
    硬填成某个节点」这种退化就有一半测不出来。
    """
    return {"nodeId": node_id or "", "message": message}


@api_method("rpa.saveNodeParams")
def save_node_params(
    path: str,
    node_id: str,
    params: dict[str, str],
    element_refs: dict[str, str] | None = None,
    expr_modes: dict[str, str] | None = None,
    aliases: dict[str, str] | None = None,
    comment: str | None = None,
) -> dict[str, Any]:
    """把参数表单的**全量**内容写成节点的 `with`。

    语义与 Qt `app.py` 的「应用参数」一致：`holder.raw["with"] = dict(values)` ——
    表单提交的是**整份参数**，不是补丁。空文本 = 未设置 = 该键不写进文件；布尔等于
    声明默认值同样不写（运行时缺省与显式设为默认等价，写进去只是噪声）。

    ★ 因此**必须**校验提交完整性：前端漏传一个键就成了「悄悄删掉一个参数」。
    提交键集合不覆盖「声明集合 ∪ 原有集合」时直接拒绝（`INCOMPLETE_SUBMIT`），
    宁可报错也不猜。

    `element_refs` 同理是**全量**（网页端「解除引用」的落点）：传 None 表示不碰
    `elementRefs`；传空 dict 表示清空该节点的全部引用。ref-only 契约下被引用字段
    不在 `with` 里，解除后若没补上值，编译会如实报缺参数——这是该有的结果，不替
    用户猜一个选择器。

    `expr_modes` 同样是**全量**（`{字段: "python"}`）：传 None 表示不碰，传空 dict
    表示该节点不再有 Python 表达式字段。整理规则见 `_clean_expr_modes`——值被清空的
    字段一律**撤销**（并回报在 `modesCleared` 里），不给用户留一个看着开着、实际不
    生效的模式。fx 不是模式：混排能力由 manifest 的 `x-fx` 决定（M127）。

    `aliases` 是**同一张表单**上的输出变量列（同样全量，空串 = 删别名）：传 None
    表示不碰 `output_aliases`。它与参数走同一次写盘、同一次编译——分成两个 RPC
    就会出现「参数存进去了、别名被拒了」的半成功状态，用户既不知道文件到了哪一步，
    也没法撤销。改名联动也在这一条路径里（见 `_rename_refs`）。

    顺序：SHA 闸门 → 定位 → 完整性校验 → 逐键转换 → 引用写回 → 模式整理 →
    别名闸门（含改名联动）→ 全量模型复校 → 编码比对 → 落盘 → 编译。任一步不过就
    **不写盘**。
    """
    started = time.perf_counter()
    target = _flow_path(path)
    document, raw = _read_document(target)

    entry = _flows.get(path)
    if entry is not None and entry["sha"] != _sha256(raw):
        return {
            "ok": False,
            "code": "FLOW_CHANGED",
            "error": "文件在打开后被其他程序改过，已拒绝覆盖（重新打开流程再改）",
            "saved": False,
            "ms": round((time.perf_counter() - started) * 1000, 1),
        }

    node = _find_node(document, node_id)
    if node is None:
        return {
            "ok": False,
            "code": "NODE_NOT_FOUND",
            "error": f"节点不存在：{node_id}",
            "saved": False,
            "ms": round((time.perf_counter() - started) * 1000, 1),
        }
    if node.get("type") != "action":
        return {
            "ok": False,
            "code": "NODE_NOT_EDITABLE",
            "error": f"参数表单只改 action 节点，{node.get('type')} 节点请用结构表单",
            "saved": False,
            "ms": round((time.perf_counter() - started) * 1000, 1),
        }

    manifest = _catalog_snapshot().get(node.get("command", ""))
    schema = dict(getattr(manifest, "input_schema", None) or {})
    properties = dict(schema.get("properties") or {})
    with_map = {k: v for k, v in dict(node.get("with") or {}).items() if not _is_reserved(k)}
    reserved = {k: v for k, v in dict(node.get("with") or {}).items() if _is_reserved(k)}

    editable = {
        key
        for key, declared in properties.items()
        if not any(dict(declared or {}).get(flag) for flag in _HIDDEN_FLAGS)
    }
    hidden_keys = {k for k in with_map if k in properties and k not in editable}
    # hidden 字段不给入口，所以也不能要求前端提交它——它的值由「原样保留」兜住。
    # 不做这一道，任何 with 里带着 flowDir 的节点都会永远保存不了（INCOMPLETE_SUBMIT）。
    expected = editable | (set(with_map) - hidden_keys)
    missing = sorted(expected - set(params))
    if missing:
        return {
            "ok": False,
            "code": "INCOMPLETE_SUBMIT",
            "error": f"提交缺少 {len(missing)} 个参数，拒绝按「未设置」处理（会静默丢参数）："
            + "、".join(missing[:6])
            + ("…" if len(missing) > 6 else ""),
            "missing": missing,
            "saved": False,
            "ms": round((time.perf_counter() - started) * 1000, 1),
        }

    rejected: list[dict[str, str]] = []
    next_with: dict[str, Any] = {}
    cleared: list[str] = []
    active_modes = (
        {str(k): str(v or "") for k, v in expr_modes.items()}
        if expr_modes is not None
        else {
            str(k): "python" for k, v in dict(node.get("with") or {}).items()
            if is_python_value(v)
        }
    )
    for key, text in params.items():
        if key not in expected:
            rejected.append({"key": key, "reason": "既不在命令声明里、也不在节点现有参数里"})
            continue
        declared = dict(properties.get(key) or {})
        contract, source = _type_contract(declared, with_map.get(key), present=key in with_map)
        text = "" if text is None else str(text)
        if text == "":
            if key in with_map:
                cleared.append(key)
            continue  # 未设置 ⇒ 不写进 with
        mode = active_modes.get(key, "")
        is_expr = bool(
                (
                    mode == "python"
                    and declared_capabilities(dict(declared))["x-python"]
                )
            # x-fx 字段里只要出现引用就按表达式存：整串引用要保类型（array/object 参数），
            # 混排要保住整段文本，都不能拿去按字面 JSON 强转。
            or (declared_capabilities(dict(declared))["x-fx"] and has_refs(text))
        )
        if is_expr:
            # python 模式与含引用的 fx 字段存的是表达式公式本身，
            # 保留原字符串，不按字面类型（如 integer/object）强转
            next_with[key] = as_python_value(text) if mode == "python" else text
            continue
        try:
            value = _coerce(contract, text)
        except ValueError as exc:
            rejected.append({"key": key, "reason": str(exc)})
            continue
        if contract == "boolean" and declared.get("default") is value:
            if key in with_map:
                cleared.append(key)
            continue  # 与声明默认值相同 ⇒ 视为未设置
        if source == "existing" and _infer_type(value) != _infer_type(with_map[key]):
            # 按既有值推断出来的契约，改完类型也必须一致，否则就是换了参数形状
            rejected.append(
                {
                    "key": key,
                    "reason": (
                        f"类型变了：原值 {_infer_type(with_map[key])}，"
                        f"输入 {_infer_type(value)}（manifest 未声明该参数，只能沿用原类型）"
                    ),
                }
            )
            continue
        next_with[key] = value
    if rejected:
        return {
            "ok": False,
            "code": "INVALID_VALUE",
            "error": "参数不合法，未写盘："
            + "；".join(f"{r['key']} — {r['reason']}" for r in rejected),
            "rejected": rejected,
            "saved": False,
            "ms": round((time.perf_counter() - started) * 1000, 1),
        }

    # 表达式模式：整理放在写回之前——它可能整条拒绝（声明里没有这个能力），
    # 那种情况下 node 必须还是原样，不能改了一半才发现不合法。
    clean_modes: dict[str, str] | None = None
    modes_cleared: list[str] = []
    if expr_modes is not None:
        clean_modes, mode_rejected, modes_cleared = _clean_expr_modes(
            expr_modes, next_with, properties
        )
        if mode_rejected:
            return {
                "ok": False,
                "code": "INVALID_VALUE",
                "error": "表达式模式不合法，未写盘："
                + "；".join(f"{r['key']} — {r['reason']}" for r in mode_rejected),
                "rejected": mode_rejected,
                "saved": False,
                "ms": round((time.perf_counter() - started) * 1000, 1),
            }

    node["with"] = {**reserved, **{k: with_map[k] for k in hidden_keys}, **next_with}
    if comment is not None:
        note = str(comment).strip()
        if note:
            node["_comment"] = note
        else:
            node.pop("_comment", None)
    # 值自身已带 Py 标记，删除旧的旁路状态，不双写。
    node.pop("_exprModes", None)
    if element_refs is not None:
        cleaned: dict[str, str] = {}
        for key, ref in dict(element_refs).items():
            key, ref = str(key), str(ref).strip()
            if not ref:
                continue
            if not _valid_element_name(ref):
                return {
                    "ok": False,
                    "code": "INVALID_VALUE",
                    "error": f"元素引用名不合法，未写盘：{key} → {ref}",
                    "saved": False,
                    "ms": round((time.perf_counter() - started) * 1000, 1),
                }
            cleaned[key] = ref
        if cleaned:
            node["elementRefs"] = cleaned
        else:
            node.pop("elementRefs", None)
    aliases_added: list[str] = []
    aliases_removed: list[str] = []
    renames: dict[str, str] = {}
    ref_hits: list[dict[str, Any]] = []
    py_skipped: list[dict[str, str]] = []
    if aliases is not None:
        previous_aliases = dict(node.get("output_aliases") or {})
        clean_aliases, alias_problems, renames = _prepare_aliases(document, node, aliases)
        if alias_problems:
            return {
                "ok": False,
                "code": "INVALID_VALUE",
                "error": "输出别名不合法，未写盘：" + "；".join(alias_problems),
                "saved": False,
                "ms": round((time.perf_counter() - started) * 1000, 1),
            }
        if clean_aliases:
            node["output_aliases"] = clean_aliases
        else:
            node.pop("output_aliases", None)
        aliases_added = sorted(set(clean_aliases) - set(previous_aliases))
        aliases_removed = sorted(set(previous_aliases) - set(clean_aliases))
        ref_hits, py_skipped = _rename_refs(document, renames)

    added = sorted(set(next_with) - set(with_map))
    removed = sorted(set(with_map) - set(next_with))
    finished = _finish_save(document, raw, target, path, started)
    if not finished["ok"]:
        return finished
    finished.update({"added": added, "removed": removed, "modesCleared": modes_cleared})
    if aliases is not None:
        finished.update(
            {
                "aliases": clean_aliases,
                "aliasesAdded": aliases_added,
                "aliasesRemoved": aliases_removed,
                "renamed": renames,
                "refs": ref_hits,
                "pySkipped": py_skipped,
            }
        )
    return finished


def _finish_save(
    document: dict[str, Any],
    raw: bytes,
    target: Path,
    path: str,
    started: float,
) -> dict[str, Any]:
    """保存流水线的公共尾段：模型复校 → 编码比对 → 落盘 → 编译 → 重开流程。

    参数表单、输出别名、改名联动三个入口共用这一条。**必须共用**：编码口径
    （UTF-8 / indent=2 / ensure_ascii=False / 末尾换行）与「编译结论一定回传」这两件事
    只该有一份实现，两份就会漂；漂了的表现是「另一个入口存出来的文件多一个空行」这种
    查不出源头的事，以及「这个入口存完没有编译结果」这种前端要分叉处理的事。

    失败时返回 ``{"ok": False, ...}``（此时**没有写盘**），成功时返回完整回执。
    """
    try:
        Workflow.model_validate(document)
    except Exception as exc:  # noqa: BLE001 - 校验失败按「不写盘」处理，把原因带回去
        return {
            "ok": False,
            "code": "INVALID_WORKFLOW",
            "error": f"改完结构不合法，未写盘：{type(exc).__name__}: {exc}",
            "saved": False,
            "ms": round((time.perf_counter() - started) * 1000, 1),
        }

    encoded = _encode_document(document)
    changed = encoded != raw
    if changed:
        target.write_bytes(encoded)
    return {
        "ok": True,
        "saved": changed,
        "changed": changed,
        "bytes": [len(raw), len(encoded)],
        "sha": _sha256(encoded)[:12],
        "ms": round((time.perf_counter() - started) * 1000, 1),
        "compile": _compile(document),
        "flow": open_flow(path),
    }


def _iter_actions(node: dict[str, Any]):
    """按流程顺序遍历所有 action 节点（与 compiler 的遍历次序一致）。"""
    if not isinstance(node, dict):
        return
    if node.get("type") == "action":
        yield node
    for key in _NESTED:
        for child in node.get(key) or []:
            yield from _iter_actions(child)


def _alias_owners(document: dict[str, Any], exclude: str) -> dict[str, str]:
    """全流程已被占用的变量名 → 声明它的节点 id（``exclude`` = 当前节点，不算占用）。

    两类来源与 compiler 的 `_declared_names` 同口径：`output_aliases` 的值，以及
    `x-var-write` 命令里 varName 的字面量（引用形态静态无法确定，跳过）。
    """
    owners: dict[str, str] = {}
    for action in _iter_actions(document.get("root") or {}):
        action_id = str(action.get("id") or "")
        if action_id == exclude:
            continue
        for alias in (action.get("output_aliases") or {}).values():
            if alias:
                owners[str(alias)] = action_id
        manifest = _catalog_snapshot().get(str(action.get("command") or ""))
        field = ((getattr(manifest, "x_var_write", None) or {}).get("field")) or ""
        if not field:
            continue
        target = (action.get("with") or {}).get(field)
        if isinstance(target, str) and target and "{{" not in target:
            owners.setdefault(target, action_id)
    return owners


def _lexical_var_owners(document: dict[str, Any]) -> dict[str, str]:
    """循环变量 / 错误变量名 → 声明它的控制流节点 id。

    它们不是 `output_aliases`，但落在**同一条查找链**上：`resolver._lookup` 先查
    `scopes["variables"]`、查不到才看作用域根，所以一个与循环变量同名的别名会
    **静默遮蔽**循环变量——循环体里写 `[item]` 拿到的是别名值，不是当前元素。
    这种错不报异常、只是结果不对，因此与「别名重名」同等对待：写盘前拒掉。
    """
    owners: dict[str, str] = {}

    def walk(node: Any) -> None:
        if not isinstance(node, dict):
            return
        node_id = str(node.get("id") or "")
        if node.get("type") in ("forEach", "forEachElement", "forRange"):
            name = node.get("item_var")
            if isinstance(name, str) and name:
                owners.setdefault(name, node_id)
        elif node.get("type") == "try":
            name = node.get("error_var")
            if isinstance(name, str) and name:
                owners.setdefault(name, node_id)
        for key in _NESTED:
            for child in node.get(key) or []:
                walk(child)

    walk(document.get("root") or {})
    return owners


def _rename_refs(
    document: dict[str, Any], renames: dict[str, str]
) -> tuple[list[dict[str, Any]], list[dict[str, str]]]:
    """把 ``renames``（旧名→新名）落到全流程的引用上，返回 ``(命中清单, 跳过的 py 字段)``。

    ★ 覆盖的是**所有**会产生引用的位置，少一处就是「改名成功、流程一跑就
    `Unknown reference`」：action 的 `with`、if 的 `condition.left/right`、
    forEach 的 `items`、return 的 `value`。这四处是模型里全部吃表达式的字段
    （见 `model/workflow.py`）——新增吃表达式的字段时必须回到这里补一条，
    判据 `test_editor_rename.py` 按同一张表逐格验证。

    语法只有一种：`{{...}}`（`[..]` 是**字面文本**，改了就是
    篡改数据）；fx 字段两种都改；python 字段按 NAME token 改裸标识符。
    """
    if not renames:
        return [], []
    hits: list[dict[str, Any]] = []
    skipped: list[dict[str, str]] = []

    def record(node_id: str, field: str, count: int) -> None:
        if count:
            hits.append({"nodeId": node_id, "field": field, "count": count})

    def walk(node: Any) -> None:
        if not isinstance(node, dict):
            return
        node_id = str(node.get("id") or "")
        kind = node.get("type")
        if kind == "action":
            with_map = node.get("with")
            if isinstance(with_map, dict):
                for key, value in list(with_map.items()):
                    if is_python_value(value):
                        renamed = rename_python(python_source(value), renames)
                        if renamed is None:
                            # 语法读不出来就无法保证改对：不猜，如实报「这一格没改」。
                            skipped.append({"nodeId": node_id, "field": key})
                            continue
                        with_map[key] = as_python_value(renamed[0])
                        count = renamed[1]
                    else:
                        with_map[key], count = rename_value(value, renames)
                    record(node_id, key, count)
        elif kind in ("if", "while"):
            condition = node.get("condition")
            if isinstance(condition, dict):
                for side in ("left", "right"):
                    condition[side], count = rename_value(condition.get(side), renames)
                    record(node_id, f"condition.{side}", count)
        elif kind == "forEach":
            node["items"], count = rename_value(node.get("items"), renames)
            record(node_id, "items", count)
        elif kind == "forEachElement":
            # §P：selector 允许整格 {{引用}}，改名必须跟着改（否则静默指向旧变量）。
            node["selector"], count = rename_value(node.get("selector"), renames)
            record(node_id, "selector", count)
            # S7.4：起止索引也允许整格引用，同口径。
            for field in ("start_index", "end_index"):
                node[field], count = rename_value(node.get(field), renames)
                record(node_id, field, count)
        elif kind == "forRange":
            for field in ("start", "end", "step"):
                node[field], count = rename_value(node.get(field), renames)
                record(node_id, field, count)
        elif kind == "return":
            node["value"], count = rename_value(node.get("value"), renames)
            record(node_id, "value", count)
        for key in _NESTED:
            for child in node.get(key) or []:
                walk(child)

    walk(document.get("root") or {})
    return hits, skipped


def _prepare_aliases(
    document: dict[str, Any], node: dict[str, Any], aliases: dict[str, str]
) -> tuple[dict[str, str], list[str], dict[str, str]]:
    """校验一份全量别名提交，返回 ``(清理后的别名表, 问题列表, 改名对)``。

    「校验」和「算改名对」必须一起做：改名对是从**校验通过**的那份里算出来的，
    否则「名字非法被拒」和「已经按它改了一半引用」会同时发生。三条入口
    （`rpa.saveNodeAliases` / `rpa.saveNodeParams` 的别名通道）共用这一份。
    """
    node_id = str(node.get("id") or "")
    manifest = _catalog_snapshot().get(str(node.get("command") or ""))
    declared = dict(getattr(manifest, "x_outputs", None) or {})
    owners = _alias_owners(document, exclude=node_id)
    lexical = _lexical_var_owners(document)
    previous = dict(node.get("output_aliases") or {})

    cleaned: dict[str, str] = {}
    problems: list[str] = []
    for key, raw_name in dict(aliases or {}).items():
        key, name = str(key), str(raw_name or "").strip()
        meta = dict(declared.get(key) or {})
        if key not in declared:
            problems.append(f"{key} — 不是这条命令声明的输出（x-outputs 里没有）")
            continue
        if meta.get("hidden"):
            problems.append(f"{key} — 内部输出（x-outputs.hidden），不给别名入口")
            continue
        if not name:
            continue  # 空 = 删除该别名
        if not _ALIAS_NAME.fullmatch(name):
            problems.append(
                f"{key} — `{name}` 不是合法变量名（Unicode 字母/下划线开头，后接字母数字下划线）"
            )
            continue
        if name in RESERVED_ALIAS_ROOTS:
            problems.append(f"{key} — `{name}` 是内置作用域根名（inputs/steps/loop）")
            continue
        owner = owners.get(name)
        if owner:
            problems.append(f"{key} — `{name}` 已被节点 {owner} 声明（别名在流程内必须唯一）")
            continue
        lexical_owner = lexical.get(name)
        if lexical_owner:
            problems.append(
                f"{key} — `{name}` 与节点 {lexical_owner} 的循环/错误变量同名"
                "（同名会静默遮蔽那个变量）"
            )
            continue
        cleaned[key] = name

    renames: dict[str, str] = {}
    for key, name in cleaned.items():
        old = str(previous.get(key) or "")
        if old and old != name:
            renames[old] = name
    return cleaned, problems, renames


def _output_descriptors(command: str, node: dict[str, Any]) -> list[dict[str, Any]]:
    """输出字段 → 别名输入框。`x-outputs` 是「这条命令有哪些输出」的唯一声明。

    `hidden: true` 的输出**不给别名框**：它们是内部字段（tabId / resourceType 之类），
    改了也没人会引用，给入口只会让面板变长。节点里手写的、声明里没有的别名照参数表单
    的口径兜底露出来——藏起来用户就既看不见、也改不掉自己踩了什么。
    """
    manifest = _catalog_snapshot().get(command)
    declared = dict(getattr(manifest, "x_outputs", None) or {})
    aliases = dict(node.get("output_aliases") or {})
    rows: list[dict[str, Any]] = []
    for key, meta in declared.items():
        meta = dict(meta or {})
        if meta.get("hidden"):
            continue
        rows.append(
            {
                "key": key,
                "label": str(meta.get("label") or key),
                "primary": bool(meta.get("primary")),
                "alias": str(aliases.get(key) or ""),
                "declared": True,
            }
        )
    for key, alias in aliases.items():
        if key in declared:
            continue
        rows.append(
            {"key": key, "label": key, "primary": False, "alias": str(alias), "declared": False}
        )
    return rows


@api_method("rpa.saveNodeAliases")
def save_node_aliases(path: str, node_id: str, aliases: dict[str, str]) -> dict[str, Any]:
    """保存一个节点的**输出别名**（`output_aliases`）。这是「输出变量」的唯一入口。

    表单语义与参数一致：**全量**提交 `{输出字段: 变量名}`，空串 = 删除该别名。

    五类闸门全部在写盘前做完，任何一条不过就一个字不写：

    - 键必须是 manifest `x-outputs` 里声明过、且**非 `hidden`** 的输出；
    - 名字必须是 ASCII 标识符——运行期按 `{{名}}` 解析，中文名根本无法引用；
    - 不得占用内置作用域根名（inputs / steps / loop，与编译器同一份常量）；
    - 全流程不得重名。编译器也会拒重复别名，但那时文件已经写下去了：用户点完保存
      看到一句 `Duplicate alias`，还得自己回想刚才改的是哪一格。
    - 不得与循环/错误变量同名（`_lexical_var_owners`）：同名不报错，只是静默遮蔽。

    ★ **改名联动**：某个输出字段的别名从旧值改成新值时，全流程里指向旧名的引用
    （`{{旧}}` / py 源码里的裸标识符）跟着改，回执里 `renamed` 是改名对、
    `refs` 是逐字段命中表。不联动的话「改个变量名」= 一片 `Unknown reference`，
    而用户根本没有「我得手改十处引用」这个心智负担。
    """
    started = time.perf_counter()
    target = _flow_path(path)
    document, raw = _read_document(target)

    entry = _flows.get(path)
    if entry is not None and entry["sha"] != _sha256(raw):
        return {
            "ok": False,
            "code": "FLOW_CHANGED",
            "error": "文件在打开后被其他程序改过，已拒绝覆盖（重新打开流程再改）",
            "saved": False,
            "ms": round((time.perf_counter() - started) * 1000, 1),
        }

    node = _find_node(document, node_id)
    if node is None:
        return {
            "ok": False,
            "code": "NODE_NOT_FOUND",
            "error": f"节点不存在：{node_id}",
            "saved": False,
            "ms": round((time.perf_counter() - started) * 1000, 1),
        }
    if node.get("type") != "action":
        return {
            "ok": False,
            "code": "NODE_NOT_EDITABLE",
            "error": f"输出别名只属于 action 节点，{node.get('type')} 节点没有输出",
            "saved": False,
            "ms": round((time.perf_counter() - started) * 1000, 1),
        }

    previous = dict(node.get("output_aliases") or {})
    cleaned, problems, renames = _prepare_aliases(document, node, aliases)
    if problems:
        return {
            "ok": False,
            "code": "INVALID_VALUE",
            "error": "输出别名不合法，未写盘：" + "；".join(problems),
            "saved": False,
            "ms": round((time.perf_counter() - started) * 1000, 1),
        }

    if cleaned:
        node["output_aliases"] = cleaned
    else:
        node.pop("output_aliases", None)
    hits, skipped = _rename_refs(document, renames)

    finished = _finish_save(document, raw, target, path, started)
    if not finished["ok"]:
        return finished
    finished["added"] = sorted(set(cleaned) - set(previous))
    finished["removed"] = sorted(set(previous) - set(cleaned))
    finished["aliases"] = cleaned
    finished.update({"renamed": renames, "refs": hits, "pySkipped": skipped})
    return finished


@api_method("rpa.saveFlowInputs")
def save_flow_inputs(path: str, values: dict[str, str]) -> dict[str, Any]:
    """全量替换 ``workflow.inputs``（流程级全局参数声明 / 运行参数默认值）。

    前端每行给「名称 → 默认值的 JSON 文本」，与 Qt ``RunParamsDialog`` 和
    ``rpa_core.model.inputs.InputEntry`` 同口径：``"abc"`` 得字符串、``3`` 得数字、
    ``[1,2]`` 得数组。名称格式、保留名、重复、默认值可解析**一律交给权威校验器**，
    这里不另写一套规则——否则编辑面与 compiler 的 ``validate_declaration`` 会分叉。

    顺序：SHA 闸门 → 权威声明校验 → 全量模型复校 → 编码比对 → 落盘 →
    编译（``{{inputs.x}}`` 是否还在声明里由 compiler 查）→ 重开流程刷新 ``_flows``。
    任一步不过就**不写盘**；提交的是**整份声明**，不是补丁（漏传 = 删除该参数）。
    """
    started = time.perf_counter()
    target = _flow_path(path)
    document, raw = _read_document(target)

    def reject(code: str, error: str) -> dict[str, Any]:
        return {
            "ok": False,
            "code": code,
            "error": error,
            "saved": False,
            "ms": round((time.perf_counter() - started) * 1000, 1),
        }

    entry = _flows.get(path)
    if entry is not None and entry["sha"] != _sha256(raw):
        return reject("FLOW_CHANGED", "文件在打开后被其他程序改过，已拒绝覆盖（重新打开流程再改）")
    if not isinstance(values, dict):
        return reject("INVALID_SUBMIT", "values 必须是「名称 → JSON 文本」的对象")

    try:
        entries = [
            InputEntry(name=str(name), json_text="" if text is None else str(text))
            for name, text in values.items()
        ]
        declaration = declaration_from_entries(entries)
    except InputDeclarationError as exc:
        return reject("INVALID_DECLARATION", f"全局参数不合法，未写盘：{exc}")
    except Exception as exc:  # noqa: BLE001 - 前端传来的形状不可信，结论要带回去
        return reject(
            "INVALID_DECLARATION", f"全局参数不合法，未写盘：{type(exc).__name__}: {exc}"
        )

    previous = document.get("inputs") if isinstance(document.get("inputs"), dict) else {}
    document["inputs"] = declaration
    try:
        Workflow.model_validate(document)
    except Exception as exc:  # noqa: BLE001 - 校验失败按「不写盘」处理
        return reject("INVALID_WORKFLOW", f"改完结构不合法，未写盘：{type(exc).__name__}: {exc}")

    encoded = _encode_document(document)
    changed = encoded != raw
    if changed:
        target.write_bytes(encoded)
    compile_result = _compile(document)
    flow = open_flow(path)
    return {
        "ok": True,
        "saved": changed,
        "changed": changed,
        "bytes": [len(raw), len(encoded)],
        "sha": _sha256(encoded)[:12],
        "ms": round((time.perf_counter() - started) * 1000, 1),
        "inputs": declaration,
        "previous": previous,
        "added": sorted(set(declaration) - set(previous)),
        "removed": sorted(set(previous) - set(declaration)),
        "compile": compile_result,
        "flow": flow,
    }


@api_method("rpa.compileCheck")
def compile_check(path: str) -> dict[str, Any]:
    started = time.perf_counter()
    data, _ = _read_document(_flow_path(path))
    result = _compile(data)
    result["ms"] = round((time.perf_counter() - started) * 1000, 1)
    return result


# ---------------------------------------------------------------------------
# 设计期 AI 草稿：预览 → 人工审阅 → 原子保存（S3）
#
# 模型只在预览阶段被调用；保存阶段只消费已校验草稿，不重新调用模型。
# 审阅面带 base_sha，保存前重查，避免「看的是 A，存的是别人改过的 B」。
# ---------------------------------------------------------------------------


def _ai_config_path(value: str) -> Path:
    path = Path(value).expanduser() if value.strip() else Path(DEFAULT_CONFIG_PATH)
    return path if path.is_absolute() else WORKSPACE / path


def _ai_provider(name: str, config_path: str) -> tuple[Any, str, str]:
    key = (name or "").strip().lower()
    if key == "fake":
        if _AI_TEST_PROVIDER is None:
            raise ProviderError("missing_credentials", "未注入测试 Provider，不能使用 fake")
        return _AI_TEST_PROVIDER, "fake", "fake"
    provider = resolve_provider(key, config_path=_ai_config_path(config_path))
    return provider, key, provider.config.model


def _ai_failure(exc: Exception) -> dict[str, Any]:
    """Provider/校验错误按结构化回执返回，避免桥层吞成 INTERNAL_ERROR。"""
    code = getattr(exc, "code", "AI_ERROR")
    return {"ok": False, "code": str(code), "error": str(exc)}


def _ai_public_config(config_path: str = "") -> dict[str, Any]:
    path = _ai_config_path(config_path)
    settings = load_settings(path)
    entries: dict[str, Any] = {}
    for key, preset in PROVIDER_PRESETS.items():
        if key == "custom":
            continue
        entry = settings.provider_settings(key)
        from_env = bool(os.environ.get(preset.api_key_env))
        from_file = bool(entry.api_key.get_secret_value())
        entries[key] = {
            "model": entry.model,
            "base_url": entry.base_url,
            "api_key_configured": from_env or from_file,
            "api_key_source": "environment" if from_env else ("file" if from_file else ""),
        }
    providers = [item for item in provider_presets() if item["id"] != "custom"]
    for custom in settings.custom_providers:
        providers.append({
            "id": custom.id,
            "label": custom.alias,
            "alias": custom.alias,
            "custom": True,
            "base_url": custom.base_url,
            "model_placeholder": "填写该服务的模型 ID",
            "requires_key": False,
            "note": "自定义 OpenAI Chat Completions 兼容服务。",
        })
        entries[custom.id] = {
            "alias": custom.alias,
            "model": custom.model,
            "base_url": custom.base_url,
            "api_key_configured": bool(custom.api_key.get_secret_value()),
            "api_key_source": "file" if custom.api_key.get_secret_value() else "",
        }
    return {
        "ok": True,
        "providers": providers,
        "settings": entries,
        "config_path": str(path),
        "secret_policy": "密钥不回显；留空保留，输入新值替换；环境变量优先于文件。",
    }


@api_method("rpa.aiConfigGet")
def ai_config_get(config_path: str = "") -> dict[str, Any]:
    try:
        return _ai_public_config(config_path)
    except (ProviderError, OSError, json.JSONDecodeError) as exc:
        return _ai_failure(exc)


@api_method("rpa.aiConfigSave")
def ai_config_save(
    provider: str,
    model: str,
    base_url: str,
    api_key: str = "",
    config_path: str = "",
) -> dict[str, Any]:
    key = provider.strip().lower()
    if key == "custom" or key.startswith("custom:"):
        return {
            "ok": False,
            "code": "CUSTOM_PROVIDER_REQUIRED",
            "error": "自定义服务必须通过独立入口保存，并填写展示别名",
        }
    preset = PROVIDER_PRESETS.get(key)
    if preset is None:
        return {"ok": False, "code": "unknown_provider", "error": f"不支持的模型提供方: {provider}"}
    model_text = model.strip()
    base_text = base_url.strip() or preset.base_url
    if not model_text:
        return {"ok": False, "code": "MODEL_REQUIRED", "error": "请填写模型 ID"}
    if not base_text:
        return {"ok": False, "code": "BASE_URL_REQUIRED", "error": "请填写 Base URL"}
    try:
        # 用真实 ProviderConfig 做 URL 校验；这里不保存这个临时密钥。
        ProviderConfig(base_url=base_text, api_key="unused", model=model_text)
        path = _ai_config_path(config_path)
        raw: dict[str, Any] = {}
        if path.exists():
            load_settings(path)  # 先验旧文件，坏文件不被静默覆盖。
            raw = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                raise ProviderError("config_invalid", "本地配置必须是 JSON 对象")
        previous = raw.get(key) if isinstance(raw.get(key), dict) else {}
        entry = {
            "api_key": api_key or previous.get("api_key", ""),
            "model": model_text,
            "base_url": base_text,
        }
        raw[key] = entry
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
        try:
            tmp.write_text(
                json.dumps(raw, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8", newline="\n",
            )
            os.replace(tmp, path)
        finally:
            tmp.unlink(missing_ok=True)
    except (ProviderError, ValueError, OSError, json.JSONDecodeError) as exc:
        return _ai_failure(exc)
    public = _ai_public_config(config_path)
    public["saved"] = key
    return public


def _ai_write_config(path: Path, raw: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        tmp.write_text(
            json.dumps(raw, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
            newline="\n",
        )
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


@api_method("rpa.aiConfigCustomSave")
def ai_config_custom_save(
    provider_id: str = "",
    alias: str = "",
    model: str = "",
    base_url: str = "",
    api_key: str = "",
    config_path: str = "",
) -> dict[str, Any]:
    alias_text = alias.strip()
    model_text = model.strip()
    base_text = base_url.strip()
    if not alias_text:
        return {"ok": False, "code": "ALIAS_REQUIRED", "error": "请填写自定义服务别名"}
    if not model_text:
        return {"ok": False, "code": "MODEL_REQUIRED", "error": "请填写模型 ID"}
    if not base_text:
        return {"ok": False, "code": "BASE_URL_REQUIRED", "error": "请填写 Base URL"}
    key = provider_id.strip().lower() or f"custom:{uuid.uuid4().hex}"
    if not re.fullmatch(r"custom:[a-f0-9]{32}", key):
        return {"ok": False, "code": "unknown_provider", "error": "自定义服务 ID 不合法"}
    try:
        ProviderConfig(base_url=base_text, api_key="unused", model=model_text)
        path = _ai_config_path(config_path)
        settings = load_settings(path)
        if any(
            item.id != key and item.alias.casefold() == alias_text.casefold()
            for item in settings.custom_providers
        ):
            return {"ok": False, "code": "ALIAS_DUPLICATE", "error": "别名已被其他自定义服务使用"}
        raw: dict[str, Any] = {}
        if path.exists():
            raw = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                raise ProviderError("config_invalid", "本地配置必须是 JSON 对象")
        custom_raw = raw.get("custom_providers") or []
        previous = next(
            (item for item in custom_raw if isinstance(item, dict) and item.get("id") == key),
            {},
        )
        entry = {
            "id": key,
            "alias": alias_text,
            "api_key": api_key or previous.get("api_key", ""),
            "model": model_text,
            "base_url": base_text,
        }
        replaced = False
        updated = []
        for item in custom_raw:
            if isinstance(item, dict) and item.get("id") == key:
                updated.append(entry)
                replaced = True
            else:
                updated.append(item)
        if not replaced:
            updated.append(entry)
        raw["custom_providers"] = updated
        _ai_write_config(path, raw)
    except (ProviderError, ValueError, OSError, json.JSONDecodeError) as exc:
        return _ai_failure(exc)
    public = _ai_public_config(config_path)
    public["saved"] = key
    return public


@api_method("rpa.aiConfigCustomDelete")
def ai_config_custom_delete(provider_id: str, config_path: str = "") -> dict[str, Any]:
    key = provider_id.strip().lower()
    try:
        path = _ai_config_path(config_path)
        settings = load_settings(path)
        if settings.custom_provider(key) is None:
            return {"ok": False, "code": "unknown_provider", "error": "自定义服务不存在"}
        raw = json.loads(path.read_text(encoding="utf-8"))
        raw["custom_providers"] = [
            item for item in raw.get("custom_providers", []) if item.get("id") != key
        ]
        _ai_write_config(path, raw)
    except (ProviderError, ValueError, OSError, json.JSONDecodeError) as exc:
        return _ai_failure(exc)
    public = _ai_public_config(config_path)
    public["deleted"] = key
    return public


@api_method("rpa.aiConfigProbe")
def ai_config_probe(provider: str, config_path: str = "") -> dict[str, Any]:
    try:
        instance, key, _ = _ai_provider(provider, config_path)
        result = probe(instance)
    except (ProviderError, ValueError) as exc:
        return _ai_failure(exc)
    return {"ok": True, "provider": key, "model": result["model"], "reply": result["reply"]}


class _DeltaProvider:
    """把真实 Provider 的 stream(delta) 适配成 build_review 需要的 generate()。"""

    def __init__(self, provider: Any, on_delta: Any):
        self.provider = provider
        self.on_delta = on_delta

    def decide(self, state: Any) -> dict[str, Any]:
        return self.provider.decide(state)

    def generate(self, request: Any) -> str:
        stream = getattr(self.provider, "stream", None)
        if callable(stream):
            return stream(request, self.on_delta)
        # 测试 FakeProvider 没有 stream：退回整段生成，全文作为一次 delta。
        text = self.provider.generate(request)
        self.on_delta(text)
        return text


def _ai_flow_package(
    path: str,
    page_facts: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], bytes, Any, Any]:
    """从当前流程现算 APA 能力包；生成与主对话共用同一事实源。"""
    target = _flow_path(path)
    document, raw = _read_document(target)
    Workflow.model_validate(document)
    catalog = _catalog_snapshot()
    current_commands = {
        str(node.get("command"))
        for node in _walk_nodes(document.get("root") or {})
        if node.get("type") == "action" and node.get("command")
    }
    allowed = sorted((set(_AI_ALLOWED_COMMANDS) | current_commands) & set(catalog))
    environment = {"platform": sys.platform}
    if page_facts is not None:
        environment["page_probe"] = page_facts
    package = build_capability_package(
        catalog,
        allowed_commands=allowed,
        element_param_keys=element_capable_keys(),
        existing_elements=_present_elements(path),
        environment=environment,
    )
    return document, raw, catalog, package


def _ai_generate_review(
    path: str,
    goal: str,
    notes: list[str],
    provider: str,
    config_path: str,
    draft_id: str,
    on_delta: Any = None,
    page_facts: dict[str, Any] | None = None,
) -> tuple[Any, bytes]:
    """按当前流程快照 + 原目标 + 全部对话补充生成审阅面（模型只在这一步被调用）。"""
    document, raw, catalog, package = _ai_flow_package(path, page_facts)
    model, provider_name, model_name = _ai_provider(provider, config_path)
    if on_delta is not None:
        model = _DeltaProvider(model, on_delta)
    result = build_review(
        GenerationRequest(
            goal=goal, mode="create", package=package, notes=list(notes),
        ),
        model,
        catalog,
        draft_id=draft_id,
        provider_name=provider_name,
        model_name=model_name,
        base_workflow=document,
    )
    return result, raw


@api_method("rpa.aiDraftPreview")
def ai_draft_preview(
    path: str,
    goal: str,
    provider: str = "deepseek",
    config_path: str = "",
) -> dict[str, Any]:
    """生成可审阅草稿；未决项不清零也能预览，但保存入口会拒绝。"""
    started = time.perf_counter()
    target_text = (goal or "").strip()
    if not target_text:
        return {"ok": False, "code": "EMPTY_GOAL", "error": "请先说明要用自然语言做什么"}
    if extract_url(target_text):
        return {
            "ok": False,
            "code": "PROBE_AUTH_REQUIRED",
            "error": "网页目标必须先列出探页动作并获得授权，请走流式对话入口",
        }
    draft_id = uuid.uuid4().hex
    try:
        result, raw = _ai_generate_review(
            path, target_text, [], provider, config_path, draft_id,
        )
    except (DraftValidationError, ProviderError, ReviewError, FakeModelError) as exc:
        return _ai_failure(exc)

    _AI_DRAFTS[draft_id] = {
        "path": path,
        "goal": target_text,
        "messages": [],
        "sha": _sha256(raw),
        "review": result.review,
        "draft": result.draft,
        "applied": False,
    }
    return {
        "ok": True,
        "draft_id": draft_id,
        "review": result.review.model_dump(mode="json"),
        "ms": round((time.perf_counter() - started) * 1000, 1),
    }


@api_method("rpa.aiDraftMessage")
def ai_draft_message(
    draft_id: str,
    path: str,
    message: str,
    provider: str = "deepseek",
    config_path: str = "",
) -> dict[str, Any]:
    """对话式补充：沿用原目标 + 全部补充重新生成，同一 draft_id 就地更新。"""
    started = time.perf_counter()
    entry = _AI_DRAFTS.get(draft_id)
    if entry is None:
        return {"ok": False, "code": "DRAFT_NOT_FOUND", "error": "草稿不存在或窗口已重启"}
    if entry["path"] != path:
        return {
            "ok": False,
            "code": "DRAFT_PATH_MISMATCH",
            "error": "草稿绑定的流程与当前流程不一致",
        }
    if entry["applied"]:
        return {
            "ok": False,
            "code": "DRAFT_ALREADY_APPLIED",
            "error": "这份草稿已经保存过，请新开对话",
        }
    text = (message or "").strip()
    if not text:
        return {"ok": False, "code": "EMPTY_MESSAGE", "error": "请先输入补充说明或回答"}
    if extract_url(text):
        return {
            "ok": False,
            "code": "PROBE_AUTH_REQUIRED",
            "error": "新网页地址必须先列出探页动作并获得授权，请走流式对话入口",
        }
    notes = [*entry.get("messages", []), text]
    try:
        result, raw = _ai_generate_review(
            path, entry["goal"], notes, provider, config_path, draft_id,
        )
    except (DraftValidationError, ProviderError, ReviewError, FakeModelError) as exc:
        return _ai_failure(exc)
    entry.update({
        "messages": notes,
        "review": result.review,
        "draft": result.draft,
        "sha": _sha256(raw),
    })
    return {
        "ok": True,
        "draft_id": draft_id,
        "review": result.review.model_dump(mode="json"),
        "messages": notes,
        "ms": round((time.perf_counter() - started) * 1000, 1),
    }


@api_method("rpa.aiDraftRevalidate")
def ai_draft_revalidate(draft_id: str, path: str) -> dict[str, Any]:
    """本地重校验（不调用模型）：只清掉已捕获元素的 capture: 未决项。"""
    started = time.perf_counter()
    entry = _ai_restore_draft(draft_id)
    if entry is None:
        return {"ok": False, "code": "DRAFT_NOT_FOUND", "error": "草稿不存在"}
    if entry["path"] != path:
        return {
            "ok": False,
            "code": "DRAFT_PATH_MISMATCH",
            "error": "草稿绑定的流程与当前流程不一致",
        }
    if entry["applied"]:
        return {"ok": False, "code": "DRAFT_ALREADY_APPLIED", "error": "这份草稿已经保存过"}
    known = _present_elements(path)
    unresolved: list[str] = []
    cleared: list[str] = []
    for item in entry["review"].unresolved:
        name = item[len("capture:"):].strip() if item.startswith("capture:") else ""
        if name and name in known:
            cleared.append(item)
        else:
            unresolved.append(item)
    if any(item.startswith("clarify:") for item in unresolved):
        status = "needs_clarification"
    elif unresolved:
        status = "needs_capture"
    else:
        status = "ready"
    review = entry["review"].model_copy(update={
        "unresolved": unresolved,
        "status": status,
        "capture_items": [
            CaptureItem(
                name=item[len("capture:"):].strip(),
                captured=item[len("capture:"):].strip() in known,
            )
            for item in unresolved
            if item.startswith("capture:")
        ],
        "capture_plan": capture_plan_for(entry["draft"], known),
        "validation": {
            "ok": True,
            "status": status,
            "repair_rounds": entry["review"].validation.get("repair_rounds", 0),
            "revalidated": True,
        },
    })
    entry["review"] = review
    _ai_update_dialog(draft_id, {"review": review.model_dump(mode="json")})
    return {
        "ok": True,
        "draft_id": draft_id,
        "review": review.model_dump(mode="json"),
        "cleared": cleared,
        "ms": round((time.perf_counter() - started) * 1000, 1),
    }


# 真正的流式：后台线程跑 SSE 生成/校验/修复，前端按 offset 轮询增量，不拿到全文再假装逐字。
_AI_STREAMS: dict[str, dict[str, Any]] = {}
_AI_STREAM_LOCK = threading.Lock()


def _ai_dialog_db_path() -> Path:
    return SANDBOX / "ai_dialogs.sqlite"


def _ai_entry_from_dialog(state: dict[str, Any]) -> dict[str, Any]:
    """把 APA checkpoint 恢复成现有审阅/应用 RPC 的内存条目。"""
    session = state.get("session") or {}
    agent = state.get("agent") or {}
    observations = state.get("observations") or []
    page_facts = None
    if observations and observations[-1]["result"]["status"] == "succeeded":
        page_facts = {"ok": True, **observations[-1]["result"]["output"]}
    return {
        "path": session["path"],
        "goal": state["goal"],
        "messages": list(state.get("clarifications", [])),
        "provider": session.get("provider", "deepseek"),
        "config_path": session.get("config_path", ""),
        "sha": session["base_sha"],
        "review": DraftReview.model_validate(state["review"]),
        "draft": WorkflowDraft.model_validate(state["draft"]),
        "page_facts": page_facts,
        "applied": bool(agent.get("applied", False)),
    }


def _ai_restore_draft(draft_id: str) -> dict[str, Any] | None:
    entry = _AI_DRAFTS.get(draft_id)
    if entry is not None:
        return entry
    try:
        from rpa_core.ai_assist.langgraph_agent import read_exploration_state
        state = read_exploration_state(_ai_dialog_db_path(), draft_id)
    except ImportError as exc:
        raise ProviderError(
            "agent_dependency_missing", "请先安装 agent extra（LangGraph + SQLite）",
        ) from exc
    if not state or not state.get("review") or not state.get("draft"):
        return None
    entry = _ai_entry_from_dialog(state)
    _AI_DRAFTS[draft_id] = entry
    return entry


def _ai_update_dialog(draft_id: str, values: dict[str, Any]) -> None:
    from rpa_core.ai_assist.langgraph_agent import (
        read_exploration_state,
        update_exploration_state,
    )
    if not _ai_dialog_db_path().exists():
        return
    saved = read_exploration_state(_ai_dialog_db_path(), draft_id)
    if saved is None:
        return
    updates = dict(values)
    agent = dict(saved.get("agent") or {})
    if "review" in updates:
        agent["ready"] = updates["review"].get("status") == "ready"
    if "applied" in updates:
        agent["applied"] = bool(updates.pop("applied"))
    if agent:
        updates["agent"] = agent
    update_exploration_state(_ai_dialog_db_path(), draft_id, updates)


def _candidate_text(value: Any) -> str:
    return re.sub(r"\s+", "", str(value or "").casefold())


def _ai_candidate_score(request: dict[str, Any], row: dict[str, Any]) -> int:
    texts = [
        _candidate_text(row.get(key))
        for key in ("text", "accessibleName", "placeholder", "label")
    ]
    texts = [text for text in texts if text]
    if not texts:
        return 0
    score = 0
    expected = _candidate_text(request.get("expected_text"))
    name = _candidate_text(request.get("name"))
    for wanted in (expected, name):
        if len(wanted) < 2:
            continue
        if any(text == wanted for text in texts):
            score = max(score, 100)
        elif any(wanted in text or text in wanted for text in texts):
            score = max(score, 60)
    semantic = (
        "搜索", "输入", "日k", "k线", "按钮", "标签", "股票", "行情", "结果", "列表", "正文",
    )
    request_text = _candidate_text(
        f"{request.get('name', '')}{request.get('purpose', '')}{request.get('expected_role', '')}"
    )
    for term in semantic:
        if term in request_text and any(term in text for text in texts):
            score += 20
    tag = str(row.get("tag") or "")
    role = str(row.get("role") or "")
    expected_role = _candidate_text(request.get("expected_role"))
    if "输入" in request_text and tag in {"input", "textarea"}:
        score += 15
    if "标签" in expected_role and role == "tab":
        score += 15
    if "按钮" in expected_role and (tag == "button" or role == "button"):
        score += 10
    return score


def _ai_capture_candidates(saved: dict[str, Any], name: str) -> list[dict[str, Any]]:
    review = saved.get("review") or {}
    request = next(
        (item for item in review.get("element_requests", []) if item.get("name") == name),
        None,
    )
    if request is None or request.get("kind") == "group" or request.get("element_kind") == "group":
        return []
    candidates = []
    for observation_index, observation in enumerate(saved.get("observations") or []):
        output = ((observation.get("result") or {}).get("output") or {})
        for row_index, row in enumerate(output.get("interactive") or []):
            css = str(row.get("css") or "")
            if not css or row.get("verifyCount") != 1:
                continue
            score = _ai_candidate_score(request, row)
            if score < 30:
                continue
            candidates.append({
                "candidate_id": f"c{observation_index}-{row_index}",
                "score": score,
                "css": css,
                "tag": row.get("tag", ""),
                "role": row.get("role", ""),
                "text": row.get("text") or row.get("accessibleName") or row.get("placeholder", ""),
            })
    candidates.sort(key=lambda item: (-item["score"], item["candidate_id"]))
    return candidates[:3]


@api_method("rpa.aiDraftCaptureCandidates")
def ai_draft_capture_candidates(draft_id: str, name: str) -> dict[str, Any]:
    from rpa_core.ai_assist.langgraph_agent import read_exploration_state
    saved = read_exploration_state(_ai_dialog_db_path(), draft_id)
    if not saved or not saved.get("review"):
        return {"ok": False, "code": "DRAFT_NOT_FOUND", "error": "草稿不存在"}
    return {"ok": True, "candidates": _ai_capture_candidates(saved, name)}


@api_method("rpa.aiDraftUseCandidate")
def ai_draft_use_candidate(
    draft_id: str, path: str, name: str, candidate_id: str,
) -> dict[str, Any]:
    from rpa_core.ai_assist.langgraph_agent import read_exploration_state
    saved = read_exploration_state(_ai_dialog_db_path(), draft_id)
    if not saved or not saved.get("review"):
        return {"ok": False, "code": "DRAFT_NOT_FOUND", "error": "草稿不存在"}
    session = saved.get("session") or {}
    if session.get("path") != path:
        return {"ok": False, "code": "DRAFT_PATH_MISMATCH", "error": "草稿与流程不一致"}
    candidates = _ai_capture_candidates(saved, name)
    candidate = next((item for item in candidates if item["candidate_id"] == candidate_id), None)
    if candidate is None:
        return {"ok": False, "code": "CANDIDATE_NOT_FOUND", "error": "候选不存在或已不匹配"}
    observation_index, row_index = candidate_id.removeprefix("c").split("-", 1)
    output = saved["observations"][int(observation_index)]["result"]["output"]
    row = output["interactive"][int(row_index)]
    descriptor = {
        "kind": "browser",
        "selector": {"css": candidate["css"], "path": [], "candidates": []},
        "verifyCount": 1,
        "metadata": {
            "tag": row.get("tag"),
            "text": row.get("text"),
            "role": row.get("role"),
            "accessibleName": row.get("accessibleName"),
            "placeholder": row.get("placeholder"),
            "label": row.get("label"),
            "url": output.get("url"),
        },
    }
    committed = _do_commit({
        "path": path,
        "name": name,
        "captured": descriptor,
        "overwrite": False,
        "replace": None,
        "nodeId": None,
        "shot": None,
    }, name)
    if not committed.get("ok"):
        return committed
    result = ai_draft_revalidate(draft_id, path)
    result["candidate"] = candidate
    return result


def _ai_history_item(snapshot: dict[str, Any]) -> dict[str, Any]:
    state = snapshot["state"]
    session = state.get("session") or {}
    agent = state.get("agent") or {}
    pending = snapshot.get("pending") or {}
    waiting = pending.get("kind")
    applied = bool(agent.get("applied", False))
    stop = state.get("stop") or {}
    if applied:
        status = "applied"
    elif waiting:
        status = str(waiting)
    elif stop:
        status = "stopped"
    else:
        status = "in_progress"
    return {
        "draft_id": state.get("thread_id", ""),
        "goal": state.get("goal", ""),
        "path": session.get("path", ""),
        "status": status,
        "updated_at": snapshot.get("updated_at"),
        "applied": applied,
        "resumable": bool(
            not applied
            and waiting in {
                "page_probe_authorization",
                "clarify",
                "element_capture",
                "draft_review",
            }
        ),
        "review_status": (state.get("review") or {}).get("status"),
        "stop_code": stop.get("code"),
    }


@api_method("rpa.aiDraftHistory")
def ai_draft_history() -> dict[str, Any]:
    """列出最近草稿的摘要；不返回模型原文、配置来源或密钥。"""
    from rpa_core.ai_assist.langgraph_agent import list_exploration_snapshots
    snapshots = list_exploration_snapshots(_ai_dialog_db_path())
    items = [
        _ai_history_item(snapshot)
        for snapshot in snapshots
        if snapshot["state"].get("thread_id") and snapshot["state"].get("goal")
    ]
    return {"ok": True, "drafts": items}


@api_method("rpa.aiDraftRestore")
def ai_draft_restore(draft_id: str) -> dict[str, Any]:
    """恢复原等待点所需的只读视图；恢复操作本身不推进图。"""
    from rpa_core.ai_assist.langgraph_agent import read_exploration_snapshot
    snapshot = read_exploration_snapshot(_ai_dialog_db_path(), draft_id)
    if snapshot is None:
        return {"ok": False, "code": "DRAFT_NOT_FOUND", "error": "草稿会话不存在"}
    state = snapshot["state"]
    item = _ai_history_item(snapshot)
    result = {"ok": True, **item}
    if state.get("review") and state.get("draft"):
        entry = _ai_entry_from_dialog(state)
        _AI_DRAFTS[draft_id] = entry
        result["review"] = entry["review"].model_dump(mode="json")
    pending = snapshot.get("pending") or {}
    kind = pending.get("kind")
    if kind == "page_probe_authorization":
        result["authorization"] = pending
    elif kind == "clarify":
        result["clarification"] = pending
    result["stop"] = state.get("stop")
    return result


def _ai_stream_worker(turn_id: str) -> None:
    state = _AI_STREAMS[turn_id]

    def on_delta(text: str) -> None:
        with _AI_STREAM_LOCK:
            state["buffer"].append(text)

    def on_event(event: dict[str, Any]) -> None:
        with _AI_STREAM_LOCK:
            state["steps"].append(event)
            del state["steps"][:-100]

    def authorize_page_action(action: dict[str, Any]) -> bool:
        from rpa_core.ai_assist.interrupts import make_page_action_interrupt
        event = threading.Event()
        pending = make_page_action_interrupt(state["draft_id"], action["url"], action)
        with _AI_STREAM_LOCK:
            if state.get("action_authorization") is not None:
                return False
            state["action_authorization"] = pending
            state["action_event"] = event
            state["action_decision"] = None
            state["waiting"] = "page_action_authorization"
        on_event({
            "kind": "risk_action",
            "status": "waiting",
            "detail": f"{action['category']} {action['text']}",
        })
        signaled = event.wait(timeout=300)
        with _AI_STREAM_LOCK:
            decision = state.get("action_decision")
            state["action_authorization"] = None
            state["action_event"] = None
            state["action_decision"] = None
            state["waiting"] = None
        accepted = bool(signaled and decision is True)
        on_event({
            "kind": "risk_action",
            "status": "authorized" if accepted else "denied",
            "detail": action["action_id"],
        })
        return accepted

    def on_lifecycle(event: dict[str, Any]) -> None:
        labels = {
            "created": "已创建前台标签页",
            "navigated": "已导航到授权页面，开始读取",
            "closed": "探页结束，已关闭标签页",
        }
        on_event({
            "kind": "probe_lifecycle",
            "status": "done" if event["status"] == "succeeded" else "failed",
            "detail": labels.get(event["stage"], event["stage"]),
        })

    def probe_fn(
        url: str,
        timeout_seconds: float,
        policy=None,
        action_runner=None,
    ) -> dict[str, Any]:
        return probe_page(
            url,
            client=ExtensionExecClient(),
            timeout_seconds=timeout_seconds,
            explore=True,
            policy=policy,
            action_runner=action_runner,
            on_lifecycle=on_lifecycle,
            on_step=lambda step: on_event({
                "kind": "explore",
                "status": step["status"],
                "detail": (
                    f"{step['kind']} {step['text']} · 新增 {step['added_count']} 个控件"
                    + (f" · {step['error']}" if step.get("error") else "")
                ),
            }),
        )

    try:
        from rpa_core.ai_assist import RunScope
        from rpa_core.ai_assist.langgraph_agent import (
            read_exploration_state,
            run_exploration,
        )

        model, provider_name, model_name = _ai_provider(
            state["provider"], state["config_path"],
        )
        model = _DeltaProvider(model, on_delta)
        initial = not state["resume"]
        if initial:
            document, raw, catalog, package = _ai_flow_package(state["path"])
            session = {
                "path": state["path"],
                "provider": state["provider"],
                "config_path": state["config_path"],
                "base_sha": _sha256(raw),
            }
            scope = RunScope(
                session_id=state["draft_id"],
                tab_id=0,
                allowed_origins=["*"],
            )
            goal = state["goal"]
            resume_value = None
        else:
            document = None
            catalog = _catalog_snapshot()
            package = None
            session = None
            scope = None
            goal = None
            resume_value = state["resume_value"]
        result = run_exploration(
            _ai_dialog_db_path(),
            state["draft_id"],
            provider=model,
            probe_fn=probe_fn,
            snapshot_fn=probe_fn,
            goal=goal,
            scope=scope,
            catalog=catalog,
            package=package,
            provider_name=provider_name,
            model_name=model_name,
            base_workflow=document,
            session=session,
            on_event=on_event,
            authorize_page_action=authorize_page_action,
            resume=resume_value,
        )
        pending = result.get("interrupt") or {}
        kind = pending.get("kind")
        state["waiting"] = kind
        if kind == "page_probe_authorization":
            state["authorization"] = pending
            return
        if kind == "clarify":
            state["clarification"] = pending
            return
        if kind in {"draft_review", "element_capture"}:
            saved = read_exploration_state(_ai_dialog_db_path(), state["draft_id"])
            if not saved or not saved.get("review") or not saved.get("draft"):
                raise ProviderError("DRAFT_RESTORE_FAILED", "草稿 checkpoint 恢复失败")
            entry = _ai_entry_from_dialog(saved)
            _AI_DRAFTS[state["draft_id"]] = entry
            state["review"] = entry["review"]
            return
        stop = result.get("stop") or {}
        code = str(stop.get("code") or "DRAFT_NOT_GENERATED")
        saved = read_exploration_state(_ai_dialog_db_path(), state["draft_id"])
        state["error"] = {
            "ok": False,
            "code": code,
            "error": f"APA 编排停止：{code}",
            "details": list((saved or {}).get("validation_errors") or []),
        }
    except ImportError:
        state["error"] = {
            "ok": False,
            "code": "agent_dependency_missing",
            "error": "请先安装 agent extra（LangGraph + SQLite）",
        }
    except (DraftValidationError, ProviderError, ReviewError, FakeModelError) as exc:
        state["error"] = _ai_failure(exc)
    except Exception as exc:  # noqa: BLE001 - 流式线程异常必须回执，不能无声挂死
        state["error"] = {
            "ok": False,
            "code": str(getattr(exc, "code", "AI_STREAM_FAILED")),
            "error": str(exc),
        }
    finally:
        state["done"] = True


@api_method("rpa.aiDraftStart")
def ai_draft_start(
    path: str,
    message: str,
    provider: str = "deepseek",
    config_path: str = "",
    draft_id: str = "",
) -> dict[str, Any]:
    """启动一轮流式生成：首轮给目标，后续给 draft_id + 补充。"""
    text = (message or "").strip()
    if not text:
        return {"ok": False, "code": "EMPTY_MESSAGE", "error": "请先输入目标或补充"}
    if draft_id:
        entry = _ai_restore_draft(draft_id)
        if entry is None:
            return {"ok": False, "code": "DRAFT_NOT_FOUND", "error": "草稿不存在"}
        if entry["path"] != path:
            return {"ok": False, "code": "DRAFT_PATH_MISMATCH", "error": "草稿与流程不一致"}
        if entry["applied"]:
            return {
                "ok": False,
                "code": "DRAFT_ALREADY_APPLIED",
                "error": "这份草稿已保存，请新开对话",
            }
        goal = entry["goal"]
        resume = True
    else:
        draft_id = uuid.uuid4().hex
        goal = text
        resume = False
    turn_id = uuid.uuid4().hex
    _AI_STREAMS[turn_id] = {
        "path": path,
        "goal": goal,
        "provider": provider,
        "config_path": config_path,
        "draft_id": draft_id,
        "message": text,
        "resume": resume,
        "resume_value": text if resume else None,
        "buffer": [],
        "steps": [],
        "done": False,
        "error": None,
        "review": None,
        "authorization": None,
        "clarification": None,
    }
    threading.Thread(target=_ai_stream_worker, args=(turn_id,), daemon=True).start()
    return {"ok": True, "turn_id": turn_id, "draft_id": draft_id}


@api_method("rpa.aiDraftAuthorize")
def ai_draft_authorize(
    draft_id: str,
    path: str,
    policy: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """恢复 PageProbeInterrupt；用户可显式配置本次交互层级和硬预算。"""
    try:
        from rpa_core.ai_assist.langgraph_agent import read_exploration_state
        saved = read_exploration_state(_ai_dialog_db_path(), draft_id)
    except ImportError:
        return {"ok": False, "code": "agent_dependency_missing", "error": "请先安装 agent extra"}
    if not saved:
        return {"ok": False, "code": "DRAFT_NOT_FOUND", "error": "探页授权会话不存在"}
    session = saved.get("session") or {}
    if session.get("path") != path:
        return {"ok": False, "code": "DRAFT_PATH_MISMATCH", "error": "授权会话与流程不一致"}
    proposal = saved.get("proposal") or {}
    clarifications = saved.get("clarifications") or []
    source = clarifications[-1] if clarifications else saved["goal"]
    url = (proposal.get("args") or {}).get("url") or extract_url(source)
    if not url:
        return {"ok": False, "code": "PROBE_AUTH_NOT_REQUIRED", "error": "当前没有待授权探页"}
    agent = saved.get("agent") or {}
    if agent.get("authorized_probe_url") == url:
        return {"ok": False, "code": "PROBE_ALREADY_AUTHORIZED", "error": "该页面已授权探页"}
    from rpa_core.ai_assist import ProbePolicy
    try:
        probe_policy = ProbePolicy.model_validate(
            policy if policy is not None else session.get("probe_policy") or {}
        )
    except ValueError:
        return {
            "ok": False,
            "code": "PROBE_POLICY_INVALID",
            "error": "探页层级或预算无效：层级为 read_only/safe/guided，次数为 0～50",
        }
    turn_id = uuid.uuid4().hex
    _AI_STREAMS[turn_id] = {
        "path": path,
        "goal": saved["goal"],
        "provider": session.get("provider", "deepseek"),
        "config_path": session.get("config_path", ""),
        "draft_id": draft_id,
        "message": "",
        "resume": True,
        "resume_value": {
            "authorized": True,
            "policy": probe_policy.model_dump(mode="json"),
        },
        "buffer": [],
        "steps": [],
        "done": False,
        "error": None,
        "review": None,
        "authorization": None,
        "clarification": None,
    }
    threading.Thread(target=_ai_stream_worker, args=(turn_id,), daemon=True).start()
    return {"ok": True, "turn_id": turn_id, "draft_id": draft_id}


@api_method("rpa.aiDraftAuthorizeAction")
def ai_draft_authorize_action(
    turn_id: str,
    action_id: str,
    authorized: bool,
) -> dict[str, Any]:
    """答复当前风险动作；只唤醒匹配 action_id 的等待，不授权其它动作。"""
    state = _AI_STREAMS.get(turn_id)
    if state is None:
        return {"ok": False, "code": "STREAM_NOT_FOUND", "error": "探页会话不存在"}
    with _AI_STREAM_LOCK:
        pending = state.get("action_authorization") or {}
        action = pending.get("action") or {}
        event = state.get("action_event")
        if not action or action.get("action_id") != action_id or event is None:
            return {
                "ok": False,
                "code": "ACTION_AUTH_NOT_PENDING",
                "error": "该动作不在等待授权，可能已答复、超时或页面已变化",
            }
        if state.get("action_decision") is not None:
            return {"ok": False, "code": "ACTION_ALREADY_DECIDED", "error": "该动作已答复"}
        state["action_decision"] = bool(authorized)
        event.set()
    return {"ok": True, "action_id": action_id, "authorized": bool(authorized)}


@api_method("rpa.aiDraftRespond")
def ai_draft_respond(draft_id: str, path: str, message: str) -> dict[str, Any]:
    """回答 ClarifyInterrupt；与草稿补充分开，避免恢复错误的等待点。"""
    text = (message or "").strip()
    if not text:
        return {"ok": False, "code": "EMPTY_MESSAGE", "error": "请先输入回答"}
    from rpa_core.ai_assist.langgraph_agent import read_exploration_state
    saved = read_exploration_state(_ai_dialog_db_path(), draft_id)
    if not saved:
        return {"ok": False, "code": "DRAFT_NOT_FOUND", "error": "澄清会话不存在"}
    session = saved.get("session") or {}
    if session.get("path") != path:
        return {"ok": False, "code": "DRAFT_PATH_MISMATCH", "error": "澄清会话与流程不一致"}
    turn_id = uuid.uuid4().hex
    _AI_STREAMS[turn_id] = {
        "path": path,
        "goal": saved["goal"],
        "provider": session.get("provider", "deepseek"),
        "config_path": session.get("config_path", ""),
        "draft_id": draft_id,
        "message": text,
        "resume": True,
        "resume_value": {"answer": text},
        "buffer": [],
        "steps": [],
        "done": False,
        "error": None,
        "review": None,
        "authorization": None,
        "clarification": None,
    }
    threading.Thread(target=_ai_stream_worker, args=(turn_id,), daemon=True).start()
    return {"ok": True, "turn_id": turn_id, "draft_id": draft_id}


@api_method("rpa.aiDraftPoll")
def ai_draft_poll(turn_id: str, offset: int = 0) -> dict[str, Any]:
    """按 offset 取回增量 delta；done 且成功时附最终审阅面。"""
    state = _AI_STREAMS.get(turn_id)
    if state is None:
        return {"ok": False, "code": "STREAM_NOT_FOUND", "error": "流式会话不存在"}
    with _AI_STREAM_LOCK:
        text = "".join(state["buffer"])
        steps = list(state.get("steps", []))
    start = max(0, min(int(offset or 0), len(text)))
    payload: dict[str, Any] = {
        "ok": True,
        "turn_id": turn_id,
        "draft_id": state["draft_id"],
        "delta": text[start:],
        "done": bool(state["done"]),
        "text_length": len(text),
        "steps": steps,
        "waiting": state.get("waiting"),
    }
    if state.get("action_authorization") is not None:
        payload["action_authorization"] = state["action_authorization"]
    if state["error"] is not None:
        payload["error"] = state["error"]
    if state["done"] and state["error"] is None and state["review"] is not None:
        payload["review"] = state["review"].model_dump(mode="json")
    if state["done"] and state["error"] is None and state["authorization"] is not None:
        payload["authorization"] = state["authorization"]
    if state["done"] and state["error"] is None and state["clarification"] is not None:
        payload["clarification"] = state["clarification"]
    return payload


def _ai_draft_digest(draft: WorkflowDraft) -> str:
    canonical = json.dumps(
        draft.model_dump(mode="json"),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return _sha256(canonical)


def _ai_apply_checkpoint(draft_id: str) -> dict[str, Any] | None:
    from rpa_core.ai_assist.langgraph_agent import read_exploration_state
    return read_exploration_state(_ai_dialog_db_path(), draft_id)


def _ai_write_apply_checkpoint(
    draft_id: str,
    saved: dict[str, Any],
    session: dict[str, Any],
    *,
    applied: bool,
) -> None:
    from rpa_core.ai_assist.langgraph_agent import update_exploration_state
    agent = dict(saved.get("agent") or {})
    agent["applied"] = applied
    update_exploration_state(
        _ai_dialog_db_path(),
        draft_id,
        {"session": session, "agent": agent},
    )


@api_method("rpa.aiDraftApply")
def ai_draft_apply(draft_id: str, path: str) -> dict[str, Any]:
    """人工确认后原子替换 workflow.json；APA 应用按 draft/file hash 幂等对账。"""
    started = time.perf_counter()
    entry = _ai_restore_draft(draft_id)
    if entry is None:
        return {"ok": False, "code": "DRAFT_NOT_FOUND", "error": "草稿不存在"}
    if entry["applied"]:
        return {"ok": False, "code": "DRAFT_ALREADY_APPLIED", "error": "这份草稿已经保存过"}
    if entry["path"] != path:
        return {
            "ok": False,
            "code": "DRAFT_PATH_MISMATCH",
            "error": "草稿绑定的流程与当前流程不一致",
        }
    review: Any = entry["review"]
    if review.status != "ready":
        return {
            "ok": False,
            "code": "DRAFT_UNRESOLVED",
            "error": "草稿仍有未决项，补齐后再保存",
            "unresolved": list(review.unresolved),
        }

    target = _flow_path(path)
    document, raw = _read_document(target)
    current_sha = _sha256(raw)
    draft_sha = _ai_draft_digest(entry["draft"])
    saved = _ai_apply_checkpoint(draft_id)
    session = dict(saved.get("session") or {}) if saved else None
    journal = dict(session.get("apply") or {}) if session is not None else {}
    if journal and journal.get("draft_sha") != draft_sha:
        return {"ok": False, "code": "APPLY_STALE", "error": "草稿在应用后已变化，请重新确认"}
    if journal and current_sha == journal.get("target_sha"):
        compiled = _compile(document)
        if not compiled["ok"]:
            return {
                "ok": False,
                "code": "APPLY_STATE_MISMATCH",
                "error": "目标文件未通过恢复编译",
                "compile": compiled,
            }
        session["apply"] = {**journal, "status": "applied"}
        _ai_write_apply_checkpoint(draft_id, saved, session, applied=True)
        entry["applied"] = True
        return {
            "ok": True,
            "saved": True,
            "recovered": True,
            "sha": current_sha[:12],
            "compile": compiled,
            "flow": open_flow(path),
            "ms": round((time.perf_counter() - started) * 1000, 1),
        }
    if current_sha != entry["sha"]:
        return {"ok": False, "code": "FLOW_CHANGED", "error": "流程在预览后被改动，请重新生成草稿"}

    merged = dict(document)
    merged["root"] = review.workflow["root"]
    compiled = _compile(merged)
    if not compiled["ok"]:
        return {
            "ok": False,
            "code": "COMPILE_FAILED",
            "error": compiled["error"],
            "compile": compiled,
        }

    encoded = _encode_document(merged)
    target_sha = _sha256(encoded)
    if saved:
        session["apply"] = {
            "status": "started",
            "draft_sha": draft_sha,
            "base_sha": entry["sha"],
            "target_sha": target_sha,
        }
        _ai_write_apply_checkpoint(draft_id, saved, session, applied=False)
    tmp = target.with_name(f".{target.name}.{uuid.uuid4().hex}.tmp")
    try:
        tmp.write_bytes(encoded)
        os.replace(tmp, target)
    except OSError as exc:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        return {"ok": False, "code": "WRITE_FAILED", "error": str(exc)}
    if saved:
        session["apply"] = {**session["apply"], "status": "applied"}
        _ai_write_apply_checkpoint(draft_id, saved, session, applied=True)
    else:
        _ai_update_dialog(draft_id, {"applied": True})
    entry["applied"] = True
    return {
        "ok": True,
        "saved": True,
        "recovered": False,
        "sha": target_sha[:12],
        "compile": compiled,
        "flow": open_flow(path),
        "ms": round((time.perf_counter() - started) * 1000, 1),
    }


# ---------------------------------------------------------------------------
# 插入 / 删除节点
#
# 落点语义对齐 Qt `FlowTreeModel.insert_command`：**插到 anchor 所属分支的末尾**，
# 不是「紧接 anchor 之后」。anchor 本身是容器就进它（if 进 then），是叶子就进
# 它的父容器、沿用父容器里那条分支。Qt 用「否则」虚拟行的行号来表达分支，
# AST 里 then/else 本来就是两个列表，直接按列表分即可。
# ---------------------------------------------------------------------------

_CONTAINERS = ("sequence", "forEach", "forEachElement", "forRange", "while", "try", "if")
# 容器里"新节点默认进哪条分支"
_DEFAULT_BRANCH = {
    "sequence": "children",
    "forEach": "children",
    "forEachElement": "children",
    "forRange": "children",
    "while": "children",
    "try": "children",
    "if": "then",
}
# 容器「允许哪些分支」：比 _NESTED 更严，拖拽落点先挡掉 if.children 这类非法形状，
# 比等到 Workflow.model_validate 才报错更能说清「哪儿放错了」。
_BRANCHES_BY_TYPE = {
    "sequence": ("children",),
    "forEach": ("children",),
    "forEachElement": ("children",),
    "forRange": ("children",),
    "while": ("children",),
    "try": ("children", "catch"),
    "if": ("then", "else"),
}


def _locate(
    node: dict[str, Any],
    node_id: str,
    parent: dict[str, Any] | None = None,
    key: str | None = None,
    index: int | None = None,
) -> tuple[dict[str, Any] | None, str | None, int | None, dict[str, Any]] | None:
    """返回 (parent, 分支键, 下标, 节点本身)；找不到返回 None。root 的 parent 为 None。"""
    if not isinstance(node, dict):
        return None
    if node.get("id") == node_id:
        return parent, key, index, node
    for branch in _NESTED:
        for i, child in enumerate(node.get(branch) or []):
            found = _locate(child, node_id, node, branch, i)
            if found is not None:
                return found
    return None


def _collect_ids(node: dict[str, Any], out: list[str]) -> None:
    if not isinstance(node, dict):
        return
    if node.get("id"):
        out.append(node["id"])
    for branch in _NESTED:
        for child in node.get(branch) or []:
            _collect_ids(child, out)


def _allocate_id(document: dict[str, Any]) -> str:
    """`n1` / `n2`…跳过已占用——与 Qt `allocate_node_id` 同一个命名习惯。"""
    used: list[str] = []
    _collect_ids(document.get("root") or {}, used)
    used_set = set(used)
    counter = 1
    while f"n{counter}" in used_set:
        counter += 1
    return f"n{counter}"


def _insert_plan(
    document: dict[str, Any], anchor_id: str, branch: str = ""
) -> tuple[dict[str, Any], str, dict[str, Any] | None]:
    """算出「插到哪个 dict 的哪个列表里」。

    返回 (目标容器, 分支键, 锚点节点)。第三个值只用于回报位置：真正的落点由
    「分支末尾」决定，锚点本身不参与定位（这正是与「紧跟锚点之后」的区别）。

    branch 非空时来自画布上选中的虚拟组行（如「否则」「异常」）：anchor_id 是
    该组行的父容器节点 id，落点直接取它的这条分支。
    """
    root = document.get("root") or {}
    if branch:
        if branch not in _NESTED:
            raise ValueError(f"未知分支：{branch}")
        located = _locate(root, anchor_id) if anchor_id else None
        if located is None:
            raise ValueError(f"分支所属节点不存在：{anchor_id}")
        container = located[3]
        if container.get("type") not in _CONTAINERS:
            raise ValueError(f"{anchor_id} 不是容器，没有 {branch} 分支")
        return container, branch, container
    if not anchor_id:
        if root.get("type") not in _CONTAINERS:
            raise ValueError(f"根节点是 {root.get('type')}，不是一个可以追加子节点的容器")
        return root, _DEFAULT_BRANCH[root["type"]], None

    located = _locate(root, anchor_id)
    if located is None:
        raise ValueError(f"锚点节点不存在：{anchor_id}")
    parent, key, _index, anchor = located
    kind = anchor.get("type")
    if kind in _CONTAINERS:
        return anchor, _DEFAULT_BRANCH[kind], anchor
    if parent is None:
        raise ValueError("锚点是根节点且不是容器，无处可插")
    return parent, key or "children", anchor


def _explicit_container(
    document: dict[str, Any], parent_id: str, branch: str
) -> tuple[dict[str, Any], str]:
    """拖拽落点：按「父容器 id + 分支键」定位，不走 anchor 的分支末尾语义。

    parent_id 为空 = 落到 document.root（画布空白处）；分支留空取该容器默认分支。
    """
    root = document.get("root") or {}
    if parent_id:
        located = _locate(root, parent_id)
        if located is None:
            raise ValueError(f"目标容器不存在：{parent_id}")
        container = located[3]
    else:
        container = root
    kind = container.get("type")
    if kind not in _BRANCHES_BY_TYPE:
        raise ValueError(f"{parent_id or 'root'} 不是可以挂子节点的容器（{kind}）")
    key = branch or _DEFAULT_BRANCH[kind]
    if key not in _BRANCHES_BY_TYPE[kind]:
        raise ValueError(f"{kind} 没有 {key} 分支")
    return container, key


def _insert_at(bucket: list[Any], node: dict[str, Any], index: int) -> int:
    """按前端给的落点下标插入；-1 / 越界一律当「末尾」，与点击通道一致。"""
    if 0 <= index <= len(bucket):
        bucket.insert(index, node)
        return index
    bucket.append(node)
    return len(bucket) - 1


def _resolve_target(
    document: dict[str, Any],
    anchor_id: str,
    branch: str,
    parent_id: str,
    explicit: bool,
) -> tuple[dict[str, Any], str, dict[str, Any] | None]:
    """点击 = anchor 所属分支末尾；拖拽 = 显式 (parent_id, branch) 落点。"""
    if explicit:
        container, key = _explicit_container(document, parent_id, branch)
        return container, key, None
    return _insert_plan(document, anchor_id, branch)


@api_method("rpa.insertNode")
def insert_node(
    path: str,
    command: str,
    anchor_id: str = "",
    branch: str = "",
    parent_id: str = "",
    index: int = -1,
    explicit: bool = False,
) -> dict[str, Any]:
    """按命令插一个新 action 节点（`with` 为空，与 Qt `create_action_item` 一致）。

    branch 由前端选中「否则 / 异常」这类虚拟组行时给出，指定落到容器的哪条分支。
    explicit=True 是拖拽通道：落点由 (parent_id, branch, index) 决定，index 为
    「目标行的上半区 = 它的下标，下半区 = 下标 + 1」；点击通道保持旧语义不变。
    """
    started = time.perf_counter()
    target = _flow_path(path)
    document, raw = _read_document(target)

    entry = _flows.get(path)
    if entry is not None and entry["sha"] != _sha256(raw):
        return {
            "ok": False,
            "code": "FLOW_CHANGED",
            "error": "文件在打开后被其他程序改过，已拒绝覆盖（重新打开流程再改）",
            "ms": round((time.perf_counter() - started) * 1000, 1),
        }
    if command not in _catalog_snapshot():
        return {
            "ok": False,
            "code": "UNKNOWN_COMMAND",
            "error": f"目录里没有这个命令：{command}",
            "ms": round((time.perf_counter() - started) * 1000, 1),
        }

    try:
        container, target_branch, anchor = _resolve_target(
            document, anchor_id, branch, parent_id, explicit
        )
    except ValueError as exc:
        return {
            "ok": False,
            "code": "INVALID_TARGET" if explicit else "INVALID_ANCHOR",
            "error": str(exc),
            "ms": round((time.perf_counter() - started) * 1000, 1),
        }

    node_id = _allocate_id(document)
    new_node = {"type": "action", "id": node_id, "command": command, "with": {}}
    bucket = container.setdefault(target_branch, [])
    placed_index = _insert_at(bucket, new_node, index if explicit else -1)

    try:
        Workflow.model_validate(document)
    except Exception as exc:  # noqa: BLE001 - 校验失败按「不写盘」处理
        return {
            "ok": False,
            "code": "INVALID_WORKFLOW",
            "error": f"插入后结构不合法，未写盘：{type(exc).__name__}: {exc}",
            "ms": round((time.perf_counter() - started) * 1000, 1),
        }

    encoded = _encode_document(document)
    target.write_bytes(encoded)
    compile_result = _compile(document)
    flow = open_flow(path)
    return {
        "ok": True,
        "newNodeId": node_id,
        "placed": {
            "parent": container.get("id") or "root",
            "branch": target_branch,
            "index": placed_index,
            "anchor": anchor.get("id") if anchor else None,
        },
        "bytes": [len(raw), len(encoded)],
        "sha": _sha256(encoded)[:12],
        "ms": round((time.perf_counter() - started) * 1000, 1),
        "compile": compile_result,
        "flow": flow,
    }


# 控制流节点的标准初始形状，对齐 src/rpa_core/model/workflow.py 的判别联合。
# ★ 控制流是 AST 节点，不是 manifest 命令（AGENTS.md 规则 1；compiler.py 会主动拒绝
#   `command="if"` 这类写法）。所以另开一条插入通道，不往 catalog 里塞任何东西。
_CONTROL_TEMPLATES: dict[str, dict[str, Any]] = {
    "if": {"type": "if", "condition": {"op": "truthy", "left": ""}, "then": [], "else": []},
    "forEach": {"type": "forEach", "items": [], "item_var": "item", "children": []},
    # ADR 0026 §P：单卡自带 selector，对标影刀「选相似元素选择器 → 循环命中集」。
    # 编译期降糖成 getElements + 遍历；items 是内部字段、磁盘上不写。
    # selector 默认空——必须用户填（字面串或元素引用），空值编译期硬拒。
    "forEachElement": {
        "type": "forEachElement", "selector": "", "item_var": "el",
        "start_index": 0, "end_index": -1, "children": [],
    },
    "forRange": {
        "type": "forRange",
        "start": 0,
        "end": 10,
        "step": 1,
        "item_var": "i",
        "children": [],
    },
    "while": {
        "type": "while",
        "condition": {"op": "truthy", "left": ""},
        "max_iterations": 1000,
        "children": [],
    },
    "break": {"type": "break"},
    "continue": {"type": "continue"},
    "try": {"type": "try", "children": [], "catch": [], "error_var": "error"},
    "return": {"type": "return", "value": None},
}


@api_method("rpa.insertControlNode")
def insert_control_node(
    path: str,
    kind: str,
    anchor_id: str = "",
    branch: str = "",
    parent_id: str = "",
    index: int = -1,
    explicit: bool = False,
) -> dict[str, Any]:
    """插入控制流结构节点，带齐标准空分支；落点语义与 insert_node 完全一致。"""
    started = time.perf_counter()
    target = _flow_path(path)
    document, raw = _read_document(target)

    def failed(code: str, message: str) -> dict[str, Any]:
        return {
            "ok": False,
            "code": code,
            "error": message,
            "ms": round((time.perf_counter() - started) * 1000, 1),
        }

    entry = _flows.get(path)
    if entry is not None and entry["sha"] != _sha256(raw):
        return failed("FLOW_CHANGED", "文件在打开后被其他程序改过，已拒绝覆盖（重新打开流程再改）")
    template = _CONTROL_TEMPLATES.get(kind)
    if template is None:
        return failed("UNKNOWN_CONTROL_KIND", f"不支持的控制流节点：{kind}")

    try:
        container, target_branch, anchor = _resolve_target(
            document, anchor_id, branch, parent_id, explicit
        )
    except ValueError as exc:
        return failed("INVALID_TARGET" if explicit else "INVALID_ANCHOR", str(exc))

    node_id = _allocate_id(document)
    new_node = {"id": node_id, **copy.deepcopy(template)}
    bucket = container.setdefault(target_branch, [])
    placed_index = _insert_at(bucket, new_node, index if explicit else -1)

    try:
        Workflow.model_validate(document)
    except Exception as exc:  # noqa: BLE001 - 校验失败按「不写盘」处理
        return failed("INVALID_WORKFLOW", f"插入后结构不合法，未写盘：{type(exc).__name__}: {exc}")

    encoded = _encode_document(document)
    target.write_bytes(encoded)
    compile_result = _compile(document)
    flow = open_flow(path)
    return {
        "ok": True,
        "newNodeId": node_id,
        "kind": kind,
        "placed": {
            "parent": container.get("id") or "root",
            "branch": target_branch,
            "index": placed_index,
            "anchor": anchor.get("id") if anchor else None,
        },
        "bytes": [len(raw), len(encoded)],
        "sha": _sha256(encoded)[:12],
        "ms": round((time.perf_counter() - started) * 1000, 1),
        "compile": compile_result,
        "flow": flow,
    }


@api_method("rpa.moveNode")
def move_node(
    path: str,
    node_id: str,
    parent_id: str = "",
    branch: str = "",
    index: int = -1,
) -> dict[str, Any]:
    """拖拽排序 / 跨分支移动：源按 id 定位，目标按 (parent_id, branch, index)。

    前端只报「鼠标落在哪一行的上半区还是下半区」，AST 怎么改全由后端把关：
    防环（容器不能进自己的后代）、目标必须是容器且分支合法、同分支移动要修正
    pop 后左移的下标、写回前 Workflow.model_validate，任何一步失败都不落盘。
    """
    started = time.perf_counter()
    target = _flow_path(path)
    document, raw = _read_document(target)

    def failed(code: str, message: str) -> dict[str, Any]:
        return {
            "ok": False,
            "code": code,
            "error": message,
            "ms": round((time.perf_counter() - started) * 1000, 1),
        }

    # move 的乐观锁：与参数保存共用 _flows 里的 sha，挡住「别处改过盘还继续写」。
    entry = _flows.get(path)
    if entry is not None and entry["sha"] != _sha256(raw):
        return failed("FLOW_CHANGED", "文件在打开后被其他程序改过，已拒绝覆盖（重新打开流程再改）")

    root = document.get("root") or {}
    located = _locate(root, node_id)
    if located is None:
        return failed("NODE_NOT_FOUND", f"节点不存在：{node_id}")
    src_parent, src_branch, src_index, node = located
    if src_parent is None or src_branch is None or src_index is None:
        return failed("ROOT_NOT_MOVABLE", "根节点不能移动（流程至少要有一个 root）")

    try:
        container, target_branch = _explicit_container(document, parent_id, branch)
    except ValueError as exc:
        return failed("INVALID_TARGET", str(exc))

    # _collect_ids 含源节点自身，一并挡住「拖进自己」与「拖进自己的子分支」。
    subtree: list[str] = []
    _collect_ids(node, subtree)
    if (container.get("id") or "root") in subtree:
        return failed("CYCLE", "不能把节点拖进它自己或它的子分支里")

    bucket = container.setdefault(target_branch, [])
    # 同一条分支里，前端给的下标是 pop 之前的；源在目标之前时目标会左移一格。
    if container is src_parent and target_branch == src_branch and index > src_index:
        index -= 1
    src_parent[src_branch].pop(src_index)
    actual = _insert_at(bucket, node, index)

    try:
        Workflow.model_validate(document)
    except Exception as exc:  # noqa: BLE001 - 校验失败按「不写盘」处理
        return failed(
            "INVALID_WORKFLOW", f"移动后结构不合法，未写盘：{type(exc).__name__}: {exc}"
        )

    encoded = _encode_document(document)
    target.write_bytes(encoded)
    compile_result = _compile(document)
    flow = open_flow(path)
    return {
        "ok": True,
        "moved": {
            "nodeId": node_id,
            "parent": container.get("id") or "root",
            "branch": target_branch,
            "index": actual,
            "from": {
                "parent": src_parent.get("id") or "root",
                "branch": src_branch,
                "index": src_index,
            },
        },
        "bytes": [len(raw), len(encoded)],
        "sha": _sha256(encoded)[:12],
        "ms": round((time.perf_counter() - started) * 1000, 1),
        "compile": compile_result,
        "flow": flow,
    }


@api_method("rpa.deleteNode")
def delete_node(path: str, node_id: str) -> dict[str, Any]:
    """删一个节点连同它的整棵子树。根节点不可删。"""
    started = time.perf_counter()
    target = _flow_path(path)
    document, raw = _read_document(target)

    entry = _flows.get(path)
    if entry is not None and entry["sha"] != _sha256(raw):
        return {
            "ok": False,
            "code": "FLOW_CHANGED",
            "error": "文件在打开后被其他程序改过，已拒绝覆盖（重新打开流程再改）",
            "ms": round((time.perf_counter() - started) * 1000, 1),
        }

    located = _locate(document.get("root") or {}, node_id)
    if located is None:
        return {
            "ok": False,
            "code": "NODE_NOT_FOUND",
            "error": f"节点不存在：{node_id}",
            "ms": round((time.perf_counter() - started) * 1000, 1),
        }
    parent, branch, index, node = located
    if parent is None or branch is None or index is None:
        return {
            "ok": False,
            "code": "ROOT_NOT_DELETABLE",
            "error": "根节点不能删（流程至少要有一个 root）",
            "ms": round((time.perf_counter() - started) * 1000, 1),
        }

    doomed: list[str] = []
    _collect_ids(node, doomed)
    parent[branch].pop(index)

    try:
        Workflow.model_validate(document)
    except Exception as exc:  # noqa: BLE001
        return {
            "ok": False,
            "code": "INVALID_WORKFLOW",
            "error": f"删除后结构不合法，未写盘：{type(exc).__name__}: {exc}",
            "ms": round((time.perf_counter() - started) * 1000, 1),
        }

    encoded = _encode_document(document)
    target.write_bytes(encoded)
    compile_result = _compile(document)
    flow = open_flow(path)
    return {
        "ok": True,
        "removed": {"id": node_id, "type": node.get("type"), "ids": doomed},
        "bytes": [len(raw), len(encoded)],
        "sha": _sha256(encoded)[:12],
        "ms": round((time.perf_counter() - started) * 1000, 1),
        "compile": compile_result,
        "flow": flow,
    }


# ---------------------------------------------------------------------------
# 结构节点（if / forEach / try / return）：直接编辑 AST 结构字段
#
# 语义对齐 Qt 的 `ControlNodeForm`：字面量字段走 `parse_literal`（`{{...}}` 原样保留，
# 数字 / `[ { t f n " -` 开头尝试 JSON，失败回退原字符串）；JSON 字段留空 = 缺省；
# 变量名字段必须是标识符，不合法就拒绝而不是静默保留旧值。
# ---------------------------------------------------------------------------

_LITERAL_HEADS = '[{tfn"-'
# 与 rpa_core.model.references 的标识符约束同口径（循环/错误变量名）
NAME_PATTERN = re.compile(r"^" + IDENTIFIER + r"$")


def _op_options() -> list[dict[str, str]]:
    """条件操作符取 `Condition.op` 的 Literal 实参——枚举值不在这里手抄一份。"""
    labels = load_op_labels()
    options = get_args(Condition.model_fields["op"].annotation)
    return [{"value": op, "label": labels.get(op, op)} for op in options]


def _parse_literal(text: str) -> Any:
    raw = text.strip()
    if raw == "":
        return ""
    if raw.startswith("{{"):
        return raw
    if raw[0].isdigit() or raw[0] in _LITERAL_HEADS:
        try:
            return json.loads(raw)
        except json.JSONDecodeError:
            return raw
    return raw


def _format_literal(value: Any) -> str:
    if isinstance(value, str):
        return value
    if value is None:
        return ""
    return json.dumps(value, ensure_ascii=False)


def _sf(
    key: str,
    label: str,
    semantic: str,
    value: Any,
    *,
    enum: list[dict[str, str]] | None = None,
    required: bool = False,
    fx: bool = False,
    description: str = "",
) -> dict[str, Any]:
    """造一个结构字段。形状与指令参数字段一致，前端才能复用同一个渲染器。"""
    if semantic == "json":
        if value is None:
            text = ""
        elif isinstance(value, str) and value.startswith("{{") and value.endswith("}}"):
            # 整串 {{...}} 引用直接按原文展示，不必包一层 JSON 引号
            text = value
        else:
            text = json.dumps(value, ensure_ascii=False)
        ctype = "json"
    else:
        text = _format_literal(value)
        ctype = "string"
    return {
        "key": key,
        "label": label,
        "type": ctype,
        "typeSource": "ast",
        "declared": True,
        "required": required,
        "set": value is not None and text != "",
        "value": value,
        "valueText": text,
        "default": None,
        "hasDefault": False,
        "enum": enum or [],
        "description": description,
        "multiline": semantic == "json",
        "fx": fx,
        "python": False,
        "group": None,
        "hidden": False,
        "semantic": semantic,
    }


def _condition_fields(cond: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        _sf("op", "条件操作符", "enum", cond.get("op"), enum=_op_options(), required=True),
        _sf("left", "左值", "literal", cond.get("left"), required=True, fx=True,
            description="{{steps.x.outputs.y}} 或字面量"),
        _sf(
            "right", "右值", "literal", cond.get("right"), fx=True,
            description="引用 ${...} 或 JSON 字面量；留空则不设右值（op=truthy 时本就该留空）",
        ),
    ]


def _structural_fields(node: dict[str, Any]) -> list[dict[str, Any]]:
    kind = node.get("type")
    if kind == "if":
        return _condition_fields(dict(node.get("condition") or {}))
    if kind == "while":
        return [
            *_condition_fields(dict(node.get("condition") or {})),
            _sf("max_iterations", "最大次数", "literal", node.get("max_iterations", 1000),
                required=True, description="安全上限（1~100000），避免死循环一直跑下去"),
        ]
    if kind == "forEach":
        return [
            _sf(
                "items", "遍历对象", "json", node.get("items"), required=True, fx=True,
                description=(
                    "JSON 数组（如 [1, 2]）或变量引用"
                    "（如 ${inputs.rows}，可点右上角 fx 选填）"
                ),
            ),
            _sf("item_var", "循环变量名", "name", node.get("item_var") or "item", required=True,
                description="循环体内用 ${loop.<变量名>} 引用当前项，${loop.index} 是下标"),
        ]
    if kind == "forEachElement":
        # §P：selector 是唯一入口（字面 CSS 串或整格 {{引用}}）；元素库引用走
        # elementRefs.selector，与本节点的 selector 二选一。元素插入入口由前端
        # 按 capableKeys=selector 提供，落盘进 elementRefs 而非 with（ref-only）。
        # 字段值只读字面 selector：引用态由前端按 nodeRefs 渲染引用行，混进 valueText
        # 会在「解除引用」后把元素名当成 CSS 选择器预填。
        selector = node.get("selector") or ""
        return [
            _sf(
                "selector", "相似元素选择器", "string", selector, required=True, fx=True,
                description=(
                    "相似元素选择器（如 #content_left h3 > a）；或从元素库选一个已捕获的"
                    "相似元素。编译期自动查询命中集并逐个作为循环项"
                ),
            ),
            _sf("item_var", "循环变量名", "name", node.get("item_var") or "el", required=True,
                description=(
                    "循环体内用 ${loop.<变量名>} 拿到当前元素对象，可整格填给"
                    "「元素对象」参数（点击/读取元素文本）；${loop.index} 是第几轮"
                )),
            _sf("start_index", "开始位置", "literal", node.get("start_index", 0), fx=True,
                description="从第几个元素开始（0 起，默认 0；可填引用）"),
            _sf("end_index", "结束位置", "literal", node.get("end_index", -1), fx=True,
                description="到第几个元素结束（含该位置，-1 表示最后一个；可填引用）"),
        ]
    if kind == "forRange":
        return [
            _sf("start", "开始值", "literal", node.get("start", 0), required=True, fx=True,
                description="起始整数或 ${...} 引用（含开始值，按 range(start, end, step) 遍历）"),
            _sf("end", "结束值", "literal", node.get("end", 10), required=True, fx=True,
                description="结束整数或 ${...} 引用（不含结束值，如 0..10 共 10 次）"),
            _sf("step", "步长", "literal", node.get("step", 1), required=True, fx=True,
                description="每次递增/递减步长（非 0 整数或 ${...} 引用）"),
            _sf("item_var", "循环变量名", "name", node.get("item_var") or "i", required=True,
                description="循环体内用 ${loop.<变量名>} 引用当前计数值，${loop.index} 是第几轮"),
        ]
    if kind == "try":
        return [
            _sf("error_var", "错误变量名", "name", node.get("error_var") or "error", required=True)
        ]
    if kind == "return":
        return [
            _sf("value", "返回值", "json", node.get("value"), fx=True,
                description='JSON 值（如 "ok"）或变量引用（如 ${inputs.result}）；留空返回 null'),
        ]
    return []


@api_method("rpa.structuralDetail")
def structural_detail(path: str, node_id: str) -> dict[str, Any]:
    started = time.perf_counter()
    entry = _flows.get(path)
    if entry is None:
        open_flow(path)
        entry = _flows[path]
    node = entry["nodes"].get(node_id)
    if node is None:
        raise ValueError(f"节点不存在：{node_id}")
    fields = _structural_fields(node)
    return {
        "id": node_id,
        "kind": node.get("type"),
        # 与 nodeDetail 同口径返回原始节点：前端要读 elementRefs（引用态渲染 + 全量
        # 回写基准）与 _comment。少了它，结构节点的引用永远加载不回来，保存会把
        # 现有 elementRefs 当空覆盖掉。
        "node": node,
        "fields": fields,
        "groups": [],
        "editable": bool(fields),
        "rpcMs": round((time.perf_counter() - started) * 1000, 2),
    }


@api_method("rpa.saveStructuredParams")
def save_structured_params(
    path: str,
    node_id: str,
    params: dict[str, str],
    element_refs: dict[str, str] | None = None,
) -> dict[str, Any]:
    """改一个结构节点的 AST 字段并落盘。与 `saveNodeParams` 共用 SHA 闸门与编码口径。

    `element_refs` 与 `saveNodeParams` 同款（全量）：传 None 不碰 `elementRefs`，传空
    dict 清空。结构节点（循环相似元素）的 selector 允许走元素资产引用——ref-only，
    落盘进 `elementRefs.selector` 并删掉字面 `selector`，二选一由这里收口。
    """
    started = time.perf_counter()
    target = _flow_path(path)
    document, raw = _read_document(target)

    entry = _flows.get(path)
    if entry is not None and entry["sha"] != _sha256(raw):
        return {
            "ok": False,
            "code": "FLOW_CHANGED",
            "error": "文件在打开后被其他程序改过，已拒绝覆盖（重新打开流程再改）",
            "saved": False,
            "ms": round((time.perf_counter() - started) * 1000, 1),
        }

    node = _find_node(document, node_id)
    if node is None:
        return {
            "ok": False,
            "code": "NODE_NOT_FOUND",
            "error": f"节点不存在：{node_id}",
            "saved": False,
            "ms": round((time.perf_counter() - started) * 1000, 1),
        }

    kind = node.get("type")
    expected = {f["key"] for f in _structural_fields(node)}
    if not expected:
        return {
            "ok": False,
            "code": "NODE_NOT_EDITABLE",
            "error": f"{kind} 节点没有可编辑的结构字段",
            "saved": False,
            "ms": round((time.perf_counter() - started) * 1000, 1),
        }
    missing = sorted(expected - set(params))
    if missing:
        return {
            "ok": False,
            "code": "INCOMPLETE_SUBMIT",
            "error": f"提交缺少 {len(missing)} 个结构字段：{'、'.join(missing)}",
            "missing": missing,
            "saved": False,
            "ms": round((time.perf_counter() - started) * 1000, 1),
        }

    rejected: list[dict[str, str]] = []
    warnings: list[dict[str, str]] = []
    text_of = {k: ("" if v is None else str(v)) for k, v in params.items()}

    next_refs: dict[str, str] | None = None
    if element_refs is not None:
        cleaned_refs: dict[str, str] = {}
        for key, ref in dict(element_refs).items():
            key, ref = str(key), str(ref).strip()
            if not ref:
                continue
            if not _valid_element_name(ref):
                return {
                    "ok": False,
                    "code": "INVALID_VALUE",
                    "error": f"元素引用名不合法，未写盘：{key} → {ref}",
                    "saved": False,
                    "ms": round((time.perf_counter() - started) * 1000, 1),
                }
            cleaned_refs[key] = ref
        next_refs = cleaned_refs
    effective_refs = (
        next_refs if next_refs is not None else dict(node.get("elementRefs") or {})
    )

    def need_name(key: str, label: str) -> str | None:
        value = text_of[key].strip()
        if not NAME_PATTERN.match(value):
            rejected.append({"key": key, "reason": f"{label}不是合法标识符：{value or '（空）'}"})
            return None
        return value

    def need_json(key: str, label: str, empty: Any) -> Any:
        text = text_of[key].strip()
        if not text:
            return empty
        if text.startswith("{{") and text.endswith("}}"):
            # 支持不加双引号直接写 {{...}} 变量引用（与 if.left / 普通指令参数同口径）
            return text
        try:
            return json.loads(text)
        except json.JSONDecodeError as exc:
            rejected.append({"key": key, "reason": f"{label}不是合法 JSON：{exc}"})
            return empty

    def parse_condition() -> dict[str, Any]:
        condition: dict[str, Any] = {}
        op = text_of["op"].strip() or "truthy"
        valid_ops = {o["value"] for o in _op_options()}
        if op not in valid_ops:
            rejected.append({"key": "op", "reason": f"不认识的条件操作符：{op}"})
        condition["op"] = op
        condition["left"] = _parse_literal(text_of["left"])
        right = text_of["right"].strip()
        if right:
            condition["right"] = _parse_literal(right)
        return condition

    def need_int_or_ref(key: str, label: str, *, nonzero: bool = False) -> Any:
        raw_text = text_of[key].strip()
        if not raw_text:
            rejected.append({"key": key, "reason": f"{label}不能为空"})
            return 0
        parsed = _parse_literal(raw_text)
        if isinstance(parsed, str) and parsed.startswith("{{") and parsed.endswith("}}"):
            return parsed
        if isinstance(parsed, bool) or not isinstance(parsed, int):
            rejected.append(
                {"key": key, "reason": f"{label}必须是整数或 " + "{{...}}" + f" 引用：{raw_text}"}
            )
            return 0
        if nonzero and parsed == 0:
            rejected.append({"key": key, "reason": f"{label}不能为 0"})
        return parsed

    if kind == "if":
        condition = parse_condition()
        if not rejected:
            node["condition"] = condition
    elif kind == "while":
        condition = parse_condition()
        max_raw = _parse_literal(text_of["max_iterations"])
        bad_max = (
            isinstance(max_raw, bool)
            or not isinstance(max_raw, int)
            or not (1 <= max_raw <= 100000)
        )
        if bad_max:
            rejected.append({"key": "max_iterations", "reason": "最大次数必须是 1~100000 的整数"})
        if not rejected:
            node["condition"] = condition
            node["max_iterations"] = max_raw
    elif kind == "forEach":
        item_var = need_name("item_var", "循环变量名")
        items = need_json("items", "遍历对象", [])
        # ★ 不硬拦「不是数组」：`items: "${rows}"` 是合法写法（`resolve()` 会把纯引用
        # 求值成实际列表），拦下来等于禁掉整个引用写法。编译期也只查引用可解析性、
        # 不查类型，所以这里给 warning 而不是 rejected——但必须说出来，
        # 否则就是「编译通过、运行期 INVALID_INPUT」。
        if not rejected and not isinstance(items, (list, str)):
            warnings.append(
                {
                    "key": "items",
                    "reason": f"遍历对象是 {type(items).__name__}，运行期要求 list/tuple"
                    "（可直接写 ${inputs.rows} 或点 fx 选填）",
                }
            )
        if not rejected:
            node["items"] = items
            node["item_var"] = item_var
    elif kind == "forEachElement":
        # §P：selector 必填——字面 CSS 串或整格 {{引用}}；编译期降糖成查询节点。
        # 元素库引用走 elementRefs.selector（ref-only，与字面串二选一）：引用态下
        # 结构字段 selector 可以为空，落盘时删掉字面键、只留 elementRefs。
        item_var = need_name("item_var", "循环变量名")
        bound_selector = bool(effective_refs.get("selector"))
        selector_text = text_of.get("selector", "").strip()
        if not bound_selector and not selector_text:
            rejected.append({"key": "selector", "reason": "相似元素选择器不能为空"})
        start_index = need_int_or_ref("start_index", "开始位置")
        end_index = need_int_or_ref("end_index", "结束位置")
        if not rejected:
            if bound_selector:
                node.pop("selector", None)
            else:
                node["selector"] = selector_text
            node.pop("items", None)
            node["item_var"] = item_var
            node["start_index"] = start_index
            node["end_index"] = end_index
    elif kind == "forRange":
        start = need_int_or_ref("start", "开始值")
        end = need_int_or_ref("end", "结束值")
        step = need_int_or_ref("step", "步长", nonzero=True)
        item_var = need_name("item_var", "循环变量名")
        if not rejected:
            node["start"] = start
            node["end"] = end
            node["step"] = step
            node["item_var"] = item_var
    elif kind == "try":
        error_var = need_name("error_var", "错误变量名")
        if not rejected:
            node["error_var"] = error_var
    elif kind == "return":
        value = need_json("value", "返回值", None)
        if not rejected:
            node["value"] = value

    if rejected:
        return {
            "ok": False,
            "code": "INVALID_VALUE",
            "error": "结构字段不合法，未写盘："
            + "；".join(f"{r['key']} — {r['reason']}" for r in rejected),
            "rejected": rejected,
            "saved": False,
            "ms": round((time.perf_counter() - started) * 1000, 1),
        }

    if next_refs is not None:
        if next_refs:
            node["elementRefs"] = next_refs
        else:
            node.pop("elementRefs", None)

    try:
        Workflow.model_validate(document)
    except Exception as exc:  # noqa: BLE001 - 校验失败按「不写盘」处理
        return {
            "ok": False,
            "code": "INVALID_WORKFLOW",
            "error": f"改完结构不合法，未写盘：{type(exc).__name__}: {exc}",
            "saved": False,
            "ms": round((time.perf_counter() - started) * 1000, 1),
        }

    encoded = _encode_document(document)
    changed = encoded != raw
    if changed:
        target.write_bytes(encoded)
    compile_result = _compile(document)
    flow = open_flow(path)
    return {
        "ok": True,
        "saved": changed,
        "changed": changed,
        "bytes": [len(raw), len(encoded)],
        "sha": _sha256(encoded)[:12],
        "ms": round((time.perf_counter() - started) * 1000, 1),
        "added": [],
        "removed": [],
        "warnings": warnings,
        "compile": compile_result,
        "flow": flow,
    }


# ---------------------------------------------------------------------------
# 运行（M18 口径 / ADR 0011）：本进程只 spawn + 读文件，执行全在子进程里
#
# 三件事必须在这层落地，界面才可能「看见运行」：
#   1. run id 由本进程预生成（uuid），经 `--run-id` 传给引擎 ⇒ 产物目录
#      `runs/<uuid>/` 启动前就可知，运行中即可读 events.jsonl；
#   2. 增量事件 —— 每次都重读整个文件再按 since 切片，所以界面只追加、不重绘；
#   3. 收口判据 —— `proc.poll()` 结束 + `result.json` 落地才算完；两者不一致时
#      （非零退出且没有 result）说明是**启动即失败**，原因只在 stderr 里。
# ---------------------------------------------------------------------------

RUNS = SANDBOX / "runs"
_runs: dict[str, dict[str, Any]] = {}


def _runner_python() -> Path | None:
    """跑流程用的解释器：源码树优先仓库 venv，其余形态读安装器清单。

    原型进程活在 ppx 的 venv 里（只装 pydantic/jsonschema），`rpa-core run` 却要
    真的拉起执行器。共用一个解释器的话，执行器哪天多一个依赖，错会攒到「点运行」
    那一刻才炸。所以按「谁更可能是完整运行时」排序。

    冻结态找不到就返回 None —— 窗口自己（`RPA Probe.exe`）**不是** python，
    拿它去跑 `-m rpa_core.cli` 等于再开一个窗口（这个错误第一次就踩到了）。
    """
    for folder, name in (("Scripts", "python.exe"), ("bin", "python")):
        if REPO is not None:
            candidate = REPO / ".venv" / folder / name
            if candidate.is_file():
                return candidate
    recorded = _launcher().get("python")
    if recorded and Path(recorded).is_file():
        return Path(recorded)
    if getattr(sys, "_MEIPASS", None):
        return None
    return Path(sys.executable)


def _rpa_argv() -> list[str]:
    """调 rpa-core 的 argv 前缀：有独立可执行文件就直接用，否则退回 `python -m`。

    冻结态必须走 exe：窗口自己的解释器是 PyInstaller 引导器，不是 python。
    """
    exe = _launcher().get("rpa-core")
    if exe and Path(exe).is_file():
        return [exe]
    python = _runner_python()
    if python is None:
        raise RuntimeError(
            "找不到 rpa-core：设 RPA_CORE_EXE，或在 ~/.rpa-core/editor.json 里写 "
            '{"rpa-core": "<rpa-core.exe 路径>"}（窗口包不带 Python，不能自己跑）'
        )
    return [str(python), "-m", "rpa_core.cli"]


def _run_env() -> dict[str, str]:
    env = dict(os.environ)
    if REPO is not None:
        source = str(REPO / "src")
        existing = env.get("PYTHONPATH", "")
        env["PYTHONPATH"] = source + (os.pathsep + existing if existing else "")
    env["PYTHONIOENCODING"] = "utf-8"  # 子进程 stdout 里是 JSON，别让 cp936 插手
    env["PYTHONUNBUFFERED"] = "1"  # 早期 run_id 那一行必须马上出来
    return env


def _pump(stream: Any, sink: list[str], entry: dict[str, Any]) -> None:
    """持续读一条管道。不读会写满缓冲把子进程堵死（stderr 尤其）。

    run id 已由 startRun 预生成并经 `--run-id` 传给引擎，不必再扫标记行反查。
    """
    try:
        for line in stream:
            sink.append(line.rstrip("\n"))
    finally:
        stream.close()


def _events_of(entry: dict[str, Any]) -> list[dict[str, Any]]:
    """增量尾读事件流（记录字节偏移与截断重置，未换行半行留待下轮）。"""
    real = entry.get("realRunId")
    if not real:
        return []
    path = entry["artifacts"] / real / "events.jsonl"
    try:
        size = path.stat().st_size
    except OSError:
        return []
    cache = entry.setdefault("_events_tail", {"path": None, "offset": 0, "events": []})
    path_key = str(path)
    if cache["path"] != path_key or size < cache["offset"]:
        cache["path"] = path_key
        cache["offset"] = 0
        cache["events"] = []
    if size > cache["offset"]:
        try:
            with path.open("rb") as stream:
                stream.seek(cache["offset"])
                chunk = stream.read()
        except OSError:
            return list(cache["events"])
        for raw_line in chunk.splitlines(keepends=True):
            text = raw_line.decode("utf-8", errors="replace").strip()
            if not text:
                cache["offset"] += len(raw_line)
                continue
            try:
                payload = json.loads(text)
            except json.JSONDecodeError:
                if raw_line.endswith(b"\n"):
                    cache["offset"] += len(raw_line)
                    continue
                break
            cache["offset"] += len(raw_line)
            if isinstance(payload, dict):
                cache["events"].append(payload)
    return list(cache["events"])


def _result_of(entry: dict[str, Any]) -> dict[str, Any] | None:
    real = entry.get("realRunId")
    if not real:
        return None
    path = entry["artifacts"] / real / "result.json"
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:  # 正在写，下一轮再读
        return None


def _preview(value: Any, limit: int = 200) -> str:
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    return text if len(text) <= limit else text[:limit] + f"…（共 {len(text)} 字符）"


def _result_summary(result: dict[str, Any]) -> dict[str, Any]:
    """**摘要**而不是整份 RunResult：一步 `readText` 就能把 outputs 撑到几百 KB，
    整份塞给 WebView 会让轮询变成卡顿。事件流里的 outputs 仍是原样（那是进度）。"""
    outputs: dict[str, Any] = {}
    for node_id, step in (result.get("outputs") or {}).items():
        step = step or {}
        outputs[node_id] = {
            "keys": sorted((step.get("outputs") or {}).keys()),
            "effects": len(step.get("effects") or []),
        }
    return {
        "status": result.get("status"),
        "workflowId": result.get("workflow_id"),
        "runIdReal": result.get("run_id"),
        "startedAt": result.get("started_at"),
        "endedAt": result.get("ended_at"),
        "returnValue": _preview(result.get("return_value")),
        "error": result.get("error"),
        "outputs": outputs,
    }


def _startup_error(entry: dict[str, Any]) -> dict[str, Any]:
    """没有 result 就非零退出 = 编译/加载/校验失败，原因在 stderr 的结构化行里。"""
    lines = [line for line in entry["stderr"] if line.strip()]
    message = None
    code = None
    used = -1
    for index in range(len(lines) - 1, -1, -1):
        text = lines[index].strip()
        if not text.startswith("{"):
            continue
        try:
            payload = json.loads(text)
        except json.JSONDecodeError:
            continue
        if isinstance(payload, dict) and payload.get("message"):
            message = str(payload["message"])
            code = payload.get("error")
            used = index
            break
    # 那一行已经被提成 message 了，别再原样贴一遍（界面上就是同一句话说两次）
    tail = [line for index, line in enumerate(lines) if index != used][-8:]
    return {"code": code, "message": message, "tail": tail}


def _purge_runs() -> None:
    """进程退出时收掉还在跑的子进程：不留孤儿浏览器/worker。"""
    for entry in list(_runs.values()):
        proc = entry["proc"]
        if proc.poll() is None:
            try:
                proc.terminate()
            except Exception:  # noqa: BLE001 - 退出路径上不再抛
                pass


atexit.register(_purge_runs)


def _stop_scheduler() -> None:
    if _scheduler is not None:
        _scheduler.stop()


atexit.register(_stop_scheduler)


# M118-S3：调度器只随首次 bootstrap 启动，导入/单元测试不隐式起线程。
_scheduler: ScheduleScheduler | None = None
_scheduler_lock = threading.Lock()


def _scheduler_instance() -> ScheduleScheduler:
    global _scheduler
    if _scheduler is None:
        with _scheduler_lock:
            if _scheduler is None:
                _scheduler = ScheduleScheduler(WORKSPACE, start_run)
    return _scheduler


def _schedule_error(error: ScheduleError) -> dict[str, Any]:
    if isinstance(error, ScheduleNotFound):
        code = "SCHEDULE_NOT_FOUND"
    elif isinstance(error, ScheduleConflict):
        code = "SCHEDULE_CONFLICT"
    else:
        code = "SCHEDULE_INVALID"
    return {"ok": False, "code": code, "error": str(error)}


def _schedule_failure(exc: Exception) -> dict[str, Any]:
    """调度读写的统一失败形态：业务错误走 `_schedule_error`，IO 错误单独给码。"""
    if isinstance(exc, ScheduleError):
        return _schedule_error(exc)
    return {"ok": False, "code": "SCHEDULE_IO", "error": str(exc)}


@api_method("rpa.listSchedules")
def list_schedules() -> dict[str, Any]:
    try:
        tasks = _scheduler_instance().list()
    except (ScheduleError, OSError) as exc:
        return _schedule_failure(exc)
    return {"ok": True, "schedules": tasks, "applicationOnly": True}


@api_method("rpa.saveSchedule")
def save_schedule(schedule: dict[str, Any]) -> dict[str, Any]:
    try:
        scheduler = _scheduler_instance()
        raw = dict(schedule or {})
        identifier = raw.get("id")
        if identifier:
            task = scheduler.update(
                str(identifier), raw, base_revision=int(raw.get("revision", -1))
            )
        else:
            # 新任务 id 是文件路径的一部分，由服务端分配，前端不拿中文名当文件名。
            import uuid
            task = scheduler.create(raw, task_id=f"task-{uuid.uuid4().hex[:12]}")
    except ValueError:
        return {"ok": False, "code": "SCHEDULE_INVALID", "error": "revision 必须是整数"}
    except (ScheduleError, OSError) as exc:
        return _schedule_failure(exc)
    return {"ok": True, "schedule": task}


@api_method("rpa.deleteSchedule")
def delete_schedule(id: str) -> dict[str, Any]:
    try:
        task = _scheduler_instance().delete(id)
    except (ScheduleError, OSError) as exc:
        return _schedule_failure(exc)
    return {"ok": True, "deleted": task}


@api_method("rpa.runScheduleNow")
def run_schedule_now(id: str) -> dict[str, Any]:
    try:
        task = _scheduler_instance().run_now(id)
    except (ScheduleError, OSError) as exc:
        return _schedule_failure(exc)
    if not task.get("ok", True):
        return task
    return {"ok": True, "runId": task.get("lastRunId"), "schedule": task}


@api_method("rpa.startRun")
def start_run(
    path: str,
    breakpoints: list[str] | None = None,
    show_float: bool = False,
) -> dict[str, Any]:
    """起一个 `rpa-core run` 子进程。同一时刻只允许一个（点两次会起两个浏览器）。

    `breakpoints` 是节点 id 列表，原样转成 CLI 的 `--breakpoints a,b`——调试器事实源
    在 runtime/CLI，编辑器只负责把卡片上点的点送过去，不另存一套断点模型。

    run id 由编辑器**预生成**（uuid）并经 `--run-id` 传给引擎：产物目录
    `_sandbox/runs/<uuid>/` 在启动前就可知，不再有 run-N/artifacts/uuid 三层。
    运行历史（run_history）只扫直接子目录，拍平后「最近运行」才读得到
    （旧嵌套结构它一条都列不出来——流程页曾全是「尚未运行」）。
    """
    started = time.perf_counter()
    busy = [entry["runId"] for entry in _runs.values() if entry["proc"].poll() is None]
    if busy:
        return {
            "ok": False,
            "code": "RUN_ACTIVE",
            "error": f"已有运行中的任务：{busy[0]}（先停止它）",
            "runId": busy[0],
        }
    target = _flow_path(path)

    run_id = str(uuid.uuid4())
    root = RUNS / run_id
    work = root / "work"
    work.mkdir(parents=True, exist_ok=True)

    python = _runner_python()
    argv = [
        # 有独立的 rpa-core 可执行文件就用它（冻结态唯一可行）；否则 python -m。
        *_rpa_argv(),
        "run",
        str(target),
        "--run-id",
        run_id,
        "--artifacts",
        str(RUNS),
        # 工作区根 = 编辑器面板看到的那一个：`board.*` 按它寻址，不传就会落到
        # `~/.rpa-core/workspace`，于是「流程写了、面板里没有」（M117）。
        "--workspace",
        str(WORKSPACE),
    ]
    # 页面内调试不传；定时触发/后台立即运行是「离开编辑器也该看见」的正式运行。
    if show_float:
        argv.append("--float")
    ids = list(dict.fromkeys(str(item) for item in (breakpoints or []) if str(item)))
    if ids:
        argv.extend(["--breakpoints", ",".join(ids)])
    entry: dict[str, Any] = {
        "runId": run_id,
        "path": path,
        "proc": None,
        "root": root,
        # _events_of/_result_of 按 <artifacts>/<realRunId>/ 拼路径：拍平后就是 RUNS/uuid。
        "artifacts": RUNS,
        "work": work,
        "stdout": [],
        "stderr": [],
        "realRunId": run_id,
        "cancelled": False,
        # ★ 两个钟不能混用：perf_counter 算时长，time.time 只用于展示。
        #   混用会算出负数（第一版就是这么错的，探针打出来 -1793149862780 ms）。
        "t0": time.perf_counter(),
        "startedAt": time.time(),
        "argv": argv,
    }
    try:
        proc = subprocess.Popen(
            argv,
            cwd=str(work),
            env=_run_env(),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
    except OSError as exc:
        return {"ok": False, "code": "SPAWN_FAILED", "error": f"起不了子进程：{exc}"}
    entry["proc"] = proc
    threading.Thread(
        target=_pump, args=(proc.stdout, entry["stdout"], entry), daemon=True
    ).start()
    threading.Thread(
        target=_pump, args=(proc.stderr, entry["stderr"], entry), daemon=True
    ).start()
    _runs[run_id] = entry
    return {
        "ok": True,
        "runId": run_id,
        "pid": proc.pid,
        "path": path,
        "argv": argv[1:],
        "python": str(python),
        "artifacts": str(RUNS),
        "runDir": str(root),
        # 子进程的 cwd 收在 run 目录下：样例里 `"workspace": ""` 会 resolve 成 cwd，
        # 用仓库根当 cwd 的话点一次运行就在仓库根写出 hello.txt。
        "cwd": str(work),
        "ms": round((time.perf_counter() - started) * 1000, 1),
    }


@api_method("rpa.runPoll")
def run_poll(run_id: str, since: int = 0) -> dict[str, Any]:
    """轮询：只回传 `since` 之后的事件（界面追加即可，不必重绘）。"""
    entry = _runs.get(run_id)
    if entry is None:
        return {"ok": False, "code": "UNKNOWN_RUN", "error": f"没有这个 run：{run_id}"}
    proc = entry["proc"]
    events = _events_of(entry)
    cursor = max(0, min(int(since or 0), len(events)))
    running = proc.poll() is None
    result = _result_of(entry)
    payload: dict[str, Any] = {
        "ok": True,
        "runId": run_id,
        "running": running,
        "exitCode": proc.poll(),
        "pid": proc.pid,
        "realRunId": entry.get("realRunId"),
        "artifacts": str(entry["artifacts"]),
        "runDir": str(entry["root"]),
        "cancelled": bool(entry["cancelled"]),
        "events": events[cursor:],
        "total": len(events),
        "elapsedMs": round((time.perf_counter() - entry["t0"]) * 1000, 1) if running else None,
        "startedAt": entry["startedAt"],
        "result": _result_summary(result) if result else None,
    }
    # 被用户停掉的 run 也会「没有 result 就非零退出」——那是我们干的，不是启动失败
    # 先算三条件再碰 returncode：桩进程可能根本没有这个属性（test_ppx_bridge 就是这么替身的），
    # 顺序反过来会破坏短路求值，把一个「没跑到」变成 AttributeError。
    stalled = result is None and not running and not entry["cancelled"]
    if stalled and proc.returncode not in (0, None):
        payload["startupError"] = _startup_error(entry)
    if not running:
        payload["stderrTail"] = [line for line in entry["stderr"] if line.strip()][-8:]
    return payload


@api_method("rpa.cancelRun")
def cancel_run(run_id: str) -> dict[str, Any]:
    """停止 = 终止子进程；orchestrator 在子进程内落 cancelled 证据（若走到那一步）。"""
    entry = _runs.get(run_id)
    if entry is None:
        return {"ok": False, "code": "UNKNOWN_RUN", "error": f"没有这个 run：{run_id}"}
    proc = entry["proc"]
    was_running = proc.poll() is None
    if was_running:
        entry["cancelled"] = True
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=5)
    return {
        "ok": True,
        "runId": run_id,
        "cancelled": was_running,
        "exitCode": proc.returncode,
        "events": len(_events_of(entry)),
    }


# ---------------------------------------------------------------------------
# 元素：缺失检测 / 资产列表 / 捕获 → 确认入库 / 详情改名删除
# 「AI 生成的工作流」只把交互元素写成 elementRefs 占位（模型不知道真实选择器），
# 运行期解析不到即 ELEMENT_REF_MISSING；这组 RPC 把缺口摊开并接上 main 的捕获器。
# 捕获（startCapture/capturePoll）只**暂存**描述符，落盘由用户在编辑框里确认
# （commitElement）——名字允许中文，改名时流程里的同名引用一起改。
# ---------------------------------------------------------------------------

# key 必须是 (path, captureId) 复合键：同一流程可能先后起两次捕获，
# 单键会让后一次静默盖掉前一次的状态 —— 用户看到的是「等了半天没反应」。
# ★ captureId 而不是元素名：名字要等抓完、用户在编辑框里确认，捕获期还没有名字。
_CAPTURES: dict[tuple[str, str], dict[str, Any]] = {}


def _capture_key(path: str, capture_id: str) -> tuple[str, str]:
    return (path, capture_id)


def _new_edit_dialog() -> ElementEditDialog | None:
    """win32 原生元素编辑框；非 Windows 返回 None（宿主回退页面弹窗形态）。

    与提示浮窗同一个理由：「捕获 → 确认入库」不该依赖宿主页面活着——
    页面关了、桥断了，桌面框照样能改名入库。
    """
    if sys.platform != "win32":
        return None
    return ElementEditDialog()


# 以下几个薄包装只做「entry/doc 形状 ↔ 内核纯函数」的适配；校验与模型构造的
# 唯一权威在 rpa_core.capture_kit.element_editing，HTML 与 win32 两个编辑面共用。
def _selector_edit_text(doc: dict[str, Any]) -> str:
    return _kernel_edit_text_for(doc)


def _selector_edit_error(doc: dict[str, Any], text: str) -> str | None:
    return validate_selector(doc, text)


def _apply_selector_edit(
    doc: dict[str, Any], text: str, edit_state: dict[str, Any] | None = None,
) -> None:
    """校验过的定位写回 doc（原地，兼容 win32 回调）；新描述符不共享引用。"""
    if validate_selector(doc, text) is not None:
        return
    doc["selector"] = _kernel_apply_selector(doc, text, edit_state=edit_state)["selector"]


def _capture_edit_model(entry: dict[str, Any]) -> dict[str, Any]:
    """会话条目 → 编辑框内容；语义在内核，这里只拆出 preview 字段。"""
    preview = entry.get("preview") or {}
    return _kernel_build_edit_model(
        entry.get("captured") or {},
        name=str(preview.get("name") or entry.get("suggestName") or ""),
        kind=str(preview.get("kind") or ""),
        matches=int(preview.get("matches") or 0),
        node_id=preview.get("nodeId"),
    )


def _commit_from_dialog(
    entry: dict[str, Any], name: str, selector: str,
    edit_state: dict[str, Any] | None = None,
) -> str | None:
    """win32 确认框的保存回调：返回 None=成功关框 / 文案=错误回显留框。

    先校验定位再动盘：定位非法时用户留在框里改，盘上不落半成品。
    """
    captured = entry.get("captured") or {}
    error = _selector_edit_error(captured, selector)
    if error:
        return error
    old_css = (captured.get("selector") or {}).get("css")
    _apply_selector_edit(captured, selector, edit_state)
    # 重测只产出提醒（命中 0/页面已离开），不拦保存；提示随 capturePoll 交给前端。
    warning = _recheck_group_selector(captured, old_css)
    if warning:
        entry["commitWarning"] = warning
    else:
        entry.pop("commitWarning", None)
    res = _do_commit(entry, name)
    return None if res["ok"] else str(res["error"])


def _elements_dir(path: str) -> Path:
    return _flow_path(path).parent / "elements"


# -- 元素库管理元数据（M92/P1） ------------------------------------------------
# 分组放在流程目录的 element_groups.json，**不进 elements/**——listElements 用
# elements/*.json 枚举资产，分组文件放进去会被当成一条没有选择器的假元素。
# 元素归属用顶层显式 group 字段（见 ElementDescriptor），文件名仍是 ref-only 权威。


def _element_groups_path(path: str) -> Path:
    return _flow_path(path).parent / "element_groups.json"


def _load_element_groups(path: str) -> dict[str, Any]:
    target = _element_groups_path(path)
    if not target.is_file():
        return {"version": 1, "groups": []}
    try:
        doc = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError(f"分组文件读不了：{exc}") from exc
    if not isinstance(doc, dict) or not isinstance(doc.get("groups"), list):
        raise ValueError("分组文件格式不对（需要 groups 数组）")
    groups: list[dict[str, Any]] = []
    for item in doc["groups"]:
        if not isinstance(item, dict) or not item.get("id") or not item.get("name"):
            raise ValueError("分组条目缺 id/name")
        groups.append({
            "id": str(item["id"]),
            "name": str(item["name"]),
            "order": int(item.get("order") or 0),
            "collapsed": bool(item.get("collapsed") or False),
        })
    return {"version": 1, "groups": sorted(groups, key=lambda g: (g["order"], g["name"]))}


def _save_element_groups(path: str, doc: dict[str, Any]) -> None:
    _write_element_doc(_element_groups_path(path), doc)


def _group_by_id(groups: list[dict[str, Any]], group_id: str | None) -> dict[str, Any] | None:
    if group_id is None:
        return None
    return next((g for g in groups if g["id"] == group_id), None)


def _element_documents(path: str) -> list[tuple[str, dict[str, Any]]]:
    ed = _elements_dir(path)
    if not ed.is_dir():
        return []
    out: list[tuple[str, dict[str, Any]]] = []
    for f in sorted(ed.glob("*.json")):
        try:
            doc = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(doc, dict):
            out.append((f.stem, doc))
    return out


def _fill_library_fields(doc: dict[str, Any]) -> None:
    """新入库资产补齐影刀对齐字段；**不迁移旧资产**（缺字段就显示未分组/未知）。"""
    meta = doc.get("metadata") or {}
    doc.setdefault("group", None)
    doc.setdefault(
        "framework",
        "web" if doc.get("kind") == "browser" else (meta.get("backend") or "win32"),
    )
    doc.setdefault("processName", meta.get("processName"))
    doc.setdefault("winTitle", meta.get("windowTitle"))
    doc.setdefault("screenshot", None)
    doc.setdefault("lastVerifiedAt", None)
    doc.setdefault("lastVerifyError", None)


def _present_elements(path: str) -> set[str]:
    ed = _elements_dir(path)
    return {f.stem for f in ed.glob("*.json")} if ed.is_dir() else set()


def _session_reachable() -> bool:
    """会话服务端口是否可达。**只是可达**，不等于「会话里已经有插件回传」。

    名字故意叫 reachable：把它当能力真值用，就会重演「进程起来了 ⇒ 能力在线」的假绿灯。
    """
    import socket

    try:
        with socket.create_connection(("127.0.0.1", _studio_endpoint()), timeout=0.3):
            return True
    except OSError:
        return False


# env-status 实测热机 ~3.6s（冷启动更久），3s 预算必然误杀——误杀不只是「报错离线」，
# 还会把处理线程钉在管道收尾上（见 _env_status_json 的注释）。
_ENV_STATUS_TIMEOUT = 10.0


def _env_status_json(argv: list[str]) -> tuple[int, dict[str, Any]]:
    """跑 ``rpa-core env-status``，返回 ``(rc, JSON)``；超时抛 ``TimeoutExpired``。

    ★ 不能用 ``subprocess.run`` 的 ``capture_output`` + ``timeout``：``rpa-core.exe``
    是 shim，会再 spawn python 孙进程；超时 kill 掉 shim 后孙进程仍持有 stdout 管道，
    ``run`` 的收尾读**一直堵到孙进程自己退出**——HTTP 处理线程就这么被钉死，前端
    30s 超时（2026-11-13 早真机：开机冷启动 env-status >3s 被 3s 预算误杀，
    线程跟着挂死，用户看到「RPA Probe TIMEOUT: PPX API 调用超时（30000ms）」）。
    改成落临时文件：kill 完 shim 立刻能走，孙进程接着写文件无害。
    """
    import tempfile

    with tempfile.TemporaryFile(mode="w+b") as tmp:
        proc = subprocess.Popen(
            [*argv, "env-status"],
            cwd=str(WORKSPACE),
            env=_run_env(),
            stdout=tmp,
            stderr=subprocess.DEVNULL,
        )
        try:
            rc = proc.wait(timeout=_ENV_STATUS_TIMEOUT)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=5)
            raise
        tmp.seek(0)
        raw = tmp.read()
    return rc, json.loads(raw.decode("utf-8", errors="replace"))


def _offline_fix(browsers: dict) -> str:
    """全离线时的修法：按浏览器分级，只说「装了插件」的那些。

    笼统的「已装插件：chrome, edge；先打开装好插件的浏览器再试」有两个毛病
    （q 实测困惑）：把用户以为没装的浏览器也列上（开发者模式装载没有图标），
    且不区分「没开着」和「开着没连上」——这两种的下一步完全不同。
    """
    parts = []
    for name, info in sorted(browsers.items()):
        if not isinstance(info, dict):
            continue
        if not (info.get("installed") or info.get("enabled")):
            continue  # 没装插件的浏览器不出现在提示里
        label = {"edge": "Edge", "chrome": "Chrome"}.get(name, name)
        if info.get("running"):
            parts.append(f"{label} 开着但插件没连上：完全退出 {label} 再打开")
        else:
            parts.append(f"{label} 没开着：打开 {label} 再试")
    if not parts:
        return "还没装浏览器插件：先安装并启用，再打开浏览器"
    return "；".join(parts)


@api_method("rpa.capabilitySnapshot")
def capability_snapshot() -> dict[str, Any]:
    """一次取回能力真值：运行时 / 扩展在线 / 各浏览器 / 会话端口。

    真值来自 `rpa-core env-status`（与 devserver 同一份结构），不猜、不缓存。
    **探测必须发生在 spawn 之前**：旧实现起完子进程才知道行不行，用户会在
    「看起来在等」的状态里空等一分钟。任何异常都按离线处理，并给出具体修法。
    """
    started = time.perf_counter()
    snap: dict[str, Any] = {
        "ok": True,
        "runtime": False,
        "extensionOnline": False,
        "browsers": {},
        "sessionReachable": _session_reachable(),
        "fix": None,
    }
    try:
        argv = _rpa_argv()
    except RuntimeError:
        # 异常里带的是实现名词（路径、模块名），不能直接当界面文案。
        snap["fix"] = "运行时没连上：重新打开窗口，或在设置里重装运行时"
        snap["ms"] = round((time.perf_counter() - started) * 1000, 1)
        return snap
    try:
        rc, doc = _env_status_json(argv)
    except (OSError, subprocess.SubprocessError, ValueError, TypeError) as exc:
        snap["fix"] = f"连不上运行时（{type(exc).__name__}）：重新打开窗口再试"
        snap["ms"] = round((time.perf_counter() - started) * 1000, 1)
        return snap
    browsers = doc.get("browsers") or {}
    snap["browsers"] = browsers
    snap["runtime"] = rc == 0
    snap["extensionOnline"] = any(
        bool(info.get("online")) for info in browsers.values() if isinstance(info, dict)
    )
    if not snap["runtime"]:
        snap["fix"] = "运行时没连上：重新打开窗口再试"
    elif not snap["extensionOnline"]:
        snap["fix"] = _offline_fix(browsers)
    snap["ms"] = round((time.perf_counter() - started) * 1000, 1)
    return snap


def resolve_target(
    command: str | None, capabilities: dict[str, Any], override: str | None = None
) -> dict[str, Any]:
    """**唯一权威**：把「命令类型 + 能力真值」收敛成一个 target。

    前端不再传 target / browserType，也不再让用户选网页还是桌面。
    `desktop` 一律带 `--hover`（桌面 hover 本身就是双通道仲裁，混合流程靠它接住先回传者）。
    返回值带 decidedBy，自动决策可解释；override 只在本次调用生效，不写回任何配置。
    """
    if override in ("browser", "desktop"):
        return {
            "target": override,
            "hover": override == "desktop",
            "reason": "你选的方式（只本次生效）",
            "decidedBy": "override",
        }
    cmd = (command or "").strip().lower()
    if cmd.startswith("browser."):
        return {
            "target": "browser",
            "hover": False,
            "reason": "这一步作用在网页上",
            "decidedBy": "command",
        }
    if cmd.startswith("desktop."):
        return {
            "target": "desktop",
            "hover": True,
            "reason": "这一步作用在桌面控件上",
            "decidedBy": "command",
        }
    online = bool(capabilities.get("extensionOnline"))
    return {
        "target": "browser" if online else "desktop",
        "hover": not online,
        "reason": "这一步没写明位置，按当前能用的方式",
        "decidedBy": "capability",
    }


def _scan_missing(path: str) -> list[dict[str, Any]]:
    """扫 elementRefs 缺口的**唯一权威**；渲染与启动捕获共用，避免两处各算一份。"""
    data, _ = _read_document(_flow_path(path))
    present = _present_elements(path)
    missing: list[dict[str, Any]] = []

    def walk(node: dict[str, Any]) -> None:
        if not isinstance(node, dict):
            return
        for param, name in (node.get("elementRefs") or {}).items():
            if name not in present:
                missing.append(
                    {
                        "nodeId": node.get("id"),
                        "command": node.get("command"),
                        "param": param,
                        "name": name,
                    }
                )
        for key in _NESTED:
            for child in node.get(key) or []:
                walk(child)

    walk(data.get("root"))
    return missing


@api_method("rpa.missingElements")
def missing_elements(path: str) -> dict[str, Any]:
    """扫描 workflow 的 elementRefs：引用了、但 elements/ 下没有同名文件 = 待补元素。

    这正是「AI 生成的工作流」与「真正能跑的工作流」之间的缺口：生成时交互元素只能
    写成 elementRefs 占位（模型不知道真实选择器），运行期解析不到即 ELEMENT_REF_MISSING。
    这里把缺口摊开，前端据此提示用户「去捕获 / 提供」每个待补元素。
    """
    started = time.perf_counter()
    missing = _scan_missing(path)
    # M66：能力与缺口同批取，避免「渲染时说在线、点下去已离线」的两次探测漂移。
    capabilities = capability_snapshot()
    for item in missing:
        decision = resolve_target(item.get("command"), capabilities)
        item["decision"] = decision
        item["capabilityFix"] = (
            capabilities["fix"]
            if decision["target"] == "browser" and not capabilities["extensionOnline"]
            else None
        )
    return {
        "ok": True,
        "missing": missing,
        "resolved": sorted(_present_elements(path)),
        "capabilities": capabilities,
        "ms": round((time.perf_counter() - started) * 1000, 1),
    }


# ---------------------------------------------------------------------------
# 信息板（board）：工作区级共享资产，跨流程可读可写（M117）
#
# 存储与校验都在 `rpa_core.workers.board_store`，这里只负责「读出来给界面看」。
# 不复制第二份结构定义：board.json 的字段口径只有那一个权威实现。
# ---------------------------------------------------------------------------
BOARD_RPC_MAX_ROWS = 5000
# 一次最多取这么多张缩略图：超过就是「整块板都想要」，那不如分批来，别一口气把
# 几十 MB base64 塞进一次 RPC 的回包。
BOARD_ASSET_BATCH = 200


@api_method("rpa.listBoards")
def list_boards() -> dict[str, Any]:
    """列出 `WORKSPACE/boards/*.json` 的摘要，供底栏「信息板」左栏渲染。

    块级容错：某一块板坏了只让该条带 ``error``，面板照常打开——用户得先看见
    「哪块坏了」，而不是整个入口消失。
    """
    started = time.perf_counter()
    items = board_store.list_boards(WORKSPACE)
    return {
        "ok": True,
        "boards": items,
        "dir": str(WORKSPACE / "boards"),
        "ms": round((time.perf_counter() - started) * 1000, 1),
    }


@api_method("rpa.readBoard")
def read_board(board_id: str) -> dict[str, Any]:
    """读一块板的完整内容；行数超限时截断并**显式标记**。

    ``truncated`` 由后端给：前端自己按 5000 行截，会变成「界面少了一半却没人说」
    —— 截断是可见状态，不是静默降级。
    """
    started = time.perf_counter()
    try:
        obj = board_store.load_board(WORKSPACE, board_id)
    except board_store.BoardNotFound as exc:
        return {
            "ok": False,
            "error": str(exc),
            "code": "BOARD_NOT_FOUND",
            "boardId": board_id,
        }
    except board_store.BoardError as exc:
        return {
            "ok": False,
            "error": str(exc),
            "code": "BOARD_CORRUPT",
            "boardId": board_id,
        }
    rows = obj["rows"]
    truncated = len(rows) > BOARD_RPC_MAX_ROWS
    return {
        "ok": True,
        "board": {**obj, "rows": rows[:BOARD_RPC_MAX_ROWS] if truncated else rows},
        "truncated": truncated,
        "rowTotal": len(rows),
        "ms": round((time.perf_counter() - started) * 1000, 1),
    }


@api_method("rpa.createBoard")
def create_board(
    title: str,
    columns: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """按用户给的**名称**新建一块空板，id 由 `board_store.next_board_id` 分配。

    id 不接受界面传值：它一旦可由用户填，就会和「自动维护」打架（同名/重号/路径穿越）。
    名称允许中文；列表里展示名称，同时露出 id 供流程里的 `board.append` 引用。
    已存在就报错、**不覆盖**：board 是跨流程共享资产，静默覆盖等于删别人的数据。
    """
    started = time.perf_counter()
    try:
        name = board_store.validate_board_title(title)
        board_id = board_store.next_board_id(WORKSPACE)
        obj = board_store.create_board(
            WORKSPACE,
            board_id,
            columns or [{"key": "content", "label": "内容", "type": "text"}],
            title=name,
        )
    except board_store.BoardError as exc:
        return {
            "ok": False,
            "code": "INVALID_INPUT",
            "error": str(exc),
            "boardId": None,
        }
    return {
        "ok": True,
        "board": obj,
        "ms": round((time.perf_counter() - started) * 1000, 1),
    }


@api_method("rpa.saveBoard")
def save_board(
    board_id: str,
    rows: list[dict[str, Any]],
    base_revision: int,
) -> dict[str, Any]:
    """整表保存。``base_revision`` 是界面读到的那一版，对不上就报冲突且**不写盘**。

    冲突不是「再试一次」能解决的：流程可能刚往这块板追加了几行，用户得先看到新数据，
    再决定自己的编辑要不要覆盖。所以只回状态，不替用户合并。
    """
    started = time.perf_counter()
    try:
        result = board_store.replace_rows(
            WORKSPACE,
            board_id,
            rows,
            base_revision=base_revision,
            source="manual",
        )
    except board_store.BoardConflict as exc:
        return {
            "ok": False,
            "code": "BOARD_CONFLICT",
            "error": str(exc),
            "boardId": board_id,
            "expected": exc.expected,
            "actual": exc.actual,
        }
    except board_store.BoardError as exc:
        return {
            "ok": False,
            "code": "INVALID_INPUT",
            "error": str(exc),
            "boardId": board_id,
        }
    return {
        "ok": True,
        **result,
        "boardId": board_id,
        "ms": round((time.perf_counter() - started) * 1000, 1),
    }


@api_method("rpa.saveBoardSchema")
def save_board_schema(
    board_id: str,
    columns: list[dict[str, Any]],
    base_revision: int,
) -> dict[str, Any]:
    """保存字段定义（增列 / 改类型 / 改选项 / 改宽），列 key 不可改名或删除。

    与 `rpa.saveBoard` 共用 `base_revision`：字段和行是同一块板的两次修改，
    不共用版本就会出现「刚加的列被旧字段定义覆盖」。
    """
    started = time.perf_counter()
    try:
        result = board_store.save_board_schema(
            WORKSPACE, board_id, columns, base_revision=base_revision
        )
    except board_store.BoardConflict as exc:
        return {
            "ok": False,
            "code": "BOARD_CONFLICT",
            "error": str(exc),
            "boardId": board_id,
            "expected": exc.expected,
            "actual": exc.actual,
        }
    except board_store.BoardError as exc:
        return {"ok": False, "code": "INVALID_INPUT", "error": str(exc), "boardId": board_id}
    return {
        "ok": True,
        **result,
        "boardId": board_id,
        "ms": round((time.perf_counter() - started) * 1000, 1),
    }


@api_method("rpa.saveBoardView")
def save_board_view(
    board_id: str,
    views: list[dict[str, Any]],
    active_view: str,
    base_revision: int,
) -> dict[str, Any]:
    """保存视图（看法）。视图改动不改 rows，但仍走同一把乐观锁。"""
    started = time.perf_counter()
    try:
        result = board_store.save_board_views(
            WORKSPACE, board_id, views, active_view, base_revision=base_revision
        )
    except board_store.BoardConflict as exc:
        return {
            "ok": False,
            "code": "BOARD_CONFLICT",
            "error": str(exc),
            "boardId": board_id,
            "expected": exc.expected,
            "actual": exc.actual,
        }
    except board_store.BoardError as exc:
        return {"ok": False, "code": "INVALID_INPUT", "error": str(exc), "boardId": board_id}
    return {
        "ok": True,
        **result,
        "boardId": board_id,
        "ms": round((time.perf_counter() - started) * 1000, 1),
    }


@api_method("rpa.saveBoardAsset")
def save_board_asset(board_id: str, data: str, filename: str = "") -> dict[str, Any]:
    """把粘贴/选文件进来的一个附件存成板资产，回文件名 + data URL。

    前端只回传浏览器给的 data URL（剪贴板只有 Blob，没有路径），落盘与大小/
    格式校验都在 `board_store.save_asset`；界面拿回来的 ``name`` 直接写进附件格。
    ``filename`` 只用来推扩展名（PDF/xlsx 这些 MIME 表里没有的），不影响内容寻址。
    顺手把 data URL 一起回给界面：刚传的附件不必再走一趟 `readBoardAssets`。
    """
    started = time.perf_counter()
    try:
        saved = board_store.save_asset(WORKSPACE, board_id, data, filename=filename)
    except board_store.BoardError as exc:
        return {"ok": False, "code": "INVALID_INPUT", "error": str(exc), "boardId": board_id}
    return {
        "ok": True,
        **saved,
        "dataUrl": board_store.asset_data_url(WORKSPACE, board_id, saved["name"]),
        "boardId": board_id,
        "ms": round((time.perf_counter() - started) * 1000, 1),
    }


@api_method("rpa.readBoardAssets")
def read_board_assets(board_id: str, names: list[str] | None = None) -> dict[str, Any]:
    """按名批量取资产（data URL），供图片列一次加载整屏缩略图。

    一次一张会把「一屏 20 行」变成 20 趟往返；所以按名批量。缺图（被删/没存过）
    只在该名上回 ``None``，不整单失败——空图格是正常状态。
    """
    started = time.perf_counter()
    wanted = [str(name) for name in (names or [])][:BOARD_ASSET_BATCH]
    assets: dict[str, str | None] = {}
    for name in wanted:
        try:
            assets[name] = board_store.asset_data_url(WORKSPACE, board_id, name)
        except board_store.BoardError:
            # 非法名（含路径穿越）不进结果，也不报错：界面上就是一张画不出来的图。
            continue
    return {
        "ok": True,
        "assets": assets,
        "boardId": board_id,
        "ms": round((time.perf_counter() - started) * 1000, 1),
    }


# ---------------------------------------------------------------------------
# 流程库与运行历史（M118-S2，管理后台页）
#
# 薄封装 `flowstore.WorkflowDirStore` 与 `run_history`：这两份能力 M27/M25 就在，
# 不在 api.py 里重写第二套流程清单或删除逻辑（两套 = 必然漂移）。
# 事实源是 `WORKSPACE/workflows/<name>/workflow.json`，目录名即流程 id。
# ---------------------------------------------------------------------------


def _flow_store() -> WorkflowDirStore:
    return WorkflowDirStore(WORKSPACE / "workflows")


def _flow_summary(name: str, latest: dict[str, Any] | None) -> dict[str, Any]:
    """一条流程的列表行。读不到/坏文件只让这一行带 error，不拖垮整个列表。"""
    store = _flow_store()
    directory = store.directory(name)
    entry: dict[str, Any] = {
        "id": name,
        "path": f"workflows/{name}/workflow.json",
        "name": name,
        "title": name,
        "error": None,
        "modifiedAt": None,
        "elementCount": 0,
        "nodeCount": 0,
        "boardCount": 0,
        "lastRun": None,
    }
    try:
        document = store.read(name)
        entry["title"] = document.get("name") or name
        # 从流程 AST 现算节点数：元素资产数多数流程是 0，拿它当主 meta 等于什么都没说。
        entry["nodeCount"] = len(_walk_nodes(document.get("root") or {}))
    except (WorkflowStoreError, OSError) as exc:
        entry["error"] = str(exc)
    try:
        entry["modifiedAt"] = (directory / "workflow.json").stat().st_mtime
    except OSError:
        pass
    elements = directory / "elements"
    if elements.is_dir():
        entry["elementCount"] = len(list(elements.glob("*.json")))
    # 引用了哪些信息板：流程里 board.* 指令的 board 参数去重，便于回答「这流程写哪块板」。
    boards: set[str] = set()
    try:
        document = store.read(name)
        for node in _walk_nodes(document.get("root") or {}):
            command = node.get("command") or ""
            if command.startswith("board."):
                board_id = (node.get("with") or {}).get("board")
                if isinstance(board_id, str) and board_id:
                    boards.add(board_id)
    except (WorkflowStoreError, OSError):
        pass
    entry["boards"] = sorted(boards)
    entry["boardCount"] = len(boards)
    if latest:
        entry["lastRun"] = {
            "runId": latest.get("runId"),
            "status": latest.get("status"),
            "startedAt": latest.get("startedAt"),
            "endedAt": latest.get("endedAt"),
            "durationMs": latest.get("durationMs"),
        }
    return entry


def _walk_nodes(node: dict[str, Any]) -> list[dict[str, Any]]:
    """展开 AST（含分支/循环体），供统计 board 引用。"""
    out = [node]
    for key in _NESTED:
        for child in node.get(key) or []:
            if isinstance(child, dict):
                out.extend(_walk_nodes(child))
    return out


@api_method("rpa.listFlows")
def list_flows() -> dict[str, Any]:
    """流程列表 + 每条最近一次运行摘要。

    运行历史按 `workflowId` 匹配（run_history 的既有口径），与流程目录名一致。
    """
    started = time.perf_counter()
    runs = run_history.list_runs(RUNS, limit=0)
    latest: dict[str, Any] = {}
    for item in runs:  # list_runs 已按时间倒序，首个命中即最近一次
        key = item.get("workflowId") or ""
        if key and key not in latest:
            latest[key] = item
    store = _flow_store()
    flows = [_flow_summary(name, latest.get(name)) for name in store.list()]
    return {
        "ok": True,
        "flows": flows,
        "root": str(store.root),
        "ms": round((time.perf_counter() - started) * 1000, 1),
    }


def _blank_workflow(name: str) -> dict[str, Any]:
    return {
        "schema_version": "1.0",
        "id": name,
        "name": name,
        "inputs": {},
        "root": {"type": "sequence", "id": "root", "children": []},
    }


@api_method("rpa.createFlow")
def create_flow(name: str) -> dict[str, Any]:
    """新建空流程。已存在则拒绝，不覆盖（流程目录里可能已有元素资产）。"""
    try:
        store = _flow_store()
        if store.directory(name).exists():
            raise WorkflowStoreError(f"workflow already exists: {name}")
        store.write(name, _blank_workflow(name))
    except (WorkflowStoreError, OSError) as exc:
        return {"ok": False, "code": "INVALID_INPUT", "error": str(exc), "id": name}
    return {"ok": True, "id": name, "path": f"workflows/{name}/workflow.json"}


@api_method("rpa.copyFlow")
def copy_flow(name: str, new_name: str) -> dict[str, Any]:
    try:
        _flow_store().copy_flow(name, new_name)
    except (WorkflowStoreError, OSError) as exc:
        return {"ok": False, "code": "INVALID_INPUT", "error": str(exc), "id": name}
    return {"ok": True, "id": new_name, "path": f"workflows/{new_name}/workflow.json"}


@api_method("rpa.renameFlow")
def rename_flow(name: str, new_name: str) -> dict[str, Any]:
    """重命名流程目录。

    正在编辑器里打开的流程拒绝改名：编辑器按旧路径持有 `_flows[path]` 的句柄与 sha，
    改名后它再保存就会写出一个「旧名字的残留副本」。
    """
    if any(key.startswith(f"workflows/{name}/") for key in _flows):
        return {
            "ok": False,
            "code": "FLOW_OPEN",
            "error": f"流程 {name} 正在编辑器中打开，先关闭再改名",
            "id": name,
        }
    try:
        _flow_store().rename_flow(name, new_name)
    except (WorkflowStoreError, OSError) as exc:
        return {"ok": False, "code": "INVALID_INPUT", "error": str(exc), "id": name}
    return {"ok": True, "id": new_name, "path": f"workflows/{new_name}/workflow.json"}


@api_method("rpa.deleteFlow")
def delete_flow(name: str, *, purge: bool = True) -> dict[str, Any]:
    """删除流程及其附属资产（ADR 0017 §2.4）。

    返回里带 ``removed`` 明细，让界面能把「实际删了什么」显示出来，
    而不是只说一句「已删除」。历史运行按 workflowId 清（`run_history.purge_runs`）。
    """
    if any(key.startswith(f"workflows/{name}/") for key in _flows):
        return {
            "ok": False,
            "code": "FLOW_OPEN",
            "error": f"流程 {name} 正在编辑器中打开，先关闭再删除",
            "id": name,
        }
    store = _flow_store()
    try:
        directory = store.directory(name)
        elements = len(list((directory / "elements").glob("*.json")))
        store.delete_flow(name, purge=purge)
    except (WorkflowStoreError, OSError) as exc:
        return {"ok": False, "code": "INVALID_INPUT", "error": str(exc), "id": name}
    removed_runs = run_history.purge_runs(RUNS, name) if purge else 0
    return {
        "ok": True,
        "id": name,
        "removed": {"elements": elements, "runs": removed_runs, "assets": bool(purge)},
    }


@api_method("rpa.flowDeletePreview")
def flow_delete_preview(name: str) -> dict[str, Any]:
    """删除前的连带范围预览：确认框要列出数量，且默认按钮是「取消」。"""
    store = _flow_store()
    try:
        directory = store.directory(name)
        if not (directory / "workflow.json").is_file():
            raise WorkflowStoreError(f"workflow not found: {name}")
        elements = len(list((directory / "elements").glob("*.json")))
        runs = [r for r in run_history.list_runs(RUNS, limit=0) if r.get("workflowId") == name]
        return {
            "ok": True,
            "id": name,
            "elements": elements,
            "runs": len(runs),
            "hasData": (directory / "data").is_dir(),
            "open": any(key.startswith(f"workflows/{name}/") for key in _flows),
        }
    except (WorkflowStoreError, OSError) as exc:
        return {"ok": False, "code": "INVALID_INPUT", "error": str(exc), "id": name}


@api_method("rpa.listRuns")
def list_runs_rpc(workflow_id: str = "", limit: int = 200) -> dict[str, Any]:
    """全局运行历史，可按流程筛选。只读，不提供「删除历史」（删除随流程走）。"""
    started = time.perf_counter()
    runs = run_history.list_runs(RUNS, limit=0)
    if workflow_id:
        runs = [item for item in runs if item.get("workflowId") == workflow_id]
    return {
        "ok": True,
        "runs": runs[: max(1, int(limit or 200))],
        "total": len(runs),
        "root": str(RUNS),
        "ms": round((time.perf_counter() - started) * 1000, 1),
    }


@api_method("rpa.readRun")
def read_run_rpc(run_id: str) -> dict[str, Any]:
    """单次运行详情（事件时间线）。给「在编辑器里看这次运行」用。"""
    try:
        detail = run_history.read_run(RUNS, run_id)
    except run_history.RunNotFoundError as exc:
        return {"ok": False, "code": "RUN_NOT_FOUND", "error": str(exc), "runId": run_id}
    return {"ok": True, "run": detail}


@api_method("rpa.listElements")
def list_elements(path: str) -> dict[str, Any]:
    """列出流程已捕获的元素资产（elements/*.json）。

    附带 ``refCount``（流程里多少参数指向它）——元素面板据此把「被引用」显示出来，
    数与引用清单一同源，不许前端自己再扫一遍流程文件。M92/P1 起同时返回分组与
    影刀对齐的来源字段（framework/processName/winTitle/screenshot/校验状态），
    供 P2 的树形元素库直接渲染；缺字段的旧资产返回 None，不迁移、不猜值。
    """
    started = time.perf_counter()
    try:
        group_names = {
            g["id"]: g["name"] for g in _load_element_groups(path)["groups"]
        }
    except ValueError:
        group_names = {}
    ed = _elements_dir(path)
    counts: dict[str, int] = {}
    for ref in _all_element_refs(path):
        counts[ref["name"]] = counts.get(ref["name"], 0) + 1
    items: list[dict[str, Any]] = []
    if ed.is_dir():
        for f in sorted(ed.glob("*.json")):
            try:
                doc = json.loads(f.read_text(encoding="utf-8"))
                sel = doc.get("selector") or {}
                locator = sel.get("locator")
                items.append(
                    {
                        "name": f.stem,
                        "kind": doc.get("kind"),
                        # 相似元素组（S6.3）：界面据此加组徽标，不拿 verifyCount 猜——
                        # 单元素捕获时也会写 verifyCount，两者语义不同。
                        "elementKind": doc.get("elementKind"),
                        "driver": locator.get("driver") if isinstance(locator, dict) else None,
                        "selector": sel.get("css") or sel.get("locator"),
                        "refCount": counts.get(f.stem, 0),
                        "group": doc.get("group"),
                        "groupName": group_names.get(doc.get("group")),
                        "framework": doc.get("framework"),
                        "processName": doc.get("processName"),
                        "winTitle": doc.get("winTitle"),
                        "screenshot": doc.get("screenshot"),
                        "capturedAt": doc.get("capturedAt"),
                        "verifyCount": doc.get("verifyCount"),
                        "lastVerifiedAt": doc.get("lastVerifiedAt"),
                        "lastVerifyError": doc.get("lastVerifyError"),
                    }
                )
            except Exception:
                items.append({
                    "name": f.stem, "kind": None, "selector": None,
                    "refCount": counts.get(f.stem, 0), "error": "解析失败",
                })
    return {
        "ok": True,
        "elements": items,
        "dir": str(ed),
        "ms": round((time.perf_counter() - started) * 1000, 1),
    }


@api_method("rpa.elementShot")
def element_shot(path: str, name: str) -> dict[str, Any]:
    """按资产名取它的缩略图（data URL）——**按需拉**，不塞进 ``listElements``。

    二十个元素各带一张几百 KB 的 base64，会把每次刷新都拖成几百毫秒；而缩略图只在
    详情卡里看一张。所以列表只回 ``screenshot`` 那几个标量字段，图要单独来拿。

    没有图（旧资产 ``screenshot: null``、或 png 被删）回 ``shot: None`` + ``ok: true``：
    「没图」是正常状态，不是错误——界面显示占位块即可。
    """
    ed = _elements_dir(path)
    target = ed / f"{name}.json"
    try:
        doc = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, UnicodeDecodeError):
        return {"ok": False, "code": "NOT_FOUND", "error": f"没有这个元素：{name}"}
    entry = doc.get("screenshot") if isinstance(doc, dict) else None
    return {"ok": True, "name": name, "shot": element_shot_payload(ed, entry)}


# -- M92/P1：元素库管理 RPC（只做数据与文件，界面在 P2 消费） -------------------
# 红线：不恢复手写选择器入口；不动 ref-only（文件名就是名字）；批量删除仍走
# deleteElement 的引用护栏，这里只提供「移动/复制/查引用」等不会造悬空引用的操作。


def _groups_or_error(path: str) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    try:
        return _load_element_groups(path), None
    except ValueError as exc:
        return None, _element_error("BAD_GROUPS", str(exc))


@api_method("rpa.listElementGroups")
def list_element_groups(path: str) -> dict[str, Any]:
    """分组树的数据源：分组 + 元素数 + 未分组数（只读，不改盘）。"""
    doc, error = _groups_or_error(path)
    if error:
        return error
    assert doc is not None
    ids = {g["id"] for g in doc["groups"]}
    counts: dict[str, int] = {}
    ungrouped = 0
    for _name, element in _element_documents(path):
        gid = element.get("group")
        if gid in ids:
            counts[gid] = counts.get(gid, 0) + 1
        else:
            ungrouped += 1
    return {
        "ok": True,
        "groups": [{**g, "elementCount": counts.get(g["id"], 0)} for g in doc["groups"]],
        "ungrouped": ungrouped,
    }


@api_method("rpa.setElementGroupCollapsed")
def set_element_group_collapsed(
    path: str, group_id: str, collapsed: bool
) -> dict[str, Any]:
    """折叠状态落盘：刷新后树的展开/收起保持。只改 groups.json，不碰元素。"""
    doc, error = _groups_or_error(path)
    if error:
        return error
    assert doc is not None
    group = _group_by_id(doc["groups"], group_id)
    if group is None:
        return _element_error("GROUP_NOT_FOUND", "没有这个分组")
    group["collapsed"] = bool(collapsed)
    _save_element_groups(path, doc)
    return {"ok": True, "group_id": group_id, "collapsed": bool(collapsed)}


@api_method("rpa.createElementGroup")
def create_element_group(path: str, name: str) -> dict[str, Any]:
    name = (name or "").strip()
    if not _valid_element_name(name):
        return _element_error("BAD_NAME", "分组名不能用这个字")
    doc, error = _groups_or_error(path)
    if error:
        return error
    assert doc is not None
    if any(g["name"] == name for g in doc["groups"]):
        return _element_error("GROUP_NAME_TAKEN", f"已经有分组叫「{name}」了")
    import uuid

    group = {
        "id": uuid.uuid4().hex[:12],
        "name": name,
        "order": max((g["order"] for g in doc["groups"]), default=-1) + 1,
        "collapsed": False,
    }
    doc["groups"].append(group)
    _save_element_groups(path, doc)
    return {"ok": True, "group": {**group, "elementCount": 0}}


@api_method("rpa.renameElementGroup")
def rename_element_group(path: str, group_id: str, name: str) -> dict[str, Any]:
    name = (name or "").strip()
    if not _valid_element_name(name):
        return _element_error("BAD_NAME", "分组名不能用这个字")
    doc, error = _groups_or_error(path)
    if error:
        return error
    assert doc is not None
    group = _group_by_id(doc["groups"], group_id)
    if group is None:
        return _element_error("GROUP_NOT_FOUND", "没有这个分组")
    if any(g["name"] == name and g["id"] != group_id for g in doc["groups"]):
        return _element_error("GROUP_NAME_TAKEN", f"已经有分组叫「{name}」了")
    group["name"] = name
    _save_element_groups(path, doc)
    return {"ok": True, "group": group}


@api_method("rpa.deleteElementGroup")
def delete_element_group(
    path: str, group_id: str, move_to: str | None = None
) -> dict[str, Any]:
    """删分组；组内元素移到 ``move_to``（None = 未分组），**不删元素**。"""
    doc, error = _groups_or_error(path)
    if error:
        return error
    assert doc is not None
    group = _group_by_id(doc["groups"], group_id)
    if group is None:
        return _element_error("GROUP_NOT_FOUND", "没有这个分组")
    if move_to is not None and _group_by_id(doc["groups"], move_to) is None:
        return _element_error("GROUP_NOT_FOUND", "目标分组不存在")
    moved: list[str] = []
    for name, element in _element_documents(path):
        if element.get("group") != group_id:
            continue
        element["group"] = move_to
        _write_element_doc(_elements_dir(path) / f"{name}.json", element)
        moved.append(name)
    doc["groups"] = [g for g in doc["groups"] if g["id"] != group_id]
    _save_element_groups(path, doc)
    return {"ok": True, "group_id": group_id, "moved": sorted(moved)}


@api_method("rpa.moveElementsToGroup")
def move_elements_to_group(
    path: str, names: list[str], group_id: str | None = None
) -> dict[str, Any]:
    """批量移动元素到分组；``group_id=None`` = 移回未分组。只改归属，不碰引用。"""
    doc, error = _groups_or_error(path)
    if error:
        return error
    assert doc is not None
    if group_id is not None and _group_by_id(doc["groups"], group_id) is None:
        return _element_error("GROUP_NOT_FOUND", "目标分组不存在")
    wanted = sorted({str(n).strip() for n in (names or []) if str(n).strip()})
    if not wanted:
        return _element_error("BAD_NAME", "没有要移动的元素")
    existing = dict(_element_documents(path))
    missing = [name for name in wanted if name not in existing]
    if missing:
        return _element_error("NOT_FOUND", f"没有这些资产：{', '.join(missing)}")
    for name in wanted:
        element = existing[name]
        element["group"] = group_id
        _write_element_doc(_elements_dir(path) / f"{name}.json", element)
    return {"ok": True, "moved": wanted, "group": group_id}


@api_method("rpa.copyElement")
def copy_element(path: str, name: str, new_name: str) -> dict[str, Any]:
    """复制资产为新名字；新资产不绑节点（ref-only 下未引用就是库存）。"""
    name = (name or "").strip()
    new_name = (new_name or "").strip()
    if not _valid_element_name(name) or not _valid_element_name(new_name):
        return _element_error("BAD_NAME", "名字不能用这个值")
    target_dir = _elements_dir(path)
    source = target_dir / f"{name}.json"
    target = target_dir / f"{new_name}.json"
    if not source.is_file():
        return _element_error("NOT_FOUND", f"没有这个资产：{name}")
    if target.exists():
        return _element_error("NAME_TAKEN", f"已经有一个叫「{new_name}」的元素了")
    try:
        doc = json.loads(source.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return _element_error("BAD_JSON", f"资产文件读不了：{exc}")
    doc["name"] = new_name
    _fill_library_fields(doc)
    _write_element_doc(target, doc)
    return {"ok": True, "name": new_name, "copiedFrom": name}


@api_method("rpa.findUnusedElements")
def find_unused_elements(path: str) -> dict[str, Any]:
    """查找未使用元素：引用计数为 0 的资产（库面板的筛选数据源）。"""
    counts: dict[str, int] = {}
    for ref in _all_element_refs(path):
        counts[ref["name"]] = counts.get(ref["name"], 0) + 1
    unused = [
        name for name, _doc in _element_documents(path)
        if counts.get(name, 0) == 0
    ]
    return {"ok": True, "elements": unused}


@api_method("rpa.elementReferences")
def element_references(path: str, name: str) -> dict[str, Any]:
    """查找引用：与删除护栏/详情同源的结构化引用清单。"""
    if not _valid_element_name(name):
        return _element_error("BAD_NAME", "这个名字用不了")
    refs = _element_references(path, name)
    return {"ok": True, "name": name, "count": len(refs), "references": refs}


# ---- 提示面：宿主界面里不出现提示（2026-11-12 交互改版） --------------------
# 元素面板只留「一个捕获按钮 + 资产清单」。检环境、没连上、这次没成、删不掉这些消息
# 全部走桌面浮窗——捕获期主窗要让开目标，浮窗是唯一能被看见的那块界面。


def _new_float() -> Any:
    """一个新的桌面浮窗；非 Windows 或建不起来时返回 None（引擎层仍可用）。"""
    if sys.platform != "win32":
        return None
    try:
        return CaptureFloat()
    except Exception:  # noqa: BLE001 - 没有浮窗不该把 RPC 拖死
        return None


def _notify(title: str, detail: str = "", *, auto_hide_ms: int = 12000) -> None:
    """把**捕获过程自己**的提示显示在桌面浮窗；点「关闭」或到点自动收起。

    只给捕获链路用（环境没就绪 / 离线 / 失败）。删除、引用检查这类业务提示归
    网页端，别再从这里弹窗——置顶浮窗没有系统关闭按钮，留在错误路径上就下不来。
    """
    window = _new_float()
    if window is None:
        return
    try:
        window.show_notice(title, detail, on_close=window.hide, auto_hide_ms=auto_hide_ms)
    except Exception:  # noqa: BLE001 - 提示失败不影响主流程
        pass


def _selector_text(doc: dict[str, Any]) -> str:
    """描述符 → 一行给人看的定位（网页给 CSS，桌面给控件名 / 图像尺寸）。"""
    selector = doc.get("selector") or {}
    if doc.get("kind") == "desktop":
        locator = selector.get("locator") or {}
        # 图像定位没有控件树可读，`path` 恒空——不特判就会在确认框里显示成
        # 「桌面控件」，用户完全看不出自己截了多大一块（M84 实测反馈：
        # 「没有更细的粒度」）。直接报模板尺寸与屏幕原点。
        if str(locator.get("driver") or "") == "image":
            size = locator.get("templateSize") or []
            rect = locator.get("sourceRect") or []
            if len(size) == 2:
                text = f"图像 {size[0]}×{size[1]}"
                if len(rect) == 4:
                    text += f" @ ({rect[0]}, {rect[1]})"
                return text
            return "图像"
        steps = locator.get("path") or []
        last = steps[-1] if steps else {}
        label = last.get("name") or last.get("automationId") or last.get("controlType")
        return str(label or "桌面控件")
    return str(selector.get("css") or "")


def _suggest_name(path: str) -> str:
    """新资产的默认名：元素1、元素2…（撞名就换下一个）。名字允许中文。"""
    present = _present_elements(path)
    for index in range(1, 1000):
        candidate = f"元素{index}"
        if candidate not in present:
            return candidate
    return "元素"


_capture_seq = 0
_capture_seq_lock = threading.Lock()


def _next_capture_id() -> str:
    """捕获会话 id。**不再拿元素名当键**：名字要等抓完、用户在编辑框里确认。"""
    global _capture_seq
    with _capture_seq_lock:
        _capture_seq += 1
        return f"c{_capture_seq}"


def _group_match_count(css: str) -> tuple[int, str | None]:
    """组 selector 的实测命中数（同一条活体校验通道，不另开浏览器通道）。

    ``error`` 与「命中 0 个」分开回传：校验通道坏不能伪装成「只命中 0 个」——
    那是两种完全不同的失败，文案和后续处置都不一样。
    """
    from rpa_core.capture.verification import verify_element

    try:
        result = verify_element(
            {"kind": "browser", "selector": {"css": css}}, mode="flash"
        )
    except Exception as exc:  # noqa: BLE001 - 通道异常也要变成明确错误码
        return 0, f"校验通道出错：{exc}"
    if result.error:
        return 0, f"这个组没法实测命中：{result.error}"
    if result.count < 2:
        raw = result.raw if isinstance(result.raw, dict) else {}
        _capture_trace(
            "group", "verify_reply", css=css, count=result.count,
            url=str(raw.get("url") or ""), silent=bool(raw.get("silent")),
            extBuild=str(raw.get("extBuild") or ""),
        )
    return result.count, None


def _group_sample_for(captured: dict[str, Any]) -> dict[str, Any]:
    """首样本描述符 → 扩展成组所需的最小定位信息（css + 全路径片段串）。

    ``fullPath`` 由 ``selector.path`` 各级 ``fragment`` 以 `` > `` 连接，用于页面被
    刷新/补注入（content 实例缓存丢失）时找回首样本；同页正常路径直接用实例里
    缓存的元素引用，不依赖重查。
    """
    selector = captured.get("selector") or {}
    path = selector.get("path") or []
    fragments = [
        str(entry.get("fragment") or entry.get("tag") or "")
        for entry in path
        if isinstance(entry, dict)
    ]
    return {
        "css": str(selector.get("css") or ""),
        "fullPath": " > ".join(fragment for fragment in fragments if fragment),
    }


def _group_failure_error(reason: str) -> dict[str, Any]:
    """扩展侧明确回「成组未成」时的结构化错误（不拿静态前缀兜底充数）。

    旧行为：扩展返回 ``groupFailure`` 时能力层仍退回路径静态前缀合并，往往产出一个
    「结构对了但只命中 1 个」的 css，用户只看到「这个组只命中 1 个」——把真实原因
    （两个元素根本不像 / 一个是另一个的父级…）全盖掉了。这里按扩展原因直说。
    """
    code = "GROUP_NOT_SIMILAR"
    text = "这两个元素没成组，换两个同类元素再试"
    if reason == "first-sample-not-found":
        code = "GROUP_SOURCE_GONE"
        text = "第一个元素找不到了（页面可能变了），重新抓一次"
    elif reason == "same-element":
        text = "第一个和第二个是同一个元素，换一个同类元素再点一次"
    elif reason == "nested-sample":
        text = "这两个元素是父子关系（一个包含另一个），换两个同类元素再试"
    elif reason == "no-common-ancestor":
        text = "这两个元素没有共同祖先（或一个是另一个的父级），换两个同类元素再试"
    elif reason == "single-sample":
        text = "这两个元素层级有问题（一个是另一个的子元素），换两个同类元素再试"
    elif reason == "not-similar":
        text = "这两个元素不像同一类（标签或结构差太多），换两个同类元素再试"
    return {"error": text, "code": code}


def _compose_group_capture(
    entry: dict[str, Any], descriptor: dict[str, Any]
) -> dict[str, Any]:
    """二样本 → 一条组描述符；失败返回带 ``error`` 的结果（controller 走 failed）。

    ★ 影刀口径（ADR 0026 + ADR 0027 §B）：组资产只留**一条组 selector** 与
    **一条合并后的代表路径** ``selector.path``（供编辑器画层级/属性），不存两份
    样本的原始 path。扩展侧带回来的 path 原样接收；降级静态前缀合并则用
    ``group_path_from_paths`` 合成同口径代表路径。
    """
    source_id = entry.get("groupFrom")
    source = _CAPTURES.get(_capture_key(entry["path"], source_id)) if source_id else None
    if source is None or not source.get("captured"):
        return {"error": "第一个元素已经结束，重新抓一次", "code": "GROUP_SOURCE_GONE"}
    first = source["captured"]
    if first.get("kind") != "browser" or descriptor.get("kind") != "browser":
        return {
            "error": "相似元素只支持网页，请在页面里捕获两个元素",
            "code": "GROUP_NOT_BROWSER",
        }
    if descriptor.get("elementKind") == "group":
        # 扩展侧真实查询驱动成组（影刀 V2）：content.js 已校验样本、找公共祖先、
        # 贪心收缩并删冗余节点，这里只做能力层复核（非空 + 实测命中两个样本）与落盘。
        # 影刀校验/保存不查数量下限（命中 1 个也放行），但「两个样本成组」实测只命中
        # 1 个说明校验页签不对或页面已变，捕获复核仍拦截并给诊断指向。
        css = str((descriptor.get("selector") or {}).get("css") or "").strip()
        if not css:
            return {"error": "成组结果没有 css，没法保存", "code": "GROUP_NO_PATH"}
        count, verify_error = _group_match_count(css)
        if verify_error:
            return {"error": verify_error, "code": "GROUP_VERIFY_FAILED"}
        if count < 2:
            _capture_trace(
                "group", "verify_too_small", css=css, count=count,
                source="extension",
            )
            return {
                "error": (
                    f"成组结果只命中 {count} 个（两个样本没全命中），"
                    "可能校验页签不对或页面已变化，请重新捕获"
                ),
                "code": "GROUP_TOO_SMALL",
            }
        raw_diag = (descriptor.get("metadata") or {}).get("group")
        diagnostics: dict[str, Any] = dict(raw_diag) if isinstance(raw_diag, dict) else {}
        diagnostics.setdefault("algorithm", "yingdao-v2")
        diagnostics["matchedCount"] = count
        raw_path = (descriptor.get("selector") or {}).get("path")
        group_path = raw_path if isinstance(raw_path, list) and raw_path else None
        return _group_document(
            css, count, diagnostics=diagnostics, path=group_path
        )
    # 扩展明确说「没成组」（带 groupFailure）时按原因直说，不再退回静态前缀合并：
    # 静态合并产出的 css 常只命中 1 个，会把真实原因盖成一句「只命中 1 个」。
    failure = str(descriptor.get("groupFailure") or "").strip()
    if failure:
        _capture_trace(
            "group", "extension_failed", reason=failure,
            first_css=str((first.get("selector") or {}).get("css") or ""),
        )
        return _group_failure_error(failure)
    # 扩展没带回组结果时退回路径级静态前缀合并（降级路径，不是主算法）。
    path_a = (first.get("selector") or {}).get("path") or []
    path_b = (descriptor.get("selector") or {}).get("path") or []
    if not path_a or not path_b:
        return {"error": "抓到的元素没有完整路径，没法成组", "code": "GROUP_NO_PATH"}
    css = _group_css_from_paths(path_a, path_b)
    if not css:
        return {"error": "这两个不是同一类元素，没成组", "code": "GROUP_NOT_SIMILAR"}
    count, verify_error = _group_match_count(css)
    if verify_error:
        return {"error": verify_error, "code": "GROUP_VERIFY_FAILED"}
    if count < 2:
        return {
            "error": (
                f"合并结果只命中 {count} 个（两个样本没全命中），"
                "可能页面已变化或校验页签不对，请重新捕获"
            ),
            "code": "GROUP_TOO_SMALL",
        }
    return _group_document(
        css,
        count,
        diagnostics={"algorithm": "static-prefix", "matchedCount": count},
        path=_group_path_from_paths(path_a, path_b),
    )


def _recheck_group_selector(
    captured: dict[str, Any], old_css: str | None
) -> str | None:
    """组 css 被手改过才重测；返回**提醒文案**（None=无需提醒），不拦保存。

    页面可能已经关闭/跳走（用户改完选择器后离开了页面）：校验通道拿不到命中数、
    或当前页上命中 0 个，都只能当提醒——提示用户检查选择器/页面，但保存必须放行，
    否则离开页面后编辑框会卡死、改好的选择器也存不下来。
    实测命中 ≥1 时回写 verifyCount；0/通道错不回写（保留捕获时的计数）。
    """
    if captured.get("elementKind") != "group":
        return None
    new_css = (captured.get("selector") or {}).get("css")
    if new_css == old_css:
        return None
    count, error = _group_match_count(new_css or "")
    if error:
        return error
    # 影刀口径（ValidateResult.IsSuccess = elementCount > 0）：命中 1 个也放行；
    # 0 个只提醒、不拦保存（页面变了/选择器写坏/已离开页面都可能）。
    if count < 1:
        return "改完没命中任何元素，检查一下选择器或页面是否已变化"
    captured["verifyCount"] = count
    return None


def _hold_captured(entry: dict[str, Any], descriptor: dict[str, Any]) -> dict[str, Any]:
    """捕获成功**只暂存不落盘**：写哪个名字、要不要留，等用户在编辑框里确认。

    ``on_captured`` 的返回值会被 ``CaptureController`` 当作结果（带 ``kind`` 才算 ready），
    所以这里把归一化后的描述符原样返回。
    """
    if entry.get("groupFrom"):
        doc = _compose_group_capture(entry, descriptor)
        if doc.get("error"):
            return doc  # controller.poll 走 failed，错误在浮窗里说，不写暂存、不入库
    else:
        doc = ElementDescriptor(
            kind=descriptor["kind"],
            selector=descriptor["selector"],
            verify_count=descriptor.get("verifyCount", 0),
            metadata=descriptor.get("metadata", {}),
        ).document()
    entry["captured"] = doc
    # ★ 缩略图在**这一刻**截（M102 S1），不是入库那一刻：桌面腿的确认框马上就要
    #   盖在目标窗口上，等到 commit 再截，截到的就是自己的对话框。浏览器腿更直接
    #   ——捕获时挂上的 ``captureShot`` 就是那一刻的整窗快照，复用它连截屏都省了。
    #   存盘仍归 ``_do_commit``：用户点取消不该在盘上留一张孤儿 png。
    # ★ 传**原始捕获结果**而不是上面归一化出来的 ``doc``：``viewport`` 在描述符顶层，
    #   经 ``ElementDescriptor`` 会被 `extra="ignore"` 丢掉，网页元素的缩略图因此恒为
    #   None（M102 S2b 现场：桌面有图、网页没图）。几何归原始产出，落盘才归 doc。
    entry["shot"] = _capture_element_shot(descriptor)
    carry = entry.get("carry") if isinstance(entry.get("carry"), dict) else {}
    entry["preview"] = {
        # 重捕/转相似交回的编辑名优先（影刀 EditedSelector 同口径）；详情重捕若名字
        # 被清空，退回原资产名，不能变成无名或另起新资产。
        "name": (
            carry.get("name")
            or entry.get("name")
            or entry.get("replace")
            or entry.get("suggestName")
        ),
        "kind": doc["kind"],
        "selector": _selector_text(doc),
        "matches": doc.get("verifyCount"),
        "elementKind": doc.get("elementKind"),
        "groupFrom": entry.get("groupFrom"),
        "nodeId": entry.get("nodeId"),
        "ref": entry.get("name"),
        "overwrite": bool(entry.get("overwrite")),
    }
    return doc


def _capture_element_shot(descriptor: dict[str, Any]) -> dict[str, Any] | None:
    """捕获那一刻的元素缩略图（PNG + 尺寸）；拿不到就 None，绝不影响捕获结果。

    入参是**原始捕获结果**（含顶层 ``viewport`` 与 ``captureShot``），不是落盘的
    ``ElementDescriptor`` 文档——文档会丢掉顶层 ``viewport``，网页腿就再也算不出位置。
    """
    try:
        shot = descriptor.get("captureShot") if isinstance(descriptor, dict) else None
        return element_shot_from_descriptor(
            descriptor, shot=shot if isinstance(shot, dict) else None
        )
    except Exception:  # noqa: BLE001 - 缩略图是增强，不能把成功的捕获拖成失败
        return None


def _pick_plan(path: str, name: str | None, override: str | None = None) -> dict[str, Any]:
    """探测 + 决策的**唯一权威**：spawn 之前把「能不能开始、用哪条腿」一次算清。

    只有 ``rpa.startCapture`` 走这里。探测与 spawn 分两处判断就会出现
    「界面说就绪、后端说离线」的假绿灯。
    """
    item = next((m for m in _scan_missing(path) if m.get("name") == name), None)
    capabilities = capability_snapshot()
    decision = resolve_target((item or {}).get("command"), capabilities, override)
    blocked = not capabilities["runtime"] or (
        decision["target"] == "browser" and not capabilities["extensionOnline"]
    )
    return {
        "item": item,
        "capabilities": capabilities,
        "decision": decision,
        "blocked": blocked,
        "fix": capabilities["fix"],
    }


class _RawWebviewHost:
    """pywebview 主窗原生操作。``restore()`` 会把它设成 Normal —— 最小化前
    若是最大化，还原后就缩了（M104）。状态修复在外层 MaximizedAwareHost。"""

    @staticmethod
    def _window():
        try:
            import webview  # ppx 运行时已加载；门禁环境没有就跳过
        except Exception:  # noqa: BLE001
            return None
        windows = getattr(webview, "windows", None) or []
        return windows[0] if windows else None

    def minimize(self) -> None:
        window = self._window()
        if window is not None:
            window.minimize()

    def restore(self) -> None:
        window = self._window()
        if window is not None:
            window.restore()

    def maximize(self) -> None:
        window = self._window()
        if window is not None:
            window.maximize()


def _webview_hwnd() -> int:
    """ppx 主窗句柄；拿不到就 0（非 Windows / webview 未加载 / 标题查不到）。"""
    try:
        import win32gui

        window = _RawWebviewHost._window()
        if window is None:
            return 0
        title = window.title
        return int(win32gui.FindWindow(None, title)) if title else 0
    except Exception:  # noqa: BLE001 - 探针失败按拿不到处理
        return 0


def _webview_is_maximized() -> bool:
    """探测 ppx 主窗此刻是否最大化；拿不到就 False，不阻塞捕获。"""
    try:
        import win32gui

        hwnd = _webview_hwnd()
        return bool(hwnd and win32gui.IsZoomed(hwnd))
    except Exception:  # noqa: BLE001 - 探针失败退回普通还原
        return False


@api_method("rpa.restoreWindow")
def restore_window() -> dict[str, Any]:
    """兜底还原主窗：**只在主窗真被最小化时**才调 pywebview restore。

    ★ pywebview(WinForms) 的 ``restore()`` 会把 ``WindowState`` 设为 Normal：
    详情编辑根本没有最小化过主窗，关闭详情时若照旧调它，原本最大化的编辑器
    就被缩成普通窗（2026-12-15 现场）。先判 ``IsIconic``，没最小化就 no-op，
    最大化状态原样保留。
    """
    try:
        import win32gui
    except Exception:  # noqa: BLE001 - 非 Windows / 无 win32gui：保持原样
        return {"ok": True, "restored": False}
    hwnd = _webview_hwnd()
    if not hwnd or not win32gui.IsIconic(hwnd):
        return {"ok": True, "restored": False}
    _RawWebviewHost().restore()
    return {"ok": True, "restored": True}


class _WebviewHost(MaximizedAwareHost):
    """PPX 宿主适配：包一层状态感知，最小化前最大化 ⇒ 还原时重新最大化。"""

    def __init__(self) -> None:
        super().__init__(_RawWebviewHost(), _webview_is_maximized)


@api_method("rpa.startCapture")
def start_capture(
    path: str,
    name: str | None = None,
    override: str | None = None,
    image: bool = False,
    group_from: str | None = None,
    carry: dict[str, Any] | None = None,
    replace: str | None = None,
) -> dict[str, Any]:
    """点一下就抓：**不预填名字、不选网页/桌面、不写选择器**。

    界面只负责说「抓一个元素」，怎么抓由后端 ``_pick_plan`` 决定，抓到什么由
    ``CaptureController``（桌面 hover + 浏览器扩展双通道，先回传者胜）产出：

    - 桌面腿 ``hybrid=True``：鼠标移到浏览器内容区时**让位给扩展页内捕获**；
    - 扩展腿**永远 arm**：只要插件已连接，网页内 Ctrl+Click 即捕获页面元素；
    - 没装扩展时自动退化为纯桌面 hover（扩展腿 start 即离线，永不触发）。

    **整条链路没有「超时」概念**：捕获窗一直开着，直到用户点选（→ ready）或取消。
    抓到之后**不落盘**：名字与是否入库要等用户在编辑框里确认（``rpa.commitElement``）。
    环境检查要一次子进程往返，所以提示浮窗在检查**之前**就亮出来——界面里不显示任何提示。

    返回 ``captureId``；前端用 ``rpa.capturePoll`` 轮询。被挡住时不 spawn，浮窗里给修法。
    """
    started = time.perf_counter()
    # 组模式：首样本必须还在会话里且是网页元素；抓第二个时只走网页腿
    # （桌面腿若先回传，_compose_group_capture 也会 fail-closed 拒绝）。
    group_sample: dict[str, Any] | None = None
    if group_from:
        source = _CAPTURES.get(_capture_key(path, group_from))
        if source is None or not source.get("captured"):
            return _element_error("GROUP_SOURCE_GONE", "第一个元素已经结束，重新抓一次")
        if source["captured"].get("kind") != "browser":
            return _element_error(
                "GROUP_NOT_BROWSER", "相似元素只支持网页，请先捕获一个网页元素"
            )
        override = "browser"
        # 首样本定位信息随 arm 下发给扩展：同页实例优先用缓存引用，页面刷新/
        # 补注入后按 fullPath 找回（真实查询成组必须有首样本 DOM 引用身份）。
        group_sample = _group_sample_for(source["captured"])
    capture_id = _next_capture_id()
    window = _new_float()
    if window is not None:
        window.show_notice("正在准备…", "检查运行环境和浏览器")
    plan = _pick_plan(path, name, override)
    decision = plan["decision"]
    if plan["blocked"]:
        fix = plan["fix"] or "现在还不能开始"
        _show_blocked(window, "还不能开始", fix)
        return {
            "ok": False,
            "state": "blocked",
            "captureId": capture_id,
            "code": "CAPABILITY_OFFLINE",
            "capabilities": plan["capabilities"],
            "fix": fix,
            "ms": round((time.perf_counter() - started) * 1000, 1),
        }
    # 详情编辑框点「重新捕获」：记下被替换的原资产名，提交时允许同名覆盖（改名则
    # 把旧文件挪走并联动 elementRefs），而不是当成一条新建撞名。
    replace_name = (replace or "").strip() or None
    entry: dict[str, Any] = {
        "id": capture_id,
        "path": path,
        "name": (name or "").strip() or None,
        # 只有「按已有名字重抓」才允许覆盖同名资产；新抓的撞名一律要求改名。
        "overwrite": bool((name or "").strip()) or bool(replace_name),
        "replace": replace_name,
        "nodeId": (plan["item"] or {}).get("nodeId"),
        "decision": decision,
        "controller": None,
        "captured": None,
        "preview": None,
        "notified": False,
        "startedAt": time.time(),
        "groupFrom": group_from,
        # 上一编辑框交回的编辑快照（重新捕获 / 捕获相似元素）：预填名字走它，
        # 对应影刀 SpyContext.EditedSelector「编辑后重捕不丢编辑状态」。
        "carry": dict(carry) if isinstance(carry, dict) else None,
    }
    entry["suggestName"] = entry["name"] or replace_name or _suggest_name(path)
    key = _capture_key(path, capture_id)
    _CAPTURES[key] = entry
    try:
        controller = CaptureController(
            session_factory=lambda: build_hybrid_session(
                image=bool(image), group_sample=group_sample
            ),
            on_captured=lambda captured: _hold_captured(entry, captured),
            host=_WebviewHost(),
            # 与「正在准备…」共用同一个浮窗：就绪时**原地**变成捕获窗，不闪窗。
            float_factory=lambda: window if window is not None else CaptureFloat(),
            # 编辑框收进 capture_kit（win32）：抓完控制器直接弹桌面确认框，
            # 「捕获 → 确认入库」不再依赖宿主页面活着；非 Windows 缺省走旧的
            # ready 语义，前端弹自己的页面框兜底。
            edit_dialog_factory=_new_edit_dialog,
            edit_model=lambda doc: _capture_edit_model(entry),
            on_commit=lambda name, selector, edit_state=None: _commit_from_dialog(
                entry, name, selector, edit_state),
        )
        launched = controller.start()
    except Exception as exc:  # noqa: BLE001 - 起捕获失败必须如实回前端，别闷成等待态
        _CAPTURES.pop(key, None)
        _show_blocked(window, "起不了捕获", f"这次没开始：{exc}")
        return {
            "ok": False,
            "code": "CAPTURE_START_FAILED",
            "captureId": capture_id,
            "error": f"起不了捕获：{exc}",
        }
    if not launched.get("ok"):
        # 双通道都没了（非 Windows + 插件离线）：明确挡下，别让用户空等。
        _CAPTURES.pop(key, None)
        reason = plan["fix"] or "桌面捕获只在 Windows 上可用，浏览器插件也没连上"
        _show_blocked(window, "起不了捕获", reason)
        return {
            "ok": False,
            "state": "blocked",
            "captureId": capture_id,
            "code": launched.get("code") or "NO_CAPTURE_CHANNEL",
            "capabilities": plan["capabilities"],
            "fix": reason,
            "ms": round((time.perf_counter() - started) * 1000, 1),
        }
    entry["controller"] = controller
    return {
        "ok": True,
        "state": "waiting",
        "captureId": capture_id,
        "name": entry["name"],
        "suggestedName": entry["suggestName"],
        "nodeId": entry["nodeId"],
        "offline": bool(launched.get("offline", False)),
        "ms": round((time.perf_counter() - started) * 1000, 1),
    }


def _show_blocked(window: Any, title: str, detail: str) -> None:
    """被挡住时把原因写在浮窗里（界面里不显示任何提示）。"""
    if window is not None:
        try:
            window.show_notice(title, detail, on_close=window.hide)
            return
        except Exception:  # noqa: BLE001 - 浮窗失败就退回新开一个
            pass
    _notify(title, detail, auto_hide_ms=0)


@api_method("rpa.capturePoll")
def capture_poll(path: str, capture_id: str) -> dict[str, Any]:
    """轮询状态机：pending / ready / cancelled / offline / failed。

    **没有 deadline、没有 timeout**：状态只看后台 pick 线程产出，不靠时间判断。
    ``ready`` 只回一个 ``preview``（名字待确认），**盘上还没有文件**——入库是
    ``rpa.commitElement`` 的事。失败/离线时顺手把原因写到桌面浮窗（界面里不显示）。
    """
    key = _capture_key(path, capture_id)
    entry = _CAPTURES.get(key)
    if entry is None:
        return {
            "ok": False,
            "code": "UNKNOWN_CAPTURE",
            "error": f"没有这次捕获：{capture_id}",
        }
    controller = entry.get("controller")
    if controller is None:
        return {"ok": False, "code": "CAPTURE_NOT_ARMED", "error": "这次捕获没有起来"}
    state = controller.poll()
    payload: dict[str, Any] = {
        "ok": True,
        "captureId": capture_id,
        "path": path,
        "state": state["state"],
    }
    if state["state"] == "ready":
        payload["preview"] = entry.get("preview")
    elif state["state"] == "similar":
        # 用户点了「捕获相似元素」：首样本仍在会话里，前端据此起 group_from 二次捕获。
        payload["groupFrom"] = capture_id
        if state.get("edited"):
            payload["edited"] = state["edited"]
    elif state["state"] == "recapture":
        # 用户点了「重新捕获(F4)」：前端带编辑快照调 recaptureElement 起新捕获。
        if state.get("edited"):
            payload["edited"] = state["edited"]
    elif state["state"] == "committed":
        # win32 确认框已完成入库：带上最终名字，会话读后即焚（同 cancel 语义）。
        payload["name"] = state.get("name")
        if state.get("continue"):
            payload["continue"] = True
        # 保存后的非阻断提醒（组选择器改完命中 0 / 页面已离开）：
        # 详情编辑走 _EditSession 的 state，确认框走 entry["commitWarning"]。
        warning = state.get("warning") or entry.get("commitWarning")
        if warning:
            payload["warning"] = warning
        _CAPTURES.pop(key, None)
    elif state["state"] == "discarded":
        _CAPTURES.pop(key, None)
    elif state["state"] in ("offline", "failed"):
        reason = state.get("reason") or "没收到点选，点一下按钮再试一次"
        payload["reason"] = reason
        # 相似成组失败：回首样本编辑框，原因写框内结果条（与 F7 校验同位置）。
        # 首样本会话在转组时保住了（_handoff_similar），这里重新弹出即可就地重试/
        # 改选择器；只有框不可用（非 Windows 或会话已丢）才退回桌面浮窗兜底。
        recovered = False
        if state["state"] == "failed" and entry.get("groupFrom"):
            source_id = entry["groupFrom"]
            source = _CAPTURES.get(_capture_key(path, source_id))
            if source is None or source.get("captured") is None:
                source = None  # 首样本会话已丢：无处回显，下面走浮窗兜底
            else:
                source_controller = source.get("controller")
                reopen = getattr(source_controller, "reopen_edit_dialog", None)
                if callable(reopen):
                    recovered = bool(reopen(source["captured"], note=reason))
                    if recovered:
                        entry["notified"] = True
                        payload["groupReopened"] = True
                if not recovered:
                    # 原生框不可用（非 Windows）：把首样本 preview + 原因交前端，
                    # 由页面编辑框重开并在框内提示条显示，浮窗仍不抢这条提示。
                    payload["groupReopen"] = {
                        "captureId": source_id,
                        "preview": source.get("preview") or {"name": entry.get("name")},
                        "reason": reason,
                    }
                    entry["notified"] = True
        if not recovered and not payload.get("groupReopen") and not entry.get("notified"):
            entry["notified"] = True
            _notify("这次没成", reason)
    else:
        payload["offline"] = bool(state.get("offline", False))
        payload["armed"] = bool(state.get("armed", False))
    return payload


@api_method("rpa.cancelCapture")
def cancel_capture(path: str, capture_id: str) -> dict[str, Any]:
    """取消一次捕获：浮窗与等待态一起收掉（编辑框取消也走这里）。"""
    key = _capture_key(path, capture_id)
    entry = _CAPTURES.get(key)
    if entry is None:
        return {"ok": False, "code": "UNKNOWN_CAPTURE", "error": f"没有这次捕获：{capture_id}"}
    controller = entry.get("controller")
    if controller is not None:
        try:
            controller.cancel()
        except Exception:  # noqa: BLE001 - 取消失败也要退出等待态
            pass
    _CAPTURES.pop(key, None)
    return {"ok": True, "state": "cancelled", "captureId": capture_id, "path": path}


def _valid_element_name(name: str | None) -> bool:
    """资产名判定：权威在内核 element_editing.validate_name（允许中文、挡路径穿越）。"""
    return is_valid_name(name)


def _element_error(code: str, message: str) -> dict[str, Any]:
    return {"ok": False, "code": code, "error": message}


def _write_element_doc(path: Path, doc: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes((json.dumps(doc, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))


def _rewrite_refs(path: str, old: str, new: str) -> list[str]:
    """把流程里引用 ``old`` 的 elementRefs 一起改成 ``new``（改名/入库即绑定）。

    名字是元素与节点之间**唯一**的接线（ref-only，ADR-002）。只在文件侧改名会留下
    「元素在盘上、流程还指着旧名」的悬空引用，用户看到的就是「明明抓过了还说没抓」。
    """
    target = _flow_path(path)
    if not target.is_file():
        return []
    document, _ = _read_document(target)
    hits: list[str] = []

    def walk(node: Any) -> None:
        if not isinstance(node, dict):
            return
        refs = node.get("elementRefs")
        if isinstance(refs, dict):
            for param, value in list(refs.items()):
                if value == old:
                    refs[param] = new
                    if node.get("id"):
                        hits.append(str(node["id"]))
        for key in _NESTED:
            for child in node.get(key) or []:
                walk(child)

    walk(document.get("root"))
    if not hits:
        return []
    target.write_bytes(_encode_document(document))
    return sorted(set(hits))


def _do_commit(entry: dict[str, Any], name: str) -> dict[str, Any]:
    """入库的**唯一权威**：web 弹窗（``rpa.commitElement``）与 win32 确认框
    （``_commit_from_dialog``）共用。**不碰会话表**——pop 归各自的调用方：
    RPC 路径提交即 pop；win32 路径由 ``capture_poll`` 读到 committed 才 pop。
    """
    name = (name or "").strip()
    if not _valid_element_name(name):
        return _element_error("BAD_NAME", "名字不能为空，也不能含 / \\ : * ? \" < > | . 这些字符")
    path = entry["path"]
    ed = _elements_dir(path)
    target = ed / f"{name}.json"
    replace = str(entry.get("replace") or "")
    overwrite = (
        (bool(entry.get("overwrite")) and name == (entry.get("name") or ""))
        or (bool(replace) and name == replace)
    )
    if target.exists() and not overwrite:
        return _element_error("NAME_TAKEN", f"已经有一个叫「{name}」的元素了，换个名字")
    # 详情重捕替换已有资产：沿用旧资产的分组归属（重捕改的是定位，不是元素库位置）。
    old_doc: dict[str, Any] = {}
    old_path = ed / f"{replace}.json" if replace else None
    if old_path is not None and old_path.is_file():
        try:
            loaded = json.loads(old_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                old_doc = loaded
        except (OSError, ValueError):
            old_doc = {}
    doc = dict(entry["captured"] or {})
    doc["name"] = name
    if old_doc.get("group") and not doc.get("group"):
        doc["group"] = old_doc["group"]
    _fill_library_fields(doc)
    # 缩略图在捕获那一刻已经拍好（``entry["shot"]``），到入库才落盘：用户点取消
    # 不该在盘上留孤儿 png。编辑/改名这条路没有新图 ⇒ 保留资产里原有的那张。
    shot_path = store_element_shot(entry.get("shot"), ed)
    if shot_path is not None:
        doc["screenshot"] = shot_path
    _write_element_doc(target, doc)
    renamed: list[str] = []
    # 名字变了：流程引用跟着改名。详情重捕还可能带着原资产名（replace）改名替换。
    sources = [entry.get("name") or "", replace]
    for old in dict.fromkeys(item for item in sources if item and item != name):
        try:
            renamed.extend(_rewrite_refs(path, old, name))
        except OSError:
            pass
    if old_path is not None and replace != name and old_path.is_file():
        # 改名替换：新文件已写好、引用已联动，旧资产文件才能删，避免悬空。
        try:
            old_path.unlink()
        except OSError:
            pass
    return {
        "ok": True,
        "name": name,
        "file": str(target),
        "boundNodeId": entry.get("nodeId"),
        "renamedRefs": sorted(set(renamed)),
    }


@api_method("rpa.commitElement")
def commit_element(
    path: str, capture_id: str, name: str, selector: str | None = None,
    edit_state: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """用户确认后入库：捕获描述符 + 用户改好的名字/定位 → ``elements/<name>.json``。

    这是捕获链路上**唯一**写元素文件的地方（捕获本身只暂存）。名字被改过时，
    流程里同名的 elementRefs 一起改名——否则资产与引用就对不上，等于白抓。
    ``selector`` 不传时保持旧行为（win32 框自报已改好的描述符）；传了就先过内核校验，
    非法时**不 pop 会话**，让用户留在编辑框里改。
    """
    started = time.perf_counter()
    key = _capture_key(path, capture_id)
    entry = _CAPTURES.get(key)
    if entry is None or not entry.get("captured"):
        return _element_error("NO_CAPTURE", "这次捕获已经结束了，重新抓一次")
    captured = entry["captured"]
    warning: str | None = None
    if selector is not None:
        error = _selector_edit_error(captured, selector)
        if error:
            return _element_error("BAD_SELECTOR", error)
        old_css = (captured.get("selector") or {}).get("css")
        _apply_selector_edit(captured, selector, edit_state)
        # 重测只产出提醒（命中 0/页面已离开），不拦保存；随成功结果交给前端提示。
        warning = _recheck_group_selector(captured, old_css)
    res = _do_commit(entry, name)
    if not res["ok"]:
        return res
    if warning:
        res["warning"] = warning
    _CAPTURES.pop(key, None)
    res["ms"] = round((time.perf_counter() - started) * 1000, 1)
    return res


@api_method("rpa.discardCapture")
def discard_capture(path: str, capture_id: str) -> dict[str, Any]:
    """用户在编辑框里点了取消：把暂存的描述符丢掉，盘上什么都不留。"""
    key = _capture_key(path, capture_id)
    entry = _CAPTURES.pop(key, None)
    if entry is None:
        return {"ok": True, "discarded": False, "captureId": capture_id}
    return {"ok": True, "discarded": True, "captureId": capture_id}


@api_method("rpa.elementEditModel")
def element_edit_model(path: str, capture_id: str) -> dict[str, Any]:
    """捕获后编辑框的内容：会话里的描述符 + 预览信息 → 内核编辑模型。

    ``capturePoll`` 的 preview 只有定位字符串（够列表展示用），层级树要这里的
    完整描述符才能构造。语义在 ``element_editing.build_edit_model``，与 win32 框同源。
    """
    key = _capture_key(path, capture_id)
    entry = _CAPTURES.get(key)
    if entry is None or not entry.get("captured"):
        return _element_error("NO_CAPTURE", "这次捕获已经结束了，重新抓一次")
    return {"ok": True, **_capture_edit_model(entry)}


@api_method("rpa.elementCompose")
def element_compose(
    levels: list[dict[str, Any]] | None = None,
    nodes: list[dict[str, Any]] | None = None,
    path: str | None = None,
    capture_id: str | None = None,
) -> dict[str, Any]:
    """层级勾选 → 定位文本；重组唯一权威在内核，前端不拼字符串。

    网页传 ``levels`` → css（``selector_tree.compose``）；桌面传 ``nodes`` →
    完整 selector 的 JSON（``desktop_editing.compose_selector``）。桌面要带
    ``capture_id`` 才能保住原 selector 的 ``candidates`` 等未编辑字段。
    """
    if nodes is not None:
        entry = (
            _CAPTURES.get(_capture_key(path, capture_id))
            if path and capture_id else None
        )
        descriptor = (entry or {}).get("captured") or {"kind": "desktop", "selector": {}}
        try:
            selector = _kernel_compose_selector(descriptor, nodes)
            return {"ok": True, "selector": json.dumps(selector, ensure_ascii=False)}
        except (KeyError, TypeError, ValueError) as exc:
            return _element_error("BAD_NODES", f"桌面层级数据不对：{exc}")
    if not isinstance(levels, list):
        return _element_error("BAD_LEVELS", "层级数据不对")
    try:
        return {"ok": True, "selector": _kernel_compose(levels)}
    except (KeyError, TypeError, ValueError) as exc:
        return _element_error("BAD_LEVELS", f"层级数据不对：{exc}")


@api_method("rpa.elementCandidates")
def element_candidates(path: str, param_key: str | None = None) -> dict[str, Any]:
    """参数面板「从元素库选」的候选。

    ``capableKeys`` 来自内核 ``element_refs``（与运行期解析同一份集合），前端据此
    决定哪些参数给选择入口。指定 ``param_key`` 时只列该键接受的那类元素——
    否则会出现「面板能选、运行期换不进去」的静默失配。
    """
    wanted = element_kind_for_param_key(param_key) if param_key else None
    items = list_elements(path).get("elements", [])
    if wanted:
        items = [e for e in items if e.get("kind") == wanted]
    return {
        "ok": True,
        "capableKeys": sorted(element_capable_keys()),
        "paramKey": param_key,
        "kind": wanted,
        "elements": items,
    }


def _edit_descriptor(
    path: str, capture_id: str | None, name: str
) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    """编辑框当前编辑对象：``(entry, descriptor)``，两处都找不到就给 ``(None, None)``。

    捕获会话里优先（还没落盘），否则读盘上的同名资产。校验与「能不能存」共用这一条
    查找口径——两份实现迟早会分叉（一个认会话、一个只认盘）。
    """
    entry = _CAPTURES.get(_capture_key(path, capture_id)) if capture_id else None
    descriptor = (entry or {}).get("captured")
    if descriptor is None:
        source = _elements_dir(path) / f"{name}.json"
        if source.is_file():
            try:
                descriptor = json.loads(source.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                descriptor = None
    return entry, descriptor


@api_method("rpa.elementValidate")
def element_validate(
    path: str, name: str, selector: str, capture_id: str | None = None
) -> dict[str, Any]:
    """编辑框内的静态校验：名字、定位、重名。只查不改，不碰会话与盘。"""
    error = validate_name(name)
    if error:
        return _element_error("BAD_NAME", error)
    entry, descriptor = _edit_descriptor(path, capture_id, name)
    if descriptor is not None:
        error = validate_selector(descriptor, selector)
        if error:
            return _element_error("BAD_SELECTOR", error)
    replace = str((entry or {}).get("replace") or "")
    overwrite = (
        bool((entry or {}).get("overwrite")) and name == ((entry or {}).get("name") or "")
    ) or (bool(replace) and name == replace)
    if (not overwrite) and (_elements_dir(path) / f"{name}.json").exists():
        return _element_error("NAME_TAKEN", f"已经有一个叫「{name}」的元素了，换个名字")
    return {"ok": True, "valid": True}


# ---- 元素编辑框的全局校验热键（F10）--------------------------------------
# 与捕获 F9 同一套机制：GetAsyncKeyState 轮询，焦点在目标网页上也收得到。
# 只观察按键，不拦、不改输入流；前端弹窗打开时 start、期间 await、关闭时 stop。
#
# 为什么是「长轮询」而不是 setInterval：PPX 窗口被浏览器盖住时，Chromium 会把
# 后台页面的定时器降频（严重时一分钟一次），按 F10 就表现为「完全没反应」。
# `rpa.awaitVerifyHotkey` 把等待挂在后端线程里（pywebview 每个 RPC 一个线程，
# 不会卡住其它调用），按键一响就返回——唤醒靠 RPC 返回而不是定时器，降频打不到它。
_VK_F10 = 0x79
_VERIFY_HOTKEY: dict[str, Any] = {"id": "", "fired": 0, "stop": None, "thread": None}
_VERIFY_HOTKEY_LOCK = threading.Lock()
# 与 _VERIFY_HOTKEY_LOCK 同一把锁：改 fired 与唤醒等待方必须在同一临界区，
# 否则长轮询可能睡过刚刚 +1 的那次边沿。
_VERIFY_HOTKEY_COND = threading.Condition(_VERIFY_HOTKEY_LOCK)


def _hotkey_trace(mark: str, **extra: object) -> None:
    _capture_trace("hotkey", mark, **extra)


def _verify_hotkey_pressed() -> bool:
    try:
        return bool(ctypes.windll.user32.GetAsyncKeyState(_VK_F10) & 0x8000)
    except (AttributeError, OSError):
        return False


def _watch_verify_hotkey(stop: threading.Event, session_id: str) -> None:
    was = _verify_hotkey_pressed()
    _hotkey_trace("watch_start", session=session_id, pressed=was)
    # 上升沿才算一次，按住不放只触发一次；每 30ms 一查，跟捕获 agent 一个量级。
    while not stop.wait(0.03):
        now = _verify_hotkey_pressed()
        if now and not was:
            with _VERIFY_HOTKEY_COND:
                hit = _VERIFY_HOTKEY["id"] == session_id
                if hit:
                    _VERIFY_HOTKEY["fired"] += 1
                    _VERIFY_HOTKEY_COND.notify_all()
                    fired = _VERIFY_HOTKEY["fired"]
            if hit:
                _hotkey_trace("edge", fired=fired)
        was = now


def _stop_verify_hotkey() -> None:
    with _VERIFY_HOTKEY_COND:
        stop = _VERIFY_HOTKEY["stop"]
        had = bool(_VERIFY_HOTKEY["id"])
        _VERIFY_HOTKEY.update(id="", fired=0, stop=None, thread=None)
        _VERIFY_HOTKEY_COND.notify_all()
    if stop is not None:
        stop.set()
    if had:
        _hotkey_trace("session_stop")


atexit.register(_stop_verify_hotkey)


@api_method("rpa.startVerifyHotkey")
def start_verify_hotkey() -> dict[str, Any]:
    """元素编辑框打开时起 F10 监听；重复调用幂等，返回 fired 供前端对游标。"""
    try:
        _ = ctypes.windll.user32  # 只在 Windows 有；点一下让它抛 AttributeError
    except (AttributeError, OSError):
        return {"ok": False, "code": "HOTKEY_UNAVAILABLE", "error": "全局热键只在 Windows 可用"}
    with _VERIFY_HOTKEY_LOCK:
        if _VERIFY_HOTKEY["id"]:
            _hotkey_trace("session_reuse", fired=_VERIFY_HOTKEY["fired"])
            return {
                "ok": True, "sessionId": _VERIFY_HOTKEY["id"],
                "fired": _VERIFY_HOTKEY["fired"], "active": True,
            }
        stop = threading.Event()
        session_id = f"verify-{int(time.time() * 1000)}"
        worker = threading.Thread(
            target=_watch_verify_hotkey, args=(stop, session_id),
            daemon=True, name="verify-hotkey",
        )
        _VERIFY_HOTKEY.update(id=session_id, fired=0, stop=stop, thread=worker)
    worker.start()
    _hotkey_trace("session_start", session=session_id)
    return {"ok": True, "sessionId": session_id, "fired": 0, "active": True}


@api_method("rpa.awaitVerifyHotkey")
def await_verify_hotkey(since: int = 0, timeout_ms: int = 3000) -> dict[str, Any]:
    """长轮询：等到累计次数 > since，或等满 timeout_ms（默认 3s）就空手返回。

    前端拿到返回值立刻再调一次，等于「一直挂着等」，但不占定时器。
    """
    budget = max(0.2, min(float(timeout_ms) / 1000.0, 30.0))
    deadline = time.monotonic() + budget
    with _VERIFY_HOTKEY_COND:
        while _VERIFY_HOTKEY["id"] and _VERIFY_HOTKEY["fired"] <= int(since):
            left = deadline - time.monotonic()
            if left <= 0:
                break
            # 分段睡：stop/start 时会 notify，不需要等满预算才醒
            _VERIFY_HOTKEY_COND.wait(min(left, 0.5))
        return {
            "ok": True,
            "fired": _VERIFY_HOTKEY["fired"],
            "active": bool(_VERIFY_HOTKEY["id"]),
        }


@api_method("rpa.pollVerifyHotkey")
def poll_verify_hotkey() -> dict[str, Any]:
    """非阻塞读一次累计值（老前端/兜底用）。"""
    with _VERIFY_HOTKEY_LOCK:
        return {
            "ok": True,
            "fired": _VERIFY_HOTKEY["fired"],
            "active": bool(_VERIFY_HOTKEY["id"]),
        }


@api_method("rpa.stopVerifyHotkey")
def stop_verify_hotkey() -> dict[str, Any]:
    _stop_verify_hotkey()
    return {"ok": True, "stopped": True}


@api_method("rpa.logVerifyHotkey")
def log_verify_hotkey(mark: str, **extra: object) -> dict[str, Any]:
    """前端侧热键时间线（诊断用）。

    为什么需要：热键失效可能断在三处——没武装、按键读不到、读到了没接火，
    三处都在不同进程里。两条时间线写进同一个 ``%TEMP%\\rpa-capture-trace.log``
    （side=hotkey 是后端、hotkey_js 是前端），按 epoch 一对就能定位断点。
    """
    _capture_trace("hotkey_js", str(mark), **{str(k): v for k, v in extra.items()})
    return {"ok": True}


@api_method("rpa.verifyDraft")
def verify_draft(
    path: str,
    selector: str,
    capture_id: str | None = None,
    name: str = "",
    validate_type: str = "selector",
) -> dict[str, Any]:
    """编辑框里的「校验元素」：对**当前编辑态**跑一次，不落盘也不改描述符。

    与 ``rpa.elementValidate``（能不能存）分开：这个回答「现在能不能命中」。
    语义全在 ``capture_kit.edit_check.check_draft``，win32 编辑框与本接口共用同一份。
    """
    started = time.perf_counter()
    entry, descriptor = _edit_descriptor(path, capture_id, name)
    if descriptor is None:
        return _element_error("NOT_FOUND", "找不到这个元素，先重新捕获")
    kind = str(descriptor.get("kind") or "")

    # 桌面定位是 JSON 文本：解析失败就走不到活体那一层，先给出可读原因
    if kind == "desktop":
        try:
            draft_selector: Any = json.loads(selector)
        except ValueError as exc:
            return _element_error("BAD_SELECTOR", f"定位不是合法 JSON：{exc}")
    else:
        draft_selector = selector

    from rpa_core.capture_kit import check_draft as _check_draft
    from rpa_core.capture_kit.edit_check import flashed as _flash_shown

    result = _check_draft(
        descriptor, draft_selector, kind=kind, validate_type=validate_type
    )
    return {
        "ok": True,
        "success": result.success,
        "count": result.count,
        "message": result.message,
        "errorCode": result.error_code,
        "cancelled": result.cancelled,
        "shot": result.shot,
        # 命中框的闪烁展示期：前端据此先别把编辑层弹回来（盖住命中框就白校验了）。
        "flashed": _flash_shown(result, kind=kind),
        "ms": round((time.perf_counter() - started) * 1000, 1),
    }


@api_method("rpa.recaptureElement")
def recapture_element(
    path: str,
    capture_id: str,
    name: str | None = None,
    carry: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """编辑框里点「重新捕获(F4)」：收掉当前会话再起一次，编辑快照随 carry 保留。

    详情编辑会话的重捕要带上 ``replace``（被编辑的原资产名）：新捕获提交时替换它，
    而不是把同名文件当成新建撞名。
    """
    entry = _CAPTURES.get(_capture_key(path, capture_id)) or {}
    replace = entry.get("name") if entry.get("kind") == "edit" else None
    cancel_capture(path, capture_id)
    return start_capture(path, name=name, carry=carry, replace=replace)


def _do_rename(path: str, name: str, new_name: str | None) -> dict[str, Any]:
    """改名的**唯一权威**：web 详情弹窗（``rpa.saveElement``）与 win32 详情框
    （``edit_element`` 的 on_save）共用。失败回滚文件名与引用，绝不留悬空引用。"""
    old = (name or "").strip()
    if not _valid_element_name(old):
        return _element_error("BAD_NAME", "这个名字用不了")
    ed = _elements_dir(path)
    source = ed / f"{old}.json"
    if not source.is_file():
        return _element_error("NOT_FOUND", f"没有这个资产：{old}")
    new = (new_name or "").strip() or old
    if not _valid_element_name(new):
        return _element_error("BAD_NAME", "名字不能为空，也不能含 / \\ : * ? \" < > | . 这些字符")
    if new == old:
        return {"ok": True, "name": old, "renamedRefs": [], "unchanged": True}
    target = ed / f"{new}.json"
    if target.exists():
        return _element_error("NAME_TAKEN", f"已经有一个叫「{new}」的元素了，换个名字")
    try:
        source.replace(target)
    except OSError as exc:
        return _element_error("RENAME_FAILED", f"改名没成：{exc}")
    renamed: list[str] = []
    try:
        renamed = _rewrite_refs(path, old, new)
        doc = json.loads(target.read_text(encoding="utf-8"))
        doc["name"] = new
        _write_element_doc(target, doc)
    except (OSError, ValueError) as exc:
        # 引用没改成，名字也退回去：宁可这次白改，也不能留下悬空引用。
        try:
            target.replace(source)
            if renamed:
                _rewrite_refs(path, new, old)
        except OSError:
            pass
        return _element_error("RENAME_FAILED", f"改名没成：{exc}")
    return {"ok": True, "name": new, "file": str(target), "renamedRefs": renamed}


@api_method("rpa.saveElement")
def save_element(
    path: str, name: str, new_name: str | None = None,
    edit_state: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """详情框的保存：改名 + 勾选快照（定位文本由 win32 框走 editElement）。"""
    started = time.perf_counter()
    res = _do_rename(path, name, new_name)
    if res["ok"] and isinstance(edit_state, dict) and edit_state:
        target = _elements_dir(path) / f"{res['name']}.json"
        try:
            doc = json.loads(target.read_text(encoding="utf-8"))
            selector = doc.get("selector")
            selector = selector if isinstance(selector, dict) else {}
            selector["editState"] = edit_state
            doc["selector"] = selector
            _write_element_doc(target, doc)
        except (OSError, ValueError):
            # 快照写失败不影响改名这个主操作；win32 路径不经过这里。
            pass
    res["ms"] = round((time.perf_counter() - started) * 1000, 1)
    return res


class _EditSession:
    """已入库资产的详情编辑会话：复用 ``capture_poll`` 的状态机（editing/committed/discarded）。

    与捕获会话同一个轮询面，前端不用为「详情」学第二条通道。
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._state: dict[str, Any] = {"state": "editing"}

    def poll(self) -> dict[str, Any]:
        with self._lock:
            return dict(self._state)

    def finish(self, state: dict[str, Any]) -> None:
        with self._lock:
            self._state = state

    def cancel(self) -> None:  # cancel_capture 的兼容面（详情会话没有腿可撤）
        pass

    def handoff_recapture(self, snapshot: dict[str, Any] | None = None) -> None:
        """详情框点「重新捕获(F4)」：把编辑快照交回轮询面，由宿主起新捕获。"""
        state: dict[str, Any] = {"state": "recapture"}
        if isinstance(snapshot, dict):
            state["edited"] = snapshot
        self.finish(state)


@api_method("rpa.editElement")
def edit_element(path: str, name: str) -> dict[str, Any]:
    """已入库资产的详情编辑：桌面原生框（win32），与捕获确认框同一个。

    框里可改名字（改名联动 elementRefs）和定位：网页走层级树、桌面走节点/属性树，
    meta 是资产文档全文。非 Windows 返回 ``EDIT_DIALOG_UNAVAILABLE``，前端回退页面弹窗。
    """
    dialog = _new_edit_dialog()
    if dialog is None:
        return {
            "ok": False,
            "code": "EDIT_DIALOG_UNAVAILABLE",
            "error": "桌面编辑框不可用（非 Windows）",
        }
    name = (name or "").strip()
    doc_path = _elements_dir(path) / f"{name}.json"
    if not doc_path.is_file():
        return _element_error("NOT_FOUND", f"没有这个资产：{name}")
    try:
        doc = json.loads(doc_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return _element_error("READ_FAILED", f"读资产失败：{exc}")
    edit_id = _next_capture_id()
    session = _EditSession()
    entry = {
        "id": edit_id,
        "path": path,
        "kind": "edit",
        "name": name,
        "controller": session,
        "captured": None,
        "preview": None,
        "notified": True,
    }
    _CAPTURES[_capture_key(path, edit_id)] = entry

    def _save(new_name: str, new_selector: str,
              edit_state: dict[str, Any] | None = None) -> str | None:
        # 先校验定位再动文件：名字改了、定位非法会留下半成品。
        error = _selector_edit_error(doc, new_selector)
        if error:
            return error
        # 相似元素组：改过 css 先在**候选副本**上实测，命中数随新 css 一起写回，
        # 重开详情不会显示上一个选择器的数；未命中/页面已离开只提醒不拦保存。
        candidate = dict(doc)
        candidate["selector"] = _kernel_apply_selector(
            doc, new_selector, edit_state=edit_state
        )["selector"]
        old_css = (doc.get("selector") or {}).get("css")
        # 重测只产出提醒（命中 0/页面已离开），不拦保存；随 committed 状态交给前端。
        warning = _recheck_group_selector(candidate, old_css)
        res = _do_rename(path, name, new_name)
        if not res["ok"]:
            return str(res["error"])
        # 改名后回写的是打开时读出的那份 doc：名字与定位都要同步成最新
        doc["name"] = res["name"]
        doc["selector"] = candidate["selector"]
        if "verifyCount" in candidate:
            doc["verifyCount"] = candidate["verifyCount"]
        _write_element_doc(_elements_dir(path) / f"{res['name']}.json", doc)
        state: dict[str, Any] = {"state": "committed", "name": res["name"]}
        if warning:
            state["warning"] = warning
        session.finish(state)
        return None

    # 捕获确认与详情框共用同一份内核编辑模型：桌面节点/属性树不能只在捕获路径有。
    model = _kernel_build_edit_model(
        doc, name=name, matches=int(doc.get("verifyCount") or 0)
    )
    is_group = doc.get("elementKind") == "group"
    def _on_recapture() -> None:
        # 与 CaptureController._handoff_recapture 同口径：先拍编辑快照，再 dismiss
        # 摘掉 on_close（否则关窗会被当成用户取消），最后把 recapture 状态交给轮询。
        snapshot: dict[str, Any] | None = None
        getter = getattr(dialog, "edited_snapshot", None)
        if callable(getter):
            try:
                got = getter()
                snapshot = got if isinstance(got, dict) else None
            except Exception:  # noqa: BLE001 - 快照失败不能卡住重捕
                snapshot = None
        try:
            dialog.dismiss()
        except Exception:  # noqa: BLE001 - 框已关也照样交回状态
            pass
        session.handoff_recapture(snapshot)

    show_args: dict[str, Any] = {
        "title": f"元素详情 · {name}",
        "name": name,
        "info": model["info"],
        "on_save": _save,
        "on_close": lambda saved: saved or session.finish({"state": "discarded"}),
        "on_recapture": _on_recapture,
    }
    if model.get("levels"):
        show_args["levels"] = model["levels"]
    else:
        show_args["selector"] = model["selector"]
        show_args["meta"] = (
            model["meta"] if is_group
            else json.dumps(doc, ensure_ascii=False, indent=2)
        )
        if model.get("nodes"):
            show_args["nodes"] = model["nodes"]
    # 组标记与描述符跟形态无关：带代表路径的组走层级树，同样要保留 group（F6 禁用 /
    # 校验按「≥2 个」口径）与完整描述符（校验拿 metadata）。
    if is_group:
        show_args["group"] = True
    if is_group or model.get("nodes"):
        show_args["descriptor"] = doc
    dialog.show(**show_args)
    return {"ok": True, "editId": edit_id, "state": "editing"}


# ---- 元素资产库：详情 / 删除（ADR 0022-R3 后原型目录共享） -------------------
# 与「补一下」的区别：界面新建的是**预置资产**，不改写工作流、不自动绑到任何节点
# （ref-only 契约：运行期只认 elementRefs，没被引用就是一条库存，不会生效）。
# 删除反过来必须挡住仍被引用的资产，否则流程会在运行期硬失败 ELEMENT_REF_MISSING。


def _all_element_refs(path: str) -> list[dict[str, Any]]:
    """扫工作流全部 elementRefs —— 引用检查的**唯一权威**（护栏与网页端共用）。

    ref-only 契约下被引用参数**不进 with**：节点详情里 selector 显示「未设置」是
    正常的，真值只在这里。所以删除提示必须把 nodeId + param + name 一起交出去，
    只给「第 N 步」用户找不到引用在哪，也改不掉。

    按 _NESTED 递归真实 AST 分支（then/else/catch/children），不能只扫 children。
    逐条返回、不去重：同一节点两个字段引用同一资产就得让用户看到两处，否则
    「改掉一处仍删不掉」又变成第二条看不见的引用。
    """
    data, _ = _read_document(_flow_path(path))
    hits: list[dict[str, Any]] = []

    def walk(node: Any) -> None:
        if not isinstance(node, dict):
            return
        for param, ref in (node.get("elementRefs") or {}).items():
            hits.append(
                {
                    "nodeId": str(node.get("id") or ""),
                    "param": str(param),
                    "name": str(ref),
                    "command": str(node.get("command") or ""),
                }
            )
        for key in _NESTED:
            for child in node.get(key) or []:
                walk(child)

    walk(data.get("root"))
    return sorted(hits, key=lambda ref: (ref["nodeId"], ref["param"]))


def _element_references(path: str, name: str) -> list[dict[str, Any]]:
    """删除护栏：某资产被哪些节点的哪些字段引用（结构化，网页端据此呈现）。"""
    return [ref for ref in _all_element_refs(path) if ref["name"] == name]


@api_method("rpa.elementDetail")
def element_detail(path: str, name: str) -> dict[str, Any]:
    """资产详情：完整描述符 + 被哪些节点引用（编辑框的数据来源）。"""
    started = time.perf_counter()
    if not _valid_element_name(name):
        return _element_error("BAD_NAME", "这个名字用不了")
    target = _elements_dir(path) / f"{name}.json"
    if not target.is_file():
        return _element_error("NOT_FOUND", f"没有这个资产：{name}")
    try:
        doc = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return _element_error("BAD_JSON", f"资产文件读不了：{exc}")
    return {
        "ok": True,
        "name": name,
        "file": str(target),
        "size": target.stat().st_size,
        "document": doc,
        "selectorText": _selector_text(doc),
        "referencedBy": _element_references(path, name),
        "ms": round((time.perf_counter() - started) * 1000, 1),
    }


def _verify_element_doc(
    doc: dict[str, Any],
    *,
    mode: str = "flash",
    want_shot: bool = False,
) -> dict[str, Any]:
    from rpa_core.capture.verification import verify_element as _verify

    return _verify(doc, mode=mode, want_shot=want_shot).to_dict()


@api_method("rpa.verifyElement")
def verify_element(
    path: str,
    name: str,
    mode: str = "flash",
    want_shot: bool = False,
) -> dict[str, Any]:
    """点资产行的「校验」：读盘后调 M74 门面，不复制任何分派逻辑。

    RPC 的 ``ok`` 只表示「这次调用走通了」；元素没命中或校验通道坏，分别由
    ``count=0`` 与 ``error`` 区分，与 CLI/契约测试的口径完全一致。
    """
    started = time.perf_counter()
    if not _valid_element_name(name):
        return _element_error("BAD_NAME", "这个名字用不了")
    target = _elements_dir(path) / f"{name}.json"
    if not target.is_file():
        return _element_error("NOT_FOUND", f"没有这个资产：{name}")
    try:
        doc = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return _element_error("BAD_JSON", f"资产文件读不了：{exc}")

    return {
        "ok": True,
        "name": name,
        **_verify_element_doc(doc, mode=mode, want_shot=want_shot),
        "ms": round((time.perf_counter() - started) * 1000, 1),
    }


@api_method("rpa.verifyAllElements")
def verify_all_elements(path: str) -> dict[str, Any]:
    """元素面板的「全部校验」：一次枚举并复用已读文档调 _verify_element_doc。"""
    ed = _elements_dir(path)
    results: list[dict[str, Any]] = []
    if ed.is_dir():
        for target in sorted(ed.glob("*.json")):
            name = target.stem
            if not _valid_element_name(name):
                continue
            try:
                doc = json.loads(target.read_text(encoding="utf-8"))
            except (OSError, ValueError) as exc:
                results.append({"name": name, "count": 0, "error": f"资产文件读不了：{exc}"})
                continue
            res = _verify_element_doc(doc, mode="flash", want_shot=False)
            results.append(
                {
                    "name": name,
                    "count": res.get("count", 0),
                    "error": res.get("error"),
                }
            )
    return {"ok": True, "results": results}


@api_method("rpa.deleteElement")
def delete_element(path: str, name: str) -> dict[str, Any]:
    """删一条资产；仍被 elementRefs 引用时拒绝，把引用节点结构化回给网页端。

    ★ kit 的边界只到「捕获 + 编辑」：删除前查引用、以及「删不掉」的说明都在
    网页端做（``main.js::deleteAsset``），这里**不弹桌面浮窗**。服务端的护栏仍保留，
    防的是绕过界面直调 RPC 把被引用的资产删掉、运行期炸 ``ELEMENT_REF_MISSING``。
    """
    started = time.perf_counter()
    if not _valid_element_name(name):
        return _element_error("BAD_NAME", "这个名字用不了")
    target = _elements_dir(path) / f"{name}.json"
    if not target.is_file():
        return _element_error("NOT_FOUND", f"没有这个资产：{name}")
    referenced = _element_references(path, name)
    if referenced:
        return {
            "ok": False,
            "code": "ELEMENT_IN_USE",
            "error": "这个资产还被流程引用着，先改掉引用再删",
            "referencedBy": referenced,
        }
    target.unlink()
    return {
        "ok": True,
        "name": name,
        "deleted": True,
        "remaining": sorted(f.stem for f in _elements_dir(path).glob("*.json")),
        "ms": round((time.perf_counter() - started) * 1000, 1),
    }


# ---------------------------------------------------------------------------
# 会话通道（WorkBuddy Agent 侧，协议见 workbuddy-suite 的 references/protocol.md）
# 「可选依赖」：Agent 没在跑、端口没起，编辑器照常能用；任何一次调用不超 1 秒。
# ---------------------------------------------------------------------------

_STUDIO_HOME = Path(
    os.environ.get("STUDIO_HOME") or (Path(os.environ.get("TEMP") or "/tmp") / "workbuddy-studio")
)
_STUDIO_PORT = int(os.environ.get("STUDIO_PORT") or 7788)
# ★ 关掉代理：Windows 上 http_proxy 常驻，urllib 会把 127.0.0.1 也交给代理。
_STUDIO_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _studio_endpoint() -> int:
    try:
        meta = json.loads((_STUDIO_HOME / "endpoint.json").read_text(encoding="utf-8"))
        return int(meta.get("port") or _STUDIO_PORT)
    except (OSError, ValueError, TypeError):
        return _STUDIO_PORT


def _studio_http(
    method: str,
    route: str,
    payload: dict[str, Any] | None = None,
    *,
    timeout: float = 1.0,
) -> dict[str, Any] | None:
    port = _studio_endpoint()
    url = f"http://127.0.0.1:{port}{route}"
    body = None if payload is None else json.dumps(payload, ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(url, data=body, method=method)
    request.add_header("Content-Type", "application/json")
    request.add_header("Origin", "http://127.0.0.1:5173")
    try:
        with _STUDIO_OPENER.open(request, timeout=timeout) as response:
            return json.loads(response.read().decode("utf-8"))
    except (urllib.error.URLError, TimeoutError, OSError, ValueError):
        return None


@api_method("studio.pollSession")
def studio_poll_session(since: int = 0) -> dict[str, Any]:
    inbox = _studio_http("GET", f"/inbox?since={int(since)}&client=editor", timeout=1.0)
    if inbox is None:
        return {
            "ok": True,
            "online": False,
            "port": _studio_endpoint(),
            "cursor": since,
            "requests": [],
        }
    return {
        "ok": True,
        "online": True,
        "port": inbox.get("port", _studio_endpoint()),
        "cursor": inbox.get("cursor", since),
        "requests": inbox.get("requests") or [],
    }


@api_method("studio.notify")
def studio_notify(kind: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
    body = {"kind": kind, "at": time.time(), "by": "editor", **(payload or {})}
    result = _studio_http("POST", "/events", body)
    return {"ok": True, "notified": bool(result and result.get("ok"))}


@api_method("rpa.pickFile")
def pick_file() -> dict[str, Any]:
    """弹文件选择对话框，回 {path}。没有对话框环境时回 ok:false 让前端降级。"""
    try:
        import tkinter.filedialog as fd
        path = fd.askopenfilename()
        return {"ok": True, "path": path or ""}
    except Exception:
        return {"ok": False, "error": "当前环境不支持文件选择对话框"}


# ---------------------------------------------------------------------------
# 诊断入口（冻结态没有控制台，窗口起不来时这是唯一能看到的现场）
#
#   set RPA_EDITOR_SELFTEST=1 && "RPA Probe.exe"
#
# 它跑一遍 bootstrap（catalog / 中文名 / 流程列表 / 运行器），把结果写成 JSON 到
# `RPA_EDITOR_SELFTEST` 指定的路径（不指定就写 stdout），然后**不启动窗口**退出。
# 冻结态最常见的三种崩法（缺数据、缺模块、路径对不上）都能在这一份输出里看出来。
# ---------------------------------------------------------------------------
def _selftest_payload() -> dict[str, Any]:
    import traceback

    payload: dict[str, Any] = {
        "frozen": bool(getattr(sys, "_MEIPASS", None)),
        "repo": str(REPO) if REPO is not None else None,
        "workspace": str(WORKSPACE),
        "sessionRoot": str(_session_root()) if _session_root() is not None else None,
        "allowedRoots": [str(root) for root in _allowed_roots()],
        "logPath": str(EDITOR_LOG) if EDITOR_LOG is not None else None,
        "caps": str(CAPS),
        "capsExists": CAPS.is_dir(),
        "resources": str(FROZEN_RES) if FROZEN_RES is not None else None,
        "i18n": os.environ.get("RPA_I18N_JS"),
    }
    try:
        info = bootstrap()
        payload["bootstrap"] = {
            "ok": True,
            "commands": len(info.get("commands") or []),
            "catalogDigest": info.get("catalogDigest"),
            "flows": [f.get("path") for f in info.get("flows") or []],
            "runnerPython": info.get("runnerPython"),
        }
        # 再走一遍「打开流程」：bootstrap 只证数据在，openFlow 才证卡片摊平 / 编译链路通。
        flows = [f.get("path") for f in info.get("flows") or []]
        if flows:
            try:
                flow = open_flow(flows[0])
                payload["openFlow"] = {
                    "ok": True,
                    "path": flows[0],
                    "cards": len(flow.get("cards") or []),
                    "sha": flow.get("sha"),
                }
            except Exception:
                payload["openFlow"] = {"ok": False, "traceback": traceback.format_exc()}
    except Exception:
        payload["bootstrap"] = {"ok": False, "traceback": traceback.format_exc()}
    return payload


if os.environ.get("RPA_EDITOR_SELFTEST"):
    import json as _json

    _target = os.environ.get("RPA_EDITOR_SELFTEST")
    _text = _json.dumps(_selftest_payload(), ensure_ascii=False, indent=2)
    if _target and _target not in ("1", "true", "stdout"):
        Path(_target).write_text(_text, encoding="utf-8")
    else:
        print(_text)
    os._exit(0)
