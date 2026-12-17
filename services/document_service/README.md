# Atlas Document Service (first extraction phase)

Independent FastAPI process, still in the same monorepo and intentionally sharing `app.auth`, `app.db`, and `worker.ingest`.

Run from repository root:

```bash
uvicorn services.document_service.main:app --reload --port 8001
```

Routes: `POST /api/documents/uploads`, `POST /api/documents/complete`, `GET /api/documents`, `GET /health/live`, `GET /health/ready`.

Requests require the existing Cognito bearer access token and session cookie, plus `X-Organization-ID`; writes use `require_writer`.

Build from the repository root:
```bash
docker build -f services/document_service/Dockerfile -t atlas-document-service .
docker run --env-file .env -p 8001:8001 atlas-document-service
```

**Migration boundary:** complete-upload still invokes the in-process ingestion worker synchronously. This is a deployable API process but *not yet* an isolated data/worker microservice. The next step is an outbox + SQS handoff, then removing `worker` from this image.

Before deploying, align the existing PostgreSQL schema to `organization_id` using a data-safe migration. Do not run the baseline `schema.sql` over existing data.
