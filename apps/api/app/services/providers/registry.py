"""Provider catalog and adapter factory."""

from __future__ import annotations

from app.config import Settings
from app.errors import AppError
from app.services.providers.anthropic import AnthropicProvider
from app.services.providers.azure import AzureOpenAIProvider
from app.services.providers.base import ChatProvider, ProviderSpec
from app.services.providers.bedrock import BedrockProvider
from app.services.providers.cohere import CohereProvider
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
        name="cerebras",
        label="Cerebras",
        kind="openai",
        default_base_url="https://api.cerebras.ai/v1",
        docs_url="https://cloud.cerebras.ai",
        models=("llama-3.3-70b", "llama3.1-8b"),
        default_model="llama-3.3-70b",
    ),
    ProviderSpec(
        name="sambanova",
        label="SambaNova",
        kind="openai",
        default_base_url="https://api.sambanova.ai/v1",
        docs_url="https://cloud.sambanova.ai",
        models=("Meta-Llama-3.3-70B-Instruct", "Meta-Llama-3.1-8B-Instruct"),
        default_model="Meta-Llama-3.3-70B-Instruct",
    ),
    ProviderSpec(
        name="hyperbolic",
        label="Hyperbolic",
        kind="openai",
        default_base_url="https://api.hyperbolic.xyz/v1",
        docs_url="https://app.hyperbolic.xyz",
        models=("meta-llama/Meta-Llama-3.1-8B-Instruct", "meta-llama/Meta-Llama-3.1-70B-Instruct"),
        default_model="meta-llama/Meta-Llama-3.1-8B-Instruct",
    ),
    ProviderSpec(
        name="novita",
        label="Novita AI",
        kind="openai",
        default_base_url="https://api.novita.ai/v3/openai",
        docs_url="https://novita.ai/settings/key-management",
        models=("meta-llama/llama-3.1-8b-instruct", "deepseek/deepseek-v3-0324"),
        default_model="meta-llama/llama-3.1-8b-instruct",
    ),
    ProviderSpec(
        name="siliconflow",
        label="SiliconFlow",
        kind="openai",
        default_base_url="https://api.siliconflow.cn/v1",
        docs_url="https://cloud.siliconflow.cn/account/ak",
        models=("Qwen/Qwen2.5-7B-Instruct", "deepseek-ai/DeepSeek-V3"),
        default_model="Qwen/Qwen2.5-7B-Instruct",
    ),
    ProviderSpec(
        name="huggingface",
        label="Hugging Face",
        kind="openai",
        default_base_url="https://router.huggingface.co/v1",
        docs_url="https://huggingface.co/settings/tokens",
        models=("meta-llama/Llama-3.1-8B-Instruct", "Qwen/Qwen2.5-72B-Instruct"),
        default_model="meta-llama/Llama-3.1-8B-Instruct",
    ),
    ProviderSpec(
        name="replicate",
        label="Replicate",
        kind="openai",
        default_base_url="https://api.replicate.com/v1",
        docs_url="https://replicate.com/account/api-tokens",
        models=("meta-llama/llama-3.1-70b-instruct",),
        default_model="meta-llama/llama-3.1-70b-instruct",
    ),
    ProviderSpec(
        name="azure",
        label="Azure OpenAI",
        kind="azure",
        default_base_url="",
        docs_url="https://portal.azure.com",
        models=(),
        default_model="",
    ),
    ProviderSpec(
        name="bedrock",
        label="AWS Bedrock",
        kind="bedrock",
        default_base_url="us-east-1",
        docs_url="https://console.aws.amazon.com/bedrock/home",
        models=(
            "anthropic.claude-3-5-haiku-20241022-v1:0",
            "anthropic.claude-3-5-sonnet-20241022-v2:0",
            "amazon.titan-text-express-v1",
            "meta.llama3-1-8b-instruct-v1:0",
            "mistral.mistral-7b-instruct-v0:2",
            "cohere.command-text-v14",
        ),
        default_model="anthropic.claude-3-5-haiku-20241022-v1:0",
    ),
    ProviderSpec(
        name="cohere",
        label="Cohere",
        kind="cohere",
        default_base_url="https://api.cohere.com/v2",
        docs_url="https://dashboard.cohere.com/api-keys",
        models=("command-a-03-2025", "command-r7b-12-2024", "command-r-08-2024"),
        default_model="command-a-03-2025",
    ),
    ProviderSpec(
        name="lmstudio",
        label="LM Studio (local)",
        kind="openai",
        default_base_url="http://localhost:1234/v1",
        requires_key=False,
        docs_url="https://lmstudio.ai",
        models=(),
        default_model="",
    ),
    ProviderSpec(
        name="llamacpp",
        label="llama.cpp server (local)",
        kind="openai",
        default_base_url="http://localhost:8080/v1",
        requires_key=False,
        docs_url="https://github.com/ggml-org/llama.cpp",
        models=(),
        default_model="",
    ),
    ProviderSpec(
        name="voyage",
        label="Voyage AI (embeddings/rerank)",
        kind="embeddings",
        default_base_url="https://api.voyageai.com/v1",
        docs_url="https://dashboard.voyageai.com/api-keys",
        models=(),
        default_model="",
    ),
    ProviderSpec(
        name="jina",
        label="Jina AI (embeddings/rerank)",
        kind="embeddings",
        default_base_url="https://api.jina.ai/v1",
        docs_url="https://jina.ai/api-keys",
        models=(),
        default_model="",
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

CHAT_PROVIDER_KINDS = frozenset({"openai", "anthropic", "gemini", "ollama", "azure", "bedrock", "cohere"})


def is_chat_spec(spec: ProviderSpec) -> bool:
    return spec.kind in CHAT_PROVIDER_KINDS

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
    if not is_chat_spec(spec):
        raise AppError(
            400,
            "provider_not_chat",
            f"{spec.label} provides embeddings/reranking, not chat completions.",
        )
    resolved_base = (base_url or spec.default_base_url).rstrip("/")
    if spec.name == "ollama":
        resolved_base = (base_url or settings.ollama_base_url).rstrip("/")
        return OllamaProvider(None, resolved_base, settings.provider_timeout_seconds)
    if spec.name == "lmstudio":
        resolved_base = (base_url or settings.lmstudio_base_url).rstrip("/")
    if spec.name == "llamacpp":
        resolved_base = (base_url or settings.llamacpp_base_url).rstrip("/")
    if spec.name in {"custom", "azure"} and not resolved_base:
        raise AppError(400, "provider_base_url_required", f"A base URL is required for {spec.label}.")
    if spec.name == "anthropic":
        return AnthropicProvider(api_key, resolved_base, settings.provider_timeout_seconds)
    if spec.name == "gemini":
        return GeminiProvider(api_key, resolved_base, settings.provider_timeout_seconds)
    if spec.name == "azure":
        return AzureOpenAIProvider(
            api_key,
            resolved_base,
            settings.provider_timeout_seconds,
            api_version=settings.azure_openai_api_version,
        )
    if spec.name == "cohere":
        return CohereProvider(api_key, resolved_base, settings.provider_timeout_seconds)
    if spec.name == "bedrock":
        return BedrockProvider(
            api_key,
            base_url or resolved_base or settings.bedrock_region,
            settings.provider_timeout_seconds,
        )
    return OpenAICompatibleProvider(
        api_key,
        resolved_base,
        name=spec.name,
        label=spec.label,
        timeout=settings.provider_timeout_seconds,
    )
