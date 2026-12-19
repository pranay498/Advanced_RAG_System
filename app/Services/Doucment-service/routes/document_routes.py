from uuid import uuid4
from pathlib import Path
from aws import client
import json
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from config import settings
from db import connection
from security import Principal, require_writer
from uuid import UUID
from botocore.exceptions import ClientError, BotoCoreError


router = APIRouter(
    prefix="/api/documents",
    tags=["Documents"]
)


class UploadRequest(BaseModel):
    filename: str = Field(min_length=1, max_length=255)


@router.post("/upload-url", status_code=201)
def create_upload_url(body: UploadRequest,p: Principal = Depends(require_writer)):
    
    filename = body.filename

    # Basic filename validation
    if (
        filename != Path(filename).name
        or "\\" in filename
        or not filename.lower().endswith(".pdf")
    ):
        raise HTTPException(
            status_code=400,
            detail="Invalid PDF filename"
        )

    document_id = uuid4()

    s3_key = (
        f"organizations/{p.organization_id}/"
        f"documents/{document_id}.pdf"
    )

    s = settings()

    if not s.s3_bucket:
        raise HTTPException(503, "S3 bucket not configured")

    s3 = client("s3")

    try:
        upload_url = s3.generate_presigned_url(
            ClientMethod="put_object",
            Params={
                "Bucket": s.s3_bucket,
                "Key": s3_key,
                "ContentType": "application/pdf"
            },
            ExpiresIn=900
        )

    except Exception:
        raise HTTPException(
            status_code=503,
            detail="Unable to create upload URL"
        )

    with connection() as conn:
        conn.execute(
            """
            INSERT INTO documents (
                id,
                organization_id,
                owner_sub,
                title,
                s3_key,
                allowed_groups,
                status
            )
            VALUES (%s, %s, %s, %s, %s, %s, 'pending')
            """,
            (
                document_id,
                p.organization_id,
                p.subject,
                filename,
                s3_key,
                ["workspace"]
            )
        )

    return {
        "document_id": str(document_id),
        "upload_url": upload_url,
        "expires_in": 900,
        "status": "pending"
    }



@router.post("/{document_id}/complete")
def complete_upload(document_id: UUID, p: Principal = Depends(require_writer)):
    # 1. Find document in Document DB
    with connection() as conn:
        doc = conn.execute(
            """
            SELECT id, s3_key, status, current_version
            FROM documents
            WHERE id = %s
              AND organization_id = %s
              AND owner_sub = %s
            """,
            (
                document_id,
                p.organization_id,
                p.subject
            )
        ).fetchone()

    if not doc:
        raise HTTPException(404, "Document not found")

    if doc["status"] != "pending":
        raise HTTPException(409, "Document is not pending")

    # 2. Verify the PDF exists in S3
    try:
        metadata = client("s3").head_object(
            Bucket=settings().s3_bucket,
            Key=doc["s3_key"]
        )

    except ClientError:
        raise HTTPException(409, "PDF upload not verified")

    except BotoCoreError:
        raise HTTPException(503, "S3 unavailable")

    size = metadata["ContentLength"]

    if size <= 0 or size > settings().max_upload_bytes:
        raise HTTPException(400, "Invalid PDF size")

    # 3. Save ingestion job and outbox event
    #    in one transaction
    with connection() as conn:

        updated = conn.execute(
            """
            UPDATE documents
            SET status = 'processing'
            WHERE id = %s
              AND organization_id = %s
              AND owner_sub = %s
              AND status = 'pending'
            RETURNING id
            """,
            (
                document_id,
                p.organization_id,
                p.subject
            )
        ).fetchone()

        if not updated:
            raise HTTPException(
                409,
                "Document is already being processed"
            )

        conn.execute(
            """
            INSERT INTO ingestion_jobs (
                document_id,
                document_version,
                status
            )
            VALUES (%s, %s, 'pending')
            """,
            (
                document_id,
                doc["current_version"]
            )
        )

        conn.execute(
            """
            INSERT INTO outbox_events (
                aggregate_id,
                event_type,
                payload
            )
            VALUES (%s, %s, %s::jsonb)
            """,
            (
                document_id,
                "document.uploaded",
                json.dumps({
                    "document_id": str(document_id),
                    "organization_id": str(p.organization_id),
                    "version": doc["current_version"],
                    "s3_key": doc["s3_key"]
                })
            )
        )

    return {
        "document_id": str(document_id),
        "status": "processing",
        "message": "Document queued for ingestion"
    }
