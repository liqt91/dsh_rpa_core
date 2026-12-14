"""S6.2 负向验证：编辑框按钮与 handoff 状态机的判据真红（注入 → 红 → 逐字节还原）。

三刀：
1. 树式确认框按钮改名 → 跨端判据必须红（两种形态都要有按钮）；
2. handoff 用 close 代替 dismiss → 首样本被丢弃，行为单测必须红；
3. RPC 不回 groupFrom → 跨端判据必须红（前端没法起第二样本）。

哨兵、try/finally、md5 还原、不接管道（同 negative_s6_group_capture.py）。
"""

from __future__ import annotations

import hashlib
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DIALOG = ROOT / "src" / "rpa_core" / "capture_kit" / "edit_dialog.py"
CTRL = ROOT / "src" / "rpa_core" / "capture_kit" / "controller.py"
API = ROOT / "apps" / "editor" / "api" / "api.py"
HTML = ROOT / "apps" / "editor" / "gui" / "editor.html"

NODE = "scripts/check_similar_capture_button.mjs"
TEST = "tests/unit/test_similar_handoff.py::test_similar_button_hands_off_without_discarding_sample"

INJECTIONS = [
    (
        DIALOG,
        '            "BUTTON", "捕获相似元素", 0, 322, 512 - shift, 124, 30, _ID_SIMILAR,',
        '            "BUTTON", "换个名", 0, 322, 512 - shift, 124, 30, _ID_SIMILAR,',
        ["node", NODE],
        "两种形态都放按钮",
    ),
    (
        CTRL,
        "                dialog.dismiss()",
        "                dialog.close()",
        [sys.executable, "-m", "pytest", TEST, "-q"],
        "FAILED ",
    ),
    (
        API,
        '        payload["groupFrom"] = capture_id\n',
        "",
        ["node", NODE],
        "RPC 接住 similar 状态",
    ),
    (
        HTML,
        '          <button type="button" id="elemDialogSimilar">捕获相似元素</button>\n',
        "",
        ["node", NODE],
        "兜底按钮的 id 在 HTML 与 JS 两端相等",
    ),
]


def md5(path: Path) -> str:
    return hashlib.md5(path.read_bytes()).hexdigest()


def main() -> int:
    baseline = {path: md5(path) for path in {item[0] for item in INJECTIONS}}
    print("BASELINE", {str(p.relative_to(ROOT)): v for p, v in baseline.items()})
    for path, old, new, command, marker in INJECTIONS:
        raw = path.read_bytes()
        text = raw.decode("utf-8")
        if text.count(old) != 1:
            print(f"ANCHOR MISS / AMBIGUOUS: {path.name} count={text.count(old)}")
            return 2
        try:
            path.write_text(text.replace(old, new, 1), encoding="utf-8", newline="\n")
            proc = subprocess.run(
                command, cwd=ROOT, capture_output=True, text=True, check=False
            )
            output = proc.stdout + proc.stderr
            if proc.returncode == 0 or marker not in output:
                print(f"NOT RED: {command} rc={proc.returncode} marker={marker!r}")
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
