"""M119 负向验证：VTable 版看板判据（scripts/check_board_panel.mjs）真的拦得住吗。

每处注入都对应一次**真实可能发生的退化**，不是随便删几行：
 1. 编辑写回旧值 —— 换库时最容易犯的错（事件参数是旧值），当年就是这么白改的；
 2. 勾选不认事件 —— 行号列复选框变成装饰；
 3. 底部「+ 新增记录」点了没反应；
 4. 截断的板还开着编辑触发 —— 控件层没堵死，能改就能存，存了就删掉没显示的那一半；
 5. 分组不重建表格 —— 下拉改了、表格纹丝不动（VTable 的分组是构造参数）；
 6. 保存不带 base_revision —— 乐观锁失效，静默覆盖别人的改动。

要求：每处注入只让**它对应的那一条**变红（逐条核对预期名单，多一条少一条都要查），
跑完逐字节还原并核 md5，最后复跑确认全绿。
"""

import hashlib
import json
import pathlib
import subprocess
import sys

SPIKE = pathlib.Path(__file__).resolve().parent
ROOT = SPIKE.parents[1]
TARGET = ROOT / "apps/editor/gui/src/boards/panel.js"
STATE = SPIKE / "_nv_m119_state.json"
SENTINEL = "// NV-M119-INJECTED"

EDIT_OLD = (
    "    instance.on('change_cell_value', (args) => {\n"
    "      writeCell(instance, args.col, args.row)\n"
    "    })"
)
EDIT_NEW = (
    "    instance.on('change_cell_value', (args) => {\n"
    "      writeCell(instance, args.col, args.row, args.currentValue)\n"
    "    })"
)

CASES = [
    (
        "编辑写回事件里的旧值",
        [
            (EDIT_OLD, EDIT_NEW),
            ("  function writeCell(instance, col, row) {", "  function writeCell(instance, col, row, incoming) {"),
            (
                "    let next =\n"
                "      typeof instance.getCellOriginValue === 'function'\n"
                "        ? instance.getCellOriginValue(col, row)\n"
                "        : record[key]",
                "    let next = incoming === undefined ? record[key] : incoming",
            ),
        ],
        [
            "编辑回写：事件参数是旧值",
            "编辑回写：数字列收回成 number",
            "保存：带上界面读到的 revision",
        ],
    ),
    (
        "勾选事件不认",
        [
            (
                "        if (args.checked) selectedIds.add(record._id)\n"
                "        else selectedIds.delete(record._id)",
                "        if (args.checked === 'on') selectedIds.add(record._id)\n"
                "        else selectedIds.delete(record._id)",
            )
        ],
        ["勾选：点行号列复选框"],
    ),
    (
        "点新增占位行不生效",
        [
            (
                "      if (record && record.__add) {\n        addRow()\n        return\n      }",
                "      if (record && record.__add === 'never') {\n        addRow()\n        return\n      }",
            )
        ],
        ["新增行：点底部占位行"],
    ),
    (
        "截断的板仍开着编辑触发",
        [
            (
                "      editCellTrigger: locked ? [] : ['doubleclick', 'keydown'],",
                "      editCellTrigger: ['doubleclick', 'keydown'],",
            )
        ],
        ["截断：行数超限"],
    ),
    (
        "换分组不重建表格",
        [("    if ((view.groupBy || '') !== renderedGroupBy) {", "    if (false) {")],
        ["视图：分组是构造参数"],
    ),
    (
        "保存不带 base_revision",
        [
            (
                "      const res = await ppx.call('rpa.saveBoard', {\n"
                "        board_id: activeId,\n"
                "        rows,\n"
                "        base_revision: revision,\n"
                "      })",
                "      const res = await ppx.call('rpa.saveBoard', {\n"
                "        board_id: activeId,\n"
                "        rows,\n"
                "        base_revision: null,\n"
                "      })",
            )
        ],
        # base_revision 被两条用例各盯一面：保存要带对版本，冲突后重试不许偷偷改成磁盘版本。
        # 注入置空，两条都该红——这是分工不同，不是判据互相顶替。
        ["保存：带上界面读到的 revision", "保存冲突：报 BOARD_CONFLICT"],
    ),
]


def md5(data: bytes) -> str:
    return hashlib.md5(data).hexdigest()


def heal() -> None:
    """起手自愈：上次被 kill 过就先把带哨兵的残留还原，别拿陈旧原文覆盖本轮。"""
    if not STATE.exists():
        return
    state = json.loads(STATE.read_text(encoding="utf-8"))
    path = pathlib.Path(state["path"])
    if SENTINEL in path.read_text(encoding="utf-8"):
        path.write_bytes(state["original"].encode("utf-8"))
        print(f"自愈：还原上次残留 {path.name}")
    STATE.unlink()


def run_check() -> tuple[int, list[str]]:
    proc = subprocess.run(
        ["node", "scripts/check_board_panel.mjs"],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        timeout=180,
        encoding="utf-8",
        errors="replace",
    )
    fails = [line[5:].split(" — ")[0].strip() for line in proc.stdout.splitlines() if line.startswith("FAIL ")]
    return proc.returncode, fails


def main() -> int:
    heal()
    original_bytes = TARGET.read_bytes()
    original = original_bytes.decode("utf-8")
    before = md5(original_bytes)

    rc, base_fails = run_check()
    if rc != 0 or base_fails:
        print(f"★ 基线不干净，先别注入：rc={rc} fails={base_fails}")
        return 1
    print("基线：全部通过")

    STATE.write_text(
        json.dumps({"path": str(TARGET), "original": original, "md5": before, "sentinel": SENTINEL}),
        encoding="utf-8",
    )

    ok = True
    try:
        for name, edits, expected in CASES:
            src = original
            for old, new in edits:
                assert old in src, f"锚点未命中：{name} / {old[:40]!r}"
                src = src.replace(old, new, 1)
            TARGET.write_bytes((src + "\n" + SENTINEL + "\n").encode("utf-8"))
            assert SENTINEL in TARGET.read_text(encoding="utf-8"), "注入没写进文件"

            rc, fails = run_check()
            hit = sorted(f for f in fails if any(e in f for e in expected))
            extra = sorted(f for f in fails if f not in hit)
            good = rc != 0 and len(hit) == len(expected) and not extra
            mark = "命中" if good else "★ 不对"
            print(f"{mark}  注入「{name}」→ 红 {len(fails)} 条")
            for item in hit:
                print(f"        ✓ {item}")
            for item in extra:
                print(f"        ✗ 意外变红 {item}")
            if rc == 0:
                print("        ✗ 判据仍然全绿（rc=0）：这条注入根本没被拦住")
            ok = ok and good
    finally:
        TARGET.write_bytes(original_bytes)
        if STATE.exists():
            STATE.unlink()

    after = md5(TARGET.read_bytes())
    print(f"还原 md5 一致：{after == before}  {after[:8]}")
    rc, fails = run_check()
    print(f"还原后复跑：rc={rc} fails={fails}")
    return 0 if (ok and after == before and rc == 0 and not fails) else 1


if __name__ == "__main__":
    sys.exit(main())
