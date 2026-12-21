<div align="center">

<img src="docs/images/telvyn-logo.png" alt="Telvyn logo" width="130"/>

# TELVYN

### Chat, search, graph, and agents. On your models. In your stack.

[![Next.js 15](https://img.badges.sh/Next.js-15-000000?logo=nextdotjs&logoColor=white)](https://nextjs.org)
[![FastAPI](https://img.badges.sh/FastAPI-0.115-009688?logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com)
[![Python 3.14](https://img.badges.sh/Python-3.14-3776AB?logo=python&logoColor=white)](https://www.python.org)
[![PostgreSQL 16 + pgvector](https://img.badges.sh/PostgreSQL-16_%2B_pgvector-4169E1?logo=postgresql&logoColor=white)](https://github.com/pgvector/pgvector)
[![Docker Compose](https://img.badges.sh/Docker_Compose-2496ED?logo=docker&logoColor=white)](infra/compose/docker-compose.yml)
[![License MIT](https://img.badges.sh/License-MIT-3DA639)](LICENSE)

**No mandatory paid services. No shared API key. No telemetry.**

<a href="docs/screenshots/landing-desktop.png"><img src="docs/screenshots/landing-hero.png" alt="Telvyn landing page" width="820"/></a>

</div>

---

## What Telvyn is

Telvyn is a self-hosted, multi-tenant AI workspace for teams that want their own
models and their own data plane:

- **Chat grounded in your documents** — 27 BYOK provider adapters (or local
  Ollama / LM Studio / llama.cpp), streaming answers, and hybrid retrieval over
  your corpus with citation cards.
- **Search across your corpus** — vector + full-text hybrid retrieval with
  optional graph expansion, exposed in chat, the documents page, and workspace
  search endpoints.
- **A knowledge graph** — entities extracted into Neo4j Community, linked,
  expanded multi-hop, and injected into chat as Graph RAG context, with an
  explorer to inspect what was stored.
- **Guarded autonomous agents** — durable, lease-fenced runs with retries and
  stale-run recovery; per-run, per-organization, and per-workspace budgets with
  per-model pricing; expiring approve/deny gates; pause/continue steering;
  planning, reflection, and critic passes; consent-gated memory; read-only
  sub-agents; MCP and custom HTTP tools; SSE progress; and a run inspector for
  every step and tool call.

Provider keys are encrypted with AES-256-GCM envelope encryption and never
shared across tenants. PostgreSQL row-level security sits under the
application's org/workspace authorization as a second layer. The full stack
boots from one Docker Compose project with no paid account, and the same code
deploys to Fly.io (API + worker) and Vercel (web) against free-tier Neon,
Upstash Redis, and Neon object storage.

The delivery checklist is explicit about what is verified:
[`docs/platform/PROGRESS_CHECKLIST.md`](docs/platform/PROGRESS_CHECKLIST.md).

## Stack

**Web** [![Next.js](https://img.badges.sh/Next.js-15-000000?logo=nextdotjs&logoColor=white)](https://nextjs.org)
[![React](https://img.badges.sh/React-19-61DAFB?logo=react&logoColor=black)](https://react.dev)
[![TypeScript](https://img.badges.sh/TypeScript-5.7-3178C6?logo=typescript&logoColor=white)](https://www.typescriptlang.org)
[![Tailwind CSS](https://img.badges.sh/Tailwind_CSS-3.4-06B6D4?logo=tailwindcss&logoColor=white)](https://tailwindcss.com)
[![Framer Motion](https://img.badges.sh/Framer_Motion-15-E64A19?logo=framer&logoColor=white)](https://www.framer.com/motion/)

**API** [![FastAPI](https://img.badges.sh/FastAPI-0.115-009688?logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com)
[![Python](https://img.badges.sh/Python-3.14-3776AB?logo=python&logoColor=white)](https://www.python.org)
[![Pydantic](https://img.badges.sh/Pydantic-2.10-E92063?logo=pydantic&logoColor=white)](https://docs.pydantic.dev)
[![SQLAlchemy](https://img.badges.sh/SQLAlchemy-2.0-D71F00?logo=sqlalchemy&logoColor=white)](https://www.sqlalchemy.org)
[![Alembic](https://img.badges.sh/Alembic-1.14-6BA81E)](https://alembic.sqlalchemy.org)
[![Arq](https://img.badges.sh/Arq-0.26-FF6B35)](https://github.com/python-arq/arq)
[![LangGraph](https://img.badges.sh/LangGraph-1.3-1C3C3C?logo=langgraph&logoColor=white)](https://langchain-ai.github.io/langgraph/)

**Data & services** [![PostgreSQL](https://img.badges.sh/PostgreSQL-16_%2B_pgvector-4169E1?logo=postgresql&logoColor=white)](https://github.com/pgvector/pgvector)
[![Redis](https://img.badges.sh/Redis-7.4-DC382D?logo=redis&logoColor=white)](https://redis.io)
[![Neo4j](https://img.badges.sh/Neo4j-5.26-4581C3?logo=neo4j&logoColor=white)](https://neo4j.com)
[![SeaweedFS](https://img.badges.sh/SeaweedFS-4.58-22A7F0)](https://github.com/seaweedfs/seaweedfs)
[![SearXNG](https://img.badges.sh/SearXNG-metasearch-3050FF?logo=searxng&logoColor=white)](https://docs.searxng.org)
[![ClamAV](https://img.badges.sh/ClamAV-fail-closed-1B2A4A)](https://www.clamav.net)
[![Caddy](https://img.badges.sh/Caddy-2.11-1F88C0?logo=caddy&logoColor=white)](https://caddyserver.com)

**Deploy** [![Docker](https://img.badges.sh/Docker_Compose-2496ED?logo=docker&logoColor=white)](infra/compose/docker-compose.yml)
[![Fly.io](https://img.badges.sh/Fly.io-API_%2B_worker-24175B?logo=flydotio&logoColor=white)](https://fly.io)
[![Vercel](https://img.badges.sh/Vercel-web-000000?logo=vercel&logoColor=white)](https://vercel.com)
[![Neon](https://img.badges.sh/Neon-Postgres_%2B_objects-00E599)](https://neon.tech)
[![Upstash](https://img.badges.sh/Upstash-Redis-00E9A3)](https://upstash.com)

## What works now

| Area | Implemented |
|---|---|
| **Accounts and tenancy** | Local Argon2id auth, opaque sessions stored as hashes, organizations, workspaces, owner/admin/member/viewer roles, organization-scoped authorization with cross-tenant denial tests |
| **BYOK providers** | 27 provider adapters, all BYOK: OpenAI-compatible vendors (OpenAI, Groq, OpenRouter, Mistral, DeepSeek, xAI, Together, Fireworks, Perplexity, Cerebras, SambaNova, Hyperbolic, Novita, SiliconFlow, Hugging Face, Replicate, custom gateways), native Anthropic / Gemini / Cohere, Azure OpenAI, AWS Bedrock, and no-key local servers (Ollama, LM Studio, llama.cpp) |
| **Credential custody** | Real provider validation before save, AES-256-GCM envelope encryption, tenant/provider binding as associated data, masked hints only, no plaintext in API responses or logs |
| **Chat** | Server-sent event streaming, cancellation, provider-reported usage, estimated tokens labelled as estimated, failed turns discarded instead of persisted, durable conversation history |
| **Knowledge (RAG)** | File/URL ingestion to S3-compatible storage, PDF/DOCX/HTML/text/code parsing, secret scanning and redaction, heading-aware chunking, SHA-256 dedupe and versioning, local/Ollama or BYOK embeddings (OpenAI, Azure, Gemini, Cohere, Voyage, Jina, Mistral) with pgvector, Postgres full-text search, reciprocal rank fusion + lexical/BYOK reranking (Cohere, Voyage, Jina), cited answers with source cards, document manager UI, golden-set retrieval tests |
| **Graph RAG** | Entity extraction into Neo4j Community, review queue, provenance, 1–2 hop neighborhood expansion and pathfinding, graph context injected into chat as untrusted data, graph explorer page |
| **Autonomous agents** | Durable agent runs with a Postgres checkpointer (`agent_checkpoints` / `agent_checkpoint_writes`), provider-backed tool-calling loop, lease-fenced async execution with heartbeats, attempt tracking, retry backoff, stale-run recovery, and SSE progress streaming, per-run budgets (steps, tokens, cost, wall clock), cooperative cancel, human approval gates for tool calls, replay (`replay_of_run_id`), scheduled runs via the Arq `schedule_tick` cron, explicit consent-gated memory (`remember`/`recall`/`forget` tools, `GET/POST/DELETE /api/v1/agents/memories`, `/runs` memory panel) with user/workspace/conversation scopes, TTL retention, linked conversation history and automatic summaries, allowlisted `http_request` (approval for writes), read-only graph query, agent file list/search/delete tools, admin-registered custom HTTP tools with env-backed secrets, MCP server tools over a hardened stdio transport, reusable agent profiles with tool allowlists, sub-agent delegation, prompt-injection framing on all retrieved, memory, and tool content, `/runs` inspector |
| **Security** | PostgreSQL RLS on all tenant tables with a non-superuser runtime role (`telvyn_app`), migration owner vs runtime role separation, ClamAV fail-closed upload scanning, SSRF guard with per-hop redirect validation and DNS pinning, sandboxed `execute_code`, audit events with request IDs, Redis rate limiting with a bounded memory fallback |
| **Web** | Premium dark design system: aurora landing page, glass surfaces, Framer Motion micro-interactions, Lucide icons, login/register, workspace and conversation navigation, streaming markdown chat with knowledge toggle and source cards, document manager with drag-and-drop, provider key management, usage dashboard, admin audit log, agent runs inspector, responsive layout and keyboard focus states |
| **Deployment** | Docker Compose stack, Caddy reverse proxy with SSE-safe routing, Alembic migrations, secret generation, backup/restore/health scripts, Fly.io API + worker, Vercel web, GitHub Actions CI |

## Screenshots

| | |
|---|---|
| ![Landing page](docs/screenshots/landing-hero.png) | ![Login](docs/screenshots/login-desktop.png) |
| ![Chat](docs/screenshots/app-chat.png) | ![Documents](docs/screenshots/app-documents.png) |
| ![Agent runs](docs/screenshots/app-runs.png) | ![Providers](docs/screenshots/app-providers.png) |

## Architecture

```
Browser
  │
  ▼
Caddy :80/:443 ──► /api/* ──► FastAPI (uvicorn) ──► Postgres + pgvector (RLS)
  │                              │       │
  └──► Next.js :3000             │       ├──► Redis (rate limits, Arq queue)
                                 │       ├──► S3-compatible storage (documents)
                                 │       ├──► Neo4j (knowledge graph)
                                 │       ├──► SearXNG (web search tool)
                                 │       ├──► ClamAV (upload scanning)
                                 │       └──► provider APIs / Ollama
                                 │
                                 └──► Arq worker ──► agent runs, schedules,
                                                      ingestion, retention purge
```

- **`apps/web`** — Next.js 15 App Router, TypeScript, Tailwind, Framer Motion.
- **`apps/api`** — FastAPI, SQLAlchemy 2 async, Pydantic v2, Alembic, Arq, LangGraph.
- **`infra/compose`** — the free stack, Caddyfile, Postgres init, SearXNG config.
- **`infra/scripts`** — secret generation, backup, restore, health checks, rollback rehearsal.
- **`docs/platform`** — implementation plan, free hosting guide, progress checklist, ASVS review, cutover plan.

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
make backup      # Postgres + object storage archive in .backups/
```

### Enable Graph RAG (optional)

```bash
make up-graph
```

This starts the core stack plus Neo4j Community, which graph extraction,
multi-hop expansion, and the graph explorer need.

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
notes are in [`docs/platform/FREE_HOSTING.md`](docs/platform/FREE_HOSTING.md)
and [`docs/platform/FLY_DEPLOY.md`](docs/platform/FLY_DEPLOY.md).

## Security

The security model and current limitations are documented in
[`SECURITY.md`](SECURITY.md), with an OWASP ASVS self-assessment in
[`docs/platform/ASVS_REVIEW.md`](docs/platform/ASVS_REVIEW.md). In short:

- Tenant isolation is enforced in the application layer and by PostgreSQL RLS
  under a non-superuser runtime role.
- Session tokens and CSRF tokens are never stored in plaintext.
- Provider keys are encrypted at rest and never returned by the API.
- Uploads are malware-scanned before storage; the scanner is fail-closed in
  production.
- Provider and ingestion URLs are validated against private/link-local
  destinations, redirect by redirect.
- Audit events record actions, not secrets.

Report vulnerabilities privately through GitHub security advisories. Do not
open a public issue.

## Tests and verification

```bash
make test-api      # API suite: 186 passed, 4 skipped (SQLite)
make lint-api      # Ruff
make web-lint
make web-typecheck
make web-build
make check         # all of the above
```

The RLS cross-tenant suite also passes against PostgreSQL with the limited
runtime role (`TELVYN_TEST_POSTGRES_URL`). CI runs an Alembic
upgrade → downgrade → upgrade round-trip against PostgreSQL 16 with pgvector,
validates the Compose configuration, and runs pip-audit, npm audit, and Trivy.
See [`docs/platform/PROGRESS_CHECKLIST.md`](docs/platform/PROGRESS_CHECKLIST.md)
for the full evidence table, including live Fly/Vercel E2E results.

## Roadmap

| Phase | Scope | State |
|---|---|---|
| 1 | Auth, tenancy, BYOK, streaming chat, usage, audit, web, deployment | Shipped |
| 2 | Ingestion, pgvector hybrid retrieval, reranking, citations, document UI | Shipped |
| 3 | Guarded agent runtime, real tools, approvals, budgets, run inspector | Shipped |
| 4 | Graph RAG with Neo4j Community, entity resolution, graph explorer | Shipped |
| 5 | RLS, sandboxing, malware scanning, quotas, observability, load tests | Shipped (load tests not run) |
| 6 | Legacy data migration, parallel run, cutover | Migration done; cutover plan written, cutover pending |

The detailed design and acceptance criteria are in
[`docs/platform/IMPLEMENTATION_PLAN.md`](docs/platform/IMPLEMENTATION_PLAN.md).

## License

MIT. See [LICENSE](LICENSE).

<div align="center">
Built by Telvin Crasta
</div>
