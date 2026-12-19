
import json
from uuid import uuid4

from aws import client
from config import settings
from db import connection

from worker.job_lease import acquire_lease
from worker.checkpoints import save_checkpoint, load_checkpoint


document_id = uuid4()
organization_id = uuid4()
job_id = uuid4()

s3 = client("s3")
bucket = settings().s3_bucket

stage = "extraction-000001-000010"
artifact_version = "test-extraction-v1"

# Temporary S3 prefix for test artifacts
prefix = (
    f"organizations/{organization_id}/"
    f"documents/{document_id}/"
)

# Sample extraction output
data = {
    "start_page": 1,
    "end_page": 10,
    "total_pages": 30,
    "pages": [
        {
            "page": i,
            "text": f"Sample text from page {i}"
        }
        for i in range(1, 11)
    ]
}


try:

    # 1. Create temporary document and ingestion job
    with connection() as conn:

        conn.execute(
            """
            INSERT INTO documents (
                id,
                organization_id,
                owner_sub,
                title,
                s3_key,
                status
            )
            VALUES (%s, %s, %s, %s, %s, 'processing')
            """,
            (
                document_id,
                organization_id,
                "test-user",
                "checkpoint-test.pdf",
                f"{prefix}original.pdf"
            )
        )

        conn.execute(
            """
            INSERT INTO ingestion_jobs (
                id,
                document_id,
                document_version,
                status
            )
            VALUES (%s, %s, 1, 'pending')
            """,
            (job_id, document_id)
        )

    print("PASS: Test document and job created")

    # 2. Acquire job lease
    token = acquire_lease(job_id)

    assert token is not None

    print("PASS: Job lease acquired")

    # 3. Save checkpoint
    artifact_key = save_checkpoint(
        job_id=job_id,
        organization_id=organization_id,
        document_id=document_id,
        version=1,
        stage=stage,
        data=data,
        artifact_version=artifact_version,
        lease_token=token
    )

    assert artifact_key is not None

    print("PASS: Checkpoint saved")
    print("Artifact key:", artifact_key)

    # 4. Verify checkpoint exists in S3
    response = s3.get_object(
        Bucket=bucket,
        Key=artifact_key
    )

    s3_data = json.loads(
        response["Body"].read()
    )

    assert s3_data == data

    print("PASS: S3 checkpoint data verified")

    # 5. Verify PostgreSQL checkpoint metadata
    with connection() as conn:

        checkpoint = conn.execute(
            """
            SELECT *
            FROM processing_checkpoints
            WHERE job_id = %s
            AND stage = %s
            """,
            (job_id, stage)
        ).fetchone()

    assert checkpoint is not None
    assert checkpoint["status"] == "completed"
    assert checkpoint["artifact_s3_key"] == artifact_key
    assert checkpoint["artifact_version"] == artifact_version
    assert checkpoint["checksum_sha256"]

    print("PASS: PostgreSQL checkpoint metadata verified")

    # 6. Load checkpoint
    loaded_data = load_checkpoint(
        job_id=job_id,
        stage=stage,
        artifact_version=artifact_version
    )

    assert loaded_data == data

    print("PASS: Checkpoint loaded successfully")

    # 7. Missing checkpoint
    missing_data = load_checkpoint(
        job_id=job_id,
        stage="extraction-000011-000020",
        artifact_version=artifact_version
    )

    assert missing_data is None

    print("PASS: Missing checkpoint returns None")

    # 8. Incorrect artifact version
    wrong_version_data = load_checkpoint(
        job_id=job_id,
        stage=stage,
        artifact_version="wrong-version"
    )

    assert wrong_version_data is None

    print("PASS: Incorrect artifact version rejected")

    # 9. Invalid lease token
    invalid_token = uuid4()

    try:

        save_checkpoint(
            job_id=job_id,
            organization_id=organization_id,
            document_id=document_id,
            version=1,
            stage=stage,
            data={"text": "Invalid worker data"},
            artifact_version=artifact_version,
            lease_token=invalid_token
        )

    except RuntimeError as exc:

        print("Lease error:", exc)
        print("PASS: Invalid lease rejected")

    else:

        raise AssertionError(
            "Invalid worker committed checkpoint"
        )

    # 10. Verify original checkpoint is unchanged
    loaded_data = load_checkpoint(
        job_id=job_id,
        stage=stage,
        artifact_version=artifact_version
    )

    assert loaded_data == data

    print("PASS: Original checkpoint remains unchanged")

    # 11. Simulate corrupted S3 artifact
    s3.put_object(
        Bucket=bucket,
        Key=artifact_key,
        Body=json.dumps(
            {"text": "Corrupted checkpoint data"}
        ).encode("utf-8"),
        ContentType="application/json"
    )

    # 12. Check checksum validation
    try:

        load_checkpoint(
            job_id=job_id,
            stage=stage,
            artifact_version=artifact_version
        )

    except ValueError as exc:

        print("Checksum error:", exc)

        assert "checksum" in str(exc).lower()

        print("PASS: Corrupted checkpoint detected")

    else:

        raise AssertionError(
            "Corrupted checkpoint was accepted"
        )

    print("\nALL CHECKPOINT TESTS PASSED")


finally:

    # Delete temporary PostgreSQL records
    with connection() as conn:

        conn.execute(
            """
            DELETE FROM processing_checkpoints
            WHERE job_id = %s
            """,
            (job_id,)
        )

        conn.execute(
            """
            DELETE FROM ingestion_jobs
            WHERE id = %s
            """,
            (job_id,)
        )

        conn.execute(
            """
            DELETE FROM documents
            WHERE id = %s
            """,
            (document_id,)
        )

    # Delete all temporary S3 artifacts
    paginator = s3.get_paginator("list_objects_v2")

    for page in paginator.paginate(
        Bucket=bucket,
        Prefix=prefix
    ):

        for obj in page.get("Contents", []):

            s3.delete_object(
                Bucket=bucket,
                Key=obj["Key"]
            )

    print("Test resources cleaned up")
