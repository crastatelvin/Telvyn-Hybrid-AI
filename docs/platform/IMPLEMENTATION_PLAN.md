# Telvyn Production Platform — Implementation Plan

Status: implementation baseline  
Branch: `feat/production-platform`  
Constraint: **zero paid services required** — open-source software, self-hosted infrastructure, BYOK providers, local embeddings, local search, local auth.  
Legacy: the Streamlit app remains available as a reference/demo only. The production platform is a new monorepo application.

---

## 0. Decision summary

### Stack

| Layer | Choice | Why |
|---|---|---|
| Web | Next.js + TypeScript + Tailwind | Real product UI, SSR, streaming, responsive |
| API | FastAPI + Pydantic v2 + SQLAlchemy 2 + Alembic | Async, typed, fast, strong Python AI ecosystem |
| Agent | LangGraph + Postgres checkpointer | Durable graphs, human-in-the-loop, replay |
| RAG | pgvector + Postgres FTS + local reranker | Zero external search cost; portable |
| Graph | Neo4j Community (optional profile), AGE fallback | Real graph queries without paid Aura |
| Queue | Redis + Arq | Lightweight async jobs; no Celery/Flower overhead |
| Storage | SeaweedFS | S3-compatible, Apache-2.0, actively published |
| Web search | SearXNG (default), optional BYOK Tavily/Brave/Serper | Real search with zero API cost |
| Auth | Local Argon2id + opaque sessions; OIDC adapter later | No paid auth vendor; real security |
| Observability | JSON logs + Prometheus + OpenTelemetry; optional self-hosted Langfuse | No paid SaaS dependency |
| Hosting | Docker Compose on own hardware or Oracle Cloud Always Free | Zero mandatory spend |

### Explicit non-goals for v1

- No Stripe/billing integration (self-hosted free mode first).
- No paid managed services.
- No “all providers on day one” claim; provider matrix expands continuously.
- No multi-region HA or SOC 2 certification at launch.
- No uncontrolled “fully autonomous” mode; autonomy is permissioned and auditable.

### Definition of “real”

A feature is done only when it has:

1. A working implementation against a real database/provider/service.
2. Tenant isolation and authorization checks.
3. Input validation and safe error handling.
4. Audit/usage events where relevant.
5. Automated tests.
6. Documentation and an operational runbook.
7. No hardcoded fake metrics, random status output, or placeholder success messages.

---

## 1. Free hosting topology

### Deployment profiles

| Profile | Services | Use |
|---|---|---|
| default | web, api, worker, postgres, redis, seaweedfs, searxng, caddy | Minimum real deployment |
| `local-llm` | ollama | Fully local models, no API key |
| `graph` | neo4j | Neo4j is provisioned; graph features are Phase 4 |
| observability | collector, Tempo, Prometheus, Grafana | Implemented in Phase 5; Loki/log pipeline not included |
| dev | mailpit, adminer, neo4j browser | Not included; use the local dev workflow |

### Resource requirements

| Deployment | CPU | RAM | Disk | Notes |
|---|---|---|---|---|
| Minimum core | 2 vCPU | 4 GB | 40 GB | Disable graph; use Ollama remote or free API keys |
| Recommended | 4 vCPU | 8 GB | 80 GB | Core + graph + small local model |
| Comfortable | 4 ARM cores | 24 GB | 100 GB+ | Oracle Always Free ARM; full stack |
| Local dev | 4 cores | 8 GB | 40 GB | Docker Compose |

### Free hosting paths

1. **Own machine / home server** — simplest zero-cost option; use Caddy or Cloudflare Tunnel.
2. **Oracle Cloud Always Free ARM** — 4 OCPU / 24 GB Ampere shape, subject to account availability; best free full-stack option.
3. **Existing free-tier VM** — only if it has enough RAM; 1 GB instances cannot run the full stack comfortably.
4. **Free tunnel** — Cloudflare Tunnel or Tailscale for private access; no inbound ports required.
5. **Free DNS** — DuckDNS or similar; a custom domain is optional and may cost money.

