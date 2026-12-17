"""开发期本地配置：密钥只放本地文件/环境变量，绝不进仓库与流程产物。"""

import json
import os
import urllib.error
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    SecretStr,
    ValidationError,
    field_validator,
)

from .real_provider import (
    OpenAICompatibleProvider,
    ProviderConfig,
    ProviderError,
    Transport,
    provider_from_env,
)

DEFAULT_CONFIG_PATH = Path("ai_assist.local.json")


class ProviderSettings(BaseModel):
    """单个提供方的本地设置；空字符串等同于未提供。"""

    model_config = ConfigDict(extra="forbid")

    api_key: SecretStr = Field(default_factory=lambda: SecretStr(""))
    model: str = ""
    base_url: str = ""

    @field_validator("model", "base_url")
    @classmethod
    def _strip(cls, value: str) -> str:
        return value.strip()


class LocalSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kimi: ProviderSettings = Field(default_factory=ProviderSettings)
    deepseek: ProviderSettings = Field(default_factory=ProviderSettings)


def load_settings(path: Path) -> LocalSettings:
    """读取本地配置文件；文件不存在返回空设置，格式错误则明确报错。

    绝不把文件内容拼进异常信息，避免密钥泄漏到日志。
    """
    if not path.exists():
        return LocalSettings()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise ProviderError("config_unreadable", f"本地配置无法读取: {path.name}") from exc
    except json.JSONDecodeError as exc:
        raise ProviderError("config_invalid", f"本地配置不是合法 JSON: {path.name}") from exc
    if not isinstance(raw, dict):
        raise ProviderError("config_invalid", f"本地配置必须是 JSON 对象: {path.name}")
    # 忽略下划线开头的说明性字段（如 _说明 / _优先级），它们只给人看
    cleaned = {key: value for key, value in raw.items() if not key.startswith("_")}
    try:
        return LocalSettings.model_validate(cleaned)
    except ValidationError as exc:
        names = sorted({loc[0] for err in exc.errors() for loc in [err.get("loc", ())] if loc})
        raise ProviderError(
            "config_invalid",
            "本地配置字段不合法: " + (", ".join(str(n) for n in names) or path.name),
        ) from exc


def _nonempty(value: str | None) -> str | None:
    if value is None:
        return None
    value = value.strip()
    return value or None


def resolve_provider(
    name: str,
    *,
    config_path: Path = DEFAULT_CONFIG_PATH,
    environ: Mapping[str, str] | None = None,
    transport: Transport | None = None,
) -> OpenAICompatibleProvider:
    """按 环境变量 > 本地文件 > 预设默认 的优先级组装 Provider。

    各字段独立应用优先级，缺 api_key 或 model 时列出可用的补齐方式，
    不打印任何密钥或路径中的凭据。
    """
    env = os.environ if environ is None else environ
    settings = load_settings(config_path)
    provider_key = name.strip().lower()
    if provider_key not in {"kimi", "deepseek"}:
        # 仍走既有入口以复用统一的 unknown_provider 错误码
        return provider_from_env(name, environ=env, transport=transport)

    entry: ProviderSettings = getattr(settings, provider_key)
    env_names = {
        "kimi": ("MOONSHOT_API_KEY", "KIMI_MODEL", "KIMI_BASE_URL"),
        "deepseek": ("DEEPSEEK_API_KEY", "DEEPSEEK_MODEL", "DEEPSEEK_BASE_URL"),
    }[provider_key]
    preset_base = {
        "kimi": "https://api.moonshot.cn/v1",
        "deepseek": "https://api.deepseek.com",
    }[provider_key]

    api_key_env, model_env, base_env = env_names
    api_key = _nonempty(env.get(api_key_env)) or _nonempty(entry.api_key.get_secret_value())
    model = _nonempty(env.get(model_env)) or _nonempty(entry.model)
    base_url = (
        _nonempty(env.get(base_env))
        or _nonempty(entry.base_url)
        or preset_base
    )
    missing: list[str] = []
    if not api_key:
        missing.append(f"{api_key_env} 或 {config_path.name} 的 {provider_key}.api_key")
    if not model:
        missing.append(f"{model_env} 或 {config_path.name} 的 {provider_key}.model")
    if missing:
        raise ProviderError("missing_credentials", "缺少模型配置: " + "; ".join(missing))

    config = ProviderConfig(base_url=base_url, api_key=api_key, model=model)
    return OpenAICompatibleProvider(config, transport=transport)


def probe(provider: OpenAICompatibleProvider) -> dict[str, Any]:
    """最小连通性探测：发一条极短请求，验证密钥与模型可用。

    成功结果只回显提供方的模型名，不回显密钥或 base_url 凭据。
    """
    payload = {
        "model": provider.config.model,
        "messages": [{"role": "user", "content": "ping"}],
        "max_tokens": 1,
        "temperature": 0,
    }
    headers = {
        "Authorization": f"Bearer {provider.config.api_key.get_secret_value()}",
        "Content-Type": "application/json",
    }
    try:
        body = provider.transport(
            provider.config.base_url + "/chat/completions",
            payload,
            headers,
            provider.config.timeout_seconds,
        )
    except urllib.error.HTTPError as exc:
        raise ProviderError("http_error", "模型服务返回 HTTP 错误", status=exc.code) from exc
    except TimeoutError as exc:
        raise ProviderError("timeout", "模型服务调用超时") from exc
    except (urllib.error.URLError, OSError) as exc:
        raise ProviderError("network_error", "模型服务网络调用失败") from exc
    try:
        parsed = json.loads(body)["choices"][0]["message"]["content"]
    except (json.JSONDecodeError, KeyError, IndexError, TypeError) as exc:
        raise ProviderError("invalid_response", "模型服务响应缺少文本内容") from exc
    return {"ok": True, "model": provider.config.model, "reply": str(parsed)[:40]}
