from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field, StringConstraints
from typing import Annotated
from app.auth import current_user
from app.db import connection

router = APIRouter(prefix="/api/organizations", tags=["organizations"])

class CreateOrganization(BaseModel):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]

@router.post("", status_code=201)
def create_organization(body: CreateOrganization, subject: str = Depends(current_user)):
    with connection() as conn:
        conn.execute("INSERT INTO users(auth_subject) VALUES (%s) ON CONFLICT DO NOTHING", (subject,))
        org = conn.execute("INSERT INTO organizations(name,created_by) VALUES (%s,%s) RETURNING id,name",
                           (body.name,subject)).fetchone()
        conn.execute("""INSERT INTO organization_members(organization_id,user_id,role,groups)
                        VALUES (%s,%s,'owner',ARRAY['workspace']::text[])""", (org["id"],subject))
    return {**org, "role": "owner"}

@router.get("")
def list_organizations(subject: str = Depends(current_user)):
    with connection() as conn:
        rows = conn.execute("""SELECT o.id,o.name,m.role FROM organizations o
                               JOIN organization_members m ON m.organization_id=o.id
                               WHERE m.user_id=%s AND m.status='active' ORDER BY o.created_at""",
                            (subject,)).fetchall()
    return {"organizations": rows}
