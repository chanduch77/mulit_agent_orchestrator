"""Shared building blocks for every Python service.

Modules
  settings     environment-driven config; DB URL from DATABASE_URL (local) or Secrets Manager (AWS)
  correlation  correlation-id context var + ASGI middleware + httpx propagation
  logging      structured JSON logs carrying service, correlation id and trace ids
  telemetry    OpenTelemetry traces/metrics wiring (OTLP exporter)
  db           SQLAlchemy engine/session bound to the service's own schema
  events       versioned event envelope shared by every publisher/consumer
  outbox       transactional outbox table, relay to SNS, idempotent consumer dedupe
  http         resilient HTTP client: timeouts, retries with backoff, circuit breaker
  health       /healthz and /readyz router
  migrate      forward-only SQL migrations per service schema
  background   outbox relay loop + SQS consumer loop for a service's lifespan
"""

__version__ = "0.1.0"
