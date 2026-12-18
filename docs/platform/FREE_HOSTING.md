# Telvyn — Free Hosting Guide

This guide describes a **zero-paid-service** deployment. Everything runs on open-source software, on your own hardware or a free-tier VM.

## 1. What “free” means here

| Requirement | Free solution |
|---|---|
| Compute | Your machine, home server, or Oracle Cloud Always Free ARM |
| Reverse proxy / TLS | Caddy + Let's Encrypt |
| Database | Postgres + pgvector (self-hosted) |
| Graph | Neo4j Community (optional) or Apache AGE |
| Cache/queue | Redis (self-hosted) |
| Object storage | SeaweedFS (S3-compatible, self-hosted) |
| Malware scanning | ClamAV (self-hosted; required in production, optional `none` for dev) |
| Web search | SearXNG (self-hosted) |
| Embeddings | Local sentence-transformers / Ollama |
| LLM | Ollama local models, or BYOK free-tier keys |
| Auth | Local Argon2id + sessions, or self-hosted Authentik later |
| Observability | JSON logs + Prometheus + optional Grafana/Loki |
| DNS | DuckDNS or similar free subdomain; custom domain optional |
| CI | GitHub Actions free minutes for public repos |

The software stack is free. Hardware, electricity, internet, and an optional domain may cost money. Free cloud tiers can sleep, throttle, change, or disappear — self-hosting is the durable zero-cost option.

## 2. Recommended free host

### Oracle Cloud Always Free (ARM)

- Ampere A1: up to 4 OCPU / 24 GB RAM (subject to account availability).
- Ubuntu 22.04/24.04.
- Docker Engine + Compose plugin.
- Open ports 80/443 only; keep the rest private.
- Use an A1.Flex instance; two 2-OCPU/12-GB instances also work.

### Home server / spare PC

- Ubuntu/Debian, Docker Compose.
- Expose via Cloudflare Tunnel or Tailscale to avoid port forwarding.
- Keep backups on a separate disk.

### Small free VM (1–2 GB RAM)

Use the default services without the optional `graph` or `local-llm` profiles:

- web, api, worker, postgres, redis, seaweedfs, searxng, clamav, caddy.
- ClamAV needs roughly 1 GB RAM for signatures and scans; on a 1–2 GB VM,
  run it on a separate host/container or accept that production uploads are
  rejected until it is available (the API fails closed). Development-only
  deployments may set `TELVYN_MALWARE_SCANNER=none`.
- Do not run Ollama locally; use BYOK free-tier APIs or a remote Ollama host.
- Use a swap file.

## 3. Bootstrap

```bash
git clone <your-repo> telvyn
cd telvyn
cp .env.example .env
python3 infra/scripts/generate_secrets.py
docker compose --env-file .env -f infra/compose/docker-compose.yml up -d --build
```

Local URLs:

- Web: `http://localhost:3000` (or `http://localhost` through Caddy)
- API docs: `http://localhost:8000/api/docs`
- Health: `http://localhost:8000/api/v1/health`
- SeaweedFS filer UI: `http://localhost:8888` (dev only)
- SearXNG: `http://localhost:8080` (internal)

## 4. Environment

Start from `.env.example`. Required values:

```env
SITE_ADDRESS=http://localhost
POSTGRES_USER=telvyn
POSTGRES_PASSWORD=<generated>
POSTGRES_DB=telvyn
DATABASE_URL=postgresql+asyncpg://telvyn:<password>@postgres:5432/telvyn
REDIS_URL=redis://redis:6379/0
TELVYN_SECRET_KEY=<generated>
TELVYN_MASTER_KEY=<generated>
TELVYN_WEB_ORIGIN=http://localhost:3000
TELVYN_COOKIE_SECURE=false
TELVYN_AUTO_CREATE_TABLES=false
TELVYN_DEFAULT_PROVIDER=ollama
OLLAMA_BASE_URL=http://ollama:11434
SEARXNG_URL=http://searxng:8080
S3_ENDPOINT=http://seaweedfs:8333
S3_PUBLIC_ENDPOINT=http://localhost:8333
S3_ACCESS_KEY=<generated>
S3_SECRET_KEY=<generated>
S3_BUCKET=telvyn
S3_REGION=us-east-1
S3_USE_SSL=false
NEO4J_URI=bolt://neo4j:7687
NEO4J_USER=neo4j
NEO4J_PASSWORD=<generated>
```

The Compose file sets `TELVYN_WEB_ORIGIN` from `SITE_ADDRESS` so the browser
origin matches Caddy. Keep `TELVYN_WEB_ORIGIN=http://localhost:3000` only when
you run the API outside Compose and call it directly from the Next.js dev
server.

