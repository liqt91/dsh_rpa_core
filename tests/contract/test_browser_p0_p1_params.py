"""P0 / P1 对标影刀浏览器指令增强的回归测试。"""

from __future__ import annotations

import asyncio
import base64
import io
from pathlib import Path

from PIL import Image

from rpa_core.executors.browser import PlaywrightExecutor
from rpa_core.model.command import CommandInvocation


def _png_data_url(width: int, height: int, color: tuple[int, int, int, int]) -> str:
    img = Image.new("RGBA", (width, height), color)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii")


def _inv(command_id: str, **inputs) -> CommandInvocation:
    return CommandInvocation(
        command_id=command_id,
        command_version="1.0.0",
        run_id="run",
        step_id="step",
        inputs=inputs,
    )


class _StubExt:
    def __init__(self, *, handler=None):
        self.calls: list[tuple[str, dict]] = []
        self._handler = handler
        self.client = type("C", (), {"status": lambda self: {"online": True}})()

    def status(self):
        return {"online": True}

    def ext_version(self, target_host=None):
        return "0.12.0"

    def tabs_details(self, tab_id, *, info_type="url", timeout_seconds=30, target_host=None):
        payload = {"tabId": tab_id, "infoType": info_type}
        self.calls.append(("tabs.details", payload))
        if self._handler:
            return self._handler("tabs.details", payload)
        return {"value": f"detail:{info_type}"}

    def cdp_upload(self, tab_id, selector, files, *, timeout_seconds=30, target_host=None):
        payload = {"tabId": tab_id, "selector": selector, "files": list(files)}
        self.calls.append(("cdp.upload", payload))
        if self._handler:
            return self._handler("cdp.upload", payload)
        return {"matchedCount": 1, "result": {"fileCount": len(files)}}

    def cdp_handle_dialog(
        self,
        tab_id,
        *,
        action="accept",
        prompt_text=None,
        timeout_ms=10000,
        timeout_seconds=30,
        target_host=None,
    ):
        payload = {"tabId": tab_id, "action": action, "timeoutMs": timeout_ms}
        if prompt_text is not None:
            payload["promptText"] = prompt_text
        self.calls.append(("cdp.handleDialog", payload))
        if self._handler:
            res = self._handler("cdp.handleDialog", payload)
            if res is not None:
                return res
        return {"handled": True, "message": "prompt ok", "dialogType": "prompt"}

    def network_start(
        self,
        tab_id,
        *,
        url="",
        use_wildcard=False,
        resource_type="All",
        max_entries=200,
        timeout_seconds=30,
        target_host=None,
    ):
        payload = {
            "tabId": tab_id,
            "url": url,
            "useWildcard": use_wildcard,
            "resourceType": resource_type,
            "maxEntries": max_entries,
        }
        self.calls.append(("network.start", payload))
        return {"monitoring": True}

    def network_get_responses(
        self,
        tab_id,
        *,
        url="",
        use_wildcard=False,
        resource_type="All",
        clear_after_read=False,
        timeout_seconds=30,
        target_host=None,
    ):
        payload = {
            "tabId": tab_id,
            "url": url,
            "useWildcard": use_wildcard,
            "resourceType": resource_type,
            "clearAfterRead": clear_after_read,
        }
        self.calls.append(("network.getResponses", payload))
        return {
            "responses": [{"url": "https://api.test/data", "status": 200, "body": "{}"}],
            "count": 1,
        }

    def network_stop(self, tab_id, *, timeout_seconds=30, target_host=None):
        payload = {"tabId": tab_id}
        self.calls.append(("network.stop", payload))
        return {"stopped": True}

    def downloads_save(
        self,
        tab_id,
        *,
        url=None,
        selector=None,
        timeout_ms=60000,
        timeout_seconds=60,
        target_host=None,
    ):
        payload = {"tabId": tab_id, "timeoutMs": timeout_ms}
        if url:
            payload["url"] = url
        if selector:
            payload["selector"] = selector
        self.calls.append(("downloads.save", payload))
        if self._handler:
            return self._handler("downloads.save", payload)
        return {"matchedCount": 1, "filename": "downloaded.bin", "url": url or ""}

    def tabs_list(self, *, timeout_seconds=30):
        self.calls.append(("tabs.list", {}))
        if self._handler:
            return self._handler("tabs.list", {})
        return [
            {"id": 1, "url": "https://a.test/", "title": "A", "active": False},
            {
                "id": 2,
                "url": "https://b.test/",
                "title": "B",
                "active": True,
                "focusedWindow": True,
            },
        ]

    def page_eval(
        self,
        tab_id,
        script,
        *,
        args=None,
        world=None,
        selector=None,
        timeout_seconds=30,
        target_host=None,
    ):
        payload = {"tabId": tab_id, "script": script, "args": args or []}
        if world and world != "MAIN":
            payload["world"] = world
        if selector:
            payload["selector"] = selector
        self.calls.append(("page.eval", payload))
        if self._handler:
            return self._handler("page.eval", payload)
        return {"result": "ok"}

    def page_call(
        self, tab_id, selector, method, *, args=None, timeout_seconds=30, target_host=None
    ):
        payload = {
            "tabId": tab_id,
            "selector": selector,
            "method": method,
            "args": dict(args or {}),
        }
        self.calls.append(("page.call", payload))
        if self._handler:
            return self._handler("page.call", payload)
        return {"matchedCount": 1, "result": True}

    def cdp_click(self, tab_id, selector, *, args=None, timeout_seconds=30, target_host=None):
        payload = {"tabId": tab_id, "selector": selector, **dict(args or {})}
        self.calls.append(("cdp.click", payload))
        if self._handler:
            return self._handler("cdp.click", payload)
        return {
            "matchedCount": 1,
            "result": {"dispatched": 3, "x": 15, "y": 25, "cdpVersion": "1.3"},
        }

    def screenshot(
        self,
        tab_id,
        *,
        quality=None,
        area=None,
        selector=None,
        timeout_seconds=30,
        target_host=None,
    ):
        payload = {"tabId": tab_id}
        if area and area != "viewport":
            payload["area"] = area
        if selector:
            payload["selector"] = selector
        self.calls.append(("screenshot", payload))
        if self._handler:
            return self._handler("screenshot", payload)
        return {"dataUrl": _png_data_url(100, 80, (255, 0, 0, 255))}


