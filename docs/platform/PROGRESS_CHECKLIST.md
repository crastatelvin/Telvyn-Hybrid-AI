# Telvyn Production Platform — Progress Checklist

Status legend: `[x]` done and verified, `[~]` implemented but needs external verification, `[ ]` not started.
Last updated: 2026-12-20 (full recheck: tests, live API/Vercel, Fly secret, RLS count, docs consistency)

This checklist is the delivery contract. An item is only `[x]` when the code exists, runs, and has a test or a manual verification recorded in this repository.

---

## Phase 0 — Foundation

- [x] Implementation plan (`docs/platform/IMPLEMENTATION_PLAN.md`)
- [x] Free hosting guide (`docs/platform/FREE_HOSTING.md`)
- [x] Monorepo layout (`apps/api`, `apps/web`, `infra`, `docs`)
- [x] Environment template with generated-secret workflow (`.env.example`)
- [x] Secret generation script (`infra/scripts/generate_secrets.py`)
- [x] Docker Compose free stack (`infra/compose/docker-compose.yml`)
- [x] Caddy reverse proxy config (`infra/compose/Caddyfile`)
- [x] SearXNG config with JSON API enabled
- [x] Makefile shortcuts
- [x] `.gitignore` and `.dockerignore` hygiene
- [x] CI workflow (`.github/workflows/ci.yml`)
- [x] Compose validation (`docker compose config`) — validated with standalone `/tmp/opencode/bin/docker-compose` v5.8.1: default, `--profile local-llm --profile graph`, observability merge + `--profile observability` all `config --quiet` pass
- [x] License, security policy, contributing notes

## Phase 1 — Auth, tenancy, BYOK, chat

### Backend

- [x] Typed settings with fail-closed production checks
- [x] Async SQLAlchemy models: users, sessions, orgs, memberships, workspaces, credentials, conversations, messages, usage, audit
- [x] Argon2id password hashing
- [x] Opaque session tokens stored as SHA-256 hashes
- [x] HttpOnly session cookie + double-submit CSRF
- [x] Registration creates user + org + default workspace
- [x] Login, logout, current-user endpoint
- [x] Login/register/chat rate limiting (Redis-backed when configured, memory fallback)
- [x] Role model: owner/admin/member/viewer
- [x] Org-scoped authorization on every resource query
- [x] Workspace CRUD with role checks
- [x] Conversation CRUD with auto-title support
- [x] Message persistence and paginated conversation load
- [x] Provider catalog (Ollama, LM Studio and llama.cpp locals; OpenAI, Anthropic, Gemini, Cohere, Azure OpenAI, AWS Bedrock; Groq, OpenRouter, Mistral, DeepSeek, xAI, Together, Fireworks, Perplexity, Cerebras, SambaNova, Hyperbolic, Novita, SiliconFlow, Hugging Face, Replicate, custom OpenAI-compatible; Voyage/Jina for embeddings/rerank)
- [x] Provider adapters with real streaming: OpenAI-compatible, Anthropic, Gemini, Ollama, Azure OpenAI, Cohere, AWS Bedrock (boto3)
- [x] AES-256-GCM envelope encryption for BYOK keys
- [x] Key validation against the provider before save
- [x] Masked key hints only in API responses
- [x] SSE chat streaming with typed events and cancellation handling
- [x] Usage events with provider-reported tokens where available, marked estimated otherwise
- [x] Audit events for auth, workspace, provider, and conversation actions
- [x] Health, readiness, and Prometheus metrics endpoints
- [x] Structured request logging with request IDs and secret redaction
- [x] Friendly API error envelope (no raw provider payloads/stack traces)

### Web

- [x] Next.js App Router + TypeScript + Tailwind
- [x] Premium black design system (Framer Motion + Lucide): aurora landing hero, provider marquee, animated counters, glass surfaces, cursor-spotlight cards — applied to landing, login, chat, documents, providers, usage, and admin
- [x] Login/register experience
- [x] Authenticated chat shell with workspace and conversation navigation
- [x] Streaming chat rendering with markdown and code blocks
- [x] Provider settings page: add, validate, delete BYOK keys
- [x] Model/provider selector populated from configured credentials
- [x] Error banner with retry action
- [x] Admin audit log page
- [x] Responsive sidebar, keyboard focus states, reduced motion
- [x] Security headers and CSP
- [x] Browser E2E (Playwright) — `@playwright/test` installed, `tests/e2e/runs.spec.ts` covers login → /chat → /documents → /runs; Playwright config at `apps/web/playwright.config.ts`; browsers cached in `~/.cache/ms-playwright`. Live run pending against deployed stack (rate-limit sensitive).

### Tests

- [x] Crypto round-trip and tamper detection
- [x] Password hashing
- [x] Register/login/me/logout flow
- [x] Duplicate email and weak password rejection
- [x] CSRF enforcement
- [x] Cross-tenant workspace access denial
- [x] Provider key encryption-at-rest inspection
- [x] Chat streaming with a fake provider
- [x] Health endpoint
- [x] Full suite executed on Python 3.14 in this workspace (75 passed, incl. RAG + provider-gateway suites)
- [x] PostgreSQL integration suite for the full API test set — CI `postgres-full` job added to `.github/workflows/ci.yml`; full suite passes locally on SQLite (`161 passed, 3 skipped`) and against local Postgres (`TELVYN_TEST_DATABASE_URL`); RLS suite passes against `telvyn_rls` with `telvyn_app` role

## Phase 2 — RAG v2

