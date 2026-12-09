import sys

from .base import CommandExecutor
from .browser import PlaywrightExecutor
from .clipboard import ClipboardExecutor
from .desktop import DesktopExecutor
from .desktop_auto import AutoDesktopExecutor
from .desktop_image import DesktopImageExecutor
from .http import HttpExecutor
from .ocr import OcrExecutor
from .python_worker import PythonWorkerExecutor
from .registry import ExecutorRegistry
from .system import SystemExecutor

__all__ = [
    "AutoDesktopExecutor",
    "ClipboardExecutor",
    "CommandExecutor",
    "DesktopExecutor",
    "DesktopImageExecutor",
    "ExecutorRegistry",
    "HttpExecutor",
    "OcrExecutor",
    "PlaywrightExecutor",
    "PythonWorkerExecutor",
    "SystemExecutor",
]

# Win32DesktopExecutor仅在Windows上可用
if sys.platform == "win32":
    from .desktop_win32 import Win32DesktopExecutor
    __all__.append("Win32DesktopExecutor")
else:
    # 在非Windows平台上提供一个占位符，避免导入错误
    Win32DesktopExecutor = None
