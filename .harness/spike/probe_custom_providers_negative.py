"""多自定义 Provider、别名展示与增删界面的精确负向验证。"""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
API = "apps/editor/api/api.py"
CONFIG = "src/rpa_core/ai_assist/config.py"
AI_CONFIG = "apps/editor/gui/src/console/aiConfig.js"
MAIN = "apps/editor/gui/src/main.js"
TARGETS = (API, CONFIG, AI_CONFIG, MAIN)
CUSTOM_TEST = (
    "tests/contract/test_editor_ai_draft.py"
    "::test_custom_ai_multiple_entries_require_alias_and_keep_independent_secrets"
)
RESOLVE_TEST = (
    "tests/contract/test_ai_assist_config.py::test_custom_provider_resolves_its_own_alias_entry"
)
CONFIG_UI_TEST = "多个自定义服务必须填别名展示，并可独立新增与删除"
DRAFT_UI_TEST = "入口可点，空输入不会调模型"
STATE = ROOT / "_sandbox/custom_providers_negative_state.json"
SENTINEL = "INJECTED_CUSTOM_PROVIDERS"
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
    result = subprocess.run(
        [sys.executable, "-m", "pytest", *(nodes or [CUSTOM_TEST, RESOLVE_TEST])],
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


def run_js(script: str):
    result = subprocess.run(
        ["node", script],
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
            "required alias bypass",
            API,
            "    if not alias_text:\n",
            f"    if False:  # {SENTINEL}\n",
            [CUSTOM_TEST],
            "",
        ),
        (
            "py",
            "legacy custom save bypasses alias",
            API,
            "    if key == \"custom\" or key.startswith(\"custom:\"):\n",
            f"    if False and (  # {SENTINEL}\n"
            "        key == \"custom\" or key.startswith(\"custom:\")\n"
            "    ):\n",
            [CUSTOM_TEST],
            "",
        ),
        (
            "py",
            "duplicate alias accepted",
            API,
            "        if any(\n",
            f"        if False and any(  # {SENTINEL}\n",
            [CUSTOM_TEST],
            "",
        ),
        (
            "py",
            "public label uses id instead of alias",
            API,
            "            \"label\": custom.alias,\n",
            f"            \"label\": custom.id,  # {SENTINEL}\n",
            [CUSTOM_TEST],
            "",
        ),
        (
            "py",
            "unknown custom id accepted",
            CONFIG,
            "        if entry is None:\n",
            f"        if False:  # {SENTINEL}\n",
            [RESOLVE_TEST],
            "",
        ),
        (
            "config",
            "alias field always hidden",
            AI_CONFIG,
            "    if (el.aliasField) el.aliasField.hidden = !current.custom\n",
            f"    if (el.aliasField) el.aliasField.hidden = true  // {SENTINEL}\n",
            [CONFIG_UI_TEST],
            "scripts/check_ai_config_ui.mjs",
        ),
        (
            "config",
            "new custom reuses factory id",
            AI_CONFIG,
            "          provider_id: current.id === NEW_CUSTOM ? '' : current.id,\n",
            f"          provider_id: current.id,  // {SENTINEL}\n",
            [CONFIG_UI_TEST],
            "scripts/check_ai_config_ui.mjs",
        ),
        (
            "draft",
            "assistant shows id instead of alias",
            MAIN,
            "        const option = mk('option', '', item.label)\n",
            f"        const option = mk('option', '', item.id)  // {SENTINEL}\n",
            [DRAFT_UI_TEST],
            "scripts/check_ai_draft_ui.mjs",
        ),
    ]
    try:
        baseline, failed, errors, passed = run_py()
        require(
            baseline.returncode == 0 and not failed and errors == 0 and passed,
            "Python 对照未全绿或未收集",
            baseline,
        )
        for script in ("scripts/check_ai_config_ui.mjs", "scripts/check_ai_draft_ui.mjs"):
            ui, ui_failed = run_js(script)
            require(ui.returncode == 0 and not ui_failed, f"UI 对照未全绿：{script}", ui)
        print(f"BASELINE python={passed.group(1)}, config_ui=4, draft_ui=16")
        for kind, name, relative, old, new, nodes, script in cases:
            restore()
            path = ROOT / relative
            text = path.read_text(encoding="utf-8")
            assert text.count(old) == 1, f"锚点不唯一：{name}"
            write(path, text.replace(old, new))
            assert SENTINEL in path.read_text(encoding="utf-8")
            if kind == "py":
                result, failed, errors, _ = run_py(nodes)
            else:
                result, failed = run_js(script)
                errors = 0
            require(
                result.returncode != 0 and failed == set(nodes) and errors == 0,
                f"{name}：预期 {nodes}，实际 {sorted(failed)}，errors={errors}",
                result,
            )
            print(f"NEGATIVE PASS {name}")
    finally:
        restore()
    restored, failed, errors, passed = run_py()
    require(restored.returncode == 0 and not failed, "Python 还原后未复绿", restored)
    for script in ("scripts/check_ai_config_ui.mjs", "scripts/check_ai_draft_ui.mjs"):
        ui, ui_failed = run_js(script)
        require(ui.returncode == 0 and not ui_failed, f"UI 还原后未复绿：{script}", ui)
    for relative, original in originals.items():
        assert md5((ROOT / relative).read_text(encoding="utf-8")) == md5(original)
    print(f"RESTORED python={passed.group(1)}, config_ui=4, draft_ui=16; md5 逐字节还原")


if __name__ == "__main__":
    main()
