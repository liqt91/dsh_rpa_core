"""对独立探索试验的三组关键判据做负向验证；进程结束必须逐字节还原。"""
from __future__ import annotations

import ast
import hashlib
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TARGET = ROOT / "scripts" / "real_model_guided_explore.py"
TEST = "tests/contract/test_real_model_guided_explore.py"
SENTINEL = "INJECTED_RPA_GUIDED_EXPLORE"


def run_pytest(expected_failures: set[str]) -> None:
    proc = subprocess.run(
        [sys.executable, "-m", "pytest", "-v", TEST],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=90,
        check=False,
    )
    output = proc.stdout + proc.stderr
    failed = set(re.findall(r"^FAILED\s+([^:\s]+::[^\s]+)", output, re.M))
    failed = {item.removeprefix(TEST + "::") for item in failed}
    passed = re.search(r"(\d+) passed", output)
    errors = re.search(r"(\d+) error", output)
    if expected_failures:
        assert proc.returncode == 1, output
        assert failed == expected_failures, (failed, expected_failures, output)
        assert passed and int(passed.group(1)) >= 1, output
        assert errors is None, output
    else:
        assert proc.returncode == 0, output
        assert not failed, output
        assert passed and int(passed.group(1)) == 25, output
        assert errors is None, output


def main() -> int:
    original = TARGET.read_bytes()
    if SENTINEL.encode() in original:
        raise RuntimeError("发现上轮注入哨兵，拒绝继续")
    digest = hashlib.md5(original).hexdigest()  # noqa: S324 - 仅用于逐字节还原核对
    cases = [
        (
            "target_signature",
            'if len(matches) != 1:\n        raise ObservationChanged("TARGET_SIGNATURE_STALE")',
            'if len(matches) > 1:  # INJECTED_RPA_GUIDED_EXPLORE\n'
            '        raise ObservationChanged("TARGET_SIGNATURE_STALE")',
            {"test_revalidate_action_rejects_changed_target_signature"},
        ),
        (
            "observation_epoch",
            'and baseline.get("revision") == current.get("revision")',
            'and True  # INJECTED_RPA_GUIDED_EXPLORE',
            {"test_observation_watch_detects_change_while_model_is_running"},
        ),
        (
            "navigation_context",
            'baseline.get("url") == current.get("url")',
            'True  # INJECTED_RPA_GUIDED_EXPLORE',
            {
                "test_revalidate_action_rejects_navigation_before_fire",
                "test_only_context_change_requires_replan",
            },
        ),
        (
            "covered_evidence",
            'if item.get("in_viewport") and (item.get("occluded") is True or clipped):',
            'if False:  # INJECTED_RPA_GUIDED_EXPLORE',
            {"test_covered_evidence_node_blocks_completion_regardless_of_dom_text"},
        ),
        (
            "layout_overlap",
            'if not 0.02 <= ratio <= 0.95:',
            'if not 0.95 <= ratio <= 0.95:  # INJECTED_RPA_GUIDED_EXPLORE',
            {"test_layout_overlap_detects_fixed_header_over_sticky_sidebar"},
        ),
        (
            "result_content_whitespace",
            'return "".join(str(value or "").split())',
            'return str(value or "")  # INJECTED_RPA_GUIDED_EXPLORE',
            {"test_result_group_ignores_layout_whitespace_but_not_content"},
        ),
        (
            "result_group_rebase",
            'if len(matches) > 1 and _normalized_text(source.get("group_text")):',
            'if False:  # INJECTED_RPA_GUIDED_EXPLORE',
            {"test_result_evidence_rebases_ambiguous_container_by_group_text"},
        ),
        (
            "result_group_view",
            'if not entry["text"] or not entry["links"]:',
            'if True:  # INJECTED_RPA_GUIDED_EXPLORE',
            {"test_result_group_view_exposes_card_text_link_and_evidence"},
        ),
        (
            "result_group",
            'if len(group_ids) != 1 or not next(iter(group_ids)):',
            'if False:  # INJECTED_RPA_GUIDED_EXPLORE',
            {"test_result_group_rejects_cross_card_evidence"},
        ),
        (
            "result_group_link",
            'if item.url.rstrip("/") not in group_links:',
            'if False:  # INJECTED_RPA_GUIDED_EXPLORE',
            {"test_result_group_rejects_link_from_another_card"},
        ),
        (
            "result_direct_link",
            'return url.rstrip("/") != current_url.strip().rstrip("/")',
            'return True  # INJECTED_RPA_GUIDED_EXPLORE',
            {"test_result_link_must_identify_result_not_search_page"},
        ),
        (
            "risk_text_scope",
            'if (shortText && /关注|点赞|收藏|分享|follow|like/i.test(text)) return \'follow\';',
            'if (/关注|点赞|收藏|分享|follow|like/i.test(text)) return \'follow\';  '
            '// INJECTED_RPA_GUIDED_EXPLORE',
            {"test_risk_keywords_do_not_turn_long_result_title_into_follow_button"},
        ),
        (
            "closed_selection_panel",
            'if state.get("found") or not trigger_text:\n        return state',
            'if True:  # INJECTED_RPA_GUIDED_EXPLORE\n        return state',
            {"test_selection_verification_reopens_closed_panel_before_judging"},
        ),
        (
            "decision_protocol",
            'if raw.get("action") != "act":\n        raw["operation"] = None',
            'if False:  # INJECTED_RPA_GUIDED_EXPLORE\n        raw["operation"] = None',
            {
                "test_decision_parser_clears_operation_for_non_action_decision",
                "test_decision_parser_converts_action_wrapped_observe",
            },
        ),
        (
            "page_error_classifier",
            'match = title_match or body_match',
            'match = title_match  # INJECTED_RPA_GUIDED_EXPLORE',
            {"test_page_error_status_ignores_numbers_in_normal_content"},
        ),
        (
            "host_circuit",
            'state = "cooldown" if self.consecutive_errors >= 2 else "suspected"',
            'state = "cooldown" if self.consecutive_errors > 2 else "suspected"  '
            '# INJECTED_RPA_GUIDED_EXPLORE',
            {"test_host_circuit_opens_on_second_error_and_recovers_only_after_normal_page"},
        ),
    ]
    try:
        run_pytest(set())
        for name, old, new, expected in cases:
            text = original.decode("utf-8")
            assert text.count(old) == 1, (name, text.count(old))
            injected = text.replace(old, new)
            assert SENTINEL in injected
            ast.parse(injected)
            TARGET.write_bytes(injected.encode("utf-8"))
            try:
                run_pytest(expected)
                print(f"NEGATIVE_OK {name}: {sorted(expected)}")
            finally:
                TARGET.write_bytes(original)
                assert hashlib.md5(TARGET.read_bytes()).hexdigest() == digest  # noqa: S324
        run_pytest(set())
    finally:
        TARGET.write_bytes(original)
        assert TARGET.read_bytes() == original
        assert SENTINEL.encode() not in TARGET.read_bytes()
    print("NEGATIVE_VERIFICATION_PASSED; source restored byte-for-byte")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
