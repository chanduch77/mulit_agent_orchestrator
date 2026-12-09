"""Event envelope shared by every service (contract: contracts/events/envelope.v1.schema.json)."""
from __future__ import annotations

import re
import uuid
from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator

from py_common.correlation import ensure_correlation_id

_TYPE_RE = re.compile(r"^[a-z]+(\.[a-z_]+)+$")


class EventEnvelope(BaseModel):
    """Every event on SNS/SQS has this shape. `type` is e.g. 'prices.updated'; `version` bumps on
    breaking payload changes (consumers must ignore versions they don't understand)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    id: uuid.UUID = Field(default_factory=uuid.uuid4)
    type: str
    version: int = Field(default=1, ge=1)
    source: str
    occurred_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    correlation_id: str = Field(default_factory=ensure_correlation_id)
    payload: dict[str, Any]

    @field_validator("type")
    @classmethod
    def _dotted(cls, v: str) -> str:
        if not _TYPE_RE.match(v):
            raise ValueError("event type must look like 'domain.action'")
        return v
