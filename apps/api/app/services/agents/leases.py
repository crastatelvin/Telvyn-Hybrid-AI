"""Run leases, heartbeats, retry classification, and stale-run recovery.

Async agent execution is dispatched through Arq, which provides at-least-once
delivery. Execution itself is single-writer per run: a worker atomically claims
an ``agent_runs`` row with a short-lived lease token, renews it while active,
and fences every super-step commit on still owning that token. A crashed worker
leaves an expired lease; the recovery scan either retries the run (when
attempts remain) or fails it after the attempt limit.
"""

from __future__ import annotations

import asyncio
import logging
import os
import socket
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import httpx
from sqlalchemy import and_, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import Settings
from app.db import tenant_scope, utcnow
from app.errors import ProviderError
from app.services.agents.metrics import record_recovery
from app.services.agents.models import AgentRun, AgentStep
from app.services.audit import record_audit

logger = logging.getLogger(__name__)

TERMINAL_STATUSES = (
    "completed",
    "failed",
    "cancelled",
    "rejected",
    "budget_exhausted",
)

# Statuses after which an SSE progress stream has nothing further to report
# until a human acts.
SETTLED_STREAM_STATUSES = TERMINAL_STATUSES + ("waiting_approval", "paused")


class LeaseLostError(RuntimeError):
    """Raised when this execution no longer owns the run's lease."""


@dataclass(frozen=True)
class RunLease:
    run_id: uuid.UUID
    owner: str
    token: uuid.UUID
    attempt: int
    expires_at: datetime


@dataclass(frozen=True)
class ClaimResult:
    lease: RunLease | None
    reason: str
    run: AgentRun | None = None


@dataclass
class RecoverySummary:
    requeued: list[uuid.UUID]
    failed: list[uuid.UUID]


def worker_identity() -> str:
    configured = os.environ.get("TELVYN_WORKER_ID", "").strip()
    if configured:
        return configured[:120]
    host = socket.gethostname() or "worker"
    return f"{host}:{os.getpid()}:{uuid.uuid4().hex[:8]}"[:120]


