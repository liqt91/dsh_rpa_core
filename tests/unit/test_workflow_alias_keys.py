"""手写流程把「Python 字段名」写成 JSON 键时必须报错，不许静默丢弃。

背景（2026-11-30 查「打印日志不解析变量」时挖到）：`rpa-core run/validate` 原来用
`Workflow.model_validate_json`，pydantic 的 JSON 快路径把「恰好等于字段名、但别名不同」的键
（`with_` / `expr_modes` / `element_refs` / `otherwise`）当成已知键跳过，`extra="forbid"`
根本不判 ⇒ `expr_modes` 被静默丢掉：流程 exit=0、参数没填，表现成「fx 配了不生效」。
所以判据钉**用户真走的那条路**（`cli._load_workflow`，`run`/`validate`/`compile` 共用），
并额外跑一次子进程确认退出码与结构化错误没被 traceback 顶掉。
"""

import json
import os
import subprocess
from pathlib import Path

import pytest
from pydantic import ValidationError

from rpa_core.cli import _load_workflow, _validation_summary
from rpa_core.model.workflow import ALIASED_FIELD_NAMES

ROOT = Path(__file__).resolve().parents[2]
PY = Path(os.environ.get("RPA_TEST_PYTHON") or ROOT / ".venv" / "Scripts" / "python.exe")


def _write(tmp_path: Path, node: dict, name: str = "workflow.json") -> Path:
    path = tmp_path / name
    path.write_text(
        json.dumps(
            {
                "id": "alias-key-test",
                "name": "alias-key-test",
                "root": {"type": "sequence", "id": "root", "children": [node]},
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    return path


ACTION_NODE = {"type": "action", "id": "n1", "command": "data.log", "with": {"message": "x"}}


@pytest.mark.parametrize(
    ("wrong_key", "right_alias", "extra"),
    [
        ("expr_modes", "_exprModes", {"message": "fx"}),
        ("with_", "with", {"message": "x"}),
        ("element_refs", "elementRefs", {"message": "btn"}),
    ],
)
def test_action_field_name_key_is_rejected(
    tmp_path: Path, wrong_key: str, right_alias: str, extra: dict
) -> None:
    node = {**ACTION_NODE, wrong_key: extra}
    with pytest.raises(ValidationError) as excinfo:
        _load_workflow(_write(tmp_path, node))
    summary = _validation_summary(excinfo.value)
    assert wrong_key in summary, summary
    assert f"`{right_alias}`" in summary, f"没告诉用户该写 `{right_alias}`：{summary}"


def test_if_otherwise_key_is_rejected(tmp_path: Path) -> None:
    node = {
        "type": "if",
        "id": "if1",
        "condition": {"op": "truthy", "left": True},
        "then": [],
        "otherwise": [],
    }
    with pytest.raises(ValidationError) as excinfo:
        _load_workflow(_write(tmp_path, node))
    assert "`else`" in _validation_summary(excinfo.value)


def test_correct_aliases_still_resolve(tmp_path: Path) -> None:
    """正例必须同时成立：只加拦截、把合法写法也拦掉就是另一个 bug。"""
    node = {
        **ACTION_NODE,
        "_exprModes": {"message": "fx"},
        # 引用与快照不能同键（M52 S6），所以用例用另一个参数验证 `elementRefs` 键名
        "elementRefs": {"selector": "按钮"},
    }
    action = _load_workflow(_write(tmp_path, node)).root.children[0]
    assert action.with_ == {"message": "x"}
    assert action.expr_modes == {"message": "fx"}
    assert action.element_refs == {"selector": "按钮"}


def test_unrelated_unknown_key_has_no_alias_hint(tmp_path: Path) -> None:
    """别名提示只给「真的写错键名」的情况，别把普通未知键也套上假修法。"""
    with pytest.raises(ValidationError) as excinfo:
        _load_workflow(_write(tmp_path, {**ACTION_NODE, "zzz": 1}))
    summary = _validation_summary(excinfo.value)
    assert "zzz" in summary and "JSON 键名应写成" not in summary, summary


def test_broken_json_still_reports_json_error(tmp_path: Path) -> None:
    """语法错还是走 pydantic 的 JSON 报错（改加载方式不能把 `Invalid JSON` 变成 traceback）。"""
    path = tmp_path / "bad.json"
    path.write_text("{oops", encoding="utf-8")
    with pytest.raises(ValidationError) as excinfo:
        _load_workflow(path)
    assert "JSON" in _validation_summary(excinfo.value)


def test_alias_table_covers_every_aliased_node_field() -> None:
    """别名表是报错文案的唯一事实源：模型里出现了新的「字段名≠别名」就必须进来。"""
    assert ALIASED_FIELD_NAMES == {
        "with_": "with",
        "expr_modes": "_exprModes",
        "element_refs": "elementRefs",
        "comment": "_comment",
        "otherwise": "else",
    }


def test_cli_validate_exits_2_with_structured_error(tmp_path: Path) -> None:
    """端到端：用户真跑 `rpa-core validate`，要看到 INVALID_WORKFLOW + 修法，不是 exit 0。"""
    path = _write(tmp_path, {**ACTION_NODE, "expr_modes": {"message": "fx"}})
    proc = subprocess.run(
        [str(PY), "-m", "rpa_core.cli", "validate", str(path)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        cwd=ROOT,
    )
    assert proc.returncode == 2, proc.stderr
    assert "Traceback" not in proc.stderr, proc.stderr
    # 解释器启动噪声（如本机 sitecustomize 的告警）也在 stderr 里，取那条 JSON 错误行
    payload = next(line for line in proc.stderr.splitlines() if line.startswith("{"))
    error = json.loads(payload)
    assert error["error"] == "INVALID_WORKFLOW"
    assert "`_exprModes`" in error["message"], error["message"]
