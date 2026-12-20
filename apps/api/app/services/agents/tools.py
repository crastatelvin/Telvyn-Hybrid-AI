"""Agent tool registry and built-in tools.

Provides a permissioned tool registry and real executable tools:
- ``knowledge_search``: workspace hybrid (and optional graph) retrieval
- ``graph_query``: read-only knowledge-graph search/entity/neighborhood/path
- ``web_search``: SearXNG JSON API
- ``web_fetch``: SSRF-protected page fetch and parse
- ``http_request``: allowlisted HTTP(S) API calls (writes need approval)
- ``document_read``: read an indexed workspace document
- ``execute_code``: sandboxed Python execution (approval required)
- ``file_read`` / ``file_write``: tenant/workspace-scoped object storage
- ``file_list`` / ``file_search`` / ``file_delete``: agent file lifecycle
- ``schedule_task``: create a one-shot or recurring background run (approval required)
- ``delegate_task``: run a read-only specialist sub-agent and return its answer
- ``notify``: send a short message to the operator-configured webhook
"""

from __future__ import annotations

import asyncio
import ipaddress
import json
import logging
import re
import uuid
from abc import ABC, abstractmethod
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import quote, urlencode, urljoin, urlsplit

from opentelemetry import trace
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings, get_settings
from app.db import utcnow
from app.errors import AppError, NotFoundError
from app.models import Document, DocumentVersion, User
from app.services.agents.limits import enforce_tool_rate_limit
from app.services.agents.memory import (
    MEMORY_KINDS,
    graph_entity_exists,
    recall_memories,
    save_memory,
    serialize_memory,
)
from app.services.agents.metrics import record_tool_call
from app.services.agents.models import (
    AgentApproval,
    AgentMemory,
    AgentRun,
    AgentSchedule,
    AgentStep,
    AgentTool,
    AgentToolInvocation,
)
from app.services.agents.sandbox import run_python_code
from app.services.agents.untrusted import wrap_tool_result
from app.services.audit import record_audit

MAX_SOURCE_CHARS = 200_000
MAX_TOOL_RESULT_CHARS = 200_000

logger = logging.getLogger(__name__)


class ToolError(Exception):
    """Raised when a tool execution fails."""

    def __init__(self, message: str, code: str = "TOOL_ERROR"):
        super().__init__(message)
        self.message = message
        self.code = code


class ToolApprovalRequired(Exception):
    """Raised when a tool requires approval before execution."""

    def __init__(self, tool_name: str, args: dict[str, Any], approval_id: uuid.UUID):
        super().__init__(f"Tool '{tool_name}' requires approval")
        self.tool_name = tool_name
        self.args = args
        self.approval_id = approval_id


class BaseTool(ABC):
    """Abstract base class for all agent tools."""

    name: str
    description: str
    risk: str = "low"  # low | medium | high | critical
    requires_approval: bool = False
    config_schema: dict[str, Any] | None = None
    allowed_roles: set[str] | None = None
    allowed_workspaces: list[uuid.UUID] | None = None
    # Wall-clock limit for one execution; None uses
    # TELVYN_AGENT_TOOL_TIMEOUT_SECONDS. Tools that manage their own longer
    # timeout (the code sandbox) set this explicitly.
    timeout_seconds: float | None = None
    # When True, the runtime folds the tool result's ``usage`` (tokens/cost)
    # into the parent run's budget counters (used by delegated sub-agents).
    propagates_usage: bool = False

    @abstractmethod
    async def execute(
        self,
        session: AsyncSession,
        run: AgentRun,
        step: AgentStep,
        args: dict[str, Any],
        user: User | None,
        settings: Settings | None = None,
    ) -> dict[str, Any]:
        """Execute the tool and return its result."""

    def validate_args(self, args: dict[str, Any]) -> dict[str, Any]:
        """Validate and normalize arguments. Override for custom validation."""
        if not isinstance(args, dict):
            raise ToolError("Tool arguments must be a JSON object", "INVALID_ARGS")
        return args

    def approval_required(self, args: dict[str, Any]) -> bool:
        """Whether this call needs human approval (static by default).

        Tools whose risk depends on the arguments (for example a generic HTTP
        tool where reads are safe and writes are not) override this.
        """
        del args
        return self.requires_approval

    def to_schema(self) -> dict[str, Any]:
        """Return the provider-neutral OpenAI function schema for this tool."""
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.config_schema
                or {"type": "object", "properties": {}, "additionalProperties": True},
            },
        }


class ToolRegistry:
    """Registry of executable tools with permission checking."""

    def __init__(self) -> None:
        self._tools: dict[str, BaseTool] = {}

    def register(self, tool: BaseTool) -> None:
        self._tools[tool.name] = tool

    def get(self, name: str) -> BaseTool | None:
        return self._tools.get(name)

    async def list_available(
        self,
        session: AsyncSession,
        org_id: uuid.UUID,
        user: User | None,
        workspace_id: uuid.UUID | None = None,
        user_roles: list[str] | None = None,
    ) -> list[BaseTool]:
        """List executable tools available to the acting user/workspace.

        Built-ins come from this process's registry. Admin-registered custom
        tools (``agent_tools`` rows with ``kind="custom"`` and a configured
        HTTP executor) are wrapped and included when enabled, permitted for the
        user's roles, and scoped to the workspace. MCP rows remain unadvertised
        until an MCP executor exists.
        """
        del user
        available: list[BaseTool] = [
            tool
            for tool in self._tools.values()
            if self._check_permissions(tool, user_roles, workspace_id, None)
        ]
        rows = list(
            (
                await session.execute(
                    select(AgentTool).where(
                        AgentTool.org_id == org_id,
                        AgentTool.enabled.is_(True),
                        AgentTool.kind == "custom",
                    )
                )
            )
            .scalars()
            .all()
        )
        for row in rows:
            wrapped = DatabaseHttpTool(row)
            if self._check_permissions(
                wrapped, user_roles, workspace_id, wrapped.allowed_workspaces
            ):
                available.append(wrapped)

        mcp_rows = list(
            (
                await session.execute(
                    select(AgentTool).where(
                        AgentTool.org_id == org_id,
                        AgentTool.enabled.is_(True),
                        AgentTool.kind == "mcp",
                    )
                )
            )
            .scalars()
            .all()
        )
        if mcp_rows:
            from app.services.agents.mcp import (
                McpError,
                McpToolAdapter,
                list_mcp_tools,
            )

            mcp_settings = get_settings()
            for row in mcp_rows:
                try:
                    server_tools = await list_mcp_tools(row, mcp_settings)
                except (McpError, ToolError, OSError) as exc:
                    logger.warning("MCP server %s unavailable: %s", row.name, exc)
                    continue
                for server_tool in server_tools:
                    wrapped_mcp = McpToolAdapter(row, server_tool)
                    if self._check_permissions(
                        wrapped_mcp,
                        user_roles,
                        workspace_id,
                        wrapped_mcp.allowed_workspaces,
                    ):
                        available.append(wrapped_mcp)
        return available

    async def resolve(
        self,
        session: AsyncSession,
        org_id: uuid.UUID,
        name: str,
    ) -> BaseTool | None:
        """Resolve a built-in tool, a custom HTTP row, or an MCP server tool."""
        tool = self._tools.get(name)
        if tool is not None:
            return tool
        row = (
            await session.execute(
                select(AgentTool).where(
                    AgentTool.org_id == org_id,
                    AgentTool.name == name,
                    AgentTool.enabled.is_(True),
                )
            )
        ).scalar_one_or_none()
        if row is not None and row.kind == "custom":
            return DatabaseHttpTool(row)
        if not name.startswith("mcp__"):
            return None

        from app.services.agents.mcp import (
            McpError,
            McpToolAdapter,
            list_mcp_tools,
            parse_server_name,
        )

        server_name = parse_server_name(name)
        if not server_name:
            return None
        server = (
            await session.execute(
                select(AgentTool).where(
                    AgentTool.org_id == org_id,
                    AgentTool.name == server_name,
                    AgentTool.enabled.is_(True),
                    AgentTool.kind == "mcp",
                )
            )
        ).scalar_one_or_none()
        if server is None:
            return None
        try:
            server_tools = await list_mcp_tools(server, get_settings())
        except (McpError, ToolError, OSError) as exc:
            logger.warning("MCP server %s unavailable: %s", server.name, exc)
            return None
        for server_tool in server_tools:
            adapter = McpToolAdapter(server, server_tool)
            if adapter.name == name:
                return adapter
        return None

    @staticmethod
    def _check_permissions(
        tool: BaseTool,
        user_roles: list[str] | None,
        workspace_id: uuid.UUID | None,
        allowed_workspaces: list[uuid.UUID] | None,
    ) -> bool:
        if allowed_workspaces and workspace_id and workspace_id not in allowed_workspaces:
            return False
        allowed_roles = getattr(tool, "allowed_roles", None)
        if allowed_roles:
            if not user_roles or not any(role in allowed_roles for role in user_roles):
                return False
        return True

    async def execute_tool(
        self,
        session: AsyncSession,
        run: AgentRun,
        step: AgentStep,
        tool_name: str,
        args: dict[str, Any],
        user: User | None,
        user_roles: list[str],
        workspace_id: uuid.UUID | None,
        *,
        settings: Settings | None = None,
        approved_approval_id: uuid.UUID | None = None,
    ) -> dict[str, Any]:
        """Execute a tool with permission checks, approval gating, and audit logging."""
        tool = await self.resolve(session, run.org_id, tool_name)
        if tool is None:
            raise ToolError(f"Tool '{tool_name}' is not available.", "TOOL_NOT_FOUND")
        if not self._check_permissions(
            tool,
            user_roles,
            workspace_id,
            getattr(tool, "allowed_workspaces", None),
        ):
            raise ToolError(
                f"You do not have permission to use tool '{tool_name}' here.",
                "TOOL_FORBIDDEN",
            )

        try:
            validated_args = tool.validate_args(args or {})
        except ToolError:
            raise
        except Exception as exc:
            raise ToolError(f"Invalid arguments: {exc}", "INVALID_ARGS") from exc

        resolved_settings = settings or get_settings()
        await enforce_tool_rate_limit(resolved_settings, run.org_id, tool_name)
        if tool.approval_required(validated_args) and approved_approval_id is None:
            approval = AgentApproval(
                org_id=run.org_id,
                run_id=run.id,
                step_id=step.id,
                tool_name=tool_name,
                tool_args=validated_args,
                action="pending",
                expires_at=utcnow()
                + timedelta(minutes=resolved_settings.agent_approval_ttl_minutes),
            )
            session.add(approval)
            await session.flush()
            raise ToolApprovalRequired(tool_name, validated_args, approval.id)

        started = utcnow()
        tool_timeout = (
            getattr(tool, "timeout_seconds", None)
            or resolved_settings.agent_tool_timeout_seconds
        )
        tracer = trace.get_tracer("telvyn.agents")
        status_label = "ok"
        try:
            try:
                with tracer.start_as_current_span("agent.tool") as span:
                    span.set_attribute("agent.tool.name", tool_name)
                    span.set_attribute("agent.run_id", str(run.id))
                    span.set_attribute("agent.org_id", str(run.org_id))
                    span.set_attribute("agent.tool.timeout_seconds", tool_timeout)
                    result = await asyncio.wait_for(
                        tool.execute(
                            session, run, step, validated_args, user, resolved_settings
                        ),
                        timeout=tool_timeout,
                    )
                    span.set_attribute("agent.tool.status", "ok")
            except TimeoutError as exc:
                raise ToolError(
                    f"Tool '{tool_name}' timed out after {tool_timeout:.0f}s",
                    "TOOL_TIMEOUT",
                ) from exc
            if not isinstance(result, dict):
                result = {"result": result}
            latency_ms = int((utcnow() - started).total_seconds() * 1000)
            invocation = AgentToolInvocation(
                org_id=run.org_id,
                run_id=run.id,
                step_id=step.id,
                tool_name=tool_name,
                tool_args=validated_args,
                tool_result=result,
                approved=True,
                approval_id=approved_approval_id,
                actor_id=user.id if user is not None else run.user_id,
                latency_ms=latency_ms,
            )
            session.add(invocation)
            return result
        except ToolError as exc:
            status_label = "error"
            latency_ms = int((utcnow() - started).total_seconds() * 1000)
            session.add(
                AgentToolInvocation(
                    org_id=run.org_id,
                    run_id=run.id,
                    step_id=step.id,
                    tool_name=tool_name,
                    tool_args=validated_args,
                    tool_result=None,
                    approved=True,
                    approval_id=approved_approval_id,
                    actor_id=user.id if user is not None else run.user_id,
                    latency_ms=latency_ms,
                    error=exc.message,
                )
            )
            raise
        except Exception as exc:  # noqa: BLE001 - record failure for audit, surface typed tool error
            status_label = "error"
            latency_ms = int((utcnow() - started).total_seconds() * 1000)
            session.add(
                AgentToolInvocation(
                    org_id=run.org_id,
                    run_id=run.id,
                    step_id=step.id,
                    tool_name=tool_name,
                    tool_args=validated_args,
                    tool_result=None,
                    approved=True,
                    approval_id=approved_approval_id,
                    actor_id=user.id if user is not None else run.user_id,
                    latency_ms=latency_ms,
                    error=str(exc)[:1000],
                )
            )
            raise ToolError(
                f"Tool '{tool_name}' failed unexpectedly.", "TOOL_EXECUTION_FAILED"
            ) from exc
        finally:
            record_tool_call(
                tool_name,
                status_label,
                int((utcnow() - started).total_seconds() * 1000),
            )


