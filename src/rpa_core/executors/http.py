"""HTTP 请求指令（M130 S2）：标准库 urllib，不引第三方依赖。

用户 Python 不进编排器进程（AGENTS.md #5）——这里只发请求、解析响应，
不 eval 任何用户代码。请求体是普通字符串（字段已是值模型，不做表达式求值）。

超时必须真传给 urlopen：连接/读取共用一个 total 秒数（urllib 的 timeout 语义），
不写「声明了不生效」的假开关。取消时在 executor 层靠 asyncio.to_thread 的
不可取消性兜底：请求发出后等它自然返回，不把连接留在后台。
"""

from __future__ import annotations

import asyncio
import codecs
import urllib.error
import urllib.request
from typing import Any

from rpa_core.model.command import (
    CommandInvocation,
    CommandResult,
    EffectKind,
    EffectRecord,
)
from rpa_core.model.errors import ErrorCode

from .base import CommandExecutor

METHODS = ("GET", "POST", "PUT", "PATCH", "DELETE", "HEAD")
SAVE_MODES = ("variable", "discard")


class HttpExecutor(CommandExecutor):
    async def execute(
        self, invocation: CommandInvocation, cancellation: Any
    ) -> CommandResult:
        if cancellation.is_set():
            return CommandResult(status="cancelled")
        # 字面量分派：`check_error_contract` 按 `command == "<id>"` 切片找分派点，
        # 写成 `if invocation.command_id != ...` 的反向守卫它看不见（会报「找不到分派点」）。
        command = invocation.command_id
        if command == "http.request":
            return await self._request(invocation)
        return CommandResult.failure(
            ErrorCode.COMMAND_NOT_FOUND, f"Unsupported command: {command}"
        )

    async def _request(self, invocation: CommandInvocation) -> CommandResult:
        inputs = invocation.inputs
        url = str(inputs.get("url") or "").strip()
        if not url:
            return CommandResult.failure(ErrorCode.INVALID_INPUT, "url is required")
        method = str(inputs.get("method") or "GET").upper()
        if method not in METHODS:
            return CommandResult.failure(
                ErrorCode.INVALID_INPUT, f"unsupported method: {method}"
            )
        timeout = inputs.get("timeoutSeconds")
        try:
            timeout_s = float(timeout) if timeout is not None else 30.0
        except (TypeError, ValueError):
            return CommandResult.failure(
                ErrorCode.INVALID_INPUT, "timeoutSeconds must be a number"
            )
        if timeout_s <= 0:
            return CommandResult.failure(
                ErrorCode.INVALID_INPUT, "timeoutSeconds must be positive"
            )
        headers = {
            str(k): str(v)
            for k, v in (inputs.get("headers") or {}).items()
            if str(k).strip()
        }
        body = inputs.get("body")
        data = body.encode("utf-8") if body is not None and method != "HEAD" else None
        encoding = str(inputs.get("encoding") or "utf-8")
        # 提前校验，不等请求回来才在 decode 上炸：那时请求已经发出去了（可能已经改到远端），
        # 报的却是一个「字符集不存在」——理由和结果错位。
        try:
            codecs.lookup(encoding)
        except LookupError:
            return CommandResult.failure(
                ErrorCode.INVALID_INPUT, f"unknown encoding: {encoding}"
            )
        fail_on_error = bool(inputs.get("failOnError", False))
        save = str(inputs.get("save") or "variable")
        if save not in SAVE_MODES:
            return CommandResult.failure(
                ErrorCode.INVALID_INPUT, f"save must be one of {SAVE_MODES}"
            )

        request = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            response = await asyncio.wait_for(
                # 必须关键字传 timeout：urlopen 的第二个**位置**参数是 data，
                # 传位置参数会把 float 当请求体发出去（TypeError: memoryview）。
                asyncio.to_thread(urllib.request.urlopen, request, timeout=timeout_s),
                timeout=timeout_s + 1.0,
            )
            raw = await asyncio.to_thread(response.read)
            status = int(response.status)
            text = raw.decode(encoding, errors="replace")
        except TimeoutError:
            return CommandResult.failure(
                ErrorCode.TIMEOUT, f"request timed out after {timeout_s}s"
            )
        except urllib.error.HTTPError as exc:
            raw = exc.read()
            if fail_on_error:
                return CommandResult.failure(
                    ErrorCode.EXECUTOR_FAILED,
                    f"HTTP {exc.code} {exc.reason}",
                    details={"status": exc.code, "body": raw.decode(encoding, errors="replace")},
                )
            status = int(exc.code)
            text = raw.decode(encoding, errors="replace")
        except (urllib.error.URLError, UnicodeError, OSError) as exc:
            return CommandResult.failure(ErrorCode.EXECUTOR_FAILED, str(exc))

        outputs: dict[str, Any] = {"status": status}
        if save == "variable":
            outputs["body"] = text
        return CommandResult.success(
            outputs=outputs,
            effects=[
                EffectRecord.committed(
                    invocation,
                    kind=EffectKind.UNSAFE_WRITE,
                    resource=url,
                    details={"method": method, "status": status, "save": save},
                )
            ],
        )
