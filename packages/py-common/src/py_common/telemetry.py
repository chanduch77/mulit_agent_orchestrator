"""OpenTelemetry wiring. Locally exports OTLP to the collector in docker-compose (-> Jaeger);
on AWS the same OTLP endpoint points at the ADOT collector sidecar (-> X-Ray / CloudWatch)."""
from __future__ import annotations

import logging

from fastapi import FastAPI
from opentelemetry import metrics, trace
from opentelemetry.exporter.otlp.proto.http.metric_exporter import OTLPMetricExporter
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
from opentelemetry.instrumentation.httpx import HTTPXClientInstrumentor
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import PeriodicExportingMetricReader
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor

from py_common.settings import ServiceSettings

log = logging.getLogger(__name__)
_configured = False


def setup_telemetry(settings: ServiceSettings, app: FastAPI | None = None) -> None:
    """Install tracer/meter providers and auto-instrument FastAPI + httpx. Safe to call twice."""
    global _configured
    if app is not None and settings.otel_enabled:
        FastAPIInstrumentor.instrument_app(app, excluded_urls="healthz,readyz")
    if _configured or not settings.otel_enabled:
        return
    resource = Resource.create({
        "service.name": settings.service_name,
        "deployment.environment": settings.environment,
    })
    tracer_provider = TracerProvider(resource=resource)
    readers = []
    if settings.otel_exporter_otlp_endpoint:
        base = settings.otel_exporter_otlp_endpoint.rstrip("/")
        tracer_provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(endpoint=f"{base}/v1/traces")))
        readers.append(PeriodicExportingMetricReader(OTLPMetricExporter(endpoint=f"{base}/v1/metrics")))
        log.info("telemetry exporting", extra={"otlp_endpoint": base})
    trace.set_tracer_provider(tracer_provider)
    metrics.set_meter_provider(MeterProvider(resource=resource, metric_readers=readers))
    HTTPXClientInstrumentor().instrument()  # type: ignore[no-untyped-call]
    _configured = True
