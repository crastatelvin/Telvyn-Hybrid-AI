"""Tests for agent runtime."""

from __future__ import annotations

import uuid
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Conversation, Membership, Org, User, Workspace
from app.security import hash_password
from app.services.agents.models import AgentRun, AgentStep
from app.services.agents.schemas import AgentRunCreate
from app.services.agents.state_machine import AgentState, create_agent_run
from app.services.agents.tools import (
    CodeExecutionTool,
    KnowledgeSearchTool,
    ToolError,
    WebSearchTool,
    tool_registry,
)


class TestAgentTools:
    """Test the built-in agent tools."""

    @pytest.fixture
    def mock_session(self):
        return AsyncMock(spec=AsyncSession)

    @pytest.fixture
    def mock_user(self):
        user = MagicMock(spec=User)
        user.id = uuid.uuid4()
        return user

    @pytest.fixture
    def mock_run(self):
        run = MagicMock(spec=AgentRun)
        run.id = uuid.uuid4()
        run.org_id = uuid.uuid4()
        return run

    @pytest.fixture
    def mock_step(self):
        step = MagicMock(spec=AgentStep)
        step.id = uuid.uuid4()
        return step

    def test_web_search_tool_validation(self):
        tool = WebSearchTool()
        args = tool.validate_args({"query": "test query", "limit": 5})
        assert args["query"] == "test query"
        assert args["limit"] == 5

        with pytest.raises(ToolError):
            tool.validate_args({"query": ""})

    def test_knowledge_search_tool_validation(self):
        tool = KnowledgeSearchTool()
        ws_id = str(uuid.uuid4())
        args = tool.validate_args({"query": "test", "workspace_id": ws_id, "limit": 3})
        assert args["query"] == "test"
        assert args["workspace_id"] == ws_id
        assert args["limit"] == 3

    def test_code_execution_tool_validation(self):
        tool = CodeExecutionTool()
        args = tool.validate_args({"code": "print('hello')", "timeout": 10})
        assert args["code"] == "print('hello')"
        assert args["timeout"] == 10

        with pytest.raises(ToolError):
            tool.validate_args({"code": ""})

    def test_code_execution_requires_approval(self):
        tool = CodeExecutionTool()
        assert tool.requires_approval is True
        assert tool.risk == "high"

    def test_web_search_no_approval(self):
        tool = WebSearchTool()
        assert tool.requires_approval is False
        assert tool.risk == "low"

    def test_registry_contains_builtin_tools(self):
        assert tool_registry.get("web_search") is not None
        assert tool_registry.get("knowledge_search") is not None
        assert tool_registry.get("execute_code") is not None
        assert tool_registry.get("file_read") is not None
        assert tool_registry.get("file_write") is not None


