def current_user(credentials: HTTPAuthorizationCredentials | None = Depends(bearer)) -> str:
    if credentials is None:
        raise HTTPException(401, "Authentication required", headers={"WWW-Authenticate": "Bearer"})
    return verify_token(credentials.credentials)


def principal(subject: str = Depends(current_user), organization_id: UUID = Header(alias="X-Organization-ID")) -> Principal:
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