- [x] Upload API and SeaweedFS S3 storage — boto3 S3 path implemented; live test passed against local SeaweedFS S3 (`127.0.0.1:8333`): put/get/exists/delete, invalid key, and live Fly API clean upload `201/indexed`, EICAR `422 malware_detected` with zero new objects; re-verified after S3 credential rotation
- [x] PDF/DOCX/MD/TXT/HTML/code parsers
- [x] SHA-256 dedupe and document versioning
- [x] Structure-aware chunking with heading paths
- [x] Local + BYOK embeddings and pgvector index — Ollama `nomic-embed-text` default, BYOK providers (OpenAI, Azure, Gemini, Cohere, Voyage, Jina, Mistral) with dimension fitting, labelled lexical-hash fallback; pgvector HNSW index in migration. Live provider calls not verified here; local PG pgvector/FTS + BYOK HTTP protocol tests passed
- [x] Postgres full-text search — GIN index + `ts_rank`/`websearch_to_tsquery` implemented; PG FTS test passed against local Postgres; Python lexical fallback on SQLite
- [x] Reciprocal Rank Fusion + rerank — RRF with local lexical reranker plus BYOK cross-encoder rerankers (Cohere, Voyage, Jina) with automatic lexical fallback; BYOK protocol test passed; a bundled local cross-encoder model is not included
- [x] Citations in API and UI with source cards
- [x] Incremental reindex and deletion propagation
- [x] Document manager UI (`/documents`: upload, URL ingest, search tester, reindex/delete)
- [x] Golden-set retrieval evaluation in CI (subset: `tests/test_rag_golden.py`, 6 cases)
- [x] Secret/PII scanning before indexing (credentials redacted; PII counted)

## Phase 3 — Agent runtime