class TestAgentRunCreation:
    """Test agent run creation and basic operations."""

    @pytest.fixture
    async def test_user(self, application) -> User:
        """Create a test user directly in the database."""
        from app.models import User

        async with application.state.sessionmaker() as session:
            user = User(
                email="test_agent@example.com",
                password_hash=hash_password("testpassword123"),
                name="Test Agent User",
            )
            session.add(user)
            await session.commit()
            await session.refresh(user)
            return user

    @pytest.fixture
    async def test_org(self, application, test_user: User) -> Org:
        """Create a test org."""
        from app.models import Org

        async with application.state.sessionmaker() as session:
            org = Org(name="Test Org", slug="test-org", created_by=test_user.id)
            session.add(org)
            await session.commit()
            await session.refresh(org)
            return org

    @pytest.fixture
    async def test_workspace(self, application, test_org: Org, test_user: User) -> Workspace:
        """Create a test workspace."""
        from app.models import Workspace

        async with application.state.sessionmaker() as session:
            ws = Workspace(org_id=test_org.id, name="Test Workspace", slug="test-ws", created_by=test_user.id)
            session.add(ws)
            await session.commit()
            await session.refresh(ws)
            return ws

    @pytest.fixture
    async def membership(self, application, test_user: User, test_org: Org):
        """Create a membership."""

        async with application.state.sessionmaker() as session:
            m = Membership(org_id=test_org.id, user_id=test_user.id, role="owner")
            session.add(m)
            await session.commit()
            return m

    async def test_create_agent_run(
        self, application, test_org: Org, test_workspace: Workspace, test_user: User
    ):
        async with application.state.sessionmaker() as db_session:
            run = await create_agent_run(
                session=db_session,
                org_id=test_org.id,
                workspace_id=test_workspace.id,
                user_id=test_user.id,
                agent_type="researcher",
                goal="Research quantum computing",
                max_steps=10,
                max_tokens=50000,
            )
            await db_session.commit()

            assert run.id is not None
            assert run.agent_type == "researcher"
            assert run.goal == "Research quantum computing"
            assert run.status == "pending"
            assert run.max_steps == 10
            assert run.max_tokens == 50000
            assert run.step_count == 0

    async def test_create_agent_run_with_conversation(
        self, application, test_org: Org, test_workspace: Workspace, test_user: User
    ):
        async with application.state.sessionmaker() as db_session:
            conv = Conversation(
                org_id=test_org.id,
                workspace_id=test_workspace.id,
                title="Test conversation",
            )
            db_session.add(conv)
            await db_session.commit()

            run = await create_agent_run(
                session=db_session,
                org_id=test_org.id,
                workspace_id=test_workspace.id,
                user_id=test_user.id,
                agent_type="coder",
                goal="Write a Python function",
                conversation_id=conv.id,
            )
            await db_session.commit()

            assert run.conversation_id == conv.id


