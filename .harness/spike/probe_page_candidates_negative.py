"""探页候选生成、组元素边界与确认入库的精确负向验证。"""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PROBE = "src/rpa_core/ai_assist/page_probe.py"
GRAPH = "src/rpa_core/ai_assist/langgraph_agent.py"
API = "apps/editor/api/api.py"
MAIN = "apps/editor/gui/src/main.js"
TARGETS = (PROBE, GRAPH, API, MAIN)
PY_TEST = (
    "tests/contract/test_editor_ai_draft.py"
    "::test_probe_candidates_can_be_confirmed_into_library_without_model"
)
UI_TEST = "探页候选可点选入库，组元素仍只走人工捕获"
STATE = ROOT / "_sandbox/page_candidates_negative_state.json"
SENTINEL = "INJECTED_PAGE_CANDIDATES"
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


def run_py():
    result = subprocess.run(
        [sys.executable, "-m", "pytest", PY_TEST],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    errors = re.search(r"(\d+) errors?(?:\s|,|$)", result.stdout)
    passed = re.search(r"(\d+) passed", result.stdout)
    failed = "FAILED " in result.stdout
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
    return result


def run_ui():
    result = run_js("scripts/check_ai_draft_ui.mjs")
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
            "probe",
            "hidden controls admitted",
            PROBE,
            "  if (!rect.width || !rect.height) continue;\n",
            f"  // {SENTINEL}\n",
        ),
        (
            "py",
            "candidate css dropped from observation",
            GRAPH,
            "            css = _clean_text(row.get(\"css\"), 500)\n",
            f"            css = \"\"  # {SENTINEL}\n",
        ),
        (
            "py",
            "group candidate guard bypass",
            API,
            "    if request is None or request.get(\"kind\") == \"group\""
            " or request.get(\"element_kind\") == \"group\":\n",
            f"    if request is None:  # {SENTINEL}\n",
        ),
        (
            "py",
            "unknown candidate accepted",
            API,
            "    if candidate is None:\n",
            f"    if False:  # {SENTINEL}\n",
        ),
        (
            "ui",
            "candidate list not rendered",
            MAIN,
            "      if (candidates.length) {\n",
            f"      if (false) {{  // {SENTINEL}\n",
        ),
        (
            "ui",
            "candidate use drops element name",
            MAIN,
            "      name: item.name,\n      candidate_id: candidate.candidate_id,\n",
            f"      name: '',  // {SENTINEL}\n      candidate_id: candidate.candidate_id,\n",
        ),
    ]
    try:
        baseline, failed, errors, passed = run_py()
        require(
            baseline.returncode == 0 and not failed and errors == 0 and passed,
            "Python 对照未全绿或未收集",
            baseline,
        )
        probe_baseline = run_js("scripts/check_page_probe_candidates.mjs")
        require(probe_baseline.returncode == 0, "探页脚本对照未通过", probe_baseline)
        ui_baseline, ui_failed = run_ui()
        require(ui_baseline.returncode == 0 and not ui_failed, "UI 对照未全绿", ui_baseline)
        print(f"BASELINE python={passed.group(1)}, probe_js=1, ui=17")
        for kind, name, relative, old, new in cases:
            restore()
            path = ROOT / relative
            text = path.read_text(encoding="utf-8")
            assert text.count(old) == 1, f"锚点不唯一：{name}"
            write(path, text.replace(old, new))
            assert SENTINEL in path.read_text(encoding="utf-8")
            if kind == "py":
                result, failed, errors, _ = run_py()
                require(
                    result.returncode != 0 and failed and errors == 0,
                    f"{name}：Python 判据未变红，errors={errors}",
                    result,
                )
            elif kind == "probe":
                result = run_js("scripts/check_page_probe_candidates.mjs")
                require(result.returncode != 0, f"{name}：探页脚本判据未变红", result)
            else:
                result, failed = run_ui()
                require(
                    result.returncode != 0 and failed == {UI_TEST},
                    f"{name}：预期 {UI_TEST}，实际 {sorted(failed)}",
                    result,
                )
            print(f"NEGATIVE PASS {name}")
    finally:
        restore()
    restored, failed, errors, passed = run_py()
    require(restored.returncode == 0 and not failed, "Python 还原后未复绿", restored)
    probe_restored = run_js("scripts/check_page_probe_candidates.mjs")
    require(probe_restored.returncode == 0, "探页脚本还原后未复绿", probe_restored)
    ui_restored, ui_failed = run_ui()
    require(ui_restored.returncode == 0 and not ui_failed, "UI 还原后未复绿", ui_restored)
    for relative, original in originals.items():
        assert md5((ROOT / relative).read_text(encoding="utf-8")) == md5(original)
    print(f"RESTORED python={passed.group(1)}, probe_js=1, ui=17; md5 逐字节还原")


if __name__ == "__main__":
    main()
