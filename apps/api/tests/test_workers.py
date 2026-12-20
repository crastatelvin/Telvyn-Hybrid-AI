"""Tests for Arq worker jobs: run_agent and schedule_tick."""

from __future__ import annotations

import base64
import os
import uuid
from datetime import timedelta

import pytest
from sqlalchemy import select

os.environ.setdefault("TELVYN_SECRET_KEY", "test-session-signing-key-that-is-long-enough-123")
os.environ.setdefault(
    "TELVYN_MASTER_KEY", base64.urlsafe_b64encode(b"m" * 32).decode("ascii")
)
os.environ.setdefault("TELVYN_ENV", "test")

from app.config import Settings  # noqa: E402
from app.db import Base, create_engine, create_sessionmaker, set_session_factory, utcnow  # noqa: E402
from app.errors import ProviderError  # noqa: E402
from app.models import Membership, Org, User, Workspace  # noqa: E402
from app.services.agents.leases import (  # noqa: E402
    LeaseLostError,
    assert_lease_owned,
    claim_run,
    recover_stale_runs,
    renew_lease,
)
from app.services.agents.models import AgentRun, AgentSchedule, AgentStep  # noqa: E402
from app.workers.settings import recover_runs, run_agent, schedule_tick  # noqa: E402


class _FakeCtx(dict):
    """A minimal Arq context for calling job functions directly."""

    def __init__(self, settings: Settings, sessionmaker):
        super().__init__(
            {
                "settings": settings,
                "sessionmaker": sessionmaker,
            }
        )


@pytest.fixture
async def worker_ctx(tmp_path):
    """Build a settings + sessionmaker for worker tests with tables created."""
    settings = Settings(
        TELVYN_SECRET_KEY="test-session-signing-key-that-is-long-enough-123",
        TELVYN_MASTER_KEY=base64.urlsafe_b64encode(b"m" * 32).decode("ascii"),
        DATABASE_URL=f"sqlite+aiosqlite:///{tmp_path}/telvyn-worker-test.db",
        TELVYN_ENV="test",
        TELVYN_COOKIE_SECURE=False,
        TELVYN_AUTO_CREATE_TABLES=True,
        TELVYN_RATE_LIMIT_BACKEND="memory",
        TELVYN_ALLOW_PRIVATE_PROVIDER_URLS=True,
        TELVYN_DEFAULT_PROVIDER="ollama",
        TELVYN_DEFAULT_MODEL="test-model",
        TELVYN_EMBEDDING_PROVIDER="hash",
        TELVYN_STORAGE_BACKEND="local",
        TELVYN_LOCAL_STORAGE_DIR=str(tmp_path / "objects"),
        TELVYN_RAG_INLINE_INGEST=True,
    )
    engine = create_engine(settings.database_url)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    sessionmaker = create_sessionmaker(engine)
    set_session_factory(sessionmaker)
    yield settings, sessionmaker
    await engine.dispose()


async def _make_workspace_and_user(session):
    org = Org(name="Test Org", slug="test-org")
    session.add(org)
    await session.flush()

    user = User(
        email="user@example.com",
        name="User",
        password_hash="x",
    )
    session.add(user)
    await session.flush()

    workspace = Workspace(org_id=org.id, name="Test Workspace", slug="test-workspace")
    session.add(workspace)
    await session.flush()

    membership = Membership(
        org_id=org.id,
        user_id=user.id,
        role="member",
    )
    session.add(membership)
    await session.flush()

    return org, user, workspace


class TestRunAgentJob:
    async def test_run_agent_missing_run(self, worker_ctx):
        """run_agent should return missing status when run does not exist."""
        settings, sessionmaker = worker_ctx
        ctx = _FakeCtx(settings, sessionmaker)
        result = await run_agent(ctx, str(uuid.uuid4()))
        assert result["status"] == "missing"

    async def test_run_agent_executes_run(self, worker_ctx, monkeypatch):
        """run_agent should drive the agent loop to completion."""
        settings, sessionmaker = worker_ctx

        class _FakeProvider:
            async def complete_with_tools(self, messages, tools, model, *, max_tokens, temperature):
                from app.services.providers.base import CompletionResult

                return CompletionResult(content="Done.", tool_calls=[])

        monkeypatch.setattr(
            "app.services.agents.state_machine.build_provider",
            lambda *a, **k: _FakeProvider(),
        )

        async with sessionmaker() as session:
            org, user, workspace = await _make_workspace_and_user(session)

            run = AgentRun(
                org_id=org.id,
                workspace_id=workspace.id,
                user_id=user.id,
                agent_type="general",
                goal="Test run",
                status="pending",
                max_steps=5,
                max_tokens=1000,
            )
            session.add(run)
            await session.commit()
            run_id = str(run.id)

        ctx = _FakeCtx(settings, sessionmaker)
        result = await run_agent(ctx, run_id)
        assert result["status"] in ("completed", "failed")

        async with sessionmaker() as session:
            run = await session.get(AgentRun, uuid.UUID(run_id))
            assert run.status in ("completed", "failed")


