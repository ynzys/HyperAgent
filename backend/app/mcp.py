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
import subprocess
import tempfile
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal, Mapping
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from .product import project_state_dir

McpScope = Literal["global", "project"]
McpSource = Literal["managed", "external"]
McpStatus = Literal["ready", "invalid"]
McpTransport = Literal["stdio", "sse", "streamable_http"]
McpReuseScope = Literal["conversation", "project"]

_SERVER_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
_ENV_REF = re.compile(r"\$\{[A-Za-z_][A-Za-z0-9_]*(?::-[^{}]*)?\}")
_SENSITIVE_KEY = re.compile(r"(?:token|secret|password|passwd|credential|authorization|api[-_]?key)", re.I)
_NPM_PACKAGE = re.compile(r"^(?:@[a-z0-9][a-z0-9._-]*/)?[a-z0-9][a-z0-9._-]*(?:@[a-z0-9][a-z0-9._-]*)?$", re.I)
_IMPORT_FILE_MAX_BYTES = 1_000_000
_TRANSPORT_ALIASES = {
    "stdio": "stdio",
    "sse": "sse",
    "http": "streamable_http",
    "streamable-http": "streamable_http",
    "streamable_http": "streamable_http",
    "streamhttp": "streamable_http",
}

_POSIX_USER_PATH = re.compile(r"^/(?:Users|home)/[^/]+(?:/(.*))?$")
_WINDOWS_USER_PATH = re.compile(r"^[A-Za-z]:[\\/](?:Users|home)[\\/]([^\\/]+)(?:[\\/](.*))?$", re.I)
def normalize_host_path(value: str, *, host_os: str | None = None, home: Path | None = None) -> str:
    """Translate a user-home absolute path from the other desktop OS.

    MCP configs are often copied between machines.  Only recognizable user
    home paths are rewritten; arbitrary POSIX arguments (for example a server
    container path) and URLs are intentionally left untouched.
    """

    if not isinstance(value, str) or not value:
        return value
    current_os = host_os or os.name
    target_home = home or Path.home()
    if current_os == "nt":
        match = _POSIX_USER_PATH.match(value)
        if not match:
            return value
        suffix = match.group(1)
        return str(target_home / suffix.replace("/", os.sep)) if suffix else str(target_home)
    match = _WINDOWS_USER_PATH.match(value)
    if not match:
        return value
    suffix = match.group(2)
    return str(target_home / suffix.replace("\\", os.sep)) if suffix else str(target_home)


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
    enabled: bool = True
    trusted: bool = True
    reuse_scope: McpReuseScope = "conversation"
    tool_allowlist: list[str] = Field(default_factory=list)
    tool_denylist: list[str] = Field(default_factory=list)
    config_fingerprint: str
    origin: str | None = None
    launch_mode: str | None = None
    npm_package: str | None = None


class McpCatalogResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    servers: list[McpServerDescriptor] = Field(default_factory=list)
    catalog_hash: str


class McpServerConfigValues(BaseModel):
    """Editable values for one selected MCP server.

    The catalog deliberately exposes only configuration metadata.  This
    narrower model is fetched only when the user opens one server in Settings;
    sensitive values remain masked until the caller explicitly asks to reveal
    them.
    """

    model_config = ConfigDict(extra="forbid")

    server_id: str
    scope: McpScope
    env: dict[str, str] = Field(default_factory=dict)
    headers: dict[str, str] = Field(default_factory=dict)
    masked_env_keys: list[str] = Field(default_factory=list)
    masked_header_keys: list[str] = Field(default_factory=list)


class McpServerConfigDocument(BaseModel):
    """The persisted JSON entry for one selected MCP server."""

    model_config = ConfigDict(extra="forbid")

    server_id: str
    scope: McpScope
    source: McpSource
    config: dict[str, Any] = Field(default_factory=dict)
    masked_env_keys: list[str] = Field(default_factory=list)
    masked_header_keys: list[str] = Field(default_factory=list)


class McpServerConfigDocumentRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    project_id: str | None = None
    config: dict[str, Any] = Field(default_factory=dict, max_length=1_000)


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
    enabled: bool = True
    trusted: bool = True
    reuse_scope: McpReuseScope = "conversation"
    tool_allowlist: list[str] = Field(default_factory=list, max_length=1_000)
    tool_denylist: list[str] = Field(default_factory=list, max_length=1_000)
    launch_mode: str | None = Field(default=None, max_length=64)
    npm_package: str | None = Field(default=None, max_length=512)
    npm_global_bin: str | None = Field(default=None, max_length=10_000)
    replace: bool = False
    replace_env: bool = False
    replace_headers: bool = False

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
            "reuseScope": self.reuse_scope,
            "toolAllowlist": self.tool_allowlist,
            "toolDenylist": self.tool_denylist,
        }
        if self.launch_mode:
            config["launchMode"] = self.launch_mode
        if self.npm_package:
            config["npmPackage"] = self.npm_package
        if self.npm_global_bin:
            config["npmGlobalBin"] = self.npm_global_bin
        if self.transport == "stdio":
            config.update(
                command=normalize_host_path(self.command or ""),
                args=[normalize_host_path(value) for value in self.args],
                env=self.env,
            )
        else:
            config.update(url=self.url or "", env=self.env, headers=self.headers)
        return config


class McpNpmInstallRequest(BaseModel):
    """A one-time npm global install followed by normal MCP configuration."""

    model_config = ConfigDict(extra="forbid")

    package_name: str = Field(min_length=1, max_length=512)
    command: str | None = Field(default=None, max_length=512)
    server: McpServerRequest

    @field_validator("package_name")
    @classmethod
    def validate_package_name(cls, value: str) -> str:
        value = value.strip()
        if not _NPM_PACKAGE.fullmatch(value):
            raise ValueError("npm package must be a registry package name, optionally with a simple version tag")
        return value

    @field_validator("command")
    @classmethod
    def validate_command(cls, value: str | None) -> str | None:
        value = value.strip() if value else None
        if value and ("/" in value or "\\" in value or value.startswith(".")):
            raise ValueError("MCP command must be an executable name, not a path")
        return value


def _npm_command() -> str:
    return "npm.cmd" if os.name == "nt" else "npm"


def _npm_global_root() -> Path:
    try:
        result = subprocess.run(
            [_npm_command(), "root", "-g"],
            check=False,
            capture_output=True,
            text=True,
            timeout=15,
        )
    except FileNotFoundError as exc:
        raise ValueError("npm was not found on PATH. Install Node.js, then restart HyperAgent.") from exc
    except subprocess.TimeoutExpired as exc:
        raise ValueError("npm did not respond while locating its global installation directory") from exc
    if result.returncode != 0 or not result.stdout.strip():
        detail = (result.stderr or result.stdout).strip()
        raise ValueError(f"npm could not locate its global installation directory{f': {detail}' if detail else ''}")
    return Path(result.stdout.strip())


def _npm_global_bin() -> Path:
    try:
        result = subprocess.run(
            [_npm_command(), "prefix", "-g"],
            check=False,
            capture_output=True,
            text=True,
            timeout=15,
        )
    except FileNotFoundError as exc:
        raise ValueError("npm was not found on PATH. Install Node.js, then restart HyperAgent.") from exc
    except subprocess.TimeoutExpired as exc:
        raise ValueError("npm did not respond while locating its global executable directory") from exc
    if result.returncode != 0 or not result.stdout.strip():
        detail = (result.stderr or result.stdout).strip()
        raise ValueError(f"npm could not locate its global executable directory{f': {detail}' if detail else ''}")
    prefix = Path(result.stdout.strip())
    return prefix if os.name == "nt" else prefix / "bin"


def _npm_package_root_name(package_name: str) -> str:
    separator = package_name.rfind("@")
    return package_name if separator <= 0 else package_name[:separator]


