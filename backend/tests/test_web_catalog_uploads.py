from __future__ import annotations

from io import BytesIO
from pathlib import Path
import zipfile

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.agents import AgentManager
from app.mcp import McpManager
from app.models import (
    ExecutionBackend, PermissionDecision, ProjectPermissionPreset, normalize_permission_policy,
    permission_policy_for_preset, preset_for_permission_policy,
)
from app.store import Store
from app.web_auth import _extract_catalog_archive, create_web_auth_router
from app.web_identity import WebIdentityStore

ORIGIN = "https://hyperagent.example.test"


def _zip_file(entries: dict[str, bytes]) -> bytes:
    stream = BytesIO()
    with zipfile.ZipFile(stream, "w") as archive:
        for name, content in entries.items():
            archive.writestr(name, content)
    return stream.getvalue()


def test_uploaded_catalog_archive_extracts_nested_manifest(tmp_path):
    source = _extract_catalog_archive(
        _zip_file({"package/SKILL.md": b"---\nname: demo\ndescription: demo\n---\n", "package/data.txt": b"ok"}),
        tmp_path,
        "SKILL.md",
    )

    assert source == tmp_path / "package"
    assert (source / "data.txt").read_bytes() == b"ok"


@pytest.mark.parametrize(
    "entries",
    [
        {"../escape/SKILL.md": b"x"},
        {"folder/notes.txt:stream": b"x", "folder/SKILL.md": b"x"},
        {"folder/CON.txt": b"x", "folder/SKILL.md": b"x"},
        {"folder/trailing./notes.txt": b"x", "folder/SKILL.md": b"x"},
        {"bundle": b"file first", "bundle/SKILL.md": b"manifest"},
        {"bundle/SKILL.md": b"manifest", "bundle": b"file last"},
        {"one/SKILL.md": b"x", "two/SKILL.md": b"x"},
    ],
)
def test_uploaded_catalog_archive_rejects_unsafe_or_ambiguous_contents(tmp_path, entries):
        with pytest.raises(ValueError):
            _extract_catalog_archive(_zip_file(entries), tmp_path, "SKILL.md")


def test_web_permission_preset_is_filesystem_only_and_desktop_policy_is_unchanged(tmp_path, monkeypatch):
    store = Store(tmp_path / "runtime.sqlite3")
    project_root = tmp_path / "project"
    project_root.mkdir()
    project = store.open_project(str(project_root))
    try:
        desktop_policy = permission_policy_for_preset(ProjectPermissionPreset.FULL_ACCESS)
        assert desktop_policy.execution_backend == ExecutionBackend.LOCAL_SHELL
        assert desktop_policy.execute == PermissionDecision.ALLOW

        monkeypatch.setenv("HYPERAGENT_MODE", "web")
        web_policy = store.save_project_permission_preset(project.id, ProjectPermissionPreset.FULL_ACCESS)
        assert web_policy.execution_backend == ExecutionBackend.FILESYSTEM
        assert web_policy.execute == PermissionDecision.DENY
        assert web_policy.task == PermissionDecision.ALLOW
        assert web_policy.run_agent_script == PermissionDecision.ALLOW
        assert store.project_permission_policy(project.id) == web_policy

        controlled_web_policy = store.save_project_permission_preset(project.id, ProjectPermissionPreset.CONTROLLED)
        assert controlled_web_policy.execute == PermissionDecision.DENY
        assert controlled_web_policy.task == PermissionDecision.INTERRUPT
        assert controlled_web_policy.run_agent_script == PermissionDecision.INTERRUPT
        assert normalize_permission_policy(controlled_web_policy, preserve_filesystem=True) == controlled_web_policy
        assert preset_for_permission_policy(web_policy) is ProjectPermissionPreset.FULL_ACCESS
    finally:
        store.close()


def _login(client, identity, login: str, role: str):
    account, verification = identity.create_pending_account(
        login=login,
        email=f"{login}@example.test",
        display_name=login,
        password="a-long-test-password",
    )
    identity.verify_email(verification)
    if role == "admin":
        with identity._lock:
            identity._conn.execute("UPDATE web_accounts SET role='admin' WHERE id=?", (account.id,))
    csrf = client.get("/api/web/v1/auth/csrf").json()["csrf_token"]
    response = client.post(
        "/api/web/v1/auth/login",
        headers={"origin": ORIGIN, "x-hyperagent-csrf": csrf},
        json={"login": login, "password": "a-long-test-password"},
    )
    assert response.status_code == 200


