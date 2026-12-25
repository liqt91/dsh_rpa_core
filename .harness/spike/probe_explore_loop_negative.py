"""S6C 负向验证：8 组注入精确失败集 → 钉绿 → 逐字节 md5 还原 → 全量复绿。"""

from __future__ import annotations

import ast
import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
LOOP = ROOT / "src/rpa_core/ai_assist/explore_loop.py"
LG = ROOT / "src/rpa_core/ai_assist/langgraph_agent.py"
CONTRACTS = ROOT / "src/rpa_core/ai_assist/explore_contracts.py"
RP = ROOT / "src/rpa_core/ai_assist/real_provider.py"
TEST_FILE = "tests/contract/test_ai_assist_semantic_explore.py"
SENTINEL = "INJECTED_S6C_NEG"
STATE = ROOT / ".harness/spike/_nv_explore_loop_state.json"
PIN = "test_real_provider_decide_exploration_schema_and_response_validation"
PIN_ALT = "test_semantic_flag_on_missing_runner_or_provider_fails_closed"

PARAM_COUNTS = {
    "test_s6c_sort_results_outer_observation_and_ready_semantics": 1,
    "test_default_mode_still_uses_legacy_probe": 1,
    "test_semantic_flag_on_missing_runner_or_provider_fails_closed": 1,
    "test_non_completed_blockers_keep_tab_and_never_ready": 3,
    "test_budget_exceeded_never_sets_exploration_ready": 1,
    "test_target_blank_follows_new_tab_and_reads_new_snapshot": 1,
    "test_target_blank_unapproved_origin_never_reads_evil_dom": 1,
    "test_crash_after_click_before_observe_recover_never_replays": 1,
    "test_transport_timeout_after_fire_parent_stays_running_and_no_replay": 1,
    "test_repeated_semantic_action_after_dom_redraw_executes_only_once": 1,
    "test_pagination_end_target_and_forged_cursor": 1,
    "test_model_selector_injection_and_provider_timeout_never_execute_or_retry": 1,
    "test_real_provider_decide_exploration_schema_and_response_validation": 1,
    "test_type_text_and_results_never_plaintext_in_journal_db_and_parent_cached": 1,
    "test_false_finish_without_goal_predicate_rejected_then_real_click_completes": 1,
    "test_subloop_preflight_blocks_running_child_before_model_or_page": 1,
}
assert sum(PARAM_COUNTS.values()) == 18


def md5(data: bytes) -> str:
    return hashlib.md5(data).hexdigest()


def write_state(rows: list[dict]) -> None:
    STATE.write_bytes((json.dumps(rows, ensure_ascii=False) + "\n").encode("utf-8"))


def heal_state() -> None:
    if not STATE.exists():
        return
    for row in json.loads(STATE.read_text(encoding="utf-8")):
        path = Path(row["path"])
        raw = path.read_bytes()
        if SENTINEL.encode() in raw:
            path.write_bytes(bytes.fromhex(row["original_hex"]))
        assert md5(path.read_bytes()) == row["md5"], f"还原失败 {path}"
    STATE.unlink()


def run_pytest(names: list[str] | None = None) -> tuple[int, dict[str, int], set[str], str]:
    targets = [f"{TEST_FILE}::{name}" for name in names] if names else [TEST_FILE]
    try:
        proc = subprocess.run(
            [sys.executable, "-m", "pytest", "-o", "addopts=", "-q", *targets],
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=360,
        )
    except subprocess.TimeoutExpired as exc:
        raise AssertionError("pytest 超时（不是有效判据失败）") from exc
    output = proc.stdout + proc.stderr
    failed_m = re.search(r"(\d+) failed", output)
    passed_m = re.search(r"(\d+) passed", output)
    error_m = re.search(r"(\d+) error", output)
    failed = int(failed_m.group(1)) if failed_m else 0
    counts = {
        "failed": failed,
        "passed": int(passed_m.group(1)) if passed_m else 0,
        "error": int(error_m.group(1)) if error_m else 0,
    }
    names_found = set(re.findall(r"^FAILED .*?::(test_[^\s\[]+)", output, flags=re.M))
    return proc.returncode, counts, names_found, output


