"""Sandboxed execution for the agent ``execute_code`` tool.

The child process receives:

* a minimal environment (no API secrets, no inherited credentials),
* hard resource limits set *inside* the child before user code runs
  (CPU time, address space, open files, file size),
* a patched ``socket`` API so outbound connections and DNS resolution fail,
* a private working directory, and
* a wall-clock timeout enforced by the parent, which kills the whole process
  group (including grandchildren).

Resource limits are applied by a tiny runner that then executes the submitted
source with ``runpy``; there is no ``preexec_fn`` fork window and no shell
invocation, so metacharacters cannot interpose.

This is defence in depth, not a secure boundary against deliberately native
malicious code (a child could in principle use ctypes to escape the socket
patch). For genuinely untrusted code, run the worker in a separate container
with no egress and a read-only root filesystem.
"""

from __future__ import annotations

import asyncio
import os
import sys
import tempfile
from typing import Any, BinaryIO

# Runner executed instead of the raw code. It applies limits, blocks the
# socket API, then executes the submitted file as ``__main__``.
_RUNNER_SOURCE = """\
import os
import resource
import runpy
import socket
import sys


def _deny(*_args, **_kwargs):
    raise PermissionError("network access is disabled in the agent code sandbox")


def _block_network():
    socket.socket.connect = _deny
    socket.socket.connect_ex = _deny
    socket.create_connection = _deny
    socket.getaddrinfo = _deny


def _apply_limits(cpu_seconds, address_space_bytes, nofile, file_size):
    resource.setrlimit(resource.RLIMIT_CPU, (cpu_seconds, cpu_seconds))
    resource.setrlimit(resource.RLIMIT_AS, (address_space_bytes, address_space_bytes))
    resource.setrlimit(resource.RLIMIT_NOFILE, (nofile, nofile))
    resource.setrlimit(resource.RLIMIT_FSIZE, (file_size, file_size))


_block_network()
_apply_limits(
    int(sys.argv[1]),
    int(sys.argv[2]),
    int(sys.argv[3]),
    int(sys.argv[4]),
)
sys.argv = [sys.argv[5]]
runpy.run_path(sys.argv[0], run_name="__main__")
"""

# Hard cap on a single child's stdout+stderr file, independent of the amount
# of text the caller wants back. Prevents a runaway print loop from filling
# memory in the API/worker process.
_CHILD_OUTPUT_BYTES = 8 * 1024 * 1024

_MINIMAL_ENV = {
    "PATH": "/usr/local/bin:/usr/bin:/bin",
    "LANG": "C.UTF-8",
    "PYTHONIOENCODING": "utf-8",
}


def _write_text(path: str, text: str) -> None:
    """Write a small helper file (kept synchronous to keep async bodies I/O-light)."""
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(text)


def _open_output_files(stdout_path: str, stderr_path: str) -> tuple[BinaryIO, BinaryIO]:
    """Open the child's stdout/stderr sinks off the event loop."""
    return open(stdout_path, "wb"), open(stderr_path, "wb")


async def run_python_code(
    code: str,
    *,
    timeout_seconds: int,
    memory_mb: int,
    max_output_chars: int,
) -> dict[str, Any]:
    """Execute Python source in the sandbox and return captured output."""
    cpu_seconds = max(1, min(int(timeout_seconds), 60))
    memory_bytes = max(64, int(memory_mb)) * 1024 * 1024

    with tempfile.TemporaryDirectory(prefix="telvyn-sandbox-") as workdir:
        code_path = os.path.join(workdir, "code.py")
        runner_path = os.path.join(workdir, "_runner.py")
        stdout_path = os.path.join(workdir, "stdout.txt")
        stderr_path = os.path.join(workdir, "stderr.txt")

        _write_text(runner_path, _RUNNER_SOURCE)
        _write_text(code_path, code)

        env = dict(_MINIMAL_ENV, HOME=workdir)
        stdout_file, stderr_file = await asyncio.to_thread(
            _open_output_files, stdout_path, stderr_path
        )
        try:
            process = await asyncio.create_subprocess_exec(
                sys.executable,
                runner_path,
                str(cpu_seconds),
                str(memory_bytes),
                str(256),
                str(_CHILD_OUTPUT_BYTES),
                code_path,
                cwd=workdir,
                env=env,
                stdin=asyncio.subprocess.DEVNULL,
                stdout=stdout_file,
                stderr=stderr_file,
                start_new_session=True,
            )
            try:
                await asyncio.wait_for(process.wait(), timeout=cpu_seconds)
            except TimeoutError:
                await _kill_process_group(process)
                return {
                    "stdout": "",
                    "stderr": f"Execution timed out after {cpu_seconds}s",
                    "returncode": -1,
                    "timed_out": True,
                }
            except asyncio.CancelledError:
                # The caller (tool timeout, run cancel) abandoned us: never
                # leave the child process group running.
                await _kill_process_group(process)
                raise
        finally:
            await asyncio.to_thread(stdout_file.close)
            await asyncio.to_thread(stderr_file.close)

        stdout = _read_capped(stdout_path, max_output_chars)
        stderr = _read_capped(stderr_path, max_output_chars)
        return {
            "stdout": stdout,
            "stderr": stderr,
            "returncode": process.returncode,
            "timed_out": False,
        }


async def _kill_process_group(process: asyncio.subprocess.Process) -> None:
    if process.pid is None:
        return
    try:
        os.killpg(os.getpgid(process.pid), 9)  # SIGKILL
    except (ProcessLookupError, PermissionError):
        process.kill()
    try:
        await asyncio.wait_for(process.wait(), timeout=5)
    except TimeoutError:  # pragma: no cover - already killed
        pass


def _read_capped(path: str, limit: int) -> str:
    try:
        with open(path, "rb") as handle:
            return handle.read(limit).decode("utf-8", errors="replace")
    except OSError:  # pragma: no cover - file should exist
        return ""