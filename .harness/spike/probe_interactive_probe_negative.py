"""可配置交互探页：分层、50 次预算、逐项授权、日志和 UI 的精确负向验证。"""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PROBE = "src/rpa_core/ai_assist/page_probe.py"
GRAPH = "src/rpa_core/ai_assist/langgraph_agent.py"
API = "apps/editor/api/api.py"
MAIN = "apps/editor/gui/src/main.js"
TARGETS = (PROBE, GRAPH, API, MAIN)
STATE = ROOT / "_sandbox/interactive_probe_negative_state.json"
SENTINEL = "INJECTED_INTERACTIVE_PROBE"
originals: dict[str, str] = {}

PAGE = "tests/contract/test_ai_assist_page_probe.py"
GRAPH_TEST = "tests/contract/test_ai_assist_langgraph_agent.py"
EDITOR = "tests/contract/test_editor_ai_draft.py"
RECOVERY = "tests/contract/test_ai_assist_agent_recovery.py"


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


def run(command: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run(
        command,
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )


def run_py(nodes: list[str]) -> subprocess.CompletedProcess:
    return run([sys.executable, "-m", "pytest", *nodes])


def require(condition: bool, message: str, result: subprocess.CompletedProcess) -> None:
    if condition:
        return
    print(result.stdout)
    print(result.stderr, file=sys.stderr)
    raise AssertionError(message)


def failed_nodes(result: subprocess.CompletedProcess) -> set[str]:
    return set(re.findall(r"^FAILED\s+(\S+)", result.stdout, re.MULTILINE))


def error_count(result: subprocess.CompletedProcess) -> int:
    match = re.search(r"(\d+) errors?(?:\s|,|$)", result.stdout)
    return int(match.group(1)) if match else 0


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
                    relative: {"original": text, "md5": md5(text), "sentinel": SENTINEL}
                    for relative, text in originals.items()
                },
            },
            ensure_ascii=False,
        )
        + "\n",
    )

    cases = [
        {
            "name": "risk classifier drops protected actions",
            "kind": "js",
            "path": PROBE,
            "old": "  if (category) {\n",
            "new": f"  if (false) {{  // {SENTINEL}\n",
        },
        {
            "name": "captcha planner bypass",
            "kind": "js",
            "path": PROBE,
            "old": "const captcha = Boolean(document.querySelector(\n"
            '  \'iframe[src*="captcha" i],input[name*="captcha" i],'
            '[class*="captcha" i],[id*="captcha" i]\',\n'
            ")) || /滑动.{0,12}验证|完成.{0,8}安全验证|人机验证|captcha/i.test(bodyText);\n",
            "new": f"const captcha = false;  // {SENTINEL}\n",
        },
        {
            "name": "risk click executes before authorization",
            "path": PROBE,
            "old": "            outcome = action_runner(page_action, execute)\n",
            "new": f"            execute()  # {SENTINEL}\n"
            '            outcome = {"authorized": True, "status": "succeeded"}\n',
            "nodes": [
                f"{PAGE}::test_guided_risk_action_requires_current_action_approval",
                f"{PAGE}::test_guided_risk_action_rejection_means_zero_execution",
            ],
        },
        {
            "name": "click budget not consumed",
            "path": PROBE,
            "old": "        else:\n            click_count += 1\n"
                   "        after = _eval_facts(client, tab_id, timeout_seconds)\n",
            "new": f"        else:\n            click_count += 0  # {SENTINEL}\n"
                   "        after = _eval_facts(client, tab_id, timeout_seconds)\n",
            "nodes": [
                f"{PAGE}::test_interactive_probe_click_budget_is_hard_limited",
                f"{PAGE}::test_default_policy_allows_exactly_fifty_hover_or_click_actions[click]",
            ],
        },
        {
            "name": "hover budget not consumed",
            "path": PROBE,
            "old": "            hover_count += 1\n",
            "new": f"            hover_count += 0  # {SENTINEL}\n",
            "nodes": [
                f"{PAGE}::test_default_policy_allows_exactly_fifty_hover_or_click_actions[hover]",
            ],
        },
        {
            "name": "read-only level bypass",
            "path": PROBE,
            "old": '            if current_policy.interaction_level == "read_only":\n',
            "new": f"            if False:  # {SENTINEL}\n",
            "nodes": [
                f"{PAGE}::test_read_only_and_safe_levels_never_request_or_execute_risky_actions"
            ],
        },
        {
            "name": "configured policy replaced at tool boundary",
            "path": GRAPH,
            "old": "                    policy=policy,\n",
            "new": f"                    policy=ProbePolicy(),  # {SENTINEL}\n",
            "nodes": [
                f"{GRAPH_TEST}::test_probe_policy_reaches_tool_and_risk_action_has_its_own_journal"
            ],
        },
        {
            "name": "host denial ignored",
            "path": GRAPH,
            "old": "            accepted = self.authorize_page_action(action) is True\n",
            "new": f"            accepted = True  # {SENTINEL}\n",
            "nodes": [
                f"{EDITOR}::test_risk_action_rpc_authorizes_only_matching_action_once[False]"
            ],
        },
        {
            "name": "risk child result not persisted",
            "path": GRAPH,
            "old": "        self.journal.complete(result)\n"
                   '        return {"authorized": True, "status": "succeeded"}\n',
            "new": f"        pass  # {SENTINEL}\n"
                   '        return {"authorized": True, "status": "succeeded"}\n',
            "nodes": [
                f"{GRAPH_TEST}::test_probe_policy_reaches_tool_and_risk_action_has_its_own_journal"
            ],
        },
        {
            "name": "wrong action id accepted by RPC",
            "path": API,
            "old": "        if not action or action.get(\"action_id\") != action_id"
                   " or event is None:\n",
            "new": f"        if not action or event is None:  # {SENTINEL}\n",
            "nodes": [
                f"{EDITOR}::test_risk_action_rpc_authorizes_only_matching_action_once[True]",
                f"{EDITOR}::test_risk_action_rpc_authorizes_only_matching_action_once[False]",
            ],
        },
        {
            "name": "risk crash marked failed and returned",
            "path": GRAPH,
            "old": "        except Exception as exc:  # noqa: BLE001 - 子动作失败也必须完成日志，"
                   "不覆盖真实错误码\n",
            "new": f"        except BaseException as exc:  # {SENTINEL}\n",
            "nodes": [
                f"{RECOVERY}::test_authorized_page_action_crash_recovers_without_replaying_click"
            ],
        },
        {
            "name": "pending risk card hidden",
            "kind": "ui",
            "path": MAIN,
            "old": "  if (pendingAction && AI_STREAM.shownAction !== pendingActionId) {\n",
            "new": f"  if (false && AI_STREAM.shownAction !== pendingActionId) {{  // {SENTINEL}\n",
        },
        {
            "name": "configured policy omitted from authorization RPC",
            "kind": "ui",
            "path": MAIN,
            "old": "      policy: AI_DRAFT.probePolicy,\n",
            "new": f"      policy: undefined,  // {SENTINEL}\n",
        },
        {
            "name": "answered risk button remains enabled",
            "kind": "ui",
            "path": MAIN,
            "old": "  for (const button of buttons) button.disabled = true\n",
            "new": f"  for (const button of buttons) button.disabled = false  // {SENTINEL}\n",
        },
        {
            "name": "close text recognizer disabled",
            "kind": "js",
            "path": PROBE,
            "old": "const closeText = new RegExp('^(关闭|取消|知道了|跳过|以后再说|不再提示|'\n"
                   "  + '×|✕|✖|x|close|dismiss)$', 'i');\n",
            "new": f"const closeText = new RegExp('^永不命中$', 'i');  // {SENTINEL}\n",
        },
        {
            "name": "covered recovery skipped",
            "path": PROBE,
            "old": "            if error == \"ELEMENT_COVERED\""
                   " and covered_attempts.get(action_key, 0) < 1:\n",
            "new": f"            if False:  # {SENTINEL}\n",
            "nodes": [
                f"{PAGE}::test_covered_safe_action_closes_overlay_and_retries_without_no_progress_exit",
                f"{PAGE}::test_covered_risk_action_closes_overlay_but_requires_fresh_authorization",
            ],
        },
        {
            "name": "covered recovery uses stale plan",
            "path": PROBE,
            "old": "                recovery_plan = client.submit(\n"
                   "                    \"page.eval\",\n"
                   "                    {\"tabId\": tab_id, \"script\": _EXPLORATION_SCRIPT},\n"
                   "                    timeout_seconds=timeout_seconds,\n"
                   "                ).get(\"result\") or {}\n",
            "new": f"                recovery_plan = plan  # {SENTINEL}\n",
            "nodes": [
                f"{PAGE}::test_covered_safe_action_closes_overlay_and_retries_without_no_progress_exit",
                f"{PAGE}::test_covered_risk_action_closes_overlay_but_requires_fresh_authorization",
            ],
        },
        {
            "name": "failed action evidence dropped",
            "path": PROBE,
            "old": "            steps.append(failed_step)\n",
            "new": f"            pass  # {SENTINEL}\n",
            "nodes": [
                f"{PAGE}::test_covered_safe_action_closes_overlay_and_retries_without_no_progress_exit",
                f"{PAGE}::test_covered_action_without_other_close_entry_fails_with_action_evidence",
                f"{PAGE}::test_covered_risk_action_closes_overlay_but_requires_fresh_authorization",
            ],
        },
        {
            "name": "risk retry reuses action id",
            "path": PROBE,
            "old": "    canonical = json.dumps(action, ensure_ascii=False, sort_keys=True, "
                   "separators=(\",\", \":\"))\n",
            "new": f"    canonical = json.dumps(action.get('url'), sort_keys=True)  # {SENTINEL}\n",
            "nodes": [
                f"{PAGE}::test_covered_risk_action_closes_overlay_but_requires_fresh_authorization",
            ],
        },
        {
            "name": "covered error dropped by graph projection",
            "path": GRAPH,
            "old": "            \"error\": _clean_text(step.get(\"error\"), 64),\n",
            "new": f"            \"error\": \"\",  # {SENTINEL}\n",
            "nodes": [
                f"{GRAPH_TEST}::test_page_observation_is_redacted_bounded_and_drops_extra_fields"
            ],
        },
        {
            "name": "unrecovered covered observation returns to model",
            "path": GRAPH,
            "old": "        elif \"ELEMENT_COVERED\" in "
                   "(result.output.get(\"exploration\") or {}).get(\"blockers\", []):\n",
            "new": f"        elif False:  # {SENTINEL}\n",
            "nodes": [
                f"{GRAPH_TEST}::test_unrecovered_covered_observation_stops_without_fake_manual_resume"
            ],
        },
        {
            "name": "initial empty facts accepted without waiting",
            "path": PROBE,
            "old": "        facts = _wait_for_facts(client, tab_id, timeout_seconds)\n",
            "new": f"        facts = _eval_facts(client, tab_id, timeout_seconds)  # {SENTINEL}\n",
            "nodes": [
                f"{PAGE}::test_probe_waits_for_dynamic_facts_instead_of_accepting_first_empty_read"
            ],
        },
        {
            "name": "single no-progress step stops exploration",
            "path": PROBE,
            "old": "            status = \"no_progress\"\n            continue\n",
            "new": f"            status = \"no_progress\"\n            break  # {SENTINEL}\n",
            "nodes": [
                f"{PAGE}::test_single_step_without_new_controls_does_not_stop_remaining_exploration"
            ],
        },
        {
            "name": "navigation lifecycle not reported",
            "path": PROBE,
            "old": "        lifecycle(\"navigated\")\n",
            "new": f"        pass  # {SENTINEL}\n",
            "nodes": [f"{PAGE}::test_probe_page_reads_facts_and_closes_tab"],
        },
        {
            "name": "initial empty facts hide final loaded page",
            "path": PROBE,
            "old": "        if explore and not facts.get(\"title\") and not interactive:\n"
                   "            # 初次空观察不能覆盖后续已加载页面的事实，结束前再读一次。\n"
                   "            facts = _eval_facts(client, tab_id, timeout_seconds)\n",
            "new": f"        if explore and not facts.get(\"title\") and not interactive:\n"
                   f"            pass  # {SENTINEL}\n",
            "nodes": [f"{PAGE}::test_final_loaded_facts_replace_initial_empty_observation"],
        },
        {
            "name": "editor drops probe lifecycle events",
            "path": API,
            "old": "            on_lifecycle=on_lifecycle,\n",
            "new": f"            on_lifecycle=None,  # {SENTINEL}\n",
            "nodes": [f"{EDITOR}::test_start_probes_page_once_and_reuses_facts"],
        },
        {
            "name": "navigation links return to hover candidates",
            "kind": "js",
            "path": PROBE,
            "old": "  const hoverable = tag !== 'a' && role !== 'link';\n",
            "new": f"  const hoverable = true;  // {SENTINEL}\n",
        },
        {
            "name": "covered optional hover aborts all paths",
            "path": PROBE,
            "old": "            if error == \"ELEMENT_COVERED\""
                   " and kind == \"hover\" and not risky:\n",
            "new": f"            if False:  # {SENTINEL}\n",
            "nodes": [f"{PAGE}::test_covered_optional_hover_without_close_skips_to_next_path"],
        },
        {
            "name": "dialog evidence overwritten",
            "path": PROBE,
            "old": "        if not dialogs:\n",
            "new": f"        if False:  # {SENTINEL}\n",
            "nodes": [
                f"{PAGE}::test_interactive_probe_hovers_and_clicks_only_bounded_local_controls"
            ],
        },
        {
            "name": "captcha marks exploration ready",
            "path": GRAPH,
            "old": "        if result.status == \"succeeded\""
                   " and not result.output.get(\"blocked\", False):\n",
            "new": f'        if result.status == "succeeded":  # {SENTINEL}\n',
            "nodes": [
                f"{GRAPH_TEST}::test_captcha_observation_blocks_exploration_ready_and_asks_user"
            ],
        },
    ]
    all_nodes = sorted({node for case in cases for node in case.get("nodes", [])})
    try:
        baseline = run_py(all_nodes)
        passed = re.search(r"(\d+) passed", baseline.stdout)
        require(
            baseline.returncode == 0 and passed and int(passed.group(1)) >= len(all_nodes),
            "Python 对照未全绿或收集数不足",
            baseline,
        )
        require(
            run(["node", "scripts/check_interactive_probe.mjs"]).returncode == 0,
            "JS 对照未通过",
            run(["node", "scripts/check_interactive_probe.mjs"]),
        )
        ui_baseline = run(["node", "scripts/check_ai_draft_ui.mjs"])
        require(ui_baseline.returncode == 0, "UI 对照未通过", ui_baseline)
        print(f"BASELINE python={passed.group(1)}, js=1, ui=1")
        for case in cases:
            restore()
            path = ROOT / case["path"]
            text = path.read_text(encoding="utf-8")
            assert text.count(case["old"]) == 1, f"锚点不唯一：{case['name']}"
            write(path, text.replace(case["old"], case["new"]))
            assert SENTINEL in path.read_text(encoding="utf-8")
            if case.get("kind") == "js":
                result = run(["node", "scripts/check_interactive_probe.mjs"])
                require(result.returncode != 0, f"{case['name']}：JS 未变红", result)
            elif case.get("kind") == "ui":
                result = run(["node", "scripts/check_ai_draft_ui.mjs"])
                require(result.returncode != 0, f"{case['name']}：UI 未变红", result)
            else:
                result = run_py(case["nodes"])
                actual = failed_nodes(result)
                expected = set(case["nodes"])
                require(
                    result.returncode != 0 and actual == expected and error_count(result) == 0,
                    f"{case['name']}：预期 {sorted(expected)}，实际 {sorted(actual)}",
                    result,
                )
            print(f"NEGATIVE PASS {case['name']}")
    finally:
        restore()
    restored = run_py(all_nodes)
    require(restored.returncode == 0, "Python 还原后未复绿", restored)
    require(
        run(["node", "scripts/check_interactive_probe.mjs"]).returncode == 0,
        "JS 还原后未复绿",
        run(["node", "scripts/check_interactive_probe.mjs"]),
    )
    ui_restored = run(["node", "scripts/check_ai_draft_ui.mjs"])
    require(ui_restored.returncode == 0, "UI 还原后未复绿", ui_restored)
    for relative, original in originals.items():
        assert md5((ROOT / relative).read_text(encoding="utf-8")) == md5(original)
    print(f"RESTORED python={len(all_nodes)} 组选择器, js=1, ui=1; md5 逐字节还原")


if __name__ == "__main__":
    main()
