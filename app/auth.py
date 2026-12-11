"""Cognito access-token authentication and organization-scoped authorization."""
from dataclasses import dataclass
from functools import lru_cache
from uuid import UUID

import jwt
from jwt import PyJWKClient
from fastapi import Depends, Header, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.config import settings
from app.db import connection

bearer = HTTPBearer(auto_error=False)


@dataclass(frozen=True)
class Identity:
    subject: str


@dataclass(frozen=True)
class Principal:
    subject: str
    tenant: str
    groups: tuple[str, ...] = ()
    admin: bool = False
    role: str = "viewer"


def _issuer() -> str:
    s = settings()
    if not s.cognito_user_pool_id or not s.cognito_app_client_id:
        raise RuntimeError("Cognito user pool and app client must be configured")
    if not s.cognito_user_pool_id.startswith(s.aws_region + "_"):
        raise RuntimeError("Cognito user pool region must match AWS_REGION")
    return f"https://cognito-idp.{s.aws_region}.amazonaws.com/{s.cognito_user_pool_id}"


@lru_cache(maxsize=8)
def _jwks_client(issuer: str) -> PyJWKClient:
    return PyJWKClient(f"{issuer}/.well-known/jwks.json", cache_jwk_set=True, lifespan=300)


def verify_access_token(token: str) -> Identity:
    """Verify RS256 signature, expiration, issuer, token type, and app client."""
    issuer = _issuer()
    try:
        key = _jwks_client(issuer).get_signing_key_from_jwt(token).key
        claims = jwt.decode(
            token,
            key,
            algorithms=["RS256"],
            issuer=issuer,
            options={"verify_aud": False, "require": ["exp", "iat", "iss", "sub", "token_use", "client_id"]},
            leeway=30,
        )
        if claims.get("token_use") != "access":
            raise jwt.InvalidTokenError("Expected access token")
        if claims.get("client_id") != settings().cognito_app_client_id:
            raise jwt.InvalidTokenError("Unexpected Cognito app client")
        subject = claims.get("sub")
        if not isinstance(subject, str) or not subject.strip():
            raise jwt.InvalidTokenError("Missing user subject")
        return Identity(subject=subject)
    except (jwt.PyJWTError, ValueError) as exc:
        raise HTTPException(status_code=401, detail="Invalid or expired access token", headers={"WWW-Authenticate": "Bearer"}) from exc
    except Exception as exc:
        # Key fetching failures must not bypass authentication.
        raise HTTPException(status_code=503, detail="Authentication verification unavailable") from exc


def identity(credentials: HTTPAuthorizationCredentials | None = Depends(bearer)) -> Identity:
    if credentials is None:
        raise HTTPException(status_code=401, detail="Bearer access token required", headers={"WWW-Authenticate": "Bearer"})
    return verify_access_token(credentials.credentials)


def principal(
    user: Identity = Depends(identity),
    x_organization_id: str | None = Header(default=None, alias="X-Organization-ID"),
) -> Principal:
    if not x_organization_id:
        raise HTTPException(status_code=400, detail="X-Organization-ID header required")
    try:
        organization_id = str(UUID(x_organization_id))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Invalid organization ID") from exc

    with connection() as conn:
        row = conn.execute(
            """SELECT m.role
               FROM organization_members m
               JOIN organizations o ON o.id = m.organization_id
               WHERE m.organization_id = %s AND m.user_sub = %s
                 AND m.status = 'active' AND o.status = 'active'""",
            (organization_id, user.subject),
        ).fetchone()
    if not row:
        raise HTTPException(status_code=403, detail="Not an active member of this organization")

    role = row["role"]
    return Principal(
        subject=user.subject,
        tenant=organization_id,
        groups=(),
        admin=role in ("owner", "admin"),
        role=role,
    )


def require_role(*allowed: str):
    def dependency(p: Principal = Depends(principal)) -> Principal:
        if p.role not in allowed:
            raise HTTPException(status_code=403, detail="Insufficient organization role")
        return p
    return dependency
