"""负向验证：元素类模板的覆盖率判据与语序判据（M116-S6）拦不拦得住。

两组注入，各自打**不同**的判据：
  E 拿掉一条语序样例没覆盖的模板 → 只有「元素类必须有模板」红
  F 打乱一条被样例覆盖的模板语序 → 只有「摘要读起来像话」红

★ 这两条判据若只有一条真在跑，另一条会永远跟着红/绿，等于摆设。
"""

from __future__ import annotations

import hashlib
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PY = ROOT / ".venv" / "Scripts" / "python.exe"
PYTEST_FILE = "tests/contract/test_editor_card_summary.py"

GROUPS = [
    {
        "name": "E 拿掉 browser.queryAll 的模板",
        "path": ROOT / "commands/browser/queryAll.json",
        "old": ', "x-comment": "从%selector%批量读取元素"',
        "new": "",
        "expect_failed": 1,
        "expect_passed": 30,
        "expect_names": ["test_element_commands_declare_natural_language_comment"],
    },
    {
        "name": "F 打乱 desktop.getText 的语序",
        "path": ROOT / "commands/desktop/getText.json",
        "old": '"x-comment": "读取%elementId%的文本"',
        "new": '"x-comment": "%elementId%的文本读取"',
        "expect_failed": 1,
        "expect_passed": 30,
        "expect_names": ["test_element_command_summaries_read_like_sentences"],
    },
]


def md5(path: Path) -> str:
    return hashlib.md5(path.read_bytes()).hexdigest()


def run_pytest() -> tuple[int, int, int, list[str]]:
    proc = subprocess.run(
        [str(PY), "-m", "pytest", PYTEST_FILE, "--tb=no", "-p", "no:cacheprovider"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=300,
    )
    out = proc.stdout + proc.stderr
    names = re.findall(r"^FAILED \S+::(\S+)", out, re.M)
    failed = int(m.group(1)) if (m := re.search(r"(\d+) failed", out)) else 0
    passed = int(m.group(1)) if (m := re.search(r"(\d+) passed", out)) else 0
    error = int(m.group(1)) if (m := re.search(r"(\d+) error", out)) else 0
    return failed, passed, error, names


def main() -> int:
    bad = 0
    for group in GROUPS:
        path: Path = group["path"]
        before = md5(path)
        source = path.read_text(encoding="utf-8")
        old = group["old"]
        assert source.count(old) == 1, f"{group['name']}：锚点命中 {source.count(old)} 次"
        path.write_text(source.replace(old, group["new"]), encoding="utf-8", newline="\n")
        print(f"\n=== {group['name']} ===")
        try:
            assert md5(path) != before, "注入没写进文件"
            # 注入后必须仍是合法 JSON：否则整批用例都会红，看着像判据灵，实际是语法错。
            import json

            json.loads(path.read_text(encoding="utf-8"))
            failed, passed, error, names = run_pytest()
            print(f"pytest: {failed} failed / {passed} passed / {error} error")
            ok = (
                failed == group["expect_failed"]
                and passed == group["expect_passed"]
                and error == 0
                and sorted(names) == sorted(group["expect_names"])
            )
            if not ok:
                print(f"  实际红名单：{names}")
                print(f"  期望红名单：{group['expect_names']}")
            print("  命中" if ok else "  !! 没打中预期判据")
            bad += 0 if ok else 1
        finally:
            path.write_text(source, encoding="utf-8", newline="\n")
            if md5(path) != before:
                print("  !! 还原后 md5 不一致", file=sys.stderr)
                bad += 1

    print("\n=== 还原后复跑 ===")
    failed, passed, error, _ = run_pytest()
    print(f"pytest {passed} passed / {failed} failed / {error} error")
    if failed or error or passed != 31:
        bad += 1

    print("\nNEGATIVE VERIFICATION PASSED" if bad == 0 else f"\nNEGATIVE VERIFICATION FAILED ({bad})")
    return 0 if bad == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
