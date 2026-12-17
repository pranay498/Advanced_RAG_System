from fastapi import FastAPI
from routes.auth_routes import router as auth_router
from routes.invitation_routes import router as invitation_router
from routes.organizations import router as organizations_router
from observability import initialize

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

