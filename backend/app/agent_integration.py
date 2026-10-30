"""App-owned MCP/Profile provisioning; no filesystem paths or global scope from clients."""
from __future__ import annotations

import asyncio
import json
import os
import tempfile
import threading
from pathlib import Path
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, field_validator

from .agents import AgentManager, _NATIVE_AGENT_TOOLS
from .mcp import McpManager, McpServerRequest
from .mcp_adapter import McpAdapter
from .skills import _parse_frontmatter
from .product import project_state_dir


class IntegrationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    agent_name: str = Field(pattern=r"^[a-z0-9]+(?:-[a-z0-9]+)*$", max_length=128)
    agent_content: str = Field(min_length=1, max_length=100_000)
    server_id: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
    mcp_url: str = Field(max_length=2_000)
    mcp_bearer: str = Field(min_length=1, max_length=4_096, repr=False)
    model_ids: list[str] = Field(default_factory=list, max_length=100)

    @field_validator("mcp_url")
    @classmethod
    def validate_url(cls, value: str) -> str:
        parsed = urlsplit(value)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username or parsed.password or parsed.fragment:
            raise ValueError("MCP URL must be HTTP(S), without embedded credentials or fragment")
        if "${" in value:
            raise ValueError("MCP URL cannot reference Runtime environment variables")
        return value

    @field_validator("mcp_bearer")
    @classmethod
    def validate_bearer(cls, value: str) -> str:
        if any(c in value for c in ("\r", "\n", "${")):
            raise ValueError("Invalid MCP credential")
        return value

    @field_validator("model_ids")
    @classmethod
    def validate_model_ids(cls, value: list[str]) -> list[str]:
        normalized = sorted({item.strip() for item in value if isinstance(item, str) and item.strip()})
        if len(normalized) != len(value):
            raise ValueError("Model IDs must be unique, non-empty strings")
        return normalized


