"""S3 草稿审阅：目标/验收/元素预览、节点 diff、未决门禁与有界修复。

这里故意不接模型配置或编辑器：审阅层的职责是把已校验草稿整理成「人能不能看懂、
能不能安全保存」的只读面。真 Provider/原子保存各自有独立判据。
"""

from __future__ import annotations

from copy import deepcopy
from pathlib import Path

from rpa_core.ai_assist import (
    FakeModelProvider,
    FakeReply,
    GenerationRequest,
    build_capability_package,
    build_review,
    diff_workflows,
)
from rpa_core.catalog import load_catalog

ROOT = Path(__file__).resolve().parents[2]
CATALOG = load_catalog(ROOT / "commands")
GOAL = "抓取最新帖子的作者、时间和完整正文"
ALLOWED = {
    "browser.navigate",
    "browser.input",
    "browser.dataScraping",
    "data.writeJson",
}


def valid_document() -> dict:
    return {
        "kind": "workflow_draft",
        "catalog_digest": CATALOG.digest,
        "goal_spec": {
            "goal": GOAL,
            "inputs": {"keyword": "AI", "workspace": "run_artifacts"},
            "fields": ["author", "time", "content"],
            "expand_before_extract": True,
            "output_format": "json",
        },
        "acceptance_spec": [
            {"predicate": "latest_selected", "target": "最新讨论选中态"},
            {"predicate": "rows_match_output_schema", "target": "帖子列表"},
        ],
        "element_requests": [
            {"name": "雪球搜索框", "purpose": "输入关键词"},
            {"name": "帖子列表", "purpose": "采集作者、时间和完整正文"},
        ],
        "workflow": {
            "schema_version": "1.0",
            "id": "demo-latest-posts",
            "name": "示例最新帖子",
            "inputs": {"keyword": "AI", "workspace": "run_artifacts"},
            "root": {
                "type": "sequence",
                "id": "root",
                "children": [
                    {
                        "type": "action",
                        "id": "open",
                        "command": "browser.navigate",
                        "with": {
                            "browserType": "msedge",
                            "url": "https://demo.test/",
                            "action": "goto",
                            "timeoutMs": 30000,
                            "onTimeout": "error",
                        },
                        "output_aliases": {"sessionId": "webpage"},
                    },
                    {
                        "type": "action",
                        "id": "search",
                        "command": "browser.input",
                        "with": {
                            "sessionId": "{{webpage}}",
                            "text": "{{inputs.keyword}}",
                            "mode": "fill",
                            "pressEnter": True,
                        },
                        "elementRefs": {"selector": "雪球搜索框"},
                    },
                    {
                        "type": "action",
                        "id": "scrape",
                        "command": "browser.dataScraping",
                        "with": {
                            "sessionId": "{{webpage}}",
                            "rowSelector": "article.post",
                            "colSelectors": ["a.author", "a.time", "div.content"],
                            "maxRows": 20,
                        },
                        "elementRefs": {"selector": "帖子列表"},
                        "output_aliases": {"rows": "postRows"},
                    },
                    {
                        "type": "action",
                        "id": "save",
                        "command": "data.writeJson",
                        "with": {
                            "workspace": "{{inputs.workspace}}",
                            "path": "posts.json",
                            "data": "{{postRows}}",
                        },
                    },
                ],
            },
        },
        "unresolved": [],
    }


def request_with(*, existing: tuple[str, ...]) -> GenerationRequest:
    package = build_capability_package(
        CATALOG,
        allowed_commands=ALLOWED,
        element_param_keys=("selector", "locator"),
        existing_elements=existing,
    )
    return GenerationRequest(goal=GOAL, mode="create", package=package)


def _review(document: dict, *, existing: tuple[str, ...], base=None):
    provider = FakeModelProvider({("create", GOAL): [FakeReply(raw=document)]})
    return build_review(
        request_with(existing=existing),
        provider,
        CATALOG,
        draft_id="review-1",
        provider_name="fake",
        model_name="fake",
        base_workflow=base,
    )


