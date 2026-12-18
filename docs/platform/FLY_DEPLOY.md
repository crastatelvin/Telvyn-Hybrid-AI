# Telvyn on Fly.io — deployment runbook

This is the hosted alternative to the Docker Compose stack in
[`FREE_HOSTING.md`](FREE_HOSTING.md). Local Compose (or Kiri, which is
Docker-compatible on this workstation) remains the zero-cost path; Fly is for
a small always-on deployment.

## Topology

| Piece | Fly resource | Notes |
|---|---|---|
| Web | app `telvyn-web` (`apps/web/fly.toml`) | Next.js standalone on port 3000. `/api/*` is rewritten server-side to `http://telvyn-api.internal:8000` over Fly private networking, so cookies stay same-site. |
| API + worker | app `telvyn-api` (`apps/api/fly.toml`) | Three process groups on one 1 GB VM: `app` (uvicorn, port 8000), `worker` (Arq), and `clamav` (embedded clamd on 127.0.0.1:3310). Release command runs `alembic upgrade head`. The worker stays on a separate 512 MB VM. |
| Database | Managed Postgres `telvyn-db` | Developer plan, region `sin` (same convention as darexai-platform). `fly mpg attach` sets `DATABASE_URL`. pgvector is available on MPG. |
| Cache/queue | Fly Redis `telvyn-redis` | Sets `REDIS_URL`; used for rate limiting and the Arq queue. |
| Object storage | Tigris bucket `telvyn` | S3-compatible. `fly storage create` injects `AWS_ACCESS_KEY_ID` / `AWS_SECRET_ACCESS_KEY` / `AWS_ENDPOINT_URL_S3` secrets; the API settings accept both `S3_*` and `AWS_*` names. |

Region is `sin` because that is what this Fly account offers closest to the
operator (see `darexai-platform/fly.toml`). Override with `FLY_REGION`.

> Fly is not a free-tier-unlimited host: Managed Postgres, Redis, Tigris, and
> machine time can bill. Machines auto-stop (`min_machines_running = 0`) to
> keep idle cost near zero. Check `fly billing` after provisioning.

## ClamAV on Fly

The API image includes the ClamAV daemon and runs it as the `clamav` process
group on the same 1 GB VM as the API, listening on loopback port 3310. The
daemon refreshes signatures at startup and every 6 hours. Scanning is
fail-closed, so uploads return `503 malware_scanner_unavailable` until the
first signature refresh finishes (usually 1-3 minutes); the API itself starts
immediately. This is different from Compose, which uses the separate `clamav`
service and does not run the embedded daemon.

The app VM is 1 GB (shared-cpu-1x) because clamd and uvicorn share it; the
worker VM stays at 512 MB. If clamd cannot start (for example, a corrupted
signature database), uploads fail closed and `fly logs -a telvyn-api` shows
the daemon error; restart the machine or redeploy after clearing
`/var/lib/clamav`.

To verify scanning end to end after deploy: register an account, upload a
small text file (expect success), then upload an EICAR test string (expect
`422 malware_detected`). EICAR is the standard harmless antivirus test file,
not real malware.

## Prerequisites

- flyctl: `~/.fly/bin/flyctl` (v0.5.34 on this workstation) or on `PATH`.
- Authenticated: `fly auth login` (or `FLY_API_TOKEN` from `fly tokens create org`).
- A generated repo `.env` for `TELVYN_SECRET_KEY` / `TELVYN_MASTER_KEY`:
  `cp .env.example .env && python3 infra/scripts/generate_secrets.py`.
  Back `TELVYN_MASTER_KEY` up separately — losing it makes stored BYOK
  credentials unrecoverable.

## Role separation and RLS

PostgreSQL row-level security is enforced on every tenant table. The role the
API connects as must **not** be a superuser and must **not own** the tables;
otherwise `FORCE ROW LEVEL SECURITY` would not constrain it. Migrations run as
the owner or an admin role, and the API runs as a limited role with DML grants.
If a single non-superuser owner role is used, `migrations/env.py` sets
`telvyn.system=on` for the migration connection only; the API never sets it.

On Fly the two credentials are separate secrets:

- `MIGRATION_DATABASE_URL` — owner/admin URL used by Alembic. Only the release
  command reads it; the API and worker never read this variable.