class AppIntegrationManager:
    def __init__(self, state_root: Path):
        self.state_root = state_root
        self.lock = threading.RLock()

    @staticmethod
    def receipt_path(project) -> Path:
        return project_state_dir(project.canonical_path) / "app-integration.json"

    @classmethod
    def status(cls, project) -> dict | None:
        path = cls.receipt_path(project)
        return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None

    def install(self, body: IntegrationRequest, project, agents: AgentManager, mcp: McpManager,
                *, commit_lock, authorize, activate) -> dict:
        """Stage and discover before replacing live files; caller serializes app lifecycle."""
        metadata = _parse_frontmatter(body.agent_content)
        if metadata.get("schema_version") != 2 or metadata.get("name") != body.agent_name:
            raise ValueError("Profile must be schema_version 2 with the requested name")
        capabilities = metadata.get("capabilities") or {}
        if not isinstance(capabilities, dict):
            raise ValueError("Invalid Profile capabilities")
        native = capabilities.get("native") or {}
        if not isinstance(native, dict):
            raise ValueError("Invalid native tools")
        denied = native.get("deny")
        canonical_denied = (
            {"delete" if tool == "delete_file" else tool for tool in denied}
            if isinstance(denied, list) and all(isinstance(tool, str) for tool in denied)
            else set()
        )
        canonical_native_tools = set(_NATIVE_AGENT_TOOLS) - {"delete_file"}
        if (native.get("allow") or not isinstance(denied, list)
                or any(not isinstance(tool, str) for tool in denied)
                or canonical_denied != canonical_native_tools):
            raise ValueError("App-managed profiles must deny all native tools")
        builtin = capabilities.get("builtin") or {}
        if not isinstance(builtin, dict):
            raise ValueError("Invalid builtin tools")
        if builtin.get("allow") or metadata.get("skills") or metadata.get("scripts") or metadata.get("model"):
            raise ValueError("App-managed profiles can use only their own MCP tools")
        raw_mcp = capabilities.get("mcp") or {}
        if not isinstance(raw_mcp, dict):
            raise ValueError("Invalid MCP requirements")
        requires = raw_mcp.get("requires") or []
        if raw_mcp.get("prefers") or not isinstance(requires, list) or len(requires) != 1:
            raise ValueError("Profile must require exactly its own MCP server")
        requirement = requires[0]
        if not isinstance(requirement, dict):
            raise ValueError("Invalid MCP requirement")
        if requirement.get("scope") != "project" or requirement.get("server") != body.server_id:
            raise ValueError("Profile must reference the supplied project-scoped MCP server")
        tools = requirement.get("tools")
        if not isinstance(tools, list) or not tools or any(not isinstance(t, str) or not t for t in tools):
            raise ValueError("Profile must explicitly list its MCP tools")

        with self.lock, tempfile.TemporaryDirectory(prefix="agent-integration-", dir=self.state_root) as temporary:
            staged_project = project.model_copy(update={"canonical_path": temporary})
            staged_agents = AgentManager(Path(temporary) / "runtime")
            staged_mcp = McpManager(Path(temporary) / "runtime")
            profile = staged_agents.save_agent("project", body.agent_name, body.agent_content, staged_project)
            if profile.builtin_capability_refs or profile.skill_refs or profile.optional_skill_refs or profile.script_paths or profile.bundled_skill_paths:
                raise ValueError("Only the app's own MCP tools are permitted")
            config = McpServerRequest(scope="project", server_id=body.server_id, transport="streamable_http",
                                      url=body.mcp_url, headers={"Authorization": f"Bearer {body.mcp_bearer}"},
                                      tool_allowlist=tools, enabled=True, trusted=True, replace=True, replace_headers=True)
            staged_mcp.upsert(config, Path(temporary))
            discovery = asyncio.run(asyncio.wait_for(
                McpAdapter(staged_mcp).discover("project", body.server_id, Path(temporary)), timeout=45))
            available = {tool.name for tool in discovery.tools}
            missing = set(tools) - available
            if missing:
                raise ValueError(f"MCP tools missing: {', '.join(sorted(missing))}")

            # Validate destination roots before reading backups or writing any app files.
            agent_root = agents._checked_root_for("project", project)
            agent_file = agent_root / body.agent_name / "AGENT.md"
            managed_file = mcp._managed_path("project", Path(project.canonical_path))
            discovery_file = mcp._discovery_path("project", Path(project.canonical_path))
            receipt_file = self.receipt_path(project)
            receipt = {"status": "ready", "scope": "project", "project_id": project.id,
                    "agent_name": profile.name, "agent_version": profile.version,
                    "content_hash": profile.content_hash, "server_id": body.server_id,
                    "tools": sorted(set(tools)), "model_ids": body.model_ids}
            with commit_lock:
                # Revocation/rotation during a network test must prevent the pending write.
                authorize()
                prior = self.status(project)
                if prior and (prior["agent_name"], prior["server_id"]) != (body.agent_name, body.server_id):
                    raise ValueError("An app can update only its existing integration names")
                if prior == receipt and agent_file.is_file() and agent_file.read_text(encoding="utf-8") == body.agent_content:
                    try:
                        if mcp.server_config("project", body.server_id, Path(project.canonical_path)) == config.to_server_config():
                            activate()
                            return prior
                    except ValueError:
                        pass
                paths = (agent_file, managed_file, discovery_file, receipt_file)
                previous = {path: path.read_bytes() if path.is_file() else None for path in paths}
                try:
                    agents.save_agent("project", body.agent_name, body.agent_content, project)
                    mcp.upsert(config, Path(project.canonical_path))
                    mcp.save_discovery("project", body.server_id, discovery.model_dump(mode="json"), Path(project.canonical_path))
                    receipt_tmp = receipt_file.with_suffix(".tmp")
                    receipt_tmp.write_text(json.dumps(receipt), encoding="utf-8")
                    os.replace(receipt_tmp, receipt_file)
                    # Last fallible step: the database policy update is transactional.
                    # Keep it under the same lifecycle lock and roll files back on failure.
                    activate()
                except Exception:
                    for path, content in previous.items():
                        if content is None:
                            path.unlink(missing_ok=True)
                        else:
                            restore = path.with_suffix(".restore")
                            restore.write_bytes(content)
                            os.replace(restore, path)
                    raise
            return receipt
