"""Agent runtime API routes."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select

from app.deps import ContextDep, SessionDep, require_csrf
from app.models import Membership
from app.services.agents.models import (
    AgentApproval,
    AgentRun,
    AgentStep,
    AgentTool,
    AgentToolInvocation,
)
from app.services.agents.schemas import (
    AgentApprovalOut,
    AgentApprovalRequest,
    AgentCancelRequest,
    AgentResumeRequest,
    AgentRunCreate,
    AgentRunDetail,
    AgentRunOut,
    AgentToolCreate,
    AgentToolInvocationOut,
    AgentToolOut,
    AgentToolUpdate,
)
from app.services.agents.state_machine import (
    create_agent_run,
    resume_agent_run,
    run_agent_step,
)
from app.services.agents.tools import tool_registry
from app.services.audit import record_audit as audit_event

router = APIRouter(prefix="/agents", tags=["agents"])


# ===================== Helper =====================

async def _get_workspace_id(context: ContextDep, db: SessionDep, workspace_id: uuid.UUID | None = None) -> uuid.UUID:
    """Get the workspace ID from context or parameter."""
    if workspace_id:
        # Verify user has access to this workspace
        stmt = select(Membership).where(
            Membership.org_id == context.org.id,
            Membership.user_id == context.user.id,
        )
        (await db.execute(stmt)).scalars().all()
        # For simplicity, allow any workspace in the org
        return workspace_id
    # In a real app, you'd get this from a header or session
    # For now, require it as a query parameter or header
    raise HTTPException(status_code=400, detail="workspace_id required")


# ===================== Agent Runs =====================

@router.post("/runs", response_model=AgentRunOut, status_code=status.HTTP_201_CREATED)
async def create_run(
    payload: AgentRunCreate,
    context: ContextDep,
    db: SessionDep,
    workspace_id: uuid.UUID = Query(..., description="Workspace ID"),
    _: None = Depends(require_csrf),
):
    """Create a new agent run."""
    run = await create_agent_run(
        session=db,
        org_id=context.org.id,
        workspace_id=workspace_id,
        user_id=context.user.id,
        agent_type=payload.agent_type,
        goal=payload.goal,
        conversation_id=payload.conversation_id,
        context=payload.context,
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
        meta={"agent_type": payload.agent_type, "goal": payload.goal[:200]},
    )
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
    stmt = select(AgentRun).where(
        AgentRun.id == run_id,
        AgentRun.org_id == context.org.id,
        AgentRun.workspace_id == workspace_id,
    )
    run = (await db.execute(stmt)).scalar_one_or_none()
    if not run:
        raise HTTPException(status_code=404, detail="Agent run not found")

    # Load steps
    steps_stmt = select(AgentStep).where(
        AgentStep.run_id == run_id,
        AgentStep.org_id == context.org.id,
    ).order_by(AgentStep.step_number)
    steps = list((await db.execute(steps_stmt)).scalars().all())

    # Build response manually to avoid lazy loading issues
    run_data = {
        "id": run.id,
        "org_id": run.org_id,
        "workspace_id": run.workspace_id,
        "conversation_id": run.conversation_id,
        "user_id": run.user_id,
        "agent_type": run.agent_type,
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
    context: ContextDep,
    db: SessionDep,
    workspace_id: uuid.UUID = Query(..., description="Workspace ID"),
    _: None = Depends(require_csrf),
):
    """Execute a single step of the agent run."""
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

    # Get user roles in workspace
    membership_stmt = select(Membership.role).where(
        Membership.org_id == context.org.id,
        Membership.user_id == context.user.id,
    )
    user_roles = list((await db.execute(membership_stmt)).scalars().all())

    run = await run_agent_step(db, run, context.user, user_roles)
    await db.commit()
    return run


@router.post("/runs/{run_id}/resume", response_model=AgentRunOut)
async def resume_run(
    run_id: uuid.UUID,
    payload: AgentResumeRequest,
    context: ContextDep,
    db: SessionDep,
    workspace_id: uuid.UUID = Query(..., description="Workspace ID"),
    _: None = Depends(require_csrf),
):
    """Resume an agent run after an approval decision."""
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

    run = await resume_agent_run(
        db, run, payload.action, payload.reason, context.user.id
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
    return run


@router.post("/runs/{run_id}/cancel", response_model=AgentRunOut)
async def cancel_run(
    run_id: uuid.UUID,
    payload: AgentCancelRequest | None = None,
    context: ContextDep = None,
    db: SessionDep = None,
    workspace_id: uuid.UUID = Query(..., description="Workspace ID"),
    _: None = Depends(require_csrf),
):
    """Cancel an agent run."""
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

    run.status = "cancelled"
    run.completed_at = datetime.utcnow()
    run.error = payload.reason if payload else "Cancelled by user"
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
    return run


# ===================== Approvals =====================

@router.get("/runs/{run_id}/approvals", response_model=list[AgentApprovalOut])
async def list_approvals(
    run_id: uuid.UUID,
    context: ContextDep,
    db: SessionDep,
    workspace_id: uuid.UUID = Query(..., description="Workspace ID"),
):
    """List approvals for an agent run."""
    stmt = select(AgentRun).where(
        AgentRun.id == run_id,
        AgentRun.org_id == context.org.id,
        AgentRun.workspace_id == workspace_id,
    )
    run = (await db.execute(stmt)).scalar_one_or_none()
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
    context: ContextDep,
    db: SessionDep,
    workspace_id: uuid.UUID = Query(..., description="Workspace ID"),
    _: None = Depends(require_csrf),
):
    """Decide on a pending approval (allow/deny)."""
    stmt = select(AgentApproval).where(
        AgentApproval.id == approval_id,
        AgentApproval.org_id == context.org.id,
        AgentApproval.action == "pending",
    )
    approval = (await db.execute(stmt)).scalar_one_or_none()
    if not approval:
        raise HTTPException(status_code=404, detail="Approval not found or already decided")

    # Verify the run is in this workspace
    run_stmt = select(AgentRun).where(
        AgentRun.id == approval.run_id,
        AgentRun.org_id == context.org.id,
        AgentRun.workspace_id == workspace_id,
    )
    run = (await db.execute(run_stmt)).scalar_one_or_none()
    if not run:
        raise HTTPException(status_code=404, detail="Associated run not found")

    # Update approval
    approval.action = payload.action
    approval.reason = payload.reason
    approval.actor_id = context.user.id
    approval.decided_at = datetime.utcnow()

    # Update run
    run.approval_action = payload.action
    run.approval_actor_id = context.user.id
    run.approval_reason = payload.reason
    run.approval_at = datetime.utcnow()

    if payload.action == "deny":
        run.status = "rejected"
        run.completed_at = datetime.utcnow()
        run.error = payload.reason or "Approval denied"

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
    return approval


# ===================== Tools =====================

@router.get("/tools", response_model=list[AgentToolOut])
async def list_tools(
    context: ContextDep,
    db: SessionDep,
    enabled_only: bool = True,
):
    """List tools available in the organization."""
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
    membership_stmt = select(Membership.role).where(
        Membership.org_id == context.org.id,
        Membership.user_id == context.user.id,
    )
    user_roles = list((await db.execute(membership_stmt)).scalars().all())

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
    # Check admin role
    if context.role not in ("owner", "admin"):
        raise HTTPException(status_code=403, detail="Admin access required")

    # Check name uniqueness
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
    if context.role not in ("owner", "admin"):
        raise HTTPException(status_code=403, detail="Admin access required")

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
        meta=update_data,
    )
    return tool


@router.delete("/tools/{tool_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_tool(
    tool_id: uuid.UUID,
    context: ContextDep,
    db: SessionDep,
    _: None = Depends(require_csrf),
):
    """Delete a tool (admin only)."""
    if context.role not in ("owner", "admin"):
        raise HTTPException(status_code=403, detail="Admin access required")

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
    stmt = select(AgentRun).where(
        AgentRun.id == run_id,
        AgentRun.org_id == context.org.id,
        AgentRun.workspace_id == workspace_id,
    )
    run = (await db.execute(stmt)).scalar_one_or_none()
    if not run:
        raise HTTPException(status_code=404, detail="Agent run not found")

    inv_stmt = select(AgentToolInvocation).where(
        AgentToolInvocation.run_id == run_id,
        AgentToolInvocation.org_id == context.org.id,
    ).order_by(AgentToolInvocation.created_at.desc()).limit(limit).offset(offset)
    invocations = list((await db.execute(inv_stmt)).scalars().all())
    return invocations