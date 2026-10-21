import asyncio
import inspect
import os
from pathlib import Path

import pytest

from app.mcp import McpManager
from app.mcp_adapter import McpConnectionError, McpRunToolSet, connection_from_config, enumerate_session
from app.runtime import DeepAgentsAdapter
from app.tooling import ToolBundle


def test_connection_from_config_inherits_host_environment_and_expands_values(monkeypatch):
    monkeypatch.setenv("MCP_TOKEN", "test-token")
    connection = connection_from_config({
        "type": "stdio",
        "command": "node",
        "args": ["${MCP_ARG:-server.js}"],
        "env": {"TOKEN": "${MCP_TOKEN}"},
    })

    assert connection["transport"] == "stdio"
    assert connection["args"] == ["server.js"]
    assert connection["env"]["TOKEN"] == "test-token"
    assert connection["env"].get("PATH") == os.environ.get("PATH")


def test_connection_from_config_expands_legacy_product_environment(monkeypatch):
    from app.product import LEGACY_TECHNICAL_PREFIX, env_name

    monkeypatch.delenv(f"{LEGACY_TECHNICAL_PREFIX}_FILESYSTEM_API_KEY", raising=False)
    monkeypatch.setenv(env_name("FILESYSTEM_API_KEY"), "migrated-secret")
    connection = connection_from_config({
        "type": "stdio",
        "command": "node",
        "args": ["server.js"],
        "env": {"TOKEN": f"${{{LEGACY_TECHNICAL_PREFIX}_FILESYSTEM_API_KEY}}"},
    })
    assert connection["env"]["TOKEN"] == "migrated-secret"


def test_connection_from_config_prepends_recorded_npm_global_bin(monkeypatch):
    monkeypatch.setenv("PATH", "host-path")
    connection = connection_from_config({
        "type": "stdio",
        "command": "mcp-server-filesystem",
        "npmGlobalBin": "npm-global-bin",
    })

    assert connection["env"]["PATH"].split(os.pathsep) == ["npm-global-bin", "host-path"]


def test_connection_from_config_requires_secret_environment(monkeypatch):
    monkeypatch.delenv("MCP_TOKEN", raising=False)
    with pytest.raises(McpConnectionError, match="MCP_TOKEN"):
        connection_from_config({
            "type": "sse",
            "url": "https://example.test/sse",
            "headers": {"Authorization": "Bearer ${MCP_TOKEN}"},
        })


def test_remote_local_environment_overrides_global_for_url_and_headers(monkeypatch):
    monkeypatch.setenv("MCP_TOKEN", "global-token")
    connection = connection_from_config({
        "type": "streamable_http",
        "url": "https://example.test/mcp/${MCP_TOKEN}",
        "env": {"MCP_TOKEN": "local-token"},
        "headers": {"Authorization": "Bearer ${MCP_TOKEN}"},
    })

    assert connection["url"] == "https://example.test/mcp/local-token"
    assert connection["headers"] == {"Authorization": "Bearer local-token"}
    assert "env" not in connection


def test_remote_local_environment_can_reference_global_environment(monkeypatch):
    monkeypatch.setenv("MCP_TOKEN", "global-token")
    connection = connection_from_config({
        "type": "sse",
        "url": "https://example.test/sse",
        "env": {"LOCAL_TOKEN": "${MCP_TOKEN}"},
        "headers": {"Authorization": "Bearer ${LOCAL_TOKEN}"},
    })

    assert connection["headers"] == {"Authorization": "Bearer global-token"}
    assert "env" not in connection


def test_connection_from_config_passes_literal_remote_headers():
    connection = connection_from_config({
        "type": "streamable_http",
        "url": "https://example.test/mcp",
        "headers": {"Authorization": "Bearer direct-token"},
    })

    assert connection["headers"] == {"Authorization": "Bearer direct-token"}


class _Page:
    def __init__(self, values, cursor=None):
        self.tools = values
        self.prompts = values
        self.resources = values
        self.nextCursor = cursor


class _Session:
    def __init__(self):
        self.calls = {"tools": 0, "prompts": 0, "resources": 0}

    async def list_tools(self, cursor=None):
        self.calls["tools"] += 1
        return _Page([type("Tool", (), {"name": "read", "description": "Read", "inputSchema": {"type": "object"}})()], None if cursor else "next") if not cursor else _Page([], None)

    async def list_prompts(self, cursor=None):
        self.calls["prompts"] += 1
        return _Page([type("Prompt", (), {"name": "summarize", "description": "Summarize", "arguments": []})()], None)

    async def list_resources(self, cursor=None):
        self.calls["resources"] += 1
        return _Page([type("Resource", (), {"uri": "file:///demo", "name": "demo", "description": "Demo", "mimeType": "text/plain"})()], None)


