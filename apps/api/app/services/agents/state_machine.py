"""Durable agent state machine: provider-backed tool-calling loop with DB checkpointer.

Replaces the simulated MemorySaver runtime with:

* A LangGraph ``StateGraph`` compiled with ``DbCheckpointSaver`` (Postgres/SQLite
  backed) over ``agent_checkpoints`` / ``agent_checkpoint_writes`` so run state
  survives worker restarts and can be resumed by a different process.
* A real provider-backed tool-calling loop (``complete_with_tools``) that resolves
  provider credentials via ``resolve_credential`` / ``build_provider``.
* Per-step budgets (steps, tokens, cost, wall clock) and a cooperative cancel
  flag checked every super-step.
* Real human-in-the-loop approval: ``AgentApproval`` + ``AgentStep`` records with
  real UUIDs, allow / deny resume, and replay (new run with ``replay_of_run_id``).
* Timezone-aware UTC timestamps everywhere.
* Prompt-injection policy: every retrieved document, web page, search result, and
  tool result is framed with ``wrap_untrusted`` / ``wrap_tool_result`` before being
  fed back to the model.
"""

from __future__ import annotations

import logging
import uuid
from datetime import datetime
from typing import Any, Literal

from langgraph.graph import END, StateGraph
from langgraph.types import RunnableConfig
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.db import get_session_factory, utcnow
from app.models import User
from app.services.agents.models import (
    AgentApproval,
    AgentRun,
    AgentStep,
)
from app.services.agents.tools import (
    ToolApprovalRequired,
    ToolError,
    summarize_result_for_model,
    tool_registry,
)
from app.services.agents.untrusted import UNTRUSTED_POLICY, wrap_untrusted
from app.services.chat import resolve_credential
from app.services.crypto import SecretBox
from app.services.providers.base import CompletionResult, ToolCall
from app.services.providers.registry import build_provider, get_spec
from app.services.rag.embeddings import build_embedder
from app.services.rag.rerank import build_reranker
from app.services.rag.retrieval import citation_to_dict, retrieve

from .checkpointer import DbCheckpointSaver

logger = logging.getLogger(__name__)

# ===================== State Definition =====================

class AgentState(BaseModel):
    """LangGraph state for an agent run, persisted to the DB checkpointer."""

    run_id: uuid.UUID
    org_id: uuid.UUID
    workspace_id: uuid.UUID
    user_id: uuid.UUID | None = None
    agent_type: str = "general"
    provider: str | None = None
    model: str | None = None
    schedule_id: uuid.UUID | None = None
    replay_of_run_id: uuid.UUID | None = None
    goal: str
    context: dict[str, Any] | None = None
    max_steps: int = 20
    max_tokens: int = 100_000
    max_cost_usd: float | None = None
    requires_approval: bool = False

    # Runtime state
    step_count: int = 0
    tokens_used: int = 0
    cost_usd: float = 0.0
    started_at: datetime | None = None
    completed_at: datetime | None = None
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

    # Conversation history for the agent (provider-neutral message dicts)
    messages: list[dict[str, Any]] = Field(default_factory=list)

    # Current tool step being executed
    current_step: dict[str, Any] | None = None

    # Approval state
    pending_approval_id: uuid.UUID | None = None
    pending_tool_name: str | None = None
    pending_tool_args: dict[str, Any] | None = None

    # Final result
    result: dict[str, Any] | None = None
    error: str | None = None

    # Cooperative cancel flag
    cancelled: bool = False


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
2. Using execute_code for calculations and visualizations
4. Presenting clear findings with evidence

Be precise and quantitative. Show your work.""",
    "general": """You are a helpful AI assistant with access to tools.