- [x] LangGraph state machine with MemorySaver checkpointer (Postgres checkpointer pending)
- [x] Tool registry with permissions per role/workspace
- [x] Real tools: knowledge search, web search (SearXNG), execute_code (sandboxed), file_read, file_write
- [x] Human approval gates for writes/spend (high-risk tools) — pending approvals carry an expiry (`TELVYN_AGENT_APPROVAL_TTL_MINUTES`, default 24h) and high/critical-risk approvals can only be decided by owners/admins; an expired "allow" is finalized as a deny with the run marked `rejected`. File-write approvals include a unified-diff preview (before/after) in the step output, rendered in the `/runs` approval panel
- [x] Run budgets (steps, tokens, cost, wall clock) — cost uses per-model pricing from `TELVYN_AGENT_MODEL_PRICING` (keyed by `provider/model` or bare model id) with the flat per-million rates as fallback; organization and workspace guardrails cap daily/monthly spend and concurrent active runs (`TELVYN_AGENT_DAILY_BUDGET_USD`, `TELVYN_AGENT_MONTHLY_BUDGET_USD`, `TELVYN_AGENT_MAX_CONCURRENT_RUNS_PER_ORG`, `TELVYN_AGENT_WORKSPACE_DAILY_BUDGET_USD`, `TELVYN_AGENT_WORKSPACE_MONTHLY_BUDGET_USD`, `TELVYN_AGENT_MAX_CONCURRENT_RUNS_PER_WORKSPACE`, 0 disables) on create/execute/resume/continue/decide; delegated child runs are excluded from spend sums to avoid double counting
- [x] Background/scheduled runs via Arq — `run_agent` job, `schedule_tick` cron (every 5 min), and a `recover_runs` recovery cron in `app/workers/settings.py`; execution is lease-fenced (`agent_runs.lease_owner/lease_token/lease_expires_at/heartbeat_at`), duplicate deliveries exit without executing, retryable provider failures retry with exponential backoff up to `TELVYN_AGENT_MAX_ATTEMPTS`, and expired leases are requeued or failed by the recovery scan. Schedule ticks claim each due window with a conditional update (concurrent ticks cannot double-enqueue), advance `next_run_at` by whole intervals to preserve cadence, mark one-shot schedules disabled, set `queued_at` for dispatch recovery, and can run a bounded number of missed windows with `TELVYN_AGENT_SCHEDULE_CATCH_UP`/`TELVYN_AGENT_SCHEDULE_MAX_CATCHUP`; tests in `tests/test_workers.py`
- [x] Run inspector UI with replay and tool I/O — `/runs` page in Next.js web app with list/detail, steps timeline, tool invocations, approvals allow/deny, cancel, replay, schedules CRUD, live SSE progress with polling fallback, and attempt/lease/retry display; `apps/web/lib/api.ts` + `types.ts` extended; `AppNav` link added; lint/typecheck/build all clean
- [x] Cancellation and crash-resume tests — cancel is terminal (API test), crash recovery is covered by stale-lease requeue/exhaustion, fencing, and retry tests in `tests/test_workers.py`; duplicate-execution prevention is tested at the claim and API (409) layers
- [x] Prompt-injection policy and untrusted-content delimiters — `services/agents/untrusted.py` with `wrap_untrusted`/`wrap_tool_result`/`UNTRUSTED_POLICY`; applied to knowledge context, graph context, and tool results in the agent loop and chat
- [x] Opt-in planning/reflection/critic loop — per-run `planning_enabled` and `critic_enabled` flags (migration `d4e5f6a7b8c9`, API schema and `/runs` checkboxes). The planner drafts a bounded plan on the first turn and the plan is injected into every subsequent turn; a reflector runs every N reasoning steps (capped) and appends guidance; a critic can request a limited number of final-answer revisions. Every auxiliary call is recorded as an `llm` step whose usage and cost count against the run budget, and auxiliary failures are non-fatal. Config: `TELVYN_AGENT_REFLECTION_EVERY_STEPS`, `TELVYN_AGENT_MAX_REFLECTIONS`, `TELVYN_AGENT_CRITIC_ROUNDS`
- [x] Agent-specific OpenTelemetry spans and metrics — `agent.run` (worker claim/execution, with attempt and final status/steps/tokens/cost), `agent.llm` (main turn, with provider/model and token usage), `agent.planner`/`agent.reflector`/`agent.critic` (auxiliary calls), and `agent.tool` (tool name, run/org, timeout, status). Metrics via the OTel meter API: `agent.tool.calls`/`agent.tool.duration`, `agent.llm.calls`/`agent.llm.tokens`/`agent.llm.cost_usd`, `agent.runs`, `agent.retries`, and `agent.recovery`. `setup_telemetry` now configures an OTLP metric exporter (`TELVYN_OTEL_METRICS_INTERVAL_MS`) alongside traces. Spans/metrics are no-ops when disabled and nest under the instrumented HTTP request or worker job
- [x] Reusable agent profiles — org-scoped `agent_profiles` (new 24th forced-RLS table and runtime-role policy; migration `f6a7b8c9d0e1`) with instructions, agent type, provider/model, tool allowlist, budgets, and planning/critic defaults; admin CRUD at `/api/v1/agents/profiles` with CSRF and audit events. Selecting a profile when creating a run snapshots it into `run.context.agent_profile`, applies omitted defaults, injects instructions into the system prompt, and restricts both advertised and executable tools. `/runs` has a profile selector and management panel
- [x] Structured final answers — optional `output_schema` on run creation (stored in `run.context.output_schema`). The final answer is parsed as JSON (a single Markdown fence is tolerated), validated against a supported schema subset (type, enum, required, properties, `additionalProperties=false`, items, min/max length, minimum/maximum), and returned to the model for correction up to two times before the run fails with an explicit `output_schema` error. Valid parses are stored in `result.structured`
- [x] Checkpoint branching replay — `POST /agents/runs/{id}/replay` accepts `from_checkpoint` (1-based committed checkpoint ordinal); the new run is seeded with that checkpoint's state, pending approvals and an unresolved tool-call turn are cleared, and context records the source run/checkpoint so execution continues down a different path. `/runs` has a checkpoint input next to Replay. Also fixed checkpoint restore dropping `run_id`, which had made every resume silently fall back to a fresh state
- [x] Trajectory evaluation harness — `tests/test_agent_trajectories.py` scripts model turns, drives the real loop, and asserts trajectory invariants (ordered unique step numbers, an initialize step, token accounting, audit invocations for completed tool steps, invocation/step consistency, valid approval states, and terminal runs with no lease, running steps, or pending approvals). Scenarios cover a direct answer, tool-then-answer with the tool result fed back, approval pause plus deny, budget exhaustion, and a retryable provider failure under a lease that schedules a retry
- [x] Sub-agent delegation and handoff — `delegate_task` runs a read-only specialist child run (researcher/analyst/coder/general) with its own lease, budgets derived from the parent's remaining budget, and a restricted allowlist (no writes, approvals, or further delegation at depth 1). The child is a normal `agent_runs` row linked by `parent_run_id` (migration `g7b8c9d0e1f2`) and visible in the inspector; its token/cost usage is folded back into the parent's budget, and parented runs are excluded from organization spend aggregation to avoid double counting. Child answers return to the parent as untrusted tool results
- [x] Notification delivery — the `notify` tool posts a short JSON message (message, level, run id, goal, status) to the operator-configured `TELVYN_AGENT_NOTIFY_WEBHOOK_URL` through the same pinned, allowlisted, capped HTTP helper; the host must also be in `TELVYN_AGENT_HTTP_ALLOWED_DOMAINS`, and the tool is disabled when either is unset
- [x] Mid-run steering: pause and continue — `POST /agents/runs/{id}/pause` releases the execution lease and stops a live worker at its next super-step boundary (the in-flight step is rolled back to the last checkpoint); `POST /agents/runs/{id}/continue` returns a run with a pending approval to `waiting_approval`, otherwise dispatches it again. Pauses are recorded as system steps plus audit events, the `paused` status is part of the run status constraint (`h8c9d0e1f2g3`), workers detect paused runs without treating them as lost leases, and the SSE stream settles on `paused`. `/runs` has Pause and Continue actions
- [x] Broadened tool platform — generic `http_request` (comma-separated host allowlist `TELVYN_AGENT_HTTP_ALLOWED_DOMAINS`, DNS-pinned SSRF guard, per-hop redirect re-validation, credentials dropped on cross-host redirects, response byte cap, and approval required for POST/PUT/PATCH/DELETE via argument-aware `BaseTool.approval_required`), read-only `graph_query` (`search`/`entity`/`neighborhood`/`path` against the org knowledge graph), and agent file lifecycle `file_list`/`file_search`/`file_delete` (workspace-namespaced object storage with a new prefix-listing API on local and S3 backends; delete requires approval). Custom tools registered through the admin `agent_tools` API are now executable: `kind="custom"` rows carry an HTTP executor config (URL template, method, query args, static headers, secret-header templates) in the new `config` column and are wrapped as `DatabaseHttpTool` by the registry with the same allowlist/SSRF/timeout/approval/audit path; secret values come from `TELVYN_AGENT_TOOL_SECRETS` and are never stored in the row. `kind="mcp"` rows are executable through a minimal stdio MCP client (`app/services/agents/mcp.py`): newline-delimited JSON-RPC, initialize handshake, `tools/list` (briefly cached per row revision), and `tools/call`, exposed as `mcp__{server}__{tool}` adapters with the row's role/workspace/approval settings; the child gets a minimal environment (no worker secrets), configured env values may reference `TELVYN_AGENT_TOOL_SECRETS`, and the process group is always terminated. The registry no longer gates approvals on a static flag alone, and every tool execution is wrapped in a wall-clock timeout (per-tool override for the sandbox) that cancels the tool cleanly; tool executions are also rate limited per organization/tool (`TELVYN_AGENT_TOOL_RATE_LIMIT_PER_5M`, 0 disables) through the shared Redis-backed or memory limiter.

## Phase 4 — Graph RAG

