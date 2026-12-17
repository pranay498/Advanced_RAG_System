from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app.auth import current_user
from app.db import connection


router = APIRouter(
    prefix="/api/organizations",
    tags=["Organizations"]
)


class CreateOrganization(BaseModel):
    name: str = Field(min_length=2, max_length=100)


@router.post("", status_code=201)
def create_organization( body: CreateOrganization, user_id: str = Depends(current_user)):

    name = body.name.strip()

    if not name:
        raise HTTPException(
            status_code=400,
            detail="Organization name is required"
        )

    with connection() as conn:

        # 1. Create organization
        organization = conn.execute(
            """
            INSERT INTO organizations (name, created_by)
            VALUES (%s, %s)
            RETURNING id, name
            """,
            (name, user_id)
        ).fetchone()

        # 2. Make creator the owner
        conn.execute(
            """
            INSERT INTO organization_members (
                organization_id,
                user_id,
                role,
                groups,
                status
            )
            VALUES (%s, %s, %s, %s, %s)
            """,
            (
                organization["id"],
                user_id,
                "owner",
                ["workspace"],
                "active"
            )
        )

    return {
        "message": "Organization created successfully",
        "organization_id": organization["id"],
        "name": organization["name"],
        "role": "owner"
    }