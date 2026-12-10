"""Service configuration from environment variables (no per-environment branches in code)."""
from __future__ import annotations

import json
from functools import cached_property
from typing import Any, Literal
from urllib.parse import quote

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class ServiceSettings(BaseSettings):
    """Base settings every service extends.

    Database credentials come from exactly one place:
      * DATABASE_URL  - local development (.env / docker-compose)
      * DB_SECRET_ARN - AWS: an RDS secret in Secrets Manager (username/password/host/port/dbname);
                        TLS is enforced with sslmode=require.
    """

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    service_name: str = Field(default="unknown-service")
    environment: Literal["local", "dev", "prod", "test"] = "local"
    log_level: str = "INFO"

    database_url: SecretStr | None = None
    db_secret_arn: str | None = None
    db_schema: str | None = None
    aws_region: str | None = None
    aws_endpoint_url: str | None = None          # LocalStack locally; unset on AWS
    sns_topic_arn_prefix: str | None = None      # e.g. arn:aws:sns:<region>:<account>:  (+ event type)
    outbox_relay_interval_s: float = 2.0

    redis_url: str | None = None

    otel_exporter_otlp_endpoint: str | None = None
    otel_enabled: bool = True

    @cached_property
    def resolved_database_url(self) -> str | None:
        """SQLAlchemy URL (psycopg 3 driver), or None if the service has no database."""
        if self.database_url is not None:
            url = self.database_url.get_secret_value()
            return url.replace("postgresql://", "postgresql+psycopg://", 1)
        if self.db_secret_arn:
            return url_from_secret(fetch_secret(self.db_secret_arn, self.aws_region))
        return None


def fetch_secret(arn: str, region: str | None) -> dict[str, Any]:
    """Read a JSON secret from AWS Secrets Manager (boto3 is an optional dependency)."""
    import boto3

    client = boto3.client("secretsmanager", region_name=region)
    value = client.get_secret_value(SecretId=arn)["SecretString"]
    data: dict[str, Any] = json.loads(value)
    return data


def url_from_secret(secret: dict[str, Any]) -> str:
    """Build a TLS-enforcing SQLAlchemy URL from an RDS-format secret."""
    user = quote(str(secret["username"]), safe="")
    password = quote(str(secret["password"]), safe="")
    host = secret["host"]
    port = secret.get("port", 5432)
    dbname = secret.get("dbname", "postgres")
    return f"postgresql+psycopg://{user}:{password}@{host}:{port}/{dbname}?sslmode=require"
