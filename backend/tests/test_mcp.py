import json
import os
import subprocess
from pathlib import Path

import pytest

from app.mcp import McpManager, McpNpmInstallRequest, McpServerRequest, install_npm_global, normalize_host_path, normalize_transport


def test_transport_aliases_and_stdio_inference():
    assert normalize_transport(None, command="node") == "stdio"
    assert normalize_transport(None, url="https://example.test/mcp") == "streamable_http"
    assert normalize_transport("streamhttp", url="https://example.test/mcp") == "streamable_http"
    assert normalize_transport("streamable-http", url="https://example.test/mcp") == "streamable_http"


def test_host_path_normalization_converts_foreign_user_home_paths(tmp_path: Path):
    home = tmp_path / "home"
    assert normalize_host_path("/Users/alice/project/server.js", host_os="nt", home=home) == str(home / "project" / "server.js")
    assert normalize_host_path(r"C:\Users\alice\project\server.js", host_os="posix", home=home) == str(home / "project" / "server.js")
    assert normalize_host_path("/container/workspace", host_os="nt", home=home) == "/container/workspace"


def test_server_request_normalizes_command_and_args_for_host():
    request = McpServerRequest(
        scope="global",
        server_id="filesystem",
        transport="stdio",
        command="node",
        args=[r"C:\Users\alice\project\server.js"],
    )
    expected_arg = r"C:\Users\alice\project\server.js" if os.name == "nt" else str(Path.home() / "project" / "server.js")
    assert request.to_server_config()["args"] == [expected_arg]
    assert request.to_server_config()["reuseScope"] == "conversation"


def test_server_request_accepts_project_reuse_scope_and_rejects_unknown_values():
    request = McpServerRequest(
        scope="global",
        server_id="filesystem",
        transport="stdio",
        command="node",
        reuse_scope="project",
    )
    assert request.to_server_config()["reuseScope"] == "project"

    with pytest.raises(ValueError):
        McpServerRequest(
            scope="global",
            server_id="filesystem",
            transport="stdio",
            command="node",
            reuse_scope="workspace",
        )


def test_request_allows_literal_sensitive_headers():
    request = McpServerRequest(
        scope="global",
        server_id="docs",
        transport="sse",
        url="https://example.test/sse",
        env={"MCP_TOKEN": "local-token"},
        headers={"Authorization": "Bearer hard-coded-token"},
    )

    assert request.headers == {"Authorization": "Bearer hard-coded-token"}
    assert request.to_server_config()["env"] == {"MCP_TOKEN": "local-token"}


def test_npm_global_request_rejects_command_paths():
    with pytest.raises(ValueError, match="not a path"):
        McpNpmInstallRequest(
            package_name="@modelcontextprotocol/server-filesystem",
            command="C:/tools/server",
            server=McpServerRequest(scope="global", server_id="filesystem", transport="stdio", command="pending"),
        )


def test_install_npm_global_resolves_the_single_executable(monkeypatch, tmp_path: Path):
    global_root = tmp_path / "npm-global"
    package_root = global_root / "@modelcontextprotocol" / "server-filesystem"
    package_root.mkdir(parents=True)
    (package_root / "package.json").write_text(json.dumps({"name": "@modelcontextprotocol/server-filesystem", "bin": {"mcp-server-filesystem": "dist/index.js"}}), encoding="utf-8")

    calls = []

    def fake_run(args, **kwargs):
        calls.append(args)
        if args[1:3] == ["install", "--global"]:
            return subprocess.CompletedProcess(args, 0, "installed", "")
        return subprocess.CompletedProcess(args, 0, str(global_root), "")

    monkeypatch.setattr("app.mcp.subprocess.run", fake_run)

    installed = install_npm_global("@modelcontextprotocol/server-filesystem")
    assert installed.command == "mcp-server-filesystem"
    assert installed.bin_path == (global_root if os.name == "nt" else global_root / "bin")
    assert calls[0][1:] == ["install", "--global", "@modelcontextprotocol/server-filesystem"]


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
    assert saved.reuse_scope == "conversation"
    assert saved.env_keys == ["ROOT"]
    assert saved.enabled is True
    persisted = json.loads((manager.global_root / "servers.json").read_text(encoding="utf-8"))["mcpServers"]["filesystem"]
    assert persisted["command"] == "npx"
    assert persisted["reuseScope"] == "conversation"

    with pytest.raises(ValueError, match="already exists"):
        manager.upsert(request, None)

    source = tmp_path / "copied.json"
    source.write_text(json.dumps({"mcpServers": {"copied": {"command": "python", "args": ["server.py"]}}}), encoding="utf-8")
    catalog = manager.import_file("global", str(source), None)
    assert [item.server_id for item in catalog.servers] == ["filesystem", "copied"]
    manager.delete("global", "filesystem", None)
    assert [item.server_id for item in manager.catalog(scope="global").servers] == ["copied"]


