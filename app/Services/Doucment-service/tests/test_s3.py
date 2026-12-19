from uuid import uuid4

from aws import client
from config import settings


s = settings()

s3 = client("s3")

key = f"tests/{uuid4()}.txt"

# Upload document
s3.put_object(
    Bucket=s.s3_bucket,
    Key=key,
    Body=b"Hello Atlas"
)

print("Document uploaded:", key)

# Download document
response = s3.get_object(
    Bucket=s.s3_bucket,
    Key=key
)

content = response["Body"].read().decode("utf-8")

print("Downloaded content:", content)

assert content == "Hello Atlas"

# Delete test document
s3.delete_object(
    Bucket=s.s3_bucket,
    Key=key
)

print("S3 test successful")