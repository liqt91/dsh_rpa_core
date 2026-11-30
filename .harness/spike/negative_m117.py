"""M117（信息板 board）负向验证：每处注入只打中它该打中的判据，跑完全部逐字节还原。

规矩（踩过的坑都在这里）：
- 锚点必须**唯一**（`count == 1`），否则注入可能落在别处、判据红得莫名其妙；
- 注入必须是**合法语法**的精准放宽，不能把文件改成解析不了的；
- 还原用原文本整份写回 + `md5` 校验，`try/finally` 保证异常也还原；
- 不接管道（BrokenPipe 会打断还原，把注入留在源码里）；
- pytest 侧要「有 FAILED 且无 ERROR」：ERROR 说明是语法/夹具错，不是判据命中。
"""

from __future__ import annotations

import hashlib
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PY = ROOT / ".venv" / "Scripts" / "python.exe"
NODE = shutil.which("node") or "node"

BOARD_STORE = "src/rpa_core/workers/board_store.py"
MAIN_JS = "apps/editor/gui/src/main.js"

CASES = [
    {
        "name": "append_row 不递增 revision",
        "file": BOARD_STORE,
        "old": '    obj["rows"].append(record)\n    obj["revision"] = int(obj["revision"]) + 1\n',
        "new": '    obj["rows"].append(record)\n',
        "cmd": [str(PY), "-m", "pytest", "tests/contract/test_board_store.py", "-q"],
        "expect": "test_revision_increments_on_every_save",
    },
    {
        "name": "append_row 静默丢弃未知列",
        "file": BOARD_STORE,
        "old": (
            '    if unknown:\n'
            '        raise BoardInputError(\n'
            '            f"unknown column(s) for board {board_id}: {\', \'.join(unknown)}; "\n'
            '            "declare them on the board first"\n'
            "        )\n"
            '    if len(obj["rows"]) >= MAX_ROWS:'
        ),
        "new": (
            '    if unknown:\n'
            "        row = {key: value for key, value in row.items() if key in known}\n"
            '    if len(obj["rows"]) >= MAX_ROWS:'
        ),
        "cmd": [str(PY), "-m", "pytest", "tests/contract/test_board_store.py", "-q"],
        "expect": "test_unknown_column_is_rejected_and_file_is_untouched",
    },
    {
        "name": "replace_rows 放过过期 revision",
        "file": BOARD_STORE,
        "old": (
            '    if base_revision is not None and int(base_revision) != current:\n'
            '        raise BoardConflict(board_id, int(base_revision), current)\n'
        ),
        "new": (
            '    if base_revision is not None and int(base_revision) > current:\n'
            '        raise BoardConflict(board_id, int(base_revision), current)\n'
        ),
        "cmd": [str(PY), "-m", "pytest", "tests/contract/test_board_store.py", "-q"],
        "expect": "test_replace_rows_rejects_stale_revision_and_leaves_file_untouched",
    },
    {
        "name": "界面保存不带 base_revision",
        "file": MAIN_JS,
        "old": "      base_revision: boardsRevision,\n",
        "new": "      base_revision: undefined,\n",
        "cmd": [NODE, "scripts/check_board_panel.mjs"],
        "expect": "保存：带上界面读到的 revision",
    },
    {
        "name": "单元格 formatter 改成 html（XSS 入口）",
        "file": MAIN_JS,
        "old": (
            "      sorter: col.type === 'number' ? 'number' : 'string',\n"
            "      formatter: 'plaintext',\n"
        ),
        "new": (
            "      sorter: col.type === 'number' ? 'number' : 'string',\n"
            "      formatter: 'html',\n"
        ),
        "cmd": [NODE, "scripts/check_board_panel.mjs"],
        "expect": "所有列都走 plaintext",
    },
    {
        "name": "截断的板重新允许编辑",
        "file": MAIN_JS,
        "old": "  boardsLocked = Boolean(res.truncated)\n",
        "new": "  boardsLocked = false\n",
        "cmd": [NODE, "scripts/check_board_panel.mjs"],
        "expect": "截断的板只读",
    },
]


def md5(path: Path) -> str:
    return hashlib.md5(path.read_bytes()).hexdigest()


def run(cmd: list[str]) -> tuple[int, str]:
    proc = subprocess.run(
        cmd,
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=900,
    )
    return proc.returncode, (proc.stdout or "") + (proc.stderr or "")


def main() -> int:
    failures: list[str] = []
    for case in CASES:
        path = ROOT / case["file"]
        original = path.read_text(encoding="utf-8")
        if original.count(case["old"]) != 1:
            print(
                f"SKIP {case['name']}：锚点出现 {original.count(case['old'])} 次（应为 1）"
            )
            failures.append(case["name"])
            continue
        before = md5(path)
        try:
            path.write_text(
                original.replace(case["old"], case["new"], 1),
                encoding="utf-8",
                newline="\n",
            )
            code, out = run(case["cmd"])
        finally:
            path.write_text(original, encoding="utf-8", newline="\n")
        if md5(path) != before:
            print(f"FAIL {case['name']}：还原后 md5 不一致")
            failures.append(case["name"])
            continue
        red = code != 0
        hit = case["expect"] in out
        # pytest 的 ERROR 是语法/夹具错，不是判据命中；命中这种也算失败。
        errors = re.findall(r"(\d+) error", out)
        error_count = int(errors[0]) if errors else 0
        if not red or not hit or error_count:
            print(
                f"FAIL {case['name']}：rc={code} 命中={hit} error={error_count}；"
                f"期望红且输出含「{case['expect']}」"
            )
            failures.append(case["name"])
        else:
            print(f"PASS {case['name']} → {case['expect']}")

    # 对照跑：源码不动时必须全绿，否则前面那些「红」分不清是注入还是本来坏着。
    code, out = run([str(PY), "-m", "pytest", "tests/contract/test_board_store.py", "-q"])
    green_py = code == 0
    code2, out2 = run([NODE, "scripts/check_board_panel.mjs"])
    green_js = code2 == 0
    if not (green_py and green_js):
        print(f"FAIL 对照跑：pytest rc={code} / node rc={code2}\n{out[-800:]}\n{out2[-800:]}")
        failures.append("对照跑")
    else:
        print("PASS 对照跑（不改源码：pytest + check_board_panel 全绿）")

    if failures:
        print(f"NEGATIVE CHECK FAILED（{len(failures)} 项）：{failures}")
        return 1
    print(f"NEGATIVE CHECK PASSED（{len(CASES)} 处注入 + 1 条对照）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
