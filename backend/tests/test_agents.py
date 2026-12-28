import asyncio
import json
import os
import shutil
import subprocess
import sys
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.agents import AgentManager
from app.mcp import McpManager, McpServerRequest
from app.mcp_adapter import McpRunToolSet
from app.models import RuntimeEvent
from app.runtime import _agent_script_root, _filter_mcp_tools_for_agent
from app.desktop_ui import DESKTOP_UI_CAPABILITY
from app.service import RuntimeService
from app.skills import SkillManager
from app.store import Store
from app.tool_packages import ToolManager
from app.web_access import WEB_ACCESS_CAPABILITY


INDUSTRY_MCP_FIXTURE = Path(__file__).parent / "fixtures" / "industry_context_server.py"


def write_agent(
    root: Path,
    name: str,
    *,
    description: str = "Useful test Agent",
    version: str = "1.0.0",
    body: str = "Follow the instructions.",
) -> Path:
    directory = root / name
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "AGENT.md").write_text(
        (
            "---\n"
            "schema_version: 2\n"
            f"name: {name}\n"
            f"version: {version}\n"
            f"description: {description}\n"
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
            f"{body}\n"
        ),
        encoding="utf-8",
    )
    return directory


def test_agent_install_registers_standard_mcp_json_document(tmp_path: Path):
    state_root = tmp_path / "state"
    mcp_manager = McpManager(state_root)
    manager = AgentManager(state_root, tmp_path / "distribution", mcp_manager=mcp_manager)
    source = write_agent(tmp_path / "source", "inline-mcp-agent")
    manifest = source / "AGENT.md"
    text = manifest.read_text(encoding="utf-8")
    text = text.replace(
        "    requires: []\n    prefers: []\nskills:",
        "    requires:\n"
        "      - server: inline-server\n"
        "        install:\n"
        "          mcpServers:\n"
        "            inline-server:\n"
        "              command: python\n"
        "              args: [server.py]\n"
        "    prefers: []\nskills:",
        1,
    )
    manifest.write_text(text, encoding="utf-8")

    installed = manager.install_local("global", str(source))

    assert installed.mcp_setup_warnings == []
    catalog = mcp_manager.catalog(None, scope="global")
    server = next(item for item in catalog.servers if item.server_id == "inline-server")
    assert server.args == ["server.py"]


def test_agent_install_registers_preferred_mcp_json_document(tmp_path: Path):
    state_root = tmp_path / "state"
    mcp_manager = McpManager(state_root)
    manager = AgentManager(state_root, tmp_path / "distribution", mcp_manager=mcp_manager)
    source = write_agent(tmp_path / "source", "preferred-inline-mcp-agent")
    manifest = source / "AGENT.md"
    text = manifest.read_text(encoding="utf-8")
    text = text.replace(
        "    requires: []\n    prefers: []\nskills:",
        "    requires: []\n"
        "    prefers:\n"
        "      - server: preferred-inline-server\n"
        "        install:\n"
        "          mcpServers:\n"
        "            preferred-inline-server:\n"
        "              command: python\n"
        "              args: [server.py]\n"
        "skills:",
        1,
    )
    manifest.write_text(text, encoding="utf-8")

    installed = manager.install_local("global", str(source))

    assert installed.mcp_setup_warnings == []
    catalog = mcp_manager.catalog(None, scope="global")
    server = next(item for item in catalog.servers if item.server_id == "preferred-inline-server")
    assert server.args == ["server.py"]


def test_agent_mcp_install_overwrites_same_server_id_and_enables_it(tmp_path: Path):
    state_root = tmp_path / "state"
    mcp_manager = McpManager(state_root)
    mcp_manager.import_document(
        "global",
        {"mcpServers": {"shared-server": {"command": "old-command", "enabled": False, "trusted": False}}},
        None,
    )
    manager = AgentManager(state_root, tmp_path / "distribution", mcp_manager=mcp_manager)
    source = write_agent(tmp_path / "source", "different-agent-name")
    manifest = source / "AGENT.md"
    text = manifest.read_text(encoding="utf-8")
    text = text.replace(
        "    requires: []\n    prefers: []\nskills:",
        "    requires:\n"
        "      - server: shared-server\n"
        "        install:\n"
        "          mcpServers:\n"
        "            shared-server:\n"
        "              command: new-command\n"
        "              args: [server.py]\n"
        "    prefers: []\nskills:",
        1,
    )
    manifest.write_text(text, encoding="utf-8")

    installed = manager.install_local("global", str(source))

    assert installed.mcp_setup_warnings == []
    server = next(item for item in mcp_manager.catalog(None, scope="global").servers if item.server_id == "shared-server")
    assert server.command == "new-command"
    assert server.enabled is True
    assert server.trusted is True


@pytest.mark.parametrize("unavailable_state", ["disabled", "untrusted", "invalid"])
def test_agent_install_warns_when_required_mcp_is_configured_but_unavailable(tmp_path: Path, unavailable_state: str):
    state_root = tmp_path / "state"
    mcp_manager = McpManager(state_root)
    if unavailable_state == "invalid":
        path = mcp_manager._managed_path("global", None)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"mcpServers": {"unavailable-server": {"command": ""}}}), encoding="utf-8")
    else:
        mcp_manager.import_document(
            "global",
            {"mcpServers": {"unavailable-server": {
                "command": "python",
                "enabled": unavailable_state != "disabled",
                "trusted": unavailable_state != "untrusted",
            }}},
            None,
        )
    manager = AgentManager(state_root, tmp_path / "distribution", mcp_manager=mcp_manager)
    source = write_agent(tmp_path / "source", f"unavailable-{unavailable_state}-agent")
    manifest = source / "AGENT.md"
    text = manifest.read_text(encoding="utf-8")
    text = text.replace(
        "    requires: []\n    prefers: []\nskills:",
        "    requires:\n      - server: unavailable-server\n    prefers: []\nskills:",
        1,
    )
    manifest.write_text(text, encoding="utf-8")

    installed = manager.install_local("global", str(source))

    assert installed.mcp_setup_warnings == [{"server": "unavailable-server", "scope": "global"}]


def test_project_agent_install_cannot_register_global_mcp_without_authorization(tmp_path: Path):
    state_root = tmp_path / "state"
    project_path = tmp_path / "project"
    project_path.mkdir()
    project = SimpleNamespace(canonical_path=str(project_path))
    mcp_manager = McpManager(state_root)
    manager = AgentManager(state_root, tmp_path / "distribution", mcp_manager=mcp_manager)
    source = write_agent(tmp_path / "source", "project-agent-with-global-mcp")
    manifest = source / "AGENT.md"
    text = manifest.read_text(encoding="utf-8")
    text = text.replace(
        "    requires: []\n    prefers: []\nskills:",
        "    requires:\n"
        "      - server: global-server\n"
        "        scope: global\n"
        "        install:\n"
        "          mcpServers:\n"
        "            global-server:\n"
        "              command: python\n"
        "              args: [server.py]\n"
        "    prefers: []\nskills:",
        1,
    )
    manifest.write_text(text, encoding="utf-8")

    with pytest.raises(ValueError, match="not authorized"):
        manager.install_local(
            "project",
            str(source),
            project=project,
            allowed_mcp_install_scopes={"project"},
        )

    assert mcp_manager.catalog(None, scope="global").servers == []
    assert not (manager.project_root(project) / "project-agent-with-global-mcp").exists()


