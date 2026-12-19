
import json
import logging
from uuid import UUID

from botocore.exceptions import BotoCoreError, ClientError

from aws import client
from config import settings
from db import connection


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

        if version < 1 or not isinstance(s3_key, str):
            raise ValueError("Invalid event payload")

    except (KeyError, ValueError, TypeError):
        logger.warning("Invalid SQS message")
        # Invalid messages must be handled by a
        # poison-message policy rather than retried forever.
        raise

    # 2. Check the ingestion job in Document DB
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

    # 3. Duplicate event: job already completed
    if job["status"] == "completed":
        logger.info(
            "Document already processed: %s",
            document_id
        )
        return

    # 4. Processing will be added in next step
    logger.info(
        "Ingestion job found: %s, document: %s, event: %s",
        job["id"],
        document_id,
        event_id
    )

    # Intentionally raise until real processing is connected.
    # Returning success would delete an unprocessed message.
    raise NotImplementedError(
        "Document ingestion pipeline is not implemented yet"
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
                    process_message(message)

                    # Delete only after successful processing
                    sqs.delete_message(
                        QueueUrl=s.sqs_queue_url,
                        ReceiptHandle=message["ReceiptHandle"]
                    )

                except Exception:
                    logger.exception(
                        "Ingestion failed; message retained for retry"
                    )

        except (ClientError, BotoCoreError):
            logger.exception("SQS unavailable")
            # Production consumer will add bounded
            # connection retry backoff here.
            raise


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    consume()
