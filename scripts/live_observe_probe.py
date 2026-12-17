"""真机运行观察探针：验证横幅按 tabId 定向 + 截图绑定目标标签页（S3 观察欠账）。

两段证据，均在在线扩展通道 + 本地 127.0.0.1 测试页上进行，结束关闭自建标签页：
1. 横幅：对后台标签页 A 发一条带 opMeta 的长命令，命令在飞时页 A 出现
   `#rpa-operation-hint` 且文案含流程/节点/元素/会话；前台标签页 B 无横幅；命令结束后 A 清除。
2. 截图：B 在前台时按 tabId 截 A（红页）→ 中心像素应为红；截 B（蓝页）→ 中心像素应为蓝；
   并回读活跃标签，确认未把前台抢到 A（若走 CDP 定向则 B 保持前台）。
"""

from __future__ import annotations

import argparse
import base64
import json
import struct
import sys
import threading
import time
import zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from rpa_core.extension_exec import ExtensionChannelError, ExtensionExecClient  # noqa: E402

PAGE_A = (
    "<!doctype html><meta charset='utf-8'><title>A</title>"
    "<style>html,body{margin:0;height:100%;background:rgb(220,40,40)}</style>"
    "<div>PAGE A</div>"
    "<button id='noop' onclick='window.__noopClicks=(window.__noopClicks||0)+1'>noop</button>"
)
PAGE_B = (
    "<!doctype html><meta charset='utf-8'><title>B</title>"
    "<style>html,body{margin:0;height:100%;background:rgb(40,40,220)}</style>"
    "<div>PAGE B</div>"
)
# 观测方式：命令执行会刷新横幅文案，因此不在命令之间查询横幅，而是在页面里预先挂
# MutationObserver 记录 #rpa-operation-hint 的全部变化，之后回放日志——
# 这样「横幅是否出现、文案是否含元数据、是否只落在目标页、结束后是否清除」都有据可查。
OBSERVER_SCRIPT = (
    "window.__bannerLog = window.__bannerLog || [];"
    "if (!window.__bannerObserver) {"
    "  window.__bannerObserver = new MutationObserver(() => {"
    "    const el = document.getElementById('rpa-operation-hint');"
    "    window.__bannerLog.push({ text: el ? el.textContent : '' });"
    "  });"
    "  window.__bannerObserver.observe(document.documentElement,"
    "    { childList: true, subtree: true, characterData: true });"
    "}"
    "return 'armed';"
)
READ_LOG_SCRIPT = "return window.__bannerLog || [];"
NOOP_CLICK_SCRIPT = "return window.__noopClicks || 0;"


class _PageHandler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:  # noqa: N802 - http.server 接口
        body = PAGE_B if self.path.startswith("/b") else PAGE_A
        data = body.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args) -> None:
        return


