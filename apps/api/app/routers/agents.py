"""Agent runtime API routes."""

from __future__ import annotations

import logging
import uuid
from datetime import UTC
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy import select

from app.deps import ContextDep, SessionDep, SettingsDep, require_csrf
from app.errors import RateLimitError
from app.models import Conversation, Membership
from app.routers.workspaces import get_workspace
from app.services.agents.dispatch import enqueue_agent_run
from app.services.agents.memory import (
    graph_entity_exists as memory_graph_entity_exists,
)
from app.services.agents.memory import (
    list_memories,
    save_memory,
)
from app.services.agents.models import (
    AgentApproval,
    AgentMemory,
    AgentRun,
    AgentSchedule,
    AgentStep,
    AgentTool,
    AgentToolInvocation,
)
from app.services.agents.schemas import (
    AgentApprovalOut,
    AgentApprovalRequest,
    AgentCancelRequest,
    AgentMemoryCreate,
    AgentMemoryOut,
    AgentReplayRequest,
    AgentResumeRequest,
    AgentRunCreate,
    AgentRunDetail,
    AgentRunOut,
    AgentScheduleCreate,
    AgentScheduleOut,
    AgentScheduleUpdate,
    AgentToolCreate,
    AgentToolInvocationOut,
    AgentToolOut,
    AgentToolUpdate,
)
from app.services.agents.state_machine import (
    cancel_agent_run,
    create_agent_run,
    replay_agent_run,
    resume_agent_run,
    run_agent_step,
)
from app.services.agents.tools import tool_registry
from app.services.audit import record_audit as audit_event

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/agents", tags=["agents"])


def _require_writer(context: ContextDep) -> None:
    context.require_role("owner", "admin", "member")


async def _enforce_rate_limit(
    request: Request,
    context: ContextDep,
    settings: Any,
    action: str,
) -> None:
    limiter = getattr(request.app.state, "limiter", None)
    if limiter is None:
        return
    allowed, retry_after = await limiter.allow(
        f"agent:{context.user.id}",
        limit=settings.agent_rate_limit_per_5m,
        window_seconds=300,
    )
    if not allowed:
        del retry_after, action
        raise RateLimitError(
            "You are starting agent work too quickly. Wait a moment and retry."
        )


# ===================== Helpers =====================


async def _get_workspace_id(
    context: ContextDep,
    db: SessionDep,
    workspace_id: uuid.UUID | None = None,
) -> uuid.UUID:
    """Resolve the workspace ID, verifying it belongs to the acting org.

    When ``workspace_id`` is None and the context carries an active workspace
    (set by middleware), that is used; otherwise the caller must supply one.
    """
    if workspace_id is not None:
        await get_workspace(db, context.org.id, workspace_id)
        return workspace_id
    raise HTTPException(status_code=400, detail="workspace_id required")


async def _user_roles(db: SessionDep, context: ContextDep) -> list[str]:
    membership_stmt = select(Membership.role).where(
        Membership.org_id == context.org.id,
        Membership.user_id == context.user.id,
    )
    return list((await db.execute(membership_stmt)).scalars().all())


# ===================== Agent Runs =====================


@router.post(
    "/runs",
    response_model=AgentRunOut,
    status_code=status.HTTP_201_CREATED,
)
async def create_run(
    payload: AgentRunCreate,
    request: Request,
    context: ContextDep,
    db: SessionDep,
    settings: SettingsDep,
    workspace_id: uuid.UUID = Query(..., description="Workspace ID"),
    _: None = Depends(require_csrf),
):
    """Create a new agent run."""
    _require_writer(context)
    workspace_id = await _get_workspace_id(context, db, workspace_id)
    await _enforce_rate_limit(request, context, settings, "create_run")
    if payload.conversation_id is not None:
        conversation = await db.get(Conversation, payload.conversation_id)
        if (
            conversation is None
            or conversation.org_id != context.org.id
            or conversation.workspace_id != workspace_id
        ):
            raise HTTPException(status_code=404, detail="Conversation not found")
    run = await create_agent_run(
        session=db,
        org_id=context.org.id,
        workspace_id=workspace_id,
        user_id=context.user.id,
        agent_type=payload.agent_type,
        provider=payload.provider,
        model=payload.model,
        goal=payload.goal,
        conversation_id=payload.conversation_id,
        context=payload.context,
        schedule_id=payload.schedule_id,
        replay_of_run_id=payload.replay_of_run_id,
        max_steps=payload.max_steps,
        max_tokens=payload.max_tokens,
        max_cost_usd=payload.max_cost_usd,
        requires_approval=payload.requires_approval,
    )
    await db.commit()

    audit_event(
        db,
        action="agent_run_created",
        org_id=context.org.id,
        actor_id=context.user.id,
        target_type="agent_run",
        target_id=str(run.id),
        meta={
            "agent_type": payload.agent_type,
            "provider": payload.provider,
            "model": payload.model,
            "goal": payload.goal[:200],
        },
    )
    await db.commit()
    return run