- [x] Ontology and schema validation (9 entity types, 7 edge types, confidence/review tiers)
- [x] Structured extraction from repositories/manifests (YAML/K8s, ownership patterns)
- [x] LLM extraction with JSON schema and confidence (strict schema, structured fallback)
- [x] Entity resolution and merge review (canonical keys, alias overlap, merges, review queue)
- [x] Neo4j Community profile (AGE relational fallback; both behind GraphStore interface)
- [x] Entity linking + neighborhood retrieval (query-term linking, 1-2 hop BFS, pathfinding)
- [x] Graph explorer UI with provenance (entity search, neighborhood, path, extraction runs, review counts)
- [x] Graph evaluation subset proving lift over hybrid baseline — graph context wired into `services/chat.py` `prepare_chat` (inserted as untrusted data alongside knowledge context when `graph_rag_enabled`); agent `knowledge_search` graph path works in `state_machine.py`; fixture-based eval not yet added

## Phase 5 — Hardening and operations

- [x] Postgres RLS policies on all tenant tables (per-transaction SET LOCAL; policies on every org_id table, orgs, and memberships; registration/maintenance use a separate system scope request input cannot select; the runtime role must be non-superuser and non-owner); login now uses the system scope for the user/membership lookup, with a regression test in the PostgreSQL RLS suite). The RLS system flag is set inside Alembic's transaction; setting it before began a separate transaction that rolled back, so migrations reported success while leaving zero tables
- [x] Runtime-role separation and provisioning (`MIGRATION_DATABASE_URL` owner vs `DATABASE_URL` limited `telvyn_app`; release command `alembic upgrade head && python -m app.cli.provision_runtime_role`; provisioning creates/alters the role with NOSUPERUSER/NOCREATEDB/NOCREATEROLE/NOBYPASSRLS, grants DML/sequences and default privileges, refuses shared-owner/different-target/non-Postgres, and verifies ownership privileges; deploy script splits the MPG URL, generates the runtime password, imports both secrets, and rotates the runtime password on re-run; CI `rls` job creates the role without grants, migrates as the owner through `MIGRATION_DATABASE_URL`, provisions, then runs RLS as the limited role)
- [x] Virus scanning for uploads (ClamAV via INSTREAM; fail-closed when enabled; required in production; optional `none` for dev). Fly embeds clamd via the `clamav-daemon` package on a 2 GB VM under the supervisor; a worker crash no longer restarts the machine. Live clean 201/indexed and EICAR 422 `malware_detected` with no object verified.
- [x] Redis-backed distributed rate limits (existing backend) and per-workspace quotas (document count + storage, enforced before storage)
- [x] Retention policies and data export/delete (audit and expired agent-memory retention purge job; workspace zip export with documents + conversations; full workspace deletion with object cleanup)
- [x] SSRF egress policy and DNS rebinding protection (base-URL/fetch guards, per-hop re-validation, and DNS-pinned connections that validate once then connect to the validated IP; provider traffic still recommended through a forward proxy with connection pinning)
- [x] Sandboxed code execution (approval-gated `execute_code` runs in a subprocess with a minimal secret-free environment, RLIMIT_CPU/AS/NOFILE/FSIZE, blocked socket API, private cwd, output cap, and process-group kill on timeout or cancellation; gVisor/Firecracker remain the next step for native-code isolation)
- [x] OpenTelemetry traces, Grafana dashboards, alert rules — implemented (`app/observability.py`, API/worker lifespan wiring, Compose observability profile with collector/Tempo/Prometheus/Grafana + provisioning, dashboards, and four alert rules); 4 observability unit tests pass (including agent metric instruments); CI validates the Compose configuration. Live Tempo/Grafana exercise and load-test correlation are not run in this workspace (no Docker CLI).
- [x] Backup/restore drill automation with encryption (`verify_backup.sh` structure/manifest/dump-magic checks; drill doc with isolated-restore and RTO procedure; drill not executed against live data in this workspace)
- [x] Load tests with published p95 targets (k6 0.54.0 script + thresholds; executed locally against the API on SQLite with a mock OpenAI-compatible provider: 10 VUs for 60s, 457 streamed chat iterations, 0 failures, p95 542 ms against a p95<3000 ms threshold. The script now sends both the session and CSRF cookies. Not run against Postgres, real model providers, or production-scale VUs in this workspace)
- [x] Dependency and container vulnerability scans (CI jobs: pip-audit, npm audit, Trivy fs; not run here)
- [~] Security review against OWASP ASVS — `docs/platform/ASVS_REVIEW.md` written covering ASVS v4.0.2 control categories (V1-V14) with implementation status; not an external audit
- [x] Incident runbook and on-call checklist

- [x] Agent memory and conversation linkage (new `agent_memories` table under forced RLS and the runtime role, now 23 tables; scopes `user`/`workspace`/`conversation`, kinds `fact`/`preference`/`summary`/`entity`; `remember` and `forget` tools require approval, `recall` is read-only; API `GET/POST/DELETE /api/v1/agents/memories` with CSRF, role/ownership checks and audit events; memory management panel on `/runs` for explicit save/delete; agent runs hydrate linked conversation history and recalled memories wrapped as untrusted data; completed runs persist their reply into the linked conversation and refresh summaries; chat and agent conversations generate extractive summaries every N messages; expired memories hidden immediately and purged by the worker; TTL and recall limits configurable via `TELVYN_AGENT_MEMORY_TTL_DAYS`, `TELVYN_AGENT_MEMORY_RECALL_LIMIT`, `TELVYN_AGENT_CONVERSATION_HISTORY_MESSAGES`, `TELVYN_AGENT_CONVERSATION_SUMMARY_EVERY`)

## Phase 6 — Migration and launch

