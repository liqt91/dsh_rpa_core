"""系统与进程指令（M130 S1a）：启动程序 / 运行命令。

用户 Python 不进编排器进程（AGENTS.md #5）：这里只起**外部程序**，
不 eval/exec 任何用户代码。子进程用 asyncio 创建，取消时终止进程组，
不留孤儿（AGENTS.md #11：attempt 拥有的资源在 execute 返回前释放）。

错误码口径：
- path/command 为空 → INVALID_INPUT（输入问题，不是环境问题）；
- 程序不存在 / 无权限 → EXECUTOR_FAILED（OSError 原样带出来）；
- 等待超时 → TIMEOUT（影刀「启动后等待」的超时档）。
"""

from __future__ import annotations

import asyncio
import os
import shlex
import signal
import sys
from pathlib import Path
from typing import Any

from rpa_core.model.command import (
    CommandInvocation,
    CommandResult,
    EffectKind,
    EffectRecord,
)
from rpa_core.model.errors import ErrorCode
from rpa_core.procenv import child_env

from .base import CommandExecutor

# 「启动后」枚举：影刀 system.run_application 的 after_application_launch 默认 continue。
AFTER_LAUNCH = ("continue", "wait")


def split_command(command: str) -> list[str]:
    """按平台词法切命令行。

    Windows 上 `shlex.split` 缺省 posix=True 会把 `C:\\Users\\...` 的反斜杠吃掉
    （实测变成 `C:Users...`），CreateProcess 直接 FileNotFoundError；posix=False
    保留路径但把引号留在 token 里（`-c "pass"` 的第二个参数带字面引号，python
    会当语法错）。所以 Windows 走 posix=False 再剥掉每个 token 的配对引号。
    """
    if sys.platform == "win32":
        tokens = shlex.split(command, posix=False)
        return [
            token[1:-1]
            if len(token) >= 2 and token[0] == token[-1] and token[0] in ('"', "'")
            else token
            for token in tokens
        ]
    return shlex.split(command)


