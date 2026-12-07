"""M118-S4 判据的负向验证：注入破坏 → 必须红 → 逐字节 md5 还原。

两路判据：
- `scripts/check_board_panel.mjs`：前端接线（history / 筛选 / 记录卡 / 视图 / 字段 RPC）；
- pytest：board_store schema/views 与两个新 RPC 的契约。

用法：.venv/Scripts/python.exe .harness/spike/negative_m118_s4.py
"""
from __future__ import annotations

import hashlib
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SENTINEL = ROOT / ".harness" / "spike" / "_negative_m118_s4_running"
PY = ROOT / ".venv" / "Scripts" / "python.exe"

TARGETS = {
    "panel": ROOT / "apps/editor/gui/src/boards/panel.js",
    "console": ROOT / "apps/editor/gui/src/console.js",
    "store": ROOT / "src/rpa_core/workers/board_store.py",
    "api": ROOT / "apps/editor/api/api.py",
    "css": ROOT / "apps/editor/gui/src/style.css",
}

PYTEST_CMD = [
    str(PY),
    "-m",
    "pytest",
    "tests/contract/test_board_store.py",
    "tests/contract/test_editor_board_schema.py",
    "-q",
]


def md5(path: Path) -> str:
    return hashlib.md5(path.read_bytes()).hexdigest()


