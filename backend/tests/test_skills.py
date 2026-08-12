import importlib
import json
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

import app.runtime as runtime
from app.models import RunStatus
from app.service import RuntimeService
from app.skills import SkillManager
from app.store import Store


def write_skill(directory: Path, name: str, *, description: str = "Useful test Skill", body: str = "Use the bundled resource.") -> Path:
    skill_directory = directory / name
    skill_directory.mkdir(parents=True, exist_ok=True)
    (skill_directory / "SKILL.md").write_text(
        f"---\nname: {name}\ndescription: {description}\n---\n\n{body}\n",
        encoding="utf-8",
    )
    return skill_directory


def git(repository: Path, *arguments: str) -> None:
    subprocess.run(["git", "-C", str(repository), *arguments], check=True, capture_output=True, text=True)


def test_catalog_discovers_copied_skills_and_project_overrides_global(tmp_path: Path):
    manager = SkillManager(tmp_path / "data")
    project_directory = tmp_path / "project"
    project_directory.mkdir()
    write_skill(manager.global_root, "release-notes", description="Global release notes")
    write_skill(manager.project_root(SimpleNamespace(canonical_path=str(project_directory))), "release-notes", description="Project release notes")

    catalog = manager.catalog(SimpleNamespace(canonical_path=str(project_directory)))

    assert [(skill.name, skill.source, skill.status) for skill in catalog.global_skills] == [("release-notes", "external", "shadowed")]
    assert [(skill.name, skill.source, skill.status) for skill in catalog.project_skills] == [("release-notes", "external", "ready")]
    assert [(skill.name, skill.scope, skill.description) for skill in catalog.effective_skills] == [("release-notes", "project", "Project release notes")]


def test_local_install_edit_and_delete_preserves_directory_resources(tmp_path: Path):
    manager = SkillManager(tmp_path / "data")
    source = write_skill(tmp_path / "source", "release-notes")
    (source / "scripts").mkdir()
    (source / "scripts" / "render.py").write_text("print('release notes')\n", encoding="utf-8")

    installed = manager.install_local("global", str(source))

    assert installed.source == "local"
    assert installed.resource_count == 1
    assert (manager.global_root / "release-notes" / "scripts" / "render.py").read_text(encoding="utf-8") == "print('release notes')\n"
    updated = manager.save_skill("global", "release-notes", "---\nname: release-notes\ndescription: Updated workflow\n---\n\nRead scripts/render.py.\n")
    assert updated.description == "Updated workflow"
    manager.delete_skill("global", "release-notes")
    assert not (manager.global_root / "release-notes").exists()


def test_git_install_and_refresh_retain_subdirectory_provenance(tmp_path: Path):
    repository = tmp_path / "skill-repository"
    repository.mkdir()
    git(repository, "init")
    git(repository, "config", "user.name", "HyperAgent Test")
    git(repository, "config", "user.email", "test@example.invalid")
    write_skill(repository / "nested", "release-notes", body="First revision.")
    git(repository, "add", ".")
    git(repository, "commit", "-m", "initial skill")

    manager = SkillManager(tmp_path / "data")
    branch = subprocess.run(["git", "-C", str(repository), "branch", "--show-current"], check=True, capture_output=True, text=True).stdout.strip()
    installed = manager.install_git("global", str(repository), ref=branch, subdirectory="nested/release-notes")
    assert installed.source == "git"
    assert installed.git_ref == branch
    assert installed.git_subdirectory == "nested/release-notes"
    provenance = json.loads((manager.global_root / ".hyperagent-installations.json").read_text(encoding="utf-8"))
    assert provenance["skills"]["release-notes"]["subdirectory"] == "nested/release-notes"
    cataloged = manager.catalog().global_skills[0]
    assert cataloged.git_subdirectory == "nested/release-notes"

    (repository / "nested" / "release-notes" / "SKILL.md").write_text(
        "---\nname: release-notes\ndescription: Useful test Skill\n---\n\nSecond revision.\n",
        encoding="utf-8",
    )
    git(repository, "add", ".")
    git(repository, "commit", "-m", "refresh skill")
    manager.refresh_git("global", "release-notes")
    assert "Second revision." in manager.read_skill("global", "release-notes")


