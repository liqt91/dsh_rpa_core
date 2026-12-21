"""APA-S5：正式运行路径不依赖设计期 Agent 框架。"""

import ast
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_formal_run_path_has_no_ai_or_agent_framework_dependency() -> None:
    forbidden = ("rpa_core.ai_assist", "langgraph", "langchain", "deepagents")
    offenders = []
    for package in ("runtime", "executors", "workers"):
        for path in (ROOT / "src/rpa_core" / package).rglob("*.py"):
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            for node in ast.walk(tree):
                names = []
                if isinstance(node, ast.Import):
                    names = [alias.name for alias in node.names]
                elif isinstance(node, ast.ImportFrom) and node.module:
                    names = [node.module]
                for name in names:
                    if any(name == item or name.startswith(item + ".") for item in forbidden):
                        offenders.append(f"{path.relative_to(ROOT)}:{name}")
    assert offenders == []


def test_default_runtime_dependencies_exclude_agent_extra() -> None:
    document = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    dependencies = document["project"]["dependencies"]
    names = [
        item.split(">", 1)[0].split("=", 1)[0].split("<", 1)[0].strip()
        for item in dependencies
    ]
    assert not {"langgraph", "langgraph-checkpoint-sqlite", "langchain", "deepagents"} & set(names)
