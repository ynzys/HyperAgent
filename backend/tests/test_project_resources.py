import importlib
from pathlib import Path

from fastapi.testclient import TestClient


def resource_client(tmp_path: Path, monkeypatch) -> TestClient:
    monkeypatch.setenv("HYPERAGENT_DATA_DIR", str(tmp_path / "data"))
    import app.main as main

    return TestClient(importlib.reload(main).app)


def create_project(client: TestClient, workspace: Path) -> dict:
    workspace.mkdir()
    return client.post("/projects/open", json={"path": str(workspace)}).json()["project"]


def test_resource_content_is_project_scoped_and_versioned(tmp_path: Path, monkeypatch):
    client = resource_client(tmp_path, monkeypatch)
    workspace = tmp_path / "workspace"
    project = create_project(client, workspace)
    document = workspace / "notes.md"
    document.write_text("# First", encoding="utf-8")
    outside = tmp_path / "outside.txt"
    outside.write_text("private", encoding="utf-8")

    loaded = client.get(f"/projects/{project['id']}/resources/content", params={"path": "notes.md"})
    assert loaded.status_code == 200
    assert loaded.json()["content"] == "# First"

    escaped = client.get(f"/projects/{project['id']}/resources/content", params={"path": "../outside.txt"})
    assert escaped.status_code == 404

    stale = client.put(
        f"/projects/{project['id']}/resources/content",
        json={"path": "notes.md", "content": "# Updated", "expected_revision": "stale"},
    )
    assert stale.status_code == 409
    assert document.read_text(encoding="utf-8") == "# First"

    saved = client.put(
        f"/projects/{project['id']}/resources/content",
        json={"path": "notes.md", "content": "# Updated", "expected_revision": loaded.json()["revision"]},
    )
    assert saved.status_code == 200
    assert document.read_text(encoding="utf-8") == "# Updated"
    assert saved.json()["revision"] != loaded.json()["revision"]


def test_resource_external_open_and_reveal_use_the_project_resource(tmp_path: Path, monkeypatch):
    client = resource_client(tmp_path, monkeypatch)
    workspace = tmp_path / "workspace"
    project = create_project(client, workspace)
    document = workspace / "notes.txt"
    document.write_text("local", encoding="utf-8")

    import app.main as main

    opened: list[str] = []
    revealed: list[list[str]] = []
    monkeypatch.setattr(main.sys, "platform", "win32")
    monkeypatch.setattr(main.os, "startfile", opened.append, raising=False)
    monkeypatch.setattr(main.subprocess, "Popen", revealed.append)

    assert client.post(f"/projects/{project['id']}/resources/open", json={"path": "notes.txt"}).status_code == 200
    assert client.post(f"/projects/{project['id']}/resources/reveal", json={"path": "notes.txt"}).status_code == 200
    assert opened == [str(document.resolve())]
    assert revealed == [["explorer.exe", "/select,", str(document.resolve())]]


def test_resource_preview_serves_html_and_its_relative_assets(tmp_path: Path, monkeypatch):
    client = resource_client(tmp_path, monkeypatch)
    workspace = tmp_path / "workspace"
    project = create_project(client, workspace)
    site = workspace / "site"
    assets = site / "assets"
    assets.mkdir(parents=True)
    (site / "index.html").write_text('<link rel="stylesheet" href="assets/site.css"><h1>Preview</h1>', encoding="utf-8")
    (assets / "site.css").write_text("h1 { color: green; }", encoding="utf-8")
    outside = tmp_path / "outside.css"
    outside.write_text("body { display: none; }", encoding="utf-8")

    preview_headers = {"host": "localhost"}
    page = client.get(f"/projects/{project['id']}/resources/preview/site/index.html", headers=preview_headers)
    stylesheet = client.get(f"/projects/{project['id']}/resources/preview/site/assets/site.css", headers=preview_headers)
    escaped = client.get(f"/projects/{project['id']}/resources/preview/%2E%2E/outside.css", headers=preview_headers)

    assert page.status_code == 200
    assert page.headers["content-type"].startswith("text/html")
    assert "sandbox" not in page.headers["content-security-policy"]
    assert page.headers["x-content-type-options"] == "nosniff"
    assert 'href="assets/site.css"' in page.text
    assert stylesheet.status_code == 200
    assert stylesheet.headers["content-type"].startswith("text/css")
    assert stylesheet.text == "h1 { color: green; }"
    assert escaped.status_code == 404


