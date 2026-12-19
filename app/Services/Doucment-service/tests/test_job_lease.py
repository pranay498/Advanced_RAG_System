from uuid import uuid4

from db import connection
from worker.job_lease import (
    acquire_lease,
    renew_lease,
    assert_lease,
    release_lease
)

from concurrent.futures import ThreadPoolExecutor

document_id = uuid4()
organization_id = uuid4()
job_id = uuid4()

# 1. Create test document and ingestion job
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
            "test.pdf",
            f"tests/{document_id}.pdf"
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

try:

    # 2. Acquire lease
    token_a = acquire_lease(job_id)

    assert token_a is not None

    print("PASS: Lease acquired:", token_a)

    # 3. Try acquiring the same job again
    token_b = acquire_lease(job_id)

    assert token_b is None

    print("PASS: Duplicate acquisition blocked")

    # 4. Renew lease
    assert renew_lease(job_id, token_a)

    print("PASS: Lease renewed")

    # 5. Validate correct token
    with connection() as conn:
        assert_lease(conn, job_id, token_a)

    print("PASS: Valid lease accepted")

    # 6. Validate incorrect token
    try:
        with connection() as conn:
            assert_lease(conn, job_id, uuid4())

    except RuntimeError:
        print("PASS: Invalid lease rejected")

    else:
        raise AssertionError("Invalid token accepted")

    # 7. Release lease
    assert release_lease(job_id, token_a)

    print("PASS: Lease released")

    # 8. Acquire again
    token_b = acquire_lease(job_id)

    assert token_b is not None
    assert token_b != token_a

    print("PASS: Job acquired with new token")

    # 9. Old token cannot renew lease
    assert not renew_lease(job_id, token_a)

    print("PASS: Stale worker rejected")

    print("\nALL JOB LEASE TESTS PASSED")

    # 10. Release existing lease
    assert release_lease(job_id, token_b)

    # 11. Concurrent lease acquisition
    with ThreadPoolExecutor(max_workers=20) as executor:

        results = list(
            executor.map(
                acquire_lease,
                [job_id] * 100
            )
        )

    successful = [
        token for token in results
        if token is not None
    ]

    rejected = [
        token for token in results
        if token is None
    ]

    print("Successful acquisitions:", len(successful))
    print("Rejected acquisitions:", len(rejected))

    assert len(successful) == 1
    assert len(rejected) == 99

    print("PASS: Concurrent lease acquisition")

        # 12. Get current successful lease token
    old_token = successful[0]

    # Lease is still active
    assert acquire_lease(job_id) is None

    print("PASS: Active lease blocks takeover")


    # 13. Simulate lease expiration
    with connection() as conn:

        conn.execute(
            """
            UPDATE ingestion_jobs
            SET lease_expires_at =
                NOW() - INTERVAL '1 second'
            WHERE id = %s
            """,
            (job_id,)
        )

    print("Simulated worker crash and lease expiration")


    # 14. Expired worker cannot renew
    assert not renew_lease(job_id, old_token)

    print("PASS: Expired lease cannot be renewed")


    # 15. Another acquisition after expiration
    new_token = acquire_lease(job_id)

    assert new_token is not None
    assert new_token != old_token

    print("PASS: Expired job successfully acquired")


    # 16. Old worker cannot validate ownership
    try:

        with connection() as conn:
            assert_lease(conn, job_id, old_token)

    except RuntimeError:
        print("PASS: Stale worker ownership rejected")

    else:
        raise AssertionError("Stale lease accepted")


    # 17. Old worker cannot release new lease
    assert not release_lease(job_id, old_token)

    print("PASS: Stale worker cannot release new lease")


    # 18. New lease is still valid
    with connection() as conn:
        assert_lease(conn, job_id, new_token)

    print("PASS: New worker ownership verified")


    # 19. Release new lease
    assert release_lease(job_id, new_token)

    print("PASS: New lease released")

    print("\nALL LEASE RECOVERY TESTS PASSED")

finally:

    # Delete only test records
    with connection() as conn:

        conn.execute(
            "DELETE FROM ingestion_jobs WHERE id = %s",
            (job_id,)
        )

        conn.execute(
            "DELETE FROM documents WHERE id = %s",
            (document_id,)
        )