# Atlas stabilization audit

Audited current working tree on 2026-12-11. Existing uncommitted edits and untracked modules are preserved. No credentials displayed or changed. Findings below refer to inspected code, not the older PDF.

| Severity | File / function | Confirmed issue and impact | Correction |
| --- | --- | --- | --- |
| Critical | aws / gateway / providers; rag/__init__ | Circular imports and forward annotation prevent startup | Lazy AWS gateway imports; avoid eager graph import in rag package; defer annotations |
| Critical | graph.make_graph | Retry and failure destinations not registered | Register both nodes before compile |
| High | router.route_validation | Nested inside route after return; unavailable method | Dedent method |
| High | prompts/routing | Unescaped JSON braces break str.format before fallback | Escape literal braces |
| High | gateway.generate_answer / validate_answer | Retry arguments missing; validator prompt not imported | Add retry context and prompt import |
| High | graph.validate / guardrails.check_output | Guardrail replacement can be approved as validated | Track output rejection separately and terminate safely |
| High | gateway.validate_answer | Contradictory validator flags may approve unsupported answer | Require all validation dimensions for success |
| High | rag/query_reWriting | Missing system argument, system messages sent as user-message list, schema instructions omitted | Separate system prompt and include parser instructions |
| High | compression / requirements | NLTK missing; tokenizer data unavailable; identical query/sentence gets zero IDF | Declare dependency, offline tokenizer fallback, smooth IDF |
| High | vector.search | Partially ingested/failed/obsolete chunks searchable; remote ACL metadata may be stale | Authoritative DB document readiness, version and ACL check before fusion |
| High | main.complete_upload | Same-tenant non-owner can trigger processing; race reports ready incorrectly | Require owner and return actual processing status |
| High | main.metrics | Admin metrics route lacks admin check | Enforce admin dependency result |
| High | llm gateway/router | Unconfigured providers registered; empty registry returns unusable route | Register configured providers, reject empty registry explicitly |
| Medium | worker.parse/chunks/process_s3_key | Unknown formats decoded as text; invalid overlap loops; vectors buffered for entire file; S3 stream not closed | Validate formats/parameters, bounded vector batches, close stream |
| Medium | aws.embed | Raw provider response printed; no dimension/finite checks | Remove print and validate embedding shape |
| Medium | gateway/base | Duplicate singleton declaration and no-op boolean validation interface | Keep one singleton; validation belongs to gateway |
| Medium | migration 001 | Entire migration commented out; proposed ownership backfill would grant access | Add executable migration preserving unassigned legacy access denial |
| Medium | observability.trace | Instrumentation failure silently swallowed | Log failure without request content |
| Critical deployment limitation | demo_context.principal | Every request receives the same admin demo identity | Keep existing demo architecture; production needs verified identity and tenant/group claims |

The sections below record implemented corrections, verification results, remaining limitations, and scaling recommendations. External services were mocked; live cloud/database behavior requires integration verification.

## Additional confirmed findings and fixes

| Severity | File / function | Confirmed issue and impact | Implemented correction |
| --- | --- | --- | --- |
| High | `infra/schema.sql`; `scripts/init_db.py:main` | BM25 index creation lacks `pg_search` extension initialization; initialization does not verify the chunks table | Declare extension and verify `document_chunks`; no database was modified during this audit |
| High | `app/llm/providers/gemini.py:chat` | API key in request URL can enter HTTP request logs | Supply key in `x-goog-api-key` header; omit raw provider error bodies for Gemini and Grok |
| Medium | `app/llm/gateway.py:get_default_gateway` | Concurrent first requests can build separate gateway instances; embedding provider never registered | Lock singleton construction and register the same Bedrock object for chat and embeddings |
| Medium | `app/llm/gateway.py:generate_answer`; provider constructors | Forced model override bypasses validation; configured model may be absent from the provider's catalog; empty provider answer accepted | Validate overrides, include configured default in model catalog, reject empty generation |
| Medium | `app/main.py:ask` | Unhandled provider/retrieval/parser error gives generic non-JSON server failure | Return sanitized HTTP 502, log exception class, do not save an unsuccessful chat turn |
| Medium | `app/graph.py:chat` | Returned validation/routing reasons are untrusted model text outside the answer guard | Apply existing output check to these explanations too |
| Medium | `worker/ingest.py:parse` | DOCX table text omitted; compressed content can expand beyond upload budget; PDF extracted text accumulates without a bound | Include table text, bound ZIP expansion and accumulated extracted text; retain rejection of scanned PDFs |
| Medium | `worker/ingest.py:process_s3_key` | Failed retry can leave surplus chunks from a previous attempt; failure-status error masks original ingestion exception | Delete surplus relational chunks atomically with ready transition; preserve original exception, log status-write failures, audit `ingest_failed` |
| Medium | `app/compression.py:compress` | Content-only metadata survives compression without `text`, yielding empty graph evidence | Populate the canonical text field while retaining metadata and scores |
| Low | `app/static/js/app.js`; `app/main.py:home`; `app/templates/index.html` | Client upload limit is hardcoded independently of configuration; completion toast claims success for any returned status | Render configured limit into form and use actual completion status |