No paid service is required. Free tiers may sleep, throttle, change, or disappear; self-hosting is the only durable zero-cost path.

### Storage and backups

- Postgres: `pg_dump` nightly, encrypted with `age`.
- SeaweedFS: mirror to another disk or S3-compatible free target.
- Neo4j: `neo4j-admin database dump` if graph profile enabled.
- Encrypted backups stored outside the host; restore drill monthly.
- Keep the previous two releases' images for rollback.

### Security boundaries

- Caddy terminates TLS; only ports 80/443 exposed publicly.
- Postgres, Redis, SeaweedFS, Neo4j, SearXNG are on the internal Docker network.
- SeaweedFS filer UI and Neo4j browser are not exposed in production.
- No `.env` in images; secrets mounted via Docker secrets or a root-owned env file.
- Container runs as non-root where the image supports it.

---

## 2. Architecture

```text
Browser
  │ HTTPS / SSE
  ▼
Caddy
  ├── /            → Next.js web
  └── /api/*       → FastAPI
                       │
        ┌──────────────┼────────────────┐
        ▼              ▼                ▼
    Postgres       Redis          SeaweedFS
    core +         cache/rate        documents
    pgvector       limits/queue
        │
        ├── Neo4j (profile: graph)
        │
        └── Worker(s)
              ├── ingestion
              ├── embeddings
              ├── graph extraction
              ├── scheduled agent runs
              └── evals/cleanup

FastAPI → Provider Gateway → BYOK vault (AES-GCM)
                          → OpenAI-compatible / Anthropic / Gemini / Ollama
                          → SearXNG / optional search APIs
```

### Monorepo layout

```text
apps/
  api/        FastAPI application, routers, services, workers
  web/        Next.js application
packages/
  agent/      LangGraph graphs, prompts, tools, policies
  rag/        parsers, chunking, retrieval, reranking, graph
  providers/  provider adapters and model registry
infra/
  compose/    Docker Compose, Caddy, SearXNG, Postgres init
  scripts/    bootstrap, backup, restore, healthcheck
docs/
  platform/   this plan, security, free hosting, checklist
```

---

## 3. Data model

All IDs are UUIDv7 (or UUIDv4 initially), timestamps are UTC, soft deletes use `deleted_at`.

### Core tables

| Table | Key columns | Notes |
|---|---|---|
| `users` | id, email, password_hash, name, is_active, is_superadmin, created_at | Email unique, case-insensitive |
| `user_sessions` | id, user_id, token_hash, csrf_hash, expires_at, ip, user_agent, revoked_at | Opaque session token, never stored raw |
| `orgs` | id, name, slug, created_by | Tenant boundary |
| `memberships` | org_id, user_id, role | Unique (org, user); roles owner/admin/member/viewer |
| `invites` | id, org_id, email, role, token_hash, expires_at, accepted_at | Admin-created invites |
| `workspaces` | id, org_id, name, slug, created_by | Container for chats/docs |
| `provider_credentials` | id, org_id, workspace_id nullable, provider, ciphertext, key_hint, status, last_validated_at, created_by | Encrypted BYOK key |
| `provider_models` | id, provider, model_id, capabilities jsonb, context_window, input_cost, output_cost | Registry/cache |
| `conversations` | id, org_id, workspace_id, title, created_by, updated_at | Auto-title from first message |
| `messages` | id, conversation_id, role, content, citations jsonb, usage jsonb, created_at | Immutable append-only |
| `runs` | id, org_id, workspace_id, conversation_id, status, goal, budget jsonb, started_at, ended_at, error | Agent executions |
| `run_steps` | id, run_id, step_index, type, input jsonb, output jsonb, provider, model, tokens, cost, started_at, ended_at | Replayable trace |
| `tool_calls` | id, run_id, tool, input jsonb, output jsonb, status, approval_required, approved_by | Tool audit |
| `documents` | id, org_id, workspace_id, source_type, uri, title, sha256, status, metadata jsonb, created_by | Versioned source |
| `document_versions` | id, document_id, version, sha256, status, indexed_at | Incremental sync |
| `chunks` | id, document_id, version_id, chunk_index, content, token_count, metadata jsonb, embedding vector(384) | HNSW index |
| `entities` | id, org_id, type, name, canonical_key, metadata jsonb | Graph entity |
| `edges` | id, org_id, src_entity_id, dst_entity_id, type, weight, provenance jsonb | Graph relation |
| `usage_events` | id, org_id, workspace_id, run_id, provider, model, input_tokens, output_tokens, cost, created_at | Cost/usage |
| `audit_logs` | id, org_id, actor_id, action, target_type, target_id, metadata jsonb, ip, created_at | Security/admin |
| `api_keys` | id, org_id, user_id, name, token_hash, scopes, last_used_at, expires_at | Programmatic access |
| `eval_runs` | id, org_id, suite, status, metrics jsonb, created_at | RAG/agent evals |

