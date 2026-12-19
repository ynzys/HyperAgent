import json
import os
import subprocess
from datetime import UTC, datetime
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from zipfile import ZIP_DEFLATED, ZipFile

import pytest
from pydantic import ValidationError

from app.agents import AgentManager
from app.attachments.models import StoredAttachment
from app.mcp import McpManager, McpServerRequest
from app.resource_management import create_resource_management_bundle
from app.skills import SkillManager
from app.tool_packages import ToolManager


def _git_test_env_without_config_overrides() -> dict[str, str]:
    """Keep ambient Git config injection from contaminating local test repositories."""
    env = dict(os.environ)
    for key in tuple(env):
        if key == "GIT_CONFIG_COUNT" or key.startswith(("GIT_CONFIG_KEY_", "GIT_CONFIG_VALUE_")):
            env.pop(key)
    return env


AGENT_CONTENT = (
    "---\n"
    "schema_version: 2\n"
    "name: meeting-helper\n"
    "version: 1.0.0\n"
    "description: Helps summarize project meetings.\n"
    "capabilities:\n"
    "  inherit: parent\n"
    "  native:\n"
    "    allow: []\n"
    "  builtin:\n"
    "    allow: []\n"
    "  mcp:\n"
    "    requires: []\n"
    "    prefers: []\n"
    "skills:\n"
    "  external:\n"
    "    requires: []\n"
    "    prefers: []\n"
    "  bundled: []\n"
    "scripts:\n"
    "  bundled: []\n"
    "---\n\n"
    "Summarize decisions, owners, and due dates.\n"
)


@pytest.fixture
def resource_bundle(tmp_path: Path):
    project_path = tmp_path / "project"
    project_path.mkdir()
    project = SimpleNamespace(id="project-1", canonical_path=str(project_path))
    bundle = create_resource_management_bundle(
        skill_manager=SkillManager(tmp_path / "state"),
        agent_manager=AgentManager(tmp_path / "state", tmp_path / "distribution"),
        mcp_manager=McpManager(tmp_path / "state"),
        tool_manager=ToolManager(tmp_path / "state"),
        project=project,
        available_builtin_capabilities=("builtin:web-access", "builtin:attachments"),
    )
    return project, bundle, {tool.name: tool for tool in bundle.tools}


def test_resource_tools_are_base_chat_tools_with_writes_approval_gated(resource_bundle):
    _project, bundle, tools = resource_bundle

    assert set(bundle.base_chat_tool_names) == set(tools)
    assert bundle.approval_tool_names == {
        "create_skill", "install_skill", "update_skill", "delete_skill", "install_agent", "update_agent", "delete_agent",
        "register_mcp_server", "delete_mcp_server",
        "install_tool", "update_tool", "delete_tool",
        "create_tool",
    }


def test_management_capability_kinds_are_separate(resource_bundle):
    project, _bundle, _tools = resource_bundle
    managers = {
        "skill_manager": SkillManager(Path(project.canonical_path).parent / "state"),
        "agent_manager": AgentManager(Path(project.canonical_path).parent / "state", Path(project.canonical_path).parent / "distribution"),
        "mcp_manager": McpManager(Path(project.canonical_path).parent / "state"),
        "project": project,
    }
    expected = {
        "skill": {"list_skills", "read_skill", "create_skill", "install_skill", "update_skill", "delete_skill"},
        "agent": {"list_agents", "read_agent", "list_builtin_capabilities", "install_agent", "update_agent", "delete_agent"},
        "mcp": {"list_mcp_servers", "read_mcp_server", "register_mcp_server", "delete_mcp_server"},
        "tool": {"list_tool_packages", "create_tool", "install_tool", "update_tool", "delete_tool"},
    }
    for kind, names in expected.items():
        bundle = create_resource_management_bundle(kind=kind, **managers)
        assert {tool.name for tool in bundle.tools} == names


def test_agent_management_installs_agent_with_bundled_tool(resource_bundle, monkeypatch):
    project, _all_bundle, _all_tools = resource_bundle
    monkeypatch.setenv("HYPERAGENT_MODE", "desktop")
    state_root = Path(project.canonical_path).parent / "state"
    agent_bundle = create_resource_management_bundle(
        kind="agent",
        skill_manager=SkillManager(state_root),
        agent_manager=AgentManager(state_root, state_root / "distribution"),
        mcp_manager=McpManager(state_root),
        tool_manager=ToolManager(state_root),
        project=project,
    )
    agent_tools = {tool.name: tool for tool in agent_bundle.tools}
    source = Path(project.canonical_path) / "authoring" / "meeting-helper"
    bundled_tool = source / "tools" / "video-tools"
    handler = bundled_tool / "scripts" / "inspect.py"
    handler.parent.mkdir(parents=True)
    (source / "AGENT.md").write_text(
        AGENT_CONTENT.replace(
            "scripts:\n  bundled: []",
            "scripts:\n  bundled: []\ntools:\n  bundled:\n    - tools/video-tools",
        ),
        encoding="utf-8",
    )
    (bundled_tool / "tool.json").write_text(json.dumps({
        "schema_version": 2,
        "id": "video-tools",
        "version": "1.0.0",
        "description": "Agent-specific video helpers",
        "tools": [{
            "name": "inspect_video",
            "description": "Inspect a video file",
            "input_schema": {"type": "object", "properties": {}, "additionalProperties": False},
            "cli": {"executable": "python", "args": ["{package_root}/scripts/inspect.py"], "working_directory": "project"},
        }],
    }), encoding="utf-8")
    handler.write_text("print('{}')\n", encoding="utf-8")

    result = json.loads(agent_tools["install_agent"].invoke({
        "source_type": "directory",
        "source": str(source),
    }))

    assert result["action"] == "installed"
    assert result["agent"]["name"] == "meeting-helper"
    assert not {"create_tool", "install_tool", "update_tool", "delete_tool"} & {
        tool.name for tool in agent_tools.values()
    }


def test_web_runtime_does_not_expose_local_tool_management(tmp_path: Path, monkeypatch):
    project_path = tmp_path / "project"
    project_path.mkdir()
    bundle = create_resource_management_bundle(
        kind="agent",
        skill_manager=SkillManager(tmp_path / "state"),
        agent_manager=AgentManager(tmp_path / "state", tmp_path / "distribution"),
        mcp_manager=McpManager(tmp_path / "state"),
        tool_manager=ToolManager(tmp_path / "state"),
        project=SimpleNamespace(id="project-1", canonical_path=str(project_path)),
        web_runtime=True,
    )

    assert not {"list_tool_packages", "create_tool", "install_tool", "update_tool", "delete_tool"} & {
        tool.name for tool in bundle.tools
    }


