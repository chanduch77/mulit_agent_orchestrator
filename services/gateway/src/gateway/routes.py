"""Public routes: the gateway authenticates, rate-limits and forwards to the owning service.
Identity travels downstream as X-User-Id / X-Org-Id headers (never taken from the client)."""
from __future__ import annotations

from typing import Annotated

import httpx
from fastapi import APIRouter, Depends, Request, Response

from gateway.auth import Principal
from gateway.ratelimit import rate_limited
from py_common.http import CircuitOpenError, ServiceClient

FORWARD_HEADERS = ("content-type", "accept")
RESPONSE_HEADERS = ("content-type", "cache-control")
P = Annotated[Principal, Depends(rate_limited)]


def org_of(p: Principal) -> str:
    """Tenant id: Cognito custom:org_id claim on AWS; the user's own id when there is none (local dev)."""
    return str(p.claims.get("custom:org_id") or p.user_id)


def make_router(services: dict[str, ServiceClient]) -> APIRouter:
    router = APIRouter()

    async def forward(request: Request, principal: Principal, service: str, path: str,
                      timeout_s: float = 60) -> Response:
        client = services[service]
        headers = {k: v for k, v in request.headers.items() if k.lower() in FORWARD_HEADERS}
        headers.update({"X-User-Id": principal.user_id, "X-Org-Id": org_of(principal)})
        try:
            resp = await client.request(request.method, path, params=list(request.query_params.multi_items()),
                                        content=await request.body(), headers=headers, timeout=timeout_s)
        except CircuitOpenError:
            return Response(f'{{"detail": "{service} is temporarily unavailable"}}', status_code=503,
                            media_type="application/json")
        except httpx.HTTPStatusError as e:
            resp = e.response
        except httpx.HTTPError:
            return Response(f'{{"detail": "{service} did not respond"}}', status_code=504,
                            media_type="application/json")
        out_headers = {k: v for k, v in resp.headers.items() if k.lower() in RESPONSE_HEADERS}
        return Response(resp.content, status_code=resp.status_code, headers=out_headers)


    @router.post("/v1/chat", tags=["agent"])
    async def chat(request: Request, principal: P) -> Response:
        """Ask the financial analyst (finance and stock-market questions only)."""
        return await forward(request, principal, "agent", "/v1/chat", timeout_s=300)

    def add(path: str, methods: list[str], service: str, target: str, tag: str, timeout_s: float = 60,
            summary: str | None = None) -> None:
        """One route per method so every operation has a unique id in the OpenAPI contract.
        `target` may contain {rest}, filled from the path parameter of the same name."""
        for method in methods:
            async def endpoint(request: Request, principal: P, service: str = service, target: str = target,
                               timeout_s: float = timeout_s) -> Response:
                path_out = target.format(**request.path_params)
                return await forward(request, principal, service, path_out, timeout_s=timeout_s)
            op = f"{tag}_{method.lower()}_{path.strip('/').replace('/', '_').replace('{', '').replace('}', '').replace(':', '_')}"
            router.add_api_route(path, endpoint, methods=[method], tags=[tag], operation_id=op, summary=summary,
                                 name=op)

    add("/v1/documents", ["GET"], "documents", "/v1/documents", "documents", summary="List your documents")
    add("/v1/documents", ["POST"], "documents", "/v1/documents", "documents", 300,
        summary="Upload a PDF (multipart field `file`)")
    add("/v1/documents/{rest:path}", ["GET", "POST", "DELETE"], "documents", "/v1/documents/{rest}", "documents")
    add("/v1/search", ["POST"], "documents", "/v1/search", "documents", summary="Hybrid search over your documents")
    for prefix, service in (("market", "market-data"), ("fundamentals", "fundamentals"), ("analytics", "analytics")):
        add(f"/v1/{prefix}/{{rest:path}}", ["GET", "POST", "PUT"], service, "/v1/{rest}", prefix, 300)

    return router
