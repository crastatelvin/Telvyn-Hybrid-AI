"""Minimal stdio MCP client and agent tool adapters.

Implements the subset of the Model Context Protocol needed to execute
admin-registered ``agent_tools`` rows with ``kind="mcp"``:

* newline-delimited JSON-RPC 2.0 over a child process's stdin/stdout,
* the ``initialize`` / ``notifications/initialized`` handshake,
* ``tools/list`` and ``tools/call``.

The child receives a minimal environment (PATH, LANG, a temporary HOME, plus
explicitly configured variables), never the worker's secrets. Configured env
values may reference names in ``TELVYN_AGENT_TOOL_SECRETS`` as ``{name}``
templates so secrets are not persisted in the tool row.

Server processes are short-lived: one per listing (cached briefly) and one per
tool call. A misbehaving server is bounded by the configured tool timeout and
is always terminated.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import shutil
import signal
import tempfile
import time
from contextlib import suppress
from dataclasses import dataclass
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings, get_settings
from app.models import User
from app.services.agents.models import AgentRun, AgentStep, AgentTool
from app.services.agents.tools import BaseTool, ToolError

logger = logging.getLogger(__name__)

MAX_TOOL_NAME = 64
_TOOL_CACHE_TTL_SECONDS = 60.0
_tool_cache: dict[tuple[str, str, str], tuple[float, list[dict[str, Any]]]] = {}


class McpError(RuntimeError):
    """Raised for MCP transport or protocol failures."""


def mcp_tool_name(server_name: str, tool_name: str) -> str:
    """Composite, provider-safe tool name for one MCP server tool."""
    full = f"mcp__{server_name}__{tool_name}"
    if len(full) <= MAX_TOOL_NAME:
        return full
    digest = hashlib.sha256(full.encode("utf-8")).hexdigest()[:8]
    return f"{full[: MAX_TOOL_NAME - 9]}_{digest}"


def parse_server_name(tool_name: str) -> str | None:
    """Extract the server row name from a composite MCP tool name."""
    if not tool_name.startswith("mcp__"):
        return None
    parts = tool_name.split("__")
    if len(parts) < 3 or not parts[1]:
        return None
    return parts[1]


@dataclass(frozen=True)
class McpServerConfig:
    command: str
    args: tuple[str, ...]
    env: dict[str, str]

    @classmethod
    def from_row(cls, row: AgentTool) -> McpServerConfig:
        config = row.config if isinstance(row.config, dict) else {}
        command = str(config.get("command") or "").strip()
        if not command:
            raise McpError(f"MCP server '{row.name}' has no command configured.")
        args = config.get("args") or []
        env = config.get("env") or {}
        return cls(
            command=command,
            args=tuple(str(arg) for arg in args),
            env={str(key): str(value) for key, value in env.items()},
        )


def _child_env(config: McpServerConfig, settings: Settings) -> tuple[dict[str, str], str]:
    home = tempfile.mkdtemp(prefix="telvyn-mcp-home-")
    env = {
        "PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"),
        "HOME": home,
        "LANG": "C.UTF-8",
        "PYTHONIOENCODING": "utf-8",
    }
    secrets = settings.agent_tool_secrets or {}
    for key, value in config.env.items():
        if not key or "=" in key or "\x00" in key:
            raise McpError(f"Invalid MCP environment variable name: {key!r}")
        rendered = value
        for name, secret in secrets.items():
            rendered = rendered.replace("{" + name + "}", secret)
        env[key] = rendered
    return env, home


class StdioMcpClient:
    """One short-lived stdio MCP session with request/response correlation."""

    def __init__(self, config: McpServerConfig, settings: Settings) -> None:
        self.config = config
        self.settings = settings
        self.timeout = max(1.0, float(settings.agent_tool_timeout_seconds))
        self.process: asyncio.subprocess.Process | None = None
        self._pending: dict[int, asyncio.Future[dict[str, Any]]] = {}
        self._next_id = 0
        self._reader: asyncio.Task[None] | None = None
        self._stderr_reader: asyncio.Task[None] | None = None
        self._stderr = bytearray()
        self._home = ""

    async def __aenter__(self) -> StdioMcpClient:
        env, self._home = _child_env(self.config, self.settings)
        self.process = await asyncio.create_subprocess_exec(
            self.config.command,
            *self.config.args,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=env,
            cwd=self._home,
            start_new_session=True,
        )
        self._reader = asyncio.create_task(self._read_loop(), name="mcp-stdout")
        self._stderr_reader = asyncio.create_task(self._read_stderr(), name="mcp-stderr")
        await self.request(
            "initialize",
            {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": "telvyn", "version": "0.1"},
            },
        )
        await self.notify("notifications/initialized", {})
        return self

    async def __aexit__(self, *exc: object) -> None:
        process = self.process
        self.process = None
        if process is not None:
            if process.stdin is not None and not process.stdin.is_closing():
                process.stdin.close()
            if process.returncode is None:
                # The server is its own session leader; signal the group so
                # grandchildren do not leak.
                try:
                    os.killpg(os.getpgid(process.pid), signal.SIGTERM)
                except (ProcessLookupError, PermissionError):
                    process.terminate()
            try:
                await asyncio.wait_for(process.wait(), timeout=5)
            except TimeoutError:  # pragma: no cover - stubborn server
                try:
                    os.killpg(os.getpgid(process.pid), signal.SIGKILL)
                except (ProcessLookupError, PermissionError):
                    process.kill()
                await process.wait()
        for task in (self._reader, self._stderr_reader):
            if task is not None:
                task.cancel()
                with suppress(asyncio.CancelledError, Exception):
                    await task
        for future in self._pending.values():
            if not future.done():
                future.set_exception(McpError("MCP session closed"))
        self._pending.clear()
        if self._home:
            shutil.rmtree(self._home, ignore_errors=True)

    def _write(self, payload: dict[str, Any]) -> None:
        process = self.process
        if process is None or process.stdin is None:
            raise McpError("MCP server is not running")
        process.stdin.write((json.dumps(payload) + "\n").encode("utf-8"))

    async def _drain(self) -> None:
        process = self.process
        if process is None or process.stdin is None:
            raise McpError("MCP server is not running")
        await process.stdin.drain()

    async def notify(self, method: str, params: dict[str, Any]) -> None:
        self._write({"jsonrpc": "2.0", "method": method, "params": params})
        await self._drain()

    async def request(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        self._next_id += 1
        request_id = self._next_id
        loop = asyncio.get_running_loop()
        future: asyncio.Future[dict[str, Any]] = loop.create_future()
        self._pending[request_id] = future
        try:
            self._write(
                {"jsonrpc": "2.0", "id": request_id, "method": method, "params": params}
            )
            await self._drain()
            try:
                return await asyncio.wait_for(future, timeout=self.timeout)
            except TimeoutError as exc:
                raise McpError(f"MCP request '{method}' timed out") from exc
        finally:
            self._pending.pop(request_id, None)

    async def _read_loop(self) -> None:
        process = self.process
        assert process is not None and process.stdout is not None
        try:
            while True:
                line = await process.stdout.readline()
                if not line:
                    break
                try:
                    message = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(message, dict):
                    continue
                request_id = message.get("id")
                if request_id is None:
                    continue
                future = self._pending.get(request_id)
                if future is None or future.done():
                    continue
                if "error" in message:
                    error = message.get("error") or {}
                    future.set_exception(
                        McpError(str(error.get("message") or "MCP request failed"))
                    )
                else:
                    result = message.get("result")
                    future.set_result(result if isinstance(result, dict) else {})
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - transport failure
            logger.warning("MCP stdout reader failed: %s", exc)
        finally:
            for future in self._pending.values():
                if not future.done():
                    future.set_exception(
                        McpError(self._server_error("MCP server closed the connection"))
                    )

    async def _read_stderr(self) -> None:
        process = self.process
        assert process is not None and process.stderr is not None
        while True:
            chunk = await process.stderr.read(4096)
            if not chunk:
                return
            if len(self._stderr) < 16_384:
                self._stderr.extend(chunk[: 16_384 - len(self._stderr)])

    def _server_error(self, fallback: str) -> str:
        detail = bytes(self._stderr).decode("utf-8", errors="replace").strip()
        return f"{fallback}: {detail[-1000:]}" if detail else fallback

    async def list_tools(self) -> list[dict[str, Any]]:
        result = await self.request("tools/list", {})
        tools = result.get("tools")
        return [tool for tool in tools if isinstance(tool, dict)] if isinstance(tools, list) else []

    async def call_tool(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        return await self.request("tools/call", {"name": name, "arguments": arguments})


async def list_mcp_tools(
    row: AgentTool, settings: Settings, *, use_cache: bool = True
) -> list[dict[str, Any]]:
    """Discover a server's tools, briefly cached per row revision."""
    cache_key = (str(row.org_id), str(row.id), str(row.updated_at))
    now = time.monotonic()
    if use_cache:
        cached = _tool_cache.get(cache_key)
        if cached is not None and cached[0] > now:
            return cached[1]
    config = McpServerConfig.from_row(row)
    async with StdioMcpClient(config, settings) as client:
        tools = await client.list_tools()
    if use_cache:
        _tool_cache[cache_key] = (now + _TOOL_CACHE_TTL_SECONDS, tools)
    return tools


