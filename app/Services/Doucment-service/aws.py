from functools import lru_cache

import boto3

from config import settings


@lru_cache
def client(service):
    s = settings()

    options = {
        "region_name": s.aws_region
    }

    endpoint = s.aws_endpoint_url

    if endpoint and service in ("s3", "sqs"):

        options["endpoint_url"] = endpoint

        if s.aws_access_key_id and s.aws_secret_access_key:
            options["aws_access_key_id"] = s.aws_access_key_id
            options["aws_secret_access_key"] = s.aws_secret_access_key

    return boto3.client(service, **options)