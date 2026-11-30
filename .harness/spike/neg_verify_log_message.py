"""负向验证：printLog 判据真的会红（每次注入后逐字节还原，md5 对账）。

不用管道（BrokenPipe 会打断还原）；每个注入包 try/finally；开头扫哨兵。
"""

import hashlib
import subprocess
import sys
from pathlib import Path

ROOT = Path(r"D:/Users/Administrator/Documents/代码/rpa_core")
PY = str(ROOT / ".venv" / "Scripts" / "python.exe")
NODE = "node"
SENTINEL = "__NEG_INJECT_MARK__"


def md5(path: Path) -> str:
    return hashlib.md5(path.read_bytes()).hexdigest()


def patch(path: Path, old: str, new: str) -> None:
    text = path.read_text(encoding="utf-8")
    assert text.count(old) == 1, f"锚点命中 {text.count(old)} 次：{path.name}: {old[:60]!r}"
    path.write_bytes(text.replace(old, new).encode("utf-8"))


def run(*args: str) -> str:
    proc = subprocess.run(args, cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace")
    return (proc.stdout or "") + (proc.stderr or "")


ORCH = ROOT / "src/rpa_core/runtime/orchestrator.py"
MANIFEST = ROOT / "commands/data/log.json"
MAIN = ROOT / "apps/editor/gui/src/main.js"
CSS = ROOT / "apps/editor/gui/src/style.css"
PYTEST_CASE = "tests/unit/test_log_message_event.py"

CASES = [
    (
        "后端：拿掉 x-log 分支（不发事件）",
        ORCH,
        "        log_spec = manifest.x_log if manifest is not None else None\n",
        "        log_spec = None  # __NEG_INJECT_MARK__\n",
        "pytest",
        "FAILED tests/unit/test_log_message_event.py::test_declared_command_emits_log_message_before_step_completed",
        "FAILED",
    ),
    (
        "后端：正文不再要求字符串",
        ORCH,
        "            if isinstance(log_text, str):\n",
        "            if log_text is not None:  # __NEG_INJECT_MARK__\n",
        "pytest",
        "FAILED tests/unit/test_log_message_event.py::test_non_text_message_is_not_emitted",
        "FAILED",
    ),
    (
        "后端：级别缺省改成 debug",
        ORCH,
        '"level": log_level if isinstance(log_level, str) and log_level else "info",',
        '"level": log_level if isinstance(log_level, str) and log_level else "debug",  # __NEG_INJECT_MARK__',
        "pytest",
        "FAILED tests/unit/test_log_message_event.py::test_missing_level_falls_back_to_info",
        "FAILED",
    ),
    (
        "manifest：删掉 x-log 声明（JSON 仍合法）",
        MANIFEST,
        '  "x-log": {"message": "message", "level": "level"},\n',
        "",
        "pytest",
        "FAILED tests/unit/test_log_message_event.py::test_real_data_log_manifest_declares_x_log",
        "FAILED",
    ),
    (
        "前端：删掉正文分支",
        MAIN,
        "    case 'logMessage':\n      return String(p.message ?? '')\n",
        "",
        "node",
        "FAIL 运行日志：打印日志一行显示正文与级别",
        "FAILED",
    ),
    (
        "前端：删掉中文类型名",
        MAIN,
        "  logMessage: '打印日志',\n",
        "",
        "node",
        "FAIL 运行日志：打印日志一行显示正文与级别",
        "FAILED",
    ),
    (
        "前端：删掉 warn 着色分支",
        MAIN,
        "    if (level === 'warn') return ' logMessage warn'\n",
        "",
        "node",
        "FAIL 运行日志：打印日志一行显示正文与级别",
        "FAILED",
    ),
    (
        "样式：删掉正文提亮规则",
        CSS,
        ".runLog .ev.logMessage .body { color: var(--text); }\n",
        "",
        "node",
        "FAIL 运行日志：打印日志一行显示正文与级别",
        "FAILED",
    ),
]


def main() -> int:
    for path in (ORCH, MANIFEST, MAIN, CSS):
        if SENTINEL in path.read_text(encoding="utf-8"):
            print(f"[abort] {path.name} 里有残留哨兵，先还原再跑")
            return 2
    baseline = {path: md5(path) for path in (ORCH, MANIFEST, MAIN, CSS)}
    results = []
    for name, path, old, new, runner, needle, verdict in CASES:
        original = path.read_bytes()
        try:
            patch(path, old, new)
            if runner == "pytest":
                out = run(PY, "-m", "pytest", PYTEST_CASE, "-q", "-p", "no:cacheprovider")
            else:
                out = run(NODE, "scripts/check_editor_bottom_dock.mjs")
            hit = needle in out
            # 期望红：输出里必须真的出现失败标记 —— 否则「命令根本没跑」也会被 needle 命中
            assert verdict in out, f"注入后没有失败标记：{name}"
            results.append((name, hit, out.strip().splitlines()[-1] if out.strip() else ""))
        finally:
            path.write_bytes(original)
        assert md5(path) == baseline[path], f"{path.name} 没还原"
    print()
    bad = 0
    for name, hit, tail in results:
        print(f"{'HIT ' if hit else 'MISS'} {name}  ←  {tail}")
        bad += 0 if hit else 1
    for path, digest in baseline.items():
        assert md5(path) == digest, f"{path} 基线漂移"
    print(f"\nNEGATIVE CHECK {'PASSED' if not bad else 'FAILED'} ({len(results) - bad}/{len(results)})")
    return 0 if not bad else 1


if __name__ == "__main__":
    sys.exit(main())
