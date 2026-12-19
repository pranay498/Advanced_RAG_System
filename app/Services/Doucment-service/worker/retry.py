import logging
import random
from aws import client
from config import settings


logger = logging.getLogger(__name__)

MAX_BACKOFF_SECONDS = 300


def retry_delay(attempt):
    base = 2

    maximum = min(
        base * (2 ** (attempt - 1)),
        MAX_BACKOFF_SECONDS
    )

    return random.randint(0, maximum)


def schedule_retry(message, attempt):

    delay = retry_delay(attempt)

    sqs = client("sqs")

    sqs.change_message_visibility(
        QueueUrl=settings().sqs_queue_url,
        ReceiptHandle=message["ReceiptHandle"],
        VisibilityTimeout=delay
    )

    logger.warning(
        "Ingestion retry scheduled: attempt=%s delay=%ss",
        attempt,
        delay
    )

    return delay
