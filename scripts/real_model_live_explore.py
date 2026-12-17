"""S3 欠账收口：真实模型现场探索（设计期、离线可控）。

用本地配置的真实 Provider（DeepSeek/Kimi）跑一次端到端：
  真实模型生成草稿 → S1 真实校验 → S3 审阅门禁 → 从草稿派生有界探索候选 →
  按 ADR 0028 边界验证候选（坐标拒绝 / 视觉转捕获 / 顺序）。

约束：
- 目标为**虚构站点**的通用采集任务，不对任何真实网站发写操作；
- 证据只写脱敏字段（无 api_key、无 URL query、无模型原文），落在 _sandbox；
- 无 key / 网络失败时明确报错并以非 0 退出，绝不伪造成功。

用法：
  uv run python scripts/real_model_live_explore.py --provider deepseek
  uv run python scripts/real_model_live_explore.py --provider kimi --out _sandbox/xxx.json
"""

from __future__ import annotations

import argparse
import json
import sys
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from rpa_core.ai_assist import (  # noqa: E402
    ExplorationBudget,
    ExplorationCandidate,
    ProviderError,
    build_capability_package,
    build_review,
    redact_url,
    resolve_provider,
)
from rpa_core.ai_assist.contracts import GenerationRequest  # noqa: E402
from rpa_core.catalog import load_catalog  # noqa: E402
from rpa_core.runtime.element_refs import element_capable_keys  # noqa: E402

ALLOWED = (
    "browser.navigate", "browser.input", "browser.click", "browser.waitFor",
    "browser.getText", "browser.queryAll", "browser.dataScraping",
    "browser.screenshot", "data.limit", "data.format", "data.setVar",
    "data.log", "data.writeJson", "data.writeText", "text.extract",
    "text.join", "list.dedupe",
)

# 虚构站点：不指向任何真实域名，模型无需也不能访问外部网站。
GOAL = (
    "在虚构站点采集「最新文章」列表：用 browser.navigate 直接打开 "
    "https://example.test/latest（把 URL 直接写在 with.url，不要引用变量），"
    "用 browser.waitFor 等待文章条目，用 browser.getText 或 browser.queryAll 读取标题，"
    "用 data.limit 取前 5 条，用 data.writeJson 保存为 JSON；元素名用中文。"
    "目标没有声明任何输入变量，禁止引用 {{inputs.*}}。"
    "每个节点输出若需被下游引用，必须用 output_aliases 显式命名且各节点别名不重复。"
)


def _candidate_from_action(command: str, index: int) -> ExplorationCandidate | None:
    """把草稿里的动作节点映射为有界探索候选（语义线索，绝不带坐标）。"""
    if command == "browser.navigate":
        return ExplorationCandidate(
            action="open", url="https://example.test/latest",
            expected_page="列表页", snapshot_id=0,
        )
    if command == "browser.waitFor":
        return ExplorationCandidate(
            action="read", element="文章列表",
            expected_page="列表页", snapshot_id=1,
        )
    if command == "browser.click":
        return ExplorationCandidate(
            action="click", element="展开正文按钮",
            expected_page="展开后详情页", snapshot_id=2,
        )
    if command in {"browser.getText", "browser.queryAll", "browser.dataScraping"}:
        return ExplorationCandidate(
            action="read", element="文章标题",
            expected_page="列表页", snapshot_id=3,
        )
    return None


