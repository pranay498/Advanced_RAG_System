"""Document API, mounted only by the Document Service."""
import uuid
from pathlib import Path

from botocore.exceptions import BotoCoreError, ClientError
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app.auth import Principal, principal, require_writer
from app.aws import client
from app.config import settings
from app.db import audit, connection

router = APIRouter(prefix="/api/documents", tags=["Documents"])
ALLOWED_SUFFIXES = {".pdf", ".docx", ".txt", ".md"}


class Upload(BaseModel):
    filename: str = Field(min_length=1, max_length=180)


class CompleteUpload(BaseModel):
    document_id: uuid.UUID


@router.post("/uploads", status_code=201)
def create_upload(body: Upload, p: Principal = Depends(require_writer)):
    suffix = Path(body.filename).suffix.lower()
    if suffix not in ALLOWED_SUFFIXES:
        raise HTTPException(status_code=400, detail="Allowed types: PDF, DOCX, TXT, MD")

    doc_id = uuid.uuid4()
    key = f"tenants/{p.tenant}/incoming/{doc_id}/v1{suffix}"

    # Presign before writing the metadata so an S3 configuration error
    # cannot leave a document pending without an upload URL.
    try:
        url = client("s3").generate_presigned_url(
            "put_object",
            Params={
                "Bucket": settings().s3_bucket,
                "Key": key,
                "ContentType": "application/octet-stream",
            },
            ExpiresIn=300,
        )
    except (BotoCoreError, ClientError) as exc:
        raise HTTPException(status_code=502, detail="Upload service unavailable") from exc

    with connection() as conn:
        conn.execute(
            """
            INSERT INTO documents (
                id, organization_id, title, owner_sub,
                allowed_groups, s3_key, status, current_version
            )
            VALUES (%s, %s, %s, %s, %s, %s, 'pending', 1)
            """,
            (doc_id, p.tenant, body.filename, p.subject, ["workspace"], key),
        )
        audit(conn, p.subject, p.tenant, "upload_requested", {"document_id": str(doc_id)})

    return {
        "document_id": str(doc_id),
        "upload_url": url,
        "headers": {"Content-Type": "application/octet-stream"},
    }


@router.post("/complete")
def complete_upload(body: CompleteUpload, p: Principal = Depends(require_writer)):
    with connection() as conn:
        row = conn.execute(
            """
            SELECT id, s3_key, status
            FROM documents
            WHERE id = %s
              AND organization_id = %s
              AND owner_sub = %s
            """,
            (body.document_id, p.tenant, p.subject),
        ).fetchone()

    if not row:
        raise HTTPException(status_code=404, detail="Document not found")
    if row["status"] == "ready":
        return {"status": "ready"}
    if row["status"] == "processing":
        raise HTTPException(status_code=409, detail="Already processing")
    if row["status"] not in ("pending", "failed"):
        raise HTTPException(status_code=409, detail="Document cannot be ingested")

    try:
        uploaded = client("s3").head_object(
            Bucket=settings().s3_bucket, Key=row["s3_key"]
        )
    except (ClientError, BotoCoreError) as exc:
        raise HTTPException(status_code=400, detail="Uploaded object not verified") from exc

    size = uploaded.get("ContentLength", 0)
    if not 0 < size <= settings().max_upload_bytes:
        raise HTTPException(status_code=400, detail="Invalid uploaded file size")

    # Transitional synchronous ingestion. Replace this call with durable
    # outbox + SQS dispatch when the ingestion service is extracted.
    from worker.ingest import process_s3_key

    try:
        status = process_s3_key(row["s3_key"])
    except Exception as exc:
        raise HTTPException(status_code=502, detail="Ingestion failed") from exc
    return {"status": status}


@router.get("")
def list_documents(p: Principal = Depends(principal)):
    with connection() as conn:
        rows = conn.execute(
            """
            SELECT id, title, status, current_version, created_at, allowed_groups
            FROM documents
            WHERE organization_id = %s
              AND (owner_sub = %s OR allowed_groups && %s::text[])
            ORDER BY created_at DESC
            LIMIT 100
            """,
            (p.tenant, p.subject, list(p.groups)),
        ).fetchall()
    return {"documents": rows}
