# Security Policy

## Supported versions

The `main` branch is the supported line. Security fixes are applied there and
backported only when a release branch exists.

## Reporting a vulnerability

Do not open a public issue for a suspected vulnerability. Use the repository's
**Security → Report a vulnerability** flow (GitHub private security advisories).
Include:

- affected commit or version,
- a minimal reproduction,
- the impact you believe is possible,
- whether the issue is already public.

You will get an acknowledgement, a severity assessment, and a fix plan. Please
allow time for a fix before publishing details.

## Security model

- **Tenant isolation:** every tenant-owned row carries `org_id`. API queries are
  scoped to the caller's active organization before authorization. Cross-tenant
  access is covered by tests. PostgreSQL Row Level Security is planned as a
  second layer, not yet enabled.
- **Authentication:** local accounts with Argon2id password hashes. Sessions are
  opaque random tokens; only SHA-256 hashes are stored. Cookies are `HttpOnly`
  and `SameSite=Lax`; CSRF uses a double-submit token.
- **Provider credentials:** BYOK secrets are encrypted with AES-256-GCM using a
  per-secret data key wrapped by the deployment master key. Organization and
  provider are authenticated as associated data. The API returns only a masked
  hint and never logs or serializes plaintext or ciphertext.
- **Outbound requests:** provider base URLs are validated; private and link-local
  destinations are rejected unless explicitly enabled for a local deployment.
- **Audit:** authentication, workspace, conversation, provider, and usage
  actions write organization-scoped audit events. Key material is never written.
- **Errors:** API errors use a stable envelope with a request ID; provider
  payloads and stack traces are not returned to clients.

## Deployment checklist

1. Copy `.env.example` to `.env` and run `python3 infra/scripts/generate_secrets.py`.
2. Back up `TELVYN_MASTER_KEY` separately from the database. Losing it makes
   stored provider credentials unrecoverable; leaking it exposes them.
3. Set `TELVYN_ENV=production`, `TELVYN_COOKIE_SECURE=true`, and
   `TELVYN_AUTO_CREATE_TABLES=false`.
4. Put the stack behind Caddy with a real hostname and automatic TLS. Do not
   expose Postgres, Redis, SeaweedFS, SearXNG, Ollama, or Neo4j ports publicly.
5. Apply migrations with `alembic upgrade head` before starting a new API image.
6. Keep `.env` mode `600`, owned by the deploy user, and never commit it.
7. Run `infra/scripts/backup.sh` on a schedule and test restore quarterly.
8. Review `/api/v1/audit` and the container logs after changes. Set retention
   and rotation policies for both.

## Known limitations

- No email verification, password reset, MFA, or SSO yet. Accounts are created
  by registration on the instance.
- Rate limiting uses Redis when configured, with a bounded in-process fallback;
  there is no billing quota or per-tenant hard budget yet.
- Document uploads and RAG are implemented: files are size/type-checked,
  stored in object storage, scanned so credential-like values are redacted
  before indexing, and retrieved only within the caller's organization and
  workspace. The autonomous agent and Graph RAG are not implemented yet; do
  not assume their security controls exist.
- URL ingestion re-validates every redirect hop against private/metadata
  addresses, but DNS pinning/rebinding protection is Phase 5 work.
- PostgreSQL RLS, sandboxed code execution, malware scanning, and egress
  filtering are planned hardening work. Treat the application layer as the
  current isolation boundary.
- There is no built-in observability backend; `/api/v1/metrics` and JSON logs
  are the integration points.

## Legacy application

The original Streamlit app at the repository root is a reference/demo. It used
a shared JSON history file and a single admin password. Do not run it as a
multi-user service. If it is still deployed, rotate its provider key, clear the
shared history, and shut it down before pointing users at the new platform.
