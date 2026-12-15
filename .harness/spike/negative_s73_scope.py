"""S7.3 负向验证：关联父元素 scope 的转发与 fail-closed。

两刀：
  ① 删掉执行器 `_phase_d_method_args` 的 scopeSelector 转发 → 矩阵 scope 变体红；
  ② 把扩展 `scopeParent` 的「父元素找不到 → null」改成「退化成 document」→
     JS 判据「找不到不退化成全文档搜索」红。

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
BG = ROOT / "extension/background.js"

CUT_FORWARD_OLD = '''        if command == "browser.getElements":
            scope = str(inputs.get("scopeSelector") or "")
            return {"scopeSelector": scope, **match_index} if scope else {**match_index}
'''
CUT_FORWARD_NEW = '''        if command == "browser.getElements_TASK":
            scope = str(inputs.get("scopeSelector") or "")
            return {"scopeSelector": scope, **match_index} if scope else {**match_index}
'''
CUT_FALLBACK_OLD = '''    const found = document.querySelector(raw.replace(/^xpath:/, ""));
    return found || null;
'''
CUT_FALLBACK_NEW = '''    const found = document.querySelector(raw.replace(/^xpath:/, ""));
    return found || document;
'''

CHECKS = [
    (EXEC, CUT_FORWARD_OLD, CUT_FORWARD_NEW,
     [sys.executable, "-m", "pytest", "tests/commands/test_browser_matrix.py",
      "-q", "-k", "scope-selector-is-forwarded"],
     "scope-selector-is-forwarded"),
    (BG, CUT_FALLBACK_OLD, CUT_FALLBACK_NEW,
     ["node", "scripts/check_selector_query_kinds.mjs"],
     "关联父元素找不到时不退化成全文档搜索"),
]


def md5(path: Path) -> str:
    return hashlib.md5(path.read_bytes()).hexdigest()


def main() -> int:
    originals = {path: path.read_bytes() for path, *_ in CHECKS}
    before = {path: md5(path) for path in originals}
    try:
        for path, old, new, cmd, needle in CHECKS:
            text = path.read_text(encoding="utf-8")
            if text.count(old) != 1:
                print(f"FAIL {path.name}: 锚点不唯一（count={text.count(old)}）")
                return 2
            path.write_bytes(text.replace(old, new).encode("utf-8"))
            env = dict(os.environ, RPA_COMMAND_MATRIX="1")
            proc = subprocess.run(cmd, cwd=ROOT, env=env, capture_output=True, text=True)
            output = proc.stdout + proc.stderr
            hit = needle in output and ("FAIL" in output or proc.returncode != 0)
            print(f"{'PASS' if proc.returncode != 0 and hit else 'FAIL'} "
                  f"{path.name}: rc={proc.returncode}, 命中={needle}={hit}")
            if proc.returncode == 0 or not hit:
                print(output[-1500:])
                return 1
            path.write_bytes(originals[path])
            assert md5(path) == before[path]
    finally:
        for path, data in originals.items():
            path.write_bytes(data)
    for path, digest in before.items():
        assert md5(path) == digest
    print("ALL NEGATIVE CHECKS PASSED + restored byte-for-byte")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
