"""LangGraph-based agent state machine.

This module implements the core agent runtime using LangGraph for
checkpointing, streaming, and state management.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any, Literal

from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, StateGraph
from langgraph.types import RunnableConfig
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import User
from app.services.agents.models import AgentApproval, AgentRun, AgentStep
from app.services.agents.tools import ToolApprovalRequired, tool_registry

# ===================== State Definition =====================

class AgentState(BaseModel):
    """LangGraph state for an agent run."""

    run_id: uuid.UUID
    org_id: uuid.UUID
    workspace_id: uuid.UUID
    user_id: uuid.UUID | None
    agent_type: str
    goal: str
    context: dict[str, Any] | None = None
    max_steps: int = 20
    max_tokens: int = 100000
    max_cost_usd: float | None = None
    requires_approval: bool = False

    # Runtime state
    step_count: int = 0
    tokens_used: int = 0
    cost_usd: float = 0.0
    status: Literal[
        "pending",
        "running",
        "waiting_approval",
        "approved",
        "rejected",
        "completed",
        "failed",
        "cancelled",
    ] = "pending"

    # Conversation history for the agent
    messages: list[dict[str, Any]] = Field(default_factory=list)

    # Current step being executed
    current_step: dict[str, Any] | None = None

    # Approval state
    pending_approval_id: uuid.UUID | None = None
    pending_tool_name: str | None = None
    pending_tool_args: dict[str, Any] | None = None

    # Final result
    result: dict[str, Any] | None = None
    error: str | None = None


# ===================== Agent Prompts =====================

SYSTEM_PROMPTS = {
    "researcher": """You are a research agent. Your goal is to investigate topics thoroughly by:
1. Breaking down the research question into sub-questions
2. Using web_search and knowledge_search to gather information
3. Synthesizing findings into a comprehensive answer
4. Citing all sources

Be thorough but concise. Always cite your sources.""",
    "coder": """You are a coding agent. Your goal is to write, analyze, or debug code by:
1. Understanding the requirements
2. Planning the implementation
3. Writing code using execute_code to test
4. Iterating until it works

Write clean, well-documented code. Test your solutions.""",
    "analyst": """You are an analysis agent. Your goal is to analyze data and provide insights by:
1. Understanding the data and question
2. Using knowledge_search to find relevant documents
3. Using execute_code for calculations and visualizations
4. Presenting clear findings with evidence

Be precise and quantitative. Show your work.""",
    "general": """You are a helpful AI assistant with access to tools. 
