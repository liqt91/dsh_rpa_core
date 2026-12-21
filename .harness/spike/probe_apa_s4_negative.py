"""APA-S4 负向验证：APA 主路径、过程事件、恢复与 PPX 展示。"""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
EDITOR_TEST = "tests/contract/test_editor_ai_draft.py"
RECOVERY_TEST = "tests/contract/test_ai_assist_agent_recovery.py"
UI_CHECK = "scripts/check_ai_draft_ui.mjs"
API = "apps/editor/api/api.py"
GRAPH = "src/rpa_core/ai_assist/langgraph_agent.py"
MAIN = "apps/editor/gui/src/main.js"
STATE = ROOT / "_sandbox/apa_s4_negative_state.json"
SENTINEL = "INJECTED_APA_S4"
TARGETS = (API, GRAPH, MAIN)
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
    targets = [EDITOR_TEST, RECOVERY_TEST] if node is None else [f"{test_file}::{node}"]
    result = subprocess.run(
        [sys.executable, "-m", "pytest", *targets],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=120,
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
            "graph events disconnected from editor",
            API,
            "            on_event=on_event,\n",
            f"            on_event=None,  # {SENTINEL}\n",
            "test_apa_steps_and_capture_wait_are_visible_in_poll",
            EDITOR_TEST,
        ),
        (
            "py",
            "poll drops process steps",
            API,
            "        \"steps\": steps,\n",
            f"        \"steps\": [],  # {SENTINEL}\n",
            "test_apa_steps_and_capture_wait_are_visible_in_poll",
            EDITOR_TEST,
        ),
        (
            "py",
            "capture wait downgraded to generic stop",
            API,
            "        if kind in {\"draft_review\", \"element_capture\"}:\n",
            f"        if kind == \"draft_review\":  # {SENTINEL}\n",
            "test_apa_steps_and_capture_wait_are_visible_in_poll",
            EDITOR_TEST,
        ),
        (
            "py",
            "validation running event removed",
            GRAPH,
            "        self.emit(\"validate\", \"running\")\n",
            f"        pass  # {SENTINEL}\n",
            "test_apa_steps_and_capture_wait_are_visible_in_poll",
            EDITOR_TEST,
        ),
        (
            "py",
            "capture revalidate ready not persisted",
            API,
            "        agent[\"ready\"] = updates[\"review\"].get(\"status\") == \"ready\"\n",
            f"        pass  # {SENTINEL}\n",
            "test_capture_revalidate_updates_checkpoint_ready_after_memory_reset",
            EDITOR_TEST,
        ),
        (
            "py",
            "crash recovery entry disabled",
            GRAPH,
            "            runtime.base_workflow = existing.get(\"base_workflow\")\n"
            "            if recover:\n",
            "            runtime.base_workflow = existing.get(\"base_workflow\")\n"
            f"            if False and recover:  # {SENTINEL}\n",
            "test_page_effect_crash_recovers_without_replaying_tool",
            RECOVERY_TEST,
        ),
        (
            "py",
            "first authorization does not bind origin",
            GRAPH,
            "        if current_scope.allowed_origins == [\"*\"]:\n",
            f"        if False:  # {SENTINEL}\n",
            "test_first_authorization_binds_wildcard_scope_and_blocks_cross_origin",
            RECOVERY_TEST,
        ),
        (
            "ui",
            "frontend hides real process steps",
            MAIN,
            "  renderAiSteps(res.steps || [])\n",
            f"  // {SENTINEL}\n",
            [
                "真流式：增量上屏，完成后出助手回复与对话内选项卡",
                "选项卡重校验（不调模型流式），ready 后出现应用选项卡",
                "对话内应用选项卡：写盘后重开流程并自动新对话",
            ],
            "",
        ),
        (
            "ui",
            "frontend ignores clarification wait",
            MAIN,
            "  if (res.clarification) {\n",
            f"  if (false) {{  // {SENTINEL}\n",
            "ClarifyInterrupt 显示等待原因，选择题回答恢复原等待点",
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
        require(
            ui_baseline.returncode == 0 and not ui_failed,
            "UI 对照测试未全绿",
            ui_baseline,
        )
        print(f"BASELINE python={passed.group(1)}, ui=13")
        for kind, name, relative, old, new, node, test_file in cases:
            restore()
            path = ROOT / relative
            text = path.read_text(encoding="utf-8")
            assert text.count(old) == 1, f"锚点不唯一：{name}"
            write(path, text.replace(old, new))
            assert SENTINEL in path.read_text(encoding="utf-8")
            if kind == "py":
                result, failed, errors, _ = run_py(node, test_file)
                require(
                    result.returncode != 0 and failed == {node} and errors == 0,
                    f"{name}：预期 {node}，实际 {sorted(failed)}，errors={errors}",
                    result,
                )
            else:
                result, failed = run_ui()
                expected = set(node) if isinstance(node, list) else {node}
                require(
                    result.returncode != 0 and failed == expected,
                    f"{name}：预期 {sorted(expected)}，实际 {sorted(failed)}",
                    result,
                )
            print(f"NEGATIVE PASS {name}: {node}")
    finally:
        restore()
    restored, failed, errors, passed = run_py()
    require(restored.returncode == 0 and not failed, "Python 还原后未复绿", restored)
    ui_restored, ui_failed = run_ui()
    require(ui_restored.returncode == 0 and not ui_failed, "UI 还原后未复绿", ui_restored)
    for relative, original in originals.items():
        assert md5((ROOT / relative).read_text(encoding="utf-8")) == md5(original)
    print(f"RESTORED python={passed.group(1)}, ui=13; md5 逐字节还原")


if __name__ == "__main__":
    main()
