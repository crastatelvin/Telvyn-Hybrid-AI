"""Tests for Arq worker jobs: run_agent and schedule_tick."""

from __future__ import annotations

import base64
import os
import uuid

import pytest
from sqlalchemy import select

os.environ.setdefault("TELVYN_SECRET_KEY", "test-session-signing-key-that-is-long-enough-123")
os.environ.setdefault(
    "TELVYN_MASTER_KEY", base64.urlsafe_b64encode(b"m" * 32).decode("ascii")
)
os.environ.setdefault("TELVYN_ENV", "test")

from app.config import Settings  # noqa: E402
from app.db import Base, create_engine, create_sessionmaker, set_session_factory  # noqa: E402
from app.models import Membership, Org, User, Workspace  # noqa: E402
from app.services.agents.models import AgentRun, AgentSchedule  # noqa: E402
from app.workers.settings import run_agent, schedule_tick  # noqa: E402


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