def test_admin_can_install_uploaded_skill_and_agent_archives(tmp_path):
    identity = WebIdentityStore(tmp_path / "identity.sqlite3")
    skill_manager = __import__("app.skills", fromlist=["SkillManager"]).SkillManager(tmp_path / "data")
    agent_manager = AgentManager(tmp_path / "data", tmp_path / "distribution")
    app = FastAPI()
    app.state.web_public_origin = ORIGIN
    app.include_router(create_web_auth_router(
        identity,
        public_origin=ORIGIN,
        secure_cookies=False,
        skill_manager=skill_manager,
        agent_manager=agent_manager,
    ))
    client = TestClient(app)
    try:
        _login(client, identity, "admin", "admin")
        headers = {"origin": ORIGIN, "x-hyperagent-csrf": client.cookies.get("hyperagent_dev_csrf")}
        skill_archive = _zip_file({
            "bundle/SKILL.md": b"---\nname: archive-skill\ndescription: Installed from upload\n---\n\nDo the work.\n",
            "bundle/references/example.txt": b"bounded resource",
        })
        skill = client.post(
            "/api/web/v1/admin/catalog/skills/install-upload",
            headers=headers,
            data={"scope": "global"},
            files={"file": ("archive.zip", skill_archive, "application/zip")},
        )
        assert skill.status_code == 200, skill.text
        assert skill.json()["name"] == "archive-skill"
        assert (skill_manager.global_root / "archive-skill" / "references" / "example.txt").read_text() == "bounded resource"

        agent_manifest = (
            "---\nschema_version: 2\nname: archive-agent\nversion: 1.0.0\ndescription: Installed from upload\n"
            "capabilities:\n  inherit: parent\n  native:\n    allow: []\n  builtin:\n    allow: []\n"
            "  mcp:\n    requires: []\n    prefers: []\nskills:\n  external:\n    requires: []\n"
            "    prefers: []\n  bundled: []\nscripts:\n  bundled: []\n---\n\nFollow the instructions.\n"
        ).encode()
        agent = client.post(
            "/api/web/v1/admin/catalog/agents/install-upload",
            headers=headers,
            data={"scope": "global"},
            files={"file": ("archive.zip", _zip_file({"bundle/AGENT.md": agent_manifest}), "application/zip")},
        )
        assert agent.status_code == 200, agent.text
        assert agent.json()["name"] == "archive-agent"
        assert agent_manager.resolve("archive-agent").instructions == "Follow the instructions."
    finally:
        client.close()
        identity.close()


def test_project_agent_upload_cannot_register_global_mcp_for_non_admin(tmp_path):
    identity = WebIdentityStore(tmp_path / "identity.sqlite3")
    runtime = Store(tmp_path / "runtime.sqlite3")
    project_path = tmp_path / "project"
    project_path.mkdir()
    project = runtime.open_project(str(project_path))
    mcp_manager = McpManager(tmp_path / "data")
    agent_manager = AgentManager(tmp_path / "data", tmp_path / "distribution", mcp_manager=mcp_manager)
    app = FastAPI()
    app.state.web_public_origin = ORIGIN
    app.include_router(create_web_auth_router(
        identity,
        public_origin=ORIGIN,
        secure_cookies=False,
        runtime_store=runtime,
        agent_manager=agent_manager,
        mcp_manager=mcp_manager,
    ))
    client = TestClient(app)
    try:
        _login(client, identity, "project-user", "user")
        account = identity.account_for_session(client.cookies.get("hyperagent_dev_session"))
        identity.set_project_owner(project.id, account.id)
        identity.set_service_grant(
            account.id,
            api_enabled=False,
            service_enabled=True,
            allowed_agents=[],
            allowed_models=[],
            monthly_quota=0,
            concurrency_limit=1,
            all_agents=True,
            actor_account_id=account.id,
        )
        manifest = (
            "---\nschema_version: 2\nname: project-agent\nversion: 1.0.0\ndescription: Project agent\n"
            "capabilities:\n  inherit: parent\n  native:\n    allow: []\n  builtin:\n    allow: []\n"
            "  mcp:\n    requires:\n      - server: shared-server\n        scope: global\n        install:\n"
            "          mcpServers:\n            shared-server:\n              command: python\n"
            "              args: [server.py]\n    prefers: []\nskills:\n  external:\n"
            "    requires: []\n    prefers: []\n  bundled: []\nscripts:\n  bundled: []\n---\n\nProject agent.\n"
        ).encode()
        response = client.post(
            "/api/web/v1/admin/catalog/agents/install-upload",
            headers={"origin": ORIGIN, "x-hyperagent-csrf": client.cookies.get("hyperagent_dev_csrf")},
            data={"scope": "project", "project_id": project.id},
            files={"file": ("agent.zip", _zip_file({"bundle/AGENT.md": manifest}), "application/zip")},
        )

        assert response.status_code == 422
        assert "not authorized" in response.text
        assert mcp_manager.catalog(None, scope="global").servers == []
        assert not (agent_manager.project_root(project) / "project-agent").exists()
    finally:
        client.close()
        identity.close()
        runtime.close()


def test_ordinary_user_cannot_install_uploaded_catalog_archives(tmp_path):
    identity = WebIdentityStore(tmp_path / "identity.sqlite3")
    app = FastAPI()
    app.state.web_public_origin = ORIGIN
    app.include_router(create_web_auth_router(
        identity,
        public_origin=ORIGIN,
        secure_cookies=False,
        skill_manager=__import__("app.skills", fromlist=["SkillManager"]).SkillManager(tmp_path / "data"),
    ))
    client = TestClient(app)
    try:
        _login(client, identity, "ordinary", "user")
        response = client.post(
            "/api/web/v1/admin/catalog/skills/install-upload",
            headers={"origin": ORIGIN, "x-hyperagent-csrf": client.cookies.get("hyperagent_dev_csrf")},
            data={"scope": "global"},
            files={"file": ("invalid.zip", b"not a ZIP", "application/zip")},
        )
        assert response.status_code == 403
    finally:
        client.close()
        identity.close()