All code findings in the two tables have been addressed except the explicitly identified deployment identity limitation. The changes preserve the existing graph stages, provider classes, three retrieval backends, single-document worker, endpoint paths and table columns. The conversation migration changes migration behavior, not the intended ownership schema. The unused provider-level validation stub was removed because actual factual validation belongs to the gateway and no provider implemented or called that stub.

## Validation and retry behavior

`check_output()` was inspected and deliberately retains its existing contract: it returns a string, substituting a fixed blocked-response message for detected sensitive content. It does **not** raise `GuardrailBlocked`. The graph compares its result with the original answer, stores a separate `output_safe` result, and terminates a rejected output with `guardrail_blocked` and no sources. Factual validator fields remain distinct from deterministic safety status. A successful factual check alone cannot make a blocked response successful.

The graph registers retry and validation-failure nodes before compilation. A failed factual check passes the original draft plus its feedback to the next generation. `MAX_RETRIES = 2` means one initial generation and at most two retries. Success ends immediately, exhaustion ends through `validation_failed`, and empty retrieval or fully removed compression results end through `no_evidence` without generation or validation. Malformed validator JSON, invalid field types and provider exceptions fail closed; they produce the API's sanitized 502, not a valid answer or invented fallback response.

Compression now uses smoothed IDF `log((1 + N) / (1 + df)) + 1`, with document frequency counted once per document. This prevents matching query/passage pairs from becoming zero vectors merely because their vocabulary overlaps completely. Zero norms and empty input are safe. NLTK remains the sentence tokenizer; when its downloaded Punkt data is absent, a local `PunktSentenceTokenizer` fallback works without a runtime download. Its sentence boundaries are less linguistically informed than trained Punkt data.

## Retrieval, ingestion and ownership

All three retrieval backends retain their tenant and owner/group filters. Before fusion, returned IDs must also pass the shared relational lookup joining the current document: matching tenant, `ready` status, current version, and current owner/group access. Evidence is hydrated from this authoritative row, preventing stale Pinecone text/ACL metadata from being used directly. This adds one relational lookup per query. Backend/database failures propagate instead of becoming misleading no-evidence answers.

Ingestion still locks the document row when claiming work. A concurrent or repeated invocation seeing `processing`, `ready` or `retired` performs no cloud work. Chunk IDs remain `document_id:version:chunk_index`; owner/groups remain attached, and Pinecone tenant namespaces remain intact. Embeddings/upserts are now buffered in groups of at most 50, rather than retaining vectors for the entire document. Relational writes commit transactionally; PostgreSQL and Pinecone are still separate systems without a distributed transaction. Failed partial writes stay invisible through document-status gating. Stale Pinecone IDs without an authoritative relational row are excluded; remote cleanup is a future maintenance concern.

Conversation ownership logic was inspected and retained: missing owners, legacy unassigned history, another owner and another tenant are rejected; a concurrent creator's ownership is rechecked; history and persistence use the same conversation. Migration 001 is now executable and does not assign legacy messages to `demo-operator`. Its `NOT VALID` foreign key enforces new writes while leaving historical orphans inaccessible until an administrator verifies ownership and backfills them. Validate the constraint only after that separate data-reconciliation step.

## Verification results

There was no existing test suite in the inspected tree. Added `tests/test_stabilization.py`: **54 tests passed**, with external LLMs, S3, vector services and database connections mocked. A combined test executes the real LangGraph, query rewriter, gateway/router, multi-query hybrid fusion, reranking mapping, compression, generation, validation and retry, substituting only service boundaries.

