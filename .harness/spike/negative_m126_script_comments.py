"""M126 节点注释/错误定位 UI 判据的负向验证。"""

from __future__ import annotations

import hashlib
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MAIN = ROOT / "apps/editor/gui/src/main.js"
SENTINEL = "NV-M126-UI"
TARGET = "节点注释与失败定位：注释上卡片，runFinished 可点回失败节点"


def gate() -> tuple[int, set[str]]:
    proc = subprocess.run(
        ["node", str(ROOT / "scripts/check_card_summary_ui.mjs")],
        cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60,
    )
    failed = set(re.findall(r"^FAIL (.+?) —", proc.stdout, re.MULTILINE))
    if proc.returncode and not failed:
        failed.add("__execution_error__")
    return proc.returncode, failed


def main() -> int:
    text = MAIN.read_text(encoding="utf-8")
    if SENTINEL in text:
        return 2
    original = MAIN.read_bytes()
    before = hashlib.sha256(original).hexdigest()
    cases = [
        ("if (card.comment) {", "if (false) { // " + SENTINEL),
        ("const eventNodeId = event.node_id || failureNodeId", "const eventNodeId = event.node_id // " + SENTINEL),
    ]
    failures = 0
    try:
        rc, baseline = gate()
        if rc or baseline:
            print(f"FAIL 基线 rc={rc} {baseline}")
            return 1
        for old, new in cases:
            try:
                if text.count(old) != 1:
                    raise RuntimeError("注入锚点不唯一")
                MAIN.write_bytes(text.replace(old, new).encode("utf-8"))
                rc, actual = gate()
                if actual != {TARGET}:
                    failures += 1
                    print(f"FAIL 注入 {old}：rc={rc}, 实际={sorted(actual)}")
                else:
                    print(f"GREEN (negative verified) {old}")
            finally:
                MAIN.write_bytes(original)
    finally:
        MAIN.write_bytes(original)
    if hashlib.sha256(MAIN.read_bytes()).hexdigest() != before:
        failures += 1
        print("FAIL 未逐字节还原")
    print(f"NEGATIVE VERIFICATION {'FAILED' if failures else 'PASSED'} ({2-failures}/2)")
    return int(bool(failures))


def workflow_cases() -> int:
    """写侧：缺注释和 run-49 的数字 args 必须命中各自流程契约。"""
    import json
    import sys

    workflow = ROOT / "apps/xhs-workbench/workflows/xhs_product_search.json"
    contract = ROOT / "apps/xhs-workbench/tests/test_workflow_contract.py"
    original = workflow.read_bytes()
    original_contract = contract.read_bytes()
    failures = 0
    import os
    env = dict(os.environ)
    venv_lib = ROOT / ".venv/Lib/site-packages"
    env["PYTHONPATH"] = os.pathsep.join([
        str(ROOT / "src"), str(venv_lib), str(venv_lib / "win32"),
        str(venv_lib / "win32/lib"), str(venv_lib / "Pythonwin"),
    ])
    python = os.path.join(
        os.environ["APPDATA"], "uv/python/cpython-3.12.12-windows-x86_64-none/python.exe"
    )

    def run() -> set[str]:
        bootstrap = (
            "import os,pytest;os.add_dll_directory(" + repr(str(venv_lib / "pywin32_system32")) +
            ");raise SystemExit(pytest.main("
        )
        proc = subprocess.run(
            [python, "-c", bootstrap + repr([
                str(contract), "-q", "--tb=no", "-p", "no:cacheprovider"
            ]) + "))"],
            cwd=ROOT / "apps/xhs-workbench", env=env,
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120,
        )
        found = set(re.findall(r"^(?:FAILED|ERROR)\s+\S+::(\w+)", proc.stdout, re.MULTILINE))
        if proc.returncode and not found:
            found.add("__execution_error__")
        return found

    def replace_once(node: dict, old: str, new: str) -> None:
        text = node["with"]["args"][0]
        if text != old:
            raise RuntimeError(f"args 注入锚点不匹配：{text}")
        node["with"]["args"][0] = new

    try:
        baseline = run()
        if baseline:
            print(f"FAIL 工作流基线 {baseline}")
            return 1
        for label, mutate in [
            ("缺脚本注释", lambda d: d.pop("_comment")),
            ("数字 args 回归", lambda d: replace_once(d, "${inputs.batchSizeText}", "${inputs.batchSize}")),
        ]:
            try:
                doc = json.loads(original.decode("utf-8"))
                hits = []

                def walk(node: dict) -> None:
                    if node.get("id") == "listPosts":
                        hits.append(node)
                    for key in ("children", "then", "else", "catch"):
                        for child in node.get(key, []):
                            walk(child)

                walk(doc["root"])
                if len(hits) != 1:
                    raise RuntimeError("listPosts 锚点不唯一")
                mutate(hits[0])
                workflow.write_bytes((json.dumps(doc, ensure_ascii=False, indent=2) + "\n").encode())
                actual = run()
                expected = {
                    "test_scripts_have_visible_comments_and_batch_arg_is_a_string",
                    # 主流程变了而通用副本没同步，AST 相等性契约必须同时红。
                    "test_shared_workbench_registration_is_openable",
                }
                if label == "数字 args 回归":
                    expected.add("test_inputs_referenced_are_exactly_the_declared_ones")
                if actual != expected:
                    failures += 1
                    print(f"FAIL {label}: 实际={sorted(actual)}")
                else:
                    print(f"GREEN (negative verified) {label}")
            finally:
                workflow.write_bytes(original)
    finally:
        workflow.write_bytes(original)
        contract.write_bytes(original_contract)
    print(f"WORKFLOW NEGATIVE {'FAILED' if failures else 'PASSED'} ({2-failures}/2)")
    return failures


if __name__ == "__main__":
    ui = main()
    workflow = workflow_cases()
    raise SystemExit(ui or workflow)