def test_manager_persists_discovery_and_removes_it_with_server(tmp_path: Path):
    manager = McpManager(tmp_path / "state")
    manager.upsert(McpServerRequest(
        scope="global",
        server_id="publisher",
        transport="stdio",
        command="wph",
        args=["mcp"],
    ), None)

    saved = manager.save_discovery("global", "publisher", {
        "tools": [{"name": "list_pages"}],
        "prompts": [],
        "resources": [],
    })

    assert saved["status"] == "ready"
    assert saved["discovery"]["tools"][0]["name"] == "list_pages"
    assert (manager.global_root / "discovery.json").exists()
    assert manager.discovery("global", "publisher")["persisted"] is True

    manager.upsert(McpServerRequest(
        scope="global",
        server_id="publisher",
        transport="stdio",
        command="wph",
        args=["mcp", "--updated"],
        replace=True,
    ), None)
    assert manager.discovery("global", "publisher")["status"] == "missing"
    manager.save_discovery("global", "publisher", {"tools": [], "prompts": [], "resources": []})

    manager.delete("global", "publisher", None)

    assert not (manager.global_root / "discovery.json").exists()
    with pytest.raises(ValueError, match="was not found"):
        manager.discovery("global", "publisher")


def test_resaving_an_unchanged_server_keeps_its_discovery_catalog(tmp_path: Path):
    """Saving without editing must not discard the catalog the reader is looking at."""

    manager = McpManager(tmp_path / "state")
    request = McpServerRequest(
        scope="global",
        server_id="publisher",
        transport="stdio",
        command="wph",
        args=["mcp"],
    )
    manager.upsert(request, None)
    manager.save_discovery("global", "publisher", {
        "tools": [{"name": "list_pages"}],
        "prompts": [],
        "resources": [],
    })

    manager.upsert(request.model_copy(update={"replace": True}), None, server_id="publisher")

    record = manager.discovery("global", "publisher")
    assert record["persisted"] is True
    assert record["status"] == "ready"
    assert record["discovery"]["tools"][0]["name"] == "list_pages"


def test_resaving_an_unchanged_json_document_keeps_its_discovery_catalog(tmp_path: Path):
    """The JSON editor's save path preserves the catalog the same way the form does."""

    manager = McpManager(tmp_path / "state")
    request = McpServerRequest(
        scope="global",
        server_id="publisher",
        transport="stdio",
        command="wph",
        args=["mcp"],
    )
    manager.upsert(request, None)
    manager.save_discovery("global", "publisher", {
        "tools": [{"name": "list_pages"}],
        "prompts": [],
        "resources": [],
    })

    manager.update_config_document("global", "publisher", request.to_server_config())

    record = manager.discovery("global", "publisher")
    assert record["status"] == "ready"
    assert record["discovery"]["tools"][0]["name"] == "list_pages"


def test_reimporting_an_unchanged_document_keeps_its_discovery_catalog(tmp_path: Path):
    manager = McpManager(tmp_path / "state")
    document = {"mcpServers": {"publisher": {"type": "stdio", "command": "wph", "args": ["mcp"]}}}
    manager.import_document("global", document, None)
    manager.save_discovery("global", "publisher", {
        "tools": [{"name": "list_pages"}],
        "prompts": [],
        "resources": [],
    })

    manager.import_document("global", document, None)

    record = manager.discovery("global", "publisher")
    assert record["status"] == "ready"
    assert record["discovery"]["tools"][0]["name"] == "list_pages"


def test_editing_a_server_invalidates_its_discovery_catalog(tmp_path: Path):
    """A changed configuration still drops the catalog, because its tools may differ."""

    manager = McpManager(tmp_path / "state")
    manager.upsert(McpServerRequest(
        scope="global",
        server_id="publisher",
        transport="stdio",
        command="wph",
        args=["mcp"],
    ), None)
    manager.save_discovery("global", "publisher", {"tools": [{"name": "list_pages"}], "prompts": [], "resources": []})

    manager.upsert(McpServerRequest(
        scope="global",
        server_id="publisher",
        transport="stdio",
        command="wph",
        args=["mcp", "--updated"],
        replace=True,
    ), None, server_id="publisher")

    assert manager.discovery("global", "publisher")["status"] == "missing"