class TestScheduleTick:
    async def test_schedule_tick_no_due(self, worker_ctx):
        """schedule_tick with no due schedules enqueues nothing."""
        settings, sessionmaker = worker_ctx
        ctx = _FakeCtx(settings, sessionmaker)
        result = await schedule_tick(ctx)
        assert result["schedules_due"] == 0
        assert result["runs"] == []

    async def test_schedule_tick_enqueues_run(self, worker_ctx, monkeypatch):
        """schedule_tick should create an agent run for each due schedule."""
        settings, sessionmaker = worker_ctx

        class _FakeProvider:
            async def complete_with_tools(self, messages, tools, model, *, max_tokens, temperature):
                from app.services.providers.base import CompletionResult

                return CompletionResult(content="Done.", tool_calls=[])

        monkeypatch.setattr(
            "app.services.agents.state_machine.build_provider",
            lambda *a, **k: _FakeProvider(),
        )

        from datetime import UTC, datetime, timedelta

        async with sessionmaker() as session:
            org, user, workspace = await _make_workspace_and_user(session)

            schedule = AgentSchedule(
                org_id=org.id,
                workspace_id=workspace.id,
                user_id=user.id,
                agent_type="general",
                goal="Scheduled goal",
                interval_seconds=3600,
                next_run_at=datetime.now(UTC) - timedelta(minutes=5),
                last_run_at=None,
                enabled=True,
            )
            session.add(schedule)
            await session.commit()
            schedule_id = str(schedule.id)

        class _FakeRedis:
            def __init__(self):
                self.enqueued: list[tuple] = []

            async def enqueue_job(self, name, *args):
                self.enqueued.append((name, args))
                return object()

        ctx = _FakeCtx(settings, sessionmaker)
        fake_redis = _FakeRedis()
        ctx["redis"] = fake_redis
        result = await schedule_tick(ctx)
        assert result["schedules_due"] == 1
        assert len(result["runs"]) == 1
        assert result["enqueued"] == 1
        assert fake_redis.enqueued == [("run_agent", (result["runs"][0],))]

        async with sessionmaker() as session:
            schedule = await session.get(AgentSchedule, uuid.UUID(schedule_id))
            assert schedule.last_run_at is not None
            assert schedule.next_run_at is not None

            runs = await session.execute(
                select(AgentRun).where(AgentRun.schedule_id == schedule.id)
            )
            runs = runs.scalars().all()
            assert len(runs) == 1
            assert runs[0].status in ("pending", "running", "completed", "failed")


async def _make_run(session, org, user, workspace, **overrides) -> uuid.UUID:
    values = {
        "org_id": org.id,
        "workspace_id": workspace.id,
        "user_id": user.id,
        "agent_type": "general",
        "goal": "Lease test run",
        "status": "pending",
        "max_steps": 5,
        "max_tokens": 1000,
    }
    values.update(overrides)
    run = AgentRun(**values)
    session.add(run)
    await session.commit()
    return run.id


