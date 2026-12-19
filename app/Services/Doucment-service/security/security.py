
import os
from dataclasses import dataclass
from uuid import UUID

import jwt
from fastapi import Depends, Header, HTTPException


@dataclass(frozen=True)
class Principal:
    subject: str
    organization_id: UUID
    role: str
    groups: tuple[str, ...]


def principal(x_internal_identity: str | None = Header(default=None)) -> Principal:

    if not x_internal_identity:
        raise HTTPException(
            status_code=401,
            detail="Internal identity required"
        )

    secret = os.getenv("INTERNAL_JWT_SECRET")

    if not secret:
        raise HTTPException(
            status_code=503,
            detail="Internal authentication not configured"
        )

    try:
        claims = jwt.decode(
            x_internal_identity,
            secret,
            algorithms=["HS256"],
            issuer="atlas-api-gateway",
            audience="atlas-document-service",
            options={
                "require": [
                    "sub",
                    "organization_id",
                    "role",
                    "groups",
                    "iss",
                    "aud",
                    "iat",
                    "exp"
                ]
            }
        )

        subject = claims["sub"]
        organization_id = UUID(claims["organization_id"])
        role = claims["role"]
        groups = claims["groups"]

        if not isinstance(subject, str) or not subject:
            raise ValueError("Invalid subject")

        if role not in ("owner", "admin", "member", "viewer"):
            raise ValueError("Invalid role")

        if not isinstance(groups, list):
            raise ValueError("Invalid groups")

        if not all(isinstance(g, str) for g in groups):
            raise ValueError("Invalid groups")

    except (jwt.PyJWTError, ValueError, TypeError, KeyError):
        raise HTTPException(
            status_code=401,
            detail="Invalid internal identity"
        )

    return Principal(
        subject=subject,
        organization_id=organization_id,
        role=role,
        groups=tuple(groups)
    )


def require_writer(p: Principal = Depends(principal)) -> Principal:

    if p.role not in ("owner", "admin", "member"):
        raise HTTPException(
            status_code=403,
            detail="Write permission required"
        )

    return p