def png_center_rgb(data_url: str) -> tuple[int, int, int]:
    """解码 PNG dataURL 的中心像素（只支持 8-bit truecolor / truecolor+alpha）。"""
    raw = base64.b64decode(data_url.split(",", 1)[1])
    if raw[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError("not a PNG")
    pos = 8
    idat = bytearray()
    width = height = bit_depth = color_type = 0
    while pos < len(raw):
        length = struct.unpack(">I", raw[pos:pos + 4])[0]
        ctype = raw[pos + 4:pos + 8]
        chunk = raw[pos + 8:pos + 8 + length]
        pos += 12 + length
        if ctype == b"IHDR":
            width, height, bit_depth, color_type = struct.unpack(">IIBB", chunk[:10])
        elif ctype == b"IDAT":
            idat += chunk
        elif ctype == b"IEND":
            break
    if bit_depth != 8 or color_type not in (2, 6):
        raise ValueError(f"unsupported PNG format {bit_depth}/{color_type}")
    bpp = 3 if color_type == 2 else 4
    stride = width * bpp
    stream = zlib.decompress(bytes(idat))
    prev = bytearray(stride)
    target_row: bytearray | None = None
    offset = 0
    mid = height // 2
    for y in range(height):
        filter_type = stream[offset]
        offset += 1
        line = bytearray(stream[offset:offset + stride])
        offset += stride
        for x in range(stride):
            left = line[x - bpp] if x >= bpp else 0
            up = prev[x]
            up_left = prev[x - bpp] if x >= bpp else 0
            if filter_type == 1:
                line[x] = (line[x] + left) & 255
            elif filter_type == 2:
                line[x] = (line[x] + up) & 255
            elif filter_type == 3:
                line[x] = (line[x] + ((left + up) >> 1)) & 255
            elif filter_type == 4:
                p = left + up - up_left
                pa, pb, pc = abs(p - left), abs(p - up), abs(p - up_left)
                pred = left if (pa <= pb and pa <= pc) else (up if pb <= pc else up_left)
                line[x] = (line[x] + pred) & 255
        prev = line
        if y == mid:
            target_row = line
    assert target_row is not None
    x0 = (width // 2) * bpp
    return target_row[x0], target_row[x0 + 1], target_row[x0 + 2]


def _eval(client: ExtensionExecClient, tab_id: int, script: str) -> object:
    payload = client.submit(
        "page.eval", {"tabId": tab_id, "script": script}, timeout_seconds=10.0,
    )
    return payload.get("result")


def _active_tab_ids(client: ExtensionExecClient) -> list[int]:
    payload = client.submit("tabs.list", {}, timeout_seconds=10.0)
    return [
        int(tab["id"])
        for tab in payload.get("tabs", [])
        if tab.get("active") and tab.get("focusedWindow")
    ]


def main() -> int:
    parser = argparse.ArgumentParser(description="横幅/截图真机定向观察探针")
    parser.add_argument("--out", default="_sandbox/live-observe-probe.json")
    args = parser.parse_args()

    obs = ExtensionExecClient()
    status = obs.status()
    if not status.get("online"):
        print(json.dumps({"ok": False, "error": "CHANNEL_OFFLINE"}, ensure_ascii=False))
        return 1
    caller = ExtensionExecClient()
    caller.op_meta = {
        "flow": "现场横幅核对",
        "node": "节点甲",
        "element": "搜索框",
        "session": "live-banner",
    }

    server = ThreadingHTTPServer(("127.0.0.1", 0), _PageHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    origin = f"http://127.0.0.1:{server.server_port}"
    tab_a = tab_b = None
    try:
        tab_a = int(obs.submit(
            "tabs.create", {"url": "about:blank", "active": True}, timeout_seconds=10.0,
        )["tabId"])
        tab_b = int(obs.submit(
            "tabs.create", {"url": "about:blank", "active": True}, timeout_seconds=10.0,
        )["tabId"])
        obs.submit("tabs.navigate", {"tabId": tab_a, "url": origin + "/a"}, timeout_seconds=15.0)
        obs.submit("tabs.navigate", {"tabId": tab_b, "url": origin + "/b"}, timeout_seconds=15.0)
        obs.submit("tabs.activate", {"tabId": tab_b}, timeout_seconds=10.0)
        time.sleep(0.6)  # 等内容脚本注入（document_idle）

        # --- 1. 横幅定向：先挂 MutationObserver 记录横幅变更，再执行带 opMeta 的点击 ---
        _eval(obs, tab_a, OBSERVER_SCRIPT)
        _eval(obs, tab_b, OBSERVER_SCRIPT)
        click = caller.submit(
            "page.call", {"tabId": tab_a, "selector": "#noop", "method": "click", "args": {}},
            timeout_seconds=10.0,
        )
        time.sleep(0.3)
        noop_clicks = _eval(obs, tab_a, NOOP_CLICK_SCRIPT)
        logs_a = _eval(obs, tab_a, READ_LOG_SCRIPT) or []
        logs_b = _eval(obs, tab_b, READ_LOG_SCRIPT) or []
        texts_a = [str(entry.get("text", "")) for entry in logs_a]
        texts_b = [str(entry.get("text", "")) for entry in logs_b]
        banner_text = next((t for t in texts_a if "流程:现场横幅核对" in t), "")
        meta_index = texts_a.index(banner_text) if banner_text else -1
        cleaned_after = bool(banner_text) and any(t == "" for t in texts_a[meta_index + 1:])

        # --- 2. 截图绑定（B 在前台，按 tabId 截 A） ---
        shot_a = obs.submit(
            "screenshot", {"tabId": tab_a, "area": "viewport", "format": "png"},
            timeout_seconds=10.0,
        ).get("dataUrl", "")
        active_after_a = _active_tab_ids(obs)
        shot_b = obs.submit(
            "screenshot", {"tabId": tab_b, "area": "viewport", "format": "png"},
            timeout_seconds=10.0,
        ).get("dataUrl", "")
        rgb_a = png_center_rgb(str(shot_a))
        rgb_b = png_center_rgb(str(shot_b))

        report = {
            "ok": True,
            "tab_a": tab_a,
            "tab_b": tab_b,
            "banner": {
                "a_text": banner_text,
                "a_texts": texts_a,
                "b_texts": texts_b,
                "has_flow": "流程:现场横幅核对" in banner_text,
                "has_node": "节点:节点甲" in banner_text,
                "has_element": "元素:搜索框" in banner_text,
                "has_session": "会话:live-banner" in banner_text,
                "has_click_action": "点击" in banner_text,
                "b_has_meta": any("流程:" in t for t in texts_b),
                "cleaned_after": cleaned_after,
                "noop_clicks": noop_clicks,
                "matched_count": click.get("matchedCount"),
            },
            "screenshot": {
                "a_center_rgb": list(rgb_a),
                "b_center_rgb": list(rgb_b),
                "a_bytes": len(str(shot_a)),
                "b_bytes": len(str(shot_b)),
                "active_tabs_after_capture_a": active_after_a,
                "foreground_kept_b": active_after_a == [tab_b],
            },
        }
        banner_ok = all([
            report["banner"]["has_flow"],
            report["banner"]["has_node"],
            report["banner"]["has_element"],
            report["banner"]["has_session"],
            report["banner"]["has_click_action"],
            not report["banner"]["b_has_meta"],
            report["banner"]["cleaned_after"],
            report["banner"]["noop_clicks"] == 1,
        ])
        shot_ok = (
            rgb_a[0] > 180 and rgb_a[1] < 90 and rgb_a[2] < 90
            and rgb_b[2] > 180 and rgb_b[0] < 90 and rgb_b[1] < 90
        )
        report["banner_ok"] = bool(banner_ok)
        report["screenshot_ok"] = bool(shot_ok)
        report["ok"] = bool(banner_ok and shot_ok)
        out_path = ROOT / args.out
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(report, ensure_ascii=False) + "\n", encoding="utf-8")
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0 if report["ok"] else 3
    except ExtensionChannelError as exc:
        print(json.dumps({"ok": False, "error": exc.code, "message": str(exc)}, ensure_ascii=False))
        return 1
    finally:
        for tab_id in (tab_a, tab_b):
            if tab_id is not None:
                try:
                    obs.submit("tabs.close", {"tabId": tab_id}, timeout_seconds=5.0)
                except Exception:  # noqa: BLE001 - 清理失败不覆盖主结果
                    pass
        server.shutdown()
        server.server_close()


if __name__ == "__main__":
    sys.exit(main())
