"""APA 会话动作 ID 隔离：注入模型命名与跨会话判重缺陷，精确验红并还原。"""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
AGENT = "src/rpa_core/ai_assist/agent.py"
GRAPH = "src/rpa_core/ai_assist/langgraph_agent.py"
GRAPH_TEST = (
    "tests/contract/test_ai_assist_langgraph_agent.py"
    "::test_same_model_action_ids_do_not_collide_across_draft_sessions"
)
REPEAT_TEST = (
    "tests/contract/test_ai_assist_langgraph_agent.py"
    "::test_repeated_action_is_stopped_before_second_tool_call"
)
RPC_TEST = (
    "tests/contract/test_editor_ai_draft.py"
    "::test_two_draft_chats_can_probe_same_url_with_same_model_action_ids"
)
TEST_FILES = [
    "tests/contract/test_ai_assist_langgraph_agent.py",
    "tests/contract/test_editor_ai_draft.py",
]
TARGETS = (AGENT, GRAPH)
STATE = ROOT / "_sandbox/action_namespace_negative_state.json"
SENTINEL = "INJECTED_ACTION_NAMESPACE"
originals: dict[str, str] = {}


def md5(text: str) -> str:
    return hashlib.md5(text.encode("utf-8")).hexdigest()


def write(path: Path, text: str) -> None:
    path.write_text(text, encoding="utf-8", newline="\n")


def restore() -> None:
    for relative, original in originals.items():
        path = ROOT / relative
        if SENTINEL in path.read_text(encoding="utf-8"):
            write(path, original)
        assert md5(path.read_text(encoding="utf-8")) == md5(original)
    write(STATE, "{}\n")


def run_tests(nodes: list[str] | None = None):
    result = subprocess.run(
        [sys.executable, "-m", "pytest", *(nodes or TEST_FILES)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    failed = {
        line[len("FAILED "):].split(" ", 1)[0].split("[", 1)[0]
        for line in result.stdout.splitlines()
        if line.startswith("FAILED ")
    }
    errors = re.search(r"(\d+) errors?(?:\s|,|$)", result.stdout)
    passed = re.search(r"(\d+) passed", result.stdout)
    return result, failed, int(errors.group(1)) if errors else 0, passed


def require(condition: bool, message: str, result: subprocess.CompletedProcess) -> None:
    if condition:
        return
    print(result.stdout)
    print(result.stderr, file=sys.stderr)
    raise AssertionError(message)


def main() -> None:
    if STATE.exists():
        saved = json.loads(STATE.read_text(encoding="utf-8"))
        for relative, item in saved.get("files", {}).items():
            path = ROOT / relative
            if item["sentinel"] in path.read_text(encoding="utf-8"):
                write(path, item["original"])
    for relative in TARGETS:
        text = (ROOT / relative).read_text(encoding="utf-8")
        if SENTINEL in text:
            raise RuntimeError(f"发现无凭证注入哨兵：{relative}")
        originals[relative] = text
    write(
        STATE,
        json.dumps(
            {
                "files": {
                    relative: {
                        "original": text,
                        "md5": md5(text),
                        "sentinel": SENTINEL,
                    }
                    for relative, text in originals.items()
                }
            },
            ensure_ascii=False,
        ) + "\n",
    )
    cases = [
        (
            "model owns execution action ids",
            AGENT,
            "        if self.namespace:\n",
            f"        if False and self.namespace:  # {SENTINEL}\n",
            [GRAPH_TEST, REPEAT_TEST, RPC_TEST],
        ),
        (
            "graph drops thread action namespace",
            GRAPH,
            "        action_namespace=thread_id,\n",
            f"        action_namespace=\"\",  # {SENTINEL}\n",
            [GRAPH_TEST, REPEAT_TEST, RPC_TEST],
        ),
        (
            "repeated page guard crosses draft sessions",
            AGENT,
            "            and record.scope.get(\"session_id\") == scope.session_id\n",
            f"            and True  # {SENTINEL}\n",
            [GRAPH_TEST, RPC_TEST],
        ),
    ]
    try:
        baseline, failed, errors, passed = run_tests()
        require(
            baseline.returncode == 0 and passed and int(passed.group(1)) >= 1,
            "对照测试未全绿或未收集到用例",
            baseline,
        )
        print(f"BASELINE passed={passed.group(1)}")
        for name, relative, old, new, nodes in cases:
            restore()
            path = ROOT / relative
            text = path.read_text(encoding="utf-8")
            assert text.count(old) == 1, f"锚点不唯一：{name}"
            write(path, text.replace(old, new))
            assert SENTINEL in path.read_text(encoding="utf-8")
            result, failed, errors, _ = run_tests(nodes)
            expected = set(nodes)
            require(
                result.returncode != 0 and failed == expected and errors == 0,
                f"{name}：预期 {sorted(expected)}，实际 {sorted(failed)}，errors={errors}",
                result,
            )
            print(f"NEGATIVE PASS {name}: {len(expected)} 条精确变红")
    finally:
        restore()
    restored, failed, errors, passed = run_tests()
    require(
        restored.returncode == 0 and passed and int(passed.group(1)) >= 1,
        "还原后测试未复绿",
        restored,
    )
    for relative, original in originals.items():
        assert md5((ROOT / relative).read_text(encoding="utf-8")) == md5(original)
    print(f"RESTORED passed={passed.group(1)}; md5 逐字节还原")


if __name__ == "__main__":
    main()
