"""S6B 负向验证：逐组注入 → 精确失败集 → 逐字节 md5 还原。"""

from __future__ import annotations

import ast
import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
POLICY = ROOT / "src/rpa_core/ai_assist/explore_policy.py"
RUNTIME = ROOT / "src/rpa_core/ai_assist/explore_runtime.py"
DOM = ROOT / "src/rpa_core/ai_assist/dom_snapshot.py"
JS_GATE = ROOT / "scripts/check_dom_snapshot.mjs"
TEST = "tests/contract/test_ai_assist_explore_runtime.py"
SENTINEL = "INJECTED_S6B_NEG"
STATE = ROOT / ".harness/spike/_nv_explore_policy_state.json"

TESTS = [
    "test_unknown_node_arbitrary_selector_and_budget_are_rejected",
    "test_top_frame_and_iframe_same_selector_never_cross_hit",
    "test_stale_url_goal_or_target_signature_stops_before_fire",
    "test_unrelated_dom_redraw_rebinds_selector_on_same_semantic_node",
    "test_risk_login_password_and_captcha_boundaries_execute_zero",
    "test_selection_not_applied_retries_once_and_cannot_finish_or_replay",
    "test_closed_filter_panel_reopens_once_for_selection_verification",
    "test_closed_panel_reopen_transport_unknown_is_not_swallowed",
    "test_two_502_open_circuit_no_third_read_and_survive_restart",
    "test_recovery_requires_fresh_verify_and_old_grant_cannot_replay",
    "test_transport_timeout_stays_running_and_blocks_replay",
    "test_frame_url_mismatch_and_press_enter_url_predicate",
]


def md5(data: bytes) -> str:
    return hashlib.md5(data).hexdigest()


def write_state(rows: list[dict]) -> None:
    STATE.write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")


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