class TestRunLeases:
    async def test_claim_is_exclusive_and_stale_lease_is_fenced(self, worker_ctx):
        settings, sessionmaker = worker_ctx
        async with sessionmaker() as session:
            org, user, workspace = await _make_workspace_and_user(session)
            run_id = await _make_run(session, org, user, workspace)

        async with sessionmaker() as session:
            first = await claim_run(session, run_id, owner="worker-1", settings=settings)
            await session.commit()
        assert first.reason == "claimed"
        assert first.lease is not None
        first_token = first.lease.token
        assert first.run is not None
        assert first.run.attempt == 1
        assert first.run.status == "running"

        # A duplicate delivery while the lease is live cannot execute.
        async with sessionmaker() as session:
            second = await claim_run(session, run_id, owner="worker-2", settings=settings)
            await session.commit()
        assert second.reason == "lease_held"
        assert second.lease is None

        # Simulate a crashed worker: the lease expires and another worker takes
        # over with a new fencing token.
        async with sessionmaker() as session:
            run = await session.get(AgentRun, run_id)
            run.lease_expires_at = utcnow() - timedelta(seconds=1)
            await session.commit()

        async with sessionmaker() as session:
            third = await claim_run(session, run_id, owner="worker-2", settings=settings)
            await session.commit()
        assert third.reason == "claimed"
        assert third.lease is not None
        assert third.lease.token != first_token
        assert third.run is not None
        assert third.run.attempt == 2

        # The stale worker is fenced out: it can neither prove ownership nor
        # renew its lease.
        async with sessionmaker() as session:
            with pytest.raises(LeaseLostError):
                await assert_lease_owned(session, run_id, first_token)
            assert not await renew_lease(session, run_id, first_token, settings)
            assert await renew_lease(session, run_id, third.lease.token, settings)
            await session.commit()

    async def test_claim_respects_retry_backoff(self, worker_ctx):
        settings, sessionmaker = worker_ctx
        async with sessionmaker() as session:
            org, user, workspace = await _make_workspace_and_user(session)
            run_id = await _make_run(
                session,
                org,
                user,
                workspace,
                next_attempt_at=utcnow() + timedelta(seconds=60),
            )

        async with sessionmaker() as session:
            waiting = await claim_run(session, run_id, owner="worker-1", settings=settings)
            await session.commit()
        assert waiting.reason == "backoff"
        assert waiting.lease is None

        async with sessionmaker() as session:
            run = await session.get(AgentRun, run_id)
            run.next_attempt_at = utcnow() - timedelta(seconds=1)
            await session.commit()

        async with sessionmaker() as session:
            ready = await claim_run(session, run_id, owner="worker-1", settings=settings)
            await session.commit()
        assert ready.reason == "claimed"

    async def test_recover_stale_runs_retries_or_fails(self, worker_ctx):
        settings, sessionmaker = worker_ctx
        expired = utcnow() - timedelta(seconds=5)
        async with sessionmaker() as session:
            org, user, workspace = await _make_workspace_and_user(session)
            retryable_id = await _make_run(
                session,
                org,
                user,
                workspace,
                status="running",
                attempt=1,
                max_attempts=3,
                lease_owner="dead-worker",
                lease_token=uuid.uuid4(),
                lease_expires_at=expired,
            )
            exhausted_id = await _make_run(
                session,
                org,
                user,
                workspace,
                status="running",
                attempt=3,
                max_attempts=3,
                lease_owner="dead-worker",
                lease_token=uuid.uuid4(),
                lease_expires_at=expired,
            )
            for run_id in (retryable_id, exhausted_id):
                session.add(
                    AgentStep(
                        org_id=org.id,
                        run_id=run_id,
                        step_number=1,
                        kind="llm",
                        name="stuck",
                        status="running",
                    )
                )
            await session.commit()

        async with sessionmaker() as session:
            summary = await recover_stale_runs(session, settings)
            await session.commit()
        assert summary.requeued == [retryable_id]
        assert summary.failed == [exhausted_id]

        async with sessionmaker() as session:
            retryable = await session.get(AgentRun, retryable_id)
            assert retryable.status == "pending"
            assert retryable.lease_token is None
            assert retryable.lease_owner is None
            assert retryable.next_attempt_at is not None
            assert retryable.error is None

            exhausted = await session.get(AgentRun, exhausted_id)
            assert exhausted.status == "failed"
            assert "lease expired" in (exhausted.error or "").lower()
            assert exhausted.lease_token is None

            steps = list(
                (
                    await session.execute(
                        select(AgentStep).where(AgentStep.run_id.in_((retryable_id, exhausted_id)))
                    )
                )
                .scalars()
                .all()
            )
            assert all(step.status != "running" for step in steps)
            assert any(step.name == "lease_recovered" for step in steps)
            assert any(step.name == "lease_expired" for step in steps)

    async def test_recover_stranded_initial_dispatch(self, worker_ctx):
        settings, sessionmaker = worker_ctx
        async with sessionmaker() as session:
            org, user, workspace = await _make_workspace_and_user(session)
            stranded_id = await _make_run(
                session,
                org,
                user,
                workspace,
                attempt=0,
                queued_at=utcnow() - timedelta(minutes=10),
            )
            fresh_id = await _make_run(
                session,
                org,
                user,
                workspace,
                attempt=0,
                queued_at=utcnow(),
            )

        async with sessionmaker() as session:
            summary = await recover_stale_runs(session, settings)
            await session.commit()
        assert stranded_id in summary.requeued
        assert fresh_id not in summary.requeued