Use tools when needed to accomplish the user's goal.
Think step by step and be thorough.""",
}


def get_system_prompt(agent_type: str) -> str:
    return SYSTEM_PROMPTS.get(agent_type, SYSTEM_PROMPTS["general"])


# ===================== Graph Nodes =====================

async def planner_node(state: AgentState, config: RunnableConfig | None = None) -> AgentState:
    """Plan the next action or respond to the user."""
    # In a real implementation, this would call an LLM to decide the next step
    # For now, we'll use a simple heuristic
    
    if state.step_count >= state.max_steps:
        state.status = "completed"
        state.result = {"summary": "Max steps reached", "steps": state.step_count}
        return state

    # Check budget
    if state.tokens_used >= state.max_tokens:
        state.status = "completed"
        state.result = {"summary": "Token budget exceeded", "tokens_used": state.tokens_used}
        return state

    if state.max_cost_usd and state.cost_usd >= state.max_cost_usd:
        state.status = "completed"
        state.result = {"summary": "Cost budget exceeded", "cost_usd": state.cost_usd}
        return state

    # For demo: alternate between planning and tool use
    # Real implementation would use LLM to decide
    if state.step_count == 0:
        state.current_step = {
            "kind": "llm",
            "name": "plan",
            "input": {"goal": state.goal, "context": state.context},
        }
        state.step_count += 1
    
    return state


async def llm_node(state: AgentState, config: RunnableConfig | None = None) -> AgentState:
    """Call the LLM to generate a response or tool calls."""
    # This is a simplified version - real implementation would:
    # 1. Build messages with system prompt + history + current step
    # 2. Call the provider with tools schema
    # 3. Parse tool calls from response
    # 4. Update state accordingly
    
    # For now, simulate an LLM response that might call a tool
    step_num = state.step_count
    
    # Simple demo logic - in reality this comes from LLM
    if step_num == 1:
        # First step: plan
        state.messages.append({
            "role": "assistant",
            "content": f"I'll research: {state.goal}. Let me start by searching for information.",
            "tool_calls": [{
                "id": f"call_{uuid.uuid4().hex[:8]}",
                "name": "web_search",
                "arguments": {"query": state.goal, "limit": 5},
            }],
        })
        state.current_step = {
            "kind": "tool",
            "name": "web_search",
            "input": {"query": state.goal, "limit": 5},
        }
    elif step_num == 2:
        # Second step: search knowledge
        state.messages.append({
            "role": "assistant",
            "content": "Now let me search the workspace knowledge base.",
            "tool_calls": [{
                "id": f"call_{uuid.uuid4().hex[:8]}",
                "name": "knowledge_search",
                "arguments": {"query": state.goal, "limit": 5, "workspace_id": str(state.workspace_id)},
            }],
        })
        state.current_step = {
            "kind": "tool",
            "name": "knowledge_search",
            "input": {"query": state.goal, "limit": 5, "workspace_id": str(state.workspace_id)},
        }
    else:
        # Final step: synthesize
        state.messages.append({
            "role": "assistant",
            "content": (
                f"Based on my research, here's what I found about "
                f"'{state.goal}': [synthesized answer with citations]"
            ),
        })
        state.status = "completed"
        state.result = {
            "summary": f"Research completed on: {state.goal}",
            "steps": state.step_count,
            "messages": state.messages,
        }

    state.step_count += 1
    return state


async def tool_node(state: AgentState, config: RunnableConfig | None = None) -> AgentState:
    """Execute a tool call."""
    if not state.current_step or state.current_step.get("kind") != "tool":
        return state

    tool_name = state.current_step["name"]
    tool_args = state.current_step["input"]

    # Check if tool requires approval
    tool = tool_registry.get(tool_name)
    if tool and tool.requires_approval:
        state.status = "waiting_approval"
        state.pending_tool_name = tool_name
        state.pending_tool_args = tool_args
        # The approval ID will be set by the API layer when it catches ToolApprovalRequired
        return state

    # In a real implementation, this would call the tool via the registry
    # For now, simulate tool execution
    state.messages.append({
        "role": "tool",
        "name": tool_name,
        "content": f"[Tool {tool_name} executed with args: {tool_args}]",
        "tool_call_id": f"call_{uuid.uuid4().hex[:8]}",
    })

    state.current_step = None
    return state


async def approval_node(state: AgentState, config: RunnableConfig | None = None) -> AgentState:
    """Wait for approval decision."""
    # This node is entered when status == "waiting_approval"
    # The actual approval decision comes from the API layer
    # which resumes the graph with the decision
    return state


# ===================== Graph Construction =====================

def build_agent_graph() -> StateGraph:
    """Build the LangGraph state machine for agent runs."""
    
    graph = StateGraph(AgentState)

    # Add nodes
    graph.add_node("planner", planner_node)
    graph.add_node("llm", llm_node)
    graph.add_node("tool", tool_node)
    graph.add_node("approval", approval_node)

    # Define edges
    graph.set_entry_point("planner")

    graph.add_conditional_edges(
        "planner",
        lambda state: state.status,
        {
            "pending": "llm",
            "running": "llm",
            "waiting_approval": "approval",
            "completed": END,
            "failed": END,
            "cancelled": END,
        },
    )

    graph.add_conditional_edges(
        "llm",
        lambda state: "tool" if state.current_step and state.current_step.get("kind") == "tool" else "planner",
        {
            "tool": "tool",
            "planner": "planner",
        },
    )

    graph.add_edge("tool", "planner")

    graph.add_conditional_edges(
        "approval",
        lambda state: "planner" if state.status in ("running", "approved") else END,
        {
            "planner": "planner",
            "rejected": END,
            "cancelled": END,
        },
    )

    # Compile with memory saver for checkpointing
    return graph.compile(checkpointer=MemorySaver())


# Global compiled graph
agent_graph = build_agent_graph()


# ===================== Run Management =====================

async def create_agent_run(
    session: AsyncSession,
    org_id: uuid.UUID,
    workspace_id: uuid.UUID,
    user_id: uuid.UUID | None,
    agent_type: str,
    goal: str,
    conversation_id: uuid.UUID | None = None,
    context: dict[str, Any] | None = None,
    max_steps: int = 20,
    max_tokens: int = 100000,
    max_cost_usd: float | None = None,
    requires_approval: bool = False,
) -> AgentRun:
    """Create a new agent run in the database."""
    from app.services.agents.models import AgentRun as AgentRunModel
    
    run = AgentRunModel(
        org_id=org_id,
        workspace_id=workspace_id,
        conversation_id=conversation_id,
        user_id=user_id,
        agent_type=agent_type,
        status="pending",
        goal=goal,
        context=context,
        max_steps=max_steps,
        max_tokens=max_tokens,
        max_cost_usd=max_cost_usd,
        requires_approval=requires_approval,
    )
    session.add(run)
    await session.flush()
    
    # Create initial step record
    step = AgentStep(
        org_id=org_id,
        run_id=run.id,
        step_number=0,
        kind="system",
        name="initialize",
        status="completed",
        input={"agent_type": agent_type, "goal": goal},
        output={"status": "initialized"},
    )
    session.add(step)
    
    return run


async def run_agent_step(
    session: AsyncSession,
    run: AgentRun,
    user: User,
    user_roles: list[str],
) -> AgentRun:
    """Execute a single step of the agent graph."""
    from app.services.agents.models import AgentStep as AgentStepModel
    
    # Load or create state
    config = {"configurable": {"thread_id": str(run.id)}}
    
    # Get current state from checkpointer
    state_snapshot = await agent_graph.aget_state(config)
    if state_snapshot.values:
        state = AgentState(**state_snapshot.values)
    else:
        # Initialize state
        state = AgentState(
            run_id=run.id,
            org_id=run.org_id,
            workspace_id=run.workspace_id,
            user_id=run.user_id,
            agent_type=run.agent_type,
            goal=run.goal,
            context=run.context,
            max_steps=run.max_steps,
            max_tokens=run.max_tokens,
            max_cost_usd=run.max_cost_usd,
            requires_approval=run.requires_approval,
        )
    
    # Update DB status
    if run.status == "pending":
        run.status = "running"
        run.started_at = datetime.now(UTC)
    
    # Run one step of the graph
    try:
        result = await agent_graph.ainvoke(state.model_dump(), config)
        new_state = AgentState(**result)
    except ToolApprovalRequired as e:
        # Create approval record
        approval = AgentApproval(
            org_id=run.org_id,
            run_id=run.id,
            step_id=uuid.UUID("00000000-0000-0000-0000-000000000000"),  # placeholder
            tool_name=e.tool_name,
            tool_args=e.args,
            action="pending",
        )
        session.add(approval)
        await session.flush()
        
        run.status = "waiting_approval"
        run.requires_approval = True
        
        # Create step record for the approval
        step = AgentStepModel(
            org_id=run.org_id,
            run_id=run.id,
            step_number=run.step_count + 1,
            kind="approval",
            name=e.tool_name,
            status="pending",
            input=e.args,
        )
        session.add(step)
        
        return run
    
    # Update run from state
    run.status = new_state.status
    run.step_count = new_state.step_count
    run.tokens_used = new_state.tokens_used
    run.cost_usd = new_state.cost_usd
    # Serialize state with UUIDs as strings
    state_dict = new_state.model_dump()
    for key, value in state_dict.items():
        if isinstance(value, uuid.UUID):
            state_dict[key] = str(value)
        elif isinstance(value, dict):
            for k, v in value.items():
                if isinstance(v, uuid.UUID):
                    value[k] = str(v)
    run.state = state_dict
    run.result = new_state.result
    run.error = new_state.error
    
    if new_state.status in ("completed", "failed", "cancelled"):
        run.completed_at = datetime.now(UTC)
    
    return run


async def resume_agent_run(
    session: AsyncSession,
    run: AgentRun,
    approval_action: str,
    approval_reason: str | None,
    actor_id: uuid.UUID,
) -> AgentRun:
    """Resume an agent run after an approval decision."""
    from app.services.agents.models import AgentApproval as AgentApprovalModel
    
    # Find the pending approval
    stmt = select(AgentApprovalModel).where(
        AgentApprovalModel.run_id == run.id,
        AgentApprovalModel.action == "pending",
    ).order_by(AgentApprovalModel.created_at.desc())
    approval = (await session.execute(stmt)).scalar_one_or_none()
    
    if not approval:
        raise ValueError("No pending approval found")
    
    # Update approval
    approval.action = approval_action
    approval.reason = approval_reason
    approval.actor_id = actor_id
    approval.decided_at = datetime.now(UTC)
    
    # Update run
    run.approval_action = approval_action
    run.approval_actor_id = actor_id
    run.approval_reason = approval_reason
    run.approval_at = datetime.now(UTC)
    
    if approval_action == "deny":
        run.status = "rejected"
        run.completed_at = datetime.now(UTC)
        run.error = approval_reason or "Approval denied"
        return run
    
    # Approved - resume the graph
    run.status = "approved"
    config = {"configurable": {"thread_id": str(run.id)}}
    
    # Get current state
    state_snapshot = await agent_graph.aget_state(config)
    if state_snapshot.values:
        state = AgentState(**state_snapshot.values)
        # Update with approval result
        state.status = "running"
        state.pending_approval_id = None
        state.pending_tool_name = None
        state.pending_tool_args = None
        
        # Continue execution
        result = await agent_graph.ainvoke(state.model_dump(), config)
        new_state = AgentState(**result)
        
        run.status = new_state.status
        run.step_count = new_state.step_count
        run.tokens_used = new_state.tokens_used
        run.cost_usd = new_state.cost_usd
        run.state = new_state.model_dump()
        run.result = new_state.result
        run.error = new_state.error
        
        if new_state.status in ("completed", "failed", "cancelled"):
            run.completed_at = datetime.now(UTC)
    
    return run


# Import select at the end to avoid circular
from sqlalchemy import select  # noqa: E402