def run_pytest() -> tuple[int, dict[str, int], set[str], str]:
    try:
        proc = subprocess.run(
            [sys.executable, "-m", "pytest", "-o", "addopts=", "-q", TEST],
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=120,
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
    names = set(re.findall(r"^FAILED .*?::(test_[^\s\[]+)", output, flags=re.M))
    return proc.returncode, counts, names, output


def main() -> None:
    heal_state()
    targets = [POLICY, RUNTIME]
    backups = {path: path.read_bytes() for path in targets}
    manifest = [
        {
            "path": str(path),
            "original_hex": data.hex(),
            "md5": md5(data),
        }
        for path, data in backups.items()
    ]
    total_cases = 0

    try:
        rc, counts, _, out = run_pytest()
        total_cases = counts["passed"]
        assert rc == 0 and total_cases == 25 and counts["failed"] == 0 and counts["error"] == 0, out
        pin = "test_finish_requires_current_predicate_group_link_and_clear_evidence"

        cases = [
            (
                "risk_unauthorized",
                [
                    (
                        POLICY,
                        '            if not risk_authorized:\n                raise AgentError("RISK_ACTION_AUTH_REQUIRED")',
                        '            if False:  # INJECTED_S6B_NEG\n                raise AgentError("RISK_ACTION_AUTH_REQUIRED")',
                    )
                ],
                {"test_risk_login_password_and_captcha_boundaries_execute_zero"},
            ),
            (
                "iframe_cross_hit",
                [
                    (
                        POLICY,
                        '        if node.frame_id != "0":\n            # 扩展当前 page.call/cdp.click 只执行顶层；绝不拿同 selector 点顶层冒充 iframe。\n            raise AgentError("FRAME_EXECUTION_UNSUPPORTED")',
                        '        if False:  # INJECTED_S6B_NEG\n            raise AgentError("FRAME_EXECUTION_UNSUPPORTED")',
                    )
                ],
                {"test_top_frame_and_iframe_same_selector_never_cross_hit"},
            ),
            (
                "context_guard_bypass",
                [
                    (
                        POLICY,
                        '        if baseline.url != current.url or baseline.goal_revision != current.goal_revision:\n            raise AgentError("OBSERVATION_CONTEXT_CHANGED")',
                        '        if False:  # INJECTED_S6B_NEG\n            raise AgentError("OBSERVATION_CONTEXT_CHANGED")',
                    ),
                    (
                        RUNTIME,
                        '        if snapshot.url != grant.baseline.url:\n            raise AgentError("UNEXPECTED_NAVIGATION")',
                        '        if False:  # INJECTED_S6B_NEG\n            raise AgentError("UNEXPECTED_NAVIGATION")',
                    ),
                ],
                {
                    "test_stale_url_goal_or_target_signature_stops_before_fire",
                    "test_recovery_requires_fresh_verify_and_old_grant_cannot_replay",
                },
            ),
            (
                "selector_in_semantic_signature",
                [
                    (
                        POLICY,
                        "        node.target_url,\n        node.action_tag,\n    )",
                        "        node.target_url,\n        node.action_tag,\n        node.selector,  # INJECTED_S6B_NEG\n    )",
                    )
                ],
                {"test_unrelated_dom_redraw_rebinds_selector_on_same_semantic_node"},
            ),
            (
                "goal_predicate_bypass",
                [
                    (
                        POLICY,
                        '            if not evaluate_predicate(stored, predicate):\n                raise AgentError("TARGET_STATE_NOT_APPLIED")',
                        '            if False:  # INJECTED_S6B_NEG\n                raise AgentError("TARGET_STATE_NOT_APPLIED")',
                    )
                ],
                {"test_selection_not_applied_retries_once_and_cannot_finish_or_replay"},
            ),
            (
                "closed_panel_no_reopen",
                [
                    (
                        RUNTIME,
                        "        if len(triggers) != 1:\n            return False, fresh, False",
                        "        if True:  # INJECTED_S6B_NEG\n            return False, fresh, False",
                    )
                ],
                {
                    "test_closed_filter_panel_reopens_once_for_selection_verification",
                    "test_closed_panel_reopen_transport_unknown_is_not_swallowed",
                },
            ),
            (
                "circuit_open_bypass",
                [
                    (
                        POLICY,
                        '        if state in blocked:\n            raise AgentError("HOST_CIRCUIT_OPEN")',
                        '        if False:  # INJECTED_S6B_NEG\n            raise AgentError("HOST_CIRCUIT_OPEN")',
                    )
                ],
                {"test_two_502_open_circuit_no_third_read_and_survive_restart"},
            ),
            (
                "verify_health_bypass",
                [
                    (
                        POLICY,
                        '        if not healthy:\n            self._save(',
                        '        if False:  # INJECTED_S6B_NEG\n            self._save(',
                    )
                ],
                {"test_recovery_requires_fresh_verify_and_old_grant_cannot_replay"},
            ),
            (
                "running_and_finished_guard_pair",
                [
                    (
                        RUNTIME,
                        '        if record.status in {"running", "unknown"}:\n            raise AgentError("ACTION_RECOVERY_REQUIRED")\n        if record.status != "started":\n            raise AgentError("REPEATED_ACTION")',
                        "        if record.status == '__never__':  # INJECTED_S6B_NEG\n            raise AgentError('REPEATED_ACTION')",
                    )
                ],
                {
                    "test_transport_timeout_stays_running_and_blocks_replay",
                    "test_selection_not_applied_retries_once_and_cannot_finish_or_replay",
                },
            ),
            (
                "frame_url_mismatch_bypass",
                [
                    (
                        POLICY,
                        '        if frame_url != snapshot.url:\n            raise AgentError("FRAME_TARGET_MISMATCH")',
                        '        if False:  # INJECTED_S6B_NEG\n            raise AgentError("FRAME_TARGET_MISMATCH")',
                    )
                ],
                {"test_frame_url_mismatch_and_press_enter_url_predicate"},
            ),
        ]

        for name, edits, expected in cases:
            touched = sorted({path for path, _, _ in edits}, key=str)
            patched: dict[Path, bytes] = {}
            for path in touched:
                text = path.read_bytes().decode("utf-8")
                assert SENTINEL not in text
                for edit_path, old, new in edits:
                    if edit_path != path:
                        continue
                    assert text.count(old) == 1, f"{name} 锚点不唯一"
                    text = text.replace(old, new, 1)
                assert SENTINEL in text
                ast.parse(text)
                patched[path] = text.encode("utf-8")
            write_state(manifest)
            for path, raw in patched.items():
                path.write_bytes(raw)
            try:
                rc, counts, names, output = run_pytest()
                for path in touched:
                    assert SENTINEL in path.read_text(encoding="utf-8"), f"{name} 注入未落盘"
                assert counts["failed"] == len(expected) and counts["error"] == 0, (
                    f"{name} 计数异常 {counts}\n{output[-2500:]}"
                )
                assert rc != 0 and names == expected, (
                    f"{name} 失败集不符：期望 {sorted(expected)}，实际 {sorted(names)}"
                )
                assert counts["passed"] + counts["failed"] == total_cases
                assert pin not in names
                print(f"[OK] {name}: 精确红 {sorted(names)}；钉绿 {pin}")
            finally:
                for path in touched:
                    path.write_bytes(backups[path])
                    assert md5(path.read_bytes()) == md5(backups[path])
                write_state([])

        # Node 真跑选中态判据（JS 方向）。
        dom_backup = DOM.read_bytes()
        manifest.append(
            {
                "path": str(DOM),
                "original_hex": dom_backup.hex(),
                "md5": md5(dom_backup),
            }
        )
        text = dom_backup.decode("utf-8")
        old = "    row.selected = Boolean(aria || extra.length);"
        assert text.count(old) == 1
        injected = text.replace(old, "    row.selected = false; // INJECTED_S6B_NEG", 1)
        write_state(manifest)
        DOM.write_bytes(injected.encode("utf-8"))
        try:
            proc = subprocess.run(
                ["node", str(JS_GATE)],
                cwd=ROOT,
                capture_output=True,
                text=True,
                timeout=30,
            )
            assert proc.returncode != 0 and "选中态证据缺失" in (proc.stderr + proc.stdout), (
                proc.stdout + proc.stderr
            )
            print("[OK] js_selection_flag: Node 真跑精确报「选中态证据缺失」")
        finally:
            DOM.write_bytes(dom_backup)
            assert md5(DOM.read_bytes()) == md5(dom_backup)
            STATE.unlink()

        for path, data in backups.items():
            assert path.read_bytes() == data and md5(path.read_bytes()) == md5(data)
        rc, counts, _, out = run_pytest()
        assert rc == 0 and counts == {"failed": 0, "passed": total_cases, "error": 0}, out
        print(f"NEGATIVE VERIFICATION PASSED: {len(cases)} 组 Python 注入 + 1 组 JS 注入，全部还原复绿")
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