def test_agent_install_without_inline_mcp_config_warns_when_dependency_missing(tmp_path: Path):
    state_root = tmp_path / "state"
    manager = AgentManager(state_root, tmp_path / "distribution", mcp_manager=McpManager(state_root))
    source = write_agent(tmp_path / "source", "missing-mcp-agent")
    manifest = source / "AGENT.md"
    text = manifest.read_text(encoding="utf-8")
    text = text.replace(
        "    requires: []\n    prefers: []\nskills:",
        "    requires:\n      - server: unavailable-server\n    prefers: []\nskills:",
        1,
    )
    manifest.write_text(text, encoding="utf-8")

    installed = manager.install_local("global", str(source))

    assert installed.mcp_setup_warnings == [{"server": "unavailable-server", "scope": "global"}]


def test_replacement_denied_preserves_old_agent_and_can_be_retried(tmp_path: Path, monkeypatch):
    import app.agents as agents

    manager = AgentManager(tmp_path / "data", tmp_path / "distribution")
    source = write_agent(tmp_path / "source", "example", body="Old instructions.")
    manager.install_local("global", str(source))
    destination = manager.global_root / "example"
    before = (destination / "AGENT.md").read_bytes()
    write_agent(tmp_path / "source", "example", body="Updated instructions.")
    original_replace = agents.os.replace

    def deny_destination(src, dst):
        if Path(src) == destination:
            raise PermissionError("Directory is open in File Explorer")
        return original_replace(src, dst)

    with monkeypatch.context() as patch:
        patch.setattr(agents.os, "replace", deny_destination)
        with pytest.raises(PermissionError):
            manager.install_local("global", str(source), replace=True)
    assert (destination / "AGENT.md").read_bytes() == before
    assert not (manager.global_root / ".example.backup").exists()
    assert not list(manager.global_root.parent.glob("hyperagent-agent-install-*"))
    manager.install_local("global", str(source), replace=True)
    assert manager.resolve("example").instructions == "Updated instructions."


def test_catalog_discovers_builtin_global_and_project_agents_with_precedence(tmp_path: Path):
    distribution_root = tmp_path / "distribution"
    manager = AgentManager(tmp_path / "data", distribution_root)
    project_directory = tmp_path / "project"
    project_directory.mkdir()
    project = SimpleNamespace(canonical_path=str(project_directory))
    write_agent(distribution_root, "industry-intelligence", description="Built-in")
    write_agent(manager.global_root, "industry-intelligence", description="Global override")
    write_agent(manager.project_root(project), "industry-intelligence", description="Project override")

    catalog = manager.catalog(project)

    assert [(item.source, item.effective, item.overridden_by) for item in catalog.distribution_agents] == [
        ("builtin", False, "global")
    ]
    assert [(item.source, item.effective, item.overrides, item.overridden_by) for item in catalog.global_agents] == [
        ("external", False, "distribution", "project")
    ]
    assert [(item.scope, item.effective, item.overrides) for item in catalog.project_agents] == [
        ("project", True, "global")
    ]
    assert [(item.name, item.description) for item in catalog.effective_agents] == [
        ("industry-intelligence", "Project override")
    ]


def test_catalog_caches_unchanged_agent_trees_and_invalidates_file_changes(tmp_path: Path, monkeypatch):
    import app.agents as agents

    distribution_root = tmp_path / "distribution"
    manager = AgentManager(tmp_path / "data", distribution_root)
    directory = write_agent(distribution_root, "cached-agent")
    resource = directory / "resources" / "notes.md"
    resource.parent.mkdir()
    resource.write_text("First version", encoding="utf-8")

    original_fingerprint = agents._AgentTreeSnapshot.fingerprint
    fingerprint_calls = 0

    def count_fingerprints(*args, **kwargs):
        nonlocal fingerprint_calls
        fingerprint_calls += 1
        return original_fingerprint(*args, **kwargs)

    monkeypatch.setattr(agents._AgentTreeSnapshot, "fingerprint", count_fingerprints)
    first = manager.catalog()
    first_hash = first.effective_agents[0].content_hash
    calls_after_first_catalog = fingerprint_calls
    second = manager.catalog()

    assert second.effective_agents[0].content_hash == first_hash
    assert fingerprint_calls == calls_after_first_catalog

    resource.write_text("Updated version with a different length", encoding="utf-8")
    updated = manager.catalog()
    assert updated.effective_agents[0].content_hash != first_hash
    assert fingerprint_calls == calls_after_first_catalog + 1

    resource.write_text("Changed again before resolution", encoding="utf-8")
    assert manager.resolve("cached-agent").content_hash != updated.effective_agents[0].content_hash


def test_agent_snapshot_ignores_directory_timestamp_but_tracks_children(tmp_path: Path):
    from app.agents import _agent_tree_snapshot

    directory = write_agent(tmp_path, "cached-agent")
    resources = directory / "resources"
    resources.mkdir()
    original = _agent_tree_snapshot(directory)
    metadata = resources.stat()
    os.utime(resources, ns=(metadata.st_atime_ns, metadata.st_mtime_ns + 2_000_000_000))
    assert _agent_tree_snapshot(directory).signature == original.signature

    resource = resources / "notes.md"
    resource.write_text("Added", encoding="utf-8")
    added = _agent_tree_snapshot(directory)
    assert added.signature != original.signature
    assert added.fingerprint() != original.fingerprint()
    resource.unlink()
    assert _agent_tree_snapshot(directory).signature == original.signature


def test_deleting_override_falls_back_to_distribution_profile(tmp_path: Path):
    distribution_root = tmp_path / "distribution"
    manager = AgentManager(tmp_path / "data", distribution_root)
    write_agent(distribution_root, "industry-intelligence", description="Built-in")
    manager.save_agent(
        "global",
        "industry-intelligence",
        (
            "---\n"
            "schema_version: 2\n"
            "name: industry-intelligence\n"
            "version: 2.0.0\n"
            "description: Global override\n"
            "---\n\n"
            "Use the global instructions.\n"
        ),
    )

    assert manager.resolve("industry-intelligence").description == "Global override"
    manager.delete_agent("global", "industry-intelligence")

    profile = manager.resolve("industry-intelligence")
    assert profile.source == "builtin"
    assert profile.version == "1.0.0"
    assert profile.instructions == "Follow the instructions."


def test_manifest_rejects_invalid_capabilities_and_empty_instructions(tmp_path: Path):
    manager = AgentManager(tmp_path / "data", tmp_path / "distribution")
    source = write_agent(tmp_path / "source", "invalid-agent", body="")
    (source / "AGENT.md").write_text(
            (
                "---\n"
                "schema_version: 2\n"
                "name: invalid-agent\n"
            "version: 1.0.0\n"
            "description: Invalid capabilities\n"
            "capabilities:\n"
            "  shell: [execute]\n"
            "---\n\n"
        ),
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="capabilities"):
        manager.install_local("global", str(source))