@router.get("/runs", response_model=list[AgentRunOut])
async def list_runs(
    context: ContextDep,
    db: SessionDep,
    workspace_id: uuid.UUID = Query(..., description="Workspace ID"),
    status_filter: str | None = Query(None, alias="status"),
    agent_type: str | None = None,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
):
    """List agent runs in the current workspace."""
    workspace_id = await _get_workspace_id(context, db, workspace_id)
    stmt = select(AgentRun).where(
        AgentRun.org_id == context.org.id,
        AgentRun.workspace_id == workspace_id,
    )
    if status_filter:
        stmt = stmt.where(AgentRun.status == status_filter)
    if agent_type:
        stmt = stmt.where(AgentRun.agent_type == agent_type)
    stmt = stmt.order_by(AgentRun.created_at.desc()).limit(limit).offset(offset)
    runs = list((await db.execute(stmt)).scalars().all())
    return runs


@router.get("/runs/{run_id}", response_model=AgentRunDetail)
async def get_run(
    run_id: uuid.UUID,
    context: ContextDep,
    db: SessionDep,
    workspace_id: uuid.UUID = Query(..., description="Workspace ID"),
):
    """Get an agent run with its steps."""
    workspace_id = await _get_workspace_id(context, db, workspace_id)
    stmt = select(AgentRun).where(
        AgentRun.id == run_id,
        AgentRun.org_id == context.org.id,
        AgentRun.workspace_id == workspace_id,
    )
    run = (await db.execute(stmt)).scalar_one_or_none()
    if not run:
        raise HTTPException(status_code=404, detail="Agent run not found")

    steps_stmt = select(AgentStep).where(
        AgentStep.run_id == run_id,
        AgentStep.org_id == context.org.id,
    ).order_by(AgentStep.step_number)
    steps = list((await db.execute(steps_stmt)).scalars().all())

    run_data = {
        "id": run.id,
        "org_id": run.org_id,
        "workspace_id": run.workspace_id,
        "conversation_id": run.conversation_id,
        "user_id": run.user_id,
        "agent_type": run.agent_type,
        "provider": run.provider,
        "model": run.model,
        "schedule_id": run.schedule_id,
        "replay_of_run_id": run.replay_of_run_id,
        "status": run.status,
        "goal": run.goal,
        "context": run.context,
        "state": run.state,
        "result": run.result,
        "error": run.error,
        "max_steps": run.max_steps,
        "max_tokens": run.max_tokens,
        "max_cost_usd": run.max_cost_usd,
        "requires_approval": run.requires_approval,
        "approval_action": run.approval_action,
        "approval_actor_id": run.approval_actor_id,
        "approval_reason": run.approval_reason,
        "approval_at": run.approval_at,
        "step_count": run.step_count,
        "tokens_used": run.tokens_used,
        "cost_usd": run.cost_usd,
        "created_at": run.created_at,
        "started_at": run.started_at,
        "completed_at": run.completed_at,
        "steps": [
            {
                "id": s.id,
                "org_id": s.org_id,
                "run_id": s.run_id,
                "step_number": s.step_number,
                "kind": s.kind,
                "name": s.name,
                "status": s.status,
                "input": s.input,
                "output": s.output,
                "error": s.error,
                "tokens_used": s.tokens_used,
                "cost_usd": s.cost_usd,
                "latency_ms": s.latency_ms,
                "created_at": s.created_at,
                "started_at": s.started_at,
                "completed_at": s.completed_at,
            }
            for s in steps
        ],
    }
    return AgentRunDetail.model_validate(run_data)


