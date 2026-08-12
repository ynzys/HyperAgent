"""Standard Agent Skill discovery, installation, and immutable Run snapshots.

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
import subprocess
import tempfile
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Literal, Mapping

import yaml
from pydantic import BaseModel, ConfigDict, Field

from .models import Project

SkillScope = Literal["global", "project"]
SkillSource = Literal["external", "local", "git"]
SkillStatus = Literal["ready", "shadowed", "invalid"]

_SKILL_NAME = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
_PROVENANCE_FILE = ".hyperagent-installations.json"
_MANIFEST_FILE = "skill-snapshot.json"
_MAX_SKILL_FILE_BYTES = 256 * 1024
_MAX_SKILL_TREE_BYTES = 20 * 1024 * 1024
_MAX_SKILL_TREE_FILES = 1_000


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
class SkillSnapshot:
    """Materialized, immutable Skill roots used by one Run and its resumes."""

    global_root: Path
    project_root: Path
    catalog_hash: str
    effective_skills: tuple[SkillDescriptor, ...]

    @property
    def enabled(self) -> bool:
        return bool(self.effective_skills)

    def audit_payload(self) -> dict[str, object]:
        return {
            "version": "skill_snapshot.v1",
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
    """Own standard Skill roots, install provenance, and Run materialization."""

    def __init__(self, state_root: Path) -> None:
        self.state_root = state_root
        self.global_root = state_root / "skills"
        self.snapshot_root = state_root / "runtime" / "skill-snapshots"

    @staticmethod
    def project_root(project: Project) -> Path:
        return Path(project.canonical_path) / ".hyperagent" / "skills"

    def catalog(self, project: Project | None = None) -> SkillCatalogResponse:
        global_skills = self._scan_root(self.global_root, "global")
        project_skills = self._scan_root(self.project_root(project), "project") if project else []
        project_names = {item.descriptor.name for item in project_skills if item.descriptor.status == "ready"}
        projected_global = [
            item.descriptor.model_copy(update={"status": "shadowed"})
            if item.descriptor.name in project_names and item.descriptor.status == "ready"
            else item.descriptor
            for item in global_skills
        ]
        effective = [
            item for item in projected_global if item.status == "ready"
        ] + [item.descriptor for item in project_skills if item.descriptor.status == "ready"]
        return SkillCatalogResponse(
            global_skills=projected_global,
            project_skills=[item.descriptor for item in project_skills],
            effective_skills=effective,
            catalog_hash=_catalog_hash(effective),
        )

    def list_scope(self, scope: SkillScope, project: Project | None = None) -> list[SkillDescriptor]:
        root = self._root_for(scope, project)
        return [item.descriptor for item in self._scan_root(root, scope)]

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
        directory = self._skill_directory(scope, name, project)
        descriptor = self._parse_directory(directory, scope, content_override=content)
        if descriptor.name != name:
            raise ValueError("A Skill name cannot be changed by editing SKILL.md")
        target = directory / "SKILL.md"
        temporary = target.with_suffix(".md.tmp")
        temporary.write_text(content, encoding="utf-8", newline="\n")
        os.replace(temporary, target)
        return self._parse_directory(directory, scope, self._load_provenance(self._root_for(scope, project)).get(name))

    def delete_skill(self, scope: SkillScope, name: str, project: Project | None = None) -> None:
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
    ) -> SkillDescriptor:
        source = Path(source_path).expanduser().resolve()
        if not source.is_dir():
            raise ValueError("Local Skill source must be an existing directory")
        descriptor = self._parse_directory(source, scope)
        return self._install_directory(
            scope,
            source,
            descriptor,
            project=project,
            replace=replace,
            provenance={"source": "local", "path": str(source)},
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
        normalized_url = url.strip()
        if not normalized_url:
            raise ValueError("Git repository URL is required")
        with tempfile.TemporaryDirectory(prefix="hyperagent-skill-git-") as temporary:
            checkout = Path(temporary) / "repository"
            command = ["git", "clone", "--depth", "1"]
            if ref and ref.strip():
                command.extend(["--branch", ref.strip()])
            command.extend([normalized_url, str(checkout)])
            try:
                result = subprocess.run(command, capture_output=True, text=True, timeout=90, check=False)
            except FileNotFoundError as exc:
                raise ValueError("Git is required to install a Skill from a repository") from exc
            except subprocess.TimeoutExpired as exc:
                raise ValueError("Git clone timed out") from exc
            if result.returncode != 0:
                message = (result.stderr or result.stdout or "git clone failed").strip()
                raise ValueError(f"Unable to clone Skill repository: {message}")
            source = _safe_subdirectory(checkout, subdirectory)
            descriptor = self._parse_directory(source, scope)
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
        root = self._root_for(scope, project)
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

    def snapshot_for_run(self, run_id: str, project: Project) -> SkillSnapshot:
        target = self.snapshot_root / run_id
        manifest_path = target / _MANIFEST_FILE
        if manifest_path.is_file():
            return self._read_snapshot(target, manifest_path)

        catalog = self.catalog(project)
        self.snapshot_root.mkdir(parents=True, exist_ok=True)
        global_skills = self._scan_root(self.global_root, "global")
        project_root = self.project_root(project)
        project_skills = self._scan_root(project_root, "project")
        temporary = self.snapshot_root / f".{run_id}.tmp"
        if temporary.exists():
            shutil.rmtree(temporary)
        try:
            (temporary / "global").mkdir(parents=True)
            (temporary / "project").mkdir(parents=True)
            for found in [*global_skills, *project_skills]:
                if found.descriptor.status != "ready":
                    continue
                destination_scope = "global" if found.descriptor.scope == "global" else "project"
                _copy_skill_tree(found.directory, temporary / destination_scope / found.descriptor.name)
            manifest = {
                "version": "skill_snapshot.v1",
                "catalog_hash": catalog.catalog_hash,
                "effective_skills": [item.model_dump(mode="json") for item in catalog.effective_skills],
            }
            (temporary / _MANIFEST_FILE).write_text(json.dumps(manifest, indent=2, sort_keys=True), encoding="utf-8")
            os.replace(temporary, target)
        except Exception:
            if temporary.exists():
                shutil.rmtree(temporary, ignore_errors=True)
            raise
        return SkillSnapshot(
            global_root=target / "global",
            project_root=target / "project",
            catalog_hash=catalog.catalog_hash,
            effective_skills=tuple(catalog.effective_skills),
        )

    def prune_run_snapshots(
        self,
        *,
        active_run_ids: set[str],
        terminal_run_finished_at: Mapping[str, datetime],
        max_age: timedelta = timedelta(days=7),
        observed_at: datetime | None = None,
    ) -> int:
        """Remove expired terminal and orphaned Run snapshots without touching active Runs."""

        if max_age.total_seconds() < 0:
            raise ValueError("Snapshot retention age cannot be negative")
        if not self.snapshot_root.exists() or self.snapshot_root.is_symlink():
            return 0

        cutoff = (observed_at or datetime.now(UTC)) - max_age
        removed = 0
        for child in self.snapshot_root.iterdir():
            if not child.is_dir() and not child.is_symlink():
                continue
            if child.name in active_run_ids:
                continue
            finished_at = terminal_run_finished_at.get(child.name)
            if finished_at is not None and finished_at >= cutoff:
                continue
            if child.is_symlink():
                child.unlink()
            else:
                shutil.rmtree(child)
            removed += 1
        return removed

    def _read_snapshot(self, target: Path, manifest_path: Path) -> SkillSnapshot:
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            items = manifest.get("effective_skills", [])
            if not isinstance(items, list):
                raise ValueError("effective_skills must be a list")
            skills = tuple(SkillDescriptor.model_validate(item) for item in items)
            catalog_hash = manifest.get("catalog_hash")
            if not isinstance(catalog_hash, str) or not catalog_hash:
                raise ValueError("catalog_hash is missing")
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            raise ValueError("Stored Skill Run snapshot is invalid") from exc
        return SkillSnapshot(target / "global", target / "project", catalog_hash, skills)

    def _install_directory(
        self,
        scope: SkillScope,
        source: Path,
        descriptor: SkillDescriptor,
        *,
        project: Project | None,
        replace: bool,
        provenance: dict[str, object],
    ) -> SkillDescriptor:
        root = self._root_for(scope, project)
        root.mkdir(parents=True, exist_ok=True)
        destination = root / descriptor.name
        if destination.exists() and not replace:
            raise ValueError(f"Skill '{descriptor.name}' already exists in the {scope} directory")
        destination_resolved = destination.resolve() if destination.exists() else destination.absolute()
        if source == destination_resolved:
            raise ValueError("A Skill cannot be installed from its destination directory")

        with tempfile.TemporaryDirectory(prefix="hyperagent-skill-install-", dir=root.parent) as temporary:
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

    def _parse_directory(
        self,
        directory: Path,
        scope: SkillScope,
        provenance: object | None = None,
        *,
        content_override: str | None = None,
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
        if not isinstance(name, str) or not _SKILL_NAME.fullmatch(name):
            raise ValueError("SKILL.md frontmatter requires a lowercase kebab-case name")
        if name != directory.name:
            raise ValueError("Skill directory name must match frontmatter name")
        if not isinstance(description, str) or not description.strip():
            raise ValueError("SKILL.md frontmatter requires a description")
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

    def _skill_directory(self, scope: SkillScope, name: str, project: Project | None) -> Path:
        if not _SKILL_NAME.fullmatch(name):
            raise ValueError("Skill name must be lowercase kebab-case")
        directory = self._root_for(scope, project) / name
        if not directory.is_dir():
            raise ValueError(f"Skill '{name}' was not found in the {scope} directory")
        return directory

    @staticmethod
    def _load_provenance(root: Path) -> dict[str, dict[str, object]]:
        path = root / _PROVENANCE_FILE
        if not path.is_file():
            return {}
        try:
            document = json.loads(path.read_text(encoding="utf-8"))
            skills = document.get("skills", {}) if isinstance(document, dict) else {}
            return {
                name: value
                for name, value in skills.items()
                if isinstance(name, str) and isinstance(value, dict)
            }
        except (OSError, json.JSONDecodeError):
            return {}

    @staticmethod
    def _write_provenance(root: Path, entries: dict[str, dict[str, object]]) -> None:
        root.mkdir(parents=True, exist_ok=True)
        target = root / _PROVENANCE_FILE
        temporary = target.with_suffix(".tmp")
        payload = {"version": 1, "skills": entries}
        temporary.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8", newline="\n")
        os.replace(temporary, target)


def _parse_frontmatter(content: str) -> dict[str, object]:
    match = re.match(r"^---\s*\n(.*?)\n---\s*\n", content, re.DOTALL)
    if not match:
        raise ValueError("SKILL.md must begin with YAML frontmatter")
    try:
        document = yaml.safe_load(match.group(1))
    except yaml.YAMLError as exc:
        raise ValueError("SKILL.md frontmatter is not valid YAML") from exc
    if not isinstance(document, dict):
        raise ValueError("SKILL.md frontmatter must be a mapping")
    return document


def _tree_fingerprint(directory: Path, *, content_override: str | None = None) -> tuple[str, int]:
    digest = hashlib.sha256()
    resource_count = 0
    file_count = 0
    total_size = 0
    for path in sorted((item for item in directory.rglob("*") if item.is_file()), key=lambda item: item.relative_to(directory).as_posix()):
        relative = path.relative_to(directory).as_posix()
        if path.is_symlink():
            raise ValueError("Skill directories cannot contain symbolic links")
        file_count += 1
        if file_count > _MAX_SKILL_TREE_FILES:
            raise ValueError("Skill directory contains too many files")
        if relative != "SKILL.md":
            resource_count += 1
        if relative == "SKILL.md" and content_override is not None:
            data = content_override.encode("utf-8")
        else:
            data = path.read_bytes()
        total_size += len(data)
        if total_size > _MAX_SKILL_TREE_BYTES:
            raise ValueError("Skill directory is too large")
        digest.update(relative.encode("utf-8"))
        digest.update(b"\0")
        digest.update(data)
        digest.update(b"\0")
    return digest.hexdigest(), resource_count


def _assert_tree_is_safe(directory: Path) -> None:
    if directory.is_symlink():
        raise ValueError("Skill directories cannot be symbolic links")
    for path in directory.rglob("*"):
        if path.is_symlink():
            raise ValueError("Skill directories cannot contain symbolic links")


def _copy_skill_tree(source: Path, destination: Path) -> None:
    _assert_tree_is_safe(source)
    _tree_fingerprint(source)
    shutil.copytree(source, destination, copy_function=shutil.copy2)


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