Production changes:

- `TELVYN_COOKIE_SECURE=true`
- `TELVYN_AUTO_CREATE_TABLES=false` (the `migrate` service runs Alembic)
- `SITE_ADDRESS=telvyn.example.com`
- Keep `.env` mode `600`, owned by the deploy user.
- Do not commit `.env`.

## 5. Ollama (local models)

```bash
docker compose --env-file .env -f infra/compose/docker-compose.yml --profile local-llm up -d
docker compose --env-file .env -f infra/compose/docker-compose.yml exec ollama ollama pull llama3.2:3b
docker compose --env-file .env -f infra/compose/docker-compose.yml exec ollama ollama pull nomic-embed-text
```

Resource note: a 3B model needs ~3–4 GB RAM; 7B models need more. On a 4 GB host, use a remote Ollama or BYOK free-tier API.

## 6. Graph profile

```bash
docker compose --env-file .env -f infra/compose/docker-compose.yml --profile graph up -d
```

Neo4j Community is GPLv3 and free to self-host. Its HTTP and Bolt ports are bound to `127.0.0.1` only. Graph features are Phase 4 work; until the graph explorer exists, inspect data with `cypher-shell` on the host. If RAM is tight, use Apache AGE in Postgres instead.

## 7. HTTPS and public access

### Caddy with a domain

Set `SITE_ADDRESS=telvyn.example.com`, point DNS to the host, expose 80/443.
Caddy obtains and renews certificates automatically. Add `email you@example.com`
to the global block in `infra/compose/Caddyfile` if you want expiry notices.

### Cloudflare Tunnel

```bash
cloudflared tunnel create telvyn
cloudflared tunnel route dns telvyn telvyn.example.com
cloudflared tunnel run --url http://localhost:80 telvyn
```

No inbound ports required. Cloudflare's free plan is sufficient for basic use.

### Tailscale

Use Tailscale Serve/Funnel for private or small-team access. No public IP needed.

## 8. Backups

Nightly:

```bash
./infra/scripts/backup.sh
```

The script dumps Postgres, archives SeaweedFS data, optionally encrypts with `age`, and writes to `BACKUP_DIR`.

Restore:

```bash
./infra/scripts/restore.sh <backup-file>
```

Test the restore procedure on a non-production host at least monthly.

## 9. Updates

```bash
./infra/scripts/backup.sh
git pull
docker compose --env-file .env -f infra/compose/docker-compose.yml build
docker compose --env-file .env -f infra/compose/docker-compose.yml up -d
```

The `up -d` command waits for the one-shot `migrate` service to apply Alembic
before starting the new API. To apply migrations manually:

```bash
docker compose --env-file .env -f infra/compose/docker-compose.yml exec api alembic upgrade head
```

Keep the previous image tags for rollback.

## 10. Monitoring without paid services

- Use the built-in `/api/v1/metrics` endpoint with Prometheus or an external
  uptime checker. A Compose observability profile is Phase 5 work and is not
  included yet.
- Health endpoints:
  - `/api/v1/health`
  - `/api/v1/ready`
- Logs: `docker compose --env-file .env -f infra/compose/docker-compose.yml logs -f api worker web`.
- Disk alerts: `df -h`; Postgres/SeaweedFS growth is the usual culprit.

## 11. Troubleshooting

| Symptom | Check |
|---|---|
| Web cannot reach API | Caddy routes, `TELVYN_WEB_ORIGIN`, CORS |
| 401 after login | cookie domain/secure, same-origin proxy, session expiry |
| Provider validation fails | key, base URL, outbound network, provider status |
| Uploads fail | SeaweedFS health, bucket, size limits, disk |
| Uploads rejected as malware | ClamAV verdict; verify the file, then rescan after cleaning |
| `malware_scanner_unavailable` | ClamAV container health, `clamdscan --ping`, network/DNS to `clamav:3310` |
| Search returns nothing | SearXNG health, JSON format enabled, rate limits |
| Ollama slow/OOM | model size, RAM, concurrency; use a smaller model |
| Graph profile OOM | disable graph, use AGE, increase swap/RAM |
| Worker backlog | Redis, worker logs, concurrency, provider rate limits |

## 12. Free-tier caveats

- Free managed tiers are suitable for staging/demo, not guarantees.
- Oracle Always Free resources can be reclaimed if idle; keep backups.
- Free LLM tiers have rate/token limits; BYOK keys are user-owned.
- Account creation is local to the instance; there is no SMTP-backed email
  verification or password reset yet.
- A custom domain is optional; TLS still works with a free subdomain.