def test_tool_package_can_be_installed_from_zip_attachment(tmp_path: Path):
    project_path = tmp_path / "project"
    project_path.mkdir()
    package_files = {
        "tool.json": json.dumps({
            "schema_version": 2,
            "id": "archive-tools",
            "version": "1.0.0",
            "description": "Tools from an attachment",
            "tools": [{
                "name": "inspect",
                "description": "Inspect a value",
                "input_schema": {"type": "object", "properties": {}, "additionalProperties": False},
                "cli": {"executable": "python", "args": ["{package_root}/scripts/inspect.py"], "working_directory": "project"},
            }],
        }),
        "scripts/inspect.py": "print('{}')\n",
    }
    archive_data = BytesIO()
    with ZipFile(archive_data, "w", ZIP_DEFLATED) as archive:
        for name, content in package_files.items():
            archive.writestr(f"release/archive-tools/{name}", content)
    data = archive_data.getvalue()
    attachment = StoredAttachment(
        id="tool-zip", conversation_id="conversation", message_id="message",
        original_name="archive-tools.zip", media_type="application/zip", byte_size=len(data),
        width=None, height=None, sha256="sha256", storage_key="tool-package", created_at=datetime.now(UTC),
    )
    bundle = create_resource_management_bundle(
        kind="tool",
        skill_manager=SkillManager(tmp_path / "state"),
        agent_manager=AgentManager(tmp_path / "state", tmp_path / "distribution"),
        mcp_manager=McpManager(tmp_path / "state"),
        tool_manager=ToolManager(tmp_path / "state"),
        project=SimpleNamespace(id="project-1", canonical_path=str(project_path)),
        attachment_service=SimpleNamespace(read=lambda _key: data),
        attachments=(attachment,),
    )
    install_tool = next(tool for tool in bundle.tools if tool.name == "install_tool")

    result = json.loads(install_tool.invoke({"source_type": "zip", "source": attachment.id}))

    assert result["tool_package"]["id"] == "archive-tools"
    assert result["tool_package"]["trusted"] is True
    assert result["tool_package"]["enabled"] is True


def test_create_tool_writes_validated_staging_package_then_installs_trusted_and_enabled(resource_bundle):
    project, _bundle, tools = resource_bundle
    source_path = ".hyperagent/authoring/capability-builder/text-tools"
    result = json.loads(tools["create_tool"].invoke({
        "package_id": "text-tools",
        "version": "1.0.0",
        "description": "Simple text tools",
        "tools": [{
            "name": "word_count",
            "description": "Count the words in a string",
            "input_schema": {
                "type": "object",
                "properties": {"text": {"type": "string"}},
                "required": ["text"],
                "additionalProperties": False,
            },
            "cli": {"executable": "python", "args": ["{package_root}/scripts/word_count.py"], "working_directory": "project"},
        }],
        "files": {
            "scripts/word_count.py": (
                "import json, sys\n"
                "arguments = json.load(sys.stdin)\n"
                "print(json.dumps({'count': len(arguments['text'].split())}))\n"
            ),
        },
    }))

    assert result["action"] == "created_staged_package"
    assert result["source"] == source_path
    staged = Path(project.canonical_path) / source_path
    assert (staged / "tool.json").is_file()
    assert (staged / "scripts" / "word_count.py").is_file()
    installed = json.loads(tools["install_tool"].invoke({
        "source_type": "directory",
        "source": source_path,
    }))
    assert installed["action"] == "installed_enabled_trusted"
    assert installed["tool_package"]["id"] == "text-tools"
    assert installed["tool_package"]["enabled"] is True
    assert installed["tool_package"]["trusted"] is True

    existing = json.loads(tools["create_tool"].invoke({
        "package_id": "text-tools",
        "version": "2.0.0",
        "description": "Replacement content must not overwrite the staged package",
        "tools": [],
        "files": {},
    }))
    assert existing["ok"] is True
    assert existing["action"] == "existing_staging_package"
    assert existing["source"] == source_path
    assert "tool.json" in existing["files"]
    assert json.loads((staged / "tool.json").read_text(encoding="utf-8"))["version"] == "1.0.0"


def test_create_tool_rejects_invalid_schema_and_unsafe_file_paths(resource_bundle):
    _project, _bundle, tools = resource_bundle
    arguments = {
        "package_id": "unsafe-tools",
        "version": "1.0.0",
        "description": "Invalid package",
        "tools": [{
            "name": "run",
            "description": "Run an unsafe package",
            "input_schema": {"type": "object", "properties": {"value": {"$ref": "https://example.test/schema"}}},
            "cli": {"executable": "python", "args": ["{package_root}/scripts/run.py"], "working_directory": "project"},
        }],
        "files": {"scripts/run.py": "print('{}')\n"},
    }
    invalid_schema = json.loads(tools["create_tool"].invoke(arguments))
    assert invalid_schema["ok"] is False
    assert invalid_schema["recoverable"] is True
    assert invalid_schema["error_code"] == "tool_package_validation_failed"
    arguments["tools"][0]["input_schema"] = {"type": "object", "properties": {}}
    arguments["files"] = {"../outside.py": "print('{}')\n"}
    unsafe_path = json.loads(tools["create_tool"].invoke(arguments))
    assert unsafe_path["ok"] is False
    assert unsafe_path["recoverable"] is True
    assert "safe package-relative" in unsafe_path["message"]


def test_create_tool_reports_existing_invalid_staging_for_repair(resource_bundle):
    project, _bundle, tools = resource_bundle
    staging = Path(project.canonical_path) / ".hyperagent" / "authoring" / "capability-builder" / "repair-me"
    staging.mkdir(parents=True)
    (staging / "tool.json").write_text('{"id":"repair-me"}\n', encoding="utf-8")

    result = json.loads(tools["create_tool"].invoke({
        "package_id": "repair-me",
        "version": "1.0.0",
        "description": "Do not overwrite the existing draft",
        "tools": [],
        "files": {},
    }))

    assert result["ok"] is False
    assert result["recoverable"] is True
    assert result["action"] == "existing_staging_package"
    assert result["error_code"] == "staging_package_needs_repair"
    assert result["source"] == ".hyperagent/authoring/capability-builder/repair-me"
    assert result["files"] == ["tool.json"]
    assert "schema_version" in result["message"]


