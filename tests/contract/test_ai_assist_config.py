"""本地配置读取：优先级、格式校验、密钥遮盖与连通性探测。"""

import json
import urllib.error
from pathlib import Path

import pytest

from rpa_core.ai_assist import (
    ProviderError,
    load_settings,
    probe,
    resolve_provider,
)


def write_cfg(tmp_path: Path, data: dict) -> Path:
    path = tmp_path / "ai_assist.local.json"
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return path


def fake_transport(content: str = "pong"):
    def transport(_url, _payload, _headers, _timeout):
        return json.dumps({"choices": [{"message": {"content": content}}]})
    return transport


# --- 加载与格式 ---

def test_missing_file_returns_empty_settings(tmp_path: Path) -> None:
    settings = load_settings(tmp_path / "nope.json")
    assert settings.kimi.api_key.get_secret_value() == ""
    assert settings.deepseek.model == ""


def test_underscore_comment_fields_are_ignored(tmp_path: Path) -> None:
    path = write_cfg(tmp_path, {
        "_说明": "给人看的注释",
        "kimi": {"api_key": "k", "model": "m"},
    })
    settings = load_settings(path)
    assert settings.kimi.api_key.get_secret_value() == "k"


def test_unknown_field_is_rejected_without_leaking_value(tmp_path: Path) -> None:
    path = write_cfg(tmp_path, {"deepseek": {"api_key": "SECRET_VALUE_XYZ", "typo": "bad"}})
    with pytest.raises(ProviderError) as caught:
        load_settings(path)
    assert caught.value.code == "config_invalid"
    assert "SECRET_VALUE_XYZ" not in str(caught.value)


def test_malformed_json_is_rejected(tmp_path: Path) -> None:
    path = tmp_path / "bad.json"
    path.write_text("{not json", encoding="utf-8")
    with pytest.raises(ProviderError) as caught:
        load_settings(path)
    assert caught.value.code == "config_invalid"


def test_top_level_must_be_object(tmp_path: Path) -> None:
    path = tmp_path / "bad.json"
    path.write_text("[]", encoding="utf-8")
    with pytest.raises(ProviderError) as caught:
        load_settings(path)
    assert caught.value.code == "config_invalid"


# --- 优先级：环境变量 > 文件 > 预设默认 ---

def test_file_credentials_are_used_when_env_absent(tmp_path: Path) -> None:
    path = write_cfg(tmp_path, {"kimi": {"api_key": "file-key", "model": "file-model"}})
    provider = resolve_provider("kimi", config_path=path, environ={})
    assert provider.config.api_key.get_secret_value() == "file-key"
    assert provider.config.model == "file-model"
    assert provider.config.base_url == "https://api.moonshot.cn/v1"


def test_env_overrides_file_and_base_url_default_applies(tmp_path: Path) -> None:
    path = write_cfg(tmp_path, {
        "deepseek": {
            "api_key": "file-key", "model": "file-model", "base_url": "https://file.test",
        }
    })
    provider = resolve_provider("deepseek", config_path=path, environ={
        "DEEPSEEK_API_KEY": "env-key",
        "DEEPSEEK_MODEL": "env-model",
    })
    assert provider.config.api_key.get_secret_value() == "env-key"
    assert provider.config.model == "env-model"
    assert provider.config.base_url == "https://file.test"


def test_env_base_url_overrides_file(tmp_path: Path) -> None:
    path = write_cfg(tmp_path, {"kimi": {
        "api_key": "k", "model": "m", "base_url": "https://file.test",
    }})
    provider = resolve_provider("kimi", config_path=path, environ={
        "MOONSHOT_API_KEY": "k", "KIMI_MODEL": "m", "KIMI_BASE_URL": "https://env.test",
    })
    assert provider.config.base_url == "https://env.test"


def test_mixed_sources_fill_each_field(tmp_path: Path) -> None:
    """密钥走环境变量、模型走文件，各字段独立按优先级补齐。"""
    path = write_cfg(tmp_path, {"kimi": {"model": "file-model"}})
    provider = resolve_provider("kimi", config_path=path, environ={"MOONSHOT_API_KEY": "env-key"})
    assert provider.config.api_key.get_secret_value() == "env-key"
    assert provider.config.model == "file-model"


