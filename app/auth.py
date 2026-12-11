"""Cognito access-token verification and database-backed tenant authorization."""
from dataclasses import dataclass
from functools import lru_cache
from uuid import UUID

import jwt
from fastapi import Depends, Header, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from app.config import settings
from app.db import connection

bearer = HTTPBearer(auto_error=False)

@dataclass(frozen=True)
class Principal:
    subject: str
    tenant: str
    groups: tuple[str, ...]
    role: str

    @property
    def admin(self) -> bool:
        return self.role in ("owner", "admin")

@lru_cache(maxsize=4)
def jwks_client(issuer: str):
    return jwt.PyJWKClient(issuer + "/.well-known/jwks.json", timeout=5, lifespan=300)

def verify_token(token: str) -> str:
    s = settings()
    if not s.cognito_user_pool_id or not s.cognito_client_id:
        raise HTTPException(503, "Authentication is not configured")
    issuer = f"https://cognito-idp.{s.cognito_region}.amazonaws.com/{s.cognito_user_pool_id}"
    try:
        key = jwks_client(issuer).get_signing_key_from_jwt(token)
        claims = jwt.decode(token, key.key, algorithms=["RS256"], issuer=issuer,
                            options={"require": ["exp", "iat", "iss", "sub", "token_use", "client_id"],
                                     "verify_aud": False})
        if (claims["token_use"] != "access" or claims["client_id"] != s.cognito_client_id
                or not isinstance(claims["sub"], str) or not claims["sub"]):
            raise jwt.InvalidTokenError("Unexpected token claims")
        # This API currently uses unbound access tokens from its dedicated app client.
        if "aud" in claims:
            raise jwt.InvalidTokenError("Unexpected resource audience")
        return claims["sub"]
    except jwt.PyJWKClientConnectionError:
        raise HTTPException(503, "Authentication service unavailable") from None
    except (jwt.PyJWTError, ValueError, TypeError):
        raise HTTPException(401, "Invalid access token", headers={"WWW-Authenticate": "Bearer"}) from None

def current_user(credentials: HTTPAuthorizationCredentials | None = Depends(bearer)) -> str:
    if credentials is None:
        raise HTTPException(401, "Authentication required", headers={"WWW-Authenticate": "Bearer"})
    return verify_token(credentials.credentials)

def principal(subject: str = Depends(current_user),
              organization_id: UUID = Header(alias="X-Organization-ID")) -> Principal:
    with connection() as conn:
        row = conn.execute(
            """SELECT role, groups FROM organization_members
               WHERE organization_id=%s AND user_id=%s AND status='active'""",
            (organization_id, subject)).fetchone()
    if not row:
        raise HTTPException(403, "Organization access denied")
    return Principal(subject, str(organization_id), tuple(row["groups"]), row["role"])

def require_writer(p: Principal = Depends(principal)) -> Principal:
    if p.role not in ("owner", "admin", "member"):
        raise HTTPException(403, "Write permission required")
    return p
