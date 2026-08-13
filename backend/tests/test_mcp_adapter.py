import os

import pytest

from app.mcp_adapter import McpConnectionError, connection_from_config, enumerate_session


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


def test_connection_from_config_requires_secret_environment(monkeypatch):
    monkeypatch.delenv("MCP_TOKEN", raising=False)
    with pytest.raises(McpConnectionError, match="MCP_TOKEN"):
        connection_from_config({
            "type": "sse",
            "url": "https://example.test/sse",
            "headers": {"Authorization": "Bearer ${MCP_TOKEN}"},
        })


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