@router.post("/runs/{run_id}/execute", response_model=AgentRunOut)
async def execute_run_step(
    run_id: uuid.UUID,
    request: Request,
    context: ContextDep,
    db: SessionDep,
    settings: SettingsDep,
    workspace_id: uuid.UUID = Query(..., description="Workspace ID"),
    _: None = Depends(require_csrf),
):
    """Execute (or enqueue) one or more super-steps of the agent run."""
    _require_writer(context)
    workspace_id = await _get_workspace_id(context, db, workspace_id)
    await _enforce_rate_limit(request, context, settings, "execute_run")
    stmt = select(AgentRun).where(
        AgentRun.id == run_id,
        AgentRun.org_id == context.org.id,
        AgentRun.workspace_id == workspace_id,
    )
    run = (await db.execute(stmt)).scalar_one_or_none()
    if not run:
        raise HTTPException(status_code=404, detail="Agent run not found")

    if run.status not in ("pending", "running", "approved"):
        raise HTTPException(
            status_code=400,
            detail=f"Cannot execute run in status '{run.status}'",
        )

    if settings.agent_async_execution:
        try:
            await enqueue_agent_run(settings, run.id)
            return run
        except Exception:  # noqa: BLE001 - fall back to inline execution
            logger.warning("could not enqueue agent run %s; executing inline", run.id, exc_info=True)

    user_roles = await _user_roles(db, context)
    run = await run_agent_step(db, run, context.user, user_roles, settings)
    await db.commit()
    return run


@router.post("/runs/{run_id}/resume", response_model=AgentRunOut)
async def resume_run(
    run_id: uuid.UUID,
    payload: AgentResumeRequest,
    request: Request,
    context: ContextDep,
    db: SessionDep,
    settings: SettingsDep,
    workspace_id: uuid.UUID = Query(..., description="Workspace ID"),
    _: None = Depends(require_csrf),
):
    """Resume a waiting_approval run after an approval decision.

    ``allow`` executes the pending tool and continues the run; ``deny`` rejects
    it. This endpoint and ``/approvals/{id}/decide`` operate on the same
    approval record and are consistent.
    """
    _require_writer(context)
    workspace_id = await _get_workspace_id(context, db, workspace_id)
    await _enforce_rate_limit(request, context, settings, "resume_run")
    stmt = select(AgentRun).where(
        AgentRun.id == run_id,
        AgentRun.org_id == context.org.id,
        AgentRun.workspace_id == workspace_id,
    )
    run = (await db.execute(stmt)).scalar_one_or_none()
    if not run:
        raise HTTPException(status_code=404, detail="Agent run not found")

    if run.status != "waiting_approval":
        raise HTTPException(
            status_code=400,
            detail=f"Run is not waiting for approval (status: {run.status})",
        )

    user_roles = await _user_roles(db, context)
    run = await resume_agent_run(
        db,
        run,
        payload.action,
        payload.reason,
        context.user.id,
        settings,
        user=context.user,
        user_roles=user_roles,
        approval_id=payload.approval_id,
    )
    await db.commit()

    audit_event(
        db,
        action="agent_run_resumed",
        org_id=context.org.id,
        actor_id=context.user.id,
        target_type="agent_run",
        target_id=str(run.id),
        meta={"action": payload.action, "reason": payload.reason},
    )
    await db.commit()
    return run


@router.post("/runs/{run_id}/cancel", response_model=AgentRunOut)
async def cancel_run(
    run_id: uuid.UUID,
    context: ContextDep,
    db: SessionDep,
    payload: AgentCancelRequest | None = None,
    workspace_id: uuid.UUID = Query(..., description="Workspace ID"),
    _: None = Depends(require_csrf),
):
    """Cancel an agent run cooperatively."""
    _require_writer(context)
    workspace_id = await _get_workspace_id(context, db, workspace_id)
    stmt = select(AgentRun).where(
        AgentRun.id == run_id,
        AgentRun.org_id == context.org.id,
        AgentRun.workspace_id == workspace_id,
    )
    run = (await db.execute(stmt)).scalar_one_or_none()
    if not run:
        raise HTTPException(status_code=404, detail="Agent run not found")

    if run.status in ("completed", "failed", "cancelled", "rejected"):
        raise HTTPException(
            status_code=400,
            detail=f"Cannot cancel run in status '{run.status}'",
        )

    run = await cancel_agent_run(
        db, run, payload.reason if payload else None, context.user.id
    )
    await db.commit()

    audit_event(
        db,
        action="agent_run_cancelled",
        org_id=context.org.id,
        actor_id=context.user.id,
        target_type="agent_run",
        target_id=str(run.id),
        meta={"reason": run.error},
    )
    await db.commit()
    return run