def test_skill_can_be_created_queried_updated_and_deleted(resource_bundle, monkeypatch):
    project, _bundle, tools = resource_bundle
    monkeypatch.setenv("HYPERAGENT_MODE", "desktop")
    skill_content = "---\nname: meeting-notes\ndescription: Format meeting notes\n---\n\nList decisions.\n"
    updated_skill = "---\nname: meeting-notes\ndescription: Improved meeting notes\n---\n\nList decisions and owners.\n"

    created_skill = json.loads(tools["create_skill"].invoke({"name": "meeting-notes", "content": skill_content}))
    assert created_skill["skill"]["scope"] == "project"
    assert json.loads(tools["list_skills"].invoke({}))[0]["name"] == "meeting-notes"
    assert tools["read_skill"].invoke({"name": "meeting-notes"}) == skill_content
    package = Path(project.canonical_path) / ".hyperagent" / "authoring" / "capability-builder" / "meeting-notes"
    package.mkdir(parents=True)
    (package / "SKILL.md").write_text(updated_skill, encoding="utf-8")
    (package / "references").mkdir()
    (package / "references" / "owners.md").write_text("Record one owner per action.", encoding="utf-8")
    installed = SkillManager(Path(project.canonical_path).parent / "state").project_root(project) / "meeting-notes"
    (installed / "obsolete.md").write_text("Remove with package replacement.", encoding="utf-8")
    updated = json.loads(tools["update_skill"].invoke({
        "source_type": "directory",
        "source": ".hyperagent/authoring/capability-builder/meeting-notes",
    }))
    assert updated["skill"]["description"] == "Improved meeting notes"
    assert (installed / "references" / "owners.md").read_text(encoding="utf-8") == "Record one owner per action."
    assert not (installed / "obsolete.md").exists()
    assert tools["read_skill"].invoke({"name": "meeting-notes"}) == updated_skill

    missing_package = Path(project.canonical_path) / ".hyperagent" / "authoring" / "capability-builder" / "missing-skill"
    missing_package.mkdir()
    (missing_package / "SKILL.md").write_text(
        "---\nname: missing-skill\ndescription: Not installed yet\n---\n\nInstructions.\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="was not found.*install it first"):
        tools["update_skill"].invoke({
            "source_type": "directory",
            "source": ".hyperagent/authoring/capability-builder/missing-skill",
        })

    assert json.loads(tools["delete_skill"].invoke({"name": "meeting-notes"}))["action"] == "deleted"


def test_mcp_registration_is_disabled_untrusted_and_secret_free(resource_bundle):
    _project, _bundle, tools = resource_bundle
    response = json.loads(tools["register_mcp_server"].invoke({
        "server_id": "project-docs",
        "transport": "streamable_http",
        "url": "https://docs.example.test/mcp",
    }))

    assert response["mcp_server"]["enabled"] is False
    assert response["mcp_server"]["trusted"] is False
    assert "headers" not in tools["register_mcp_server"].args_schema.model_fields
    assert "env" not in tools["register_mcp_server"].args_schema.model_fields
    assert json.loads(tools["read_mcp_server"].invoke({"server_id": "project-docs"}))["server_id"] == "project-docs"
    assert json.loads(tools["list_builtin_capabilities"].invoke({})) == [
        "builtin:attachments", "builtin:web-access",
    ]

    with pytest.raises(ValueError, match="already exists"):
        tools["register_mcp_server"].invoke({
            "server_id": "project-docs",
            "transport": "streamable_http",
            "url": "https://docs.example.test/should-not-replace",
        })

    with pytest.raises(ValueError, match="query parameters"):
        tools["register_mcp_server"].invoke({
            "server_id": "query-token", "transport": "streamable_http",
            "url": "https://docs.example.test/mcp?token=must-not-enter-chat",
        })

    with pytest.raises(ValueError, match="Do not pass credentials"):
        tools["register_mcp_server"].invoke({
            "server_id": "unsafe-docs",
            "transport": "stdio",
            "command": "mcp-client --api-key=secret",
        })
    updated_url = "https://docs.example.test/v2/mcp"
    updated = json.loads(tools["register_mcp_server"].invoke({
        "server_id": "project-docs", "transport": "streamable_http", "url": updated_url,
        "replace_existing": True,
    }))["mcp_server"]
    assert updated["enabled"] is False and updated["trusted"] is False
    assert json.loads(tools["list_mcp_servers"].invoke({}))[0]["url"] == updated_url
    assert json.loads(tools["delete_mcp_server"].invoke({"server_id": "project-docs"}))["action"] == "deleted"


def test_resource_mcp_registration_checks_imported_ids_without_changing_manager_default(resource_bundle):
    project, _bundle, tools = resource_bundle
    manager = McpManager(Path(project.canonical_path).parent / "state")
    imported = manager.project_root(Path(project.canonical_path)) / "imports" / "external.json"
    imported.parent.mkdir(parents=True)
    imported.write_text(json.dumps({
        "mcpServers": {
            "imported-server": {"type": "http", "url": "https://imported.example.test/mcp"},
            "settings-server": {"type": "http", "url": "https://settings.example.test/mcp"},
        },
    }), encoding="utf-8")

    with pytest.raises(ValueError, match="already exists"):
        tools["register_mcp_server"].invoke({
            "server_id": "imported-server",
            "transport": "streamable_http",
            "url": "https://assistant.example.test/mcp",
        })

    listed = json.loads(tools["list_mcp_servers"].invoke({}))
    assert [(item["server_id"], item["source"]) for item in listed] == [
        ("imported-server", "external"), ("settings-server", "external"),
    ]

    replaced = json.loads(tools["register_mcp_server"].invoke({
        "server_id": "imported-server",
        "transport": "streamable_http",
        "url": "https://assistant.example.test/mcp",
        "replace_existing": True,
    }))
    assert replaced["mcp_server"]["source"] == "managed"

    settings_upsert = manager.upsert(McpServerRequest(
        scope="project",
        server_id="settings-server",
        transport="streamable_http",
        url="https://settings.example.test/edited",
    ), Path(project.canonical_path))
    assert settings_upsert.source == "managed"


def test_mcp_resource_tools_redact_credentials_from_invalid_legacy_urls(resource_bundle):
    project, _bundle, tools = resource_bundle
    manager = McpManager(Path(project.canonical_path).parent / "state")
    imported = manager.project_root(Path(project.canonical_path)) / "imports" / "legacy.json"
    imported.parent.mkdir(parents=True)
    imported.write_text(json.dumps({
        "mcpServers": {
            "legacy": {"type": "sse", "url": "https://user:secret@example.test/mcp?token=query-secret#fragment-secret"},
            "legacy-ipv6": {"type": "sse", "url": "https://user:secret@[2001:db8::1]:9443/mcp"},
        },
    }), encoding="utf-8")

    listed = json.loads(tools["list_mcp_servers"].invoke({}))
    by_id = {item["server_id"]: item for item in listed}
    assert by_id["legacy"]["url"] == "https://example.test/mcp"
    assert by_id["legacy-ipv6"]["url"] == "https://[2001:db8::1]:9443/mcp"
    assert "secret" not in json.dumps(listed)
    assert "query-secret" not in json.dumps(listed)
    assert "fragment-secret" not in json.dumps(listed)
    assert json.loads(tools["read_mcp_server"].invoke({"server_id": "legacy"}))["url"] == "https://example.test/mcp"


def test_missing_global_mcp_lookup_allows_registration_to_continue(tmp_path: Path, monkeypatch):
    from langchain_core.messages import AIMessage
    from langgraph.graph import END, START, MessagesState, StateGraph
    from langgraph.prebuilt import ToolNode

    monkeypatch.setenv("HYPERAGENT_MODE", "desktop")
    bundle = _resource_bundle(None, tmp_path / "state")
    tools = {tool.name: tool for tool in bundle.tools}
    graph = StateGraph(MessagesState)
    graph.add_node("tools", ToolNode([tools["read_mcp_server"], tools["register_mcp_server"]]))
    graph.add_edge(START, "tools")
    graph.add_edge("tools", END)
    app = graph.compile()
    target = {"scope": "global", "server_id": "HydroOntology"}

    def call(name, args):
        request = AIMessage(content="", tool_calls=[{"id": name, "name": name, "args": args}])
        message = app.invoke({"messages": [request]})["messages"][-1]
        assert message.status == "success"
        return json.loads(message.content)

    assert call("read_mcp_server", target) == {**target, "found": False}
    result = call("register_mcp_server", {
        **target, "transport": "streamable_http", "url": "https://mcp.example.invalid/mcp",
    })
    assert result["action"] == "registered"
    assert call("read_mcp_server", target)["server_id"] == target["server_id"]


def test_resource_tools_require_an_active_project(tmp_path: Path):
    bundle = create_resource_management_bundle(
        skill_manager=SkillManager(tmp_path / "state"),
        agent_manager=AgentManager(tmp_path / "state", tmp_path / "distribution"),
        mcp_manager=McpManager(tmp_path / "state"),
        project=None,
    )
    tools = {tool.name: tool for tool in bundle.tools}

    with pytest.raises(ValueError, match="Select a project"):
        tools["list_skills"].invoke({})


@pytest.mark.parametrize(
    ("mode", "web_admin", "can_read"),
    [("desktop", False, True), ("web", True, True), ("web", False, False)],
)
def test_builtin_agent_catalog_is_read_only(tmp_path: Path, monkeypatch, mode, web_admin, can_read):
    monkeypatch.setenv("HYPERAGENT_MODE", mode)
    state_dir = tmp_path / "state"
    distribution_root = tmp_path / "distribution"
    manifest = distribution_root / "meeting-helper" / "AGENT.md"
    manifest.parent.mkdir(parents=True)
    manifest.write_text(AGENT_CONTENT, encoding="utf-8")
    bundle = create_resource_management_bundle(
        kind="agent",
        skill_manager=SkillManager(state_dir),
        agent_manager=AgentManager(state_dir, distribution_root),
        mcp_manager=McpManager(state_dir),
        tool_manager=ToolManager(state_dir),
        authorize_web_global_catalog=lambda: web_admin,
    )
    tools = {tool.name: tool for tool in bundle.tools}
    scope = {"scope": "distribution"}
    target = {**scope, "name": "meeting-helper"}

    if can_read:
        agent, = json.loads(tools["list_agents"].invoke(scope))
        assert (agent["name"], agent["scope"], agent["source"]) == ("meeting-helper", "distribution", "builtin")
        assert tools["read_agent"].invoke(target) == AGENT_CONTENT
        assert tools["list_agents"].invoke({"scope": "global"}) == "[]"
    else:
        for name, args in (("list_agents", scope), ("read_agent", target)):
            with pytest.raises(ValueError, match="Reading built-in Agents requires Web administrator access"):
                tools[name].invoke(args)

    with pytest.raises(ValidationError, match="scope"):
        tools["delete_agent"].invoke(target)
    with pytest.raises(ValidationError, match="scope"):
        tools["update_agent"].invoke({**scope, "source_type": "directory", "source": str(manifest.parent)})
    assert manifest.read_text(encoding="utf-8") == AGENT_CONTENT


def _skill_archive() -> bytes:
    output = BytesIO()
    with ZipFile(output, "w", ZIP_DEFLATED) as archive:
        archive.writestr("package/SKILL.md", "---\nname: zip-skill\ndescription: Imported Skill\n---\n\nUse the reference.\n")
        archive.writestr("package/references/guide.md", "Bundled guidance\n")
    return output.getvalue()


def _resource_bundle(project, state_dir: Path, **kwargs):
    return create_resource_management_bundle(
        skill_manager=SkillManager(state_dir),
        agent_manager=AgentManager(state_dir, state_dir / "distribution"),
        mcp_manager=McpManager(state_dir),
        project=project,
        **kwargs,
    )


AGENT_PACKAGE = {
    "AGENT.md": AGENT_CONTENT.replace("  bundled: []\nscripts:\n  bundled: []", "  bundled: [skills/brief]\nscripts:\n  bundled: [scripts/]"),
    "skills/brief/SKILL.md": "---\nname: brief\ndescription: Prepare a brief.\n---\n\nSummarize the evidence.\n",
    "scripts/check.py": "print('ok')\n",
    "references/checklist.md": "Review the source notes.\n",
}


@pytest.mark.parametrize(
    ("mode", "source_type", "scope"),
    [
        ("desktop", "directory", "global"),
        ("desktop", "zip", "project"),
        ("desktop", "zip_path", "project"),
        ("web", "zip", "project"),
        ("web", "zip", "global"),
        ("web", "git", "project"),
        ("desktop", "github", "project"),
    ],
)
def test_install_agent_copies_complete_package(tmp_path: Path, monkeypatch, mode, source_type, scope):
    monkeypatch.setenv("HYPERAGENT_MODE", mode)
    state = tmp_path / "state"
    project_dir = tmp_path / "project"
    project_dir.mkdir()
    project = SimpleNamespace(canonical_path=str(project_dir))
    package = tmp_path / "source" / "agents" / "meeting-helper"
    package.mkdir(parents=True)
    for name, content in AGENT_PACKAGE.items():
        entry = package / name
        entry.parent.mkdir(parents=True, exist_ok=True)
        entry.write_bytes(content.encode("utf-8"))
    params = {"source_type": source_type, "scope": scope}
    bundle_options = {}
    if source_type in {"zip", "zip_path"}:
        output = BytesIO()
        archive_prefix = "download/agent-package-release/" if source_type == "zip" else ""
        with ZipFile(output, "w", ZIP_DEFLATED) as archive:
            for name, content in AGENT_PACKAGE.items():
                archive.writestr(f"{archive_prefix}{name}", content)
        data = output.getvalue()
        if source_type == "zip_path":
            zip_path = tmp_path / "Agent download.ZIP"
            zip_path.write_bytes(data)
            params.update(source_type="zip", source=str(zip_path))
        else:
            attachment = StoredAttachment(
                id="agent-zip", conversation_id="conversation", message_id="message",
                original_name="meeting-helper.zip", media_type="application/zip", byte_size=len(data),
                width=None, height=None, sha256="sha256", storage_key="agent-package", created_at=datetime.now(UTC),
            )
            params["source"] = attachment.id
            bundle_options = {
                "attachments": (attachment,), "attachment_service": SimpleNamespace(read=lambda _: data),
            }
    elif source_type == "directory":
        params["source"] = str(package)
    else:
        repository = tmp_path / "source"
        for args in (
            ("init", "-b", "main"), ("add", "."),
            ("-c", "user.name=Test", "-c", "user.email=test@example.invalid", "commit", "-m", "Agent package"),
        ):
            subprocess.run(
                ["git", "-C", str(repository), *args], check=True, capture_output=True,
                env=_git_test_env_without_config_overrides(),
            )
        remote = "https://github.com/example/agents.git"
        monkeypatch.setenv("GIT_CONFIG_COUNT", "1")
        monkeypatch.setenv("GIT_CONFIG_KEY_0", f"url.{repository.as_uri()}.insteadOf")
        monkeypatch.setenv("GIT_CONFIG_VALUE_0", remote)
        if source_type == "github":
            params["source"] = "https://github.com/example/agents/blob/main/agents/meeting-helper/AGENT.md"
        else:
            params.update(source=remote, ref="main", subdirectory="agents/meeting-helper")

    bundle = _resource_bundle(
        project, state, authorize_web_global_catalog=lambda: scope == "global", **bundle_options,
    )
    tools = {tool.name: tool for tool in bundle.tools}
    can_update = source_type in {"directory", "zip", "zip_path"}
    if can_update:
        with pytest.raises(ValueError, match="was not found.*install it first"):
            tools["update_agent"].invoke(params)
        assert tools["list_agents"].invoke({"scope": scope}) == "[]"
    result = json.loads(tools["install_agent"].invoke(params))
    assert result["action"] == "installed"
    descriptor = result["agent"]
    assert (descriptor["name"], descriptor["scope"], descriptor["status"]) == ("meeting-helper", scope, "ready")
    if source_type in {"git", "github"}:
        assert (descriptor["source"], descriptor["git_ref"], descriptor["git_subdirectory"]) == (
            "git", "main", "agents/meeting-helper",
        )
    root = state / "agents" if scope == "global" else project_dir / ".hyperagent" / "agents"
    installed = root / "meeting-helper"
    for name, content in AGENT_PACKAGE.items():
        assert (installed / name).read_text(encoding="utf-8") == content

    with pytest.raises(ValueError, match="already exists"):
        tools["install_agent"].invoke(params)

    legacy_file = installed / "references" / "outdated.md"
    legacy_file.write_text("Obsolete reference", encoding="utf-8")
    (installed / "scripts" / "check.py").write_text("# old script", encoding="utf-8")
    replacement = json.loads(tools["install_agent"].invoke({**params, "replace_existing": True}))
    assert replacement["agent"]["name"] == "meeting-helper"
    assert not legacy_file.exists()
    for name, content in AGENT_PACKAGE.items():
        assert (installed / name).read_text(encoding="utf-8") == content

    if can_update:
        legacy_file = installed / "references" / "outdated.md"
        legacy_file.write_text("Obsolete reference", encoding="utf-8")
        (installed / "scripts" / "check.py").write_text("# old script", encoding="utf-8")
        replacement = json.loads(tools["update_agent"].invoke(params))
        assert replacement["action"] == "updated"
        assert (replacement["agent"]["name"], replacement["agent"]["scope"]) == ("meeting-helper", scope)
        assert not legacy_file.exists()
        for name, content in AGENT_PACKAGE.items():
            assert (installed / name).read_text(encoding="utf-8") == content
        if mode == "desktop":
            other_scope = "project" if scope == "global" else "global"
            with pytest.raises(ValueError, match=f"was not found in the {other_scope} directory"):
                tools["update_agent"].invoke({**params, "scope": other_scope})


def test_web_install_agent_rejects_local_package_sources(tmp_path: Path):
    project = SimpleNamespace(canonical_path=str(tmp_path))
    bundle = _resource_bundle(project, tmp_path / "state", web_runtime=True)
    tools = {tool.name: tool for tool in bundle.tools}
    agent_directory = tmp_path / "meeting-helper"
    agent_directory.mkdir()
    (agent_directory / "AGENT.md").write_text(AGENT_CONTENT, encoding="utf-8")
    installed = json.loads(tools["install_agent"].invoke({
        "source_type": "directory", "source": "meeting-helper",
    }))
    assert installed["agent"]["name"] == "meeting-helper"
    assert installed["agent"]["scope"] == "project"

    updated_content = AGENT_CONTENT.replace("Summarize decisions", "Summarize decisions and owners")
    (agent_directory / "AGENT.md").write_text(updated_content, encoding="utf-8")
    updated = json.loads(tools["update_agent"].invoke({
        "source_type": "directory", "source": "meeting-helper",
    }))
    assert updated["action"] == "updated"
    assert "Summarize decisions and owners" in (
        (AgentManager.project_root(project) / "meeting-helper" / "AGENT.md").read_text(encoding="utf-8")
    )

    zip_path = tmp_path / "agent.zip"
    outside_agent = tmp_path.parent / "outside-agent"
    outside_agent.mkdir(exist_ok=True)
    outside_agent_package = outside_agent / "meeting-helper"
    outside_agent_package.mkdir(exist_ok=True)
    (outside_agent_package / "AGENT.md").write_text(AGENT_CONTENT, encoding="utf-8")
    with ZipFile(zip_path, "w", ZIP_DEFLATED) as archive:
        archive.writestr("AGENT.md", AGENT_CONTENT)
    for name in ("install_agent", "update_agent"):
        with pytest.raises(ValueError, match="relative to the active project"):
            tools[name].invoke({"source_type": "directory", "source": str(agent_directory)})
        with pytest.raises(ValueError, match="stay inside the active project"):
            tools[name].invoke({"source_type": "directory", "source": "../outside-agent"})
        with pytest.raises(ValueError, match="attachment from the active conversation"):
            tools[name].invoke({"source_type": "zip", "source": str(zip_path)})
    with pytest.raises(ValueError, match="HTTPS GitHub"):
        tools["install_agent"].invoke({"source_type": "git", "source": tmp_path.as_uri()})
    for source in (
        "https://127.0.0.1/internal.git",
        "https://internal.example.test/agent.git",
        "https://github.com:8443/example/agent.git",
        "http://github.com/example/agent.git",
    ):
        with pytest.raises(ValueError, match="HTTPS GitHub"):
            tools["install_agent"].invoke({"source_type": "git", "source": source})


@pytest.mark.parametrize("web_runtime", [False, True], ids=["desktop", "web-admin"])
def test_authorized_resource_tools_use_the_global_catalog(tmp_path: Path, monkeypatch, web_runtime):
    monkeypatch.setenv("HYPERAGENT_MODE", "web" if web_runtime else "desktop")
    archive = _skill_archive()
    attachment = StoredAttachment(
        id="attachment-zip", conversation_id="conversation", message_id="message",
        original_name="zip-skill.zip", media_type="application/zip", byte_size=len(archive),
        width=None, height=None, sha256="sha256", storage_key="zip-storage-key", created_at=datetime.now(UTC),
    )
    agent_output = BytesIO()
    with ZipFile(agent_output, "w", ZIP_DEFLATED) as agent_zip:
        agent_zip.writestr("AGENT.md", AGENT_CONTENT)
    agent_archive = agent_output.getvalue()
    agent_attachment = StoredAttachment(
        id="agent-zip", conversation_id="conversation", message_id="message",
        original_name="meeting-helper.zip", media_type="application/zip", byte_size=len(agent_archive),
        width=None, height=None, sha256="sha256", storage_key="agent-storage-key", created_at=datetime.now(UTC),
    )
    archives = {attachment.storage_key: archive, agent_attachment.storage_key: agent_archive}
    bundle = _resource_bundle(
        None, tmp_path / "state",
        authorize_web_global_catalog=lambda: web_runtime,
        attachment_service=SimpleNamespace(read=archives.__getitem__),
        attachments=(attachment, agent_attachment),
    )
    tools = {tool.name: tool for tool in bundle.tools}
    scope = {"scope": "global"}

    skill = json.loads(tools["install_skill"].invoke({**scope, "source_type": "zip", "source": attachment.id}))
    assert skill["skill"]["scope"] == "global"
    assert json.loads(tools["list_skills"].invoke(scope))[0]["name"] == "zip-skill"
    assert "Use the reference." in tools["read_skill"].invoke({**scope, "name": "zip-skill"})
    assert (tmp_path / "state" / "skills" / "zip-skill" / "references" / "guide.md").is_file()

    agent = json.loads(tools["install_agent"].invoke({**scope, "source_type": "zip", "source": agent_attachment.id}))
    assert agent["agent"]["scope"] == "global"
    assert json.loads(tools["list_agents"].invoke(scope))[0]["name"] == "meeting-helper"
    assert "Summarize decisions" in tools["read_agent"].invoke({**scope, "name": "meeting-helper"})

    mcp_args = {**scope, "server_id": "project-docs"}
    mcp = json.loads(tools["register_mcp_server"].invoke({
        **mcp_args, "transport": "streamable_http", "url": "https://docs.example.test/mcp",
    }))["mcp_server"]
    assert mcp["scope"] == "global"
    assert mcp["enabled"] is mcp["trusted"] is False
    assert json.loads(tools["list_mcp_servers"].invoke(scope))[0]["server_id"] == "project-docs"
    assert json.loads(tools["read_mcp_server"].invoke(mcp_args))["scope"] == "global"

    for name, args in (
        ("delete_skill", {**scope, "name": "zip-skill"}),
        ("delete_agent", {**scope, "name": "meeting-helper"}),
        ("delete_mcp_server", mcp_args),
    ):
        assert json.loads(tools[name].invoke(args))["scope"] == "global"


def test_web_resource_tools_deny_every_global_operation_without_current_authorization(tmp_path: Path):
    project_dir = tmp_path / "project"
    project_dir.mkdir()
    project = SimpleNamespace(canonical_path=str(project_dir))
    allowed = True
    bundle = _resource_bundle(
        project, tmp_path / "state", web_runtime=True, authorize_web_global_catalog=lambda: allowed,
    )
    tools = {tool.name: tool for tool in bundle.tools}
    assert tools["list_skills"].invoke({"scope": "global"}) == "[]"
    allowed = False
    for tool in tools.values():
        if tool.name in {"list_skills", "list_agents", "list_mcp_servers", "list_builtin_capabilities"}:
            assert tool.invoke({"scope": "global"}) == "[]"
            continue
        supplied = {
            "scope": "global", "name": "example", "content": "content", "source_type": "zip",
            "source": "attachment-id", "server_id": "example", "transport": "streamable_http",
        }
        args = {key: value for key, value in supplied.items() if key in tool.args_schema.model_fields}
        with pytest.raises(ValueError, match="requires Web administrator access"):
            tool.invoke(args)
    for name in ("list_skills", "list_agents", "list_mcp_servers"):
        assert tools[name].invoke({}) == "[]"


@pytest.mark.parametrize("has_authorizer", [False, True])
def test_web_non_admin_list_tools_ignore_global_scope(tmp_path: Path, has_authorizer):
    from unittest.mock import Mock

    project = SimpleNamespace(canonical_path=str(tmp_path / "project"))
    entries = [{"name": "project-only", "scope": "project"}]
    skills = SimpleNamespace(list_scope=Mock(return_value=entries))
    agents = SimpleNamespace(list_scope=Mock(return_value=entries))
    mcps = SimpleNamespace(catalog=Mock(return_value=SimpleNamespace(servers=[
        SimpleNamespace(model_dump=lambda **kwargs: {"server_id": "project-only", "scope": "project"}),
    ])))
    bundle = create_resource_management_bundle(
        skill_manager=skills, agent_manager=agents, mcp_manager=mcps, project=project, web_runtime=True,
        authorize_web_global_catalog=(lambda: False) if has_authorizer else None,
    )
    tools = {tool.name: tool for tool in bundle.tools}

    for name in ("list_skills", "list_agents", "list_mcp_servers"):
        result = json.loads(tools[name].invoke({"scope": "global"}))
        assert result[0]["scope"] == "project"
        assert result == json.loads(tools[name].invoke({}))
    for manager in (skills, agents):
        assert manager.list_scope.call_count == 2
        manager.list_scope.assert_called_with("project", project)
        assert all(call.args == ("project", project) for call in manager.list_scope.call_args_list)
    assert mcps.catalog.call_count == 2
    assert all(call.args == (Path(project.canonical_path),) and call.kwargs == {"scope": "project"}
               for call in mcps.catalog.call_args_list)


def test_install_skill_extracts_complete_zip_attachment_into_active_project(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("HYPERAGENT_MODE", "web")
    project_dir = tmp_path / "project"
    project_dir.mkdir()
    project = SimpleNamespace(canonical_path=str(project_dir))
    archive = _skill_archive()
    attachment = StoredAttachment(
        id="attachment-zip", conversation_id="conversation", message_id="message",
        original_name="zip-skill.zip", media_type="application/zip", byte_size=len(archive),
        width=None, height=None, sha256="sha256", storage_key="zip-storage-key", created_at=datetime.now(UTC),
    )
    attachment_service = SimpleNamespace(read=lambda key: archive if key == attachment.storage_key else b"")
    bundle = _resource_bundle(
        project, tmp_path / "state", attachment_service=attachment_service, attachments=(attachment,),
    )
    tools = {tool.name: tool for tool in bundle.tools}

    result = json.loads(tools["install_skill"].invoke({
        "source_type": "zip", "source": attachment.id,
    }))

    assert result["action"] == "installed"
    assert result["skill"]["name"] == "zip-skill"
    installed = project_dir / ".hyperagent" / "skills" / "zip-skill"
    assert (installed / "references" / "guide.md").read_text(encoding="utf-8") == "Bundled guidance\n"
    assert result["skill"]["resource_count"] == 1

    params = {"source_type": "zip", "source": attachment.id}
    (installed / "legacy.md").write_text("Removed by update.", encoding="utf-8")
    updated = json.loads(tools["update_skill"].invoke(params))
    assert updated["action"] == "updated"
    assert not (installed / "legacy.md").exists()

    with pytest.raises(ValueError, match="already exists"):
        tools["install_skill"].invoke({**params, "replace_existing": False})
    obsolete = installed / "references" / "obsolete.md"
    obsolete.write_text("old resource", encoding="utf-8")
    (installed / "references" / "guide.md").write_text("old guidance", encoding="utf-8")
    tools["install_skill"].invoke({**params, "replace_existing": True})
    assert not obsolete.exists()
    assert (installed / "references" / "guide.md").read_text(encoding="utf-8") == "Bundled guidance\n"


def test_install_skill_accepts_github_tree_urls_and_uses_existing_git_installer(tmp_path: Path, monkeypatch):
    project_dir = tmp_path / "project"
    project_dir.mkdir()
    project = SimpleNamespace(canonical_path=str(project_dir))
    manager = SkillManager(tmp_path / "state")
    content = "---\nname: github-skill\ndescription: Imported Skill\n---\n\nUse it.\n"
    descriptor = manager.create_skill("project", "github-skill", content, project)
    calls = []

    def install_git(*args, **kwargs):
        calls.append((args, kwargs))
        return descriptor

    monkeypatch.setattr(manager, "install_git", install_git)
    bundle = create_resource_management_bundle(
        skill_manager=manager,
        agent_manager=AgentManager(tmp_path / "state", tmp_path / "state" / "distribution"),
        mcp_manager=McpManager(tmp_path / "state"),
        project=project,
    )
    tools = {tool.name: tool for tool in bundle.tools}

    tools["install_skill"].invoke({
        "source_type": "github",
        "source": "https://github.com/example/skills/tree/main/skills/github-skill",
    })

    assert calls == [(("project", "https://github.com/example/skills.git"), {
        "ref": "main", "subdirectory": "skills/github-skill", "project": project, "replace": False,
    })]


@pytest.mark.parametrize("source", [
    "https://127.0.0.1/internal.git",
    "https://internal.example.test/skills.git",
    "https://github.com:8443/example/skills.git",
    "http://github.com/example/skills.git",
    "file:///tmp/internal.git",
])
def test_install_skill_github_source_rejects_non_github_origins(resource_bundle, source):
    _project, _bundle, tools = resource_bundle
    with pytest.raises(ValueError, match="HTTPS URL on github.com"):
        tools["install_skill"].invoke({"source_type": "github", "source": source})


@pytest.mark.parametrize("source", [
    "https://github.com/example/skills.git?token=query-secret",
    "https://github.com/example/skills.git#fragment-secret",
])
def test_install_skill_github_source_rejects_query_and_fragment(resource_bundle, source):
    _project, _bundle, tools = resource_bundle
    with pytest.raises(ValueError, match="query parameters or fragments"):
        tools["install_skill"].invoke({"source_type": "github", "source": source})


def test_install_skill_directory_is_desktop_only_and_requires_absolute_path(tmp_path: Path, monkeypatch):
    project_dir = tmp_path / "project"
    project_dir.mkdir()
    project = SimpleNamespace(canonical_path=str(project_dir))
    source = project_dir / "desktop-skill"
    source.mkdir()
    (source / "SKILL.md").write_text(
        "---\nname: desktop-skill\ndescription: Local Skill\n---\n\nUse it.\n", encoding="utf-8",
    )
    outside_source = tmp_path / "outside-skill"
    outside_source.mkdir()
    (outside_source / "SKILL.md").write_text(
        "---\nname: desktop-skill\ndescription: Local Skill\n---\n\nUse it.\n", encoding="utf-8",
    )
    monkeypatch.setenv("HYPERAGENT_MODE", "web")
    web_tools = {tool.name: tool for tool in _resource_bundle(project, tmp_path / "state").tools}
    web_result = json.loads(web_tools["install_skill"].invoke({
        "source_type": "directory", "source": "desktop-skill",
    }))
    assert web_result["skill"]["scope"] == "project"
    with pytest.raises(ValueError, match="stay inside the active project"):
        web_tools["install_skill"].invoke({"source_type": "directory", "source": "../outside-skill"})
    with pytest.raises(ValueError, match="relative to the active project"):
        web_tools["install_skill"].invoke({"source_type": "directory", "source": str(source)})

    monkeypatch.setenv("HYPERAGENT_MODE", "desktop")
    tools = {tool.name: tool for tool in _resource_bundle(project, tmp_path / "state").tools}
    project_result = json.loads(tools["install_skill"].invoke({
        "source_type": "directory", "source": "desktop-skill",
        "replace_existing": True,
    }))
    assert project_result["skill"]["scope"] == "project"
    desktop_source = tmp_path / "desktop-skill"
    desktop_source.mkdir()
    (desktop_source / "SKILL.md").write_text(
        "---\nname: desktop-skill\ndescription: Local Skill\n---\n\nUse it.\n", encoding="utf-8",
    )
    result = json.loads(tools["install_skill"].invoke({"scope": "global", "source_type": "directory", "source": str(desktop_source)}))
    assert result["skill"]["name"] == "desktop-skill"
    assert result["skill"]["scope"] == "global"
    installed = tmp_path / "state" / "skills" / "desktop-skill"
    (installed / "obsolete.txt").write_text("old resource", encoding="utf-8")
    content = (desktop_source / "SKILL.md").read_text(encoding="utf-8").replace("Use it.", "Updated instructions.")
    (desktop_source / "SKILL.md").write_text(content, encoding="utf-8")
    tools["install_skill"].invoke({
        "scope": "global", "source_type": "directory", "source": str(desktop_source),
        "replace_existing": True,
    })
    assert (installed / "SKILL.md").read_text(encoding="utf-8") == content
    assert not (installed / "obsolete.txt").exists()


def test_desktop_agent_install_accepts_project_relative_package_directory(tmp_path: Path, monkeypatch):
    project_dir = tmp_path / "project"
    project_dir.mkdir()
    project = SimpleNamespace(canonical_path=str(project_dir))
    source = project_dir / ".hyperagent" / "authoring" / "capability-builder" / "meeting-helper"
    source.mkdir(parents=True)
    (source / "AGENT.md").write_text(AGENT_CONTENT, encoding="utf-8")
    monkeypatch.setenv("HYPERAGENT_MODE", "desktop")
    tools = {tool.name: tool for tool in _resource_bundle(project, tmp_path / "state").tools}

    installed = json.loads(tools["install_agent"].invoke({
        "source_type": "directory",
        "source": ".hyperagent/authoring/capability-builder/meeting-helper",
    }))

    assert installed["agent"]["name"] == "meeting-helper"
    assert installed["agent"]["scope"] == "project"


@pytest.mark.parametrize("mode", ["desktop", "web"])
def test_install_skill_git_requires_explicit_same_name_replacement(tmp_path: Path, monkeypatch, mode):
    monkeypatch.setenv("HYPERAGENT_MODE", mode)
    repository = tmp_path / "repository"
    repository.mkdir()
    content = "---\nname: git-skill\ndescription: Imported Skill\n---\n\nNew instructions.\n"
    (repository / "SKILL.md").write_text(content, encoding="utf-8")
    (repository / "resource.txt").write_text("new resource", encoding="utf-8")
    for args in (
        ("init", "-b", "main"), ("add", "."),
        ("-c", "user.name=Test", "-c", "user.email=test@example.invalid", "commit", "-m", "Skill package"),
    ):
        subprocess.run(
            ["git", "-C", str(repository), *args], check=True, capture_output=True,
            env=_git_test_env_without_config_overrides(),
        )
    remote = "https://github.com/example/skills.git"
    monkeypatch.setenv("GIT_CONFIG_COUNT", "1")
    monkeypatch.setenv("GIT_CONFIG_KEY_0", f"url.{repository.as_uri()}.insteadOf")
    monkeypatch.setenv("GIT_CONFIG_VALUE_0", remote)
    project_path = tmp_path / "project"
    project_path.mkdir()
    project = SimpleNamespace(canonical_path=str(project_path))
    tools = {tool.name: tool for tool in _resource_bundle(project, tmp_path / "state").tools}
    params = {"source_type": "github", "source": remote, "ref": "main"}
    tools["install_skill"].invoke(params)
    installed = project_path / ".hyperagent" / "skills" / "git-skill"
    with pytest.raises(ValueError, match="already exists"):
        tools["install_skill"].invoke(params)
    (installed / "obsolete.txt").write_text("old resource", encoding="utf-8")
    (installed / "resource.txt").write_text("old resource", encoding="utf-8")
    tools["install_skill"].invoke({**params, "replace_existing": True})
    assert (installed / "SKILL.md").read_text(encoding="utf-8") == content
    assert (installed / "resource.txt").read_text(encoding="utf-8") == "new resource"
    assert not (installed / "obsolete.txt").exists()