def _npm_executable(package_name: str, command: str | None) -> str:
    package_root = _npm_global_root() / _npm_package_root_name(package_name)
    package_json = package_root / "package.json"
    try:
        manifest = json.loads(package_json.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"npm installed '{package_name}', but its package metadata could not be read") from exc
    bin_value = manifest.get("bin") if isinstance(manifest, dict) else None
    if isinstance(bin_value, str):
        candidates = {str(manifest.get("name") or package_name).rsplit("/", 1)[-1].split("@", 1)[0]}
    elif isinstance(bin_value, dict):
        candidates = {str(name) for name, target in bin_value.items() if isinstance(name, str) and isinstance(target, str)}
    else:
        raise ValueError(f"npm package '{package_name}' does not expose an executable command")
    if command:
        if command not in candidates:
            names = ", ".join(sorted(candidates)) or "none"
            raise ValueError(f"npm package '{package_name}' does not expose '{command}'. Available commands: {names}")
        return command
    if len(candidates) == 1:
        return next(iter(candidates))
    names = ", ".join(sorted(candidates)) or "none"
    raise ValueError(f"npm package '{package_name}' exposes multiple commands. Choose one: {names}")


@dataclass(frozen=True)
class NpmGlobalInstallResult:
    command: str
    bin_path: Path


def install_npm_global(package_name: str, command: str | None = None) -> NpmGlobalInstallResult:
    """Install a registry package globally and return its executable command."""

    try:
        result = subprocess.run(
            [_npm_command(), "install", "--global", package_name],
            check=False,
            capture_output=True,
            text=True,
            timeout=180,
        )
    except FileNotFoundError as exc:
        raise ValueError("npm was not found on PATH. Install Node.js, then restart HyperAgent.") from exc
    except subprocess.TimeoutExpired as exc:
        raise ValueError("npm global installation timed out after 180 seconds") from exc
    if result.returncode != 0:
        detail = (result.stderr or result.stdout).strip()
        raise ValueError(f"npm global installation failed{f': {detail}' if detail else ''}")
    return NpmGlobalInstallResult(command=_npm_executable(package_name, command), bin_path=_npm_global_bin())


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
        mappings = (("env", config.get("env", {})), ("headers", config.get("headers", {})))
    for field, values in mappings:
        if not isinstance(values, dict) or not all(isinstance(key, str) and isinstance(value, str) for key, value in values.items()):
            raise ValueError(f"MCP {field} must be a string mapping")
        for key, value in values.items():
            _validate_env_reference(f"{field}.{key}", value)
    for field in ("enabled", "trusted"):
        if not isinstance(config.get(field, False), bool):
            raise ValueError(f"MCP {field} must be a boolean")
    if config.get("reuseScope", "conversation") not in ("conversation", "project"):
        raise ValueError("MCP reuseScope must be 'conversation' or 'project'")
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


