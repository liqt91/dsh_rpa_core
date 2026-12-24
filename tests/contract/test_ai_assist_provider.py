"""S3 真实 Provider 适配器：传输为假，请求、密钥与异常处理为真。"""

import io
import json
import urllib.error

import pytest

from rpa_core.ai_assist import (
    CapabilityPackage,
    GenerationRequest,
    OpenAICompatibleProvider,
    ProviderConfig,
    ProviderError,
    build_prompt_messages,
    provider_from_env,
)


def make_package() -> CapabilityPackage:
    return CapabilityPackage(
        catalog_digest="digest-1",
        commands={
            "browser.navigate": {"semantic_id": "browser.navigate", "params": {}},
            "data.log": {"semantic_id": "data.log", "params": {}},
        },
        allowed_commands=["browser.navigate"],
        environment={
            "platform": "windows",
            "browserType": "msedge",
            "extensionOnline": True,
            "apiToken": "must-not-be-sent",
        },
    )


def make_request() -> GenerationRequest:
    return GenerationRequest(
        goal="生成一个只读流程",
        repair_round=1,
        validation_errors=["unknown_command"],
        package=make_package(),
    )


def make_config() -> ProviderConfig:
    return ProviderConfig(
        base_url="https://model.test/v1/",
        api_key="secret-key",
        model="demo-model",
        timeout_seconds=12,
    )


def test_prompt_contains_allowed_capabilities_schema_and_safe_environment() -> None:
    messages = build_prompt_messages(make_request())
    facts = json.loads(messages[1]["content"])
    assert list(facts["commands"]) == ["browser.navigate"]
    assert facts["catalog_digest"] == "digest-1"
    assert facts["validation_errors"] == ["unknown_command"]
    assert facts["draft_schema"]["type"] == "object"
    assert facts["environment"] == {
        "platform": "windows", "browserType": "msedge", "extensionOnline": True,
    }
    assert "must-not-be-sent" not in messages[1]["content"]
    assert '"sessionId":"web"' in facts["output_alias_rules"]
    assert "严禁反转" in facts["output_alias_rules"]


def test_prompt_teaches_scroll_commands_when_they_are_granted() -> None:
    package = make_package()
    package = package.model_copy(update={
        "commands": {
            **package.commands,
            "browser.scroll": {"semantic_id": "browser.scroll", "params": {}},
            "browser.getScrollPosition": {
                "semantic_id": "browser.getScrollPosition", "params": {},
            },
        },
        "allowed_commands": ["browser.scroll", "browser.getScrollPosition"],
    })
    request = make_request().model_copy(update={"package": package})
    system = build_prompt_messages(request)[0]["content"]
    assert "首屏不足目标条数" in system
    assert "browser.scroll" in system
    assert "不得再声称没有滚动命令" in system
    assert "browser.getScrollPosition" in system


def test_stream_emits_real_deltas_and_returns_full_text() -> None:
    deltas: list[str] = []
    seen: dict = {}

    def stream_transport(url, payload, headers, timeout):
        seen.update(payload)
        return iter([
            'data: {"choices":[{"delta":{"role":"assistant"}}]}\n',
            'data: {"choices":[{"delta":{"content":"{\\"goal\\":"}}]}\n',
            '\n',
            'data: {"choices":[{"delta":{"content":"\\"x\\"}"}}]}\n',
            'data: [DONE]\n',
        ])

    provider = OpenAICompatibleProvider(
        make_config(), transport=lambda *args: "{}", stream_transport=stream_transport,
    )
    text = provider.stream(make_request(), deltas.append)
    assert text == '{"goal":"x"}'
    assert deltas == ['{"goal":', '"x"}']
    assert seen["stream"] is True
    assert seen["response_format"] == {"type": "json_object"}


def test_stream_without_text_is_invalid_response() -> None:
    provider = OpenAICompatibleProvider(
        make_config(),
        transport=lambda *args: "{}",
        stream_transport=lambda *args: iter(["data: [DONE]\n"]),
    )
    with pytest.raises(ProviderError) as caught:
        provider.stream(make_request(), lambda delta: None)
    assert caught.value.code == "invalid_response"


def test_prompt_includes_page_probe_facts_and_redacts_url() -> None:
    package = make_package().model_copy(update={
        "environment": {
            "platform": "windows",
            "page_probe": {
                "ok": True,
                "url": "https://demo.test/list?token=abc",
                "title": "列表页",
                "interactive": [{"tag": "button", "role": "", "text": "查询"}],
            },
        },
    })
    request = make_request().model_copy(update={"package": package})
    facts = json.loads(build_prompt_messages(request)[1]["content"])
    assert facts["page_probe"]["title"] == "列表页"
    assert facts["page_probe"]["url"] == "https://demo.test/list"
    assert "token=abc" not in json.dumps(facts, ensure_ascii=False)
    assert "真实页面只读探索" in build_prompt_messages(request)[0]["content"]


def test_prompt_contains_conversation_notes_and_answered_items_rule() -> None:
    """对话式编排：notes 必须进 prompt，且约束「已答信息不再进 unresolved」。"""
    request = make_request().model_copy(update={
        "notes": ["起始页是 https://demo.test/list", "保存到 _sandbox/out.json"],
    })
    messages = build_prompt_messages(request)
    facts = json.loads(messages[1]["content"])
    assert facts["conversation_notes"] == [
        "起始页是 https://demo.test/list", "保存到 _sandbox/out.json",
    ]
    system = messages[0]["content"]
    assert "conversation_notes" in system
    assert "不得再写入 unresolved" in system
    # 对话体验：未决项要收敛成少量可逐条回答的问题，而不是一堵背景描述。
    assert "最多保留 6 条" in system
    assert "可以直接回答" in system
    # 能选项化的问题必须输出结构化 questions，供前端渲染选择题卡片。
    assert "questions" in system and "选项 2~5 个" in system