def _bind(executor: PlaywrightExecutor, session_id: str = "s", tab_id: str = "7") -> None:
    executor._ext_sessions[session_id] = tab_id
    executor._last_session_id = session_id


def test_attach_match_by_active_binds_focused_active_tab():
    ext = _StubExt()
    executor = PlaywrightExecutor(ext_session=ext)
    res = asyncio.run(executor.execute(_inv("browser.attach", matchBy="active"), asyncio.Event()))
    assert res.status == "success", res.error
    assert res.outputs["url"] == "https://b.test/"
    assert res.effects[0].details["matchBy"] == "active"


def test_attach_missing_pattern_for_url_returns_invalid_input():
    ext = _StubExt()
    executor = PlaywrightExecutor(ext_session=ext)
    res = asyncio.run(executor.execute(_inv("browser.attach", matchBy="url"), asyncio.Event()))
    assert res.status == "error"
    assert res.error.code == "INVALID_INPUT"


def test_execute_script_forwards_isolated_world_and_selector():
    ext = _StubExt()
    executor = PlaywrightExecutor(ext_session=ext)
    _bind(executor)
    res = asyncio.run(
        executor.execute(
            _inv(
                "browser.executeScript",
                selector="#main",
                script="return 1",
                executionWorld="ISOLATED",
            ),
            asyncio.Event(),
        )
    )
    assert res.status == "success", res.error
    op, payload = ext.calls[-1]
    assert op == "page.eval"
    assert payload["world"] == "ISOLATED"
    assert payload["selector"] == "#main"


def test_execute_script_missing_selector_returns_element_not_found():
    ext = _StubExt(
        handler=lambda op, args: {"result": None, "matchedCount": 0, "elementNotFound": True}
    )
    executor = PlaywrightExecutor(ext_session=ext)
    _bind(executor)
    res = asyncio.run(
        executor.execute(
            _inv("browser.executeScript", selector="#absent", script="return 1"),
            asyncio.Event(),
        )
    )
    assert res.status == "error"
    assert res.error.code == "ELEMENT_NOT_FOUND"


def test_input_verify_failure_maps_to_input_verify_failed():
    ext = _StubExt(
        handler=lambda op, args: {
            "matchedCount": 1,
            "result": "wrong",
            "inputRejected": True,
            "inputVerifyFailed": True,
            "message": "输入后回读验证失败",
        }
    )
    executor = PlaywrightExecutor(ext_session=ext)
    _bind(executor)
    res = asyncio.run(
        executor.execute(
            _inv("browser.input", selector="#kw", text="expected", verifyInput=True, retryCount=2),
            asyncio.Event(),
        )
    )
    assert res.status == "error"
    assert res.error.details["reason"] == "input_verify_failed"
    assert ext.calls[-1][1]["args"]["verifyInput"] is True
    assert ext.calls[-1][1]["args"]["retryCount"] == 2


