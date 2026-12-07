"""M111-S2：run.log 落盘判据。

两条启动路径（CLI 直跑 / GUI 的 Popen）最终都进 `cli.py run`，所以判据成对：
各自落盘 + 规范化后形状相等。只测一条会漏掉「改了一条另一条没跟上」。
"""

import io
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

from rpa_core.run_log import RunLogger

ROOT = Path(__file__).resolve().parents[2]
# 子解释器默认走项目 venv；启动器受限的本机可显式指定，不改变生产启动路径。
PY = Path(os.environ.get("RPA_TEST_PYTHON") or ROOT / ".venv" / "Scripts" / "python.exe")


def _workflow(tmp_path: Path) -> Path:
    path = tmp_path / "workflow.json"
    path.write_text(
        json.dumps(
            {
                "id": "run-log-test",
                "name": "run-log-test",
                "root": {
                    "type": "action",
                    "id": "step",
                    "command": "data.setVar",
                    "with": {"varName": "x", "value": "hello"},
                },
            }
        ),
        encoding="utf-8",
    )
    return path


def _argv(workflow: Path, artifacts: Path) -> list[str]:
    return [
        str(PY),
        "-m",
        "rpa_core.cli",
        "run",
        str(workflow),
        "--artifacts",
        str(artifacts),
    ]


def _shape(log_text: str) -> list[str]:
    """去掉时间戳与 pid，只留结构：证明两条路径产出同构。"""
    rows = []
    for line in log_text.splitlines():
        body = line.split(" ", 1)[1] if " " in line else line
        rows.append(re.sub(r"pid:\d+", "pid:<pid>", body))
    return rows


def test_cli_run_writes_run_log(tmp_path):
    workflow = _workflow(tmp_path)
    artifacts = tmp_path / "cli-artifacts"
    proc = subprocess.run(
        _argv(workflow, artifacts), capture_output=True, text=True, encoding="utf-8"
    )
    assert proc.returncode == 0, proc.stderr
    first = json.loads(proc.stdout.splitlines()[0])
    log = (artifacts / first["run_id"] / "run.log").read_text(encoding="utf-8")
    assert "engine start pid:" in log
    assert "engine end pid:" in log
    assert "run status: succeeded" in log
    # stdout 是 JSON 协议，run.log 的内容不能漏进去
    assert "engine start" not in proc.stdout


def test_popen_path_writes_same_shape(tmp_path):
    """模拟 apps/editor/api.py 的 Popen + 双 PIPE 启动方式。"""
    workflow = _workflow(tmp_path)
    shapes = []
    for name in ("direct", "popen"):
        artifacts = tmp_path / f"artifacts-{name}"
        argv = _argv(workflow, artifacts)
        if name == "direct":
            proc = subprocess.run(
                argv, capture_output=True, text=True, encoding="utf-8"
            )
            stdout = proc.stdout
            assert proc.returncode == 0, proc.stderr
        else:
            child = subprocess.Popen(
                argv,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
            )
            stdout, _stderr = child.communicate()
            assert child.returncode == 0, _stderr
        run_id = json.loads(stdout.splitlines()[0])["run_id"]
        log = (artifacts / run_id / "run.log").read_text(encoding="utf-8")
        shapes.append(_shape(log))
    assert shapes[0] == shapes[1]
    assert shapes[0][0].startswith("engine start pid:")
    assert shapes[0][-1].startswith("engine end pid:")


def test_run_logger_tees_stderr_and_lifecycle(tmp_path):
    original = sys.stderr
    buffer = io.StringIO()
    try:
        sys.stderr = buffer
        with RunLogger(tmp_path):
            print("boom-line", file=sys.stderr)
    finally:
        sys.stderr = original
    assert "boom-line" in buffer.getvalue()
    log = (tmp_path / "run.log").read_text(encoding="utf-8")
    assert "stderr: boom-line" in log
    assert "engine start pid:" in log
    assert "engine end pid:" in log


def test_run_logger_records_unhandled_traceback(tmp_path):
    with pytest.raises(RuntimeError, match="kaboom"):
        with RunLogger(tmp_path):
            raise RuntimeError("kaboom")
    log = (tmp_path / "run.log").read_text(encoding="utf-8")
    assert "stderr: unhandled exception" in log
    assert "RuntimeError: kaboom" in log
    assert "engine end pid:" in log


def test_run_logger_status_with_error(tmp_path):
    with RunLogger(tmp_path) as log:
        log.status("failed", {"code": "TIMEOUT", "message": "step timed out"})
    log = (tmp_path / "run.log").read_text(encoding="utf-8")
    assert "run status: failed error: TIMEOUT: step timed out" in log
