"""S7.4 负向验证：ForEachElement 起止索引的「含 end」语义。

注入：把 `end + 1` 改成 `end`（左闭右开）⇒ 影刀「含结束位置」契约被破坏，
`test_start_and_end_index_slice_inclusively` 与 `test_end_index_minus_one_means_last`
应当红；逐字节还原 + md5 核对。不接管道。
"""

from __future__ import annotations

import hashlib
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ORCH = ROOT / "src/rpa_core/runtime/orchestrator.py"

OLD = "upper = len(items) if end < 0 else min(end + 1, len(items))"
NEW = "upper = len(items) if end < 0 else min(end, len(items))"


def md5(path: Path) -> str:
    return hashlib.md5(path.read_bytes()).hexdigest()


def main() -> int:
    original = ORCH.read_bytes()
    before = md5(ORCH)
    try:
        text = ORCH.read_text(encoding="utf-8")
        assert text.count(OLD) == 1, f"锚点不唯一: {text.count(OLD)}"
        ORCH.write_bytes(text.replace(OLD, NEW).encode("utf-8"))
        proc = subprocess.run(
            [sys.executable, "-m", "pytest", "tests/unit/test_for_each_element.py", "-q"],
            cwd=ROOT, capture_output=True, text=True,
        )
        output = proc.stdout + proc.stderr
        failed = [line for line in output.splitlines() if line.startswith("FAILED")]
        hit = any("test_start_and_end_index_slice_inclusively" in line for line in failed)
        print(f"{'PASS' if proc.returncode != 0 and hit else 'FAIL'} 含 end 语义: "
              f"rc={proc.returncode}, hit={hit}")
        if proc.returncode == 0 or not hit:
            print(output[-1500:])
            return 1
        ORCH.write_bytes(original)
        assert md5(ORCH) == before
    finally:
        ORCH.write_bytes(original)
    assert md5(ORCH) == before
    print("NEGATIVE CHECK PASSED + restored byte-for-byte")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
