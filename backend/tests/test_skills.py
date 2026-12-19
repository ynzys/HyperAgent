import asyncio
import importlib
import json
import os
import stat
import subprocess
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
import psutil
from fastapi.testclient import TestClient

import app.runtime as runtime
from app.skills import SkillManager, _run_git_clone, _validated_git_repository_url
from app.product import env_name


def write_skill(directory: Path, name: str, *, description: str = "Useful test Skill", body: str = "Use the bundled resource.") -> Path:
    skill_directory = directory / name
    skill_directory.mkdir(parents=True, exist_ok=True)
    (skill_directory / "SKILL.md").write_text(
        f"---\nname: {name}\ndescription: {description}\n---\n\n{body}\n",
        encoding="utf-8",
    )
    return skill_directory


def _git_test_env_without_config_overrides() -> dict[str, str]:
    env = dict(os.environ)
    for key in tuple(env):
        if key == "GIT_CONFIG_COUNT" or key.startswith(("GIT_CONFIG_KEY_", "GIT_CONFIG_VALUE_")):
            env.pop(key)
    return env


def git(repository: Path, *arguments: str) -> None:
    subprocess.run(
        ["git", "-C", str(repository), *arguments], check=True, capture_output=True, text=True,
        env=_git_test_env_without_config_overrides(),
    )


def make_junction(link: Path, target: Path) -> None:
    target.mkdir(parents=True, exist_ok=True)
    link.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        ["cmd", "/c", "mklink", "/J", str(link), str(target)],
        check=True,
        capture_output=True,
        text=True,
    )


def test_catalog_discovers_copied_skills_from_both_scopes(tmp_path: Path):
    manager = SkillManager(tmp_path / "data")
    project_directory = tmp_path / "project"
    project_directory.mkdir()
    write_skill(manager.global_root, "release-notes", description="Global release notes")
    write_skill(manager.project_root(SimpleNamespace(canonical_path=str(project_directory))), "release-notes", description="Project release notes")

    catalog = manager.catalog(SimpleNamespace(canonical_path=str(project_directory)))

    assert [(skill.name, skill.source, skill.status) for skill in catalog.global_skills] == [("release-notes", "external", "ready")]
    assert [(skill.name, skill.source, skill.status) for skill in catalog.project_skills] == [("release-notes", "external", "ready")]
    assert [(skill.name, skill.scope, skill.description) for skill in catalog.effective_skills] == [
        ("release-notes", "global", "Global release notes"),
        ("release-notes", "project", "Project release notes"),
    ]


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


def test_create_skill_registers_valid_content_in_the_requested_scope(tmp_path: Path):
    manager = SkillManager(tmp_path / "data")
    project_path = tmp_path / "project"
    project_path.mkdir()
    project = SimpleNamespace(canonical_path=str(project_path))
    content = "---\nname: meeting-brief\ndescription: Summarize meetings\n---\n\nExtract decisions and owners.\n"

    created = manager.create_skill("project", "meeting-brief", content, project)

    assert created.scope == "project"
    assert created.name == "meeting-brief"
    assert manager.read_skill("project", "meeting-brief", project) == content
    with pytest.raises(ValueError, match="already exists"):
        manager.create_skill("project", "meeting-brief", content, project)


@pytest.mark.parametrize(
    ("frontmatter", "body", "error"),
    [
        ("name: " + "a" * 65 + "\ndescription: Valid description", "Instructions.", "lowercase kebab-case name"),
        ("name: valid-skill\ndescription: " + "x" * 1025, "Instructions.", "description must be at most"),
        ("name: valid-skill\ndescription: Contains <tag>", "Instructions.", "description must be at most"),
        ("name: valid-skill\ndescription: Valid description\nunknown: value", "Instructions.", "unsupported fields: unknown"),
        ("name: valid-skill\ndescription: Valid description\nmetadata: [invalid]", "Instructions.", "metadata must be a mapping"),
        ("name: valid-skill\ndescription: Valid description\nallowed-tools: [read_file]", "Instructions.", "allowed-tools must be a string"),
        ("name: valid-skill\ndescription: Valid description", "", "must contain instructions"),
        ("name: valid-skill\nname: other-skill\ndescription: Valid description", "Instructions.", "not valid YAML"),
    ],
)
def test_install_rejects_nonconforming_skill_frontmatter(tmp_path: Path, frontmatter: str, body: str, error: str):
    manager = SkillManager(tmp_path / "data")
    source = tmp_path / "source" / "valid-skill"
    source.mkdir(parents=True)
    (source / "SKILL.md").write_text(f"---\n{frontmatter}\n---\n\n{body}\n", encoding="utf-8")

    with pytest.raises(ValueError, match=error):
        manager.install_local("global", str(source))


