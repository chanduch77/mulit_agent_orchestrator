# contracts

- `openapi/<service>.v<N>.json` - generated from each service (`make contracts`); CI fails if stale
- `events/envelope.v1.schema.json` - the envelope every SNS/SQS event uses

Breaking changes need a new version file (v2); never change a published version incompatibly.