@router.post("/runs/{run_id}/replay", response_model=AgentRunOut, status_code=status.HTTP_201_CREATED)
async def replay_run(
    run_id: uuid.UUID,
    request: Request,
    context: ContextDep,
    db: SessionDep,
    settings: SettingsDep,
    payload: AgentReplayRequest | None = None,
    workspace_id: uuid.UUID = Query(..., description="Workspace ID"),
    _: None = Depends(require_csrf),
):
    """Replay an existing run as a new run (replay_of_run_id linkage)."""
    _require_writer(context)
    workspace_id = await _get_workspace_id(context, db, workspace_id)
    await _enforce_rate_limit(request, context, settings, "replay_run")
    stmt = select(AgentRun).where(
        AgentRun.id == run_id,
        AgentRun.org_id == context.org.id,
        AgentRun.workspace_id == workspace_id,
    )
    original = (await db.execute(stmt)).scalar_one_or_none()
    if not original:
        raise HTTPException(status_code=404, detail="Agent run not found")

    new_run = await replay_agent_run(db, original, context.user.id, settings)
    await db.commit()

    audit_event(
        db,
        action="agent_run_replayed",
        org_id=context.org.id,
        actor_id=context.user.id,
        target_type="agent_run",
        target_id=str(new_run.id),
        meta={"replay_of_run_id": str(run_id), "reason": (payload.reason if payload else None)},
    )
    await db.commit()
    return new_run


# ===================== Approvals =====================


@router.get("/runs/{run_id}/approvals", response_model=list[AgentApprovalOut])
async def list_approvals(
    run_id: uuid.UUID,
    context: ContextDep,
    db: SessionDep,
    workspace_id: uuid.UUID = Query(..., description="Workspace ID"),
):
    """List approvals for an agent run."""
    workspace_id = await _get_workspace_id(context, db, workspace_id)
    run = (
        await db.execute(
            select(AgentRun).where(
                AgentRun.id == run_id,
                AgentRun.org_id == context.org.id,
                AgentRun.workspace_id == workspace_id,
            )
        )
    ).scalar_one_or_none()
    if not run:
        raise HTTPException(status_code=404, detail="Agent run not found")

    approvals_stmt = select(AgentApproval).where(
        AgentApproval.run_id == run_id,
        AgentApproval.org_id == context.org.id,
    ).order_by(AgentApproval.created_at.desc())
    approvals = list((await db.execute(approvals_stmt)).scalars().all())
    return approvals


@router.post("/approvals/{approval_id}/decide", response_model=AgentApprovalOut)
async def decide_approval(
    approval_id: uuid.UUID,
    payload: AgentApprovalRequest,
    request: Request,
    context: ContextDep,
    db: SessionDep,
    settings: SettingsDep,
    workspace_id: uuid.UUID = Query(..., description="Workspace ID"),
    _: None = Depends(require_csrf),
):
    """Decide on a pending approval (allow/deny).

    On ``allow`` the associated run is resumed and execution continues, so this
    endpoint and ``/runs/{id}/resume`` are consistent.
    """
    _require_writer(context)
    await _get_workspace_id(context, db, workspace_id)
    await _enforce_rate_limit(request, context, settings, "decide_approval")
    stmt = select(AgentApproval).where(
        AgentApproval.id == approval_id,
        AgentApproval.org_id == context.org.id,
        AgentApproval.action == "pending",
    )
    approval = (await db.execute(stmt)).scalar_one_or_none()
    if not approval:
        raise HTTPException(status_code=404, detail="Approval not found or already decided")

    run_stmt = select(AgentRun).where(
        AgentRun.id == approval.run_id,
        AgentRun.org_id == context.org.id,
        AgentRun.workspace_id == workspace_id,
    )
    run = (await db.execute(run_stmt)).scalar_one_or_none()
    if not run:
        raise HTTPException(status_code=404, detail="Associated run not found")
    if run.status != "waiting_approval":
        raise HTTPException(
            status_code=400,
            detail=f"Run is not waiting for approval (status: {run.status})",
        )

    user_roles = await _user_roles(db, context)
    run = await resume_agent_run(
        db,
        run,
        payload.action,
        payload.reason,
        context.user.id,
        settings,
        user=context.user,
        user_roles=user_roles,
        approval_id=approval.id,
    )
    await db.refresh(approval)
    await db.refresh(run)
    await db.commit()

    audit_event(
        db,
        action="agent_approval_decided",
        org_id=context.org.id,
        actor_id=context.user.id,
        target_type="agent_approval",
        target_id=str(approval.id),
        meta={"action": payload.action, "tool": approval.tool_name, "run_id": str(run.id)},
    )
    await db.commit()
    return approval


# ===================== Tools =====================


