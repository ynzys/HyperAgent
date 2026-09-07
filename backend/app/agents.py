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
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from .models import Project
from .skills import (
    _MAX_SKILL_FILE_BYTES,
    _assert_skill_root_is_safe,
    _assert_tree_is_safe,
    _copy_skill_tree,
    _optional_string,
    _parse_frontmatter,
    _safe_subdirectory,
    _tree_fingerprint,
    _validated_git_repository_url,
)

AgentScope = Literal["distribution", "global", "project"]
MutableAgentScope = Literal["global", "project"]
AgentSource = Literal["builtin", "external", "local", "git", "market"]
AgentStatus = Literal["ready", "invalid"]

_AGENT_NAME = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
_AGENT_VERSION = re.compile(r"^\d+\.\d+\.\d+(?:[-+][0-9A-Za-z.-]+)?$")
_MCP_SERVER_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
_PROVENANCE_FILE = ".hyperagent-installations.json"
_MAX_AGENT_TURNS = 100
_NATIVE_AGENT_TOOLS = frozenset(
    {
        "ls",
        "read_file",
        "glob",
        "grep",
        "write_file",
        "edit_file",
        "delete_file",
        "execute",
        "task",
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
        "optional",
        "max_turns",
    }
)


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
    overrides: AgentScope | None = None
    overridden_by: AgentScope | None = None
    effective: bool = False
    git_url: str | None = None
    git_ref: str | None = None
    git_subdirectory: str | None = None
    git_revision: str | None = None
    error: str | None = None


class AgentMcpRequirement(BaseModel):
    """One v2 MCP request before the Runtime resolves its local scope."""

    model_config = ConfigDict(extra="forbid")

    server: str
    scope: Literal["global", "project"] | None = None
    tools: tuple[str, ...] | None = None


class AgentProfile(AgentDescriptor):
    """The complete, immutable Profile material needed for one queued Run."""

    instructions: str
    model: str | None = None
    builtin_capability_refs: tuple[str, ...] = ()
    mcp_capability_refs: tuple[str, ...] = ()
    skill_refs: tuple[str, ...] = ()
    script_paths: tuple[str, ...] = ()
    optional_builtin_capability_refs: tuple[str, ...] = ()
    optional_mcp_capability_refs: tuple[str, ...] = ()
    optional_skill_refs: tuple[str, ...] = ()
    optional_script_paths: tuple[str, ...] = ()
    # None keeps v1's existing runtime behavior. A v2 list is an explicit
    # filter over the native tools the runtime would otherwise expose.
    native_tool_allowlist: tuple[str, ...] | None = None
    native_tool_denylist: tuple[str, ...] = ()
    inherits_parent_capabilities: bool = False
    bundled_skill_paths: tuple[str, ...] = ()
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


