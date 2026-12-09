"""编辑器断点接线契约（M116-S3）：卡片选点 → startRun → CLI --breakpoints。

runtime/CLI 的断点是既有事实源；这里只钉住「编辑器有没有把 id 送过去」，
不重造一套断点模型。用真 handler + 替身子进程，避免真拉起浏览器。
"""

from __future__ import annotations

import importlib.util
import io
import json
import sys
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
API = ROOT / "apps" / "editor" / "api" / "api.py"


def _load_api():
    stub = types.ModuleType("ppx_py")

    class BridgeError(Exception):
        def __init__(self, code: str, message: str):
            super().__init__(message)
            self.code = code

    stub.api_method = lambda _name: (lambda fn: fn)
    stub.BridgeError = BridgeError
    sys.modules["ppx_py"] = stub
    # api 目录是多模块包（api.py + scheduler.py），必须给个假父包：
    # 直接以单文件加载会让 `from .scheduler import ...` 报「no known parent package」。
    pkg = types.ModuleType("editor_api_breakpoints")
    pkg.__path__ = [str(API.parent)]
    sys.modules["editor_api_breakpoints"] = pkg
    spec = importlib.util.spec_from_file_location("editor_api_breakpoints.api", API)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def editor(tmp_path, monkeypatch):
    api = _load_api()
    monkeypatch.setattr(api, "WORKSPACE", tmp_path)
    monkeypatch.setattr(api, "RUNS", tmp_path / "runs")
    monkeypatch.setattr(api, "_runs", {})
    flow = tmp_path / "workflows" / "probe" / "workflow.json"
    flow.parent.mkdir(parents=True)
    flow.write_text(
        json.dumps(
            {
                "schema_version": "1.0",
                "id": "bp",
                "name": "bp",
                "inputs": {},
                "root": {"type": "sequence", "id": "root", "children": []},
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    return api, "workflows/probe/workflow.json"


def _stub_spawn(editor, monkeypatch):
    api, _ = editor
    captured: dict[str, object] = {}

    class Proc:
        pid = 4321
        stdout = io.StringIO("")
        stderr = io.StringIO("")

        def poll(self):
            return None

    def fake_popen(argv, **kwargs):
        captured["argv"] = argv
        return Proc()

    monkeypatch.setattr(api.subprocess, "Popen", fake_popen)
    monkeypatch.setattr(
        api.threading,
        "Thread",
        lambda **kwargs: types.SimpleNamespace(start=lambda: None),
    )
    return captured


def test_start_run_appends_breakpoints_once(editor, monkeypatch):
    api, rel = editor
    captured = _stub_spawn(editor, monkeypatch)
    res = api.start_run(rel, ["n1", "n2", "n1", "", "n3"])
    assert res["ok"] is True, res
    argv = captured["argv"]
    assert argv is not None
    assert argv[argv.index("--breakpoints") + 1] == "n1,n2,n3", argv
    assert argv.count("--breakpoints") == 1, argv


def test_start_run_without_breakpoints_keeps_argv_clean(editor, monkeypatch):
    api, rel = editor
    captured = _stub_spawn(editor, monkeypatch)
    res = api.start_run(rel)
    assert res["ok"] is True, res
    argv = captured["argv"]
    assert argv is not None
    assert "--breakpoints" not in argv, argv


def test_start_run_default_does_not_pass_float(editor, monkeypatch):
    """页面内调试不传 --float：浮窗只该出现在「离开编辑器也该看见」的正式运行上。"""
    api, rel = editor
    captured = _stub_spawn(editor, monkeypatch)
    res = api.start_run(rel)
    assert res["ok"] is True, res
    assert "--float" not in captured["argv"], captured["argv"]


def test_start_run_show_float_passes_float(editor, monkeypatch):
    """show_float=True 必须真把 --float 送到 CLI：开关加了却不生效，比没有更坏。"""
    api, rel = editor
    captured = _stub_spawn(editor, monkeypatch)
    res = api.start_run(rel, show_float=True)
    assert res["ok"] is True, res
    assert captured["argv"].count("--float") == 1, captured["argv"]
