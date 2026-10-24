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


@pytest.mark.parametrize("url, direct", [
    ("http://127.0.0.1/mcp", True),
    ("http://127.0.0.2/mcp", True),
    ("http://localhost/mcp", True),
    ("http://localhost./mcp", True),
    ("http://0.0.0.0/mcp", True),
    ("http://10.1.2.3/mcp", True),
    ("http://192.168.112.132/mcp", True),
    ("http://172.16.0.1/mcp", True),
    ("http://172.31.255.254/mcp", True),
    ("http://169.254.10.20/mcp", True),
    ("http://[::1]/mcp", True),
    ("http://[fd12::1]/mcp", True),
    ("http://[fc00::1]/mcp", True),
    ("http://[fe80::1]/mcp", True),
    ("http://[::ffff:192.168.1.1]/mcp", True),
    ("http://ontology-server/mcp", True),
    ("http://ontology-server.LOCAL./mcp", True),
    ("http://test.localhost/mcp", True),
    ("https://example.test/mcp", False),
    ("https://10.example.com/mcp", False),
    ("https://192.168.example.com/mcp", False),
    ("https://172.16.example.com/mcp", False),
    ("http://172.15.255.255/mcp", False),
    ("http://172.32.0.1/mcp", False),
    ("http://8.8.8.8/mcp", False),
    ("http://[2606:4700:4700::1111]/mcp", False),
    ("http://[::ffff:8.8.8.8]/mcp", False),
    ("http://192.0.2.1/mcp", False),
    ("http://100.64.0.1/mcp", False),
    ("http://224.0.0.1/mcp", False),
    ("http://[invalid/mcp", False),
    ("/mcp", False),
])
def test_mcp_direct_url_detection(url, direct):
    from app.mcp_adapter import _is_direct_url

    assert _is_direct_url(url) is direct


@pytest.mark.parametrize("transport", ["sse", "streamable_http"])
@pytest.mark.parametrize("host", ["192.168.112.132", "ontology-server.local"])
def test_lan_http_request_bypasses_environment_proxy(monkeypatch, transport, host):
    import anyio
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.end_headers()
            self.wfile.write(self.headers["X-MCP-Token"].encode())

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    worker = threading.Thread(target=server.serve_forever, daemon=True)
    worker.start()
    original_connect_tcp = anyio.connect_tcp

    async def connect_tcp(*, remote_host, **kwargs):
        # Redirect only the test endpoint to our real local TCP server.
        # Any accidental proxy connection still targets the closed proxy port.
        if remote_host == host:
            remote_host = "127.0.0.1"
        return await original_connect_tcp(remote_host=remote_host, **kwargs)

    monkeypatch.setattr(anyio, "connect_tcp", connect_tcp)
    for key in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY"):
        monkeypatch.setenv(key, "http://127.0.0.1:1")
    monkeypatch.setenv("NO_PROXY", "")
    connection = connection_from_config({
        "type": transport,
        "url": f"http://{host}:{server.server_port}/mcp",
        "headers": {"X-MCP-Token": "test-token"},
    })

    async def request():
        async with connection["httpx_client_factory"](
            headers=connection["headers"], timeout=2,
        ) as client:
            response = await client.get(connection["url"])
            assert response.status_code == 200
            assert response.text == "test-token"

    try:
        asyncio.run(request())
    finally:
        server.shutdown()
        server.server_close()
        worker.join(timeout=2)


@pytest.mark.parametrize("transport", ["sse", "streamable_http"])
def test_public_mcp_endpoint_keeps_default_client(monkeypatch, transport):
    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:1")
    connection = connection_from_config({
        "type": transport, "url": "https://10.example.com/mcp",
    })
    assert "httpx_client_factory" not in connection


@pytest.mark.parametrize("variable", ["SSL_CERT_FILE", "SSL_CERT_DIR"])
def test_direct_mcp_client_preserves_environment_ca(monkeypatch, variable):
    import ssl
    import certifi

    monkeypatch.delenv("SSL_CERT_FILE", raising=False)
    monkeypatch.delenv("SSL_CERT_DIR", raising=False)
    value = certifi.where() if variable == "SSL_CERT_FILE" else str(Path(certifi.where()).parent)
    monkeypatch.setenv(variable, value)
    original_create_context = ssl.create_default_context
    calls = []

    def create_context(*args, **kwargs):
        calls.append(kwargs)
        return original_create_context(*args, **kwargs)

    monkeypatch.setattr(ssl, "create_default_context", create_context)
    connection = connection_from_config({"type": "sse", "url": "https://192.168.1.1/mcp"})

    async def open_client():
        async with connection["httpx_client_factory"]() as client:
            assert client.trust_env is False

    asyncio.run(open_client())
    argument = "cafile" if variable == "SSL_CERT_FILE" else "capath"
    assert any(call.get(argument) == value for call in calls)
