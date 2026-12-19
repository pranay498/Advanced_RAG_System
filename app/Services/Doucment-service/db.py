
from contextlib import contextmanager
import psycopg
from psycopg.rows import dict_row

from config import settings


@contextmanager
def connection():
    url = settings().document_database_url

    if not url:
        raise RuntimeError(
            "DOCUMENT_DATABASE_URL is missing from .env"
        )

    with psycopg.connect(
        url,
        row_factory=dict_row,
        connect_timeout=10
    ) as conn:
        yield conn
