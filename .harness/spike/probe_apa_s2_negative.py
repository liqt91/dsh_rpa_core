"""APA-S2 负向验证：对只读图逐点注入，精确核对红色用例并还原。"""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TEST = "tests/contract/test_ai_assist_langgraph_agent.py"
GRAPH = "src/rpa_core/ai_assist/langgraph_agent.py"
AGENT = "src/rpa_core/ai_assist/agent.py"
STATE = ROOT / "_sandbox/apa_s2_negative_state.json"
SENTINEL = "INJECTED_APA_S2"
TARGETS = (GRAPH, AGENT)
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


def run_tests(node: str | None = None):
    target = TEST if node is None else f"{TEST}::{node}"
    result = subprocess.run(
        [sys.executable, "-m", "pytest", target],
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
            "initial authorization route bypass",
            GRAPH,
            "    def start_route(self, state: ExplorationState) -> str:\n"
            "        url = extract_url(state[\"goal\"])\n"
            "        if url and _agent(state).authorized_probe_url != url:\n",
            "    def start_route(self, state: ExplorationState) -> str:\n"
            "        url = extract_url(state[\"goal\"])\n"
            f"        if False:  # {SENTINEL}\n",
            "test_initial_url_authorizes_before_model_then_probes_and_finishes",
        ),
        (
            "new URL authorization route bypass",
            GRAPH,
            "            if _agent(state).authorized_probe_url != url:\n"
            "                return \"authorize\"\n",
            f"            if False:  # {SENTINEL}\n"
            "                return \"authorize\"\n",
            "test_new_url_reauthorizes_and_cross_process_resume_does_not_reprobe_a",
        ),
        (
            "repeated action guard bypass",
            AGENT,
            "        if action.kind in _PAGE_ACTIONS and any(\n"
            "            record.kind == action.kind\n"
            "            and record.args_hash == args_hash\n"
            "            and record.scope.get(\"session_id\") == scope.session_id\n"
            "            for record in self.journal.records()\n"
            "        ):\n",
            f"        if False and any(  # {SENTINEL}\n"
            "            record.kind == action.kind\n"
            "            and record.args_hash == args_hash\n"
            "            and record.scope.get(\"session_id\") == scope.session_id\n"
            "            for record in self.journal.records()\n"
            "        ):\n",
            "test_repeated_action_is_stopped_before_second_tool_call",
        ),
        (
            "exploration incorrectly sets final ready",
            GRAPH,
            "            current.exploration_ready = True\n",
            f"            current.ready = True  # {SENTINEL}\n",
            "test_initial_url_authorizes_before_model_then_probes_and_finishes",
        ),
        (
            "no progress stop bypass",
            GRAPH,
            "        elif current.no_progress >= self.budget(state).no_progress_limit:\n",
            f"        elif False:  # {SENTINEL}\n",
            "test_same_observation_from_different_tool_stops_for_no_progress",
        ),
        (
            "decision budget bypass in graph",
            AGENT,
            "        if used >= limit:\n",
            f"        if False:  # {SENTINEL}\n",
            "test_decision_budget_survives_observation_and_stops_next_model_call",
        ),
        (
            "raw HTML leaked into observation",
            GRAPH,
            "            \"interactive\": interactive,\n",
            "            \"interactive\": interactive,\n"
            f"            \"raw_html\": payload.get(\"raw_html\"),  # {SENTINEL}\n",
            "test_page_observation_is_redacted_bounded_and_drops_extra_fields",
        ),
        (
            "cross origin tool result accepted",
            GRAPH,
            "    if not url or urlsplit_origin(url) != expected_origin:\n",
            f"    if False:  # {SENTINEL}\n",
            "test_tool_failure_is_structured_and_not_retried",
        ),
        (
            "running action replayed",
            GRAPH,
            "    def tool(self, state: ExplorationState) -> dict[str, Any]:\n"
            "        action = NextAction.model_validate(state[\"authorized\"][\"action\"])\n"
            "        timeout = state[\"authorized\"][\"timeout_seconds\"]\n"
            "        record = self.journal.get(action.action_id)\n"
            "        if record is None:\n"
            "            return {\"stop\": _stop(\"ACTION_NOT_FOUND\")}\n"
            "        if record.status in {\"running\", \"unknown\"}:\n",
            "    def tool(self, state: ExplorationState) -> dict[str, Any]:\n"
            "        action = NextAction.model_validate(state[\"authorized\"][\"action\"])\n"
            "        timeout = state[\"authorized\"][\"timeout_seconds\"]\n"
            "        record = self.journal.get(action.action_id)\n"
            "        if record is None:\n"
            "            return {\"stop\": _stop(\"ACTION_NOT_FOUND\")}\n"
            f"        if False:  # {SENTINEL}\n",
            "test_running_action_recovers_without_replay_and_completed_result_is_reused",
        ),
        (
            "completed action not reused",
            GRAPH,
            "    def tool(self, state: ExplorationState) -> dict[str, Any]:\n"
            "        action = NextAction.model_validate(state[\"authorized\"][\"action\"])\n"
            "        timeout = state[\"authorized\"][\"timeout_seconds\"]\n"
            "        record = self.journal.get(action.action_id)\n"
            "        if record is None:\n"
            "            return {\"stop\": _stop(\"ACTION_NOT_FOUND\")}\n"
            "        if record.status in {\"running\", \"unknown\"}:\n"
            "            return {\"stop\": _stop(\"ACTION_RECOVERY_REQUIRED\")}\n"
            "        if record.status in {\"succeeded\", \"failed\"}:\n",
            "    def tool(self, state: ExplorationState) -> dict[str, Any]:\n"
            "        action = NextAction.model_validate(state[\"authorized\"][\"action\"])\n"
            "        timeout = state[\"authorized\"][\"timeout_seconds\"]\n"
            "        record = self.journal.get(action.action_id)\n"
            "        if record is None:\n"
            "            return {\"stop\": _stop(\"ACTION_NOT_FOUND\")}\n"
            "        if record.status in {\"running\", \"unknown\"}:\n"
            "            return {\"stop\": _stop(\"ACTION_RECOVERY_REQUIRED\")}\n"
            f"        if False:  # {SENTINEL}\n",
            "test_running_action_recovers_without_replay_and_completed_result_is_reused",
        ),
        (
            "budget replaced on resume",
            GRAPH,
            "            if budget is not None and budget != stored_budget:\n",
            f"            if False:  # {SENTINEL}\n",
            "test_resume_cannot_replace_budget",
        ),
        (
            "Pydantic result normalization bypass",
            GRAPH,
            "    if isinstance(value, ContractModel):\n",
            f"    if False:  # {SENTINEL}\n",
            "test_observation_results_are_plain_json_data",
        ),
        (
            "tool effect starts without running journal state",
            GRAPH,
            "        self.journal.mark_running(action.action_id)\n"
            "        try:\n"
            "            tool_fn = self.probe_fn if action.kind == \"probe_page\""
            " else self.snapshot_fn\n",
            f"        pass  # {SENTINEL}\n"
            "        try:\n"
            "            tool_fn = self.probe_fn if action.kind == \"probe_page\""
            " else self.snapshot_fn\n",
            "test_tool_marks_running_before_page_effect",
        ),
    ]
    try:
        baseline, failed, errors, passed = run_tests()
        require(
            baseline.returncode == 0 and passed and int(passed.group(1)) >= 1,
            "对照测试未全绿或未收集到用例",
            baseline,
        )
        print(f"BASELINE passed={passed.group(1)}")
        for name, relative, old, new, node in cases:
            restore()
            path = ROOT / relative
            text = path.read_text(encoding="utf-8")
            assert text.count(old) == 1, f"锚点不唯一：{name}"
            write(path, text.replace(old, new))
            assert SENTINEL in path.read_text(encoding="utf-8")
            result, failed, errors, _ = run_tests(node)
            require(
                result.returncode != 0 and failed == {node} and errors == 0,
                f"{name}：预期 {node}，实际 {sorted(failed)}，errors={errors}",
                result,
            )
            print(f"NEGATIVE PASS {name}: {node}")
    finally:
        restore()
    restored, failed, errors, passed = run_tests()
    require(
        restored.returncode == 0 and passed and int(passed.group(1)) >= 1,
        "还原后测试未复绿",
        restored,
    )
    for relative, original in originals.items():
        assert md5((ROOT / relative).read_text(encoding="utf-8")) == md5(original)
    print(f"RESTORED passed={passed.group(1)}; md5 逐字节还原")


if __name__ == "__main__":
    main()