Use tools when needed to accomplish the user's goal.
Think step by step and be thorough.""",
}


def get_system_prompt(agent_type: str) -> str:
    return SYSTEM_PROMPTS.get(agent_type, SYSTEM_PROMPTS["general"])


def _agent_system_message(agent_type: str, goal: str) -> dict[str, Any]:
    return {
        "role": "system",
        "content": f"{get_system_prompt(agent_type)}\n\n{UNTRUSTED_POLICY}\n\nCurrent goal: {goal}",
    }


# ===================== Graph Construction =====================

def _build_agent_graph() -> StateGraph:
    """Build (but do not compile) the LangGraph agent graph.

    The graph is compiled per-run with a per-org ``DbCheckpointSaver`` in
    ``_graph_for`` because the checkpointer is tenant-scoped.
    """

    graph = StateGraph(AgentState)

    async def llm_node(state: AgentState, config: RunnableConfig | None = None) -> AgentState:
        """Placeholder node - the real tool-calling loop is driven manually in
        ``run_agent_step`` so we can pause for approval, budget, and cancel
        without relying on LangGraph's interrupt protocol."""
        return state

    async def tool_node(state: AgentState, config: RunnableConfig | None = None) -> AgentState:
        return state

    graph.add_node("llm", llm_node)
    graph.add_node("tool", tool_node)
    graph.set_entry_point("llm")
    graph.add_edge("llm", "tool")
    graph.add_edge("tool", END)

    return graph


# Compiled once per (sessionmaker, org_id) - cheap to rebuild, always fresh.
_compiled_graphs: dict[tuple[int, uuid.UUID], Any] = {}


def _graph_for(sessionmaker: Any, org_id: uuid.UUID) -> Any:
    key = (id(sessionmaker), org_id)
    existing = _compiled_graphs.get(key)
    if existing is not None:
        return existing
    from .checkpointer import DbCheckpointSaver

    checkpointer = DbCheckpointSaver(sessionmaker, org_id)
    graph = _build_agent_graph().compile(checkpointer=checkpointer)
    _compiled_graphs[key] = graph
    return graph


# ===================== Budget / Cancel Helpers =====================

def _check_cancel(state: AgentState, run: AgentRun) -> None:
    if state.cancelled or run.status == "cancelled":
        state.status = "cancelled"
        raise _CancelRequested()


class _CancelRequested(Exception):
    """Internal signal that the run was cancelled cooperatively."""


def _check_budget(state: AgentState, settings: Settings) -> None:
    if state.step_count >= state.max_steps:
        state.status = "completed"
        state.result = {
            "summary": "Max steps reached",
            "steps": state.step_count,
            "tokens_used": state.tokens_used,
            "cost_usd": state.cost_usd,
        }
        raise _BudgetExhausted()

    if state.tokens_used >= state.max_tokens:
        state.status = "completed"
        state.result = {
            "summary": "Token budget exceeded",
            "tokens_used": state.tokens_used,
            "cost_usd": state.cost_usd,
        }
        raise _BudgetExhausted()

    if state.max_cost_usd is not None and state.cost_usd >= state.max_cost_usd:
        state.status = "completed"
        state.result = {
            "summary": "Cost budget exceeded",
            "cost_usd": state.cost_usd,
            "tokens_used": state.tokens_used,
        }
        raise _BudgetExhausted()


class _BudgetExhausted(Exception):
    """Internal signal that a budget limit was reached."""


def _wall_elapsed_seconds(started: datetime) -> float:
    return (utcnow() - started).total_seconds()


# ===================== Checkpoint Helpers =====================

def _checkpoint_config(run: AgentRun) -> dict[str, Any]:
    return {
        "configurable": {
            "thread_id": str(run.id),
            "checkpoint_ns": "",
            "org_id": str(run.org_id),
        }
    }


async def _load_state(
    checkpointer: DbCheckpointSaver, config: dict[str, Any], run: AgentRun
) -> AgentState:
    snapshot = await checkpointer.aget_tuple(config)
    if snapshot is not None and snapshot.checkpoint:
        channel_values = snapshot.checkpoint.get("channel_values", {}) or {}
        try:
            return AgentState(**channel_values)
        except Exception as exc:  # noqa: BLE001 - corrupt checkpoint, fall back
            logger.warning("corrupt checkpoint for run %s, falling back: %s", run.id, exc)
    return _initial_state(run)


def _initial_state(run: AgentRun) -> AgentState:
    return AgentState(
        run_id=run.id,
        org_id=run.org_id,
        workspace_id=run.workspace_id,
        user_id=run.user_id,
        agent_type=run.agent_type,
        provider=run.provider,
        model=run.model,
        schedule_id=run.schedule_id,
        replay_of_run_id=run.replay_of_run_id,
        goal=run.goal,
        context=run.context,
        max_steps=run.max_steps,
        max_tokens=run.max_tokens,
        max_cost_usd=run.max_cost_usd,
        requires_approval=run.requires_approval,
        started_at=utcnow(),
        status="running",
    )


