
import hashlib
import json
import re
from uuid import UUID, uuid4

from botocore.exceptions import ClientError

from aws import client
from config import settings
from db import connection
from worker.job_lease import assert_lease


STAGES = (
    "extraction",
    "chunking",
    "embedding"
)


def valid_stage(stage):
    if stage in STAGES:
        return True

    return bool(
        re.fullmatch(
            r"(extraction|chunking)-\d{6}-\d{6}",
            stage
        )
    )


def calculate_checksum(content: bytes):
    return hashlib.sha256(content).hexdigest()


def save_checkpoint(
    job_id: UUID,
    organization_id: UUID,
    document_id: UUID,
    version: int,
    stage: str,
    data,
    artifact_version: str,
    lease_token: UUID,
    processed_units=None,
    total_units=None
):
    if not valid_stage(stage):
        raise ValueError("Invalid checkpoint stage")

    if version < 1 or not artifact_version:
        raise ValueError("Invalid artifact version")

    if (processed_units is None) != (total_units is None):
        raise ValueError("Both progress values are required")

    if processed_units is not None:
        if not (
            isinstance(processed_units, int)
            and isinstance(total_units, int)
            and 0 <= processed_units <= total_units
            and total_units > 0
        ):
            raise ValueError("Invalid progress values")

    # 1. Serialize stage output
    content = json.dumps(
        data,
        sort_keys=True,
        separators=(",", ":")
    ).encode("utf-8")

    # 2. Calculate checksum
    checksum = calculate_checksum(content)

    # 3. Unique immutable S3 key
    snapshot_id = uuid4().hex

    s3_key = (
        f"organizations/{organization_id}/"
        f"documents/{document_id}/v{version}/"
        f"snapshots/{stage}/{snapshot_id}.json"
    )

    # 4. Save output in S3
    client("s3").put_object(
        Bucket=settings().s3_bucket,
        Key=s3_key,
        Body=content,
        ContentType="application/json",
        IfNoneMatch="*"
    )

    # 5. PostgreSQL transaction
    with connection() as conn:

        assert_lease(conn, job_id, lease_token)

        # Save checkpoint metadata
        conn.execute(
            """
            INSERT INTO processing_checkpoints (
                job_id,
                stage,
                status,
                artifact_s3_key,
                artifact_version,
                checksum_sha256,
                completed_at
            )
            VALUES (
                %s, %s, 'completed',
                %s, %s, %s, NOW()
            )

            ON CONFLICT (job_id, stage)
            DO UPDATE SET
                status = 'completed',
                artifact_s3_key = EXCLUDED.artifact_s3_key,
                artifact_version = EXCLUDED.artifact_version,
                checksum_sha256 = EXCLUDED.checksum_sha256,
                completed_at = NOW()
            """,
            (
                job_id,
                stage,
                s3_key,
                artifact_version,
                checksum
            )
        )

        # 6. Update ingestion job progress
        if processed_units is not None:

            current_stage = stage.split("-")[0]

            conn.execute(
                """
                UPDATE ingestion_jobs
                SET current_stage = %s,
                    processed_units = CASE
                        WHEN current_stage = %s
                        THEN GREATEST(processed_units, %s)
                        ELSE %s
                    END,
                    total_units = %s,
                    updated_at = NOW()

                WHERE id = %s
                  AND lease_token = %s
                  AND status = 'processing'
                """,
                (
                    current_stage,
                    current_stage,
                    processed_units,
                    processed_units,
                    total_units,
                    job_id,
                    lease_token
                )
            )

    return s3_key


def load_checkpoint(
    job_id: UUID,
    stage: str,
    artifact_version: str
):
    if not valid_stage(stage):
        raise ValueError("Invalid checkpoint stage")

    # 1. Find completed checkpoint
    with connection() as conn:

        checkpoint = conn.execute(
            """
            SELECT
                artifact_s3_key,
                artifact_version,
                checksum_sha256
            FROM processing_checkpoints
            WHERE job_id = %s
              AND stage = %s
              AND status = 'completed'
            """,
            (job_id, stage)
        ).fetchone()

    if not checkpoint:
        return None

    # 2. Check artifact compatibility
    if checkpoint["artifact_version"] != artifact_version:
        return None

    s3_key = checkpoint["artifact_s3_key"]
    expected_checksum = checkpoint["checksum_sha256"]

    if not s3_key or not expected_checksum:
        return None

    # 3. Download snapshot
    try:
        response = client("s3").get_object(
            Bucket=settings().s3_bucket,
            Key=s3_key
        )

    except ClientError as exc:
        code = exc.response.get("Error", {}).get("Code")

        if code in ("NoSuchKey", "404", "NotFound"):
            return None

        raise

    try:
        content = response["Body"].read()
    finally:
        response["Body"].close()

    # 4. Verify checksum
    actual_checksum = calculate_checksum(content)

    if actual_checksum != expected_checksum:
        raise ValueError(
            f"Checkpoint checksum mismatch: {stage}"
        )

    # 5. Return original output
    return json.loads(content.decode("utf-8"))
