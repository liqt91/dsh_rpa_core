"""M116-S5 高频摘要模板判据的负向验证：文案 / 字段声明 / 纯动词形态三处注入。

纪律：哨兵先扫、锚点唯一、try/finally 逐字节还原（md5 核对）、不 unlink、结果写文件再读。
"""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HOVER = ROOT / "commands" / "browser" / "hover.json"
NOW = ROOT / "commands" / "data" / "datetimeNow.json"
PY = ROOT / ".venv" / "Scripts" / "python.exe"
TESTS = "tests/contract/test_editor_card_summary.py"


def _expect_red(name: str, node_id: str | None = None, key: str | None = None) -> None:
    target = f"{TESTS}::{node_id}" if node_id else TESTS
    args = [str(PY), "-m", "pytest", target, "-q"]
    if key:
        args += ["-k", key]
    result = subprocess.run(
        args,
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


def _expect_green(name: str, node_id: str) -> None:
    result = subprocess.run(
        [str(PY), "-m", "pytest", f"{TESTS}::{node_id}", "-q"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    assert result.returncode == 0, f"{name}: 期望绿的用例被误伤\n{result.stdout[-2000:]}"
    print(f"[GREEN] {name}")


def _quoted(value: str) -> bytes:
    return json.dumps(value, ensure_ascii=False).encode("utf-8")


def main() -> int:
    hover0, now0 = HOVER.read_bytes(), NOW.read_bytes()
    if b"ghostField" in hover0 or b"NEG" in hover0 + now0:
        raise SystemExit("哨兵命中：源文件已有注入残留，拒绝运行")
    anchors = {
        "hover_text": b'"x-comment": ' + _quoted("悬停在%selector%"),
        "now_text": b'"x-comment": ' + _quoted("获取当前时间"),
    }
    for name, anchor in anchors.items():
        if (hover0 if name == "hover_text" else now0).count(anchor) != 1:
            raise SystemExit(f"{name} 锚点不唯一")
    digest = (hashlib.md5(hover0).hexdigest(), hashlib.md5(now0).hexdigest())

    try:
        # 写侧：模板文案变了却没同步期望值 -> 样例判据必须红。
        HOVER.write_bytes(
            hover0.replace(anchors["hover_text"], b'"x-comment": ' + _quoted("移动到%selector%"), 1)
        )
        _expect_red("写侧：模板文案漂移", key="hover")
        HOVER.write_bytes(hover0)

        # 声明侧：模板引用未声明字段 -> 契约判据必须红。
        HOVER.write_bytes(
            hover0.replace(
                anchors["hover_text"],
                b'"x-comment": ' + _quoted("悬停在%ghostField%"),
                1,
            )
        )
        _expect_red("声明侧：%field% 未声明", "test_all_x_comment_fields_are_declared")
        HOVER.write_bytes(hover0)

        # 形态侧：纯动词模板被替换成带字段模板 -> verb_only 判据必须红。
        NOW.write_bytes(
            now0.replace(
                anchors["now_text"],
                b'"x-comment": ' + _quoted("获取当前时间（%format%）"),
                1,
            )
        )
        _expect_red("形态侧：纯动词模板消失", "test_all_x_comment_fields_are_declared")
        _expect_green("模板路径仍绿", "test_declared_template_renders_natural_summary_with_tokens")
        NOW.write_bytes(now0)

        green = subprocess.run(
            [str(PY), "-m", "pytest", TESTS, "-q"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        assert green.returncode == 0, f"还原后未复绿\n{green.stdout[-2000:]}"
        assert (
            hashlib.md5(HOVER.read_bytes()).hexdigest(),
            hashlib.md5(NOW.read_bytes()).hexdigest(),
        ) == digest, "还原后 md5 与原件不一致"
        print("[GREEN] 三处还原后全套判据复绿，md5 一致")
        return 0
    finally:
        HOVER.write_bytes(hover0)
        NOW.write_bytes(now0)


if __name__ == "__main__":
    raise SystemExit(main())