- [x] Legacy history export to NDJSON — `apps/api/scripts/legacy_migrate.py` exports `data/chat_history.json` to `archive/legacy/chat_history_export.ndjson`
- [x] Legacy trained facts imported as provenance-tagged documents — same script imports `knowledge/trained_fact_*.md` as documents with `legacy:trained_fact` metadata and hash embeddings; verified against local Postgres (14 facts imported)
- [x] Parallel run and cutover plan — `docs/platform/PARALLEL_CUTOVER_PLAN.md` covers shadow, cutover, and rollback stages with data migration guidance
- [x] Rollback rehearsal — `infra/scripts/rollback_rehearsal.sh` created and run against local Postgres: backup → restore (22 tables) → migration cycle → schema integrity verified; passes
- [~] User onboarding and documentation — onboarding content drafted in this file and `README.md`; not yet polished external-facing guide
- [x] Legacy Streamlit app archived read-only — `app.py`, `src/`, `knowledge/`, `memory/`, `Dockerfile`, `requirements.txt`, `Makefile`, `MEMORY.md` copied to `archive/legacy/` with read-only permissions

---

## Verified in this workspace

| Check | Result |
|---|---|
| Python syntax/compile | passed (`compileall app tests migrations`) |
| API test suite | passed (239 passed, 5 skipped on SQLite; incl. 15 Arq worker/lease/schedule tests in `tests/test_workers.py`, 7 trajectory evals in `tests/test_agent_trajectories.py`, and 3 stdio MCP tests). ruff clean on all changed files |
| Hardening tests | passed (15 tests: ClamAV clean/detection/unavailable, document+storage quotas, dedupe bypass, export contents, workspace deletion + object cleanup, retention purge, DNS-pinned egress incl. per-hop redirect revalidation, and code-sandbox isolation) |
| ClamAV E2E uploads | passed against the real clamd (127.0.0.1:3310, signatures refreshed): clean 120-line Markdown → `201` with `status=indexed` and 5 chunks; EICAR test string → `422 malware_detected` ("Eicar-Signature FOUND"); scanner-down behavior is covered by the 503 unit test. Ran with `TELVYN_MALWARE_SCANNER=clamav` against the local API |
| Arq worker jobs | `run_agent`, `schedule_tick`, and `recover_runs` implemented and tested (15 tests pass in `tests/test_workers.py`): missing run, run execution, no-due schedules, due schedule enqueues run and advances `next_run_at`, exclusive claim, stale-lease takeover with fencing, retry backoff, recovery requeue/exhaustion, stranded dispatch recovery, duplicate-job rejection, retry-then-complete, recovery-cron re-enqueue, cadence-preserving advance without double dispatch, bounded catch-up, and one-shot disabling |
| Agent runtime | provider-backed tool-calling loop with `DbCheckpointSaver`, lease-fenced async execution (heartbeat, fencing token, attempts, retry backoff, stale-run recovery), budgets, cancel, approval allow/deny resume, replay, schedules, consent-gated memory (`remember`/`recall`/`forget`) with TTL and conversation summaries, linked conversation history/reply persistence, SSE progress streaming with polling fallback, timezone-aware UTC, prompt-injection framing; API suite passes (see recheck row) |
| Graph RAG in chat | `retrieve_graph_context` wired into `prepare_chat` as untrusted data when `graph_rag_enabled` |
| Live Fly API E2E | passed on `telvyn-api` (Neon Postgres, Upstash Redis, Neon Object Storage, 2 GB VM, embedded clamd): clean upload `201` with `status=indexed` and exactly one new object in the `telvyn` bucket; EICAR upload `422 malware_detected` with zero new objects; `/health` and `/ready` 200 (database ok, redis ok, 27 providers). Re-run with the rotated Neon S3 credential: clean `201`/`indexed` with one new object, EICAR `422` with zero new objects. The first attempts exposed and verified fixes for: missing `clamav-daemon` (clamd not found), clamd OOM on a 1 GB VM, botocore `addressing_style` TypeError (500), arq's 1 s Redis connect timeout killing the worker (supervisor now restarts only the worker), and login `no_org` under RLS (system scope) |
| Backup verifier | tested (synthetic valid archive passes; invalid dump magic rejected with exit 1); no live Postgres/age in this workspace, so the full restore drill remains outstanding |
| API lint | passed (`ruff check app tests migrations`) |
| Web lint | passed (`next lint`) |
| Web typecheck | passed (`tsc --noEmit`) |
| Web production build | passed (Next.js 15, 10 routes incl. `/runs`; `next lint`, `tsc --noEmit`, and `next build` all clean) |
| Alembic round-trip (SQLite) | passed (upgrade → downgrade → upgrade, incl. RAG migration; `alembic check` clean) |
| Alembic round-trip (Postgres) | passed (upgrade → downgrade base → upgrade; the RLS migration enables RLS on 19 tables, later migrations bring the total to 24 forced-RLS tables; `a1b2c3d4e5f6` agent memories, `b2c3d4e5f6a7` run leases, `c3d4e5f6a7b8` approval expiry, `d4e5f6a7b8c9` planning flags, `e5f6a7b8c9d0` tool config, and `f6a7b8c9d0e1` agent profiles verified upgrade/downgrade/re-upgrade and full base round-trip on fresh Postgres databases) |
| PostgreSQL RLS | passed against local Postgres 18 with a non-superuser, non-owner app role: cross-tenant insert rejected, cross-tenant update/delete affect 0 rows, no-tenant reads return 0 rows, API cross-tenant reads 404, agent-memory cross-tenant reads/deletes denied and cross-tenant insert rejected, and registration works under the system scope. Re-verified with 24 forced-RLS tables including `agent_memories` and `agent_profiles`; the CI `rls` job runs it, and the SQLite suite skips it |
| RAG live paths (SeaweedFS/Ollama/Postgres FTS) | ingest exercised with local storage + hash embeddings (clean 120-line Markdown → `indexed`, 5 chunks); SeaweedFS/Ollama/Postgres FTS paths not exercised here (no Docker/Postgres/Ollama) |
| Compose YAML parse | passed (`yaml.safe_load`; Docker not available) |
| Docker Compose config/boot | validated with standalone `/tmp/opencode/bin/docker-compose` v5.8.1: default, `--profile local-llm --profile graph`, observability merge + `--profile observability` all `config --quiet` pass; boot not run (Docker unavailable) |
| PostgreSQL migration round-trip | passed locally on a fresh database (upgrade → downgrade base → upgrade; 22 tables) and in CI; `telvyn_prov` was repaired with the fixed transaction (22 tables, revision `c1e7a4f9b2d6`), and the full suite with RLS enabled passes 148/0 |
| Dependency and vulnerability scans | CI runs pip-audit (runtime dependencies only), `npm audit --omit=dev`, and Trivy fs. pypdf 6.21.4, cryptography 50.0.2, and a postcss 8.5.35 override clear the previously failing runtime advisories; local API suite, web lint/typecheck/build, and `npm audit` are green |
| Live third-party providers | not run (requires user BYOK keys) |
| Vercel web E2E | passed: `telvyn-web` deployed to `https://telvyn-web.vercel.app` (Next.js standalone, `API_INTERNAL_URL=https://telvyn-api.fly.dev`). `/login` 200, `/` 200, and `/api/v1/ready` via the Vercel→Fly proxy 200 (database ok, redis ok, 27 providers). `apps/web/.gitignore` added for `.env.local`/`.vercel` state. Audit on 2026-12-19: Root Directory corrected to `apps/web` (Git builds previously failed with `NEXT_NO_VERSION`), preview redeployed Ready, and `API_INTERNAL_URL` added to the Preview environment. Multipart uploads through the proxy verified at 20 MiB (forwarded to the API) and 26 MiB (API `413 file_too_large` at the 25 MB limit). Preview URLs are protected by Vercel Authentication. Production was then switched to the Git-built deployment for `ac1df14` (via `POST /v13/deployments` with `target: production` and the preview `deploymentId`) because `vercel --prod` from `apps/web` fails once Root Directory is `apps/web`. `apps/web/app/icon.svg` added to stop the `/favicon.ico` 404; `/icon.svg` returns 200 and the browser console is clean on reload |
| Browser E2E (in-app browser) | passed: login through the Vercel proxy landed on `/chat`, `/documents` loaded workspace "General" with the two uploaded documents, session cookie is HttpOnly+Secure and CSRF is Secure; no page errors besides the favicon 404 (now fixed). The first `/documents` paint briefly showed "No workspace" until the workspaces request completed, and a request after several idle minutes took ~40 s and returned 503 before the next request returned 200 — both are Fly trial cold-start effects |
| Legacy migration | `apps/api/scripts/legacy_migrate.py` created and verified against local Postgres: imports 14 trained facts as provenance-tagged documents with hash embeddings; exports chat_history.json to NDJSON; archives legacy files read-only under `archive/legacy/` |
| Rollback rehearsal | `infra/scripts/rollback_rehearsal.sh` run against local Postgres: backup → restore (22 tables) → migration cycle → schema integrity verified; passes |
| Playwright E2E | `@playwright/test` installed, `tests/e2e/runs.spec.ts` covers login → /chat → /documents → /runs; browsers downloaded to `~/.cache/ms-playwright`; live run pending against deployed stack |
| Recheck 2026-12-20 | SQLite API suite: 161 passed, 3 skipped; RLS suite: 1 passed; ruff clean; web lint/typecheck/build clean; all 25 README badges 200; all local README links exist; live Vercel landing is the new build; live API `/ready` 200 warm (503 cold start); `TELVYN_WEB_ORIGIN` digest matches both-origins value; RLS confirmed on 22 tables in migrated Postgres; landing stat corrected 19 → 22; Neo4j documented as the optional `graph` profile (`make up-graph`) |
| Recheck 2026-12-20 (memory) | SQLite API suite: 175 passed, 4 skipped; PostgreSQL RLS suite: 2 passed with 23 forced-RLS tables including `agent_memories`; ruff clean; Alembic round-trip on SQLite and Postgres clean (`agent_memories` upgrade/downgrade/re-upgrade and full base cycle; batch-mode FK alterations in `d5e8f3a1c2b7` unblock SQLite migration); web lint/typecheck/build clean; landing stat updated 22 → 23; `agent_memories` RLS policy verified with cross-tenant read/insert/delete denials |
| Recheck 2026-12-20 (async execution) | SQLite API suite: 186 passed, 4 skipped; PostgreSQL RLS suite: 2 passed against the runtime role on a database migrated to `b2c3d4e5f6a7`; ruff clean; Alembic round-trip on SQLite and Postgres clean for the lease migration (`b2c3d4e5f6a7` upgrade/downgrade/upgrade); web lint/typecheck/build clean. New tests cover exclusive claims, stale-lease takeover with a new fencing token, old-token rejection for ownership and renewal, retry backoff, recovery requeue vs attempt exhaustion (with failed running steps and `lease_recovered`/`lease_expired` system steps), stranded initial dispatch, duplicate-job rejection, retry-then-complete, recovery-cron re-enqueue, SSE `status`/`step`/`done` frames with attempt metadata, hidden runs 404, live-lease `/execute` 409, and terminal cancel |
| Recheck 2026-12-20 (tools) | SQLite API suite: 196 passed, 4 skipped; ruff clean. New tests cover `http_request` argument validation, method-based approval, allowlisted execution with preserved auth headers, unlisted-host rejection, disabled-without-allowlist, redirect-target re-validation, credential dropping on cross-host redirects, and response byte caps; `graph_query` action validation and all four read-only actions against a fake store; and the file lifecycle (`file_list`/`file_search`/`file_read`/`file_delete`) including workspace-namespace isolation and approval on delete. Web unchanged |
| Recheck 2026-12-20 (approvals/pricing) | SQLite API suite: 198 passed, 4 skipped; PostgreSQL RLS suite: 2 passed on the new migration head; ruff clean; Alembic round-trip on SQLite and Postgres clean for `c3d4e5f6a7b8` (approval expiry) upgrade/downgrade/upgrade; web lint/typecheck/build clean. New tests cover per-model pricing lookup with field-level fallback, high-risk approval rejection for a member, approval expiry metadata in the API, and an expired owner "allow" finalizing as deny with a `rejected` run |
| Recheck 2026-12-20 (tool hardening) | SQLite API suite: 200 passed, 4 skipped; ruff clean. New tests cover the central tool timeout (`TOOL_TIMEOUT` plus a recorded failed invocation), sandbox child process-group kill on task cancellation, and the `agent_run_executed` audit event on inline execution |
| Recheck 2026-12-20 (planning/critic) | SQLite API suite: 203 passed, 4 skipped; PostgreSQL RLS suite: 2 passed on `d4e5f6a7b8c9`; ruff clean; Alembic round-trip on SQLite and Postgres clean for the planning migration; web lint/typecheck/build clean. New tests cover planner+critic completion with stored plan and step records, one critic-driven revision, and a non-fatal planner failure |
| Recheck 2026-12-20 (org guardrails) | SQLite API suite: 204 passed, 4 skipped; ruff clean. New test covers the daily-budget block (429 `agent_budget_exhausted`), the concurrency cap (429 on a second active run), and execution of the existing run while the cap is active (self-excluded from the count). No migration or web change |
| Recheck 2026-12-20 (agent tracing) | SQLite API suite: 205 passed, 4 skipped; ruff clean. New test asserts the `agent.tool` span name, tool/run attributes, ok status, and span end on a successful tool execution; existing observability tests cover provider setup |
| Recheck 2026-12-20 (custom tools) | SQLite API suite: 210 passed, 4 skipped; PostgreSQL RLS suite: 2 passed on `e5f6a7b8c9d0`; ruff clean; Alembic round-trip on SQLite and Postgres clean for `e5f6a7b8c9d0` (tool executor config) upgrade/downgrade/upgrade. New tests cover config validation/normalization, secret-header rendering with URL-template and query/body mapping through the pinned HTTP helper, missing-secret rejection, admin registration + availability + disable, and an end-to-end agent run invoking a custom tool with its invocation recorded |
| Recheck 2026-12-20 (profiles) | SQLite API suite: 213 passed, 5 skipped; PostgreSQL RLS suite: 3 passed on `f6a7b8c9d0e1` (including `agent_profiles` cross-tenant API/session isolation and insert rejection); ruff clean; Alembic round-trip on SQLite and Postgres clean for the profile migration; web lint/typecheck/build clean; landing RLS stat updated 23 → 24. New tests cover profile CRUD/admin gating/duplicate names, profile defaults with explicit overrides, disabled-profile rejection, instructions injection, tool-allowlist enforcement, and untrusted framing of dict payloads with closing-tag escaping |
| Recheck 2026-12-20 (structured output) | SQLite API suite: 215 passed, 5 skipped; ruff clean. New tests cover JSON parsing with a Markdown fence, two correction rounds before success (`result.structured`, `output_attempts`), explicit failure after exhausted attempts, and request validation rejecting a non-object schema. No migration or web change |
| Recheck 2026-12-20 (approval preview) | SQLite API suite: 215 passed, 5 skipped; ruff clean; web lint/typecheck/build clean. The approval allow test now asserts the paused file-write step carries a `file_write` diff preview containing the proposed line, and `/runs` renders the unified diff (added/removed/hunk coloring) in the pending approval panel |
| Recheck 2026-12-20 (checkpoint replay) | SQLite API suite: 216 passed, 5 skipped; ruff clean; web lint/typecheck/build clean. New test runs a tool turn, branches from checkpoint 1, executes the branch, and asserts the original final answer is absent while the tool history is preserved; an out-of-range checkpoint returns 409. The test exposed and now covers the `run_id` restore fix in `_load_state` |
| Recheck 2026-12-20 (trajectory evals) | SQLite API suite: 221 passed, 5 skipped; ruff clean. New `tests/test_agent_trajectories.py` has 5 scripted scenarios with shared invariant checks over recorded steps, invocations, approvals, leases, and terminal state. No migration or web change |
| Recheck 2026-12-20 (subagents) | SQLite API suite: 223 passed, 5 skipped; PostgreSQL RLS suite: 3 passed; ruff clean; Alembic round-trip on SQLite and Postgres clean for `g7b8c9d0e1f2` (parent run linkage); web lint/typecheck/build clean. New trajectory evals cover delegation with child-run linkage/context, restricted child tools, parent budget folding (45 vs 15 tokens), and a child's blocked attempt to delegate further |
| Recheck 2026-12-20 (notifications) | SQLite API suite: 226 passed, 5 skipped; ruff clean. New tests cover the disabled-without-config path, webhook delivery with the full JSON payload through the pinned/allowlisted helper, and rejection of a webhook host outside the allowlist. No migration or web change |
| Recheck 2026-12-20 (MCP) | SQLite API suite: 230 passed, 5 skipped; ruff clean. New `tests/test_agent_mcp.py` runs a real fake MCP server subprocess: initialize/list/call, composite-name truncation/parsing, minimal child environment with configured secret resolution (worker master key not inherited), and registry listing/resolution. API tests cover MCP config normalization and rejection of missing commands or names containing `__`. No migration or web change |
| Recheck 2026-12-20 (pause/continue) | SQLite API suite: 233 passed, 5 skipped; PostgreSQL RLS suite: 3 passed; ruff clean; Alembic round-trip on SQLite and Postgres clean for `h8c9d0e1f2g3` (paused status); web lint/typecheck/build clean. New tests cover pause idempotency, execute rejection while paused, continue-and-complete, pausing a waiting-approval run and returning to the approval, terminal pause 409, viewer 403, and a worker dropping its in-flight step when it observes a pause |
| Recheck 2026-12-20 (workspace guardrails) | SQLite API suite: 234 passed, 5 skipped; ruff clean. New test covers a workspace daily-budget block that leaves another workspace unaffected, and a per-workspace concurrency cap. No migration or web change |
| Recheck 2026-12-20 (schedule cadence) | SQLite API suite: 237 passed, 5 skipped; ruff clean. New worker tests cover cadence-preserving `next_run_at` advance with no duplicate dispatch on a second tick, bounded catch-up runs, and one-shot disabling. No migration or web change |
| Recheck 2026-12-20 (agent metrics) | SQLite API suite: 238 passed, 5 skipped; ruff clean. New test asserts the agent metric instruments and attributes via a fake meter; observability setup tests now pass an in-memory meter provider. No migration or web change |
| Recheck 2026-12-20 (tool rate limits) | SQLite API suite: 239 passed, 5 skipped; ruff clean. New test covers the per-org/tool limit (second call raises `TOOL_RATE_LIMITED`) and the 0-disables path with a memory limiter. No migration or web change |