@router.get("/tools", response_model=list[AgentToolOut])
async def list_tools(
    context: ContextDep,
    db: SessionDep,
    enabled_only: bool = True,
):
    """List tools registered in the organization."""
    stmt = select(AgentTool).where(AgentTool.org_id == context.org.id)
    if enabled_only:
        stmt = stmt.where(AgentTool.enabled)
    stmt = stmt.order_by(AgentTool.name)
    tools = list((await db.execute(stmt)).scalars().all())
    return tools


@router.get("/tools/available", response_model=list[dict[str, Any]])
async def list_available_tools(
    context: ContextDep,
    db: SessionDep,
    workspace_id: uuid.UUID = Query(..., description="Workspace ID"),
):
    """List tools available to the current user in the current workspace."""
    workspace_id = await _get_workspace_id(context, db, workspace_id)
    user_roles = await _user_roles(db, context)

    available = await tool_registry.list_available(
        db, context.org.id, context.user, workspace_id, user_roles
    )
    return [
        {
            "name": t.name,
            "label": getattr(t, "label", t.name),
            "description": t.description,
            "risk": t.risk,
            "requires_approval": t.requires_approval,
            "config_schema": t.config_schema,
        }
        for t in available
    ]


@router.post("/tools", response_model=AgentToolOut, status_code=status.HTTP_201_CREATED)
async def create_tool(
    payload: AgentToolCreate,
    context: ContextDep,
    db: SessionDep,
    _: None = Depends(require_csrf),
):
    """Register a new tool (admin only)."""
    context.require_role("owner", "admin")

    stmt = select(AgentTool).where(
        AgentTool.org_id == context.org.id,
        AgentTool.name == payload.name,
    )
    existing = (await db.execute(stmt)).scalar_one_or_none()
    if existing:
        raise HTTPException(status_code=409, detail="Tool name already exists")

    tool = AgentTool(
        org_id=context.org.id,
        name=payload.name,
        label=payload.label,
        description=payload.description,
        kind=payload.kind,
        risk=payload.risk,
        requires_approval=payload.requires_approval,
        allowed_roles=payload.allowed_roles,
        allowed_workspaces=payload.allowed_workspaces,
        config_schema=payload.config_schema,
        enabled=payload.enabled,
        created_by=context.user.id,
    )
    db.add(tool)
    await db.commit()
    await db.refresh(tool)

    audit_event(
        db,
        action="agent_tool_created",
        org_id=context.org.id,
        actor_id=context.user.id,
        target_type="agent_tool",
        target_id=str(tool.id),
        meta={"name": tool.name, "kind": tool.kind, "risk": tool.risk},
    )
    await db.commit()
    return tool


@router.patch("/tools/{tool_id}", response_model=AgentToolOut)
async def update_tool(
    tool_id: uuid.UUID,
    payload: AgentToolUpdate,
    context: ContextDep,
    db: SessionDep,
    _: None = Depends(require_csrf),
):
    """Update a tool (admin only)."""
    context.require_role("owner", "admin")

    stmt = select(AgentTool).where(
        AgentTool.id == tool_id,
        AgentTool.org_id == context.org.id,
    )
    tool = (await db.execute(stmt)).scalar_one_or_none()
    if not tool:
        raise HTTPException(status_code=404, detail="Tool not found")

    update_data = payload.model_dump(exclude_unset=True)
    for field, value in update_data.items():
        setattr(tool, field, value)

    await db.commit()
    await db.refresh(tool)

    audit_event(
        db,
        action="agent_tool_updated",
        org_id=context.org.id,
        actor_id=context.user.id,
        target_type="agent_tool",
        target_id=str(tool.id),
        meta={key: str(value) for key, value in update_data.items()},
    )
    await db.commit()
    return tool


@router.delete("/tools/{tool_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_tool(
    tool_id: uuid.UUID,
    context: ContextDep,
    db: SessionDep,
    _: None = Depends(require_csrf),
):
    """Delete a tool (admin only)."""
    context.require_role("owner", "admin")

    stmt = select(AgentTool).where(
        AgentTool.id == tool_id,
        AgentTool.org_id == context.org.id,
    )
    tool = (await db.execute(stmt)).scalar_one_or_none()
    if not tool:
        raise HTTPException(status_code=404, detail="Tool not found")

    await db.delete(tool)
    await db.commit()

    audit_event(
        db,
        action="agent_tool_deleted",
        org_id=context.org.id,
        actor_id=context.user.id,
        target_type="agent_tool",
        target_id=str(tool_id),
    )
    await db.commit()


# ===================== Tool Invocations (Audit) =====================


