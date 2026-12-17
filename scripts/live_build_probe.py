"""真实浏览器现场搭建探针：把 BuildController 经 LiveBrowser 接到真实标签页（S3 适配器）。

流程：本地 127.0.0.1 测试页 → 扩展通道新建独立标签页（结束即关，不碰既有标签页）
→ 一次范围授权 → open/input/click/read/screenshot → 汇总脱敏证据到 _sandbox。

约束：
- 不访问外部站点；全部动作只落在新建标签页（显式 tabId）。
- 证据只留脱敏 URL（query 丢弃）与截图字节数，不含原始 dataUrl / token。
- 扩展通道离线、元素/预检失败如实非 0 退出并打印错误码，不冒充通过。
"""

from __future__ import annotations

import argparse
import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from rpa_core.ai_assist import (  # noqa: E402
    BuildController,
    BuildError,
    BuildGrant,
    BuildStep,
    LiveBrowser,
    RunScope,
)
from rpa_core.extension_exec import ExtensionChannelError, ExtensionExecClient  # noqa: E402

ELEMENTS = {
    "搜索框": {"selector": {"css": "#kw"}},
    "查询按钮": {"selector": {"css": "#go"}},
    "结果列表": {"selector": {"css": ".row"}},
}


class _PageHandler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:  # noqa: N802 - http.server 接口
        parsed = urlparse(self.path)
        if parsed.path == "/result":
            kw = (parse_qs(parsed.query).get("kw") or [""])[0]
            body = (
                "<!doctype html><meta charset='utf-8'><title>结果</title>"
                f"<div id='rows'><p class='row'>{kw} 结果一</p>"
                f"<p class='row'>{kw} 结果二</p></div>"
            )
        else:
            body = (
                "<!doctype html><meta charset='utf-8'><title>首页</title>"
                "<input id='kw' placeholder='搜索'>"
                "<button id='go' onclick=\"location.href='/result?kw='"
                "+encodeURIComponent(document.getElementById('kw').value)\">查询</button>"
            )
        data = body.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args) -> None:  # 不把访问日志打到 stdout
        return


def _reader(name: str):
    return ELEMENTS.get(name)


def main() -> int:
    parser = argparse.ArgumentParser(description="真实浏览器 LiveBrowser 搭建探针")
    parser.add_argument("--out", default="_sandbox/live-build-probe.json")
    parser.add_argument("--timeout", type=float, default=15.0)
    args = parser.parse_args()

    client = ExtensionExecClient()
    status = client.status()
    if not status.get("online"):
        print(json.dumps({"ok": False, "error": "CHANNEL_OFFLINE"}, ensure_ascii=False))
        return 1

    server = ThreadingHTTPServer(("127.0.0.1", 0), _PageHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    origin = f"http://127.0.0.1:{server.server_port}"

    tab_id: int | None = None
    try:
        created = client.submit(
            "tabs.create", {"url": "about:blank", "active": True}, timeout_seconds=args.timeout,
        )
        tab_id = int(created["tabId"])
        browser = LiveBrowser(
            client, tab_id=tab_id, element_reader=_reader, timeout_seconds=args.timeout,
        )
        grant = BuildGrant(
            allowed_origins=[origin],
            allowed_actions={"open", "click", "input", "read", "screenshot"},
            max_actions=10,
            max_seconds=60,
            confirmed=True,
        )
        scope = RunScope(session_id="live-build-probe", tab_id=tab_id, allowed_origins=[origin])
        controller = BuildController(grant, scope, browser, flow_name="现场搭建探针")
        result = controller.run([
            BuildStep(action="open", url=origin + "/?token=demo-secret"),
            BuildStep(action="input", element="搜索框", text="hello", expected_after=origin + "/"),
            BuildStep(action="click", element="查询按钮", expected_after=origin + "/result"),
            BuildStep(action="read", element="结果列表"),
            BuildStep(action="screenshot"),
        ])
        evidence = controller.evidence
        report = {
            "ok": True,
            "session_id": scope.session_id,
            "tab_id": tab_id,
            "page_id": browser.page_id,
            "snapshot_id": browser.snapshot_id,
            "status": result.status,
            "actions_used": result.actions_used,
            "confirmation_count": result.confirmation_count,
            "rows": result.outputs[0],
            "screenshot": result.outputs[1],
            "screenshot_data_url_prefix": (browser.last_screenshot or "")[:30],
            "evidence": [e.model_dump(mode="json") for e in evidence.entries],
            "summary": evidence.summary(),
        }
        dumped = json.dumps(report, ensure_ascii=False)
        if "demo-secret" in dumped:
            print(json.dumps({"ok": False, "error": "EVIDENCE_LEAKED_QUERY"}, ensure_ascii=False))
            return 2
        out_path = ROOT / args.out
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(dumped + "\n", encoding="utf-8")
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0
    except BuildError as exc:
        print(json.dumps({"ok": False, "error": exc.code}, ensure_ascii=False))
        return 2
    except ExtensionChannelError as exc:
        print(json.dumps({"ok": False, "error": exc.code, "message": str(exc)}, ensure_ascii=False))
        return 1
    finally:
        if tab_id is not None:
            try:
                client.submit("tabs.close", {"tabId": tab_id}, timeout_seconds=5.0)
            except Exception:  # noqa: BLE001 - 清理标签页失败不覆盖主结果
                pass
        server.shutdown()
        server.server_close()


if __name__ == "__main__":
    sys.exit(main())
