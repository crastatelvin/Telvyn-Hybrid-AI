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
            "status IN ('pending','running','waiting_approval','approved','rejected','completed','failed','cancelled')",
            name="ck_agent_run_status",
        ),
        Index("ix_agent_runs_workspace_status", "workspace_id", "status"),
        Index("ix_agent_runs_conversation", "conversation_id"),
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