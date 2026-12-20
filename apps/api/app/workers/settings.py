"""Arq worker: background jobs and scheduled maintenance."""

from __future__ import annotations

import logging
import uuid
from datetime import timedelta
from typing import Any

from arq import cron
from arq.connections import RedisSettings
from opentelemetry import trace
from sqlalchemy import delete, select, update

from app.config import Settings
from app.db import create_engine, create_sessionmaker, set_session_factory, tenant_scope, utcnow
from app.models import AuditLog, DocumentVersion, Membership, User, UserSession
from app.services.agents.dispatch import enqueue_agent_run
from app.services.agents.leases import (
    LeaseLostError,
    as_utc,
    claim_run,
    recover_stale_runs,
    worker_identity,
)
from app.services.agents.limits import set_agent_limiter
from app.services.agents.models import AgentMemory, AgentRun, AgentSchedule
from app.services.agents.state_machine import create_agent_run, run_agent_step
from app.services.rag.embeddings import get_embedder
from app.services.rag.ingest import process_version
from app.services.rag.storage import get_storage
from app.services.ratelimit import RateLimiter

logger = logging.getLogger(__name__)


async def heartbeat(ctx: dict[str, Any]) -> str:
    return utcnow().isoformat()


async def cleanup_sessions(ctx: dict[str, Any]) -> int:
    sessionmaker = ctx["sessionmaker"]
    async with tenant_scope(system=True):
        async with sessionmaker() as session:
            cutoff = utcnow() - timedelta(days=30)
            result = await session.execute(
                delete(UserSession).where(
                    (UserSession.expires_at < utcnow())
                    | ((UserSession.revoked_at.is_not(None)) & (UserSession.revoked_at < cutoff))
                )
            )
            await session.commit()
            removed = result.rowcount or 0
    logger.info("session cleanup removed %s rows", removed)
    return removed


async def purge_expired(ctx: dict[str, Any]) -> dict[str, int]:
    """Retention job: purge expired audit logs and agent memories."""
    settings = ctx["settings"]
    sessionmaker = ctx["sessionmaker"]
    removed = {"audit_logs": 0, "agent_memories": 0}
    if settings.audit_retention_days > 0:
        cutoff = utcnow() - timedelta(days=settings.audit_retention_days)
        async with tenant_scope(system=True):
            async with sessionmaker() as session:
                result = await session.execute(delete(AuditLog).where(AuditLog.created_at < cutoff))
                await session.commit()
                removed["audit_logs"] = result.rowcount or 0
    async with tenant_scope(system=True):
        async with sessionmaker() as session:
            result = await session.execute(
                delete(AgentMemory).where(
                    AgentMemory.expires_at.is_not(None),
                    AgentMemory.expires_at < utcnow(),
                )
            )
            await session.commit()
            removed["agent_memories"] = result.rowcount or 0
    logger.info("retention purge removed %s", removed)
    return removed


async def ingest_document(ctx: dict[str, Any], version_id: str) -> dict[str, Any]:
    """Arq job: parse, scan, chunk, embed, and index one document version.

    Embedder is None: process_version resolves the document workspace's
    BYOK embedding credential (or the settings default) itself.
    """
    settings = ctx["settings"]
    sessionmaker = ctx["sessionmaker"]
    storage = ctx["storage"]
    vid = uuid.UUID(version_id)

    # Resolve the owning tenant under the bootstrap scope, then process as that
    # tenant so RLS still scopes every read and write in the job.
    async with tenant_scope(system=True):
        async with sessionmaker() as session:
            version = await session.get(DocumentVersion, vid)
            org_id = version.org_id if version is not None else None
    if org_id is None:
        return {"status": "missing", "version_id": version_id}

    async with tenant_scope(org_id=org_id):
        return await process_version(sessionmaker, storage, None, settings, vid)