# ===================== Built-in Tools =====================


class WebSearchTool(BaseTool):
    """Search the web via SearXNG."""

    name = "web_search"
    description = "Search the web for current information. Returns top results with snippets and URLs."
    risk = "low"
    requires_approval = False
    config_schema = {
        "type": "object",
        "properties": {
            "query": {"type": "string", "description": "Search query"},
            "limit": {"type": "integer", "minimum": 1, "maximum": 20, "default": 10},
        },
        "required": ["query"],
    }

    def validate_args(self, args: dict[str, Any]) -> dict[str, Any]:
        query = str(args.get("query", "")).strip()
        if not query:
            raise ToolError("Query cannot be empty", "EMPTY_QUERY")
        limit = args.get("limit", 10)
        if not isinstance(limit, int) or isinstance(limit, bool) or limit < 1 or limit > 20:
            limit = 10
        return {"query": query, "limit": limit}

    async def execute(
        self,
        session: AsyncSession,
        run: AgentRun,
        step: AgentStep,
        args: dict[str, Any],
        user: User | None,
        settings: Settings | None = None,
    ) -> dict[str, Any]:
        del session, run, step, user
        import httpx

        settings = settings or get_settings()
        base_url = (settings.searxng_url or "").strip().rstrip("/")
        if not base_url:
            raise ToolError(
                "Web search is not configured. Set SEARXNG_URL to enable it.",
                "TOOL_NOT_CONFIGURED",
            )
        try:
            async with httpx.AsyncClient(timeout=settings.agent_tool_timeout_seconds) as client:
                response = await client.get(
                    f"{base_url}/search",
                    params={
                        "q": args["query"],
                        "format": "json",
                        "categories": "general",
                        "safesearch": "1",
                    },
                )
                response.raise_for_status()
                data = response.json()
        except httpx.HTTPError as exc:
            raise ToolError(
                "Web search request failed. Check SEARXNG_URL and try again.",
                "WEB_SEARCH_FAILED",
            ) from exc
        except ValueError as exc:
            raise ToolError(
                "Web search returned an invalid response.", "WEB_SEARCH_FAILED"
            ) from exc

        results = data.get("results", [])[: args["limit"]]
        return {
            "query": args["query"],
            "results": [
                {
                    "title": r.get("title"),
                    "url": r.get("url"),
                    "snippet": str(r.get("content", ""))[:500],
                }
                for r in results
                if isinstance(r, dict)
            ],
        }


class KnowledgeSearchTool(BaseTool):
    """Search workspace documents via hybrid (and optional graph) retrieval."""

    name = "knowledge_search"
    description = (
        "Search the workspace's indexed documents for relevant information with citations."
    )
    risk = "low"
    requires_approval = False
    config_schema = {
        "type": "object",
        "properties": {
            "query": {"type": "string", "description": "Search query"},
            "limit": {"type": "integer", "minimum": 1, "maximum": 20, "default": 6},
        },
        "required": ["query"],
    }

    def validate_args(self, args: dict[str, Any]) -> dict[str, Any]:
        query = str(args.get("query", "")).strip()
        if not query:
            raise ToolError("Query cannot be empty", "EMPTY_QUERY")
        limit = args.get("limit", 6)
        if not isinstance(limit, int) or isinstance(limit, bool) or limit < 1 or limit > 20:
            limit = 6
        validated: dict[str, Any] = {"query": query, "limit": limit}
        if args.get("workspace_id"):
            validated["workspace_id"] = str(args["workspace_id"])
        return validated

    async def execute(
        self,
        session: AsyncSession,
        run: AgentRun,
        step: AgentStep,
        args: dict[str, Any],
        user: User | None,
        settings: Settings | None = None,
    ) -> dict[str, Any]:
        del step, user
        from app.services.graph.retrieval import retrieve_graph_context
        from app.services.rag.embeddings import build_embedder
        from app.services.rag.rerank import build_reranker
        from app.services.rag.retrieval import citation_to_dict, retrieve

        settings = settings or get_settings()
        if args.get("workspace_id"):
            try:
                requested_ws = uuid.UUID(str(args["workspace_id"]))
            except ValueError as exc:
                raise ToolError("workspace_id must be a valid UUID", "INVALID_ARGS") from exc
            if requested_ws != run.workspace_id:
                raise ToolError(
                    "knowledge_search can only read the active workspace.",
                    "TOOL_FORBIDDEN",
                )
        embedder = await build_embedder(
            session, settings, org_id=run.org_id, workspace_id=run.workspace_id
        )
        reranker = await build_reranker(
            session, settings, org_id=run.org_id, workspace_id=run.workspace_id
        )
        citations = await retrieve(
            session,
            settings,
            embedder,
            reranker=reranker,
            org_id=run.org_id,
            workspace_id=run.workspace_id,
            query=args["query"],
            limit=args["limit"],
        )
        payload: dict[str, Any] = {
            "query": args["query"],
            "results": [citation_to_dict(citation) for citation in citations],
        }
        if settings.graph_rag_enabled:
            graph = await retrieve_graph_context(args["query"], org_id=str(run.org_id))
            if graph.context_text:
                payload["graph_context"] = graph.context_text
                payload["graph_paths"] = graph.paths
                payload["graph_entity_count"] = len(graph.entities)
                payload["graph_edge_count"] = len(graph.edges)
        return payload