def test_install_accepts_standard_optional_skill_metadata(tmp_path: Path):
    manager = SkillManager(tmp_path / "data")
    source = tmp_path / "source" / "valid-skill"
    source.mkdir(parents=True)
    (source / "SKILL.md").write_text(
        "---\nname: valid-skill\ndescription: Valid description\nlicense: MIT\n"
        "compatibility: HyperAgent\nmetadata:\n  author: HyperAgent\n"
        "allowed-tools: read_file glob\n---\n\nInstructions.\n",
        encoding="utf-8",
    )

    installed = manager.install_local("global", str(source))

    assert installed.name == "valid-skill"


def test_skill_mutations_serialize_replacements_within_one_scope(tmp_path: Path, monkeypatch):
    manager = SkillManager(tmp_path / "data")
    first_source = write_skill(tmp_path / "first", "release-notes", body="First source.")
    second_source = write_skill(tmp_path / "second", "release-notes", body="Second source.")
    first_entered = threading.Event()
    allow_first = threading.Event()
    second_entered = threading.Event()
    original_install = manager._install_directory
    calls = 0
    calls_guard = threading.Lock()
    failures: list[BaseException] = []

    def delayed_install(*args, **kwargs):
        nonlocal calls
        with calls_guard:
            calls += 1
            is_first = calls == 1
        if is_first:
            first_entered.set()
            assert allow_first.wait(timeout=2)
        else:
            second_entered.set()
        return original_install(*args, **kwargs)

    monkeypatch.setattr(manager, "_install_directory", delayed_install)

    def install(source: Path, *, replace: bool) -> None:
        try:
            manager.install_local("global", str(source), replace=replace)
        except BaseException as exc:  # Preserve assertions raised in worker threads.
            failures.append(exc)

    first = threading.Thread(target=install, args=(first_source,), kwargs={"replace": False})
    second = threading.Thread(target=install, args=(second_source,), kwargs={"replace": True})
    first.start()
    assert first_entered.wait(timeout=2)
    second.start()
    assert not second_entered.wait(timeout=0.1)
    allow_first.set()
    first.join(timeout=2)
    second.join(timeout=2)

    assert not first.is_alive()
    assert not second.is_alive()
    assert failures == []
    assert "Second source." in manager.read_skill("global", "release-notes")
    assert not (manager.global_root / ".release-notes.backup").exists()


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
    branch = subprocess.run(
        ["git", "-C", str(repository), "branch", "--show-current"], check=True, capture_output=True, text=True,
        env=_git_test_env_without_config_overrides(),
    ).stdout.strip()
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


def test_git_install_from_repository_root_excludes_git_metadata(tmp_path: Path):
    repository = tmp_path / "release-notes"
    repository.mkdir()
    git(repository, "init")
    git(repository, "config", "user.name", "HyperAgent Test")
    git(repository, "config", "user.email", "test@example.invalid")
    (repository / "SKILL.md").write_text(
        "---\nname: release-notes\ndescription: Useful test Skill\n---\n\nRead scripts/render.py.\n",
        encoding="utf-8",
    )
    (repository / "scripts").mkdir()
    (repository / "scripts" / "render.py").write_text("print('release notes')\n", encoding="utf-8")
    git(repository, "add", ".")
    git(repository, "commit", "-m", "initial root skill")

    manager = SkillManager(tmp_path / "data")
    installed = manager.install_git("global", str(repository))
    destination = manager.global_root / "release-notes"

    assert installed.resource_count == 1
    assert (destination / "scripts" / "render.py").is_file()
    assert not (destination / ".git").exists()