- `DATABASE_URL` — limited runtime role (`telvyn_app` by default) used by the
  API and worker. The deploy script generates a fresh password for it on every
  run, so re-running rotates the runtime password and re-applies grants.

`apps/api/fly.toml` runs both steps per release, in order, before new machines
start:

```
alembic upgrade head && python -m app.cli.provision_runtime_role
```

`app.cli.provision_runtime_role` (with `DATABASE_URL` = runtime URL and
`MIGRATION_DATABASE_URL` = owner URL) refuses to run if the URLs share a role,
target a different database or host, or are not PostgreSQL. Otherwise it creates
the runtime role if missing (`LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE
NOBYPASSRLS`), sets its password, grants CONNECT/USAGE/DML and sequence usage
on `public`, and sets `ALTER DEFAULT PRIVILEGES` so future migrations do not
need re-provisioning. It then verifies the role is not superuser/BYPASSRLS and
does not own tables in `public`; either failure aborts the release before
traffic shifts. Re-running is idempotent and safe. If the release command fails
because the runtime role was dropped, the new machines never start — fix the
cause and redeploy.

Minimum runtime grants (after migrations):

```sql
GRANT USAGE ON SCHEMA public TO telvyn_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO telvyn_app;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO telvyn_app;
ALTER DEFAULT PRIVILEGES FOR ROLE <owner> IN SCHEMA public
  GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO telvyn_app;
ALTER DEFAULT PRIVILEGES FOR ROLE <owner> IN SCHEMA public
  GRANT USAGE, SELECT ON SEQUENCES TO telvyn_app;
```

If the migration role is not a superuser and pgvector is not installed as a
trusted extension, create the extension once as the admin before the first
deploy: `CREATE EXTENSION IF NOT EXISTS vector;`.

CI runs `apps/api/tests/test_rls.py` against a non-superuser, non-owner runtime
role (`.github/workflows/ci.yml`, job `rls`); the test is skipped on SQLite and
in local runs without `TELVYN_TEST_POSTGRES_URL`. The test proves that a tenant
cannot see or write another tenant's rows even when queried directly, and that
a request with no tenant sees nothing.

## One-shot deploy

```bash
infra/scripts/fly-deploy.sh                # provision + secrets + deploy + verify
infra/scripts/fly-deploy.sh --skip-resources   # redeploy code only
```

The script is idempotent: existing apps/cluster/redis are reused, `mpg attach`
is re-run harmlessly, and secrets are uploaded without printing values
(`infra/scripts/fly_secrets.py`). Each run also rebuilds the runtime URL with a
new `telvyn_app` password and imports both database URLs, so the release command
provisions/grants the runtime role with the current password. Builds use Fly's
remote builders
(`fly deploy --remote-only`), so no local Docker or Kiri is needed; drop the
flag only if you prefer local builds (Kiri's docker shim works:
`DOCKER_HOST=unix:///run/kiri/docker.sock`).

Equivalent manual steps:

```bash
fly apps create telvyn-api --region sin
fly apps create telvyn-web --region sin
fly mpg create --name telvyn-db --region sin --plan Developer
fly mpg attach telvyn-db --app telvyn-api   # prints the owner connection string — don't log it
# The deploy script instead attaches under a temporary variable, sets
# MIGRATION_DATABASE_URL (owner) and a generated DATABASE_URL (telvyn_app), and
# removes the temporary secret. The API release command runs migrations as the
# owner, then provisions/grants telvyn_app. Manual equivalent: after the first
# deploy, set MIGRATION_DATABASE_URL=<owner URL> and DATABASE_URL=<telvyn_app URL>.
fly redis create --name telvyn-redis --region sin --disable-eviction --no-replicas
fly secrets set -a telvyn-api REDIS_URL="$(fly redis status telvyn-redis | grep -oE 'rediss?://[^ ]+' | head -1)"
fly storage create --app telvyn-api --name telvyn --yes   # prints credentials — don't log them
python3 infra/scripts/fly_secrets.py --app telvyn-api
(cd apps/api && fly deploy -a telvyn-api --remote-only)
(cd apps/web && fly deploy -a telvyn-web --remote-only)
```

## Verify

