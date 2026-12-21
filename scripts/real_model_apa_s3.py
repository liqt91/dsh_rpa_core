"""真实 DeepSeek/Kimi 跑 APA-S3：受限决策→草稿→真实校验→DraftInterrupt。

只使用 data.log，不访问网页、不执行生成流程；证据不保存密钥或模型原文。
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
    AgentState,
    GenerationRequest,
    RunScope,
    build_capability_package,
    resolve_provider,
)
from rpa_core.ai_assist.langgraph_agent import (  # noqa: E402
    ActionJournal,
    run_exploration,
)
from rpa_core.catalog import load_catalog  # noqa: E402
from rpa_core.runtime.element_refs import element_capable_keys  # noqa: E402


class CountingProvider:
    def __init__(self, provider):
        self.provider = provider
        self.decisions = 0
        self.generations = 0

    def decide(self, state: AgentState):
        self.decisions += 1
        return self.provider.decide(state)

    def generate(self, request: GenerationRequest) -> str:
        self.generations += 1
        return self.provider.generate(request)


def no_page(url: str, timeout_seconds: int) -> dict:
    raise AssertionError("本探针不应访问页面")


def main() -> int:
    parser = argparse.ArgumentParser(description="真实模型 APA-S3 验收")
    parser.add_argument("--provider", default="deepseek", choices=["deepseek", "kimi"])
    parser.add_argument("--config", default="ai_assist.local.json")
    parser.add_argument("--out", default="_sandbox/real-model-apa-s3.json")
    parser.add_argument("--timeout", type=float, default=90.0)
    args = parser.parse_args()
    catalog = load_catalog(ROOT / "commands")
    package = build_capability_package(
        catalog,
        allowed_commands={"data.log"},
        element_param_keys=element_capable_keys(),
    )
    evidence = {
        "provider": args.provider,
        "catalog_digest": catalog.digest,
        "page_calls": 0,
        "runtime_executed": False,
    }
    try:
        real = resolve_provider(args.provider, config_path=ROOT / args.config)
        real.config.timeout_seconds = args.timeout
        provider = CountingProvider(real)
        thread_id = "apa-s3-" + uuid.uuid4().hex
        db_path = ROOT / f"_sandbox/{thread_id}.sqlite"
        result = run_exploration(
            db_path,
            thread_id,
            provider=provider,
            probe_fn=no_page,
            snapshot_fn=no_page,
            goal="只使用 data.log 输出文本 APA-S3-REAL；不要页面、输入变量或其他命令。",
            scope=RunScope(
                session_id="real-apa-s3",
                tab_id=1,
                allowed_origins=["https://example.test"],
            ),
            catalog=catalog,
            package=package,
            provider_name=args.provider,
            model_name=real.config.model,
        )
        review = result.get("review") or {}
        journal = ActionJournal(db_path.with_suffix(".actions.sqlite"))
        evidence.update({
            "model": real.config.model,
            "status": result.get("status"),
            "interrupt_kind": (result.get("interrupt") or {}).get("kind"),
            "review_status": review.get("status"),
            "system_ready": (result.get("agent") or {}).get("ready"),
            "validation": review.get("validation"),
            "decision_calls": provider.decisions,
            "generation_calls": provider.generations,
            "actions": [
                {"kind": record.kind, "status": record.status}
                for record in journal.records()
            ],
            "stop": result.get("stop"),
        })
        evidence["ok"] = bool(
            result.get("status") == "interrupted"
            and evidence["interrupt_kind"] == "draft_review"
            and review.get("status") == "ready"
            and evidence["system_ready"] is True
        )
    except Exception as exc:  # noqa: BLE001 - 真调失败如实落错误码，不伪造 ready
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
