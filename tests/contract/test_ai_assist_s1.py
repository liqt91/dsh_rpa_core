"""M139 S1：假 Provider 给原文，真实 Draft/AST/compiler 校验负责判结果。"""

import json
from copy import deepcopy
from pathlib import Path

import pytest

from rpa_core.ai_assist import (
    DraftValidationError,
    FakeModelError,
    FakeModelProvider,
    FakeReply,
    GenerationRequest,
    build_capability_package,
    generate_draft,
    validate_draft,
)
from rpa_core.catalog import load_catalog

REPO = Path(__file__).resolve().parents[2]
CATALOG = load_catalog(REPO / "commands")
GOAL = "抓取最新帖子的作者、时间和完整正文"
ALLOWED = {
    "browser.navigate",
    "browser.input",
    "browser.dataScraping",
    "data.writeJson",
}
PACKAGE = build_capability_package(
    CATALOG,
    allowed_commands=ALLOWED,
    element_param_keys=("selector", "locator"),
)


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
            {"predicate": "expand_clicks_completed", "target": "展开正文按钮组"},
            {"predicate": "rows_match_output_schema", "target": "帖子列表"},
        ],
        "element_requests": [
            {"name": "雪球搜索框", "purpose": "输入关键词"},
            {"name": "展开正文按钮组", "element_kind": "group", "purpose": "展开全部正文",
             "capture_after": "latest_selected"},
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
                        "type": "action", "id": "open", "command": "browser.navigate",
                        "with": {
                            "browserType": "msedge", "url": "https://demo.test/",
                            "action": "goto", "timeoutMs": 30000, "onTimeout": "error",
                        },
                        "output_aliases": {"sessionId": "webpage"},
                    },
                    {
                        "type": "action", "id": "search", "command": "browser.input",
                        "with": {
                            "sessionId": "{{webpage}}", "text": "{{inputs.keyword}}",
                            "mode": "fill", "pressEnter": True,
                        },
                        "elementRefs": {"selector": "雪球搜索框"},
                    },
                    {
                        "type": "action", "id": "scrape", "command": "browser.dataScraping",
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
                        "type": "action", "id": "save", "command": "data.writeJson",
                        "with": {
                            "workspace": "{{inputs.workspace}}",
                            "path": "posts.json", "data": "{{postRows}}",
                        },
                    },
                ],
            },
        },
        "unresolved": ["needs_start_page", "capture:雪球搜索框", "capture:帖子列表"],
    }


def make_request(document: dict | None = None, *, repair_round: int = 0) -> GenerationRequest:
    return GenerationRequest(
        goal=GOAL if document is None else document["goal_spec"]["goal"],
        repair_round=repair_round,
        package=PACKAGE,
    )


def test_valid_draft_passes_real_model_and_compiler() -> None:
    result = validate_draft(json.dumps(valid_document()), PACKAGE, CATALOG)
    assert result.status == "needs_capture"
    assert result.draft.goal_spec.expand_before_extract is True
    assert [item.name for item in result.draft.element_requests] == [
        "雪球搜索框", "展开正文按钮组", "帖子列表",
    ]
    assert result.draft.catalog_digest == CATALOG.digest


def test_unresolved_empty_is_ready_and_clarify_has_distinct_state() -> None:
    ready = valid_document()
    ready["unresolved"] = []
    assert validate_draft(json.dumps(ready), PACKAGE, CATALOG).status == "ready"
    clarify = valid_document()
    clarify["unresolved"] = ["clarify:最近一天的业务口径"]
    assert validate_draft(json.dumps(clarify), PACKAGE, CATALOG).status == "needs_clarification"


