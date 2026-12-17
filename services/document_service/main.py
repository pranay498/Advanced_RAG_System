"""Independent ASGI entrypoint for the Document Service."""
from fastapi import FastAPI, HTTPException

from app.db import connection
from app.observability import initialize
from app.routes.document_routes import router as document_router

initialize()
app = FastAPI(title="Atlas Document Service", docs_url="/api/docs")
app.include_router(document_router)


@app.get("/health/live")
def live():
    return {"status": "alive"}


@app.get("/health/ready")
def ready():
    try:
        with connection() as conn:
            conn.execute("SELECT 1").fetchone()
    except Exception as exc:
        raise HTTPException(status_code=503, detail="Database unavailable") from exc
    return {"status": "ready"}