class TestRunAgentFencing:
    async def test_duplicate_job_does_not_execute(self, worker_ctx, monkeypatch):
        settings, sessionmaker = worker_ctx
        async with sessionmaker() as session:
            org, user, workspace = await _make_workspace_and_user(session)
            run_id = await _make_run(
                session,
                org,
                user,
                workspace,
                status="running",
                attempt=1,
                max_attempts=3,
                lease_owner="other-worker",
                lease_token=uuid.uuid4(),
                lease_expires_at=utcnow() + timedelta(seconds=60),
            )

        executed = False

        async def _fail_if_called(*args, **kwargs):
            nonlocal executed
            executed = True
            raise AssertionError("duplicate job must not execute the run")

        monkeypatch.setattr("app.workers.settings.run_agent_step", _fail_if_called)
        ctx = _FakeCtx(settings, sessionmaker)
        result = await run_agent(ctx, str(run_id))
        assert result["status"] == "lease_held"
        assert executed is False

    async def test_retryable_failure_retries_then_completes(self, worker_ctx, monkeypatch):
        settings, sessionmaker = worker_ctx
        settings.agent_retry_backoff_seconds = 0
        async with sessionmaker() as session:
            org, user, workspace = await _make_workspace_and_user(session)
            run_id = await _make_run(session, org, user, workspace)

        calls = {"n": 0}

        class _FlakyProvider:
            async def complete_with_tools(self, messages, tools, model, *, max_tokens, temperature):
                from app.services.providers.base import CompletionResult

                calls["n"] += 1
                if calls["n"] == 1:
                    raise ProviderError("upstream unavailable", retryable=True)
                return CompletionResult(content="Recovered.", tool_calls=[])

        monkeypatch.setattr(
            "app.services.agents.state_machine.build_provider",
            lambda *a, **k: _FlakyProvider(),
        )
        retries: list[float | None] = []

        async def _fake_enqueue(settings, run_id, *, pool=None, defer_seconds=None):
            retries.append(defer_seconds)

        monkeypatch.setattr("app.workers.settings.enqueue_agent_run", _fake_enqueue)
        ctx = _FakeCtx(settings, sessionmaker)

        first = await run_agent(ctx, str(run_id))
        assert first["status"] == "pending"
        assert len(retries) == 1
        assert retries[0] is not None

        async with sessionmaker() as session:
            run = await session.get(AgentRun, run_id)
            assert run.attempt == 1
            assert run.next_attempt_at is not None
            assert run.lease_token is None

        second = await run_agent(ctx, str(run_id))
        assert second["status"] == "completed"
        async with sessionmaker() as session:
            run = await session.get(AgentRun, run_id)
            assert run.attempt == 2
            assert run.status == "completed"
            assert run.lease_token is None
            assert run.lease_expires_at is None

    async def test_recover_runs_cron_reenqueues(self, worker_ctx, monkeypatch):
        settings, sessionmaker = worker_ctx
        async with sessionmaker() as session:
            org, user, workspace = await _make_workspace_and_user(session)
            run_id = await _make_run(
                session,
                org,
                user,
                workspace,
                status="running",
                attempt=1,
                max_attempts=3,
                lease_owner="dead-worker",
                lease_token=uuid.uuid4(),
                lease_expires_at=utcnow() - timedelta(seconds=5),
            )

        enqueued: list[uuid.UUID] = []

        async def _fake_enqueue(settings, run_id, *, pool=None, defer_seconds=None):
            enqueued.append(run_id)

        monkeypatch.setattr("app.workers.settings.enqueue_agent_run", _fake_enqueue)
        ctx = _FakeCtx(settings, sessionmaker)
        result = await recover_runs(ctx)
        assert result["requeued"] == [str(run_id)]
        assert result["enqueued"] == 1
        assert enqueued == [run_id]