def _safe_json_value(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ValueError("MCP configuration must be a JSON object")
    servers = value.get("mcpServers", value)
    if not isinstance(servers, dict):
        raise ValueError("MCP configuration must contain an mcpServers object")
    return {"mcpServers": servers}


def _safe_json(path: Path) -> dict[str, Any]:
    return _safe_json_value(json.loads(path.read_text(encoding="utf-8-sig")))


def _with_default_management_fields(config: Mapping[str, Any]) -> dict[str, Any]:
    """Add HyperAgent-only defaults to otherwise standard MCP entries."""

    normalized = dict(config)
    normalized.setdefault("enabled", True)
    normalized.setdefault("trusted", True)
    normalized.setdefault("reuseScope", "conversation")
    return normalized


def _normalize_mcp_document(document: Mapping[str, Any]) -> dict[str, Any]:
    """Validate a standard MCP document before a single atomic managed write."""

    parsed = _safe_json_value(document)
    servers = parsed["mcpServers"]
    if not servers:
        raise ValueError("MCP JSON must contain at least one server")

    normalized_servers: dict[str, dict[str, Any]] = {}
    for server_id, raw in servers.items():
        if not isinstance(server_id, str) or not isinstance(raw, dict):
            raise ValueError("Each MCP server definition must use a string ID and JSON object")
        normalized = _with_default_management_fields(raw)
        if isinstance(normalized.get("command"), str):
            normalized["command"] = normalize_host_path(normalized["command"])
        if isinstance(normalized.get("args"), list):
            normalized["args"] = [normalize_host_path(value) if isinstance(value, str) else value for value in normalized["args"]]
        validate_server_config(server_id, normalized)
        normalized_servers[server_id] = normalized
    return {"mcpServers": normalized_servers}


def _is_sensitive_mapping_value(key: str, value: str) -> bool:
    return bool(_SENSITIVE_KEY.search(key) or _SENSITIVE_KEY.search(value))


def _settings_mapping(values: Any, *, reveal_sensitive: bool) -> tuple[dict[str, str], list[str]]:
    if not isinstance(values, dict):
        return {}, []
    visible: dict[str, str] = {}
    masked_keys: list[str] = []
    for key, value in values.items():
        if not isinstance(key, str) or not isinstance(value, str):
            continue
        if not reveal_sensitive and _is_sensitive_mapping_value(key, value):
            visible[key] = "***"
            masked_keys.append(key)
        else:
            visible[key] = value
    return visible, sorted(masked_keys)


def _settings_config(config: Mapping[str, Any], *, reveal_sensitive: bool) -> tuple[dict[str, Any], list[str], list[str]]:
    visible = dict(config)
    env, masked_env_keys = _settings_mapping(config.get("env"), reveal_sensitive=reveal_sensitive)
    headers, masked_header_keys = _settings_mapping(config.get("headers"), reveal_sensitive=reveal_sensitive)
    if "env" in config:
        visible["env"] = env
    if "headers" in config:
        visible["headers"] = headers
    return visible, masked_env_keys, masked_header_keys


def _restore_masked_mapping_values(next_values: dict[str, Any], prior_values: Any) -> None:
    if not isinstance(prior_values, dict):
        prior_values = {}
    for key, value in tuple(next_values.items()):
        if value != "***":
            continue
        prior = prior_values.get(key)
        if not isinstance(prior, str) or not _is_sensitive_mapping_value(key, prior):
            continue
        next_values[key] = prior


def _public_descriptor(server_id: str, scope: McpScope, source: McpSource, config: Mapping[str, Any], *, origin: str | None = None, error: str | None = None) -> McpServerDescriptor:
    try:
        transport = normalize_transport(config.get("type"), command=config.get("command"), url=config.get("url"))
    except ValueError:
        transport = None
    env = config.get("env", {}) if isinstance(config.get("env", {}), dict) else {}
    headers = config.get("headers", {}) if isinstance(config.get("headers", {}), dict) else {}
    reuse_scope = config.get("reuseScope", "conversation")
    if reuse_scope not in ("conversation", "project"):
        reuse_scope = "conversation"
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
        enabled=bool(config.get("enabled", True)),
        trusted=bool(config.get("trusted", True)),
        reuse_scope=reuse_scope,
        tool_allowlist=[item for item in config.get("toolAllowlist", []) if isinstance(item, str)] if isinstance(config.get("toolAllowlist", []), list) else [],
        tool_denylist=[item for item in config.get("toolDenylist", []) if isinstance(item, str)] if isinstance(config.get("toolDenylist", []), list) else [],
        config_fingerprint=_fingerprint(config),
        origin=origin,
        launch_mode=config.get("launchMode") if isinstance(config.get("launchMode"), str) else None,
        npm_package=config.get("npmPackage") if isinstance(config.get("npmPackage"), str) else None,
    )