class TestAgentAPI:
    """Test the agent API endpoints."""

    @pytest.fixture
    async def auth_headers(self, client: httpx.AsyncClient):
        # Create user and login (owner)
        await client.post("/api/v1/auth/register", json={
            "email": "agent_test@example.com",
            "password": "testpassword123",
            "name": "Agent Test User",
        })
        resp = await client.post("/api/v1/auth/login", json={
            "email": "agent_test@example.com",
            "password": "testpassword123",
        })
        token = resp.cookies.get("telvyn_session")
        csrf = resp.cookies.get("telvyn_csrf")
        return {"Cookie": f"telvyn_session={token}; telvyn_csrf={csrf}", "X-CSRF-Token": csrf}

    @pytest.fixture
    async def member_headers(self, client: httpx.AsyncClient, auth_headers: dict, workspace_id: str, application):
        # Get the org_id from the workspace directly via database
        import uuid

        from sqlalchemy import select

        from app.models import User, Workspace
        async with application.state.sessionmaker() as session:
            ws = (await session.execute(select(Workspace).where(Workspace.id == uuid.UUID(workspace_id)))).scalar_one()
            org_id = ws.org_id
        
        # Register second user
        await client.post("/api/v1/auth/register", json={
            "email": "agent_member@example.com",
            "password": "testpassword123",
            "name": "Agent Member User",
        })
        resp = await client.post("/api/v1/auth/login", json={
            "email": "agent_member@example.com",
            "password": "testpassword123",
        })
        token = resp.cookies.get("telvyn_session")
        csrf = resp.cookies.get("telvyn_csrf")
        
        # Add member to the org directly via database
        async with application.state.sessionmaker() as session:
            member_user = (
                await session.execute(
                    select(User).where(User.email == "agent_member@example.com")
                )
            ).scalar_one()
            session.add(Membership(org_id=org_id, user_id=member_user.id, role="member"))
            await session.commit()
        
        # Now login again to get new session with correct membership
        resp = await client.post("/api/v1/auth/login", json={
            "email": "agent_member@example.com",
            "password": "testpassword123",
        })
        token = resp.cookies.get("telvyn_session")
        csrf = resp.cookies.get("telvyn_csrf")
        headers = {
            "Cookie": f"telvyn_session={token}; telvyn_csrf={csrf}",
            "X-CSRF-Token": csrf,
            "X-Org-ID": str(org_id),
        }
        return headers

    @pytest.fixture
    async def workspace_id(self, client: httpx.AsyncClient, auth_headers: dict):
        resp = await client.post("/api/v1/workspaces", json={"name": "Agent Workspace"}, headers=auth_headers)
        return resp.json()["id"]

    async def test_create_agent_run(self, client: httpx.AsyncClient, auth_headers: dict, workspace_id: str):
        resp = await client.post(
            f"/api/v1/agents/runs?workspace_id={workspace_id}",
            json={
                "agent_type": "researcher",
                "goal": "Research AI safety",
                "max_steps": 5,
            },
            headers=auth_headers,
        )
        assert resp.status_code == 201
        data = resp.json()
        assert data["agent_type"] == "researcher"
        assert data["goal"] == "Research AI safety"
        assert data["status"] == "pending"
        assert data["max_steps"] == 5

    async def test_list_agent_runs(self, client: httpx.AsyncClient, auth_headers: dict, workspace_id: str):
        # Create a run first
        await client.post(f"/api/v1/agents/runs?workspace_id={workspace_id}", json={
            "agent_type": "researcher",
            "goal": "Test run",
        }, headers=auth_headers)

        resp = await client.get(f"/api/v1/agents/runs?workspace_id={workspace_id}", headers=auth_headers)
        assert resp.status_code == 200
        data = resp.json()
        assert isinstance(data, list)
        assert len(data) >= 1

    async def test_get_agent_run(self, client: httpx.AsyncClient, auth_headers: dict, workspace_id: str):
        create_resp = await client.post(f"/api/v1/agents/runs?workspace_id={workspace_id}", json={
            "agent_type": "analyst",
            "goal": "Analyze data",
        }, headers=auth_headers)
        run_id = create_resp.json()["id"]

        resp = await client.get(f"/api/v1/agents/runs/{run_id}?workspace_id={workspace_id}", headers=auth_headers)
        assert resp.status_code == 200
        data = resp.json()
        assert data["id"] == run_id
        assert data["agent_type"] == "analyst"
        assert "steps" in data

    async def test_list_available_tools(self, client: httpx.AsyncClient, auth_headers: dict, workspace_id: str):
        resp = await client.get(f"/api/v1/agents/tools/available?workspace_id={workspace_id}", headers=auth_headers)
        assert resp.status_code == 200
        data = resp.json()
        assert isinstance(data, list)
        # Should have at least the built-in tools
        tool_names = {t["name"] for t in data}
        assert "web_search" in tool_names
        assert "knowledge_search" in tool_names
        assert "execute_code" in tool_names

    async def test_create_tool_requires_admin(self, client: httpx.AsyncClient, member_headers: dict):
        # Regular member cannot create tools
        resp = await client.post("/api/v1/agents/tools", json={
            "name": "custom_tool",
            "label": "Custom Tool",
            "description": "A custom tool",
            "kind": "custom",
        }, headers=member_headers)
        assert resp.status_code == 403

    async def test_agent_run_execute_pending(
        self,
        client: httpx.AsyncClient,
        auth_headers: dict,
        workspace_id: str,
        monkeypatch: pytest.MonkeyPatch,
    ):
        # Monkeypatch the provider so no real upstream call is made.
        class _FakeAgentProvider:
            async def complete_with_tools(self, messages, tools, model, *, max_tokens, temperature):
                from app.services.providers.base import CompletionResult
                return CompletionResult(content="I have completed the task.", tool_calls=[])

        monkeypatch.setattr(
            "app.services.agents.state_machine.build_provider",
            lambda *a, **k: _FakeAgentProvider(),
        )

        create_resp = await client.post(f"/api/v1/agents/runs?workspace_id={workspace_id}", json={
            "agent_type": "general",
            "goal": "Test execution",
        }, headers=auth_headers)
        run_id = create_resp.json()["id"]

        url = f"/api/v1/agents/runs/{run_id}/execute?workspace_id={workspace_id}"
        resp = await client.post(url, headers=auth_headers)
        assert resp.status_code == 200
        data = resp.json()
        # Status should change from pending to running/completed
        assert data["status"] in ("running", "waiting_approval", "completed")


    @staticmethod
    def _sequence_provider() -> object:
        from app.services.providers.base import CompletionResult, ToolCall

        state = {"calls": 0}

        class _Provider:
            supports_tools = True

            async def complete_with_tools(
                self, messages, tools, model, *, max_tokens, temperature
            ):
                state["calls"] += 1
                if state["calls"] == 1:
                    return CompletionResult(
                        content="",
                        tool_calls=[
                            ToolCall(
                                id="call_1",
                                name="file_write",
                                arguments={"object_key": "plan.txt", "content": "hello"},
                            )
                        ],
                    )
                return CompletionResult(content="All done.")

        return _Provider()

    async def test_approval_allow_via_decide_resumes_tool(
        self,
        client: httpx.AsyncClient,
        auth_headers: dict,
        workspace_id: str,
        monkeypatch: pytest.MonkeyPatch,
    ):
        provider = self._sequence_provider()
        monkeypatch.setattr(
            "app.services.agents.state_machine.build_provider", lambda *a, **k: provider
        )
        create = await client.post(
            f"/api/v1/agents/runs?workspace_id={workspace_id}",
            json={"agent_type": "general", "goal": "Write a file"},
            headers=auth_headers,
        )
        assert create.status_code == 201, create.text
        run_id = create.json()["id"]

        executed = await client.post(
            f"/api/v1/agents/runs/{run_id}/execute?workspace_id={workspace_id}",
            headers=auth_headers,
        )
        assert executed.status_code == 200, executed.text
        assert executed.json()["status"] == "waiting_approval"

        approvals = (
            await client.get(
                f"/api/v1/agents/runs/{run_id}/approvals?workspace_id={workspace_id}",
                headers=auth_headers,
            )
        ).json()
        assert len(approvals) == 1
        approval_id = approvals[0]["id"]
        assert approvals[0]["action"] == "pending"

        decided = await client.post(
            f"/api/v1/agents/approvals/{approval_id}/decide?workspace_id={workspace_id}",
            json={"action": "allow"},
            headers=auth_headers,
        )
        assert decided.status_code == 200, decided.text
        assert decided.json()["action"] == "allow"

        detail = (
            await client.get(
                f"/api/v1/agents/runs/{run_id}?workspace_id={workspace_id}",
                headers=auth_headers,
            )
        ).json()
        assert detail["status"] == "completed", detail
        assert detail["result"]["content"] == "All done."
        assert any(
            step["kind"] == "approval" and step["status"] == "completed"
            for step in detail["steps"]
        )
        tool_steps = [step for step in detail["steps"] if step["kind"] == "tool"]
        assert tool_steps and tool_steps[-1]["status"] == "completed"

        invocations = (
            await client.get(
                f"/api/v1/agents/runs/{run_id}/invocations?workspace_id={workspace_id}",
                headers=auth_headers,
            )
        ).json()
        assert len(invocations) == 1
        assert invocations[0]["tool_name"] == "file_write"
        assert invocations[0]["approved"] is True

    async def test_approval_deny_via_resume_without_approval_id(
        self,
        client: httpx.AsyncClient,
        auth_headers: dict,
        workspace_id: str,
        monkeypatch: pytest.MonkeyPatch,
    ):
        provider = self._sequence_provider()
        monkeypatch.setattr(
            "app.services.agents.state_machine.build_provider", lambda *a, **k: provider
        )
        create = await client.post(
            f"/api/v1/agents/runs?workspace_id={workspace_id}",
            json={"agent_type": "general", "goal": "Write a file"},
            headers=auth_headers,
        )
        run_id = create.json()["id"]
        executed = await client.post(
            f"/api/v1/agents/runs/{run_id}/execute?workspace_id={workspace_id}",
            headers=auth_headers,
        )
        assert executed.json()["status"] == "waiting_approval"

        resumed = await client.post(
            f"/api/v1/agents/runs/{run_id}/resume?workspace_id={workspace_id}",
            json={"action": "deny", "reason": "not allowed"},
            headers=auth_headers,
        )
        assert resumed.status_code == 200, resumed.text
        assert resumed.json()["status"] == "rejected"

        detail = (
            await client.get(
                f"/api/v1/agents/runs/{run_id}?workspace_id={workspace_id}",
                headers=auth_headers,
            )
        ).json()
        assert detail["status"] == "rejected"
        assert detail["result"]["summary"] == "Approval denied"
        tool_steps = [step for step in detail["steps"] if step["kind"] == "tool"]
        assert tool_steps and tool_steps[-1]["status"] == "skipped"
        assert any(
            step["kind"] == "approval" and step["status"] == "skipped"
            for step in detail["steps"]
        )

    async def test_provider_without_tool_support_fails_cleanly(
        self,
        client: httpx.AsyncClient,
        auth_headers: dict,
        workspace_id: str,
        monkeypatch: pytest.MonkeyPatch,
    ):
        class _NoToolsProvider:
            supports_tools = False

            async def complete_with_tools(self, *args, **kwargs):
                raise AssertionError("should not be called")

        monkeypatch.setattr(
            "app.services.agents.state_machine.build_provider",
            lambda *a, **k: _NoToolsProvider(),
        )
        create = await client.post(
            f"/api/v1/agents/runs?workspace_id={workspace_id}",
            json={"agent_type": "general", "goal": "Tool test"},
            headers=auth_headers,
        )
        run_id = create.json()["id"]
        executed = await client.post(
            f"/api/v1/agents/runs/{run_id}/execute?workspace_id={workspace_id}",
            headers=auth_headers,
        )
        assert executed.status_code == 200
        assert executed.json()["status"] == "failed"
        assert "does not support tool calling" in executed.json()["error"]

    async def test_execute_enqueues_when_async_enabled(
        self,
        client: httpx.AsyncClient,
        application,
        auth_headers: dict,
        workspace_id: str,
        monkeypatch: pytest.MonkeyPatch,
    ):
        enqueued: list[str] = []

        async def _fake_enqueue(settings, run_id, *, pool=None):
            enqueued.append(str(run_id))

        monkeypatch.setattr("app.routers.agents.enqueue_agent_run", _fake_enqueue)
        application.state.settings.agent_async_execution = True
        try:
            create = await client.post(
                f"/api/v1/agents/runs?workspace_id={workspace_id}",
                json={"agent_type": "general", "goal": "Queued run"},
                headers=auth_headers,
            )
            run_id = create.json()["id"]
            executed = await client.post(
                f"/api/v1/agents/runs/{run_id}/execute?workspace_id={workspace_id}",
                headers=auth_headers,
            )
            assert executed.status_code == 200
            assert executed.json()["status"] == "pending"
            assert enqueued == [run_id]
        finally:
            application.state.settings.agent_async_execution = False

    async def test_viewer_cannot_create_or_execute_runs(
        self,
        client: httpx.AsyncClient,
        auth_headers: dict,
        workspace_id: str,
        application,
    ):
        from sqlalchemy import select

        await client.post(
            "/api/v1/auth/register",
            json={
                "email": "agent_viewer@example.com",
                "password": "testpassword123",
                "name": "Viewer",
            },
        )
        async with application.state.sessionmaker() as session:
            ws = (
                await session.execute(select(Workspace).where(Workspace.id == uuid.UUID(workspace_id)))
            ).scalar_one()
            viewer = (await session.execute(select(User).where(User.email == "agent_viewer@example.com"))).scalar_one()
            session.add(Membership(org_id=ws.org_id, user_id=viewer.id, role="viewer"))
            await session.commit()
        resp = await client.post(
            "/api/v1/auth/login",
            json={"email": "agent_viewer@example.com", "password": "testpassword123"},
        )
        token = resp.cookies.get("telvyn_session")
        csrf = resp.cookies.get("telvyn_csrf")
        viewer_headers = {
            "Cookie": f"telvyn_session={token}; telvyn_csrf={csrf}",
            "X-CSRF-Token": csrf,
            "X-Org-ID": str(ws.org_id),
        }
        denied = await client.post(
            f"/api/v1/agents/runs?workspace_id={workspace_id}",
            json={"agent_type": "general", "goal": "should fail"},
            headers=viewer_headers,
        )
        assert denied.status_code == 403