def run_node() -> tuple[int, str]:
    proc = subprocess.run(
        ["node", str(ROOT / "scripts" / "check_board_panel.mjs")],
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    return proc.returncode, proc.stdout + proc.stderr


def run_pytest() -> tuple[int, str]:
    proc = subprocess.run(PYTEST_CMD, cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace")
    return proc.returncode, proc.stdout + proc.stderr


CASES = [
    (
        "关掉 Tabulator history（Ctrl+Z 变假开关）",
        "panel",
        "      history: true,\n",
        "      history: false,\n",
        "node",
        ["没打开 history"],
    ),
    (
        "筛选输入不再写表格",
        "panel",
        "    view.filter = String(el.boardsFilter.value || '')\n    applyView()",
        "    view.filter = String(el.boardsFilter.value || '')",
        "node",
        ["筛选输入没调 setFilter"],
    ),
    (
        "记录卡只改 DOM、不写回行",
        "panel",
        "    grid.updateData([{ _id: rowId, [key]: value }])",
        "    void rowId",
        "node",
        ["记录卡只改了 DOM"],
    ),
    (
        "切视图偷偷 setData（看法改动碰到 rows）",
        "panel",
        "    applyView() // 只改看法，绝不 setData —— 视图切换不许碰 rows。",
        "    applyView(); if (grid) grid.setData(grid.getData())",
        "node",
        ["切视图调了 setData"],
    ),
    (
        "字段保存打错 RPC 名字",
        "panel",
        "ppx.call('rpa.saveBoardSchema', {",
        "ppx.call('rpa.saveBoardSchemaBad', {",
        "node",
        ["saveBoardSchema 调了 0 次"],
    ),
    (
        "schema 保存不递增 revision",
        "store",
        '    obj["revision"] = current + 1\n    save_board(workspace, obj)\n    return {"columns": cleaned, "views": obj["views"], "revision": obj["revision"]}',
        '    obj["revision"] = current\n    save_board(workspace, obj)\n    return {"columns": cleaned, "views": obj["views"], "revision": obj["revision"]}',
        "pytest",
        ["test_save_board_schema_roundtrip"],
    ),
    (
        "视图 hidden 放行未知列",
        "store",
        "        unknown_hidden = sorted({key for key in hidden if key not in known})",
        "        unknown_hidden = set()",
        "pytest",
        ["test_view_hidden_unknown_column_is_rejected"],
    ),
    (
        "RPC 保存视图时忽略界面选中的 activeView",
        "api",
        "            WORKSPACE, board_id, views, active_view, base_revision=base_revision",
        "            WORKSPACE, board_id, views, views[0][\"id\"], base_revision=base_revision",
        "pytest",
        ["test_save_board_view_changes_view_only"],
    ),
    (
        "编辑触发退回默认 focus（格子编辑易被记录卡抢走）",
        "panel",
        "      editTriggerEvent: 'click',\n",
        "",
        "node",
        ["编辑触发没钉成单击"],
    ),
    (
        "首列重新冻结，看起来像行号",
        "panel",
        "      minWidth: 100,\n      hozAlign:",
        "      minWidth: 100,\n      frozen: true,\n      hozAlign:",
        "node",
        ["首列不该冻结"],
    ),
    (
        "进编辑不全选原值，打字不能替换",
        "panel",
        "          item.editorParams = { selectContents: true }",
        "          item.editorParams = undefined",
        "node",
        ["进编辑没全选原值"],
    ),
    (
        "实心主按钮白字退回低权重（蓝底绿字）",
        "css",
        ".boardsHeadBar button.primary:not(:disabled),\n"
        ".globalsBar button.primary:not(:disabled),\n"
        ".consoleHeadBar button.primary:not(:disabled) {\n"
        "  border-color: var(--info); background: var(--info); color: #fff;\n}",
        ".boardsHeadBar button.primary:not(:disabled),\n"
        ".globalsBar button.primary:not(:disabled),\n"
        ".consoleHeadBar button.primary:not(:disabled) {\n"
        "  border-color: var(--info); background: var(--info); color: var(--success);\n}",
        "node",
        ["保存按钮的白字没用同等权重"],
    ),
    (
        "工具条按钮允许拆行",
        "css",
        ".boardsTools button {\n  flex: 0 0 auto; height: 26px; padding: 0 9px; white-space: nowrap;",
        ".boardsTools button {\n  flex: 0 0 auto; height: 26px; padding: 0 9px;",
        "node",
        ["工具条按钮没禁换行"],
    ),
    (
        "工具条不许换行，窄屏继续挤压按钮",
        "css",
        "flex: 0 0 auto; display: flex; align-items: center; flex-wrap: wrap; row-gap: 5px; gap: 7px;",
        "flex: 0 0 auto; display: flex; align-items: center; row-gap: 5px; gap: 7px;",
        "node",
        ["工具条不许换行"],
    ),
    (
        "板头按钮文字拆行",
        "css",
        ".boardsHeadBar button {\n  height: 26px; padding: 0 9px; white-space: nowrap;",
        ".boardsHeadBar button {\n  height: 26px; padding: 0 9px;",
        "node",
        ["板头按钮文字会拆行"],
    ),
    (
        "提示文字恢复 nowrap 继续挤按钮",
        "css",
        ".boardsHint { flex: 1 1 240px; margin-left: auto; color: var(--faint); font-size: 11px; }",
        ".boardsHint { flex: 1 1 240px; margin-left: auto; color: var(--faint); font-size: 11px; white-space: nowrap; }",
        "node",
        ["提示文字还霸占整行"],
    ),
    (
        "字段抽屉只列第一个字段（看不到表里有哪些字段）",
        "panel",
        "    const list = mk('div', 'boardsFieldList')\n    for (const col of columnDefs) {",
        "    const list = mk('div', 'boardsFieldList')\n    for (const col of columnDefs.slice(0, 1)) {",
        "node",
        ["字段列表应是"],
    ),
    (
        "选中行后批量条不出现（批量删除无处下手）",
        "panel",
        "    if (el.boardsBulk) el.boardsBulk.hidden = count === 0",
        "    if (el.boardsBulk) el.boardsBulk.hidden = true",
        "node",
        ["选中行后批量条没出现"],
    ),
    (
        "信息板改回 Tabulator core 版（真机点不进编辑器、分组失效）",
        "console",
        "import { TabulatorFull as Tabulator } from 'tabulator-tables'",
        "import { Tabulator } from 'tabulator-tables'",
        "node",
        ["没引入 TabulatorFull"],
    ),
]


def main() -> int:
    if SENTINEL.exists():
        print("发现上次运行的哨兵：源码可能没还原，先人工核对。")
        return 2
    SENTINEL.write_text("running", encoding="utf-8")
    originals = {name: md5(path) for name, path in TARGETS.items()}
    failures = 0
    try:
        print("=== 对照跑 ===")
        for label, runner in (("node", run_node), ("pytest", run_pytest)):
            code, out = runner()
            print(f"  {label}: rc={code} {out.strip().splitlines()[-1]}")
            if code != 0:
                print("  基线是脏的，先修基线")
                return 2

        for name, target, anchor, replacement, runner_name, needles in CASES:
            path = TARGETS[target]
            text = path.read_text(encoding="utf-8")
            count = text.count(anchor)
            if count != 1:
                print(f"FAIL {name}: 锚点命中 {count} 次")
                failures += 1
                continue
            path.write_text(text.replace(anchor, replacement), encoding="utf-8", newline="\n")
            try:
                code, out = (run_node if runner_name == "node" else run_pytest)()
                syntax = out.count("Unexpected token") + out.count("SyntaxError")
                missing = [needle for needle in needles if needle not in out]
                ok = code != 0 and not missing and not syntax
                print(f"{'PASS' if ok else 'FAIL'} {name} (rc={code}, 语法错={syntax})")
                if not ok:
                    failures += 1
                    print(f"      缺命中: {missing}")
                    print("      " + "\n      ".join(out.strip().splitlines()[-4:]))
            finally:
                path.write_text(text, encoding="utf-8", newline="\n")
                if md5(path) != originals[target]:
                    print(f"FAIL {name}: 还原后 md5 不一致")
                    failures += 1
    finally:
        SENTINEL.unlink(missing_ok=True)

    print("=== 还原后对照 ===")
    for label, runner in (("node", run_node), ("pytest", run_pytest)):
        code, out = runner()
        print(f"  {label}: rc={code} {out.strip().splitlines()[-1]}")
        if code != 0:
            failures += 1

    for name, expected in originals.items():
        if md5(TARGETS[name]) != expected:
            print(f"FAIL {name}: 最终 md5 与开工前不一致")
            failures += 1

    if failures:
        print(f"NEGATIVE CHECK FAILED ({failures})")
        return 1
    print(f"NEGATIVE CHECK PASSED ({len(CASES)}/{len(CASES)})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