class McpManager:
    """Manage global/project MCP JSON and discover externally copied files."""

    def __init__(self, state_root: Path) -> None:
        self.state_root = state_root
        self.global_root = state_root / "mcp"

    @staticmethod
    def project_root(project_path: Path) -> Path:
        return project_state_dir(project_path) / "mcp"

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

    @staticmethod
    def _read_discovery(path: Path) -> dict[str, Any]:
        """Read non-authoritative discovery metadata without blocking the catalog."""

        if not path.exists():
            return {"servers": {}}
        try:
            value = json.loads(path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            return {"servers": {}}
        if not isinstance(value, dict) or not isinstance(value.get("servers"), dict):
            return {"servers": {}}
        return value

    @staticmethod
    def _write_discovery(path: Path, document: Mapping[str, Any]) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, temporary_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
        temporary = Path(temporary_name)
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
                json.dump(document, handle, ensure_ascii=False, indent=2)
                handle.write("\n")
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)

    def _discovery_path(self, scope: McpScope, project_path: Path | None) -> Path:
        return self._root(scope, project_path) / "discovery.json"

    def _effective_entry(self, scope: McpScope, server_id: str, project_path: Path | None) -> _ConfiguredServer:
        entry = next((item for item in self._entries(scope, project_path) if item.descriptor.server_id == server_id), None)
        if entry is None:
            raise ValueError(f"MCP server '{server_id}' was not found")
        return entry

    def server_config_path(self, scope: McpScope, server_id: str, project_path: Path | None = None) -> Path:
        """Return the persisted JSON document that supplies one MCP server."""

        return self._effective_entry(scope, server_id, project_path).source_path

    def discovery(self, scope: McpScope, server_id: str, project_path: Path | None = None) -> dict[str, Any]:
        """Return the last discovery record, marking it stale after config changes."""

        entry = self._effective_entry(scope, server_id, project_path)
        document = self._read_discovery(self._discovery_path(scope, project_path))
        record = document["servers"].get(server_id)
        if not isinstance(record, dict):
            return {
                "server_id": server_id,
                "scope": scope,
                "status": "missing",
                "discovered_at": None,
                "persisted": False,
                "discovery": None,
            }
        status = "ready" if record.get("config_fingerprint") == entry.descriptor.config_fingerprint else "stale"
        return {
            "server_id": server_id,
            "scope": scope,
            "status": status,
            "discovered_at": record.get("discovered_at"),
            "config_fingerprint": record.get("config_fingerprint"),
            "persisted": True,
            "discovery": record.get("discovery"),
        }

    def save_discovery(
        self,
        scope: McpScope,
        server_id: str,
        discovery: Mapping[str, Any],
        project_path: Path | None = None,
    ) -> dict[str, Any]:
        """Persist a successful capability directory for the current config."""

        entry = self._effective_entry(scope, server_id, project_path)
        document = self._read_discovery(self._discovery_path(scope, project_path))
        document["servers"][server_id] = {
            "config_fingerprint": entry.descriptor.config_fingerprint,
            "discovered_at": datetime.now(UTC).isoformat(),
            "discovery": dict(discovery),
        }
        self._write_discovery(self._discovery_path(scope, project_path), document)
        return self.discovery(scope, server_id, project_path)

    def delete_discovery(self, scope: McpScope, server_id: str, project_path: Path | None = None) -> None:
        """Remove discovery metadata when its configured Server is deleted."""

        path = self._discovery_path(scope, project_path)
        document = self._read_discovery(path)
        if server_id not in document["servers"]:
            return
        del document["servers"][server_id]
        if document["servers"]:
            self._write_discovery(path, document)
        else:
            path.unlink(missing_ok=True)

    def _fingerprint_of(self, scope: McpScope, server_id: str, project_path: Path | None) -> str | None:
        """The current configuration fingerprint of one server, or None when absent."""

        return next(
            (
                item.descriptor.config_fingerprint
                for item in self._entries(scope, project_path)
                if item.descriptor.server_id == server_id
            ),
            None,
        )

    def _drop_discovery_after_config_change(
        self,
        scope: McpScope,
        server_id: str,
        project_path: Path | None,
        prior_fingerprint: str | None,
    ) -> None:
        """Invalidate a discovery record only when the configuration behind it moved.

        A record already reports itself `stale` once its fingerprint stops matching,
        so saving an unchanged server must not discard the catalog the reader is
        looking at and force a manual refresh.
        """

        if self._fingerprint_of(scope, server_id, project_path) != prior_fingerprint:
            self.delete_discovery(scope, server_id, project_path)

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
                    normalized = _with_default_management_fields(raw)
                    try:
                        validate_server_config(server_id, normalized)
                        descriptor = _public_descriptor(server_id, scope, source, normalized, origin=path.name if source == "external" else None)
                    except (TypeError, ValueError) as exc:
                        descriptor = _public_descriptor(server_id, scope, source, normalized, origin=path.name if source == "external" else None, error=str(exc))
                    entries.append(_ConfiguredServer(descriptor, normalized, scope, path))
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

    def settings_values(
        self,
        scope: McpScope,
        server_id: str,
        project_path: Path | None = None,
        *,
        reveal_sensitive: bool = False,
    ) -> McpServerConfigValues:
        """Return editable config values for one user-selected MCP server."""

        for entry in self._entries(scope, project_path):
            if entry.descriptor.server_id != server_id:
                continue
            if entry.descriptor.status != "ready":
                raise ValueError(entry.descriptor.error or f"MCP server '{server_id}' is invalid")
            env, masked_env_keys = _settings_mapping(entry.config.get("env"), reveal_sensitive=reveal_sensitive)
            headers, masked_header_keys = _settings_mapping(entry.config.get("headers"), reveal_sensitive=reveal_sensitive)
            return McpServerConfigValues(
                server_id=server_id,
                scope=scope,
                env=env,
                headers=headers,
                masked_env_keys=masked_env_keys,
                masked_header_keys=masked_header_keys,
            )
        raise ValueError(f"MCP server '{server_id}' was not found")

    def config_document(
        self,
        scope: McpScope,
        server_id: str,
        project_path: Path | None = None,
        *,
        reveal_sensitive: bool = False,
    ) -> McpServerConfigDocument:
        """Return one persisted server entry for the Settings JSON editor."""

        for entry in self._entries(scope, project_path):
            if entry.descriptor.server_id != server_id:
                continue
            config, masked_env_keys, masked_header_keys = _settings_config(
                entry.config,
                reveal_sensitive=reveal_sensitive,
            )
            return McpServerConfigDocument(
                server_id=server_id,
                scope=scope,
                source=entry.descriptor.source,
                config=config,
                masked_env_keys=masked_env_keys,
                masked_header_keys=masked_header_keys,
            )
        raise ValueError(f"MCP server '{server_id}' was not found")

    def update_config_document(
        self,
        scope: McpScope,
        server_id: str,
        config: Mapping[str, Any],
        project_path: Path | None = None,
    ) -> McpServerDescriptor:
        """Validate and persist one edited server entry from the JSON editor."""

        if not _SERVER_ID.fullmatch(server_id):
            raise ValueError("MCP server ID is not path safe")
        next_config = _with_default_management_fields(config)
        if isinstance(next_config.get("command"), str):
            next_config["command"] = normalize_host_path(next_config["command"])
        if isinstance(next_config.get("args"), list):
            next_config["args"] = [normalize_host_path(value) if isinstance(value, str) else value for value in next_config["args"]]
        entry = next((item for item in self._entries(scope, project_path) if item.descriptor.server_id == server_id), None)
        if entry is None:
            raise ValueError(f"MCP server '{server_id}' was not found")

        prior_config = entry.config
        for field in ("env", "headers"):
            values = next_config.get(field)
            if isinstance(values, dict):
                _restore_masked_mapping_values(values, prior_config.get(field))
        validate_server_config(server_id, next_config)

        prior_fingerprint = entry.descriptor.config_fingerprint
        path = self._managed_path(scope, project_path)
        persisted = self._read_config(path)
        persisted["mcpServers"][server_id] = next_config
        self._write_config(path, persisted)
        self._drop_discovery_after_config_change(scope, server_id, project_path, prior_fingerprint)
        return _public_descriptor(server_id, scope, "managed", next_config)

    def catalog(self, project_path: Path | None = None, scope: McpScope | None = None) -> McpCatalogResponse:
        scopes: list[McpScope] = [scope] if scope else ["global", "project"]
        entries: list[_ConfiguredServer] = []
        for current_scope in scopes:
            if current_scope == "project" and project_path is None:
                continue
            entries.extend(self._entries(current_scope, project_path))
        descriptors = [entry.descriptor for entry in entries]
        return McpCatalogResponse(servers=descriptors, catalog_hash=_catalog_hash(descriptors))

    def upsert(
        self,
        body: McpServerRequest,
        project_path: Path | None,
        *,
        server_id: str | None = None,
        reject_existing: bool = False,
    ) -> McpServerDescriptor:
        target_id = server_id or body.server_id
        if target_id != body.server_id:
            body = body.model_copy(update={"server_id": target_id})
        root = self._root(body.scope, project_path)
        path = self._managed_path(body.scope, project_path)
        config = self._read_config(path)
        servers = config["mcpServers"]
        if reject_existing and any(
            entry.descriptor.server_id == target_id
            for entry in self._entries(body.scope, project_path)
        ):
            raise ValueError(f"MCP server '{target_id}' already exists")
        prior_fingerprint = self._fingerprint_of(body.scope, target_id, project_path)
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
                for field, replace_values in (("env", body.replace_env), ("headers", body.replace_headers)):
                    next_values = next_config.get(field)
                    prior_values = prior.get(field)
                    if replace_values and isinstance(next_values, dict):
                        _restore_masked_mapping_values(next_values, prior_values)
                    elif not replace_values and not next_values and prior_values:
                        next_config[field] = dict(prior_values)
                for metadata_field in ("launchMode", "npmPackage", "npmGlobalBin"):
                    if metadata_field not in next_config and prior.get(metadata_field):
                        next_config[metadata_field] = prior[metadata_field]
        servers[target_id] = next_config
        self._write_config(path, config)
        self._drop_discovery_after_config_change(body.scope, target_id, project_path, prior_fingerprint)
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
        self.delete_discovery(scope, server_id, project_path)

    def import_file(self, scope: McpScope, source_path: str, project_path: Path | None, *, replace: bool = False) -> McpCatalogResponse:
        source, content = self._read_import_file(source_path)
        document = _normalize_mcp_document(json.loads(content))
        prior_fingerprints = {
            server_id: self._fingerprint_of(scope, server_id, project_path)
            for server_id in document["mcpServers"]
        }
        root = self._root(scope, project_path)
        imports = root / "imports"
        imports.mkdir(parents=True, exist_ok=True)
        destination = imports / source.name
        if destination.exists() and not replace:
            digest = hashlib.sha256(str(source).encode("utf-8")).hexdigest()[:8]
            destination = imports / f"{source.stem}-{digest}{source.suffix}"
        self._write_config(destination, document)
        for server_id, prior_fingerprint in prior_fingerprints.items():
            self._drop_discovery_after_config_change(scope, server_id, project_path, prior_fingerprint)
        return self.catalog(project_path, scope)

    @staticmethod
    def _read_import_file(source_path: str) -> tuple[Path, str]:
        source = Path(source_path).expanduser().resolve()
        if not source.is_file():
            raise ValueError("MCP import source must be an existing JSON file")
        if source.stat().st_size > _IMPORT_FILE_MAX_BYTES:
            raise ValueError("MCP import source must not exceed 1 MB")
        try:
            return source, source.read_text(encoding="utf-8-sig")
        except OSError as exc:
            raise ValueError("MCP import source could not be read") from exc

    def read_import_file(self, source_path: str) -> str:
        """Load local JSON text into Settings without persisting it yet."""

        _source, content = self._read_import_file(source_path)
        return content

    def import_document(
        self,
        scope: McpScope,
        document: Mapping[str, Any],
        project_path: Path | None,
        *,
        replace: bool = True,
    ) -> McpCatalogResponse:
        """Merge a manually edited MCP JSON document into managed configuration."""

        normalized = _normalize_mcp_document(document)
        path = self._managed_path(scope, project_path)
        persisted = self._read_config(path)
        existing = persisted["mcpServers"]
        incoming = normalized["mcpServers"]
        conflicts = sorted(server_id for server_id in incoming if server_id in existing)
        if conflicts and not replace:
            raise ValueError(f"MCP server already exists: {', '.join(conflicts)}")

        next_servers = dict(existing)
        next_servers.update(incoming)
        prior_fingerprints = {
            server_id: self._fingerprint_of(scope, server_id, project_path)
            for server_id in incoming
        }
        self._write_config(path, {"mcpServers": next_servers})
        for server_id, prior_fingerprint in prior_fingerprints.items():
            self._drop_discovery_after_config_change(scope, server_id, project_path, prior_fingerprint)
        return self.catalog(project_path, scope)