@router.get("/runs/{run_id}/invocations", response_model=list[AgentToolInvocationOut])
async def list_invocations(
    run_id: uuid.UUID,
    context: ContextDep,
    db: SessionDep,
    workspace_id: uuid.UUID = Query(..., description="Workspace ID"),
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
):
    """List tool invocations for an agent run."""
    workspace_id = await _get_workspace_id(context, db, workspace_id)
    run = (
        await db.execute(
            select(AgentRun).where(
                AgentRun.id == run_id,
                AgentRun.org_id == context.org.id,
                AgentRun.workspace_id == workspace_id,
            )
        )
    ).scalar_one_or_none()
    if not run:
        raise HTTPException(status_code=404, detail="Agent run not found")

    inv_stmt = select(AgentToolInvocation).where(
        AgentToolInvocation.run_id == run_id,
        AgentToolInvocation.org_id == context.org.id,
    ).order_by(AgentToolInvocation.created_at.desc()).limit(limit).offset(offset)
    invocations = list((await db.execute(inv_stmt)).scalars().all())
    return invocations


# ===================== Memory =====================


@router.get("/memories", response_model=list[AgentMemoryOut])
async def list_agent_memories(
    context: ContextDep,
    db: SessionDep,
    workspace_id: uuid.UUID = Query(..., description="Workspace ID"),
    scope: Literal["all", "user", "workspace", "conversation"] = "all",
    kind: str | None = None,
    conversation_id: uuid.UUID | None = None,
    limit: int = Query(100, ge=1, le=200),
    offset: int = Query(0, ge=0),
):
    """List stored memories visible to the current user in a workspace."""
    workspace_id = await _get_workspace_id(context, db, workspace_id)
    if conversation_id is not None:
        conversation = await db.get(Conversation, conversation_id)
        if (
            conversation is None
            or conversation.org_id != context.org.id
            or conversation.workspace_id != workspace_id
        ):
            raise HTTPException(status_code=404, detail="Conversation not found")
    return await list_memories(
        db,
        org_id=context.org.id,
        workspace_id=workspace_id,
        user_id=context.user.id,
        scope=scope,
        kind=kind,
        conversation_id=conversation_id,
        limit=limit,
        offset=offset,
    )


@router.post(
    "/memories",
    response_model=AgentMemoryOut,
    status_code=status.HTTP_201_CREATED,
)
async def create_agent_memory(
    payload: AgentMemoryCreate,
    context: ContextDep,
    db: SessionDep,
    settings: SettingsDep,
    workspace_id: uuid.UUID = Query(..., description="Workspace ID"),
    _: None = Depends(require_csrf),
):
    """Explicitly save a memory (user, workspace, or conversation scoped)."""
    _require_writer(context)
    workspace_id = await _get_workspace_id(context, db, workspace_id)
    if payload.scope == "conversation" and payload.conversation_id is None:
        raise HTTPException(
            status_code=400,
            detail="conversation_id is required for conversation-scoped memories",
        )
    if payload.conversation_id is not None:
        conversation = await db.get(Conversation, payload.conversation_id)
        if (
            conversation is None
            or conversation.org_id != context.org.id
            or conversation.workspace_id != workspace_id
        ):
            raise HTTPException(status_code=404, detail="Conversation not found")
    if payload.graph_entity_id is not None and not await memory_graph_entity_exists(
        db, org_id=context.org.id, entity_id=payload.graph_entity_id
    ):
        raise HTTPException(status_code=404, detail="Graph entity not found")

    memory, created = await save_memory(
        db,
        settings,
        org_id=context.org.id,
        workspace_id=workspace_id,
        user_id=context.user.id,
        conversation_id=payload.conversation_id,
        graph_entity_id=payload.graph_entity_id,
        scope=payload.scope,
        kind=payload.kind,
        key=payload.key.strip() if payload.key and payload.key.strip() else None,
        content=payload.content,
        source="user",
        ttl_days=payload.ttl_days,
    )
    audit_event(
        db,
        action="agent_memory_saved",
        org_id=context.org.id,
        actor_id=context.user.id,
        target_type="agent_memory",
        target_id=str(memory.id),
        meta={
            "scope": memory.scope,
            "kind": memory.kind,
            "key": memory.key,
            "created": created,
            "source": memory.source,
        },
    )
    await db.commit()
    await db.refresh(memory)
    return memory


