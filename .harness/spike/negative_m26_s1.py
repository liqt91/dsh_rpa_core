"""M26 S1 负向验证：证明 ElementValue 判据真拦得住"静默降级"。

注入三刀（逐刀独立还原）：
1. 去掉 index 越界检查 → 越界用例应红（判据若松，这就是"点了别的元素伪装成功"）
2. 放宽键集封闭（只查必填、不查多余键）→ extra key 用例应红
3. 让 sessionId 允许空串 → 空 sessionId 用例应红

每刀 try/finally 逐字节还原，末尾核 md5；不接管道（避免 BrokenPipe 打断还原）。
哨兵：开工检查源文件是否处于已注入态，是则硬失败。
"""

from __future__ import annotations

import hashlib
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "src" / "rpa_core" / "model" / "element_value.py"
TEST = ROOT / "tests" / "unit" / "test_element_value.py"
SENTINELS = ("if index >= matched:", "if set(value) != _REQUIRED_KEYS:")

INJECTIONS = [
    (
        "越界检查被摘掉",
        "    if index >= matched:\n        return f\"元素对象 index={index} 越界（展开时只命中 {matched} 个）\"\n",
        "    if False:\n        return None\n",
        ["test_bad_index_is_rejected", "test_require_raises_with_same_message"],
    ),
    (
        "键集封闭被放宽",
        "    if set(value) != _REQUIRED_KEYS:\n        return \"元素对象字段不完整或不合法（需要 kind/sessionId/selector/index/matchedCount）\"\n",
        "    if not _REQUIRED_KEYS.issubset(value):\n        return \"元素对象字段不完整或不合法（需要 kind/sessionId/selector/index/matchedCount）\"\n",
        ["test_extra_key_is_rejected", "test_missing_required_key_is_rejected"],
    ),
    (
        "空 sessionId 被放过",
        '    if not isinstance(session_id, str) or not session_id:\n        return "元素对象 sessionId 必须是非空字符串"\n',
        '    if not isinstance(session_id, str):\n        return "元素对象 sessionId 必须是非空字符串"\n',
        ["test_empty_identity_is_rejected"],
    ),
]


def md5(path: Path) -> str:
    return hashlib.md5(path.read_bytes()).hexdigest()


def run_tests(node_ids: list[str]) -> tuple[int, str]:
    cmd = [sys.executable, "-m", "pytest", "-q"]
    for node in node_ids:
        cmd.append(f"{TEST}::{node}")
    proc = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True)
    return proc.returncode, proc.stdout + proc.stderr


def main() -> int:
    text = SRC.read_text(encoding="utf-8")
    if "if False:" in text or "if not _REQUIRED_KEYS.issubset" in text:
        print("FAIL: 源文件处于已注入态，先还原再跑")
        return 1
    for sentinel in SENTINELS:
        if sentinel not in text:
            print(f"FAIL: 锚点不存在（可能已改动实现）：{sentinel}")
            return 1

    original_bytes = SRC.read_bytes()
    original_md5 = md5(SRC)
    ok = True
    try:
        for label, old, new, nodes in INJECTIONS:
            if old not in SRC.read_text(encoding="utf-8"):
                print(f"FAIL[{label}]: 注入锚点不存在")
                ok = False
                break
            SRC.write_text(SRC.read_text(encoding="utf-8").replace(old, new, 1), encoding="utf-8")
            rc, out = run_tests(nodes)
            # 注入后期望红（rc!=0）
            if rc == 0:
                print(f"FAIL[{label}]: 注入后判据仍绿（假绿灯）")
                ok = False
            else:
                print(f"OK[{label}]: 注入后判据变红")
                # 红必须对号：FAILED 行含对应用例名
                for node in nodes:
                    if node not in out and "FAILED" not in out:
                        print(f"  WARN[{label}]: 输出里没找到 {node}")
            SRC.write_bytes(original_bytes)
    finally:
        SRC.write_bytes(original_bytes)

    if md5(SRC) != original_md5:
        print("FAIL: 还原后 md5 不一致")
        return 1
    print("OK: 逐字节还原，md5 一致", original_md5)
    # 复跑全绿确认还原有效
    rc, out = run_tests([])
    if rc != 0:
        print("FAIL: 还原后测试未复绿")
        print(out[-2000:])
        return 1
    print("OK: 还原后测试复绿")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
