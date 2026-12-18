# Backup / Restore Drill

A backup you have not restored is a hypothesis. This drill proves the backup,
the restore procedure, and the recovery time target (RTO) on a disposable
environment. Run it monthly (and after any change to storage, migrations, or
the backup script).

## Targets

- RPO: 24 hours (daily `backup.sh`); note the last successful backup age in the report.
- RTO: 60 minutes from decision to a verified, signable application.
- The drill must fail loudly if any verification step fails; do not "fix and
  continue" without recording what failed.

## Prerequisites

1. `backup.sh` runs successfully on schedule (systemd timer, cron, or the
   platform scheduler) with `BACKUP_AGE_RECIPIENT` set, so archives are
   encrypted at rest.
2. The age private key identity is stored in the platform's secret manager or
   an offline safe, not on the backup host.
3. A disposable drill environment: a staging VM/account, or a local compose
   project with a different project name, ports, and volumes. Never point a
   drill at the production `.env` or production volumes.
4. `pg_restore` and `age` installed on the machine running the drill (the
   verifier skips the `pg_restore` listing when the tool is absent but still
   checks the custom-format magic).

## Procedure

1. Pick the newest archive: `ls -lt .backups/telvyn-*.tar.gz.age | head -1`.
2. Verify it without restoring:

   ```bash
   infra/scripts/verify_backup.sh <archive> --identity /path/to/age-key.txt
   ```

   Expected: `backup OK`, the manifest timestamp/database, and either a
   `pg_restore` listing or the magic-format note.

3. Bring up the isolated stack (drill copy of `.env`, different project name
   and host ports, e.g. `COMPOSE_PROJECT_NAME=telvyn-drill`, `POSTGRES_PORT`
   moved off the production port). Keep it away from production DNS and TLS.
4. Stop the drill stack, then restore into it:

   ```bash
   RESTORE_YES=1 infra/scripts/restore.sh <archive>
   ```

   `restore.sh` uses the compose project from the environment/`COMPOSE_PROJECT_NAME`
   and the `.env` next to the repo; run it from the drill environment so it
   cannot touch production.

5. Wait for readiness and run smoke checks:

   ```bash
 curl -fsS http://localhost:8000/api/v1/health
   ```

   - Sign in with a known non-admin account.
   - List workspaces; confirm the expected workspace count and one known
     document (or upload a tiny document if the dataset is empty).
   - Search/retrieve the known document and confirm a citation.
   - Start a chat completion with the default local model (or a configured
     BYOK key) and confirm a streamed answer plus a usage row.
   - Check `/api/v1/audit` for recent `auth.login` and `document.upload` events.
6. Measure RTO: start the clock at step 1 and stop it when smoke checks pass.
   Record the number and compare with the 60-minute target.
7. Record the result (see below). Keep the verifier output and smoke log with
   the drill report.
8. Tear down the drill stack (`docker compose -p telvyn-drill down -v`) only
   after confirming it is isolated and contains no production data you are
   not authorized to discard.
9. If any step failed: open an incident, fix the cause (backup, encryption,
   migration, credentials), and re-run the drill before the next scheduled run.

## Drill report template

| Field | Value |
|---|---|
| Date / operator | |
| Archive (timestamp, size, sha256 if recorded) | |
| verify_backup.sh result | PASS / FAIL (details) |
| Restore start / smoke-pass time (RTO) | |
| Smoke checks (login, workspaces, retrieval, chat, audit) | PASS / FAIL (details) |
| Issues found and follow-up tickets | |
| Next drill date | |

## Notes

- Backups include Postgres and SeaweedFS data; object storage is restored
  wholesale, so object keys and metadata must match the database dump from the
  same backup. Never restore a database dump and a storage snapshot from
  different dates.
- `restore.sh` is destructive: it drops/recreates objects in the target
  project. The drill must use an isolated project.
- If backups are encrypted, the age identity is a single point of failure:
  test recovery of the identity itself (secret-manager access, offline copy)
  at least once per year, separately from the data restore.