"""Tests for the sandboxed agent code execution runner."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from app.services.agents.sandbox import run_python_code
from app.services.agents.tools import MAX_SOURCE_CHARS, CodeExecutionTool, ToolError


def _processes_matching(pattern: str) -> list[str]:
    matches: list[str] = []
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit():
            continue
        try:
            cmdline = (entry / "cmdline").read_bytes().replace(b"\x00", b" ").decode(
                "utf-8", "replace"
            )
        except OSError:
            continue
        if pattern in cmdline:
            matches.append(cmdline)
    return matches


async def test_runs_code_and_captures_output():
    result = await run_python_code(
        "print('hello sandbox')", timeout_seconds=10, memory_mb=256, max_output_chars=2000
    )
    assert result["timed_out"] is False
    assert result["returncode"] == 0
    assert "hello sandbox" in result["stdout"]


async def test_network_is_blocked():
    code = (
        "import socket\n"
        "try:\n"
        "    socket.create_connection(('127.0.0.1', 9), timeout_seconds=2)\n"
        "    print('NETWORK_OPEN')\n"
        "except Exception as exc:\n"
        "    print('BLOCKED', type(exc).__name__)\n"
    )
    result = await run_python_code(code, timeout_seconds=10, memory_mb=256, max_output_chars=2000)
    assert "BLOCKED" in result["stdout"]
    assert "NETWORK_OPEN" not in result["stdout"]


async def test_child_environment_does_not_inherit_secrets(monkeypatch):
    monkeypatch.setenv("TELVYN_MASTER_KEY", "super-secret-value")
    code = "import os; print(os.environ.get('TELVYN_MASTER_KEY', '<unset>'))"
    result = await run_python_code(code, timeout_seconds=10, memory_mb=256, max_output_chars=2000)
    assert "super-secret-value" not in result["stdout"]
    assert "<unset>" in result["stdout"]


async def test_timeout_kills_child_process_group():
    marker = "telvyn-sandbox-grandchild-marker"
    code = (
        "import subprocess, time\n"
        f"subprocess.Popen(['sleep', '30', '{marker}'])\n"
        "while True:\n"
        "    time.sleep(1)\n"
    )
    result = await run_python_code(code, timeout_seconds=2, memory_mb=256, max_output_chars=2000)
    assert result["timed_out"] is True
    await asyncio.sleep(1)
    assert _processes_matching(marker) == []


async def test_resource_limits_are_applied():
    code = (
        "import resource\n"
        "print(resource.getrlimit(resource.RLIMIT_AS))\n"
        "print(resource.getrlimit(resource.RLIMIT_CPU))\n"
    )
    result = await run_python_code(code, timeout_seconds=5, memory_mb=128, max_output_chars=2000)
    assert "(134217728, 134217728)" in result["stdout"]  # 128 MiB, soft == hard
    assert "(5, 5)" in result["stdout"]


async def test_output_is_capped():
    result = await run_python_code(
        "print('x' * 5000)", timeout_seconds=10, memory_mb=256, max_output_chars=1000
    )
    assert len(result["stdout"]) == 1000


async def test_nonzero_exit_code_is_reported():
    result = await run_python_code(
        "raise SystemExit(3)", timeout_seconds=10, memory_mb=256, max_output_chars=2000
    )
    assert result["returncode"] == 3
    assert result["timed_out"] is False


def test_code_execution_tool_rejects_oversized_source():
    tool = CodeExecutionTool()
    with pytest.raises(ToolError):
        tool.validate_args({"code": "x" * (MAX_SOURCE_CHARS + 1)})