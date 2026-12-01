"""M119 第二轮负向验证：证明「画风 / 默认分组」这几条新判据真拦得住退化。

四条注入，每条要红在**预期的那几条**上（多红一条也算没打准：说明判据在互相串），
跑完逐字节 md5 还原并复跑全绿。

    ./.venv/Scripts/python.exe .harness/spike/negative_m119b.py
"""

from __future__ import annotations

import hashlib
import pathlib
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parents[2]
PANEL = ROOT / "apps/editor/gui/src/boards/panel.js"
HTML = ROOT / "apps/editor/gui/index.html"
CHECK = "scripts/check_board_panel.mjs"

COLUMNS_CASE = "boardColumns：列声明 → 中性列描述"
WIRING_CASE = "列表渲染 → 点一行拉 readBoard"
DRAWER_CASE = "编辑表头：抽屉列出全部字段"
DEFAULT_CASE = "默认不分组：打开板子就是平铺"
STRUCT_CASE = "结构层：后台页有信息板面板"

CASES = [
    (
        "把来源/写入时间塞回表格",
        PANEL,
        "  // 溯源字段（_source / _at）不进表格：它们不是业务字段，占两列宽会把表格撑成\n"
        "  // 「数据台账」的样子。信息不丢——记录卡底部本来就有「来源 · 写入时间」。\n  return out",
        "  out.push({ key: '_source', label: '来源', type: 'text', width: 110, minWidth: 80, align: 'left', editable: false, options: [] })\n"
        "  out.push({ key: '_at', label: '写入时间', type: 'text', width: 170, minWidth: 120, align: 'left', editable: false, options: [] })\n"
        "  return out",
        [COLUMNS_CASE, "boardColumns：图片列与 editable:false", WIRING_CASE, DRAWER_CASE],
    ),
    (
        "默认按第一列分组",
        PANEL,
        "    if (view.groupBy) {\n      config.groupConfig = {",
        "    if (view.groupBy || config.columns[0]?.field) {\n      config.groupConfig = {",
        [DEFAULT_CASE],
    ),
    (
        # M121 起列宽不撑满：反过来注入「偷偷打开 autoFillWidth」——拖出来的宽度会被摊回去。
        "偷偷把列宽又改成撑满",
        PANEL,
        "      autoFillWidth: false,",
        "      autoFillWidth: true,",
        [WIRING_CASE],
    ),
    (
        "分组下拉退回裸控件",
        HTML,
        '                <label id="boardsGroupField" class="boardsGroupField" title="按某一列分组，默认不分组">',
        '                <div id="boardsGroupField">',
        [STRUCT_CASE],
    ),
    (
        "状态栏不跟数据走",
        PANEL,
        "    if (el.boardsStatusRows) el.boardsStatusRows.textContent = `共 ${rows.length} 条记录`",
        "    if (el.boardsStatusRows) el.boardsStatusRows.textContent = '共 0 条记录'",
        [WIRING_CASE, "勾选：点行号列复选框"],
    ),
]


def run_check() -> tuple[int, str]:
    proc = subprocess.run(
        ["node", CHECK],
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=240,
    )
    return proc.returncode, proc.stdout or ""


def failed_cases(out: str) -> list[str]:
    return [line.removeprefix("FAIL ").split(" — ")[0].strip() for line in out.splitlines() if line.startswith("FAIL")]


def main() -> int:
    backups = {p: p.read_bytes() for p in (PANEL, HTML)}
    digests = {p: hashlib.md5(b).hexdigest() for p, b in backups.items()}

    rc, out = run_check()
    if rc != 0:
        print("基线就是红的，先修基线")
        print(out[-1500:])
        return 1
    print("基线：绿")

    ok_all = True
    try:
        for name, target, old, new, expected in CASES:
            text = backups[target].decode("utf-8")
            if old not in text:
                print(f"★ 锚点没命中，注入无效：「{name}」")
                return 1
            target.write_bytes(text.replace(old, new, 1).encode("utf-8"))

            rc, out = run_check()
            got = failed_cases(out)
            extra = [item for item in got if not any(item.startswith(e) for e in expected)]
            missing = [e for e in expected if not any(item.startswith(e) for item in got)]
            hit = rc != 0 and not extra and not missing
            print(f"{'命中' if hit else '★ 没打中'}  注入「{name}」 rc={rc} 红={got}")
            if not hit:
                if extra:
                    print("   多红了（意料之外）：", extra)
                if missing:
                    print("   少红了（没拦住）：", missing)
                print(out[-900:])
                ok_all = False
                break

            target.write_bytes(backups[target])
    finally:
        for path, data in backups.items():
            path.write_bytes(data)

    rc, out = run_check()
    same = all(hashlib.md5(p.read_bytes()).hexdigest() == d for p, d in digests.items())
    print(f"还原后复跑：rc={rc} 逐字节一致={same}")
    if rc != 0 or not same:
        ok_all = False
    return 0 if ok_all else 1


if __name__ == "__main__":
    sys.exit(main())
