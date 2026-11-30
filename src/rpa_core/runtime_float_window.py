"""运行时进度浮窗本体（M112-S2）：win32 原生置顶小窗，只读、无按钮。

与 ``capture_kit/float_window.py``（捕获期提示窗）的区别：

- 捕获窗要躲鼠标、有取消按钮、Esc 出口；**这里全不要**——进度要一直可见，
  用户不需要也不允许从这里干预 run（M112 拍板只读）。
- 复用 ``capture_kit._win32`` 的底层原语（窗口类注册 / 字体 / 折行 / 画字 / 定时器），
  不复用 ``CaptureFloat`` 类本身——那个类的边界是「捕获 + 编辑」，塞进运行态会带偏。

非 Windows 直接 no-op：引擎层仍可用，门禁/CI 不会因为 import ``win32gui`` 失败。
"""

from __future__ import annotations

import sys
import threading


def _win32_module():
    """延迟导入原语层：本模块导入时不触发 win32gui / COM 初始化。"""
    from rpa_core.capture_kit import _win32

    return _win32


_WIDTH = 460
_HEIGHT = 104
_MARGIN = 24
_BOTTOM_GAP = 56
_CLASS = "RpaRuntimeFloat"

# 跨线程刷新三行文本（win32gui.PostMessage 投递）。
_WM_APP_STATUS = 0x8000 + 2

# 无按钮、无躲鼠标定时器、无 Esc 轮询——这三条是本窗与捕获窗的关键差别。
# 只保留一个可选的自动收起定时器（S3 在 run 收口时直接 hide()，这里不用）。

_LINES_Y = (10, 40, 68)
_LINES_H = (28, 26, 26)
_TEXT_X = 14
_TEXT_W = _WIDTH - 28

# Win32 标准库存字体句柄值（win32con / win32gui 都不导出 DEFAULT_GUI_FONT）。
_STOCK_GUI_FONT = 17


