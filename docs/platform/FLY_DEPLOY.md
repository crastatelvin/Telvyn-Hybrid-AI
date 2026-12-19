# Telvyn on Fly.io — deployment runbook

This is the hosted alternative to the Docker Compose stack in
[`FREE_HOSTING.md`](FREE_HOSTING.md). Local Compose (or Kiri, which is
Docker-compatible on this workstation) remains the zero-cost path; Fly is for
a small always-on deployment.

## Topology

| Piece | Host / resource | Notes |
|---|---|---|
| Web | Vercel project `telvyn-web` (`apps/web`); optional Fly app `apps/web/fly.toml` | Production runs on Vercel at `https://telvyn-web.vercel.app`. `/api/*` is rewritten server-side to `https://telvyn-api.fly.dev`, so browsers stay same-origin and cookies remain first-party. A Fly web app was not created because the trial org is at its three-machine limit. |
| API + worker + clamd | app `telvyn-api` (`apps/api/fly.toml`) | One 2 GB VM (shared-cpu-1x) running uvicorn (port 8000), the Arq worker, and embedded clamd (127.0.0.1:3310) under `docker/supervise.sh`. A worker crash restarts only the worker; an API/clamd exit restarts the machine. The release command runs `/app/release.sh` (alembic as owner, then provision the runtime role). |
| Database | External Neon Postgres (project `solitary-salad-30259986`, branch `br-shiny-cloud-bimmcnf1`, DB `telvyn`) | Direct compute endpoint. `MIGRATION_DATABASE_URL` is the owner URL; `DATABASE_URL` is a generated `telvyn_app` URL. Set `NEON_OWNER_URL` for `fly-deploy.sh`. pgvector is installed. |
| Cache/queue | External Upstash Redis (`REDIS_URL`, `rediss://`) | Rate limiting and the Arq queue. |
| Object storage | Neon Object Storage bucket `telvyn` (S3-compatible) | `S3_ENDPOINT`, `S3_ACCESS_KEY`, and `S3_SECRET_KEY` are app secrets; the deploy script skips Tigris when an external endpoint is configured. |

Region is `sin` because that is what this Fly account offers closest to the
operator (see `darexai-platform/fly.toml`). Override with `FLY_REGION`.

> Fly is not a free-tier-unlimited host: Managed Postgres, Redis, Tigris, and
> machine time can bill. Machines auto-stop (`min_machines_running = 0`) to
> keep idle cost near zero. Check `fly billing` after provisioning.

## ClamAV on Fly

The API image installs both Debian packages `clamav` (CLI/freshclam) and
`clamav-daemon` (the `clamd` binary; installing only `clamav` leaves the
supervisor with no daemon and crash-loops the machine). The supervisor
(`docker/supervise.sh`) runs clamd, uvicorn, and the Arq worker on one 2 GB
VM (shared-cpu-1x), with clamd listening on loopback port 3310. Clamd needs
~650 MB for its signature database, so the VM must be 2 GB; a 1 GB VM gets
clamd OOM-killed. Signatures refresh at startup and every 6 hours. Scanning
is fail-closed, so uploads return `503 malware_scanner_unavailable` until the
first signature refresh finishes (usually 1-3 minutes); the API itself starts
immediately. This is different from Compose, which uses the separate `clamav`
service and does not run the embedded daemon.

If clamd cannot start or is OOM-killed, uploads fail closed and
`fly logs -a telvyn-api` shows the daemon error or the OOM kill; restart the
machine or redeploy after clearing `/var/lib/clamav`. A worker crash no
longer takes the API down: the supervisor restarts only the Arq worker.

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
start. `release_command` is the executable `/app/release.sh` (Fly does not run
release commands through a shell, so a chained string would be passed to
alembic as arguments):

```
alembic upgrade head
python -m app.cli.provision_runtime_role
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

The script is idempotent: existing apps are reused, and secrets are uploaded
without printing values (`infra/scripts/fly_secrets.py`). With `NEON_OWNER_URL`
set it uses the direct Neon endpoint, derives a `telvyn_app` URL with a fresh
password, and imports both `DATABASE_URL` and `MIGRATION_DATABASE_URL`; with
`REDIS_URL` and `S3_ENDPOINT`/`S3_ACCESS_KEY`/`S3_SECRET_KEY` set it skips Fly
Managed Postgres/Redis/Tigris and uses the external services. Each run also
rebuilds the runtime URL and imports both database URLs, so the release command
provisions/grants the runtime role with the current password. HA is off by
default (`FLY_HA=false`) because the free trial caps the org at three machines.

Set e.g.:

```bash
export NEON_OWNER_URL='postgresql://telvyn_owner:...@ep-...-ap-southeast-1.aws.neon.tech/telvyn?sslmode=require'
export REDIS_URL='rediss://default:...@daring-egret-214522.upstash.io:6379/0'
export S3_ENDPOINT='https://br-shiny-cloud-bimmcnf1.storage...neon.tech'
export S3_ACCESS_KEY='nak_live_...'
export S3_SECRET_KEY='nsk_live_...'
./infra/scripts/fly-deploy.sh
```

Builds use Fly's remote builders (`fly deploy --remote-only`), so no local
Docker or Kiri is needed; drop the flag only if you prefer local builds (Kiri's
docker shim works: `DOCKER_HOST=unix:///run/kiri/docker.sock`).