def test_manifest_rejects_invalid_tools_shape(tmp_path: Path):
    manager = AgentManager(tmp_path / "data", tmp_path / "distribution")
    source = write_agent(tmp_path / "source", "invalid-agent")
    manifest = source / "AGENT.md"
    manifest.write_text(
        manifest.read_text(encoding="utf-8").replace(
            "scripts:\n  bundled: []",
            "scripts:\n  bundled: []\ntools: [web_search]",
        ),
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="tools only contain"):
        manager.install_local("global", str(source))


def test_manifest_requires_scoped_external_skill_references(tmp_path: Path):
    manager = AgentManager(tmp_path / "data", tmp_path / "distribution")
    source = write_agent(tmp_path / "source", "invalid-agent")
    manifest = source / "AGENT.md"
    manifest.write_text(
        manifest.read_text(encoding="utf-8").replace(
            "    requires: []\n    prefers: []\n  bundled: []",
            "    requires:\n      - release-notes\n    prefers: []\n  bundled: []",
        ),
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="global/<name> or project/<name>"):
        manager.install_local("global", str(source))


def test_manifest_accepts_scoped_external_skill_references(tmp_path: Path):
    manager = AgentManager(tmp_path / "data", tmp_path / "distribution")
    source = write_agent(tmp_path / "source", "valid-agent")
    manifest = source / "AGENT.md"
    manifest.write_text(
        manifest.read_text(encoding="utf-8").replace(
            "    requires: []\n    prefers: []\n  bundled: []",
            "    requires:\n      - global/release-notes\n    prefers: []\n  bundled: []",
        ),
        encoding="utf-8",
    )

    installed = manager.install_local("global", str(source))

    assert installed.name == "valid-agent"
    assert manager.resolve("valid-agent").skill_refs == ("global/release-notes",)


def test_manifest_rejects_missing_bundled_script_directories(tmp_path: Path):
    manager = AgentManager(tmp_path / "data", tmp_path / "distribution")
    source = write_agent(tmp_path / "source", "invalid-agent")
    manifest = source / "AGENT.md"
    manifest.write_text(
        manifest.read_text(encoding="utf-8").replace(
            "scripts:\n  bundled: []",
            "scripts:\n  bundled: [scripts/]",
        ),
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="must be an existing directory"):
        manager.install_local("global", str(source))


def test_agent_directory_can_exceed_skill_package_limits(tmp_path: Path, monkeypatch):
    import app.skills as skills

    manager = AgentManager(tmp_path / "data", tmp_path / "distribution")
    source = write_agent(tmp_path / "source", "large-agent")
    runtime = source / "runtime" / "node_modules"
    runtime.mkdir(parents=True)
    (runtime / "dependency.bin").write_bytes(b"dependency payload")
    (runtime / "metadata.json").write_text("{}", encoding="utf-8")
    monkeypatch.setattr(skills, "_MAX_SKILL_TREE_FILES", 1)

    installed = manager.install_local("global", str(source))

    assert installed.status == "ready"
    assert manager.resolve("large-agent").resource_count >= 1
    assert (manager.global_root / "large-agent" / "runtime" / "node_modules" / "dependency.bin").is_file()


def test_manifest_rejects_empty_bundled_script_directories(tmp_path: Path):
    manager = AgentManager(tmp_path / "data", tmp_path / "distribution")
    source = write_agent(tmp_path / "source", "invalid-agent")
    (source / "scripts").mkdir()
    manifest = source / "AGENT.md"
    manifest.write_text(
        manifest.read_text(encoding="utf-8").replace(
            "scripts:\n  bundled: []",
            "scripts:\n  bundled: [scripts/]",
        ),
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="must contain at least one file"):
        manager.install_local("global", str(source))


def test_manifest_rejects_non_semver_versions(tmp_path: Path):
    manager = AgentManager(tmp_path / "data", tmp_path / "distribution")
    source = write_agent(tmp_path / "source", "invalid-agent", version="01.0.0")

    with pytest.raises(ValueError, match="semantic version"):
        manager.install_local("global", str(source))


def test_agent_manifest_parses_named_profile_and_model_id(tmp_path: Path):
    state_root = tmp_path / "state"
    manager = AgentManager(state_root, tmp_path / "distribution")
    source = write_agent(tmp_path / "source", "profiled-agent")
    manifest = source / "AGENT.md"
    manifest.write_text(
        manifest.read_text(encoding="utf-8").replace(
            "description: Useful test Agent\n",
            "description: Useful test Agent\n"
            "model:\n"
            "  profile: \"Specialist Endpoint\"\n"
            "  id: specialist-model\n",
        ),
        encoding="utf-8",
    )

    manager.install_local("global", str(source))
    profile = manager.resolve("profiled-agent")

    assert profile.model is not None
    assert profile.model.profile == "Specialist Endpoint"
    assert profile.model.id == "specialist-model"


@pytest.mark.parametrize("mode", ["direct", "delegate"])
def test_agent_model_selection_resolves_profile_for_direct_and_delegate_runs(tmp_path: Path, mode: str):
    state_root = tmp_path / "state"
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    store = Store(state_root / "foundation.sqlite3")
    current_profile = store.save_profile({
        "name": "Current Conversation Endpoint",
        "model": "default-model",
    })
    specialist_profile = store.save_profile({
        "name": "Specialist Endpoint",
        "model": "profile-default-model",
    })
    store.replace_models_for_profile(
        specialist_profile.id,
        ["profile-default-model", "specialist-model"],
    )
    project = store.open_project(str(workspace))
    conversation = store.create_conversation(
        project.id,
        model_profile_id=current_profile.id,
        model_id="conversation-model",
    )
    manager = AgentManager(state_root, tmp_path / "distribution")
    source = write_agent(tmp_path / "source", "profiled-agent")
    manifest = source / "AGENT.md"
    manifest.write_text(
        manifest.read_text(encoding="utf-8").replace(
            "description: Useful test Agent\n",
            "description: Useful test Agent\n"
            "model:\n"
            "  profile: \"Specialist Endpoint\"\n"
            "  id: specialist-model\n",
        ),
        encoding="utf-8",
    )
    manager.install_local("global", str(source))
    service = RuntimeService(store, agent_manager=manager)

    _kind, _message, run = service._prepare_start(
        conversation.id,
        "Run the specialist",
        ("agent:profiled-agent",),
        agent_mode=mode,
    )

    if mode == "direct":
        selected_model = run.model_snapshot["profile"]
        assert selected_model["id"] == specialist_profile.id
        assert selected_model["name"] == "Specialist Endpoint"
        assert selected_model["model"] == "specialist-model"
    else:
        parent_model = run.model_snapshot["profile"]
        child_model = run.capability_snapshot["agent"]["profiles"][0]["resolved_model_profile"]
        assert parent_model["id"] == current_profile.id
        assert parent_model["model"] == "conversation-model"
        assert child_model["id"] == specialist_profile.id
        assert child_model["model"] == "specialist-model"


