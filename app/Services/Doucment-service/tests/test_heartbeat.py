
import time
from uuid import uuid4

from aws import client
from db import connection

from worker.job_lease import acquire_lease
from worker.heartbeat import JobHeartbeat

import worker.heartbeat as heartbeat_module


document_id = uuid4()
organization_id = uuid4()
job_id = uuid4()

sqs = client("sqs")

# Create temporary test queue
queue = sqs.create_queue(
    QueueName=f"heartbeat-test-{uuid4().hex}"
)

queue_url = queue["QueueUrl"]

# Save original configuration
config = heartbeat_module.settings()

original_queue_url = config.sqs_queue_url
original_interval = heartbeat_module.HEARTBEAT_INTERVAL

heartbeat = None


def get_lease_expiry():

    with connection() as conn:

        job = conn.execute(
            """
            SELECT lease_expires_at
            FROM ingestion_jobs
            WHERE id = %s
            """,
            (job_id,)
        ).fetchone()

        return job["lease_expires_at"]


try:

    # 1. Use temporary queue and faster heartbeat
    config.sqs_queue_url = queue_url
    heartbeat_module.HEARTBEAT_INTERVAL = 2

    # 2. Create test document and job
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
                "heartbeat.pdf",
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

    # 3. Send SQS message
    sqs.send_message(
        QueueUrl=queue_url,
        MessageBody=str(job_id)
    )

    response = sqs.receive_message(
        QueueUrl=queue_url,
        MaxNumberOfMessages=1,
        WaitTimeSeconds=5,
        VisibilityTimeout=10
    )

    assert response.get("Messages"), "No SQS message received"

    message = response["Messages"][0]

    print("PASS: SQS message received")

    # 4. Acquire lease
    token = acquire_lease(job_id)

    assert token is not None

    print("PASS: Job lease acquired")

    # 5. Create heartbeat object
    heartbeat = JobHeartbeat(
        job_id=job_id,
        lease_token=token,
        receipt_handle=message["ReceiptHandle"]
    )

    # 6. Start heartbeat
    heartbeat.start()

    print("PASS: Heartbeat started")

    initial_expiry = get_lease_expiry()

    print("Initial expiry:", initial_expiry)

    # 7. Wait for background heartbeat
    time.sleep(12)

    heartbeat.check()

    renewed_expiry = get_lease_expiry()

    print("Renewed expiry:", renewed_expiry)

    assert renewed_expiry > initial_expiry

    print("PASS: Background heartbeat renewed lease")

    # 8. Check SQS message is still invisible
    response = sqs.receive_message(
        QueueUrl=queue_url,
        MaxNumberOfMessages=1,
        WaitTimeSeconds=2
    )

    # Debugging information
    print("SQS response:", response)

    print("Heartbeat error:", heartbeat.error)

    print(
        "Heartbeat thread alive:",
        heartbeat.thread.is_alive()
    )

    heartbeat.check()

    assert not response.get("Messages"), (
        "SQS message became visible despite heartbeat"
    )

    print("PASS: SQS message remains invisible")

    # 9. Stop heartbeat
    heartbeat.stop()

    assert not heartbeat.thread.is_alive()

    print("PASS: Heartbeat thread stopped")

    # 10. Verify lease is no longer renewed
    stopped_expiry = get_lease_expiry()

    time.sleep(3)

    assert get_lease_expiry() == stopped_expiry

    print("PASS: Lease renewal stopped")

    print("\nALL HEARTBEAT TESTS PASSED")


finally:

    if heartbeat is not None:
        heartbeat.stop()

    # Restore original configuration
    config.sqs_queue_url = original_queue_url

    heartbeat_module.HEARTBEAT_INTERVAL = original_interval

    # Delete temporary database records
    with connection() as conn:

        conn.execute(
            "DELETE FROM ingestion_jobs WHERE id = %s",
            (job_id,)
        )

        conn.execute(
            "DELETE FROM documents WHERE id = %s",
            (document_id,)
        )

    # Delete temporary SQS queue
    sqs.delete_queue(QueueUrl=queue_url)

    print("Test resources cleaned up")