class WebFetchTool(BaseTool):
    """Fetch and extract a public web page with SSRF protection."""

    name = "web_fetch"
    description = "Fetch a public http(s) URL and return its extracted text content."
    risk = "low"
    requires_approval = False
    config_schema = {
        "type": "object",
        "properties": {
            "url": {"type": "string", "description": "Public http(s) URL to fetch"},
            "max_chars": {
                "type": "integer",
                "minimum": 500,
                "maximum": 100000,
                "default": 20000,
            },
        },
        "required": ["url"],
    }

    def validate_args(self, args: dict[str, Any]) -> dict[str, Any]:
        url = str(args.get("url", "")).strip()
        parsed = urlsplit(url)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
            raise ToolError("URL must be an absolute http(s) URL", "INVALID_ARGS")
        max_chars = args.get("max_chars", 20000)
        if (
            not isinstance(max_chars, int)
            or isinstance(max_chars, bool)
            or max_chars < 500
            or max_chars > 100000
        ):
            max_chars = 20000
        return {"url": url, "max_chars": max_chars}

    async def execute(
        self,
        session: AsyncSession,
        run: AgentRun,
        step: AgentStep,
        args: dict[str, Any],
        user: User | None,
        settings: Settings | None = None,
    ) -> dict[str, Any]:
        del session, run, step, user
        import asyncio

        from app.services.rag.fetch import fetch_url
        from app.services.rag.parsers import parse_document

        settings = settings or get_settings()
        try:
            fetched = await fetch_url(
                args["url"], settings, max_bytes=settings.agent_web_fetch_max_bytes
            )
        except AppError as exc:
            raise ToolError(exc.message, exc.code) from exc
        content_type = (fetched.content_type or "").lower()
        if "html" in content_type:
            filename = "page.html"
        elif "pdf" in content_type:
            filename = "page.pdf"
        elif "text" in content_type or "json" in content_type or "xml" in content_type:
            filename = "page.txt"
        else:
            filename = "page.txt"
        try:
            parsed = await asyncio.to_thread(
                parse_document, fetched.data, filename, fetched.content_type
            )
            text = "\n\n".join(section.text for section in parsed.sections)
            title = fetched.title or parsed.title
        except AppError:
            text = fetched.data.decode("utf-8", errors="replace")
            title = fetched.title
        limit = args["max_chars"]
        return {
            "url": fetched.final_url,
            "content_type": fetched.content_type,
            "title": title,
            "content": text[:limit],
            "truncated": len(text) > limit,
        }


class HttpRequestTool(BaseTool):
    """Call an allowlisted HTTP(S) API with a chosen method, headers, and body.

    Egress is restricted to ``TELVYN_AGENT_HTTP_ALLOWED_DOMAINS`` (host or
    subdomain), DNS-pinned through the shared SSRF guard, and capped by
    ``TELVYN_AGENT_WEB_FETCH_MAX_BYTES``. Mutating methods require approval.
    Redirects are re-validated per hop and credentials are dropped when the
    redirect leaves the original host.
    """

    name = "http_request"
    description = (
        "Call an allowlisted HTTP(S) API. Reads (GET/HEAD/OPTIONS) are "
        "auto-approved; writes (POST/PUT/PATCH/DELETE) require human approval."
    )
    risk = "medium"
    requires_approval = False
    config_schema = {
        "type": "object",
        "properties": {
            "method": {
                "type": "string",
                "enum": ["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
                "default": "GET",
            },
            "url": {"type": "string", "description": "Absolute http(s) URL"},
            "headers": {
                "type": "object",
                "description": "Optional request headers (Authorization is allowed)",
                "additionalProperties": {"type": "string"},
            },
            "body": {"type": "string", "description": "Optional request body"},
            "max_chars": {
                "type": "integer",
                "minimum": 500,
                "maximum": 100000,
                "default": 20000,
            },
        },
        "required": ["url"],
    }

    def approval_required(self, args: dict[str, Any]) -> bool:
        return str(args.get("method", "GET")).upper() not in {"GET", "HEAD", "OPTIONS"}

    def validate_args(self, args: dict[str, Any]) -> dict[str, Any]:
        method = str(args.get("method", "GET")).upper()
        if method not in {"GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"}:
            raise ToolError(f"Unsupported HTTP method: {method}", "INVALID_ARGS")
        url = str(args.get("url", "")).strip()
        parsed = urlsplit(url)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
            raise ToolError("URL must be an absolute http(s) URL", "INVALID_ARGS")
        if parsed.username or parsed.password:
            raise ToolError("URL cannot contain credentials", "INVALID_ARGS")

        raw_headers = args.get("headers") or {}
        if not isinstance(raw_headers, dict):
            raise ToolError("headers must be an object of string values", "INVALID_ARGS")
        if len(raw_headers) > 20:
            raise ToolError("Too many request headers (max 20)", "INVALID_ARGS")
        headers: dict[str, str] = {}
        for raw_name, raw_value in raw_headers.items():
            name = str(raw_name).strip()
            if not name or not all(ch.isalnum() or ch == "-" for ch in name):
                raise ToolError(f"Invalid header name: {raw_name!r}", "INVALID_ARGS")
            if name.lower() in _HTTP_DISALLOWED_HEADERS:
                raise ToolError(f"Header '{name}' cannot be set by a tool", "INVALID_ARGS")
            value = str(raw_value)
            if "\r" in value or "\n" in value or len(value) > 2000:
                raise ToolError(f"Invalid value for header '{name}'", "INVALID_ARGS")
            headers[name] = value

        body = args.get("body")
        if body is not None:
            if not isinstance(body, str):
                raise ToolError("body must be a string", "INVALID_ARGS")
            if len(body) > MAX_SOURCE_CHARS:
                raise ToolError("Request body is too large", "BODY_TOO_LARGE")
            if method in {"GET", "HEAD"}:
                raise ToolError(f"{method} requests cannot have a body", "INVALID_ARGS")

        max_chars = args.get("max_chars", 20000)
        if (
            not isinstance(max_chars, int)
            or isinstance(max_chars, bool)
            or max_chars < 500
            or max_chars > 100000
        ):
            max_chars = 20000
        return {
            "method": method,
            "url": url,
            "headers": headers,
            "body": body,
            "max_chars": max_chars,
        }

    async def execute(
        self,
        session: AsyncSession,
        run: AgentRun,
        step: AgentStep,
        args: dict[str, Any],
        user: User | None,
        settings: Settings | None = None,
    ) -> dict[str, Any]:
        del session, run, step, user

        settings = settings or get_settings()
        allowed = _http_allowed_hosts(settings)
        if not allowed:
            raise ToolError(
                "http_request is disabled: set TELVYN_AGENT_HTTP_ALLOWED_DOMAINS "
                "to a comma-separated host allowlist.",
                "TOOL_DISABLED",
            )
        return await _perform_http_request(
            settings,
            method=args["method"],
            url=args["url"],
            headers=dict(args["headers"]),
            body=args["body"],
            max_chars=args["max_chars"],
            allowed=allowed,
        )


async def _perform_http_request(
    settings: Settings,
    *,
    method: str,
    url: str,
    headers: dict[str, str],
    body: str | None,
    max_chars: int,
    allowed: list[str],
) -> dict[str, Any]:
    """Execute one allowlisted, DNS-pinned, capped HTTP request.

    Redirects are re-validated per hop; headers (including credentials) are
    dropped when a redirect leaves the current host.
    """
    import httpx

    from app.services.egress import build_client

    max_bytes = settings.agent_web_fetch_max_bytes
    timeout = settings.agent_tool_timeout_seconds
    async with build_client(allow_private=False, timeout=timeout) as client:
        for _hop in range(_HTTP_MAX_REDIRECTS + 1):
            await _validate_http_target(url, allowed)
            try:
                async with client.stream(
                    method,
                    url,
                    headers=headers,
                    content=body.encode("utf-8") if body is not None else None,
                ) as response:
                    status_code = response.status_code
                    content_type = response.headers.get("content-type")
                    location = response.headers.get("location")
                    if status_code in _HTTP_REDIRECT_STATUSES and location:
                        target = urljoin(url, location)
                        if urlsplit(target).hostname != urlsplit(url).hostname:
                            # Never forward credentials across hosts.
                            headers = {}
                        if status_code == 303 or (
                            status_code in {301, 302} and method == "POST"
                        ):
                            method, body = "GET", None
                        url = target
                        continue

                    data = bytearray()
                    truncated = False
                    async for chunk in response.aiter_bytes():
                        remaining = max_bytes - len(data)
                        if len(chunk) >= remaining:
                            data.extend(chunk[:remaining])
                            truncated = True
                            break
                        data.extend(chunk)
            except httpx.HTTPError as exc:
                raise ToolError(f"HTTP request failed: {exc}", "HTTP_REQUEST_FAILED") from exc
            break
        else:
            raise ToolError("Too many redirects", "TOO_MANY_REDIRECTS")

    text = data.decode("utf-8", errors="replace")
    clipped = text[:max_chars]
    payload: dict[str, Any] = {
        "method": method,
        "url": url,
        "status_code": status_code,
        "content_type": content_type,
        "body": clipped,
        "truncated": truncated or len(text) > len(clipped),
    }
    if content_type and "json" in content_type.lower() and not payload["truncated"]:
        try:
            payload["json"] = json.loads(clipped)
        except ValueError:
            pass
    return payload

def _http_allowed_hosts(settings: Settings) -> list[str]:
    raw = settings.agent_http_allowed_domains or ""
    return [entry.strip().lower().rstrip(".") for entry in raw.split(",") if entry.strip()]


def _http_host_allowed(host: str, allowed: list[str]) -> bool:
    host = (host or "").lower().rstrip(".")
    for entry in allowed:
        try:
            ipaddress.ip_address(entry)
        except ValueError:
            if host == entry or host.endswith("." + entry):
                return True
        else:
            if host == entry:
                return True
    return False


async def _validate_http_target(url: str, allowed: list[str]) -> None:
    from app.services.rag.fetch import _validate_fetch_url  # noqa: PLC2701 - shared SSRF guard

    host = urlsplit(url).hostname or ""
    if not _http_host_allowed(host, allowed):
        raise ToolError(
            f"Host '{host}' is not in the http_request allowlist.", "HOST_NOT_ALLOWED"
        )
    try:
        await _validate_fetch_url(url, allow_private=False)
    except AppError as exc:
        raise ToolError(exc.message, exc.code) from exc


_HTTP_MAX_REDIRECTS = 3
_HTTP_REDIRECT_STATUSES = {301, 302, 303, 307, 308}
_HTTP_METHODS = {"GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"}
_HTTP_DISALLOWED_HEADERS = {
    "host",
    "content-length",
    "transfer-encoding",
    "connection",
    "cookie",
    "set-cookie",
}
_TEMPLATE_RE = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*)\}")


