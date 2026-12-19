
import os
import socket
from uuid import uuid4

from db import connection


WORKER_ID = f"{socket.gethostname()}:{os.getpid()}:{uuid4().hex[:8]}"

LEASE_SECONDS = 300


def acquire_lease(job_id):

    token = uuid4()

    with connection() as conn:

        job = conn.execute(
            """
            UPDATE ingestion_jobs

            SET lease_owner = %s,
                lease_token = %s,
                lease_expires_at = NOW() +
                    (%s * INTERVAL '1 second'),
                status = 'processing',
                attempts = attempts + 1,
                updated_at = NOW()

            WHERE id = %s
              AND status IN ('pending', 'processing')
              AND (
                    lease_expires_at IS NULL
                    OR lease_expires_at <= NOW()
              )

            RETURNING id
            """,
            (
                WORKER_ID,
                token,
                LEASE_SECONDS,
                job_id
            )
        ).fetchone()

    if not job:
        return None

    return token


def renew_lease(job_id, token):

    with connection() as conn:

        result = conn.execute(
            """
            UPDATE ingestion_jobs

            SET lease_expires_at = NOW() +
                    (%s * INTERVAL '1 second'),
                updated_at = NOW()

            WHERE id = %s
              AND lease_owner = %s
              AND lease_token = %s
              AND lease_expires_at > NOW()
              AND status = 'processing'

            RETURNING id
            """,
            (
                LEASE_SECONDS,
                job_id,
                WORKER_ID,
                token
            )
        ).fetchone()

    return result is not None


def assert_lease(conn, job_id, token):

    # Call inside the SAME database transaction
    # as the protected checkpoint/job update.

    job = conn.execute(
        """
        SELECT id
        FROM ingestion_jobs

        WHERE id = %s
          AND lease_owner = %s
          AND lease_token = %s
          AND lease_expires_at > NOW()
          AND status = 'processing'

        FOR UPDATE
        """,
        (job_id, WORKER_ID, token)
    ).fetchone()

    if not job:
        raise RuntimeError(
            "Job lease expired or ownership lost"
        )


def release_lease(job_id, token):

    with connection() as conn:

        result = conn.execute(
            """
            UPDATE ingestion_jobs

            SET lease_owner = NULL,
                lease_token = NULL,
                lease_expires_at = NULL,
                updated_at = NOW()

            WHERE id = %s
              AND lease_owner = %s
              AND lease_token = %s

            RETURNING id
            """,
            (job_id, WORKER_ID, token)
        ).fetchone()

    return result is not None