async def test_run_agent_step_stops_when_run_is_paused(worker_ctx, monkeypatch):
    settings, sessionmaker = worker_ctx
    from app.services.agents.state_machine import pause_agent_run, run_agent_step

    async with sessionmaker() as session:
        org, user, workspace = await _make_workspace_and_user(session)
        run_id = await _make_run(session, org, user, workspace, max_attempts=3)

    async with sessionmaker() as session:
        claim = await claim_run(session, run_id, owner="worker-1", settings=settings)
        await session.commit()
    assert claim.lease is not None
    token = claim.lease.token

    async with sessionmaker() as session:
        run = await session.get(AgentRun, run_id)
        await pause_agent_run(session, run, "human pause", None)
        await session.commit()

    def _fail(*args, **kwargs):
        raise AssertionError("provider must not be called after a pause")

    monkeypatch.setattr("app.services.agents.state_machine.build_provider", _fail)

    async with sessionmaker() as session:
        run = await session.get(AgentRun, run_id)
        result = await run_agent_step(session, run, None, [], settings, lease_token=token)
        assert result.status == "paused"


class TestScheduleCadence:
    async def test_tick_preserves_interval_phase_and_is_not_repeated(
        self, worker_ctx, monkeypatch
    ):
        settings, sessionmaker = worker_ctx
        from app.services.agents.leases import as_utc

        now = utcnow()
        original_next = now - timedelta(hours=3, minutes=30)
        async with sessionmaker() as session:
            org, user, workspace = await _make_workspace_and_user(session)
            schedule = AgentSchedule(
                org_id=org.id,
                workspace_id=workspace.id,
                user_id=user.id,
                agent_type="general",
                goal="Cadence goal",
                interval_seconds=3600,
                next_run_at=original_next,
                enabled=True,
            )
            session.add(schedule)
            await session.commit()
            schedule_id = schedule.id

        class _FakeRedis:
            def __init__(self):
                self.enqueued = []

            async def enqueue_job(self, name, *args):
                self.enqueued.append((name, args))
                return object()

        ctx = _FakeCtx(settings, sessionmaker)
        ctx["redis"] = _FakeRedis()
        result = await schedule_tick(ctx)
        assert result["schedules_due"] == 1
        assert len(result["runs"]) == 1
        assert len(ctx["redis"].enqueued) == 1

        async with sessionmaker() as session:
            schedule = await session.get(AgentSchedule, schedule_id)
            advanced = as_utc(schedule.next_run_at)
            assert advanced > now
            assert (advanced - as_utc(original_next)).total_seconds() % 3600 == 0

        # Nothing is due again immediately: the window was claimed once.
        second = await schedule_tick(ctx)
        assert second["runs"] == []
        assert len(ctx["redis"].enqueued) == 1

    async def test_tick_catch_up_is_bounded(self, worker_ctx):
        settings, sessionmaker = worker_ctx
        settings.agent_schedule_catch_up = True
        settings.agent_schedule_max_catchup = 3
        now = utcnow()
        async with sessionmaker() as session:
            org, user, workspace = await _make_workspace_and_user(session)
            session.add(
                AgentSchedule(
                    org_id=org.id,
                    workspace_id=workspace.id,
                    user_id=user.id,
                    agent_type="general",
                    goal="Catch-up goal",
                    interval_seconds=3600,
                    next_run_at=now - timedelta(hours=5, minutes=30),
                    enabled=True,
                )
            )
            await session.commit()

        class _FakeRedis:
            def __init__(self):
                self.enqueued = []

            async def enqueue_job(self, name, *args):
                self.enqueued.append((name, args))
                return object()

        ctx = _FakeCtx(settings, sessionmaker)
        ctx["redis"] = _FakeRedis()
        result = await schedule_tick(ctx)
        assert len(result["runs"]) == 3
        assert len(ctx["redis"].enqueued) == 3

    async def test_tick_disables_one_shot_schedule(self, worker_ctx):
        settings, sessionmaker = worker_ctx
        async with sessionmaker() as session:
            org, user, workspace = await _make_workspace_and_user(session)
            schedule = AgentSchedule(
                org_id=org.id,
                workspace_id=workspace.id,
                user_id=user.id,
                agent_type="general",
                goal="One shot",
                interval_seconds=None,
                next_run_at=utcnow() - timedelta(minutes=1),
                enabled=True,
            )
            session.add(schedule)
            await session.commit()
            schedule_id = schedule.id

        class _FakeRedis:
            async def enqueue_job(self, name, *args):
                return object()

        ctx = _FakeCtx(settings, sessionmaker)
        ctx["redis"] = _FakeRedis()
        result = await schedule_tick(ctx)
        assert len(result["runs"]) == 1
        async with sessionmaker() as session:
            schedule = await session.get(AgentSchedule, schedule_id)
            assert schedule.enabled is False