### Indexes

- `users.email` unique, `lower(email)` unique.
- `memberships(org_id, user_id)` unique.
- `workspaces(org_id, slug)` unique.
- `conversations(workspace_id, updated_at desc)`.
- `messages(conversation_id, created_at)`.
- `documents(workspace_id, status)`.
- `chunks.document_id`, `chunks.version_id`.
- `chunks.embedding` HNSW with `vector_cosine_ops`.
- FTS GIN on `to_tsvector('english', chunks.content)`.
- `usage_events(org_id, created_at)`, `audit_logs(org_id, created_at)`.

### Tenant isolation

- Every tenant-owned table carries `org_id`.
- Postgres Row Level Security enabled on all tenant tables.
- App sets `SET LOCAL app.current_org_id = ...` per transaction.
- API always checks membership before serving a resource.
- Integration tests attempt cross-tenant access and must fail.

---

## 4. Auth, tenancy, and security

### Local auth (default, free)

- Email + password registration.
- Argon2id password hashing via `pwdlib`.
- Opaque session token: 32 random bytes, only SHA-256 hash stored.
- HttpOnly, Secure (production), SameSite=Lax cookie.
- CSRF: double-submit token cookie + `X-CSRF-Token` header for mutations.
- Session expiry and rotation; logout revokes the session.
- Optional TOTP for admin accounts.
- Invites are admin-generated, single-use, expiring.
- Rate limits on login/register/password reset.

### OIDC adapter (later, free options)

- Authentik or Keycloak self-hosted.
- Provider interface so OIDC can be enabled without changing business logic.
- SSO/SAML only if required later.

### Authorization matrix

| Action | Owner | Admin | Member | Viewer |
|---|---|---|---|---|
| Manage org/billing | yes | no | no | no |
| Manage members/roles | yes | yes | no | no |
| Manage provider keys | yes | yes | own keys only | no |
| Create/edit workspace | yes | yes | yes | no |
| Chat/read | yes | yes | yes | yes |
| Upload documents | yes | yes | yes | no |
| Delete workspace | yes | yes | no | no |
| View audit logs | yes | yes | no | no |

### Security controls

- OWASP ASVS checklist for auth/session/access control.
- HTML escaping everywhere; React escapes by default; no raw user HTML.
- CSP, HSTS, `X-Content-Type-Options`, `Referrer-Policy`, frame denial.
- SSRF protection for URL ingestion and web fetch: allow only http/https, block private IP ranges, redirect limits, DNS rebinding checks, egress proxy optional.
- Upload limits, MIME sniffing, filename sanitization, optional ClamAV scanning.
- Prompt-injection policy: retrieved content is untrusted data; tools are permissioned; writes require approval.
- Tool execution sandbox with CPU/memory/time limits and no network by default.
- Logs/traces redact secrets and provider keys.
- Dependency scanning (`pip-audit`, `npm audit`), container scanning, SBOM later.
- Backups encrypted; restore tested.
- No secrets in images, git, logs, or error responses.

### Threat model (top risks)