| Requested scenario | Result |
| --- | --- |
| Normal question with evidence | Pass; sources retained and all four rewritten queries searched |
| No supporting evidence | Pass; terminal `no_evidence`, no generation/validation |
| Valid generated answer | Pass; terminal `validated` |
| Invalid answer, then successful retry | Pass; prior draft and feedback present in next prompt |
| Repeated invalid answer | Pass; exactly three generation calls, terminal `validation_failed` |
| Output guardrail rejection | Pass; terminal `guardrail_blocked`, no sources |
| LLM provider failure | Pass; exception cannot become success; API 502 and no saved turn |
| Empty retrieval / all compression removed | Pass; no-evidence route |
| Unauthorized document access | Pass with mocks; owner check on completion and authoritative tenant/ACL query assertions |
| Document ingestion failure | Pass; failure status, stream closure, no ready transition; original error retained |

Additional tests cover provider request formats, missing credentials/providers, forced model normalization, singleton concurrency, validator JSON/types, TF-IDF, RRF, metadata/score preservation, actual DOCX parsing including tables, a generated blank PDF representing no extractable text, bounded ingestion batches, embedding dimensions/finite values, legacy conversation access and conversation creation races.

Commands completed successfully:

```sh
python -m py_compile app/*.py app/**/*.py
python -m py_compile worker/*.py scripts/*.py tests/*.py
python -m unittest discover -s tests -v
node --check app/static/js/app.js
git diff --check -- app worker infra scripts requirements.txt
```

Python verification used `/tmp/atlas-test-venv/bin/python` (Python 3.12.16), a clean environment installed from `requirements.txt`. The original `.venv` stalled reading Pydantic imports; those runs were stopped rather than reported as passes. NLTK was also installed in the project environment. No environment secrets were changed or printed. Observability and external service calls were disabled/mocked for tests. A graph import/compile smoke check also passed. The unrelated pre-existing `.gitignore` trailing whitespace was left unchanged.

These are offline integration/regression tests, **not** proof of live PostgreSQL query plans, SQL migration execution, provider/model availability, cloud credentials, IAM, S3 policies, Pinecone consistency, RIUS telemetry or full browser behavior. No live ingestion, database migration or cloud-resource mutation was performed.

## Files changed in this audit

| Files | Purpose |
| --- | --- |
| `app/graph.py` | Graph wiring, state type, retry limit, separate guard status, safe explanations, injected rewrite gateway |
| `app/llm/base.py`, `app/llm/gateway.py`, `app/llm/router.py` | Remove unused stub, imports/singleton, generation/validation contracts, routing accessibility and validation |
| `app/llm/providers/bedrock.py`, `gemini.py`, `grok.py` | Configured model support, shared validated embedding path, header authentication, sanitized HTTP errors |
| `app/aws.py` | Break import cycle, validate/close embedding response, remove response printing |
| `app/rag/__init__.py`, `app/rag/query_reWriting.py` | Break eager package cycle; system/history/schema/gateway rewrite contract |
| `app/prompts/query_rewrite.py`, `app/prompts/routing.py` | Include schema instructions and escape literal JSON braces |
| `app/compression.py`, `requirements.txt` | Smoothed IDF, offline tokenizer fallback, canonical text, declared NLTK dependency |
| `app/db.py`, `app/vector.py` | Authoritative tenant, current-version, ready-status and ACL retrieval check; empty-group Pinecone filter |
| `worker/ingest.py` | Parsing, resource limits, bounded batches, duplicate status reporting, cleanup and failure auditing |
| `app/main.py`, `app/templates/index.html`, `app/static/js/app.js` | Endpoint access/error fixes and configured/accurate upload UI |
| `app/observability.py` | Log instrumentation failure without request payload |
| `infra/schema.sql`, `infra/migrations/001_conversation_ownership.sql`, `scripts/init_db.py` | Required search extension, safe executable legacy migration, chunks-table verification |
| `tests/test_stabilization.py`, `docs/AUDIT.md` | Regression coverage and this report |

