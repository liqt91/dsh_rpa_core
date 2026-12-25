"""APA-S6A 负向验证：游标、结果分组与 JS 遮挡判据必须精确变红。"""
from __future__ import annotations

import hashlib
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TARGET = ROOT / "src/rpa_core/ai_assist/dom_snapshot.py"
TEST = "tests/contract/test_ai_assist_dom_snapshot.py"
SENTINEL = "INJECTED_APA_S6A"


def run_pytest(expected: set[str]) -> None:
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
    if expected:
        assert proc.returncode == 1, output
        assert failed == expected, (failed, expected, output)
        assert passed and int(passed.group(1)) >= 1, output
        assert errors is None, output
    else:
        assert proc.returncode == 0, output
        assert passed and int(passed.group(1)) == 8, output
        assert errors is None, output


def run_node(expected_red: bool) -> None:
    proc = subprocess.run(
        ["node", "scripts/check_dom_snapshot.mjs"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    if expected_red:
        assert proc.returncode != 0, proc.stdout + proc.stderr
        assert "边缘遮挡没有被多点采样发现" in proc.stderr, proc.stdout + proc.stderr
    else:
        assert proc.returncode == 0, proc.stdout + proc.stderr


def main() -> int:
    original = TARGET.read_bytes()
    if SENTINEL.encode() in original:
        raise RuntimeError("发现注入哨兵")
    digest = hashlib.md5(original).hexdigest()  # noqa: S324 - 还原核对
    cases = [
        (
            "cursor_signature",
            'if cursor != SnapshotStore._cursor(snapshot_id, offset):',
            'if False:  # INJECTED_APA_S6A',
            {"test_cursor_signature_and_cross_page_duplicates_are_rejected"},
        ),
        (
            "result_group",
            'if len(group_ids) != 1 or not next(iter(group_ids)):',
            'if False:  # INJECTED_APA_S6A',
            {"test_cross_group_content_and_foreign_link_are_rejected"},
        ),
        (
            "occlusion",
            'row.occluded = hits < samples;',
            'row.occluded = false;  // INJECTED_APA_S6A',
            set(),
        ),
    ]
    try:
        run_pytest(set())
        run_node(False)
        for name, old, new, expected in cases:
            text = original.decode("utf-8")
            assert text.count(old) == 1, (name, text.count(old))
            injected = text.replace(old, new)
            assert SENTINEL in injected
            TARGET.write_bytes(injected.encode("utf-8"))
            try:
                if name == "occlusion":
                    run_node(True)
                else:
                    run_pytest(expected)
                print(f"NEGATIVE_OK {name}")
            finally:
                TARGET.write_bytes(original)
                assert hashlib.md5(TARGET.read_bytes()).hexdigest() == digest  # noqa: S324
        run_pytest(set())
        run_node(False)
        gate = (ROOT / ".harness/scripts/check_all.py").read_text(encoding="utf-8")
        assert '"check_dom_snapshot.mjs"' in gate
    finally:
        TARGET.write_bytes(original)
        assert TARGET.read_bytes() == original
    print("APA_S6A_NEGATIVE_PASSED; source restored byte-for-byte")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