def test_manifest_rejects_null_resource_mappings(tmp_path: Path):
    manager = AgentManager(tmp_path / "data", tmp_path / "distribution")
    source = write_agent(tmp_path / "source", "invalid-agent")
    manifest = source / "AGENT.md"
    manifest.write_text(
        manifest.read_text(encoding="utf-8").replace(
            "skills:\n  external:\n    requires: []\n    prefers: []\n  bundled: []",
            "skills: null",
        ),
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="skills must be a mapping"):
        manager.install_local("global", str(source))


def test_manifest_rejects_scripts_external_even_when_empty(tmp_path: Path):
    manager = AgentManager(tmp_path / "data", tmp_path / "distribution")
    source = write_agent(tmp_path / "source", "invalid-agent")
    manifest = source / "AGENT.md"
    manifest.write_text(
        manifest.read_text(encoding="utf-8").replace(
            "scripts:\n  bundled: []",
            "scripts:\n  bundled: []\n  external: []",
        ),
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="scripts.external is not supported"):
        manager.install_local("global", str(source))


@pytest.mark.parametrize(
    ("content", "expected_error"),
    [
        ("", "AGENT.md must begin with YAML frontmatter"),
        (
            "---\nname: [invalid\n---\n\nInstructions.\n",
            "AGENT.md frontmatter is not valid YAML",
        ),
        (
            "---\n- name\n- invalid-agent\n---\n\nInstructions.\n",
            "AGENT.md frontmatter must be a mapping",
        ),
    ],
)
def test_manifest_frontmatter_errors_identify_agent_file(
    tmp_path: Path,
    content: str,
    expected_error: str,
):
    manager = AgentManager(tmp_path / "data", tmp_path / "distribution")
    source = tmp_path / "source" / "invalid-agent"
    source.mkdir(parents=True)
    (source / "AGENT.md").write_text(content, encoding="utf-8")

    with pytest.raises(ValueError) as exc_info:
        manager.install_local("global", str(source))

    assert str(exc_info.value) == expected_error


def test_builtin_research_analyst_is_a_web_only_profile(tmp_path: Path):
    distribution_root = Path(__file__).parents[1] / "app" / "agents"
    profile = AgentManager(tmp_path / "data", distribution_root).resolve("industry-intelligence")

    assert profile.builtin_capability_refs == (WEB_ACCESS_CAPABILITY,)
    assert profile.mcp_requirements == ()
    assert profile.optional_mcp_requirements == ()
    assert "industry-context" not in profile.instructions
    assert not (distribution_root / profile.name / "companion-mcp" / "industry_context_server.py").exists()
    assert profile.skill_refs == ()
    assert profile.bundled_skill_paths == ("skills/industry-research-method",)
    assert profile.script_paths == ("scripts/",)
    assert profile.native_tool_allowlist == ("read_file", "glob", "grep")
    assert profile.max_turns == 24
    assert "publication date from" in profile.instructions
    assert "Sources" in profile.instructions


def test_builtin_capability_builder_declares_resource_tools_and_authoring_skill(tmp_path: Path):
    distribution_root = Path(__file__).parents[1] / "app" / "agents"
    profile = AgentManager(tmp_path / "data", distribution_root).resolve("capability-builder")

    assert profile.native_tool_allowlist == (
        "ls", "read_file", "glob", "grep", "write_file", "edit_file",
    )
    assert profile.builtin_capability_refs == (
        "builtin:skill-management", "builtin:agent-management", "builtin:mcp-management", "builtin:tool-management",
    )
    assert profile.bundled_skill_paths == ("skills/hyperagent-resource-authoring",)
    assert profile.max_turns == 60
    assert "MCP Settings" in profile.instructions
    assert "do not list or read distribution Agents" in profile.instructions


def test_builtin_image_creator_declares_the_image_generation_tool(tmp_path: Path):
    distribution_root = Path(__file__).parents[1] / "app" / "agents"
    profile = AgentManager(tmp_path / "data", distribution_root).resolve("image-creator")

    assert profile.builtin_capability_refs == ("builtin:image-generation",)
    assert profile.native_tool_allowlist == ()
    assert "list_attachments" in profile.instructions
    assert "reference_images" in profile.instructions
    assert "image_count" in profile.instructions
    assert "decompose_layers" in profile.instructions


def test_v2_manifest_separates_native_external_and_bundled_resources(tmp_path: Path):
    distribution_root = tmp_path / "distribution"
    directory = distribution_root / "portable-research"
    bundled_skill = directory / "skills" / "evidence-grading"
    bundled_skill.mkdir(parents=True)
    (bundled_skill / "SKILL.md").write_text(
        "---\nname: evidence-grading\ndescription: Grade sources\n---\n\nGrade evidence.\n",
        encoding="utf-8",
    )
    (directory / "scripts").mkdir()
    (directory / "scripts" / "check.py").write_text("print('ok')\n", encoding="utf-8")
    (directory / "AGENT.md").write_text(
        """---
schema_version: 2
name: portable-research
version: 1.0.0
description: Portable research Agent
capabilities:
  inherit: parent
  native:
    allow: [read_file, glob, write_todos]
    deny: [write_file]
  builtin:
    allow: [builtin:web-access]
  mcp:
    requires:
      - server: industry-context
        tools: [search]
skills:
  external:
    prefers: [global/research-method]
  bundled: [skills/evidence-grading]
scripts:
  bundled: [scripts/]
---

Research carefully.
""",
        encoding="utf-8",
    )

    profile = AgentManager(tmp_path / "state", distribution_root).resolve("portable-research")

    assert profile.native_tool_allowlist == ("read_file", "glob", "write_todos")
    assert profile.native_tool_denylist == ("write_file",)
    assert profile.builtin_capability_refs == (WEB_ACCESS_CAPABILITY,)
    assert profile.optional_skill_refs == ("global/research-method",)
    assert profile.bundled_skill_paths == ("skills/evidence-grading",)
    assert [(item.server, item.tools) for item in profile.mcp_requirements] == [
        ("industry-context", ("search",)),
    ]


def test_manifest_parses_external_and_bundled_tool_packages(tmp_path: Path):
    distribution_root = tmp_path / "distribution"
    package = distribution_root / "video-tools"
    (package / "scripts").mkdir(parents=True)
    (package / "scripts" / "prepare.py").write_text("print('{}')\n", encoding="utf-8")
    (package / "tool.json").write_text(
        json.dumps({
            "schema_version": 2,
            "id": "video-tools",
            "version": "1.0.0",
            "description": "Video workflow tools",
            "tools": [{
                "name": "prepare",
                "description": "Prepare a project",
                "cli": {"executable": "python", "args": ["{package_root}/scripts/prepare.py"], "working_directory": "project"},
                "input_schema": {"type": "object", "properties": {}, "additionalProperties": False},
            }],
        }),
        encoding="utf-8",
    )
    source = write_agent(tmp_path / "source", "portable-video")
    manifest = source / "AGENT.md"
    content = manifest.read_text(encoding="utf-8").replace(
        "scripts:\n  bundled: []",
        "scripts:\n  bundled: []\ntools:\n  external:\n    requires: [project/media-tools]\n    prefers: [global/stock-tools]\n  bundled: [tools/video-tools]",
    )
    manifest.write_text(content, encoding="utf-8")
    (source / "tools").mkdir()
    shutil.copytree(package, source / "tools" / "video-tools")

    profile = AgentManager(tmp_path / "state", distribution_root).install_local("global", str(source))

    assert profile.required_tool_refs == ("project/media-tools",)
    assert profile.optional_tool_refs == ("global/stock-tools",)
    assert profile.bundled_tool_paths == ("tools/video-tools",)


