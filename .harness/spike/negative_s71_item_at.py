"""S7.1 负向验证：data.itemAt 的越界判据与保类型输出。

两刀，各自证明「判据真的会红」：
  ① 去掉 `index >= len` 判据 → 越界变体从红转绿（矩阵 errorCode 期望落空）；
  ② 把输出 item 强制转成 str → 元素对象保型变体红。

★ 逐字节还原 + md5 核对（与 S6 同口径）。不接管道，避免 BrokenPipe 打断 restore。
"""

from __future__ import annotations

import hashlib
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
WORKER = ROOT / "src/rpa_core/workers/python_worker.py"
MANIFEST = ROOT / "commands/data/itemAt.json"

CUT_GUARD_OLD = '''        if index < 0 or index >= len(items):
            return CommandResult.failure(
                ErrorCode.INVALID_INPUT,
                f"index {index} out of range for list of length {len(items)}",
            )
'''
CUT_GUARD_NEW = '''        if index < 0:
            return CommandResult.failure(
                ErrorCode.INVALID_INPUT,
                f"index {index} out of range for list of length {len(items)}",
            )
'''

FORCE_STR_OLD = '''        return CommandResult.success(
            value=items[index], outputs={"item": items[index]}
        )
'''
FORCE_STR_NEW = '''        return CommandResult.success(
            value=str(items[index]), outputs={"item": str(items[index])}
        )
'''

CHECKS = [
    ("越界判据", WORKER, CUT_GUARD_OLD, CUT_GUARD_NEW, "index-equal-length-is-error"),
    ("保类型输出", WORKER, FORCE_STR_OLD, FORCE_STR_NEW, "element-object-passes-through-with-type"),
]


def md5(path: Path) -> str:
    return hashlib.md5(path.read_bytes()).hexdigest()


def run_matrix() -> tuple[int, str]:
    import os

    env = dict(os.environ, RPA_COMMAND_MATRIX="1")
    proc = subprocess.run(
        [sys.executable, "-m", "pytest", "tests/commands/test_data_matrix.py", "-q", "-k", "itemAt"],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
    )
    return proc.returncode, proc.stdout + proc.stderr


def main() -> int:
    originals = {path: path.read_bytes() for _, path, *_ in CHECKS}
    before = {path: md5(path) for path in originals}
    try:
        for label, path, old, new, variant in CHECKS:
            text = path.read_text(encoding="utf-8")
            if text.count(old) != 1:
                print(f"FAIL {label}: 注入锚点不唯一（count={text.count(old)}）")
                return 2
            path.write_bytes(text.replace(old, new).encode("utf-8"))
            rc, output = run_matrix()
            failed = [line for line in output.splitlines() if line.startswith("FAILED")]
            hit = any(variant in line for line in failed)
            print(f"{'PASS' if rc != 0 and hit else 'FAIL'} {label}: rc={rc}, 命中={variant}={hit}")
            if rc == 0 or not hit:
                print(output[-1200:])
                return 1
            path.write_bytes(originals[path])
            assert md5(path) == before[path], f"{path} 还原 md5 不一致"
    finally:
        for path, data in originals.items():
            path.write_bytes(data)
    for path, digest in before.items():
        assert md5(path) == digest, f"{path} 最终 md5 不一致"
    print("ALL NEGATIVE CHECKS PASSED + restored byte-for-byte")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
