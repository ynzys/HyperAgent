from __future__ import annotations

from io import BytesIO
import importlib
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

from fastapi.testclient import TestClient
import pytest

from app.catalog_archive import extract_catalog_archive
from app.product import env_name


@pytest.fixture()
def main_app(tmp_path: Path, monkeypatch):
    monkeypatch.setenv(env_name("DATA_DIR"), str(tmp_path / "data"))
    import app.main as main

    return importlib.reload(main)


def make_archive(entries: dict[str, str]) -> bytes:
    output = BytesIO()
    with ZipFile(output, "w", ZIP_DEFLATED) as archive:
        for name, content in entries.items():
            archive.writestr(name, content)
    return output.getvalue()


def test_desktop_zip_upload_installs_skill_and_agent_resources(main_app, tmp_path: Path):
    project_dir = tmp_path / "project"
    project_dir.mkdir()
    project = main_app.store.open_project(str(project_dir))
    client = TestClient(main_app.app)

    skill_archive = make_archive({
        "download/skill/SKILL.md": "---\nname: field-notes\ndescription: Organize field notes\n---\n\nUse a clear checklist.\n",
        "download/skill/references/checklist.md": "Field checklist\n",
    })
    skill_response = client.post(
        "/skills/install/upload",
        data={"scope": "project", "project_id": project.id},
        files={"file": ("field-notes.zip", skill_archive, "application/zip")},
    )
    assert skill_response.status_code == 200, skill_response.text
    assert skill_response.json()["name"] == "field-notes"
    skill_dir = Path(project.canonical_path) / ".hyperagent" / "skills" / "field-notes"
    assert (skill_dir / "references" / "checklist.md").read_text(encoding="utf-8") == "Field checklist\n"

    agent_archive = make_archive({
        "package/AGENT.md": (
            "---\n"
            "schema_version: 2\n"
            "name: field-reviewer\n"
            "version: 1.0.0\n"
            "description: Review field data.\n"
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
            "---\n\nReview the field data.\n"
        ),
        "package/references/review.md": "Review checklist\n",
    })
    agent_response = client.post(
        "/agents/install/upload",
        data={"scope": "project", "project_id": project.id},
        files={"file": ("field-reviewer.zip", agent_archive, "application/zip")},
    )
    assert agent_response.status_code == 200, agent_response.text
    assert agent_response.json()["name"] == "field-reviewer"
    agent_dir = Path(project.canonical_path) / ".hyperagent" / "agents" / "field-reviewer"
    assert (agent_dir / "references" / "review.md").read_text(encoding="utf-8") == "Review checklist\n"


def test_skill_archive_accepts_a_resource_file_larger_than_256_kib(tmp_path: Path):
    output = BytesIO()
    resource = b"x" * (256 * 1024 + 1)
    with ZipFile(output, "w", ZIP_DEFLATED) as archive:
        archive.writestr("package/SKILL.md", "---\nname: large-resource\ndescription: Test\n---\n")
        archive.writestr("package/assets/data.bin", resource)

    extracted = extract_catalog_archive(output.getvalue(), tmp_path / "extracted", "SKILL.md")

    assert (extracted / "assets" / "data.bin").read_bytes() == resource
