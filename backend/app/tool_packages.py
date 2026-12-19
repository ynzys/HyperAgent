"""Register local CLIs and install structured Tool packages for Run ToolBundles."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from typing import Any, Literal

from jsonschema import Draft202012Validator
from pydantic import BaseModel, ConfigDict, Field

from .models import Project
from .product import PRODUCT_NAME, project_state_dir
from .project_scripts import _terminate_process_tree
from .skills import _assert_tree_is_safe, _copy_skill_tree, _tree_fingerprint, _validated_git_repository_url, _safe_subdirectory
from .tooling import ToolBinding, ToolBundle

ToolScope = Literal["global", "project"]
_TOOL_ID = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
_TOOL_NAME = re.compile(r"^[a-z][a-z0-9_]{0,63}$")
_TOOL_VERSION = re.compile(r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)(?:[-+][0-9A-Za-z.-]+)?$")
_MAX_INPUT_BYTES = 1024 * 1024
_MAX_OUTPUT_BYTES = 256 * 1024
_MAX_TIMEOUT_SECONDS = 120
_DEFAULT_TIMEOUT_SECONDS = 120
_MAX_DECLARED_TIMEOUT_SECONDS = 1800
_MAX_JSON_DEPTH = 64
_CLI_EXECUTABLE = re.compile(r"^[A-Za-z0-9_.+-]{1,128}$")
_GENERIC_CLI_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["args"],
    "properties": {
        "args": {
            "type": "array",
            "maxItems": 64,
            "items": {"type": "string", "maxLength": 4096},
            "description": "Command-line arguments. Each array item is passed as one argument.",
        },
    },
}

# Terminal control is intentionally opt-in for model Runs. The right-side
# preview terminal remains available to the user independently of this state.
_DEFAULT_DISABLED_BUILTIN_TOOLS = frozenset({"manage_terminal"})


class ToolPackageDescriptor(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    version: str
    description: str
    scope: ToolScope
    source: str
    kind: Literal["package", "cli"] = "package"
    status: Literal["ready", "invalid"] = "ready"
    content_hash: str
    resource_count: int = Field(ge=0)
    enabled: bool = False
    trusted: bool = False
    tools: list[dict[str, Any]] = Field(default_factory=list)
    error: str | None = None


def _safe_relative_file(root: Path, value: str, label: str) -> Path:
    normalized = value.replace("\\", "/")
    path = Path(normalized)
    if (
        not normalized
        or path.is_absolute()
        or ":" in normalized
        or "\x00" in normalized
        or any(part in {"", ".", ".."} for part in normalized.split("/"))
    ):
        raise ValueError(f"{label} must be a safe package-relative file path")
    target = (root / Path(*normalized.split("/"))).resolve()
    try:
        target.relative_to(root.resolve())
    except ValueError as exc:
        raise ValueError(f"{label} must remain inside the package") from exc
    if not target.is_file():
        raise ValueError(f"{label} is missing")
    return target


def _validate_schema(schema: Any) -> dict[str, Any]:
    if not isinstance(schema, dict):
        raise ValueError("Tool input_schema must be a JSON Schema object")
    try:
        Draft202012Validator.check_schema(schema)
    except Exception as exc:
        raise ValueError(f"Invalid tool input_schema: {exc.message if hasattr(exc, 'message') else exc}") from exc
    if schema.get("type") != "object":
        raise ValueError("Tool input_schema must have type 'object'")

    def reject_remote_refs(value: Any) -> None:
        if isinstance(value, dict):
            reference = value.get("$ref")
            if isinstance(reference, str) and not reference.startswith("#/") and reference != "#":
                raise ValueError("Tool schemas cannot use remote $ref values")
            for child in value.values():
                reject_remote_refs(child)
        elif isinstance(value, list):
            for child in value:
                reject_remote_refs(child)

    reject_remote_refs(schema)
    return schema


def parse_tool_package(directory: Path, scope: ToolScope, *, require_directory_name_match: bool = True) -> tuple[ToolPackageDescriptor, dict[str, Any]]:
    root = directory.resolve()
    _assert_tree_is_safe(root)
    manifest_path = root / "tool.json"
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("Tool package must contain a valid UTF-8 tool.json") from exc
    if not isinstance(manifest, dict) or set(manifest) - {"schema_version", "id", "version", "description", "tools"}:
        raise ValueError("tool.json contains unsupported fields")
    if manifest.get("schema_version") != 2 or isinstance(manifest.get("schema_version"), bool):
        raise ValueError("tool.json requires schema_version: 2 with CLI tool definitions")
    package_id = manifest.get("id")
    if not isinstance(package_id, str) or not _TOOL_ID.fullmatch(package_id):
        raise ValueError("tool.json requires a lowercase kebab-case id")
    if require_directory_name_match and package_id != root.name:
        raise ValueError("Tool directory name must match tool.json id")
    version = manifest.get("version")
    description = manifest.get("description")
    if not isinstance(version, str) or not _TOOL_VERSION.fullmatch(version):
        raise ValueError("tool.json requires a semantic version")
    if not isinstance(description, str) or not description.strip() or len(description) > 500:
        raise ValueError("tool.json requires a description of at most 500 characters")
    entries = manifest.get("tools")
    if not isinstance(entries, list) or not entries or len(entries) > 32:
        raise ValueError("tool.json tools must contain between 1 and 32 definitions")
    names: set[str] = set()
    parsed_tools = []
    for index, entry in enumerate(entries):
        if not isinstance(entry, dict) or set(entry) - {"name", "description", "input_schema", "cli", "timeout_seconds"}:
            raise ValueError(f"Tool definition {index + 1} contains unsupported fields")
        if not {"name", "description", "input_schema", "cli"}.issubset(entry):
            raise ValueError(f"Tool definition {index + 1} must contain name, description, input_schema, and cli")
        name = entry.get("name")
        tool_description = entry.get("description")
        if not isinstance(name, str) or not _TOOL_NAME.fullmatch(name) or name in names:
            raise ValueError(f"Tool definition {index + 1} has an invalid or duplicate name")
        if not isinstance(tool_description, str) or not tool_description.strip() or len(tool_description) > 1000:
            raise ValueError(f"Tool '{name}' requires a description of at most 1000 characters")
        cli = entry.get("cli")
        if not isinstance(cli, dict) or set(cli) - {"executable", "args", "working_directory"}:
            raise ValueError(f"Tool '{name}' cli must contain only executable, args, and working_directory")
        executable = cli.get("executable")
        if not isinstance(executable, str) or not executable.strip() or "\x00" in executable or ":" in executable:
            raise ValueError(f"Tool '{name}' cli.executable must be a command name or a package-relative file")
        relative_executable = "/" in executable or "\\" in executable
        if relative_executable:
            _safe_relative_file(root, executable, f"Tool '{name}' CLI executable")
        elif not _CLI_EXECUTABLE.fullmatch(executable):
            raise ValueError(f"Tool '{name}' cli.executable must be a command name or a package-relative file")
        cli_args = cli.get("args", [])
        if not isinstance(cli_args, list) or len(cli_args) > 64 or any(
            not isinstance(argument, str) or "\x00" in argument or len(argument) > 4096
            for argument in cli_args
        ):
            raise ValueError(f"Tool '{name}' cli.args must be a list of at most 64 fixed strings")
        if any(re.search(r"\{(?!package_root\}|project_root\})[^{}]*\}", argument) for argument in cli_args):
            raise ValueError(f"Tool '{name}' CLI arguments may use only {{package_root}} and {{project_root}} placeholders")
        working_directory = cli.get("working_directory", "package")
        if working_directory not in {"package", "project"}:
            raise ValueError(f"Tool '{name}' cli.working_directory must be package or project")
        schema = _validate_schema(entry.get("input_schema"))
        timeout_seconds = entry.get("timeout_seconds", _DEFAULT_TIMEOUT_SECONDS)
        if isinstance(timeout_seconds, bool) or not isinstance(timeout_seconds, int) or not 1 <= timeout_seconds <= _MAX_DECLARED_TIMEOUT_SECONDS:
            raise ValueError(f"Tool '{name}' timeout_seconds must be an integer from 1 to 1800")
        names.add(name)
        parsed_tools.append({
            "name": name,
            "description": tool_description.strip(),
            "input_schema": schema,
            "cli": {
                "executable": executable.replace("\\", "/"),
                "args": list(cli_args),
                "working_directory": working_directory,
            },
            "timeout_seconds": timeout_seconds,
        })
    content_hash, resource_count = _tree_fingerprint(root)
    descriptor = ToolPackageDescriptor(
        id=package_id,
        version=version,
        description=description.strip(),
        scope=scope,
        source="local",
        content_hash=content_hash,
        resource_count=resource_count,
        tools=[{key: value for key, value in item.items() if key != "cli"} for item in parsed_tools],
    )
    return descriptor, {"manifest": manifest, "tools": parsed_tools, "root": root}


class ToolManager:
    """Manage structured Tool packages and direct CLI registrations."""

    def __init__(self, state_root: Path) -> None:
        self.state_root = state_root
        self.global_root = state_root / "tools"
        self._locks_guard = threading.Lock()
        self._locks: dict[str, threading.RLock] = {}
        self._cli_catalog_hashes: dict[tuple[str, int, int, int], str] = {}

    @staticmethod
    def project_root(project: Project) -> Path:
        return project_state_dir(project.canonical_path) / "tools"

    def _root(self, scope: ToolScope, project: Project | None) -> Path:
        if scope == "global":
            return self.global_root
        if project is None:
            raise ValueError("A project is required for project-scoped tools")
        return self.project_root(project)

    def _lock(self, scope: ToolScope, project: Project | None) -> threading.RLock:
        key = f"{scope}:{project.id if project else ''}"
        with self._locks_guard:
            return self._locks.setdefault(key, threading.RLock())

    def _settings_path(self, scope: ToolScope, project: Project | None) -> Path:
        return self._root(scope, project) / ".tool-settings.json"

    @property
    def _builtin_settings_path(self) -> Path:
        return self.state_root / ".builtin-tool-settings.json"

    def _builtin_settings(self) -> dict[str, dict[str, Any]]:
        try:
            value = json.loads(self._builtin_settings_path.read_text(encoding="utf-8"))
            capabilities = value.get("capabilities", {}) if isinstance(value, dict) else {}
            if isinstance(capabilities, dict):
                return {
                    capability: state
                    for capability, state in capabilities.items()
                    if isinstance(capability, str) and isinstance(state, dict)
                }
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            pass
        return {}

    def _write_builtin_settings(self, capabilities: dict[str, dict[str, Any]]) -> None:
        path = self._builtin_settings_path
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(".tmp")
        temporary.write_text(
            json.dumps({"version": 1, "capabilities": capabilities}, ensure_ascii=False, indent=2, sort_keys=True),
            encoding="utf-8",
            newline="\n",
        )
        os.replace(temporary, path)

    def builtin_capability_enabled(self, capability: str) -> bool:
        return bool(self._builtin_settings().get(capability, {}).get("enabled", True))

    def builtin_tool_enabled(self, capability: str, tool_name: str) -> bool:
        state = self._builtin_settings().get(capability, {})
        tools = state.get("tools", {})
        if isinstance(tools, dict) and tool_name in tools:
            return bool(tools[tool_name])
        return tool_name not in _DEFAULT_DISABLED_BUILTIN_TOOLS

    def builtin_catalog_state(self, capability: str, tool_names: list[str] | tuple[str, ...]) -> dict[str, Any]:
        return {
            "enabled": self.builtin_capability_enabled(capability),
            "tools": {
                name: {"enabled": self.builtin_tool_enabled(capability, name)}
                for name in tool_names
            },
        }

    def set_builtin_capability_enabled(self, capability: str, *, enabled: bool) -> dict[str, Any]:
        with self._lock("builtin", None):
            capabilities = self._builtin_settings()
            state = capabilities.setdefault(capability, {})
            state["enabled"] = enabled
            self._write_builtin_settings(capabilities)
        return {"enabled": enabled}

    def set_builtin_tool_enabled(self, capability: str, tool_name: str, *, enabled: bool) -> dict[str, Any]:
        with self._lock("builtin", None):
            capabilities = self._builtin_settings()
            state = capabilities.setdefault(capability, {})
            tools = state.setdefault("tools", {})
            if not isinstance(tools, dict):
                tools = {}
                state["tools"] = tools
            tools[tool_name] = enabled
            self._write_builtin_settings(capabilities)
        return {"enabled": enabled}

    def _registered_clis_path(self, scope: ToolScope, project: Project | None) -> Path:
        return self._root(scope, project) / ".registered-clis.json"

    def _registered_clis(self, scope: ToolScope, project: Project | None) -> dict[str, dict[str, Any]]:
        try:
            payload = json.loads(self._registered_clis_path(scope, project).read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            return {}
        clis = payload.get("clis", {}) if isinstance(payload, dict) else {}
        if not isinstance(clis, dict):
            return {}
        return {
            package_id: item
            for package_id, item in clis.items()
            if isinstance(package_id, str) and isinstance(item, dict)
        }

    def _write_registered_clis(
        self,
        scope: ToolScope,
        project: Project | None,
        clis: dict[str, dict[str, Any]],
    ) -> None:
        path = self._registered_clis_path(scope, project)
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(".tmp")
        temporary.write_text(
            json.dumps({"version": 1, "clis": clis}, ensure_ascii=False, indent=2, sort_keys=True),
            encoding="utf-8",
            newline="\n",
        )
        os.replace(temporary, path)

    @staticmethod
    def _resolve_cli_command(executable: str) -> tuple[list[str], Path]:
        candidate = Path(executable).expanduser()
        if candidate.is_file():
            resolved = candidate.resolve()
            suffix = resolved.suffix.lower()
            if suffix in {".py", ".pyw"}:
                command = [sys.executable, str(resolved)]
            elif suffix in {".js", ".mjs", ".cjs"}:
                node = shutil.which("node")
                if not node:
                    raise ValueError("Node.js is required to run this CLI entrypoint")
                command = [node, str(resolved)]
            elif suffix in {".cmd", ".bat", ".ps1"}:
                raise ValueError("Shell script entrypoints are not supported. Register a native executable or Python/Node.js script.")
            else:
                command = [str(resolved)]
            return command, resolved
        resolved_executable = shutil.which(executable)
        if not resolved_executable:
            raise ValueError(f"CLI executable '{executable}' was not found")
        resolved = Path(resolved_executable).resolve()
        if resolved.suffix.lower() in {".cmd", ".bat", ".ps1"}:
            raise ValueError(
                f"CLI '{executable}' resolves to a shell script. Register its native executable or script entrypoint instead."
            )
        return [str(resolved)], resolved

    @staticmethod
    def _file_hash(path: Path) -> str:
        digest = hashlib.sha256()
        with path.open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(chunk)
        return digest.hexdigest()

    @staticmethod
    def _generic_cli_tool(description: str) -> dict[str, Any]:
        full_description = description.strip() or "Run this CLI with an argument array."
        full_description += " If usage is unclear, pass --help as an argument and use the CLI output as reference when supported."
        return {
            "name": "run_cli",
            "description": full_description,
            "input_schema": _GENERIC_CLI_SCHEMA,
        }

    def bundled_cli_resource(
        self,
        agent_root: Path,
        executable_path: Path,
        *,
        agent_name: str,
    ) -> dict[str, Any]:
        root = agent_root.resolve()
        executable = executable_path.resolve()
        try:
            relative_path = executable.relative_to(root).as_posix()
        except ValueError as exc:
            raise ValueError("Bundled CLI executable must stay inside its Agent package") from exc
        package_id = self._cli_id_from_path(executable)
        command, resolved_executable = self._resolve_cli_command(str(executable))
        del command
        description = (
            f"Run the {package_id} CLI bundled with Agent '{agent_name}'. "
            "Pass each command-line argument as one item in args. Use the Agent instructions for its usage, "
            "or pass --help when syntax needs to be inspected."
        )
        return {
            "reference": f"agent/{agent_name}/{relative_path}",
            "root": str(resolved_executable.parent),
            "content_hash": self._file_hash(resolved_executable),
            "version": "0.0.0",
            "id": package_id,
            "scope": "agent",
            "tool_prefix": f"agent_{agent_name.replace('-', '_')}_{package_id.replace('-', '_')}",
            "kind": "cli",
            "cli_registration": {
                "executable": str(resolved_executable),
                "description": description,
                "content_hash": self._file_hash(resolved_executable),
                "timeout_seconds": _DEFAULT_TIMEOUT_SECONDS,
            },
            "tools": [self._generic_cli_tool(description)],
            "capability_ref": f"agent-tool:{agent_name}:{package_id}",
        }

    def register_cli(
        self,
        scope: ToolScope,
        package_id: str,
        executable: str,
        *,
        description: str = "",
        project: Project | None = None,
        replace: bool = False,
    ) -> ToolPackageDescriptor:
        self._validate_package_id(package_id)
        _command, executable_path = self._resolve_cli_command(executable.strip())
        content_hash = self._file_hash(executable_path)
        record = {
            "executable": str(executable_path),
            "description": description.strip(),
            "content_hash": content_hash,
            "enabled": True,
            "trusted": True,
        }
        with self._lock(scope, project):
            registered = self._registered_clis(scope, project)
            if package_id in registered and not replace:
                raise ValueError(f"CLI '{package_id}' is already registered in the {scope} scope")
            if (self._root(scope, project) / package_id).exists():
                raise ValueError(f"A Tool package with ID '{package_id}' already exists in the {scope} scope")
            registered[package_id] = record
            self._write_registered_clis(scope, project, registered)
        return self._registered_cli_descriptor(package_id, scope, record)

    def _registered_cli_descriptor(
        self,
        package_id: str,
        scope: ToolScope,
        record: dict[str, Any],
        *,
        use_catalog_hash_cache: bool = False,
    ) -> ToolPackageDescriptor:
        executable_path = Path(str(record.get("executable", "")))
        current_hash = ""
        try:
            if executable_path.is_file():
                if use_catalog_hash_cache:
                    stat = executable_path.stat()
                    signature = (
                        str(executable_path.resolve()),
                        stat.st_size,
                        stat.st_mtime_ns,
                        stat.st_ctime_ns,
                    )
                    with self._locks_guard:
                        current_hash = self._cli_catalog_hashes.get(signature, "")
                    if not current_hash:
                        current_hash = self._file_hash(executable_path)
                        with self._locks_guard:
                            self._cli_catalog_hashes = {
                                key: value
                                for key, value in self._cli_catalog_hashes.items()
                                if key[0] != signature[0]
                            }
                            self._cli_catalog_hashes[signature] = current_hash
                else:
                    # Runtime resolution and trust changes always verify the current bytes.
                    current_hash = self._file_hash(executable_path)
        except OSError:
            current_hash = ""
        trusted = bool(record.get("trusted")) and current_hash == record.get("content_hash")
        if not executable_path.is_file():
            error = "Registered CLI executable is unavailable"
        elif not trusted:
            error = "Registered CLI changed since it was trusted"
        else:
            error = None
        description = str(record.get("description", "")) or f"Run the {package_id} CLI."
        tool = self._generic_cli_tool(description)
        return ToolPackageDescriptor(
            id=package_id,
            version="0.0.0",
            description=description,
            scope=scope,
            source="cli",
            kind="cli",
            status="ready" if executable_path.is_file() and trusted else "invalid",
            content_hash=current_hash,
            resource_count=1,
            enabled=bool(record.get("enabled")) and trusted,
            trusted=trusted,
            tools=[tool],
            error=error,
        )

    def _parse_directory(self, directory: Path, scope: ToolScope, *, require_directory_name_match: bool = True) -> ToolPackageDescriptor:
        return parse_tool_package(directory, scope, require_directory_name_match=require_directory_name_match)[0]

    def tool_directory(self, scope: ToolScope, package_id: str, project: Project | None = None) -> Path:
        self._validate_package_id(package_id)
        registered_cli = self._registered_clis(scope, project).get(package_id)
        if registered_cli is not None:
            executable_path = Path(str(registered_cli.get("executable", ""))).expanduser().resolve()
            if not executable_path.is_file():
                raise ValueError(f"Registered CLI '{package_id}' is unavailable")
            return executable_path.parent
        directory = (self._root(scope, project) / package_id).resolve()
        try:
            directory.relative_to(self._root(scope, project).resolve())
        except ValueError as exc:
            raise ValueError("Tool package path escaped its managed directory") from exc
        _assert_tree_is_safe(directory)
        return directory

    @staticmethod
    def _validate_package_id(package_id: str) -> None:
        if not _TOOL_ID.fullmatch(package_id):
            raise ValueError("Tool package ID must be lowercase kebab-case")

    @staticmethod
    def _cli_id_from_path(path: Path) -> str:
        package_id = re.sub(r"[^a-z0-9]+", "-", path.stem.lower()).strip("-")
        ToolManager._validate_package_id(package_id)
        return package_id

    def _settings(self, scope: ToolScope, project: Project | None) -> dict[str, dict[str, Any]]:
        try:
            value = json.loads(self._settings_path(scope, project).read_text(encoding="utf-8"))
            packages = value.get("packages", {}) if isinstance(value, dict) else {}
            if isinstance(packages, dict):
                return {
                    key: {**item, "enabled": bool(item.get("enabled")), "trusted": bool(item.get("trusted"))}
                    for key, item in packages.items()
                    if isinstance(key, str) and isinstance(item, dict)
                }
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            pass
        return {}

    def _write_settings(self, scope: ToolScope, project: Project | None, value: dict[str, dict[str, Any]]) -> None:
        path = self._settings_path(scope, project)
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(".tmp")
        temporary.write_text(json.dumps({"version": 1, "packages": value}, indent=2, sort_keys=True), encoding="utf-8", newline="\n")
        os.replace(temporary, path)

    def catalog(self, scope: ToolScope, project: Project | None = None) -> list[ToolPackageDescriptor]:
        root = self._root(scope, project)
        settings = self._settings(scope, project)
        descriptors = []
        if root.is_dir():
            for directory in sorted((item for item in root.iterdir() if item.is_dir() and not item.name.startswith(".")), key=lambda item: item.name):
                try:
                    descriptor, _package = parse_tool_package(directory, scope)
                    state = settings.get(descriptor.id, {})
                    trusted = state.get("trusted", False) and state.get("content_hash") == descriptor.content_hash
                    descriptors.append(descriptor.model_copy(update={"enabled": state.get("enabled", False) and trusted, "trusted": trusted, "source": state.get("source", "local")}))
                except (OSError, RuntimeError, ValueError) as exc:
                    descriptors.append(ToolPackageDescriptor(
                        id=directory.name if _TOOL_ID.fullmatch(directory.name) else "invalid-package",
                        version="0.0.0", description="Invalid tool package", scope=scope,
                        source="local", status="invalid", content_hash="", resource_count=0,
                        error=str(exc),
                    ))
        descriptors.extend(
            self._registered_cli_descriptor(package_id, scope, record, use_catalog_hash_cache=True)
            for package_id, record in sorted(self._registered_clis(scope, project).items())
        )
        return descriptors

    def install_local(self, scope: ToolScope, source_path: str, *, project: Project | None = None, replace: bool = False, require_existing: bool = False, provenance: dict[str, Any] | None = None) -> ToolPackageDescriptor:
        source = Path(source_path).expanduser().resolve()
        if not source.is_dir():
            raise ValueError("Local Tool package must be an existing directory")
        descriptor, _ = parse_tool_package(source, scope, require_directory_name_match=False)
        root = self._root(scope, project)
        if descriptor.id in self._registered_clis(scope, project):
            raise ValueError(f"A CLI with ID '{descriptor.id}' is already registered in the {scope} scope")
        destination = root / descriptor.id
        with self._lock(scope, project):
            if require_existing and not destination.is_dir():
                raise ValueError(f"Tool package '{descriptor.id}' was not found in the {scope} directory")
            if destination.exists() and not replace:
                raise ValueError(f"Tool package '{descriptor.id}' already exists in the {scope} directory")
            if source == destination.resolve():
                raise ValueError("A Tool package cannot be installed from its destination directory")
            root.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(prefix=f"{PRODUCT_NAME.lower()}-tool-install-", dir=root.parent) as temporary:
                staged = Path(temporary) / descriptor.id
                _copy_skill_tree(source, staged)
                parse_tool_package(staged, scope)
                backup = root / f".{descriptor.id}.backup"
                if backup.exists():
                    shutil.rmtree(backup)
                if destination.exists():
                    os.replace(destination, backup)
                try:
                    os.replace(staged, destination)
                except Exception:
                    if backup.exists():
                        os.replace(backup, destination)
                    raise
                if backup.exists():
                    shutil.rmtree(backup)
            settings = self._settings(scope, project)
            settings[descriptor.id] = {
                "enabled": True,
                "trusted": True,
                "content_hash": descriptor.content_hash,
                **(provenance or {"source": "local", "path": str(source)}),
            }
            self._write_settings(scope, project, settings)
            installed = parse_tool_package(destination, scope)[0]
            return installed.model_copy(update={
                "source": settings[descriptor.id].get("source", "local"),
                "enabled": True,
                "trusted": True,
            })

    def install_git(self, scope: ToolScope, url: str, *, ref: str | None = None, subdirectory: str | None = None, project: Project | None = None, replace: bool = False) -> ToolPackageDescriptor:
        normalized_url = _validated_git_repository_url(url)
        with tempfile.TemporaryDirectory(prefix=f"{PRODUCT_NAME.lower()}-tool-git-") as temporary:
            checkout = Path(temporary) / "repository"
            command = ["git", "clone", "--depth", "1"]
            if ref:
                command.extend(["--branch", ref.strip()])
            command.extend(["--", normalized_url, str(checkout)])
            try:
                result = subprocess.run(command, capture_output=True, text=True, timeout=120, check=False)
            except (OSError, subprocess.TimeoutExpired) as exc:
                raise ValueError(f"Unable to clone Tool repository: {exc}") from exc
            if result.returncode:
                raise ValueError((result.stderr or result.stdout or "git clone failed").strip())
            source = _safe_subdirectory(checkout, subdirectory)
            return self.install_local(
                scope,
                str(source),
                project=project,
                replace=replace,
                provenance={
                    "source": "git",
                    "url": normalized_url,
                    "ref": ref.strip() if ref else None,
                    "subdirectory": subdirectory.strip() if subdirectory else None,
                },
            )

    def refresh_git(self, scope: ToolScope, package_id: str, project: Project | None = None) -> ToolPackageDescriptor:
        state = self._settings(scope, project).get(package_id, {})
        if state.get("source") != "git" or not isinstance(state.get("url"), str):
            raise ValueError(f"Tool package '{package_id}' has no Git installation source")
        return self.install_git(
            scope,
            state["url"],
            ref=state.get("ref") if isinstance(state.get("ref"), str) else None,
            subdirectory=state.get("subdirectory") if isinstance(state.get("subdirectory"), str) else None,
            project=project,
            replace=True,
        )

    def set_trust(self, scope: ToolScope, package_id: str, *, trusted: bool, project: Project | None = None) -> ToolPackageDescriptor:
        self._validate_package_id(package_id)
        with self._lock(scope, project):
            registered_clis = self._registered_clis(scope, project)
            if package_id in registered_clis:
                record = registered_clis[package_id]
                executable_path = Path(str(record.get("executable", ""))).expanduser().resolve()
                if not executable_path.is_file():
                    raise ValueError(f"Registered CLI '{package_id}' is unavailable")
                record["content_hash"] = self._file_hash(executable_path)
                record["trusted"] = trusted
                if not trusted:
                    record["enabled"] = False
                registered_clis[package_id] = record
                self._write_registered_clis(scope, project, registered_clis)
                return self._registered_cli_descriptor(package_id, scope, record)
            descriptor, _ = parse_tool_package(self._root(scope, project) / package_id, scope)
            settings = self._settings(scope, project)
            current = settings.get(package_id, {"enabled": False, "trusted": False})
            current["trusted"] = trusted
            if not trusted:
                current["enabled"] = False
            current["content_hash"] = descriptor.content_hash
            settings[package_id] = current
            self._write_settings(scope, project, settings)
            return descriptor.model_copy(update={**current})

    def set_enabled(self, scope: ToolScope, package_id: str, *, enabled: bool, project: Project | None = None) -> ToolPackageDescriptor:
        self._validate_package_id(package_id)
        with self._lock(scope, project):
            registered_clis = self._registered_clis(scope, project)
            if package_id in registered_clis:
                record = registered_clis[package_id]
                descriptor = self._registered_cli_descriptor(package_id, scope, record)
                if enabled and not descriptor.trusted:
                    raise ValueError("Review and trust this CLI before enabling it")
                record["enabled"] = enabled
                registered_clis[package_id] = record
                self._write_registered_clis(scope, project, registered_clis)
                return self._registered_cli_descriptor(package_id, scope, record)
            descriptor, _ = parse_tool_package(self._root(scope, project) / package_id, scope)
            settings = self._settings(scope, project)
            current = settings.get(package_id, {"enabled": False, "trusted": False})
            if enabled and not current.get("trusted"):
                raise ValueError("Review and trust this Tool package before enabling it")
            current["enabled"] = enabled
            current["content_hash"] = descriptor.content_hash
            settings[package_id] = current
            self._write_settings(scope, project, settings)
            return descriptor.model_copy(update={**current})

    def delete(self, scope: ToolScope, package_id: str, project: Project | None = None) -> None:
        self._validate_package_id(package_id)
        with self._lock(scope, project):
            registered_clis = self._registered_clis(scope, project)
            if package_id in registered_clis:
                registered_clis.pop(package_id)
                self._write_registered_clis(scope, project, registered_clis)
                return
            root = self._root(scope, project)
            directory = root / package_id
            _assert_tree_is_safe(directory)
            shutil.rmtree(directory)
            settings = self._settings(scope, project)
            settings.pop(package_id, None)
            self._write_settings(scope, project, settings)

    def resolve(self, references: list[str] | tuple[str, ...], project: Project | None = None) -> list[dict[str, Any]]:
        resolved = []
        for reference in references:
            scope, separator, package_id = reference.partition("/")
            if not separator or scope not in {"global", "project"} or not _TOOL_ID.fullmatch(package_id):
                raise ValueError(f"Invalid Tool reference '{reference}'")
            scopes = (scope,)
            found = None
            for selected_scope in scopes:
                if selected_scope == "project" and project is None:
                    continue
                settings = self._settings(selected_scope, project)
                state = settings.get(package_id, {})
                registered_cli = self._registered_clis(selected_scope, project).get(package_id)
                if registered_cli is not None:
                    descriptor = self._registered_cli_descriptor(package_id, selected_scope, registered_cli)
                    if not descriptor.enabled or not descriptor.trusted:
                        continue
                    found = {
                        "reference": f"{selected_scope}/{package_id}",
                        "root": str(Path(str(registered_cli["executable"])).parent),
                        "content_hash": descriptor.content_hash,
                        "version": descriptor.version,
                        "id": package_id,
                        "scope": selected_scope,
                        "tool_prefix": f"{selected_scope.replace('-', '_')}_{package_id.replace('-', '_')}",
                        "kind": "cli",
                        "cli_registration": registered_cli,
                        "tools": [self._generic_cli_tool(
                            str(registered_cli.get("description", "")) or f"Run the {package_id} CLI."
                        )],
                    }
                    break
                if not state.get("enabled") or not state.get("trusted"):
                    continue
                try:
                    descriptor, package = parse_tool_package(self._root(selected_scope, project) / package_id, selected_scope)
                except (OSError, ValueError, RuntimeError):
                    continue
                if state.get("content_hash") != descriptor.content_hash:
                    continue
                found = {
                    "reference": f"{selected_scope}/{package_id}",
                    "root": str(package["root"]),
                    "content_hash": descriptor.content_hash,
                    "version": descriptor.version,
                    "id": package_id,
                    "scope": selected_scope,
                    "tool_prefix": f"{selected_scope.replace('-', '_')}_{package_id.replace('-', '_')}",
                    "kind": "package",
                    "tools": package["tools"],
                }
                break
            if found is None:
                raise ValueError(f"Required Tool package '{reference}' is missing, disabled, or untrusted")
            resolved.append(found)
        return resolved

    def create_bundle(
        self,
        resources: list[dict[str, Any]],
        *,
        cancel_event: threading.Event | None = None,
        capability_prefix: str = "local-tool",
        project_root: str | Path | None = None,
    ) -> ToolBundle:
        from langchain_core.tools import StructuredTool

        bindings = []
        seen: set[str] = set()
        for resource in resources:
            if resource.get("kind") == "cli":
                binding = self._create_generic_cli_binding(
                    resource,
                    project_root=project_root,
                    cancel_event=cancel_event,
                    capability_prefix=capability_prefix,
                )
                if binding.name in seen:
                    raise ValueError(f"Duplicate local Tool name '{binding.name}'")
                seen.add(binding.name)
                bindings.append(binding)
                continue
            tool_root = Path(str(resource.get("root", ""))).resolve()
            if not tool_root.is_dir():
                raise ValueError("Installed Tool package is no longer available")
            definitions = resource.get("tools")
            if not isinstance(definitions, list):
                raise ValueError("Installed Tool definitions are unavailable")
            scope = str(resource.get("scope", "project"))
            package_id = str(resource.get("id", ""))
            declared_capability_ref = resource.get("capability_ref")
            capability_ref = (
                declared_capability_ref.strip()
                if isinstance(declared_capability_ref, str) and declared_capability_ref.strip()
                else f"{capability_prefix}:{scope}:{package_id}"
            )
            tool_prefix = str(resource.get("tool_prefix") or f"{scope}_{package_id}").replace("-", "_")
            for definition in definitions:
                name = str(definition["name"])
                tool_name = f"tool__{tool_prefix}__{name}"
                if tool_name in seen:
                    raise ValueError(f"Duplicate local Tool name '{tool_name}'")
                seen.add(tool_name)
                cli = definition.get("cli")
                if not isinstance(cli, dict):
                    raise ValueError(f"Tool '{name}' has no CLI definition")
                executable = str(cli.get("executable", ""))
                package_root_value = str(tool_root)
                project_root_value = str(Path(project_root).expanduser().resolve()) if project_root is not None else ""
                def resolve_cli_value(value: str) -> str:
                    if "{project_root}" in value and not project_root_value:
                        raise ValueError(f"Tool '{name}' CLI requires an active project root")
                    return value.replace("{package_root}", package_root_value).replace("{project_root}", project_root_value)

                executable = resolve_cli_value(executable)
                if executable == "python":
                    command_executable = sys.executable
                elif executable.startswith(package_root_value + os.sep) or executable.startswith(package_root_value + "/"):
                    command_executable = str(Path(executable).resolve())
                    try:
                        Path(command_executable).relative_to(tool_root)
                    except ValueError as exc:
                        raise ValueError(f"Tool '{name}' CLI executable must remain inside its package") from exc
                    if not Path(command_executable).is_file():
                        raise ValueError(f"Tool '{name}' CLI executable is unavailable: {executable}")
                elif "/" in executable or "\\" in executable:
                    command_executable = str(_safe_relative_file(tool_root, executable, "Tool CLI executable"))
                else:
                    command_executable = shutil.which(executable) or ""
                if not command_executable:
                    raise ValueError(f"Tool '{name}' CLI executable is unavailable: {executable}")
                cli_args = cli.get("args", [])
                if not isinstance(cli_args, list) or any(not isinstance(argument, str) for argument in cli_args):
                    raise ValueError(f"Tool '{name}' CLI arguments are invalid")
                command = [command_executable, *(resolve_cli_value(argument) for argument in cli_args)]
                schema = _validate_schema(definition["input_schema"])
                validator = Draft202012Validator(schema)
                timeout_seconds = int(definition.get("timeout_seconds", _MAX_TIMEOUT_SECONDS))
                working_directory = str(cli.get("working_directory", "package"))
                if working_directory == "project":
                    if project_root is None:
                        raise ValueError(f"Tool '{name}' requires an active project working directory")
                    tool_cwd = Path(project_root).expanduser().resolve()
                    if not tool_cwd.is_dir():
                        raise ValueError(f"Tool '{name}' project working directory is unavailable")
                else:
                    tool_cwd = tool_root

                def invoke(
                    _command=command,
                    _validator=validator,
                    _cwd=tool_cwd,
                    _timeout_seconds=timeout_seconds,
                    **arguments: Any,
                ) -> str:
                    errors = sorted(_validator.iter_errors(arguments), key=lambda error: list(error.absolute_path))
                    if errors:
                        first = errors[0]
                        location = ".".join(str(part) for part in first.absolute_path) or "arguments"
                        return json.dumps({"ok": False, "error": {"code": "invalid_arguments", "message": f"{location}: {first.message}"}}, ensure_ascii=False)
                    payload = json.dumps(arguments, ensure_ascii=False).encode("utf-8")
                    if len(payload) > _MAX_INPUT_BYTES:
                        return json.dumps({"ok": False, "error": {"code": "input_too_large", "message": "Tool input exceeds the 1 MiB limit."}})
                    process = None
                    try:
                        with tempfile.TemporaryFile() as input_file, tempfile.TemporaryFile() as stdout_file, tempfile.TemporaryFile() as stderr_file:
                            input_file.write(payload)
                            input_file.seek(0)
                            process = subprocess.Popen(
                                _command,
                                cwd=str(_cwd),
                                stdin=input_file,
                                stdout=stdout_file,
                                stderr=stderr_file,
                                shell=False,
                                env={
                                    **os.environ,
                                    "PYTHONUTF8": "1",
                                    "PYTHONNOUSERSITE": "1",
                                    "PYTHONDONTWRITEBYTECODE": "1",
                                },
                                creationflags=(getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)) if os.name == "nt" else 0,
                                start_new_session=os.name != "nt",
                            )
                            started = time.monotonic()
                            while process.poll() is None:
                                if cancel_event is not None and cancel_event.is_set():
                                    _terminate_process_tree(process)
                                    return json.dumps({"ok": False, "error": {"code": "tool_cancelled", "message": "Tool call was cancelled."}})
                                if time.monotonic() - started >= _timeout_seconds:
                                    _terminate_process_tree(process)
                                    return json.dumps({"ok": False, "error": {"code": "tool_timeout", "message": f"Tool timed out after {_timeout_seconds} seconds."}})
                                if (
                                    os.fstat(stdout_file.fileno()).st_size > _MAX_OUTPUT_BYTES
                                    or os.fstat(stderr_file.fileno()).st_size > _MAX_OUTPUT_BYTES
                                ):
                                    _terminate_process_tree(process)
                                    return json.dumps({"ok": False, "error": {"code": "output_too_large", "message": "Tool output exceeds the 256 KiB limit."}})
                                time.sleep(0.025)
                            stdout_size = os.fstat(stdout_file.fileno()).st_size
                            stderr_size = os.fstat(stderr_file.fileno()).st_size
                            if stdout_size > _MAX_OUTPUT_BYTES or stderr_size > _MAX_OUTPUT_BYTES:
                                return json.dumps({"ok": False, "error": {"code": "output_too_large", "message": "Tool output exceeds the 256 KiB limit."}})
                            stdout_file.seek(0)
                            stdout = stdout_file.read(_MAX_OUTPUT_BYTES + 1)
                            stderr = stderr_file.read(2000)
                        if process.returncode:
                            message = stderr.decode("utf-8", "replace") or f"Tool exited with code {process.returncode}."
                            return json.dumps({"ok": False, "error": {"code": "tool_failed", "message": message}}, ensure_ascii=False)
                        try:
                            decoded_stdout = stdout.decode("utf-8")
                            _check_json_depth(decoded_stdout)
                            result = json.loads(decoded_stdout)
                        except (UnicodeDecodeError, json.JSONDecodeError, RecursionError, ValueError):
                            return json.dumps({"ok": False, "error": {"code": "invalid_tool_output", "message": "Tool CLI must return one JSON value within the supported nesting depth."}})
                        return json.dumps({"ok": True, "result": result}, ensure_ascii=False)
                    except OSError as exc:
                        return json.dumps({"ok": False, "error": {"code": "tool_unavailable", "message": str(exc)}}, ensure_ascii=False)
                    finally:
                        if process is not None and process.poll() is None:
                            _terminate_process_tree(process)

                tool = StructuredTool.from_function(
                    func=invoke,
                    name=tool_name,
                    args_schema=schema,
                    description=str(definition["description"]),
                )
                bindings.append(ToolBinding(
                    tool=tool,
                    source="local_tool",
                    requires_approval=True,
                    capability_ref=capability_ref,
                ))
        return ToolBundle(bindings=tuple(bindings))

    def _create_generic_cli_binding(
        self,
        resource: dict[str, Any],
        *,
        project_root: str | Path | None,
        cancel_event: threading.Event | None,
        capability_prefix: str,
    ) -> ToolBinding:
        from langchain_core.tools import StructuredTool

        package_id = str(resource.get("id", "cli"))
        scope = str(resource.get("scope", "global"))
        tool_prefix = str(resource.get("tool_prefix") or f"{scope}_{package_id}").replace("-", "_")
        tool_name = f"tool__{tool_prefix}__run_cli"
        registration = resource.get("cli_registration")
        if not isinstance(registration, dict):
            raise ValueError(f"CLI registration '{package_id}' is invalid")
        executable = str(registration.get("executable", ""))
        command, executable_path = self._resolve_cli_command(executable)
        expected_hash = str(resource.get("content_hash", ""))
        current_hash = self._file_hash(executable_path)
        if not expected_hash or current_hash != expected_hash:
            raise ValueError(f"Registered CLI '{package_id}' changed after it was selected")
        cwd = Path(project_root).expanduser().resolve() if project_root is not None else executable_path.parent
        if not cwd.is_dir():
            raise ValueError(f"CLI '{package_id}' project working directory is unavailable")
        description = str(resource.get("tools", [{}])[0].get("description", ""))
        timeout_seconds = int(registration.get("timeout_seconds", _DEFAULT_TIMEOUT_SECONDS))

        def invoke(args: list[str]) -> str:
            if any(not isinstance(argument, str) or "\x00" in argument or len(argument) > 4096 for argument in args):
                return json.dumps({"error": "Each CLI argument must be a string of at most 4096 characters."})
            command_args = [*command, *args]
            process = None
            try:
                with tempfile.TemporaryFile() as stdout_file, tempfile.TemporaryFile() as stderr_file:
                    process = subprocess.Popen(
                        command_args,
                        cwd=str(cwd),
                        stdin=subprocess.DEVNULL,
                        stdout=stdout_file,
                        stderr=stderr_file,
                        shell=False,
                        env={
                            **os.environ,
                            "PYTHONUTF8": "1",
                            "PYTHONNOUSERSITE": "1",
                            "PYTHONDONTWRITEBYTECODE": "1",
                        },
                        creationflags=(getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)) if os.name == "nt" else 0,
                        start_new_session=os.name != "nt",
                    )
                    started = time.monotonic()
                    while process.poll() is None:
                        if cancel_event is not None and cancel_event.is_set():
                            _terminate_process_tree(process)
                            return json.dumps({"error": "CLI call was cancelled."})
                        if time.monotonic() - started >= timeout_seconds:
                            _terminate_process_tree(process)
                            return json.dumps({"error": f"CLI timed out after {timeout_seconds} seconds."})
                        if (
                            os.fstat(stdout_file.fileno()).st_size > _MAX_OUTPUT_BYTES
                            or os.fstat(stderr_file.fileno()).st_size > _MAX_OUTPUT_BYTES
                        ):
                            _terminate_process_tree(process)
                            return json.dumps({"error": "CLI output exceeds the 256 KiB limit."})
                        time.sleep(0.025)
                    stdout_file.seek(0)
                    stderr_file.seek(0)
                    if (
                        os.fstat(stdout_file.fileno()).st_size > _MAX_OUTPUT_BYTES
                        or os.fstat(stderr_file.fileno()).st_size > _MAX_OUTPUT_BYTES
                    ):
                        return json.dumps({"error": "CLI output exceeds the 256 KiB limit."})
                    stdout = stdout_file.read(_MAX_OUTPUT_BYTES + 1)
                    stderr = stderr_file.read(2000)
                return json.dumps({
                    "exit_code": process.returncode,
                    "stdout": stdout.decode("utf-8", "replace"),
                    "stderr": stderr.decode("utf-8", "replace"),
                }, ensure_ascii=False)
            except OSError as exc:
                return json.dumps({"error": str(exc)}, ensure_ascii=False)
            finally:
                if process is not None and process.poll() is None:
                    _terminate_process_tree(process)

        tool = StructuredTool.from_function(
            func=invoke,
            name=tool_name,
            args_schema=_GENERIC_CLI_SCHEMA,
            description=description,
        )
        return ToolBinding(
            tool=tool,
            source="local_tool",
            requires_approval=True,
            capability_ref=(
                resource["capability_ref"].strip()
                if isinstance(resource.get("capability_ref"), str) and resource["capability_ref"].strip()
                else f"{capability_prefix}:{scope}:{package_id}"
            ),
        )


def _check_json_depth(value: str) -> None:
    depth = 0
    in_string = False
    escaped = False
    for character in value:
        if in_string:
            if escaped:
                escaped = False
            elif character == "\\":
                escaped = True
            elif character == '"':
                in_string = False
            continue
        if character == '"':
            in_string = True
        elif character in "[{":
            depth += 1
            if depth > _MAX_JSON_DEPTH:
                raise ValueError("Tool output exceeds the maximum JSON nesting depth")
        elif character in "]}":
            depth -= 1
