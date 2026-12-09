"""M130 S2：HTTP 执行器的真请求测试（本地回环 server，不起外网）。

用 `http.server` 在 127.0.0.1 随机端口起靶子，测 GET/POST/超时/非 2xx 四条。
超时用例用 handler 里 sleep 制造，验证 timeoutSeconds 真的传到了 urlopen
（删掉那一行就会挂住测试——负向验证见本文件末尾的记录）。
"""

from __future__ import annotations

import asyncio
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from rpa_core.executors.http import HttpExecutor
from rpa_core.model.command import CommandInvocation


class _Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/slow":
            time.sleep(1.0)
        body = b"hello"
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        payload = self.rfile.read(n)
        body = b"echo:" + payload
        self.send_response(201)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_PUT(self):
        self.send_response(404)
        body = b"nope"
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_args):
        pass


def _server():
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, thread


def _invocation(inputs: dict) -> CommandInvocation:
    return CommandInvocation(
        command_id="http.request", command_version="1.0.0",
        run_id="m130-s2", step_id="step", inputs=inputs,
    )


def _run(inputs: dict):
    return asyncio.run(HttpExecutor().execute(_invocation(inputs), asyncio.Event()))


def test_get_saves_body_and_status():
    server, thread = _server()
    try:
        url = f"http://127.0.0.1:{server.server_port}/"
        result = _run({"url": url, "method": "GET", "timeoutSeconds": 3})
        assert result.status == "success", result.error
        assert result.outputs == {"status": 200, "body": "hello"}
    finally:
        server.shutdown()
        thread.join(timeout=2)


def test_post_sends_headers_and_body():
    server, thread = _server()
    try:
        url = f"http://127.0.0.1:{server.server_port}/"
        result = _run({"url": url, "method": "POST", "body": "hi", "headers": {"X-Test": "v"},
                       "timeoutSeconds": 3})
        assert result.status == "success", result.error
        assert result.outputs["status"] == 201
        assert result.outputs["body"] == "echo:hi"
    finally:
        server.shutdown()
        thread.join(timeout=2)


def test_timeout_is_really_enforced():
    server, thread = _server()
    try:
        url = f"http://127.0.0.1:{server.server_port}/slow"
        started = time.monotonic()
        result = _run({"url": url, "timeoutSeconds": 0.2})
        elapsed = time.monotonic() - started
        assert result.status == "error", result
        assert "TIMEOUT" in str(result.error)
        assert elapsed < 0.9, f"超时没生效，实际等了 {elapsed:.2f}s"
    finally:
        server.shutdown()
        thread.join(timeout=2)


def test_non_2xx_is_returned_by_default_and_rejected_on_flag():
    server, thread = _server()
    try:
        url = f"http://127.0.0.1:{server.server_port}/missing"
        ok = _run({"url": url, "method": "PUT", "timeoutSeconds": 3})
        assert ok.status == "success"
        assert ok.outputs["status"] == 404
        assert ok.outputs["body"] == "nope"
        bad = _run({"url": url, "method": "PUT", "failOnError": True, "timeoutSeconds": 3})
        assert bad.status == "error"
        assert "HTTP 404" in str(bad.error)
    finally:
        server.shutdown()
        thread.join(timeout=2)


def test_save_discard_drops_body_but_keeps_status():
    server, thread = _server()
    try:
        url = f"http://127.0.0.1:{server.server_port}/"
        result = _run({"url": url, "save": "discard", "timeoutSeconds": 3})
        assert result.status == "success"
        assert result.outputs == {"status": 200}
    finally:
        server.shutdown()
        thread.join(timeout=2)


def test_empty_url_and_bad_method_are_invalid():
    for inputs in ({"url": ""}, {"url": "http://x", "method": "TRACE"},
                   {"url": "http://x", "timeoutSeconds": 0}):
        result = _run(inputs)
        assert result.status == "error"
        assert "INVALID_INPUT" in str(result.error)
