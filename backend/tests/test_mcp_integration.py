import asyncio
import os
import socket
import subprocess
import sys
import textwrap
import threading
import time
from pathlib import Path

import pytest

from app.mcp import McpManager, McpServerRequest
from app.mcp_adapter import McpRunToolSet
from app.models import ApprovalDecision, ProjectPermissionPreset, RunStatus, RuntimeEvent
from app.runtime import DeepAgentsAdapter
from app.service import RuntimeService
from app.store import Store
from app.tooling import ToolBundle


MCP_SERVER_SOURCE = textwrap.dedent(
    """
    import asyncio
    import os
    import sys
    from pathlib import Path

    import uvicorn
    from mcp.server.fastmcp import FastMCP

    server = FastMCP("HyperAgent integration server")

    @server.tool()
    def echo(value: str) -> str:
        return f"echo:{value}"

    @server.tool()
    async def block() -> str:
        await asyncio.Event().wait()
        return "unreachable"

    if __name__ == "__main__":
        mode = sys.argv[1]
        if mode == "stdio":
            pid_path = Path(sys.argv[2])
            pid_path.write_text(str(os.getpid()), encoding="utf-8")
            pid_path.with_suffix(".cwd").write_text(str(Path.cwd()), encoding="utf-8")
            server.run()
        else:
            uvicorn.run(
                server.streamable_http_app(),
                host="127.0.0.1",
                port=int(sys.argv[2]),
                log_level="critical",
            )
    """
)


def _write_server(tmp_path: Path) -> Path:
    script = tmp_path / "mcp_integration_server.py"
    script.write_text(MCP_SERVER_SOURCE, encoding="utf-8")
    return script


def _manager_with_server(tmp_path: Path, *, transport: str, command: str | None = None, args: list[str] | None = None, url: str | None = None) -> McpManager:
    manager = McpManager(tmp_path / "state")
    manager.upsert(McpServerRequest(
        scope="global",
        server_id="integration",
        transport=transport,
        command=command,
        args=args or [],
        url=url,
        enabled=True,
        trusted=True,
    ), None)
    return manager


def _wait_for(predicate, *, timeout: float = 10.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.05)
    raise AssertionError("condition was not reached")


def _wait_for_port(port: int) -> None:
    def ready() -> bool:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.2):
                return True
        except OSError:
            return False

    _wait_for(ready)


def _pid_alive(pid: int) -> bool:
    if os.name == "nt":
        result = subprocess.run(
            ["tasklist", "/FI", f"PID eq {pid}"],
            capture_output=True,
            text=True,
            check=False,
        )
        return str(pid) in result.stdout
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _terminate(process: subprocess.Popen) -> None:
    if process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(timeout=10)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=10)


def _tool(toolset: McpRunToolSet, name: str):
    return next(tool for tool in toolset.tools if tool.name == name)


def _tool_text(result) -> str:
    if isinstance(result, str):
        return result
    if isinstance(result, list):
        return "".join(
            str(item.get("text", ""))
            for item in result
            if isinstance(item, dict) and item.get("type") == "text"
        )
    return ""


def test_stdio_mcp_server_starts_invokes_and_closes_without_child_residue(tmp_path: Path):
    script = _write_server(tmp_path)
    pid_file = tmp_path / "stdio.pid"
    manager = _manager_with_server(
        tmp_path,
        transport="stdio",
        command=sys.executable,
        args=[str(script), "stdio", str(pid_file)],
    )
    project_path = tmp_path / "project"
    project_path.mkdir()
    toolset = McpRunToolSet(manager, ("mcp:global:integration",), project_path)
    pid = None

    try:
        tools = toolset.start()
        assert {tool.name for tool in tools} == {
            "mcp__global__integration__echo",
            "mcp__global__integration__block",
        }
        assert _tool_text(_tool(toolset, "mcp__global__integration__echo").invoke({"value": "hello"})) == "echo:hello"
        _wait_for(pid_file.exists)
        pid = int(pid_file.read_text(encoding="utf-8"))
        cwd_file = pid_file.with_suffix(".cwd")
        _wait_for(cwd_file.exists)
        assert Path(cwd_file.read_text(encoding="utf-8")) == project_path
    finally:
        toolset.close()

    assert toolset._thread is not None
    assert not toolset._thread.is_alive()
    assert pid is not None
    _wait_for(lambda: not _pid_alive(pid))


