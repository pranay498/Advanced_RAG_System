import io
import logging
from uuid import UUID
from pypdf import PdfReader
from pypdf.errors import PdfReadError
from aws import client
from config import settings
from db import connection
from worker.job_lease import ( assert_lease,renew_lease )
from worker.checkpoints import (load_checkpoint,save_checkpoint)


logger = logging.getLogger(__name__)

BATCH_SIZE = 10

EXTRACTION_VERSION = "pypdf-extraction-v2-batch10"


def extract_document(job_id: UUID, lease_token: UUID):

    # 1. Verify ownership and get document information
    with connection() as conn:

        assert_lease(conn, job_id, lease_token)

        job = conn.execute(
            """
            SELECT
                j.id,
                j.document_version,
                d.id AS document_id,
                d.organization_id,
                d.s3_key

            FROM ingestion_jobs j

            JOIN documents d
              ON d.id = j.document_id

            WHERE j.id = %s
              AND j.document_version = d.current_version
              AND d.status = 'processing'
            """,
            (job_id,)
        ).fetchone()

    if not job:
        raise ValueError("Ingestion job not found")

    s = settings()
    s3 = client("s3")

    # 2. Check original PDF size
    metadata = s3.head_object(
        Bucket=s.s3_bucket,
        Key=job["s3_key"]
    )

    file_size = metadata["ContentLength"]

    if file_size <= 0 or file_size > s.max_upload_bytes:
        raise ValueError("Invalid PDF size")

    # 3. Download original PDF
    response = s3.get_object(
        Bucket=s.s3_bucket,
        Key=job["s3_key"]
    )

    try:
        pdf_bytes = response["Body"].read(
            s.max_upload_bytes + 1
        )
    finally:
        response["Body"].close()

    if not pdf_bytes or len(pdf_bytes) > s.max_upload_bytes:
        raise ValueError("PDF exceeds allowed size")

    # 4. Create PDF reader
    try:
        reader = PdfReader(io.BytesIO(pdf_bytes))

        if reader.is_encrypted:
            raise ValueError(
                "Password-protected PDFs are not supported"
            )

        total_pages = len(reader.pages)

    except PdfReadError as exc:
        raise ValueError("Invalid PDF") from exc

    logger.info(
        "Starting extraction: document=%s pages=%s",
        job["document_id"],
        total_pages
    )

    # 5. Process 10 pages per batch
    for start in range(0, total_pages, BATCH_SIZE):

        end = min(start + BATCH_SIZE, total_pages)

        stage = (
            f"extraction-{start + 1:06d}-{end:06d}"
        )

        # Ensure this worker still owns the job
        if not renew_lease(job_id, lease_token):
            raise RuntimeError("Job lease lost")

        # 6. Try to reuse existing batch
        checkpoint = load_checkpoint(
            job_id=job_id,
            stage=stage,
            artifact_version=EXTRACTION_VERSION
        )

        if checkpoint is not None:

            logger.info(
                "Reusing extraction pages %s-%s",
                start + 1,
                end
            )

            yield checkpoint
            continue

        # 7. Extract only the current batch
        pages = []

        for index in range(start, end):

            text = reader.pages[index].extract_text() or ""

            pages.append({
                "page": index + 1,
                "text": text
            })

        extracted_batch = {
            "start_page": start + 1,
            "end_page": end,
            "total_pages": total_pages,
            "pages": pages
        }

        # 8. Renew ownership before saving
        if not renew_lease(job_id, lease_token):
            raise RuntimeError("Job lease lost")

        # 9. Save immutable S3 snapshot + DB checkpoint
        save_checkpoint(
            job_id=job_id,
            organization_id=job["organization_id"],
            document_id=job["document_id"],
            version=job["document_version"],
            stage=stage,
            data=extracted_batch,
            artifact_version=EXTRACTION_VERSION,
            lease_token=lease_token
        )

        logger.info(
            "Saved extraction pages %s-%s",
            start + 1,
            end
        )

        # 10. Send current batch to next processing stage
        yield extracted_batch

    logger.info(
        "Extraction finished for document %s",
        job["document_id"]
    )
