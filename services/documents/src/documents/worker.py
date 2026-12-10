"""documents-worker: consumes document.uploaded from SQS and runs the ingestion pipeline, so uploads
never block the API. Same codebase as the API, separate process (ECS service on AWS)."""
from __future__ import annotations

import asyncio
import logging
import signal
import uuid

from sqlalchemy.orm import Session

from documents.core import DocumentsSettings, Models, Storage, process_document
from documents.main import runtime
from py_common.background import SqsConsumer
from py_common.events import EventEnvelope
from py_common.logging import configure_logging
from py_common.outbox import IdempotentConsumer
from py_common.telemetry import setup_telemetry

log = logging.getLogger("documents-worker")


async def amain() -> None:
    settings = DocumentsSettings(service_name="documents-worker")
    configure_logging(settings.service_name, settings.log_level)
    setup_telemetry(settings)
    if not settings.events_queue:
        raise SystemExit("EVENTS_QUEUE is required for the worker")
    rt = runtime(settings)
    rt.start()                                   # migrations + relay for document.ready / document.failed
    storage, models = Storage(settings), Models(settings)
    await asyncio.to_thread(lambda: models.embedder)

    def handle(_session: Session, event: EventEnvelope) -> None:
        if event.type == "document.uploaded":
            process_document(rt, settings, storage, models, uuid.UUID(event.payload["document_id"]))

    consumer = SqsConsumer(settings.events_queue, IdempotentConsumer(rt.factory, rt.processed), handle,
                           region=settings.aws_region, endpoint_url=settings.aws_endpoint_url, batch=1)
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, rt.background.stop.set)
    log.info("documents-worker consuming", extra={"queue": settings.events_queue})
    await consumer.run(rt.background.stop)
    await rt.stop()


def main() -> None:
    asyncio.run(amain())


if __name__ == "__main__":
    main()
