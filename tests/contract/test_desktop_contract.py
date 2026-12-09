import asyncio
import json
import sys
from pathlib import Path

import pytest

from rpa_core.catalog import load_catalog
from rpa_core.compiler import WorkflowCompiler
from rpa_core.executors import DesktopExecutor, Win32DesktopExecutor
from rpa_core.model.command import CommandInvocation
from rpa_core.model.desktop import DesktopLocator
from rpa_core.model.workflow import Workflow

ROOT = Path(__file__).resolve().parents[2]

SHARED_DESKTOP_COMMANDS = (
    "attachWindow",
    "findElement",
    "click",
    "input",
    "getText",
    "closeSession",
    "activateWindow",
    "setWindowState",
    "setWindowVisible",
    "moveWindow",
    "resizeWindow",
    "getWindowTitle",
    "getSelectedText",
    "screenshot",
    "select",
    "drag",
    "getWindowList",
    # M128 S1：win32 独有能力上提到统一面；两条 manifest 除 id 外逐字一致，
    # 所以它们同样走下面的双后端参数/生命周期契约。
    "hotkey",
    "menuSelect",
)


def invocation(command_id, inputs):
    return CommandInvocation(
        command_id=command_id,
        command_version="1.0.0",
        run_id="run",
        step_id="step",
        inputs=inputs,
    )


def test_desktop_locator_requires_structured_identity():
    locator = DesktopLocator.model_validate({"automationId": "nameInput", "controlType": "Edit"})
    assert locator.backend == "uia"
    assert locator.automation_id == "nameInput"
    assert locator.control_type == "Edit"


def test_win32_locator_requires_win32_identity():
    locator = DesktopLocator.model_validate(
        {"backend": "win32", "title": "打开", "className": "#32770"}
    )
    assert locator.backend == "win32"
    assert locator.title == "打开"
    assert locator.class_name == "#32770"


def test_desktop_missing_session_is_explicit():
    async def run():
        executor = DesktopExecutor()
        return await executor.execute(
            invocation("desktop.getText", {"sessionId": "missing", "elementId": "element"}),
            asyncio.Event(),
        )

    result = asyncio.run(run())
    if sys.platform == "win32":
        assert result.error.code == "SESSION_NOT_FOUND"
    else:
        assert result.error.code == "PLATFORM_UNSUPPORTED"


def test_desktop_close_is_idempotent_for_executor_shutdown():
    async def run():
        executor = DesktopExecutor()
        await executor.close()
        await executor.close()
        return executor.active_session_count

    assert asyncio.run(run()) == 0


def test_win32_executor_close_is_idempotent_for_executor_shutdown():
    if sys.platform != "win32":
        pytest.skip("Windows-only：Win32DesktopExecutor 在非 win32 上是占位 None")

    async def run():
        executor = Win32DesktopExecutor()
        await executor.close()
        await executor.close()
        return 0

    assert asyncio.run(run()) == 0


def test_desktop_e2e_workflow_fixtures_exist_and_compile():
    """两个桌面 e2e fixture 必须在仓库里存在且能编译通过。

    这里校验的是**仓库数据**（examples/ 下的 workflow.json），与当前操作系统无关：
    e2e 用例会按平台整条 skip，但 fixture 漂移（改名/引用了已删命令/能力集写错）
    不该也被一起 skip 掉，否则到 Windows 机器上才发现。

    回归点：原用例断言的是一个硬编码的 Windows 本地绝对路径
    （`D:/Users/Administrator/Documents/代码/...`），且只检查它 endswith("workflow.json")
    ——既是恒真断言（零覆盖），又把开发者的机器路径带进了仓库。
    """
    catalog = load_catalog(ROOT / "commands")
    for name in ("windows-desktop", "uia-desktop"):
        fixture = ROOT / "examples" / name / "workflow.json"
        assert fixture.is_file(), f"missing desktop e2e fixture: {fixture}"
        workflow = Workflow.model_validate_json(fixture.read_text(encoding="utf-8"))
        WorkflowCompiler(catalog).compile(workflow, {"desktop.control"})


