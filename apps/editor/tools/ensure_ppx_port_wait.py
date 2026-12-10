"""幂等给 ppx_py 的前端端口等待兜底续命（默认 30s → 180s）。

为什么随仓放一个脚本：上游 6.0.1 把 `ppx dev` 的端口等待写死 30s，而这台机器
项目盘是 HDD，vite **每天首次**冷启动实测 26~30s（热启动 1.5s），正压在门槛上，
表现为「等待前端开发服务端口 5173 超时」。就地改过 uv tool 里的那一行，但
`ppx update` / 重装会覆盖，所以需要一条可重复执行的恢复命令。

只改兜底等待：子进程提前退出仍然即时失败，不会把真错误拖成 3 分钟。
`run_probe.py::wait_vite` 的 240s 是另一条线（探针必须晚于 ppx 放弃）。

用法：
    uv run python apps/editor/tools/ensure_ppx_port_wait.py           # 自动定位并补
    uv run python apps/editor/tools/ensure_ppx_port_wait.py --check   # 只查不改
    uv run python apps/editor/tools/ensure_ppx_port_wait.py --file <dev.py>

退出码：0 = 已就位（或本次补好），1 = 定位不到 / 默认值不是预期的 30 或 180。
"""

from __future__ import annotations

import argparse
import ast
import re
import subprocess
import sys
from pathlib import Path

DEFAULT_SECONDS = 180.0
UPSTREAM_SECONDS = 30.0

# 只匹配签名里的默认值，不碰函数体里的任何数字（例如 socket 的 0.2s 轮询）。
_SIGNATURE = re.compile(
    r"(def _wait_for_port\(port: int, process: subprocess\.Popen\[bytes\], timeout: float = )"
    r"(\d+(?:\.\d+)?)(?=\))"
)


def default_timeout(source: str) -> float:
    """从 AST 读真实默认值——正则只负责改写，不能拿它当判据。"""
    tree = ast.parse(source)
    for node in ast.walk(tree):
        if not isinstance(node, ast.FunctionDef) or node.name != "_wait_for_port":
            continue
        # ast.arguments.defaults 只对齐尾部有几个默认值的参数，arg 节点上没有 .default。
        positional = node.args.posonlyargs + node.args.args
        defaults = node.args.defaults
        for index, arg in enumerate(positional):
            if arg.arg != "timeout" or index < len(positional) - len(defaults):
                continue
            default = defaults[index - (len(positional) - len(defaults))]
            if isinstance(default, ast.Constant) and isinstance(
                default.value, (int, float)
            ):
                return float(default.value)
    raise ValueError("找不到 _wait_for_port(timeout=...) 的默认值")


def patch_source(source: str) -> tuple[str, str]:
    """返回 (新源码, 状态)；状态：already / patched / unexpected。"""
    current = default_timeout(source)
    if current == DEFAULT_SECONDS:
        return source, "already"
    if current != UPSTREAM_SECONDS:
        return source, "unexpected"
    updated, count = _SIGNATURE.subn(
        lambda match: f"{match.group(1)}{DEFAULT_SECONDS:g}", source
    )
    if count != 1:
        raise ValueError(f"签名匹配 {count} 处，预期恰好 1 处，拒绝猜测")
    if default_timeout(updated) != DEFAULT_SECONDS:
        raise ValueError("改写后 AST 读回的默认值不对，拒绝落盘")
    return updated, "patched"


def patch_file(path: Path, *, apply: bool = True) -> str:
    """幂等补一个文件；`apply=False` 时只判状态，一个字节都不写。"""
    source = path.read_text(encoding="utf-8")
    updated, state = patch_source(source)
    if state == "patched" and apply:
        # Windows 上 write_text 会把 LF 转成 CRLF，这里保持原字节风格。
        path.write_bytes(updated.encode("utf-8"))
    return state


def find_dev_py() -> Path:
    root = subprocess.run(
        ["uv", "tool", "dir"], capture_output=True, text=True, check=True
    ).stdout.strip()
    hits = sorted(Path(root).rglob("ppx_py/commands/dev.py"))
    if len(hits) != 1:
        raise FileNotFoundError(
            f"在 {root} 下找到 {len(hits)} 个 ppx_py/commands/dev.py，"
            "请用 --file 明确指定"
        )
    return hits[0]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--file", type=Path, help="直接指定 dev.py，跳过自动定位")
    parser.add_argument("--check", action="store_true", help="只判状态，不写文件")
    args = parser.parse_args()

    try:
        path = args.file or find_dev_py()
        state = patch_file(path, apply=not args.check)
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        print(f"失败：{error}", file=sys.stderr)
        return 1

    value = default_timeout(path.read_text(encoding="utf-8"))
    verb = {"already": "已就位", "patched": "已补齐", "unexpected": "默认值不认识"}[state]
    print(f"{verb}: {path} (timeout={value:g}s)")
    return 0 if state != "unexpected" else 1


if __name__ == "__main__":
    raise SystemExit(main())
