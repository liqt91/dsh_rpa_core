"""APA-S5 负向验证：应用对账、未决门禁与正式运行依赖隔离。"""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
EDITOR_TEST = "tests/contract/test_editor_ai_draft.py"
S5_TEST = "tests/contract/test_ai_assist_apa_s5.py"
API = "apps/editor/api/api.py"
RUNTIME_INIT = "src/rpa_core/runtime/__init__.py"
PYPROJECT = "pyproject.toml"
STATE = ROOT / "_sandbox/apa_s5_negative_state.json"
SENTINEL = "INJECTED_APA_S5"
TARGETS = (API, RUNTIME_INIT, PYPROJECT)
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


def run_tests(node: str | None = None, test_file: str = EDITOR_TEST):
    targets = [EDITOR_TEST, S5_TEST] if node is None else [f"{test_file}::{node}"]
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
            "pre-write apply journal skipped",
            API,
            "        _ai_write_apply_checkpoint(draft_id, saved, session, applied=False)\n",
            f"        pass  # {SENTINEL}\n",
            "test_apply_crash_after_file_replace_recovers_without_second_write",
            EDITOR_TEST,
        ),
        (
            "target hash recovery disabled",
            API,
            "    if journal and current_sha == journal.get(\"target_sha\"):\n",
            f"    if False:  # {SENTINEL}\n",
            "test_apply_crash_after_file_replace_recovers_without_second_write",
            EDITOR_TEST,
        ),
        (
            "unresolved apply gate bypass",
            API,
            "    if review.status != \"ready\":\n",
            f"    if False:  # {SENTINEL}\n",
            "test_apa_unresolved_draft_cannot_start_apply_journal",
            EDITOR_TEST,
        ),
        (
            "normal applied checkpoint write skipped",
            API,
            "        session[\"apply\"] = {**session[\"apply\"], \"status\": \"applied\"}\n"
            "        _ai_write_apply_checkpoint(draft_id, saved, session, applied=True)\n",
            "        session[\"apply\"] = {**session[\"apply\"], \"status\": \"applied\"}\n"
            f"        pass  # {SENTINEL}\n",
            "test_langgraph_dialog_restores_after_memory_reset",
            EDITOR_TEST,
        ),
        (
            "stale draft journal guard bypass",
            API,
            "    if journal and journal.get(\"draft_sha\") != draft_sha:\n",
            f"    if False:  # {SENTINEL}\n",
            "test_apply_rejects_draft_changed_after_journal_started",
            EDITOR_TEST,
        ),
        (
            "runtime imports design-time AI",
            RUNTIME_INIT,
            "from .orchestrator import Orchestrator, RunHandle\n",
            "from .orchestrator import Orchestrator, RunHandle\n"
            f"import rpa_core.ai_assist  # {SENTINEL}\n",
            "test_formal_run_path_has_no_ai_or_agent_framework_dependency",
            S5_TEST,
        ),
        (
            "default runtime gains LangGraph dependency",
            PYPROJECT,
            "dependencies = [\n",
            f"dependencies = [\n  \"langgraph>=1.1,<2\",  # {SENTINEL}\n",
            "test_default_runtime_dependencies_exclude_agent_extra",
            S5_TEST,
        ),
    ]
    try:
        baseline, failed, errors, passed = run_tests()
        require(
            baseline.returncode == 0 and passed and int(passed.group(1)) >= 1,
            "对照测试未全绿",
            baseline,
        )
        print(f"BASELINE passed={passed.group(1)}")
        for name, relative, old, new, node, test_file in cases:
            restore()
            path = ROOT / relative
            text = path.read_text(encoding="utf-8")
            assert text.count(old) == 1, f"锚点不唯一：{name}"
            write(path, text.replace(old, new))
            assert SENTINEL in path.read_text(encoding="utf-8")
            result, failed, errors, _ = run_tests(node, test_file)
            require(
                result.returncode != 0 and failed == {node} and errors == 0,
                f"{name}：预期 {node}，实际 {sorted(failed)}，errors={errors}",
                result,
            )
            print(f"NEGATIVE PASS {name}: {node}")
    finally:
        restore()
    restored, failed, errors, passed = run_tests()
    require(restored.returncode == 0 and not failed, "还原后未复绿", restored)
    for relative, original in originals.items():
        assert md5((ROOT / relative).read_text(encoding="utf-8")) == md5(original)
    print(f"RESTORED passed={passed.group(1)}; md5 逐字节还原")


if __name__ == "__main__":
    main()
