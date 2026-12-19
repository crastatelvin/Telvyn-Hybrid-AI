# Incident runbook

Use this runbook for production incidents. Telvyn is self-hosted; the on-call
engineer owns the platform, its object storage, and any provider credentials.
Keep this document current with the deployment.

## 1. Detect

Sources: API/worker logs (JSON), Prometheus alerts, provider error rates, upload
rejection rates (`malware_detected`, `malware_scanner_unavailable`, quota 429s),
and user reports. Record the first signal time, affected workspaces, and the
error codes seen.

## 2. Classify

- **Availability**: API/worker/web down, database or Redis unavailable, object
  storage unavailable.
- **Data integrity**: bad migrations, corrupted chunks/objects, duplicate
  ingestion, export failures.
- **Security**: suspected credential leak, malware detection spike, unauthorized
  access, SSRF/egress attempt, dependency CVE with remote code execution.
- **Provider/egress**: upstream outage, DNS/egress block, ClamAV daemon down.

## 3. Contain (first 15 minutes)

1. Do not redeploy over a failed migration. Check `alembic current` and
   `alembic history` first.
2. If credentials may be leaked: rotate `TELVYN_SECRET_KEY`, `TELVYN_MASTER_KEY`,
   provider BYOK credentials, and the S3/Redis/Postgres credentials. Rotating
   the master key re-encrypts nothing automatically; use the documented key
   rotation procedure and test decryption in a staging namespace first.
3. If malware detections are rising: keep scanning enabled, review
   `/api/v1/audit?limit=200` for `document.upload` rejections, and pause
   ingestion in the affected workspace if needed.
4. If egress/SSRF is suspected: block the offending destination at the network
   layer, keep `TELVYN_ALLOW_PRIVATE_PROVIDER_URLS=false`, and review proxy
   logs.
5. Preserve evidence: capture logs, relevant audit rows, and object metadata
   before cleanup. Do not delete audit logs during containment.

## 4. Recover

1. Restore from the newest verified backup only after identifying the failure
   point. Use `infra/scripts/backup.sh` and `infra/scripts/restore.sh`; verify
   the age recipient and the PostgreSQL/Redis/object-storage targets.
2. Run migrations with a maintenance window: `alembic upgrade head`, then
   restart API and worker. If the migration is reversible in the current window,
   prefer rollback and a forward fix.
3. Verify: `/api/v1/health`, login, list workspaces, upload a small document,
   run a search, start a chat completion, and check usage/audit entries.
4. Re-run the golden retrieval tests and a Graph extraction if the graph was
   affected.
5. Scale out/restart only healthy services; watch memory, connection pools, and
   queue depth.

## 5. Communicate

- Internal: incident channel, impact, next update time (every 30 minutes while
  active).
- Users: what happened, what is affected, what they should do, and when the next
  update will come. Avoid exposing credentials or personal data.
- If personal data may be exposed: follow the applicable breach notification
  timeline and involve legal/privacy owners. Do not publish details publicly
  until authorized.

## 6. Post-incident

1. Write a timeline with times, decisions, owners, and blast radius.
2. Identify the root cause and the missing control (test, alert, limit, or
   runbook step).
3. Add a regression test or alert if the failure was detectable. For data
   loss, verify backups and recovery time.
4. Review quota/retention settings and scanner health. Close the incident only
   after verification and communication.

## Key commands

```bash
# Compose deployments
docker compose --env-file .env -f infra/compose/docker-compose.yml ps
docker compose --env-file .env -f infra/compose/docker-compose.yml logs -f api worker

# Migrations (API container or local venv with DATABASE_URL set)
alembic current
alembic history --verbose
alembic upgrade head

# Backups / restore
infra/scripts/backup.sh
infra/scripts/restore.sh /path/to/backup.tar.gz

# Health and metrics
curl -fsS http://localhost:8000/api/v1/health
curl -fsS http://localhost:8000/metrics | head

# Load test (k6)
k6 run infra/load/chat-load.js
```