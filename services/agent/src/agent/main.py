"""agent service: the guarded financial analyst chat (LangGraph + Claude + finance tools).
Owns schema `agent` (audit trail of sessions and tool calls)."""
from __future__ import annotations

import json
import logging
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Any, Literal

from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel, Field, SecretStr
from sqlalchemy import text

from agent.graph import build_graph, citations, jsonable
from agent.tools import Toolbox, ToolContext
from py_common.correlation import CorrelationIdMiddleware
from py_common.health import health_router
from py_common.http import ServiceClient
from py_common.logging import configure_logging
from py_common.runtime import ServiceRuntime
from py_common.settings import ServiceSettings
from py_common.telemetry import setup_telemetry

log = logging.getLogger("agent")
_PKG = Path(__file__).resolve().parent
MIGRATIONS = _PKG / "_migrations" if (_PKG / "_migrations").is_dir() else _PKG.parents[1] / "migrations"


class AgentSettings(ServiceSettings):
    service_name: str = "agent"
    db_schema: str | None = "agent"
    anthropic_api_key: SecretStr = SecretStr("")
    agent_model: str = "claude-opus-5-5"
    guard_model: str = "claude-haiku-5-5"
    agent_effort: Literal["low", "medium", "high"] = "medium"
    market_data_url: str = "http://market-data:8001"
    fundamentals_url: str = "http://fundamentals:8002"
    analytics_url: str = "http://analytics:8003"
    documents_url: str = "http://documents:8005"


class Turn(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(max_length=20000)


class ChatIn(BaseModel):
    message: str = Field(min_length=1, max_length=8000)
    history: list[Turn] = Field(default_factory=list, max_length=40)
    document_ids: list[uuid.UUID] = Field(default_factory=list, max_length=20)


OrgId = Annotated[str, Header(alias="X-Org-Id", min_length=1, max_length=100)]
UserId = Annotated[str, Header(alias="X-User-Id", min_length=1, max_length=200)]


def create_app(settings: AgentSettings | None = None, client: Any = None) -> FastAPI:
    settings = settings or AgentSettings()
    configure_logging(settings.service_name, settings.log_level)
    rt = ServiceRuntime(settings, MIGRATIONS)
    if client is None:
        from anthropic import AsyncAnthropic

        key = settings.anthropic_api_key.get_secret_value()
        client = AsyncAnthropic(api_key=key or None, max_retries=3)
    clients = [ServiceClient(settings.market_data_url, service="market-data", timeout=30),
               ServiceClient(settings.fundamentals_url, service="fundamentals", timeout=60),
               ServiceClient(settings.analytics_url, service="analytics", timeout=180),
               ServiceClient(settings.documents_url, service="documents", timeout=60)]
    toolbox = Toolbox(*clients)
    contexts: dict[str, ToolContext] = {}
    graph = build_graph(client, toolbox, model=settings.agent_model, guard_model=settings.guard_model,
                        effort=settings.agent_effort, contexts=contexts)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        rt.start()
        yield
        for c in clients:
            await c.aclose()
        await rt.stop()

    app = FastAPI(title="agent", version="1.0.0", lifespan=lifespan)
    app.state.rt = rt
    app.add_middleware(CorrelationIdMiddleware)
    app.include_router(health_router(settings.service_name, {"postgres": rt.db_ready}))

    @app.post("/v1/chat", tags=["agent"])
    async def chat(body: ChatIn, org: OrgId, user: UserId) -> dict[str, Any]:
        """Ask the analyst. Off-topic requests (code, general maths, general knowledge, personal advice)
        are refused; numbers in answers are checked against tool results."""
        session_id = uuid.uuid4()
        ctx = ToolContext(org_id=org, user_id=user, document_ids=[str(d) for d in body.document_ids])
        contexts[str(session_id)] = ctx
        with rt.factory() as s, s.begin():
            s.execute(text("""INSERT INTO analysis_sessions (id, user_id, org_id, prompt, status, model)
                              VALUES (:i, :u, :o, :p, 'running', :m)"""),
                      {"i": session_id, "u": user, "o": org, "p": body.message, "m": settings.agent_model})
        try:
            state = await graph.ainvoke({
                "run_id": str(session_id), "message": body.message, "org_id": org, "user_id": user,
                "history": [t.model_dump() for t in body.history], "document_ids": ctx.document_ids,
                "steps": [], "attempts": 0})
        except Exception as e:
            log.exception("analysis failed", extra={"session_id": str(session_id)})
            with rt.factory() as s, s.begin():
                s.execute(text("UPDATE analysis_sessions SET status='failed', narrative=:n, finished_at=now() "
                               "WHERE id=:i"), {"i": session_id, "n": f"{type(e).__name__}: {e}"[:1000]})
            raise HTTPException(502, "the analysis failed; please try again") from e
        finally:
            contexts.pop(str(session_id), None)
        decision = state.get("decision", {})
        refused = not decision.get("in_scope", False) and decision.get("category") != "greeting_or_help"
        usage = state.get("usage", {})
        answer = state.get("answer", "")
        with rt.factory() as s, s.begin():
            s.execute(text("""UPDATE analysis_sessions SET status=:st, scope_category=:c, in_scope=:ins, narrative=:n,
                              plan=CAST(:plan AS jsonb), input_tokens=:it, output_tokens=:ot,
                              unverified=CAST(:unv AS jsonb), finished_at=now() WHERE id=:i"""),
                      {"i": session_id, "st": "refused" if refused else "done", "c": decision.get("category"),
                       "ins": decision.get("in_scope"), "n": answer, "plan": json.dumps(jsonable(state.get("steps", []))),
                       "it": usage.get("input_tokens"), "ot": usage.get("output_tokens"),
                       "unv": json.dumps(state.get("unverified", []))})
            for c in ctx.calls:
                s.execute(text("""INSERT INTO tool_calls (session_id, tool_name, input, ok, output_summary, duration_ms)
                                  VALUES (:s, :n, CAST(:i AS jsonb), :ok, :o, :d)"""),
                          {"s": session_id, "n": c.name, "i": json.dumps(jsonable(c.input)), "ok": c.ok,
                           "o": c.summary, "d": c.duration_ms})
            if not refused:
                rt.emit(s, "analysis.completed", {"session_id": str(session_id), "user_id": user,
                                                  "tools": [c.name for c in ctx.calls]})
        return {"session_id": str(session_id), "answer": answer, "refused": refused, "scope": decision,
                "citations": citations(answer, ctx), "unverified_numbers": state.get("unverified", []),
                "steps": jsonable(state.get("steps", [])),
                "tool_calls": [{"name": c.name, "input": jsonable(c.input), "ok": c.ok, "ms": c.duration_ms,
                                "summary": c.summary} for c in ctx.calls],
                "usage": usage}

    setup_telemetry(settings, app)
    return app


def app_factory() -> FastAPI:
    return create_app()
