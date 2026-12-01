"""M120 负向验证：证明「表头/图片/列宽」这批新判据真拦得住退化。

逐条注入 → 只期望的那几条红（多红一条说明判据互相串，少红说明没拦住）→
逐字节 md5 还原 → 复跑全绿。

    ./.venv/Scripts/python.exe .harness/spike/negative_m120.py
"""

from __future__ import annotations

import hashlib
import pathlib
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parents[2]
PANEL = ROOT / "apps/editor/gui/src/boards/panel.js"
CELLS = ROOT / "apps/editor/gui/src/boards/cells.js"
CONSOLE = ROOT / "apps/editor/gui/src/console.js"
HTML = ROOT / "apps/editor/gui/index.html"
API = ROOT / "apps/editor/api/api.py"
CHECK = "scripts/check_board_panel.mjs"

NEW_FORM_CASE = "新建板：只填表名"
STRUCT_CASE = "结构层：后台页有信息板面板"
HEADER_CASE = "编辑表头：只填列名"
OPTIONS_CASE = "编辑表头：选项只在单选/多选出现"
THUMB_CASE = "附件：打开板时按名批量取"
PASTE_CASE = "附件：一次粘贴多张图"
DELETE_CASE = "附件：小叉删的是"
HIT_CASE = "hitAttachment：每个附件有自己的小叉"
WIDTH_CASE = "列宽：表头拖完就落盘"
RPC_CASE = "RPC 契约：面板调的每个 rpa.*"
PRODUCT_CASE = "消费端用 VTable，且产物里真有它"

CASES = [
    (
        "新建表单又把列名输入框加回来",
        HTML,
        '                <input id="boardsNewName" type="text" autocomplete="off" placeholder="表名（可中文）" aria-label="表名" />',
        '                <input id="boardsNewName" type="text" autocomplete="off" placeholder="表名（可中文）" aria-label="表名" />\n'
        '                <input id="boardsNewColumns" type="text" autocomplete="off" placeholder="列名" aria-label="列名" />',
        [STRUCT_CASE],
    ),
    (
        "新建时又把列声明传给后端",
        PANEL,
        "      const res = await ppx.call('rpa.createBoard', { title: name })",
        "      const res = await ppx.call('rpa.createBoard', { title: name, columns: [] })",
        [NEW_FORM_CASE],
    ),
    (
        "改列名时把存储键也跟着改（等于丢这一列的值）",
        PANEL,
        "        key: isNew ? autoColumnKey(label, columnDefs.map((item) => item.key)) : existing.key,",
        "        key: autoColumnKey(label, columnDefs.map((item) => item.key)),",
        [HEADER_CASE],
    ),
    (
        "保存表头时丢掉已有列宽",
        PANEL,
        "      if (keptWidth > 0) column.width = keptWidth",
        "      if (keptWidth > 100000) column.width = keptWidth",
        [HEADER_CASE],
    ),
    (
        "选项行不再跟着类型显隐",
        PANEL,
        "      optionsRow.row.hidden = !OPTION_TYPES.includes(typeInput.value)",
        "      optionsRow.row.hidden = false",
        [OPTIONS_CASE],
    ),
    (
        "多选落成逗号串而不是数组",
        PANEL,
        "        column.options = parseOptions(optionsInput.value)",
        "        column.options = String(optionsInput.value || '').split(',').filter(Boolean)",
        [OPTIONS_CASE],
    ),
    (
        "打开板不预取缩略图",
        PANEL,
        "      await preloadAssets(res.board)",
        "      void 0",
        # 预览层的大图也靠预载的 data URL，所以两条一起红才是对。
        [THUMB_CASE, "附件预览：点缩略图弹出大图"],
    ),
    (
        "粘贴时把附件覆盖成只剩最后一个",
        PANEL,
        "        list.push(res.name)",
        "        list.length = 0\n        list.push(res.name)",
        [PASTE_CASE],
    ),
    (
        "小叉命中区放大到整格（点哪都算删）",
        PANEL,
        "export function hitAttachment(rect, event, count = 0, size = 16) {",
        "export function hitAttachment(rect, event, count = 0, size = 100000) {",
        # 命中区一放大，「看附件」就变成「删附件」——预览那条用例也会跟着红，
        # 这是同一条规则的三层（纯函数 / 删除接线 / 预览接线），都该红。
        [HIT_CASE, DELETE_CASE, "附件预览：点缩略图弹出大图"],
    ),
    (
        # 直接删 `if (go===false) return` 只会撞上「点在中间不删」那条同族的断言，
        # 说明不了二次确认本身还在不在。把 confirm 改成恒真才是对「确认被绕过」的模拟：
        # 夹具 confirmValue=false（用户点取消）此时也该删，用例就必须红。
        "删附件时把确认框当成恒「确定」（绕过二次确认）",
        PANEL,
        "    const go = document.defaultView?.confirm?.(`删除这个附件？（${originalName(key, names[index])}）`)",
        "    const go = true",
        [DELETE_CASE],
    ),
    (
        "点缩略图不再弹预览（退回「有图看不了」）",
        PANEL,
        "      openAttachmentViewer(record._id, key, Math.min(hit.index, names.length - 1))",
        "      void 0",
        ["附件预览：点缩略图弹出大图"],
    ),
    (
        "Esc 关不掉预览层",
        PANEL,
        "    if (event?.key === 'Escape' && el.boardsViewer) closeViewer()",
        "    void 0",
        ["附件预览：点缩略图弹出大图"],
    ),
    (
        "拖完列宽不落盘",
        PANEL,
        "    setTimeout(() => saveSchema(next, '列宽已保存'), 0)",
        "    void next",
        [WIDTH_CASE],
    ),
    (
        "RPC 改名（后端叫 saveBoardAsset，界面喊 saveBoardAssetX）",
        API,
        '@api_method("rpa.saveBoardAsset")',
        '@api_method("rpa.saveBoardAssetX")',
        [RPC_CASE],
    ),
    (
        "console.js 不再把 createImage 注入 cells",
        CONSOLE,
        "  cells: createCells({ createGroup, createRect, createText, createCircle, createImage }),",
        "  cells: createCells({ createGroup, createRect, createText, createCircle }),",
        [PRODUCT_CASE],
    ),
    (
        "图片格不再画删除小叉",
        CELLS,
        "        text: '✕',",
        "        text: '',",
        [PRODUCT_CASE],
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
    targets = sorted({case[1] for case in CASES})
    backups = {p: p.read_bytes() for p in targets}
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