Equivalent manual steps (external Neon/Upstash/Neon S3):

```bash
fly apps create telvyn-api --region sin
# Optional: only if you deploy the web on Fly instead of Vercel.
fly apps create telvyn-web --region sin
fly secrets set -a telvyn-api \
  DATABASE_URL='postgresql+asyncpg://telvyn_app:...@ep-.../telvyn?ssl=require' \
  MIGRATION_DATABASE_URL='postgresql://telvyn_owner:...@ep-.../telvyn?sslmode=require'
fly secrets set -a telvyn-api REDIS_URL='rediss://default:...@daring-egret-214522.upstash.io:6379/0'
fly secrets set -a telvyn-api \
  S3_BUCKET=telvyn \
  S3_ENDPOINT='https://br-shiny-cloud-bimmcnf1.storage...neon.tech' \
  S3_REGION=ap-southeast-1 \
  S3_ACCESS_KEY='nak_live_...' \
  S3_SECRET_KEY='nsk_live_...'
python3 infra/scripts/fly_secrets.py --app telvyn-api
(cd apps/api && fly deploy -a telvyn-api --remote-only --ha=false)
# Optional Fly web deployment (production currently uses Vercel).
(cd apps/web && fly deploy -a telvyn-web --remote-only --ha=false)
```

The deploy script does not destroy the old API machine, so a redeploy while the
org is at the machine limit fails. Destroy the current `telvyn-api` machine
first (manual pattern): `fly machine destroy <id> -a telvyn-api --force`, then
deploy. This keeps the API at one machine and leaves the other apps untouched.

## Verify

```bash
curl https://telvyn-api.fly.dev/api/v1/health
curl https://telvyn-api.fly.dev/api/v1/ready
curl -sS -o /dev/null -w '%{http_code}\n' https://telvyn-web.vercel.app/login
curl -sS https://telvyn-web.vercel.app/api/v1/ready
fly status -a telvyn-api
fly logs -a telvyn-api
```

Live API E2E on Fly (Neon Postgres/Upstash/Neon S3, 2 GB VM, embedded clamd):
a clean Markdown upload returned `201` with `status=indexed` and stored one
object under the org/workspace/sha prefix in the `telvyn` bucket; the same
workspace's EICAR upload returned `422 malware_detected`
("Eicar-Test-Signature FOUND") and created no object. `/api/v1/health` and
`/api/v1/ready` return 200 (database ok, redis ok, 27 providers). Login was
also fixed to use the system scope under RLS (previously `401 no_org` on Neon).

The web app is deployed on Vercel at `https://telvyn-web.vercel.app` (see
"Deploying the web app on Vercel" below); no Fly web app was created, so the
org stays within the three-machine trial limit. Open the Vercel URL, register
the first account (owner of a new org), and add provider keys under
**Settings → Providers**. There is no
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
| `MIGRATION_DATABASE_URL` | Neon owner URL; read only by the release command |
| `REDIS_URL` | external Upstash `rediss://` URL |
| `S3_BUCKET=telvyn`, `S3_ENDPOINT=<Neon object endpoint>`, `S3_REGION=ap-southeast-1`, `S3_ACCESS_KEY`, `S3_SECRET_KEY` | Neon Object Storage credential; script |
| `TELVYN_ENV=production`, `TELVYN_COOKIE_SECURE=true`, `TELVYN_AUTO_CREATE_TABLES=false`, `TELVYN_WEB_ORIGIN=https://telvyn-web.vercel.app,https://telvyn-web.fly.dev` | script / `fly.toml` `[env]`; both origins are allowed so either web deployment works |

Never commit `.env` or print secret values. Rotate `TELVYN_MASTER_KEY` only
with a re-encryption migration (see `SECURITY.md`). `MIGRATION_DATABASE_URL`
is present on the API app for the release command only; the app runtime never
reads it. For high-sensitivity deployments, run migrations from a separate
pipeline or secret scope instead.

## Credential rotation

Neon Object Storage credentials are scoped to a branch. Rotating one replaces
its secret in place and returns the new values once; the credential
`token_id` stays the same. For S3, the access key is the credential's
`token_id` (e.g. `nak_live_...`), **not** the response's `api_token` field
(`nt_live_...`); the secret is `s3_secret_access_key`. Then update the app
secrets and let Fly restart the machine:

