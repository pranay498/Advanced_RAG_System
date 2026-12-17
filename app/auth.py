"""Cognito access-token verification and database-backed tenant authorization."""
from functools import lru_cache
from uuid import UUID
from app.demo_context import Principal
import jwt
from fastapi import Cookie, Depends, Header, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from app.config import settings
from app.db import connection
from app.repositories.session_repository import SessionRepository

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
    return jwt.PyJWKClient(
        issuer + "/.well-known/jwks.json",
        timeout=5,
        lifespan=300
    )

#yeh sirf id verify karta haine
def verify_id_token(token: str) -> dict:

    s = settings()

    if not s.cognito_user_pool_id or not s.cognito_app_client_id:
        raise HTTPException(
            503,
            "Authentication is not configured"
        )

    issuer = (
        f"https://cognito-idp.{s.aws_region}.amazonaws.com/"
        f"{s.cognito_user_pool_id}"
    )

    try:
        key = jwks_client(issuer).get_signing_key_from_jwt(token)

        claims = jwt.decode(
            token,
            key.key,
            algorithms=["RS256"],
            issuer=issuer,
            audience=s.cognito_app_client_id,
            options={
                "require": [
                    "exp",
                    "iat",
                    "iss",
                    "sub",
                    "aud",
                    "token_use"
                ]
            }
        )

        if claims["token_use"] != "id":
            raise jwt.InvalidTokenError("Unexpected token type")

        if not isinstance(claims["sub"], str) or not claims["sub"]:
            raise jwt.InvalidTokenError("Invalid subject")

        return claims

    except jwt.PyJWKClientConnectionError:
        raise HTTPException(
            status_code=503,
            detail="Authentication service unavailable"
        ) from None

    except (jwt.PyJWTError, ValueError, TypeError):
        raise HTTPException(
            status_code=401,
            detail="Invalid ID token"
        ) from None

    
#yeh sirf token verify karta hai 
#aur token ke andar se user ka sub return karta hai
def verify_token_claims(token: str) -> str:

    s = settings()

    if not s.cognito_user_pool_id or not s.cognito_app_client_id:
        raise HTTPException(503, "Authentication is not configured")

    issuer = (
        f"https://cognito-idp.{s.aws_region}.amazonaws.com/"
        f"{s.cognito_user_pool_id}"
    )

    try:
        key = jwks_client(issuer).get_signing_key_from_jwt(token)

        claims = jwt.decode(
            token,
            key.key,
            algorithms=["RS256"],
            issuer=issuer,
            options={
                "require": [
                    "exp",
                    "iat",
                    "iss",
                    "sub",
                    "token_use",
                    "client_id"
                ],
                "verify_aud": False
            }
        )

        if claims["token_use"] != "access":
            raise jwt.InvalidTokenError("Invalid token type")

        if claims["client_id"] != s.cognito_app_client_id:
            raise jwt.InvalidTokenError("Invalid client ID")

        if not isinstance(claims["sub"], str) or not claims["sub"]:
            raise jwt.InvalidTokenError("Invalid user ID")

        if "aud" in claims:
            raise jwt.InvalidTokenError("Unexpected resource audience")

        return claims

    except jwt.PyJWKClientConnectionError:
        raise HTTPException(
            status_code=503,
            detail="Authentication service unavailable"
        ) from None

    except (jwt.PyJWTError, ValueError, TypeError):
        raise HTTPException(
            status_code=401,
            detail="Invalid access token",
            headers={"WWW-Authenticate": "Bearer"}
        ) from None

    
#this is main token verification function which will verify the token and return the user sub
def verify_token(token: str) -> str:

    claims = verify_token_claims(token)

    return claims["sub"]


def current_user(credentials: HTTPAuthorizationCredentials | None = Depends(bearer),session_id: str | None = Cookie(default=None)) -> str:

    if credentials is None:
        raise HTTPException(
            status_code=401,
            detail="Authentication required"
        )

    if not session_id:
        raise HTTPException(
            status_code=401,
            detail="Session required"
        )

    claims = verify_token_claims(credentials.credentials)

    user_id = claims["sub"]
    origin_jti = claims.get("origin_jti")

    if not origin_jti:
        raise HTTPException(
            status_code=401,
            detail="Invalid session token"
        )

    session_repository = SessionRepository()

    is_valid = session_repository.validate_session(
        session_id,
        user_id,
        origin_jti
    )

    if not is_valid:
        raise HTTPException(
            status_code=401,
            detail="Invalid or expired session"
        )

    return user_id

def principal(subject: str = Depends(current_user),organization_id: UUID = Header(alias="X-Organization-ID")) -> Principal:

    with connection() as conn:
        row = conn.execute(
            """
            SELECT role, groups
            FROM organization_members
            WHERE organization_id = %s
              AND user_id = %s
              AND status = 'active'
            """,
            (organization_id, subject)
        ).fetchone()

    if not row:
        raise HTTPException(
            status_code=403,
            detail="Organization access denied"
        )

    return Principal(
        subject=subject,
        tenant=str(organization_id),
        groups=tuple(row["groups"] or []),
        role=row["role"]
    )

def require_writer(
    p: Principal = Depends(principal)
) -> Principal:

    if p.role not in ("owner", "admin", "member"):
        raise HTTPException(
            status_code=403,
            detail="Write permission required"
        )

    return p
