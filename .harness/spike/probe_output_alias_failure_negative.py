"""输出别名方向、修复诊断与失败卡片的精确负向验证。"""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
GENERATOR = "src/rpa_core/ai_assist/generator.py"
PROVIDER = "src/rpa_core/ai_assist/real_provider.py"
API = "apps/editor/api/api.py"
MAIN = "apps/editor/gui/src/main.js"
TARGETS = (GENERATOR, PROVIDER, API, MAIN)
STATE = ROOT / "_sandbox/output_alias_failure_negative_state.json"
SENTINEL = "INJECTED_OUTPUT_ALIAS_FAILURE"
ALIAS_TEST = (
    "tests/contract/test_ai_assist_s1.py"
    "::test_reversed_output_alias_reports_the_exact_correction"
)
PROMPT_TEST = (
    "tests/contract/test_ai_assist_provider.py"
    "::test_prompt_contains_allowed_capabilities_schema_and_safe_environment"
)
RPC_TEST = (
    "tests/contract/test_editor_ai_draft.py"
    "::test_repair_limit_error_includes_actual_validation_details"
)
UI_TEST = "失败卡片展示真实校验错误并接管旧授权等待点"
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


def run_py(nodes: list[str] | None = None):
    targets = nodes or [ALIAS_TEST, PROMPT_TEST, RPC_TEST]
    result = subprocess.run(
        [sys.executable, "-m", "pytest", *targets],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    failed = {
        line[len("FAILED "):].split(" ", 1)[0].split("[", 1)[0]
        for line in result.stdout.splitlines()
        if line.startswith("FAILED ")
    }
    errors = re.search(r"(\d+) errors?(?:\s|,|$)", result.stdout)
    passed = re.search(r"(\d+) passed", result.stdout)
    return result, failed, int(errors.group(1)) if errors else 0, passed


def run_ui():
    result = subprocess.run(
        ["node", "scripts/check_ai_draft_ui.mjs"],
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
            "reversed alias correction removed",
            GENERATOR,
            "            if alias in output_fields:\n",
            f"            if False:  # {SENTINEL}\n",
            [ALIAS_TEST],
        ),
        (
            "py",
            "prompt alias direction removed",
            PROVIDER,
            "        \"output_alias_rules\": (\n",
            f"        \"output_alias_rules_removed\": (  # {SENTINEL}\n",
            [PROMPT_TEST],
        ),
        (
            "py",
            "validation details dropped from stream error",
            API,
            "            \"details\": list((saved or {}).get(\"validation_errors\") or []),\n",
            f"            \"details\": [],  # {SENTINEL}\n",
            [RPC_TEST],
        ),
        (
            "ui",
            "failure card not rendered",
            MAIN,
            "    renderAiFailure(res.error)\n",
            f"    // {SENTINEL}\n",
            [UI_TEST],
        ),
        (
            "ui",
            "failure details not rendered",
            MAIN,
            "  if (details.length) bubble.append("
            "aiBlock('实际校验错误', details.map((item) => aiRow(item))))\n",
            f"  if (false) bubble.append(  // {SENTINEL}\n"
            "aiBlock('实际校验错误', details.map((item) => aiRow(item))))\n",
            [UI_TEST],
        ),
    ]
    try:
        baseline, failed, errors, passed = run_py()
        require(
            baseline.returncode == 0 and not failed and errors == 0 and passed,
            "Python 对照未全绿或未收集",
            baseline,
        )
        ui_baseline, ui_failed = run_ui()
        require(ui_baseline.returncode == 0 and not ui_failed, "UI 对照未全绿", ui_baseline)
        print(f"BASELINE python={passed.group(1)}, ui=16")
        for kind, name, relative, old, new, nodes in cases:
            restore()
            path = ROOT / relative
            text = path.read_text(encoding="utf-8")
            assert text.count(old) == 1, f"锚点不唯一：{name}"
            write(path, text.replace(old, new))
            assert SENTINEL in path.read_text(encoding="utf-8")
            if kind == "py":
                result, failed, errors, _ = run_py(nodes)
                require(
                    result.returncode != 0 and failed == set(nodes) and errors == 0,
                    f"{name}：预期 {nodes}，实际 {sorted(failed)}，errors={errors}",
                    result,
                )
            else:
                result, failed = run_ui()
                require(
                    result.returncode != 0 and failed == set(nodes),
                    f"{name}：预期 {nodes}，实际 {sorted(failed)}",
                    result,
                )
            print(f"NEGATIVE PASS {name}")
    finally:
        restore()
    restored, failed, errors, passed = run_py()
    require(restored.returncode == 0 and not failed, "Python 还原后未复绿", restored)
    ui_restored, ui_failed = run_ui()
    require(ui_restored.returncode == 0 and not ui_failed, "UI 还原后未复绿", ui_restored)
    for relative, original in originals.items():
        assert md5((ROOT / relative).read_text(encoding="utf-8")) == md5(original)
    print(f"RESTORED python={passed.group(1)}, ui=16; md5 逐字节还原")


if __name__ == "__main__":
    main()
