"""Background loops a service runs next to its API: the outbox relay and an SQS consumer.

Both run blocking work (boto3, SQLAlchemy) in worker threads so the event loop stays free, log and
carry on after errors, and stop cleanly when the service shuts down.
"""
from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Awaitable, Callable
from typing import Any

from py_common.events import EventEnvelope
from py_common.outbox import IdempotentConsumer

log = logging.getLogger(__name__)


async def run_periodic(name: str, fn: Callable[[], Any], interval_s: float, stop: asyncio.Event) -> None:
    """Call blocking `fn` every `interval_s` seconds until `stop` is set."""
    while not stop.is_set():
        try:
            await asyncio.to_thread(fn)
        except Exception:
            log.exception("background task failed", extra={"task": name})
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(stop.wait(), timeout=interval_s)


class SqsConsumer:
    """Long-polls one SQS queue; each message body is an EventEnvelope (raw SNS delivery).

    Messages are deleted only after the handler's transaction commits; a failing message becomes
    visible again and moves to the queue's DLQ after maxReceiveCount attempts. Duplicates are
    skipped by `IdempotentConsumer`.
    """

    def __init__(self, queue_name: str, consumer: IdempotentConsumer,
                 handler: Callable[[Any, EventEnvelope], None], *, region: str | None,
                 endpoint_url: str | None, wait_s: int = 10, batch: int = 5) -> None:
        import boto3

        self.sqs = boto3.client("sqs", region_name=region, endpoint_url=endpoint_url)
        self.queue_name, self.consumer, self.handler = queue_name, consumer, handler
        self.wait_s, self.batch = wait_s, batch
        self._url: str | None = None

    def queue_url(self) -> str:
        if self._url is None:
            self._url = str(self.sqs.get_queue_url(QueueName=self.queue_name)["QueueUrl"])
        return self._url

    def poll_once(self) -> int:
        resp = self.sqs.receive_message(QueueUrl=self.queue_url(), MaxNumberOfMessages=self.batch,
                                        WaitTimeSeconds=self.wait_s)
        handled = 0
        for msg in resp.get("Messages", []):
            try:
                self.consumer.handle(msg["Body"], self.handler)
            except Exception:
                log.exception("event handler failed", extra={"queue": self.queue_name})
                continue
            self.sqs.delete_message(QueueUrl=self.queue_url(), ReceiptHandle=msg["ReceiptHandle"])
            handled += 1
        return handled

    async def run(self, stop: asyncio.Event) -> None:
        while not stop.is_set():
            try:
                await asyncio.to_thread(self.poll_once)
            except Exception:
                log.exception("sqs poll failed", extra={"queue": self.queue_name})
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(stop.wait(), timeout=5)


class BackgroundTasks:
    """Owns the stop flag and the tasks; use from a FastAPI lifespan."""

    def __init__(self) -> None:
        self.stop = asyncio.Event()
        self.tasks: list[asyncio.Task[None]] = []

    def start(self, coro: Awaitable[None]) -> None:
        self.tasks.append(asyncio.ensure_future(coro))

    async def shutdown(self) -> None:
        self.stop.set()
        for t in self.tasks:
            t.cancel()
        await asyncio.gather(*self.tasks, return_exceptions=True)
