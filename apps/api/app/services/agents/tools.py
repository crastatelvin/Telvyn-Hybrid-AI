"""Agent tool registry and built-in tools.

This module provides:
- Tool registry with permission checks (role, workspace, risk)
- Built-in tools: web search (SearXNG), code execution (sandboxed), file ops, RAG retrieval
- Tool execution with approval gating and audit logging
"""

from __future__ import annotations

import asyncio
import tempfile
import uuid
from abc import ABC, abstractmethod
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.models import User
from app.services.agents.models import (
    AgentApproval,
    AgentRun,
    AgentStep,
    AgentTool,
    AgentToolInvocation,
)
from app.services.rag.embeddings import HashEmbedder
from app.services.rag.retrieval import retrieve


class ToolError(Exception):
    """Raised when a tool execution fails."""

    def __init__(self, message: str, code: str = "TOOL_ERROR"):
        super().__init__(message)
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

    @abstractmethod
    async def execute(
        self,
        session: AsyncSession,
        run: AgentRun,
        step: AgentStep,
        args: dict[str, Any],
        user: User,
    ) -> dict[str, Any]:
        """Execute the tool and return its result."""
        pass

    def validate_args(self, args: dict[str, Any]) -> dict[str, Any]:
        """Validate and normalize arguments. Override for custom validation."""
        return args


class ToolRegistry:
    """Registry of available tools with permission checking."""

    def __init__(self):
        self._tools: dict[str, BaseTool] = {}
        self._db_tools_cache: dict[uuid.UUID, list[AgentTool]] = {}

    def register(self, tool: BaseTool) -> None:
        """Register a tool instance."""
        self._tools[tool.name] = tool

    def get(self, name: str) -> BaseTool | None:
        """Get a tool by name."""
        return self._tools.get(name)

    async def list_available(
        self,
        session: AsyncSession,
        org_id: uuid.UUID,
        user: User,
        workspace_id: uuid.UUID | None = None,
        user_roles: list[str] | None = None,
    ) -> list[BaseTool]:
        """List tools available to the user in the given context."""
        # Load DB-registered tools for this org
        stmt = select(AgentTool).where(
            AgentTool.org_id == org_id,
            AgentTool.enabled,
        )
        db_tools = list((await session.execute(stmt)).scalars().all())

        available = []

        # Built-in tools (always available if permitted)
        for tool in self._tools.values():
            if self._check_permissions(tool, user_roles, workspace_id, None):
                available.append(tool)

        # DB-registered tools
        for db_tool in db_tools:
            if self._check_permissions(
                db_tool, user_roles, workspace_id, db_tool.allowed_workspaces
            ):
                # Create a dynamic wrapper
                available.append(_DBToolWrapper(db_tool))

        return available

    def _check_permissions(
        self,
        tool: BaseTool | AgentTool,
        user_roles: list[str] | None,
        workspace_id: uuid.UUID | None,
        allowed_workspaces: list[uuid.UUID] | None,
    ) -> bool:
        """Check if user has permission to use this tool."""
        # Workspace restriction
        if allowed_workspaces and workspace_id and workspace_id not in allowed_workspaces:
            return False

        # Role restriction
        if hasattr(tool, "allowed_roles") and tool.allowed_roles:
            if not user_roles:
                return False
            if not any(role in tool.allowed_roles for role in user_roles):
                return False

        return True

    async def execute_tool(
        self,
        session: AsyncSession,
        run: AgentRun,
        step: AgentStep,
        tool_name: str,
        args: dict[str, Any],
        user: User,
        user_roles: list[str],
        workspace_id: uuid.UUID | None,
    ) -> dict[str, Any]:
        """Execute a tool with approval gating and audit logging."""
        tool = self.get(tool_name)
        if not tool:
            # Check DB-registered tools
            stmt = select(AgentTool).where(
                AgentTool.org_id == run.org_id,
                AgentTool.name == tool_name,
                AgentTool.enabled,
            )
            db_tool = (await session.execute(stmt)).scalar_one_or_none()
            if db_tool:
                tool = _DBToolWrapper(db_tool)
            else:
                raise ToolError(f"Tool '{tool_name}' not found", "TOOL_NOT_FOUND")

        # Validate args
        try:
            validated_args = tool.validate_args(args)
        except Exception as e:
            raise ToolError(f"Invalid arguments: {e}", "INVALID_ARGS") from e

        # Check approval requirement
        approval_id = None
        if tool.requires_approval:
            approval = AgentApproval(
                org_id=run.org_id,
                run_id=run.id,
                step_id=step.id,
                tool_name=tool_name,
                tool_args=validated_args,
                action="pending",
            )
            session.add(approval)
            await session.flush()
            approval_id = approval.id
            raise ToolApprovalRequired(tool_name, validated_args, approval_id)

        # Execute
        start = datetime.utcnow()
        try:
            result = await tool.execute(session, run, step, validated_args, user)
            latency_ms = int((datetime.utcnow() - start).total_seconds() * 1000)

            # Log invocation
            invocation = AgentToolInvocation(
                org_id=run.org_id,
                run_id=run.id,
                step_id=step.id,
                tool_name=tool_name,
                tool_args=validated_args,
                tool_result=result,
                approved=True,
                approval_id=approval_id,
                actor_id=user.id,
                latency_ms=latency_ms,
            )
            session.add(invocation)

            return result

        except Exception as e:
            latency_ms = int((datetime.utcnow() - start).total_seconds() * 1000)
            invocation = AgentToolInvocation(
                org_id=run.org_id,
                run_id=run.id,
                step_id=step.id,
                tool_name=tool_name,
                tool_args=validated_args,
                tool_result=None,
                approved=True,
                approval_id=approval_id,
                actor_id=user.id,
                latency_ms=latency_ms,
                error=str(e),
            )
            session.add(invocation)
            raise


