"""M112-S2：运行时浮窗窗口本体判据。

分两层：源码结构（形状）+ win32gui 替身（行为）。真机窗口在 CI 起不来，
两层都绿也不等于真机可显示——真机目测是另一回事（见任务单）。
"""

from __future__ import annotations

from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
WINDOW_PY = ROOT / "src" / "rpa_core" / "runtime_float_window.py"


def test_non_windows_show_update_hide_are_noop(monkeypatch):
    """非 Windows：show/update/hide 都不抛、不建线程。"""
    from rpa_core.runtime_float_window import RuntimeFloat

    monkeypatch.setattr("rpa_core.runtime_float_window.sys.platform", "linux")
    window = RuntimeFloat()
    window.show(("流程", "进度", "时长"))
    window.update(("流程2", "进度2", "时长2"))
    window.hide()
    assert window._thread is None
    assert window._hwnd is None
    assert window._lines == ("流程2", "进度2", "时长2")


def test_window_shape_has_no_button_no_avoid_timer():
    """结构层：置顶/工具窗/无激活/分层；不创建 BUTTON、不注册躲鼠标定时器、不轮询 Esc。"""
    source = WINDOW_PY.read_text(encoding="utf-8")
    for flag in ("WS_EX_TOPMOST", "WS_EX_TOOLWINDOW", "WS_EX_NOACTIVATE", "WS_EX_LAYERED"):
        assert flag in source, f"缺少窗口标志 {flag}"
    assert '"BUTTON"' not in source, "运行时浮窗不该有按钮"
    assert "set_timer" not in source, "运行时浮窗不该有躲鼠标定时器"
    assert "_TIMER_AVOID" not in source, "运行时浮窗不该有避让定时器"
    assert "GetAsyncKeyState" not in source, "运行时浮窗不该接管键盘"
    assert "HWND_TOPMOST" in source
    assert "SW_SHOWNOACTIVATE" in source


def test_reuses_capture_kit_primitives_not_capture_float():
    """复用 _win32 原语层，不复用（也不 import）CaptureFloat 类。"""
    source = WINDOW_PY.read_text(encoding="utf-8")
    assert "capture_kit import _win32" in source
    assert kit_uses(source, "register_class")
    assert kit_uses(source, "make_font")
    assert kit_uses(source, "draw_text")
    # 只看 import/实例化，不看文档字符串里「不复用 CaptureFloat」的说明
    assert "import CaptureFloat" not in source
    assert "CaptureFloat(" not in source


def kit_uses(source: str, name: str) -> bool:
    return f"kit.{name}" in source


def test_wm_paint_draws_three_lines(monkeypatch):
    """替身：WM_PAINT 把三行文本交给 kit.draw_text，坐标按三行排布。"""
    win32con = pytest.importorskip("win32con")
    win32gui = pytest.importorskip("win32gui")
    from rpa_core.capture_kit import _win32
    from rpa_core.runtime_float_window import RuntimeFloat

    drawn: list[tuple[str, tuple]] = []
    monkeypatch.setattr(win32gui, "BeginPaint", lambda hwnd: (1, object()))
    monkeypatch.setattr(win32gui, "EndPaint", lambda hwnd, ps: None)
    monkeypatch.setattr(win32gui, "SelectObject", lambda hdc, obj: 0)
    monkeypatch.setattr(win32gui, "SetBkMode", lambda hdc, mode: None)
    monkeypatch.setattr(win32gui, "GetStockObject", lambda kind: 7)
    monkeypatch.setattr(_win32, "draw_text", lambda hdc, text, box, rgb: drawn.append((text, box)))

    window = RuntimeFloat()
    window._lines = ("签到流程", "已完成 1 / 共 3 步 · 当前：web.click", "运行时长 00:05")
    assert window._wnd_proc(42, win32con.WM_PAINT, 0, 0) == 0
    assert [text for text, _ in drawn] == list(window._lines)
    assert len({box[1] for _, box in drawn}) == 3, "三行必须落在不同 y 坐标"


def test_status_message_invalidates_and_hide_closes(monkeypatch):
    """替身：update 投递的自定义消息触发重绘；hide 发 WM_CLOSE → 销毁 + 退出消息泵。"""
    win32con = pytest.importorskip("win32con")
    win32gui = pytest.importorskip("win32gui")
    from rpa_core.capture_kit import _win32
    from rpa_core.runtime_float_window import _WM_APP_STATUS, RuntimeFloat

    posted: list[int] = []
    destroyed: list[int] = []
    invalidated: list[int] = []
    quit_called: list[bool] = []
    monkeypatch.setattr(win32gui, "PostMessage", lambda hwnd, msg, wp, lp: posted.append(msg))
    monkeypatch.setattr(
        win32gui, "InvalidateRect", lambda hwnd, rect, erase: invalidated.append(hwnd)
    )
    monkeypatch.setattr(win32gui, "DestroyWindow", lambda hwnd: destroyed.append(hwnd))
    monkeypatch.setattr(win32gui, "PostQuitMessage", lambda code: quit_called.append(True))
    monkeypatch.setattr(win32gui, "DeleteObject", lambda obj: None)
    monkeypatch.setattr(_win32, "_INSTANCES", {})

    window = RuntimeFloat()
    window._hwnd = 42
    window.update(("新流程", "新进度", "新时长"))
    assert posted == [_WM_APP_STATUS]
    assert window._wnd_proc(42, _WM_APP_STATUS, 0, 0) == 0
    assert invalidated == [42]

    window.hide()
    assert posted[-1] == win32con.WM_CLOSE
    assert window._hwnd is None
    assert window._wnd_proc(42, win32con.WM_CLOSE, 0, 0) == 0
    assert destroyed == [42]
    assert window._wnd_proc(42, win32con.WM_DESTROY, 0, 0) == 0
    assert quit_called == [True]


def test_show_while_alive_only_posts_status(monkeypatch):
    """已在显示时再 show：只换文本 + 投递刷新，不重建窗口线程。"""
    win32gui = pytest.importorskip("win32gui")
    from rpa_core.runtime_float_window import _WM_APP_STATUS, RuntimeFloat

    posted: list[int] = []
    monkeypatch.setattr(win32gui, "PostMessage", lambda hwnd, msg, wp, lp: posted.append(msg))

    class _Alive:
        def is_alive(self):
            return True

    window = RuntimeFloat()
    window._hwnd = 42
    window._thread = _Alive()
    window.show(("流程", "进度", "时长"))
    assert posted == [_WM_APP_STATUS]
    assert isinstance(window._thread, _Alive)
