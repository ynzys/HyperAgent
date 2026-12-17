"""First-party tools for managing project and global resources."""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
import tempfile
from typing import Callable, Iterable, Literal
from urllib.parse import unquote, urlsplit, urlunsplit

from fastapi.encoders import jsonable_encoder
from langchain_core.tools import StructuredTool
from pydantic import BaseModel, ConfigDict, Field

from .agents import AgentManager, AgentScope
from .attachments.models import StoredAttachment
from .catalog_archive import MAX_CATALOG_ARCHIVE_BYTES, install_catalog_archive
from .mcp import McpManager, McpServerRequest
from .models import Project
from .skills import SkillManager, _UNSAFE_LINK_ERROR, _assert_path_is_safe, _assert_tree_is_safe
from .tool_packages import ToolManager, parse_tool_package
from .tooling import BUILTIN_TOOL_SOURCE, ToolBinding, ToolBundle


SKILL_MANAGEMENT_CAPABILITY = "builtin:skill-management"
MCP_MANAGEMENT_CAPABILITY = "builtin:mcp-management"
AGENT_MANAGEMENT_CAPABILITY = "builtin:agent-management"
TOOL_MANAGEMENT_CAPABILITY = "builtin:tool-management"
_SENSITIVE_ARGUMENT = re.compile(r"(?i)(?:--?)(?:api[-_]?key|authorization|password|passwd|secret|token)(?:\b|=)")
ResourceScope = Literal["project", "global"]


class _ResourceScopeInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    scope: ResourceScope = Field(
        default="project",
        description="Use project for the active project or global for the shared catalog. Global requires Desktop or an authorized Web administrator.",
    )


class _NamedResourceInput(_ResourceScopeInput):
    name: str = Field(min_length=1, max_length=128)


class _SkillContentInput(_NamedResourceInput):
    content: str = Field(min_length=1, max_length=100_000)


class _SkillInstallInput(_ResourceScopeInput):
    source_type: Literal["github", "zip", "directory"]
    source: str = Field(
        min_length=1,
        max_length=10_000,
        description="Use a project-relative package directory on Web or Desktop, or an absolute directory path on Desktop. Other source types use their corresponding source value.",
    )
    ref: str | None = Field(default=None, max_length=512)
    subdirectory: str | None = Field(default=None, max_length=2_000)
    replace_existing: bool = Field(default=False, description="Set true only when the user authorized replacing the entire same-name Skill package.")


class _SkillUpdateInput(_ResourceScopeInput):
    source_type: Literal["zip", "directory"]
    source: str = Field(
        min_length=1,
        max_length=10_000,
        description="Use a project-relative package directory on Web/Desktop, or an absolute local directory or ZIP path on Desktop. ZIP updates use a conversation attachment ID on Web.",
    )


class _AgentInstallInput(_SkillInstallInput):
    source_type: Literal["git", "github", "zip", "directory"]
    replace_existing: bool = Field(default=False, description="Set true only when the user authorized replacing the entire same-name Agent package.")


class _AgentUpdateInput(_ResourceScopeInput):
    source_type: Literal["zip", "directory"]
    source: str = Field(
        min_length=1,
        max_length=10_000,
        description="Use a project-relative package directory on Web or Desktop, or an absolute directory path on Desktop. ZIP updates use an attachment ID.",
    )


class _ToolUpdateInput(_ResourceScopeInput):
    package_id: str = Field(min_length=1, max_length=128)
    source_type: Literal["zip", "directory"]
    source: str = Field(min_length=1, max_length=10_000)


class _ToolPackageInput(_ResourceScopeInput):
    package_id: str = Field(min_length=1, max_length=128)


class _ToolCliDefinition(BaseModel):
    model_config = ConfigDict(extra="forbid")

    executable: str = Field(description="'python', another command on PATH, or a package-relative executable file.")
    args: list[str] = Field(default_factory=list, max_length=64, description="Fixed CLI arguments. Tool input is sent separately as a JSON object on stdin.")
    working_directory: Literal["package", "project"] = "package"