```bash
curl https://telvyn-api.fly.dev/api/v1/health
curl https://telvyn-api.fly.dev/api/v1/ready
curl -I https://telvyn-web.fly.dev/login
fly status -a telvyn-api
fly logs -a telvyn-api
```

Then open `https://telvyn-web.fly.dev`, register the first account (owner of a
new org), and add provider keys under **Settings → Providers**. There is no
local Ollama on Fly by default: chat/embeddings fall back to BYOK keys or the
labelled lexical-hash embedding fallback (`TELVYN_EMBEDDING_FALLBACK=hash`).
BYOK embeddings/rerankers (OpenAI, Azure, Gemini, Cohere, Voyage, Jina,
Mistral) can be enabled on Fly by adding those keys in the UI and setting the
`TELVYN_EMBEDDING_PROVIDER` / `TELVYN_RERANK_PROVIDER` secrets accordingly.
For fully local models, keep using the Compose/Kiri stack with the
`local-llm` profile.

## Optional tracing (OpenTelemetry)

Tracing is off by default and is not provisioned by `fly-deploy.sh`. If you
want traces, run the collector/Tempo/Prometheus/Grafana stack on a separate
host (or another self-hosted OTLP backend) and point the API at it with
secrets:

```bash
fly secrets set -a telvyn-api \
  TELVYN_OTEL_ENABLED=true \
  TELVYN_OTEL_ENDPOINT=https://otel.example.com \
  TELVYN_OTEL_SAMPLER_RATE=0.1
```

Use an HTTPS endpoint for public networks; the exporter appends `/v1/traces`.
The worker reports as service `telvyn-worker`. Do not run Tempo on the 1 GB API
VM that also runs ClamAV unless memory headroom is verified. See
[OBSERVABILITY.md](OBSERVABILITY.md) for the local Compose profile, metrics,
alerts, and data-handling notes. There is no automatic Fly provisioning for
the observability stack, and no paid tracing service is required.

## Secrets reference

Set on `telvyn-api` by `fly_secrets.py` (plus fly-managed ones):

| Secret | Source |
|---|---|
| `TELVYN_SECRET_KEY`, `TELVYN_MASTER_KEY` | repo `.env` (generated) |
| `DATABASE_URL` | runtime `telvyn_app` role; password generated by `fly-deploy.sh` |
| `MIGRATION_DATABASE_URL` | owner/admin URL from `fly mpg attach`; read only by the release command |
| `REDIS_URL` | `fly redis create/attach` |
| `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`, `AWS_ENDPOINT_URL_S3` | `fly storage create` (Tigris) |
| `S3_BUCKET=telvyn`, `S3_ENDPOINT=https://t3.storage.dev`, `S3_REGION=auto` | script |
| `TELVYN_ENV=production`, `TELVYN_COOKIE_SECURE=true`, `TELVYN_AUTO_CREATE_TABLES=false`, `TELVYN_WEB_ORIGIN=https://telvyn-web.fly.dev` | script / `fly.toml` `[env]` |

Never commit `.env` or print secret values. Rotate `TELVYN_MASTER_KEY` only
with a re-encryption migration (see `SECURITY.md`). `MIGRATION_DATABASE_URL`
is present on the API app for the release command only; the app runtime never
reads it. For high-sensitivity deployments, run migrations from a separate
pipeline or secret scope instead.

## Update and rollback

```bash
infra/scripts/fly-deploy.sh --skip-resources   # new release (migrations run as release command)
fly releases -a telvyn-api                     # list releases
fly status -a telvyn-api                       # current machines
```

To roll back, redeploy the previous commit's images
(`git checkout <good-sha> -- apps`, then deploy), or use
`fly machine restart` only for stuck machines — schema rollbacks need a
database backup restore (`infra/scripts/backup.sh` against the MPG instance)
because release migrations are forward-only Alembic revisions.

## Local verification with Kiri (instead of Docker)

```bash
cp .env.example .env
python3 infra/scripts/generate_secrets.py
/home/devi/cinema-review-test-work/kiri-pkg/extract/usr/bin/kiri compose \
  --env-file .env -f infra/compose/docker-compose.yml up -d --build
curl http://localhost/api/v1/health
```

Kiri is Docker-compatible (`kiri compose/ps/build/...`); start its engine with
`sudo kiri daemon` (or open the Kiri app) if `kiri doctor` reports it stopped.
