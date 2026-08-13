"""MCP server configuration, discovery, and safe Settings-facing metadata.

This module deliberately stops at configuration.  It never starts a stdio
process or opens a network connection; those operations belong to the Run
resolver, where trust and permission snapshots are available.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal, Mapping
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

McpScope = Literal["global", "project"]
McpSource = Literal["managed", "external"]
McpStatus = Literal["ready", "invalid"]
McpTransport = Literal["stdio", "sse", "streamable_http"]

_SERVER_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
_ENV_REF = re.compile(r"\$\{[A-Za-z_][A-Za-z0-9_]*(?::-[^{}]*)?\}")
_SENSITIVE_KEY = re.compile(r"(?:token|secret|password|passwd|credential|authorization|api[-_]?key)", re.I)
_TRANSPORT_ALIASES = {
    "stdio": "stdio",
    "sse": "sse",
    "http": "streamable_http",
    "streamable-http": "streamable_http",
    "streamable_http": "streamable_http",
    "streamhttp": "streamable_http",
}


class McpServerDescriptor(BaseModel):
    """Safe public metadata for one configured or externally discovered server."""

    model_config = ConfigDict(extra="forbid")

    server_id: str
    scope: McpScope
    source: McpSource
    status: McpStatus = "ready"
    error: str | None = None
    transport: McpTransport | None = None
    command: str | None = None
    args: list[str] = Field(default_factory=list)
    url: str | None = None
    env_keys: list[str] = Field(default_factory=list)
    header_keys: list[str] = Field(default_factory=list)
    enabled: bool = False
    trusted: bool = False
    tool_allowlist: list[str] = Field(default_factory=list)
    tool_denylist: list[str] = Field(default_factory=list)
    config_fingerprint: str
    origin: str | None = None


class McpCatalogResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    servers: list[McpServerDescriptor] = Field(default_factory=list)
    catalog_hash: str


class McpServerRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    scope: McpScope
    server_id: str = Field(min_length=1, max_length=128)
    project_id: str | None = None
    transport: str | None = None
    command: str | None = Field(default=None, max_length=10_000)
    args: list[str] = Field(default_factory=list, max_length=1_000)
    url: str | None = Field(default=None, max_length=10_000)
    env: dict[str, str] = Field(default_factory=dict, max_length=1_000)
    headers: dict[str, str] = Field(default_factory=dict, max_length=1_000)
    enabled: bool = False
    trusted: bool = False
    tool_allowlist: list[str] = Field(default_factory=list, max_length=1_000)
    tool_denylist: list[str] = Field(default_factory=list, max_length=1_000)
    replace: bool = False

    @field_validator("server_id")
    @classmethod
    def validate_server_id(cls, value: str) -> str:
        value = value.strip()
        if not _SERVER_ID.fullmatch(value):
            raise ValueError("MCP server ID may contain only letters, digits, '.', '_' and '-'")
        return value

    @field_validator("args", "tool_allowlist", "tool_denylist")
    @classmethod
    def validate_string_lists(cls, values: list[str]) -> list[str]:
        return [value.strip() for value in values if value.strip()]

    @model_validator(mode="after")
    def normalize_transport(self) -> "McpServerRequest":
        self.transport = normalize_transport(self.transport, command=self.command, url=self.url)
        validate_server_config(self.server_id, self.to_server_config())
        return self

    def to_server_config(self) -> dict[str, Any]:
        config: dict[str, Any] = {
            "type": self.transport,
            "enabled": self.enabled,
            "trusted": self.trusted,
            "toolAllowlist": self.tool_allowlist,
            "toolDenylist": self.tool_denylist,
        }
        if self.transport == "stdio":
            config.update(command=self.command or "", args=self.args, env=self.env)
        else:
            config.update(url=self.url or "", headers=self.headers)
        return config


@dataclass(frozen=True)
class _ConfiguredServer:
    descriptor: McpServerDescriptor
    config: dict[str, Any]
    scope: McpScope
    source_path: Path


def normalize_transport(value: str | None, *, command: str | None = None, url: str | None = None) -> McpTransport:
    """Normalize accepted MCP transport spellings without probing a server."""

    if value is None or not value.strip():
        if command and command.strip():
            return "stdio"
        if url and url.strip():
            return "streamable_http"
        raise ValueError("MCP transport is required for a remote server")
    normalized = _TRANSPORT_ALIASES.get(value.strip().lower())
    if normalized is None:
        raise ValueError("MCP transport must be stdio, sse, or streamable_http")
    if normalized == "stdio" and not command:
        raise ValueError("stdio MCP servers require a command")
    if normalized != "stdio" and not url:
        raise ValueError("Remote MCP servers require a URL")
    return normalized  # type: ignore[return-value]


def _validate_env_reference(field: str, value: str) -> None:
    if "${" not in value:
        return
    position = 0
    while True:
        start = value.find("${", position)
        if start < 0:
            return
        match = _ENV_REF.match(value, start)
        if match is None:
            raise ValueError(f"{field} contains a malformed environment reference")
        position = match.end()


def _validate_url(field: str, value: str) -> None:
    if "${" in value:
        _validate_env_reference(field, value)
        return
    parsed = urlsplit(value)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValueError(f"{field} must be an HTTP or HTTPS URL")
    if parsed.username or parsed.password:
        raise ValueError(f"{field} must not include a username or token")


def validate_server_config(server_id: str, config: Mapping[str, Any]) -> None:
    """Validate the on-disk mcpServers entry without resolving secrets."""

    if not _SERVER_ID.fullmatch(server_id):
        raise ValueError("MCP server ID is not path safe")
    transport = normalize_transport(config.get("type"), command=config.get("command"), url=config.get("url"))
    if transport == "stdio":
        if not isinstance(config.get("command"), str) or not config["command"].strip():
            raise ValueError("stdio MCP servers require a command")
        if not isinstance(config.get("args", []), list) or not all(isinstance(item, str) for item in config.get("args", [])):
            raise ValueError("MCP args must be a list of strings")
        mappings = (("env", config.get("env", {})),)
    else:
        url = config.get("url")
        if not isinstance(url, str) or not url.strip():
            raise ValueError("Remote MCP servers require a URL")
        _validate_url("MCP URL", url)
        mappings = (("headers", config.get("headers", {})),)
    for field, values in mappings:
        if not isinstance(values, dict) or not all(isinstance(key, str) and isinstance(value, str) for key, value in values.items()):
            raise ValueError(f"MCP {field} must be a string mapping")
        for key, value in values.items():
            _validate_env_reference(f"{field}.{key}", value)
            if field == "headers" and _SENSITIVE_KEY.search(key) and not _ENV_REF.search(value):
                raise ValueError(f"Sensitive MCP header '{key}' must use an environment reference")
    for field in ("enabled", "trusted"):
        if not isinstance(config.get(field, False), bool):
            raise ValueError(f"MCP {field} must be a boolean")
    for field in ("toolAllowlist", "toolDenylist"):
        values = config.get(field, [])
        if not isinstance(values, list) or not all(isinstance(item, str) and item.strip() for item in values):
            raise ValueError(f"MCP {field} must be a list of non-empty strings")


def _fingerprint(config: Mapping[str, Any]) -> str:
    encoded = json.dumps(config, ensure_ascii=True, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return "sha256:" + hashlib.sha256(encoded).hexdigest()


def _catalog_hash(items: list[McpServerDescriptor]) -> str:
    payload = [item.model_dump(mode="json") for item in items]
    encoded = json.dumps(payload, ensure_ascii=True, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _safe_json(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError("MCP configuration must be a JSON object")
    servers = value.get("mcpServers", value)
    if not isinstance(servers, dict):
        raise ValueError("MCP configuration must contain an mcpServers object")
    return {"mcpServers": servers}


def _public_descriptor(server_id: str, scope: McpScope, source: McpSource, config: Mapping[str, Any], *, origin: str | None = None, error: str | None = None) -> McpServerDescriptor:
    try:
        transport = normalize_transport(config.get("type"), command=config.get("command"), url=config.get("url"))
    except ValueError:
        transport = None
    env = config.get("env", {}) if isinstance(config.get("env", {}), dict) else {}
    headers = config.get("headers", {}) if isinstance(config.get("headers", {}), dict) else {}
    return McpServerDescriptor(
        server_id=server_id,
        scope=scope,
        source=source,
        status="invalid" if error else "ready",
        error=error,
        transport=transport,
        command=config.get("command") if isinstance(config.get("command"), str) else None,
        args=[item for item in config.get("args", []) if isinstance(item, str)] if isinstance(config.get("args", []), list) else [],
        url=config.get("url") if isinstance(config.get("url"), str) else None,
        env_keys=sorted(str(key) for key in env),
        header_keys=sorted(str(key) for key in headers),
        enabled=bool(config.get("enabled", False)),
        trusted=bool(config.get("trusted", False)),
        tool_allowlist=[item for item in config.get("toolAllowlist", []) if isinstance(item, str)] if isinstance(config.get("toolAllowlist", []), list) else [],
        tool_denylist=[item for item in config.get("toolDenylist", []) if isinstance(item, str)] if isinstance(config.get("toolDenylist", []), list) else [],
        config_fingerprint=_fingerprint(config),
        origin=origin,
    )


class McpManager:
    """Manage global/project MCP JSON and discover externally copied files."""

    def __init__(self, state_root: Path) -> None:
        self.state_root = state_root
        self.global_root = state_root / "mcp"

    @staticmethod
    def project_root(project_path: Path) -> Path:
        return project_path / ".hyperagent" / "mcp"

    def _root(self, scope: McpScope, project_path: Path | None) -> Path:
        if scope == "project":
            if project_path is None:
                raise ValueError("A project path is required for project MCP servers")
            return self.project_root(project_path)
        return self.global_root

    def _managed_path(self, scope: McpScope, project_path: Path | None) -> Path:
        return self._root(scope, project_path) / "servers.json"

    @staticmethod
    def _read_config(path: Path) -> dict[str, Any]:
        if not path.exists():
            return {"mcpServers": {}}
        return _safe_json(path)

    @staticmethod
    def _write_config(path: Path, config: Mapping[str, Any]) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, temporary_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
        temporary = Path(temporary_name)
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
                json.dump(config, handle, ensure_ascii=False, indent=2)
                handle.write("\n")
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)

    def _entries(self, scope: McpScope, project_path: Path | None) -> list[_ConfiguredServer]:
        root = self._root(scope, project_path)
        entries: list[_ConfiguredServer] = []
        managed_path = self._managed_path(scope, project_path)
        paths: list[tuple[Path, McpSource]] = [(managed_path, "managed")]
        imports = root / "imports"
        if imports.is_dir():
            paths.extend((path, "external") for path in sorted(imports.glob("*.json")))
        seen: set[str] = set()
        for path, source in paths:
            if not path.exists():
                continue
            try:
                config = self._read_config(path)
                servers = config["mcpServers"]
                for server_id, raw in servers.items():
                    if not isinstance(server_id, str) or not isinstance(raw, dict):
                        continue
                    if server_id in seen:
                        continue
                    seen.add(server_id)
                    try:
                        validate_server_config(server_id, raw)
                        descriptor = _public_descriptor(server_id, scope, source, raw, origin=path.name if source == "external" else None)
                    except (TypeError, ValueError) as exc:
                        descriptor = _public_descriptor(server_id, scope, source, raw, origin=path.name if source == "external" else None, error=str(exc))
                    entries.append(_ConfiguredServer(descriptor, dict(raw), scope, path))
            except (OSError, json.JSONDecodeError, ValueError) as exc:
                # Surface a malformed file as one safe diagnostic entry, while
                # keeping other imported files discoverable.
                diagnostic_id = f"{path.stem}-config-error"
                if diagnostic_id not in seen:
                    seen.add(diagnostic_id)
                    config = {"type": "stdio", "command": ""}
                    entries.append(_ConfiguredServer(
                        _public_descriptor(diagnostic_id, scope, source, config, origin=path.name if source == "external" else None, error=str(exc)),
                        config,
                        scope,
                        path,
                    ))
        return entries

    def server_config(self, scope: McpScope, server_id: str, project_path: Path | None = None) -> dict[str, Any]:
        """Return one validated raw config for the connection adapter.

        This is intentionally an internal boundary: API responses should use
        descriptors, while the adapter is the only caller that can resolve
        environment-backed values immediately before connecting.
        """

        for entry in self._entries(scope, project_path):
            if entry.descriptor.server_id != server_id:
                continue
            if entry.descriptor.status != "ready":
                raise ValueError(entry.descriptor.error or f"MCP server '{server_id}' is invalid")
            return dict(entry.config)
        raise ValueError(f"MCP server '{server_id}' was not found")

    def catalog(self, project_path: Path | None = None, scope: McpScope | None = None) -> McpCatalogResponse:
        scopes: list[McpScope] = [scope] if scope else ["global", "project"]
        entries: list[_ConfiguredServer] = []
        for current_scope in scopes:
            if current_scope == "project" and project_path is None:
                continue
            entries.extend(self._entries(current_scope, project_path))
        descriptors = [entry.descriptor for entry in entries]
        return McpCatalogResponse(servers=descriptors, catalog_hash=_catalog_hash(descriptors))

    def upsert(self, body: McpServerRequest, project_path: Path | None, *, server_id: str | None = None) -> McpServerDescriptor:
        target_id = server_id or body.server_id
        if target_id != body.server_id:
            body = body.model_copy(update={"server_id": target_id})
        root = self._root(body.scope, project_path)
        path = self._managed_path(body.scope, project_path)
        config = self._read_config(path)
        servers = config["mcpServers"]
        if target_id in servers and not body.replace and server_id is None:
            raise ValueError(f"MCP server '{target_id}' already exists")
        next_config = body.to_server_config()
        # Imported configs deliberately expose only env/header keys to the UI;
        # preserve their references when the user first adopts one into the
        # managed file instead of replacing them with an empty mapping.
        if body.replace:
            prior = servers.get(target_id)
            if not isinstance(prior, dict):
                imported = next((entry for entry in self._entries(body.scope, project_path) if entry.descriptor.server_id == target_id), None)
                prior = imported.config if imported is not None else None
            if isinstance(prior, dict) and prior.get("type") == next_config.get("type"):
                secret_field = "env" if next_config.get("type") == "stdio" else "headers"
                if not next_config.get(secret_field) and prior.get(secret_field):
                    next_config[secret_field] = dict(prior[secret_field])
        servers[target_id] = next_config
        self._write_config(path, config)
        return _public_descriptor(target_id, body.scope, "managed", servers[target_id])

    def delete(self, scope: McpScope, server_id: str, project_path: Path | None) -> None:
        if not _SERVER_ID.fullmatch(server_id):
            raise ValueError("MCP server ID is not path safe")
        path = self._managed_path(scope, project_path)
        config = self._read_config(path)
        servers = config["mcpServers"]
        if server_id not in servers:
            raise ValueError(f"MCP server '{server_id}' was not found in the managed configuration")
        del servers[server_id]
        self._write_config(path, config)

    def import_file(self, scope: McpScope, source_path: str, project_path: Path | None, *, replace: bool = False) -> McpCatalogResponse:
        source = Path(source_path).expanduser().resolve()
        if not source.is_file():
            raise ValueError("MCP import source must be an existing JSON file")
        _safe_json(source)
        root = self._root(scope, project_path)
        imports = root / "imports"
        imports.mkdir(parents=True, exist_ok=True)
        destination = imports / source.name
        if destination.exists() and not replace:
            digest = hashlib.sha256(str(source).encode("utf-8")).hexdigest()[:8]
            destination = imports / f"{source.stem}-{digest}{source.suffix}"
        shutil.copy2(source, destination)
        return self.catalog(project_path, scope)