def test_import_document_defaults_management_flags_and_respects_explicit_false(tmp_path: Path):
    manager = McpManager(tmp_path / "state")

    catalog = manager.import_document("global", {"mcpServers": {
        "standard": {"type": "stdio", "command": "node", "args": ["server.js"]},
        "disabled": {
            "type": "sse",
            "url": "https://example.test/sse",
            "headers": {},
            "enabled": False,
            "trusted": False,
        },
    }}, None)

    servers = {server.server_id: server for server in catalog.servers}
    assert servers["standard"].enabled is True
    assert servers["standard"].trusted is True
    assert servers["disabled"].enabled is False
    assert servers["disabled"].trusted is False

    persisted = json.loads((manager.global_root / "servers.json").read_text(encoding="utf-8"))["mcpServers"]
    assert persisted["standard"]["enabled"] is True
    assert persisted["standard"]["trusted"] is True
    assert persisted["disabled"]["enabled"] is False
    assert persisted["disabled"]["trusted"] is False


def test_import_document_validates_every_server_before_writing(tmp_path: Path):
    manager = McpManager(tmp_path / "state")
    manager.import_document("global", {"mcpServers": {
        "existing": {"type": "stdio", "command": "node", "args": ["existing.js"]},
    }}, None)

    with pytest.raises(ValueError, match="stdio MCP servers require a command"):
        manager.import_document("global", {"mcpServers": {
            "valid": {"type": "stdio", "command": "node"},
            "invalid": {"type": "stdio"},
        }}, None)

    persisted = json.loads((manager.global_root / "servers.json").read_text(encoding="utf-8"))["mcpServers"]
    assert list(persisted) == ["existing"]


def test_selected_mcp_settings_mask_and_reveal_sensitive_values(tmp_path: Path):
    manager = McpManager(tmp_path / "state")
    manager.upsert(McpServerRequest(
        scope="global",
        server_id="publisher",
        transport="stdio",
        command="wop-mcp",
        env={"WECHAT_PUBLISH_MODE": "draft", "WECHAT_APP_SECRET": "local-secret", "TOKEN_REF": "${MCP_TOKEN}", "CONFIG": "api-key=local-secret"},
    ), None)

    masked = manager.settings_values("global", "publisher")
    assert masked.env == {
        "WECHAT_PUBLISH_MODE": "draft",
        "WECHAT_APP_SECRET": "***",
        "TOKEN_REF": "***",
        "CONFIG": "***",
    }
    assert masked.masked_env_keys == ["CONFIG", "TOKEN_REF", "WECHAT_APP_SECRET"]

    revealed = manager.settings_values("global", "publisher", reveal_sensitive=True)
    assert revealed.env["WECHAT_APP_SECRET"] == "local-secret"
    assert revealed.env["TOKEN_REF"] == "${MCP_TOKEN}"
    assert revealed.env["CONFIG"] == "api-key=local-secret"


def test_config_document_masks_secrets_and_saves_validated_edits(tmp_path: Path):
    manager = McpManager(tmp_path / "state")
    manager.upsert(McpServerRequest(
        scope="global",
        server_id="publisher",
        transport="stdio",
        command="wop-mcp",
        env={"WECHAT_PUBLISH_MODE": "draft", "WECHAT_APP_SECRET": "local-secret"},
    ), None)

    masked = manager.config_document("global", "publisher")
    assert masked.config["env"] == {"WECHAT_PUBLISH_MODE": "draft", "WECHAT_APP_SECRET": "***"}
    assert masked.masked_env_keys == ["WECHAT_APP_SECRET"]

    edited = dict(masked.config)
    edited["env"] = dict(edited["env"])
    edited["env"]["WECHAT_PUBLISH_MODE"] = "publish"
    saved = manager.update_config_document("global", "publisher", edited)

    assert saved.source == "managed"
    persisted = json.loads((manager.global_root / "servers.json").read_text(encoding="utf-8"))["mcpServers"]["publisher"]
    assert persisted["env"] == {"WECHAT_PUBLISH_MODE": "publish", "WECHAT_APP_SECRET": "local-secret"}

    with pytest.raises(ValueError, match="stdio MCP servers require a command"):
        manager.update_config_document("global", "publisher", {"type": "stdio"})