def test_missing_credentials_lists_both_sources_without_values(tmp_path: Path) -> None:
    path = write_cfg(tmp_path, {})
    with pytest.raises(ProviderError) as caught:
        resolve_provider("kimi", config_path=path, environ={})
    msg = str(caught.value)
    assert "MOONSHOT_API_KEY" in msg
    assert "kimi.api_key" in msg
    assert "ai_assist.local.json" in msg
    assert caught.value.code == "missing_credentials"


def test_unknown_provider_uses_existing_error_code(tmp_path: Path) -> None:
    with pytest.raises(ProviderError) as caught:
        resolve_provider("not-a-provider", config_path=tmp_path / "x.json", environ={})
    assert caught.value.code == "unknown_provider"


def test_mainstream_presets_resolve_from_same_openai_compatible_path(tmp_path: Path) -> None:
    path = write_cfg(tmp_path, {
        "qwen": {"api_key": "qwen-key", "model": "qwen-model"},
        "ollama": {"model": "qwen3:8b"},
    })
    qwen = resolve_provider("qwen", config_path=path, environ={})
    assert qwen.config.base_url.endswith("/compatible-mode/v1")
    assert qwen.config.api_key.get_secret_value() == "qwen-key"
    ollama = resolve_provider("ollama", config_path=path, environ={})
    assert ollama.config.base_url == "http://localhost:11434/v1"
    assert ollama.config.api_key.get_secret_value() == "ollama"


def test_claude_compat_uses_json_schema_and_omits_temperature(tmp_path: Path) -> None:
    from rpa_core.ai_assist import CapabilityPackage, GenerationRequest

    path = write_cfg(tmp_path, {"anthropic": {"api_key": "a-key", "model": "claude-model"}})
    provider = resolve_provider("anthropic", config_path=path, environ={})
    package = CapabilityPackage(
        catalog_digest="d",
        commands={"data.log": {"semantic_id": "data.log", "params": {}}},
        allowed_commands=["data.log"],
    )
    payload = provider._payload(GenerationRequest(goal="g", package=package))
    assert "temperature" not in payload
    assert payload["response_format"]["type"] == "json_schema"
    assert payload["response_format"]["json_schema"]["strict"] is True


def test_custom_provider_resolves_its_own_alias_entry(tmp_path: Path) -> None:
    provider_id = "custom:" + "1" * 32
    path = write_cfg(tmp_path, {
        "custom_providers": [{
            "id": provider_id,
            "alias": "内部推理 A",
            "api_key": "custom-secret",
            "model": "model-a",
            "base_url": "https://custom-a.test/v1",
        }],
    })
    provider = resolve_provider(provider_id, config_path=path, environ={})
    assert provider.config.model == "model-a"
    assert provider.config.base_url == "https://custom-a.test/v1"
    assert provider.config.api_key.get_secret_value() == "custom-secret"
    with pytest.raises(ProviderError) as caught:
        resolve_provider("custom:" + "2" * 32, config_path=path, environ={})
    assert caught.value.code == "unknown_provider"


# --- 连通性探测 ---

def test_probe_success_does_not_echo_key(tmp_path: Path) -> None:
    path = write_cfg(tmp_path, {"kimi": {"api_key": "TOP_SECRET_KEY", "model": "m1"}})
    provider = resolve_provider(
        "kimi", config_path=path, environ={}, transport=fake_transport(),
    )
    result = probe(provider)
    assert result["ok"] is True
    assert result["model"] == "m1"
    assert "TOP_SECRET_KEY" not in json.dumps(result, ensure_ascii=False)


@pytest.mark.parametrize("exc,code", [
    (urllib.error.HTTPError("http://x", 401, "unauthorized", {}, None), "http_error"),
    (TimeoutError(), "timeout"),
    (urllib.error.URLError("dns fail"), "network_error"),
])
def test_probe_classifies_transport_errors(tmp_path: Path, exc, code) -> None:
    path = write_cfg(tmp_path, {"kimi": {"api_key": "k", "model": "m"}})

    def failing(_url, _payload, _headers, _timeout):
        raise exc

    provider = resolve_provider(
        "kimi", config_path=path, environ={}, transport=failing,
    )
    with pytest.raises(ProviderError) as caught:
        probe(provider)
    assert caught.value.code == code