def test_run_snapshots_are_written_when_empty_and_are_immutable(tmp_path: Path):
    manager = SkillManager(tmp_path / "data")
    project_directory = tmp_path / "project"
    project_directory.mkdir()
    project = SimpleNamespace(canonical_path=str(project_directory))

    empty = manager.snapshot_for_run("run-empty", project)
    assert not empty.enabled
    assert (manager.snapshot_root / "run-empty" / "skill-snapshot.json").is_file()
    write_skill(manager.global_root, "release-notes", body="Newly installed.")
    assert not manager.snapshot_for_run("run-empty", project).enabled

    snapshot = manager.snapshot_for_run("run-with-skill", project)
    assert snapshot.enabled
    (manager.global_root / "release-notes" / "SKILL.md").write_text(
        "---\nname: release-notes\ndescription: Useful test Skill\n---\n\nChanged later.\n",
        encoding="utf-8",
    )
    assert "Newly installed." in (snapshot.global_root / "release-notes" / "SKILL.md").read_text(encoding="utf-8")
    assert manager.snapshot_for_run("run-with-skill", project).catalog_hash == snapshot.catalog_hash


def test_run_snapshot_pruning_preserves_active_and_recent_runs_then_removes_expired_and_orphaned(tmp_path: Path):
    manager = SkillManager(tmp_path / "data")
    project_directory = tmp_path / "project"
    project_directory.mkdir()
    project = SimpleNamespace(canonical_path=str(project_directory))
    for run_id in ("active", "recent", "expired", "orphan"):
        manager.snapshot_for_run(run_id, project)

    observed_at = datetime(2026, 8, 12, tzinfo=UTC)
    removed = manager.prune_run_snapshots(
        active_run_ids={"active"},
        terminal_run_finished_at={
            "recent": observed_at - timedelta(days=6),
            "expired": observed_at - timedelta(days=8),
        },
        max_age=timedelta(days=7),
        observed_at=observed_at,
    )

    assert removed == 2
    assert (manager.snapshot_root / "active").is_dir()
    assert (manager.snapshot_root / "recent").is_dir()
    assert not (manager.snapshot_root / "expired").exists()
    assert not (manager.snapshot_root / "orphan").exists()


