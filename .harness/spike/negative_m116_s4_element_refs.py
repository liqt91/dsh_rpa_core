"""M116-S4 元素引用摘要判据的负向验证：接线 / 读值 / 回退三处注入。

纪律：哨兵先扫、锚点唯一、try/finally 逐字节还原、不 unlink、结果写文件再读。
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
API = ROOT / "apps" / "editor" / "api" / "api.py"
PY = ROOT / ".venv" / "Scripts" / "python.exe"
TESTS = "tests/contract/test_editor_card_summary.py"
NODE = "test_element_refs_are_visible_in_template_and_fallback_summaries"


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


def main() -> int:
    api0 = API.read_bytes()
    if b"# NEG" in api0:
        raise SystemExit("哨兵命中：源文件已有注入残留，拒绝运行")

    anchors = {
        "call": b'command, node.get("with") or {}, node.get("elementRefs") or {}',
        "read": (
            b"    if value is None and element_refs and field in element_refs:\n"
            b"        value = element_refs[field]\n"
        ),
        "fallback": b"    for field in element_refs or {}:\n",
    }
    for name, anchor in anchors.items():
        if api0.count(anchor) != 1:
            raise SystemExit(f"{name} 锚点不唯一：{api0.count(anchor)}")

    try:
        # 写侧：卡片构造时不再把 elementRefs 传进摘要函数。
        API.write_bytes(api0.replace(anchors["call"], b'command, node.get("with") or {}, {}', 1))
        _expect_red("写侧：卡片不传 elementRefs", NODE)
        API.write_bytes(api0)

        # 读侧：模板字段不认 elementRefs 里的值（精准放宽为永远读不到）。
        API.write_bytes(
            api0.replace(
                anchors["read"],
                b"    if False:  # NEG\n        value = value\n",
                1,
            )
        )
        _expect_red("读侧：模板字段不读元素名", NODE)
        API.write_bytes(api0)

        # 回退侧：没有 x-comment 的命令不再摆元素。
        API.write_bytes(api0.replace(anchors["fallback"], b"    for field in ():  # NEG\n", 1))
        _expect_red("回退侧：waitFor/hover 摘要不摆元素", NODE)
        # 钉一条期望绿：模板路径不该被回退注入误伤。
        _expect_green("模板路径仍绿", "test_declared_template_renders_natural_summary_with_tokens")
        API.write_bytes(api0)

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
        API.write_bytes(api0)


if __name__ == "__main__":
    raise SystemExit(main())