def test_click_forwards_offset_to_dom_and_cdp():
    ext = _StubExt()
    executor = PlaywrightExecutor(ext_session=ext)
    _bind(executor)
    res_dom = asyncio.run(
        executor.execute(
            _inv("browser.click", selector="#btn", offsetX=15, offsetY=-6), asyncio.Event()
        )
    )
    assert res_dom.status == "success", res_dom.error
    assert ext.calls[-1][1]["args"]["offsetX"] == 15
    assert ext.calls[-1][1]["args"]["offsetY"] == -6

    res_cdp = asyncio.run(
        executor.execute(
            _inv("browser.click", selector="#btn", injection="cdp", offsetX=15, offsetY=-6),
            asyncio.Event(),
        )
    )
    assert res_cdp.status == "success", res_cdp.error
    assert ext.calls[-1][0] == "cdp.click"
    assert ext.calls[-1][1]["offsetX"] == 15
    assert ext.calls[-1][1]["offsetY"] == -6


def test_drag_pixel_offset_and_missing_target_validation():
    ext = _StubExt()
    executor = PlaywrightExecutor(ext_session=ext)
    _bind(executor)
    res_ok = asyncio.run(
        executor.execute(
            _inv("browser.drag", selector="#slider", offsetX=180, offsetY=0), asyncio.Event()
        )
    )
    assert res_ok.status == "success", res_ok.error
    assert ext.calls[-1][1]["args"]["offsetX"] == 180.0
    assert ext.calls[-1][1]["args"]["targetSelector"] == ""

    res_bad = asyncio.run(
        executor.execute(_inv("browser.drag", selector="#slider"), asyncio.Event())
    )
    assert res_bad.status == "error"
    assert res_bad.error.code == "INVALID_INPUT"


def test_screenshot_element_crop_and_fullpage_tile_stitch(tmp_path: Path):
    def _shot_handler(op, args):
        if args.get("area") == "element":
            return {
                "dataUrl": _png_data_url(200, 100, (10, 20, 30, 255)),
                "matchedCount": 1,
                "crop": {"x": 20, "y": 10, "width": 50, "height": 40},
                "viewport": {"width": 100, "height": 50},
            }
        if args.get("area") == "fullPage":
            return {
                "tiles": [
                    {"y": 0, "dataUrl": _png_data_url(120, 60, (255, 0, 0, 255))},
                    {"y": 40, "dataUrl": _png_data_url(120, 60, (0, 255, 0, 255))},
                ],
                "totalHeight": 100,
                "viewportWidth": 120,
                "viewportHeight": 60,
            }
        return {"dataUrl": _png_data_url(100, 50, (0, 0, 255, 255))}

    ext = _StubExt(handler=_shot_handler)
    executor = PlaywrightExecutor(ext_session=ext)
    _bind(executor)

    el_path = tmp_path / "el.png"
    res_el = asyncio.run(
        executor.execute(
            _inv("browser.screenshot", area="element", selector="#box", savePath=str(el_path)),
            asyncio.Event(),
        )
    )
    assert res_el.status == "success", res_el.error
    with Image.open(el_path) as im:
        # img is 200x100 for viewport 100x50 => 2x scale, crop (50x40) => 100x80
        assert im.size == (100, 80)

    full_path = tmp_path / "full.png"
    res_full = asyncio.run(
        executor.execute(
            _inv("browser.screenshot", area="fullPage", savePath=str(full_path)),
            asyncio.Event(),
        )
    )
    assert res_full.status == "success", res_full.error
    with Image.open(full_path) as im:
        assert im.size == (120, 100)
        assert im.getpixel((10, 10))[:3] == (255, 0, 0)
        assert im.getpixel((10, 70))[:3] == (0, 255, 0)


def test_get_details_reads_url_title_html_text():
    ext = _StubExt()
    executor = PlaywrightExecutor(ext_session=ext)
    _bind(executor)
    for kind in ("url", "title", "html", "text"):
        res = asyncio.run(
            executor.execute(_inv("browser.getDetails", infoType=kind), asyncio.Event())
        )
        assert res.status == "success", res.error
        assert res.outputs["value"] == f"detail:{kind}"


