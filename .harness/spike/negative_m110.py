"""M110 负向验证：逐条注入破坏，确认新判据真红，最后逐字节还原。

纪律：
- 主() 开头扫哨兵，发现注入残留直接硬失败；
- 每条注入先断言锚点 count==1（锚点不唯一 = 打不中）；
- try/finally 还原，末尾 md5 必须与运行前一致；
- 子进程 capture_output，不接管道（BrokenPipe 会打断 finally）。
"""
from __future__ import annotations

import hashlib
import pathlib
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parents[2]
MAIN = ROOT / "apps/editor/gui/src/main.js"
SCRIPTS = [
    ROOT / "scripts/check_param_form_ui.mjs",
    ROOT / "scripts/check_element_pick_ui.mjs",
    ROOT / "scripts/check_element_library.mjs",
]
SENTINELS = ["NEG-M110", "注入移除"]
# 同一处破坏常会连带打红几条引用判据（例如下拉没有 → 点更换那条 TypeError）。
# 允许 M110 组内的级联红，但仍拒绝任何组外判据变红——那说明注入打歪了。
M110_MARKERS = ("引用层：", "引用下拉不吃", "契约层：引用就地展示", "参数表摊开 elementRefs")

# (编号, 文件, 原文, 替换, 期望变红的判据关键字)
INJECTIONS = [
    (
        "N1 换绑不算脏",
        MAIN,
        "  if (refsDirty()) return true\n",
        "  void refsDirty()\n",
        "换绑后保存按钮还是灰的",
    ),
    (
        "N2 下拉用回 elemPick 类名",
        MAIN,
        "const select = mk('select', 'elemRefPick')",
        "const select = mk('select', 'elemPick')",
        "引用下拉不吃 checkbox 的 15px 规则",
    ),
    (
        "N3 顶部重复面板复活",
        MAIN,
        "function buildOrphanRefs() {",
        "function buildRefPanel() {",
        "顶部那份重复的引用面板还在",
    ),
    (
        "N3 顶部重复面板复活（调用点）",
        MAIN,
        "const orphans = buildOrphanRefs()",
        "const orphans = buildRefPanel()",
        "顶部那份重复的引用面板还在",
    ),
    (
        "N3 兜底区不再过滤",
        MAIN,
        "const orphan = Object.entries(nodeRefs).filter(([param]) => !known.has(param))",
        "const orphan = Object.entries(nodeRefs)",
        "兜底区没按字段过滤",
    ),
    (
        "N4 字段内没有解除入口",
        MAIN,
        "    bound.append(unbind)\n",
        "",
        "就地解除入口丢了",
    ),
    (
        "N5 撤销解除入口消失",
        MAIN,
        "    row.append(undo)\n    wrap.append(row)\n",
        "    row.append(undo)\n",
        "没有就地撤销入口",
    ),
    (
        "N6 换绑下拉默认展开",
        MAIN,
        "  select.hidden = hidden\n",
        "  select.hidden = false\n",
        "换绑下拉默认该收起",
    ),
    (
        "N7 说明里又写一遍元素名",
        MAIN,
        "    ? '运行期从资产库解析，这里不用填'\n",
        "    ? `已由元素引用「${refName}」提供，运行期从资产库解析；这里不用填`\n",
        "说明里又重复了元素名",
    ),
    (
        "N8 兜底区没挂进表单",
        MAIN,
        "  if (orphans) el.form.append(orphans)\n",
        "",
        "孤立引用没有兜底区",
    ),
    (
        "N9 撤销不再退回引用基准",
        MAIN,
        "  resetRefs(savedRefs)\n",
        "  void savedRefs\n",
        "撤销没有把引用也退回基准",
    ),
    (
        "N10 元素库判据找不到字段内引用行",
        MAIN,
        "const bound = mk('div', 'refBoundRow')",
        "const bound = mk('div', 'refOldRow')",
        "字段里没有引用行",
    ),
]


def md5(path: pathlib.Path) -> str:
    return hashlib.md5(path.read_bytes()).hexdigest()


def run_checks() -> list[str]:
    failed: list[str] = []
    for script in SCRIPTS:
        proc = subprocess.run(
            ["node", str(script)],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode != 0:
            # 语法错整份脚本都会红，这不算「判据打中」，单独标出来。
            failed.extend(
                line for line in proc.stdout.splitlines() if line.startswith("FAIL ")
            )
            if not failed:
                failed.append(f"脚本自身非零：{script.name} {proc.stderr[:200]}")
    return failed


def main() -> int:
    original = MAIN.read_text(encoding="utf-8")
    for marker in SENTINELS:
        if marker in original:
            print(f"ABORT: 源文件里已有注入哨兵 {marker}，拒绝运行")
            return 2
    before = md5(MAIN)

    baseline = run_checks()
    if baseline:
        print(f"ABORT: 基线不干净 {baseline}")
        return 2
    print(f"baseline: {len(SCRIPTS)} checks PASSED")

    # 按 expect 分组执行：N3 三处一起注入、一起断言（避免中间态语法坏）。
    failures = []
    try:
        checked: set[str] = set()
        for name, path, old, new, expect in INJECTIONS:
            if expect in checked:
                continue
            checked.add(expect)
            edits = [
                (o, n)
                for nm, _p, o, n, ex in INJECTIONS
                if ex == expect
            ]
            text = path.read_text(encoding="utf-8")
            for o, n in edits:
                count = text.count(o)
                if count != 1:
                    raise AssertionError(f"{name}: 锚点 count={count}，拒绝注入")
                text = text.replace(o, n, 1)
            path.write_text(text, encoding="utf-8", newline="\n")
            try:
                failed = run_checks()
                hit = [line for line in failed if expect in line]
                extra = [
                    line for line in failed
                    if expect not in line and not any(m in line for m in M110_MARKERS)
                ]
                ok = bool(hit) and not extra
                print(f"{'PASS' if ok else 'FAIL'} {name}: {failed}")
                if not ok:
                    failures.append(name)
            finally:
                path.write_text(original, encoding="utf-8", newline="\n")
    finally:
        MAIN.write_text(original, encoding="utf-8", newline="\n")

    after = md5(MAIN)
    print(f"md5 before={before} after={after}")
    if before != after:
        print("ABORT: 注入没有完整还原")
        return 2
    if failures:
        print(f"NEGATIVE VERIFICATION FAILED: {failures}")
        return 1
    print(f"NEGATIVE VERIFICATION PASSED ({len(checked)} injections)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
