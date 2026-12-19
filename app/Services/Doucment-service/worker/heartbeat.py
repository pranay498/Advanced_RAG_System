import logging
import threading
from aws import client
from config import settings
from worker.job_lease import renew_lease


logger = logging.getLogger(__name__)

HEARTBEAT_INTERVAL = 60
VISIBILITY_TIMEOUT = 300


class JobHeartbeat:

    def __init__(self, job_id, lease_token, receipt_handle):
        self.job_id = job_id
        self.lease_token = lease_token
        self.receipt_handle = receipt_handle

        self.stop_event = threading.Event()
        self.thread = None
        self.error = None

    def heartbeat(self):

        # 1. Renew PostgreSQL job ownership
        renewed = renew_lease(self.job_id,self.lease_token)

        if not renewed:
            raise RuntimeError(
                "Job lease expired or ownership lost"
            )

        # 2. Extend SQS message visibility
        client("sqs").change_message_visibility(
            QueueUrl=settings().sqs_queue_url,
            ReceiptHandle=self.receipt_handle,
            VisibilityTimeout=VISIBILITY_TIMEOUT
        )

        logger.info(
            "Heartbeat successful for job %s",
            self.job_id
        )

    def run(self):

        while not self.stop_event.wait(HEARTBEAT_INTERVAL):

            try:
                self.heartbeat()

            except Exception as exc:
                self.error = exc

                logger.exception(
                    "Heartbeat failed for job %s",
                    self.job_id
                )

                self.stop_event.set()
                break

    def start(self):

        if self.thread is not None:
            raise RuntimeError("Heartbeat already started")

        # Check ownership and visibility immediately
        self.heartbeat()

        self.thread = threading.Thread(
            target=self.run,
            daemon=True
        )

        self.thread.start()

    def check(self):

        if self.error is not None:
            raise RuntimeError(
                "Heartbeat failed; stop processing"
            ) from self.error

    def stop(self):

        self.stop_event.set()

        if self.thread is not None:
            self.thread.join()

        logger.info(
            "Heartbeat stopped for job %s",
            self.job_id
        )
