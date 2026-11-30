"""L1 契约矩阵驱动（展示板通道）：读用例表 → 真子进程执行 → 断言 outputs 与磁盘。

与 `test_data_matrix.py` 同一个驱动层（`tests/commands/matrix.py`），差别只在命名空间。
board 的读写是纯文件操作，真子进程就是真机：能一次验到执行器下发了什么、worker 回了
什么、`boards/<id>.json` 落盘后是什么。
"""

from __future__ import annotations

import asyncio
import time

import pytest

from rpa_core.executors.python_worker import PythonWorkerExecutor
from rpa_core.model.command import CommandInvocation
from tests.commands.guard import assert_confined
from tests.commands.matrix import (
    check_expect,
    iter_variants,
    materialize_inputs,
    prepare_setup,
)

NAMESPACES = ("board",)

# 变体名里的 `::` 等字符在 Windows 上不是合法文件名字符，建目录前先净化
_INVALID_NAME_CHARS = '<>:"/\\|?*'


@pytest.fixture
def matrix_variant_dir(matrix_tmp_dir, request):
    """每个变体一个干净目录（名字取 pytest 的 id，便于失败时按图索骥）。"""
    raw = request.node.name.split("[", 1)[-1].rstrip("]")
    name = "".join("-" if char in _INVALID_NAME_CHARS else char for char in raw)
    path = matrix_tmp_dir / name
    path.mkdir(parents=True, exist_ok=True)
    return path


@pytest.mark.parametrize("command, spec, variant", list(iter_variants(*NAMESPACES)))
def test_command_variant(matrix_variant_dir, command, spec, variant):
    base = matrix_variant_dir
    materialized = materialize_inputs(variant, base)
    assert_confined(materialized, base)

    inputs = materialized.get("inputs", {})
    prepare_setup(materialized.get("setup") or {}, base)

    executor = PythonWorkerExecutor()
    invocation = CommandInvocation(
        command_id=command,
        command_version="1.0.0",
        run_id="matrix",
        step_id="step",
        inputs=inputs,
    )
    started = time.perf_counter()
    try:
        result = asyncio.run(executor.execute(invocation, asyncio.Event()))
    finally:
        asyncio.run(executor.close())
    elapsed_ms = (time.perf_counter() - started) * 1000.0

    problems = check_expect(
        materialized["expect"], result=result, tmp_dir=base, elapsed_ms=elapsed_ms
    )

    if executor.active_process_count:
        problems.append(
            f"worker 子进程未回收：active_process_count={executor.active_process_count}"
        )

    assert not problems, "\n".join(["用例断言失败：", *problems])
