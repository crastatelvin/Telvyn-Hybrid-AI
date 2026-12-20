"""Agent runtime SQLAlchemy models."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    JSON,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base, utcnow


def _uuid() -> uuid.UUID:
    return uuid.uuid4()


class AgentRun(Base):
    """A single execution of an agent with its own budget and state."""

    __tablename__ = "agent_runs"
    __table_args__ = (
        CheckConstraint(
            "status IN ('pending','running','waiting_approval','approved','rejected',"
            "'completed','budget_exhausted','failed','cancelled','paused')",
            name="ck_agent_run_status",
        ),
        Index("ix_agent_runs_workspace_status", "workspace_id", "status"),
        Index("ix_agent_runs_conversation", "conversation_id"),
        Index("ix_agent_runs_schedule", "schedule_id"),
        Index("ix_agent_runs_lease", "status", "lease_expires_at"),
        Index("ix_agent_runs_dispatch", "status", "next_attempt_at"),
        CheckConstraint("attempt >= 0", name="ck_agent_run_attempt"),
        CheckConstraint("max_attempts >= 1", name="ck_agent_run_max_attempts"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=_uuid)
    org_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("orgs.id", ondelete="CASCADE"), index=True)
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), index=True
    )
    conversation_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("conversations.id", ondelete="SET NULL"), nullable=True, index=True
    )
    user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    agent_type: Mapped[str] = mapped_column(String(60), index=True)  # e.g., "researcher", "coder", "analyst"
    provider: Mapped[str | None] = mapped_column(String(40), nullable=True)
    model: Mapped[str | None] = mapped_column(String(160), nullable=True)
    schedule_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("agent_schedules.id", ondelete="SET NULL"), nullable=True
    )
    replay_of_run_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("agent_runs.id", ondelete="SET NULL"), nullable=True
    )
    # Set on runs spawned by a parent run's delegate_task tool.
    parent_run_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("agent_runs.id", ondelete="SET NULL"), nullable=True, index=True
    )
    status: Mapped[str] = mapped_column(String(30), default="pending", index=True)
    goal: Mapped[str] = mapped_column(Text)
    context: Mapped[dict[str, Any] | None] = mapped_column("metadata", JSON, nullable=True)
    state: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)  # LangGraph checkpoint
    result: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Budget enforcement
    max_steps: Mapped[int] = mapped_column(Integer, default=20)
    max_tokens: Mapped[int] = mapped_column(Integer, default=100000)
    max_cost_usd: Mapped[float | None] = mapped_column(nullable=True)
    # Approval
    requires_approval: Mapped[bool] = mapped_column(default=False)
    # Optional reasoning loop: plan before acting, reflect periodically, and
    # have a critic verify the final answer before completing.
    planning_enabled: Mapped[bool] = mapped_column(default=False)
    critic_enabled: Mapped[bool] = mapped_column(default=False)
    approval_action: Mapped[str | None] = mapped_column(String(20), nullable=True)  # allow | deny
    approval_actor_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    approval_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    approval_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Timing
    step_count: Mapped[int] = mapped_column(Integer, default=0)
    tokens_used: Mapped[int] = mapped_column(Integer, default=0)
    cost_usd: Mapped[float] = mapped_column(default=0.0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Execution lease, retries, and dispatch/recovery tracking
    attempt: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    max_attempts: Mapped[int] = mapped_column(Integer, default=3, server_default="3")
    lease_owner: Mapped[str | None] = mapped_column(String(120), nullable=True)
    lease_token: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    lease_expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    next_attempt_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    queued_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    steps: Mapped[list[AgentStep]] = relationship(
        back_populates="run", cascade="all, delete-orphan", order_by="AgentStep.step_number"
    )
    approvals: Mapped[list[AgentApproval]] = relationship(
        back_populates="run", cascade="all, delete-orphan", order_by="AgentApproval.created_at"
    )


class AgentStep(Base):
    """A single step within an agent run (LLM call, tool execution, etc.)."""

    __tablename__ = "agent_steps"
    __table_args__ = (
        CheckConstraint(
            "kind IN ('llm','tool','approval','system')",
            name="ck_agent_step_kind",
        ),
        CheckConstraint(
            "status IN ('pending','running','completed','failed','skipped')",
            name="ck_agent_step_status",
        ),
        Index("ix_agent_steps_run_number", "run_id", "step_number"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=_uuid)
    org_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("orgs.id", ondelete="CASCADE"), index=True)
    run_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("agent_runs.id", ondelete="CASCADE"), index=True
    )
    step_number: Mapped[int] = mapped_column(Integer)
    kind: Mapped[str] = mapped_column(String(20))  # llm | tool | approval | system
    name: Mapped[str] = mapped_column(String(120))  # e.g., "plan", "search_web", "execute_code"
    status: Mapped[str] = mapped_column(String(20), default="pending")
    input: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    output: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    tokens_used: Mapped[int] = mapped_column(Integer, default=0)
    cost_usd: Mapped[float] = mapped_column(default=0.0)
    latency_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    run: Mapped[AgentRun] = relationship(back_populates="steps")


class AgentApproval(Base):
    """Approval gate record for a step that requires human sign-off."""

    __tablename__ = "agent_approvals"
    __table_args__ = (
        CheckConstraint(
            "action IN ('pending','allow','deny')",
            name="ck_agent_approval_action",
        ),
        Index("ix_agent_approvals_run_status", "run_id", "action"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=_uuid)
    org_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("orgs.id", ondelete="CASCADE"), index=True)
    run_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("agent_runs.id", ondelete="CASCADE"), index=True
    )
    step_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("agent_steps.id", ondelete="SET NULL"), nullable=True, index=True
    )
    action: Mapped[str] = mapped_column(String(20), default="pending")
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    actor_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    tool_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    tool_args: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    run: Mapped[AgentRun] = relationship(back_populates="approvals")


class AgentTool(Base):
    """Registered tool available to agents (permissioned per role/org/workspace)."""

    __tablename__ = "agent_tools"
    __table_args__ = (
        UniqueConstraint("org_id", "name", name="uq_agent_tool_org_name"),
        CheckConstraint(
            "risk IN ('low','medium','high','critical')",
            name="ck_agent_tool_risk",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=_uuid)
    org_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("orgs.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(80), index=True)
    label: Mapped[str] = mapped_column(String(120))
    description: Mapped[str] = mapped_column(Text)
    kind: Mapped[str] = mapped_column(String(30))  # builtin | custom | mcp
    risk: Mapped[str] = mapped_column(String(20), default="low")  # low | medium | high | critical
    requires_approval: Mapped[bool] = mapped_column(default=False)
    allowed_roles: Mapped[list[str]] = mapped_column(JSON, default=list)  # e.g., ["admin","member"]
    allowed_workspaces: Mapped[list[uuid.UUID] | None] = mapped_column(JSON, nullable=True)  # null = all
    config_schema: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    # Executor configuration for custom HTTP tools (endpoint, method, header
    # templates). Secret values are never stored here; header templates
    # reference names in TELVYN_AGENT_TOOL_SECRETS.
    config: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    enabled: Mapped[bool] = mapped_column(default=True)
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )


class AgentToolInvocation(Base):
    """Audit log of every tool execution."""

    __tablename__ = "agent_tool_invocations"
    __table_args__ = (Index("ix_tool_invocations_run_step", "run_id", "step_id"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=_uuid)
    org_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("orgs.id", ondelete="CASCADE"), index=True)
    run_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("agent_runs.id", ondelete="CASCADE"), index=True
    )
    step_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("agent_steps.id", ondelete="CASCADE"), index=True
    )
    tool_name: Mapped[str] = mapped_column(String(120))
    tool_args: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    tool_result: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    approved: Mapped[bool] = mapped_column(default=False)
    approval_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("agent_approvals.id", ondelete="SET NULL"), nullable=True
    )
    actor_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    latency_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class AgentSchedule(Base):
    """A one-shot or recurring agent run schedule (autonomy L3)."""

    __tablename__ = "agent_schedules"
    __table_args__ = (
        CheckConstraint(
            "interval_seconds IS NULL OR interval_seconds >= 60",
            name="ck_agent_schedule_interval",
        ),
        Index("ix_agent_schedules_due", "enabled", "next_run_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=_uuid)
    org_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("orgs.id", ondelete="CASCADE"), index=True)
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), index=True
    )
    user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    agent_type: Mapped[str] = mapped_column(String(60))
    goal: Mapped[str] = mapped_column(Text)
    context: Mapped[dict[str, Any] | None] = mapped_column("metadata", JSON, nullable=True)
    provider: Mapped[str | None] = mapped_column(String(40), nullable=True)
    model: Mapped[str | None] = mapped_column(String(160), nullable=True)
    max_steps: Mapped[int] = mapped_column(Integer, default=20)
    max_tokens: Mapped[int] = mapped_column(Integer, default=100000)
    max_cost_usd: Mapped[float | None] = mapped_column(nullable=True)
    requires_approval: Mapped[bool] = mapped_column(default=False)
    interval_seconds: Mapped[int | None] = mapped_column(Integer, nullable=True)
    next_run_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    last_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    enabled: Mapped[bool] = mapped_column(default=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )


class AgentProfile(Base):
    """Reusable agent configuration: instructions, tool allowlist, and defaults."""

    __tablename__ = "agent_profiles"
    __table_args__ = (
        UniqueConstraint("org_id", "name", name="uq_agent_profile_org_name"),
        Index("ix_agent_profiles_org_enabled", "org_id", "enabled"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=_uuid)
    org_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("orgs.id", ondelete="CASCADE"), index=True
    )
    name: Mapped[str] = mapped_column(String(80))
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    agent_type: Mapped[str] = mapped_column(String(60), default="general")
    instructions: Mapped[str | None] = mapped_column(Text, nullable=True)
    provider: Mapped[str | None] = mapped_column(String(40), nullable=True)
    model: Mapped[str | None] = mapped_column(String(160), nullable=True)
    # None means "every tool available to the user/workspace".
    allowed_tools: Mapped[list[str] | None] = mapped_column(JSON, nullable=True)
    max_steps: Mapped[int] = mapped_column(Integer, default=20)
    max_tokens: Mapped[int] = mapped_column(Integer, default=100000)
    max_cost_usd: Mapped[float | None] = mapped_column(nullable=True)
    planning_enabled: Mapped[bool] = mapped_column(default=False)
    critic_enabled: Mapped[bool] = mapped_column(default=False)
    enabled: Mapped[bool] = mapped_column(default=True)
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )


class AgentCheckpoint(Base):
    """Durable LangGraph checkpoint blobs, one row per graph superstep."""

    __tablename__ = "agent_checkpoints"
    __table_args__ = (
        UniqueConstraint(
            "thread_id", "checkpoint_ns", "checkpoint_id", name="uq_agent_checkpoint"
        ),
        Index("ix_agent_checkpoints_thread", "thread_id", "checkpoint_ns", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=_uuid)
    org_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("orgs.id", ondelete="CASCADE"), index=True)
    thread_id: Mapped[str] = mapped_column(String(120))
    checkpoint_ns: Mapped[str] = mapped_column(String(200), default="")
    checkpoint_id: Mapped[str] = mapped_column(String(120))
    parent_checkpoint_id: Mapped[str | None] = mapped_column(String(120), nullable=True)
    checkpoint_type: Mapped[str] = mapped_column(String(40))
    checkpoint_blob: Mapped[bytes] = mapped_column(LargeBinary)
    metadata_type: Mapped[str] = mapped_column(String(40))
    metadata_blob: Mapped[bytes] = mapped_column(LargeBinary)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class AgentCheckpointWrite(Base):
    """Pending LangGraph task writes required to resume a crashed superstep."""

    __tablename__ = "agent_checkpoint_writes"
    __table_args__ = (
        UniqueConstraint(
            "thread_id",
            "checkpoint_ns",
            "checkpoint_id",
            "task_id",
            "idx",
            name="uq_agent_checkpoint_write",
        ),
        Index("ix_agent_checkpoint_writes_thread", "thread_id", "checkpoint_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=_uuid)
    org_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("orgs.id", ondelete="CASCADE"), index=True)
    thread_id: Mapped[str] = mapped_column(String(120))
    checkpoint_ns: Mapped[str] = mapped_column(String(200), default="")
    checkpoint_id: Mapped[str] = mapped_column(String(120))
    task_id: Mapped[str] = mapped_column(String(120))
    idx: Mapped[int] = mapped_column(Integer)
    channel: Mapped[str] = mapped_column(String(200))
    value_type: Mapped[str] = mapped_column(String(40))
    value_blob: Mapped[bytes] = mapped_column(LargeBinary)
    task_path: Mapped[str] = mapped_column(String(400), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

class AgentMemory(Base):
    """Explicit agent memory (user, workspace, or conversation summary).

    Memories are tenant- and workspace-scoped, optionally linked to the graph
    entity they describe, and expire according to a TTL when ``expires_at`` is
    set. Retrieval always filters by org and workspace first.
    """

    __tablename__ = "agent_memories"
    __table_args__ = (
        CheckConstraint(
            "scope IN ('user','workspace','conversation')",
            name="ck_agent_memory_scope",
        ),
        CheckConstraint(
            "kind IN ('fact','preference','summary','entity')",
            name="ck_agent_memory_kind",
        ),
        Index("ix_agent_memories_org", "org_id"),
        Index("ix_agent_memories_workspace", "workspace_id"),
        Index("ix_agent_memories_user", "user_id"),
        Index("ix_agent_memories_conversation", "conversation_id"),
        Index("ix_agent_memories_graph_entity", "graph_entity_id"),
        Index("ix_agent_memories_expires_at", "expires_at"),
        Index("ix_agent_memories_scope", "org_id", "workspace_id", "scope", "user_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=_uuid)
    org_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("orgs.id", ondelete="CASCADE"), nullable=False
    )
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False
    )
    user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    conversation_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("conversations.id", ondelete="SET NULL"), nullable=True
    )
    run_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("agent_runs.id", ondelete="SET NULL"), nullable=True
    )
    graph_entity_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("graph_entities.id", ondelete="SET NULL"), nullable=True
    )
    scope: Mapped[str] = mapped_column(String(20), default="workspace")
    kind: Mapped[str] = mapped_column(String(20), default="fact")
    key: Mapped[str | None] = mapped_column(String(160), nullable=True)
    content: Mapped[str] = mapped_column(Text)
    source: Mapped[str] = mapped_column(String(20), default="agent")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
