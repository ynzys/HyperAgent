"""Standard Agent Skill discovery, installation, and Run capability auditing.

The on-disk Skill directory is deliberately the source of truth.  The small
hidden provenance file only records how an installed directory arrived; a
directory copied in from outside remains discoverable without it.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import tempfile
import threading
import urllib.request
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal, Mapping
from urllib.parse import urlsplit, urlunsplit

import yaml
from pydantic import BaseModel, ConfigDict, Field

from .models import Project
from .product import PRODUCT_NAME, provenance_path, project_state_dir
from .project_scripts import _terminate_process_tree

SkillScope = Literal["global", "project"]
SkillSource = Literal["external", "local", "git"]
SkillStatus = Literal["ready", "invalid"]

_SKILL_NAME = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
_SKILL_FRONTMATTER_FIELDS = frozenset({"name", "description", "license", "compatibility", "metadata", "allowed-tools"})
_MAX_SKILL_FILE_BYTES = 256 * 1024
_MAX_SKILL_TREE_FILES = 1_000
_IGNORED_SKILL_ENTRY_NAMES = frozenset({".git"})
_UNSAFE_LINK_ERROR = "Skill directories cannot contain symbolic links or Windows reparse points"


class SkillDescriptor(BaseModel):
    """Public, path-safe metadata for one discovered Skill directory."""

    model_config = ConfigDict(extra="forbid")

    name: str
    description: str
    scope: SkillScope
    source: SkillSource
    status: SkillStatus = "ready"
    content_hash: str
    resource_count: int = Field(ge=0)
    git_url: str | None = None
    git_ref: str | None = None
    git_subdirectory: str | None = None
    git_revision: str | None = None
    error: str | None = None


class SkillCatalogResponse(BaseModel):
    """Settings-facing view of global and current-project Skill sources."""

    model_config = ConfigDict(extra="forbid")

    global_skills: list[SkillDescriptor] = Field(default_factory=list)
    project_skills: list[SkillDescriptor] = Field(default_factory=list)
    effective_skills: list[SkillDescriptor] = Field(default_factory=list)
    catalog_hash: str


@dataclass(frozen=True)
class _FoundSkill:
    descriptor: SkillDescriptor
    directory: Path


@dataclass(frozen=True)
class SkillSources:
    """Live Skill roots and metadata resolved for one runtime invocation."""

    global_root: Path
    project_root: Path
    catalog_hash: str
    effective_skills: tuple[SkillDescriptor, ...]
    available_scopes: frozenset[SkillScope] = frozenset({"global", "project"})

    @property
    def enabled(self) -> bool:
        return bool(self.effective_skills)

    def scope_enabled(self, scope: SkillScope) -> bool:
        return scope in self.available_scopes

    def audit_payload(self) -> dict[str, object]:
        return {
            "version": "skill_sources.v1",
            "catalog_hash": self.catalog_hash,
            "skills": [
                {
                    "name": skill.name,
                    "description": skill.description,
                    "scope": skill.scope,
                    "source": skill.source,
                    "content_hash": skill.content_hash,
                    "git_url": skill.git_url,
                    "git_revision": skill.git_revision,
                }
                for skill in self.effective_skills
            ],
        }


class SkillManager:
    """Own standard Skill roots, install provenance, and runtime discovery."""

    def __init__(self, state_root: Path) -> None:
        self.state_root = state_root
        self.global_root = state_root / "skills"
        self._mutation_locks: dict[str, threading.RLock] = {}
        self._mutation_locks_guard = threading.Lock()

    @staticmethod
    def project_root(project: Project) -> Path:
        return project_state_dir(project.canonical_path) / "skills"

    def catalog(self, project: Project | None = None) -> SkillCatalogResponse:
        _global_root, global_skills, _global_available = self._scope_entries("global", None)
        _project_root, project_skills, _project_available = self._scope_entries("project", project) if project else (None, [], False)
        effective = [
            item.descriptor for item in global_skills if item.descriptor.status == "ready"
        ] + [item.descriptor for item in project_skills if item.descriptor.status == "ready"]
        return SkillCatalogResponse(
            global_skills=[item.descriptor for item in global_skills],
            project_skills=[item.descriptor for item in project_skills],
            effective_skills=effective,
            catalog_hash=_catalog_hash(effective),
        )

    def list_scope(self, scope: SkillScope, project: Project | None = None) -> list[SkillDescriptor]:
        _root, found, _available = self._scope_entries(scope, project)
        return [item.descriptor for item in found]

    def read_skill(self, scope: SkillScope, name: str, project: Project | None = None) -> str:
        directory = self._skill_directory(scope, name, project)
        path = directory / "SKILL.md"
        if not path.is_file():
            raise ValueError(f"Skill '{name}' was not found in the {scope} directory")
        return path.read_text(encoding="utf-8")

    def skill_directory(self, scope: SkillScope, name: str, project: Project | None = None) -> Path:
        """Resolve one installed Skill directory without exposing roots in the API."""
        directory = self._skill_directory(scope, name, project)
        _assert_tree_is_safe(directory)
        return directory

    def save_skill(self, scope: SkillScope, name: str, content: str, project: Project | None = None) -> SkillDescriptor:
        with self._mutation_lock(scope, project):
            directory = self._skill_directory(scope, name, project)
            descriptor = self._parse_directory(directory, scope, content_override=content)
            if descriptor.name != name:
                raise ValueError("A Skill name cannot be changed by editing SKILL.md")
            target = directory / "SKILL.md"
            temporary = target.with_suffix(".md.tmp")
            temporary.write_text(content, encoding="utf-8", newline="\n")
            os.replace(temporary, target)
            return self._parse_directory(directory, scope, self._load_provenance(self._root_for(scope, project)).get(name))

    def create_skill(self, scope: SkillScope, name: str, content: str, project: Project | None = None) -> SkillDescriptor:
        if not _SKILL_NAME.fullmatch(name):
            raise ValueError("Skill name must be lowercase kebab-case")
        with self._mutation_lock(scope, project):
            root = self._checked_root_for(scope, project)
            root.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(prefix=f"{PRODUCT_NAME.lower()}-skill-create-", dir=root.parent) as temporary:
                source = Path(temporary) / name
                source.mkdir()
                (source / "SKILL.md").write_text(content, encoding="utf-8", newline="\n")
                descriptor = self._parse_directory(source, scope)
                return self._install_directory(
                    scope,
                    source,
                    descriptor,
                    project=project,
                    replace=False,
                    provenance={"source": "local", "path": str(root / name)},
                )

    def delete_skill(self, scope: SkillScope, name: str, project: Project | None = None) -> None:
        with self._mutation_lock(scope, project):
            directory = self._skill_directory(scope, name, project)
            _assert_tree_is_safe(directory)
            shutil.rmtree(directory)
            root = self._root_for(scope, project)
            provenance = self._load_provenance(root)
            if name in provenance:
                provenance.pop(name)
                self._write_provenance(root, provenance)

    def install_local(
        self,
        scope: SkillScope,
        source_path: str,
        *,
        project: Project | None = None,
        replace: bool = False,
        require_existing: bool = False,
    ) -> SkillDescriptor:
        source = Path(source_path).expanduser().resolve()
        if not source.is_dir():
            raise ValueError("Local Skill source must be an existing directory")
        descriptor = self._parse_directory(source, scope)
        with self._mutation_lock(scope, project):
            return self._install_directory(
                scope,
                source,
                descriptor,
                project=project,
                replace=replace,
                provenance={"source": "local", "path": str(source)},
                require_existing=require_existing,
            )

    def install_git(
        self,
        scope: SkillScope,
        url: str,
        *,
        ref: str | None = None,
        subdirectory: str | None = None,
        project: Project | None = None,
        replace: bool = False,
    ) -> SkillDescriptor:
        with self._mutation_lock(scope, project):
            normalized_url = _validated_git_repository_url(url)
            with tempfile.TemporaryDirectory(prefix=f"{PRODUCT_NAME.lower()}-skill-git-") as temporary:
                checkout = Path(temporary) / "repository"
                git_environment = os.environ.copy()
                system_proxies = urllib.request.getproxies()
                proxy_variables = {"http": "http_proxy", "https": "https_proxy", "all": "all_proxy"}
                if not any(git_environment.get(name) or git_environment.get(name.upper()) for name in proxy_variables.values()):
                    for scheme, environment_name in proxy_variables.items():
                        proxy = system_proxies.get(scheme)
                        if proxy:
                            git_environment[environment_name] = proxy
                system_no_proxy = system_proxies.get("no", "")
                if system_no_proxy and not (git_environment.get("no_proxy") or git_environment.get("NO_PROXY")):
                    git_environment["no_proxy"] = system_no_proxy
                git_environment["GIT_TERMINAL_PROMPT"] = "0"
                git_environment["GCM_INTERACTIVE"] = "never"
                command = ["git", "-c", "http.lowSpeedLimit=1024", "-c", "http.lowSpeedTime=30", "clone", "--depth", "1"]
                if ref and ref.strip():
                    command.extend(["--branch", ref.strip()])
                command.extend(["--", normalized_url, str(checkout)])
                retry_checkout = Path(temporary) / "repository-retry"
                retry_command = ["git", "-c", "http.version=HTTP/1.1", *command[1:-1], str(retry_checkout)]
                clone_result = None
                try:
                    for attempt, clone_command in enumerate((command, retry_command)):
                        # Git pack files are read-only on Windows. Let TemporaryDirectory
                        # handle cleanup of both attempts instead of deleting with rmtree.
                        checkout = Path(clone_command[-1])
                        try:
                            clone_result = _run_git_clone(clone_command, env=git_environment, timeout=120)
                        except subprocess.TimeoutExpired:
                            if attempt:
                                raise ValueError("Git clone timed out after retrying with HTTP/1.1")
                            continue
                        if clone_result.returncode == 0:
                            break
                        if attempt:
                            message = (clone_result.stderr or clone_result.stdout or "git clone failed").strip()
                            raise ValueError(f"Unable to clone Skill repository after retrying with HTTP/1.1: {message}")
                except FileNotFoundError as exc:
                    raise ValueError("Git is required to install a Skill from a repository") from exc
                source = _safe_subdirectory(checkout, subdirectory)
                descriptor = self._parse_directory(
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
                git_revision = revision.stdout.strip() if revision.returncode == 0 else None
                return self._install_directory(
                    scope,
                    source,
                    descriptor,
                    project=project,
                    replace=replace,
                    provenance={
                        "source": "git",
                        "url": normalized_url,
                        "ref": ref.strip() if ref else None,
                        "subdirectory": subdirectory.strip() if subdirectory else None,
                        "revision": git_revision,
                    },
                )

    def refresh_git(self, scope: SkillScope, name: str, project: Project | None = None) -> SkillDescriptor:
        with self._mutation_lock(scope, project):
            root = self._checked_root_for(scope, project)
            provenance = self._load_provenance(root).get(name)
            if not isinstance(provenance, dict) or provenance.get("source") != "git" or not isinstance(provenance.get("url"), str):
                raise ValueError(f"Skill '{name}' has no Git installation source")
            return self.install_git(
                scope,
                provenance["url"],
                ref=provenance.get("ref") if isinstance(provenance.get("ref"), str) else None,
                subdirectory=provenance.get("subdirectory") if isinstance(provenance.get("subdirectory"), str) else None,
                project=project,
                replace=True,
            )

    def sources_for_runtime(self, project: Project) -> SkillSources:
        """Resolve live Skill directories for one runtime invocation.

        Resources are not copied per Run. Immutable version storage belongs to
        the separate install/edit lifecycle design, not to runtime discovery.
        """
        global_root, global_skills, global_available = self._scope_entries(
            "global",
            None,
            require_safe_tree=True,
        )
        project_root, project_skills, project_available = self._scope_entries(
            "project",
            project,
            require_safe_tree=True,
        )
        effective = [
            item.descriptor
            for item in [*global_skills, *project_skills]
            if item.descriptor.status == "ready"
        ]
        available_scopes: set[SkillScope] = set()
        if global_available:
            available_scopes.add("global")
        if project_available:
            available_scopes.add("project")
        return SkillSources(
            global_root=global_root,
            project_root=project_root,
            catalog_hash=_catalog_hash(effective),
            effective_skills=tuple(effective),
            available_scopes=frozenset(available_scopes),
        )

    def _install_directory(
        self,
        scope: SkillScope,
        source: Path,
        descriptor: SkillDescriptor,
        *,
        project: Project | None,
        replace: bool,
        provenance: dict[str, object],
        require_existing: bool = False,
    ) -> SkillDescriptor:
        root = self._checked_root_for(scope, project)
        destination = root / descriptor.name
        if require_existing and not destination.is_dir():
            raise ValueError(f"Skill '{descriptor.name}' was not found in the {scope} directory; install it first")
        if destination.exists() and not replace:
            raise ValueError(f"Skill '{descriptor.name}' already exists in the {scope} directory")
        if destination.exists():
            _assert_tree_is_safe(destination)
        destination_resolved = destination.resolve() if destination.exists() else destination.absolute()
        if source == destination_resolved:
            raise ValueError("A Skill cannot be installed from its destination directory")
        root.mkdir(parents=True, exist_ok=True)

        with tempfile.TemporaryDirectory(prefix=f"{PRODUCT_NAME.lower()}-skill-install-", dir=root.parent) as temporary:
            staged = Path(temporary) / descriptor.name
            _copy_skill_tree(source, staged)
            self._parse_directory(staged, scope)
            backup = root / f".{descriptor.name}.backup"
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

        provenance_entries = self._load_provenance(root)
        provenance_entries[descriptor.name] = {**provenance, "installed_at": _timestamp()}
        self._write_provenance(root, provenance_entries)
        return self._parse_directory(destination, scope, provenance_entries[descriptor.name])

    def _scan_root(self, root: Path, scope: SkillScope) -> list[_FoundSkill]:
        if not root.exists():
            return []
        if not root.is_dir():
            return []
        provenance = self._load_provenance(root)
        found: list[_FoundSkill] = []
        for child in sorted(root.iterdir(), key=lambda item: item.name.lower()):
            if child.name.startswith(".") or not child.is_dir():
                continue
            try:
                descriptor = self._parse_directory(child, scope, provenance.get(child.name))
            except ValueError as exc:
                found.append(
                    _FoundSkill(
                        SkillDescriptor(
                            name=child.name,
                            description="Invalid Skill directory",
                            scope=scope,
                            source=_source_from_provenance(provenance.get(child.name)),
                            status="invalid",
                            content_hash="",
                            resource_count=0,
                            error=str(exc),
                        ),
                        child,
                    )
                )
            else:
                found.append(_FoundSkill(descriptor, child))
        return found

    def _scope_entries(
        self,
        scope: SkillScope,
        project: Project | None,
        *,
        require_safe_tree: bool = False,
    ) -> tuple[Path, list[_FoundSkill], bool]:
        root = self._root_for(scope, project)
        try:
            self._assert_root_is_safe(scope, project, root)
            if require_safe_tree and root.is_dir():
                _assert_tree_is_safe(root)
        except ValueError:
            return root, [], False
        return root, self._scan_root(root, scope), True

    def _parse_directory(
        self,
        directory: Path,
        scope: SkillScope,
        provenance: object | None = None,
        *,
        content_override: str | None = None,
        require_directory_name_match: bool = True,
    ) -> SkillDescriptor:
        if not directory.is_dir():
            raise ValueError("Skill source must be a directory")
        _assert_tree_is_safe(directory)
        skill_path = directory / "SKILL.md"
        if not skill_path.is_file():
            raise ValueError("Skill directory must contain SKILL.md")
        if content_override is None:
            if skill_path.stat().st_size > _MAX_SKILL_FILE_BYTES:
                raise ValueError("SKILL.md is too large")
            try:
                content = skill_path.read_text(encoding="utf-8")
            except UnicodeDecodeError as exc:
                raise ValueError("SKILL.md must be valid UTF-8") from exc
        else:
            if len(content_override.encode("utf-8")) > _MAX_SKILL_FILE_BYTES:
                raise ValueError("SKILL.md is too large")
            content = content_override
        metadata = _parse_frontmatter(content)
        name = metadata.get("name")
        description = metadata.get("description")
        if not isinstance(name, str) or len(name) > 64 or not _SKILL_NAME.fullmatch(name):
            raise ValueError("SKILL.md frontmatter requires a lowercase kebab-case name")
        if require_directory_name_match and name != directory.name:
            raise ValueError("Skill directory name must match frontmatter name")
        if not isinstance(description, str) or not description.strip():
            raise ValueError("SKILL.md frontmatter requires a description")
        description = description.strip()
        if len(description) > 1024 or "<" in description or ">" in description:
            raise ValueError("SKILL.md frontmatter description must be at most 1,024 characters and cannot contain angle brackets")
        unexpected_fields = sorted(set(metadata) - _SKILL_FRONTMATTER_FIELDS)
        if unexpected_fields:
            raise ValueError("SKILL.md frontmatter contains unsupported fields: " + ", ".join(unexpected_fields))
        for field in ("license", "compatibility"):
            if field in metadata and not isinstance(metadata[field], str):
                raise ValueError(f"SKILL.md frontmatter {field} must be a string")
        compatibility = metadata.get("compatibility")
        if isinstance(compatibility, str) and len(compatibility) > 500:
            raise ValueError("SKILL.md frontmatter compatibility must be at most 500 characters")
        metadata_values = metadata.get("metadata")
        if "metadata" in metadata and (
            not isinstance(metadata_values, dict)
            or any(not isinstance(key, str) or not isinstance(value, str) for key, value in metadata_values.items())
        ):
            raise ValueError("SKILL.md frontmatter metadata must be a mapping of strings to strings")
        allowed_tools = metadata.get("allowed-tools")
        if "allowed-tools" in metadata and not isinstance(allowed_tools, str):
            raise ValueError("SKILL.md frontmatter allowed-tools must be a string")
        body_match = re.match(r"^---\s*\n.*?\n---\s*\n(.*)$", content, re.DOTALL)
        if body_match is None or not body_match.group(1).strip():
            raise ValueError("SKILL.md must contain instructions after frontmatter")
        content_hash, resource_count = _tree_fingerprint(directory, content_override=content_override)
        provenance_data = provenance if isinstance(provenance, dict) else {}
        return SkillDescriptor(
            name=name,
            description=description.strip(),
            scope=scope,
            source=_source_from_provenance(provenance_data),
            content_hash=content_hash,
            resource_count=resource_count,
            git_url=_optional_string(provenance_data.get("url")),
            git_ref=_optional_string(provenance_data.get("ref")),
            git_subdirectory=_optional_string(provenance_data.get("subdirectory")),
            git_revision=_optional_string(provenance_data.get("revision")),
        )

    def _root_for(self, scope: SkillScope, project: Project | None) -> Path:
        if scope == "global":
            return self.global_root
        if project is None:
            raise ValueError("A project is required for project-scoped Skills")
        return self.project_root(project)

    def _checked_root_for(self, scope: SkillScope, project: Project | None) -> Path:
        root = self._root_for(scope, project)
        self._assert_root_is_safe(scope, project, root)
        return root

    def _mutation_lock(self, scope: SkillScope, project: Project | None) -> threading.RLock:
        root = self._root_for(scope, project).absolute()
        key = os.path.normcase(str(root))
        with self._mutation_locks_guard:
            lock = self._mutation_locks.get(key)
            if lock is None:
                lock = threading.RLock()
                self._mutation_locks[key] = lock
            return lock

    def _assert_root_is_safe(self, scope: SkillScope, project: Project | None, root: Path) -> None:
        if scope == "global":
            allowed_container = self.state_root
        else:
            if project is None:
                raise ValueError("A project is required for project-scoped Skills")
            allowed_container = Path(project.canonical_path)
        _assert_skill_root_is_safe(root, allowed_container)

    def _skill_directory(self, scope: SkillScope, name: str, project: Project | None) -> Path:
        if not _SKILL_NAME.fullmatch(name):
            raise ValueError("Skill name must be lowercase kebab-case")
        directory = self._checked_root_for(scope, project) / name
        if not directory.is_dir():
            raise ValueError(f"Skill '{name}' was not found in the {scope} directory")
        _assert_tree_is_safe(directory)
        return directory

    @staticmethod
    def _load_provenance(root: Path) -> dict[str, dict[str, object]]:
        path = provenance_path(root)
        if not path.is_file():
            return {}
        try:
            document = json.loads(path.read_text(encoding="utf-8"))
            skills = document.get("skills", {}) if isinstance(document, dict) else {}
            entries = {
                name: dict(value)
                for name, value in skills.items()
                if isinstance(name, str) and isinstance(value, dict)
            }
            if _redact_git_credentials_from_provenance(entries):
                SkillManager._write_provenance(root, entries)
            return entries
        except (OSError, json.JSONDecodeError):
            return {}

    @staticmethod
    def _write_provenance(root: Path, entries: dict[str, dict[str, object]]) -> None:
        root.mkdir(parents=True, exist_ok=True)
        target = provenance_path(root, for_write=True)
        temporary = target.with_suffix(".tmp")
        payload = {"version": 1, "skills": entries}
        temporary.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8", newline="\n")
        os.replace(temporary, target)


def _parse_frontmatter(content: str) -> dict[str, object]:
    match = re.match(r"^---\s*\n(.*?)\n---\s*\n", content, re.DOTALL)
    if not match:
        raise ValueError("SKILL.md must begin with YAML frontmatter")
    try:
        document = yaml.load(match.group(1), Loader=_UniqueKeySafeLoader)
    except yaml.YAMLError as exc:
        raise ValueError("SKILL.md frontmatter is not valid YAML") from exc
    if not isinstance(document, dict):
        raise ValueError("SKILL.md frontmatter must be a mapping")
    if any(not isinstance(key, str) for key in document):
        raise ValueError("SKILL.md frontmatter keys must be strings")
    return document


class _UniqueKeySafeLoader(yaml.SafeLoader):
    pass


def _construct_unique_mapping(loader, node, deep=False):
    mapping = {}
    for key_node, value_node in node.value:
        key = loader.construct_object(key_node, deep=deep)
        try:
            duplicate = key in mapping
        except TypeError as exc:
            raise yaml.constructor.ConstructorError(
                "while constructing a mapping", node.start_mark,
                "found an unhashable key", key_node.start_mark,
            ) from exc
        if duplicate:
            raise yaml.constructor.ConstructorError(
                "while constructing a mapping", node.start_mark,
                f"found duplicate key {key!r}", key_node.start_mark,
            )
        mapping[key] = loader.construct_object(value_node, deep=deep)
    return mapping


_UniqueKeySafeLoader.add_constructor(
    yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG,
    _construct_unique_mapping,
)


def _tree_fingerprint(
    directory: Path,
    *,
    content_override: str | None = None,
    max_files: int | None = _MAX_SKILL_TREE_FILES,
    ignored_paths: frozenset[str] = frozenset(),
) -> tuple[str, int]:
    digest = hashlib.sha256()
    resource_count = 0
    file_count = 0
    for path in _safe_tree_files(directory, ignored_paths=ignored_paths):
        relative = path.relative_to(directory).as_posix()
        file_count += 1
        if max_files is not None and file_count > max_files:
            raise ValueError("Skill directory contains too many files")
        if relative != "SKILL.md":
            resource_count += 1
        if relative == "SKILL.md" and content_override is not None:
            data = content_override.encode("utf-8")
        digest.update(relative.encode("utf-8"))
        digest.update(b"\0")
        if relative == "SKILL.md" and content_override is not None:
            digest.update(data)
        else:
            with path.open("rb") as stream:
                for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                    digest.update(chunk)
        digest.update(b"\0")
    return digest.hexdigest(), resource_count


def _safe_tree_files(directory: Path, *, ignored_paths: frozenset[str] = frozenset()) -> list[Path]:
    files: list[Path] = []
    stack = [directory]
    while stack:
        current = stack.pop()
        _assert_path_is_safe(current)
        try:
            entries = list(os.scandir(current))
        except OSError as exc:
            raise ValueError(f"Unable to inspect Skill directory: {exc}") from exc
        for entry in entries:
            child = Path(entry.path)
            if child.name in _IGNORED_SKILL_ENTRY_NAMES:
                continue
            relative = child.relative_to(directory).as_posix()
            if relative in ignored_paths:
                continue
            _assert_path_is_safe(child)
            if entry.is_dir(follow_symlinks=False):
                stack.append(child)
            elif entry.is_file(follow_symlinks=False):
                files.append(child)
    return sorted(files, key=lambda item: item.relative_to(directory).as_posix())


def _assert_tree_is_safe(directory: Path) -> None:
    stack = [directory]
    while stack:
        current = stack.pop()
        _assert_path_is_safe(current)
        try:
            entries = list(os.scandir(current))
        except OSError as exc:
            raise ValueError(f"Unable to inspect Skill directory: {exc}") from exc
        for entry in entries:
            child = Path(entry.path)
            if child.name in _IGNORED_SKILL_ENTRY_NAMES:
                continue
            _assert_path_is_safe(child)
            if entry.is_dir(follow_symlinks=False):
                stack.append(child)


def _assert_path_is_safe(path: Path) -> None:
    if path.is_symlink() or _is_reparse_point(path):
        raise ValueError(_UNSAFE_LINK_ERROR)


def _is_reparse_point(path: Path) -> bool:
    try:
        attributes = getattr(path.lstat(), "st_file_attributes", 0)
    except FileNotFoundError:
        return False
    return bool(attributes & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0))


def _assert_skill_root_is_safe(root: Path, allowed_container: Path) -> None:
    root_absolute = root.absolute()
    container_absolute = allowed_container.absolute()
    try:
        relative = root_absolute.relative_to(container_absolute)
    except ValueError as exc:
        raise ValueError("Skill root must stay within its owning directory") from exc

    current = container_absolute
    _assert_path_is_safe(current)
    for part in relative.parts:
        current = current / part
        if current.exists():
            _assert_path_is_safe(current)
    try:
        resolved_root = root.resolve(strict=False)
        resolved_container = container_absolute.resolve(strict=False)
        resolved_root.relative_to(resolved_container)
    except ValueError as exc:
        raise ValueError("Skill root must stay within its owning directory") from exc


def _copy_skill_tree(
    source: Path,
    destination: Path,
    *,
    max_files: int | None = _MAX_SKILL_TREE_FILES,
    ignored_paths: frozenset[str] = frozenset(),
) -> None:
    _assert_tree_is_safe(source)
    _tree_fingerprint(source, max_files=max_files, ignored_paths=ignored_paths)
    shutil.copytree(
        source,
        destination,
        copy_function=shutil.copy2,
        ignore=shutil.ignore_patterns(*_IGNORED_SKILL_ENTRY_NAMES),
    )


def _run_git_clone(command: list[str], *, env: Mapping[str, str], timeout: float) -> subprocess.CompletedProcess[str]:
    process = subprocess.Popen(
        command,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env=env,
        start_new_session=os.name != "nt",
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0,
    )
    try:
        stdout, stderr = process.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        # subprocess.run kills only the parent on Windows and then waits without
        # a deadline for pipes still held by git-remote-https/index-pack children.
        _terminate_process_tree(process)
        process.communicate(timeout=5)
        raise
    return subprocess.CompletedProcess(command, process.returncode, stdout, stderr)


def _safe_subdirectory(repository: Path, value: str | None) -> Path:
    if not value or not value.strip():
        return repository
    candidate = Path(value.strip())
    if candidate.is_absolute() or ".." in candidate.parts:
        raise ValueError("Git Skill subdirectory must stay within the repository")
    resolved = (repository / candidate).resolve()
    try:
        resolved.relative_to(repository.resolve())
    except ValueError as exc:
        raise ValueError("Git Skill subdirectory must stay within the repository") from exc
    if not resolved.is_dir():
        raise ValueError("Git Skill subdirectory was not found")
    return resolved


def _validated_git_repository_url(value: str) -> str:
    normalized = value.strip()
    if not normalized:
        raise ValueError("Git repository URL is required")
    if normalized.startswith("-"):
        raise ValueError("Git repository URL must not begin with a command option")
    if _without_http_url_userinfo(normalized) != normalized:
        raise ValueError(
            "Git repository URLs must not include a username or token. "
            "Use an SSH URL or Git Credential Manager instead."
        )
    is_windows_path = bool(re.match(r"^[A-Za-z]:[\\/]", normalized))
    parsed = urlsplit(normalized)
    if parsed.scheme and not is_windows_path and parsed.scheme.lower() not in {"http", "https", "ssh", "git", "file"}:
        raise ValueError("Git repository URL must use HTTP, HTTPS, SSH, Git, or a local repository path")
    if not parsed.scheme and ":" in normalized and not is_windows_path:
        if not re.match(r"^(?:[^/@:]+@)?[^/:]+:.+", normalized):
            raise ValueError("Git repository URL must use a supported Git URL or local repository path")
    return normalized


def _redact_git_credentials_from_provenance(entries: dict[str, dict[str, object]]) -> bool:
    changed = False
    for entry in entries.values():
        if entry.get("source") != "git" or not isinstance(entry.get("url"), str):
            continue
        url = entry["url"]
        redacted = _without_http_url_userinfo(url)
        if redacted != url:
            entry["url"] = redacted
            changed = True
    return changed


def _without_http_url_userinfo(value: str) -> str:
    try:
        parsed = urlsplit(value)
    except ValueError:
        return value
    if parsed.scheme.lower() not in {"http", "https"} or parsed.username is None:
        return value
    return urlunsplit((parsed.scheme, parsed.netloc.rpartition("@")[2], parsed.path, parsed.query, parsed.fragment))


def _catalog_hash(skills: list[SkillDescriptor]) -> str:
    payload = [
        {"name": item.name, "scope": item.scope, "content_hash": item.content_hash}
        for item in skills
    ]
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()


def _source_from_provenance(value: object) -> SkillSource:
    if isinstance(value, dict) and value.get("source") == "git":
        return "git"
    if isinstance(value, dict) and value.get("source") == "local":
        return "local"
    return "external"


def _optional_string(value: object) -> str | None:
    return value.strip() if isinstance(value, str) and value.strip() else None


def _timestamp() -> str:
    return datetime.now(UTC).isoformat()