@pytest.mark.parametrize(
    ("mutate", "expected"),
    [
        (lambda d: d["workflow"]["root"]["children"][0].update(command="browser.fly"),
         "unknown_command"),
        (lambda d: d["workflow"]["root"]["children"][0].update(command="data.log"),
         "command_not_granted"),
        (lambda d: d["workflow"]["root"]["children"][1]["with"].update(extra=True),
         "unknown_parameter"),
        (lambda d: d["workflow"]["root"]["children"][1]["with"].pop("text"),
         "missing_required_parameter"),
        (lambda d: d["workflow"]["root"]["children"][1].update(
            elementRefs={"selector": "不存在元素"}), "unknown_element"),
        (lambda d: d["workflow"]["root"]["children"][1].update(
            elementRefs={}, **{"with": {
                "sessionId": "{{webpage}}", "selector": "input[name=q]", "text": "AI",
            }}), "raw_selector_forbidden"),
        (lambda d: d.update(catalog_digest="wrong"), "catalog_digest_mismatch"),
        (lambda d: d.update(extra=True), "invalid_draft"),
        (lambda d: d["element_requests"][0].update(name="searchBox"), "invalid_draft"),
        (lambda d: d["workflow"]["root"]["children"][1]["with"].update(
            text="{{inputs.missing}}"), "compile_error"),
    ],
)
def test_invalid_drafts_fail_with_specific_code(mutate, expected: str) -> None:
    document = deepcopy(valid_document())
    mutate(document)
    with pytest.raises(DraftValidationError) as caught:
        validate_draft(json.dumps(document), PACKAGE, CATALOG)
    assert caught.value.code == expected


def test_reversed_output_alias_reports_the_exact_correction() -> None:
    document = deepcopy(valid_document())
    document["workflow"]["root"]["children"][0]["output_aliases"] = {
        "webpage": "sessionId",
    }
    with pytest.raises(DraftValidationError) as caught:
        validate_draft(json.dumps(document), PACKAGE, CATALOG)
    assert caught.value.code == "invalid_output_alias"
    message = str(caught.value)
    assert "写反了" in message
    assert '"sessionId": "webpage"' in message


def test_invalid_json_is_distinct_from_schema_failure() -> None:
    with pytest.raises(DraftValidationError) as caught:
        validate_draft("{not json", PACKAGE, CATALOG)
    assert caught.value.code == "invalid_json"


def test_fake_provider_repair_is_bounded_and_records_requests() -> None:
    bad = deepcopy(valid_document())
    bad["workflow"]["root"]["children"][0]["command"] = "browser.fly"
    provider = FakeModelProvider({
        ("create", GOAL): [FakeReply(raw=bad), FakeReply(raw=valid_document())],
    })
    with pytest.raises(DraftValidationError) as caught:
        generate_draft(make_request(), provider, CATALOG)
    assert caught.value.code == "unknown_command"
    repaired = generate_draft(make_request(repair_round=1), provider, CATALOG)
    assert repaired.status == "needs_capture"
    with pytest.raises(FakeModelError) as caught_fake:
        generate_draft(make_request(repair_round=2), provider, CATALOG)
    assert caught_fake.value.code == "UNEXPECTED_CALL"
    assert len(provider.calls) == 3
    assert provider.calls[0].package.catalog_digest == CATALOG.digest
    assert provider.calls[0].package.allowed_commands == sorted(ALLOWED)


def test_unknown_goal_and_provider_error_are_not_silently_converted() -> None:
    with pytest.raises(FakeModelError) as caught:
        FakeModelProvider({}).generate(make_request())
    assert caught.value.code == "UNKNOWN_SCENARIO"
    provider = FakeModelProvider({("create", GOAL): [FakeReply(error=TimeoutError("boom"))]})
    with pytest.raises(TimeoutError, match="boom"):
        generate_draft(make_request(), provider, CATALOG)


def test_repair_limit_stops_before_calling_provider() -> None:
    package = PACKAGE.model_copy(update={"policy": {"max_repair_rounds": 0}})
    request = GenerationRequest(goal=GOAL, repair_round=1, package=package)
    provider = FakeModelProvider({("create", GOAL): [FakeReply(raw=valid_document())]})
    with pytest.raises(DraftValidationError) as caught:
        generate_draft(request, provider, CATALOG)
    assert caught.value.code == "repair_limit_exceeded"
    assert provider.calls == []