@router.delete("/memories/{memory_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_agent_memory(
    memory_id: uuid.UUID,
    context: ContextDep,
    db: SessionDep,
    workspace_id: uuid.UUID = Query(..., description="Workspace ID"),
    _: None = Depends(require_csrf),
):
    """Delete a stored memory explicitly."""
    _require_writer(context)
    workspace_id = await _get_workspace_id(context, db, workspace_id)
    memory = (
        await db.execute(
            select(AgentMemory).where(
                AgentMemory.id == memory_id,
                AgentMemory.org_id == context.org.id,
                AgentMemory.workspace_id == workspace_id,
            )
        )
    ).scalar_one_or_none()
    if memory is None:
        raise HTTPException(status_code=404, detail="Memory not found")
    if memory.scope == "user" and memory.user_id != context.user.id and not context.can_admin:
        raise HTTPException(
            status_code=403,
            detail="You can only delete your own user-scoped memories",
        )
    meta = {"scope": memory.scope, "kind": memory.kind, "key": memory.key}
    await db.delete(memory)
    audit_event(
        db,
        action="agent_memory_deleted",
        org_id=context.org.id,
        actor_id=context.user.id,
        target_type="agent_memory",
        target_id=str(memory_id),
        meta=meta,
    )
    await db.commit()


# ===================== Schedules =====================


@router.get("/schedules", response_model=list[AgentScheduleOut])
async def list_schedules(
    context: ContextDep,
    db: SessionDep,
    workspace_id: uuid.UUID = Query(..., description="Workspace ID"),
    enabled_only: bool = False,
):
    """List agent schedules for a workspace."""
    workspace_id = await _get_workspace_id(context, db, workspace_id)
    stmt = select(AgentSchedule).where(
        AgentSchedule.org_id == context.org.id,
        AgentSchedule.workspace_id == workspace_id,
    )
    if enabled_only:
        stmt = stmt.where(AgentSchedule.enabled)
    stmt = stmt.order_by(AgentSchedule.next_run_at.asc())
    schedules = list((await db.execute(stmt)).scalars().all())
    return schedules


@router.post("/schedules", response_model=AgentScheduleOut, status_code=status.HTTP_201_CREATED)
async def create_schedule(
    payload: AgentScheduleCreate,
    request: Request,
    context: ContextDep,
    db: SessionDep,
    settings: SettingsDep,
    workspace_id: uuid.UUID = Query(..., description="Workspace ID"),
    _: None = Depends(require_csrf),
):
    """Create a one-shot or recurring agent schedule."""
    _require_writer(context)
    workspace_id = await _get_workspace_id(context, db, workspace_id)
    await _enforce_rate_limit(request, context, settings, "create_schedule")
    next_run_at = payload.next_run_at
    if next_run_at.tzinfo is None:
        next_run_at = next_run_at.replace(tzinfo=UTC)

    schedule = AgentSchedule(
        org_id=context.org.id,
        workspace_id=workspace_id,
        user_id=context.user.id,
        agent_type=payload.agent_type,
        provider=payload.provider,
        model=payload.model,
        context=payload.context,
        max_steps=payload.max_steps,
        max_tokens=payload.max_tokens,
        max_cost_usd=payload.max_cost_usd,
        requires_approval=payload.requires_approval,
        interval_seconds=payload.interval_seconds,
        next_run_at=next_run_at,
        last_run_at=None,
        enabled=payload.enabled,
    )
    db.add(schedule)
    await db.commit()
    await db.refresh(schedule)

    audit_event(
        db,
        action="agent_schedule_created",
        org_id=context.org.id,
        actor_id=context.user.id,
        target_type="agent_schedule",
        target_id=str(schedule.id),
        meta={"agent_type": payload.agent_type, "interval_seconds": payload.interval_seconds},
    )
    await db.commit()
    return schedule


@router.get("/schedules/{schedule_id}", response_model=AgentScheduleOut)
async def get_schedule(
    schedule_id: uuid.UUID,
    context: ContextDep,
    db: SessionDep,
    workspace_id: uuid.UUID = Query(..., description="Workspace ID"),
):
    """Get a single agent schedule."""
    workspace_id = await _get_workspace_id(context, db, workspace_id)
    stmt = select(AgentSchedule).where(
        AgentSchedule.id == schedule_id,
        AgentSchedule.org_id == context.org.id,
        AgentSchedule.workspace_id == workspace_id,
    )
    schedule = (await db.execute(stmt)).scalar_one_or_none()
    if not schedule:
        raise HTTPException(status_code=404, detail="Agent schedule not found")
    return schedule