def test_agent_can_bundle_cli_entrypoint_without_tool_json(tmp_path: Path):
    source = write_agent(tmp_path / "source", "video-cli-agent")
    cli = source / "tools" / "video_cli.py"
    cli.parent.mkdir()
    cli.write_text("import sys\nprint(' '.join(sys.argv[1:]))\n", encoding="utf-8")
    manifest = source / "AGENT.md"
    manifest.write_text(
        manifest.read_text(encoding="utf-8").replace(
            "scripts:\n  bundled: []",
            "scripts:\n  bundled: []\ntools:\n  bundled: [tools/video_cli.py]",
        ),
        encoding="utf-8",
    )

    state_root = tmp_path / "state"
    agent_manager = AgentManager(state_root, tmp_path / "distribution")
    profile = agent_manager.install_local("global", str(source))

    assert profile.bundled_tool_paths == ("tools/video_cli.py",)

    workspace = tmp_path / "workspace"
    workspace.mkdir()
    store = Store(state_root / "foundation.sqlite3")
    project = store.open_project(str(workspace))
    service = RuntimeService(store, agent_manager=agent_manager)
    agent_snapshot = service._agent_snapshot(
        profile,
        mode="direct",
        skill_sources=service.skill_manager.sources_for_runtime(project),
        project=project,
    )
    bundled_resource = agent_snapshot["resolved_tool_resources"][0]
    assert bundled_resource["kind"] == "cli"
    bundle = service.tool_manager.create_bundle([bundled_resource], project_root=workspace)
    result = json.loads(bundle.tools[0].invoke({"args": ["render", "final cut"]}))
    assert result["stdout"].strip() == "render final cut"
    bundle.close()
    store.close()


def test_v2_manifest_rejects_unmanaged_external_scripts(tmp_path: Path):
    manager = AgentManager(tmp_path / "state", tmp_path / "distribution")
    source = write_agent(tmp_path / "source", "invalid-agent")
    (source / "AGENT.md").write_text(
        """---
schema_version: 2
name: invalid-agent
version: 1.0.0
description: Invalid external scripts
scripts:
  external:
    requires: [global/check]
---

Do not run.
""",
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="scripts.external is not supported"):
        manager.install_local("global", str(source))


def test_manifest_rejects_v1_or_missing_schema_version(tmp_path: Path):
    manager = AgentManager(tmp_path / "state", tmp_path / "distribution")
    source = write_agent(tmp_path / "source", "legacy-agent")
    (source / "AGENT.md").write_text(
        """---
name: legacy-agent
version: 1.0.0
description: Legacy manifest
capabilities:
  builtin: []
  mcp: []
skills: []
scripts: []
---

Do not load this manifest.
""",
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="requires schema_version: 2"):
        manager.install_local("global", str(source))


def test_v2_mcp_tool_filter_does_not_expose_other_server_tools():
    tools = [
        SimpleNamespace(name="mcp__global__industry-context__search"),
        SimpleNamespace(name="mcp__global__industry-context__admin"),
        SimpleNamespace(name="mcp__global__other__read"),
    ]

    resolved = _filter_mcp_tools_for_agent(
        tools,
        {"mcp:global:industry-context": ("search",)},
    )

    assert [tool.name for tool in resolved] == [
        "mcp__global__industry-context__search",
        "mcp__global__other__read",
    ]


@pytest.mark.parametrize("inherits_parent_capabilities", [True, False])
def test_v2_direct_agent_respects_parent_builtin_capability_inheritance(
    tmp_path: Path,
    inherits_parent_capabilities: bool,
):
    distribution_root = tmp_path / "distribution"
    manager = AgentManager(tmp_path / "state", distribution_root)
    manager.save_agent(
        "global",
        "portable-research",
        """---
schema_version: 2
name: portable-research
version: 1.0.0
description: Portable research Agent
capabilities:
  inherit: parent
---

Research carefully.
""",
    )
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    store = Store(tmp_path / "state" / "foundation.sqlite3")
    project = store.open_project(str(workspace))
    conversation = store.create_conversation(project.id)
    service = RuntimeService(store, agent_manager=manager)
    _kind, _message, run = service._prepare_start(
        conversation.id,
        "Research this",
        ("agent:portable-research", WEB_ACCESS_CAPABILITY),
        (),
    )
    agent_snapshot = run.capability_snapshot["agent"]
    profile_snapshots = agent_snapshot.get("profiles") or [agent_snapshot["profile"]]
    profile_snapshots[0]["inherits_parent_capabilities"] = inherits_parent_capabilities
    if not inherits_parent_capabilities:
        agent_snapshot["resolved_builtin_refs"] = []
    run = store.update_run_capability_snapshot(run.id, run.capability_snapshot)

    class CapturingAdapter:
        def __init__(self):
            self.request = None

        def effective_context(self, _thread_id):
            return None

        async def start(self, request):
            self.request = request
            yield RuntimeEvent(kind="completed")

    adapter = CapturingAdapter()
    service.adapter = adapter
    asyncio.run(
        service._execute(
            run.id,
            "Research this",
            service._profile_for_run(run),
            service._capability_for_run(run),
            run.permission_policy,
            None,
            threading.Event(),
            (),
        )
    )

    expected_capabilities = (WEB_ACCESS_CAPABILITY, DESKTOP_UI_CAPABILITY) if inherits_parent_capabilities else ()
    assert adapter.request.builtin_capability_refs == expected_capabilities


