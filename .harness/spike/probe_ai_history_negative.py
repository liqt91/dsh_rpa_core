"""AI 最近草稿：列表/恢复 RPC 与 PPX 展示的精确负向验证。"""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
API = "apps/editor/api/api.py"
GRAPH = "src/rpa_core/ai_assist/langgraph_agent.py"
MAIN = "apps/editor/gui/src/main.js"
PY_TEST = (
    "tests/contract/test_editor_ai_draft.py"
    "::test_history_lists_and_restores_waiting_points_without_model_or_page_calls"
)
UI_TEST = "最近草稿列出状态并恢复授权等待点与审阅草稿"
TARGETS = (API, GRAPH, MAIN)
STATE = ROOT / "_sandbox/ai_history_negative_state.json"
SENTINEL = "INJECTED_AI_HISTORY"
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
            "pending interrupt discarded",
            GRAPH,
            "            pending = _plain(value)\n",
            f"            pending = None  # {SENTINEL}\n",
        ),
        (
            "py",
            "authorization restore dropped",
            API,
            "    pending = snapshot.get(\"pending\") or {}\n"
            "    kind = pending.get(\"kind\")\n"
            "    if kind == \"page_probe_authorization\":\n",
            "    pending = snapshot.get(\"pending\") or {}\n"
            "    kind = pending.get(\"kind\")\n"
            f"    if False:  # {SENTINEL}\n",
        ),
        (
            "py",
            "history leaks provider config",
            API,
            "        \"path\": session.get(\"path\", \"\"),\n",
            "        \"path\": session.get(\"path\", \"\"),\n"
            f"        \"config_path\": session.get(\"config_path\", \"\"),  # {SENTINEL}\n",
        ),
        (
            "ui",
            "history button not registered",
            MAIN,
            "  aiDraftHistory: document.querySelector('#aiDraftHistory'),\n",
            f"  aiDraftHistory: null,  // {SENTINEL}\n",
        ),
        (
            "ui",
            "history rows not rendered",
            MAIN,
            "    for (const item of res.drafts || []) {\n",
            f"    for (const item of []) {{  // {SENTINEL}\n",
        ),
        (
            "ui",
            "authorization wait not restored",
            MAIN,
            "    if (res.authorization) {\n",
            f"    if (false) {{  // {SENTINEL}\n",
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
        print(f"BASELINE python={passed.group(1)}, ui=15")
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
                    f"{name}：历史 Python 判据未精确变红，errors={errors}",
                    result,
                )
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
    ui_restored, ui_failed = run_ui()
    require(ui_restored.returncode == 0 and not ui_failed, "UI 还原后未复绿", ui_restored)
    for relative, original in originals.items():
        assert md5((ROOT / relative).read_text(encoding="utf-8")) == md5(original)
    print(f"RESTORED python={passed.group(1)}, ui=15; md5 逐字节还原")


if __name__ == "__main__":
    main()
