"""Rate limiting with Redis when configured and a bounded memory fallback."""

from __future__ import annotations

import asyncio
import logging
import time
from collections import defaultdict, deque

from redis.asyncio import Redis

from app.config import Settings

logger = logging.getLogger(__name__)


class RateLimiter:
    def __init__(self, settings: Settings) -> None:
        self._backend = settings.rate_limit_backend
        self._redis: Redis | None = None
        self._memory: dict[str, deque[float]] = defaultdict(deque)
        self._lock = asyncio.Lock()
        self._redis_failed = False
        if self._backend == "redis":
            self._redis = Redis.from_url(settings.redis_url, decode_responses=True)

    async def allow(self, key: str, *, limit: int, window_seconds: int) -> tuple[bool, int]:
        if limit <= 0:
            return True, 0
        if self._redis is not None and not self._redis_failed:
            try:
                return await self._redis_allow(key, limit, window_seconds)
            except Exception as exc:  # noqa: BLE001 - fall back rather than fail closed on cache outage
                logger.warning("redis rate limiter unavailable, using memory fallback: %s", type(exc).__name__)
                self._redis_failed = True
        return await self._memory_allow(key, limit, window_seconds)

    async def _redis_allow(self, key: str, limit: int, window_seconds: int) -> tuple[bool, int]:
        assert self._redis is not None
        bucket = int(time.time()) // window_seconds
        redis_key = f"telvyn:rl:{key}:{bucket}"
        count = await self._redis.incr(redis_key)
        if count == 1:
            await self._redis.expire(redis_key, window_seconds + 1)
        if count > limit:
            ttl = await self._redis.ttl(redis_key)
            return False, max(ttl, 1)
        return True, 0

    async def _memory_allow(self, key: str, limit: int, window_seconds: int) -> tuple[bool, int]:
        now = time.monotonic()
        cutoff = now - window_seconds
        async with self._lock:
            bucket = self._memory[key]
            while bucket and bucket[0] <= cutoff:
                bucket.popleft()
            if len(bucket) >= limit:
                retry_after = max(int(bucket[0] + window_seconds - now), 1)
                return False, retry_after
            bucket.append(now)
            if len(self._memory) > 10000:
                for stale_key in [k for k, v in self._memory.items() if not v or v[-1] <= cutoff][:1000]:
                    self._memory.pop(stale_key, None)
        return True, 0

    async def close(self) -> None:
        if self._redis is not None:
            await self._redis.aclose()
