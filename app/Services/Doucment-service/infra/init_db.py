import logging
from pathlib import Path

from db import connection


logging.basicConfig(level=logging.INFO)

logger = logging.getLogger(__name__)


def init_db():

    schema_path = Path(__file__).resolve().parent / "schema.sql"

    if not schema_path.exists():
        raise FileNotFoundError("schema.sql not found")

    schema = schema_path.read_text(encoding="utf-8")

    logger.info("Initializing Document Service database")

    with connection() as conn:

        conn.execute(schema)

    logger.info("Database initialized successfully")


if __name__ == "__main__":
    init_db()