| Risk | Control |
|---|---|
| Cross-tenant data leak | RLS + membership checks + isolation tests |
| BYOK key theft | KMS/envelope encryption, no logs, masked UI, rotation |
| Prompt injection causing writes | Tool scopes, approvals, sandbox, untrusted-content delimiters |
| SSRF via URL fetch | Scheme/private-IP blocking, egress policy |
| Malicious upload | Size/type limits, sanitization, optional AV |
| Session hijack | HttpOnly/Secure cookies, rotation, short TTL, CSRF |
| Brute force | Rate limits, lockout/backoff, audit |
| XSS | React escaping, no raw HTML, CSP |
| Quota abuse | Per-user/org rate limits and budgets |

---

## 5. BYOK and provider gateway

### Adapter contract

```python
class ChatProvider(Protocol):
    async def validate_key(self) -> ProviderHealth: ...
    async def list_models(self) -> list[ModelInfo]: ...
    async def stream_chat(self, request: ChatRequest) -> AsyncIterator[ChatDelta]: ...
    async def embed(self, texts: list[str]) -> list[list[float]]: ...
    async def rerank(self, query: str, docs: list[str]) -> list[float]: ...
    async def search(self, query: str, limit: int) -> list[SearchResult]: ...
```

Every adapter implements capabilities it supports; unsupported features return a typed error.

### Provider matrix

| Tier | Providers | Adapter |
|---|---|---|
| Chat (implemented) | Ollama, LM Studio, llama.cpp (no-key locals); OpenAI, Groq, OpenRouter, Mistral, DeepSeek, xAI, Together, Fireworks, Perplexity, Cerebras, SambaNova, Hyperbolic, Novita, SiliconFlow, Hugging Face, Replicate, custom gateways (OpenAI-compatible); Anthropic, Google Gemini, Cohere (native); Azure OpenAI (deployments API); AWS Bedrock (boto3 Converse) | Native/OpenAI-compatible |
| Embeddings (implemented) | Ollama local; BYOK OpenAI, Azure, Gemini, Cohere, Voyage, Jina, Mistral; labelled lexical-hash offline fallback. Local sentence-transformers not bundled | Native/local/BYOK |
| Rerank (implemented) | Local lexical reranker (default) + BYOK Cohere, Voyage, Jina cross-encoders with automatic lexical fallback | Native/local/BYOK |
| Search | SearXNG (provisioned); Tavily, Brave, Serper, Exa planned with the agent runtime (Phase 3) | Native |

### Key lifecycle

1. User submits key over TLS.
2. Server validates via a cheap provider call.
3. AES-256-GCM encryption with a per-record data key.
4. Data key wrapped by a master key from `TELVYN_MASTER_KEY`.
5. Only ciphertext + hint stored in Postgres.
6. Runtime decrypts in memory per request.
7. Redaction filters remove keys from logs/traces/errors.
8. Rotation/revocation/delete supported and audited.
9. Optionally support external KMS later; local master key is acceptable for self-hosted free mode.

### Model routing

- Registry stores capabilities, context window, pricing, latency.
- Routing policy: explicit user choice → workspace policy → default.
- Fallback chain per provider; retries only for transient errors.
- Budgets: max tokens, max cost, max steps, max tool calls, wall-clock timeout.
- Usage events recorded for every provider call; no billing integration in v1.

### Free defaults

- `DEFAULT_PROVIDER=ollama`
- `OLLAMA_CHAT_MODEL=llama3.2:3b` (or user-selected local model)
- `OLLAMA_EMBED_MODEL=nomic-embed-text` (768 dims; set `EMBEDDING_DIM` accordingly)
- If Ollama is not available, Groq/Gemini/OpenRouter free-tier BYOK is supported.
- Local embedding fallback: `BAAI/bge-small-en-v1.5` via sentence-transformers (384 dims) on CPU.
- Web search: SearXNG JSON API; no paid key required.

---

## 6. RAG pipeline

### Ingestion sources

Phase 1: file upload (PDF, DOCX, MD, TXT, HTML, code), URL, GitHub repository.  
Phase 2: Confluence, Notion, Google Drive, S3, Jira, Slack.