def _header_name(name: str) -> str:
    name = str(name or "").strip()
    if not name or not all(ch.isalnum() or ch == "-" for ch in name):
        raise ToolError(f"Invalid header name: {name!r}", "INVALID_ARGS")
    if name.lower() in _HTTP_DISALLOWED_HEADERS:
        raise ToolError(f"Header '{name}' cannot be set by a tool", "INVALID_ARGS")
    return name


def _static_headers(raw: Any) -> dict[str, str]:
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise ToolError("headers must be an object of string values", "INVALID_ARGS")
    headers: dict[str, str] = {}
    for name, value in raw.items():
        key = _header_name(str(name))
        text = str(value)
        if "\r" in text or "\n" in text or len(text) > 2000:
            raise ToolError(f"Invalid value for header '{key}'", "INVALID_ARGS")
        headers[key] = text
    return headers


def _render_template(template: str, values: dict[str, Any], *, quote_values: bool) -> str:
    """Substitute ``{name}`` placeholders, consuming each value once."""

    def replace(match: re.Match[str]) -> str:
        name = match.group(1)
        if name not in values:
            raise ToolError(
                f"Missing argument '{name}' required by the endpoint template.",
                "INVALID_ARGS",
            )
        value = str(values.pop(name))
        return quote(value, safe="") if quote_values else value

    return _TEMPLATE_RE.sub(replace, template)


def _render_secret(template: str, secrets: dict[str, str]) -> str:
    def replace(match: re.Match[str]) -> str:
        name = match.group(1)
        if name not in secrets:
            raise ToolError(
                f"Secret '{name}' is not configured for this tool.",
                "SECRET_NOT_CONFIGURED",
            )
        return secrets[name]

    return _TEMPLATE_RE.sub(replace, template)


def validate_custom_tool_config(
    kind: str, config: dict[str, Any] | None
) -> dict[str, Any] | None:
    """Validate and normalize an ``AgentTool.config`` payload for its kind.

    ``custom`` tools must configure an absolute URL; everything else is
    optional. Secret values are rejected implicitly: header templates may only
    reference secret names, never carry values into the database.
    """
    if config is None:
        if kind == "custom":
            raise ToolError(
                "Custom tools require a config object with at least a url.",
                "TOOL_MISCONFIGURED",
            )
        return None
    if not isinstance(config, dict):
        raise ToolError("config must be a JSON object", "TOOL_MISCONFIGURED")
    if kind != "custom":
        return config

    url = str(config.get("url") or "").strip()
    parsed = urlsplit(url)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ToolError(
            "Custom tool config.url must be an absolute http(s) URL.",
            "TOOL_MISCONFIGURED",
        )
    method = str(config.get("method", "GET")).upper()
    if method not in _HTTP_METHODS:
        raise ToolError(f"Unsupported HTTP method: {method}", "TOOL_MISCONFIGURED")
    query = config.get("query") or []
    if not isinstance(query, list) or any(not isinstance(item, str) for item in query):
        raise ToolError("config.query must be a list of argument names", "TOOL_MISCONFIGURED")
    secret_headers = config.get("secret_headers") or {}
    if not isinstance(secret_headers, dict):
        raise ToolError("config.secret_headers must be an object", "TOOL_MISCONFIGURED")
    normalized_secrets = {}
    for name, template in secret_headers.items():
        normalized_secrets[_header_name(str(name))] = str(template)
    return {
        "url": url,
        "method": method,
        "query": [str(item) for item in query],
        "headers": _static_headers(config.get("headers") or {}),
        "secret_headers": normalized_secrets,
    }