def test_runtime_service_prunes_only_expired_terminal_and_orphaned_run_snapshots(tmp_path: Path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    store = Store(tmp_path / "data" / "foundation.sqlite3")
    project = store.open_project(str(workspace))
    conversation = store.create_conversation(project.id)
    manager = SkillManager(tmp_path / "data")
    service = RuntimeService(store, manager)

    _message, active = store.begin_run(conversation.id, "active", {"mode": "demo"})
    _message, recent = store.begin_run(conversation.id, "recent", {"mode": "demo"})
    _message, expired = store.begin_run(conversation.id, "expired", {"mode": "demo"})
    for run in (active, recent, expired):
        manager.snapshot_for_run(run.id, project)
    store.mark_run(recent.id, RunStatus.SUCCEEDED)
    store.mark_run(expired.id, RunStatus.SUCCEEDED)
    store.conn.execute(
        "UPDATE runs SET finished_at = ? WHERE id = ?",
        ((datetime.now(UTC) - timedelta(days=8)).isoformat(), expired.id),
    )
    manager.snapshot_for_run("orphan", project)

    service._prune_skill_snapshots()

    assert (manager.snapshot_root / active.id).is_dir()
    assert (manager.snapshot_root / recent.id).is_dir()
    assert not (manager.snapshot_root / expired.id).exists()
    assert not (manager.snapshot_root / "orphan").exists()


def test_native_deep_agents_skills_middleware_discovers_the_run_snapshot(tmp_path: Path):
    from deepagents.backends import CompositeBackend, FilesystemBackend, StateBackend
    from deepagents.middleware.skills import SkillsMiddleware

    manager = SkillManager(tmp_path / "data")
    project_directory = tmp_path / "project"
    project_directory.mkdir()
    project = SimpleNamespace(canonical_path=str(project_directory))
    write_skill(manager.global_root, "release-notes", body="Use scripts/render.py.")
    snapshot = manager.snapshot_for_run("run-with-skill", project)
    backend = CompositeBackend(
        default=StateBackend(),
        routes={
            "/skills/global/": FilesystemBackend(root_dir=snapshot.global_root, virtual_mode=True),
            "/skills/project/": FilesystemBackend(root_dir=snapshot.project_root, virtual_mode=True),
        },
    )

    middleware = runtime._refreshing_skills_middleware(
        SkillsMiddleware,
        backend=backend,
        sources=[("/skills/global/", "HyperAgent Global"), ("/skills/project/", "HyperAgent Project")],
    )
    update = middleware.before_agent({}, runtime=None, config={})

    assert update is not None
    assert len(update["skills_metadata"]) == 1
    metadata = update["skills_metadata"][0]
    assert metadata["name"] == "release-notes"
    assert metadata["description"] == "Useful test Skill"
    assert metadata["path"] == "/skills/global/release-notes/SKILL.md"
    assert metadata["allowed_tools"] == []


@pytest.fixture()
def main_app(tmp_path, monkeypatch):
    monkeypatch.setenv("HYPERAGENT_DATA_DIR", str(tmp_path / "data"))
    import app.main as main

    return importlib.reload(main)


def test_skill_api_installs_edits_and_deletes_in_global_and_project_scopes(main_app, tmp_path: Path, monkeypatch):
    client = TestClient(main_app.app)
    source = write_skill(tmp_path / "source", "release-notes")

    installed = client.post("/skills/install/local", json={"scope": "global", "source_path": str(source)})
    assert installed.status_code == 200
    assert installed.json()["source"] == "local"
    assert client.get("/skills").json()["global_skills"][0]["name"] == "release-notes"

    opened = []
    monkeypatch.setattr(main_app.subprocess, "Popen", lambda command: opened.append(command))
    opened_directory = client.post("/skills/global/release-notes/open-directory")
    assert opened_directory.status_code == 200
    assert opened == [["explorer.exe", str(main_app.skill_manager.global_root / "release-notes")]]

    saved = client.put("/skills/global/release-notes", json={"content": "---\nname: release-notes\ndescription: Edited\n---\n\nUpdated.\n"})
    assert saved.status_code == 200
    assert client.get("/skills/global/release-notes").json()["content"].endswith("Updated.\n")

    project_directory = tmp_path / "project"
    project_directory.mkdir()
    project = main_app.store.open_project(str(project_directory))
    project_source = write_skill(tmp_path / "project-source", "project-report")
    project_install = client.post(
        "/skills/install/local",
        json={"scope": "project", "project_id": project.id, "source_path": str(project_source)},
    )
    assert project_install.status_code == 200
    assert [skill["name"] for skill in client.get(f"/skills?project_id={project.id}").json()["project_skills"]] == ["project-report"]
    assert client.get("/skills?project_id=missing").status_code == 404

    deleted = client.delete("/skills/global/release-notes")
    assert deleted.status_code == 200
    assert client.get("/skills").json()["global_skills"] == []


def test_skill_loaded_event_is_emitted_when_the_native_read_tool_opens_skill_instructions():
    events = []
    callback = runtime.ToolRunEventCallback(
        lambda kind, event: events.append((kind, event)),
        publish_starts_immediately=True,
        hyperagent_run_id="run-1",
    )

    callback.on_tool_start(
        {"name": "read_file"},
        "",
        run_id=uuid4(),
        inputs={"file_path": "/skills/project/release-notes/SKILL.md"},
    )

    assert [event.kind for _kind, event in events] == ["skill.loaded", "tool.started"]
    assert events[0][0] == "runtime_event"
    assert events[0][1].payload == {"version": "skill_event.v1", "name": "release-notes", "scope": "project"}