async def call_mcp_tool(
    row: AgentTool,
    tool_name: str,
    arguments: dict[str, Any],
    settings: Settings,
) -> dict[str, Any]:
    config = McpServerConfig.from_row(row)
    async with StdioMcpClient(config, settings) as client:
        result = await client.call_tool(tool_name, arguments)

    content = result.get("content")
    texts = []
    if isinstance(content, list):
        for item in content:
            if isinstance(item, dict) and item.get("type") == "text":
                texts.append(str(item.get("text") or ""))
    text = "\n".join(texts).strip()
    if result.get("isError"):
        raise ToolError(text or "MCP tool returned an error", "MCP_TOOL_ERROR")
    return {
        "text": text,
        "content": content[:20] if isinstance(content, list) else [],
        "structured": result.get("structuredContent"),
    }


class McpToolAdapter(BaseTool):
    """A single tool exposed by an ``agent_tools`` MCP server row."""

    def __init__(self, row: AgentTool, tool: dict[str, Any]) -> None:
        self.row = row
        self.tool = tool
        self.real_name = str(tool.get("name") or "")
        self.name = mcp_tool_name(row.name, self.real_name)
        self.description = str(tool.get("description") or row.description or self.name)
        self.risk = row.risk or "medium"
        self.requires_approval = bool(row.requires_approval)
        self.allowed_roles = set(row.allowed_roles) if row.allowed_roles else None
        self.allowed_workspaces = row.allowed_workspaces
        schema = tool.get("inputSchema")
        self.config_schema = schema if isinstance(schema, dict) else None

    def validate_args(self, args: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(args, dict):
            raise ToolError("Tool arguments must be a JSON object", "INVALID_ARGS")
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
        return await call_mcp_tool(self.row, self.real_name, args, settings)


def validate_mcp_config(config: dict[str, Any] | None) -> dict[str, Any]:
    """Validate and normalize the executor config for an MCP tool row."""
    if not isinstance(config, dict):
        raise ToolError("MCP tools require a config object with a command.", "TOOL_MISCONFIGURED")
    command = str(config.get("command") or "").strip()
    if not command:
        raise ToolError("MCP config.command is required.", "TOOL_MISCONFIGURED")
    if "\x00" in command:
        raise ToolError("Invalid MCP command.", "TOOL_MISCONFIGURED")
    args = config.get("args") or []
    if not isinstance(args, list) or any(not isinstance(arg, str) for arg in args):
        raise ToolError("MCP config.args must be a list of strings.", "TOOL_MISCONFIGURED")
    env = config.get("env") or {}
    if not isinstance(env, dict):
        raise ToolError("MCP config.env must be an object.", "TOOL_MISCONFIGURED")
    normalized_env = {}
    for key, value in env.items():
        name = str(key)
        if not name or "=" in name or "\x00" in name:
            raise ToolError(f"Invalid MCP environment name: {name!r}", "TOOL_MISCONFIGURED")
        normalized_env[name] = str(value)
    return {"command": command, "args": [str(arg) for arg in args], "env": normalized_env}
