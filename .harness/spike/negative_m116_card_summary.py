"""M116-S1 卡片摘要判据负向验证：写侧模板 / 读侧模板 / 回退标签三处注入。

纪律：哨兵先扫、锚点唯一、try/finally 逐字节还原、不 unlink、结果写文件再读。
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CLICK = ROOT / "commands" / "browser" / "click.json"
API = ROOT / "apps" / "editor" / "api" / "api.py"
PY = ROOT / ".venv" / "Scripts" / "python.exe"
TESTS = "tests/contract/test_editor_card_summary.py"


def _read(path: Path) -> bytes:
    return path.read_bytes()


def _write(path: Path, data: bytes) -> None:
    path.write_bytes(data)


def _expect_red(name: str, node_id: str) -> None:
    result = subprocess.run(
        [str(PY), "-m", "pytest", f"{TESTS}::{node_id}", "-q"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    out = result.stdout + result.stderr
    assert result.returncode != 0, f"{name}: 注入后仍然绿"
    failed = re.findall(r"^FAILED ", out, re.MULTILINE)
    assert len(failed) == 1, f"{name}: 没有按预期单条失败\n{out[-2000:]}"
    assert not re.search(r"\b\d+ errors?\b", out), f"{name}: 出现 error 而非 failed\n{out[-2000:]}"
    print(f"[RED ] {name}")


def main() -> int:
    click0, api0 = _read(CLICK), _read(API)
    if b"ghostField" in click0 or b'template = None  # NEG' in api0:
        raise SystemExit("哨兵命中：源文件已有注入残留，拒绝运行")

    anchor_click = b'"x-comment": "\xe7\x82\xb9\xe5\x87\xbb%selector%'
    if click0.count(anchor_click) != 1:
        raise SystemExit(f"click.json 锚点不唯一：{click0.count(anchor_click)}")
    anchor_template = b'    template = schema.get("x-comment")\n'
    if api0.count(anchor_template) != 1:
        raise SystemExit(f"api.py 模板锚点不唯一：{api0.count(anchor_template)}")
    anchor_prefix = b'            prefix=f"{field_label(str(key), command)}=",\n'
    if api0.count(anchor_prefix) != 1:
        raise SystemExit(f"api.py 回退标签锚点不唯一：{api0.count(anchor_prefix)}")

    try:
        bad_click = click0.replace(
            anchor_click,
            anchor_click + b"%ghostField%",
            1,
        )
        _write(CLICK, bad_click)
        _expect_red("写侧：模板引用未声明字段", "test_all_x_comment_fields_are_declared")
        _write(CLICK, click0)

        bad_read = api0.replace(
            anchor_template,
            b'    template = None  # NEG\n',
            1,
        )
        _write(API, bad_read)
        _expect_red(
            "读侧：声明了 x-comment 但不读",
            "test_declared_template_renders_natural_summary_with_tokens",
        )
        _write(API, api0)

        bad_fallback = api0.replace(
            anchor_prefix,
            b'            prefix=f"{str(key)}=",  # NEG\n',
            1,
        )
        _write(API, bad_fallback)
        _expect_red("回退侧：裸键名标签", "test_fallback_summary_uses_field_label_and_enum_label")
        _write(API, api0)

        green = subprocess.run(
            [str(PY), "-m", "pytest", TESTS, "-q"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        assert green.returncode == 0, f"还原后未复绿\n{green.stdout[-2000:]}"
        print("[GREEN] 三处还原后全套判据复绿")
        return 0
    finally:
        _write(CLICK, click0)
        _write(API, api0)


if __name__ == "__main__":
    raise SystemExit(main())
