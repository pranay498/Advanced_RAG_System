# Cognito + organization authentication (phase 1)

This change replaces the fixed demo administrator on protected RAG endpoints.

## Cognito setup
1. Create a Cognito **User Pool** in the same region as `AWS_REGION`.
2. Create a **public app client** (no client secret for browser clients).
3. Configure a Cognito managed-login domain with authorization-code + PKCE, appropriate redirect/logout URLs, and HTTPS for production.
4. Set `COGNITO_USER_POOL_ID` and `COGNITO_APP_CLIENT_ID` in server configuration.
5. Apply `infra/migrations/002_organizations.sql` to the application PostgreSQL database **before** deploying the new backend.
6. Have the frontend send `Authorization: Bearer <Cognito access token>`. For existing RAG routes, additionally send `X-Organization-ID: <organization UUID>`.

**No demo fallback:** without Cognito settings, protected endpoints fail closed. Only access tokens are accepted. The backend validates signature, issuer, expiry, token_use=access, and client_id. The JWKS endpoint is derived from trusted server configuration, not the token.

## Organization bootstrap
- `POST /api/organizations` with `{"name":"Acme","slug":"acme"}`: creates the organization and authenticated creator as owner in one DB transaction.
- `GET /api/organizations`: lists memberships belonging to the authenticated user.
- `GET /api/organizations/current`: requires X-Organization-ID and active membership.
- `GET /api/organizations/members`: owner/admin only.

Organizations use UUIDs. Existing RAG `tenant_id` text fields continue to store the organization's UUID string. Existing demo tenant data is **not** claimed or migrated automatically. A user-provided organization header is only a selector; active membership and role are always read from PostgreSQL. Cognito user-pool groups are not automatically mapped to document allowed_groups; document ACL group support needs a separate organization-group model.

## Boundaries and next phases
- **Phase 1 only:** no invitation flow, hosted login UI, or token refresh UI is implemented yet.
- Existing HTML/JS demo frontend does not yet send Cognito bearer tokens and organization selection; update the client before using it end-to-end.
- Apply and verify migrations in staging; deploy Cognito config and backend atomically with the frontend transition.
- Add granular write-role enforcement (especially document upload), invitation acceptance, owner-transfer safeguards, and organization group permissions next.
- Test with real Cognito tokens and a staged PostgreSQL instance, including cross-organization isolation, revocation, disabled organizations, and tenant-scoped RAG queries.
- The legacy `Principal` mock in tests must be updated to import from `app.auth`, not `app.demo_context`.
