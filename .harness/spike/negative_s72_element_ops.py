"""S7.2 负向验证：三条元素操作命令的 element 展开与 matchIndex 注入。

两刀：
  ① 删掉 `browser.setValue` 的 element 字面量分支 → 该命令 element 变体红；
  ② 删掉 `_phase_d_method_args` 的 matchIndex 注入 → setValue/setAttribute 的
     element 变体因 `onlyCall.args.matchIndex` 落空而红。

逐字节还原 + md5 核对。不接管道。
"""

from __future__ import annotations

import hashlib
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
EXEC = ROOT / "src/rpa_core/executors/browser.py"

CUT_BRANCH_OLD = '''        elif command == "browser.setValue":
            element_value = inputs.get("element")
'''
CUT_BRANCH_NEW = '''        elif command == "browser.setValue_TASK":
            element_value = inputs.get("element")
'''

CUT_MATCH_OLD = '''        match_index = (
            {"matchIndex": inputs["_matchIndex"]} if "_matchIndex" in inputs else {}
        )
'''
CUT_MATCH_NEW = '''        match_index = {}
'''

CHECKS = [
    ("setValue element 分支", CUT_BRANCH_OLD, CUT_BRANCH_NEW, "browser.setValue::element-object-operates-by-index"),
    ("phase_d matchIndex 注入", CUT_MATCH_OLD, CUT_MATCH_NEW, "browser.setAttribute::element-object-operates-by-index"),
]


def md5(path: Path) -> str:
    return hashlib.md5(path.read_bytes()).hexdigest()


def run_matrix() -> tuple[int, str]:
    env = dict(os.environ, RPA_COMMAND_MATRIX="1")
    proc = subprocess.run(
        [sys.executable, "-m", "pytest", "tests/commands/test_browser_matrix.py",
         "-q", "-k", "element-object-operates-by-index"],
        cwd=ROOT, env=env, capture_output=True, text=True,
    )
    return proc.returncode, proc.stdout + proc.stderr


def main() -> int:
    original = EXEC.read_bytes()
    before = md5(EXEC)
    try:
        for label, old, new, variant in CHECKS:
            text = EXEC.read_text(encoding="utf-8")
            if text.count(old) != 1:
                print(f"FAIL {label}: 锚点不唯一（count={text.count(old)}）")
                return 2
            EXEC.write_bytes(text.replace(old, new).encode("utf-8"))
            rc, output = run_matrix()
            failed = [line for line in output.splitlines() if line.startswith("FAILED")]
            hit = any(variant in line for line in failed)
            print(f"{'PASS' if rc != 0 and hit else 'FAIL'} {label}: rc={rc}, 命中={variant}={hit}")
            if rc == 0 or not hit:
                print(output[-1500:])
                return 1
            EXEC.write_bytes(original)
            assert md5(EXEC) == before
    finally:
        EXEC.write_bytes(original)
    assert md5(EXEC) == before
    print("ALL NEGATIVE CHECKS PASSED + restored byte-for-byte")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