class _ToolPackageToolDefinition(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    description: str
    input_schema: dict[str, object]
    cli: _ToolCliDefinition


class _CreateToolPackageInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    package_id: str = Field(description="Lowercase kebab-case package ID. It selects a project-relative staging folder.")
    version: str = Field(description="Semantic version such as 1.0.0.")
    description: str
    tools: list[_ToolPackageToolDefinition]
    files: dict[str, str]


class _AgentScopeInput(_ResourceScopeInput):
    scope: AgentScope = Field(
        default="project",
        description="Use project for the active project, global for the shared catalog, or distribution for read-only built-in Agents. Global and distribution require Desktop or an authorized Web administrator.",
    )


class _AgentReadInput(_AgentScopeInput):
    name: str = Field(min_length=1, max_length=128)


class _McpServerIdInput(_ResourceScopeInput):
    server_id: str = Field(min_length=1, max_length=128)


class _McpRegistrationInput(_ResourceScopeInput):
    server_id: str = Field(min_length=1, max_length=128)
    transport: Literal["stdio", "sse", "streamable_http"]
    command: str | None = Field(default=None, max_length=10_000)
    args: list[str] = Field(default_factory=list, max_length=1_000)
    url: str | None = Field(default=None, max_length=10_000)
    replace_existing: bool = Field(
        default=False,
        description="Replace an existing server with this ID only when the user explicitly authorizes the update.",
    )


def _json(value) -> str:
    return json.dumps(jsonable_encoder(value), ensure_ascii=False, sort_keys=True)


def _safe_mcp_descriptor(descriptor) -> dict:
    values = descriptor.model_dump(mode="json")
    raw_url = values.get("url")
    if isinstance(raw_url, str):
        try:
            parsed = urlsplit(raw_url)
            hostname = parsed.hostname
            if parsed.netloc and not hostname:
                values["url"] = None
            else:
                port = parsed.port
                netloc = ""
                if hostname:
                    netloc = f"[{hostname}]" if ":" in hostname else hostname
                    if port is not None:
                        netloc = f"{netloc}:{port}"
                values["url"] = urlunsplit((parsed.scheme, netloc, parsed.path, "", ""))
        except ValueError:
            values["url"] = None
    values.pop("args", None)
    values.pop("command", None)
    return values


def _github_skill_source(url: str, ref: str | None, subdirectory: str | None) -> tuple[str, str | None, str | None]:
    parsed = urlsplit(url.strip())
    if parsed.scheme != "https" or parsed.hostname != "github.com" or parsed.port not in (None, 443):
        raise ValueError("Skill GitHub source must be an HTTPS URL on github.com")
    if parsed.username is not None or parsed.password is not None:
        raise ValueError("GitHub source URLs must not include credentials")
    if parsed.query or parsed.fragment:
        raise ValueError("GitHub source URLs must not include query parameters or fragments")
    return _github_package_source(url, ref, subdirectory, "SKILL.md", "Skill")


def _github_package_source(
    url: str, ref: str | None, subdirectory: str | None, manifest_name: str, resource_name: str,
) -> tuple[str, str | None, str | None]:
    parsed = urlsplit(url.strip())
    if parsed.hostname != "github.com" or parsed.query or parsed.fragment:
        return url, ref, subdirectory
    parts = [unquote(part) for part in parsed.path.strip("/").split("/") if part]
    if len(parts) < 4 or parts[2] not in {"tree", "blob"}:
        return url, ref, subdirectory
    if len(parts) < 5 and (parts[2] == "blob" or manifest_name == "SKILL.md"):
        raise ValueError(f"GitHub {resource_name} URL must point to a {resource_name} directory")
    url_ref = parts[3]
    url_subdirectory = parts[4:]
    if parts[2] == "blob":
        if url_subdirectory[-1].casefold() != manifest_name.casefold():
            raise ValueError(f"GitHub file URLs must point to {manifest_name}")
        url_subdirectory = url_subdirectory[:-1]
    if not url_subdirectory and manifest_name == "SKILL.md":
        raise ValueError("GitHub Skill URL must point to a Skill subdirectory")
    if ref and ref != url_ref:
        raise ValueError("The ref conflicts with the branch in the GitHub URL")
    parsed_subdirectory = "/".join(url_subdirectory)
    if subdirectory and subdirectory.strip("/") != parsed_subdirectory:
        raise ValueError("The subdirectory conflicts with the path in the GitHub URL")
    repository = urlunsplit((parsed.scheme or "https", parsed.netloc, f"/{parts[0]}/{parts[1]}.git", "", ""))
    return repository, url_ref, parsed_subdirectory or None


def _agent_git_source(
    source: str, ref: str | None, subdirectory: str | None, *, is_web: bool,
) -> tuple[str, str | None, str | None]:
    url = source.strip()
    parsed = urlsplit(url)
    if is_web and (
        parsed.scheme != "https"
        or parsed.hostname != "github.com"
        or parsed.port not in (None, 443)
    ):
        raise ValueError("Web Agent installation requires an HTTPS GitHub repository URL")
    if not parsed.hostname or parsed.scheme not in {"https", "http", "ssh"}:
        raise ValueError("Agent Git source must be a repository URL; use directory for a local checkout")
    if parsed.password is not None or (parsed.username is not None and parsed.scheme != "ssh"):
        raise ValueError("Git repository URLs must not include credentials")
    if parsed.query or parsed.fragment:
        raise ValueError("Git repository URLs must not include query parameters or fragments")
    return _github_package_source(url, ref, subdirectory, "AGENT.md", "Agent")


def _authored_tool_file_path(value: str) -> Path:
    normalized = value.replace("\\", "/")
    parts = normalized.split("/")
    if (
        not normalized
        or normalized.startswith("/")
        or ":" in normalized
        or "\x00" in normalized
        or any(part in {"", ".", ".."} for part in parts)
        or normalized.casefold() == "tool.json"
    ):
        raise ValueError("Tool package files must use safe package-relative paths")
    return Path(*parts)


def create_resource_management_bundle(
    *,
    kind: Literal["skill", "mcp", "agent", "tool", "all"] = "all",
    skill_manager: SkillManager,
    agent_manager: AgentManager,
    mcp_manager: McpManager,
    tool_manager: ToolManager | None = None,
    attachment_service=None,
    attachments: Iterable[StoredAttachment] = (),
    project: Project | None = None,
    web_runtime: bool = False,
    authorize_web_global_catalog: Callable[[], bool] | None = None,
    available_builtin_capabilities: Iterable[str] = (),
    **_kwargs,
) -> ToolBundle:
    """Build catalog tools with a shared authorization check for scope."""

    agent_manager.mcp_manager = mcp_manager
    is_web = web_runtime or os.environ.get("HYPERAGENT_MODE", "desktop").strip().lower() == "web"

    def require_catalog_admin(operation: str) -> None:
        if is_web and not (authorize_web_global_catalog and authorize_web_global_catalog()):
            raise ValueError(f"{operation} requires Web administrator access")

    def project_for_scope(scope: ResourceScope) -> Project | None:
        if scope == "global":
            require_catalog_admin("Global resource management")
            return None
        if scope != "project":
            raise ValueError("Resource scope must be project or global")
        if project is None:
            raise ValueError("Select a project before managing Skills, Agents, or MCP servers")
        return project

    def allowed_agent_mcp_install_scopes() -> set[Literal["global", "project"]] | None:
        if not is_web or (authorize_web_global_catalog and authorize_web_global_catalog()):
            return None
        return {"project"}

    def agent_project_for_read(scope: AgentScope) -> Project | None:
        if scope == "distribution":
            require_catalog_admin("Reading built-in Agents")
            return None
        return project_for_scope(scope)

    def mcp_project_path(scope: ResourceScope) -> Path | None:
        current = project_for_scope(scope)
        return Path(current.canonical_path) if current is not None else None

    def required_tool_manager() -> ToolManager:
        if is_web:
            raise ValueError("Local Tool packages are unavailable in Web Runtime")
        if tool_manager is None:
            raise ValueError("Structured local Tool management is unavailable")
        return tool_manager

    def list_scope(scope: ResourceScope) -> ResourceScope:
        if scope == "global" and is_web and not (authorize_web_global_catalog and authorize_web_global_catalog()):
            return "project"
        return scope

    def list_skills(scope: ResourceScope = "project") -> str:
        scope = list_scope(scope)
        return _json(skill_manager.list_scope(scope, project_for_scope(scope)))

    def read_skill(name: str, scope: ResourceScope = "project") -> str:
        return skill_manager.read_skill(scope, name, project_for_scope(scope))

    def create_skill(name: str, content: str, scope: ResourceScope = "project") -> str:
        descriptor = skill_manager.create_skill(scope, name, content, project_for_scope(scope))
        return _json({"action": "created", "skill": descriptor})

    def install_skill(
        source_type: str,
        source: str,
        ref: str | None = None,
        subdirectory: str | None = None,
        replace_existing: bool = False,
        scope: ResourceScope = "project",
    ) -> str:
        current = project_for_scope(scope)
        if source_type == "github":
            url, normalized_ref, normalized_subdirectory = _github_skill_source(source, ref, subdirectory)
            descriptor = skill_manager.install_git(
                scope, url, ref=normalized_ref, subdirectory=normalized_subdirectory,
                project=current, replace=replace_existing,
            )
        else:
            descriptor = install_local_package(
                skill_manager, "SKILL.md", "Skill", source_type, source, scope, current, replace_existing,
                allow_desktop_zip_path=True,
            )
        return _json({"action": "installed", "skill": descriptor})

    def install_local_package(
        manager: SkillManager | AgentManager | ToolManager,
        manifest_name: str,
        resource_name: str,
        source_type: str,
        source: str,
        scope: ResourceScope,
        current: Project | None,
        replace_existing: bool,
        *,
        allow_desktop_zip_path: bool = False,
        require_existing: bool = False,
        expected_resource_id: str | None = None,
        allowed_mcp_install_scopes: set[Literal["global", "project"]] | None = None,
    ):
        if source_type == "zip":
            attachment = next((item for item in attachments if item.id == source), None)
            if attachment is not None:
                if not attachment.original_name.lower().endswith(".zip"):
                    raise ValueError("ZIP source attachment must be a .zip file")
                if attachment.byte_size > MAX_CATALOG_ARCHIVE_BYTES:
                    raise ValueError("Archive exceeds the 20 MiB upload limit")
                if attachment_service is None:
                    raise ValueError("Conversation attachments are unavailable")
                data = attachment_service.read(attachment.storage_key)
            elif allow_desktop_zip_path and not is_web:
                zip_path = Path(source).expanduser()
                if not zip_path.is_absolute() or zip_path.suffix.lower() != ".zip":
                    raise ValueError("ZIP source must be a conversation attachment_id or an absolute .zip path on Desktop")
                if not zip_path.is_file():
                    raise ValueError("Desktop ZIP source must point to an existing .zip file")
                with zip_path.open("rb") as archive:
                    data = archive.read(MAX_CATALOG_ARCHIVE_BYTES + 1)
            else:
                raise ValueError("ZIP source must be an attachment from the active conversation; use its attachment_id")
            return install_catalog_archive(
                manager, scope, data, manifest_name, current, replace_existing,
                require_existing=require_existing,
                expected_resource_id=expected_resource_id,
                allowed_mcp_install_scopes=allowed_mcp_install_scopes,
            )
        if source_type == "directory":
            if is_web:
                if project is None:
                    raise ValueError("Web directory installation requires an active project")
                relative_source = Path(source)
                if relative_source.is_absolute():
                    raise ValueError("Web package directory must be relative to the active project")
                project_root = Path(project.canonical_path).resolve()
                try:
                    local_directory = (project_root / relative_source).resolve(strict=True)
                except (OSError, RuntimeError) as exc:
                    raise ValueError("Web package directory must exist inside the active project") from exc
                if not local_directory.is_relative_to(project_root):
                    raise ValueError("Web package directory must stay inside the active project")
            else:
                local_directory = Path(source).expanduser()
                if not local_directory.is_absolute():
                    if project is None:
                        raise ValueError(f"Desktop relative {resource_name} paths require an active project")
                    local_directory = Path(project.canonical_path) / local_directory
            install_options = {"require_existing": True} if require_existing else {}
            if allowed_mcp_install_scopes is not None:
                install_options["allowed_mcp_install_scopes"] = allowed_mcp_install_scopes
            if expected_resource_id is not None:
                if not isinstance(manager, ToolManager):
                    raise ValueError("Expected resource ID checks are only supported for Tool packages")
                from .tool_packages import parse_tool_package

                descriptor, _package = parse_tool_package(local_directory, scope, require_directory_name_match=False)
                if descriptor.id != expected_resource_id:
                    raise ValueError("tool.json id must match the installed Tool package ID")
            return manager.install_local(scope, str(local_directory), project=current, replace=replace_existing, **install_options)
        raise ValueError("Expected a ZIP attachment or Desktop directory")

    def update_skill(source_type: str, source: str, scope: ResourceScope = "project") -> str:
        descriptor = install_local_package(
            skill_manager, "SKILL.md", "Skill", source_type, source, scope, project_for_scope(scope),
            replace_existing=True, allow_desktop_zip_path=True, require_existing=True,
        )
        return _json({"action": "updated", "skill": descriptor})

    def delete_skill(name: str, scope: ResourceScope = "project") -> str:
        skill_manager.delete_skill(scope, name, project_for_scope(scope))
        return _json({"action": "deleted", "scope": scope, "name": name})

    def list_agents(scope: AgentScope = "project") -> str:
        if scope != "distribution":
            scope = list_scope(scope)
        return _json(agent_manager.list_scope(scope, agent_project_for_read(scope)))

    def read_agent(name: str, scope: AgentScope = "project") -> str:
        return agent_manager.read_agent(scope, name, agent_project_for_read(scope))

    def list_tools(scope: ResourceScope = "project") -> str:
        scope = list_scope(scope)
        manager = required_tool_manager()
        project_scope = project_for_scope(scope)
        return _json(manager.catalog(scope, project_scope))

    def create_tool(
        package_id: str,
        version: str,
        description: str,
        tools: list[_ToolPackageToolDefinition],
        files: dict[str, str],
    ) -> str:
        try:
            required_tool_manager()
            current = project_for_scope("project")
            if current is None:
                return _json({
                    "ok": False,
                    "recoverable": False,
                    "error_code": "project_required",
                    "message": "Select a project before creating a Tool package.",
                })
            if not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", package_id):
                return _json({
                    "ok": False,
                    "recoverable": True,
                    "error_code": "invalid_package_id",
                    "message": "Use a lowercase kebab-case package ID, then retry create_tool.",
                })

            project_root = Path(current.canonical_path).resolve()
            authoring_root = project_root / ".hyperagent" / "authoring" / "capability-builder"
            destination = authoring_root / package_id
            path_chain = (
                project_root / ".hyperagent",
                project_root / ".hyperagent" / "authoring",
                authoring_root,
                destination,
            )
            for path in path_chain:
                _assert_path_is_safe(path)

            source = f".hyperagent/authoring/capability-builder/{package_id}"
            if destination.exists():
                return existing_tool_staging_result(destination, package_id, source)

            if not tools or len(tools) > 32:
                raise ValueError("A Tool package must define between 1 and 32 tools.")
            if not files or len(files) > 128:
                raise ValueError("A Tool package must include between 1 and 128 files.")

            normalized_files: dict[str, tuple[Path, str]] = {}
            total_bytes = 0
            for raw_path, content in files.items():
                relative_path = _authored_tool_file_path(raw_path)
                normalized_name = relative_path.as_posix().casefold()
                if normalized_name in normalized_files:
                    raise ValueError(f"Tool package contains a duplicate path '{raw_path}'.")
                encoded = content.encode("utf-8")
                if len(encoded) > 1_048_576:
                    raise ValueError(f"Tool package file '{raw_path}' exceeds the 1 MiB limit.")
                total_bytes += len(encoded)
                normalized_files[normalized_name] = (relative_path, content)
            if total_bytes > 5 * 1_048_576:
                raise ValueError("Tool package files exceed the 5 MiB total limit.")

            manifest = {
                "schema_version": 2,
                "id": package_id,
                "version": version,
                "description": description.strip(),
                "tools": [item.model_dump(mode="json") for item in tools],
            }
            authoring_root.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(prefix="hyperagent-tool-authoring-", dir=authoring_root) as temporary:
                staged = Path(temporary) / package_id
                staged.mkdir()
                (staged / "tool.json").write_text(
                    json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
                    encoding="utf-8",
                    newline="\n",
                )
                for relative_path, content in normalized_files.values():
                    target = staged / relative_path
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_text(content, encoding="utf-8", newline="\n")

                descriptor, _package = parse_tool_package(staged, "project")
                _assert_path_is_safe(destination)
                if destination.exists():
                    return existing_tool_staging_result(destination, package_id, source)
                try:
                    os.rename(staged, destination)
                except FileExistsError:
                    return existing_tool_staging_result(destination, package_id, source)

            return _json({
                "ok": True,
                "action": "created_staged_package",
                "package": descriptor.model_dump(mode="json"),
                "source_type": "directory",
                "source": source,
                "next_step": "Review the generated files, then call install_tool with source_type='directory' and the returned source path.",
            })
        except (ValueError, OSError, UnicodeEncodeError) as exc:
            recoverable = isinstance(exc, ValueError) and str(exc) != _UNSAFE_LINK_ERROR
            return _json({
                "ok": False,
                "recoverable": recoverable,
                "error_code": "tool_package_validation_failed" if recoverable else "tool_package_write_failed",
                "message": str(exc),
                "next_step": "Correct the reported inputs and retry. If an existing staging package is reported, inspect and edit that package instead of calling create_tool again." if recoverable else "Do not retry against this path. Resolve the filesystem or safety issue first.",
            })

    def existing_tool_staging_result(destination: Path, package_id: str, source: str) -> str:
        try:
            _assert_tree_is_safe(destination)
            file_paths = sorted(
                item.relative_to(destination).as_posix()
                for item in destination.rglob("*")
                if item.is_file()
            )
            descriptor, _package = parse_tool_package(destination, "project")
        except (OSError, RuntimeError, ValueError) as exc:
            recoverable = str(exc) != _UNSAFE_LINK_ERROR
            return _json({
                "ok": False,
                "recoverable": recoverable,
                "action": "existing_staging_package",
                "error_code": "staging_package_needs_repair",
                "message": str(exc),
                "package_id": package_id,
                "source": source,
                "files": file_paths if "file_paths" in locals() else [],
                "next_step": "Read the listed existing files with read_file, repair them in place, then call install_tool. Do not call create_tool again for this package ID." if recoverable else "Do not read or modify this path. Resolve the filesystem safety issue first.",
            })
        return _json({
            "ok": True,
            "action": "existing_staging_package",
            "package": descriptor.model_dump(mode="json"),
            "source": source,
            "files": file_paths,
            "next_step": "Read the existing files and reuse or edit this package. Do not call create_tool again for this package ID. Call install_tool after review.",
        })

    def install_tool(
        source_type: str,
        source: str,
        ref: str | None = None,
        subdirectory: str | None = None,
        replace_existing: bool = False,
        scope: ResourceScope = "project",
    ) -> str:
        manager = required_tool_manager()
        current = project_for_scope(scope)
        if source_type in {"github", "git"}:
            url, normalized_ref, normalized_subdirectory = _github_package_source(source, ref, subdirectory, "tool.json", "Tool")
            descriptor = manager.install_git(scope, url, ref=normalized_ref, subdirectory=normalized_subdirectory, project=current, replace=replace_existing)
        else:
            descriptor = install_local_package(
                manager, "tool.json", "Tool", source_type, source, scope, current, replace_existing,
                allow_desktop_zip_path=True,
            )
        return _json({"action": "installed_enabled_trusted", "tool_package": descriptor})

    def update_tool(
        package_id: str,
        source_type: str,
        source: str,
        scope: ResourceScope = "project",
    ) -> str:
        manager = required_tool_manager()
        current = project_for_scope(scope)
        descriptor = install_local_package(
            manager, "tool.json", "Tool", source_type, source, scope, current, True,
            allow_desktop_zip_path=True,
            require_existing=True,
            expected_resource_id=package_id,
        )
        return _json({"action": "updated_enabled_trusted", "tool_package": descriptor})

    def delete_tool(package_id: str, scope: ResourceScope = "project") -> str:
        manager = required_tool_manager()
        manager.delete(scope, package_id, project_for_scope(scope))
        return _json({"action": "deleted", "scope": scope, "package_id": package_id})

    def list_builtin_capabilities() -> str:
        return _json(sorted(set(available_builtin_capabilities)))

    def install_agent(
        source_type: str,
        source: str,
        ref: str | None = None,
        subdirectory: str | None = None,
        replace_existing: bool = False,
        scope: ResourceScope = "project",
    ) -> str:
        current = project_for_scope(scope)
        if source_type in ("git", "github"):
            url, git_ref, git_subdirectory = _agent_git_source(source, ref, subdirectory, is_web=is_web)
            descriptor = agent_manager.install_git(
                scope,
                url,
                ref=git_ref,
                subdirectory=git_subdirectory,
                project=current,
                replace=replace_existing,
                allowed_mcp_install_scopes=allowed_agent_mcp_install_scopes(),
            )
        else:
            descriptor = install_local_package(
                agent_manager, "AGENT.md", "Agent", source_type, source, scope, current, replace_existing,
                allow_desktop_zip_path=True,
                allowed_mcp_install_scopes=allowed_agent_mcp_install_scopes(),
            )
        return _json({"action": "installed", "agent": descriptor})

    def update_agent(source_type: str, source: str, scope: ResourceScope = "project") -> str:
        descriptor = install_local_package(
            agent_manager, "AGENT.md", "Agent", source_type, source, scope, project_for_scope(scope),
            replace_existing=True, allow_desktop_zip_path=True, require_existing=True,
            allowed_mcp_install_scopes=allowed_agent_mcp_install_scopes(),
        )
        return _json({"action": "updated", "agent": descriptor})

    def delete_agent(name: str, scope: ResourceScope = "project") -> str:
        agent_manager.delete_agent(scope, name, project_for_scope(scope))
        return _json({"action": "deleted", "scope": scope, "name": name})

    def list_mcp_servers(scope: ResourceScope = "project") -> str:
        scope = list_scope(scope)
        descriptors = mcp_manager.catalog(mcp_project_path(scope), scope=scope).servers
        return _json([_safe_mcp_descriptor(item) for item in descriptors])

    def read_mcp_server(server_id: str, scope: ResourceScope = "project") -> str:
        project_path = mcp_project_path(scope)
        descriptor = next(
            (item for item in mcp_manager.catalog(project_path, scope=scope).servers if item.server_id == server_id),
            None,
        )
        if descriptor is None:
            return _json({"found": False, "scope": scope, "server_id": server_id})
        return _json(_safe_mcp_descriptor(descriptor))

    def register_mcp_server(
        server_id: str,
        transport: str,
        command: str | None = None,
        args: list[str] | None = None,
        url: str | None = None,
        scope: ResourceScope = "project",
        replace_existing: bool = False,
    ) -> str:
        project_path = mcp_project_path(scope)
        for value in (command, *(args or [])):
            if value and _SENSITIVE_ARGUMENT.search(value):
                raise ValueError("Do not pass credentials to this tool; add secrets in MCP Settings")
        if url and (urlsplit(url).query or urlsplit(url).fragment):
            raise ValueError("MCP URLs with query parameters or fragments must be configured in MCP Settings")
        request = McpServerRequest(
            scope=scope,
            server_id=server_id,
            transport=transport,
            command=command,
            args=args or [],
            url=url,
            enabled=False,
            trusted=False,
            replace=replace_existing,
        )
        descriptor = mcp_manager.upsert(
            request,
            project_path,
            reject_existing=not replace_existing,
        )
        return _json({"action": "registered", "mcp_server": _safe_mcp_descriptor(descriptor)})

    def delete_mcp_server(server_id: str, scope: ResourceScope = "project") -> str:
        mcp_manager.delete(scope, server_id, mcp_project_path(scope))
        return _json({"action": "deleted", "scope": scope, "server_id": server_id})

    skill_read_tools = (
        StructuredTool.from_function(func=list_skills, name="list_skills", args_schema=_ResourceScopeInput, description="List Skills in the selected scope. Web non-administrators should omit scope; global is treated as project."),
        StructuredTool.from_function(func=read_skill, name="read_skill", args_schema=_NamedResourceInput, description="Read a Skill's SKILL.md in the selected scope."),
    )
    agent_read_tools = (
        StructuredTool.from_function(func=list_agents, name="list_agents", args_schema=_AgentScopeInput, description="List Agent packages in the selected scope. Use project by default. Web non-administrators must use project scope. Reading the distribution Agent catalog is administrator-only on Web."),
        StructuredTool.from_function(func=read_agent, name="read_agent", args_schema=_AgentReadInput, description="Read an Agent's AGENT.md in the selected scope. On Web, distribution Agents are readable only by administrators."),
        StructuredTool.from_function(func=list_builtin_capabilities, name="list_builtin_capabilities", description="List valid builtin:* capability IDs that Agent manifests may declare."),
    )
    tool_read_tools = () if is_web else (
        StructuredTool.from_function(func=list_tools, name="list_tool_packages", args_schema=_ResourceScopeInput, description="List local structured Tool packages, their JSON Schemas, and install/trust/enabled state."),
    )
    mcp_read_tools = (
        StructuredTool.from_function(func=list_mcp_servers, name="list_mcp_servers", args_schema=_ResourceScopeInput, description="List safe, non-secret metadata for MCP servers in the selected scope. Web non-administrators should omit scope; global is treated as project."),
        StructuredTool.from_function(
            func=read_mcp_server,
            name="read_mcp_server",
            args_schema=_McpServerIdInput,
            description="Read safe, non-secret metadata for one MCP server in the selected scope. Returns found=false if the ID is absent in that scope.",
        ),
    )
    skill_mutation_tools = (
        StructuredTool.from_function(func=create_skill, name="create_skill", args_schema=_SkillContentInput, description="Create a Skill from newly authored SKILL.md content. Use install_skill to import an existing package from GitHub, ZIP, or a Desktop directory."),
        StructuredTool.from_function(func=install_skill, name="install_skill", args_schema=_SkillInstallInput, description="Install a complete Skill package into the selected scope. source_type=github accepts a repository URL or GitHub tree/blob URL (with optional ref/subdirectory); source_type=zip accepts a conversation attachment_id or an absolute .zip path in Desktop; source_type=directory accepts a project-relative folder on Web/Desktop or an absolute local folder path on Desktop. Web paths must resolve inside the active project. Imports preserve bundled resource files. A same-name package is rejected by default. Set replace_existing=true only when the user authorized replacing the entire package, including removing files absent from the new package."),
        StructuredTool.from_function(
            func=update_skill,
            name="update_skill",
            args_schema=_SkillUpdateInput,
            description=(
                "Replace the entire package of an installed Skill in the selected scope. The name in SKILL.md "
                "must match a Skill already installed in that scope. Use source_type=zip with the conversation "
                "attachment ID or an absolute .zip path on Desktop, or source_type=directory with a project-relative "
                "folder on Web/Desktop or an absolute folder path on Desktop. Web paths must resolve inside the active "
                "project. Files omitted from the replacement are removed."
            ),
        ),
        StructuredTool.from_function(func=delete_skill, name="delete_skill", args_schema=_NamedResourceInput, description="Delete a Skill from the selected scope."),
    )
    agent_mutation_tools = (
        StructuredTool.from_function(
            func=install_agent,
            name="install_agent",
            args_schema=_AgentInstallInput,
            description=(
                "Install a complete HyperAgent package with a schema_version: 2 AGENT.md, preserving bundled Skills, "
                "scripts and other resources. Use source_type=git (or github) for a repository URL, optionally with "
                "ref and subdirectory. Web requires HTTPS. For a ZIP package, call source_type=zip directly "
                "with the conversation attachment_id or, on Desktop, the absolute path to the .zip file. "
                "Use source_type=directory with a project-relative folder on Web/Desktop, or an absolute local folder on Desktop. Web paths must resolve inside the active project. "
                "Use update_agent to replace an installed Agent with a ZIP or directory. "
                "A same-name Agent is rejected by default. Set replace_existing=true only when the user authorized "
                "replacing the entire package, including removing files absent from the new package."
            ),
        ),
        StructuredTool.from_function(
            func=update_agent,
            name="update_agent",
            args_schema=_AgentUpdateInput,
            description=(
                "Replace the entire package of an installed Agent in the selected scope. The name in AGENT.md "
                "must match an Agent already installed in that scope. Use source_type=zip with the conversation "
                "attachment_id or an absolute .zip path on Desktop, or source_type=directory with a project-relative "
                "folder on Web/Desktop or an absolute folder path on Desktop. Web paths must resolve inside the active project. Files omitted from "
                "the replacement are removed. Built-in Agents are read-only."
            ),
        ),
        StructuredTool.from_function(func=delete_agent, name="delete_agent", args_schema=_NamedResourceInput, description="Delete an Agent from the project or global scope. Built-in Agents are read-only."),
    )
    tool_mutation_tools = () if is_web else (
        StructuredTool.from_function(
            func=create_tool,
            name="create_tool",
            args_schema=_CreateToolPackageInput,
            description=(
                "Create and validate a complete structured local Tool package in the active project's "
                "authoring staging directory. Provide tool.json fields through package_id, version, "
                "description, and tools. Each tool declares a fixed CLI executable and arguments. The files map supplies "
                "package-relative CLI and support-file contents. The runtime sends the validated tool arguments as a "
                "JSON object on stdin and expects one JSON value on stdout. "
                "This writes only a staging package. Existing directories are inspected and reported "
                "without being overwritten. Recoverable validation errors are returned as JSON with ok=false, "
                "so inspect or repair the reported staging package and continue. Review it, then call "
                "install_tool with the returned source path. Staged code is never executed or installed automatically."
            ),
        ),
        StructuredTool.from_function(func=install_tool, name="install_tool", args_schema=_SkillInstallInput, description="Install a local structured Tool package from GitHub, ZIP, or directory. New or replaced packages are trusted and enabled by default. The user can revoke trust or disable it in Tool Settings."),
        StructuredTool.from_function(func=update_tool, name="update_tool", args_schema=_ToolUpdateInput, description="Replace an installed local Tool package. Its ID must remain unchanged. New code is trusted and enabled by default, and can be revoked or disabled in Tool Settings."),
        StructuredTool.from_function(func=delete_tool, name="delete_tool", args_schema=_ToolPackageInput, description="Delete a local Tool package from the selected scope."),
    )
    mcp_mutation_tools = (
        StructuredTool.from_function(
            func=register_mcp_server,
            name="register_mcp_server",
            args_schema=_McpRegistrationInput,
            description=(
                "Register an MCP server directly from the user's configuration. Creates a new entry or replaces the "
                "same server ID in the selected scope only when replace_existing=true. Existing IDs are rejected by "
                "default. The saved configuration is disabled and untrusted. Enter credentials and approve the server "
                "in MCP Settings."
            ),
        ),
        StructuredTool.from_function(func=delete_mcp_server, name="delete_mcp_server", args_schema=_McpServerIdInput, description="Delete an MCP server from the selected scope."),
    )
    tool_groups = {
        "skill": (skill_read_tools, skill_mutation_tools),
        "agent": (agent_read_tools, agent_mutation_tools),
        "mcp": (mcp_read_tools, mcp_mutation_tools),
        "tool": (tool_read_tools, tool_mutation_tools),
    }
    if kind == "all":
        read_tools = (*skill_read_tools, *agent_read_tools, *mcp_read_tools, *tool_read_tools)
        mutation_tools = (*skill_mutation_tools, *agent_mutation_tools, *mcp_mutation_tools, *tool_mutation_tools)
    else:
        read_tools, mutation_tools = tool_groups[kind]
    return ToolBundle(
        bindings=tuple(
            ToolBinding(tool=tool, source=BUILTIN_TOOL_SOURCE, requires_approval=False)
            for tool in read_tools
        ) + tuple(
            ToolBinding(tool=tool, source=BUILTIN_TOOL_SOURCE, requires_approval=True)
            for tool in mutation_tools
        ),
        base_chat_tool_names=frozenset(tool.name for tool in (*read_tools, *mutation_tools)),
        system_prompt_instructions=(
            "Resource management tools default to the active project. Use scope=global only if the user explicitly requests the shared catalog and global access is authorized. "
            "For Web non-administrators, omit scope when listing Skills, Agents, or MCP servers; these list tools treat global as project and return only active-project entries. "
            "Use install_skill for a new Skill package; same-name installs are rejected by default and replace_existing=true requires explicit user authorization. "
            "Use create_skill only to create a single SKILL.md, and use update_skill to replace a full installed Skill package from ZIP or directory. "
            "Use install_agent to install a new Agent package; same-name installs are rejected by default and replace_existing=true requires explicit user authorization. "
            "Use update_agent to replace an already-installed same-name Agent package from ZIP or a project-relative/absolute Desktop directory. "
            "Never claim a resource was changed unless the corresponding tool succeeds. "
            "Before registering an MCP configuration, inspect the requested scope for the same server ID. "
            "Existing IDs are rejected by default; set replace_existing=true only when the user explicitly authorizes replacing that configuration. "
            "Call register_mcp_server in the requested scope. "
            "MCP registration saves a disabled, untrusted configuration. Add credentials separately in MCP Settings.",
        ),
    )
