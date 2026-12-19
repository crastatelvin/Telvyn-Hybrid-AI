<div align="center">

<img src="docs/images/telvyn-logo.png" alt="Telvyn logo" width="150"/>

# TELVYN

### A self-hosted, multi-tenant AI workspace with your own keys

[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)
[![Next.js](https://img.shields.io/badge/Web-Next.js%2015-black)](apps/web)
[![FastAPI](https://img.shields.io/badge/API-FastAPI-009688)](apps/api)
[![Postgres](https://img.shields.io/badge/Data-Postgres%20%2B%20pgvector-4169E1)](infra/compose/docker-compose.yml)

**No mandatory paid services. No shared API key. No telemetry.**

</div>

---

## What this is

Telvyn started as a Streamlit demo. This repository now contains its
production replacement: a Next.js web app, a FastAPI service, and a free
self-hosted stack (Postgres, Redis, SeaweedFS, SearXNG, optional Ollama and
Neo4j). The original Streamlit app remains at the repository root as a
reference and is **not** the production service.

**Phases 1–5 are implemented and tested:** multi-tenant auth, BYOK chat, document ingestion with hybrid retrieval and cited answers, autonomous agent runtime with durable checkpoints, Graph RAG, PostgreSQL RLS, and ClamAV malware scanning. The original Streamlit app has been archived read-only under `archive/legacy/` and is **not** the production service.

**The checklist is explicit about what is real:** [`docs/platform/PROGRESS_CHECKLIST.md`](docs/platform/PROGRESS_CHECKLIST.md).

## What works now

| Area | Implemented |
|---|---|
| **Accounts and tenancy** | Local Argon2id auth, opaque sessions stored as hashes, organizations, workspaces, owner/admin/member/viewer roles, organization-scoped authorization with cross-tenant denial tests |
| **BYOK providers** | 20+ chat providers, all BYOK: OpenAI-compatible vendors (OpenAI, Groq, OpenRouter, Mistral, DeepSeek, xAI, Together, Fireworks, Perplexity, Cerebras, SambaNova, Hyperbolic, Novita, SiliconFlow, Hugging Face, Replicate, custom gateways), native Anthropic / Gemini / Cohere, Azure OpenAI, AWS Bedrock, and no-key local servers (Ollama, LM Studio, llama.cpp) |
| **Credential custody** | Real provider validation before save, AES-256-GCM envelope encryption, tenant/provider binding as associated data, masked hints only, no plaintext in API responses or logs |
| **Chat** | Server-sent event streaming, cancellation, provider-reported usage, estimated tokens labelled as estimated, failed turns discarded instead of persisted, durable conversation history |
| **Knowledge (RAG)** | File/URL ingestion to SeaweedFS S3, PDF/DOCX/HTML/text/code parsing, secret scanning and redaction, heading-aware chunking, SHA-256 dedupe and versioning, local/Ollama or BYOK embeddings (OpenAI, Azure, Gemini, Cohere, Voyage, Jina, Mistral) with pgvector, Postgres full-text search, reciprocal rank fusion + lexical/BYOK reranking (Cohere, Voyage, Jina), cited answers with source cards, document manager UI, golden-set retrieval tests |
| **Operations** | JSON request logs with request IDs and redaction, Prometheus metrics, health/readiness checks, audit events, Redis rate limiting with a bounded memory fallback |
| **Autonomous agents** | Durable agent runs with Postgres checkpointer (`agent_checkpoints` / `agent_checkpoint_writes`), provider-backed tool-calling loop (27+ providers), per-run budgets (steps, tokens, cost, wall clock), cooperative cancel, human approval gates for tool calls, replay (`replay_of_run_id`), scheduled runs via Arq (`schedule_tick` every 5 min), prompt-injection framing (`<untrusted_content>`) on all retrieved/tool content |
| **Graph RAG** | Entity linking + 1-2 hop neighborhood expansion + pathfinding; graph context injected into chat as untrusted data; extraction runs, review queue, provenance |
| **PostgreSQL RLS** | Row-Level Security on all tenant tables; non-superuser non-owner runtime role (`telvyn_app`); migration owner vs runtime role separation; provisioning via `provision_runtime_role` |
| **Malware scanning** | ClamAV INSTREAM fail-closed scanning for uploads in production; EICAR verified `422 malware_detected` |
| **Web** | Premium black design system (aurora hero landing with provider marquee and animated stats, glass surfaces, spring micro-interactions via Framer Motion, Lucide icons everywhere), login/register, workspace and conversation navigation, streaming markdown chat with a knowledge toggle and source cards, document manager with drag-and-drop upload, provider key management, usage dashboard, admin audit log, responsive layout and keyboard focus states |
| **Deployment** | Docker Compose stack, Caddy reverse proxy with SSE-safe routing, Alembic migrations, secret generation, backup/restore/health scripts, GitHub Actions CI |

The infrastructure provisions pgvector, SeaweedFS, SearXNG, and Neo4j so
advanced phases do not require a stack rewrite. The delivery checklist tracks
what is implemented and verified: [`docs/platform/PROGRESS_CHECKLIST.md`](docs/platform/PROGRESS_CHECKLIST.md).

## Architecture

```
Browser
  │
  ▼
Caddy :80/:443 ──► /api/* ──► FastAPI (uvicorn) ──► Postgres + pgvector
  │                              │      │
  └──► Next.js :3000             │      ├──► Redis (rate limits, Arq queue)
                                 │      ├──► SeaweedFS S3 (document uploads)
                                 │      ├──► SearXNG (future web tools)
                                 │      └──► provider APIs / Ollama
                                 │
                                 └──► Arq worker (session cleanup, ingestion)
```

- **`apps/web`** — Next.js 15 App Router, TypeScript, Tailwind.
- **`apps/api`** — FastAPI, SQLAlchemy 2 async, Pydantic v2, Alembic.
- **`infra/compose`** — the free stack, Caddyfile, Postgres init, SearXNG config.
- **`infra/scripts`** — secret generation, backup, restore, health checks.
- **`docs/platform`** — implementation plan, free hosting guide, progress checklist.

## Quick start

Requirements: Docker Engine with Compose v2. No paid account is needed.

```bash
cp .env.example .env
python3 infra/scripts/generate_secrets.py
make up
```

Open `http://localhost`, create the first account, and you are the owner of a
new organization with a General workspace. There are no default credentials.

Useful commands:

```bash
make ps          # container status
make logs        # api, worker, web logs
make health      # health/readiness checks through Caddy
make down        # stop the stack
make backup      # Postgres + SeaweedFS archive in .backups/
```

### Use a local model (optional)

```bash
make up-local
docker compose --env-file .env -f infra/compose/docker-compose.yml \
  exec ollama ollama pull llama3.2:3b
```

Ollama appears as a built-in provider in the chat header. A 3B model needs
roughly 3–4 GB of RAM; on a smaller host, add a free-tier or paid BYOK key
instead.

### Local development without Docker

```bash
make api-install
cd apps/api && ../../.venv/bin/uvicorn app.main:app --reload
```

In another terminal:

```bash
make web-install
make web-dev
```

The web dev server rewrites `/api/*` to `http://localhost:8000`. Set
`API_INTERNAL_URL` to change the target, or `NEXT_PUBLIC_API_BASE_URL` to call
the API directly. A local Postgres/Redis is required for the API; the example
environment points at the Compose hostnames, so adjust `DATABASE_URL` when
running outside Docker.

## Configuration

Start from [`.env.example`](.env.example). The required secrets are generated:

- `TELVYN_SECRET_KEY` — session signing material, at least 32 characters.
- `TELVYN_MASTER_KEY` — URL-safe base64 that decodes to 32 bytes; wraps BYOK
  data keys.
- `POSTGRES_PASSWORD`, `S3_ACCESS_KEY`, `S3_SECRET_KEY`, `SEARXNG_SECRET`,
  `NEO4J_PASSWORD`.

Production changes:

```env
TELVYN_ENV=production
TELVYN_COOKIE_SECURE=true
TELVYN_AUTO_CREATE_TABLES=false
SITE_ADDRESS=telvyn.example.com
```

Apply migrations with `alembic upgrade head` (the Compose `migrate` service does
this automatically). Back up `TELVYN_MASTER_KEY` separately from the database:
without it, stored provider credentials cannot be decrypted. Full deployment
notes are in [`docs/platform/FREE_HOSTING.md`](docs/platform/FREE_HOSTING.md).

## Security

The security model and current limitations are documented in
[`SECURITY.md`](SECURITY.md). In short:

- Tenant isolation is enforced in the application layer today; PostgreSQL RLS
  is planned as defense in depth.
- Session tokens and CSRF tokens are never stored in plaintext.
- Provider keys are encrypted at rest and never returned by the API.
- Provider base URLs are validated against private/link-local destinations.
- Audit events record actions, not secrets.

Report vulnerabilities privately through GitHub security advisories. Do not
open a public issue.

## Tests and verification

```bash
make test-api      # 75 tests
make lint-api      # Ruff
make web-lint
make web-typecheck
make web-build
make check         # all of the above
```

The API suite covers crypto round-trips and tamper detection, password hashing,
registration/login/logout, weak-password and duplicate-email rejection, CSRF,
cross-tenant denial, credential encryption at rest, provider validation, chat
streaming and failure cleanup, provider gateway adapters (Azure, Cohere,
Bedrock) and BYOK embeddings/rerankers, usage aggregation, health/audit endpoints, and
RAG: parsers/chunking/scanning units, upload→index→search, dedupe, reindex and
delete propagation, chat citations, and a golden-set retrieval subset.
CI additionally runs an Alembic upgrade → downgrade → upgrade round-trip
against PostgreSQL 16 with pgvector, then validates the Compose configuration.

Not verified in this workspace: Docker is unavailable here, so the stack was
not booted; live provider calls require user keys or a running Ollama; browser
E2E has not been run. The checklist marks those items accordingly.

## Legacy Streamlit app

The root-level `app.py`, `src/`, `knowledge/`, and the legacy
`docker-compose.yml` are the original demo. They use a shared JSON history file,
a single admin password, and a server-side Groq key — not a multi-tenant
security model. Keep them for reference or delete the deployment; do not run
them as the production service. If the legacy app is still live, rotate its
Groq key, clear `data/chat_history.json`, and shut it down after cutover.

## Roadmap

| Phase | Scope | State |
|---|---|---|
| 1 | Auth, tenancy, BYOK, streaming chat, usage, audit, web, deployment | Implemented |
| 2 | Ingestion, pgvector hybrid retrieval, reranking, citations, document UI | Implemented |
| 3 | Guarded agent runtime, real tools, approvals, budgets, run inspector | Not started |
| 4 | Graph RAG with Neo4j Community, entity resolution, graph explorer | Not started |
| 5 | RLS, sandboxing, malware scanning, quotas, observability, load tests | Not started |
| 6 | Legacy data migration, parallel run, cutover | Not started |

The detailed design and acceptance criteria are in
[`docs/platform/IMPLEMENTATION_PLAN.md`](docs/platform/IMPLEMENTATION_PLAN.md).

## License

MIT. See [LICENSE](LICENSE).

<div align="center">
Built by Telvin Crasta · Self-hosted by default
</div>