async def run_agent(ctx: dict[str, Any], run_id: str) -> dict[str, Any]:
    """Arq job: execute one or more super-steps of an agent run.

    Arq delivers jobs at least once, so the job first atomically claims the
    run with a lease (duplicate jobs exit as ``lease_held``/``terminal``), then
    drives the provider-backed tool-calling loop while a heartbeat renews the
    lease. Retryable provider failures reschedule the run with backoff by
    enqueueing a delayed follow-up job; crashes leave an expired lease that the
    recovery scan picks up.
    """
    settings = ctx["settings"]
    sessionmaker = ctx["sessionmaker"]
    rid = uuid.UUID(run_id)

    # Resolve the tenant under the bootstrap scope first: every tenant table,
    # including agent_runs, is under RLS, so loading the row directly before
    # binding tenant_scope sees nothing.
    async with tenant_scope(system=True):
        async with sessionmaker() as session:
            row = (
                await session.execute(
                    select(AgentRun.org_id, AgentRun.user_id).where(AgentRun.id == rid)
                )
            ).first()
    if row is None:
        return {"status": "missing", "run_id": run_id}
    org_id = row[0]

    retry_delay: float | None = None
    status = "skipped"
    async with tenant_scope(org_id=org_id):
        async with sessionmaker() as session:
            claim = await claim_run(
                session, rid, owner=worker_identity(), settings=settings, org_id=org_id
            )
            await session.commit()
            if claim.lease is None or claim.run is None:
                return {"status": claim.reason, "run_id": run_id}

            run = claim.run
            user = None
            user_roles: list[str] = []
            if run.user_id is not None:
                user = await session.get(User, run.user_id)
                user_roles = list(
                    (
                        await session.execute(
                            select(Membership.role).where(
                                Membership.org_id == org_id,
                                Membership.user_id == run.user_id,
                            )
                        )
                    )
                    .scalars()
                    .all()
                )
            try:
                with trace.get_tracer("telvyn.agents").start_as_current_span("agent.run") as span:
                    span.set_attribute("agent.run_id", str(rid))
                    span.set_attribute("agent.org_id", str(org_id))
                    span.set_attribute("agent.attempt", claim.run.attempt)
                    run = await run_agent_step(
                        session,
                        run,
                        user,
                        user_roles,
                        settings,
                        lease_token=claim.lease.token,
                    )
                    span.set_attribute("agent.status", run.status)
                    span.set_attribute("agent.steps", run.step_count)
                    span.set_attribute("agent.tokens_used", run.tokens_used)
                    span.set_attribute("agent.cost_usd", float(run.cost_usd or 0))
            except LeaseLostError:
                await session.rollback()
                logger.info("agent run %s lease lost during execution", rid)
                return {"status": "lease_lost", "run_id": run_id}

            status = run.status
            if status == "pending" and run.next_attempt_at is not None:
                retry_delay = max(
                    0.0, (as_utc(run.next_attempt_at) - utcnow()).total_seconds()
                )

    if retry_delay is not None:
        try:
            await enqueue_agent_run(
                settings, rid, pool=ctx.get("redis"), defer_seconds=retry_delay
            )
        except Exception:  # noqa: BLE001 - recovery scan requeues stranded retries
            logger.warning("could not enqueue retry for agent run %s", rid, exc_info=True)

    return {"status": status, "run_id": run_id}


async def recover_runs(ctx: dict[str, Any]) -> dict[str, Any]:
    """Cron job: recover expired leases and stranded dispatches.

    Runs system-wide (maintenance bypass scope), then re-enqueues recovered runs
    per tenant through the normal ``run_agent`` job, whose claim makes duplicate
    deliveries harmless.
    """
    settings = ctx["settings"]
    sessionmaker = ctx["sessionmaker"]
    async with tenant_scope(system=True):
        async with sessionmaker() as session:
            summary = await recover_stale_runs(session, settings)
            await session.commit()

    enqueued = 0
    for run_id in summary.requeued:
        try:
            await enqueue_agent_run(settings, run_id, pool=ctx.get("redis"))
            enqueued += 1
        except Exception:  # noqa: BLE001 - next scan retries the dispatch
            logger.warning("could not enqueue recovered agent run %s", run_id, exc_info=True)

    logger.info(
        "recovery scan requeued %s/%s runs, failed %s",
        enqueued,
        len(summary.requeued),
        len(summary.failed),
    )
    return {
        "requeued": [str(run_id) for run_id in summary.requeued],
        "failed": [str(run_id) for run_id in summary.failed],
        "enqueued": enqueued,
    }


