"""M111-S2 负向验证：注入五种破坏，确认 run.log 判据各自真红。

纪律：哨兵自检 / 锚点唯一 / 合法语法精准注入 / 期望失败集按推理补全 /
try-finally 逐字节还原 + md5 核对 / 每组另跑既有测试作元验证。
"""

from __future__ import annotations

import hashlib
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PY = ROOT / ".venv" / "Scripts" / "python.exe"
CLI = ROOT / "src" / "rpa_core" / "cli.py"
RUN_LOG = ROOT / "src" / "rpa_core" / "run_log.py"
NEW_TEST = ROOT / "tests" / "unit" / "test_run_log.py"
BASE_TEST = ROOT / "tests" / "unit" / "test_runtime.py"

RUN_BLOCK = (
    "                with RunLogger(run_dir) as log:\n"
    "                    result = await _await_with_control(run_dir, handle)\n"
    "                    log.status(result.status.value, result.error)"
)
RUN_FLAT = "                result = await _await_with_control(run_dir, handle)"
STATUS_ONLY = (
    "                    result = await _await_with_control(run_dir, handle)\n"
    "                    log.status(result.status.value, result.error)"
)
STATUS_KEEP = "                    result = await _await_with_control(run_dir, handle)"
START_LINE = '        self._write(f"engine start pid:{os.getpid()}")'
END_LINE = '        self._write(f"engine end pid:{os.getpid()}")'
TEE_LINE = (
    "        sys.stderr = self\n"
    '        self._write(f"engine start pid:{os.getpid()}")'
)
TEE_REPLACEMENT = (
    "        sys.stderr = self._original\n"
    '        self._write(f"engine start pid:{os.getpid()}")'
)

ANCHORS = {
    CLI: (RUN_BLOCK, STATUS_ONLY),
    RUN_LOG: (START_LINE, END_LINE, TEE_LINE),
}

CASES = (
    (
        "N1 删 run 路径 logger 接线",
        CLI,
        RUN_BLOCK,
        RUN_FLAT,
        {"test_cli_run_writes_run_log", "test_popen_path_writes_same_shape"},
    ),
    (
        "N2 删 engine start 行",
        RUN_LOG,
        START_LINE,
        "",
        {
            "test_cli_run_writes_run_log",
            "test_popen_path_writes_same_shape",
            "test_run_logger_tees_stderr_and_lifecycle",
        },
    ),
    (
        "N3 删 engine end 行",
        RUN_LOG,
        END_LINE,
        "",
        {
            "test_cli_run_writes_run_log",
            "test_popen_path_writes_same_shape",
            "test_run_logger_tees_stderr_and_lifecycle",
            "test_run_logger_records_unhandled_traceback",
        },
    ),
    (
        "N4 关掉 stderr tee",
        RUN_LOG,
        TEE_LINE,
        TEE_REPLACEMENT,
        {"test_run_logger_tees_stderr_and_lifecycle"},
    ),
    (
        "N5 删 status 结论行",
        CLI,
        STATUS_ONLY,
        STATUS_KEEP,
        {"test_cli_run_writes_run_log"},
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
            assert text.count(anchor) == 1, f"inject anchor not unique: {name}"
            path.write_bytes(text.replace(anchor, replacement, 1).encode("utf-8"))

            rc, output = _pytest(NEW_TEST)
            actual = _failed_names(output)
            if rc == 0:
                print(f"{name}: FALSE GREEN")
                return 1
            if actual != expected:
                print(f"{name}: FAILED SET MISMATCH\n  expected={expected}\n  actual={actual}")
                return 1
            if re.search(r"\b\d+ error", output):
                print(f"{name}: collection/runtime ERROR present")
                return 1

            base_rc, base_output = _pytest(BASE_TEST)
            if base_rc != 0 or _failed_names(base_output):
                print(f"{name}: META CHECK FAILED\n{base_output[-2000:]}")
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
    print("M111-S2 NEGATIVE VERIFICATION PASSED (5/5 exact red, md5 restored)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
