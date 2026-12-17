from __future__ import annotations

import json
from functools import lru_cache

import boto3
from app.config import settings
from app.observability import trace
from typing import TYPE_CHECKING

import math

if TYPE_CHECKING:

@lru_cache
def client(service):
    s = settings()
    # Explicit .env credentials for local tutorials; otherwise use AWS's default credential chain
    # (recommended for ECS task roles and other deployed environments).
    if bool(s.aws_access_key_id) != bool(s.aws_secret_access_key):
        raise ValueError('Set both AWS_ACCESS_KEY_ID and AWS_SECRET_ACCESS_KEY, or neither.')
    options = {'region_name': s.aws_region}
    if s.aws_access_key_id and s.aws_secret_access_key:
        options.update(aws_access_key_id=s.aws_access_key_id,
                       aws_secret_access_key=s.aws_secret_access_key)
       
    return boto3.client(service, **options)


@trace("embed")
def embed(text, model=None):
    body = json.dumps({
        'inputText': text,
        'dimensions': settings().embed_dim,
        'normalize': True
    })

    result = client('bedrock-runtime')

    final_res = result.invoke_model(modelId=model or settings().bedrock_embed_model, body=body)
    try:
        values = json.loads(final_res['body'].read())['embedding']
    finally:
        final_res['body'].close()
    if (not isinstance(values, list) or len(values) != settings().embed_dim
            or any(type(value) not in (int, float) or not math.isfinite(value) for value in values)):
        raise ValueError('Invalid embedding returned by Bedrock')
    return values

