"""指令中文名同步闸（2026-12-09）：catalog 每条指令都必须在 `RPA_I18N.commands` 有中文名。

为什么要有：`board.update` / `browser.pressKey` 曾长期缺中文名，指令面板与卡片回退英文 id；
既有 i18n 门禁只守**字段**标签（`test_param_meta.py` / `test_editor_param_form.py`），
不守指令名清单。**双向**核对：缺名是漂移，指向已删指令的名字也是漂移。
"""

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
I18N = ROOT / "src/rpa_core/gui/i18n.js"


def main() -> int:
    ids = sorted(
        json.loads(p.read_text(encoding="utf-8"))["id"]
        for p in (ROOT / "commands").rglob("*.json")
    )
    assert ids, "commands/ 里一份 manifest 都没扫到（扫描路径坏了，不能空过）"
    source = I18N.read_text(encoding="utf-8")
    block = re.search(r"\n  commands: \{(.*?)\n  \},", source, re.S)
    assert block, "i18n.js 里没找到 commands 块（结构变了要改闸门，不是放行）"
    labels = dict(re.findall(r'"([^"]+)":\s*"([^"]*)"', block.group(1)))
    assert labels, "commands 块解析出 0 条标签（解析规则失效，不能空过）"

    missing = [c for c in ids if c not in labels]
    extra = [c for c in labels if c not in ids]
    untranslated = [c for c in ids if labels.get(c, "") == c]
    if missing or extra or untranslated:
        print("COMMAND LABEL CHECK FAILED")
        for c in missing:
            print(f"  缺中文名: {c}")
        for c in extra:
            print(f"  指向不存在的指令: {c}")
        for c in untranslated:
            print(f"  名字还是英文 id: {c}")
        return 1
    print(f"COMMAND LABEL CHECK PASSED ({len(ids)} 条指令都有中文名，双向一致)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