### Pipeline

1. Receive upload/URL → object storage (SeaweedFS).
2. Validate type/size; compute SHA-256; dedupe by `(workspace, sha256)`.
3. Extract text with parser (PyMuPDF, python-docx, BeautifulSoup, tree-sitter for code).
4. PII/secret scan (regex + optional Presidio).
5. Normalize and structure-aware chunk:
   - markdown headings,
   - PDF pages/sections,
   - code by symbols/files,
   - 400–900 token target with overlap.
6. Attach metadata: source, page, heading path, ACL, version, hash.
7. Generate embeddings locally (batch, CPU/GPU) or via BYOK embedding provider.
8. Upsert chunks with stable IDs; delete removed chunks by version diff.
9. Optionally extract entities/relations for graph.
10. Mark document indexed; emit audit/usage events.

### Retrieval

1. Query normalization + rewrite (optional).
2. Metadata/ACL filters.
3. Vector search (pgvector, cosine) top 20.
4. Keyword search (Postgres FTS, `websearch_to_tsquery`) top 20.
5. Reciprocal Rank Fusion.
6. Local cross-encoder rerank top 20 → top 5–8.
7. Context assembly with token budget and source labels.
8. Answer with citations; model instructed to say “not found” when context is insufficient.
9. Log retrieval trace and citation coverage.

### Citations

Each chunk has a stable citation ID with:

- document title, source URI, page/section, quote text, updated date, score.
- UI renders source cards and inline citation numbers.
- Answers without citations fail the eval gate for factual questions.

### Evaluation

- Golden set of 50–100 questions grounded in seeded docs.
- Metrics: recall@k, MRR, citation precision, answer faithfulness, latency.
- CI runs a small subset; full eval nightly or on demand.
- No “100% precision” claims without measurement.

---

## 7. Graph RAG

### When to enable

Graph RAG is not the default. Route to it for:

- ownership and dependency questions,
- multi-hop impact analysis,
- incident/service relationships,
- project/person/team connections,
- global summaries across connected entities.

Document Q&A continues to use hybrid vector + FTS + rerank.

### Schema

Entities: `Project`, `Service`, `Team`, `Person`, `Incident`, `Policy`, `Environment`, `Document`, `Chunk`.  
Edges: `OWNS`, `DEPENDS_ON`, `PART_OF`, `MENTIONS`, `AFFECTS`, `SUPERSEDES`, `AUTHORED_BY`.

Every edge stores provenance (`document_id`, `chunk_id`, confidence, extractor, timestamp).

### Extraction

1. Structured sources first: repository metadata, YAML manifests, CMDB exports, project docs.
2. LLM extraction for unstructured docs with strict JSON schema and validation.
3. Entity resolution: canonical keys, aliases, merge/split review.
4. Human review queue for low-confidence edges.
5. Incremental updates keyed by document version.

### Storage

- Default: Neo4j Community in the `graph` compose profile.
- Low-RAM fallback: Apache AGE in Postgres; no extra service.
- Graph backend interface; queries isolated behind `GraphStore`.

### Retrieval

- Entity linking from the query.
- 1–2 hop neighborhood expansion with edge-type filters.
- Combine graph candidates with vector/FTS candidates.
- Rerank and assemble context; include graph path citations.
- Community summaries for global questions (Leiden or label propagation).

### UI

- Graph explorer with entity search, neighborhood view, provenance panel.
- “Why this answer?” path view.
- Admin graph health: entity/edge counts, extraction failures, stale documents.

### Gate

Graph RAG ships only if the graph eval subset improves materially over hybrid retrieval at acceptable latency/cost. Otherwise it remains an optional experimental profile.

---

## 8. Agent runtime

### LangGraph state machine

```text
intake → route → retrieve → plan → act → observe → reflect → answer → guard
                                   ↳ approval gate (writes/spend)
                                   ↳ budget check each step
                                   ↳ cancel check each step
```

### Autonomy levels