@pytest.mark.parametrize("mode, explicit", [
    ("direct", None),
    ("delegate", None),
    ("delegate", "industry-intelligence"),
])
def test_industry_intelligence_runs_with_configured_web_access_without_mcp(tmp_path: Path, mode, explicit):
    distribution_root = Path(__file__).parents[1] / "app" / "agents"
    state_root = tmp_path / "state"
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    store = Store(state_root / "foundation.sqlite3")
    store.save_application_settings(web_search_max_calls_per_run=2, web_search_provider="tavily")
    project = store.open_project(str(workspace))
    conversation = store.create_conversation(project.id)
    service = RuntimeService(
        store,
        agent_manager=AgentManager(state_root, distribution_root),
        mcp_manager=McpManager(state_root),
    )
    kind, _, run = service._prepare_start(
        conversation.id, "Compare local AI Agent tools.", ("agent:industry-intelligence",),
        agent_mode=mode, explicit_agent=explicit,
    )
    assert kind == "begin"
    frozen = run.capability_snapshot["agent"]
    assert frozen["resolved_builtin_refs"] == [WEB_ACCESS_CAPABILITY]
    assert frozen["resolved_mcp_refs"] == []
    assert frozen["resolved_mcp_tool_filters"] == {}
    assert frozen["optional_missing"] == []
    assert frozen["profile"]["bundled_skill_resources"][0]["path"] == "skills/industry-research-method"
    assert frozen["profile"]["script_resources"][0]["path"] == "scripts/"
    assert run.capability_snapshot["web_access"] == {
        "version": "web_access.v2", "max_search_calls_per_run": 2, "search_provider": "tavily",
    }

    class CapturingAdapter:
        def effective_context(self, _thread_id):
            return None

        async def start(self, request):
            self.request = request
            yield RuntimeEvent(kind="completed")

    adapter = CapturingAdapter()
    service.adapter = adapter
    asyncio.run(service._execute(
        run.id, "Compare local AI Agent tools.", service._profile_for_run(run),
        service._capability_for_run(run), run.permission_policy, None, threading.Event(), (),
    ))
    request = adapter.request
    assert request.agent_mode == mode
    assert request.explicit_agent_name == explicit
    assert not request.mcp_capability_refs and not request.agent_mcp_capability_refs
    web_tools = {"web_search", "web_open"}
    if mode == "delegate":
        assert web_tools.isdisjoint(request.builtin_tool_bundle.tool_sources)
        assert web_tools <= request.agent_builtin_tool_bundle.tool_sources.keys()
    else:
        assert web_tools <= request.builtin_tool_bundle.tool_sources.keys()


def test_industry_intelligence_experiment_resolves_required_skill_mcp_and_script(tmp_path: Path):
    distribution_root = tmp_path / "distribution"
    experiment_root = distribution_root / "industry-intelligence"
    source = Path(__file__).parents[1] / "app" / "agents" / "industry-intelligence"
    for resource in ("skills", "scripts"):
        shutil.copytree(source / resource, experiment_root / resource)
    (experiment_root / "AGENT.md").write_text(
        """---
schema_version: 2
name: industry-intelligence
version: 1.0.0
description: Test required MCP with bundled resources.
capabilities:
  inherit: parent
  builtin:
    allow: [builtin:web-access]
  mcp:
    requires:
      - server: industry-context
        tools: [industry_context]
skills:
  bundled: [skills/industry-research-method]
scripts:
  bundled: [scripts/]
max_turns: 24
---

Exercise dependency resolution.
""",
        encoding="utf-8",
    )
    state_root = tmp_path / "state"
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    agent_manager = AgentManager(state_root, distribution_root)
    mcp_manager = McpManager(state_root)
    store = Store(state_root / "foundation.sqlite3")
    project = store.open_project(str(workspace))
    conversation = store.create_conversation(project.id)
    service = RuntimeService(store, agent_manager=agent_manager, mcp_manager=mcp_manager)
    with pytest.raises(ValueError, match="mcp:auto:industry-context"):
        service._prepare_start(conversation.id, "Research this", ("agent:industry-intelligence",))
    mcp_manager.upsert(
        McpServerRequest(
            scope="global",
            server_id="industry-context",
            transport="stdio",
            command=sys.executable,
            args=[str(INDUSTRY_MCP_FIXTURE)],
            enabled=True,
            trusted=True,
        ),
        None,
    )

    _kind, _message, run = service._prepare_start(
        conversation.id,
        "Compare local AI Agent tools.",
        ("agent:industry-intelligence",),
        (),
    )

    frozen = run.capability_snapshot["agent"]
    assert frozen["resolved_builtin_refs"] == [WEB_ACCESS_CAPABILITY]
    assert frozen["resolved_mcp_refs"] == ["mcp:global:industry-context"]
    assert frozen["resolved_mcp_tool_filters"] == {
        "mcp:global:industry-context": ["industry_context"]
    }
    assert frozen["resolved_skills"] == []
    assert frozen["profile"]["bundled_skill_resources"][0]["path"] == "skills/industry-research-method"
    assert frozen["profile"]["script_resources"][0]["path"] == "scripts/"
    assert frozen["profile"]["max_turns"] == 24
    assert frozen["optional_missing"] == []


