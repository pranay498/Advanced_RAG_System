from fastapi import APIRouter, Depends, HTTPException
from datetime import datetime, timezone
from app.auth import current_user, bearer
from fastapi.security import HTTPAuthorizationCredentials
from app.auth import current_user
from app.aws import client
from app.db import connection
from app.repositories.user_repository import UserRepository
from botocore.exceptions import ClientError, BotoCoreError
import secrets
import hashlib
from datetime import datetime, timedelta, timezone
from pydantic import BaseModel, EmailStr
from app.auth import Principal, principal


router = APIRouter(
    prefix="/api/invitations",
    tags=["Invitations"]
)
class CreateInvitation(BaseModel):
    email: EmailStr
    role: str = "member"

user_repository = UserRepository()


@router.get("/pending")
def get_pending_invitations(user_id: str = Depends(current_user)):

    # 1. Get authenticated user's profile
    user = user_repository.get_user(user_id)

    if not user:
        raise HTTPException(
            status_code=404,
            detail="User not found"
        )

    # 2. Check verified email
    if str(user.get("email_verified")).lower() != "true":
        raise HTTPException(
            status_code=403,
            detail="Email verification required"
        )

    email = user.get("email")

    if not email:
        raise HTTPException(
            status_code=403,
            detail="Verified email unavailable"
        )

    # 3. Fetch pending invitations
    with connection() as conn:

        invitations = conn.execute(
            """
            SELECT
                i.id,
                i.organization_id,
                o.name AS organization_name,
                i.role,
                i.expires_at
            FROM organization_invitations i
            JOIN organizations o
                ON o.id = i.organization_id
            WHERE LOWER(i.email) = LOWER(%s)
              AND i.status = 'pending'
              AND i.expires_at > NOW()
            ORDER BY i.created_at DESC
            """,
            (email,)
        ).fetchall()

    return {
        "invitations": invitations
    }

from uuid import UUID

@router.post("/{invitation_id}/accept")
def accept_invitation( invitation_id: UUID, user_id: str = Depends(current_user),credentials: HTTPAuthorizationCredentials = Depends(bearer),):
    # 1. Verify Cognito user & email
    try:
        cognito = client("cognito-idp")
        response = cognito.get_user(AccessToken=credentials.credentials)
    except ClientError:
        raise HTTPException(
            status_code=401,
            detail="Unable to verify Cognito identity",
        ) from None
    except BotoCoreError:
        raise HTTPException(
            status_code=503,
            detail="Authentication service unavailable",
        ) from None

    attributes = {
        item["Name"]: item["Value"]
        for item in response["UserAttributes"]
    }

    email = attributes.get("email", "")
    email_verified = attributes.get("email_verified") == "true"

    if not email or not email_verified:
        raise HTTPException(
            status_code=403,
            detail="Verified email required",
        )

    # 2. Database transaction (required for FOR UPDATE lock)
    with pool.connection() as conn:  # Replace `pool` with your actual DB connection/pool variable
        with conn.transaction():
            # Find invitation and lock it
            invitation = conn.execute(
                """
                SELECT id, organization_id, email, role, status, expires_at
                FROM organization_invitations
                WHERE id = %s
                FOR UPDATE
                """,
                (invitation_id,),
            ).fetchone()

            if not invitation:
                raise HTTPException(
                    status_code=404,
                    detail="Invitation not found",
                )

            # 3. Check invitation status and expiry
            if invitation["status"] != "pending":
                raise HTTPException(
                    status_code=409,
                    detail="Invitation is no longer pending",
                )

            if invitation["expires_at"] <= datetime.now(timezone.utc):
                raise HTTPException(
                    status_code=410,
                    detail="Invitation expired",
                )

            # 4. Verify invited email belongs to current user
            if invitation["email"].strip().casefold() != email.strip().casefold():
                raise HTTPException(
                    status_code=403,
                    detail="Invitation does not belong to this user",
                )

            # 5. Create organization membership
            result = conn.execute(
                """
                INSERT INTO organization_members (
                    organization_id,
                    user_id,
                    role,
                    groups,
                    status
                )
                VALUES (%s, %s, %s, %s, 'active')
                ON CONFLICT (organization_id, user_id)
                DO NOTHING
                """,
                (
                    invitation["organization_id"],
                    user_id,
                    invitation["role"],
                    ["workspace"],
                ),
            )

            if result.rowcount == 0:
                raise HTTPException(
                    status_code=409,
                    detail="User already has an organization membership",
                )

            # 6. Mark invitation accepted
            conn.execute(
                """
                UPDATE organization_invitations
                SET status = 'accepted',
                    accepted_at = NOW()
                WHERE id = %s
                """,
                (invitation_id,),
            )

    return {
        "message": "Invitation accepted successfully",
        "organization_id": invitation["organization_id"],
        "role": invitation["role"],
    }

@router.post("/create", status_code=201)
def create_invitation( body: CreateInvitation,p: Principal = Depends(principal)):

    if p.role not in ("owner", "admin"):
        raise HTTPException(
            status_code=403,
            detail="Only owner or admin can invite members"
        )

    if body.role not in ("member", "viewer"):
        raise HTTPException(
            status_code=400,
            detail="Invalid invitation role"
        )

    token = secrets.token_urlsafe(32)

    token_hash = hashlib.sha256(
        token.encode()
    ).hexdigest()

    expires_at = datetime.now(timezone.utc) + timedelta(hours=48)

    with connection() as conn:

        invitation = conn.execute(
            """
            INSERT INTO organization_invitations (
                organization_id,
                email,
                role,
                token_hash,
                invited_by,
                expires_at
            )
            VALUES (%s, %s, %s, %s, %s, %s)
            RETURNING id
            """,
            (
                p.tenant,
                str(body.email).strip().lower(),
                body.role,
                token_hash,
                p.subject,
                expires_at
            )
        ).fetchone()

    return {
        "message": "Invitation created successfully",
        "invitation_id": str(invitation["id"])
    }