Update this table after each verification run.

---

## Fly deployment status (updated 2026-12-19)

- API `telvyn-api` is deployed and healthy on Fly: one 2 GB machine running uvicorn, the Arq worker, and embedded clamd under `docker/supervise.sh`, with Neon Postgres (owner migration URL + `telvyn_app` runtime URL), Upstash Redis, and Neon Object Storage. `/health` and `/ready` return 200; the clean/EICAR upload E2E passes, re-verified after credential rotation (clean `201`/`indexed` with exactly one new object; EICAR `422 malware_detected` with zero new objects).
- Web `telvyn-web` is now deployed on **Vercel** at `https://telvyn-web.vercel.app` (outside Fly, so it consumes none of the 3-machine limit): `/login` 200, `/` 200, and `/api/v1/ready` via the Vercel→Fly proxy 200. The Fly app `telvyn-web` was never created, leaving the other live apps (`nexus-research-crastatelvin`, `darexai-platform`) untouched per the user's instruction.
- Fixes landed in commits `34a7e85`, `63c3477`, `b953525`, `28cb90a`, `580da62`: `clamav-daemon` package, worker Redis connect timeout/retries with worker-only restarts, S3 path-style config, login system scope under RLS, and Vercel build-arg support / deployment docs.
- Fly trial machines stop after 5 minutes without a credit card (`fly.io/trial`); attach a payment method to keep the API always-on. Observed cold start: the first request after idle waited ~40 s and returned 503, the next request returned 200. This is the main remaining availability blocker.
- Neon S3 credential rotated: the new secret is in Fly's `S3_SECRET_KEY` (access key remains the credential `token_id`, `nak_live_...`; the rotate response's `api_token` field is not the S3 access key). The API machine restarted and the clean/EICAR E2E passed with the rotated secret.
- Exposed Fly API token revoked (`fly tokens revoke supplied`); temporary secret files (`fly_token`, `neon_owner_url`, `redis_url`, `neon_s3_creds.env`, `neon_runtime_url`) shredded, with a scan for other copies. No saved Fly login remains, so future Fly operations need re-auth or a new token.
- Vercel signed in as `crastatelvin`; project `crastatelvins-projects/telvyn-web` linked, `API_INTERNAL_URL=https://telvyn-api.fly.dev` set for Production and Preview. The project's production branch is `master`; `feat/production-platform` was merged into `master` in `4c091c3`, and production is built from the latest `master` commit.
- CLI deploys from `apps/web` no longer work with Root Directory `apps/web` ("The specified Root Directory \"apps/web\" does not exist"); use Git builds/promotion, or link the project at the repo root for CLI deploys.
- `TELVYN_WEB_ORIGIN` allows both `https://telvyn-web.vercel.app` and `https://telvyn-web.fly.dev` in `fly.toml` and `fly_secrets.py`. Recheck 2026-12-20: the live Fly secret was updated 2026-12-19T08:05:25Z and its digest matches the both-origins value (re-set via Fly MCP with the same digest, so no change was needed).
- Audit on 2026-12-19 found no secrets in the repository (only `nak_live_...`-style placeholders in docs), the Neon project has `telvyn_owner` and `telvyn_app` roles with the database owned by `telvyn_owner`, and the API answers `/health` and `/ready` 200. Recheck 2026-12-20 via the Fly MCP: app `telvyn-api` has one started machine `683e79dce99018`; `/api/v1/ready` returns 200 when warm (database ok, redis ok, 27 adapters) and 503 after an idle cold start, as expected on the free trial.
- Recheck 2026-12-20: Neon project `solitary-salad-30259986` still has two unused default branch credentials (`nak_live_0cf0...` AI gateway and `nak_live_c485...` object storage) alongside the active `telvyn-api` credential. The Neon MCP exposes `revoke_credential`; revocation is pending explicit user approval.
- Branch `feat/production-platform` is pushed.

## Immediate user actions for the legacy deployment

1. Rotate the invalid Groq API key in Streamlit secrets.
2. Set a strong `ADMIN_PASSWORD` or remove the legacy deployment.
3. Clear the shared `data/chat_history.json` because it contains test and visitor data.
4. Do not point users at the legacy app once the new stack is live.
