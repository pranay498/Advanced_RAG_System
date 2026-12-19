import time

from aws import client
from config import settings


s = settings()

print("Creating S3 client...", flush=True)

start = time.monotonic()

s3 = client("s3")

print("S3 client created in:", time.monotonic() - start)
print("S3 Endpoint:", s3.meta.endpoint_url)

response = s3.list_buckets()

for bucket in response["Buckets"]:
    print("Bucket:", bucket["Name"])


print("\nCreating SQS client...", flush=True)

start = time.monotonic()

sqs = client("sqs")

print("SQS client created in:", time.monotonic() - start)
print("SQS Endpoint:", sqs.meta.endpoint_url)

print("Fetching queues...", flush=True)

response = sqs.list_queues()

for queue in response.get("QueueUrls", []):
    print("Queue:", queue)