"""browser.queryAll 的 attributeName 全链路契约。

三层：manifest 声明（三份一致）→ executor 按字面量透传 → 扩展 page.call 的 queryAll
分支真按属性取值（JS 语义由 scripts/check_query_all_attribute.mjs 切片执行，
本文件负责把那条脚本登记为不可跳过）。
"""

from __future__ import annotations

import ast
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

MANIFESTS = (
    "commands/browser/queryAll.json",
    "apps/editor/api/resources/commands/browser/queryAll.json",
    "apps/editor/build/RPA Probe/_internal/resources/commands/browser/queryAll.json",
)


def test_manifests_declare_attribute_name() -> None:
    for rel in MANIFESTS:
        doc = json.loads((ROOT / rel).read_text(encoding="utf-8"))
        props = doc["input_schema"]["properties"]
        assert "attributeName" in props, rel
        assert props["attributeName"]["type"] == "string", rel
        assert "selector" in doc["input_schema"]["required"], rel


def test_manifests_agree_on_input_keys() -> None:
    key_sets = []
    for rel in MANIFESTS:
        doc = json.loads((ROOT / rel).read_text(encoding="utf-8"))
        key_sets.append(set(doc["input_schema"]["properties"]))
    assert key_sets[0] == key_sets[1] == key_sets[2], key_sets


def test_executor_passes_attribute_name_in_query_all_branch() -> None:
    """必须按字面量命令分支读取，否则 check_param_consumption 会算成通用读取。"""
    tree = ast.parse((ROOT / "src/rpa_core/executors/browser.py").read_text(encoding="utf-8"))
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
            isinstance(test, ast.Compare)
            and any(
                isinstance(c, ast.Constant) and c.value == "browser.queryAll"
                for c in test.comparators
            )
            for test in [n.test]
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
    assert "attributeName" in reads, reads


def test_extension_slices_query_all_attribute_mode() -> None:
    """JS 语义判据必须登记进全门禁清单，且脚本本身存在。"""
    gate = (ROOT / ".harness/scripts/check_all.py").read_text(encoding="utf-8")
    assert "check_query_all_attribute.mjs" in gate
    assert (ROOT / "scripts/check_query_all_attribute.mjs").is_file()
