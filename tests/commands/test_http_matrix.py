"""L1 契约矩阵驱动（HTTP 通道）：起本地回环 server → 真发请求 → 断言 outputs 与错误码。

## 为什么这个通道必须真起 server

`http.request` 的可测面全在「请求真的发出去了吗」：方法、请求头、请求体、超时、非 2xx、
响应体解码。打桩（把 `urlopen` 换成假函数）只能证明「我调用了一个函数」，证明不了
「服务端收到了 PUT 和那三个头」——P0 里 HTTP 是给通知/API 集成当地基用的，
错在这里的代价是流程跑通了但对象建错了。

靶子是本机 `ThreadingHTTPServer`（随机端口，127.0.0.1），`{baseUrl}` 在运行时物化，
用例表里没有外网地址、也没有写死端口。四个端点：

| 端点 | 行为 |
|---|---|
| `/ok` | 200 `hello` |
| `/echo` | 200 `<METHOD>|<body>|<X-Test 头>` —— 回显三件，方法/体/头是否真发出去了看这里 |
| `/missing` | 404 `nope` |
| `/slow` | 睡 1s 再 200 —— 给超时用 |

## 与单测的分工

`tests/unit/test_http_executor.py` 走同一个执行器、覆盖同样的四条主路径（它是默认门禁里
常跑的那一份）；本驱动多做的是**用例表 ↔ manifest 的对齐**：参数是否被变体覆盖、枚举值是否
每个都出现过、负路径是否在表里。两份都在，是因为前者守护实现、后者守护用例表不腐烂
（用例表腐烂是「门禁全绿但没人测」的典型死法）。
"""

from __future__ import annotations

import asyncio
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from rpa_core.executors.http import HttpExecutor
from rpa_core.model.command import CommandInvocation
from tests.commands.matrix import (
    check_expect,
    iter_variants,
    materialize_inputs,
    prepare_setup,
)

NAMESPACES = ("http",)


class _Handler(BaseHTTPRequestHandler):
    def _reply(self, status: int, body: bytes) -> None:
        self.send_response(status)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        # HEAD 不写体（Content-Length 仍报真实长度，与真实服务一致）
        if self.command != "HEAD":
            self.wfile.write(body)

    def _handle(self) -> None:
        if self.path.startswith("/slow"):
            time.sleep(1.0)
            return self._reply(200, b"slow")
        if self.path.startswith("/missing"):
            return self._reply(404, b"nope")
        if self.path.startswith("/echo"):
            length = int(self.headers.get("Content-Length") or 0)
            payload = self.rfile.read(length).decode("utf-8") if length else ""
            text = f"{self.command}|{payload}|{self.headers.get('X-Test')}"
            return self._reply(200, text.encode("utf-8"))
        return self._reply(200, b"hello")

    do_GET = _handle
    do_POST = _handle
    do_PUT = _handle
    do_PATCH = _handle
    do_DELETE = _handle
    do_HEAD = _handle

    def log_message(self, *_args):  # 静音，否则每个变体刷两行到 stderr
        pass


@pytest.fixture(scope="module")
def base_url():
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}"
    finally:
        server.shutdown()
        thread.join(timeout=5)


@pytest.mark.parametrize("command, spec, variant", list(iter_variants(*NAMESPACES)))
def test_command_variant(matrix_tmp_dir, base_url, command, spec, variant):
    extra = {"baseUrl": base_url}
    materialized = materialize_inputs(variant, matrix_tmp_dir, extra)
    prepare_setup(materialized.get("setup") or {}, matrix_tmp_dir)

    executor = HttpExecutor()
    invocation = CommandInvocation(
        command_id=command,
        command_version="1.0.0",
        run_id="matrix",
        step_id="step",
        inputs=materialized.get("inputs", {}),
    )
    started = time.perf_counter()
    result = asyncio.run(executor.execute(invocation, asyncio.Event()))
    elapsed_ms = (time.perf_counter() - started) * 1000.0

    problems = check_expect(
        materialized["expect"],
        result=result,
        tmp_dir=matrix_tmp_dir,
        elapsed_ms=elapsed_ms,
    )
    assert not problems, "\n".join(["用例断言失败：", *problems])
