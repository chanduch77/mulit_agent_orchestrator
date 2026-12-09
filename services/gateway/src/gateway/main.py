"""Gateway: the only public service. Phase 1 = skeleton (health, auth, rate limit, SSE demo, tracing).
Routes to the downstream services are added as those services land (phase 2+)."""
from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Annotated

from fastapi import Depends, FastAPI, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import RedirectResponse, StreamingResponse
from opentelemetry import trace
from pydantic import BaseModel
from redis.asyncio import Redis

from gateway.auth import JwtVerifier, Principal
from gateway.ratelimit import RateLimiter, rate_limited
from gateway.settings import GatewaySettings
from py_common.correlation import CorrelationIdMiddleware, get_correlation_id
from py_common.health import health_router
from py_common.logging import configure_logging
from py_common.telemetry import setup_telemetry

log = logging.getLogger("gateway")
tracer = trace.get_tracer("gateway")


class WhoAmI(BaseModel):
    user_id: str
    correlation_id: str | None


def create_app(settings: GatewaySettings | None = None, redis: Redis | None = None) -> FastAPI:
    settings = settings or GatewaySettings()
    configure_logging(settings.service_name, settings.log_level)
    if redis is None and settings.redis_url:
        redis = Redis.from_url(settings.redis_url, decode_responses=True)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        log.info("gateway starting", extra={"environment": settings.environment,
                                            "auth_disabled": settings.auth_disabled})
        yield
        if redis is not None:
            await redis.aclose()

    async def redis_ready() -> None:
        if redis is None:
            raise RuntimeError("REDIS_URL not set")
        await redis.ping()

    app = FastAPI(title="AI Financial Analyst - Gateway", version="1.0.0", lifespan=lifespan,
                  docs_url="/docs", openapi_url="/openapi.json")
    app.state.settings = settings
    app.state.verifier = None if settings.auth_disabled else JwtVerifier(settings)
    app.state.limiter = RateLimiter(redis, settings.rate_limit_per_minute) if redis is not None else None

    app.add_middleware(CORSMiddleware, allow_origins=settings.cors_origins, allow_credentials=True,
                       allow_methods=["GET", "POST", "PUT", "DELETE"], allow_headers=["*"],
                       expose_headers=["X-Correlation-ID"])
    app.add_middleware(CorrelationIdMiddleware)
    app.include_router(health_router(settings.service_name, {"redis": redis_ready}))

    @app.get("/", include_in_schema=False)
    async def root() -> RedirectResponse:
        return RedirectResponse("/docs")

    @app.get("/v1/me", response_model=WhoAmI, tags=["auth"])
    async def me(principal: Annotated[Principal, Depends(rate_limited)]) -> WhoAmI:
        """The authenticated principal (local dev: a fixed user when AUTH_DISABLED=true)."""
        return WhoAmI(user_id=principal.user_id, correlation_id=get_correlation_id())

    @app.get("/v1/stream/demo", tags=["streaming"],
             responses={200: {"content": {"text/event-stream": {}}}})
    async def stream_demo(
        request: Request,
        principal: Annotated[Principal, Depends(rate_limited)],
        steps: Annotated[int, Query(ge=1, le=20)] = 5,
        interval_ms: Annotated[int, Query(ge=10, le=5000)] = 400,
    ) -> StreamingResponse:
        """Server-Sent Events demo: emits `step` events then `done`. Phase 3 replaces the payloads
        with real agent progress (plan, tool call started/finished, narrative chunks)."""
        cid = get_correlation_id()

        async def events() -> AsyncIterator[str]:
            yield "retry: 3000\n\n"
            for i in range(1, steps + 1):
                if await request.is_disconnected():
                    return
                with tracer.start_as_current_span("demo.step", attributes={"step": i}):
                    data = {"step": i, "of": steps, "user": principal.user_id, "correlation_id": cid}
                yield f"id: {i}\nevent: step\ndata: {json.dumps(data)}\n\n"
                await asyncio.sleep(interval_ms / 1000)
            yield f"event: done\ndata: {json.dumps({'steps': steps})}\n\n"

        return StreamingResponse(events(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    setup_telemetry(settings, app)
    return app


def app_factory() -> FastAPI:
    """Entry point for uvicorn --factory."""
    return create_app()
