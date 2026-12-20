"""Application configuration.

Every required secret is validated at boot. Production refuses insecure defaults.
"""

from __future__ import annotations

import base64
from functools import lru_cache

from pydantic import AliasChoices, Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

_INSECURE_MARKERS = ("change-me", "changeme", "secret", "password")


def _decode_master_key(value: str) -> bytes:
    padded = value + "=" * (-len(value) % 4)
    try:
        raw = base64.urlsafe_b64decode(padded.encode("ascii"))
    except (ValueError, UnicodeEncodeError) as exc:
        raise ValueError("TELVYN_MASTER_KEY must be URL-safe base64") from exc
    if len(raw) != 32:
        raise ValueError("TELVYN_MASTER_KEY must decode to exactly 32 bytes")
    return raw


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        populate_by_name=True,
    )

    app_name: str = Field("Telvyn", alias="TELVYN_APP_NAME")
    env: str = Field("development", alias="TELVYN_ENV")
    log_level: str = Field("INFO", alias="TELVYN_LOG_LEVEL")

    # OpenTelemetry tracing (opt-in). Export endpoint is the OTLP/HTTP trace
    # receiver (e.g. http://otel-collector:4318 or an OTLP-compatible base URL).
    otel_enabled: bool = Field(False, alias="TELVYN_OTEL_ENABLED")
    otel_endpoint: str = Field("", alias="TELVYN_OTEL_ENDPOINT")
    otel_service_name: str = Field("telvyn-api", alias="TELVYN_OTEL_SERVICE_NAME")
    otel_sampler_rate: float = Field(1.0, gt=0, le=1, alias="TELVYN_OTEL_SAMPLER_RATE")
    otel_metrics_interval_ms: int = Field(
        60000, gt=0, alias="TELVYN_OTEL_METRICS_INTERVAL_MS"
    )

    web_origin: str = Field("http://localhost:3000", alias="TELVYN_WEB_ORIGIN")
    cookie_secure: bool = Field(False, alias="TELVYN_COOKIE_SECURE")
    cookie_domain: str | None = Field(None, alias="TELVYN_COOKIE_DOMAIN")
    session_ttl_hours: int = Field(168, alias="TELVYN_SESSION_TTL_HOURS")
    session_cookie: str = "telvyn_session"
    csrf_cookie: str = "telvyn_csrf"

    secret_key: str = Field(..., alias="TELVYN_SECRET_KEY")
    master_key: str = Field(..., alias="TELVYN_MASTER_KEY")

    database_url: str = Field(
        "postgresql+asyncpg://telvyn:telvyn@localhost:5432/telvyn",
        alias="DATABASE_URL",
    )
    redis_url: str = Field("redis://localhost:6379/0", alias="REDIS_URL")
    # Migrations run as the owner/admin; the API and worker run as a limited
    # role. When MIGRATION_DATABASE_URL is set, Alembic uses it instead of
    # DATABASE_URL so runtime and migration credentials can be separated.
    migration_database_url: str = Field("", alias="MIGRATION_DATABASE_URL")
    rate_limit_backend: str = Field("memory", alias="TELVYN_RATE_LIMIT_BACKEND")
    auto_create_tables: bool = Field(True, alias="TELVYN_AUTO_CREATE_TABLES")

    default_provider: str = Field("ollama", alias="TELVYN_DEFAULT_PROVIDER")
    default_model: str = Field("llama3.2:3b", alias="TELVYN_DEFAULT_MODEL")
    ollama_base_url: str = Field("http://localhost:11434", alias="OLLAMA_BASE_URL")
    lmstudio_base_url: str = Field("http://localhost:1234/v1", alias="LMSTUDIO_BASE_URL")
    llamacpp_base_url: str = Field("http://localhost:8080/v1", alias="LLAMACPP_BASE_URL")
    azure_openai_api_version: str = Field("2024-10-21", alias="AZURE_OPENAI_API_VERSION")
    bedrock_region: str = Field("us-east-1", validation_alias=AliasChoices("AWS_REGION", "AWS_DEFAULT_REGION"))
    provider_timeout_seconds: float = Field(90.0, alias="TELVYN_PROVIDER_TIMEOUT_SECONDS")
    allow_private_provider_urls: bool = Field(False, alias="TELVYN_ALLOW_PRIVATE_PROVIDER_URLS")

    chat_max_tokens: int = Field(1024, alias="TELVYN_CHAT_MAX_TOKENS")
    chat_temperature: float = Field(0.3, alias="TELVYN_CHAT_TEMPERATURE")
    chat_history_messages: int = Field(20, alias="TELVYN_CHAT_HISTORY_MESSAGES")
    chat_max_context_chars: int = Field(32000, alias="TELVYN_CHAT_MAX_CONTEXT_CHARS")
    chat_rate_limit_per_5m: int = Field(30, alias="TELVYN_CHAT_RATE_LIMIT_PER_5M")
    # Proxies whose peer address is allowed to supply client-IP headers. Only
    # used when the immediate TCP peer is inside one of these networks.
    trusted_proxy_cidrs: str = Field(
        "127.0.0.0/8,::1/128,10.0.0.0/8,172.16.0.0/12,192.168.0.0/16,fc00::/7,169.254.0.0/16",
        alias="TELVYN_TRUSTED_PROXY_CIDRS",
    )

    max_upload_mb: int = Field(25, alias="TELVYN_MAX_UPLOAD_MB")

    # Upload safety and quotas. Malware scanning is fail-closed when enabled:
    # if the scanner is unavailable, the upload is rejected rather than stored.
    malware_scanner: str = Field("none", alias="TELVYN_MALWARE_SCANNER")
    clamav_host: str = Field("127.0.0.1", alias="TELVYN_CLAMAV_HOST")
    clamav_port: int = Field(3310, alias="TELVYN_CLAMAV_PORT")
    clamav_timeout_seconds: float = Field(15.0, alias="TELVYN_CLAMAV_TIMEOUT_SECONDS")
    max_documents_per_workspace: int = Field(1000, alias="TELVYN_MAX_DOCUMENTS_PER_WORKSPACE")
    max_workspace_storage_mb: int = Field(5120, alias="TELVYN_MAX_WORKSPACE_STORAGE_MB")
    audit_retention_days: int = Field(365, alias="TELVYN_AUDIT_RETENTION_DAYS")

    # Agent code execution sandbox. The child process gets a minimal
    # environment (no secrets), hard CPU/memory/file-size limits, and its
    # socket API is patched so it cannot open outbound connections.
    agent_code_memory_mb: int = Field(512, alias="TELVYN_AGENT_CODE_MEMORY_MB")
    agent_code_timeout_seconds: int = Field(60, alias="TELVYN_AGENT_CODE_TIMEOUT_SECONDS")
    agent_code_max_output_chars: int = Field(20000, alias="TELVYN_AGENT_CODE_MAX_OUTPUT_CHARS")
    agent_code_max_source_chars: int = Field(200_000, alias="TELVYN_AGENT_CODE_MAX_SOURCE_CHARS")
    # Agent runtime budgets and pricing (used for cost budget enforcement).
    agent_max_wall_seconds: int = Field(600, alias="TELVYN_AGENT_MAX_WALL_SECONDS")
    # Organization-level guardrails (0 disables each limit).
    agent_daily_budget_usd: float = Field(
        0.0, ge=0, alias="TELVYN_AGENT_DAILY_BUDGET_USD"
    )
    agent_monthly_budget_usd: float = Field(
        0.0, ge=0, alias="TELVYN_AGENT_MONTHLY_BUDGET_USD"
    )
    agent_max_concurrent_runs_per_org: int = Field(
        0, ge=0, alias="TELVYN_AGENT_MAX_CONCURRENT_RUNS_PER_ORG"
    )
    agent_workspace_daily_budget_usd: float = Field(
        0.0, ge=0, alias="TELVYN_AGENT_WORKSPACE_DAILY_BUDGET_USD"
    )
    agent_workspace_monthly_budget_usd: float = Field(
        0.0, ge=0, alias="TELVYN_AGENT_WORKSPACE_MONTHLY_BUDGET_USD"
    )
    agent_max_concurrent_runs_per_workspace: int = Field(
        0, ge=0, alias="TELVYN_AGENT_MAX_CONCURRENT_RUNS_PER_WORKSPACE"
    )
    # Schedules advance by whole intervals (cadence preserved). Catch-up runs
    # missed windows, bounded by max_catchup, when enabled.
    agent_schedule_catch_up: bool = Field(
        False, alias="TELVYN_AGENT_SCHEDULE_CATCH_UP"
    )
    agent_schedule_max_catchup: int = Field(
        3, ge=1, le=20, alias="TELVYN_AGENT_SCHEDULE_MAX_CATCHUP"
    )
    # Optional planning/reflection/critic loop (per-run opt-in flags).
    agent_reflection_every_steps: int = Field(
        3, ge=0, alias="TELVYN_AGENT_REFLECTION_EVERY_STEPS"
    )
    agent_max_reflections: int = Field(2, ge=0, le=10, alias="TELVYN_AGENT_MAX_REFLECTIONS")
    agent_critic_rounds: int = Field(1, ge=0, le=3, alias="TELVYN_AGENT_CRITIC_ROUNDS")
    agent_input_cost_per_million_usd: float = Field(
        0.0, ge=0, alias="TELVYN_AGENT_INPUT_COST_PER_MILLION_USD"
    )
    agent_output_cost_per_million_usd: float = Field(
        0.0, ge=0, alias="TELVYN_AGENT_OUTPUT_COST_PER_MILLION_USD"
    )
    # Optional per-model pricing in USD per million tokens, keyed by
    # "provider/model" or bare model id. Falls back to the flat rates above.
    agent_model_pricing: dict[str, dict[str, float]] = Field(
        default_factory=dict, alias="TELVYN_AGENT_MODEL_PRICING"
    )
    agent_tool_timeout_seconds: float = Field(30.0, gt=0, alias="TELVYN_AGENT_TOOL_TIMEOUT_SECONDS")
    # Max executions per organization/tool per 5 minutes (0 disables).
    agent_tool_rate_limit_per_5m: int = Field(
        60, ge=0, alias="TELVYN_AGENT_TOOL_RATE_LIMIT_PER_5M"
    )
    agent_web_fetch_max_bytes: int = Field(1_000_000, gt=0, alias="TELVYN_AGENT_WEB_FETCH_MAX_BYTES")
    # Comma-separated host allowlist for the generic ``http_request`` agent
    # tool. Empty disables the tool. Entries match the host or any subdomain.
    agent_http_allowed_domains: str = Field("", alias="TELVYN_AGENT_HTTP_ALLOWED_DOMAINS")
    # Operator-configured webhook for the ``notify`` agent tool. The host must
    # also be in the HTTP allowlist above. Empty disables the tool.
    agent_notify_webhook_url: str = Field("", alias="TELVYN_AGENT_NOTIFY_WEBHOOK_URL")
    # Named secrets for custom HTTP tools, as a JSON object. Tool header
    # templates reference these names; the DB never stores secret values.
    agent_tool_secrets: dict[str, str] = Field(
        default_factory=dict, alias="TELVYN_AGENT_TOOL_SECRETS"
    )
    # When true, run/schedule execution is dispatched to the Arq worker and
    # /execute returns immediately; the caller polls GET /agents/runs/{id} or
    # follows the SSE event stream. Workers claim runs with a renewable lease
    # so duplicate jobs cannot execute the same run concurrently, retryable
    # provider failures are retried with backoff, and stale leases are
    # recovered by the worker's recovery scan.
    agent_async_execution: bool = Field(False, alias="TELVYN_AGENT_ASYNC_EXECUTION")
    agent_rate_limit_per_5m: int = Field(30, alias="TELVYN_AGENT_RATE_LIMIT_PER_5M")
    agent_approval_ttl_minutes: int = Field(
        1440, ge=1, alias="TELVYN_AGENT_APPROVAL_TTL_MINUTES"
    )
    agent_lease_ttl_seconds: int = Field(120, ge=10, alias="TELVYN_AGENT_LEASE_TTL_SECONDS")
    agent_max_attempts: int = Field(3, ge=1, le=10, alias="TELVYN_AGENT_MAX_ATTEMPTS")
    agent_retry_backoff_seconds: int = Field(
        15, ge=0, alias="TELVYN_AGENT_RETRY_BACKOFF_SECONDS"
    )
    agent_stream_poll_seconds: float = Field(
        0.5, ge=0.05, le=5.0, alias="TELVYN_AGENT_STREAM_POLL_SECONDS"
    )
    agent_stream_max_seconds: int = Field(
        600, ge=1, alias="TELVYN_AGENT_STREAM_MAX_SECONDS"
    )
    # Agent memory, conversation linkage, and retention.
    agent_memory_ttl_days: int = Field(90, ge=0, alias="TELVYN_AGENT_MEMORY_TTL_DAYS")
    agent_memory_recall_limit: int = Field(8, ge=1, le=50, alias="TELVYN_AGENT_MEMORY_RECALL_LIMIT")
    agent_conversation_history_messages: int = Field(
        20, ge=0, le=100, alias="TELVYN_AGENT_CONVERSATION_HISTORY_MESSAGES"
    )
    agent_conversation_summary_every: int = Field(
        20, ge=4, le=500, alias="TELVYN_AGENT_CONVERSATION_SUMMARY_EVERY"
    )

    # Web search (SearXNG JSON API)
    searxng_url: str = Field("", alias="SEARXNG_URL")

    # Graph context injection into chat/agent retrieval (optional profile)
    graph_rag_enabled: bool = Field(False, alias="TELVYN_GRAPH_RAG_ENABLED")

    # Object storage: S3-compatible (SeaweedFS in the compose stack). The
    # "auto" backend uses S3 when credentials are set, otherwise local disk.
    storage_backend: str = Field("auto", alias="TELVYN_STORAGE_BACKEND")
    local_storage_dir: str = Field(".local-objects", alias="TELVYN_LOCAL_STORAGE_DIR")
    s3_endpoint: str | None = Field(
        None, validation_alias=AliasChoices("S3_ENDPOINT", "AWS_ENDPOINT_URL_S3", "AWS_ENDPOINT_URL")
    )
    s3_public_endpoint: str | None = Field(None, alias="S3_PUBLIC_ENDPOINT")
    s3_access_key: str = Field("", validation_alias=AliasChoices("S3_ACCESS_KEY", "AWS_ACCESS_KEY_ID"))
    s3_secret_key: str = Field("", validation_alias=AliasChoices("S3_SECRET_KEY", "AWS_SECRET_ACCESS_KEY"))
    s3_bucket: str = Field("telvyn", alias="S3_BUCKET")
    s3_region: str = Field("us-east-1", alias="S3_REGION")
    s3_use_ssl: bool = Field(False, alias="S3_USE_SSL")

    # Retrieval (RAG v2)
    rag_enabled: bool = Field(True, alias="TELVYN_RAG_ENABLED")
    rag_inline_ingest: bool = Field(True, alias="TELVYN_RAG_INLINE_INGEST")
    rag_context_chunks: int = Field(6, alias="TELVYN_RAG_CONTEXT_CHUNKS")
    embedding_provider: str = Field("ollama", alias="TELVYN_EMBEDDING_PROVIDER")
    embedding_model: str = Field("nomic-embed-text", alias="OLLAMA_EMBED_MODEL")
    embedding_dim: int = Field(768, alias="EMBEDDING_DIM")
    embedding_fallback: str = Field("hash", alias="TELVYN_EMBEDDING_FALLBACK")
    rerank_provider: str = Field("lexical", alias="TELVYN_RERANK_PROVIDER")
    rerank_model: str = Field("", alias="TELVYN_RERANK_MODEL")
    chunk_max_chars: int = Field(2400, alias="TELVYN_CHUNK_MAX_CHARS")
    chunk_overlap_chars: int = Field(200, alias="TELVYN_CHUNK_OVERLAP_CHARS")

    @field_validator("master_key")
    @classmethod
    def validate_master_key(cls, value: str) -> str:
        _decode_master_key(value)
        return value

    @field_validator("secret_key")
    @classmethod
    def validate_secret_key(cls, value: str) -> str:
        if len(value) < 32:
            raise ValueError("TELVYN_SECRET_KEY must be at least 32 characters")
        return value

    @field_validator("cookie_domain", mode="before")
    @classmethod
    def empty_cookie_domain(cls, value: object) -> object:
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @field_validator("log_level")
    @classmethod
    def validate_log_level(cls, value: str) -> str:
        allowed = {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}
        upper = value.upper()
        if upper not in allowed:
            raise ValueError(f"log level must be one of {sorted(allowed)}")
        return upper

    @field_validator("malware_scanner")
    @classmethod
    def validate_malware_scanner(cls, value: str) -> str:
        scanner = value.strip().lower()
        if scanner not in {"none", "clamav"}:
            raise ValueError("TELVYN_MALWARE_SCANNER must be 'none' or 'clamav'")
        return scanner

    @field_validator("max_documents_per_workspace", "max_workspace_storage_mb")
    @classmethod
    def validate_positive_quotas(cls, value: int) -> int:
        if value <= 0:
            raise ValueError("workspace quotas must be greater than zero")
        return value

    @field_validator("audit_retention_days")
    @classmethod
    def validate_non_negative_retention(cls, value: int) -> int:
        if value < 0:
            raise ValueError("TELVYN_AUDIT_RETENTION_DAYS cannot be negative (0 keeps forever)")
        return value

    @field_validator(
        "agent_code_memory_mb",
        "agent_code_timeout_seconds",
        "agent_code_max_output_chars",
        "agent_code_max_source_chars",
        "agent_max_wall_seconds",
        "agent_web_fetch_max_bytes",
    )
    @classmethod
    def validate_positive_sandbox_limits(cls, value: int) -> int:
        if value <= 0:
            raise ValueError("agent limits must be greater than zero")
        return value

    @model_validator(mode="after")
    def validate_production(self) -> Settings:
        if self.env.lower() in {"production", "prod"}:
            problems: list[str] = []
            if not self.cookie_secure:
                problems.append("TELVYN_COOKIE_SECURE must be true")
            if self.auto_create_tables:
                problems.append("TELVYN_AUTO_CREATE_TABLES must be false; run Alembic migrations")
            for name, value in (
                ("TELVYN_SECRET_KEY", self.secret_key),
                ("TELVYN_MASTER_KEY", self.master_key),
            ):
                if any(marker in value.lower() for marker in _INSECURE_MARKERS):
                    problems.append(f"{name} still contains an example value")
            if self.storage_backend.lower() == "local":
                problems.append("TELVYN_STORAGE_BACKEND must not be local in production; configure S3")
            if self.malware_scanner != "clamav":
                problems.append(
                    "TELVYN_MALWARE_SCANNER must be 'clamav' in production; unscanned uploads are not accepted"
                )
            if problems:
                raise ValueError("; ".join(problems))
        return self

    @property
    def master_key_bytes(self) -> bytes:
        return _decode_master_key(self.master_key)

    @property
    def web_origins(self) -> list[str]:
        origins: list[str] = []
        for raw in self.web_origin.split(","):
            origin = raw.strip().rstrip("/")
            if not origin:
                continue
            if "://" not in origin:
                origin = f"https://{origin}"
            origins.append(origin)
        return origins

    @property
    def is_production(self) -> bool:
        return self.env.lower() in {"production", "prod"}


@lru_cache
def get_settings() -> Settings:
    return Settings()
