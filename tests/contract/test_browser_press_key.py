"""browser.pressKey 全链路契约：manifest（三份）→ executor 接线 → 扩展语义。

扩展侧真跑切片由 scripts/check_press_key.mjs 承担并登记进全门禁清单。
"""

from __future__ import annotations

import ast
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

MANIFESTS = (
    "commands/browser/pressKey.json",
    "apps/editor/api/resources/commands/browser/pressKey.json",
    "apps/editor/build/RPA Probe/_internal/resources/commands/browser/pressKey.json",
)


def test_manifests_declare_keys_and_agree() -> None:
    schemas = []
    for rel in MANIFESTS:
        doc = json.loads((ROOT / rel).read_text(encoding="utf-8"))
        assert doc["id"] == "browser.pressKey", rel
        props = doc["input_schema"]["properties"]
        assert "keys" in props, rel
        assert "selector" in props, rel
        assert "sessionId" in props, rel
        assert doc["input_schema"]["required"] == ["keys"], rel
        schemas.append(set(props))
    assert schemas[0] == schemas[1] == schemas[2], schemas


def test_press_key_registered_in_page_methods_and_args() -> None:
    tree = ast.parse((ROOT / "src/rpa_core/executors/browser.py").read_text(encoding="utf-8"))
    source = (ROOT / "src/rpa_core/executors/browser.py").read_text(encoding="utf-8")
    assert '"browser.pressKey": ("pressKey", EffectKind.UNSAFE_WRITE)' in source
    func = next(
        n
        for n in ast.walk(tree)
        if isinstance(n, ast.FunctionDef) and n.name == "_phase_d_method_args"
    )
    branch = next(
        n
        for n in ast.walk(func)
        if isinstance(n, ast.If)
        and any(
            isinstance(c, ast.Constant) and c.value == "browser.pressKey"
            for c in ast.walk(n.test)
        )
    )
    reads = [
        node.args[0].value
        for node in ast.walk(branch)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "get"
        and isinstance(node.func.value, ast.Name)
        and node.func.value.id == "inputs"
        and node.args
        and isinstance(node.args[0], ast.Constant)
    ]
    assert "keys" in reads, reads


def test_press_key_in_page_call_whitelist() -> None:
    source = (ROOT / "src/rpa_core/executors/browser_ext.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    assignment = next(
        n
        for n in tree.body
        if isinstance(n, ast.Assign)
        and any(isinstance(t, ast.Name) and t.id == "PAGE_CALL_METHODS" for t in n.targets)
    )
    methods = [c.value for c in ast.walk(assignment.value) if isinstance(c, ast.Constant)]
    assert "pressKey" in methods, methods


def test_js_semantics_registered_in_gate() -> None:
    gate = (ROOT / ".harness/scripts/check_all.py").read_text(encoding="utf-8")
    assert "check_press_key.mjs" in gate
    assert (ROOT / "scripts/check_press_key.mjs").is_file()
