"""Trajectory evaluations for the agent runtime.

Each scenario scripts model turns, drives the real agent loop against SQLite,
and asserts invariants on the recorded trajectory (steps, tool invocations,
approvals, status, budgets) rather than only the final answer. These are
evals of the runtime's behavior, not unit tests of a single function.
"""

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
from app.errors import ProviderError  # noqa: E402
from app.models import Membership, Org, User, Workspace  # noqa: E402
from app.services.agents.leases import claim_run  # noqa: E402
from app.services.agents.models import (  # noqa: E402
    AgentApproval,
    AgentRun,
    AgentStep,
    AgentToolInvocation,
)
from app.services.agents.state_machine import (  # noqa: E402
    create_agent_run,
    resume_agent_run,
    run_agent_step,
)
from app.services.providers.base import CompletionResult, ToolCall  # noqa: E402

TERMINAL_STATUSES = {
    "completed",
    "failed",
    "cancelled",
    "rejected",
    "budget_exhausted",
}


class ScriptedProvider:
    """Plays scripted turns and records what the runtime sent each call."""

    supports_tools = True

    def __init__(self, turns: list[object]) -> None:
        self.turns = list(turns)
        self.calls: list[dict] = []

    async def complete_with_tools(
        self, messages, tools, model, *, max_tokens, temperature
    ):
        self.calls.append(
            {
                "messages": messages,
                "tools": [schema["function"]["name"] for schema in tools],
            }
        )
        if not self.turns:
            return CompletionResult(content="No more scripted turns.", tool_calls=[])
        turn = self.turns.pop(0)
        if isinstance(turn, BaseException):
            raise turn
        return turn


def answer(text: str = "Done.") -> CompletionResult:
    return CompletionResult(content=text, tool_calls=[])


def tool_turn(
    name: str, arguments: dict, call_id: str = "call_1"
) -> CompletionResult:
    return CompletionResult(
        content="",
        tool_calls=[ToolCall(id=call_id, name=name, arguments=arguments)],
    )