async def schedule_tick(ctx: dict[str, Any]) -> dict[str, Any]:
    """Cron job: enqueue a ``run_agent`` job for every due schedule.

    Due = enabled and ``next_run_at <= now``. Each due window is claimed with
    a conditional update, so concurrent ticks cannot enqueue the same window
    twice. ``next_run_at`` advances by whole intervals from the previous value
    (preserving cadence and skipping missed windows); with
    ``TELVYN_AGENT_SCHEDULE_CATCH_UP`` a bounded number of missed windows are
    also run. One-shot schedules are disabled after firing.
    """
    settings = ctx["settings"]
    sessionmaker = ctx["sessionmaker"]
    enqueued = 0
    now = utcnow()

    # Fetch due schedules under the bootstrap/system scope.
    async with sessionmaker() as session:
        async with tenant_scope(system=True):
            stmt = select(AgentSchedule).where(
                AgentSchedule.enabled.is_(True),
                AgentSchedule.next_run_at <= now,
            )
            due = list((await session.execute(stmt)).scalars().all())

    results: list[str] = []
    for sched in due:
        run_ids: list[uuid.UUID] = []
        async with sessionmaker() as session:
            async with tenant_scope(org_id=sched.org_id):
                schedule = await session.get(AgentSchedule, sched.id)
                if schedule is None or not schedule.enabled:
                    continue
                current_next = as_utc(schedule.next_run_at)
                if current_next > now:
                    continue
                interval = schedule.interval_seconds
                missed = 0
                if interval is not None:
                    next_at = current_next + timedelta(seconds=interval)
                    while next_at <= now:
                        missed += 1
                        next_at += timedelta(seconds=interval)
                else:
                    next_at = current_next

                total = 1
                if interval is not None and settings.agent_schedule_catch_up:
                    total = min(1 + missed, settings.agent_schedule_max_catchup)

                # Claim this due window atomically: a concurrent tick that read
                # the same snapshot updates 0 rows and skips it.
                claimed = await session.execute(
                    update(AgentSchedule)
                    .where(
                        AgentSchedule.id == schedule.id,
                        AgentSchedule.enabled.is_(True),
                        AgentSchedule.next_run_at == schedule.next_run_at,
                    )
                    .values(
                        last_run_at=now,
                        next_run_at=next_at,
                        enabled=False if interval is None else True,
                    )
                    .execution_options(synchronize_session=False)
                )
                if (claimed.rowcount or 0) != 1:
                    continue

                for _ in range(total):
                    run = await create_agent_run(
                        session,
                        org_id=schedule.org_id,
                        workspace_id=schedule.workspace_id,
                        user_id=schedule.user_id,
                        agent_type=schedule.agent_type,
                        provider=schedule.provider,
                        model=schedule.model,
                        goal=schedule.goal,
                        context=schedule.context,
                        schedule_id=schedule.id,
                        max_steps=schedule.max_steps,
                        max_tokens=schedule.max_tokens,
                        max_cost_usd=schedule.max_cost_usd,
                        requires_approval=schedule.requires_approval,
                        max_attempts=settings.agent_max_attempts,
                    )
                    # Marks the dispatch window so the recovery scan can
                    # requeue the run if enqueueing fails.
                    run.queued_at = now
                    run_ids.append(run.id)
                await session.commit()

        for run_id in run_ids:
            results.append(str(run_id))
            try:
                await enqueue_agent_run(settings, run_id, pool=ctx.get("redis"))
                enqueued += 1
            except Exception:  # noqa: BLE001 - stranded jobs are recovered by the recovery scan
                logger.warning("could not enqueue scheduled run %s", run_id, exc_info=True)

    logger.info("schedule_tick enqueued %s/%s agent runs", enqueued, len(results))
    return {"schedules_due": len(due), "runs": results, "enqueued": enqueued}


async def startup(ctx: dict[str, Any]) -> None:
    settings = Settings()
    engine = create_engine(settings.database_url)
    sessionmaker = create_sessionmaker(engine)
    set_session_factory(sessionmaker)
    ctx["engine"] = engine
    ctx["sessionmaker"] = sessionmaker
    ctx["settings"] = settings
    limiter = RateLimiter(settings)
    set_agent_limiter(limiter)
    ctx["limiter"] = limiter
    ctx["storage"] = get_storage(settings)
    ctx["embedder"] = get_embedder(settings)
    from app.observability import setup_telemetry

    ctx["otel_shutdown"] = setup_telemetry(settings, service_name="telvyn-worker", engine=engine)
    logger.info("worker started")


async def shutdown(ctx: dict[str, Any]) -> None:
    limiter = ctx.get("limiter")
    if limiter is not None:
        await limiter.close()
    otel_shutdown = ctx.get("otel_shutdown")
    if otel_shutdown is not None:
        otel_shutdown()
    engine = ctx.get("engine")
    if engine is not None:
        await engine.dispose()
    logger.info("worker stopped")


class WorkerSettings:
    functions = [
        heartbeat,
        cleanup_sessions,
        ingest_document,
        purge_expired,
        recover_runs,
        run_agent,
        schedule_tick,
    ]
    cron_jobs = [
        cron(cleanup_sessions, minute=17, run_at_startup=True, unique=True),
        cron(purge_expired, hour=3, minute=15, unique=True),
        # Every 2 minutes: reclaim expired leases and stranded dispatches.
        cron(recover_runs, minute=set(range(0, 60, 2)), run_at_startup=True, unique=True),
        # arq does not parse step expressions ("*/5"); enumerate minutes instead.
        cron(schedule_tick, minute=set(range(0, 60, 5)), run_at_startup=False, unique=True),
    ]
    on_startup = startup
    on_shutdown = shutdown
    redis_settings = RedisSettings.from_dsn(Settings().redis_url)
    redis_settings.conn_timeout = 10
    redis_settings.conn_retries = 5
    redis_settings.retry_on_timeout = True
    max_jobs = 10
    job_timeout = 600
    keep_result = 3600
