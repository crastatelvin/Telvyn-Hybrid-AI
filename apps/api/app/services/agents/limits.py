"""Per-tool agent rate limits.

The API and worker install their process-wide ``RateLimiter`` at startup
(Redis-backed when configured, memory otherwise). Tool executions are limited
per organization and tool name so a runaway agent loop cannot hammer one
integration. When no limiter has been installed (unit tests, one-off scripts)
a memory-backed limiter is created lazily from the active settings.
"""

from __future__ import annotations

import uuid

from app.config import Settings
from app.services.ratelimit import RateLimiter

_limiter: RateLimiter | None = None
_WINDOW_SECONDS = 300


def set_agent_limiter(limiter: RateLimiter | None) -> None:
    """Install the process-wide limiter (called by API/worker startup)."""
    global _limiter
    _limiter = limiter


def get_agent_limiter(settings: Settings) -> RateLimiter:
    global _limiter
    if _limiter is None:
        _limiter = RateLimiter(settings)
    return _limiter


async def enforce_tool_rate_limit(
    settings: Settings, org_id: uuid.UUID, tool_name: str
) -> None:
    """Raise ``TOOL_RATE_LIMITED`` when this org/tool exceeds its window."""
    limit = settings.agent_tool_rate_limit_per_5m
    if limit <= 0:
        return
    limiter = get_agent_limiter(settings)
    allowed, retry_after = await limiter.allow(
        f"agent-tool:{org_id}:{tool_name}",
        limit=limit,
        window_seconds=_WINDOW_SECONDS,
    )
    if not allowed:
        from app.services.agents.tools import ToolError

        raise ToolError(
            f"Tool '{tool_name}' is rate limited. Retry in about {retry_after}s.",
            "TOOL_RATE_LIMITED",
        )