def test_uia_attach_unknown_window_reports_element_not_found():
    async def run():
        executor = DesktopExecutor()
        return await executor.execute(
            invocation(
                "desktop.attachWindow",
                {"title": "no-such-window-rpa-core-probe", "timeoutMs": 200},
            ),
            asyncio.Event(),
        )

    result = asyncio.run(run())
    if sys.platform == "win32":
        assert result.error.code == "ELEMENT_NOT_FOUND"
        assert result.error.details["matchedCount"] == 0
    else:
        assert result.error.code == "PLATFORM_UNSUPPORTED"


@pytest.mark.slow  # 等真实 attach 超时（枚举窗口的轮询循环）：时间不可压缩
def test_win32_attach_timeout_reports_element_not_found():
    if sys.platform != "win32":
        pytest.skip("Windows-only：Win32DesktopExecutor 在非 win32 上是占位 None")

    async def run():
        executor = Win32DesktopExecutor()
        return await executor.execute(
            invocation(
                "desktop.attachWindow",
                {"title": "no-such-window-rpa-core-probe", "timeoutMs": 200},
            ),
            asyncio.Event(),
        )

    result = asyncio.run(run())
    assert result.error.code == "ELEMENT_NOT_FOUND"
    assert result.error.details["matchedCount"] == 0


def test_uia_find_unknown_element_reports_element_not_found():
    async def run():
        executor = DesktopExecutor()
        return await executor.execute(
            invocation(
                "desktop.findElement",
                {
                    "sessionId": "fabricated",
                    "locator": {"automationId": "missing"},
                    "timeoutMs": 200,
                },
            ),
            asyncio.Event(),
        )

    result = asyncio.run(run())
    if sys.platform == "win32":
        assert result.error.code == "SESSION_NOT_FOUND"
    else:
        assert result.error.code == "PLATFORM_UNSUPPORTED"


def test_desktop_manifests_share_lifecycle_contract():
    """M128 S3 之后：每个指令只有一份 manifest，executor 一律指到分派层。"""
    for name in SHARED_DESKTOP_COMMANDS:
        manifest = json.loads(
            (ROOT / "commands" / "desktop" / f"{name}.json").read_text(encoding="utf-8")
        )
        assert manifest["id"] == f"desktop.{name}"
        assert manifest["executor"] == "desktop.auto", f"{name}: 没走分派层"
        for field in ("version", "kind", "risk", "stability", "effect", "capabilities"):
            assert manifest[field] is not None, f"{name}: 缺 {field}"
        if name == "attachWindow":
            assert set(manifest["output_schema"]["required"]) == {
                "sessionId", "resourceType", "processId", "workWindowId",
            }
        if name in ("attachWindow", "findElement"):
            assert "timeoutMs" in manifest["input_schema"]["properties"], name


def test_direct_target_params_cover_every_session_command():
    """M129 S2：收 sessionId 的桌面指令必须全部声明直取参数组。

    从 manifest 现算「该收的」和「已声明的」两边，不写死 17 条——新增指令漏接会红，
    给 attachWindow/getWindowList 硬加（它们不需要会话）也会红。
    """
    locator = {"title", "className", "classNameRe", "processId", "matchMode", "handle", "backend"}
    need, have = set(), set()
    for path in (ROOT / "commands" / "desktop").glob("*.json"):
        data = json.loads(path.read_text(encoding="utf-8"))
        props = set(data["input_schema"]["properties"])
        if "sessionId" not in props:
            # attachWindow 本身就是定位源、getWindowList 枚举全桌面，两者天然持有
            # 这些参数（不算直取组），别用「无 sessionId 就不能有」误伤。
            assert data["id"] in (
                "desktop.attachWindow", "desktop.getWindowList"
            ), f"{data['id']}: 出现了新的无会话指令，需明确它要不要直取"
            continue
        need.add(data["id"])
        assert locator <= props, f"{data['id']}: 缺直取参数 {sorted(locator - props)}"
        groups = data["input_schema"].get("x-param-groups") or []
        owners = [name for g in groups for name in (g.get("fields") or []) if name in locator]
        assert set(owners) == locator, f"{data['id']}: 参数组没认领全部直取参数"
        have.add(data["id"])
    assert need == have and len(need) >= 15, "直取覆盖集合不闭合"