def test_git_install_retries_with_http_1_1_after_clone_failure(tmp_path: Path, monkeypatch):
    manager = SkillManager(tmp_path / "data")
    calls = []
    monkeypatch.setattr("app.skills.urllib.request.getproxies", lambda: {"https": "http://proxy.example.test:8080"})

    def run(command, **kwargs):
        calls.append((command, kwargs))
        if len(calls) == 1:
            return subprocess.CompletedProcess(command, 128, "", "RPC failed; curl 28 connection reset")
        if "http.version=HTTP/1.1" in command:
            checkout = Path(command[-1])
            checkout.mkdir(parents=True)
            (checkout / "SKILL.md").write_text(
                "---\nname: remote-skill\ndescription: Remote test Skill\n---\n\nUse it.\n",
                encoding="utf-8",
            )
            return subprocess.CompletedProcess(command, 0, "", "")
        return subprocess.CompletedProcess(command, 0, "abc123\n", "")

    monkeypatch.setattr("app.skills.subprocess.run", run)
    monkeypatch.setattr("app.skills._run_git_clone", run)

    installed = manager.install_git("global", "https://github.com/example/remote-skill.git")

    assert installed.name == "remote-skill"
    assert len(calls) == 3
    assert calls[1][0][1:3] == ["-c", "http.version=HTTP/1.1"]
    assert "clone" in calls[1][0]
    assert calls[0][1]["env"]["https_proxy"] == "http://proxy.example.test:8080"
    assert calls[1][1]["env"]["https_proxy"] == "http://proxy.example.test:8080"
    assert "http.lowSpeedTime=30" in calls[0][0]
    assert calls[0][1]["env"]["GIT_TERMINAL_PROMPT"] == "0"


def test_git_install_retries_after_timeout_and_removes_partial_checkout(tmp_path: Path, monkeypatch):
    manager = SkillManager(tmp_path / "data")
    calls = []

    def run(command, **kwargs):
        calls.append(command)
        checkout = Path(command[-1]) if "clone" in command else None
        if len(calls) == 1:
            checkout.mkdir(parents=True)
            (checkout / ".git-partial").write_text("partial", encoding="utf-8")
            raise subprocess.TimeoutExpired(command, timeout=120)
        if "clone" in command:
            assert checkout is not None and not checkout.exists()
            checkout.mkdir()
            (checkout / "SKILL.md").write_text(
                "---\nname: retry-skill\ndescription: Retry test Skill\n---\n\nUse it.\n",
                encoding="utf-8",
            )
            return subprocess.CompletedProcess(command, 0, "", "")
        return subprocess.CompletedProcess(command, 0, "def456\n", "")

    monkeypatch.setattr("app.skills.subprocess.run", run)
    monkeypatch.setattr("app.skills._run_git_clone", run)

    installed = manager.install_git("global", "https://github.com/example/retry-skill.git")

    assert installed.name == "retry-skill"
    assert len(calls) == 3
    assert calls[1][1:3] == ["-c", "http.version=HTTP/1.1"]
    assert "clone" in calls[1]


@pytest.mark.parametrize("first_failure", ["error", "timeout"])
def test_git_install_retries_with_readonly_partial_checkout(tmp_path: Path, monkeypatch, first_failure):
    manager = SkillManager(tmp_path / "data")
    checkouts = []

    def run(command, **kwargs):
        if "clone" not in command:
            return subprocess.CompletedProcess(command, 0, "abc123\n", "")
        checkout = Path(command[-1])
        checkouts.append(checkout)
        assert not checkout.exists()
        checkout.mkdir(parents=True)
        if len(checkouts) == 1:
            pack = checkout / ".git" / "objects" / "pack" / "pack-partial.idx"
            pack.parent.mkdir(parents=True)
            pack.write_bytes(b"partial pack index")
            pack.chmod(stat.S_IREAD)
            if first_failure == "timeout":
                raise subprocess.TimeoutExpired(command, timeout=120)
            return subprocess.CompletedProcess(command, 128, "", "RPC failed")
        (checkout / "SKILL.md").write_text(
            "---\nname: remote-skill\ndescription: Remote test Skill\n---\n\nUse it.\n",
            encoding="utf-8",
        )
        return subprocess.CompletedProcess(command, 0, "", "")

    monkeypatch.setattr("app.skills.subprocess.run", run)
    monkeypatch.setattr("app.skills._run_git_clone", run)

    installed = manager.install_git("global", "https://github.com/example/remote-skill.git")

    assert installed.name == "remote-skill"
    assert len(checkouts) == 2
    assert all(not checkout.exists() for checkout in checkouts)
    assert (manager.global_root / "remote-skill" / "SKILL.md").is_file()