@pytest.mark.asyncio
async def test_enumerate_session_follows_tool_pagination_and_lists_other_capabilities():
    session = _Session()
    result = await enumerate_session(session)

    assert [tool.name for tool in result.tools] == ["read"]
    assert [prompt.name for prompt in result.prompts] == ["summarize"]
    assert [resource.uri for resource in result.resources] == ["file:///demo"]
    assert session.calls["tools"] == 2


def test_run_toolset_preserves_startup_error_when_its_loop_is_closing(tmp_path: Path, monkeypatch):
    async def fail_open(self):
        raise RuntimeError("MCP protocol initialization failed")

    monkeypatch.setattr(McpRunToolSet, "_open", fail_open)
    toolset = McpRunToolSet(McpManager(tmp_path / "state"), ("mcp:global:broken",), tmp_path / "project")

    with pytest.raises(McpConnectionError, match="MCP protocol initialization failed"):
        toolset.start()

    assert toolset._thread is not None
    assert not toolset._thread.is_alive()


def test_run_toolset_close_cancels_pending_mcp_calls(tmp_path: Path):
    class PendingCall:
        def __init__(self) -> None:
            self.cancelled = False

        def cancel(self) -> None:
            self.cancelled = True

    toolset = McpRunToolSet(McpManager(tmp_path / "state"), (), tmp_path / "project")
    pending_call = PendingCall()
    toolset._pending_calls.add(pending_call)

    toolset.close()

    assert pending_call.cancelled
    assert toolset._pending_calls == set()


def test_run_toolset_closes_an_unsubmitted_coroutine_when_cancelled(tmp_path: Path):
    async def pending_call() -> None:
        await asyncio.Event().wait()

    toolset = McpRunToolSet(McpManager(tmp_path / "state"), (), tmp_path / "project")
    coroutine = pending_call()

    with pytest.raises(McpConnectionError, match="session is closed"):
        toolset._submit(coroutine)

    assert inspect.getcoroutinestate(coroutine) is inspect.CORO_CLOSED


def test_run_toolset_defaults_to_serial_mcp_calls(tmp_path: Path):
    toolset = McpRunToolSet(McpManager(tmp_path / "state"), (), tmp_path / "project")

    assert toolset.max_concurrency == 1
    assert toolset._call_slots._value == 1


def test_run_toolset_draining_keeps_bound_run_until_release(tmp_path: Path):
    toolset = McpRunToolSet(McpManager(tmp_path / "state"), (), tmp_path / "project")
    toolset.bind_run("run-1")
    toolset.begin_draining()

    assert toolset.draining
    assert toolset.active_runs == 1
    with pytest.raises(McpConnectionError, match="session is closed"):
        toolset.bind_run("run-2")

    toolset.release_run("run-1")
    assert toolset.active_runs == 0
    assert toolset._closed


def test_adapter_cancellation_closes_and_releases_active_tool_bundle(tmp_path: Path):
    class ActiveToolSet:
        def __init__(self) -> None:
            self.close_calls = 0

        def close(self) -> None:
            self.close_calls += 1

    adapter = DeepAgentsAdapter(tmp_path / "runtime")
    toolset = ActiveToolSet()
    adapter._register_active_tool_bundle("run-1", ToolBundle(close_callback=toolset.close))

    adapter.cancel_run("run-1")
    adapter.cancel_run("run-1")

    assert toolset.close_calls == 1
    assert adapter._active_tool_bundles == {}


def test_release_run_wakes_waiting_reconnection(tmp_path):
    import threading

    toolset = McpRunToolSet(McpManager(tmp_path / "state"), (), tmp_path)
    toolset.bind_run("run")
    waiting = threading.Event()
    finished = threading.Event()
    result = []
    original_wait = toolset._state_condition.wait

    def wait(timeout=None):
        waiting.set()
        return original_wait(timeout)

    toolset._state_condition.wait = wait

    def reconnect():
        result.append(toolset.wait_for_idle(timeout=3))
        finished.set()

    worker = threading.Thread(target=reconnect)
    worker.start()
    try:
        assert waiting.wait(1)
        toolset.release_run("run")
        assert finished.wait(1)
        assert result == [True]
    finally:
        worker.join(timeout=4)
        toolset.close()
