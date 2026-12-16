"""Provider catalog and adapter factory."""

from __future__ import annotations

from app.config import Settings
from app.errors import AppError
from app.services.providers.anthropic import AnthropicProvider
from app.services.providers.base import ChatProvider, ProviderSpec
from app.services.providers.gemini import GeminiProvider
from app.services.providers.ollama import OllamaProvider
from app.services.providers.openai_compat import OpenAICompatibleProvider

SPECS: tuple[ProviderSpec, ...] = (
    ProviderSpec(
        name="ollama",
        label="Ollama (local)",
        kind="ollama",
        default_base_url="http://localhost:11434",
        requires_key=False,
        docs_url="https://ollama.com",
        models=("llama3.2:3b", "qwen2.5:7b", "mistral:7b", "nomic-embed-text"),
        default_model="llama3.2:3b",
    ),
    ProviderSpec(
        name="openai",
        label="OpenAI",
        kind="openai",
        default_base_url="https://api.openai.com/v1",
        docs_url="https://platform.openai.com/api-keys",
        models=("gpt-4o-mini", "gpt-4o", "o4-mini"),
        default_model="gpt-4o-mini",
    ),
    ProviderSpec(
        name="anthropic",
        label="Anthropic",
        kind="anthropic",
        default_base_url="https://api.anthropic.com",
        docs_url="https://console.anthropic.com/settings/keys",
        models=("claude-3-5-haiku-latest", "claude-3-5-sonnet-latest", "claude-3-7-sonnet-latest"),
        default_model="claude-3-5-haiku-latest",
    ),
    ProviderSpec(
        name="gemini",
        label="Google Gemini",
        kind="gemini",
        default_base_url="https://generativelanguage.googleapis.com/v1beta",
        docs_url="https://aistudio.google.com/app/apikey",
        models=("gemini-2.0-flash", "gemini-1.5-pro"),
        default_model="gemini-2.0-flash",
    ),
    ProviderSpec(
        name="groq",
        label="Groq",
        kind="openai",
        default_base_url="https://api.groq.com/openai/v1",
        docs_url="https://console.groq.com/keys",
        models=("llama-3.3-70b-versatile", "llama-3.1-8b-instant"),
        default_model="llama-3.3-70b-versatile",
    ),
    ProviderSpec(
        name="openrouter",
        label="OpenRouter",
        kind="openai",
        default_base_url="https://openrouter.ai/api/v1",
        docs_url="https://openrouter.ai/keys",
        models=(
            "openai/gpt-4o-mini",
            "anthropic/claude-3.5-sonnet",
            "meta-llama/llama-3.3-70b-instruct",
        ),
        default_model="openai/gpt-4o-mini",
    ),
    ProviderSpec(
        name="mistral",
        label="Mistral",
        kind="openai",
        default_base_url="https://api.mistral.ai/v1",
        docs_url="https://console.mistral.ai/api-keys",
        models=("mistral-large-latest", "mistral-small-latest"),
        default_model="mistral-small-latest",
    ),
    ProviderSpec(
        name="deepseek",
        label="DeepSeek",
        kind="openai",
        default_base_url="https://api.deepseek.com/v1",
        docs_url="https://platform.deepseek.com/api_keys",
        models=("deepseek-chat", "deepseek-reasoner"),
        default_model="deepseek-chat",
    ),
    ProviderSpec(
        name="xai",
        label="xAI",
        kind="openai",
        default_base_url="https://api.x.ai/v1",
        docs_url="https://console.x.ai",
        models=("grok-2-latest", "grok-beta"),
        default_model="grok-2-latest",
    ),
    ProviderSpec(
        name="together",
        label="Together AI",
        kind="openai",
        default_base_url="https://api.together.xyz/v1",
        docs_url="https://api.together.ai/settings/api-keys",
        models=(
            "meta-llama/Llama-3.3-70B-Instruct-Turbo",
            "Qwen/Qwen2.5-72B-Instruct-Turbo",
        ),
        default_model="meta-llama/Llama-3.3-70B-Instruct-Turbo",
    ),
    ProviderSpec(
        name="fireworks",
        label="Fireworks AI",
        kind="openai",
        default_base_url="https://api.fireworks.ai/inference/v1",
        docs_url="https://fireworks.ai/account/api-keys",
        models=("accounts/fireworks/models/llama-v3p3-70b-instruct",),
        default_model="accounts/fireworks/models/llama-v3p3-70b-instruct",
    ),
    ProviderSpec(
        name="perplexity",
        label="Perplexity",
        kind="openai",
        default_base_url="https://api.perplexity.ai",
        docs_url="https://www.perplexity.ai/settings/api",
        models=("sonar", "sonar-pro"),
        default_model="sonar",
    ),
    ProviderSpec(
        name="custom",
        label="Custom OpenAI-compatible",
        kind="openai",
        default_base_url="",
        docs_url="",
        models=(),
        default_model="",
    ),
)

_BY_NAME = {spec.name: spec for spec in SPECS}


def get_spec(name: str) -> ProviderSpec:
    spec = _BY_NAME.get(name)
    if spec is None:
        raise AppError(400, "unknown_provider", f"Unknown provider: {name}")
    return spec


def build_provider(
    name: str,
    api_key: str | None,
    base_url: str | None,
    settings: Settings,
) -> ChatProvider:
    spec = get_spec(name)
    resolved_base = (base_url or spec.default_base_url).rstrip("/")
    if spec.name == "ollama":
        resolved_base = (base_url or settings.ollama_base_url).rstrip("/")
        return OllamaProvider(None, resolved_base, settings.provider_timeout_seconds)
    if spec.name == "custom" and not resolved_base:
        raise AppError(400, "provider_base_url_required", "A base URL is required for a custom provider.")
    if spec.name == "anthropic":
        return AnthropicProvider(api_key, resolved_base, settings.provider_timeout_seconds)
    if spec.name == "gemini":
        return GeminiProvider(api_key, resolved_base, settings.provider_timeout_seconds)
    return OpenAICompatibleProvider(
        api_key,
        resolved_base,
        name=spec.name,
        label=spec.label,
        timeout=settings.provider_timeout_seconds,
    )
