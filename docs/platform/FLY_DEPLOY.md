# Telvyn on Fly.io — deployment runbook

This is the hosted alternative to the Docker Compose stack in
[`FREE_HOSTING.md`](FREE_HOSTING.md). Local Compose (or Kiri, which is
Docker-compatible on this workstation) remains the zero-cost path; Fly is for
a small always-on deployment.

## Topology

| Piece | Fly resource | Notes |
|---|---|---|
| Web | app `telvyn-web` (`apps/web/fly.toml`) | Next.js standalone on port 3000. `/api/*` is rewritten server-side to `http://telvyn-api.internal:8000` over Fly private networking, so cookies stay same-site. |
| API + worker | app `telvyn-api` (`apps/api/fly.toml`) | Two process groups: `app` (uvicorn, port 8000) and `worker` (Arq). Release command runs `alembic upgrade head`. |
| Database | Managed Postgres `telvyn-db` | Developer plan, region `sin` (same convention as darexai-platform). `fly mpg attach` sets `DATABASE_URL`. pgvector is available on MPG. |
| Cache/queue | Fly Redis `telvyn-redis` | Sets `REDIS_URL`; used for rate limiting and the Arq queue. |
| Object storage | Tigris bucket `telvyn` | S3-compatible. `fly storage create` injects `AWS_ACCESS_KEY_ID` / `AWS_SECRET_ACCESS_KEY` / `AWS_ENDPOINT_URL_S3` secrets; the API settings accept both `S3_*` and `AWS_*` names. |

Region is `sin` because that is what this Fly account offers closest to the
operator (see `darexai-platform/fly.toml`). Override with `FLY_REGION`.

> Fly is not a free-tier-unlimited host: Managed Postgres, Redis, Tigris, and
> machine time can bill. Machines auto-stop (`min_machines_running = 0`) to
> keep idle cost near zero. Check `fly billing` after provisioning.

## Prerequisites

- flyctl: `~/.fly/bin/flyctl` (v0.5.34 on this workstation) or on `PATH`.
- Authenticated: `fly auth login` (or `FLY_API_TOKEN` from `fly tokens create org`).
- A generated repo `.env` for `TELVYN_SECRET_KEY` / `TELVYN_MASTER_KEY`:
  `cp .env.example .env && python3 infra/scripts/generate_secrets.py`.
  Back `TELVYN_MASTER_KEY` up separately — losing it makes stored BYOK
  credentials unrecoverable.

## One-shot deploy

```bash
infra/scripts/fly-deploy.sh                # provision + secrets + deploy + verify
infra/scripts/fly-deploy.sh --skip-resources   # redeploy code only
```

The script is idempotent: existing apps/cluster/redis are reused, `mpg attach`
is re-run harmlessly, and secrets are uploaded without printing values
(`infra/scripts/fly_secrets.py`). Builds use Fly's remote builders
(`fly deploy --remote-only`), so no local Docker or Kiri is needed; drop the
flag only if you prefer local builds (Kiri's docker shim works:
`DOCKER_HOST=unix:///run/kiri/docker.sock`).

Equivalent manual steps:

```bash
fly apps create telvyn-api --region sin
fly apps create telvyn-web --region sin
fly mpg create --name telvyn-db --region sin --plan Developer
fly mpg attach telvyn-db --app telvyn-api   # prints the connection string — don't log it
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

## Secrets reference

Set on `telvyn-api` by `fly_secrets.py` (plus fly-managed ones):

| Secret | Source |
|---|---|
| `TELVYN_SECRET_KEY`, `TELVYN_MASTER_KEY` | repo `.env` (generated) |
| `DATABASE_URL` | `fly mpg attach` |
| `REDIS_URL` | `fly redis create/attach` |
| `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`, `AWS_ENDPOINT_URL_S3` | `fly storage create` (Tigris) |
| `S3_BUCKET=telvyn`, `S3_ENDPOINT=https://t3.storage.dev`, `S3_REGION=auto` | script |
| `TELVYN_ENV=production`, `TELVYN_COOKIE_SECURE=true`, `TELVYN_AUTO_CREATE_TABLES=false`, `TELVYN_WEB_ORIGIN=https://telvyn-web.fly.dev` | script / `fly.toml` `[env]` |

Never commit `.env` or print secret values. Rotate `TELVYN_MASTER_KEY` only
with a re-encryption migration (see `SECURITY.md`).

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