class AgentManager:
    """Own standard Agent roots and resolve their override precedence."""

    def __init__(self, state_root: Path, distribution_root: Path | None = None) -> None:
        self.state_root = state_root
        self.distribution_root = distribution_root or Path(__file__).with_name("agents")
        self._distribution_container = (
            distribution_root.parent if distribution_root is not None else Path(__file__).parent
        )
        self.global_root = state_root / "agents"
        self._mutation_locks: dict[str, threading.RLock] = {}
        self._mutation_locks_guard = threading.Lock()

    @staticmethod
    def project_root(project: Project) -> Path:
        return Path(project.canonical_path) / ".hyperagent" / "agents"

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
                provenance={"source": "local", "path": str(source)},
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
    ) -> AgentDescriptor:
        with self._mutation_lock(scope, project):
            normalized_url = _validated_git_repository_url(url)
            with tempfile.TemporaryDirectory(prefix="hyperagent-agent-git-") as temporary:
                checkout = Path(temporary) / "repository"
                command = ["git", "clone", "--depth", "1"]
                if ref and ref.strip():
                    command.extend(["--branch", ref.strip()])
                command.extend([normalized_url, str(checkout)])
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
                    provenance={
                        "source": "git",
                        "url": normalized_url,
                        "ref": ref.strip() if ref else None,
                        "subdirectory": subdirectory.strip() if subdirectory else None,
                        "revision": revision.stdout.strip() if revision.returncode == 0 else None,
                    },
                )

    def refresh_git(self, scope: MutableAgentScope, name: str, project: Project | None = None) -> AgentDescriptor:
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
            )

    def _install_directory(
        self,
        scope: MutableAgentScope,
        source: Path,
        profile: AgentProfile,
        *,
        project: Project | None,
        replace: bool,
        provenance: dict[str, object],
    ) -> AgentDescriptor:
        root = self._checked_root_for(scope, project)
        root.mkdir(parents=True, exist_ok=True)
        destination = root / profile.name
        if destination.exists() and not replace:
            raise ValueError(f"Agent '{profile.name}' already exists in the {scope} directory")
        if destination.exists():
            _assert_tree_is_safe(destination)
        if source.resolve() == destination.resolve():
            raise ValueError("An Agent cannot be installed from its destination directory")
        with tempfile.TemporaryDirectory(prefix="hyperagent-agent-install-", dir=root.parent) as temporary:
            staged = Path(temporary) / profile.name
            _copy_skill_tree(source, staged)
            self._parse_directory(staged, scope)
            backup = root / f".{profile.name}.backup"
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
        entries = self._provenance_for(scope, project)
        entries[profile.name] = provenance
        self._write_provenance(root, entries)
        return self._parse_directory(destination, scope, entries[profile.name])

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
                profile = self._parse_directory(child, scope, provenance.get(child.name))
            except ValueError as exc:
                found.append(
                    _FoundAgent(
                        AgentDescriptor(
                            name=child.name,
                            version="",
                            description="Invalid Agent directory",
                            scope=scope,
                            source=_source_from_provenance(scope, provenance.get(child.name)),
                            status="invalid",
                            content_hash="",
                            capability_hash="",
                            resource_count=0,
                            error=str(exc),
                        ),
                        child,
                    )
                )
            else:
                found.append(_FoundAgent(profile, child))
        return found

    def _parse_directory(
        self,
        directory: Path,
        scope: AgentScope,
        provenance: object | None = None,
        *,
        content_override: str | None = None,
        require_directory_name_match: bool = True,
    ) -> AgentProfile:
        if not directory.is_dir():
            raise ValueError("Agent source must be a directory")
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
        metadata = _parse_frontmatter(content)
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
        model = metadata.get("model")
        if model is not None and (not isinstance(model, str) or not model.strip() or model == "inherit"):
            model = None
        elif isinstance(model, str):
            model = model.strip()
        schema_version = metadata.get("schema_version", 1)
        if isinstance(schema_version, bool) or not isinstance(schema_version, int) or schema_version not in {1, 2}:
            raise ValueError("AGENT.md frontmatter schema_version must be 1 or 2")
        if schema_version == 2:
            (
                capabilities,
                skills,
                scripts,
                optional,
                native_allow,
                native_deny,
                bundled_skills,
                mcp_requirements,
                optional_mcp_requirements,
            ) = _parse_v2_resources(metadata, directory)
        else:
            capabilities = _string_list_map(metadata.get("capabilities"), "capabilities", {"builtin", "mcp"})
            skills = _string_list(metadata.get("skills"), "skills")
            scripts = _string_list(metadata.get("scripts"), "scripts")
            optional = _optional_dependency_lists(metadata.get("optional"))
            native_allow = None
            native_deny = []
            bundled_skills = []
            mcp_requirements = []
            optional_mcp_requirements = []
        for field, required in (
            ("builtin", capabilities["builtin"]),
            ("mcp", capabilities["mcp"]),
            ("skills", skills),
            ("scripts", scripts),
        ):
            overlap = set(required).intersection(optional[field])
            if overlap:
                raise ValueError(
                    f"AGENT.md frontmatter {field} dependencies cannot be both required and optional: {', '.join(sorted(overlap))}"
                )
        _validate_script_paths(directory, scripts, "scripts")
        _validate_script_paths(directory, optional["scripts"], "optional.scripts")
        max_turns = metadata.get("max_turns")
        if max_turns is not None and (isinstance(max_turns, bool) or not isinstance(max_turns, int) or not 1 <= max_turns <= _MAX_AGENT_TURNS):
            raise ValueError(f"AGENT.md frontmatter max_turns must be an integer from 1 to {_MAX_AGENT_TURNS}")
        content_hash, resource_count = _tree_fingerprint(directory, content_override=content_override)
        capability_hash = hashlib.sha256(
            json.dumps(
                {
                    "builtin": capabilities["builtin"],
                    "mcp": capabilities["mcp"],
                    "skills": skills,
                    "scripts": scripts,
                    "optional": optional,
                    "native": {"allow": native_allow, "deny": native_deny},
                    "bundled_skills": bundled_skills,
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
            builtin_capability_refs=tuple(capabilities["builtin"]),
            mcp_capability_refs=tuple(capabilities["mcp"]),
            skill_refs=tuple(skills),
            script_paths=tuple(scripts),
            optional_builtin_capability_refs=tuple(optional["builtin"]),
            optional_mcp_capability_refs=tuple(optional["mcp"]),
            optional_skill_refs=tuple(optional["skills"]),
            optional_script_paths=tuple(optional["scripts"]),
            native_tool_allowlist=tuple(native_allow) if native_allow is not None else None,
            native_tool_denylist=tuple(native_deny),
            inherits_parent_capabilities=schema_version == 2,
            bundled_skill_paths=tuple(bundled_skills),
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
        path = root / _PROVENANCE_FILE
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
        target = root / _PROVENANCE_FILE
        temporary = target.with_suffix(".tmp")
        temporary.write_text(
            json.dumps({"version": 1, "agents": entries}, indent=2, sort_keys=True),
            encoding="utf-8",
            newline="\n",
        )
        os.replace(temporary, target)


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


def _string_list_map(value: object, field: str, allowed_keys: set[str]) -> dict[str, list[str]]:
    if value is None:
        return {key: [] for key in allowed_keys}
    if not isinstance(value, dict) or set(value) - allowed_keys:
        keys = ", ".join(sorted(allowed_keys))
        raise ValueError(f"AGENT.md frontmatter {field} must only contain: {keys}")
    return {key: _string_list(value.get(key), f"{field}.{key}") for key in allowed_keys}


def _string_list(value: object, field: str) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, list) or any(not isinstance(item, str) or not item.strip() for item in value):
        raise ValueError(f"AGENT.md frontmatter {field} must be a list of non-empty strings")
    return list(dict.fromkeys(item.strip() for item in value))


def _parse_v2_resources(
    metadata: dict[str, object], directory: Path
) -> tuple[
    dict[str, list[str]],
    list[str],
    list[str],
    dict[str, list[str]],
    list[str],
    list[str],
    list[str],
    list[AgentMcpRequirement],
    list[AgentMcpRequirement],
]:
    """Parse v2 resource groups into the stable v1 runtime contract."""

    if metadata.get("optional") is not None:
        raise ValueError("AGENT.md schema_version 2 uses requires/prefers inside each resource group, not optional")
    raw_capabilities = metadata.get("capabilities")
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
    builtin = _string_list(raw_builtin.get("allow"), "capabilities.builtin.allow")
    if any(not item.startswith("builtin:") for item in builtin):
        raise ValueError("AGENT.md frontmatter capabilities.builtin.allow must contain builtin:* references")

    raw_mcp = raw_capabilities.get("mcp", {})
    if not isinstance(raw_mcp, dict) or set(raw_mcp) - {"requires", "prefers"}:
        raise ValueError("AGENT.md frontmatter capabilities.mcp only contains: requires, prefers")
    mcp_requires = _mcp_requirements(raw_mcp.get("requires"), "capabilities.mcp.requires")
    mcp_prefers = _mcp_requirements(raw_mcp.get("prefers"), "capabilities.mcp.prefers")
    duplicate_mcp = {(item.scope, item.server) for item in mcp_requires}.intersection(
        {(item.scope, item.server) for item in mcp_prefers}
    )
    if duplicate_mcp:
        formatted = ", ".join(f"{scope or 'auto'}:{server}" for scope, server in sorted(duplicate_mcp))
        raise ValueError(f"AGENT.md MCP entries cannot be both required and preferred: {formatted}")

    skills, optional_skills, bundled_skills = _v2_skills(metadata.get("skills"), directory)
    scripts = _v2_scripts(metadata.get("scripts"), directory)
    return (
        {"builtin": builtin, "mcp": []},
        skills,
        scripts,
        {"builtin": [], "mcp": [], "skills": optional_skills, "scripts": []},
        native_allow,
        native_deny,
        bundled_skills,
        mcp_requires,
        mcp_prefers,
    )


def _mcp_requirements(value: object, field: str) -> list[AgentMcpRequirement]:
    if value is None:
        return []
    if not isinstance(value, list):
        raise ValueError(f"AGENT.md frontmatter {field} must be a list")
    result: list[AgentMcpRequirement] = []
    seen: set[tuple[str | None, str]] = set()
    for index, item in enumerate(value):
        if not isinstance(item, dict) or set(item) - {"server", "scope", "tools"}:
            raise ValueError(f"AGENT.md frontmatter {field}[{index}] must contain only server, scope, tools")
        server = item.get("server")
        scope = item.get("scope")
        tools = item.get("tools", "*")
        if not isinstance(server, str) or not _MCP_SERVER_ID.fullmatch(server):
            raise ValueError(f"AGENT.md frontmatter {field}[{index}].server is invalid")
        if scope is not None and scope not in {"global", "project"}:
            raise ValueError(f"AGENT.md frontmatter {field}[{index}].scope must be global or project")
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
        result.append(AgentMcpRequirement(server=server, scope=scope, tools=tuple(normalized_tools) if normalized_tools is not None else None))
    return result


def _v2_skills(value: object, directory: Path) -> tuple[list[str], list[str], list[str]]:
    if value is None:
        return [], [], []
    if not isinstance(value, dict) or set(value) - {"external", "bundled"}:
        raise ValueError("AGENT.md schema_version 2 skills only contain: external, bundled")
    external = value.get("external", {})
    if not isinstance(external, dict) or set(external) - {"requires", "prefers"}:
        raise ValueError("AGENT.md frontmatter skills.external only contains: requires, prefers")
    required = _string_list(external.get("requires"), "skills.external.requires")
    preferred = _string_list(external.get("prefers"), "skills.external.prefers")
    overlap = set(required).intersection(preferred)
    if overlap:
        raise ValueError(f"AGENT.md external Skills cannot be both required and preferred: {', '.join(sorted(overlap))}")
    bundled = _string_list(value.get("bundled"), "skills.bundled")
    _validate_bundled_skill_paths(directory, bundled)
    return required, preferred, bundled


def _v2_scripts(value: object, directory: Path) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, dict) or set(value) - {"bundled", "external"}:
        raise ValueError("AGENT.md schema_version 2 scripts only contain: bundled, external")
    external = value.get("external")
    if external not in (None, {}, []):
        raise ValueError("AGENT.md scripts.external is not supported until the script registry is implemented")
    bundled = _string_list(value.get("bundled"), "scripts.bundled")
    _validate_script_paths(directory, bundled, "scripts.bundled")
    return bundled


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


def _optional_dependency_lists(value: object) -> dict[str, list[str]]:
    """Parse optional dependencies without changing the required-list contract."""

    keys = {"builtin", "mcp", "skills", "scripts"}
    if value is None:
        return {key: [] for key in keys}
    if not isinstance(value, dict) or set(value) - keys:
        raise ValueError("AGENT.md frontmatter optional must only contain: builtin, mcp, skills, scripts")
    return {key: _string_list(value.get(key), f"optional.{key}") for key in keys}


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
        if target.exists():
            if not target.is_dir():
                raise ValueError(f"Agent script resource '{raw_path}' must be a directory")
            _assert_tree_is_safe(target)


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
