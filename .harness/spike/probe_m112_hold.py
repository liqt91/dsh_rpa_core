"""M112 hold 真机探针：短流程跑完后，浮窗应当挂 5 秒倒计时才消失。

抓三张图（0s / 1.5s / 3s）+ 最后确认窗口已收。
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

import win32gui
from PIL import ImageGrab

CLASS = "RpaRuntimeFloat"
OUT = Path(__file__).resolve().parent


def find() -> list[tuple[int, tuple[int, int, int, int]]]:
    hits: list[tuple[int, tuple[int, int, int, int]]] = []

    def cb(hwnd: int, _lparam: object) -> bool:
        if win32gui.GetClassName(hwnd) == CLASS:
            hits.append((hwnd, win32gui.GetWindowRect(hwnd)))
        return True

    win32gui.EnumWindows(cb, None)
    return hits


def main() -> int:
    deadline = time.time() + 25
    hits: list[tuple[int, tuple[int, int, int, int]]] = []
    while time.time() < deadline:
        hits = find()
        if hits:
            break
        time.sleep(0.05)
    if not hits:
        print("NO_WINDOW")
        return 1
    hwnd, rect = hits[0]
    left, top, right, bottom = rect
    print(f"FOUND hwnd={hwnd} rect={rect}")
    for index, gap in enumerate((0.0, 1.5, 1.5), start=1):
        if gap:
            time.sleep(gap)
        still = find()
        box = (left, top, right, bottom)
        ImageGrab.grab(bbox=box).save(OUT / f"m112_hold_shot{index}.png")
        print(f"shot{index}: windows={len(still)}")
    # 倒计时 5 秒 + 余量：再等 3 秒应当已经收窗
    time.sleep(3.0)
    print(f"after_wait windows={len(find())}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
