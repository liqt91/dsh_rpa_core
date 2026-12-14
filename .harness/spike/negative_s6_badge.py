"""S6.3 负向验证：组徽标判据真红（注入 → 红 → 逐字节还原）。

两刀：① 前端不渲染徽标 → 行为层红；② listElements 不回 elementKind → 契约层红。
哨兵、try/finally、md5 还原、不接管道。
"""

from __future__ import annotations

import hashlib
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MAIN = ROOT / "apps" / "editor" / "gui" / "src" / "main.js"
API = ROOT / "apps" / "editor" / "api" / "api.py"
NODE = "scripts/check_element_library.mjs"

INJECTIONS = [
    (
        MAIN,
        "  if (e.elementKind === 'group') {\n    const badge = mk('span', 'elemGroupBadge'",
        "  if (false) {\n    const badge = mk('span', 'elemGroupBadge'",
        "FAIL 行为层：组资产显示徽标与命中数",
    ),
    (
        API,
        '                        "elementKind": doc.get("elementKind"),\n',
        "",
        "FAIL 契约层：listElements 回 elementKind",
    ),
]


def md5(path: Path) -> str:
    return hashlib.md5(path.read_bytes()).hexdigest()


def main() -> int:
    baseline = {path: md5(path) for path in {item[0] for item in INJECTIONS}}
    print("BASELINE", {str(p.relative_to(ROOT)): v for p, v in baseline.items()})
    for path, old, new, marker in INJECTIONS:
        raw = path.read_bytes()
        text = raw.decode("utf-8")
        if text.count(old) != 1:
            print(f"ANCHOR MISS / AMBIGUOUS: {path.name} count={text.count(old)}")
            return 2
        try:
            path.write_text(text.replace(old, new, 1), encoding="utf-8", newline="\n")
            proc = subprocess.run(
                ["node", NODE], cwd=ROOT, capture_output=True, text=True, check=False
            )
            output = proc.stdout + proc.stderr
            if proc.returncode == 0 or marker not in output:
                print(f"NOT RED: {path.name} rc={proc.returncode} marker={marker!r}")
                print(output[-1200:])
                return 1
            print(f"RED OK: {path.name} -> {marker!r} (rc={proc.returncode})")
        finally:
            path.write_bytes(raw)
        if md5(path) != baseline[path]:
            print(f"RESTORE MISMATCH: {path}")
            return 1
    print("NEGATIVE VERIFICATION PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
