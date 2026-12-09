"""Resilient service-to-service HTTP: timeout, retries with exponential backoff + jitter,
circuit breaker, correlation-id propagation. Every sync call between services goes through this."""
from __future__ import annotations

import asyncio
import logging
import random
import time
from dataclasses import dataclass, field
from typing import Any

import httpx

from py_common.correlation import HEADER, ensure_correlation_id

log = logging.getLogger(__name__)

RETRY_STATUSES = frozenset({429, 502, 503, 504})
IDEMPOTENT_METHODS = frozenset({"GET", "HEAD", "PUT", "DELETE", "OPTIONS"})


class CircuitOpenError(RuntimeError):
    """The downstream service has failed repeatedly; calls are short-circuited until cool-down."""


@dataclass
class CircuitBreaker:
    """closed -> (failure_threshold consecutive failures) -> open -> (reset_after s) -> half-open
    -> one trial call: success closes, failure re-opens."""

    failure_threshold: int = 5
    reset_after: float = 30.0
    clock: Any = time.monotonic
    failures: int = 0
    opened_at: float | None = None
    _half_open_trial: bool = field(default=False, repr=False)

    @property
    def state(self) -> str:
        if self.opened_at is None:
            return "closed"
        return "half-open" if self.clock() - self.opened_at >= self.reset_after else "open"

    def before_call(self) -> None:
        state = self.state
        if state == "open":
            raise CircuitOpenError("circuit open")
        if state == "half-open":
            if self._half_open_trial:
                raise CircuitOpenError("circuit half-open: trial call in progress")
            self._half_open_trial = True

    def record_success(self) -> None:
        self.failures, self.opened_at, self._half_open_trial = 0, None, False

    def record_failure(self) -> None:
        self._half_open_trial = False
        self.failures += 1
        if self.opened_at is not None or self.failures >= self.failure_threshold:
            self.opened_at = self.clock()


def backoff_delay(attempt: int, base: float = 0.2, cap: float = 5.0) -> float:
    """Full-jitter exponential backoff (attempt starts at 1)."""
    return random.uniform(0, min(cap, base * 2 ** (attempt - 1)))  # noqa: S311 - not crypto


class ServiceClient:
    """Async client for one downstream service."""

    def __init__(self, base_url: str, *, service: str, timeout: float = 5.0, max_attempts: int = 3,
                 breaker: CircuitBreaker | None = None, transport: httpx.AsyncBaseTransport | None = None,
                 sleep: Any = asyncio.sleep) -> None:
        self.service = service
        self.max_attempts = max_attempts
        self.breaker = breaker or CircuitBreaker()
        self._sleep = sleep
        self._client = httpx.AsyncClient(base_url=base_url, timeout=timeout, transport=transport)

    async def request(self, method: str, url: str, **kwargs: Any) -> httpx.Response:
        method = method.upper()
        attempts = self.max_attempts if method in IDEMPOTENT_METHODS else 1
        headers = {HEADER: ensure_correlation_id(), **kwargs.pop("headers", {})}
        last_exc: Exception | None = None
        for attempt in range(1, attempts + 1):
            self.breaker.before_call()
            try:
                resp = await self._client.request(method, url, headers=headers, **kwargs)
            except (httpx.TimeoutException, httpx.TransportError) as e:
                self.breaker.record_failure()
                last_exc = e
            else:
                if resp.status_code in RETRY_STATUSES or resp.status_code >= 500:
                    self.breaker.record_failure()
                    last_exc = httpx.HTTPStatusError(f"{self.service} returned {resp.status_code}",
                                                     request=resp.request, response=resp)
                    if resp.status_code not in RETRY_STATUSES and resp.status_code != 500:
                        raise last_exc
                else:
                    self.breaker.record_success()
                    return resp
            if attempt < attempts:
                delay = backoff_delay(attempt)
                log.warning("retrying downstream call", extra={
                    "downstream": self.service, "attempt": attempt,
                    "delay_s": round(delay, 3), "error": str(last_exc)})
                await self._sleep(delay)
        assert last_exc is not None
        raise last_exc

    async def get(self, url: str, **kwargs: Any) -> httpx.Response:
        return await self.request("GET", url, **kwargs)

    async def post(self, url: str, **kwargs: Any) -> httpx.Response:
        return await self.request("POST", url, **kwargs)

    async def aclose(self) -> None:
        await self._client.aclose()