def test_localhost_preview_origin_exposes_only_project_preview_resources(tmp_path: Path, monkeypatch):
    client = resource_client(tmp_path, monkeypatch)
    workspace = tmp_path / "workspace"
    project = create_project(client, workspace)
    (workspace / "index.html").write_text("<h1>Preview</h1>", encoding="utf-8")
    preview_headers = {"host": "localhost"}

    preview = client.get(f"/projects/{project['id']}/resources/preview/index.html", headers=preview_headers)
    runtime_api = client.get("/application-settings", headers=preview_headers)
    runtime_token = client.get("/runtime/request-token", headers=preview_headers)
    resource_api = client.get(f"/projects/{project['id']}/resources/content", params={"path": "index.html"}, headers=preview_headers)

    assert preview.status_code == 200
    assert runtime_api.status_code == 404
    assert runtime_token.status_code == 404
    assert resource_api.status_code == 404


def test_runtime_origin_writes_require_the_instance_request_token(tmp_path: Path, monkeypatch):
    client = resource_client(tmp_path, monkeypatch)
    # Explicit wrong token overrides the conftest auto-injection to exercise the rejection path.
    runtime_headers = {"host": "127.0.0.1", "x-hyperagent-request-token": "missing"}

    rejected = client.put("/application-settings", headers=runtime_headers, json={"default_web_url": "https://example.com/rejected"})
    token = client.get("/runtime/request-token", headers=runtime_headers)
    accepted = client.put(
        "/application-settings",
        headers={**runtime_headers, "x-hyperagent-request-token": token.json()["token"]},
        json={"default_web_url": "https://example.com/accepted"},
    )

    assert rejected.status_code == 403
    assert token.status_code == 200
    assert token.headers["cache-control"] == "no-store"
    assert accepted.status_code == 200
    assert accepted.json() == {
        "default_web_url": "https://example.com/accepted",
        "default_project_permission_preset": "controlled",
        "web_search_max_calls_per_run": 8,
    }


