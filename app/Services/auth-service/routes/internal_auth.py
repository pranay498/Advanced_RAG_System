
import os
import secrets

from fastapi import APIRouter, Depends, Header, HTTPException

from auth import Principal, principal


router = APIRouter(
    prefix="/internal",
    tags=["Internal Authentication"]
)


def verify_internal_service(x_internal_service_token: str | None = Header(default=None)):

    expected_token = os.getenv("INTERNAL_SERVICE_TOKEN")

    if not expected_token:
        raise HTTPException(
            status_code=503,
            detail="Internal authorization not configured"
        )

    if not x_internal_service_token or not secrets.compare_digest( x_internal_service_token, expected_token):
        raise HTTPException(
            status_code=403,
            detail="Internal service access denied"
        )


@router.get("/authorize")
def authorize( _: None = Depends(verify_internal_service), p: Principal = Depends(principal)):
    
    return {
        "subject": p.subject,
        "organization_id": p.tenant,
        "role": p.role,
        "groups": list(p.groups)
    }
