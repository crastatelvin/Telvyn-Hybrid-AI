# Parallel Run and Cutover Plan — Telvyn Production

Scope: deploy the Next.js/FastAPI production platform alongside the legacy
Streamlit app, run in parallel, then cut over on a user or time basis.

## Objectives

- Keep the legacy Streamlit service live and read-only during parallel run.
- Route new users and writes to the new platform only after validation.
- Provide a tested rollback path to the legacy deployment.
- Verify no data loss, no auth bypass, no secret exposure during switch.

## Prerequisites

- Production API and worker healthy (`/health`, `/ready` 200; clean upload
  `201`, EICAR `422`).
- Web app deployed and reachable (`/login`, `/`, `/api/v1/ready` via proxy 200).
- Neon Postgres migrated (Alembic head) with `telvyn_app` runtime role
  provisioned.
- Object storage bucket configured and writable (clean upload creates exactly
  one object; malware uploads create zero).
- Redis reachable (Upstash) and rate limiting active.
- Backups taken before cutover (`infra/scripts/backup.sh`); restore drill
  passed (`BACKUP_RESTORE_DRILL.md`).
- Rollback plan rehearsed at least once against a staging copy.

## Parallel Run (Stage 1 — Shadow)

1. Deploy the new platform; keep the legacy deployment running unchanged.
2. Register a pilot user on the new platform; log in, load `/chat`, `/documents`,
   `/runs`.
3. Upload a clean document to the new platform; verify `201/indexed`, one new
   object, and retrieval works.
4. Upload an EICAR test file; verify `422 malware_detected` and zero new
   objects.
5. Send a chat message with a knowledge query; verify citations and usage
   events.
6. Run a set of legacy chat prompts through the new agent/scheduler paths to
   compare behavior (no writes to legacy).
7. Monitor API and worker logs for errors; confirm rate limits and RLS behave.

Exit criteria: no P1/P2 issues; pilot user reports usable chat/docs/runs.

## Cutover (Stage 2 — Switch)

Choose one trigger:

- **User-triggered**: pilot user signs in to the new platform; legacy account
  disabled for that user after verification.
- **Time-triggered**: cutover at a defined UTC time after parallel run.

Steps:

1. Announce cutover window and rollback contact.
2. Freeze legacy writes: stop the legacy Streamlit service or set its
   `ADMIN_PASSWORD`/shared write path to read-only per its own docs.
3. Take a final backup of the legacy data (`data/chat_history.json`,
   `knowledge/`, `memory/`) if not already archived.
4. Ensure the new platform has the latest migrations and worker running.
5. Redirect user traffic: point the web domain/redirect to the new Vercel app,
   or switch the legacy app to a landing page with a link to the new platform.
6. Verify:
   - `/login`, `/`, `/api/v1/ready` 200
   - clean upload and EICAR upload still pass
   - `/runs` list and detail render for an existing run
   - schedules fire (`schedule_tick` creates runs and advances `next_run_at`)
7. Keep the legacy service in read-only mode for at least one business day.

## Rollback (Stage 3 — Return)

Trigger any P1/P2 issue after cutover:

1. Re-enable the legacy Streamlit deployment (or its write path).
2. Point users back to the legacy app; keep the new platform in standby.
3. Re-run the backup verifier and restore drill if data was written to the new
   platform.
4. Verify legacy chat history is intact and new users can still log in.
5. Document the incident, root cause, and remediation before retrying cutover.

Rollback contact: on-call. Decision owner: team lead.

## Data migration

- Legacy `data/chat_history.json` → NDJSON export via
  `apps/api/scripts/legacy_migrate.py --export-chat-history`.
- `knowledge/trained_fact_*.md` → provenance-tagged documents via
  `--import-trained-facts`.
- `memory/` → archived under `archive/legacy/memory/`.
- No automatic import of legacy chat history into new conversations; it is
  exported for offline review and retention.