def test_win32_command_dir_is_retired():
    """M128 S3：win32 指令面整份退役；后端实现保留在 executors/desktop_win32.py。

    再出现 `commands/desktop_win32/*.json` 就是双指令面回潮。
    """
    win32_dir = ROOT / "commands" / "desktop_win32"
    remaining = list(win32_dir.glob("*.json")) if win32_dir.exists() else []
    assert not remaining, f"win32 指令面回潮：{[p.name for p in remaining]}"
    uia = {path.stem for path in (ROOT / "commands" / "desktop").glob("*.json")}
    assert uia == set(SHARED_DESKTOP_COMMANDS)


def test_uia_attach_does_not_trigger_full_desktop_enumeration():
    """attachWindow exact 路径必须走 FindWindowW → UIAWrapper(handle) 构造，
    禁止调用 Desktop(backend='uia').windows() 全桌面枚举（慢 UIA provider 可达 ~60s）。"""
    if sys.platform != "win32":
        pytest.skip("Windows-only")
    from unittest.mock import MagicMock, patch

    from rpa_core.executors.desktop import DesktopExecutor

    executor = DesktopExecutor()
    desktop_mock = MagicMock()
    desktop_mock.windows.return_value = []

    with patch("rpa_core.executors.desktop.ctypes") as ctypes_mock:
        user32 = MagicMock()
        ctypes_mock.windll.user32 = user32
        user32.FindWindowW.return_value = 0  # 窗口不存在
        ctypes_mock.c_ulong = MagicMock()
        ctypes_mock.byref = MagicMock()

        mocked_modules = {
            "pywinauto": MagicMock(),
            "pywinauto.controls": MagicMock(),
            "pywinauto.controls.uiawrapper": MagicMock(),
            "pywinauto.uia_element_info": MagicMock(),
        }
        with patch.dict("sys.modules", mocked_modules):
            result = asyncio.run(executor.execute(
                invocation("desktop.attachWindow", {"title": "test", "timeoutMs": 100}),
                asyncio.Event(),
            ))

    assert result.error.code == "ELEMENT_NOT_FOUND"
    user32.FindWindowW.assert_called()


def test_uia_window_by_handle_does_not_enumerate_all_windows():
    """_window_by_handle 必须用 UIAWrapper(UIAElementInfo(handle)) 直接构造，
    禁止调用 Desktop(backend='uia').windows() 全桌面枚举。"""
    if sys.platform != "win32":
        pytest.skip("Windows-only")
    from unittest.mock import MagicMock, patch

    mock_wrapper = MagicMock()
    mock_element_info = MagicMock()
    with patch("pywinauto.controls.uiawrapper.UIAWrapper", return_value=mock_wrapper):
        with patch("pywinauto.uia_element_info.UIAElementInfo", return_value=mock_element_info):
            result = DesktopExecutor._window_by_handle(12345)

    assert result is mock_wrapper


def test_desktop_get_window_list_works_without_active_session():
    """getWindowList 不需要前置 attachWindow 会话。"""
    if sys.platform != "win32":
        pytest.skip("Windows-only")
    from unittest.mock import MagicMock, patch

    win = MagicMock()
    win.window_text.return_value = "记事本"
    win.class_name.return_value = "Notepad"
    win.process_id.return_value = 101
    desktop_cls = MagicMock()
    desktop_cls.return_value.windows.return_value = [win]

    executor = DesktopExecutor()
    with patch.dict("sys.modules", {"pywinauto": MagicMock(Desktop=desktop_cls)}):
        result = asyncio.run(
            executor.execute(invocation("desktop.getWindowList", {}), asyncio.Event())
        )
    assert result.status == "success", result.error
    assert result.outputs["windows"] == [
        {"title": "记事本", "className": "Notepad", "processId": 101}
    ]
