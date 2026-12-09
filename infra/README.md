# infra

- `postgres/init/` - local schemas + one DB user per service (CDK creates the same on RDS in phase 6)
- `localstack/init/` - SNS topics, SQS queues + dead-letter queues, subscriptions
- `otel/collector.yaml` - local OpenTelemetry collector -> Jaeger
- `cdk/` - AWS CDK (Python) stacks, phase 6
