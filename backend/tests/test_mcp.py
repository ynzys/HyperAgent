import json
from pathlib import Path

import pytest

from app.mcp import McpManager, McpServerRequest, normalize_transport


def test_transport_aliases_and_stdio_inference():
    assert normalize_transport(None, command="node") == "stdio"
    assert normalize_transport(None, url="https://example.test/mcp") == "streamable_http"
    assert normalize_transport("streamhttp", url="https://example.test/mcp") == "streamable_http"
    assert normalize_transport("streamable-http", url="https://example.test/mcp") == "streamable_http"


def test_request_rejects_secret_header_without_env_reference():
    with pytest.raises(ValueError, match="Sensitive MCP header"):
        McpServerRequest(
            scope="global",
            server_id="docs",
            transport="sse",
            url="https://example.test/sse",
            headers={"Authorization": "Bearer hard-coded-token"},
        )


def test_manager_catalog_discovers_managed_and_imported_servers_without_connecting(tmp_path: Path):
    manager = McpManager(tmp_path / "state")
    manager.global_root.mkdir(parents=True)
    (manager.global_root / "servers.json").write_text(
        json.dumps({"mcpServers": {"local": {"type": "stdio", "command": "node", "args": ["server.js"], "enabled": True}}}),
        encoding="utf-8",
    )
    imports = manager.global_root / "imports"
    imports.mkdir()
    (imports / "external.json").write_text(
        json.dumps({"mcpServers": {"remote": {"type": "http", "url": "https://example.test/mcp", "headers": {"Authorization": "${REMOTE_TOKEN}"}}}}),
        encoding="utf-8",
    )

    catalog = manager.catalog(scope="global")

    assert [server.server_id for server in catalog.servers] == ["local", "remote"]
    assert catalog.servers[0].transport == "stdio"
    assert catalog.servers[1].transport == "streamable_http"
    assert catalog.servers[1].source == "external"
    assert catalog.servers[1].header_keys == ["Authorization"]
    assert "REMOTE_TOKEN" not in catalog.servers[1].config_fingerprint


def test_manager_upsert_delete_and_import_are_file_backed(tmp_path: Path):
    manager = McpManager(tmp_path / "state")
    request = McpServerRequest(
        scope="global",
        server_id="filesystem",
        transport="stdio",
        command="npx",
        args=["-y", "server-filesystem"],
        env={"ROOT": "C:/workspace"},
        enabled=True,
        trusted=True,
        tool_allowlist=["read_file"],
    )
    saved = manager.upsert(request, None)
    assert saved.server_id == "filesystem"
    assert saved.env_keys == ["ROOT"]
    assert saved.enabled is True
    assert json.loads((manager.global_root / "servers.json").read_text(encoding="utf-8"))["mcpServers"]["filesystem"]["command"] == "npx"

    with pytest.raises(ValueError, match="already exists"):
        manager.upsert(request, None)

    source = tmp_path / "copied.json"
    source.write_text(json.dumps({"mcpServers": {"copied": {"command": "python", "args": ["server.py"]}}}), encoding="utf-8")
    catalog = manager.import_file("global", str(source), None)
    assert [item.server_id for item in catalog.servers] == ["filesystem", "copied"]
    manager.delete("global", "filesystem", None)
    assert [item.server_id for item in manager.catalog(scope="global").servers] == ["copied"]


def test_adopting_external_server_preserves_hidden_env_references(tmp_path: Path):
    manager = McpManager(tmp_path / "state")
    source = tmp_path / "external.json"
    source.write_text(json.dumps({"mcpServers": {
        "remote": {
            "type": "stdio",
            "command": "node",
            "args": ["server.js"],
            "env": {"TOKEN": "${REMOTE_TOKEN}"},
            "enabled": True,
            "trusted": True,
        },
    }}), encoding="utf-8")
    manager.import_file("global", str(source), None)

    adopted = manager.upsert(McpServerRequest(
        scope="global",
        server_id="remote",
        transport="stdio",
        command="node",
        args=["server.js"],
        enabled=True,
        trusted=True,
        replace=True,
    ), None)

    assert adopted.source == "managed"
    saved = json.loads((manager.global_root / "servers.json").read_text(encoding="utf-8"))
    assert saved["mcpServers"]["remote"]["env"] == {"TOKEN": "${REMOTE_TOKEN}"}


def test_editing_managed_server_preserves_hidden_header_references(tmp_path: Path):
    manager = McpManager(tmp_path / "state")
    manager.upsert(McpServerRequest(
        scope="global",
        server_id="remote",
        transport="sse",
        url="https://example.test/sse",
        headers={"Authorization": "Bearer ${REMOTE_TOKEN}"},
    ), None)

    manager.upsert(McpServerRequest(
        scope="global",
        server_id="remote",
        transport="sse",
        url="https://example.test/sse",
        enabled=True,
        replace=True,
    ), None)

    saved = json.loads((manager.global_root / "servers.json").read_text(encoding="utf-8"))
    assert saved["mcpServers"]["remote"]["headers"] == {"Authorization": "Bearer ${REMOTE_TOKEN}"}


def test_invalid_external_file_is_reported_without_blocking_catalog(tmp_path: Path):
    manager = McpManager(tmp_path / "state")
    imports = manager.global_root / "imports"
    imports.mkdir(parents=True)
    (imports / "broken.json").write_text("{not json", encoding="utf-8")

    catalog = manager.catalog(scope="global")

    assert len(catalog.servers) == 1
    assert catalog.servers[0].status == "invalid"
    assert catalog.servers[0].source == "external"
