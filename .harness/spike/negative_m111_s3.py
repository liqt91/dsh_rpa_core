"""M111-S3 负向验证：注入破坏统一主日志的五个判据点，确认门禁真的会红。

纪律：refresh_backups + 哨兵自检 + try/finally 逐字节还原 + 锚点整行唯一 +
期望失败集按推理补全（不照抄实际）+ 不接管道。
"""

from __future__ import annotations

import hashlib
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PY = ROOT / ".venv" / "Scripts" / "python.exe"
TEST = "tests/unit/test_logging_config.py"
META = "tests/contract/test_ext_bridge.py"

LOGGING = ROOT / "src" / "rpa_core" / "logging_config.py"
EXT = ROOT / "src" / "rpa_core" / "workers" / "ext_bridge.py"
API = ROOT / "apps" / "editor" / "api" / "api.py"

SENTINEL = "NEGATIVE-M111-S3-ACTIVE"

# 锚点整行取、不带尾随换行；互为兜底的两层一次删整对。
IDEMPOTENT = "    cached = _cache.get(key)\n    if cached is not None:\n        return cached"
FORMATTER = (
    '        handler.setFormatter(logging.Formatter(LOG_FORMAT, datefmt=LOG_DATEFMT))'
)
EXT_WIRE = '    get_logger("ext_bridge", path=_log_path()).info(message)'
API_FORMAT = "        handler.setFormatter(logging.Formatter(LOG_FORMAT, datefmt=LOG_DATEFMT))"

BACKUPS: dict[Path, bytes] = {}


def refresh_backups() -> None:
    for path in (LOGGING, EXT, API):
        BACKUPS[path] = path.read_bytes()


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def assert_sentinel_clean() -> None:
    for path in (LOGGING, EXT, API):
        assert SENTINEL not in path.read_text(encoding="utf-8"), f"哨兵残留：{path}"


def inject(path: Path, anchor: str, replacement: str) -> None:
    text = path.read_text(encoding="utf-8")
    count = text.count(anchor)
    assert count == 1, f"锚点不唯一：{path} count={count}"
    path.write_bytes(text.replace(anchor, replacement).encode("utf-8"))


def restore_all() -> None:
    for path, data in BACKUPS.items():
        path.write_bytes(data)


def run_pytest(target: str) -> tuple[int, str]:
    proc = subprocess.run(
        [str(PY), "-m", "pytest", target, "-q"],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    return proc.returncode, proc.stdout + proc.stderr


def check(
    name: str,
    edits: list[tuple[Path, str, str]],
    expected_failed: set[str],
    meta_ok: bool = True,
) -> None:
    refresh_backups()
    try:
        assert_sentinel_clean()
        for path, anchor, replacement in edits:
            inject(path, anchor, replacement)
        rc, out = run_pytest(TEST)
        failed = {
            line.split("::", 1)[1].split(" ", 1)[0]
            for line in out.splitlines()
            if line.startswith("FAILED ")
        }
        assert rc != 0, f"{name} 注入后仍全绿"
        # 只认 pytest 的收集/装配错误行（ERROR tests/...）；断言消息里出现
        # "ERROR" 字样（如正则里的 [ERROR]）不算——之前全字符串包含误报过。
        collect_errors = [
            line for line in out.splitlines() if line.startswith("ERROR tests/")
        ]
        assert not collect_errors, (
            f"{name} 出现收集错误（注入语法破坏？）：\n" + "\n".join(collect_errors)
        )
        assert failed == expected_failed, (
            f"{name} 失败集不符：实际={sorted(failed)} 期望={sorted(expected_failed)}\n"
            f"{out[-1500:]}"
        )
        if meta_ok:
            meta_rc, meta_out = run_pytest(META)
            assert meta_rc == 0, f"{name} 元验证红了：\n{meta_out[-1200:]}"
        print(f"{name}: PASS (红 {len(failed)} 条，精确匹配)")
    finally:
        restore_all()
        assert_sentinel_clean()
    for path in (LOGGING, EXT, API):
        assert digest(path) == hashlib.sha256(BACKUPS[path]).hexdigest(), f"还原失败：{path}"


def main() -> None:
    refresh_backups()

    # N1：关掉幂等缓存 ⇒ 同组件两次写入挂两套 handler，重复行 + 幂等对象断言红。
    # 注：same_component 用例只调一次 get_logger，不受缓存影响；真正红的只有幂等断言。
    check(
        "N1 关幂等缓存",
        [(LOGGING, IDEMPOTENT, "")],
        {"test_get_logger_idempotent"},
    )

    # N2：formatter 去掉统一格式 ⇒ 格式字段断言、两处收编格式断言红。
    check(
        "N2 关统一格式",
        [(LOGGING, FORMATTER, "        pass")],
        {
            "test_format_fields_complete",
            "test_ext_bridge_log_uses_unified_format",
        },
    )

    # N3：ext_bridge 回退到收编前的手写格式——消息仍落盘（契约绿），但统一格式判据红。
    # 不能用 print(stderr) 代替：那样连「必须落盘」的契约都破坏了，元验证会红。
    old_style = (
        "    try:\n"
        "        with _log_path().open(\"a\", encoding=\"utf-8\") as handle:\n"
        "            handle.write(message + \"\\n\")\n"
        "    except OSError:\n"
        "        pass"
    )
    check(
        "N3 断 ext_bridge 接线",
        [(EXT, EXT_WIRE, old_style)],
        {"test_ext_bridge_log_uses_unified_format"},
    )

    # N4：editor 侧 formatter 回退旧格式 ⇒ 静态形状断言红。
    check(
        "N4 断 editor 格式统一",
        [
            (
                API,
                API_FORMAT,
                '        handler.setFormatter(logging.Formatter("%(message)s"))',
            )
        ],
        {"test_editor_bridge_handler_uses_unified_format"},
    )

    print("ALL NEGATIVE CHECKS PASSED (4/4)")


if __name__ == "__main__":
    main()