Pre-existing changes to `.gitignore`, `app/config.py`, the deletion of `app/rag.py`, the added PDF, `skills-lock.json`, `app/reranker.py` and other untouched prompt files remain intact. Existing modifications to overlapping files were edited in place without reset, checkout, deletion or commit.

## Remaining deployment and operational work

| Severity | Remaining limitation | Required next step |
| --- | --- | --- |
| Critical | `app/demo_context.py:principal` assigns every caller the same admin identity | Before multi-user deployment, integrate the chosen identity provider and verify identity, tenant, group and admin claims on the server. Dependency-overridden access tests do not turn the demo into authenticated multi-tenancy. No identity provider was invented or added in this audit. |
| High at scale | Process crash after claiming ingestion can leave `processing` indefinitely | Introduce a worker lease/heartbeat and controlled stale-job recovery; do not blindly reset active work |
| High at scale | Upload completion runs ingestion synchronously; no durable queue or automatic transient-error retry | Add durable jobs and bounded workers as described below |
| Medium | S3 presigned PUT can be reused during its validity window, and ingestion is not pinned to an object version | Introduce immutable/versioned upload finalization; retain object version/checksum per document version before adding automated reprocessing |
| Medium | PDF libraries can consume substantial resources while extracting a single complex page, before extracted-text limits apply | Run parsing in a resource/time-limited worker process for untrusted production documents; no OCR was added |
| Medium | Final ACL/readiness filtering may reduce recall when stale/failed candidates fill backend top-k results | At scale, add compatible prefilters/oversampling and index reconciliation after verifying ParadeDB query plans |
| Medium | Configurable embedding dimension must match both the relational `VECTOR(1024)` schema and Pinecone | Keep current dimension or plan a coordinated schema/index/re-embedding migration |
| Medium | Provider catalogs and open-ended dependency ranges are not guarantees of model availability or reproducibility | Verify configured models in deployment accounts and adopt a tested dependency lock in release workflow |
| Medium | Live database/cloud integration was not exercised | Verify schema and migration on a disposable representative database, then test tenant isolation and full ingestion/retrieval against staging services |

The `pg_search` extension must be available and configured on the PostgreSQL server; adding the SQL declaration cannot install a missing server extension. This requirement is documented in [ParadeDB installation guidance](https://www.paradedb.com/docs/start/install). Gemini's key-header authentication follows its [API reference](https://aistudio.google.com/api-reference#authentication).

## Path to 10,000 documents (design only)

Keep the existing parser, chunk IDs, embeddings and dual-store upsert functions. Make the upload-complete endpoint persist/enqueue an idempotent job and return promptly; a background worker should invoke the single-document pipeline. Choose a durable queue appropriate to deployment (for example SQS alongside S3, or Redis Streams with deliberate persistence/recovery settings), with retries, backoff/jitter and a dead-letter path. A PostgreSQL outbox can prevent a committed document transition from losing its enqueue operation.

Use document ID + version + immutable S3 object version/checksum as the job identity. Record attempt, lease owner/expiry, heartbeat, next retry and terminal error class. Acknowledge the message only after the ready transition and completion audit commit. Reclaim only expired leases; idempotent upserts and stable chunk IDs handle at-least-once delivery.

Bound document workers and embedding requests separately, with per-tenant quotas and provider rate limits. Keep embedding/upsert memory bounded. The current Titan invocation handles one input text per request: introduce bounded request concurrency or a verified provider-supported batch API, not an invented list payload. Keep Pinecone batches below provider byte/count limits and batch relational writes in bounded transactions. Add a connection pool sized to worker concurrency; do not let each of 10,000 documents open unbounded database connections.

Track each document/version's expected chunk count and destination completion. Promote a version only after both storage destinations finish; reconcile partial writes and remove obsolete remote IDs asynchronously. If existing ready versions must remain queryable during replacement, model active versus staging versions explicitly rather than changing status semantics silently.

Measure queue age, lease expirations, document/chunk throughput, retries, parsing memory, provider latency/throttling, embedding costs and indexing lag with content capture disabled. Load-test representative page counts and formats at gradually increasing concurrency before accepting a 10,000-document run. Add actual PostgreSQL/ParadeDB tests for ACL predicates and ranking plans, queue redelivery/crash tests, and cloud staging smoke tests. This work is intentionally a follow-on to the stabilized single-document flow, not a replacement implemented during this audit.