def main() -> None:
    heal_state()
    targets = [LOOP, LG, CONTRACTS, RP]
    backups = {path: path.read_bytes() for path in targets}
    manifest = [
        {
            "path": str(path),
            "original_hex": data.hex(),
            "md5": md5(data),
        }
        for path, data in backups.items()
    ]

    cases = [
        (
            "non_completed_forced_ready",
            LG,
            '        if result.status == "succeeded" and not result.output.get("blocked", False):\n'
            '            if not semantic_probe or semantic_completed:\n'
            '                current.exploration_ready = True',
            '        if True:  # INJECTED_S6C_NEG\n'
            '            current.exploration_ready = True',
            {
                "test_non_completed_blockers_keep_tab_and_never_ready",
                "test_budget_exceeded_never_sets_exploration_ready",
                "test_target_blank_unapproved_origin_never_reads_evil_dom",
                "test_pagination_end_target_and_forged_cursor",
                "test_model_selector_injection_and_provider_timeout_never_execute_or_retry",
            },
            7,
            PIN,
        ),
        (
            "missing_runner_no_fallback",
            LG,
            "        if self.semantic_runner is None:\n"
            '            raise AgentError("SEMANTIC_RUNNER_REQUIRED")',
            "        if False:  # INJECTED_S6C_NEG\n"
            '            raise AgentError("SEMANTIC_RUNNER_REQUIRED")',
            {"test_semantic_flag_on_missing_runner_or_provider_fails_closed"},
            1,
            PIN,
        ),
        (
            "parent_running_guard_bypass",
            LG,
            '        if record.status in {"running", "unknown"}:\n'
            '            return {"stop": _stop("ACTION_RECOVERY_REQUIRED")}\n'
            '        if record.status in {"succeeded", "failed"}:\n'
            '            result = self.journal.result_for_resume(action.action_id)\n'
            '            return {"tool_result": result.model_dump(mode="json"), "stop": None}\n'
            '        self.emit(action.kind, "running", redact_url(action.args["url"]))',
            "        if False:  # INJECTED_S6C_NEG\n"
            '            return {"stop": _stop("ACTION_RECOVERY_REQUIRED")}\n'
            '        if record.status in {"succeeded", "failed"}:\n'
            '            result = self.journal.result_for_resume(action.action_id)\n'
            '            return {"tool_result": result.model_dump(mode="json"), "stop": None}\n'
            '        self.emit(action.kind, "running", redact_url(action.args["url"]))',
            # 调用链核实：非中断终态的 recover 直接返回终态 checkpoint，不重入 tool()，
            # 故 transport_timeout 用例不依赖本守卫；中断重入 tool() 时本守卫被绕后
            # 由下一行 mark_running（仅许 started）兜底抛 INVALID_ACTION_STATUS（零重放但测试红）。
            {"test_crash_after_click_before_observe_recover_never_replays"},
            1,
            PIN,
        ),
        (
            "subloop_preflight_bypass",
            LOOP,
            '            if record.status in {"started", "running", "unknown"}:\n'
            '                raise AgentError("ACTION_RECOVERY_REQUIRED")',
            '            if False:  # INJECTED_S6C_NEG:\n'
            '                raise AgentError("ACTION_RECOVERY_REQUIRED")',
            {"test_subloop_preflight_blocks_running_child_before_model_or_page"},
            1,
            PIN,
        ),
        (
            "repeat_guard_bypass",
            LOOP,
            "                if node_sig_hash and (\n"
            "                    (snapshot.url, *semantic_key) in executed_semantic\n"
            "                ):",
            "                if False:  # INJECTED_S6C_NEG:\n",
            {"test_repeated_semantic_action_after_dom_redraw_executes_only_once"},
            1,
            PIN,
        ),
        (
            "new_tab_origin_preread_bypass",
            LOOP,
            "            if origin_of(new_url) not in set(run_scope.allowed_origins):\n"
            '                raise AgentError("ORIGIN_NOT_ALLOWED")',
            "            if False:  # INJECTED_S6C_NEG:\n"
            '                raise AgentError("ORIGIN_NOT_ALLOWED")',
            {"test_target_blank_unapproved_origin_never_reads_evil_dom"},
            1,
            PIN,
        ),
        (
            "confirmed_schema_regression",
            CONTRACTS,
            "    confirmed_expectations: dict[str, dict[str, Any]] = Field(default_factory=dict)",
            "    confirmed_expectations: dict[str, dict[str, str]] = Field(default_factory=dict)  # INJECTED_S6C_NEG",
            {
                "test_s6c_sort_results_outer_observation_and_ready_semantics",
                "test_false_finish_without_goal_predicate_rejected_then_real_click_completes",
            },
            2,
            PIN,
        ),
        (
            "provider_non_dict_accepted",
            RP,
            "        if not isinstance(document, dict):\n"
            '            raise ProviderError("invalid_response", "探索决策 JSON 顶层必须是对象")',
            "        if False:  # INJECTED_S6C_NEG:\n"
            '            raise ProviderError("invalid_response", "探索决策 JSON 顶层必须是对象")',
            {PIN},
            1,
            PIN_ALT,
        ),
    ]

    # 锚点预检（在写任何文件前一次性核唯一性）。
    for name, path, old, _new, _expected, _failed, _pin in cases:
        assert path.read_bytes().decode("utf-8").count(old) == 1, f"{name} 锚点不唯一"

    try:
        rc, counts, _, out = run_pytest()
        assert rc == 0 and counts == {"failed": 0, "passed": 18, "error": 0}, out
        print("[OK] baseline full green: 18 passed")

        for name, path, old, new, expected, expected_failed, pin in cases:
            assert pin not in expected
            subset = sorted(expected | {pin})
            subset_total = sum(PARAM_COUNTS[n] for n in subset)
            assert SENTINEL not in path.read_bytes().decode("utf-8")
            text = path.read_bytes().decode("utf-8")
            injected = text.replace(old, new, 1)
            assert SENTINEL in injected
            ast.parse(injected)
            write_state(manifest)
            path.write_bytes(injected.encode("utf-8"))
            try:
                rc, counts, names_found, output = run_pytest(subset)
                assert SENTINEL in path.read_text(encoding="utf-8"), f"{name} 注入未落盘"
                assert counts["error"] == 0 and counts["failed"] == expected_failed, (
                    f"{name} 计数异常 {counts}，期望 failed={expected_failed}\n{output[-2500:]}"
                )
                assert rc != 0 and names_found == expected, (
                    f"{name} 失败集不符：期望 {sorted(expected)}，实际 {sorted(names_found)}"
                )
                assert counts["passed"] == subset_total - expected_failed, (
                    f"{name} 钉绿未保持: {counts} vs 预期 passed={subset_total - expected_failed}"
                )
                print(f"[OK] {name}: 精确红 {sorted(names_found)}（{expected_failed} 例）；钉绿 {pin}")
            finally:
                path.write_bytes(backups[path])
                assert md5(path.read_bytes()) == md5(backups[path])
                write_state([])

        for path, data in backups.items():
            assert path.read_bytes() == data and md5(path.read_bytes()) == md5(data)
        rc, counts, _, out = run_pytest()
        assert rc == 0 and counts == {"failed": 0, "passed": 18, "error": 0}, out
        print("NEGATIVE VERIFICATION PASSED: 8 组 Python 注入，全部精确红、md5 还原并全量复绿")
    finally:
        for path, data in backups.items():
            current = path.read_bytes()
            if current != data and SENTINEL.encode() in current:
                path.write_bytes(data)
            assert path.read_bytes() == data
        if STATE.exists():
            STATE.unlink()


if __name__ == "__main__":
    main()
