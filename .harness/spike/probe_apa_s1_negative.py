"""APA-S1 负向验证：精准放宽实现，检查预期契约用例变红并逐字节还原。"""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TEST = "tests/contract/test_ai_assist_apa_s1.py"
AGENT = "src/rpa_core/ai_assist/agent.py"
CONTRACTS = "src/rpa_core/ai_assist/contracts.py"
STATE = ROOT / "_sandbox/apa_s1_negative_state.json"
SENTINEL = "INJECTED_APA_S1"
TARGETS = (AGENT, CONTRACTS)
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


def run_tests() -> tuple[subprocess.CompletedProcess, set[str], int, int]:
    result = subprocess.run(
        [sys.executable, "-m", "pytest", TEST],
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
    return (
        result,
        failed,
        int(errors.group(1)) if errors else 0,
        int(passed.group(1)) if passed else 0,
    )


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
            "unknown action error contract",
            AGENT,
            "    if kind not in ACTION_ARG_MODELS:\n",
            f"    if False:  # {SENTINEL}\n",
            {"test_unknown_and_runtime_actions_are_rejected"},
        ),
        (
            "forbidden apply/run error contract",
            AGENT,
            "    if kind in _FORBIDDEN_MODEL_ACTIONS:\n",
            f"    if False:  # {SENTINEL}\n",
            {"test_unknown_and_runtime_actions_are_rejected"},
        ),
        (
            "argument schema bypass",
            AGENT,
            "        args = ACTION_ARG_MODELS[action.kind].model_validate(action.args)\n",
            f"        args = ACTION_ARG_MODELS[action.kind].model_construct(  # {SENTINEL}\n"
            "            **action.args\n"
            "        )\n",
            {"test_each_action_uses_its_own_argument_schema"},
        ),
        (
            "model forged ready accepted",
            CONTRACTS,
            "    reason: str = Field(default=\"\", max_length=500)\n",
            "    reason: str = Field(default=\"\", max_length=500)\n"
            f"    model_config = ConfigDict(extra=\"allow\")  # {SENTINEL}\n",
            {"test_invalid_envelope_and_forged_system_state_are_rejected"},
        ),
        (
            "stale state bypass",
            AGENT,
            "        if action.state_version != state.state_version:\n",
            f"        if False:  # {SENTINEL}\n",
            {"test_stale_state_version_is_rejected_before_action_starts"},
        ),
        (
            "finish ready gate bypass",
            AGENT,
            "        if action.kind == \"finish\" and not (state.ready or state.exploration_ready):\n",
            f"        if False:  # {SENTINEL}\n",
            {"test_finish_requires_system_ready_and_terminal_state_rejects_more_actions"},
        ),
        (
            "repair transition gate bypass",
            AGENT,
            "        if action.kind == \"repair_draft\" and not (\n",
            f"        if False and (  # {SENTINEL}\n",
            {"test_repair_requires_a_failed_draft_validation"},
        ),
        (
            "page authorization bypass",
            AGENT,
            "        if state.authorized_probe_url != url:\n",
            f"        if False:  # {SENTINEL}\n",
            {
                "test_page_actions_require_explicit_url_authorization",
                "test_new_url_requires_new_authorization_even_on_same_origin",
            },
        ),
        (
            "origin scope bypass",
            AGENT,
            "        if _origin(url) not in {_origin(item) for item in scope.allowed_origins}:\n",
            f"        if False:  # {SENTINEL}\n",
            {"test_authorized_url_still_requires_origin_in_run_scope"},
        ),
        (
            "all budget gates bypass",
            AGENT,
            "        if used >= limit:\n",
            f"        if False:  # {SENTINEL}\n",
            {
                "test_decision_budget_is_fail_closed",
                "test_every_action_budget_stops_before_journal_write",
            },
        ),
        (
            "authorized timeout discarded",
            AGENT,
            "        return AuthorizedAction(action, self.budget.tool_timeout_seconds)\n",
            f"        return AuthorizedAction(action, 300)  # {SENTINEL}\n",
            {"test_fake_decision_provider_runs_through_policy_and_starts_journal"},
        ),
        (
            "database duplicate guard bypass",
            AGENT,
            "            with self._connection() as connection:\n"
            "                connection.execute(\n"
            "                    \"\"\"\n"
            "                    INSERT INTO action_journal (\n",
            "            with self._connection() as connection:\n"
            f"                # {SENTINEL}\n"
            "                connection.execute(\n"
            "                    \"\"\"\n"
            "                    INSERT OR REPLACE INTO action_journal (\n",
            {"test_duplicate_action_id_is_rejected_by_policy_and_database"},
        ),
        (
            "tool result identity bypass",
            AGENT,
            "        if record.state_version != result.state_version:\n",
            f"        if False:  # {SENTINEL}\n",
            {"test_result_identity_status_and_double_completion_are_checked"},
        ),
        (
            "started/unknown recovery bypass",
            AGENT,
            "        if record.status in {\"started\", \"running\", \"unknown\"}:\n",
            f"        if False:  # {SENTINEL}\n",
            {"test_started_or_unknown_action_requires_recovery_after_reopen"},
        ),
    ]
    try:
        baseline = run_tests()
        require(
            baseline[0].returncode == 0 and baseline[3] >= 1 and not baseline[1],
            "对照测试未全绿或未收集到用例",
            baseline[0],
        )
        print(f"BASELINE passed={baseline[3]}")
        for name, relative, old, new, expected in cases:
            restore()
            path = ROOT / relative
            text = path.read_text(encoding="utf-8")
            assert text.count(old) == 1, f"锚点不唯一：{name}"
            write(path, text.replace(old, new))
            injected = (ROOT / relative).read_text(encoding="utf-8")
            assert SENTINEL in injected
            result, failed, errors, _ = run_tests()
            require(
                result.returncode != 0 and failed == expected and errors == 0,
                f"{name}：预期 {sorted(expected)}，实际 {sorted(failed)}，errors={errors}",
                result,
            )
            print(f"NEGATIVE PASS {name}: {sorted(failed)}")
    finally:
        restore()
    restored = run_tests()
    require(
        restored[0].returncode == 0 and restored[3] >= 1 and not restored[1],
        "还原后测试未复绿",
        restored[0],
    )
    for relative, original in originals.items():
        assert md5((ROOT / relative).read_text(encoding="utf-8")) == md5(original)
    print(f"RESTORED passed={restored[3]}; md5 逐字节还原")


if __name__ == "__main__":
    main()
