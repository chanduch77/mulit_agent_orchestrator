"""Cognito JWT verification (RS256 via the user pool's JWKS)."""
from __future__ import annotations

from typing import Annotated, Any, Protocol

import jwt
from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel

from gateway.settings import GatewaySettings

LOCAL_USER = "local-dev-user"
bearer = HTTPBearer(auto_error=False)


class Principal(BaseModel):
    user_id: str
    claims: dict[str, Any] = {}


class KeyResolver(Protocol):
    def get_signing_key_from_jwt(self, token: str) -> Any: ...


class JwtVerifier:
    def __init__(self, settings: GatewaySettings, keys: KeyResolver | None = None) -> None:
        self.settings = settings
        if keys is None and settings.jwks_url:
            keys = jwt.PyJWKClient(settings.jwks_url, cache_keys=True)
        self.keys = keys

    def verify(self, token: str) -> Principal:
        if self.keys is None:
            raise HTTPException(status.HTTP_500_INTERNAL_SERVER_ERROR, "auth not configured")
        try:
            key = self.keys.get_signing_key_from_jwt(token).key
            claims = jwt.decode(
                token, key, algorithms=["RS256"], issuer=self.settings.cognito_issuer,
                options={"require": ["exp", "iss", "sub"], "verify_aud": False},
            )
        except jwt.PyJWTError as e:
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, "invalid token",
                                headers={"WWW-Authenticate": "Bearer"}) from e
        # Cognito access tokens carry client_id; ID tokens carry aud.
        aud = self.settings.cognito_audience
        if aud and aud not in (claims.get("client_id"), claims.get("aud")):
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, "token audience mismatch")
        if claims.get("token_use") not in (None, "access", "id"):
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, "unexpected token_use")
        return Principal(user_id=str(claims["sub"]), claims=claims)


async def current_principal(
    request: Request,
    creds: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
) -> Principal:
    settings: GatewaySettings = request.app.state.settings
    if settings.auth_disabled:
        return Principal(user_id=LOCAL_USER)
    if creds is None or creds.scheme.lower() != "bearer":
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "missing bearer token",
                            headers={"WWW-Authenticate": "Bearer"})
    verifier: JwtVerifier = request.app.state.verifier
    principal = verifier.verify(creds.credentials)
    request.state.user_id = principal.user_id
    return principal
