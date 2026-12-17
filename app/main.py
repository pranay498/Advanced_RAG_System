from fastapi import FastAPI
from app.routes.auth_routes import router as auth_router
from app.routes.invitation_routes import router as invitation_router
from app.routes.organizations import router as organizations_router
from app.observability import initialize

initialize()

app = FastAPI(
    title="Atlas Enterprise RAG",
    docs_url="/api/docs",
)

@app.get("/health/live")
def live():
    return {"status": "alive"}

app.include_router(organizations_router)
app.include_router(auth_router)
app.include_router(invitation_router)