def test_streamable_http_mcp_server_starts_and_invokes_over_loopback(tmp_path: Path):
    script = _write_server(tmp_path)
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    process = subprocess.Popen(
        [sys.executable, str(script), "http", str(port)],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    toolset = None

    try:
        _wait_for_port(port)
        manager = _manager_with_server(
            tmp_path,
            transport="streamable_http",
            url=f"http://127.0.0.1:{port}/mcp",
        )
        project_path = tmp_path / "project"
        project_path.mkdir()
        toolset = McpRunToolSet(manager, ("mcp:global:integration",), project_path)
        tools = toolset.start()
        assert _tool_text(_tool(toolset, "mcp__global__integration__echo").invoke({"value": "http"})) == "echo:http"
        assert {tool.name for tool in tools} >= {"mcp__global__integration__echo", "mcp__global__integration__block"}
    finally:
        if toolset is not None:
            toolset.close()
        _terminate(process)

    assert toolset is not None
    assert toolset._thread is not None
    assert not toolset._thread.is_alive()


def test_blocking_stdio_mcp_call_is_cancelled_and_session_closes(tmp_path: Path):
    script = _write_server(tmp_path)
    pid_file = tmp_path / "stdio-block.pid"
    manager = _manager_with_server(
        tmp_path,
        transport="stdio",
        command=sys.executable,
        args=[str(script), "stdio", str(pid_file)],
    )
    project_path = tmp_path / "project"
    project_path.mkdir()
    toolset = McpRunToolSet(manager, ("mcp:global:integration",), project_path)
    adapter = DeepAgentsAdapter(tmp_path / "runtime")
    worker = None
    pid = None
    call_error: list[BaseException] = []

    def invoke_blocking_tool() -> None:
        try:
            _tool(toolset, "mcp__global__integration__block").invoke({})
        except BaseException as exc:
            call_error.append(exc)

    try:
        toolset.start()
        pid = int(pid_file.read_text(encoding="utf-8"))
        adapter._register_active_tool_bundle(
            "run-blocking-mcp",
            ToolBundle(close_callback=toolset.close),
        )
        worker = threading.Thread(target=invoke_blocking_tool)
        worker.start()
        _wait_for(lambda: bool(toolset._pending_calls))
        adapter.cancel_run("run-blocking-mcp")
        worker.join(timeout=10)
    finally:
        adapter.cancel_run("run-blocking-mcp")
        toolset.close()
        if worker is not None and worker.is_alive():
            worker.join(timeout=10)

    assert worker is not None
    assert not worker.is_alive()
    assert call_error
    assert adapter._active_tool_bundles == {}
    assert toolset._pending_calls == set()
    assert toolset._thread is not None
    assert not toolset._thread.is_alive()
    assert pid is not None
    _wait_for(lambda: not _pid_alive(pid))


class _McpApprovalAdapter:
    def __init__(self) -> None:
        self.requests = []

    async def start(self, request):
        self.requests.append(request)
        if request.resume is None:
            yield RuntimeEvent(kind="tool_interrupt", payload={
                "interrupt": {
                    "action_requests": [{
                        "name": "mcp__global__integration__echo",
                        "args": {"value": "approved"},
                    }],
                },
            })
            return
        yield RuntimeEvent(kind="assistant_delta", payload={"text": "MCP tool completed"})
        yield RuntimeEvent(kind="completed")


async def _wait_for_run_status(store: Store, run_id: str, status: RunStatus) -> None:
    for _ in range(200):
        if store.run(run_id).status is status:
            return
        await asyncio.sleep(0.01)
    raise AssertionError(f"Run did not reach {status}")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("decision", "expected_status"),
    [
        (ApprovalDecision.APPROVE, RunStatus.SUCCEEDED),
        (ApprovalDecision.REJECT, RunStatus.INTERRUPTED),
    ],
)
async def test_mcp_tool_approval_decision_is_persisted_and_resumed(tmp_path: Path, decision: ApprovalDecision, expected_status: RunStatus):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    store = Store(tmp_path / "state" / "foundation.sqlite3")
    project = store.open_project(str(workspace))
    store.save_project_permission_preset(project.id, ProjectPermissionPreset.CONTROLLED)
    conversation = store.create_conversation(project.id)
    service = RuntimeService(store, mcp_manager=McpManager(tmp_path / "mcp-state"))
    adapter = _McpApprovalAdapter()
    service.adapter = adapter

    _message, run, queued = await service.start(
        conversation.id,
        "Use the integration MCP tool",
        ("mcp:global:integration",),
    )
    assert queued is False
    await _wait_for_run_status(store, run.id, RunStatus.WAITING_APPROVAL)

    approval = store.conversation_detail(conversation.id).approvals[0]
    assert approval.action_payload["tools"][0]["name"] == "mcp__global__integration__echo"
    decided, result = await service.decide_approval(approval.id, decision)

    assert decided.decision == decision.value
    if decision is ApprovalDecision.APPROVE:
        await _wait_for_run_status(store, run.id, RunStatus.SUCCEEDED)
        result = store.run(run.id)
        assert len(adapter.requests) == 2
        assert adapter.requests[1].resume == {"decisions": [{"type": "approve"}]}
    else:
        assert len(adapter.requests) == 1
        assert result.error_code == "tool_rejected"
    assert result.status is expected_status


def test_disconnect_restarts_updated_stdio_code_without_config_change(tmp_path):
    script = _write_server(tmp_path)
    pid_file = tmp_path / "restart.pid"
    manager = _manager_with_server(tmp_path, transport="stdio", command=sys.executable, args=[str(script), "stdio", str(pid_file)])
    project = tmp_path / "project"
    project.mkdir()
    adapter = DeepAgentsAdapter(tmp_path / "runtime")
    pids = []
    try:
        first, _ = adapter.mcp_toolset(manager, ("mcp:global:integration",), project, thread_id="thread")
        pids.append(int(pid_file.read_text(encoding="utf-8")))
        assert _tool_text(_tool(first, "mcp__global__integration__echo").invoke({"value": "before"})) == "echo:before"
        script.write_text(MCP_SERVER_SOURCE.replace('f"echo:{value}"', 'f"updated:{value}"'), encoding="utf-8")
        assert adapter.close_mcp_connections_for_server("global", "integration", project) == 1
        _wait_for(lambda: not _pid_alive(pids[0]))
        second, _ = adapter.mcp_toolset(manager, ("mcp:global:integration",), project, thread_id="thread")
        pids.append(int(pid_file.read_text(encoding="utf-8")))
        assert second is not first
        assert pids[0] != pids[1]
        assert _tool_text(_tool(second, "mcp__global__integration__echo").invoke({"value": "after"})) == "updated:after"
    finally:
        adapter.close_mcp_connections()
    for pid in pids:
        _wait_for(lambda: not _pid_alive(pid))
