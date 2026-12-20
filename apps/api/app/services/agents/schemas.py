"""Agent runtime request/response schemas."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


class AgentRunCreate(BaseModel):
    agent_type: str = Field(default="general", min_length=1, max_length=60)
    goal: str = Field(min_length=1, max_length=8000)
    conversation_id: uuid.UUID | None = None
    profile_id: uuid.UUID | None = None
    context: dict[str, Any] | None = None
    provider: str | None = None
    model: str | None = None
    schedule_id: uuid.UUID | None = None
    replay_of_run_id: uuid.UUID | None = None
    max_steps: int = Field(default=20, ge=1, le=100)
    max_tokens: int = Field(default=100_000, ge=1_000, le=1_000_000)
    max_cost_usd: float | None = Field(default=None, ge=0.01, le=1000.0)
    requires_approval: bool = False
    planning_enabled: bool = False
    critic_enabled: bool = False
    output_schema: dict[str, Any] | None = None

    @field_validator("output_schema")
    @classmethod
    def _validate_output_schema(
        cls, value: dict[str, Any] | None
    ) -> dict[str, Any] | None:
        if value is None:
            return None
        if not isinstance(value, dict):
            raise ValueError("output_schema must be a JSON schema object")
        schema_type = value.get("type")
        if schema_type is not None and schema_type != "object":
            raise ValueError("output_schema must describe a JSON object")
        return value


class AgentRunUpdate(BaseModel):
    goal: str | None = Field(default=None, min_length=1, max_length=8000)
    max_steps: int | None = Field(default=None, ge=1, le=100)
    max_tokens: int | None = Field(default=None, ge=1_000, le=1_000_000)
    max_cost_usd: float | None = Field(default=None, ge=0.01, le=1000.0)


class AgentRunOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    org_id: uuid.UUID
    workspace_id: uuid.UUID
    conversation_id: uuid.UUID | None
    user_id: uuid.UUID | None
    agent_type: str
    provider: str | None
    model: str | None
    schedule_id: uuid.UUID | None
    replay_of_run_id: uuid.UUID | None
    parent_run_id: uuid.UUID | None
    status: str
    goal: str
    context: dict[str, Any] | None
    state: dict[str, Any] | None
    result: dict[str, Any] | None
    error: str | None
    max_steps: int
    max_tokens: int
    max_cost_usd: float | None
    requires_approval: bool
    planning_enabled: bool
    critic_enabled: bool
    approval_action: str | None
    approval_actor_id: uuid.UUID | None
    approval_reason: str | None
    approval_at: datetime | None
    step_count: int
    tokens_used: int
    cost_usd: float
    attempt: int
    max_attempts: int
    lease_expires_at: datetime | None
    heartbeat_at: datetime | None
    next_attempt_at: datetime | None
    queued_at: datetime | None
    created_at: datetime
    started_at: datetime | None
    completed_at: datetime | None


class AgentStepOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    org_id: uuid.UUID
    run_id: uuid.UUID
    step_number: int
    kind: str
    name: str
    status: str
    input: dict[str, Any] | None
    output: dict[str, Any] | None
    error: str | None
    tokens_used: int
    cost_usd: float
    latency_ms: int | None
    created_at: datetime
    started_at: datetime | None
    completed_at: datetime | None


class AgentRunDetail(AgentRunOut):
    steps: list[AgentStepOut] = Field(default_factory=list)


class AgentApprovalRequest(BaseModel):
    action: Literal["allow", "deny"] = Field(...)
    reason: str | None = Field(default=None, max_length=2000)


class AgentApprovalOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    org_id: uuid.UUID
    run_id: uuid.UUID
    step_id: uuid.UUID | None
    action: str
    reason: str | None
    actor_id: uuid.UUID | None
    tool_name: str | None
    tool_args: dict[str, Any] | None
    created_at: datetime
    decided_at: datetime | None
    expires_at: datetime | None


class AgentToolCreate(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    label: str = Field(min_length=1, max_length=120)
    description: str = Field(min_length=1, max_length=2000)
    kind: Literal["builtin", "custom", "mcp"] = "builtin"
    risk: Literal["low", "medium", "high", "critical"] = "low"
    requires_approval: bool = False
    allowed_roles: list[str] = Field(default_factory=list)
    allowed_workspaces: list[uuid.UUID] | None = None
    config_schema: dict[str, Any] | None = None
    config: dict[str, Any] | None = None
    enabled: bool = True


class AgentToolUpdate(BaseModel):
    label: str | None = Field(default=None, min_length=1, max_length=120)
    description: str | None = Field(default=None, min_length=1, max_length=2000)
    risk: Literal["low", "medium", "high", "critical"] | None = None
    requires_approval: bool | None = None
    allowed_roles: list[str] | None = None
    allowed_workspaces: list[uuid.UUID] | None = None
    config_schema: dict[str, Any] | None = None
    config: dict[str, Any] | None = None
    enabled: bool | None = None


class AgentToolOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    org_id: uuid.UUID
    name: str
    label: str
    description: str
    kind: str
    risk: str
    requires_approval: bool
    allowed_roles: list[str]
    allowed_workspaces: list[uuid.UUID] | None
    config_schema: dict[str, Any] | None
    config: dict[str, Any] | None
    enabled: bool
    created_by: uuid.UUID | None
    created_at: datetime
    updated_at: datetime


class AgentToolInvocationOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    org_id: uuid.UUID
    run_id: uuid.UUID
    step_id: uuid.UUID
    tool_name: str
    tool_args: dict[str, Any] | None
    tool_result: dict[str, Any] | None
    approved: bool
    approval_id: uuid.UUID | None
    actor_id: uuid.UUID | None
    latency_ms: int | None
    error: str | None
    created_at: datetime


class AgentResumeRequest(BaseModel):
    """Resume a waiting_approval run after an approval decision."""
    approval_id: uuid.UUID | None = None
    action: Literal["allow", "deny"]
    reason: str | None = Field(default=None, max_length=2000)


class AgentCancelRequest(BaseModel):
    reason: str | None = Field(default=None, max_length=1000)


class AgentPauseRequest(BaseModel):
    reason: str | None = Field(default=None, max_length=1000)


# ---------------------------------------------------------------------------
# Schedules
# ---------------------------------------------------------------------------


class AgentScheduleCreate(BaseModel):
    agent_type: str = Field(min_length=1, max_length=60)
    goal: str = Field(min_length=1, max_length=8000)
    context: dict[str, Any] | None = None
    provider: str | None = None
    model: str | None = None
    max_steps: int = Field(default=20, ge=1, le=100)
    max_tokens: int = Field(default=100_000, ge=1_000, le=1_000_000)
    max_cost_usd: float | None = Field(default=None, ge=0.01, le=1000.0)
    requires_approval: bool = False
    interval_seconds: int | None = Field(default=None, ge=60, le=43_200)
    next_run_at: datetime
    enabled: bool = True


class AgentScheduleUpdate(BaseModel):
    goal: str | None = Field(default=None, min_length=1, max_length=8000)
    agent_type: str | None = Field(default=None, min_length=1, max_length=60)
    provider: str | None = None
    model: str | None = None
    max_steps: int | None = Field(default=None, ge=1, le=100)
    max_tokens: int | None = Field(default=None, ge=1_000, le=1_000_000)
    max_cost_usd: float | None = Field(default=None, ge=0.01, le=1000.0)
    requires_approval: bool | None = None
    interval_seconds: int | None = Field(default=None, ge=60, le=43_200)
    next_run_at: datetime | None = None
    enabled: bool | None = None


class AgentScheduleOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    org_id: uuid.UUID
    workspace_id: uuid.UUID
    user_id: uuid.UUID | None
    agent_type: str
    provider: str | None
    model: str | None
    context: dict[str, Any] | None
    max_steps: int
    max_tokens: int
    max_cost_usd: float | None
    requires_approval: bool
    interval_seconds: int | None
    next_run_at: datetime
    last_run_at: datetime | None
    enabled: bool
    created_at: datetime
    updated_at: datetime


# ---------------------------------------------------------------------------
# Replay
# ---------------------------------------------------------------------------


class AgentReplayRequest(BaseModel):
    """Create a replay run of an existing run."""
    reason: str | None = Field(default=None, max_length=2000)
    from_checkpoint: int | None = Field(
        default=None,
        ge=1,
        description=(
            "Branch from this 1-based committed checkpoint ordinal instead of "
            "starting fresh"
        ),
    )


# ---------------------------------------------------------------------------
# Memory
# ---------------------------------------------------------------------------


class AgentMemoryCreate(BaseModel):
    content: str = Field(min_length=1, max_length=6000)
    scope: Literal["user", "workspace", "conversation"] = "workspace"
    kind: Literal["fact", "preference", "summary", "entity"] = "fact"
    key: str | None = Field(default=None, max_length=160)
    conversation_id: uuid.UUID | None = None
    graph_entity_id: uuid.UUID | None = None
    ttl_days: int | None = Field(default=None, ge=1, le=3650)


class AgentMemoryOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    org_id: uuid.UUID
    workspace_id: uuid.UUID
    user_id: uuid.UUID | None
    conversation_id: uuid.UUID | None
    run_id: uuid.UUID | None
    graph_entity_id: uuid.UUID | None
    scope: str
    kind: str
    key: str | None
    content: str
    source: str
    created_at: datetime
    updated_at: datetime
    expires_at: datetime | None


# ---------------------------------------------------------------------------
# Profiles
# ---------------------------------------------------------------------------


class AgentProfileCreate(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    description: str | None = Field(default=None, max_length=2000)
    agent_type: str = Field(default="general", min_length=1, max_length=60)
    instructions: str | None = Field(default=None, max_length=8000)
    provider: str | None = Field(default=None, max_length=40)
    model: str | None = Field(default=None, max_length=160)
    allowed_tools: list[str] | None = None
    max_steps: int = Field(default=20, ge=1, le=100)
    max_tokens: int = Field(default=100_000, ge=1_000, le=1_000_000)
    max_cost_usd: float | None = Field(default=None, ge=0.01, le=1000.0)
    planning_enabled: bool = False
    critic_enabled: bool = False
    enabled: bool = True


class AgentProfileUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=80)
    description: str | None = Field(default=None, max_length=2000)
    agent_type: str | None = Field(default=None, min_length=1, max_length=60)
    instructions: str | None = Field(default=None, max_length=8000)
    provider: str | None = Field(default=None, max_length=40)
    model: str | None = Field(default=None, max_length=160)
    allowed_tools: list[str] | None = None
    max_steps: int | None = Field(default=None, ge=1, le=100)
    max_tokens: int | None = Field(default=None, ge=1_000, le=1_000_000)
    max_cost_usd: float | None = Field(default=None, ge=0.01, le=1000.0)
    planning_enabled: bool | None = None
    critic_enabled: bool | None = None
    enabled: bool | None = None


class AgentProfileOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    org_id: uuid.UUID
    name: str
    description: str | None
    agent_type: str
    instructions: str | None
    provider: str | None
    model: str | None
    allowed_tools: list[str] | None
    max_steps: int
    max_tokens: int
    max_cost_usd: float | None
    planning_enabled: bool
    critic_enabled: bool
    enabled: bool
    created_by: uuid.UUID | None
    created_at: datetime
    updated_at: datetime