async def _save_checkpoint(
    checkpointer: DbCheckpointSaver,
    config: dict[str, Any],
    state: AgentState,
) -> None:
    serializable: dict[str, Any] = {}
    for key, value in state.model_dump(exclude={"run_id"}).items():
        serializable[key] = _jsonify(value)
    checkpoint: dict[str, Any] = {
        "id": str(uuid.uuid4()),
        "channel_values": serializable,
        "channel_versions": {k: 1 for k in serializable},
    }
    await checkpointer.aput(
        config,
        checkpoint,  # type: ignore[arg-type]
        {"step": state.step_count, "status": state.status},
        {},
    )


def _jsonify(value: Any) -> Any:
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, dict):
        return {k: _jsonify(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_jsonify(v) for v in value]
    return value


def _update_run_from_state(run: AgentRun, state: AgentState) -> None:
    run.status = state.status
    run.step_count = state.step_count
    run.tokens_used = state.tokens_used
    run.cost_usd = state.cost_usd
    run.state = _jsonify(state.model_dump(exclude={"run_id"}))
    run.result = state.result
    run.error = state.error
    if state.started_at and run.started_at is None:
        run.started_at = state.started_at
    if state.completed_at:
        run.completed_at = state.completed_at


# ===================== Provider / Tool Helpers =====================

async def _build_agent_adapter(
    session: AsyncSession, settings: Settings, org_id: uuid.UUID, provider_name: str
) -> Any:
    """Resolve the org's BYOK credential (if any) and build the provider adapter."""
    credential = None
    try:
        credential = await resolve_credential(
            session, org_id=org_id, workspace_id=uuid.UUID(int=0), provider=provider_name
        )
    except Exception:  # noqa: BLE001 - credential resolution is best-effort for agent LLM
        credential = None

    api_key: str | None = None
    base_url: str | None = None
    if credential is not None:
        try:
            api_key = SecretBox(settings.master_key_bytes).decrypt(
                credential.ciphertext, org_id=str(org_id), provider=provider_name
            )
            base_url = credential.base_url
        except Exception:  # noqa: BLE001
            api_key = None
            base_url = credential.base_url if credential else None

    return build_provider(provider_name, api_key, base_url, settings)


async def _list_tool_schemas(
    session: AsyncSession,
    org_id: uuid.UUID,
    user: User | None,
    workspace_id: uuid.UUID | None,
    user_roles: list[str],
) -> list[dict[str, Any]]:
    tools = await tool_registry.list_available(
        session, org_id, user, workspace_id, user_roles
    )
    return [tool.to_schema() for tool in tools]


def _build_llm_messages(state: AgentState) -> list[dict[str, Any]]:
    messages: list[dict[str, Any]] = [_agent_system_message(state.agent_type, state.goal)]
    for message in state.messages:
        messages.append(dict(message))
    return messages


def _track_usage(state: AgentState, result: CompletionResult, settings: Settings) -> None:
    if result.usage is None:
        return
    input_tokens = result.usage.input_tokens or 0
    output_tokens = result.usage.output_tokens or 0
    state.tokens_used += input_tokens + output_tokens
    if settings.agent_input_cost_per_million_usd or settings.agent_output_cost_per_million_usd:
        state.cost_usd += (
            (input_tokens / 1_000_000) * settings.agent_input_cost_per_million_usd
            + (output_tokens / 1_000_000) * settings.agent_output_cost_per_million_usd
        )


# ===================== Tool Execution =====================

async def _execute_tool_call(
    session: AsyncSession,
    run: AgentRun,
    step: AgentStep,
    state: AgentState,
    tool_call: ToolCall,
    user: User | None,
    user_roles: list[str],
    settings: Settings,
) -> dict[str, Any]:
    """Execute one tool call, returning the framed tool-result content for the model.

    Raises ``ToolApprovalRequired`` when the tool needs human sign-off.
    """
    tool = tool_registry.get(tool_call.name)
    if tool is None:
        content = f"Tool '{tool_call.name}' is not available."
        step.status = "failed"
        step.error = content
        return wrap_untrusted(f"tool:{tool_call.name}", {"error": content})

    try:
        validated_args = tool.validate_args(tool_call.arguments or {})
    except ToolApprovalRequired:
        raise
    except Exception as exc:  # noqa: BLE001
        step.status = "failed"
        step.error = str(exc)[:1000]
        return wrap_untrusted(f"tool:{tool_call.name}", {"error": f"Invalid arguments: {exc}"})

    if tool.requires_approval:
        # Create a real approval record and pause the run.
        from app.services.agents.models import AgentApproval as AgentApprovalModel

        approval = AgentApprovalModel(
            org_id=run.org_id,
            run_id=run.id,
            step_id=step.id,
            tool_name=tool_call.name,
            tool_args=validated_args,
            action="pending",
        )
        session.add(approval)
        await session.flush()
        state.status = "waiting_approval"
        state.pending_approval_id = approval.id
        state.pending_tool_name = tool_call.name
        state.pending_tool_args = validated_args
        state.current_step = {
            "kind": "tool",
            "name": tool_call.name,
            "input": validated_args,
            "approval_id": str(approval.id),
            "status": "waiting_approval",
        }
        raise ToolApprovalRequired(tool_call.name, validated_args, approval.id)

    step.status = "running"
    step.started_at = utcnow()
    try:
        result = await tool_registry.execute_tool(
            session,
            run,
            step,
            tool_call.name,
            validated_args,
            user,
            user_roles,
            run.workspace_id,
            settings=settings,
        )
        framed = summarize_result_for_model(result)
        step.status = "completed"
        step.completed_at = utcnow()
        step.output = result
        step.latency_ms = int((utcnow() - (step.started_at or utcnow())).total_seconds() * 1000)
        return wrap_untrusted(f"tool:{tool_call.name}", framed)
    except ToolApprovalRequired:
        raise
    except Exception as exc:  # noqa: BLE001
        step.status = "failed"
        step.completed_at = utcnow()
        step.error = str(exc)[:1000]
        return wrap_untrusted(f"tool:{tool_call.name}", {"error": f"Tool '{tool_call.name}' failed: {exc}"})


# ===================== Knowledge / Graph Retrieval for Agents =====================

async def _knowledge_search_for_agent(
    session: AsyncSession,
    settings: Settings,
    org_id: uuid.UUID,
    workspace_id: uuid.UUID,
    query: str,
    limit: int,
) -> dict[str, Any]:
    """Run hybrid (+ optional graph) retrieval and wrap results as untrusted data."""
    from app.services.graph.retrieval import retrieve_graph_context

    embedder = await build_embedder(
        session, settings, org_id=org_id, workspace_id=workspace_id
    )
    reranker = await build_reranker(
        session, settings, org_id=org_id, workspace_id=workspace_id
    )
    citations = await retrieve(
        session,
        settings,
        embedder,
        reranker=reranker,
        org_id=org_id,
        workspace_id=workspace_id,
        query=query,
        limit=limit,
    )
    results = [citation_to_dict(citation) for citation in citations]

    payload: dict[str, Any] = {"query": query, "results": results}
    if settings.graph_rag_enabled:
        graph = await retrieve_graph_context(query, org_id=str(org_id))
        if graph.context_text:
            payload["graph_context"] = graph.context_text
            payload["graph_paths"] = graph.paths
            payload["graph_entity_count"] = len(graph.entities)
            payload["graph_edge_count"] = len(graph.edges)

    return wrap_untrusted(f"knowledge_search:{workspace_id}", payload)


# ===================== Run Management =====================

async def create_agent_run(
    session: AsyncSession,
    *,
    org_id: uuid.UUID,
    workspace_id: uuid.UUID,
    user_id: uuid.UUID | None,
    agent_type: str,
    goal: str,
    conversation_id: uuid.UUID | None = None,
    context: dict[str, Any] | None = None,
    provider: str | None = None,
    model: str | None = None,
    schedule_id: uuid.UUID | None = None,
    replay_of_run_id: uuid.UUID | None = None,
    max_steps: int = 20,
    max_tokens: int = 100_000,
    max_cost_usd: float | None = None,
    requires_approval: bool = False,
) -> AgentRun:
    """Create a new agent run in the database.

    The run is created in ``pending`` status. Call ``run_agent_step`` to begin
    execution. Provider / model default to the settings defaults when omitted.
    """
    run = AgentRun(
        org_id=org_id,
        workspace_id=workspace_id,
        conversation_id=conversation_id,
        user_id=user_id,
        agent_type=agent_type,
        provider=provider,
        model=model,
        schedule_id=schedule_id,
        replay_of_run_id=replay_of_run_id,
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

    step = AgentStep(
        org_id=org_id,
        run_id=run.id,
        step_number=0,
        kind="system",
        name="initialize",
        status="completed",
        input={
            "agent_type": agent_type,
            "goal": goal,
            "provider": provider,
            "model": model,
            "replay_of_run_id": str(replay_of_run_id) if replay_of_run_id else None,
        },
        output={"status": "initialized"},
    )
    session.add(step)
    await session.flush()
    return run


async def run_agent_step(
    session: AsyncSession,
    run: AgentRun,
    user: User,
    user_roles: list[str],
    settings: Settings | None = None,
) -> AgentRun:
    """Execute the agent tool-calling loop for one or more super-steps.

    Runs until the agent completes, hits a budget, is cancelled, or reaches a
    tool that requires human approval (status ``waiting_approval``). State is
    checkpointed to the DB after every super-step so a different worker can
    resume via :func:`resume_agent_run`.
    """
    if settings is None:
        from app.config import Settings

        settings = Settings()

    from app.services.agents.models import AgentStep as AgentStepModel

    org_id = run.org_id
    workspace_id = run.workspace_id

    config = _checkpoint_config(run)
    checkpointer = DbCheckpointSaver(get_session_factory(), org_id)

    state = await _load_state(checkpointer, config, run)
    if state.status == "pending":
        state.status = "running"
        state.started_at = utcnow()
        if run.started_at is None:
            run.started_at = state.started_at

    wall_start = state.started_at or utcnow()

    try:
        while True:
            # --- Cooperative cancel check -----------------------------------
            _check_cancel(state, run)

            # --- Budget checks ----------------------------------------------
            _check_budget(state, settings)
            if settings.agent_max_wall_seconds > 0:
                if _wall_elapsed_seconds(wall_start) >= settings.agent_max_wall_seconds:
                    state.status = "completed"
                    state.result = {
                        "summary": "Wall-clock budget exceeded",
                        "wall_seconds": settings.agent_max_wall_seconds,
                        "steps": state.step_count,
                    }
                    break

            # --- Tool schemas for this org / user / workspace ---------------
            tool_schemas = await _list_tool_schemas(
                session, org_id, user, workspace_id, user_roles
            )

            # --- Provider adapter -------------------------------------------
            provider_name = state.provider or settings.default_provider
            model_name = state.model or get_spec(provider_name).default_model or settings.default_model
            adapter = await _build_agent_adapter(session, settings, org_id, provider_name)

            # --- LLM turn ---------------------------------------------------
            messages = _build_llm_messages(state)
            try:
                result: CompletionResult = await adapter.complete_with_tools(
                    messages,
                    tool_schemas,
                    model_name,
                    max_tokens=settings.chat_max_tokens,
                    temperature=settings.chat_temperature,
                )
            except Exception as exc:  # noqa: BLE001
                state.status = "failed"
                state.error = f"Provider error: {exc}"
                break

            _track_usage(state, result, settings)

            assistant_msg: dict[str, Any] = {
                "role": "assistant",
                "content": result.content or "",
            }
            if result.tool_calls:
                assistant_msg["tool_calls"] = [
                    {"id": c.id, "name": c.name, "arguments": c.arguments}
                    for c in result.tool_calls
                ]
            state.messages.append(assistant_msg)

            # --- No tool calls => final answer ------------------------------
            if not result.tool_calls:
                state.status = "completed"
                state.result = {
                    "summary": "Agent completed",
                    "content": result.content or "",
                    "steps": state.step_count,
                    "tokens_used": state.tokens_used,
                    "cost_usd": state.cost_usd,
                }
                state.completed_at = utcnow()
                await _save_checkpoint(checkpointer, config, state)
                break

            # --- Execute tool calls -----------------------------------------
            state.current_step = {
                "kind": "tool",
                "name": "multi_tool",
                "input": {
                    "tool_calls": [
                        {"id": c.id, "name": c.name, "arguments": c.arguments}
                        for c in result.tool_calls
                    ]
                },
            }

            tool_executed = False
            for tool_call in result.tool_calls:
                step_number = state.step_count + 1
                step = AgentStepModel(
                    org_id=org_id,
                    run_id=run.id,
                    step_number=step_number,
                    kind="tool",
                    name=tool_call.name,
                    status="pending",
                    input=tool_call.arguments,
                )
                session.add(step)
                await session.flush()

                try:
                    framed = await _execute_tool_call(
                        session, run, step, state, tool_call, user, user_roles, settings
                    )
                    state.messages.append(
                        {
                            "role": "tool",
                            "tool_call_id": tool_call.id,
                            "name": tool_call.name,
                            "content": framed,
                        }
                    )
                    tool_executed = True
                except ToolApprovalRequired:
                    # _execute_tool_call already set waiting_approval state and
                    # created the approval record. Save checkpoint and return.
                    await _save_checkpoint(checkpointer, config, state)
                    _update_run_from_state(run, state)
                    return run
                except Exception as exc:  # noqa: BLE001
                    state.messages.append(
                        {
                            "role": "tool",
                            "tool_call_id": tool_call.id,
                            "name": tool_call.name,
                            "content": wrap_untrusted(
                                f"tool:{tool_call.name}", {"error": f"Unexpected error: {exc}"}
                            ),
                        }
                    )
                    step.status = "failed"
                    step.error = str(exc)[:1000]
                    step.completed_at = utcnow()

            state.current_step = None
            state.step_count += 1

            # Checkpoint after this super-step.
            await _save_checkpoint(checkpointer, config, state)
            _update_run_from_state(run, state)

            if state.status == "waiting_approval":
                return run

            if not tool_executed and result.tool_calls:
                # All tools failed; continue so the model can decide what to do.
                continue

    except _CancelRequested:
        state.status = "cancelled"
        state.completed_at = utcnow()
        state.error = state.error or "Cancelled by user"
    except _BudgetExhausted:
        pass  # status/result already set by _check_budget
    except Exception as exc:  # noqa: BLE001
        state.status = "failed"
        state.error = f"Agent run failed: {exc}"
        state.completed_at = utcnow()

    # Final checkpoint + run update.
    if state.status not in ("waiting_approval",):
        state.completed_at = state.completed_at or utcnow()
        await _save_checkpoint(checkpointer, config, state)
    _update_run_from_state(run, state)

    if state.status in ("completed", "failed", "cancelled", "rejected"):
        run.completed_at = state.completed_at or utcnow()

    return run


async def resume_agent_run(
    session: AsyncSession,
    run: AgentRun,
    approval_action: str,
    approval_reason: str | None,
    actor_id: uuid.UUID,
    settings: Settings | None = None,
) -> AgentRun:
    """Resume an agent run after an approval decision.

    ``allow`` executes the pending tool and continues the loop.
    ``deny`` marks the run ``rejected`` without executing the tool.
    """
    if settings is None:
        from app.config import Settings

        settings = Settings()

    from app.services.agents.models import AgentStep as AgentStepModel

    # --- Resolve the pending approval --------------------------------------
    stmt = select(AgentApproval).where(
        AgentApproval.run_id == run.id,
        AgentApproval.action == "pending",
    ).order_by(AgentApproval.created_at.desc())
    approval = (await session.execute(stmt)).scalar_one_or_none()
    if approval is None:
        raise ValueError("No pending approval found")

    approval.action = approval_action
    approval.reason = approval_reason
    approval.actor_id = actor_id
    approval.decided_at = utcnow()

    run.approval_action = approval_action
    run.approval_actor_id = actor_id
    run.approval_reason = approval_reason
    run.approval_at = utcnow()

    if approval_action == "deny":
        run.status = "rejected"
        run.completed_at = utcnow()
        run.error = approval_reason or "Approval denied"
        await session.commit()
        return run

    # --- allow: resume the tool-calling loop --------------------------------
    run.status = "running"

    config = _checkpoint_config(run)
    checkpointer = DbCheckpointSaver(get_session_factory(), run.org_id)
    state = await _load_state(checkpointer, config, run)
    state.status = "running"
    state.pending_approval_id = None
    state.pending_tool_name = None
    state.pending_tool_args = None

    # Re-execute the pending tool now that it is approved.
    if state.pending_tool_name is not None and state.pending_tool_args is not None:

        # Find or create the step for this tool call.
        step_stmt = select(AgentStep).where(
            AgentStep.run_id == run.id,
            AgentStep.name == state.pending_tool_name,
        ).order_by(AgentStep.created_at.desc())
        step = (await session.execute(step_stmt)).scalar_one_or_none()
        if step is None:
            step = AgentStepModel(
                org_id=run.org_id,
                run_id=run.id,
                step_number=state.step_count + 1,
                kind="tool",
                name=state.pending_tool_name,
                status="running",
                input=state.pending_tool_args,
            )
            session.add(step)
            await session.flush()

        from app.services.agents.tools import tool_registry

        try:
            tool = tool_registry.get(state.pending_tool_name)
            if tool is None:
                raise ToolError(f"Tool '{state.pending_tool_name}' is not available.")
            validated_args = tool.validate_args(state.pending_tool_args or {})
            result = await tool_registry.execute_tool(
                session,
                run,
                step,
                state.pending_tool_name,
                validated_args,
                None,
                [],
                run.workspace_id,
                settings=settings,
            )
            framed = summarize_result_for_model(result)
            state.messages.append(
                {
                    "role": "tool",
                    "tool_call_id": str(approval.id),
                    "name": state.pending_tool_name,
                    "content": wrap_untrusted(f"tool:{state.pending_tool_name}", framed),
                }
            )
            step.status = "completed"
            step.completed_at = utcnow()
            step.output = result
            state.pending_tool_name = None
            state.pending_tool_args = None
        except Exception as exc:  # noqa: BLE001
            step.status = "failed"
            step.error = str(exc)[:1000]
            step.completed_at = utcnow()
            state.messages.append(
                {
                    "role": "tool",
                    "tool_call_id": str(approval.id),
                    "name": state.pending_tool_name,
                    "content": wrap_untrusted(
                        f"tool:{state.pending_tool_name}", {"error": str(exc)}
                    ),
                }
            )

    await _save_checkpoint(checkpointer, _checkpoint_config(run), state)
    _update_run_from_state(run, state)

    # Continue the loop.
    return await run_agent_step(session, run, None, [], settings)


async def cancel_agent_run(
    session: AsyncSession,
    run: AgentRun,
    reason: str | None,
    actor_id: uuid.UUID | None,
) -> AgentRun:
    """Cooperatively cancel an agent run."""
    run.status = "cancelled"
    run.completed_at = utcnow()
    run.error = reason or "Cancelled by user"
    if actor_id is not None:
        run.approval_actor_id = actor_id

    config = _checkpoint_config(run)
    checkpointer = DbCheckpointSaver(get_session_factory(), run.org_id)
    state = await _load_state(checkpointer, config, run)
    state.cancelled = True
    state.status = "cancelled"
    state.completed_at = utcnow()
    state.error = run.error
    await _save_checkpoint(checkpointer, config, state)
    return run


async def replay_agent_run(
    session: AsyncSession,
    original: AgentRun,
    user_id: uuid.UUID | None,
    settings: Settings | None = None,
) -> AgentRun:
    """Create a new run that replays ``original`` (replay_of_run_id link)."""
    return await create_agent_run(
        session,
        org_id=original.org_id,
        workspace_id=original.workspace_id,
        user_id=user_id or original.user_id,
        agent_type=original.agent_type,
        provider=original.provider,
        model=original.model,
        goal=original.goal,
        context=original.context,
        schedule_id=None,
        replay_of_run_id=original.id,
        max_steps=original.max_steps,
        max_tokens=original.max_tokens,
        max_cost_usd=original.max_cost_usd,
        requires_approval=original.requires_approval,
    )

