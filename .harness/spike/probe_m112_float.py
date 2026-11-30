"""M112 真机探针：按类名找运行时浮窗，打印样式并截两张图（间隔 2s 看刷新）。"""

from __future__ import annotations

import sys
import time
from pathlib import Path

import win32gui
from PIL import ImageGrab

CLASS = "RpaRuntimeFloat"
OUT = Path(__file__).resolve().parent


def find() -> list[tuple[int, tuple[int, int, int, int], bool, int]]:
    hits: list[tuple[int, tuple[int, int, int, int], bool, int]] = []

    def cb(hwnd: int, _lparam: object) -> bool:
        if win32gui.GetClassName(hwnd) == CLASS:
            hits.append(
                (
                    hwnd,
                    win32gui.GetWindowRect(hwnd),
                    bool(win32gui.IsWindowVisible(hwnd)),
                    win32gui.GetWindowLong(hwnd, -20),
                )
            )
        return True

    win32gui.EnumWindows(cb, None)
    return hits


def main() -> int:
    deadline = time.time() + 25
    hits: list[tuple[int, tuple[int, int, int, int], bool, int]] = []
    while time.time() < deadline:
        hits = find()
        if hits:
            break
        time.sleep(0.2)
    if not hits:
        print("NO_WINDOW")
        return 1
    hwnd, rect, visible, ex = hits[0]
    print(f"FOUND hwnd={hwnd} rect={rect} visible={visible} exstyle={hex(ex)}")
    print(f"  TOPMOST={bool(ex & 0x8)} TOOLWINDOW={bool(ex & 0x80)} "
          f"NOACTIVATE={bool(ex & 0x08000000)} LAYERED={bool(ex & 0x80000)}")
    left, top, right, bottom = rect
    ImageGrab.grab(bbox=(left, top, right, bottom)).save(OUT / "m112_float_shot1.png")
    print("shot1 saved")
    # 等 2 秒看内容是否刷新（时长那行会变）
    time.sleep(2.0)
    hits2 = find()
    print(f"AFTER_2S windows={len(hits2)}")
    if hits2:
        ImageGrab.grab(bbox=(left, top, right, bottom)).save(OUT / "m112_float_shot2.png")
        print("shot2 saved")
    return 0


if __name__ == "__main__":
    sys.exit(main())