class DatabaseHttpTool(BaseTool):
    """An ``agent_tools`` row (kind=custom) executed as an HTTP request.

    The row's config names an endpoint template, method, static headers, query
    arguments, and secret-header templates. Arguments fill ``{name}`` URL
    placeholders first, then configured query parameters, and the remainder is
    sent as a JSON body for methods that allow one. Secret values come from
    ``TELVYN_AGENT_TOOL_SECRETS`` and are never persisted in the row.
    """

    def __init__(self, row: AgentTool) -> None:
        self.row = row
        config = row.config if isinstance(row.config, dict) else {}
        self.config = config
        self.name = row.name
        self.description = row.description or row.label or row.name
        self.risk = row.risk or "medium"
        self.requires_approval = bool(row.requires_approval)
        self.allowed_roles = set(row.allowed_roles) if row.allowed_roles else None
        self.allowed_workspaces = row.allowed_workspaces
        self.config_schema = row.config_schema
        method = str(config.get("method", "GET")).upper()
        self.method = method if method in _HTTP_METHODS else "GET"

    def approval_required(self, args: dict[str, Any]) -> bool:
        del args
        return self.requires_approval or self.method not in {"GET", "HEAD", "OPTIONS"}

    def validate_args(self, args: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(args, dict):
            raise ToolError("Tool arguments must be a JSON object", "INVALID_ARGS")
        if not self.config.get("url"):
            raise ToolError(
                "This custom tool has no endpoint URL configured.", "TOOL_MISCONFIGURED"
            )
        return args

    async def execute(
        self,
        session: AsyncSession,
        run: AgentRun,
        step: AgentStep,
        args: dict[str, Any],
        user: User | None,
        settings: Settings | None = None,
    ) -> dict[str, Any]:
        del session, run, step, user
        settings = settings or get_settings()
        allowed = _http_allowed_hosts(settings)
        if not allowed:
            raise ToolError(
                "This custom tool cannot run: no HTTP host allowlist is configured.",
                "TOOL_DISABLED",
            )

        remaining = dict(args or {})
        url = _render_template(str(self.config["url"]), remaining, quote_values=True)
        params = {
            name: str(remaining.pop(name))
            for name in (self.config.get("query") or [])
            if name in remaining
        }
        if params:
            url += ("&" if "?" in url else "?") + urlencode(params)

        headers = _static_headers(self.config.get("headers") or {})
        secrets = settings.agent_tool_secrets or {}
        for name, template in (self.config.get("secret_headers") or {}).items():
            headers[_header_name(str(name))] = _render_secret(str(template), secrets)

        body = None
        if self.method not in {"GET", "HEAD"} and remaining:
            body = json.dumps(remaining, default=str)

        return await _perform_http_request(
            settings,
            method=self.method,
            url=url,
            headers=headers,
            body=body,
            max_chars=20_000,
            allowed=allowed,
        )


class GraphQueryTool(BaseTool):
    """Read-only queries against this organization's knowledge graph."""

    name = "graph_query"
    description = (
        "Query the organization's knowledge graph: search entities by text, "
        "fetch one entity, expand a neighborhood, or find a path between two "
        "entities. All IDs are entity UUIDs from a prior search result."
    )
    risk = "low"
    requires_approval = False
    config_schema = {
        "type": "object",
        "properties": {
            "action": {
                "type": "string",
                "enum": ["search", "entity", "neighborhood", "path"],
            },
            "query": {"type": "string", "description": "Search text (action=search)"},
            "entity_id": {"type": "string", "description": "Entity UUID"},
            "target_entity_id": {
                "type": "string",
                "description": "Target entity UUID (action=path)",
            },
            "max_depth": {"type": "integer", "minimum": 1, "maximum": 8, "default": 2},
            "max_nodes": {"type": "integer", "minimum": 1, "maximum": 500, "default": 200},
            "limit": {"type": "integer", "minimum": 1, "maximum": 50, "default": 10},
        },
        "required": ["action"],
    }

    def validate_args(self, args: dict[str, Any]) -> dict[str, Any]:
        action = str(args.get("action", "")).strip().lower()
        if action not in {"search", "entity", "neighborhood", "path"}:
            raise ToolError(
                "action must be one of search, entity, neighborhood, path", "INVALID_ARGS"
            )

        def _int(name: str, default: int, low: int, high: int) -> int:
            value = args.get(name, default)
            if not isinstance(value, int) or isinstance(value, bool):
                return default
            return max(low, min(high, value))

        result: dict[str, Any] = {
            "action": action,
            "max_depth": _int("max_depth", 2, 1, 8),
            "max_nodes": _int("max_nodes", 200, 1, 500),
            "limit": _int("limit", 10, 1, 50),
        }
        if action == "search":
            query = str(args.get("query", "")).strip()
            if not query:
                raise ToolError("query is required for search", "INVALID_ARGS")
            result["query"] = query[:500]
            return result

        def _entity(name: str) -> str:
            try:
                return str(uuid.UUID(str(args.get(name, "")).strip()))
            except ValueError as exc:
                raise ToolError(f"{name} must be a valid entity UUID", "INVALID_ARGS") from exc

        result["entity_id"] = _entity("entity_id")
        if action == "path":
            result["target_entity_id"] = _entity("target_entity_id")
        return result

    async def execute(
        self,
        session: AsyncSession,
        run: AgentRun,
        step: AgentStep,
        args: dict[str, Any],
        user: User | None,
        settings: Settings | None = None,
    ) -> dict[str, Any]:
        del session, step, user, settings
        from dataclasses import asdict

        from app.services.graph.store import get_graph_store_safe

        org_id = str(run.org_id)
        store = await get_graph_store_safe(org_id=org_id)
        action = args["action"]
        try:
            if action == "search":
                entities = await store.search_entities(
                    org_id, args["query"], limit=args["limit"]
                )
                return {
                    "action": "search",
                    "query": args["query"],
                    "backend": store.name,
                    "entities": entities,
                }
            if action == "entity":
                entity = await store.get_entity(org_id, args["entity_id"])
                if entity is None:
                    raise ToolError("Entity not found.", "ENTITY_NOT_FOUND")
                return {"action": "entity", "backend": store.name, "entity": entity}
            if action == "neighborhood":
                neighborhood = await store.get_neighborhood(
                    org_id,
                    [args["entity_id"]],
                    max_depth=min(args["max_depth"], 4),
                    max_nodes=args["max_nodes"],
                )
                return {
                    "action": "neighborhood",
                    "backend": store.name,
                    **asdict(neighborhood),
                }
            path = await store.find_path(
                org_id,
                args["entity_id"],
                args["target_entity_id"],
                max_depth=args["max_depth"],
            )
            return {
                "action": "path",
                "backend": store.name,
                "source_entity_id": args["entity_id"],
                "target_entity_id": args["target_entity_id"],
                "found": path is not None,
                "path": asdict(path) if path is not None else None,
            }
        finally:
            await store.close()


class DocumentReadTool(BaseTool):
    """Read an indexed document from the current workspace."""

    name = "document_read"
    description = "Read the text of a document in the current workspace by document_id."
    risk = "low"
    requires_approval = False
    config_schema = {
        "type": "object",
        "properties": {
            "document_id": {"type": "string", "description": "Document UUID"},
            "max_chars": {
                "type": "integer",
                "minimum": 500,
                "maximum": 100000,
                "default": 20000,
            },
        },
        "required": ["document_id"],
    }

    def validate_args(self, args: dict[str, Any]) -> dict[str, Any]:
        raw_id = str(args.get("document_id", "")).strip()
        try:
            document_id = uuid.UUID(raw_id)
        except ValueError as exc:
            raise ToolError("document_id must be a valid UUID", "INVALID_ARGS") from exc
        max_chars = args.get("max_chars", 20000)
        if (
            not isinstance(max_chars, int)
            or isinstance(max_chars, bool)
            or max_chars < 500
            or max_chars > 100000
        ):
            max_chars = 20000
        return {"document_id": str(document_id), "max_chars": max_chars}

    async def execute(
        self,
        session: AsyncSession,
        run: AgentRun,
        step: AgentStep,
        args: dict[str, Any],
        user: User | None,
        settings: Settings | None = None,
    ) -> dict[str, Any]:
        del step, user
        import asyncio

        from app.services.rag.parsers import parse_document
        from app.services.rag.storage import get_storage

        settings = settings or get_settings()
        document = (
            await session.execute(
                select(Document).where(
                    Document.id == uuid.UUID(args["document_id"]),
                    Document.org_id == run.org_id,
                    Document.workspace_id == run.workspace_id,
                )
            )
        ).scalar_one_or_none()
        if document is None:
            raise ToolError("Document not found in this workspace.", "DOCUMENT_NOT_FOUND")
        version = (
            await session.execute(
                select(DocumentVersion)
                .where(DocumentVersion.document_id == document.id)
                .order_by(DocumentVersion.version.desc())
                .limit(1)
            )
        ).scalar_one_or_none()
        object_key = version.object_key if version is not None else document.object_key
        filename = object_key.rsplit("/", 1)[-1]
        content_type = version.content_type if version is not None else None
        storage = get_storage(settings)
        try:
            data = await storage.get(object_key)
        except NotFoundError as exc:
            raise ToolError("Stored document content was not found.", "DOCUMENT_NOT_FOUND") from exc
        except AppError as exc:
            raise ToolError(exc.message, exc.code) from exc
        try:
            parsed = await asyncio.to_thread(parse_document, data, filename, content_type)
            text = "\n\n".join(section.text for section in parsed.sections)
        except AppError:
            text = data.decode("utf-8", errors="replace")
        limit = args["max_chars"]
        return {
            "document_id": str(document.id),
            "title": document.title,
            "source_type": document.source_type,
            "uri": document.uri,
            "version": version.version if version is not None else document.current_version,
            "content": text[:limit],
            "truncated": len(text) > limit,
        }


class CodeExecutionTool(BaseTool):
    """Execute Python code in a sandboxed subprocess."""

    name = "execute_code"
    description = (
        "Execute Python code in an isolated sandbox. Returns stdout, stderr, and exit code."
    )
    risk = "high"
    requires_approval = True
    allowed_roles = {"owner", "admin", "member"}
    # The sandbox enforces its own CPU/wall limit (max 60s); this is only a
    # backstop so a stuck process can never outlive the tool call.
    timeout_seconds = 70.0
    config_schema = {
        "type": "object",
        "properties": {
            "code": {"type": "string", "description": "Python code to execute"},
            "timeout": {"type": "integer", "minimum": 1, "maximum": 60, "default": 30},
        },
        "required": ["code"],
    }

    def validate_args(self, args: dict[str, Any]) -> dict[str, Any]:
        code = str(args.get("code", "")).strip()
        if not code:
            raise ToolError("Code cannot be empty", "EMPTY_CODE")
        if len(code) > MAX_SOURCE_CHARS:
            raise ToolError(
                f"Code exceeds the {MAX_SOURCE_CHARS}-character limit", "CODE_TOO_LARGE"
            )
        timeout = args.get("timeout", 30)
        if not isinstance(timeout, int) or isinstance(timeout, bool) or timeout < 1 or timeout > 60:
            timeout = 30
        return {"code": code, "timeout": timeout}

    async def execute(
        self,
        session: AsyncSession,
        run: AgentRun,
        step: AgentStep,
        args: dict[str, Any],
        user: User | None,
        settings: Settings | None = None,
    ) -> dict[str, Any]:
        del session, run, step, user
        settings = settings or get_settings()
        return await run_python_code(
            args["code"],
            timeout_seconds=min(args["timeout"], settings.agent_code_timeout_seconds),
            memory_mb=settings.agent_code_memory_mb,
            max_output_chars=settings.agent_code_max_output_chars,
        )


def _agent_object_key(run: AgentRun, object_key: str) -> str:
    key = str(object_key or "").strip().lstrip("/")
    if not key or "\\" in key:
        raise ToolError("Invalid object key", "INVALID_OBJECT_KEY")
    parts = [part for part in key.split("/") if part not in {"", "."}]
    if not parts or any(part == ".." for part in parts):
        raise ToolError("Invalid object key", "INVALID_OBJECT_KEY")
    return f"agent/{run.org_id}/{run.workspace_id}/{'/'.join(parts)}"


def _agent_namespace(run: AgentRun) -> str:
    return f"agent/{run.org_id}/{run.workspace_id}/"


def _agent_prefix(run: AgentRun, subprefix: str = "") -> str:
    raw = str(subprefix or "").strip().strip("/")
    base = _agent_namespace(run)
    if not raw:
        return base
    if "\\" in raw:
        raise ToolError("Invalid object prefix", "INVALID_OBJECT_KEY")
    parts = [part for part in raw.split("/") if part not in {"", "."}]
    if any(part == ".." for part in parts):
        raise ToolError("Invalid object prefix", "INVALID_OBJECT_KEY")
    return base + "/".join(parts)


def _relative_agent_key(run: AgentRun, key: str) -> str | None:
    base = _agent_namespace(run)
    if not key.startswith(base):
        return None
    return key[len(base) :]


class FileReadTool(BaseTool):
    """Read a file from the workspace's agent storage namespace."""

    name = "file_read"
    description = "Read a UTF-8 text file from this workspace's agent file storage."
    risk = "low"
    requires_approval = False
    config_schema = {
        "type": "object",
        "properties": {
            "object_key": {
                "type": "string",
                "description": "Relative object key in this workspace's agent storage",
            },
            "max_bytes": {
                "type": "integer",
                "minimum": 1,
                "maximum": 10485760,
                "default": 1048576,
            },
        },
        "required": ["object_key"],
    }

    def validate_args(self, args: dict[str, Any]) -> dict[str, Any]:
        key = str(args.get("object_key", "")).strip()
        if not key:
            raise ToolError("object_key cannot be empty", "INVALID_ARGS")
        max_bytes = args.get("max_bytes", 1048576)
        if (
            not isinstance(max_bytes, int)
            or isinstance(max_bytes, bool)
            or max_bytes < 1
            or max_bytes > 10_485_760
        ):
            max_bytes = 1048576
        return {"object_key": key, "max_bytes": max_bytes}

    async def execute(
        self,
        session: AsyncSession,
        run: AgentRun,
        step: AgentStep,
        args: dict[str, Any],
        user: User | None,
        settings: Settings | None = None,
    ) -> dict[str, Any]:
        del session, step, user
        from app.services.rag.storage import get_storage

        settings = settings or get_settings()
        stored_key = _agent_object_key(run, args["object_key"])
        try:
            data = await get_storage(settings).get(stored_key)
        except NotFoundError as exc:
            raise ToolError("File not found", "OBJECT_NOT_FOUND") from exc
        except AppError as exc:
            raise ToolError(exc.message, exc.code) from exc
        limit = args["max_bytes"]
        return {
            "object_key": args["object_key"],
            "content": data[:limit].decode("utf-8", errors="replace"),
            "bytes": len(data),
            "truncated": len(data) > limit,
        }


class FileListTool(BaseTool):
    """List files in the workspace's agent storage namespace."""

    name = "file_list"
    description = (
        "List files saved by agents in this workspace, optionally under a "
        "directory prefix. Keys returned can be passed to file_read."
    )
    risk = "low"
    requires_approval = False
    config_schema = {
        "type": "object",
        "properties": {
            "prefix": {
                "type": "string",
                "description": "Optional directory/file prefix relative to the workspace namespace",
            },
            "limit": {
                "type": "integer",
                "minimum": 1,
                "maximum": 200,
                "default": 50,
            },
        },
    }

    def validate_args(self, args: dict[str, Any]) -> dict[str, Any]:
        prefix = str(args.get("prefix") or "").strip().strip("/")
        if len(prefix) > 300 or "\\" in prefix or ".." in prefix.split("/"):
            raise ToolError("Invalid object prefix", "INVALID_OBJECT_KEY")
        limit = args.get("limit", 50)
        if not isinstance(limit, int) or isinstance(limit, bool) or not 1 <= limit <= 200:
            limit = 50
        return {"prefix": prefix, "limit": limit}

    async def execute(
        self,
        session: AsyncSession,
        run: AgentRun,
        step: AgentStep,
        args: dict[str, Any],
        user: User | None,
        settings: Settings | None = None,
    ) -> dict[str, Any]:
        del session, step, user
        from app.services.rag.storage import get_storage

        settings = settings or get_settings()
        rows = await get_storage(settings).list(_agent_prefix(run, args["prefix"]))
        files = []
        for row in rows:
            relative = _relative_agent_key(run, str(row.get("key", "")))
            if relative is None:
                continue
            files.append(
                {
                    "object_key": relative,
                    "size": row.get("size"),
                    "last_modified": row.get("last_modified"),
                }
            )
        limit = args["limit"]
        return {
            "prefix": args["prefix"],
            "count": len(files),
            "truncated": len(files) > limit,
            "files": files[:limit],
        }


class FileSearchTool(BaseTool):
    """Search file names in the workspace's agent storage namespace."""

    name = "file_search"
    description = (
        "Search files saved by agents in this workspace by name (case-insensitive "
        "substring match on the object key)."
    )
    risk = "low"
    requires_approval = False
    config_schema = {
        "type": "object",
        "properties": {
            "query": {"type": "string", "description": "Substring to match in file names"},
            "limit": {
                "type": "integer",
                "minimum": 1,
                "maximum": 200,
                "default": 20,
            },
        },
        "required": ["query"],
    }

    def validate_args(self, args: dict[str, Any]) -> dict[str, Any]:
        query = str(args.get("query") or "").strip()
        if not query or len(query) > 200:
            raise ToolError("query must be 1-200 characters", "INVALID_ARGS")
        limit = args.get("limit", 20)
        if not isinstance(limit, int) or isinstance(limit, bool) or not 1 <= limit <= 200:
            limit = 20
        return {"query": query, "limit": limit}

    async def execute(
        self,
        session: AsyncSession,
        run: AgentRun,
        step: AgentStep,
        args: dict[str, Any],
        user: User | None,
        settings: Settings | None = None,
    ) -> dict[str, Any]:
        del session, step, user
        from app.services.rag.storage import get_storage

        settings = settings or get_settings()
        needle = args["query"].lower()
        rows = await get_storage(settings).list(_agent_namespace(run))
        matches = []
        for row in rows:
            relative = _relative_agent_key(run, str(row.get("key", "")))
            if relative is None or needle not in relative.lower():
                continue
            matches.append(
                {
                    "object_key": relative,
                    "size": row.get("size"),
                    "last_modified": row.get("last_modified"),
                }
            )
        limit = args["limit"]
        return {
            "query": args["query"],
            "count": len(matches),
            "truncated": len(matches) > limit,
            "files": matches[:limit],
        }


class FileWriteTool(BaseTool):
    """Write a file to the workspace's agent storage namespace."""

    name = "file_write"
    description = "Write UTF-8 text content to a file in this workspace's agent file storage."
    risk = "medium"
    requires_approval = True
    allowed_roles = {"owner", "admin", "member"}
    config_schema = {
        "type": "object",
        "properties": {
            "object_key": {
                "type": "string",
                "description": "Relative object key in this workspace's agent storage",
            },
            "content": {"type": "string", "description": "UTF-8 text content to write"},
            "content_type": {"type": "string", "default": "text/plain"},
        },
        "required": ["object_key", "content"],
    }

    def validate_args(self, args: dict[str, Any]) -> dict[str, Any]:
        key = str(args.get("object_key", "")).strip()
        if not key:
            raise ToolError("object_key cannot be empty", "INVALID_ARGS")
        content = args.get("content")
        if not isinstance(content, str):
            raise ToolError("content must be a string", "INVALID_ARGS")
        if len(content) > MAX_SOURCE_CHARS:
            raise ToolError(
                f"Content exceeds the {MAX_SOURCE_CHARS}-character limit", "CONTENT_TOO_LARGE"
            )
        content_type = str(args.get("content_type") or "text/plain")[:120]
        return {"object_key": key, "content": content, "content_type": content_type}

    async def execute(
        self,
        session: AsyncSession,
        run: AgentRun,
        step: AgentStep,
        args: dict[str, Any],
        user: User | None,
        settings: Settings | None = None,
    ) -> dict[str, Any]:
        del session, step, user
        from app.services.rag.storage import get_storage

        settings = settings or get_settings()
        stored_key = _agent_object_key(run, args["object_key"])
        data = args["content"].encode("utf-8")
        try:
            await get_storage(settings).put(stored_key, data, args["content_type"])
        except AppError as exc:
            raise ToolError(exc.message, exc.code) from exc
        return {
            "object_key": args["object_key"],
            "storage_key": stored_key,
            "bytes": len(data),
            "status": "written",
        }


class FileDeleteTool(BaseTool):
    """Delete a file from the workspace's agent storage namespace."""

    name = "file_delete"
    description = "Delete a file saved by agents in this workspace. Requires human approval."
    risk = "medium"
    requires_approval = True
    allowed_roles = {"owner", "admin", "member"}
    config_schema = {
        "type": "object",
        "properties": {
            "object_key": {
                "type": "string",
                "description": "Relative object key in this workspace's agent storage",
            }
        },
        "required": ["object_key"],
    }

    def validate_args(self, args: dict[str, Any]) -> dict[str, Any]:
        key = str(args.get("object_key") or "").strip()
        if not key:
            raise ToolError("object_key cannot be empty", "INVALID_ARGS")
        return {"object_key": key}

    async def execute(
        self,
        session: AsyncSession,
        run: AgentRun,
        step: AgentStep,
        args: dict[str, Any],
        user: User | None,
        settings: Settings | None = None,
    ) -> dict[str, Any]:
        del session, step, user
        from app.services.rag.storage import get_storage

        settings = settings or get_settings()
        stored_key = _agent_object_key(run, args["object_key"])
        storage = get_storage(settings)
        try:
            if not await storage.exists(stored_key):
                raise ToolError("File not found", "OBJECT_NOT_FOUND")
            await storage.delete(stored_key)
        except AppError as exc:
            raise ToolError(exc.message, exc.code) from exc
        return {"object_key": args["object_key"], "status": "deleted"}


class ScheduleTaskTool(BaseTool):
    """Create a one-shot or recurring background agent run."""

    name = "schedule_task"
    description = (
        "Schedule a background agent run for later or on a recurring interval. "
        "Requires human approval."
    )
    risk = "medium"
    requires_approval = True
    allowed_roles = {"owner", "admin", "member"}
    config_schema = {
        "type": "object",
        "properties": {
            "goal": {"type": "string", "description": "Goal for the scheduled run"},
            "agent_type": {"type": "string", "default": "general"},
            "delay_minutes": {
                "type": "integer",
                "minimum": 1,
                "maximum": 10080,
                "description": "Run this many minutes from now",
            },
            "run_at": {
                "type": "string",
                "description": "ISO-8601 timestamp for the first run (UTC if no offset)",
            },
            "interval_minutes": {
                "type": "integer",
                "minimum": 1,
                "maximum": 43200,
                "description": "Repeat every N minutes; omit for a one-shot run",
            },
        },
        "required": ["goal"],
    }

    def validate_args(self, args: dict[str, Any]) -> dict[str, Any]:
        goal = str(args.get("goal", "")).strip()
        if not goal:
            raise ToolError("goal cannot be empty", "INVALID_ARGS")
        if len(goal) > 8000:
            raise ToolError("goal is too long", "INVALID_ARGS")
        agent_type = str(args.get("agent_type") or "general").strip()[:60] or "general"
        now = utcnow()
        when: datetime | None = None
        if args.get("run_at"):
            raw = str(args["run_at"]).strip()
            try:
                when = datetime.fromisoformat(raw.replace("Z", "+00:00"))
            except ValueError as exc:
                raise ToolError("run_at must be an ISO-8601 timestamp", "INVALID_ARGS") from exc
            if when.tzinfo is None:
                when = when.replace(tzinfo=UTC)
        elif args.get("delay_minutes") is not None:
            delay = args.get("delay_minutes")
            if not isinstance(delay, int) or isinstance(delay, bool) or delay < 1 or delay > 10080:
                raise ToolError("delay_minutes must be between 1 and 10080", "INVALID_ARGS")
            when = now + timedelta(minutes=delay)
        else:
            when = now + timedelta(minutes=1)
        if when <= now:
            raise ToolError("Scheduled time must be in the future", "INVALID_ARGS")
        interval_seconds: int | None = None
        if args.get("interval_minutes") is not None:
            interval = args.get("interval_minutes")
            if (
                not isinstance(interval, int)
                or isinstance(interval, bool)
                or interval < 1
                or interval > 43200
            ):
                raise ToolError(
                    "interval_minutes must be between 1 and 43200", "INVALID_ARGS"
                )
            interval_seconds = interval * 60
        return {
            "goal": goal,
            "agent_type": agent_type,
            "run_at": when.isoformat(),
            "interval_seconds": interval_seconds,
        }

    async def execute(
        self,
        session: AsyncSession,
        run: AgentRun,
        step: AgentStep,
        args: dict[str, Any],
        user: User | None,
        settings: Settings | None = None,
    ) -> dict[str, Any]:
        del step, user, settings
        when = datetime.fromisoformat(args["run_at"])
        schedule = AgentSchedule(
            org_id=run.org_id,
            workspace_id=run.workspace_id,
            user_id=run.user_id,
            agent_type=args["agent_type"],
            goal=args["goal"],
            context=None,
            provider=run.provider,
            model=run.model,
            max_steps=run.max_steps,
            max_tokens=run.max_tokens,
            max_cost_usd=run.max_cost_usd,
            requires_approval=run.requires_approval,
            interval_seconds=args["interval_seconds"],
            next_run_at=when,
            enabled=True,
        )
        session.add(schedule)
        await session.flush()
        return {
            "schedule_id": str(schedule.id),
            "next_run_at": when.isoformat(),
            "interval_seconds": args["interval_seconds"],
            "enabled": True,
        }


DELEGABLE_TOOL_NAMES = (
    "web_search",
    "web_fetch",
    "knowledge_search",
    "document_read",
    "graph_query",
    "file_read",
    "file_list",
    "file_search",
    "recall",
)


class DelegateTaskTool(BaseTool):
    """Run a focused, read-only specialist sub-agent and return its answer."""

    name = "delegate_task"
    description = (
        "Delegate a focused sub-task to a specialist agent with read-only tools "
        "and return its answer. Use for independent research or analysis that "
        "would otherwise clutter this run. Sub-agents cannot delegate further."
    )
    risk = "medium"
    requires_approval = False
    allowed_roles = {"owner", "admin", "member"}
    propagates_usage = True
    config_schema = {
        "type": "object",
        "properties": {
            "goal": {"type": "string", "description": "Concrete sub-task for the sub-agent"},
            "agent_type": {
                "type": "string",
                "enum": ["researcher", "analyst", "coder", "general"],
                "default": "general",
            },
            "max_steps": {"type": "integer", "minimum": 1, "maximum": 8, "default": 4},
        },
        "required": ["goal"],
    }

    def validate_args(self, args: dict[str, Any]) -> dict[str, Any]:
        goal = str(args.get("goal") or "").strip()
        if not goal or len(goal) > 4000:
            raise ToolError("goal must be 1-4000 characters", "INVALID_ARGS")
        agent_type = str(args.get("agent_type") or "general")
        if agent_type not in {"researcher", "analyst", "coder", "general"}:
            agent_type = "general"
        max_steps = args.get("max_steps", 4)
        if (
            not isinstance(max_steps, int)
            or isinstance(max_steps, bool)
            or not 1 <= max_steps <= 8
        ):
            max_steps = 4
        return {"goal": goal, "agent_type": agent_type, "max_steps": max_steps}

    async def execute(
        self,
        session: AsyncSession,
        run: AgentRun,
        step: AgentStep,
        args: dict[str, Any],
        user: User | None,
        settings: Settings | None = None,
    ) -> dict[str, Any]:
        del step
        from app.services.agents.leases import (
            LeaseLostError,
            claim_run,
            worker_identity,
        )
        from app.services.agents.state_machine import create_agent_run, run_agent_step

        settings = settings or get_settings()
        context = run.context if isinstance(run.context, dict) else {}
        depth = context.get("delegation_depth", 0)
        if not isinstance(depth, int) or depth >= 1:
            raise ToolError("Sub-agents cannot delegate further.", "DELEGATION_DEPTH")

        remaining_steps = int(run.max_steps or 0) - int(run.step_count or 0)
        if remaining_steps <= 0:
            raise ToolError("No step budget is left to delegate.", "BUDGET_EXHAUSTED")
        remaining_tokens = int(run.max_tokens or 0) - int(run.tokens_used or 0)
        child_max_cost = None
        if run.max_cost_usd is not None:
            remaining_cost = max(
                0.0, float(run.max_cost_usd) - float(run.cost_usd or 0.0)
            )
            if remaining_cost <= 0:
                raise ToolError("No cost budget is left to delegate.", "BUDGET_EXHAUSTED")
            child_max_cost = remaining_cost / 2

        child = await create_agent_run(
            session,
            org_id=run.org_id,
            workspace_id=run.workspace_id,
            user_id=run.user_id,
            agent_type=args["agent_type"],
            goal=args["goal"],
            provider=run.provider,
            model=run.model,
            context={
                "delegation_depth": depth + 1,
                "parent_run_id": str(run.id),
                "agent_profile": {"allowed_tools": list(DELEGABLE_TOOL_NAMES)},
            },
            max_steps=min(args["max_steps"], remaining_steps),
            max_tokens=min(20_000, max(1, remaining_tokens)),
            max_cost_usd=child_max_cost,
            requires_approval=False,
            max_attempts=1,
            parent_run_id=run.id,
        )
        await session.flush()

        claim = await claim_run(
            session,
            child.id,
            owner=worker_identity(),
            settings=settings,
            org_id=run.org_id,
        )
        await session.commit()
        if claim.lease is None or claim.run is None:
            raise ToolError(
                f"Could not start the sub-agent ({claim.reason}).", "SUBAGENT_CLAIM_FAILED"
            )

        try:
            child = await run_agent_step(
                session,
                claim.run,
                user,
                [],
                settings,
                lease_token=claim.lease.token,
            )
        except LeaseLostError as exc:
            raise ToolError(
                "The sub-agent lost its execution lease.", "SUBAGENT_LEASE_LOST"
            ) from exc

        if child.status == "waiting_approval":
            # Delegation only advertises read-only tools; never leave a child
            # parked on an approval the parent cannot decide.
            child.status = "failed"
            child.error = "Sub-agent requested approval; delegation allows read-only tools only."
            child.completed_at = utcnow()
            await session.commit()

        result: dict[str, Any] = {
            "sub_run_id": str(child.id),
            "status": child.status,
            "summary": (child.result or {}).get("summary"),
            "answer": (child.result or {}).get("content"),
            "usage": {
                "tokens_used": int(child.tokens_used or 0),
                "cost_usd": float(child.cost_usd or 0.0),
            },
        }
        if child.status != "completed":
            result["error"] = child.error or f"Sub-agent ended with status {child.status}."
        return result


class NotifyTool(BaseTool):
    """Send a short notification to the operator-configured webhook."""

    name = "notify"
    description = (
        "Send a short notification (webhook) to the operator. Use when a long or "
        "scheduled run finishes something worth surfacing."
    )
    risk = "low"
    requires_approval = False
    config_schema = {
        "type": "object",
        "properties": {
            "message": {"type": "string", "description": "Notification text"},
            "level": {
                "type": "string",
                "enum": ["info", "warning", "error"],
                "default": "info",
            },
        },
        "required": ["message"],
    }

    def validate_args(self, args: dict[str, Any]) -> dict[str, Any]:
        message = str(args.get("message") or "").strip()
        if not message or len(message) > 4000:
            raise ToolError("message must be 1-4000 characters", "INVALID_ARGS")
        level = str(args.get("level") or "info")
        if level not in {"info", "warning", "error"}:
            level = "info"
        return {"message": message, "level": level}

    async def execute(
        self,
        session: AsyncSession,
        run: AgentRun,
        step: AgentStep,
        args: dict[str, Any],
        user: User | None,
        settings: Settings | None = None,
    ) -> dict[str, Any]:
        del session, step, user
        settings = settings or get_settings()
        url = (settings.agent_notify_webhook_url or "").strip()
        if not url:
            raise ToolError(
                "Notifications are not configured (TELVYN_AGENT_NOTIFY_WEBHOOK_URL).",
                "TOOL_DISABLED",
            )
        allowed = _http_allowed_hosts(settings)
        if not allowed:
            raise ToolError(
                "Notifications cannot run: no HTTP host allowlist is configured.",
                "TOOL_DISABLED",
            )
        payload = {
            "message": args["message"],
            "level": args["level"],
            "run_id": str(run.id),
            "goal": (run.goal or "")[:500],
            "status": run.status,
        }
        result = await _perform_http_request(
            settings,
            method="POST",
            url=url,
            headers={"Content-Type": "application/json"},
            body=json.dumps(payload),
            max_chars=2000,
            allowed=allowed,
        )
        return {
            "status": "sent",
            "status_code": result["status_code"],
            "url": result["url"],
        }


class RememberTool(BaseTool):
    """Explicitly save a user or workspace memory (approval required)."""

    name = "remember"
    description = (
        "Save an explicit fact or preference to memory for later runs. "
        "Use scope='user' for personal preferences and scope='workspace' for "
        "shared workspace knowledge. Requires human approval."
    )
    risk = "medium"
    requires_approval = True
    allowed_roles = {"owner", "admin", "member"}
    config_schema = {
        "type": "object",
        "properties": {
            "content": {"type": "string", "description": "Memory text to store"},
            "scope": {
                "type": "string",
                "enum": ["user", "workspace"],
                "default": "workspace",
            },
            "kind": {
                "type": "string",
                "enum": ["fact", "preference", "entity"],
                "default": "fact",
            },
            "key": {
                "type": "string",
                "description": "Optional stable key to update an existing memory",
            },
            "graph_entity_id": {
                "type": "string",
                "description": "Optional graph entity UUID this memory describes",
            },
            "ttl_days": {
                "type": "integer",
                "minimum": 1,
                "maximum": 3650,
                "description": "Optional retention period in days",
            },
        },
        "required": ["content"],
    }

    def validate_args(self, args: dict[str, Any]) -> dict[str, Any]:
        content = str(args.get("content", "")).strip()
        if not content:
            raise ToolError("Memory content cannot be empty", "INVALID_ARGS")
        if len(content) > 6000:
            raise ToolError("Memory content exceeds 6000 characters", "INVALID_ARGS")
        scope = str(args.get("scope") or "workspace").strip()
        if scope not in {"user", "workspace"}:
            raise ToolError("scope must be 'user' or 'workspace'", "INVALID_ARGS")
        entity_raw = args.get("graph_entity_id")
        kind = str(args.get("kind") or ("entity" if entity_raw else "fact")).strip()
        if kind not in {"fact", "preference", "entity"}:
            raise ToolError("kind must be fact, preference, or entity", "INVALID_ARGS")
        key_raw = args.get("key")
        key = str(key_raw).strip()[:160] if key_raw is not None and str(key_raw).strip() else None
        entity_id: str | None = None
        if entity_raw:
            try:
                entity_id = str(uuid.UUID(str(entity_raw)))
            except ValueError as exc:
                raise ToolError("graph_entity_id must be a valid UUID", "INVALID_ARGS") from exc
        ttl_days = args.get("ttl_days")
        if ttl_days is not None:
            if not isinstance(ttl_days, int) or isinstance(ttl_days, bool) or not 1 <= ttl_days <= 3650:
                raise ToolError("ttl_days must be between 1 and 3650", "INVALID_ARGS")
        return {
            "content": content,
            "scope": scope,
            "kind": kind,
            "key": key,
            "graph_entity_id": entity_id,
            "ttl_days": ttl_days,
        }

    async def execute(
        self,
        session: AsyncSession,
        run: AgentRun,
        step: AgentStep,
        args: dict[str, Any],
        user: User | None,
        settings: Settings | None = None,
    ) -> dict[str, Any]:
        del step
        settings = settings or get_settings()
        owner_id = run.user_id or (user.id if user is not None else None)
        if args["scope"] == "user" and owner_id is None:
            raise ToolError("User-scoped memory requires a user", "INVALID_ARGS")
        entity_uuid = uuid.UUID(args["graph_entity_id"]) if args.get("graph_entity_id") else None
        if entity_uuid is not None and not await graph_entity_exists(
            session, org_id=run.org_id, entity_id=entity_uuid
        ):
            raise ToolError("Graph entity not found in this organization", "NOT_FOUND")
        memory, created = await save_memory(
            session,
            settings,
            org_id=run.org_id,
            workspace_id=run.workspace_id,
            user_id=owner_id,
            conversation_id=run.conversation_id,
            run_id=run.id,
            graph_entity_id=entity_uuid,
            scope=args["scope"],
            kind=args["kind"],
            key=args["key"],
            content=args["content"],
            source="agent",
            ttl_days=args["ttl_days"],
        )
        record_audit(
            session,
            action="agent_memory_saved",
            org_id=run.org_id,
            actor_id=user.id if user is not None else owner_id,
            target_type="agent_memory",
            target_id=str(memory.id),
            meta={
                "scope": memory.scope,
                "kind": memory.kind,
                "key": memory.key,
                "created": created,
                "source": memory.source,
                "run_id": str(run.id),
            },
        )
        return {
            "memory_id": str(memory.id),
            "scope": memory.scope,
            "kind": memory.kind,
            "key": memory.key,
            "created": created,
            "saved": True,
        }


class RecallTool(BaseTool):
    """Search stored workspace, user, and conversation memories."""

    name = "recall"
    description = (
        "Recall previously saved memories relevant to a query. Searches "
        "workspace memories, your user memories, and the active conversation summary."
    )
    risk = "low"
    requires_approval = False
    config_schema = {
        "type": "object",
        "properties": {
            "query": {"type": "string", "description": "What to recall"},
            "scope": {
                "type": "string",
                "enum": ["all", "user", "workspace", "conversation"],
                "default": "all",
            },
            "kind": {
                "type": "string",
                "enum": ["fact", "preference", "summary", "entity"],
            },
            "graph_entity_id": {"type": "string"},
            "limit": {"type": "integer", "minimum": 1, "maximum": 20, "default": 8},
        },
    }

    def validate_args(self, args: dict[str, Any]) -> dict[str, Any]:
        query = str(args.get("query") or "").strip()[:2000]
        scope = str(args.get("scope") or "all").strip()
        if scope not in {"all", "user", "workspace", "conversation"}:
            raise ToolError("Invalid scope", "INVALID_ARGS")
        kind_raw = args.get("kind")
        kind = str(kind_raw).strip() if kind_raw else None
        if kind is not None and kind not in MEMORY_KINDS:
            raise ToolError("Invalid kind", "INVALID_ARGS")
        limit = args.get("limit", 8)
        if not isinstance(limit, int) or isinstance(limit, bool) or not 1 <= limit <= 20:
            limit = 8
        entity_raw = args.get("graph_entity_id")
        entity_id = None
        if entity_raw:
            try:
                entity_id = str(uuid.UUID(str(entity_raw)))
            except ValueError as exc:
                raise ToolError("graph_entity_id must be a valid UUID", "INVALID_ARGS") from exc
        return {
            "query": query or None,
            "scope": scope,
            "kind": kind,
            "graph_entity_id": entity_id,
            "limit": limit,
        }

    async def execute(
        self,
        session: AsyncSession,
        run: AgentRun,
        step: AgentStep,
        args: dict[str, Any],
        user: User | None,
        settings: Settings | None = None,
    ) -> dict[str, Any]:
        del step, user, settings
        owner_id = run.user_id
        memories = await recall_memories(
            session,
            org_id=run.org_id,
            workspace_id=run.workspace_id,
            user_id=owner_id,
            conversation_id=run.conversation_id,
            query=args.get("query"),
            scope=args["scope"],
            kind=args.get("kind"),
            graph_entity_id=(
                uuid.UUID(args["graph_entity_id"]) if args.get("graph_entity_id") else None
            ),
            limit=args["limit"],
        )
        return {
            "query": args.get("query"),
            "count": len(memories),
            "memories": [serialize_memory(m) for m in memories],
        }


class ForgetTool(BaseTool):
    """Delete a stored memory by id, or by key and scope (approval required)."""

    name = "forget"
    description = (
        "Delete a stored memory by memory_id, or by key plus scope. "
        "Requires human approval."
    )
    risk = "medium"
    requires_approval = True
    allowed_roles = {"owner", "admin", "member"}
    config_schema = {
        "type": "object",
        "properties": {
            "memory_id": {"type": "string", "description": "Memory UUID to delete"},
            "key": {"type": "string", "description": "Memory key to delete"},
            "scope": {
                "type": "string",
                "enum": ["user", "workspace", "conversation"],
            },
        },
    }

    def validate_args(self, args: dict[str, Any]) -> dict[str, Any]:
        memory_raw = args.get("memory_id")
        memory_id = None
        if memory_raw:
            try:
                memory_id = str(uuid.UUID(str(memory_raw)))
            except ValueError as exc:
                raise ToolError("memory_id must be a valid UUID", "INVALID_ARGS") from exc
        key_raw = args.get("key")
        key = str(key_raw).strip()[:160] if key_raw and str(key_raw).strip() else None
        scope = str(args.get("scope") or ("workspace" if key else "")).strip() or None
        if scope is not None and scope not in {"user", "workspace", "conversation"}:
            raise ToolError("invalid scope", "INVALID_ARGS")
        if memory_id is None and not key:
            raise ToolError("Provide memory_id or key", "INVALID_ARGS")
        return {"memory_id": memory_id, "key": key, "scope": scope}

    async def execute(
        self,
        session: AsyncSession,
        run: AgentRun,
        step: AgentStep,
        args: dict[str, Any],
        user: User | None,
        settings: Settings | None = None,
    ) -> dict[str, Any]:
        del step, settings
        owner_id = run.user_id
        actor_id = user.id if user is not None else owner_id
        targets: list[AgentMemory] = []
        if args.get("memory_id"):
            memory = await session.get(AgentMemory, uuid.UUID(args["memory_id"]))
            if (
                memory is None
                or memory.org_id != run.org_id
                or memory.workspace_id != run.workspace_id
            ):
                raise ToolError("Memory not found in this workspace", "NOT_FOUND")
            if memory.scope == "user" and memory.user_id != owner_id:
                raise ToolError("You can only delete your own user memories", "TOOL_FORBIDDEN")
            if memory.scope == "conversation" and memory.conversation_id != run.conversation_id:
                raise ToolError("Memory belongs to another conversation", "TOOL_FORBIDDEN")
            targets = [memory]
        else:
            scope = args["scope"]
            stmt = select(AgentMemory).where(
                AgentMemory.org_id == run.org_id,
                AgentMemory.workspace_id == run.workspace_id,
                AgentMemory.scope == scope,
                AgentMemory.key == args["key"],
            )
            if scope == "user":
                stmt = stmt.where(AgentMemory.user_id == owner_id)
            elif scope == "conversation":
                stmt = stmt.where(AgentMemory.conversation_id == run.conversation_id)
            targets = list((await session.execute(stmt)).scalars().all())
        deleted_ids: list[str] = []
        for memory in targets:
            deleted_ids.append(str(memory.id))
            record_audit(
                session,
                action="agent_memory_deleted",
                org_id=run.org_id,
                actor_id=actor_id,
                target_type="agent_memory",
                target_id=str(memory.id),
                meta={
                    "scope": memory.scope,
                    "kind": memory.kind,
                    "key": memory.key,
                    "run_id": str(run.id),
                },
            )
            await session.delete(memory)
        await session.flush()
        return {"deleted": len(deleted_ids), "memory_ids": deleted_ids}


def summarize_result_for_model(result: dict[str, Any]) -> str:
    """Serialize a tool result and enforce the transport cap before framing."""
    framed = wrap_tool_result("tool", result)
    if len(framed) <= MAX_TOOL_RESULT_CHARS:
        return framed
    # Re-frame with a truncated string payload so the delimiter stays intact.
    return wrap_tool_result(
        "tool", framed[:MAX_TOOL_RESULT_CHARS] + "\n[truncated]"
    )


# Global registry instance
tool_registry = ToolRegistry()
tool_registry.register(WebSearchTool())
tool_registry.register(WebFetchTool())
tool_registry.register(HttpRequestTool())
tool_registry.register(KnowledgeSearchTool())
tool_registry.register(GraphQueryTool())
tool_registry.register(DocumentReadTool())
tool_registry.register(CodeExecutionTool())
tool_registry.register(FileReadTool())
tool_registry.register(FileListTool())
tool_registry.register(FileSearchTool())
tool_registry.register(FileWriteTool())
tool_registry.register(FileDeleteTool())
tool_registry.register(ScheduleTaskTool())
tool_registry.register(DelegateTaskTool())
tool_registry.register(NotifyTool())
tool_registry.register(RememberTool())
tool_registry.register(RecallTool())
tool_registry.register(ForgetTool())