def test_git_clone_timeout_terminates_children_holding_output_pipes(tmp_path: Path):
    import os

    child_pid_file = tmp_path / "child.pid"
    script = (
        "import subprocess, sys, time; from pathlib import Path; "
        "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)']); "
        "Path(sys.argv[1]).write_text(str(child.pid)); "
        "print('download stalled', flush=True); time.sleep(60)"
    )
    started = time.monotonic()
    try:
        with pytest.raises(subprocess.TimeoutExpired):
            _run_git_clone([sys.executable, "-c", script, str(child_pid_file)], env=os.environ.copy(), timeout=2)
        assert time.monotonic() - started < 12
        assert child_pid_file.is_file()
        child_pid = int(child_pid_file.read_text())
        assert not psutil.pid_exists(child_pid)
    finally:
        if child_pid_file.exists():
            try:
                psutil.Process(int(child_pid_file.read_text())).kill()
            except psutil.NoSuchProcess:
                pass


def test_git_install_rejects_http_credentials_and_redacts_legacy_provenance(tmp_path: Path):
    manager = SkillManager(tmp_path / "data")
    with pytest.raises(ValueError, match="must not include a username or token"):
        manager.install_git("global", "https://user:secret@example.test/skills.git")

    legacy = write_skill(manager.global_root, "release-notes")
    provenance_path = manager.global_root / ".hyperagent-installations.json"
    provenance_path.write_text(
        json.dumps(
            {
                "version": 1,
                "skills": {
                    "release-notes": {
                        "source": "git",
                        "url": "https://user:secret@example.test/skills.git",
                    }
                },
            }
        ),
        encoding="utf-8",
    )

    descriptor = manager.catalog().global_skills[0]
    persisted = json.loads(provenance_path.read_text(encoding="utf-8"))
    assert legacy.is_dir()
    assert descriptor.git_url == "https://example.test/skills.git"
    assert "secret" not in provenance_path.read_text(encoding="utf-8")
    assert persisted["skills"]["release-notes"]["url"] == "https://example.test/skills.git"


@pytest.mark.parametrize(
    "repository",
    [
        "https://example.test/repo.git",
        "ssh://git@example.test/repo.git",
        "git://example.test/repo.git",
        "git@example.test:repo.git",
        "C:\\workspace\\repo",
        "../repo",
    ],
)
def test_git_repository_validation_preserves_supported_sources(repository: str) -> None:
    assert _validated_git_repository_url(repository) == repository


@pytest.mark.parametrize("repository", ["--upload-pack=calc", "ext::sh -c calc", "ftp://example.test/repo.git"])
def test_git_repository_validation_rejects_option_and_unsupported_protocols(repository: str) -> None:
    with pytest.raises(ValueError):
        _validated_git_repository_url(repository)


def test_runtime_sources_use_live_global_and_project_skill_roots(tmp_path: Path):
    manager = SkillManager(tmp_path / "data")
    project_directory = tmp_path / "project"
    project_directory.mkdir()
    project = SimpleNamespace(canonical_path=str(project_directory))

    empty = manager.sources_for_runtime(project)
    assert not empty.enabled
    write_skill(manager.global_root, "release-notes", body="Newly installed.")
    current = manager.sources_for_runtime(project)
    assert current.enabled
    assert current.global_root == manager.global_root
    assert current.project_root == manager.project_root(project)
    assert not (manager.state_root / "runtime" / "skill-snapshots").exists()
    assert "Newly installed." in (current.global_root / "release-notes" / "SKILL.md").read_text(encoding="utf-8")

    (manager.global_root / "release-notes" / "SKILL.md").write_text(
        "---\nname: release-notes\ndescription: Useful test Skill\n---\n\nChanged later.\n",
        encoding="utf-8",
    )
    assert "Changed later." in (current.global_root / "release-notes" / "SKILL.md").read_text(encoding="utf-8")


@pytest.mark.skipif(__import__("os").name != "nt", reason="Windows junction test")
def test_project_skill_root_junction_is_not_discovered_or_mounted(tmp_path: Path):
    manager = SkillManager(tmp_path / "data")
    project_directory = tmp_path / "project"
    project_directory.mkdir()
    project = SimpleNamespace(canonical_path=str(project_directory))
    external_root = tmp_path / "outside-project-skills"
    write_skill(external_root, "outside-skill")
    make_junction(project_directory / ".hyperagent" / "skills", external_root)

    catalog = manager.catalog(project)
    assert catalog.project_skills == []
    sources = manager.sources_for_runtime(project)
    assert "project" not in sources.available_scopes
    assert not any(skill.scope == "project" for skill in sources.effective_skills)
    with pytest.raises(ValueError, match="reparse|symbolic|owning"):
        manager.read_skill("project", "outside-skill", project)
    assert (external_root / "outside-skill" / "SKILL.md").is_file()