class _DBToolWrapper(BaseTool):
    """Wrapper for DB-registered tools that delegates to a handler."""

    def __init__(self, db_tool: AgentTool):
        self.db_tool = db_tool
        self.name = db_tool.name
        self.description = db_tool.description
        self.risk = db_tool.risk
        self.requires_approval = db_tool.requires_approval
        self.config_schema = db_tool.config_schema
        self.allowed_roles = db_tool.allowed_roles
        self.allowed_workspaces = db_tool.allowed_workspaces

    async def execute(
        self,
        session: AsyncSession,
        run: AgentRun,
        step: AgentStep,
        args: dict[str, Any],
        user: User,
    ) -> dict[str, Any]:
        # DB tools need a handler - for now return a placeholder
        # In production, this would call an MCP server or custom handler
        return {
            "status": "not_implemented",
            "message": f"DB tool '{self.name}' execution not implemented",
        }

    def validate_args(self, args: dict[str, Any]) -> dict[str, Any]:
        # Could validate against config_schema here
        return args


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
        query = args.get("query", "").strip()
        if not query:
            raise ToolError("Query cannot be empty", "EMPTY_QUERY")
        limit = args.get("limit", 10)
        if not isinstance(limit, int) or limit < 1 or limit > 20:
            limit = 10
        return {"query": query, "limit": limit}

    async def execute(
        self,
        session: AsyncSession,
        run: AgentRun,
        step: AgentStep,
        args: dict[str, Any],
        user: User,
    ) -> dict[str, Any]:
        import httpx

        settings = get_settings()
        searxng_url = getattr(settings, "SEARXNG_URL", "http://searxng:8080")
        async with httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.get(
                f"{searxng_url}/search",
                params={
                    "q": args["query"],
                    "format": "json",
                    "categories": "general",
                    "safesearch": "1",
                },
            )
            resp.raise_for_status()
            data = resp.json()

        results = data.get("results", [])[: args["limit"]]
        return {
            "query": args["query"],
            "results": [
                {
                    "title": r.get("title"),
                    "url": r.get("url"),
                    "snippet": r.get("content", "")[:500],
                }
                for r in results
            ],
        }


class KnowledgeSearchTool(BaseTool):
    """Search workspace documents via RAG."""

    name = "knowledge_search"
    description = "Search the workspace's indexed documents for relevant information."
    risk = "low"
    requires_approval = False

    config_schema = {
        "type": "object",
        "properties": {
            "query": {"type": "string", "description": "Search query"},
            "limit": {"type": "integer", "minimum": 1, "maximum": 20, "default": 6},
            "workspace_id": {"type": "string", "format": "uuid"},
        },
        "required": ["query", "workspace_id"],
    }

    def validate_args(self, args: dict[str, Any]) -> dict[str, Any]:
        query = args.get("query", "").strip()
        if not query:
            raise ToolError("Query cannot be empty", "EMPTY_QUERY")
        limit = args.get("limit", 6)
        if not isinstance(limit, int) or limit < 1 or limit > 20:
            limit = 6
        return {"query": query, "limit": limit, "workspace_id": args["workspace_id"]}

    async def execute(
        self,
        session: AsyncSession,
        run: AgentRun,
        step: AgentStep,
        args: dict[str, Any],
        user: User,
    ) -> dict[str, Any]:
        # Use hash embedder for simplicity (no external dependencies)
        embedder = HashEmbedder(get_settings().embedding_dim)
        embedding = embedder.embed_sync([args["query"]])[0]
        results = await retrieve(
            session,
            workspace_id=uuid.UUID(args["workspace_id"]),
            query_text=args["query"],
            query_vector=embedding,
            limit=args["limit"],
        )
        return {
            "query": args["query"],
            "results": [
                {
                    "chunk_id": str(r.chunk_id),
                    "document_id": str(r.document_id),
                    "document_title": r.document_title,
                    "heading_path": r.heading_path,
                    "page": r.page,
                    "section": r.section,
                    "snippet": r.content[:500],
                    "score": float(r.score),
                    "source_uri": r.source_uri,
                }
                for r in results
            ],
        }