def test_prompt_contains_ast_shape_and_reference_rules() -> None:
    """真实模型现场探索暴露：只给 draft_schema 会让模型自造非法 workflow 形状。

    prompt 必须显式给 AST 骨架与引用文法，否则真实输出被 compile_error 拦截。
    """
    messages = build_prompt_messages(make_request())
    facts = json.loads(messages[1]["content"])
    shape = facts["workflow_shape"]
    assert shape["root"]["type"] == "sequence"
    assert shape["root"]["id"] == "root"
    action = shape["root"]["children"][0]
    assert action["type"] == "action" and "command" in action
    assert "{{inputs.query}}" in facts["reference_rules"]
    assert "steps" not in shape  # 禁止模型自造 steps/variables 等字段
    assert "workflow 字段必须严格遵循 workflow_shape" in messages[0]["content"]


def test_provider_posts_openai_shape_and_returns_raw_draft() -> None:
    calls = []

    def transport(url, payload, headers, timeout):
        calls.append({"url": url, "payload": payload, "headers": headers, "timeout": timeout})
        return json.dumps({"choices": [{"message": {"content": '{"kind":"workflow_draft"}'}}]})

    provider = OpenAICompatibleProvider(make_config(), transport=transport)
    raw = provider.generate(make_request())
    assert raw == '{"kind":"workflow_draft"}'
    assert calls[0]["url"] == "https://model.test/v1/chat/completions"
    assert calls[0]["payload"]["model"] == "demo-model"
    assert calls[0]["payload"]["temperature"] == 0
    assert calls[0]["payload"]["response_format"] == {"type": "json_object"}
    assert calls[0]["headers"]["Authorization"] == "Bearer secret-key"
    assert calls[0]["timeout"] == 12


def test_secret_is_masked_in_config_and_never_written_to_prompt() -> None:
    config = make_config()
    assert "secret-key" not in str(config.model_dump())
    messages = build_prompt_messages(make_request())
    assert "secret-key" not in json.dumps(messages, ensure_ascii=False)


@pytest.mark.parametrize(
    ("error", "code"),
    [
        (TimeoutError("secret-key"), "timeout"),
        (urllib.error.URLError("secret-key"), "network_error"),
    ],
)
def test_network_failures_do_not_retry_or_leak_secret(error: Exception, code: str) -> None:
    calls = []

    def transport(*_args):
        calls.append(True)
        raise error

    provider = OpenAICompatibleProvider(make_config(), transport=transport)
    with pytest.raises(ProviderError) as caught:
        provider.generate(make_request())
    assert caught.value.code == code
    assert "secret-key" not in str(caught.value)
    assert len(calls) == 1


def test_http_error_keeps_status_but_not_response_body() -> None:
    error = urllib.error.HTTPError(
        "https://model.test", 429, "rate limited", {}, io.BytesIO(b"secret-key")
    )
    provider = OpenAICompatibleProvider(
        make_config(), transport=lambda *_args: (_ for _ in ()).throw(error)
    )
    with pytest.raises(ProviderError) as caught:
        provider.generate(make_request())
    assert caught.value.code == "http_error"
    assert caught.value.status == 429
    assert "secret-key" not in str(caught.value)


def test_invalid_service_response_has_explicit_error() -> None:
    provider = OpenAICompatibleProvider(make_config(), transport=lambda *_args: "{}")
    with pytest.raises(ProviderError) as caught:
        provider.generate(make_request())
    assert caught.value.code == "invalid_response"


def test_base_url_cannot_embed_credentials() -> None:
    with pytest.raises(ValueError, match="不能携带"):
        ProviderConfig(base_url="https://user:pass@model.test", api_key="x", model="m")


@pytest.mark.parametrize(
    ("name", "api_env", "model_env", "expected_url"),
    [
        ("kimi", "MOONSHOT_API_KEY", "KIMI_MODEL", "https://api.moonshot.cn/v1/chat/completions"),
        ("deepseek", "DEEPSEEK_API_KEY", "DEEPSEEK_MODEL", "https://api.deepseek.com/chat/completions"),
    ],
)
def test_development_provider_presets(name, api_env, model_env, expected_url) -> None:
    calls = []

    def transport(url, _payload, headers, _timeout):
        calls.append({"url": url, "headers": headers})
        return json.dumps({"choices": [{"message": {"content": "{}"}}]})

    provider = provider_from_env(
        name,
        environ={api_env: "preset-secret", model_env: "available-model"},
        transport=transport,
    )
    assert provider.generate(make_request()) == "{}"
    assert calls[0]["url"] == expected_url
    assert calls[0]["headers"]["Authorization"] == "Bearer preset-secret"


def test_provider_preset_supports_base_url_override() -> None:
    provider = provider_from_env(
        "kimi",
        environ={
            "MOONSHOT_API_KEY": "x",
            "KIMI_MODEL": "m",
            "KIMI_BASE_URL": "https://api.moonshot.ai/v1",
        },
    )
    assert provider.config.base_url == "https://api.moonshot.ai/v1"


def test_provider_preset_missing_config_names_variables_without_secrets() -> None:
    with pytest.raises(ProviderError) as caught:
        provider_from_env("deepseek", environ={})
    assert caught.value.code == "missing_credentials"
    assert "DEEPSEEK_API_KEY" in str(caught.value)
    assert "DEEPSEEK_MODEL" in str(caught.value)
    assert "secret" not in str(caught.value)

