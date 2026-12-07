"""编译错误「能定位到哪张卡」的契约（对标影刀 `BlockViewModel.ValidationError`）。

影刀把校验错误画在**块上**（错误 Adorner + 定位浮层）；我们过去只有 `compileCheck.error`
一整段文本，顶栏点编译失败后用户得自己拿英文去流程里找是哪一行。这条契约守三件事：

1. 能归到节点的错误必须带上 `nodeId`，且这个 id **真的在文档里**；
2. 归不到节点的（模型层校验、能力未授予）必须留空 —— 不许为了「全绿」瞎猜一个节点；
3. 顶层 `error` 文本保持原样（CLI 和 devserver 都靠它，结构化是**加法**不是替换）。
"""

from __future__ import annotations

import importlib.util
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
    pkg = types.ModuleType("editor_api_compile_errors")
    pkg.__path__ = [str(API.parent)]
    sys.modules["editor_api_compile_errors"] = pkg
    spec = importlib.util.spec_from_file_location("editor_api_compile_errors.api", API)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def editor():
    return _load_api()


def _flow(children) -> dict:
    return {
        "schema_version": "1.0",
        "id": "compile.errors",
        "name": "compile errors",
        "inputs": {},
        "root": {"type": "sequence", "id": "root", "children": children},
    }


def _action(node_id: str, command: str, with_: dict | None = None, **extra) -> dict:
    node = {"type": "action", "id": node_id, "command": command, "with": with_ or {}}
    node.update(extra)
    return node


# 期望值按「编译器在哪一步发现」推理写死，不照抄一次实际输出：
# 缺 required / 未知参数在节点参数校验里发现，未知引用在引用校验里，break 在结构校验里，
# 未知命令在 catalog 查表时，fx 标签在 validate_tags 里。
LOCATABLE = [
    pytest.param(
        "missing-required",
        _flow([_action("n7", "browser.click", {"sessionId": "s1"})]),
        "n7",
        id="missing-required",
    ),
    pytest.param(
        "unknown-param",
        _flow(
            [
                _action(
                    "n8",
                    "browser.navigate",
                    {"url": "http://x", "browserType": "msedge", "headless": True},
                )
            ]
        ),
        "n8",
        id="unknown-param",
    ),
    pytest.param(
        "unknown-reference",
        _flow([_action("n9", "data.log", {"message": "{{steps.nope.outputs.x}}"})]),
        "n9",
        id="unknown-reference",
    ),
    pytest.param(
        "break-outside-loop",
        _flow([{"type": "break", "id": "b1"}]),
        "b1",
        id="break-outside-loop",
    ),
    pytest.param(
        "unknown-command",
        _flow([_action("n10", "nope.nope")]),
        "n10",
        id="unknown-command",
    ),
    pytest.param(
        "bad-reference",
        _flow(
            [
                _action(
                    "n11",
                    "data.log",
                    {"message": "hello {{nope}}"},
                )
            ]
        ),
        "n11",
        id="bad-reference",
    ),
]


def _ids(node, out: set[str]) -> set[str]:
    if not isinstance(node, dict):
        return out
    if node.get("id"):
        out.add(node["id"])
    for key in ("children", "then", "else", "catch"):
        for child in node.get(key) or []:
            _ids(child, out)
    return out


@pytest.mark.parametrize("label,document,expected", LOCATABLE)
def test_locatable_error_names_a_real_node(editor, label, document, expected):
    """能定位的错误必须报出 id，且这个 id 是文档里真实存在的节点。"""
    result = editor._compile(document)
    assert result["ok"] is False, label
    errors = result["errors"]
    assert len(errors) == 1, (label, errors)
    assert errors[0]["nodeId"] == expected, (label, errors[0])
    # ★ 双向：不只看「有值」，还要看这个值落在文档里 —— 否则兜底逻辑把错误全挂到
    #   root 上也能过（root 是个 sequence，本来就不该承载参数错误）。
    assert errors[0]["nodeId"] in _ids(document["root"], set()), label
    assert errors[0]["message"], label
    # 文本口径不变：CLI 打印的是它，结构化只做加法。
    assert errors[0]["message"] == result["error"], (label, errors[0]["message"])


def test_model_level_error_stays_unlocated(editor):
    """模型层校验失败定位不到节点：`nodeId` 必须留空，不许猜。

    这条不是为了「空得快」，而是为了压住一种很自然的偷懒：把没法定位的错误一律
    挂到 root 上，界面上看起来「全部定位成功」，实际用户点进去什么也没有。
    """
    document = _flow([_action("n1", "data.log", {"message": "hi"}, expr_modes={"message": "fx"})])
    result = editor._compile(document)  # expr_modes 不是模型字段（真名 _exprModes）
    assert result["ok"] is False
    assert result["errors"], result
    assert result["errors"][0]["nodeId"] == "", result["errors"]


def test_clean_compile_returns_empty_errors(editor):
    """编译通过时 `errors` 必须是空列表（不是缺字段、不是 None）。"""
    result = editor._compile(_flow([_action("n1", "data.log", {"message": "hi"})]))
    assert result["ok"] is True, result
    assert result["errors"] == [], result
