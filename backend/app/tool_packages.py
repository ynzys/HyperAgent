"""Install and run schema-described Python tools as per-Run ToolBundles."""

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
from .product import PRODUCT_NAME, env_name, project_state_dir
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


class ToolPackageDescriptor(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    version: str
    description: str
    scope: ToolScope
    source: str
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
    if manifest.get("schema_version") != 1 or isinstance(manifest.get("schema_version"), bool):
        raise ValueError("tool.json requires schema_version: 1")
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
        if not isinstance(entry, dict) or set(entry) - {"name", "description", "input_schema", "handler", "timeout_seconds"}:
            raise ValueError(f"Tool definition {index + 1} contains unsupported fields")
        if not {"name", "description", "input_schema", "handler"}.issubset(entry):
            raise ValueError(f"Tool definition {index + 1} must contain name, description, input_schema, and handler")
        name = entry.get("name")
        tool_description = entry.get("description")
        if not isinstance(name, str) or not _TOOL_NAME.fullmatch(name) or name in names:
            raise ValueError(f"Tool definition {index + 1} has an invalid or duplicate name")
        if not isinstance(tool_description, str) or not tool_description.strip() or len(tool_description) > 1000:
            raise ValueError(f"Tool '{name}' requires a description of at most 1000 characters")
        handler = entry.get("handler")
        if not isinstance(handler, str) or not handler.lower().endswith(".py"):
            raise ValueError(f"Tool '{name}' handler must be a Python file")
        _safe_relative_file(root, handler, f"Tool '{name}' handler")
        schema = _validate_schema(entry.get("input_schema"))
        timeout_seconds = entry.get("timeout_seconds", _DEFAULT_TIMEOUT_SECONDS)
        if isinstance(timeout_seconds, bool) or not isinstance(timeout_seconds, int) or not 1 <= timeout_seconds <= _MAX_DECLARED_TIMEOUT_SECONDS:
            raise ValueError(f"Tool '{name}' timeout_seconds must be an integer from 1 to 1800")
        names.add(name)
        parsed_tools.append({
            "name": name,
            "description": tool_description.strip(),
            "input_schema": schema,
            "handler": handler.replace("\\", "/"),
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
        tools=[{key: value for key, value in item.items() if key != "handler"} for item in parsed_tools],
    )
    return descriptor, {"manifest": manifest, "tools": parsed_tools, "root": root}


class ToolManager:
    """Manage installable tool package files; execution uses the shared ToolBundle."""

    def __init__(self, state_root: Path) -> None:
        self.state_root = state_root
        self.global_root = state_root / "tools"
        self._locks_guard = threading.Lock()
        self._locks: dict[str, threading.RLock] = {}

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

    def _parse_directory(self, directory: Path, scope: ToolScope, *, require_directory_name_match: bool = True) -> ToolPackageDescriptor:
        return parse_tool_package(directory, scope, require_directory_name_match=require_directory_name_match)[0]

    def tool_directory(self, scope: ToolScope, package_id: str, project: Project | None = None) -> Path:
        self._validate_package_id(package_id)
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
        if not root.is_dir():
            return []
        settings = self._settings(scope, project)
        descriptors = []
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
        return descriptors

    def install_local(self, scope: ToolScope, source_path: str, *, project: Project | None = None, replace: bool = False, require_existing: bool = False, provenance: dict[str, Any] | None = None) -> ToolPackageDescriptor:
        source = Path(source_path).expanduser().resolve()
        if not source.is_dir():
            raise ValueError("Local Tool package must be an existing directory")
        descriptor, _ = parse_tool_package(source, scope, require_directory_name_match=False)
        root = self._root(scope, project)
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
        snapshots = tempfile.TemporaryDirectory(prefix=f"{PRODUCT_NAME.lower()}-tool-run-")
        try:
            snapshot_root = Path(snapshots.name)
            agent_snapshots: dict[str, Path] = {}
            for index, resource in enumerate(resources):
                source_root = Path(str(resource.get("root", ""))).resolve()
                if not source_root.is_dir():
                    raise ValueError("Frozen Tool package is no longer available")
                _assert_tree_is_safe(source_root)
                scope = str(resource.get("scope", "project"))
                parse_scope = scope if scope in {"global", "project"} else "project"
                snapshot_parent = snapshot_root / str(index)
                snapshot_parent.mkdir()
                snapshot_path = snapshot_parent / str(resource.get("id", "tool"))
                shutil.copytree(source_root, snapshot_path, symlinks=False)
                content_hash, _ = _tree_fingerprint(snapshot_path)
                if content_hash != resource.get("content_hash"):
                    raise ValueError("Frozen Tool package changed after the Run was queued")
                _descriptor, package = parse_tool_package(
                    snapshot_path,
                    parse_scope,
                    require_directory_name_match=scope != "agent",
                )
                package_id = str(resource.get("id", ""))
                frozen_agent_root: Path | None = None
                source_agent_root = resource.get("agent_root")
                if scope == "agent" and isinstance(source_agent_root, str) and source_agent_root:
                    source_agent_path = Path(source_agent_root).resolve()
                    agent_key = str(source_agent_path)
                    frozen_agent_root = agent_snapshots.get(agent_key)
                    if frozen_agent_root is None:
                        _assert_tree_is_safe(source_agent_path)
                        agent_snapshot_parent = snapshot_root / f"agent-{index}"
                        shutil.copytree(source_agent_path, agent_snapshot_parent, symlinks=False)
                        agent_hash, _ = _tree_fingerprint(agent_snapshot_parent)
                        if agent_hash != resource.get("agent_package_hash"):
                            raise ValueError("Agent package changed after the Run was queued")
                        frozen_agent_root = agent_snapshot_parent
                        agent_snapshots[agent_key] = frozen_agent_root
                tool_prefix = str(resource.get("tool_prefix") or f"{scope}_{package_id}").replace("-", "_")
                for definition in package["tools"]:
                    name = str(definition["name"])
                    tool_name = f"tool__{tool_prefix}__{name}"
                    if tool_name in seen:
                        raise ValueError(f"Duplicate local Tool name '{tool_name}'")
                    seen.add(tool_name)
                    handler = _safe_relative_file(snapshot_path, str(definition["handler"]), "Tool handler")
                    schema = _validate_schema(definition["input_schema"])
                    validator = Draft202012Validator(schema)
                    timeout_seconds = int(definition.get("timeout_seconds", _MAX_TIMEOUT_SECONDS))
                    handler_environment = {}
                    if scope == "agent" and project_root is not None:
                        handler_environment[env_name("PROJECT_ROOT")] = str(Path(project_root).resolve())
                    if frozen_agent_root is not None:
                        handler_environment[env_name("AGENT_ROOT")] = str(frozen_agent_root)

                    def invoke(
                        _handler=handler,
                        _validator=validator,
                        _tool_name=name,
                        _root=snapshot_path,
                        _timeout_seconds=timeout_seconds,
                        _handler_environment=handler_environment,
                        **arguments: Any,
                    ) -> str:
                        errors = sorted(_validator.iter_errors(arguments), key=lambda error: list(error.absolute_path))
                        if errors:
                            first = errors[0]
                            location = ".".join(str(part) for part in first.absolute_path) or "arguments"
                            return json.dumps({"ok": False, "error": {"code": "invalid_arguments", "message": f"{location}: {first.message}"}}, ensure_ascii=False)
                        payload = json.dumps({"tool": _tool_name, "arguments": arguments}, ensure_ascii=False).encode("utf-8")
                        if len(payload) > _MAX_INPUT_BYTES:
                            return json.dumps({"ok": False, "error": {"code": "input_too_large", "message": "Tool input exceeds the 1 MiB limit."}})
                        process = None
                        try:
                            with tempfile.TemporaryFile() as input_file, tempfile.TemporaryFile() as stdout_file, tempfile.TemporaryFile() as stderr_file:
                                input_file.write(payload)
                                input_file.seek(0)
                                process = subprocess.Popen(
                                    [sys.executable, str(_handler)],
                                    cwd=str(_root),
                                    stdin=input_file,
                                    stdout=stdout_file,
                                    stderr=stderr_file,
                                    shell=False,
                                    env={
                                        **os.environ,
                                        **_handler_environment,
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
                                stderr_file.seek(0)
                                stderr = stderr_file.read(2000)
                            if process.returncode:
                                message = stderr.decode("utf-8", "replace") or f"Tool exited with code {process.returncode}."
                                return json.dumps({"ok": False, "error": {"code": "tool_failed", "message": message}}, ensure_ascii=False)
                            try:
                                decoded_stdout = stdout.decode("utf-8")
                                _check_json_depth(decoded_stdout)
                                result = json.loads(decoded_stdout)
                            except (UnicodeDecodeError, json.JSONDecodeError, RecursionError, ValueError):
                                return json.dumps({"ok": False, "error": {"code": "invalid_tool_output", "message": "Tool handler must return one JSON value within the supported nesting depth."}})
                            return json.dumps({"ok": True, "result": result}, ensure_ascii=False)
                        except OSError as exc:
                            return json.dumps({"ok": False, "error": {"code": "tool_unavailable", "message": str(exc)}})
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
                        capability_ref=f"{capability_prefix}:{scope}:{package_id}",
                    ))
            return ToolBundle(bindings=tuple(bindings), close_callback=snapshots.cleanup)
        except Exception:
            snapshots.cleanup()
            raise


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
