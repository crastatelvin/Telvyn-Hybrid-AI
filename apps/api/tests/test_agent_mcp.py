"""Tests for the minimal stdio MCP client and registry integration."""

from __future__ import annotations

import base64
import os
import sys
import uuid

import pytest

os.environ.setdefault("TELVYN_SECRET_KEY", "test-session-signing-key-that-is-long-enough-123")
os.environ.setdefault(
    "TELVYN_MASTER_KEY", base64.urlsafe_b64encode(b"m" * 32).decode("ascii")
)
os.environ.setdefault("TELVYN_ENV", "test")

from app.db import Base, create_engine, create_sessionmaker, set_session_factory  # noqa: E402
from app.models import Org  # noqa: E402
from app.services.agents.mcp import (  # noqa: E402
    McpToolAdapter,
    list_mcp_tools,
    mcp_tool_name,
    parse_server_name,
)
from app.services.agents.models import AgentTool  # noqa: E402
from app.services.agents.tools import tool_registry  # noqa: E402

FAKE_SERVER = r'''
import json
import os
import sys

TOOLS = [
    {
        "name": "echo",
        "description": "Echo text and environment",
        "inputSchema": {
            "type": "object",
            "properties": {"text": {"type": "string"}},
            "required": ["text"],
        },
    }
]

for line in sys.stdin:
    line = line.strip()
    if not line:
        continue
    message = json.loads(line)
    method = message.get("method")
    if "id" not in message:
        continue
    if method == "initialize":
        result = {
            "protocolVersion": "2024-11-05",
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "fake", "version": "1"},
        }
    elif method == "tools/list":
        result = {"tools": TOOLS}
    elif method == "tools/call":
        arguments = message.get("params", {}).get("arguments", {})
        text = "echo: " + str(arguments.get("text"))
        text += "|token=" + str(os.environ.get("DEMO_TOKEN"))
        text += "|master=" + str(os.environ.get("TELVYN_MASTER_KEY"))
        result = {"content": [{"type": "text", "text": text}], "isError": False}
    else:
        result = {}
    sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": message["id"], "result": result}) + "\n")
    sys.stdout.flush()
'''


@pytest.fixture
def fake_server(tmp_path):
    path = tmp_path / "fake_mcp_server.py"
    path.write_text(FAKE_SERVER)
    return path


def _mcp_row(org_id: uuid.UUID, server: str, command: str, args: list[str], **config) -> AgentTool:
    return AgentTool(
        org_id=org_id,
        name=server,
        label=server,
        description="Fake MCP server",
        kind="mcp",
        risk="medium",
        requires_approval=False,
        allowed_roles=[],
        config={"command": command, "args": args, **config},
        enabled=True,
    )


def test_mcp_tool_name_truncation_and_parse():
    short = mcp_tool_name("github", "create_issue")
    assert short == "mcp__github__create_issue"
    assert parse_server_name(short) == "github"

    long_name = mcp_tool_name("server", "t" * 80)
    assert len(long_name) == 64
    assert parse_server_name(long_name) == "server"

    assert parse_server_name("web_search") is None
    assert parse_server_name("mcp__only") is None


async def test_stdio_mcp_lists_and_calls_with_minimal_env(settings, fake_server):
    settings.agent_tool_secrets = {"demo_token": "s3cret"}
    row = _mcp_row(
        uuid.uuid4(),
        "fake",
        sys.executable,
        [str(fake_server)],
        env={"DEMO_TOKEN": "{demo_token}"},
    )

    tools = await list_mcp_tools(row, settings, use_cache=False)
    assert [tool["name"] for tool in tools] == ["echo"]

    adapter = McpToolAdapter(row, tools[0])
    assert adapter.name == "mcp__fake__echo"
    assert adapter.config_schema["properties"]["text"]["type"] == "string"

    result = await adapter.execute(None, None, None, {"text": "hello"}, None, settings)
    assert "echo: hello" in result["text"]
    # Configured secret resolved; the worker's own environment did not leak.
    assert "token=s3cret" in result["text"]
    assert "master=None" in result["text"]


async def test_mcp_tool_lists_enabled_server_in_registry(settings, fake_server, tmp_path):
    engine = create_engine(f"sqlite+aiosqlite:///{tmp_path}/mcp-registry.db")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    sessionmaker = create_sessionmaker(engine)
    set_session_factory(sessionmaker)
    try:
        async with sessionmaker() as session:
            org = Org(name="MCP Org", slug=f"mcp-org-{uuid.uuid4().hex[:8]}")
            session.add(org)
            await session.flush()
            row = _mcp_row(org.id, "fake", sys.executable, [str(fake_server)])
            session.add(row)
            await session.commit()
            org_id = org.id

        async with sessionmaker() as session:
            available = await tool_registry.list_available(
                session, org_id, None, None, ["owner"]
            )
            names = {tool.name for tool in available}
            assert "mcp__fake__echo" in names
            assert "mcp__fake__missing" not in names

            resolved = await tool_registry.resolve(session, org_id, "mcp__fake__echo")
            assert resolved is not None
            assert resolved.name == "mcp__fake__echo"
            assert await tool_registry.resolve(session, org_id, "mcp__fake__missing") is None
    finally:
        await engine.dispose()
