"""Regenerate contracts/ from the code (`make contracts`). CI fails if the committed files differ,
so every API/event change is visible in review. Breaking changes need a new version file."""
from __future__ import annotations

import json
from pathlib import Path

import fakeredis

from gateway.main import create_app
from gateway.settings import GatewaySettings
from py_common.events import EventEnvelope

ROOT = Path(__file__).resolve().parents[1]


def _write(path: Path, data: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n")
    print(f"wrote {path.relative_to(ROOT)}")


def main() -> None:
    app = create_app(GatewaySettings(environment="test", auth_disabled=True, otel_enabled=False),
                     redis=fakeredis.FakeAsyncRedis())
    _write(ROOT / "contracts/openapi/gateway.v1.json", app.openapi())
    schema = EventEnvelope.model_json_schema()
    schema["$id"] = "https://contracts.local/events/envelope.v1.schema.json"
    _write(ROOT / "contracts/events/envelope.v1.schema.json", schema)


if __name__ == "__main__":
    main()
