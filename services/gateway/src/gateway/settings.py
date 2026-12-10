from __future__ import annotations

from pydantic import Field, model_validator

from py_common.settings import ServiceSettings


class GatewaySettings(ServiceSettings):
    service_name: str = "gateway"

    # Auth: Cognito User Pool JWTs. AUTH_DISABLED is only honoured when ENVIRONMENT=local/test.
    auth_disabled: bool = False
    cognito_issuer: str | None = None          # https://cognito-idp.<region>.amazonaws.com/<pool id>
    cognito_audience: str | None = None        # app client id

    # Fixed-window rate limit per user (or client IP when unauthenticated)
    rate_limit_per_minute: int = Field(default=120, ge=1)

    cors_origins: list[str] = Field(default_factory=lambda: ["http://localhost:3000"])

    # downstream services (docker-compose service names locally; Cloud Map names on AWS)
    agent_url: str = "http://agent:8006"
    documents_url: str = "http://documents:8005"
    market_data_url: str = "http://market-data:8001"
    fundamentals_url: str = "http://fundamentals:8002"
    analytics_url: str = "http://analytics:8003"

    @model_validator(mode="after")
    def _auth_guard(self) -> GatewaySettings:
        if self.auth_disabled and self.environment not in ("local", "test"):
            raise ValueError("AUTH_DISABLED is only allowed when ENVIRONMENT is local or test")
        if not self.auth_disabled and not self.cognito_issuer:
            raise ValueError("COGNITO_ISSUER is required unless AUTH_DISABLED=true (local only)")
        return self

    @property
    def jwks_url(self) -> str | None:
        return f"{self.cognito_issuer.rstrip('/')}/.well-known/jwks.json" if self.cognito_issuer else None