class RuntimeFloat:
    """右下角系统级置顶进度窗。show() 起线程画窗，update() 跨线程换文本，hide() 关窗。"""

    def __init__(self) -> None:
        self._hwnd = None
        self._thread = None
        self._hfont = None
        self._font_owned = False
        self._children_ready = False
        self._closed = False
        self._lines: tuple[str, str, str] = ("", "", "")

    # -- 对外 ----------------------------------------------------------------
    def show(self, lines: tuple[str, str, str]) -> None:
        """显示（已在显示则原地换文本，不重建窗口）。非 Windows 直接 no-op。"""
        self._lines = tuple(lines)  # type: ignore[assignment]
        if sys.platform != "win32":
            return
        self._closed = False
        thread = self._thread
        if thread is not None and thread.is_alive():
            self._post_status()
            return
        self._thread = threading.Thread(
            target=self._run, name="runtime-float", daemon=True
        )
        self._thread.start()

    def update(self, lines: tuple[str, str, str]) -> None:
        """跨线程刷新三行文本（流程名 / 进度 / 时长）。"""
        self._lines = tuple(lines)  # type: ignore[assignment]
        self._post_status()

    def hide(self) -> None:
        self._closed = True
        hwnd = self._hwnd
        if hwnd is None:
            return
        self._hwnd = None
        try:
            import win32con
            import win32gui

            win32gui.PostMessage(hwnd, win32con.WM_CLOSE, 0, 0)
        except Exception:  # noqa: BLE001 - 窗已销毁也无妨
            pass

    def _post_status(self) -> None:
        hwnd = self._hwnd
        if hwnd is None:
            return
        try:
            import win32gui

            win32gui.PostMessage(hwnd, _WM_APP_STATUS, 0, 0)
        except Exception:  # noqa: BLE001 - 窗已销毁也无妨
            pass

    # -- 窗口线程 -------------------------------------------------------------
    def _run(self) -> None:
        import win32con
        import win32gui

        self._children_ready = False
        hinst = win32gui.GetModuleHandle(None)
        kit = _win32_module()
        kit.register_class(_CLASS)
        ex_style = (
            win32con.WS_EX_TOPMOST
            | win32con.WS_EX_TOOLWINDOW
            | win32con.WS_EX_NOACTIVATE
            | win32con.WS_EX_LAYERED
        )
        hwnd = win32gui.CreateWindowEx(
            ex_style,
            _CLASS,
            "",
            win32con.WS_POPUP | win32con.WS_BORDER,
            0,
            0,
            _WIDTH,
            _HEIGHT,
            0,
            0,
            hinst,
            None,
        )
        self._hwnd = hwnd
        if self._closed:
            self._hwnd = None
            win32gui.DestroyWindow(hwnd)
            return
        # 先登记再建资源：窗口一显示就会来 WM_PAINT。
        kit._INSTANCES[int(hwnd)] = self
        self._build_children(hwnd)
        self._place(hwnd)
        try:
            win32gui.SetLayeredWindowAttributes(hwnd, 0, 242, win32con.LWA_ALPHA)
        except Exception:  # noqa: BLE001 - 分层失败仍可显示
            pass
        win32gui.ShowWindow(hwnd, win32con.SW_SHOWNOACTIVATE)
        win32gui.PumpMessages()

    def _build_children(self, hwnd) -> None:
        """只建字体。无按钮 / 无定时器 / 无 Esc 轮询（幂等，WM_CREATE 与建窗后各一次）。"""
        if self._children_ready:
            return
        self._children_ready = True
        import win32gui

        kit = _win32_module()
        self._hfont = kit.make_font()
        self._font_owned = bool(self._hfont)
        if not self._hfont:
            self._hfont = win32gui.GetStockObject(_STOCK_GUI_FONT)
        win32gui.InvalidateRect(hwnd, None, True)

    def _place(self, hwnd) -> None:
        import win32api
        import win32con
        import win32gui

        cx = win32api.GetSystemMetrics(win32con.SM_CXSCREEN)
        cy = win32api.GetSystemMetrics(win32con.SM_CYSCREEN)
        x = max(0, cx - _WIDTH - _MARGIN)
        y = max(0, cy - _HEIGHT - _BOTTOM_GAP)
        win32gui.SetWindowPos(
            hwnd,
            win32con.HWND_TOPMOST,
            x,
            y,
            _WIDTH,
            _HEIGHT,
            win32con.SWP_NOACTIVATE | win32con.SWP_SHOWWINDOW,
        )

    def _wnd_proc(self, hwnd, msg, wparam, lparam):
        import win32con
        import win32gui

        if msg == win32con.WM_CREATE:
            self._build_children(hwnd)
            return 0
        if msg == _WM_APP_STATUS:
            win32gui.InvalidateRect(hwnd, None, True)
            return 0
        if msg == win32con.WM_PAINT:
            hdc, ps = win32gui.BeginPaint(hwnd)
            try:
                hfont = self._hfont or win32gui.GetStockObject(_STOCK_GUI_FONT)
                old = win32gui.SelectObject(hdc, hfont) if hfont else None
                try:
                    win32gui.SetBkMode(hdc, win32con.TRANSPARENT)
                    kit = _win32_module()
                    for index, (y, height) in enumerate(zip(_LINES_Y, _LINES_H, strict=True)):
                        text = self._lines[index] if index < len(self._lines) else ""
                        kit.draw_text(hdc, text, (_TEXT_X, y, _TEXT_W, height), (30, 30, 30))
                finally:
                    if old:
                        win32gui.SelectObject(hdc, old)
            except Exception:  # noqa: BLE001 - 画失败最多一帧空白，不能打断消息循环
                pass
            finally:
                win32gui.EndPaint(hwnd, ps)
            return 0
        if msg == win32con.WM_CLOSE:
            win32gui.DestroyWindow(hwnd)
            return 0
        if msg == win32con.WM_DESTROY:
            kit = _win32_module()
            kit._INSTANCES.pop(int(hwnd), None)
            if self._font_owned and self._hfont is not None:
                try:
                    win32gui.DeleteObject(self._hfont)
                except Exception:  # noqa: BLE001 - 句柄已释放也无妨
                    pass
            self._hfont = None
            self._font_owned = False
            win32gui.PostQuitMessage(0)
            return 0
        return win32gui.DefWindowProc(hwnd, msg, wparam, lparam)