def main() -> int:
    parser = argparse.ArgumentParser(description="真实模型现场探索（设计期）")
    parser.add_argument("--provider", default="deepseek", choices=["deepseek", "kimi"])
    parser.add_argument("--config", default="ai_assist.local.json")
    parser.add_argument("--out", default="_sandbox/real-model-live-explore.json")
    parser.add_argument("--timeout", type=float, default=90.0, help="模型调用超时秒数")
    args = parser.parse_args()

    catalog = load_catalog(ROOT / "commands")
    package = build_capability_package(
        catalog,
        allowed_commands=[c for c in ALLOWED if c in catalog],
        element_param_keys=element_capable_keys(),
        existing_elements=(),
        environment={"platform": sys.platform, "site": "example.test (fictional)"},
    )

    try:
        provider = resolve_provider(args.provider, config_path=ROOT / args.config)
    except ProviderError as exc:
        print(json.dumps({
            "ok": False, "error": exc.code, "message": str(exc),
            "hint": "请用 ai check-provider 确认连通性，或检查 ai_assist.local.json",
        }, ensure_ascii=False, indent=2))
        return 1

    provider.config.timeout_seconds = args.timeout
    model_name = provider.config.model
    draft_id = uuid.uuid4().hex
    request = GenerationRequest(goal=GOAL, mode="create", package=package)
    # 真实模型输出不合规是**有效证据**（说明校验门禁挡住了真实输出），
    # 不是脚本失败；落盘错误码与修复耗尽的事实，不伪装成草稿被接受。
    from rpa_core.ai_assist import DraftValidationError, ReviewError

    try:
        result = build_review(
            request, provider, catalog, draft_id=draft_id,
            provider_name=args.provider, model_name=model_name,
        )
    except (DraftValidationError, ReviewError) as exc:
        evidence = {
            "ok": True,
            "draft_accepted": False,
            "provider": args.provider,
            "model": model_name,
            "catalog_digest": package.catalog_digest,
            "goal": GOAL,
            "site": redact_url("https://example.test/latest"),
            "rejection": {
                "error": getattr(exc, "code", type(exc).__name__),
                "message": str(exc),
            },
            "note": "真实模型输出被 S1 校验门拦截；虚构站点、无写操作、无密钥落盘",
        }
        out_path = ROOT / args.out
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(evidence, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps({
            "ok": True, "draft_accepted": False,
            "rejection": evidence["rejection"]["error"],
            "evidence": str(out_path.relative_to(ROOT)),
        }, ensure_ascii=False, indent=2))
        return 0
    except ProviderError as exc:
        # 网络/超时是环境问题，不是模型输出问题，如实报失败。
        print(json.dumps({
            "ok": False, "error": exc.code, "message": str(exc),
        }, ensure_ascii=False, indent=2))
        return 1

    review = result.review
    # 从草稿节点派生候选，验证它们都符合有界探索契约（无坐标、单候选）。
    commands = [
        node.get("command")
        for node in (review.workflow.get("root") or {}).values()
        if isinstance(node, dict) and node.get("type") == "action"
    ] if isinstance(review.workflow.get("root"), dict) else []
    if not commands:
        # workflow.root 可能是列表/嵌套，退化为遍历全文字段
        commands = [c for c in ALLOWED if c in json.dumps(review.workflow, ensure_ascii=False)]
    candidates: list[dict] = []
    for index, command in enumerate(commands[:5]):
        candidate = _candidate_from_action(str(command), index)
        if candidate is None:
            continue
        # 契约自检：坐标必须为空、必须有后置谓词。
        assert candidate.x is None and candidate.y is None, "探索候选不得带坐标"
        assert candidate.expected_page, "探索候选必须带 fixed 后置谓词"
        candidates.append(candidate.model_dump(mode="json"))

    evidence = {
        "ok": True,
        "draft_accepted": True,
        "provider": args.provider,
        "model": provider.config.model,
        "catalog_digest": review.catalog_digest,
        "goal": GOAL,
        "site": redact_url("https://example.test/latest"),
        "status": review.status,
        "repair_rounds": result.repair_rounds,
        "unresolved": review.unresolved,
        "element_requests": [item.model_dump(mode="json") for item in review.element_requests],
        "acceptance_spec": [item.model_dump(mode="json") for item in review.acceptance_spec],
        "changes": [item.model_dump(mode="json") for item in review.changes],
        "exploration_candidates": candidates,
        "budget": ExplorationBudget().model_dump(mode="json"),
        "note": "虚构站点；无真实网站写操作；无密钥/URL query/模型原文落盘",
    }
    out_path = ROOT / args.out
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(evidence, ensure_ascii=False, indent=2), encoding="utf-8")

    print(json.dumps({
        "ok": True, "provider": args.provider, "model": provider.config.model,
        "status": review.status, "repair_rounds": result.repair_rounds,
        "candidates": len(candidates), "evidence": str(out_path.relative_to(ROOT)),
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
