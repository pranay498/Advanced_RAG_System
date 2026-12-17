import json
from contextlib import contextmanager
import psycopg
from psycopg.rows import dict_row
from app.config import settings

@contextmanager
def connection():
    # Render provides a PostgreSQL connection URL. Prefer its external URL
    # for a FastAPI process running on your computer.
    url = settings().database_url
    if not url:
        raise RuntimeError("DATABASE_URL is missing from .env")
    with psycopg.connect(url, row_factory=dict_row, connect_timeout=10) as conn:
        yield conn

def audit(conn, actor, tenant, action, detail):
    conn.execute('INSERT INTO audit_events (actor,tenant_id,action,detail) VALUES (%s,%s,%s,%s)',
                 (actor, tenant, action, json.dumps(detail)))

def get_chunks_by_ids(tenant: str, chunk_ids: list[str], groups, owner: str):
    if not chunk_ids:
        return []

    with connection() as conn:
        rows = conn.execute("""
            SELECT c.chunk_id,c.document_id,c.version,c.chunk_index,
                   c.title,c.page,c.text,
                   d.owner_sub,d.allowed_groups
            FROM document_chunks c
            JOIN documents d ON d.id = c.document_id AND d.organization_id = c.organization_id
            WHERE c.organization_id = %s
              AND c.chunk_id = ANY(%s)
              AND d.status = 'ready'
              AND c.version = d.current_version
              AND (d.owner_sub = %s OR d.allowed_groups && %s::text[])
        """, (tenant, chunk_ids, owner, list(groups))).fetchall()

    return [dict(r) for r in rows]