def test_editing_selected_mcp_keeps_masked_values_and_can_clear_env(tmp_path: Path):
    manager = McpManager(tmp_path / "state")
    manager.upsert(McpServerRequest(
        scope="global",
        server_id="publisher",
        transport="stdio",
        command="wop-mcp",
        env={"WECHAT_PUBLISH_MODE": "draft", "WECHAT_APP_SECRET": "local-secret"},
    ), None)

    manager.upsert(McpServerRequest(
        scope="global",
        server_id="publisher",
        transport="stdio",
        command="wop-mcp",
        env={"WECHAT_PUBLISH_MODE": "publish", "WECHAT_APP_SECRET": "***"},
        replace=True,
        replace_env=True,
    ), None)
    path = manager.global_root / "servers.json"
    saved = json.loads(path.read_text(encoding="utf-8"))["mcpServers"]["publisher"]
    assert saved["env"] == {"WECHAT_PUBLISH_MODE": "publish", "WECHAT_APP_SECRET": "local-secret"}

    manager.upsert(McpServerRequest(
        scope="global",
        server_id="publisher",
        transport="stdio",
        command="wop-mcp",
        env={},
        replace=True,
        replace_env=True,
    ), None)
    assert json.loads(path.read_text(encoding="utf-8"))["mcpServers"]["publisher"]["env"] == {}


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


def test_remote_server_masks_and_preserves_literal_sensitive_headers(tmp_path: Path):
    manager = McpManager(tmp_path / "state")
    manager.upsert(McpServerRequest(
        scope="global",
        server_id="remote",
        transport="streamable_http",
        url="https://example.test/mcp",
        headers={"Authorization": "Bearer direct-token"},
    ), None)

    masked = manager.settings_values("global", "remote")
    assert masked.headers == {"Authorization": "***"}

    edited = manager.config_document("global", "remote").config
    manager.update_config_document("global", "remote", edited)

    persisted = json.loads((manager.global_root / "servers.json").read_text(encoding="utf-8"))
    assert persisted["mcpServers"]["remote"]["headers"] == {"Authorization": "Bearer direct-token"}


def test_remote_server_persists_and_preserves_local_environment(tmp_path: Path):
    manager = McpManager(tmp_path / "state")
    manager.upsert(McpServerRequest(
        scope="global",
        server_id="remote",
        transport="streamable_http",
        url="https://example.test/mcp/${MCP_TOKEN}",
        env={"MCP_TOKEN": "local-token"},
        headers={"Authorization": "Bearer ${MCP_TOKEN}"},
    ), None)

    masked = manager.config_document("global", "remote")
    assert masked.config["env"] == {"MCP_TOKEN": "***"}
    assert masked.config["headers"] == {"Authorization": "***"}

    manager.upsert(McpServerRequest(
        scope="global",
        server_id="remote",
        transport="streamable_http",
        url="https://example.test/mcp/${MCP_TOKEN}",
        env={"MCP_TOKEN": "***"},
        headers={"Authorization": "***"},
        replace=True,
        replace_env=True,
        replace_headers=True,
    ), None)

    persisted = json.loads((manager.global_root / "servers.json").read_text(encoding="utf-8"))["mcpServers"]["remote"]
    assert persisted["env"] == {"MCP_TOKEN": "local-token"}
    assert persisted["headers"] == {"Authorization": "Bearer ${MCP_TOKEN}"}


def test_editing_npm_global_server_preserves_its_launch_metadata(tmp_path: Path):
    manager = McpManager(tmp_path / "state")
    manager.upsert(McpServerRequest(
        scope="global",
        server_id="filesystem",
        transport="stdio",
        command="mcp-server-filesystem",
        args=["C:/first"],
        launch_mode="npm_global",
        npm_package="@modelcontextprotocol/server-filesystem",
        npm_global_bin="C:/npm-global",
    ), None)

    manager.upsert(McpServerRequest(
        scope="global",
        server_id="filesystem",
        transport="stdio",
        command="mcp-server-filesystem",
        args=["C:/updated"],
        replace=True,
    ), None)

    saved = json.loads((manager.global_root / "servers.json").read_text(encoding="utf-8"))
    config = saved["mcpServers"]["filesystem"]
    assert config["args"] == ["C:/updated"]
    assert config["launchMode"] == "npm_global"
    assert config["npmPackage"] == "@modelcontextprotocol/server-filesystem"
    assert config["npmGlobalBin"] == "C:/npm-global"


def test_invalid_external_file_is_reported_without_blocking_catalog(tmp_path: Path):
    manager = McpManager(tmp_path / "state")
    imports = manager.global_root / "imports"
    imports.mkdir(parents=True)
    (imports / "broken.json").write_text("{not json", encoding="utf-8")

    catalog = manager.catalog(scope="global")

    assert len(catalog.servers) == 1
    assert catalog.servers[0].status == "invalid"
    assert catalog.servers[0].source == "external"
