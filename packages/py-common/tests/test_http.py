"""Resilient client: retries, backoff, circuit breaker, correlation-id propagation."""
from __future__ import annotations

import httpx
import pytest

from py_common.correlation import HEADER, set_correlation_id
from py_common.http import CircuitBreaker, CircuitOpenError, ServiceClient, backoff_delay


class FakeClock:
    def __init__(self) -> None:
        self.t = 0.0

    def __call__(self) -> float:
        return self.t


async def _no_sleep(_: float) -> None:
    return None


def _client(handler: httpx.MockTransport, **kw: object) -> ServiceClient:
    return ServiceClient("http://svc", service="svc", transport=handler, sleep=_no_sleep, **kw)  # type: ignore[arg-type]


async def test_retries_503_then_succeeds_and_propagates_correlation_id() -> None:
    calls: list[httpx.Request] = []

    def handler(req: httpx.Request) -> httpx.Response:
        calls.append(req)
        return httpx.Response(503) if len(calls) < 3 else httpx.Response(200, json={"ok": True})

    set_correlation_id("corr-abcdefgh")
    c = _client(httpx.MockTransport(handler))
    r = await c.get("/x")
    set_correlation_id(None)
    assert r.json() == {"ok": True} and len(calls) == 3
    assert all(req.headers[HEADER] == "corr-abcdefgh" for req in calls)
    assert c.breaker.state == "closed"


async def test_post_is_not_retried() -> None:
    calls = 0

    def handler(req: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(503)

    with pytest.raises(httpx.HTTPStatusError):
        await _client(httpx.MockTransport(handler)).post("/x", json={})
    assert calls == 1


async def test_client_errors_are_returned_not_retried() -> None:
    calls = 0

    def handler(req: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(404)

    r = await _client(httpx.MockTransport(handler)).get("/missing")
    assert r.status_code == 404 and calls == 1


async def test_timeouts_exhaust_attempts_then_raise() -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        raise httpx.ConnectTimeout("slow", request=req)

    c = _client(httpx.MockTransport(handler), max_attempts=3)
    with pytest.raises(httpx.ConnectTimeout):
        await c.get("/x")
    assert c.breaker.failures == 3


def test_circuit_breaker_open_half_open_closed() -> None:
    clock = FakeClock()
    b = CircuitBreaker(failure_threshold=2, reset_after=10, clock=clock)
    b.record_failure()
    assert b.state == "closed"
    b.record_failure()
    assert b.state == "open"
    with pytest.raises(CircuitOpenError):
        b.before_call()
    clock.t = 10
    assert b.state == "half-open"
    b.before_call()                       # the single trial call is allowed
    with pytest.raises(CircuitOpenError):
        b.before_call()                   # concurrent calls are not
    b.record_failure()                    # trial failed -> open again
    assert b.state == "open"
    clock.t = 20
    b.before_call()
    b.record_success()
    assert b.state == "closed" and b.failures == 0


async def test_open_circuit_short_circuits_without_calling() -> None:
    calls = 0

    def handler(req: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(500)

    c = _client(httpx.MockTransport(handler), max_attempts=1,
                breaker=CircuitBreaker(failure_threshold=1, reset_after=60))
    with pytest.raises(httpx.HTTPStatusError):
        await c.get("/x")
    with pytest.raises(CircuitOpenError):
        await c.get("/x")
    assert calls == 1


def test_backoff_is_bounded() -> None:
    for attempt in range(1, 10):
        assert 0 <= backoff_delay(attempt, base=0.2, cap=5.0) <= min(5.0, 0.2 * 2 ** (attempt - 1))