def test_review_exposes_goal_acceptance_elements_and_diff() -> None:
    result = _review(
        valid_document(),
        existing=("雪球搜索框", "帖子列表"),
        base={"root": {"type": "sequence", "id": "root", "children": []}},
    )
    review = result.review
    assert review.status == "ready", review.unresolved
    assert review.goal_spec.goal == GOAL
    assert [rule.predicate for rule in review.acceptance_spec] == [
        "latest_selected",
        "rows_match_output_schema",
    ]
    assert [item.name for item in review.element_requests] == ["雪球搜索框", "帖子列表"]
    assert [change.op for change in review.changes] == ["add"] * 4
    assert review.validation == {"ok": True, "status": "ready", "repair_rounds": 0}
    assert "api_key" not in review.model_dump_json()


def test_missing_element_asset_blocks_save_even_without_unresolved() -> None:
    result = _review(valid_document(), existing=())
    assert result.review.status == "needs_capture"
    assert "capture:雪球搜索框" in result.review.unresolved
    assert "capture:帖子列表" in result.review.unresolved


def test_capture_plan_uses_ast_reference_order_not_request_declaration_order() -> None:
    document = valid_document()
    document["element_requests"][1]["capture_after"] = "latest_selected"
    document["element_requests"].reverse()
    result = _review(document, existing=())
    assert [item.model_dump() for item in result.review.capture_plan] == [
        {
            "name": "雪球搜索框",
            "purpose": "输入关键词",
            "element_kind": "element",
            "capture_after": None,
            "order": 0,
            "captured": False,
        },
        {
            "name": "帖子列表",
            "purpose": "采集作者、时间和完整正文",
            "element_kind": "element",
            "capture_after": "latest_selected",
            "order": 1,
            "captured": False,
        },
    ]


def test_bounded_repair_feeds_errors_back_to_model() -> None:
    bad = deepcopy(valid_document())
    bad["workflow"]["root"]["children"][0]["command"] = "browser.fly"
    provider = FakeModelProvider({
        ("create", GOAL): [FakeReply(raw=bad), FakeReply(raw=valid_document())],
    })
    result = build_review(
        request_with(existing=("雪球搜索框", "帖子列表")),
        provider,
        CATALOG,
        draft_id="review-2",
        provider_name="fake",
        model_name="fake",
    )
    assert result.repair_rounds == 1
    assert result.review.status == "ready"
    assert len(provider.calls) == 2
    assert provider.calls[1].repair_round == 1
    assert "unknown_command" in provider.calls[1].validation_errors[0]


def test_diff_distinguishes_add_update_and_remove() -> None:
    base = valid_document()["workflow"]
    draft = deepcopy(base)
    draft["root"]["children"] = [
        draft["root"]["children"][0],
        {
            "type": "action",
            "id": "search",
            "command": "browser.input",
            "with": {
                "sessionId": "{{webpage}}",
                "text": "changed",
                "mode": "fill",
                "pressEnter": False,
            },
            "elementRefs": {"selector": "雪球搜索框"},
        },
        {
            "type": "action",
            "id": "extra",
            "command": "data.log",
            "with": {"message": "hi"},
        },
    ]
    changes = diff_workflows(base, draft)
    by_id = {change.node_id: change.op for change in changes}
    assert by_id == {"search": "update", "extra": "add", "scrape": "remove", "save": "remove"}


def test_questions_are_structured_choices_and_block_ready() -> None:
    document = deepcopy(valid_document())
    document["questions"] = [{
        "id": "q-output",
        "question": "结果保存到哪里？",
        "options": [
            {"value": "_sandbox/out.json", "label": "保存到 _sandbox/out.json"},
            {"value": "run_artifacts/out.json", "label": "保存到 run_artifacts/out.json"},
        ],
        "allow_custom": True,
        "target": "save",
    }]
    result = _review(document, existing=("雪球搜索框", "帖子列表"))
    # 有未答的选择题就不能是 ready；questions 原样进审阅面供选项卡渲染。
    assert result.review.status == "needs_clarification"
    assert result.review.questions[0].question == "结果保存到哪里？"
    assert [opt.value for opt in result.review.questions[0].options] == [
        "_sandbox/out.json", "run_artifacts/out.json",
    ]
    assert result.review.questions[0].allow_custom is True
