"""M130 S1：系统进程执行器的契约（真起短命子进程，不联网、不碰用户进程）。

用当前解释器自己当「短命程序」，避免依赖外部命令是否存在（CI 与本机都成立）。
不测「能杀进程」——那片单独做，且必须证明不误杀。
"""

from __future__ import annotations

import asyncio
import sys

from rpa_core.executors.system import SystemExecutor
from rpa_core.model.command import CommandInvocation


def _invocation(command: str, inputs: dict) -> CommandInvocation:
    return CommandInvocation(
        command_id=command,
        command_version="1.0.0",
        run_id="m130-s1",
        step_id="step",
        inputs=inputs,
    )


def _run(coro):
    return asyncio.run(coro)


def test_run_command_captures_exit_code_and_pid():
    result = _run(
        SystemExecutor().execute(
            _invocation("system.runCommand", {
                "command": f'{sys.executable} -c "pass"', "timeoutMs": 5000,
            }),
            asyncio.Event(),
        )
    )
    assert result.status == "success", result.error
    assert result.outputs["exitCode"] == 0
    assert result.outputs["processId"] > 0
    assert result.effects[0].resource == f"system.process:{result.outputs['processId']}"


def test_run_command_nonzero_exit_is_reported_not_errored():
    """退出码是输出而非错误：调用方自己决定是否当成失败。"""
    result = _run(
        SystemExecutor().execute(
            _invocation("system.runCommand", {
                "command": f'{sys.executable} -c "raise SystemExit(7)"', "timeoutMs": 5000,
            }),
            asyncio.Event(),
        )
    )
    assert result.status == "success"
    assert result.outputs["exitCode"] == 7


def test_run_application_path_must_exist():
    result = _run(
        SystemExecutor().execute(
            _invocation("system.runApplication", {"path": "__no_such_program__"}),
            asyncio.Event(),
        )
    )
    assert result.status == "error"
    assert "INVALID_INPUT" in str(result.error)


def test_empty_command_and_bad_cwd_are_rejected():
    executor = SystemExecutor()
    empty = _run(
        executor.execute(
            _invocation("system.runCommand", {"command": "  "}), asyncio.Event()
        )
    )
    assert empty.status == "error"
    assert "INVALID_INPUT" in str(empty.error)
    bad_cwd = _run(
        executor.execute(
            _invocation("system.runCommand", {
                "command": f'{sys.executable} -c "pass"',
                "workingDirectory": "__no_such_dir__",
            }),
            asyncio.Event(),
        )
    )
    assert bad_cwd.status == "error"
    assert "INVALID_INPUT" in str(bad_cwd.error)


def test_unknown_system_command_is_explicit():
    result = _run(
        SystemExecutor().execute(_invocation("system.nope", {}), asyncio.Event())
    )
    assert result.status == "error"
    assert "COMMAND_NOT_FOUND" in str(result.error)


def test_terminate_process_kills_only_the_child_it_started():
    """受控子进程：自己起的进程可以终止，不碰本机其它进程。"""
    import subprocess

    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    try:
        result = _run(
            SystemExecutor().execute(
                _invocation("system.terminateProcess", {"processId": child.pid}),
                asyncio.Event(),
            )
        )
        assert result.status == "success", result.error
        assert result.outputs == {"processId": child.pid, "terminated": True}
        child.wait(timeout=5)
        assert child.returncode is not None
    finally:
        if child.poll() is None:
            child.kill()
            child.wait()


def test_terminate_process_refuses_protected_pids():
    executor = SystemExecutor()
    for pid in (0, 1, 4, -1):
        result = _run(
            executor.execute(
                _invocation("system.terminateProcess", {"processId": pid}), asyncio.Event()
            )
        )
        assert result.status == "error"
        assert "INVALID_INPUT" in str(result.error)


def test_terminate_process_refuses_current_process():
    import os

    result = _run(
        SystemExecutor().execute(
            _invocation("system.terminateProcess", {"processId": os.getpid()}),
            asyncio.Event(),
        )
    )
    assert result.status == "error"
    assert "protected" in str(result.error)