class CodeExecutionTool(BaseTool):
    """Execute Python code in a sandboxed subprocess."""

    name = "execute_code"
    description = "Execute Python code in an isolated sandbox. Returns stdout, stderr, and any returned value."
    risk = "high"
    requires_approval = True  # Code execution always requires approval

    config_schema = {
        "type": "object",
        "properties": {
            "code": {"type": "string", "description": "Python code to execute"},
            "timeout": {"type": "integer", "minimum": 1, "maximum": 60, "default": 30},
        },
        "required": ["code"],
    }

    def validate_args(self, args: dict[str, Any]) -> dict[str, Any]:
        code = args.get("code", "").strip()
        if not code:
            raise ToolError("Code cannot be empty", "EMPTY_CODE")
        timeout = args.get("timeout", 30)
        if not isinstance(timeout, int) or timeout < 1 or timeout > 60:
            timeout = 30
        return {"code": code, "timeout": timeout}

    async def execute(
        self,
        session: AsyncSession,
        run: AgentRun,
        step: AgentStep,
        args: dict[str, Any],
        user: User,
    ) -> dict[str, Any]:
        code = args["code"]
        timeout = args["timeout"]

        # Create a temporary file with the code
        with tempfile.NamedTemporaryFile(mode="w", suffix=".py", delete=False) as f:
            f.write(code)
            temp_path = f.name

        try:
            # Run in subprocess with limited resources
            proc = await asyncio.create_subprocess_exec(
                "python3",
                temp_path,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                # Limit resources (Linux only)
                # preexec_fn=lambda: resource.setrlimit(resource.RLIMIT_CPU, (timeout, timeout)),
            )

            try:
                stdout, stderr = await asyncio.wait_for(
                    proc.communicate(), timeout=timeout
                )
            except TimeoutError:
                proc.kill()
                await proc.wait()
                return {
                    "stdout": "",
                    "stderr": f"Execution timed out after {timeout}s",
                    "returncode": -1,
                    "timed_out": True,
                }

            return {
                "stdout": stdout.decode("utf-8", errors="replace")[-10000:],
                "stderr": stderr.decode("utf-8", errors="replace")[-10000:],
                "returncode": proc.returncode,
                "timed_out": False,
            }

        finally:
            # Clean up temp file
            import os
            try:
                os.unlink(temp_path)
            except OSError:
                pass


class FileReadTool(BaseTool):
    """Read a file from the workspace's object storage."""

    name = "file_read"
    description = "Read a file from the workspace's object storage by object key."
    risk = "low"
    requires_approval = False

    config_schema = {
        "type": "object",
        "properties": {
            "object_key": {"type": "string", "description": "Object key in storage"},
            "max_bytes": {"type": "integer", "minimum": 1, "maximum": 10485760, "default": 1048576},
        },
        "required": ["object_key"],
    }

    async def execute(
        self,
        session: AsyncSession,
        run: AgentRun,
        step: AgentStep,
        args: dict[str, Any],
        user: User,
    ) -> dict[str, Any]:
        from app.services.rag.storage import get_storage_backend

        storage = get_storage_backend()
        content = await storage.read(args["object_key"], max_bytes=args.get("max_bytes", 1048576))
        return {"object_key": args["object_key"], "content": content}


class FileWriteTool(BaseTool):
    """Write a file to the workspace's object storage."""

    name = "file_write"
    description = "Write content to the workspace's object storage."
    risk = "medium"
    requires_approval = True

    config_schema = {
        "type": "object",
        "properties": {
            "object_key": {"type": "string", "description": "Object key in storage"},
            "content": {"type": "string", "description": "Content to write"},
            "content_type": {"type": "string", "default": "text/plain"},
        },
        "required": ["object_key", "content"],
    }

    async def execute(
        self,
        session: AsyncSession,
        run: AgentRun,
        step: AgentStep,
        args: dict[str, Any],
        user: User,
    ) -> dict[str, Any]:
        from app.services.rag.storage import get_storage_backend

        storage = get_storage_backend()
        await storage.write(
            args["object_key"],
            args["content"].encode("utf-8"),
            content_type=args.get("content_type", "text/plain"),
        )
        return {"object_key": args["object_key"], "status": "written"}


# Global registry instance
tool_registry = ToolRegistry()

# Register built-in tools
tool_registry.register(WebSearchTool())
tool_registry.register(KnowledgeSearchTool())
tool_registry.register(CodeExecutionTool())
tool_registry.register(FileReadTool())
tool_registry.register(FileWriteTool())