@pytest.fixture
async def trajectory_env(tmp_path):
    settings = Settings(
        TELVYN_SECRET_KEY="test-session-signing-key-that-is-long-enough-123",
        TELVYN_MASTER_KEY=base64.urlsafe_b64encode(b"m" * 32).decode("ascii"),
        DATABASE_URL=f"sqlite+aiosqlite:///{tmp_path}/telvyn-eval.db",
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
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    sessionmaker = create_sessionmaker(engine)
    set_session_factory(sessionmaker)

    suffix = uuid.uuid4().hex[:8]
    async with sessionmaker() as session:
        org = Org(name="Eval Org", slug=f"eval-org-{suffix}")
        session.add(org)
        await session.flush()
        user = User(
            email=f"eval-{suffix}@example.com", name="Eval User", password_hash="x"
        )
        session.add(user)
        await session.flush()
        workspace = Workspace(
            org_id=org.id, name="Eval Workspace", slug=f"eval-ws-{suffix}"
        )
        session.add(workspace)
        session.add(Membership(org_id=org.id, user_id=user.id, role="owner"))
        await session.commit()
        ids = (org.id, user.id, workspace.id)

    yield settings, sessionmaker, ids
    await engine.dispose()


async def run_scenario(
    env,
    monkeypatch,
    script: list[object],
    *,
    claim: bool = False,
    **run_kwargs,
) -> tuple[uuid.UUID, ScriptedProvider]:
    """Create a run, drive the real loop, and return (run_id, provider)."""
    settings, sessionmaker, (org_id, user_id, workspace_id) = env
    provider = ScriptedProvider(script)
    monkeypatch.setattr(
        "app.services.agents.state_machine.build_provider", lambda *a, **k: provider
    )
    async with sessionmaker() as session:
        user = await session.get(User, user_id)
        run = await create_agent_run(
            session,
            org_id=org_id,
            workspace_id=workspace_id,
            user_id=user_id,
            agent_type=run_kwargs.pop("agent_type", "general"),
            goal=run_kwargs.pop("goal", "Trajectory eval"),
            **run_kwargs,
        )
        await session.commit()

        lease_token = None
        if claim:
            result = await claim_run(
                session, run.id, owner="eval-worker", settings=settings
            )
            await session.commit()
            assert result.lease is not None
            run = result.run
            lease_token = result.lease.token

        run = await run_agent_step(
            session, run, user, ["owner"], settings, lease_token=lease_token
        )
        await session.commit()
        return run.id, provider


async def assert_trajectory_invariants(sessionmaker, run_id: uuid.UUID) -> None:
    async with sessionmaker() as session:
        run = await session.get(AgentRun, run_id)
        steps = list(
            (
                await session.execute(
                    select(AgentStep)
                    .where(AgentStep.run_id == run_id)
                    .order_by(AgentStep.step_number)
                )
            )
            .scalars()
            .all()
        )
        invocations = list(
            (
                await session.execute(
                    select(AgentToolInvocation).where(
                        AgentToolInvocation.run_id == run_id
                    )
                )
            )
            .scalars()
            .all()
        )
        approvals = list(
            (
                await session.execute(
                    select(AgentApproval).where(AgentApproval.run_id == run_id)
                )
            )
            .scalars()
            .all()
        )

    numbers = [step.step_number for step in steps]
    assert numbers, "run recorded no steps"
    assert numbers == sorted(numbers), "steps are out of order"
    assert len(numbers) == len(set(numbers)), "duplicate step numbers"
    assert steps[0].kind == "system" and steps[0].name == "initialize"

    for step in steps:
        if step.kind == "llm":
            assert step.status in {"running", "completed", "failed"}
            assert step.tokens_used >= 0
        if step.kind == "tool" and step.status == "completed":
            assert any(inv.step_id == step.id for inv in invocations), (
                "completed tool step without an audit invocation"
            )

    for invocation in invocations:
        assert any(
            step.id == invocation.step_id and step.kind == "tool" for step in steps
        ), "invocation points at a non-tool step"

    for approval in approvals:
        assert approval.action in {"pending", "allow", "deny"}

    if run.status in TERMINAL_STATUSES:
        assert run.completed_at is not None, "terminal run has no completion time"
        assert run.lease_token is None and run.lease_owner is None, (
            "terminal run kept its lease"
        )
        assert not [s for s in steps if s.status == "running"], (
            "terminal run left running steps"
        )
        assert not [a for a in approvals if a.action == "pending"], (
            "terminal run left pending approvals"
        )


async def test_direct_answer_trajectory(trajectory_env, monkeypatch):
    run_id, provider = await run_scenario(
        trajectory_env, monkeypatch, [answer("Direct answer.")]
    )
    settings, sessionmaker, _ = trajectory_env
    async with sessionmaker() as session:
        run = await session.get(AgentRun, run_id)
        assert run.status == "completed"
        assert run.step_count == 1
        assert run.result["content"] == "Direct answer."
    assert len(provider.calls) == 1
    await assert_trajectory_invariants(sessionmaker, run_id)


async def test_tool_then_answer_trajectory(trajectory_env, monkeypatch):
    run_id, provider = await run_scenario(
        trajectory_env,
        monkeypatch,
        [
            tool_turn("graph_query", {"action": "search", "query": "deploy"}),
            answer("After the tool."),
        ],
    )
    settings, sessionmaker, _ = trajectory_env
    assert len(provider.calls) == 2
    assert any(
        message.get("role") == "tool" for message in provider.calls[1]["messages"]
    ), "tool result was not fed back to the model"
    async with sessionmaker() as session:
        run = await session.get(AgentRun, run_id)
        assert run.status == "completed"
        invocations = list(
            (
                await session.execute(
                    select(AgentToolInvocation).where(
                        AgentToolInvocation.run_id == run_id
                    )
                )
            )
            .scalars()
            .all()
        )
        assert [inv.tool_name for inv in invocations] == ["graph_query"]
    await assert_trajectory_invariants(sessionmaker, run_id)


async def test_approval_pause_and_deny_trajectory(trajectory_env, monkeypatch):
    run_id, _ = await run_scenario(
        trajectory_env,
        monkeypatch,
        [tool_turn("file_write", {"object_key": "eval.txt", "content": "hello"})],
    )
    settings, sessionmaker, (_, user_id, _) = trajectory_env
    async with sessionmaker() as session:
        run = await session.get(AgentRun, run_id)
        assert run.status == "waiting_approval"
        approval = (
            await session.execute(
                select(AgentApproval).where(AgentApproval.run_id == run_id)
            )
        ).scalars().one()
        assert approval.action == "pending"
        invocations = list(
            (
                await session.execute(
                    select(AgentToolInvocation).where(
                        AgentToolInvocation.run_id == run_id
                    )
                )
            )
            .scalars()
            .all()
        )
        assert invocations == [], "paused tool must not execute"

        user = await session.get(User, user_id)
        run = await resume_agent_run(
            session,
            run,
            "deny",
            "not needed for the eval",
            user_id,
            settings,
            user=user,
            user_roles=["owner"],
        )
        await session.commit()
        assert run.status == "rejected"
        await session.refresh(approval)
        assert approval.action == "deny"

    await assert_trajectory_invariants(sessionmaker, run_id)


async def test_budget_exhaustion_trajectory(trajectory_env, monkeypatch):
    script = [
        tool_turn(
            "graph_query",
            {"action": "search", "query": f"loop-{index}"},
            call_id=f"call_{index}",
        )
        for index in range(5)
    ]
    run_id, _ = await run_scenario(
        trajectory_env, monkeypatch, script, max_steps=1
    )
    settings, sessionmaker, _ = trajectory_env
    async with sessionmaker() as session:
        run = await session.get(AgentRun, run_id)
        assert run.status == "budget_exhausted"
        assert run.result["reason"] == "max_steps"
        assert run.lease_token is None
    await assert_trajectory_invariants(sessionmaker, run_id)


async def test_retryable_failure_schedules_retry_trajectory(trajectory_env, monkeypatch):
    run_id, _ = await run_scenario(
        trajectory_env,
        monkeypatch,
        [ProviderError("upstream unavailable", retryable=True)],
        claim=True,
    )
    settings, sessionmaker, _ = trajectory_env
    async with sessionmaker() as session:
        run = await session.get(AgentRun, run_id)
        assert run.status == "pending"
        assert run.next_attempt_at is not None
        assert run.lease_token is None
        assert run.attempt == 1
        retry_steps = list(
            (
                await session.execute(
                    select(AgentStep).where(
                        AgentStep.run_id == run_id, AgentStep.name == "retry_scheduled"
                    )
                )
            )
            .scalars()
            .all()
        )
        assert retry_steps, "retry was not recorded on the trajectory"
    await assert_trajectory_invariants(sessionmaker, run_id)


async def test_delegation_trajectory(trajectory_env, monkeypatch):
    from app.services.providers.base import Usage

    settings, sessionmaker, _ = trajectory_env
    settings.agent_input_cost_per_million_usd = 1.0
    settings.agent_output_cost_per_million_usd = 2.0
    usage = Usage(input_tokens=10, output_tokens=5)

    script = [
        CompletionResult(
            content="",
            tool_calls=[
                ToolCall(
                    id="call_1",
                    name="delegate_task",
                    arguments={
                        "goal": "find deployment facts",
                        "agent_type": "researcher",
                        "max_steps": 2,
                    },
                )
            ],
            usage=usage,
        ),
        CompletionResult(content="Child findings.", usage=usage),
        CompletionResult(content="Parent used the child.", usage=usage),
    ]
    run_id, provider = await run_scenario(trajectory_env, monkeypatch, script)

    async with sessionmaker() as session:
        parent = await session.get(AgentRun, run_id)
        assert parent.status == "completed"
        assert parent.result["content"] == "Parent used the child."
        children = list(
            (
                await session.execute(
                    select(AgentRun).where(AgentRun.parent_run_id == run_id)
                )
            )
            .scalars()
            .all()
        )
        assert len(children) == 1
        child = children[0]
        assert child.agent_type == "researcher"
        assert child.status == "completed"
        assert child.result["content"] == "Child findings."
        assert child.context["delegation_depth"] == 1
        assert "delegate_task" not in child.context["agent_profile"]["allowed_tools"]
        assert child.tokens_used == 15
        # Parent owns its two turns plus the child's usage (budget accounting).
        assert parent.tokens_used == 45
        per_call_cost = (10 / 1_000_000) * 1.0 + (5 / 1_000_000) * 2.0
        assert child.cost_usd == pytest.approx(per_call_cost)
        assert parent.cost_usd == pytest.approx(per_call_cost * 3)

    assert len(provider.calls) == 3
    child_tools = provider.calls[1]["tools"]
    assert "delegate_task" not in child_tools
    assert "knowledge_search" in child_tools
    assert any(
        message.get("role") == "tool" and "Child findings." in str(message.get("content"))
        for message in provider.calls[2]["messages"]
    )
    await assert_trajectory_invariants(sessionmaker, run_id)


async def test_subagent_cannot_delegate_further(trajectory_env, monkeypatch):
    script = [
        tool_turn("delegate_task", {"goal": "outer task"}),
        tool_turn("delegate_task", {"goal": "nested task"}, call_id="call_2"),
        answer("Child finished."),
        answer("Parent finished."),
    ]
    run_id, _ = await run_scenario(trajectory_env, monkeypatch, script)
    _, sessionmaker, _ = trajectory_env

    async with sessionmaker() as session:
        parent = await session.get(AgentRun, run_id)
        assert parent.status == "completed"
        child = (
            await session.execute(
                select(AgentRun).where(AgentRun.parent_run_id == run_id)
            )
        ).scalars().one()
        assert child.status == "completed"
        grandchildren = (
            await session.execute(
                select(AgentRun).where(AgentRun.parent_run_id == child.id)
            )
        ).scalars().all()
        assert grandchildren == []
        child_steps = list(
            (
                await session.execute(
                    select(AgentStep)
                    .where(AgentStep.run_id == child.id)
                    .order_by(AgentStep.step_number)
                )
            )
            .scalars()
            .all()
        )
        blocked = [
            step
            for step in child_steps
            if step.kind == "tool" and step.name == "delegate_task"
        ]
        assert blocked and blocked[0].status == "failed"
        assert "delegat" in (blocked[0].error or "").lower()

    await assert_trajectory_invariants(sessionmaker, run_id)