def as_utc(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def retry_delay_seconds(settings: Settings, attempt: int) -> float:
    base = settings.agent_retry_backoff_seconds
    if base <= 0:
        return 0.0
    exponent = max(0, attempt - 1)
    return float(min(300, base * (2**exponent)))


def is_retryable_error(exc: BaseException) -> bool:
    """Whether a provider failure is transient and worth another attempt."""
    if isinstance(exc, ProviderError):
        return bool(exc.retryable)
    return isinstance(
        exc,
        (TimeoutError, asyncio.TimeoutError, httpx.TimeoutException, httpx.TransportError),
    )


def _lease_expiry(settings: Settings, now: datetime) -> datetime:
    return now + timedelta(seconds=settings.agent_lease_ttl_seconds)


async def claim_run(
    session: AsyncSession,
    run_id: uuid.UUID,
    *,
    owner: str,
    settings: Settings,
    org_id: uuid.UUID | None = None,
    now: datetime | None = None,
) -> ClaimResult:
    """Atomically claim a run for execution.

    Claimable rows are ``pending``/``approved`` runs whose retry backoff has
    elapsed, and ``running`` rows whose lease has expired (a crashed or stuck
    worker). The conditional ``UPDATE`` is the single point of serialization:
    concurrent workers racing for the same run cannot both receive a lease.
    """
    now = now or utcnow()
    token = uuid.uuid4()
    expires_at = _lease_expiry(settings, now)
    identity_filters = [AgentRun.id == run_id]
    if org_id is not None:
        identity_filters.append(AgentRun.org_id == org_id)

    claimable = or_(
        and_(
            AgentRun.status.in_(("pending", "approved")),
            or_(AgentRun.next_attempt_at.is_(None), AgentRun.next_attempt_at <= now),
        ),
        and_(
            AgentRun.status == "running",
            or_(AgentRun.lease_expires_at.is_(None), AgentRun.lease_expires_at <= now),
        ),
    )
    stmt = (
        update(AgentRun)
        .where(
            *identity_filters,
            AgentRun.attempt < AgentRun.max_attempts,
            claimable,
        )
        .values(
            lease_owner=owner,
            lease_token=token,
            lease_expires_at=expires_at,
            heartbeat_at=now,
            attempt=AgentRun.attempt + 1,
            status="running",
            started_at=func.coalesce(AgentRun.started_at, now),
            next_attempt_at=None,
            completed_at=None,
            error=None,
        )
        .execution_options(synchronize_session=False)
    )
    result = await session.execute(stmt)
    if (result.rowcount or 0) == 1:
        run = await session.get(AgentRun, run_id, populate_existing=True)
        if run is None:  # pragma: no cover - row deleted mid-claim
            return ClaimResult(None, "missing", None)
        lease = RunLease(
            run_id=run_id,
            owner=owner,
            token=token,
            attempt=run.attempt,
            expires_at=expires_at,
        )
        return ClaimResult(lease, "claimed", run)

    run = await session.get(AgentRun, run_id, populate_existing=True)
    if run is None or (org_id is not None and run.org_id != org_id):
        return ClaimResult(None, "missing", None)
    if run.status in TERMINAL_STATUSES:
        return ClaimResult(None, "terminal", run)
    if run.status == "paused":
        return ClaimResult(None, "paused", run)
    if run.status == "waiting_approval":
        return ClaimResult(None, "awaiting_approval", run)
    if run.attempt >= run.max_attempts:
        return ClaimResult(None, "attempts_exhausted", run)
    if (
        run.status == "running"
        and run.lease_expires_at is not None
        and as_utc(run.lease_expires_at) > now
    ):
        return ClaimResult(None, "lease_held", run)
    if (
        run.status in ("pending", "approved")
        and run.next_attempt_at is not None
        and as_utc(run.next_attempt_at) > now
    ):
        return ClaimResult(None, "backoff", run)
    return ClaimResult(None, "not_claimable", run)


async def acquire_resume_lease(
    session: AsyncSession,
    run_id: uuid.UUID,
    *,
    owner: str,
    settings: Settings,
    org_id: uuid.UUID | None = None,
    now: datetime | None = None,
) -> ClaimResult:
    """Atomically take ownership of a ``waiting_approval`` run during resume.

    Concurrent allow/deny requests race on this conditional update; exactly one
    decision proceeds and the others get ``lease_held``/``not_claimable``.
    """
    now = now or utcnow()
    token = uuid.uuid4()
    expires_at = _lease_expiry(settings, now)
    identity_filters = [AgentRun.id == run_id]
    if org_id is not None:
        identity_filters.append(AgentRun.org_id == org_id)
    stmt = (
        update(AgentRun)
        .where(
            *identity_filters,
            AgentRun.status == "waiting_approval",
            or_(AgentRun.lease_expires_at.is_(None), AgentRun.lease_expires_at <= now),
        )
        .values(
            lease_owner=owner,
            lease_token=token,
            lease_expires_at=expires_at,
            heartbeat_at=now,
            status="running",
            next_attempt_at=None,
            completed_at=None,
        )
        .execution_options(synchronize_session=False)
    )
    result = await session.execute(stmt)
    if (result.rowcount or 0) == 1:
        run = await session.get(AgentRun, run_id, populate_existing=True)
        if run is None:  # pragma: no cover
            return ClaimResult(None, "missing", None)
        lease = RunLease(
            run_id=run_id,
            owner=owner,
            token=token,
            attempt=run.attempt,
            expires_at=expires_at,
        )
        return ClaimResult(lease, "claimed", run)

    run = await session.get(AgentRun, run_id, populate_existing=True)
    if run is None or (org_id is not None and run.org_id != org_id):
        return ClaimResult(None, "missing", None)
    if run.status in TERMINAL_STATUSES:
        return ClaimResult(None, "terminal", run)
    if run.status == "running":
        return ClaimResult(None, "lease_held", run)
    if run.status != "waiting_approval":
        return ClaimResult(None, "not_claimable", run)
    return ClaimResult(None, "lease_held", run)


async def renew_lease(
    session: AsyncSession,
    run_id: uuid.UUID,
    token: uuid.UUID,
    settings: Settings,
    *,
    now: datetime | None = None,
) -> bool:
    """Extend a live lease. Returns False when this execution lost ownership."""
    now = now or utcnow()
    result = await session.execute(
        update(AgentRun)
        .where(
            AgentRun.id == run_id,
            AgentRun.lease_token == token,
            AgentRun.status == "running",
        )
        .values(
            heartbeat_at=now,
            lease_expires_at=_lease_expiry(settings, now),
        )
        .execution_options(synchronize_session=False)
    )
    return (result.rowcount or 0) == 1


async def assert_lease_owned(
    session: AsyncSession,
    run_id: uuid.UUID,
    token: uuid.UUID,
    *,
    lock: bool = False,
) -> None:
    """Verify (and optionally row-lock) current lease ownership."""
    stmt = select(AgentRun.lease_token, AgentRun.status).where(AgentRun.id == run_id)
    if lock:
        stmt = stmt.with_for_update()
    row = (await session.execute(stmt)).first()
    if row is None or row[0] != token or row[1] != "running":
        raise LeaseLostError(f"Run {run_id} is no longer owned by this lease")


@asynccontextmanager
async def run_lease_heartbeat(
    sessionmaker: async_sessionmaker[AsyncSession],
    run_id: uuid.UUID,
    token: uuid.UUID,
    settings: Settings,
    *,
    org_id: uuid.UUID | None = None,
) -> AsyncIterator[None]:
    """Renew ``token``'s lease in the background while a long step runs."""
    stop = asyncio.Event()
    interval = max(1.0, min(settings.agent_lease_ttl_seconds / 3.0, 30.0))

    async def _beat() -> None:
        while not stop.is_set():
            try:
                await asyncio.wait_for(stop.wait(), timeout=interval)
                return
            except TimeoutError:
                pass
            try:
                async with tenant_scope(org_id=org_id):
                    async with sessionmaker() as hb_session:
                        renewed = await renew_lease(hb_session, run_id, token, settings)
                        await hb_session.commit()
                if not renewed:
                    logger.info("agent run %s lease lost; heartbeat stopping", run_id)
                    return
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001 - heartbeat is best-effort; fencing catches loss
                logger.warning("agent run %s lease heartbeat failed", run_id, exc_info=True)

    task = asyncio.create_task(_beat(), name=f"agent-lease-heartbeat-{run_id}")
    try:
        yield
    finally:
        stop.set()
        task.cancel()
        with suppress(asyncio.CancelledError, Exception):
            await task


async def add_system_step(
    session: AsyncSession,
    run: AgentRun,
    name: str,
    *,
    input: dict | None = None,
    output: dict | None = None,
    status: str = "completed",
    now: datetime | None = None,
) -> AgentStep:
    """Append an auditable system step to a run without touching checkpoints."""
    now = now or utcnow()
    current_max = await session.scalar(
        select(func.max(AgentStep.step_number)).where(AgentStep.run_id == run.id)
    )
    step = AgentStep(
        org_id=run.org_id,
        run_id=run.id,
        step_number=int(current_max or 0) + 1,
        kind="system",
        name=name[:120],
        status=status,
        input=input,
        output=output,
        started_at=now,
        completed_at=now,
    )
    session.add(step)
    await session.flush()
    return step


async def _fail_running_steps(
    session: AsyncSession,
    run: AgentRun,
    *,
    error: str,
    now: datetime,
) -> None:
    await session.execute(
        update(AgentStep)
        .where(
            AgentStep.run_id == run.id,
            AgentStep.org_id == run.org_id,
            AgentStep.status == "running",
        )
        .values(status="failed", error=error[:1000], completed_at=now)
        .execution_options(synchronize_session=False)
    )


async def recover_stale_runs(
    session: AsyncSession,
    settings: Settings,
    *,
    org_id: uuid.UUID | None = None,
    now: datetime | None = None,
) -> RecoverySummary:
    """Recover expired leases and stranded queued/retry runs.

    * ``running`` with an expired lease: retry (reset to ``pending``) when
      attempts remain, otherwise fail the run.
    * ``pending``/``approved`` with attempts remaining: return due retries and
      initial dispatches whose queue job was lost (older than the grace window).

    The caller commits and re-enqueues the returned run ids.
    """
    now = now or utcnow()
    grace = max(settings.agent_lease_ttl_seconds, 60)
    requeued: list[uuid.UUID] = []
    failed: list[uuid.UUID] = []

    stale_filters = [
        AgentRun.status == "running",
        or_(AgentRun.lease_expires_at.is_(None), AgentRun.lease_expires_at <= now),
    ]
    if org_id is not None:
        stale_filters.append(AgentRun.org_id == org_id)
    stale_runs = list(
        (await session.execute(select(AgentRun).where(*stale_filters))).scalars().all()
    )

    for run in stale_runs:
        identity = [
            AgentRun.id == run.id,
            AgentRun.status == "running",
            or_(AgentRun.lease_expires_at.is_(None), AgentRun.lease_expires_at <= now),
        ]
        if run.attempt >= run.max_attempts:
            result = await session.execute(
                update(AgentRun)
                .where(*identity, AgentRun.attempt >= AgentRun.max_attempts)
                .values(
                    status="failed",
                    error=f"Run lease expired after {run.attempt} attempt(s)",
                    completed_at=now,
                    lease_owner=None,
                    lease_token=None,
                    lease_expires_at=None,
                    next_attempt_at=None,
                )
                .execution_options(synchronize_session=False)
            )
            if (result.rowcount or 0) != 1:
                continue
            await _fail_running_steps(
                session, run, error="Interrupted: worker lease expired", now=now
            )
            await add_system_step(
                session,
                run,
                "lease_expired",
                input={
                    "attempt": run.attempt,
                    "max_attempts": run.max_attempts,
                    "previous_owner": run.lease_owner,
                },
                output={"status": "failed"},
                now=now,
            )
            record_audit(
                session,
                action="agent_run_lease_expired",
                org_id=run.org_id,
                target_type="agent_run",
                target_id=str(run.id),
                meta={"attempt": run.attempt, "max_attempts": run.max_attempts},
            )
            failed.append(run.id)
            record_recovery("failed")
            record_recovery("failed")
            continue

        previous_owner = run.lease_owner
        result = await session.execute(
            update(AgentRun)
            .where(*identity, AgentRun.attempt < AgentRun.max_attempts)
            .values(
                status="pending",
                lease_owner=None,
                lease_token=None,
                lease_expires_at=None,
                next_attempt_at=now,
                error=None,
                completed_at=None,
            )
            .execution_options(synchronize_session=False)
        )
        if (result.rowcount or 0) != 1:
            continue
        await _fail_running_steps(
            session, run, error="Interrupted: worker lease expired", now=now
        )
        await add_system_step(
            session,
            run,
            "lease_recovered",
            input={"attempt": run.attempt, "previous_owner": previous_owner},
            output={"status": "pending"},
            now=now,
        )
        record_audit(
            session,
            action="agent_run_lease_recovered",
            org_id=run.org_id,
            target_type="agent_run",
            target_id=str(run.id),
            meta={"attempt": run.attempt, "previous_owner": previous_owner},
        )
        requeued.append(run.id)
        record_recovery("requeued")

    # Pending/approved runs that exhausted attempts without reaching a terminal
    # state (for example a manual row edit) should fail rather than linger.
    exhausted_filters = [
        AgentRun.status.in_(("pending", "approved")),
        AgentRun.attempt >= AgentRun.max_attempts,
    ]
    if org_id is not None:
        exhausted_filters.append(AgentRun.org_id == org_id)
    exhausted = list(
        (await session.execute(select(AgentRun).where(*exhausted_filters))).scalars().all()
    )
    for run in exhausted:
        result = await session.execute(
            update(AgentRun)
            .where(
                AgentRun.id == run.id,
                AgentRun.status.in_(("pending", "approved")),
                AgentRun.attempt >= AgentRun.max_attempts,
            )
            .values(
                status="failed",
                error="Run attempts exhausted",
                completed_at=now,
                lease_owner=None,
                lease_token=None,
                lease_expires_at=None,
                next_attempt_at=None,
            )
            .execution_options(synchronize_session=False)
        )
        if (result.rowcount or 0) == 1:
            failed.append(run.id)

    pending_filters = [
        AgentRun.status.in_(("pending", "approved")),
        AgentRun.attempt < AgentRun.max_attempts,
        or_(
            and_(
                AgentRun.attempt > 0,
                or_(AgentRun.next_attempt_at.is_(None), AgentRun.next_attempt_at <= now),
            ),
            and_(
                AgentRun.attempt == 0,
                AgentRun.queued_at.is_not(None),
                AgentRun.queued_at <= now - timedelta(seconds=grace),
            ),
        ),
    ]
    if org_id is not None:
        pending_filters.append(AgentRun.org_id == org_id)
    pending_ids = list(
        (await session.execute(select(AgentRun.id).where(*pending_filters))).scalars().all()
    )
    seen = set(requeued)
    for run_id in pending_ids:
        if run_id not in seen:
            seen.add(run_id)
            requeued.append(run_id)
            record_recovery("requeued")

    await session.flush()
    return RecoverySummary(requeued=requeued, failed=failed)
