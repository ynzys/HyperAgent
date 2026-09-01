import asyncio
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.agents import AgentManager
from app.models import RuntimeEvent
from app.runtime import _agent_script_root
from app.service import RuntimeService
from app.store import Store
from app.web_access import WEB_ACCESS_CAPABILITY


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
            f"name: {name}\n"
            f"version: {version}\n"
            f"description: {description}\n"
            "capabilities:\n"
            "  builtin: []\n"
            "  mcp: []\n"
            "skills: []\n"
            "scripts: []\n"
            "---\n\n"
            f"{body}\n"
        ),
        encoding="utf-8",
    )
    return directory


def test_catalog_discovers_builtin_global_and_project_agents_with_precedence(tmp_path: Path):
    distribution_root = tmp_path / "distribution"
    manager = AgentManager(tmp_path / "data", distribution_root)
    project_directory = tmp_path / "project"
    project_directory.mkdir()
    project = SimpleNamespace(canonical_path=str(project_directory))
    write_agent(distribution_root, "research-analyst", description="Built-in")
    write_agent(manager.global_root, "research-analyst", description="Global override")
    write_agent(manager.project_root(project), "research-analyst", description="Project override")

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
        ("research-analyst", "Project override")
    ]


def test_deleting_override_falls_back_to_distribution_profile(tmp_path: Path):
    distribution_root = tmp_path / "distribution"
    manager = AgentManager(tmp_path / "data", distribution_root)
    write_agent(distribution_root, "research-analyst", description="Built-in")
    manager.save_agent(
        "global",
        "research-analyst",
        (
            "---\n"
            "name: research-analyst\n"
            "version: 2.0.0\n"
            "description: Global override\n"
            "---\n\n"
            "Use the global instructions.\n"
        ),
    )

    assert manager.resolve("research-analyst").description == "Global override"
    manager.delete_agent("global", "research-analyst")

    profile = manager.resolve("research-analyst")
    assert profile.source == "builtin"
    assert profile.version == "1.0.0"
    assert profile.instructions == "Follow the instructions."


def test_manifest_rejects_invalid_capabilities_and_empty_instructions(tmp_path: Path):
    manager = AgentManager(tmp_path / "data", tmp_path / "distribution")
    source = write_agent(tmp_path / "source", "invalid-agent", body="")
    (source / "AGENT.md").write_text(
        (
            "---\n"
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


def test_agent_run_snapshot_freezes_profile_and_rejects_missing_dependencies(tmp_path: Path):
    distribution_root = tmp_path / "distribution"
    state_root = tmp_path / "state"
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    manager = AgentManager(state_root, distribution_root)
    source = write_agent(
        distribution_root,
        "research-analyst",
        body="Original frozen instructions.",
    )
    store = Store(state_root / "foundation.sqlite3")
    project = store.open_project(str(workspace))
    conversation = store.create_conversation(project.id)
    service = RuntimeService(store, agent_manager=manager)

    kind, _message, run = service._prepare_start(
        conversation.id,
        "Research this",
        ("agent:research-analyst", WEB_ACCESS_CAPABILITY),
        (),
    )

    assert kind == "begin"
    frozen = run.capability_snapshot["agent"]
    assert frozen["mode"] == "direct"
    assert frozen["profile"]["instructions"] == "Original frozen instructions."
    assert frozen["manifest_hash"]
    assert frozen["declared_capabilities"]["builtin"] == []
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
    assert adapter.request.builtin_capability_refs == ()

    bad = write_agent(distribution_root, "missing-tool", body="Use a missing tool.")
    (bad / "AGENT.md").write_text(
        (bad / "AGENT.md").read_text(encoding="utf-8").replace(
            "builtin: []", "builtin: [builtin:not-installed]"
        ),
        encoding="utf-8",
    )
    invalid_conversation = store.create_conversation(project.id)
    with pytest.raises(ValueError, match="missing or unavailable dependencies"):
        service._prepare_start(invalid_conversation.id, "Try the invalid Agent", ("agent:missing-tool",), ())
    unknown_conversation = store.create_conversation(project.id)
    with pytest.raises(ValueError, match="was not found"):
        service._prepare_start(unknown_conversation.id, "Try unknown Agent", ("agent:unknown-agent",), ())


def test_delegate_snapshot_freezes_only_agent_skills_and_script_resources(tmp_path: Path):
    distribution_root = tmp_path / "distribution"
    state_root = tmp_path / "state"
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    manager = AgentManager(state_root, distribution_root)
    source = write_agent(distribution_root, "research-analyst", body="Use the frozen resources.")
    (source / "scripts").mkdir()
    (source / "scripts" / "collect.py").write_text("print('collect')\n", encoding="utf-8")
    (source / "AGENT.md").write_text(
        (source / "AGENT.md").read_text(encoding="utf-8").replace(
            "skills: []\nscripts: []",
            "skills: [global/research-method]\nscripts: [scripts/]\noptional:\n  builtin: [builtin:not-installed]",
        ),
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
        ("agent:research-analyst", WEB_ACCESS_CAPABILITY),
        (),
        agent_mode="delegate",
    )

    frozen = run.capability_snapshot["agent"]
    assert frozen["mode"] == "delegate"
    assert frozen["optional_missing"] == ["builtin:not-installed"]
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
