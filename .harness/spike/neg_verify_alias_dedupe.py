"""负向验证：别名键拦截 / 运行日志去重 / 参考文档生成器路径（2026-11-30）。

每组判据做「把修复改回去 → 判据必须红」的注入，并额外做一条**反向**注入
（去重做过头：连「节点开始」也删掉）——只证明「删掉修复会红」不够，
还要证明判据不容忍把功能删过头。每条注入跑完按 md5 逐字节还原。

用法：.venv/Scripts/python.exe .harness/spike/neg_verify_alias_dedupe.py
"""

from __future__ import annotations

import hashlib
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PY = ROOT / ".venv" / "Scripts" / "python.exe"

CLI = ROOT / "src/rpa_core/cli.py"
MAIN_JS = ROOT / "apps/editor/gui/src/main.js"
GEN = ROOT / "workbuddy-suite/connector/tools/gen_capability_reference.py"

ALIAS_TESTS = "tests/unit/test_workflow_alias_keys.py"
CONNECTOR_TESTS = "tests/contract/test_workbuddy_connector.py"


def run_pytest(target: str) -> str:
    proc = subprocess.run(
        [str(PY), "-m", "pytest", target, "-q", "-p", "no:cacheprovider"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        cwd=ROOT,
    )
    return proc.stdout + proc.stderr


def run_node() -> str:
    proc = subprocess.run(
        ["node", "scripts/check_editor_bottom_dock.mjs"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        cwd=ROOT,
    )
    return proc.stdout + proc.stderr


CASES = [
    (
        "cli 改回 model_validate_json（别名键又被静默丢弃）",
        CLI,
        "    return Workflow.model_validate(data)\n",
        "    return Workflow.model_validate_json(text)\n",
        lambda: run_pytest(ALIAS_TESTS),
        "DID NOT RAISE",
    ),
    (
        "cli 去掉别名提示（只报 extra_forbidden）",
        CLI,
        '            hint = ALIASED_FIELD_NAMES.get(str(error.get("loc", ("",))[-1]))\n',
        "            hint = None\n",
        lambda: run_pytest(ALIAS_TESTS),
        "没告诉用户该写 `_exprModes`",
    ),
    (
        "底栏不再折叠首轮尝试",
        MAIN_JS,
        "    if (event.type === 'stepAttemptStarted' && (event.payload?.attempt ?? 1) <= 1) continue\n",
        "    if (false) continue\n",
        run_node,
        "事件行数 9 != 7",
    ),
    (
        "反向：折叠过头，连「节点开始」也删掉",
        MAIN_JS,
        "    if (event.type === 'stepAttemptStarted' && (event.payload?.attempt ?? 1) <= 1) continue\n",
        "    if (event.type === 'stepStarted') continue\n",
        run_node,
        "「尝试开始」行 3 != 1",
    ),
    (
        "生成器改回 relative_to(CONNECTOR)",
        GEN,
        "        return path.relative_to(REPO).as_posix()\n",
        "        return path.relative_to(CONNECTOR).as_posix()\n",
        lambda: run_pytest(CONNECTOR_TESTS),
        "ValueError",
    ),
    (
        "生成器的未提交 manifest 提示静默失效",
        GEN,
        "    if proc.returncode != 0:\n        return []\n",
        "    return []\n    if proc.returncode != 0:\n        return []\n",
        lambda: run_pytest(CONNECTOR_TESTS),
        "setVar.json",
    ),
]


def md5(path: Path) -> str:
    return hashlib.md5(path.read_bytes()).hexdigest()


def main() -> int:
    for path in (CLI, MAIN_JS, GEN):
        if "负向验证哨兵" in path.read_text(encoding="utf-8"):
            print(f"!! {path.name} 里残留哨兵，拒绝运行（先手工清理）")
            return 2

    failures = 0
    for name, path, old, new, runner, needle in CASES:
        original = path.read_bytes()
        before = hashlib.md5(original).hexdigest()
        text = original.decode("utf-8")
        if text.count(old) != 1:
            print(f"!! 锚点不唯一（{text.count(old)} 处）：{name}")
            failures += 1
            continue
        try:
            # 注入：把「修复」换回「原状」。替换前后都必须是合法语法。
            path.write_bytes(text.replace(old, new).encode("utf-8"))
            out = runner()
            hit = needle in out
            sane = ("FAILED" in out) or ("FAIL " in out) or ("Traceback" in out)
            lines = [line.strip() for line in out.splitlines() if "FAIL" in line or "!= " in line]
            print(f"{'OK  ' if hit and sane else 'MISS'} {name}")
            for line in lines[-2:]:
                print(f"       {line[:150]}")
            if not (hit and sane):
                failures += 1
        finally:
            path.write_bytes(original)
            if md5(path) != before:
                print(f"!! 还原不逐字节相等：{path.name}")
                failures += 1

    print("NEGATIVE VERIFY PASSED" if failures == 0 else f"NEGATIVE VERIFY FAILED ({failures})")
    return 0 if failures == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
