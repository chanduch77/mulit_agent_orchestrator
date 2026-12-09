"""/healthz (process is alive) and /readyz (dependencies reachable) for every service."""
from __future__ import annotations

import asyncio
import inspect
from collections.abc import Awaitable, Callable, Mapping

from fastapi import APIRouter
from fastapi.responses import JSONResponse
from pydantic import BaseModel

Check = Callable[[], Awaitable[None] | None]


class HealthStatus(BaseModel):
    status: str
    service: str
    checks: dict[str, str] = {}


def health_router(service: str, checks: Mapping[str, Check] | None = None, timeout: float = 2.0) -> APIRouter:
    """`checks` maps a dependency name to a callable that raises if the dependency is unavailable."""
    router = APIRouter(tags=["health"])
    checks = dict(checks or {})

    @router.get("/healthz", response_model=HealthStatus)
    async def healthz() -> HealthStatus:
        return HealthStatus(status="ok", service=service)

    @router.get("/readyz", response_model=HealthStatus, responses={503: {"model": HealthStatus}})
    async def readyz() -> JSONResponse:
        results: dict[str, str] = {}
        for name, check in checks.items():
            try:
                result = check()
                if inspect.isawaitable(result):
                    await asyncio.wait_for(result, timeout)
                results[name] = "ok"
            except Exception as e:  # noqa: BLE001 - report any failure as not-ready
                results[name] = f"fail: {type(e).__name__}"
        ok = all(v == "ok" for v in results.values())
        body = HealthStatus(status="ok" if ok else "unavailable", service=service, checks=results)
        return JSONResponse(body.model_dump(), status_code=200 if ok else 503)

    return router
