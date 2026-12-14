"""S6.1 负向验证：证明二样本成组的判据真拦得住（注入 → 精确红 → 逐字节还原）。

三刀各自独立：
1. 放宽命中数下限 → `test_single_match_rejected` 必须红（否则单点会被存成组）；
2. 组 doc 塞回样本 path → `test_group_document_shape` 必须红（否则编辑框会把组改回单点）；
3. 手改 css 后跳过重测 → `test_recheck_only_when_css_changed` 必须红。

哨兵：开工核基线 md5，源文件已处于注入态就硬失败。每刀 try/finally 还原并核 md5。
不接管道（BrokenPipe 会打断还原）。
"""

from __future__ import annotations

import hashlib
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
API = ROOT / "apps" / "editor" / "api" / "api.py"
GROUP = ROOT / "src" / "rpa_core" / "capture_kit" / "group_selector.py"
TEST = "tests/contract/test_editor_group_capture.py"

INJECTIONS = [
    (
        API,
        '    if count < 2:\n'
        '        return {"error": f"这个组只命中 {count} 个，至少要 2 个", "code": "GROUP_TOO_SMALL"}',
        '    if False:\n'
        '        return {"error": f"这个组只命中 {count} 个，至少要 2 个", "code": "GROUP_TOO_SMALL"}',
        f"{TEST}::test_single_match_rejected",
    ),
    (
        GROUP,
        '        "verifyCount": int(matched_count),\n',
        '        "verifyCount": int(matched_count),\n        "path": [],\n',
        f"{TEST}::test_group_document_shape",
    ),
    (
        API,
        '    if captured.get("elementKind") != "group":\n        return None',
        '    if True:\n        return None',
        f"{TEST}::test_recheck_only_when_css_changed",
    ),
]


def md5(path: Path) -> str:
    return hashlib.md5(path.read_bytes()).hexdigest()


def main() -> int:
    baseline = {path: md5(path) for path in {item[0] for item in INJECTIONS}}
    print("BASELINE", {str(p.relative_to(ROOT)): v for p, v in baseline.items()})
    for path, old, new, expected in INJECTIONS:
        raw = path.read_bytes()
        text = raw.decode("utf-8")
        if text.count(old) != 1:
            print(f"ANCHOR MISS / AMBIGUOUS: {path.name} count={text.count(old)}")
            return 2
        try:
            path.write_text(text.replace(old, new, 1), encoding="utf-8", newline="\n")
            proc = subprocess.run(
                [sys.executable, "-m", "pytest", expected, "-q"],
                cwd=ROOT,
                capture_output=True,
                text=True,
                check=False,
            )
            output = proc.stdout + proc.stderr
            failed = f"FAILED {expected}" in output
            if proc.returncode == 0 or not failed:
                print(f"NOT RED: {expected} rc={proc.returncode} failed_line={failed}")
                print(output[-1200:])
                return 1
            print(f"RED OK: {expected} (rc={proc.returncode})")
        finally:
            path.write_bytes(raw)
        if md5(path) != baseline[path]:
            print(f"RESTORE MISMATCH: {path}")
            return 1
    print("NEGATIVE VERIFICATION PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
