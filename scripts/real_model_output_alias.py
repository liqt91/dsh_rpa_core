"""真实模型验证 output_aliases 方向；不访问网页、不运行生成流程、不保存模型原文。"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from rpa_core.ai_assist import (  # noqa: E402
    DraftValidationError,
    GenerationRequest,
    build_capability_package,
    resolve_provider,
    validate_draft,
)
from rpa_core.catalog import load_catalog  # noqa: E402
from rpa_core.runtime.element_refs import element_capable_keys  # noqa: E402

GOAL = (
    "只生成两个 action：先用 browser.navigate 打开 https://example.test，"
    "output_aliases 必须把命令输出 sessionId 映射为变量 web；再用 data.log 输出固定文本 OK。"
    "不要元素、未决项、输入变量或其他命令。"
)


def main() -> int:
    parser = argparse.ArgumentParser(description="真实模型 output_aliases 方向验收")
    parser.add_argument("--provider", default="deepseek", choices=["deepseek", "kimi"])
    parser.add_argument("--config", default="ai_assist.local.json")
    parser.add_argument("--out", default="_sandbox/real-model-output-alias.json")
    parser.add_argument("--timeout", type=float, default=90.0)
    args = parser.parse_args()
    catalog = load_catalog(ROOT / "commands")
    package = build_capability_package(
        catalog,
        allowed_commands={"browser.navigate", "data.log"},
        element_param_keys=element_capable_keys(),
    )
    evidence = {
        "provider": args.provider,
        "catalog_digest": catalog.digest,
        "page_calls": 0,
        "runtime_executed": False,
        "generation_calls": 0,
        "validation_errors": [],
    }
    try:
        provider = resolve_provider(args.provider, config_path=ROOT / args.config)
        provider.config.timeout_seconds = args.timeout
        evidence["model"] = provider.config.model
        errors: list[str] = []
        for repair_round in range(3):
            evidence["generation_calls"] += 1
            raw = provider.generate(GenerationRequest(
                goal=GOAL,
                repair_round=repair_round,
                validation_errors=errors,
                package=package,
            ))
            try:
                result = validate_draft(raw, package, catalog)
            except DraftValidationError as exc:
                errors = [f"{exc.code}: {exc}"]
                evidence["validation_errors"] = errors
                continue
            first = result.draft.workflow["root"]["children"][0]
            evidence.update({
                "review_status": result.status,
                "output_aliases": first.get("output_aliases"),
            })
            evidence["ok"] = bool(
                result.status == "ready"
                and first.get("output_aliases", {}).get("sessionId") == "web"
            )
            break
        else:
            evidence["ok"] = False
    except Exception as exc:  # noqa: BLE001 - 真调失败如实记录，不伪造 ready
        evidence.update({
            "ok": False,
            "error": getattr(exc, "code", type(exc).__name__),
        })
    out = ROOT / args.out
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(
        json.dumps(evidence, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    print(json.dumps(evidence, ensure_ascii=False, indent=2))
    return 0 if evidence.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
