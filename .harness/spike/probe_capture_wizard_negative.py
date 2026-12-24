"""三阶段 AI 向导负向验证：捕获顺序、阶段门禁与完成状态。"""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
EDITOR_TEST = "tests/contract/test_editor_ai_draft.py"
REVIEW_TEST = "tests/contract/test_ai_assist_s3_review.py"
UI_CHECK = "scripts/check_ai_draft_ui.mjs"
REVIEW = "src/rpa_core/ai_assist/review.py"
API = "apps/editor/api/api.py"
MAIN = "apps/editor/gui/src/main.js"
STATE = ROOT / "_sandbox/capture_wizard_negative_state.json"
SENTINEL = "INJECTED_CAPTURE_WIZARD"
TARGETS = (REVIEW, API, MAIN)
originals: dict[str, str] = {}


def md5(text: str) -> str:
    return hashlib.md5(text.encode("utf-8")).hexdigest()


def write(path: Path, text: str) -> None:
    path.write_text(text, encoding="utf-8", newline="\n")


def restore() -> None:
    for relative, original in originals.items():
        path = ROOT / relative
        if SENTINEL in path.read_text(encoding="utf-8"):
            write(path, original)
        assert md5(path.read_text(encoding="utf-8")) == md5(original)
    write(STATE, "{}\n")


def run_py(node: str | None = None, test_file: str = EDITOR_TEST):
    targets = [EDITOR_TEST, REVIEW_TEST] if node is None else [f"{test_file}::{node}"]
    result = subprocess.run(
        [sys.executable, "-m", "pytest", *targets],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=180,
        check=False,
    )
    failed = {
        line.split("::", 1)[1].split(" ", 1)[0].split("[", 1)[0]
        for line in result.stdout.splitlines()
        if line.startswith("FAILED ")
    }
    errors = re.search(r"(\d+) errors?(?:\s|,|$)", result.stdout)
    passed = re.search(r"(\d+) passed", result.stdout)
    return result, failed, int(errors.group(1)) if errors else 0, passed


def run_ui():
    result = subprocess.run(
        ["node", UI_CHECK],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    failed = {
        line[5:].split(" ::", 1)[0]
        for line in result.stdout.splitlines()
        if line.startswith("FAIL ")
    }
    return result, failed


def require(condition: bool, message: str, result: subprocess.CompletedProcess) -> None:
    if condition:
        return
    print(result.stdout)
    print(result.stderr, file=sys.stderr)
    raise AssertionError(message)


def main() -> None:
    if STATE.exists():
        saved = json.loads(STATE.read_text(encoding="utf-8"))
        for relative, item in saved.get("files", {}).items():
            path = ROOT / relative
            if item["sentinel"] in path.read_text(encoding="utf-8"):
                write(path, item["original"])
    for relative in TARGETS:
        text = (ROOT / relative).read_text(encoding="utf-8")
        if SENTINEL in text:
            raise RuntimeError(f"发现无凭证注入哨兵：{relative}")
        originals[relative] = text
    write(
        STATE,
        json.dumps(
            {
                "files": {
                    relative: {
                        "original": text,
                        "md5": md5(text),
                        "sentinel": SENTINEL,
                    }
                    for relative, text in originals.items()
                }
            },
            ensure_ascii=False,
        ) + "\n",
    )
    cases = [
        (
            "py",
            "capture order ignores AST",
            REVIEW,
            "        key=lambda name: (order[name], requests[name][0]),\n",
            f"        key=lambda name: requests[name][0],  # {SENTINEL}\n",
            "test_capture_plan_uses_ast_reference_order_not_request_declaration_order",
            REVIEW_TEST,
        ),
        (
            "py",
            "revalidate drops capture plan",
            API,
            "        \"capture_plan\": capture_plan_for(entry[\"draft\"], known),\n",
            f"        \"capture_plan\": [],  # {SENTINEL}\n",
            "test_capture_revalidate_updates_checkpoint_ready_after_memory_reset",
            EDITOR_TEST,
        ),
        (
            "ui",
            "clarify stage incorrectly opens capture",
            MAIN,
            "  if (review.status === 'needs_clarification') return 'clarify'\n",
            f"  if (review.status === 'needs_clarification') return 'capture'  // {SENTINEL}\n",
            [
                "批注挂到对应元素与节点，整体问题留在目标块",
                "选择题卡片：点选项或自定义，一次提交全部回答",
                "待确认信息用表单批量回答一次提交，回车发送、Shift+Enter 不发送",
            ],
            "",
        ),
        (
            "ui",
            "revalidate enabled before all captures",
            MAIN,
            "  if (!current) {\n",
            f"  if (current) {{  // {SENTINEL}\n",
            [
                "真流式：增量上屏，完成后出助手回复与对话内选项卡",
                "选项卡重校验（不调模型流式），ready 后出现应用选项卡",
                "对话内应用选项卡：写盘后重开流程并自动新对话",
                "逐项捕获按顺序推进，全部完成后才出现统一重校验",
            ],
            "",
        ),
        (
            "ui",
            "legacy captured state not persisted",
            MAIN,
            "    if (legacy) legacy.captured = true\n",
            f"    // {SENTINEL}\n",
            [
                "真流式：增量上屏，完成后出助手回复与对话内选项卡",
                "选项卡重校验（不调模型流式），ready 后出现应用选项卡",
                "对话内应用选项卡：写盘后重开流程并自动新对话",
            ],
            "",
        ),
        (
            "ui",
            "planned element name discarded",
            MAIN,
            "  await startCapture(item.name)\n",
            f"  await startCapture(null)  // {SENTINEL}\n",
            "逐项捕获按顺序推进，全部完成后才出现统一重校验",
            "",
        ),
    ]
    try:
        baseline, failed, errors, passed = run_py()
        require(
            baseline.returncode == 0 and passed and int(passed.group(1)) >= 1,
            "Python 对照测试未全绿",
            baseline,
        )
        ui_baseline, ui_failed = run_ui()
        require(ui_baseline.returncode == 0 and not ui_failed, "UI 对照未全绿", ui_baseline)
        print(f"BASELINE python={passed.group(1)}, ui=14")
        for kind, name, relative, old, new, node, test_file in cases:
            restore()
            path = ROOT / relative
            text = path.read_text(encoding="utf-8")
            assert text.count(old) == 1, f"锚点不唯一：{name}"
            write(path, text.replace(old, new))
            assert SENTINEL in path.read_text(encoding="utf-8")
            expected = set(node) if isinstance(node, list) else {node}
            if kind == "py":
                result, failed, errors, _ = run_py(node, test_file)
                require(
                    result.returncode != 0 and failed == expected and errors == 0,
                    f"{name}：预期 {sorted(expected)}，实际 {sorted(failed)}，errors={errors}",
                    result,
                )
            else:
                result, failed = run_ui()
                require(
                    result.returncode != 0 and failed == expected,
                    f"{name}：预期 {sorted(expected)}，实际 {sorted(failed)}",
                    result,
                )
            print(f"NEGATIVE PASS {name}: {sorted(expected)}")
    finally:
        restore()
    restored, failed, errors, passed = run_py()
    require(restored.returncode == 0 and not failed, "Python 还原后未复绿", restored)
    ui_restored, ui_failed = run_ui()
    require(ui_restored.returncode == 0 and not ui_failed, "UI 还原后未复绿", ui_restored)
    for relative, original in originals.items():
        assert md5((ROOT / relative).read_text(encoding="utf-8")) == md5(original)
    print(f"RESTORED python={passed.group(1)}, ui=14; md5 逐字节还原")


if __name__ == "__main__":
    main()