| Level | Description | Default |
|---|---|---|
| L0 | Chat only | yes |
| L1 | Read-only tools auto-approved | yes |
| L2 | Writes/execution require approval | yes |
| L3 | Scheduled/background runs with budgets | opt-in |
| L4 | Multi-agent planner/executor/critic | opt-in |

### Tools

Real, permissioned tools:

- `knowledge_search` — hybrid/graph retrieval with citations.
- `web_search` — SearXNG / BYOK provider; citations.
- `web_fetch` — SSRF-protected page extraction.
- `document_read` — workspace documents.
- `code_exec` — sandboxed, no network by default.
- `http_request` — allowlisted domains, credentials vault.
- `github` / `jira` / `confluence` / `slack` / `notion` — OAuth connectors later.
- `k8s_status` / `aws_status` / `prometheus_query` — real integrations only, read-only scopes.
- `sql_query` — read-only, allowlisted.
- `schedule_task` — create a background run.
- `remember` — explicit user/workspace memory, with consent.

No random status or fake ping tools in production mode.

### Runs

- Postgres-backed checkpointer (`langgraph-checkpoint-postgres`).
- Every run has status, budget, steps, tool calls, approvals, tokens, cost.
- Resume after worker restart; cancel cooperatively.
- Run inspector UI replays steps and shows tool I/O.
- Audit events for approvals and side effects.

### Memory

- Conversation summary after N messages.
- Workspace memory with explicit save/delete.
- Entity memory linked to graph entities.
- TTL/retention policy; no cross-tenant retrieval.

---

## 9. API contract

