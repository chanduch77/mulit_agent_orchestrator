"""Fixed-window rate limiting in Redis (shared across gateway replicas)."""
from __future__ import annotations

import time
from typing import Annotated

from fastapi import Depends, HTTPException, Request, status
from redis.asyncio import Redis

from gateway.auth import Principal, current_principal


class RateLimiter:
    def __init__(self, redis: Redis, limit_per_minute: int, clock: object = time.time) -> None:
        self.redis, self.limit, self.clock = redis, limit_per_minute, clock

    async def hit(self, key: str) -> tuple[bool, int]:
        """Count one request for `key`. Returns (allowed, remaining)."""
        window = int(self.clock() // 60)  # type: ignore[operator]
        rkey = f"rl:{key}:{window}"
        async with self.redis.pipeline(transaction=True) as pipe:
            pipe.incr(rkey)
            pipe.expire(rkey, 61)
            count, _ = await pipe.execute()
        remaining = max(0, self.limit - int(count))
        return int(count) <= self.limit, remaining


async def rate_limited(
    request: Request, principal: Annotated[Principal, Depends(current_principal)],
) -> Principal:
    limiter: RateLimiter | None = request.app.state.limiter
    if limiter is None:
        return principal
    client = request.client.host if request.client else "unknown"
    key = principal.user_id if principal.user_id else client
    allowed, _remaining = await limiter.hit(key)
    if not allowed:
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "rate limit exceeded",
                            headers={"Retry-After": "60"})
    return principal
