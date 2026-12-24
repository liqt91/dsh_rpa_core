"""开发期本地配置：密钥只放本地文件/环境变量，绝不进仓库与流程产物。"""

import json
import os
import urllib.error
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    SecretStr,
    ValidationError,
    field_validator,
    model_validator,
)

from .real_provider import (
    OpenAICompatibleProvider,
    ProviderConfig,
    ProviderError,
    Transport,
    provider_from_env,
)

DEFAULT_CONFIG_PATH = Path("ai_assist.local.json")


@dataclass(frozen=True)
class ProviderPreset:
    label: str
    base_url: str
    api_key_env: str
    model_env: str
    base_url_env: str
    model_placeholder: str = "填写该平台控制台里的模型 ID"
    requires_key: bool = True
    default_api_key: str = ""
    note: str = ""
    temperature: float | None = 0
    structured_output: str = "json_object"


# 只登记 OpenAI Chat Completions 兼容入口；执行链仍是本项目的轻量 SSE 客户端。
# base_url 是官方兼容地址，不在此处维护会过期的模型 ID——模型由用户在控制台复制。
PROVIDER_PRESETS: dict[str, ProviderPreset] = {
    "deepseek": ProviderPreset(
        "DeepSeek", "https://api.deepseek.com",
        "DEEPSEEK_API_KEY", "DEEPSEEK_MODEL", "DEEPSEEK_BASE_URL",
        model_placeholder="例如 deepseek-flash",
    ),
    "kimi": ProviderPreset(
        "Kimi / Moonshot", "https://api.moonshot.cn/v1",
        "MOONSHOT_API_KEY", "KIMI_MODEL", "KIMI_BASE_URL",
        model_placeholder="填写 Kimi 开放平台的模型 ID",
        note="国内与海外平台、Kimi Code 会员的地址和密钥不可混用。",
    ),
    "openai": ProviderPreset(
        "OpenAI", "https://api.openai.com/v1",
        "OPENAI_API_KEY", "OPENAI_MODEL", "OPENAI_BASE_URL",
        model_placeholder="填写 OpenAI 模型 ID",
    ),
    "qwen": ProviderPreset(
        "通义千问 / 阿里百炼", "https://dashscope.aliyuncs.com/compatible-mode/v1",
        "DASHSCOPE_API_KEY", "QWEN_MODEL", "QWEN_BASE_URL",
        model_placeholder="填写百炼模型 ID",
        note="API Key 按地域隔离；业务空间专属域名请在 Base URL 中覆盖。",
    ),
    "zhipu": ProviderPreset(
        "智谱 GLM", "https://open.bigmodel.cn/api/paas/v4",
        "ZHIPU_API_KEY", "ZHIPU_MODEL", "ZHIPU_BASE_URL",
        model_placeholder="填写智谱模型 ID",
        note="Coding Plan 与标准 API 的端点/额度不同，请按套餐核对地址。",
    ),
    "doubao": ProviderPreset(
        "豆包 / 火山方舟", "https://ark.cn-beijing.volces.com/api/v3",
        "ARK_API_KEY", "DOUBAO_MODEL", "DOUBAO_BASE_URL",
        model_placeholder="填写模型 ID 或推理接入点 ID",
    ),
    "openrouter": ProviderPreset(
        "OpenRouter", "https://openrouter.ai/api/v1",
        "OPENROUTER_API_KEY", "OPENROUTER_MODEL", "OPENROUTER_BASE_URL",
        model_placeholder="填写 OpenRouter 的 provider/model",
        note="一个入口访问多家模型；模型名使用 OpenRouter 目录里的完整标识。",
    ),
    "gemini": ProviderPreset(
        "Google Gemini（OpenAI 兼容）", "https://generativelanguage.googleapis.com/v1beta/openai",
        "GEMINI_API_KEY", "GEMINI_MODEL", "GEMINI_BASE_URL",
        model_placeholder="填写 Gemini 模型 ID",
        note="使用 OpenAI 兼容层；Gemini 专有参数不在当前编排契约中开放。",
    ),
    "anthropic": ProviderPreset(
        "Claude（OpenAI 兼容）", "https://api.anthropic.com/v1",
        "ANTHROPIC_API_KEY", "ANTHROPIC_MODEL", "ANTHROPIC_BASE_URL",
        model_placeholder="填写 Claude 模型 ID",
        note="兼容层用于迁移/测试；已按其限制省略 temperature，并改用 json_schema。",
        temperature=None, structured_output="json_schema",
    ),
    "ollama": ProviderPreset(
        "Ollama（本地）", "http://localhost:11434/v1",
        "OLLAMA_API_KEY", "OLLAMA_MODEL", "OLLAMA_BASE_URL",
        model_placeholder="例如 qwen3:8b", requires_key=False, default_api_key="ollama",
        note="本地服务通常不校验 Key；云端 Ollama 仍需真实 Key。",
    ),
    "lmstudio": ProviderPreset(
        "LM Studio（本地）", "http://localhost:1234/v1",
        "LM_API_TOKEN", "LMSTUDIO_MODEL", "LMSTUDIO_BASE_URL",
        model_placeholder="填写 LM Studio 已加载的模型 ID",
        requires_key=False, default_api_key="lm-studio",
        note="默认无需密钥；若服务端开启 API Token，请在这里填写。",
    ),
    "custom": ProviderPreset(
        "自定义 OpenAI 兼容服务", "",
        "AI_COMPAT_API_KEY", "AI_COMPAT_MODEL", "AI_COMPAT_BASE_URL",
        requires_key=False, default_api_key="unused",
        note="服务必须实现 POST {base_url}/chat/completions 与 OpenAI 风格 SSE。",
    ),
}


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