def test_upload_resolves_local_file_and_validates_missing_file(tmp_path: Path):
    sample = tmp_path / "doc.txt"
    sample.write_text("hello", encoding="utf-8")
    ext = _StubExt()
    executor = PlaywrightExecutor(ext_session=ext)
    _bind(executor)

    ok = asyncio.run(
        executor.execute(
            _inv("browser.upload", selector="input[type=file]", files=[str(sample)]),
            asyncio.Event(),
        )
    )
    assert ok.status == "success", ok.error
    assert ok.outputs["matchedCount"] == 1
    assert ext.calls[-1][0] == "cdp.upload"
    assert ext.calls[-1][1]["files"] == [str(sample.resolve())]

    missing = asyncio.run(
        executor.execute(
            _inv("browser.upload", selector="input[type=file]", files=[str(tmp_path / "none.txt")]),
            asyncio.Event(),
        )
    )
    assert missing.status == "error"
    assert missing.error.code == "INVALID_INPUT"


def test_download_moves_real_file_with_custom_name_and_collision_handling(tmp_path: Path):
    dl_tmp = tmp_path / "chrome_dl"
    dl_tmp.mkdir()
    src1 = dl_tmp / "temp1.pdf"
    src1.write_bytes(b"pdf-1")
    src2 = dl_tmp / "temp2.pdf"
    src2.write_bytes(b"pdf-2")
    save_dir = tmp_path / "saved"

    counter = {"n": 0}

    def _dl_handler(op, args):
        counter["n"] += 1
        return {
            "matchedCount": 1,
            "filename": str(src1 if counter["n"] == 1 else src2),
            "url": args.get("url") or "https://example.test/doc.pdf",
        }

    ext = _StubExt(handler=_dl_handler)
    executor = PlaywrightExecutor(ext_session=ext)
    _bind(executor)

    res1 = asyncio.run(
        executor.execute(
            _inv(
                "browser.download",
                url="https://example.test/doc.pdf",
                saveDir=str(save_dir),
                filename="out.pdf",
            ),
            asyncio.Event(),
        )
    )
    assert res1.status == "success", res1.error
    assert Path(res1.outputs["filePath"]).read_bytes() == b"pdf-1"

    res2 = asyncio.run(
        executor.execute(
            _inv(
                "browser.download",
                selector="#dl",
                saveDir=str(save_dir),
                filename="out.pdf",
                overwrite=False,
            ),
            asyncio.Event(),
        )
    )
    assert res2.status == "success", res2.error
    assert Path(res2.outputs["filePath"]).name == "out (1).pdf"
    assert Path(res2.outputs["filePath"]).read_bytes() == b"pdf-2"


def test_handle_dialog_and_network_monitor_and_data_scraping():
    def _handler(op, args):
        if op == "page.call" and args.get("method") == "dataScraping":
            return {"matchedCount": 1, "result": [["col1", "col2"], ["v1", "v2"]]}
        return None

    ext = _StubExt(handler=_handler)
    executor = PlaywrightExecutor(ext_session=ext)
    _bind(executor)

    dlg = asyncio.run(
        executor.execute(
            _inv("browser.handleDialog", action="accept", promptText="hello", timeoutMs=3000),
            asyncio.Event(),
        )
    )
    assert dlg.status == "success", dlg.error
    assert dlg.outputs == {"handled": True, "message": "prompt ok", "dialogType": "prompt"}

    s = asyncio.run(
        executor.execute(
            _inv(
                "browser.startMonitorNetwork",
                url="*api*",
                useWildcard=True,
                resourceType="XHR",
                maxEntries=50,
            ),
            asyncio.Event(),
        )
    )
    assert s.status == "success", s.error

    g = asyncio.run(
        executor.execute(
            _inv("browser.getResponses", url="*api*", clearAfterRead=True),
            asyncio.Event(),
        )
    )
    assert g.status == "success", g.error
    assert g.outputs["count"] == 1
    assert g.outputs["responses"][0]["status"] == 200

    st = asyncio.run(executor.execute(_inv("browser.stopMonitorNetwork"), asyncio.Event()))
    assert st.status == "success", st.error

    ds = asyncio.run(
        executor.execute(
            _inv(
                "browser.dataScraping",
                selector="table",
                rowSelector="tr",
                colSelectors=[".a", ".b"],
                maxRows=10,
            ),
            asyncio.Event(),
        )
    )
    assert ds.status == "success", ds.error
    assert ds.outputs["rowCount"] == 2
    assert ds.outputs["rows"][1] == ["v1", "v2"]