def test_resource_content_rejects_utf8_payloads_larger_than_two_megabytes(tmp_path: Path, monkeypatch):
    client = resource_client(tmp_path, monkeypatch)
    workspace = tmp_path / "workspace"
    project = create_project(client, workspace)
    document = workspace / "notes.md"
    document.write_text("# Original", encoding="utf-8")

    response = client.put(
        f"/projects/{project['id']}/resources/content",
        json={"path": "notes.md", "content": "😀" * (2 * 1024 * 1024 // 4 + 1)},
    )

    assert response.status_code == 422
    assert document.read_text(encoding="utf-8") == "# Original"


def test_project_tree_exposes_a_next_offset_for_large_directories(tmp_path: Path, monkeypatch):
    client = resource_client(tmp_path, monkeypatch)
    workspace = tmp_path / "workspace"
    project = create_project(client, workspace)
    for index in range(251):
        (workspace / f"file-{index:03d}.txt").write_text("content", encoding="utf-8")

    first_page = client.get(f"/projects/{project['id']}/tree")
    second_page = client.get(f"/projects/{project['id']}/tree", params={"offset": 250})

    assert first_page.status_code == 200
    assert len(first_page.json()["items"]) == 250
    assert first_page.json()["next_offset"] == 250
    assert second_page.json()["items"] == [{"name": "file-250.txt", "path": "file-250.txt", "kind": "file"}]
    assert second_page.json()["next_offset"] is None


def test_project_tree_cache_evicts_old_entries_without_full_clear(tmp_path: Path, monkeypatch):
    client = resource_client(tmp_path, monkeypatch)
    workspace = tmp_path / "workspace"
    project = create_project(client, workspace)
    for index in range(3):
        directory = workspace / f"dir-{index}"
        directory.mkdir()
        (directory / "file.txt").write_text("content", encoding="utf-8")

    import app.main as main

    main._TREE_CACHE.clear()
    monkeypatch.setattr(main, "_TREE_CACHE_MAX", 2)
    monkeypatch.setattr(main, "_TREE_CACHE_ENTRY_MAX", 250)

    for index in range(3):
        assert client.get(f"/projects/{project['id']}/tree", params={"path": f"dir-{index}"}).status_code == 200

    assert list(main._TREE_CACHE.keys()) == [(project["id"], "dir-1"), (project["id"], "dir-2")]


def test_project_tree_cache_skips_oversized_directories(tmp_path: Path, monkeypatch):
    client = resource_client(tmp_path, monkeypatch)
    workspace = tmp_path / "workspace"
    project = create_project(client, workspace)
    for index in range(3):
        (workspace / f"file-{index}.txt").write_text("content", encoding="utf-8")

    import app.main as main

    main._TREE_CACHE.clear()
    monkeypatch.setattr(main, "_TREE_CACHE_ENTRY_MAX", 2)

    response = client.get(f"/projects/{project['id']}/tree")

    assert response.status_code == 200
    assert (project["id"], "") not in main._TREE_CACHE


def test_resource_rename_and_delete_stay_within_the_project(tmp_path: Path, monkeypatch):
    client = resource_client(tmp_path, monkeypatch)
    workspace = tmp_path / "workspace"
    project = create_project(client, workspace)
    notes = workspace / "notes"
    notes.mkdir()
    document = notes / "draft.md"
    document.write_text("draft", encoding="utf-8")
    sibling = workspace / "existing.md"
    sibling.write_text("existing", encoding="utf-8")
    outside = tmp_path / "outside"
    outside.mkdir()

    renamed = client.post(f"/projects/{project['id']}/resources/rename", json={"path": "notes", "new_name": "archive"})
    assert renamed.status_code == 200
    assert renamed.json() == {"name": "archive", "path": "archive", "kind": "directory"}
    assert (workspace / "archive" / "draft.md").read_text(encoding="utf-8") == "draft"

    duplicate = client.post(f"/projects/{project['id']}/resources/rename", json={"path": "existing.md", "new_name": "archive"})
    escaped = client.post(f"/projects/{project['id']}/resources/rename", json={"path": "existing.md", "new_name": "../outside"})
    assert duplicate.status_code == 409
    assert escaped.status_code == 422

    deleted = client.delete(f"/projects/{project['id']}/resources", params={"path": "archive"})
    escaped_delete = client.delete(f"/projects/{project['id']}/resources", params={"path": "../outside"})
    assert deleted.status_code == 200
    assert deleted.json() == {"ok": True}
    assert not (workspace / "archive").exists()
    assert outside.exists()
    assert escaped_delete.status_code == 404


def test_external_url_open_only_allows_http_urls(tmp_path: Path, monkeypatch):
    client = resource_client(tmp_path, monkeypatch)
    import app.main as main

    opened: list[str] = []
    monkeypatch.setattr(main, "open_external_url", opened.append)

    response = client.post("/external/open", json={"url": "https://example.com/docs"})

    assert response.status_code == 200
    assert opened == ["https://example.com/docs"]
    assert client.post("/external/open", json={"url": "file:///C:/secret.txt"}).status_code == 422


def test_application_settings_persist_the_default_web_address(tmp_path: Path, monkeypatch):
    client = resource_client(tmp_path, monkeypatch)

    assert client.get("/application-settings").json() == {
        "default_web_url": "https://www.baidu.com",
        "default_project_permission_preset": "controlled",
        "web_search_max_calls_per_run": 8,
    }
    saved = client.put(
        "/application-settings",
        json={"default_web_url": "https://example.com/workspace", "web_search_max_calls_per_run": 3},
    )

    assert saved.status_code == 200
    assert client.get("/application-settings").json() == {
        "default_web_url": "https://example.com/workspace",
        "default_project_permission_preset": "controlled",
        "web_search_max_calls_per_run": 3,
    }
    assert client.put("/application-settings", json={"default_web_url": "file:///C:/secret.txt"}).status_code == 422
    assert client.put("/application-settings", json={"web_search_max_calls_per_run": 0}).status_code == 422