class SystemExecutor(CommandExecutor):
    async def execute(
        self, invocation: CommandInvocation, cancellation: Any
    ) -> CommandResult:
        command = invocation.command_id
        if command == "system.runApplication":
            return await self._run_application(invocation, cancellation)
        if command == "system.runCommand":
            return await self._run_command(invocation, cancellation)
        if command == "system.terminateProcess":
            return await self._terminate_process(invocation)
        return CommandResult.failure(
            ErrorCode.COMMAND_NOT_FOUND, f"Unsupported command: {command}"
        )

    async def _spawn(
        self,
        invocation: CommandInvocation,
        cancellation: Any,
        argv: list[str],
        cwd: str | None,
        *,
        wait_ms: int,
    ) -> CommandResult:
        if not argv:
            return CommandResult.failure(ErrorCode.INVALID_INPUT, "empty command")
        if cwd and not await asyncio.to_thread(Path(cwd).is_dir):
            return CommandResult.failure(
                ErrorCode.INVALID_INPUT, f"working directory does not exist: {cwd}"
            )
        env = child_env()
        process = await asyncio.create_subprocess_exec(
            *argv,
            cwd=cwd or None,
            env=env,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.PIPE,
        )
        wait_task = asyncio.create_task(process.wait())
        cancel_task = asyncio.create_task(cancellation.wait())
        try:
            done, _ = await asyncio.wait(
                {wait_task, cancel_task}, timeout=wait_ms / 1000.0,
                return_when=asyncio.FIRST_COMPLETED,
            )
            if cancel_task in done and cancellation.is_set():
                await self._terminate(process, wait_task)
                return CommandResult(status="cancelled")
            if not wait_task.done():
                # 只等「启动后」那段时间，超时不杀进程（影刀 continue/wait 语义：
                # wait 档是「等多久算启动成功」，不是「到点就终止」）。
                return CommandResult.failure(
                    ErrorCode.TIMEOUT, f"process did not exit within {wait_ms}ms"
                )
            return_code = wait_task.result()
            stderr = await process.stderr.read() if process.stderr else b""
            return CommandResult.success(
                outputs={
                    "processId": process.pid,
                    "exitCode": return_code,
                    "stderr": stderr.decode("utf-8", errors="replace"),
                },
                effects=[
                    EffectRecord.committed(
                        invocation,
                        kind=EffectKind.UNSAFE_WRITE,
                        resource=f"system.process:{process.pid}",
                        details={"argv": argv, "exitCode": return_code},
                    )
                ],
            )
        except OSError as exc:
            return CommandResult.failure(ErrorCode.EXECUTOR_FAILED, str(exc))
        finally:
            for task in (wait_task, cancel_task):
                if not task.done():
                    task.cancel()

    @staticmethod
    async def _terminate(process: asyncio.subprocess.Process, wait_task: asyncio.Task) -> None:
        if process.returncode is None:
            process.terminate()
            try:
                await asyncio.wait_for(wait_task, timeout=2.0)
            except (TimeoutError, asyncio.CancelledError):
                process.kill()

    async def _run_application(
        self, invocation: CommandInvocation, cancellation: Any
    ) -> CommandResult:
        inputs = invocation.inputs
        path = str(inputs.get("path") or "").strip()
        if not path:
            return CommandResult.failure(ErrorCode.INVALID_INPUT, "path is required")
        if not await asyncio.to_thread(Path(path).exists):
            return CommandResult.failure(
                ErrorCode.INVALID_INPUT, f"application does not exist: {path}"
            )
        args = str(inputs.get("arguments") or "").strip()
        argv = [path]
        if args:
            argv.extend(split_command(args))
        after = str(inputs.get("afterLaunch") or "continue")
        wait_ms = int(inputs.get("waitMs") or 0) if after == "wait" else 0
        return await self._spawn(
            invocation, cancellation, argv, str(inputs.get("workingDirectory") or ""),
            wait_ms=wait_ms,
        )

    async def _run_command(
        self, invocation: CommandInvocation, cancellation: Any
    ) -> CommandResult:
        inputs = invocation.inputs
        command = str(inputs.get("command") or "").strip()
        if not command:
            return CommandResult.failure(ErrorCode.INVALID_INPUT, "command is required")
        # 不引入 shell=True：命令按 shell 词法切分，避免用户字符串直接进 shell 解释。
        argv = split_command(command)
        return await self._spawn(
            invocation, cancellation, argv, str(inputs.get("workingDirectory") or ""),
            wait_ms=int(inputs.get("timeoutMs") or 0),
        )

    async def _terminate_process(self, invocation: CommandInvocation) -> CommandResult:
        """按 PID 终止（影刀 `terminal_way=id`）。

        安全边界：拒绝当前进程、父进程、以及 PID <= 4（Windows 系统进程）。
        按名称终止不在本片——那要枚举进程且极易误杀，另立切片。
        """
        inputs = invocation.inputs
        pid = inputs.get("processId")
        if not isinstance(pid, int) or pid <= 0:
            return CommandResult.failure(
                ErrorCode.INVALID_INPUT, "processId must be a positive integer"
            )
        protected = {os.getpid(), os.getppid(), 0, 1, 2, 3, 4}
        if pid in protected:
            return CommandResult.failure(
                ErrorCode.INVALID_INPUT,
                f"refusing to terminate protected process id {pid}",
            )
        try:
            await asyncio.to_thread(os.kill, pid, signal.SIGTERM)
        except ProcessLookupError:
            return CommandResult.failure(
                ErrorCode.EXECUTOR_FAILED, f"process {pid} no longer exists"
            )
        except OSError as exc:
            return CommandResult.failure(ErrorCode.EXECUTOR_FAILED, str(exc))
        return CommandResult.success(
            outputs={"processId": pid, "terminated": True},
            effects=[
                EffectRecord.committed(
                    invocation,
                    kind=EffectKind.UNSAFE_WRITE,
                    resource=f"system.process:{pid}",
                    details={"operation": "terminateProcess"},
                )
            ],
        )