@router.patch("/schedules/{schedule_id}", response_model=AgentScheduleOut)
async def update_schedule(
    schedule_id: uuid.UUID,
    payload: AgentScheduleUpdate,
    context: ContextDep,
    db: SessionDep,
    workspace_id: uuid.UUID = Query(..., description="Workspace ID"),
    _: None = Depends(require_csrf),
):
    """Update an agent schedule."""
    _require_writer(context)
    workspace_id = await _get_workspace_id(context, db, workspace_id)
    stmt = select(AgentSchedule).where(
        AgentSchedule.id == schedule_id,
        AgentSchedule.org_id == context.org.id,
        AgentSchedule.workspace_id == workspace_id,
    )
    schedule = (await db.execute(stmt)).scalar_one_or_none()
    if not schedule:
        raise HTTPException(status_code=404, detail="Agent schedule not found")

    update_data = payload.model_dump(exclude_unset=True)
    if "next_run_at" in update_data and update_data["next_run_at"] is not None:
        nr = update_data["next_run_at"]
        if nr.tzinfo is None:
            update_data["next_run_at"] = nr.replace(tzinfo=UTC)
    for field, value in update_data.items():
        setattr(schedule, field, value)

    await db.commit()
    await db.refresh(schedule)

    audit_event(
        db,
        action="agent_schedule_updated",
        org_id=context.org.id,
        actor_id=context.user.id,
        target_type="agent_schedule",
        target_id=str(schedule.id),
        meta={"fields": sorted(update_data.keys())},
    )
    await db.commit()
    return schedule


@router.delete("/schedules/{schedule_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_schedule(
    schedule_id: uuid.UUID,
    context: ContextDep,
    db: SessionDep,
    workspace_id: uuid.UUID = Query(..., description="Workspace ID"),
    _: None = Depends(require_csrf),
):
    """Delete an agent schedule."""
    _require_writer(context)
    workspace_id = await _get_workspace_id(context, db, workspace_id)
    stmt = select(AgentSchedule).where(
        AgentSchedule.id == schedule_id,
        AgentSchedule.org_id == context.org.id,
        AgentSchedule.workspace_id == workspace_id,
    )
    schedule = (await db.execute(stmt)).scalar_one_or_none()
    if not schedule:
        raise HTTPException(status_code=404, detail="Agent schedule not found")

    await db.delete(schedule)
    audit_event(
        db,
        action="agent_schedule_deleted",
        org_id=context.org.id,
        actor_id=context.user.id,
        target_type="agent_schedule",
        target_id=str(schedule_id),
    )
    await db.commit()


@router.post("/schedules/{schedule_id}/enable", response_model=AgentScheduleOut)
async def enable_schedule(
    schedule_id: uuid.UUID,
    context: ContextDep,
    db: SessionDep,
    workspace_id: uuid.UUID = Query(..., description="Workspace ID"),
    _: None = Depends(require_csrf),
):
    _require_writer(context)
    workspace_id = await _get_workspace_id(context, db, workspace_id)
    stmt = select(AgentSchedule).where(
        AgentSchedule.id == schedule_id,
        AgentSchedule.org_id == context.org.id,
        AgentSchedule.workspace_id == workspace_id,
    )
    schedule = (await db.execute(stmt)).scalar_one_or_none()
    if not schedule:
        raise HTTPException(status_code=404, detail="Agent schedule not found")
    schedule.enabled = True
    await db.commit()
    await db.refresh(schedule)
    audit_event(
        db,
        action="agent_schedule_enabled",
        org_id=context.org.id,
        actor_id=context.user.id,
        target_type="agent_schedule",
        target_id=str(schedule.id),
    )
    await db.commit()
    return schedule


@router.post("/schedules/{schedule_id}/disable", response_model=AgentScheduleOut)
async def disable_schedule(
    schedule_id: uuid.UUID,
    context: ContextDep,
    db: SessionDep,
    workspace_id: uuid.UUID = Query(..., description="Workspace ID"),
    _: None = Depends(require_csrf),
):
    _require_writer(context)
    workspace_id = await _get_workspace_id(context, db, workspace_id)
    stmt = select(AgentSchedule).where(
        AgentSchedule.id == schedule_id,
        AgentSchedule.org_id == context.org.id,
        AgentSchedule.workspace_id == workspace_id,
    )
    schedule = (await db.execute(stmt)).scalar_one_or_none()
    if not schedule:
        raise HTTPException(status_code=404, detail="Agent schedule not found")
    schedule.enabled = False
    await db.commit()
    await db.refresh(schedule)
    audit_event(
        db,
        action="agent_schedule_disabled",
        org_id=context.org.id,
        actor_id=context.user.id,
        target_type="agent_schedule",
        target_id=str(schedule.id),
    )
    await db.commit()
    return schedule
