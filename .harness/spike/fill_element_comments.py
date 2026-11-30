"""给「元素操作类」命令补 `x-comment`（M116-S6）：卡片摘要要说出操作对象。

为什么只补这一类、不铺满 95 条：M116-S5 已由维护者拍板「不批量铺低频命令」。
元素操作类有明确的语义判据（参数含 elementId/selector，或 resources 声明 desktop.element），
且这类命令的卡片丢掉操作对象后果最重——「读取」两个字看不出读的是哪个控件。

插入是**文本级**的：manifest 有单行紧凑与多行两种格式，重新序列化会把整份文件重排，
diff 里就看不出真正改了什么。
"""

from __future__ import annotations

import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[2]

# desktop / win32 是同一语义的两个后端，模板文本必须**逐字相同**：
# 否则 agent_view 的 divergent 审计会把 8 组合法差异拆成 9 组。
TEMPLATES = {
    "browser.check": "%operation%%selector%",
    "browser.dataScraping": "从%selector%抓取表格",
    "browser.download": "下载文件到%saveDir%",
    "browser.drag": "把%selector%拖到%targetSelector%",
    "browser.executeScript": "执行脚本",
    "browser.getPosition": "读取%selector%的位置",
    "browser.getScrollPosition": "读取滚动位置",
    "browser.getSelectOptions": "读取%selector%的选项",
    "browser.queryAll": "从%selector%批量读取元素",
    "browser.setAttribute": "把%selector%的%name%设为%value%",
    "browser.setValue": "把%value%写入%selector%",
    "desktop.drag": "把%elementId%拖到(%targetX%,%targetY%)",
    "desktop.findElement": "查找元素",
    "desktop.getSelectedText": "读取%elementId%的选中文本",
    "desktop.getText": "读取%elementId%的文本",
    "desktop.screenshot": "截图%elementId%保存到%savePath%",
    "desktop.select": "在%elementId%选择%value%",
}
# 逐字复制，不写第二份：一旦两边手写就有漂移的机会。
for _id in list(TEMPLATES):
    if _id.startswith("desktop."):
        TEMPLATES["desktop.win32." + _id.split(".", 1)[1]] = TEMPLATES[_id]


def _object_end(source: str, start: int) -> int:
    """`start` 指向 `{`，返回与之配对的 `}` 下标。

    ★ 别用「第一个 additionalProperties: false」来定位 `input_schema` 的结尾：
    `desktop.findElement` 的 locator/path/anchor 里各有一层 additionalProperties，
    第一个命中的是**内层**，插进去以后 x-comment 落在了 path items 上（合法性还在、
    但摘要永远读不到）。括号配平 + 跳过字符串是唯一可靠的办法。
    """
    depth = 0
    i = start
    in_str = False
    esc = False
    while i < len(source):
        ch = source[i]
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
        elif ch == '"':
            in_str = True
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return i
        i += 1
    raise ValueError("input_schema 括号不配平")


def insert(path: pathlib.Path, comment: str) -> bool:
    """把 `x-comment` 插进 `input_schema` 的末尾；没插返回 False（已存在）。"""
    source = path.read_text(encoding="utf-8")
    data = json.loads(source)
    schema = data.get("input_schema") or {}
    if "x-comment" in schema:
        return False
    assert schema.get("additionalProperties") is False, f"{path}: input_schema 不以 additionalProperties=false 结尾"

    head = source.index('"input_schema"')
    start = source.index("{", head)
    end = _object_end(source, start)
    multiline = "\n" in source[start:end]
    # 多行 manifest 的兄弟键都是 4 空格缩进；插入后仍是「一个键一行」，与既有 x-comment 同款。
    piece = ',\n    "x-comment": ' if multiline else ', "x-comment": '
    path.write_text(
        source[:end] + piece + json.dumps(comment, ensure_ascii=False) + source[end:],
        encoding="utf-8",
        newline="\n",
    )
    return True


def main() -> int:
    changed, skipped, missing = [], [], []
    by_id = {}
    for path in sorted((ROOT / "commands").rglob("*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        by_id[data["id"]] = path

    for cid, comment in TEMPLATES.items():
        path = by_id.get(cid)
        if path is None:
            missing.append(cid)
            continue
        (changed if insert(path, comment) else skipped).append(cid)

    print(f"写入 {len(changed)} 条；已有 {len(skipped)} 条；找不到 {len(missing)} 条")
    for cid in missing:
        print("  缺命令：", cid)
    if missing:
        return 1

    # 回读校验：每条的 x-comment 与表逐字相等，且整个文件仍是合法 JSON。
    for cid, comment in TEMPLATES.items():
        data = json.loads(by_id[cid].read_text(encoding="utf-8"))
        got = (data.get("input_schema") or {}).get("x-comment")
        assert got == comment, f"{cid}: 回读不一致 {got!r}"
    print("回读校验通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
