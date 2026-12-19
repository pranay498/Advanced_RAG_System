import json
from uuid import uuid4

from aws import client


sqs = client("sqs")

# Create temporary test queue
response = sqs.create_queue(
    QueueName=f"atlas-test-{uuid4().hex}"
)

queue_url = response["QueueUrl"]

try:
    # Create dummy ingestion job
    job = {
        "job_id": str(uuid4()),
        "document_id": str(uuid4()),
        "version": 1
    }

    # Publish message
    response = sqs.send_message(
        QueueUrl=queue_url,
        MessageBody=json.dumps(job)
    )

    print("Message sent:", response["MessageId"])

    # Receive message
    response = sqs.receive_message(
        QueueUrl=queue_url,
        MaxNumberOfMessages=1,
        WaitTimeSeconds=5
    )

    messages = response.get("Messages", [])

    assert messages, "No message received"

    message = messages[0]

    body = json.loads(message["Body"])

    print("Received job:", body)

    assert body == job

    # Acknowledge successful processing
    sqs.delete_message(
        QueueUrl=queue_url,
        ReceiptHandle=message["ReceiptHandle"]
    )

    print("Message deleted")
    print("SQS test successful")

finally:
    sqs.delete_queue(QueueUrl=queue_url)