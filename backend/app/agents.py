"""Agent Profile discovery and safe on-disk lifecycle management.

An Agent Profile is a directory containing one ``AGENT.md`` manifest.  Like
Skills, the directory is the source of truth; the optional provenance file
only records how a mutable copy was installed.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from .models import Project
from .product import PRODUCT_NAME, provenance_path, project_state_dir
from .skills import (
    _MAX_SKILL_FILE_BYTES,
    _assert_path_is_safe,
    _assert_skill_root_is_safe,
    _assert_tree_is_safe,
    _copy_skill_tree,
    _optional_string,
    _parse_frontmatter,
    _safe_subdirectory,
    _tree_fingerprint,
    _validated_git_repository_url,
)

if TYPE_CHECKING:
    from .mcp import McpManager

AgentScope = Literal["distribution", "global", "project"]
MutableAgentScope = Literal["global", "project"]
AgentSource = Literal["builtin", "external", "local", "git", "market"]
AgentStatus = Literal["ready", "invalid"]

_AGENT_NAME = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
_AGENT_VERSION = re.compile(
    r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)"
    r"(?:-((?:0|[1-9]\d*|\d*[A-Za-z-][0-9A-Za-z-]*)"
    r"(?:\.(?:0|[1-9]\d*|\d*[A-Za-z-][0-9A-Za-z-]*))*))?"
    r"(?:\+([0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?$"
)
_MCP_SERVER_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
_MAX_AGENT_TURNS = 100
_AGENT_GENERATED_DEPENDENCY_PATHS = frozenset({"runtime/node_modules"})
_NATIVE_AGENT_TOOLS = frozenset(
    {
        "ls",
        "read_file",
        "glob",
        "grep",
        "write_file",
        "edit_file",
        "delete",
        # Legacy manifests may still name the HyperAgent 0.6.x tool.
        "delete_file",
        "execute",
        "task",
        "write_todos",
    }
)
_AGENT_MANIFEST_FIELDS = frozenset(
    {
        "schema_version",
        "name",
        "version",
        "description",
        "model",
        "capabilities",
        "skills",
        "scripts",
        "tools",
        "max_turns",
    }
)


class AgentMcpRequirement(BaseModel):
    """One v2 MCP request before the Runtime resolves its local scope."""

    model_config = ConfigDict(extra="forbid")

    server: str
    scope: Literal["global", "project"] | None = None
    tools: tuple[str, ...] | None = None
    install: dict[str, object] | None = None


class AgentModelSelection(BaseModel):
    """A model ID optionally bound to a named local Model Profile."""

    model_config = ConfigDict(extra="forbid")

    profile: str = Field(max_length=256)
    id: str = Field(min_length=1, max_length=512)

    @field_validator("profile", "id")
    @classmethod
    def normalize_reference(cls, value: str) -> str:
        return value.strip()

    @field_validator("id")
    @classmethod
    def require_model_id(cls, value: str) -> str:
        if not value:
            raise ValueError("Agent model selection requires a non-empty model ID")
        return value


class AgentDescriptor(BaseModel):
    """Public, path-safe metadata for a discovered Agent Profile."""

    model_config = ConfigDict(extra="forbid")

    name: str
    version: str
    description: str
    scope: AgentScope
    source: AgentSource
    status: AgentStatus = "ready"
    content_hash: str
    capability_hash: str
    resource_count: int = Field(ge=0)
    mcp_requirements: tuple[AgentMcpRequirement, ...] = ()
    mcp_setup_warnings: list[dict[str, str]] = Field(default_factory=list)
    overrides: AgentScope | None = None
    overridden_by: AgentScope | None = None
    effective: bool = False
    git_url: str | None = None
    git_ref: str | None = None
    git_subdirectory: str | None = None
    git_revision: str | None = None
    error: str | None = None


class AgentProfile(AgentDescriptor):
    """The complete, immutable Profile material needed for one queued Run."""

    instructions: str
    model: AgentModelSelection | None = None
    builtin_capability_refs: tuple[str, ...] = ()
    skill_refs: tuple[str, ...] = ()
    script_paths: tuple[str, ...] = ()
    optional_skill_refs: tuple[str, ...] = ()
    native_tool_allowlist: tuple[str, ...] = ()
    native_tool_denylist: tuple[str, ...] = ()
    bundled_skill_paths: tuple[str, ...] = ()
    required_tool_refs: tuple[str, ...] = ()
    optional_tool_refs: tuple[str, ...] = ()
    bundled_tool_paths: tuple[str, ...] = ()
    mcp_requirements: tuple[AgentMcpRequirement, ...] = ()
    optional_mcp_requirements: tuple[AgentMcpRequirement, ...] = ()
    max_turns: int | None = None


class AgentCatalogResponse(BaseModel):
    """Settings-facing view of distribution, global, and project Agents."""

    model_config = ConfigDict(extra="forbid")

    distribution_agents: list[AgentDescriptor] = Field(default_factory=list)
    global_agents: list[AgentDescriptor] = Field(default_factory=list)
    project_agents: list[AgentDescriptor] = Field(default_factory=list)
    effective_agents: list[AgentDescriptor] = Field(default_factory=list)
    catalog_hash: str


@dataclass(frozen=True)
class _FoundAgent:
    descriptor: AgentDescriptor
    directory: Path


@dataclass(frozen=True)
class _AgentTreeSnapshot:
    signature: tuple[tuple[object, ...], ...]
    files: tuple[tuple[str, Path], ...]

    def fingerprint(self, content_override: str | None = None) -> tuple[str, int]:
        digest = hashlib.sha256()
        resource_count = 0
        for relative, path in self.files:
            if relative != "AGENT.md":
                resource_count += 1
            digest.update(relative.encode("utf-8"))
            digest.update(b"\0")
            if relative == "AGENT.md" and content_override is not None:
                data = content_override.encode("utf-8")
                digest.update(data)
            else:
                with path.open("rb") as stream:
                    for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                        digest.update(chunk)
            digest.update(b"\0")
        return digest.hexdigest(), resource_count


class AgentManager:
    """Own standard Agent roots and resolve their override precedence."""

    def __init__(
        self,
        state_root: Path,
        distribution_root: Path | None = None,
        mcp_manager: McpManager | None = None,
    ) -> None:
        self.state_root = state_root
        self.mcp_manager = mcp_manager
        self.distribution_root = distribution_root or Path(__file__).with_name("agents")
        self._distribution_container = (
            distribution_root.parent if distribution_root is not None else Path(__file__).parent
        )
        self.global_root = state_root / "agents"
        self._mutation_locks: dict[str, threading.RLock] = {}
        self._mutation_locks_guard = threading.Lock()
        self._catalog_cache: dict[str, tuple[tuple[tuple[object, ...], ...], str, _FoundAgent]] = {}
        self._catalog_cache_lock = threading.RLock()

    @staticmethod
    def project_root(project: Project) -> Path:
        return project_state_dir(project.canonical_path) / "agents"

    def catalog(self, project: Project | None = None) -> AgentCatalogResponse:
        found_by_scope = {
            "distribution": self._scope_entries("distribution", None),
            "global": self._scope_entries("global", None),
            "project": self._scope_entries("project", project) if project else [],
        }
        descriptors_by_scope = {
            scope: [item.descriptor for item in entries]
            for scope, entries in found_by_scope.items()
        }
        annotated, effective = _resolve_overrides(descriptors_by_scope)
        return AgentCatalogResponse(
            distribution_agents=annotated["distribution"],
            global_agents=annotated["global"],
            project_agents=annotated["project"],
            effective_agents=effective,
            catalog_hash=_catalog_hash(effective),
        )

    def list_scope(self, scope: AgentScope, project: Project | None = None) -> list[AgentDescriptor]:
        return [item.descriptor for item in self._scope_entries(scope, project)]

    def resolve(self, name: str, project: Project | None = None) -> AgentProfile:
        _validate_agent_name(name)
        for scope in ("project", "global", "distribution"):
            if scope == "project" and project is None:
                continue
            for item in self._scope_entries(scope, project):
                if item.descriptor.name == name and item.descriptor.status == "ready":
                    return self._parse_directory(item.directory, scope, self._provenance_for(scope, project).get(name))
        raise ValueError(f"Agent '{name}' was not found")

    def read_agent(self, scope: AgentScope, name: str, project: Project | None = None) -> str:
        directory = self._agent_directory(scope, name, project)
        return (directory / "AGENT.md").read_text(encoding="utf-8")

    def agent_directory(self, scope: AgentScope, name: str, project: Project | None = None) -> Path:
        """Resolve an installed Agent directory for the local shell opener."""
        directory = self._agent_directory(scope, name, project)
        _assert_tree_is_safe(directory)
        return directory

    def save_agent(
        self,
        scope: MutableAgentScope,
        name: str,
        content: str,
        project: Project | None = None,
    ) -> AgentDescriptor:
        _validate_agent_name(name)
        with self._mutation_lock(scope, project):
            root = self._checked_root_for(scope, project)
            root.mkdir(parents=True, exist_ok=True)
            directory = root / name
            directory.mkdir(exist_ok=True)
            profile = self._parse_directory(directory, scope, content_override=content)
            if profile.name != name:
                raise ValueError("An Agent name cannot be changed by editing AGENT.md")
            target = directory / "AGENT.md"
            temporary = target.with_suffix(".md.tmp")
            temporary.write_text(content, encoding="utf-8", newline="\n")
            os.replace(temporary, target)
            return self._parse_directory(directory, scope, self._provenance_for(scope, project).get(name))

    def delete_agent(self, scope: MutableAgentScope, name: str, project: Project | None = None) -> None:
        with self._mutation_lock(scope, project):
            directory = self._agent_directory(scope, name, project)
            _assert_tree_is_safe(directory)
            shutil.rmtree(directory)
            root = self._root_for(scope, project)
            provenance = self._provenance_for(scope, project)
            if name in provenance:
                provenance.pop(name)
                self._write_provenance(root, provenance)

    def install_local(
        self,
        scope: MutableAgentScope,
        source_path: str,
        *,
        project: Project | None = None,
        replace: bool = False,
        replace_mcp: bool | None = None,
        allowed_mcp_install_scopes: set[MutableAgentScope] | None = None,
        require_existing: bool = False,
    ) -> AgentDescriptor:
        source = Path(source_path).expanduser().resolve()
        if not source.is_dir():
            raise ValueError("Local Agent source must be an existing directory")
        profile = self._parse_directory(source, scope)
        with self._mutation_lock(scope, project):
            return self._install_directory(
                scope,
                source,
                profile,
                project=project,
                replace=replace,
                replace_mcp=replace if replace_mcp is None else replace_mcp,
                allowed_mcp_install_scopes=allowed_mcp_install_scopes,
                provenance={"source": "local", "path": str(source)},
                require_existing=require_existing,
            )

    def install_git(
        self,
        scope: MutableAgentScope,
        url: str,
        *,
        ref: str | None = None,
        subdirectory: str | None = None,
        project: Project | None = None,
        replace: bool = False,
        replace_mcp: bool | None = None,
        allowed_mcp_install_scopes: set[MutableAgentScope] | None = None,
    ) -> AgentDescriptor:
        with self._mutation_lock(scope, project):
            normalized_url = _validated_git_repository_url(url)
            with tempfile.TemporaryDirectory(prefix=f"{PRODUCT_NAME.lower()}-agent-git-") as temporary:
                checkout = Path(temporary) / "repository"
                command = ["git", "clone", "--depth", "1"]
                if ref and ref.strip():
                    command.extend(["--branch", ref.strip()])
                command.extend(["--", normalized_url, str(checkout)])
                try:
                    result = subprocess.run(command, capture_output=True, text=True, timeout=90, check=False)
                except FileNotFoundError as exc:
                    raise ValueError("Git is required to install an Agent from a repository") from exc
                except subprocess.TimeoutExpired as exc:
                    raise ValueError("Git clone timed out") from exc
                if result.returncode != 0:
                    message = (result.stderr or result.stdout or "git clone failed").strip()
                    raise ValueError(f"Unable to clone Agent repository: {message}")
                source = _safe_subdirectory(checkout, subdirectory)
                profile = self._parse_directory(
                    source,
                    scope,
                    require_directory_name_match=source != checkout,
                )
                revision = subprocess.run(
                    ["git", "-C", str(checkout), "rev-parse", "HEAD"],
                    capture_output=True,
                    text=True,
                    timeout=15,
                    check=False,
                )
                return self._install_directory(
                    scope,
                    source,
                    profile,
                    project=project,
                    replace=replace,
                    replace_mcp=replace if replace_mcp is None else replace_mcp,
                    allowed_mcp_install_scopes=allowed_mcp_install_scopes,
                    provenance={
                        "source": "git",
                        "url": normalized_url,
                        "ref": ref.strip() if ref else None,
                        "subdirectory": subdirectory.strip() if subdirectory else None,
                        "revision": revision.stdout.strip() if revision.returncode == 0 else None,
                    },
                )

    def refresh_git(
        self,
        scope: MutableAgentScope,
        name: str,
        project: Project | None = None,
        *,
        allowed_mcp_install_scopes: set[MutableAgentScope] | None = None,
    ) -> AgentDescriptor:
        with self._mutation_lock(scope, project):
            provenance = self._provenance_for(scope, project).get(name)
            if not isinstance(provenance, dict) or provenance.get("source") != "git":
                raise ValueError(f"Agent '{name}' has no Git installation source")
            url = provenance.get("url")
            if not isinstance(url, str):
                raise ValueError(f"Agent '{name}' has no Git installation source")
            return self.install_git(
                scope,
                url,
                ref=_optional_string(provenance.get("ref")),
                subdirectory=_optional_string(provenance.get("subdirectory")),
                project=project,
                replace=True,
                allowed_mcp_install_scopes=allowed_mcp_install_scopes,
            )

    def _install_directory(
        self,
        scope: MutableAgentScope,
        source: Path,
        profile: AgentProfile,
        *,
        project: Project | None,
        replace: bool,
        replace_mcp: bool = False,
        allowed_mcp_install_scopes: set[MutableAgentScope] | None = None,
        provenance: dict[str, object],
        require_existing: bool = False,
    ) -> AgentDescriptor:
        root = self._checked_root_for(scope, project)
        destination = root / profile.name
        if require_existing and not destination.is_dir():
            raise ValueError(f"Agent '{profile.name}' was not found in the {scope} directory; install it first")
        if destination.exists() and not replace:
            raise ValueError(f"Agent '{profile.name}' already exists in the {scope} directory")
        if destination.exists():
            _assert_tree_is_safe(destination)
        if source.resolve() == destination.resolve():
            raise ValueError("An Agent cannot be installed from its destination directory")
        root.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix=f"{PRODUCT_NAME.lower()}-agent-install-", dir=root.parent) as temporary:
            staged = Path(temporary) / profile.name
            _copy_skill_tree(
                source,
                staged,
                max_files=None,
                ignored_paths=_AGENT_GENERATED_DEPENDENCY_PATHS,
            )
            staged_profile = self._parse_directory(staged, scope)
            backup = root / f".{profile.name}.backup"
            if backup.exists():
                shutil.rmtree(backup)
            mcp_plan, mcp_warnings = self._plan_mcp_install(
                staged_profile,
                scope,
                project,
                allowed_mcp_install_scopes=allowed_mcp_install_scopes,
            )
            mcp_snapshots = self._snapshot_mcp_files(mcp_plan, project)
            provenance_path = self._provenance_path(root)
            prior_provenance = provenance_path.read_bytes() if provenance_path.is_file() else None
            if destination.exists():
                os.replace(destination, backup)
            try:
                os.replace(staged, destination)
                entries = self._provenance_for(scope, project)
                entries[profile.name] = provenance
                self._write_provenance(root, entries)
                self._commit_mcp_install(mcp_plan, project)
                installed = self._parse_directory(destination, scope, provenance)
            except Exception:
                if destination.exists():
                    shutil.rmtree(destination)
                if backup.exists():
                    os.replace(backup, destination)
                self._restore_file(provenance_path, prior_provenance)
                self._restore_mcp_files(mcp_snapshots)
                raise
            if backup.exists():
                shutil.rmtree(backup)
        return installed.model_copy(update={"mcp_setup_warnings": mcp_warnings})

    def _plan_mcp_install(
        self,
        profile: AgentProfile,
        agent_scope: MutableAgentScope,
        project: Project | None,
        *,
        allowed_mcp_install_scopes: set[MutableAgentScope] | None,
    ) -> tuple[dict[str, dict[str, dict]], list[dict[str, str]]]:
        manager = self.mcp_manager
        if manager is None:
            return {}, []

        project_path = Path(project.canonical_path) if project is not None else None
        plan: dict[str, dict[str, dict]] = {"global": {}, "project": {}}
        warnings: list[dict[str, str]] = []
        seen: set[tuple[str, str]] = set()
        requirement_groups = (
            (profile.mcp_requirements, False),
            (profile.optional_mcp_requirements, True),
        )
        for requirements, optional in requirement_groups:
            for requirement in requirements:
                scope = requirement.scope or agent_scope
                if (
                    requirement.install is not None
                    and allowed_mcp_install_scopes is not None
                    and scope not in allowed_mcp_install_scopes
                ):
                    raise ValueError(
                        f"Installing MCP server '{requirement.server}' into {scope} scope is not authorized"
                    )
                key = (scope, requirement.server)
                if key in seen:
                    raise ValueError(f"Agent MCP requirements repeat '{scope}:{requirement.server}'")
                seen.add(key)
                if requirement.install is None:
                    candidate_scopes = (requirement.scope,) if requirement.scope else (agent_scope, "global" if agent_scope == "project" else "project")
                    available = any(
                        item.server_id == requirement.server
                        and item.status == "ready"
                        and item.enabled
                        and item.trusted
                        for candidate_scope in candidate_scopes
                        for item in manager.catalog(project_path, scope=candidate_scope).servers
                    )
                    if not available and not optional:
                        warnings.append({"server": requirement.server, "scope": scope})
                    continue

                from .mcp import _normalize_mcp_document

                normalized = _normalize_mcp_document(requirement.install)
                servers = normalized["mcpServers"]
                if set(servers) != {requirement.server}:
                    raise ValueError(
                        f"Agent MCP install document must contain only server '{requirement.server}'"
                    )
                config = servers[requirement.server]
                config["enabled"] = True
                plan[scope][requirement.server] = config
        return {scope: servers for scope, servers in plan.items() if servers}, warnings

    @staticmethod
    def _provenance_path(root: Path) -> Path:
        return provenance_path(root, for_write=True)

    def _snapshot_mcp_files(
        self,
        plan: dict[str, dict[str, dict]],
        project: Project | None,
    ) -> dict[Path, bytes | None]:
        if self.mcp_manager is None:
            return {}
        project_path = Path(project.canonical_path) if project is not None else None
        snapshots: dict[Path, bytes | None] = {}
        for scope in plan:
            for path in (
                self.mcp_manager._managed_path(scope, project_path),
                self.mcp_manager._discovery_path(scope, project_path),
            ):
                snapshots[path] = path.read_bytes() if path.is_file() else None
        return snapshots

    def _commit_mcp_install(
        self,
        plan: dict[str, dict[str, dict]],
        project: Project | None,
    ) -> None:
        if self.mcp_manager is None:
            return
        project_path = Path(project.canonical_path) if project is not None else None
        for scope, servers in plan.items():
            self.mcp_manager.import_document(
                scope,
                {"mcpServers": servers},
                project_path,
                replace=True,
            )

    @staticmethod
    def _restore_file(path: Path, content: bytes | None) -> None:
        if content is None:
            path.unlink(missing_ok=True)
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(path.suffix + ".restore")
        temporary.write_bytes(content)
        os.replace(temporary, path)

    def _restore_mcp_files(self, snapshots: dict[Path, bytes | None]) -> None:
        for path, content in snapshots.items():
            self._restore_file(path, content)

    def _scope_entries(self, scope: AgentScope, project: Project | None) -> list[_FoundAgent]:
        root = self._root_for(scope, project)
        try:
            self._assert_root_is_safe(scope, project, root)
        except ValueError:
            return []
        if not root.is_dir():
            return []
        provenance = self._provenance_for(scope, project)
        found: list[_FoundAgent] = []
        for child in sorted(root.iterdir(), key=lambda item: item.name.lower()):
            if child.name.startswith(".") or not child.is_dir():
                continue
            try:
                snapshot = _agent_tree_snapshot(child)
            except ValueError as exc:
                found.append(_invalid_agent_entry(child, scope, provenance.get(child.name), str(exc)))
                continue
            cache_key = os.path.normcase(str(child.absolute()))
            entry_provenance = provenance.get(child.name)
            serialized_provenance = json.dumps(entry_provenance, sort_keys=True, default=str)
            with self._catalog_cache_lock:
                cached = self._catalog_cache.get(cache_key)
                if cached and cached[0] == snapshot.signature and cached[1] == serialized_provenance:
                    found.append(cached[2])
                    continue
            try:
                profile = self._parse_directory(child, scope, entry_provenance, tree_snapshot=snapshot)
            except ValueError as exc:
                entry = _invalid_agent_entry(child, scope, entry_provenance, str(exc))
            else:
                entry = _FoundAgent(profile, child)
            with self._catalog_cache_lock:
                self._catalog_cache[cache_key] = (snapshot.signature, serialized_provenance, entry)
            found.append(entry)
        return found

    def _parse_directory(
        self,
        directory: Path,
        scope: AgentScope,
        provenance: object | None = None,
        *,
        content_override: str | None = None,
        require_directory_name_match: bool = True,
        tree_snapshot: _AgentTreeSnapshot | None = None,
    ) -> AgentProfile:
        if not directory.is_dir():
            raise ValueError("Agent source must be a directory")
        if tree_snapshot is None:
            _assert_tree_is_safe(directory)
        manifest = directory / "AGENT.md"
        if not manifest.is_file() and content_override is None:
            raise ValueError("Agent directory must contain AGENT.md")
        if content_override is None:
            if manifest.stat().st_size > _MAX_SKILL_FILE_BYTES:
                raise ValueError("AGENT.md is too large")
            try:
                content = manifest.read_text(encoding="utf-8")
            except UnicodeDecodeError as exc:
                raise ValueError("AGENT.md must be valid UTF-8") from exc
        else:
            if len(content_override.encode("utf-8")) > _MAX_SKILL_FILE_BYTES:
                raise ValueError("AGENT.md is too large")
            content = content_override
        try:
            metadata = _parse_frontmatter(content)
        except ValueError as exc:
            agent_message = {
                "SKILL.md must begin with YAML frontmatter": "AGENT.md must begin with YAML frontmatter",
                "SKILL.md frontmatter is not valid YAML": "AGENT.md frontmatter is not valid YAML",
                "SKILL.md frontmatter must be a mapping": "AGENT.md frontmatter must be a mapping",
                "SKILL.md frontmatter keys must be strings": "AGENT.md frontmatter keys must be strings",
            }.get(str(exc))
            if agent_message is None:
                raise
            raise ValueError(agent_message) from exc
        unexpected_fields = sorted(set(metadata) - _AGENT_MANIFEST_FIELDS)
        if unexpected_fields:
            raise ValueError(
                "AGENT.md frontmatter contains unsupported fields: "
                + ", ".join(unexpected_fields)
            )
        name = metadata.get("name")
        version = metadata.get("version")
        description = metadata.get("description")
        if not isinstance(name, str) or not _AGENT_NAME.fullmatch(name):
            raise ValueError("AGENT.md frontmatter requires a lowercase kebab-case name")
        if require_directory_name_match and name != directory.name:
            raise ValueError("Agent directory name must match frontmatter name")
        if not isinstance(version, str) or not _AGENT_VERSION.fullmatch(version):
            raise ValueError("AGENT.md frontmatter requires a semantic version")
        if not isinstance(description, str) or not description.strip():
            raise ValueError("AGENT.md frontmatter requires a description")
        model = _parse_agent_model(metadata.get("model"), field_present="model" in metadata)
        schema_version = metadata.get("schema_version")
        if isinstance(schema_version, bool) or schema_version != 2:
            raise ValueError("AGENT.md frontmatter requires schema_version: 2")
        (
            builtin_capabilities,
            skills,
            scripts,
            optional_skills,
            native_allow,
            native_deny,
            bundled_skills,
            mcp_requirements,
            optional_mcp_requirements,
        ) = _parse_v2_resources(metadata, directory)
        required_tool_refs, optional_tool_refs, bundled_tool_paths = _parse_v2_tools(metadata.get("tools"), directory)
        max_turns = metadata.get("max_turns")
        if max_turns is not None and (isinstance(max_turns, bool) or not isinstance(max_turns, int) or not 1 <= max_turns <= _MAX_AGENT_TURNS):
            raise ValueError(f"AGENT.md frontmatter max_turns must be an integer from 1 to {_MAX_AGENT_TURNS}")
        if tree_snapshot is not None:
            content_hash, resource_count = tree_snapshot.fingerprint(content_override)
        else:
            content_hash, resource_count = _tree_fingerprint(
                directory,
                content_override=content_override,
                max_files=None,
                ignored_paths=_AGENT_GENERATED_DEPENDENCY_PATHS,
            )
        capability_hash = hashlib.sha256(
            json.dumps(
                {
                    "schema_version": schema_version,
                    "model": model.model_dump(mode="json") if model else None,
                    "builtin": builtin_capabilities,
                    "skills": skills,
                    "scripts": scripts,
                    "optional_skills": optional_skills,
                    "native": {"allow": native_allow, "deny": native_deny},
                    "bundled_skills": bundled_skills,
                    "required_tools": required_tool_refs,
                    "optional_tools": optional_tool_refs,
                    "bundled_tools": bundled_tool_paths,
                    "mcp_requirements": [item.model_dump(mode="json") for item in mcp_requirements],
                    "optional_mcp_requirements": [item.model_dump(mode="json") for item in optional_mcp_requirements],
                },
                sort_keys=True,
                separators=(",", ":"),
            ).encode("utf-8")
        ).hexdigest()
        provenance_data = provenance if isinstance(provenance, dict) else {}
        return AgentProfile(
            name=name,
            version=version,
            description=description.strip(),
            scope=scope,
            source=_source_from_provenance(scope, provenance_data),
            content_hash=content_hash,
            capability_hash=capability_hash,
            resource_count=resource_count,
            git_url=_optional_string(provenance_data.get("url")),
            git_ref=_optional_string(provenance_data.get("ref")),
            git_subdirectory=_optional_string(provenance_data.get("subdirectory")),
            git_revision=_optional_string(provenance_data.get("revision")),
            instructions=_instructions_from_manifest(content),
            model=model,
            builtin_capability_refs=tuple(builtin_capabilities),
            skill_refs=tuple(skills),
            script_paths=tuple(scripts),
            optional_skill_refs=tuple(optional_skills),
            native_tool_allowlist=tuple(native_allow),
            native_tool_denylist=tuple(native_deny),
            bundled_skill_paths=tuple(bundled_skills),
            required_tool_refs=tuple(required_tool_refs),
            optional_tool_refs=tuple(optional_tool_refs),
            bundled_tool_paths=tuple(bundled_tool_paths),
            mcp_requirements=tuple(mcp_requirements),
            optional_mcp_requirements=tuple(optional_mcp_requirements),
            max_turns=max_turns,
        )

    def _root_for(self, scope: AgentScope, project: Project | None) -> Path:
        if scope == "distribution":
            return self.distribution_root
        if scope == "global":
            return self.global_root
        if project is None:
            raise ValueError("A project is required for project-scoped Agents")
        return self.project_root(project)

    def _checked_root_for(self, scope: MutableAgentScope, project: Project | None) -> Path:
        root = self._root_for(scope, project)
        self._assert_root_is_safe(scope, project, root)
        return root

    def _assert_root_is_safe(self, scope: AgentScope, project: Project | None, root: Path) -> None:
        if scope == "distribution":
            _assert_skill_root_is_safe(root, self._distribution_container)
        elif scope == "global":
            _assert_skill_root_is_safe(root, self.state_root)
        else:
            if project is None:
                raise ValueError("A project is required for project-scoped Agents")
            _assert_skill_root_is_safe(root, Path(project.canonical_path))

    def _agent_directory(self, scope: AgentScope, name: str, project: Project | None) -> Path:
        _validate_agent_name(name)
        directory = self._root_for(scope, project) / name
        self._assert_root_is_safe(scope, project, self._root_for(scope, project))
        if not directory.is_dir():
            raise ValueError(f"Agent '{name}' was not found in the {scope} directory")
        _assert_tree_is_safe(directory)
        return directory

    def _mutation_lock(self, scope: MutableAgentScope, project: Project | None) -> threading.RLock:
        key = os.path.normcase(str(self._root_for(scope, project).absolute()))
        with self._mutation_locks_guard:
            return self._mutation_locks.setdefault(key, threading.RLock())

    def _provenance_for(self, scope: AgentScope, project: Project | None) -> dict[str, dict[str, object]]:
        if scope == "distribution":
            return {}
        root = self._root_for(scope, project)
        path = provenance_path(root)
        if not path.is_file():
            return {}
        try:
            document = json.loads(path.read_text(encoding="utf-8"))
            agents = document.get("agents", {}) if isinstance(document, dict) else {}
            return {
                name: dict(value)
                for name, value in agents.items()
                if isinstance(name, str) and isinstance(value, dict)
            }
        except (OSError, json.JSONDecodeError):
            return {}

    @staticmethod
    def _write_provenance(root: Path, entries: dict[str, dict[str, object]]) -> None:
        root.mkdir(parents=True, exist_ok=True)
        target = provenance_path(root, for_write=True)
        temporary = target.with_suffix(".tmp")
        temporary.write_text(
            json.dumps({"version": 1, "agents": entries}, indent=2, sort_keys=True),
            encoding="utf-8",
            newline="\n",
        )
        os.replace(temporary, target)


def _agent_tree_snapshot(directory: Path) -> _AgentTreeSnapshot:
    """Scan an Agent tree once for safety, cache metadata, and later hashing."""
    signature: list[tuple[object, ...]] = []
    files: list[tuple[str, Path]] = []
    stack = [directory]
    while stack:
        current = stack.pop()
        _assert_path_is_safe(current)
        try:
            with os.scandir(current) as entries:
                children = sorted(entries, key=lambda item: item.name.lower())
        except OSError as exc:
            raise ValueError(f"Unable to inspect Agent directory: {exc}") from exc
        for entry in children:
            if entry.name == ".git":
                continue
            child = Path(entry.path)
            relative = child.relative_to(directory).as_posix()
            if relative in _AGENT_GENERATED_DEPENDENCY_PATHS or relative.startswith("runtime/node_modules/"):
                continue
            _assert_path_is_safe(child)
            try:
                if entry.is_dir(follow_symlinks=False):
                    # Windows can report a delayed directory timestamp. We enumerate its children below.
                    signature.append((relative, "dir"))
                    stack.append(child)
                    continue
                metadata = entry.stat(follow_symlinks=False)
            except OSError as exc:
                raise ValueError(f"Unable to inspect Agent directory: {exc}") from exc
            if entry.is_file(follow_symlinks=False):
                signature.append((relative, "file", metadata.st_size, metadata.st_mtime_ns, metadata.st_ctime_ns))
                files.append((relative, child))
            else:
                signature.append((relative, "other", metadata.st_mode, metadata.st_mtime_ns))
    return _AgentTreeSnapshot(
        signature=tuple(sorted(signature)),
        files=tuple(sorted(files, key=lambda item: item[0])),
    )


def _invalid_agent_entry(
    directory: Path,
    scope: AgentScope,
    provenance: object | None,
    error: str,
) -> _FoundAgent:
    return _FoundAgent(
        AgentDescriptor(
            name=directory.name,
            version="",
            description="Invalid Agent directory",
            scope=scope,
            source=_source_from_provenance(scope, provenance),
            status="invalid",
            content_hash="",
            capability_hash="",
            resource_count=0,
            error=error,
        ),
        directory,
    )


def _resolve_overrides(
    descriptors_by_scope: dict[AgentScope, list[AgentDescriptor]],
) -> tuple[dict[AgentScope, list[AgentDescriptor]], list[AgentDescriptor]]:
    priority: tuple[AgentScope, ...] = ("distribution", "global", "project")
    ready_by_name: dict[str, list[AgentDescriptor]] = {}
    for scope in priority:
        for descriptor in descriptors_by_scope[scope]:
            if descriptor.status == "ready":
                ready_by_name.setdefault(descriptor.name, []).append(descriptor)
    annotated: dict[AgentScope, list[AgentDescriptor]] = {scope: [] for scope in priority}
    effective: list[AgentDescriptor] = []
    for scope in priority:
        for descriptor in descriptors_by_scope[scope]:
            same_name = ready_by_name.get(descriptor.name, [])
            if descriptor.status != "ready":
                annotated[scope].append(descriptor)
                continue
            position = same_name.index(descriptor)
            updated = descriptor.model_copy(
                update={
                    "overrides": same_name[position - 1].scope if position else None,
                    "overridden_by": same_name[position + 1].scope if position + 1 < len(same_name) else None,
                    "effective": position == len(same_name) - 1,
                }
            )
            annotated[scope].append(updated)
            if updated.effective:
                effective.append(updated)
    return annotated, sorted(effective, key=lambda item: item.name)


def _instructions_from_manifest(content: str) -> str:
    match = re.match(r"^---\s*\n.*?\n---\s*\n(.*)$", content, re.DOTALL)
    if not match:
        raise ValueError("AGENT.md must begin with YAML frontmatter")
    instructions = match.group(1).strip()
    if not instructions:
        raise ValueError("AGENT.md must contain instructions after frontmatter")
    return instructions


def _string_list(value: object, field: str) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, list) or any(not isinstance(item, str) or not item.strip() for item in value):
        raise ValueError(f"AGENT.md frontmatter {field} must be a list of non-empty strings")
    return list(dict.fromkeys(item.strip() for item in value))


def _parse_v2_resources(
    metadata: dict[str, object], directory: Path
) -> tuple[
    list[str],
    list[str],
    list[str],
    list[str],
    list[str],
    list[str],
    list[str],
    list[AgentMcpRequirement],
    list[AgentMcpRequirement],
]:
    """Parse the v2 resource groups into the runtime profile."""
    raw_capabilities = metadata.get("capabilities")
    if "capabilities" in metadata and raw_capabilities is None:
        raise ValueError("AGENT.md frontmatter capabilities must be a mapping")
    if raw_capabilities is None:
        raw_capabilities = {}
    if not isinstance(raw_capabilities, dict):
        raise ValueError("AGENT.md frontmatter capabilities must be a mapping")
    allowed_capability_fields = {"inherit", "native", "builtin", "mcp"}
    if set(raw_capabilities) - allowed_capability_fields:
        raise ValueError("AGENT.md schema_version 2 capabilities only contain: inherit, native, builtin, mcp")
    inherit = raw_capabilities.get("inherit", "parent")
    if inherit != "parent":
        raise ValueError("AGENT.md schema_version 2 capabilities.inherit must be 'parent'")

    raw_native = raw_capabilities.get("native", {})
    if not isinstance(raw_native, dict) or set(raw_native) - {"allow", "deny"}:
        raise ValueError("AGENT.md frontmatter capabilities.native only contains: allow, deny")
    if any(key in raw_native and raw_native[key] is None for key in ("allow", "deny")):
        raise ValueError("AGENT.md frontmatter capabilities.native allow and deny must be lists")
    native_allow = _string_list(raw_native.get("allow"), "capabilities.native.allow")
    native_deny = _string_list(raw_native.get("deny"), "capabilities.native.deny")
    unknown_native = (set(native_allow) | set(native_deny)) - _NATIVE_AGENT_TOOLS
    if unknown_native:
        raise ValueError(f"AGENT.md frontmatter capabilities.native contains unsupported tools: {', '.join(sorted(unknown_native))}")
    overlap = set(native_allow).intersection(native_deny)
    if overlap:
        raise ValueError(f"AGENT.md frontmatter capabilities.native tools cannot be both allowed and denied: {', '.join(sorted(overlap))}")

    raw_builtin = raw_capabilities.get("builtin", {})
    if not isinstance(raw_builtin, dict) or set(raw_builtin) - {"allow"}:
        raise ValueError("AGENT.md frontmatter capabilities.builtin only contains: allow")
    if "allow" in raw_builtin and raw_builtin["allow"] is None:
        raise ValueError("AGENT.md frontmatter capabilities.builtin.allow must be a list")
    builtin = _string_list(raw_builtin.get("allow"), "capabilities.builtin.allow")
    if any(not item.startswith("builtin:") for item in builtin):
        raise ValueError("AGENT.md frontmatter capabilities.builtin.allow must contain builtin:* references")

    raw_mcp = raw_capabilities.get("mcp", {})
    if not isinstance(raw_mcp, dict) or set(raw_mcp) - {"requires", "prefers"}:
        raise ValueError("AGENT.md frontmatter capabilities.mcp only contains: requires, prefers")
    if any(key in raw_mcp and raw_mcp[key] is None for key in ("requires", "prefers")):
        raise ValueError("AGENT.md frontmatter capabilities.mcp requires and prefers must be lists")
    mcp_requires = _mcp_requirements(raw_mcp.get("requires"), "capabilities.mcp.requires")
    mcp_prefers = _mcp_requirements(raw_mcp.get("prefers"), "capabilities.mcp.prefers")
    for field, requirements in (
        ("capabilities.mcp.requires", mcp_requires),
        ("capabilities.mcp.prefers", mcp_prefers),
    ):
        for index, requirement in enumerate(requirements):
            if requirement.install is not None:
                _validate_mcp_install_config(requirement, f"{field}[{index}].install")
    duplicate_mcp = {(item.scope, item.server) for item in mcp_requires}.intersection(
        {(item.scope, item.server) for item in mcp_prefers}
    )
    if duplicate_mcp:
        formatted = ", ".join(f"{scope or 'auto'}:{server}" for scope, server in sorted(duplicate_mcp))
        raise ValueError(f"AGENT.md MCP entries cannot be both required and preferred: {formatted}")

    if "skills" in metadata and metadata["skills"] is None:
        raise ValueError("AGENT.md frontmatter skills must be a mapping")
    if "scripts" in metadata and metadata["scripts"] is None:
        raise ValueError("AGENT.md frontmatter scripts must be a mapping")
    skills, optional_skills, bundled_skills = _v2_skills(metadata.get("skills"), directory)
    scripts = _v2_scripts(metadata.get("scripts"), directory)
    return (
        builtin,
        skills,
        scripts,
        optional_skills,
        native_allow,
        native_deny,
        bundled_skills,
        mcp_requires,
        mcp_prefers,
    )


def _parse_agent_model(value: object, *, field_present: bool) -> AgentModelSelection | None:
    if not field_present:
        return None
    if isinstance(value, str):
        legacy_model_id = value.strip()
        if legacy_model_id == "inherit":
            return None
        try:
            return AgentModelSelection(profile="", id=legacy_model_id)
        except ValueError as exc:
            raise ValueError(f"AGENT.md frontmatter model is invalid: {exc}") from exc
    if not isinstance(value, dict) or set(value) != {"profile", "id"}:
        raise ValueError("AGENT.md frontmatter model must contain exactly profile and id")
    try:
        return AgentModelSelection.model_validate(value)
    except ValueError as exc:
        raise ValueError(f"AGENT.md frontmatter model is invalid: {exc}") from exc


def _mcp_requirements(value: object, field: str) -> list[AgentMcpRequirement]:
    if value is None:
        return []
    if not isinstance(value, list):
        raise ValueError(f"AGENT.md frontmatter {field} must be a list")
    result: list[AgentMcpRequirement] = []
    seen: set[tuple[str | None, str]] = set()
    for index, item in enumerate(value):
        if not isinstance(item, dict) or set(item) - {"server", "scope", "tools", "install"}:
            raise ValueError(f"AGENT.md frontmatter {field}[{index}] must contain only server, scope, tools, install")
        server = item.get("server")
        scope = item.get("scope")
        tools = item.get("tools", "*")
        install = item.get("install")
        if not isinstance(server, str) or not _MCP_SERVER_ID.fullmatch(server):
            raise ValueError(f"AGENT.md frontmatter {field}[{index}].server is invalid")
        if scope is not None and scope not in {"global", "project"}:
            raise ValueError(f"AGENT.md frontmatter {field}[{index}].scope must be global or project")
        if install is not None:
            if not isinstance(install, dict) or not install:
                raise ValueError(f"AGENT.md frontmatter {field}[{index}].install must be an MCP server configuration object")
        if tools == "*":
            normalized_tools = None
        else:
            normalized_tools = _string_list(tools, f"{field}[{index}].tools")
            if not normalized_tools:
                raise ValueError(f"AGENT.md frontmatter {field}[{index}].tools must be '*' or a non-empty list")
        key = (scope, server)
        if key in seen:
            raise ValueError(f"AGENT.md frontmatter {field} repeats MCP server '{server}'")
        seen.add(key)
        result.append(
            AgentMcpRequirement(
                server=server,
                scope=scope,
                tools=tuple(normalized_tools) if normalized_tools is not None else None,
                install=install,
            )
        )
    return result


def _validate_mcp_install_config(requirement: AgentMcpRequirement, field: str) -> None:
    try:
        from .mcp import _normalize_mcp_document

        normalized = _normalize_mcp_document(requirement.install)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"AGENT.md {field} contains an invalid MCP server configuration: {exc}") from exc
    if set(normalized["mcpServers"]) != {requirement.server}:
        raise ValueError(
            f"AGENT.md {field} must contain only MCP server '{requirement.server}'"
        )


def _v2_skills(value: object, directory: Path) -> tuple[list[str], list[str], list[str]]:
    if value is None:
        return [], [], []
    if not isinstance(value, dict) or set(value) - {"external", "bundled"}:
        raise ValueError("AGENT.md schema_version 2 skills only contain: external, bundled")
    external = value.get("external", {})
    if not isinstance(external, dict) or set(external) - {"requires", "prefers"}:
        raise ValueError("AGENT.md frontmatter skills.external only contains: requires, prefers")
    if any(key in external and external[key] is None for key in ("requires", "prefers")):
        raise ValueError("AGENT.md frontmatter skills.external requires and prefers must be lists")
    required = _string_list(external.get("requires"), "skills.external.requires")
    preferred = _string_list(external.get("prefers"), "skills.external.prefers")
    for reference in (*required, *preferred):
        if not re.fullmatch(r"(?:global|project)/(?=.{1,64}\Z)[a-z0-9]+(?:-[a-z0-9]+)*", reference):
            raise ValueError(
                "AGENT.md external Skill references must use global/<name> or project/<name>"
            )
    overlap = set(required).intersection(preferred)
    if overlap:
        raise ValueError(f"AGENT.md external Skills cannot be both required and preferred: {', '.join(sorted(overlap))}")
    bundled = _string_list(value.get("bundled"), "skills.bundled")
    if "bundled" in value and value["bundled"] is None:
        raise ValueError("AGENT.md frontmatter skills.bundled must be a list")
    _validate_bundled_skill_paths(directory, bundled)
    return required, preferred, bundled


def _v2_scripts(value: object, directory: Path) -> list[str]:
    if value is None:
        return []
    if isinstance(value, dict) and "external" in value:
        raise ValueError("AGENT.md scripts.external is not supported until the script registry is implemented")
    if not isinstance(value, dict) or set(value) - {"bundled"}:
        raise ValueError("AGENT.md schema_version 2 scripts only contain: bundled")
    bundled = _string_list(value.get("bundled"), "scripts.bundled")
    if "bundled" in value and value["bundled"] is None:
        raise ValueError("AGENT.md frontmatter scripts.bundled must be a list")
    _validate_script_paths(directory, bundled, "scripts.bundled")
    return bundled


def _parse_v2_tools(value: object, directory: Path) -> tuple[list[str], list[str], list[str]]:
    if value is None:
        return [], [], []
    if not isinstance(value, dict) or set(value) - {"external", "bundled"}:
        raise ValueError("AGENT.md schema_version 2 tools only contain: external, bundled")
    external = value.get("external", {})
    if not isinstance(external, dict) or set(external) - {"requires", "prefers"}:
        raise ValueError("AGENT.md frontmatter tools.external only contains: requires, prefers")
    required = _string_list(external.get("requires"), "tools.external.requires")
    preferred = _string_list(external.get("prefers"), "tools.external.prefers")
    for reference in (*required, *preferred):
        scope, separator, package_id = reference.partition("/")
        if not separator or scope not in {"global", "project"} or not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", package_id):
            raise ValueError("AGENT.md external Tool references must use global/<id> or project/<id>")
    overlap = set(required).intersection(preferred)
    if overlap:
        raise ValueError(f"AGENT.md external Tools cannot be both required and preferred: {', '.join(sorted(overlap))}")
    bundled_value = value.get("bundled")
    if bundled_value is None and "bundled" in value:
        raise ValueError("AGENT.md frontmatter tools.bundled must be a list")
    bundled = _string_list(bundled_value, "tools.bundled")
    _validate_bundled_tool_paths(directory, bundled)
    return required, preferred, bundled


def _validate_bundled_tool_paths(directory: Path, paths: list[str]) -> None:
    from .tool_packages import parse_tool_package

    root = directory.resolve()
    for raw_path in paths:
        candidate = Path(raw_path)
        if candidate.is_absolute() or ".." in candidate.parts or raw_path.replace("\\", "/").startswith("/"):
            raise ValueError("AGENT.md frontmatter tools.bundled must contain safe relative directories")
        target = (root / candidate).resolve()
        try:
            target.relative_to(root)
            if target.is_file():
                if target.suffix.lower() not in {".py", ".pyw", ".js", ".mjs", ".cjs", ".exe", ".com"}:
                    raise ValueError("Bundled CLI entrypoint must be a Python or Node.js script, or executable")
                from .tool_packages import ToolManager
                ToolManager._cli_id_from_path(target)
            else:
                parse_tool_package(target, "project", require_directory_name_match=False)
        except (OSError, RuntimeError, ValueError) as exc:
            raise ValueError(f"Bundled Tool or CLI '{raw_path}' is invalid: {exc}") from exc


def _validate_bundled_skill_paths(directory: Path, paths: list[str]) -> None:
    root = directory.resolve()
    for raw_path in paths:
        candidate = Path(raw_path)
        if candidate.is_absolute() or ".." in candidate.parts or raw_path.replace("\\", "/").startswith("/"):
            raise ValueError("AGENT.md frontmatter skills.bundled must contain safe relative directories")
        target = (root / candidate).resolve()
        try:
            target.relative_to(root)
        except ValueError as exc:
            raise ValueError("AGENT.md frontmatter skills.bundled must stay inside the Agent directory") from exc
        if not target.is_dir() or not (target / "SKILL.md").is_file():
            raise ValueError(f"Bundled Agent Skill '{raw_path}' must be a directory containing SKILL.md")
        _assert_tree_is_safe(target)


def _validate_script_paths(directory: Path, paths: list[str], field: str) -> None:
    """Keep script resources inside the safe Agent directory and directory-scoped."""

    root = directory.resolve()
    for raw_path in paths:
        candidate = Path(raw_path)
        if candidate.is_absolute() or ".." in candidate.parts or raw_path.replace("\\", "/").startswith("/"):
            raise ValueError(f"AGENT.md frontmatter {field} must contain safe relative directories")
        target = (root / candidate).resolve()
        try:
            target.relative_to(root)
        except ValueError as exc:
            raise ValueError(f"AGENT.md frontmatter {field} must stay inside the Agent directory") from exc
        if not target.is_dir():
            raise ValueError(f"Agent script resource '{raw_path}' must be an existing directory")
        _assert_tree_is_safe(target)
        _content_hash, file_count = _tree_fingerprint(target)
        if file_count == 0:
            raise ValueError(f"Agent script resource '{raw_path}' must contain at least one file")


def _source_from_provenance(scope: AgentScope, provenance: object) -> AgentSource:
    if scope == "distribution":
        return "builtin"
    if isinstance(provenance, dict) and provenance.get("source") in {"local", "git", "market"}:
        return provenance["source"]
    return "external"


def _catalog_hash(agents: list[AgentDescriptor]) -> str:
    payload = [{"name": item.name, "scope": item.scope, "content_hash": item.content_hash} for item in agents]
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()


def _validate_agent_name(name: str) -> None:
    if not _AGENT_NAME.fullmatch(name):
        raise ValueError("Agent name must be lowercase kebab-case")