```bash
# Neon: rotate_credential(project_id, branch_id, token_id) via the Neon MCP
# server or CLI; capture token_id and s3_secret_access_key.
fly secrets set -a telvyn-api \
  S3_ACCESS_KEY='nak_live_...' \
  S3_SECRET_KEY='nsk_live_...'
# A secret update restarts the machine. Wait for /ready, then re-run the
# clean-upload/EICAR E2E: clean must be 201/indexed with exactly one new
# object; EICAR must be 422 malware_detected with no new object.
```

If a Fly API token may have been exposed, revoke it and shred local copies:

```bash
fly tokens revoke supplied   # when FLY_API_TOKEN is the exposed token
shred -u /path/to/secret/file
```

Never commit `.env` or print secret values. Rotate `TELVYN_MASTER_KEY` only
with a re-encryption migration (see `SECURITY.md`). `MIGRATION_DATABASE_URL`
is present on the API app for the release command only; the app runtime never
reads it. For high-sensitivity deployments, run migrations from a separate
pipeline or secret scope instead.

## Deploying the web app on Vercel (outside Fly)

The web (`apps/web`) is a plain Next.js 15 standalone app with no server-side
file-system access, so it deploys cleanly to Vercel (Hobby plan is free for
personal/non-commercial use; Pro is required for commercial use). This frees
the remaining machine slot, but does **not** remove the API dependency: the API
still runs on `telvyn-api` on Fly and needs to be up (Fly trial stops machines
after ~5 minutes without a payment method — see below).

Steps:

1. Import `crastatelvin/Telvyn-Hybrid-AI` into Vercel, framework preset Next.js,
   root directory `apps/web`, build command `npm run build`, install command
   `npm ci`.
2. Set one build-and-runtime environment variable:
   `API_INTERNAL_URL=https://telvyn-api.fly.dev`
   The `next.config.mjs` rewrite sends `/api/*` server-side to that URL, so
   browsers stay same-origin on the Vercel domain and cookies remain
   first-party (`SameSite=Lax` works). No CORS change is needed.
3. Deploy through Git — merge `feat/production-platform` into `master` and let
   the Git integration build — or promote a ready Git-built preview to
   production (what the 2026-12-19 audit did after the Root Directory fix,
   via `POST /v13/deployments` with `target: production` and the preview's
   `deploymentId`). Do not run `vercel --prod` from `apps/web` once Root
   Directory is `apps/web`: the CLI uploads `apps/web` as the deployment root
   and fails with "The specified Root Directory \"apps/web\" does not exist".
   A CLI deploy would need to run from the repo root with the project linked
   there. The project's production branch is `master`; the live deployment is
   now the Git build from `feat/production-platform` (`ac1df14`). Open the
   Vercel URL and verify `/login` returns 200 and document uploads work.

Caveats:

- The Vercel project's **Root Directory** must be `apps/web`. With the repo
  root, Git-triggered builds fail with `NEXT_NO_VERSION`. The CLI deployment
  worked before this was fixed because it uploaded `apps/web` directly; the
  project setting is now corrected and a redeployed preview built cleanly.
- Preview deployments are protected by Vercel Authentication by default, so
  unauthenticated requests get a 302 to the Vercel login. Use a
  protection-bypass token for automated preview checks; production is public.
- Uploads pass through Vercel's proxy. Verified with a 20 MiB multipart upload
  (forwarded to the API, which rejected only the unsupported file type) and a
  26 MiB upload (the API's `413 file_too_large` for the 25 MB limit). No
  separate Vercel body limit was hit in that range.
- If you ever call the API directly from the browser (bypassing the proxy),
  add that origin to `TELVYN_WEB_ORIGIN` on `telvyn-api` (the Vercel URL is
  already in the default list) and switch the API cookies to
  `SameSite=None; Secure` — note third-party cookies are blocked by
  Safari/Chrome, so the same-origin proxy is the safer choice.
- The Fly web build reads `API_INTERNAL_URL` at build time; the web Dockerfile
  accepts `--build-arg API_INTERNAL_URL=...` (defaults to localhost), so a
  later Fly web deploy would pass `--build-arg API_INTERNAL_URL=http://telvyn-api.internal:8000`.

## Trial, machine limits, and payment method

Fly's free trial allows three machines organization-wide, including stopped
machines in other apps and release machines, and stops trial machines after
5 minutes unless a credit card is attached (`fly.io/trial`). This deployment
uses one API machine; `nexus-research-crastatelvin` and `darexai-platform`
each have a stopped machine and must not be destroyed (they are live/needed).
The web app needs a fourth slot, so the full `fly-deploy.sh` cannot finish
until the limit is raised or a payment method is added. To keep the API alive
beyond the trial, attach a payment method in the Fly dashboard; otherwise the
machine stops and the API returns 503/connection errors. The 2 GB memory
selection and HA=false are deliberate for this constraint.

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
