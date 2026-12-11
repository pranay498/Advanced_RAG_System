"""Organization bootstrap, discovery, and membership endpoints."""
import re
import uuid
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from psycopg.errors import UniqueViolation

from app.auth import Identity, Principal, identity, principal, require_role
from app.db import connection, audit

router = APIRouter(prefix="/api/organizations", tags=["organizations"])


class CreateOrganization(BaseModel):
    name: str = Field(min_length=2, max_length=100)
    slug: str = Field(min_length=3, max_length=48, pattern=r"^[a-z0-9]+(?:-[a-z0-9]+)*$")


@router.post("", status_code=201)
def create_organization(body: CreateOrganization, user: Identity = Depends(identity)):
    org_id = str(uuid.uuid4())
    try:
        with connection() as conn:
            conn.execute(
                "INSERT INTO organizations (id, name, slug, created_by) VALUES (%s, %s, %s, %s)",
                (org_id, body.name.strip(), body.slug, user.subject),
            )
            conn.execute(
                """INSERT INTO organization_members (organization_id, user_sub, role, status)
                   VALUES (%s, %s, 'owner', 'active')""",
                (org_id, user.subject),
            )
            audit(conn, user.subject, org_id, "organization_created", {"slug": body.slug})
    except UniqueViolation as exc:
        raise HTTPException(status_code=409, detail="Organization slug already exists") from exc
    return {"id": org_id, "name": body.name.strip(), "slug": body.slug, "role": "owner"}


@router.get("")
def list_organizations(user: Identity = Depends(identity)):
    with connection() as conn:
        rows = conn.execute(
            """SELECT o.id, o.name, o.slug, m.role
               FROM organizations o
               JOIN organization_members m ON m.organization_id = o.id
               WHERE m.user_sub = %s AND m.status = 'active' AND o.status = 'active'
               ORDER BY o.created_at""",
            (user.subject,),
        ).fetchall()
    return {"organizations": rows}


@router.get("/current")
def current_organization(p: Principal = Depends(principal)):
    return {"organization_id": p.tenant, "role": p.role, "subject": p.subject}


@router.get("/members")
def members(p: Principal = Depends(require_role("owner", "admin"))):
    with connection() as conn:
        rows = conn.execute(
            """SELECT user_sub, role, status, joined_at
               FROM organization_members
               WHERE organization_id = %s
               ORDER BY joined_at""",
            (p.tenant,),
        ).fetchall()
    return {"members": rows}
