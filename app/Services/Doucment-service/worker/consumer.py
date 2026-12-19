
import json
import logging
from uuid import UUID

from botocore.exceptions import BotoCoreError, ClientError

from aws import client
from config import settings
from db import connection

from worker.job_lease import acquire_lease, release_lease
from worker.heartbeat import JobHeartbeat
from worker.ingest import extract_document


logger = logging.getLogger(__name__)


def process_message(message):

    # 1. Read SQS message
    try:
        event = json.loads(message["Body"])

        event_id = UUID(event["event_id"])
        document_id = UUID(event["document_id"])

        if event["event_type"] != "document.uploaded":
            raise ValueError("Unexpected event type")

        payload = event["payload"]

        organization_id = UUID(payload["organization_id"])
        version = int(payload["version"])
        s3_key = payload["s3_key"]

        if version < 1 or not isinstance(s3_key, str) or not s3_key:
            raise ValueError("Invalid event payload")

    except (KeyError, ValueError, TypeError):
        logger.warning("Invalid SQS message")
        raise

    # 2. Find existing ingestion job
    with connection() as conn:

        job = conn.execute(
            """
            SELECT j.id, j.status
            FROM ingestion_jobs j
            JOIN documents d ON d.id = j.document_id
            WHERE j.document_id = %s
              AND j.document_version = %s
              AND d.organization_id = %s
              AND d.s3_key = %s
            """,
            (
                document_id,
                version,
                organization_id,
                s3_key
            )
        ).fetchone()

    if not job:
        raise ValueError("Ingestion job not found")

    # 3. Already completed: safe duplicate acknowledgement
    if job["status"] == "completed":
        logger.info(
            "Document already processed: %s",
            document_id
        )
        return True

    # 4. Acquire job ownership
    token = acquire_lease(job["id"])

    if token is None:
        logger.info(
            "Job %s is not available for acquisition",
            job["id"]
        )

        # Another worker may own the job.
        # Do not acknowledge this message.
        return False

    logger.info(
        "Lease acquired: job=%s document=%s event=%s",
        job["id"],
        document_id,
        event_id
    )

    # 5. Create heartbeat object
    heartbeat = JobHeartbeat(
        job_id=job["id"],
        lease_token=token,
        receipt_handle=message["ReceiptHandle"]
    )

    try:
        # 6. Start periodic lease + SQS visibility renewal
        heartbeat.start()

        # 7. Extract PDF in 10-page batches
        for batch in extract_document(job["id"], token):

            heartbeat.check()

            logger.info(
                "Extraction checkpoint ready: pages %s-%s",
                batch["start_page"],
                batch["end_page"]
            )

        # 8. Check for heartbeat errors before finishing
        heartbeat.check()

        logger.info(
            "Extraction completed for document %s",
            document_id
        )

        # IMPORTANT:
        # Only extraction is implemented right now.
        # Do not mark the ingestion job completed.
        # Do not delete the SQS message.
        return False

    finally:
        # 9. Stop heartbeat before releasing ownership
        heartbeat.stop()

        released = release_lease(job["id"], token)

        if not released:
            logger.warning(
                "Could not release lease for job %s",
                job["id"]
            )


def consume():

    s = settings()
    sqs = client("sqs")

    logger.info("Ingestion consumer started")

    while True:

        try:
            response = sqs.receive_message(
                QueueUrl=s.sqs_queue_url,
                MaxNumberOfMessages=1,
                WaitTimeSeconds=20,
                MessageSystemAttributeNames=[
                    "ApproximateReceiveCount"
                ]
            )

            for message in response.get("Messages", []):

                try:
                    completed = process_message(message)

                    if completed:
                        # Only fully completed jobs can be deleted
                        sqs.delete_message(
                            QueueUrl=s.sqs_queue_url,
                            ReceiptHandle=message["ReceiptHandle"]
                        )

                    else:
                        logger.info(
                            "Message retained: full ingestion not complete"
                        )

                        # DEVELOPMENT ONLY:
                        # Stop after one extraction attempt.
                        # Prevent repeatedly receiving the same
                        # incomplete job during this test run.
                        return

                except Exception:
                    logger.exception(
                        "Ingestion failed; message retained for retry"
                    )

                    # DEVELOPMENT ONLY:
                    # Stop this test process after failure.
                    # SQS will retain the message.
                    return

        except (ClientError, BotoCoreError):
            logger.exception("SQS unavailable")
            raise


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    consume()