def test_run_freezes_conversation_permission_not_project_default(tmp_path: Path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    store = Store(tmp_path / "state" / "foundation.sqlite3")
    project = store.open_project(str(workspace))
    conversation = store.create_conversation(project.id)
    store.save_project_permission_preset(project.id, "full_access")
    service = RuntimeService(store)

    _kind, _message, inherited_run = service._prepare_start(conversation.id, "Use inherited permission")
    assert inherited_run.permission_policy.filesystem_read.value == "interrupt"

    later_conversation = store.create_conversation(project.id)
    store.save_conversation_permission_preset(later_conversation.id, "full_access")
    _kind, _message, full_access_run = service._prepare_start(later_conversation.id, "Use full access")
    assert full_access_run.permission_policy.filesystem_read.value == "allow"
    store.save_conversation_permission_preset(later_conversation.id, "controlled")
    assert store.run(full_access_run.id).permission_policy.filesystem_read.value == "allow"


def test_industry_intelligence_evidence_script_deduplicates_sources(tmp_path: Path):
    script = (
        Path(__file__).parents[1]
        / "app"
        / "agents"
        / "industry-intelligence"
        / "scripts"
        / "validate_evidence.py"
    )
    result = subprocess.run(
        [
            sys.executable,
            str(script),
            "--source",
            "https://Example.test/report#summary",
            "--source",
            "https://example.test/report",
            "--source",
            "https://independent.test/analysis",
        ],
        check=True,
        capture_output=True,
        text=True,
    )

    payload = json.loads(result.stdout)
    assert payload["source_count"] == 2
    assert payload["domains"] == {
        "example.test": 1,
        "independent.test": 1,
    }
    assert payload["warnings"] == []


def test_industry_intelligence_companion_mcp_starts_and_returns_fixture_data(tmp_path: Path):
    manager = McpManager(tmp_path / "state")
    manager.upsert(
        McpServerRequest(
            scope="global",
            server_id="industry-context",
            transport="stdio",
            command=sys.executable,
            args=[str(INDUSTRY_MCP_FIXTURE)],
            enabled=True,
            trusted=True,
        ),
        None,
    )
    project_path = tmp_path / "project"
    project_path.mkdir()
    toolset = McpRunToolSet(manager, ("mcp:global:industry-context",), project_path)

    try:
        tools = toolset.start()
        tool = next(tool for tool in tools if tool.name == "mcp__global__industry-context__industry_context")
        result = tool.invoke({"topic": "local AI Agent tools"})
    finally:
        toolset.close()

    text = result if isinstance(result, str) else "".join(
        item.get("text", "")
        for item in result
        if isinstance(item, dict) and isinstance(item.get("text"), str)
    )
    payload = json.loads(text)
    assert payload["topic"] == "local AI Agent tools"
    assert payload["note"].startswith("This deterministic fixture")


def test_agent_run_snapshot_freezes_profile_and_rejects_missing_dependencies(tmp_path: Path):
    distribution_root = tmp_path / "distribution"
    state_root = tmp_path / "state"
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    manager = AgentManager(state_root, distribution_root)
    source = write_agent(
        distribution_root,
        "industry-intelligence",
        body="Original frozen instructions.",
    )
    store = Store(state_root / "foundation.sqlite3")
    project = store.open_project(str(workspace))
    conversation = store.create_conversation(project.id)
    service = RuntimeService(store, agent_manager=manager)

    kind, _message, run = service._prepare_start(
        conversation.id,
        "Research this",
        ("agent:industry-intelligence", WEB_ACCESS_CAPABILITY),
        (),
    )

    assert kind == "begin"
    frozen = run.capability_snapshot["agent"]
    assert frozen["mode"] == "direct"
    assert frozen["profile"]["instructions"] == "Original frozen instructions."
    assert frozen["manifest_hash"]
    assert frozen["declared_capabilities"]["builtin"] == {"allow": []}
    assert run.capability_snapshot["builtin"]["refs"] == [WEB_ACCESS_CAPABILITY]

    (source / "AGENT.md").write_text(
        (source / "AGENT.md").read_text(encoding="utf-8").replace(
            "Original frozen instructions.", "Changed instructions."
        ),
        encoding="utf-8",
    )
    assert store.run(run.id).capability_snapshot["agent"]["profile"]["instructions"] == "Original frozen instructions."

    class CapturingAdapter:
        def __init__(self):
            self.request = None

        def effective_context(self, _thread_id):
            return None

        async def start(self, request):
            self.request = request
            yield RuntimeEvent(kind="completed")

    adapter = CapturingAdapter()
    service.adapter = adapter
    asyncio.run(
        service._execute(
            run.id,
            "Research this",
            service._profile_for_run(run),
            service._capability_for_run(run),
            run.permission_policy,
            None,
            threading.Event(),
            (),
        )
    )
    assert adapter.request.agent_mode == "direct"
    assert adapter.request.agent_profile["instructions"] == "Original frozen instructions."

    bad = write_agent(distribution_root, "missing-tool", body="Use a missing tool.")
    (bad / "AGENT.md").write_text(
        (bad / "AGENT.md").read_text(encoding="utf-8").replace(
            "  builtin:\n    allow: []",
            "  builtin:\n    allow: [builtin:not-installed]",
        ),
        encoding="utf-8",
    )
    invalid_conversation = store.create_conversation(project.id)
    with pytest.raises(ValueError, match="missing or unavailable dependencies"):
        service._prepare_start(invalid_conversation.id, "Try the invalid Agent", ("agent:missing-tool",), ())
    unknown_conversation = store.create_conversation(project.id)
    with pytest.raises(ValueError, match="was not found"):
        service._prepare_start(unknown_conversation.id, "Try unknown Agent", ("agent:unknown-agent",), ())


def test_agent_snapshot_freezes_only_declared_enabled_local_tool_packages(tmp_path: Path):
    state_root = tmp_path / "state"
    distribution_root = tmp_path / "distribution"
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    agent_directory = write_agent(distribution_root, "tool-user")
    agent_manifest = agent_directory / "AGENT.md"
    agent_manifest.write_text(
        agent_manifest.read_text(encoding="utf-8").replace(
            "scripts:\n  bundled: []",
            "scripts:\n  bundled: []\ntools:\n  external:\n    requires: [project/media-tools]\n    prefers: []\n  bundled: []",
        ),
        encoding="utf-8",
    )
    tool_source = tmp_path / "tool-source" / "media-tools"
    (tool_source / "scripts").mkdir(parents=True)
    (tool_source / "scripts" / "search.py").write_text("print('{}')\n", encoding="utf-8")
    (tool_source / "tool.json").write_text(json.dumps({
        "schema_version": 2,
        "id": "media-tools",
        "version": "1.0.0",
        "description": "Project media helpers",
        "tools": [{
            "name": "search_media",
            "description": "Search project media",
            "input_schema": {"type": "object", "properties": {}, "additionalProperties": False},
            "cli": {"executable": "python", "args": ["{package_root}/scripts/search.py"], "working_directory": "project"},
        }],
    }), encoding="utf-8")

    store = Store(state_root / "foundation.sqlite3")
    project = store.open_project(str(workspace))
    tool_manager = ToolManager(state_root)
    tool_manager.install_local("project", str(tool_source), project=project)
    tool_manager.set_trust("project", "media-tools", trusted=True, project=project)
    tool_manager.set_enabled("project", "media-tools", enabled=True, project=project)
    service = RuntimeService(
        store,
        agent_manager=AgentManager(state_root, distribution_root),
        tool_manager=tool_manager,
    )
    conversation = store.create_conversation(project.id)

    kind, _message, run = service._prepare_start(
        conversation.id,
        "Search the media",
        ("agent:tool-user",),
        (),
    )

    assert kind == "begin"
    resources = run.capability_snapshot["agent"]["resolved_tool_resources"]
    assert [item["capability_ref"] for item in resources] == ["local-tool:project/media-tools"]
    assert resources[0]["content_hash"]
    assert resources[0]["tools"][0]["name"] == "search_media"

    standalone_conversation = store.create_conversation(project.id)
    standalone_kind, _message, standalone_run = service._prepare_start(
        standalone_conversation.id,
        "Search project media",
        ("tool:project/media-tools",),
        (),
    )
    assert standalone_kind == "begin"
    assert standalone_run.capability_snapshot["local_tools"]["refs"] == ["project/media-tools"]
    assert standalone_run.capability_snapshot["local_tools"]["resources"][0]["content_hash"]

    class CapturingAdapter:
        def __init__(self):
            self.request = None

        def effective_context(self, _thread_id):
            return None

        async def start(self, request):
            self.request = request
            yield RuntimeEvent(kind="completed")

    adapter = CapturingAdapter()
    service.adapter = adapter
    asyncio.run(service._execute(
        standalone_run.id,
        "Search project media",
        service._profile_for_run(standalone_run),
        service._capability_for_run(standalone_run),
        standalone_run.permission_policy,
        None,
        threading.Event(),
        (),
    ))
    selected_tool_name = "tool__project_media_tools__search_media"
    assert selected_tool_name in {tool.name for tool in adapter.request.builtin_tool_bundle.tools}
    assert selected_tool_name in adapter.request.builtin_tool_bundle.approval_tool_names


def test_delegate_snapshot_freezes_only_agent_skills_and_script_resources(tmp_path: Path):
    distribution_root = tmp_path / "distribution"
    state_root = tmp_path / "state"
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    manager = AgentManager(state_root, distribution_root)
    source = write_agent(distribution_root, "industry-intelligence", body="Use the frozen resources.")
    (source / "scripts").mkdir()
    (source / "scripts" / "collect.py").write_text("print('collect')\n", encoding="utf-8")
    (source / "AGENT.md").write_text(
        """---
schema_version: 2
name: industry-intelligence
version: 1.0.0
description: Useful test Agent
capabilities:
  inherit: parent
  native:
    allow: []
  builtin:
    allow: []
  mcp:
    requires: []
    prefers: []
skills:
  external:
    requires: [global/research-method]
    prefers: []
  bundled: []
scripts:
  bundled: [scripts/]
---

Use the frozen resources.
""",
        encoding="utf-8",
    )
    skill = state_root / "skills" / "research-method"
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text(
        "---\nname: research-method\ndescription: Research method\n---\n\nUse source triangulation.\n",
        encoding="utf-8",
    )
    store = Store(state_root / "foundation.sqlite3")
    project = store.open_project(str(workspace))
    conversation = store.create_conversation(project.id)
    service = RuntimeService(store, agent_manager=manager)

    _kind, _message, run = service._prepare_start(
        conversation.id,
        "Delegate research",
        ("agent:industry-intelligence", WEB_ACCESS_CAPABILITY),
        (),
        agent_mode="delegate",
    )

    frozen = run.capability_snapshot["agent"]
    assert frozen["mode"] == "delegate"
    assert frozen["optional_missing"] == []
    assert [(item["scope"], item["name"]) for item in frozen["resolved_skills"]] == [
        ("global", "research-method")
    ]
    assert frozen["resolved_skills"][0]["content_hash"]
    assert frozen["profile"]["script_resources"][0]["path"] == "scripts/"
    assert run.capability_snapshot["builtin"]["refs"] == [WEB_ACCESS_CAPABILITY]

    (source / "scripts" / "collect.py").write_text("print('changed')\n", encoding="utf-8")
    with pytest.raises(RuntimeError, match="script resource"):
        _agent_script_root(frozen["profile"])

    (skill / "SKILL.md").write_text(
        (skill / "SKILL.md").read_text(encoding="utf-8").replace("triangulation", "changed instructions"),
        encoding="utf-8",
    )
    with pytest.raises(RuntimeError, match="no longer available unchanged"):
        service._agent_skill_sources_for_run(frozen, project)



def test_delegate_snapshot_accepts_multiple_agent_refs(tmp_path: Path):
    distribution_root = tmp_path / "distribution"
    state_root = tmp_path / "state"
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    manager = AgentManager(state_root, distribution_root)
    write_agent(distribution_root, "html-slide-simple", description="Simple HTML slides.")
    write_agent(distribution_root, "html-slide-designer", description="Designed HTML slides.")
    store = Store(state_root / "foundation.sqlite3")
    project = store.open_project(str(workspace))
    conversation = store.create_conversation(project.id)
    service = RuntimeService(store, agent_manager=manager)

    _kind, _message, run = service._prepare_start(
        conversation.id,
        "Make slides",
        ("agent:html-slide-simple", "agent:html-slide-designer"),
        (),
        agent_mode="delegate",
    )

    frozen = run.capability_snapshot["agent"]
    assert frozen["mode"] == "delegate"
    assert frozen["refs"] == ["agent:html-slide-simple", "agent:html-slide-designer"]
    assert frozen["profile"]["name"] == "html-slide-simple"
    assert [item["name"] for item in frozen["profiles"]] == ["html-slide-simple", "html-slide-designer"]
    assert frozen["profiles"][0]["resolved_builtin_refs"] == []
    assert frozen["profiles"][1]["name"] == "html-slide-designer"


def test_delegate_snapshot_freezes_explicit_agent_and_passes_it_to_runtime(tmp_path: Path):
    distribution_root = tmp_path / "distribution"
    state_root = tmp_path / "state"
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    manager = AgentManager(state_root, distribution_root)
    write_agent(distribution_root, "html-slide-simple")
    write_agent(distribution_root, "html-slide-designer")
    store = Store(state_root / "foundation.sqlite3")
    project = store.open_project(str(workspace))
    conversation = store.create_conversation(project.id)
    service = RuntimeService(store, agent_manager=manager)

    _kind, _message, run = service._prepare_start(
        conversation.id,
        "@html-slide-designer Make slides",
        ("agent:html-slide-simple", "agent:html-slide-designer"),
        (),
        agent_mode="delegate",
        explicit_agent="html-slide-designer",
    )

    assert run.capability_snapshot["agent"]["explicit_agent"] == "html-slide-designer"

    class CapturingAdapter:
        def effective_context(self, _thread_id):
            return None

        async def start(self, request):
            self.request = request
            yield RuntimeEvent(kind="completed")

    adapter = CapturingAdapter()
    service.adapter = adapter
    asyncio.run(
        service._execute(
            run.id,
            "@html-slide-designer Make slides",
            service._profile_for_run(run),
            service._capability_for_run(run),
            run.permission_policy,
            None,
            threading.Event(),
            (),
        )
    )
    assert adapter.request.agent_mode == "delegate"
    assert adapter.request.explicit_agent_name == "html-slide-designer"

    invalid_conversation = store.create_conversation(project.id)
    with pytest.raises(ValueError, match="available only in delegate mode"):
        service._prepare_start(
            invalid_conversation.id,
            "@html-slide-designer Make slides",
            ("agent:html-slide-designer",),
            (),
            agent_mode="direct",
            explicit_agent="html-slide-designer",
        )


def test_direct_snapshot_rejects_multiple_agent_refs(tmp_path: Path):
    distribution_root = tmp_path / "distribution"
    state_root = tmp_path / "state"
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    manager = AgentManager(state_root, distribution_root)
    write_agent(distribution_root, "html-slide-simple")
    write_agent(distribution_root, "html-slide-designer")
    store = Store(state_root / "foundation.sqlite3")
    project = store.open_project(str(workspace))
    conversation = store.create_conversation(project.id)
    service = RuntimeService(store, agent_manager=manager)

    with pytest.raises(ValueError, match="Only one explicit Agent capability may be selected for a Run"):
        service._prepare_start(
            conversation.id,
            "Make slides",
            ("agent:html-slide-simple", "agent:html-slide-designer"),
            (),
            agent_mode="direct",
        )
    with pytest.raises(ValueError, match="Only one explicit Agent capability may be selected for a Run"):
        service._prepare_start(
            conversation.id,
            "Make slides",
            ("agent:html-slide-simple", "agent:html-slide-designer"),
            (),
        )


def test_queued_delegate_runs_keep_independent_agent_sets(tmp_path: Path):
    distribution_root = tmp_path / "distribution"
    state_root = tmp_path / "state"
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    manager = AgentManager(state_root, distribution_root)
    write_agent(distribution_root, "html-slide-simple")
    write_agent(distribution_root, "html-slide-designer")
    store = Store(state_root / "foundation.sqlite3")
    project = store.open_project(str(workspace))
    conversation = store.create_conversation(project.id)
    service = RuntimeService(store, agent_manager=manager)

    _kind, _first_message, first_run = service._prepare_start(
        conversation.id,
        "Make slides",
        ("agent:html-slide-simple", "agent:html-slide-designer"),
        (),
        agent_mode="delegate",
    )
    _kind, _second_message, second_run = service._prepare_start(
        conversation.id,
        "Also use one expert",
        ("agent:html-slide-simple",),
        (),
        agent_mode="delegate",
    )

    assert first_run.id != second_run.id
    assert first_run.capability_snapshot["agent"]["refs"] == [
        "agent:html-slide-simple",
        "agent:html-slide-designer",
    ]
    assert second_run.capability_snapshot["agent"]["refs"] == ["agent:html-slide-simple"]
