import json
import logging
import os
import random
import socket
from uuid import uuid4
from botocore.exceptions import ClientError, BotoCoreError
from aws import client
from config import settings
from db import connection


logger = logging.getLogger(__name__)

RELAY_ID = f"{socket.gethostname()}:{os.getpid()}:{uuid4().hex}"

CLAIM_TIMEOUT = 120
MAX_BACKOFF = 300


def retry_delay(attempts):
    maximum = min(2 ** min(attempts, 10), MAX_BACKOFF)
    return random.uniform(1, maximum)


def claim_batch():

    with connection() as conn:

        events = conn.execute(
            """
            WITH due AS (
                SELECT id
                FROM outbox_events
                WHERE status = 'pending'
                  AND available_at <= NOW()
                  AND (
                    claimed_at IS NULL
                    OR claimed_at < NOW() -
                        (%s * INTERVAL '1 second')
                  )
                ORDER BY created_at
                LIMIT %s
                FOR UPDATE SKIP LOCKED
            )
            UPDATE outbox_events AS o
            SET claimed_at = NOW(),
                claimed_by = %s,
                attempts = o.attempts + 1
            FROM due
            WHERE o.id = due.id
            RETURNING
                o.id,
                o.aggregate_id,
                o.event_type,
                o.payload,
                o.attempts
            """,
            (
                CLAIM_TIMEOUT,
                settings().outbox_batch_size,
                RELAY_ID
            )
        ).fetchall()

    return events


def mark_published(event_id):

    with connection() as conn:
        result = conn.execute(
            """
            UPDATE outbox_events
            SET status = 'published',
                published_at = NOW(),
                claimed_at = NULL,
                claimed_by = NULL,
                last_error = NULL
            WHERE id = %s
              AND claimed_by = %s
              AND status = 'pending'
            """,
            (event_id, RELAY_ID)
        )

        if result.rowcount != 1:
            raise RuntimeError("Outbox claim ownership lost")


def mark_failed(event_id, attempts, error):

    delay = retry_delay(attempts)

    with connection() as conn:
        conn.execute(
            """
            UPDATE outbox_events
            SET claimed_at = NULL,
                claimed_by = NULL,
                last_error = %s,
                available_at = NOW() +
                    (%s * INTERVAL '1 second')
            WHERE id = %s
              AND claimed_by = %s
              AND status = 'pending'
            """,
            (
                str(error)[:500],
                delay,
                event_id,
                RELAY_ID
            )
        )


def release_claims(event_ids):

    if not event_ids:
        return

    with connection() as conn:
        conn.execute(
            """
            UPDATE outbox_events
            SET claimed_at = NULL,
                claimed_by = NULL
            WHERE id = ANY(%s::uuid[])
              AND claimed_by = %s
              AND status = 'pending'
            """,
            (event_ids, RELAY_ID)
        )


def publish_events():

    s = settings()

    if not s.sqs_queue_url:
        raise RuntimeError("SQS_QUEUE_URL is missing")

    sqs = client("sqs")
    events = claim_batch()

    published = 0
    failed = 0
    processed = 0

    try:
        for event in events:

            event_id = event["id"]

            message = {
                "event_id": str(event_id),
                "event_type": event["event_type"],
                "document_id": str(event["aggregate_id"]),
                "payload": event["payload"]
            }

            try:
                # Only this operation publishes to SQS
                sqs.send_message(
                    QueueUrl=s.sqs_queue_url,
                    MessageBody=json.dumps(message)
                )

            except (ClientError, BotoCoreError) as exc:

                failed += 1

                mark_failed(
                    event_id,
                    event["attempts"],
                    exc
                )

                processed += 1

                logger.warning(
                    "SQS publish failed for event %s",
                    event_id
                )

                # Avoid hammering an unavailable SQS
                break

            # SQS succeeded.
            # DB failure here must NOT be treated as
            # an SQS failure. Event may be republished.
            mark_published(event_id)

            processed += 1
            published += 1

            logger.info(
                "Published outbox event %s",
                event_id
            )

    finally:
        release_claims([
            row["id"]
            for row in events[processed:]
        ])

    return {
        "published": published,
        "failed": failed
    }


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    print(publish_events())