@pytest.mark.skipif(__import__("os").name != "nt", reason="Windows junction test")
def test_project_skill_junction_invalidates_scope_without_deleting_target(tmp_path: Path):
    manager = SkillManager(tmp_path / "data")
    project_directory = tmp_path / "project"
    project_directory.mkdir()
    project = SimpleNamespace(canonical_path=str(project_directory))
    write_skill(manager.global_root, "global-skill")
    project_root = manager.project_root(project)
    project_root.mkdir(parents=True)
    external_skill = write_skill(tmp_path / "outside-project", "project-skill")
    make_junction(project_root / "project-skill", external_skill)

    catalog = manager.catalog(project)
    assert [(skill.name, skill.status) for skill in catalog.project_skills] == [("project-skill", "invalid")]
    assert "reparse" in (catalog.project_skills[0].error or "").lower() or "symbolic" in (catalog.project_skills[0].error or "").lower()
    sources = manager.sources_for_runtime(project)
    assert sources.available_scopes == frozenset({"global"})
    assert [skill.name for skill in sources.effective_skills] == ["global-skill"]
    with pytest.raises(ValueError, match="reparse|symbolic"):
        manager.delete_skill("project", "project-skill", project)
    assert (external_skill / "SKILL.md").is_file()


def test_native_deep_agents_skills_middleware_discovers_live_skill_roots(tmp_path: Path):
    from deepagents.backends import CompositeBackend, FilesystemBackend, StateBackend
    from deepagents.middleware.skills import SkillsMiddleware

    manager = SkillManager(tmp_path / "data")
    project_directory = tmp_path / "project"
    project_directory.mkdir()
    project = SimpleNamespace(canonical_path=str(project_directory))
    write_skill(manager.global_root, "release-notes", body="Use scripts/render.py.")
    write_skill(manager.project_root(project), "release-notes", description="Project-specific instructions.")
    sources = manager.sources_for_runtime(project)
    backend = CompositeBackend(
        default=StateBackend(),
        routes={
            "/skills/global/": FilesystemBackend(root_dir=sources.global_root, virtual_mode=True),
            "/skills/project/": FilesystemBackend(root_dir=sources.project_root, virtual_mode=True),
        },
    )

    middleware = runtime._refreshing_skills_middleware(
        SkillsMiddleware,
        backend=backend,
        sources=[("/skills/global/", "HyperAgent Global"), ("/skills/project/", "HyperAgent Project")],
    )
    update = middleware.before_agent({}, runtime=None, config={})

    assert update is not None
    assert [(item["name"], item["description"], item["path"]) for item in update["skills_metadata"]] == [
        ("global/release-notes", "Useful test Skill", "/skills/global/release-notes/SKILL.md"),
        ("project/release-notes", "Project-specific instructions.", "/skills/project/release-notes/SKILL.md"),
    ]
    assert all(item["allowed_tools"] == [] for item in update["skills_metadata"])

    async_update = asyncio.run(middleware.abefore_agent({}, runtime=None, config={}))
    assert [(item["name"], item["path"]) for item in async_update["skills_metadata"]] == [
        ("global/release-notes", "/skills/global/release-notes/SKILL.md"),
        ("project/release-notes", "/skills/project/release-notes/SKILL.md"),
    ]


@pytest.fixture()
def main_app(tmp_path, monkeypatch):
    monkeypatch.setenv(env_name("DATA_DIR"), str(tmp_path / "data"))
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
    monkeypatch.setattr(main_app.sys, "platform", "win32")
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
        runtime_run_id="run-1",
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


def test_bundled_skill_loaded_event_identifies_the_delegated_agent():
    events = []
    callback = runtime.ToolRunEventCallback(
        lambda kind, event: events.append((kind, event)),
        publish_starts_immediately=True,
        runtime_run_id="run-1",
        agent_name="parent-agent",
    )

    callback.on_tool_start(
        {"name": "read_file"},
        "",
        run_id=uuid4(),
        inputs={"file_path": "/agent-skills/bundled/industry-research-method/SKILL.md"},
        metadata={"lc_agent_name": "industry-intelligence", "ls_agent_type": "subagent"},
    )

    assert events[0][1].payload == {
        "version": "skill_event.v1",
        "name": "industry-research-method",
        "scope": "bundled",
        "agent_name": "industry-intelligence",
        "agent_role": "child",
    }
