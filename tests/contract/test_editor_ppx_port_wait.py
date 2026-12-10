"""ppx 端口等待补丁脚本的契约：幂等、只认预期默认值、不误伤函数体。

真机事故：上游 30s 兜底在 HDD 冷启动（26~30s）时必抛「端口 5173 超时」。
脚本会在 `ppx update` 后重新补上 180s；这里用假 dev.py 证明它补得准、补得稳。
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
TOOL = ROOT / "apps" / "editor" / "tools" / "ensure_ppx_port_wait.py"

UPSTREAM = '''\
import socket
import subprocess
import time


def _wait_for_port(port: int, process: subprocess.Popen[bytes], timeout: float = 30.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError("前端开发服务提前退出")
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.2):
                return
        except OSError:
            time.sleep(0.1)
    raise TimeoutError(f"等待前端开发服务端口 {port} 超时")
'''


@pytest.fixture(scope="module")
def tool():
    spec = importlib.util.spec_from_file_location("ensure_ppx_port_wait", TOOL)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_patch_is_idempotent_and_keeps_the_fast_fail(tool):
    first, state = tool.patch_source(UPSTREAM)
    assert state == "patched"
    assert tool.default_timeout(first) == 180.0
    # 子进程提前退出的即时失败不能被兜底等待顺手删掉。
    assert 'raise RuntimeError("前端开发服务提前退出")' in first
    assert "timeout=0.2" in first  # socket 轮询是函数体里的数字，不能跟着改

    second, state = tool.patch_source(first)
    assert state == "already"
    assert second == first


def test_unexpected_default_is_refused_instead_of_guessed(tool):
    source = UPSTREAM.replace("timeout: float = 30.0", "timeout: float = 45.0")
    unchanged, state = tool.patch_source(source)
    assert state == "unexpected"
    assert unchanged == source


def test_missing_signature_is_a_hard_failure(tool):
    with pytest.raises(ValueError, match="找不到"):
        tool.patch_source("def _wait_for_port(): pass\n")


def test_check_mode_never_writes(tool, tmp_path):
    target = tmp_path / "dev.py"
    target.write_bytes(UPSTREAM.encode("utf-8"))
    before = target.read_bytes()
    assert tool.patch_file(target, apply=False) == "patched"
    assert target.read_bytes() == before
    assert tool.patch_file(target) == "patched"
    assert tool.default_timeout(target.read_text(encoding="utf-8")) == 180.0
    assert b"\r\n" not in target.read_bytes()