class CustomProviderSettings(ProviderSettings):
    """一个独立自定义服务；别名是 GUI 展示名称，不参与模型请求。"""

    id: str = Field(pattern=r"^custom:[a-f0-9]{32}$")
    alias: str = Field(min_length=1, max_length=80)

    @field_validator("alias")
    @classmethod
    def _strip_alias(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("自定义服务别名不能为空")
        return value


class LocalSettings(BaseModel):
    model_config = ConfigDict(extra="allow")

    kimi: ProviderSettings = Field(default_factory=ProviderSettings)
    deepseek: ProviderSettings = Field(default_factory=ProviderSettings)
    custom_providers: list[CustomProviderSettings] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_provider_extras(self):
        for key, value in (self.model_extra or {}).items():
            if key not in PROVIDER_PRESETS:
                raise ValueError(f"未知 Provider: {key}")
            ProviderSettings.model_validate(value)
        return self

    def provider_settings(self, name: str) -> ProviderSettings:
        if name in {"kimi", "deepseek"}:
            return getattr(self, name)
        return ProviderSettings.model_validate((self.model_extra or {}).get(name, {}))

    def custom_provider(self, name: str) -> CustomProviderSettings | None:
        return next((item for item in self.custom_providers if item.id == name), None)


def provider_presets() -> list[dict[str, Any]]:
    """给 GUI 的无密钥预设清单；顺序就是下拉框顺序。"""
    return [
        {
            "id": key,
            "label": preset.label,
            "base_url": preset.base_url,
            "model_placeholder": preset.model_placeholder,
            "requires_key": preset.requires_key,
            "note": preset.note,
        }
        for key, preset in PROVIDER_PRESETS.items()
    ]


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
    """按 环境变量 > 本地文件 > 预设默认 的优先级组装 Provider。"""
    env = os.environ if environ is None else environ
    provider_key = name.strip().lower()
    if provider_key.startswith("custom:"):
        entry = load_settings(config_path).custom_provider(provider_key)
        if entry is None:
            raise ProviderError("unknown_provider", f"不支持的模型提供方: {provider_key}")
        missing = []
        if not entry.model:
            missing.append(f"{provider_key}.model")
        if not entry.base_url:
            missing.append(f"{provider_key}.base_url")
        if missing:
            raise ProviderError("missing_credentials", "缺少模型配置: " + "; ".join(missing))
        return OpenAICompatibleProvider(
            ProviderConfig(
                base_url=entry.base_url,
                api_key=entry.api_key.get_secret_value() or "unused",
                model=entry.model,
                temperature=0,
                structured_output="json_object",
            ),
            transport=transport,
        )
    preset = PROVIDER_PRESETS.get(provider_key)
    if preset is None:
        return provider_from_env(name, environ=env, transport=transport)

    entry = load_settings(config_path).provider_settings(provider_key)
    api_key = (
        _nonempty(env.get(preset.api_key_env))
        or _nonempty(entry.api_key.get_secret_value())
        or preset.default_api_key
    )
    model = _nonempty(env.get(preset.model_env)) or _nonempty(entry.model)
    base_url = (
        _nonempty(env.get(preset.base_url_env))
        or _nonempty(entry.base_url)
        or preset.base_url
    )
    missing: list[str] = []
    if preset.requires_key and not api_key:
        missing.append(f"{preset.api_key_env} 或 {config_path.name} 的 {provider_key}.api_key")
    if not model:
        missing.append(f"{preset.model_env} 或 {config_path.name} 的 {provider_key}.model")
    if not base_url:
        missing.append(f"{preset.base_url_env} 或 {config_path.name} 的 {provider_key}.base_url")
    if missing:
        raise ProviderError("missing_credentials", "缺少模型配置: " + "; ".join(missing))

    config = ProviderConfig(
        base_url=base_url,
        api_key=api_key or "unused",
        model=model,
        temperature=preset.temperature,
        structured_output=preset.structured_output,
    )
    return OpenAICompatibleProvider(config, transport=transport)


def probe(provider: OpenAICompatibleProvider) -> dict[str, Any]:
    """最小连通性探测：发一条极短请求，验证密钥与模型可用。"""
    payload: dict[str, Any] = {
        "model": provider.config.model,
        "messages": [{"role": "user", "content": "ping"}],
        "max_tokens": 1,
    }
    if provider.config.temperature is not None:
        payload["temperature"] = provider.config.temperature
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
