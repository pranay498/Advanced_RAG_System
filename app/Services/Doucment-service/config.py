from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):

    model_config = SettingsConfigDict(
        env_file=".env",
        extra="ignore"
    )

    # Document Service Database
    document_database_url: str = ""

    # AWS
    aws_region: str = "us-east-1"
    aws_access_key_id: str = ""
    aws_secret_access_key: str = ""
    aws_endpoint_url: str | None = None

    # S3
    s3_bucket: str = ""

    # SQS + DLQ
    sqs_queue_url: str = ""
    sqs_dlq_url: str = ""

    # Outbox Cron Publisher
    outbox_batch_size: int = 50

    # Document Upload
    max_upload_bytes: int = 10 * 1024 * 1024


@lru_cache
def settings() -> Settings:
    return Settings()