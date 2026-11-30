"""M111-S1 负向验证：注入四种破坏，确认新判据各自真红。

纪律（来自仓库铁律）：
- 探针起手扫哨兵：任一锚点 count != 1 直接硬失败（防上次注入没还原）。
- 注入是**合法语法的精准放宽**，不是塞注释/坏字符。
- 期望失败集按推理补全，断言「实际红 == 期望红」，且不照抄实际。
- 每个注入另跑一组既有测试作元验证：它们必须绿 ⇒ 红是新判据报的，
  不是系统整体崩掉。
- try/finally 逐字节还原 + md5 核对；不删文件（删除守卫按 turn 累计）。
"""

from __future__ import annotations

import hashlib
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PY = ROOT / ".venv" / "Scripts" / "python.exe"
ORCH = ROOT / "src" / "rpa_core" / "runtime" / "orchestrator.py"
EVENTS = ROOT / "src" / "rpa_core" / "runtime" / "events.py"
NEW_TEST = ROOT / "tests" / "unit" / "test_event_input_summary.py"
BASE_TEST = ROOT / "tests" / "unit" / "test_runtime.py"

INPUTS_LINE = '                "inputs": summarize_inputs(command_inputs),'
DURATION_LINE = (
    '                "durationMs": max(0, int((time.monotonic() - step_started_at) * 1000)),'
)
SENSITIVE_LINE = "    if _SENSITIVE_KEY.search(key):"
LARGE_LINE = "        if len(value) > _MAX_SCALAR_CHARS:"

ANCHORS = {
    ORCH: (INPUTS_LINE, DURATION_LINE),
    EVENTS: (SENSITIVE_LINE, LARGE_LINE),
}

CASES = (
    (
        "N1 删除 stepStarted.inputs",
        ORCH,
        INPUTS_LINE,
        "",
        {
            "test_step_events_carry_input_summary_and_duration",
            "test_large_input_summary_never_leaks_payload",
        },
    ),
    (
        "N2 删除 stepCompleted.durationMs",
        ORCH,
        DURATION_LINE,
        "",
        {"test_step_events_carry_input_summary_and_duration"},
    ),
    (
        "N3 关掉敏感键打码",
        EVENTS,
        SENSITIVE_LINE,
        "    if False:",
        {
            "test_summarize_inputs_scalars_and_sensitive_keys",
            "test_summarize_inputs_nested_dict_keeps_structure",
        },
    ),
    (
        "N4 放大长字符串阈值（原文泄漏）",
        EVENTS,
        LARGE_LINE,
        "        if len(value) > 1000000:",
        {
            "test_summarize_inputs_large_values_drop_payload",
            "test_large_input_summary_never_leaks_payload",
        },
    ),
)


def _md5(path: Path) -> str:
    return hashlib.md5(path.read_bytes()).hexdigest()


def _check_anchors() -> None:
    for path, lines in ANCHORS.items():
        text = path.read_text(encoding="utf-8")
        for line in lines:
            count = text.count(line)
            if count != 1:
                raise SystemExit(
                    f"DIRTY STATE: anchor count={count} (expected 1) in {path.name}: {line!r}"
                )


def _pytest(target: Path) -> tuple[int, str]:
    proc = subprocess.run(
        [str(PY), "-m", "pytest", str(target), "-q"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    return proc.returncode, proc.stdout + proc.stderr


def _failed_names(output: str) -> set[str]:
    return set(re.findall(r"^FAILED\s+\S+::(\w+)", output, re.MULTILINE))


def main() -> int:
    _check_anchors()
    originals = {path: path.read_bytes() for path in ANCHORS}
    before_md5 = {path: _md5(path) for path in ANCHORS}

    try:
        for name, path, anchor, replacement, expected in CASES:
            text = originals[path].decode("utf-8")
            assert text.count(anchor + "\n") == 1, f"inject anchor not unique: {name}"
            path.write_bytes(text.replace(anchor + "\n", replacement + "\n", 1).encode("utf-8"))

            rc, output = _pytest(NEW_TEST)
            actual = _failed_names(output)
            if rc == 0:
                print(f"{name}: FALSE GREEN (new tests all passed)")
                return 1
            if actual != expected:
                print(f"{name}: FAILED SET MISMATCH\n  expected={expected}\n  actual={actual}")
                return 1
            if re.search(r"\b\d+ error", output):
                print(f"{name}: collection/runtime ERROR present (not a clean assertion red)")
                return 1

            base_rc, base_output = _pytest(BASE_TEST)
            if base_rc != 0 or _failed_names(base_output):
                print(f"{name}: META CHECK FAILED (existing test went red)\n{base_output[-2000:]}")
                return 1
            print(f"{name}: red set exact ({len(actual)}), meta check green")

            path.write_bytes(originals[path])
    finally:
        for path, data in originals.items():
            path.write_bytes(data)

    after_md5 = {path: _md5(path) for path in ANCHORS}
    if before_md5 != after_md5:
        print(f"MD5 RESTORE MISMATCH\n  before={before_md5}\n  after={after_md5}")
        return 1
    print("M111-S1 NEGATIVE VERIFICATION PASSED (4/4 exact red, md5 restored)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
