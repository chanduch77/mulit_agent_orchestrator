"""The committed event-envelope JSON Schema must match the Pydantic model (regenerate: make contracts)."""
from __future__ import annotations

import json
from pathlib import Path

from py_common.events import EventEnvelope

SCHEMA = Path(__file__).resolve().parents[3] / "contracts" / "events" / "envelope.v1.schema.json"


def test_envelope_schema_matches_contract() -> None:
    committed = json.loads(SCHEMA.read_text())
    committed.pop("$id", None)
    assert committed == EventEnvelope.model_json_schema()