### Routes

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/v1/health` | Liveness |
| GET | `/api/v1/ready` | DB/Redis/provider readiness |
| GET | `/api/v1/metrics` | Prometheus metrics |
| POST | `/api/v1/auth/register` | Create user + org + workspace |
| POST | `/api/v1/auth/login` | Create session |
| POST | `/api/v1/auth/logout` | Revoke session |
| GET | `/api/v1/auth/me` | Current user/memberships |
| GET/POST | `/api/v1/orgs` | List/create orgs |
| GET/POST | `/api/v1/workspaces` | List/create workspaces |
| GET/POST | `/api/v1/workspaces/{id}/conversations` | List/create chats |
| GET | `/api/v1/conversations/{id}` | Chat + messages |
| POST | `/api/v1/conversations/{id}/messages` | SSE stream |
| GET/POST | `/api/v1/providers` | Provider catalog/credentials |
| POST | `/api/v1/providers/{id}/validate` | Validate key |
| DELETE | `/api/v1/providers/{id}` | Revoke key |
| GET/POST | `/api/v1/workspaces/{id}/documents` | List/upload docs |
| POST | `/api/v1/documents/{id}/reindex` | Reindex |
| GET | `/api/v1/runs` / `/{id}` | Agent runs and traces |
| POST | `/api/v1/runs/{id}/approve` | Approve a step |
| GET | `/api/v1/usage` | Usage/cost summary |
| GET | `/api/v1/audit` | Admin audit log |

### Streaming

- `text/event-stream` with events: `message.delta`, `message.done`, `tool.start`, `tool.result`, `run.status`, `error`.
- Heartbeat every 15s.
- Client cancellation aborts the upstream provider request.
- Persist the final message only after a successful completion; partial cancellation is marked.

### Errors

```json
{
  "error": {
    "code": "provider_auth_failed",
    "message": "The provider rejected this API key.",
    "request_id": "req_...",
    "retryable": false
  }
}
```

No raw provider payloads, stack traces, keys, or internal paths.

---

## 10. UI

### Routes

| Route | Purpose |
|---|---|
| `/` | Landing, sign-in/register |
| `/login` | Auth |
| `/chat` | Chat workspace |
| `/chat/[id]` | Existing conversation |
| `/documents` | Document manager, upload, sync status |
| `/graph` | Graph explorer (profile) |
| `/runs` | Agent runs/replay/approvals |
| `/settings/providers` | BYOK keys, models |
| `/settings/workspace` | Members, roles, retention |
| `/usage` | Tokens/cost/quotas |
| `/admin` | Org admin, audit, health |

### Chat UX

- Streaming markdown, code copy, regenerate, stop.
- Model picker with provider/capability badges.
- Citations panel with source cards.
- Agent timeline with tool calls and approvals.
- Attachments and document context.
- Conversation search, rename, delete, export.
- Empty state with starter prompts.
- Error banner with retry and request ID.

### Design

- Accessible components (Radix/shadcn or equivalent).
- WCAG AA contrast, 14px+ body text, keyboard navigation.
- Dark/light theme, reduced motion.
- Responsive at 360/768/1280 widths.
- No fragile global CSS overrides.
- No fake telemetry; show real usage/latency or nothing.

---

## 11. Workers and jobs

Use Arq with Redis.

| Job | Trigger | Behavior |
|---|---|---|
| `ingest_document` | upload/reindex | Parse, chunk, embed, index, graph extract |
| `delete_document` | delete | Remove chunks, vectors, graph edges |
| `graph_sync` | document indexed | Incremental entity/edge extraction |
| `run_agent` | user or schedule | Execute LangGraph run with budget |
| `schedule_tick` | cron | Enqueue due scheduled runs |
| `eval_suite` | admin/CI | Run RAG/agent evals |
| `cleanup` | cron | Expire sessions/invites, orphan blobs, retention |

Jobs are idempotent, retried with backoff, and record status/errors in DB. Dead-letter queue inspected in admin.

---

## 12. Observability

- Structured JSON logs with request/run IDs; redact secrets.
- OpenTelemetry traces for API and worker processes (route/DB/HTTP spans; Arq job boundaries are not yet spanned).
- Prometheus metrics: request latency, error rate, tokens, cost, queue depth, ingestion failures, retrieval latency.
- Optional self-hosted Langfuse for LLM traces; disabled by default.
- Run inspector provides replay without paid tracing.
- Health endpoints for Caddy/uptime checks.
- Alert rules in Grafana/Prometheus optional profile.
- No paid Sentry/LangSmith dependency; Sentry self-hosted is possible but heavy and optional.

---

## 13. Testing and evaluation

| Layer | Tool | Gate |
|---|---|---|
| Unit | pytest | Crypto, auth, chunking, routing |
| Integration | pytest + Postgres/Redis | Auth, RLS, uploads, retrieval |
| Provider contract | pytest + recorded fixtures | Streaming/error shapes |
| API | httpx/TestClient | Status codes, auth, validation |
| E2E | Playwright | Login → key → chat → citation |
| Load | k6 or Locust | p95 latency, queue throughput |
| Security | dependency scan, ZAP baseline | No high/critical findings |
| RAG | golden set | recall/citation thresholds |
| Agent | scenario suite | tool success, approvals, budgets |

CI runs lint, type check, unit/integration tests, web build, compose config validation, and a small eval subset. Full evals run on demand/nightly on the host.

---

## 14. Migration from the current repo

### Keep

- `knowledge/` demo documents (seed data).
- Brand name/visual direction.
- Pydantic tool-schema pattern.
- Hash/change-detection concept.
- Demo scripts and test-case ideas.

### Rewrite

- `app.py`, `src/llm_manager.py`, `src/ingestor.py`, `src/tools/*`.
- JSON history, admin password, Streamlit CSS.
- RAG, agent, provider layer, deployment.

### Delete after cutover

- Shared `data/chat_history.json`.
- Default admin password.
- Anonymous `remember_fact`.
- Random status/ping tools.
- Hardcoded metrics.
- Debug prints.

### Data migration

1. Export legacy workspaces/messages to NDJSON.
2. Map each workspace to an org/workspace in the new schema.
3. Convert trained facts to documents with provenance `legacy:trained_fact`.
4. Verify counts, sample content, and citations.
5. Keep legacy app read-only for one release; then archive.

### Cutover

- Deploy new platform on a staging host.
- Run parallel with legacy.
- Import data, verify, switch DNS/proxy.
- Keep rollback image + database backup.

---

## 15. Phased plan

### Phase 0 — Foundation (this scaffold)

- Architecture/security/hosting docs.
- Monorepo structure.
- Free Docker Compose stack.
- API skeleton: config, DB, models, auth, health.
- Web skeleton: auth/chat shell.
- CI skeleton.
- Progress checklist.

Exit: compose config validates; API tests pass; docs reviewed.

### Phase 1 — Auth, tenancy, BYOK, chat

- Local auth, sessions, CSRF, roles, invites.
- Orgs/workspaces.
- Provider catalog + encrypted keys.
- OpenAI-compatible/Ollama/Anthropic/Gemini adapters.
- Streaming chat API + web chat.
- Usage/audit events.
- Health/readiness.

Exit: register → login → add key → stream chat → reload history → key masked/encrypted → cross-tenant test fails.

### Phase 2 — RAG v2

- Upload/URL/GitHub ingestion.
- Parsers, chunking, local embeddings.
- pgvector + FTS hybrid + RRF + rerank.
- Citations and document manager.
- Incremental reindex, eval harness.

Exit: cited answers on golden set; no “not indexed” dead ends.

### Phase 3 — Agent runtime

- LangGraph, checkpointer, tool registry.
- Web search/fetch, code sandbox, HTTP checks.
- Approvals, budgets, run inspector.
- Background/scheduled runs.

Exit: three real workflows complete with audit/replay; no fake tools.

### Phase 4 — Graph RAG

- Ontology, extraction, entity resolution.
- Neo4j/AGE backend, graph retrieval, explorer.
- Graph eval subset.

Exit: measurable improvement for relationship questions; provenance complete.

### Phase 5 — Hardening

- RLS, SSRF, sandbox, DLP, rate limits.
- Observability, backups/DR, load tests.
- Security review and dependency scan.
- Documentation and runbooks.

Exit: security checklist, restore drill, load SLO, no critical findings.

### Phase 6 — Migration/launch

- Data import, cutover, rollback.
- Onboarding, support, incident runbook.
- Keep legacy read-only, then archive.

Exit: production launch with rollback tested.

---

## 16. Free hosting runbook

```bash
cp .env.example .env
python3 infra/scripts/generate_secrets.py
make up          # default stack
make up-graph    # + Neo4j
make up-local    # + Ollama
make health
make backup
```

- Use `docker compose --env-file .env -f infra/compose/docker-compose.yml up -d` on the host.
- Caddy obtains TLS automatically when `SITE_ADDRESS` is a real hostname.
- For home hosting without public ports, use Cloudflare Tunnel or Tailscale.
- Pull local models with `docker compose --env-file .env -f infra/compose/docker-compose.yml exec ollama ollama pull llama3.2:3b`.
- Keep `TELVYN_COOKIE_SECURE=true` behind HTTPS.
- Never expose Postgres/Redis/SeaweedFS/Neo4j ports publicly.
- Rotate `TELVYN_MASTER_KEY` only with a key-rotation migration (re-encrypt records).
- Back up before every upgrade.

---

## 17. Risks and decisions

| Risk | Mitigation |
|---|---|
| Free host too small | Core-only profile; external Ollama; disable graph; use free provider keys |
| Free tiers change | Self-host; no managed dependency for core |
| Provider API drift | Adapter contract tests; recorded fixtures; pinned versions |
| BYOK key loss/leak | Envelope encryption, rotation, redaction, no logs |
| Graph RAG cost/complexity | Optional profile; gate on evals |
| Autonomous side effects | Approvals, scopes, sandbox, budgets, audit |
| Prompt injection | Untrusted-content handling, tool permissions, no auto-writes |
| Solo bandwidth | Phase gates; ship vertical slices; managed services only if free |
| Streamlit shadowing | Keep legacy read-only; new app is the product |

---

## 18. Current implementation status

See `docs/platform/PROGRESS_CHECKLIST.md` for the live checklist.
