"""重建 `apps/editor/gui/src/main.js` 里的拼音词表（生成物，勿手改）。

元素名可以用中文（`model/expr_tags.IDENTIFIER`），清单搜索就得认拼音：输入
`shaixuan` 或 `sx` 都该找到「筛选按钮」。浏览器没有内置的汉字转拼音，编辑器又只有
一个依赖（ppx-js），所以把 GB2312 的 6763 个汉字按**读音**分组内联在 main.js 里。

为什么要写进本仓库而不是运行时算：main.js 被 7 个 `scripts/check_*.mjs` 直接
`vm.runInContext()` 加载，且这些替身会剥掉 import 行——拆成独立模块会让所有 UI
判据在搜索路径上 ReferenceError。

一字多音（重 zhong/chong、行 xing/hang）全部保留：搜索是逐字吃读音前缀，多一条
读音只多一种命中方式，不会造成误伤（「重试」chongshi 才搜得到）。

用法（pypinyin 只是生成期依赖，不进项目依赖）::

    uv pip install --target .probe_pinyin --no-deps pypinyin
    ./.venv/Scripts/python.exe .harness/scripts/gen_pinyin_table.py
    rm -rf .probe_pinyin

脚本按 `// <pinyin-table` / `// </pinyin-table>` 两条标记整块替换；标记不见了就报错
退出，不会瞎改。
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

TARGET = Path(__file__).resolve().parents[2] / "apps/editor/gui/src/main.js"
# ★ 必须行首匹配：main.js 的注释里也提到过 `<pinyin-table`，用 find() 会把注释位置
#   当成表头，一刀切掉中间几万字节（真踩过，回滚重做）。
OPEN_RE = re.compile(r"^// <pinyin-table.*$", re.M)
CLOSE_RE = re.compile(r"^// </pinyin-table>$", re.M)
OPEN_MARK = "// <pinyin-table"
WRAP = 96


def _load_pypinyin():
    for extra in (Path(".probe_pinyin"), Path("../.probe_pinyin")):
        if extra.is_dir():
            sys.path.insert(0, str(extra.resolve()))
    try:
        from pypinyin import Style, pinyin  # noqa: PLC0415
    except ImportError:  # pragma: no cover - 只在缺依赖时走到
        raise SystemExit(
            "缺 pypinyin：先 uv pip install --target .probe_pinyin --no-deps pypinyin"
        ) from None
    return pinyin, Style


def build_groups() -> dict[str, list[str]]:
    pinyin, style = _load_pypinyin()
    chars = []
    for cp in range(0x4E00, 0x9FA6):
        ch = chr(cp)
        try:
            ch.encode("gb2312")
        except UnicodeEncodeError:
            continue
        chars.append(ch)
    readings = pinyin(
        "".join(chars), style=style.NORMAL, heteronym=True, errors=lambda x: [[c] for c in x]
    )
    groups: dict[str, list[str]] = {}
    for ch, items in zip(chars, readings, strict=True):
        for reading in set(items):
            reading = reading.strip().lower()
            if not reading.isascii() or not reading.isalpha():
                continue
            bucket = groups.setdefault(reading, [])
            if ch not in bucket:  # 同一字重复读音（极少数）只记一次
                bucket.append(ch)
    return dict(sorted(groups.items()))


def render(groups: dict[str, list[str]]) -> str:
    parts: list[str] = []
    line = ""
    for syllable, chars in groups.items():
        item = f"{syllable}:'{''.join(chars)}',"
        if len(line) + len(item) > WRAP:
            parts.append(line)
            line = ""
        line += item
    if line:
        parts.append(line)
    body = "\n".join("  " + part for part in parts)
    total = sum(len(v) for v in groups.values())
    chars = {c for v in groups.values() for c in v}
    head = (
        f"{OPEN_MARK} —— 生成物，勿手改：改词表请跑 `.harness/scripts/gen_pinyin_table.py`\n"
        f"// {len(groups)} 个音节 / {total} 条读音 / {len(chars)} 个字（GB2312 汉字，"
        f"一字多音各记一条：重 zhong 与 chong 都在）"
    )
    return f"{head}\nconst PINYIN_GROUPS = {{\n{body}\n}}\n// </pinyin-table>"


def main() -> int:
    groups = build_groups()
    block = render(groups)
    text = TARGET.read_text(encoding="utf-8")
    opens = list(OPEN_RE.finditer(text))
    closes = list(CLOSE_RE.finditer(text))
    if len(opens) != 1 or len(closes) != 1 or closes[0].start() < opens[0].start():
        raise SystemExit(
            f"main.js 里的拼音词表标记不唯一/顺序不对：{len(opens)} 个表头、{len(closes)} 个表尾"
        )
    updated = text[: opens[0].start()] + block + text[closes[0].end() :]
    TARGET.write_text(updated, encoding="utf-8", newline="\n")
    total = sum(len(v) for v in groups.values())
    delta = len(updated) - len(text)
    print(f"拼音词表已重建：{len(groups)} 音节 / {total} 条读音 / {delta:+d} 字节")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