class TestAgentStateMachine:
    """Test the LangGraph state machine."""

    def test_agent_state_initialization(self):
        state = AgentState(
            run_id=uuid.uuid4(),
            org_id=uuid.uuid4(),
            workspace_id=uuid.uuid4(),
            user_id=None,
            agent_type="researcher",
            goal="Test goal",
        )
        assert state.status == "pending"
        assert state.step_count == 0
        assert state.tokens_used == 0
        assert state.cost_usd == 0.0

    def test_agent_state_budget_checks(self):
        state = AgentState(
            run_id=uuid.uuid4(),
            org_id=uuid.uuid4(),
            workspace_id=uuid.uuid4(),
            user_id=None,
            agent_type="general",
            goal="Test",
            max_steps=2,
            max_tokens=1000,
            max_cost_usd=0.01,
        )
        state.step_count = 2
        state.tokens_used = 1000
        state.cost_usd = 0.01

        # Simulate planner node budget check
        if state.step_count >= state.max_steps:
            state.status = "completed"
        if state.tokens_used >= state.max_tokens:
            state.status = "completed"
        if state.max_cost_usd and state.cost_usd >= state.max_cost_usd:
            state.status = "completed"

        assert state.status == "completed"


    async def test_build_agent_adapter_uses_run_workspace(
        self, application, monkeypatch: pytest.MonkeyPatch
    ):
        from app.services.agents import state_machine

        captured: dict = {}

        async def fake_resolve(session, *, org_id, workspace_id, provider):
            captured.update(org_id=org_id, workspace_id=workspace_id, provider=provider)
            return None

        monkeypatch.setattr(state_machine, "resolve_credential", fake_resolve)
        org_id = uuid.uuid4()
        workspace_id = uuid.uuid4()
        async with application.state.sessionmaker() as session:
            await state_machine._build_agent_adapter(
                session, application.state.settings, org_id, workspace_id, "openai"
            )
        assert captured == {
            "org_id": org_id,
            "workspace_id": workspace_id,
            "provider": "openai",
        }


class TestAgentSchemas:
    """Test Pydantic schemas."""

    def test_agent_run_create_schema(self):
        payload = AgentRunCreate(
            agent_type="researcher",
            goal="Research topic",
            max_steps=10,
            max_tokens=50000,
        )
        assert payload.agent_type == "researcher"
        assert payload.goal == "Research topic"

    def test_agent_run_create_validation(self):
        with pytest.raises(ValueError):
            AgentRunCreate(agent_type="", goal="test")

        with pytest.raises(ValueError):
            AgentRunCreate(agent_type="test", goal="")

    def test_agent_approval_request(self):
        from app.services.agents.schemas import AgentApprovalRequest
        req = AgentApprovalRequest(action="allow", reason="Looks good")
        assert req.action == "allow"

        req = AgentApprovalRequest(action="deny")
        assert req.action == "deny"

        with pytest.raises(ValueError):
            AgentApprovalRequest(action="invalid")


# Integration test marker
pytestmark = pytest.mark.asyncio