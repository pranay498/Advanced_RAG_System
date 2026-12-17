# Atlas Auth Service

The existing `app.main:app` currently only registers authentication, organization, and invitation routers. This entrypoint exposes it as a separately runnable ASGI process.

```bash
uvicorn services.auth_service.main:app --reload --port 8000
```

It still uses the shared `app/` modules and PostgreSQL/Redis. No network-based cross-service auth calls are introduced; Document Service verifies Cognito tokens and organization membership via existing dependencies.
