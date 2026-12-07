"""M122 负向验证：证明「分组样式 / 勾选列宽度 / 系统默认列」这几条判据真拦得住退化。

逐条注入 → 只期望的那几条红 → 逐字节 md5 还原 → 复跑全绿。

    ./.venv/Scripts/python.exe .harness/spike/negative_m122.py
"""

from __future__ import annotations

import hashlib
import pathlib
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parents[2]
PANEL = ROOT / "apps/editor/gui/src/boards/panel.js"
CHECK = "scripts/check_board_panel.mjs"

COLUMNS_CASE = "boardColumns：列声明 → 中性列描述"
DEFAULT_CASE = "默认不分组：打开板子就是平铺"
GROUP_CASE = "分组：不冻结勾选列"
WIDTH_CASE = "系统列：宽度走视图"

CASES = [
    (
        "分组时又冻结勾选列（分组标题被竖线压住）",
        PANEL,
        "      frozenColCount: view.groupBy ? 0 : 1,",
        "      frozenColCount: 1,",
        [GROUP_CASE],
    ),
    (
        "分组头去掉底色加粗（分组行和普通行长一样）",
        PANEL,
        "        groupTitleStyle: view.groupBy\n"
        "          ? { fontSize: 13, fontWeight: 600, color: '#1d4ed8', bgColor: '#eef3ff' }\n"
        "          : undefined,",
        "        groupTitleStyle: undefined,",
        [GROUP_CASE],
    ),
    (
        "不分组时也不冻结行号列（勾选列能被拖宽）",
        PANEL,
        "      frozenColCount: view.groupBy ? 0 : 1,",
        "      frozenColCount: 0,",
        # 这条只盯「平铺时冻结列 = 1」；分组那条用例要求的是「分组时 = 0」，
        # 这里注入成 0 恰好满足分组那条，所以只有 DEFAULT_CASE 该红。
        [DEFAULT_CASE],
    ),
    (
        "把「来源 / 添加时间」从表格里再删掉（退回 M119b 的口径）",
        PANEL,
        "  out.push(\n"
        "    {\n"
        "      key: '_source', label: '来源', type: 'text', kind: '', system: true,\n"
        "      width: 110, minWidth: 80, align: 'left', editable: false, options: [],\n"
        "    },\n"
        "    {\n"
        "      key: '_at', label: '添加时间', type: 'date', kind: '', system: true,\n"
        "      width: 160, minWidth: 130, align: 'left', editable: false, options: [],\n"
        "    },\n"
        "  )",
        "  void 0",
        # 系统列没了，列描述、接线列数、表头抽屉、系统列宽度这四条都该红。
        [COLUMNS_CASE, "boardColumns：图片列与 editable:false", "列表渲染 → 点一行拉 readBoard",
         "编辑表头：抽屉列出全部字段", WIDTH_CASE],
    ),
    (
        "系统列可以被改名（点进去还有列名输入框）",
        PANEL,
        "    if (existing?.system) {",
        "    if (false) {",
        ["编辑表头：抽屉列出全部字段"],
    ),
    (
        "保存表头时把未保存的行编辑冲掉（writeCell 只写投影行不写面板 rows）",
        PANEL,
        "    target[key] = next",
        "    void next",
        # writeCell 是核心函数，坏了会连锁到其他用例（编辑回写/保存/表头），
        # 这些一起红才是对的——不是「没打准」。
        ["编辑回写：事件参数是旧值", "编辑回写：数字列收回成 number", "保存：带上界面读到的 revision", "表头：有未保存的行也能改表头"],
    ),
    (
        "系统列宽度走了 saveBoardSchema（后端会拒）",
        PANEL,
        "    if (col.system) {\n      const widths = { ...(view.widths || {}), [key]: width }\n      view.widths = widths\n      persistViews()\n      return\n    }",
        "    if (false) {\n      const widths = { ...(view.widths || {}), [key]: width }\n      view.widths = widths\n      persistViews()\n      return\n    }",
        [WIDTH_CASE],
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
    return [
        line.removeprefix("FAIL ").split(" — ")[0].strip()
        for line in out.splitlines()
        if line.startswith("FAIL")
    ]


def main() -> int:
    backups = {PANEL: PANEL.read_bytes()}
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
            if not expected:
                continue
            text = backups[target].decode("utf-8")
            if text.count(old) != 1:
                print(f"★ 锚点不唯一或没命中（{text.count(old)} 处），注入无效：「{name}」")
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
