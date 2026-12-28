import importlib
from pathlib import Path

from fastapi.testclient import TestClient
from app.product import env_name


def resource_client(tmp_path: Path, monkeypatch) -> TestClient:
    monkeypatch.setenv(env_name("DATA_DIR"), str(tmp_path / "data"))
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


def test_canvas_and_svg_resources_can_be_created_and_reopened(tmp_path: Path, monkeypatch):
    client = resource_client(tmp_path, monkeypatch)
    workspace = tmp_path / "workspace"
    project = create_project(client, workspace)
    canvas = '{"type":"excalidraw","version":2,"elements":[]}'

    svg = '<svg xmlns="http://www.w3.org/2000/svg"><circle r="4" /></svg>'
    svg_path = "excalidraw/output-svg/sketch.svg"
    exported = client.post(
        f"/projects/{project['id']}/resources/create",
        json={"name": svg_path, "content": svg},
    )
    assert exported.status_code == 200
    assert exported.json()["path"] == svg_path
    assert (workspace / svg_path).read_text(encoding="utf-8") == svg
    assert client.get(
        f"/projects/{project['id']}/resources/content", params={"path": svg_path}
    ).json()["content"] == svg

    created = client.post(
        f"/projects/{project['id']}/resources/create",
        json={"name": "excalidraw/sketch.excalidraw", "content": canvas},
    )
    assert created.status_code == 200
    assert created.json()["path"] == "excalidraw/sketch.excalidraw"
    assert (workspace / "excalidraw" / "sketch.excalidraw").read_text(encoding="utf-8") == canvas
    assert client.get(
        f"/projects/{project['id']}/resources/content", params={"path": "excalidraw/sketch.excalidraw"}
    ).json()["content"] == canvas

    duplicate = client.post(
        f"/projects/{project['id']}/resources/create",
        json={"name": "excalidraw/sketch.excalidraw", "content": canvas},
    )
    assert duplicate.status_code == 409

    invalid_name = client.post(
        f"/projects/{project['id']}/resources/create",
        json={"name": "excalidraw/output-svg/../outside.svg", "content": svg},
    )
    assert invalid_name.status_code == 422

    wrong_directory = client.post(
        f"/projects/{project['id']}/resources/create",
        json={"name": "output-svg/sketch.svg", "content": svg},
    )
    assert wrong_directory.status_code == 422
    assert not (workspace / "output-svg").exists()


def test_workspace_upload_saves_binary_files_and_preserves_existing_files(tmp_path: Path, monkeypatch):
    client = resource_client(tmp_path, monkeypatch)
    workspace = tmp_path / "workspace"
    project = create_project(client, workspace)
    (workspace / "media").mkdir()

    root_upload = client.post(
        f"/projects/{project['id']}/resources/upload",
        data={"path": ""},
        files={"file": ("root.mp3", b"root-audio", "audio/mpeg")},
    )
    nested_upload = client.post(
        f"/projects/{project['id']}/resources/upload",
        data={"path": "media"},
        files={"file": ("clip.wav", b"wave-data", "audio/wav")},
    )
    duplicate = client.post(
        f"/projects/{project['id']}/resources/upload",
        data={"path": "media"},
        files={"file": ("clip.wav", b"replacement", "audio/wav")},
    )
    escaped = client.post(
        f"/projects/{project['id']}/resources/upload",
        data={"path": "../"},
        files={"file": ("escape.mp3", b"no", "audio/mpeg")},
    )

    assert root_upload.status_code == 200
    assert root_upload.json()["path"] == "root.mp3"
    assert (workspace / "root.mp3").read_bytes() == b"root-audio"
    assert nested_upload.status_code == 200
    assert nested_upload.json()["path"] == "media/clip.wav"
    assert (workspace / "media" / "clip.wav").read_bytes() == b"wave-data"
    assert duplicate.status_code == 409
    assert (workspace / "media" / "clip.wav").read_bytes() == b"wave-data"
    assert escaped.status_code == 404
    assert not (tmp_path / "escape.mp3").exists()


def test_message_exports_are_saved_inside_the_project_and_return_a_preview_path(tmp_path: Path, monkeypatch):
    client = resource_client(tmp_path, monkeypatch)
    workspace = tmp_path / "workspace"
    project = create_project(client, workspace)
    markdown = b"# Saved answer\n"
    image = b"\x89PNG\r\n\x1a\nimage payload"

    saved_markdown = client.put(
        f"/projects/{project['id']}/message-exports",
        params={"message_id": "message-1", "file_kind": "md"},
        headers={"Content-Type": "text/markdown; charset=utf-8"},
        content=markdown,
    )
    saved_image = client.put(
        f"/projects/{project['id']}/message-exports",
        params={"message_id": "message-1", "file_kind": "png"},
        headers={"Content-Type": "image/png"},
        content=image,
    )

    assert saved_markdown.status_code == 200
    assert saved_markdown.json() == {"path": "hydrogen-expert/hyperagent-message-message-1.md", "name": "hyperagent-message-message-1.md"}
    assert saved_image.status_code == 200
    assert saved_image.json() == {"path": "hydrogen-expert/hyperagent-message-message-1.png", "name": "hyperagent-message-message-1.png"}
    assert (workspace / saved_markdown.json()["path"]).read_bytes() == markdown
    assert (workspace / saved_image.json()["path"]).read_bytes() == image

    opened = client.get(f"/projects/{project['id']}/resources/content", params={"path": saved_markdown.json()["path"]})
    assert opened.status_code == 200
    assert opened.json()["content"] == "# Saved answer\n"


def test_message_exports_reject_invalid_paths_formats_and_payloads(tmp_path: Path, monkeypatch):
    client = resource_client(tmp_path, monkeypatch)
    workspace = tmp_path / "workspace"
    project = create_project(client, workspace)

    invalid_kind = client.put(
        f"/projects/{project['id']}/message-exports",
        params={"message_id": "message-1", "file_kind": "exe"},
        headers={"Content-Type": "application/octet-stream"},
        content=b"no",
    )
    invalid_png = client.put(
        f"/projects/{project['id']}/message-exports",
        params={"message_id": "message-1", "file_kind": "png"},
        headers={"Content-Type": "image/png"},
        content=b"not a PNG",
    )

    assert invalid_kind.status_code == 415
    assert invalid_png.status_code == 415
    assert not (workspace / "hydrogen-expert").exists()


def test_text_preview_decodes_legacy_encodings_and_reports_them(tmp_path: Path, monkeypatch):
    client = resource_client(tmp_path, monkeypatch)
    workspace = tmp_path / "workspace"
    project = create_project(client, workspace)
    gbk_document = workspace / "urls.txt"
    utf16_document = workspace / "wide.txt"
    bom_document = workspace / "bom.txt"
    binary_document = workspace / "binary.txt"
    gbk_text = "四信水利演示网站\r\nhttp://example.com\n"
    gbk_document.write_bytes(gbk_text.encode("gbk"))
    utf16_document.write_bytes("wide note".encode("utf-16"))
    bom_document.write_bytes(b"\xef\xbb\xbfhello")
    binary_document.write_bytes(b"abc\x00def")

    gbk_loaded = client.get(f"/projects/{project['id']}/resources/content", params={"path": "urls.txt"})
    utf16_loaded = client.get(f"/projects/{project['id']}/resources/content", params={"path": "wide.txt"})
    bom_loaded = client.get(f"/projects/{project['id']}/resources/content", params={"path": "bom.txt"})
    binary_loaded = client.get(f"/projects/{project['id']}/resources/content", params={"path": "binary.txt"})
    local_gbk = client.get("/local-preview/content", params={"path": str(gbk_document)})

    assert gbk_loaded.status_code == 200
    assert gbk_loaded.json()["content"] == gbk_text
    assert gbk_loaded.json()["encoding"] == "gbk"
    assert utf16_loaded.status_code == 200
    assert utf16_loaded.json()["content"] == "wide note"
    assert utf16_loaded.json()["encoding"] == "utf-16"
    assert bom_loaded.status_code == 200
    assert bom_loaded.json()["content"] == "hello"
    assert bom_loaded.json()["encoding"] == "utf-8"
    assert binary_loaded.status_code == 415
    assert local_gbk.status_code == 200
    assert local_gbk.json()["content"] == gbk_text
    assert local_gbk.json()["encoding"] == "gbk"


def test_resource_content_saves_gbk_files_in_the_original_encoding(tmp_path: Path, monkeypatch):
    client = resource_client(tmp_path, monkeypatch)
    workspace = tmp_path / "workspace"
    project = create_project(client, workspace)
    document = workspace / "urls.txt"
    original = "四信水利演示网站\r\nhttp://example.com\r\n"
    document.write_bytes(original.encode("gbk"))

    loaded = client.get(f"/projects/{project['id']}/resources/content", params={"path": "urls.txt"})
    saved = client.put(
        f"/projects/{project['id']}/resources/content",
        json={"path": "urls.txt", "content": "四信水利测试网站\nhttp://example.com\n", "expected_revision": loaded.json()["revision"]},
    )
    rejected = client.put(
        f"/projects/{project['id']}/resources/content",
        json={"path": "urls.txt", "content": "四信水利测试网站 😀", "expected_revision": saved.json()["revision"]},
    )

    assert saved.status_code == 200
    assert document.read_bytes() == "四信水利测试网站\r\nhttp://example.com\r\n".encode("gbk")
    assert rejected.status_code == 415
    assert document.read_bytes() == "四信水利测试网站\r\nhttp://example.com\r\n".encode("gbk")


def test_resource_metadata_resolves_project_files_and_directories_without_escaping(tmp_path: Path, monkeypatch):
    client = resource_client(tmp_path, monkeypatch)
    workspace = tmp_path / "workspace"
    project = create_project(client, workspace)
    directory = workspace / "notes"
    directory.mkdir()
    document = directory / "draft.md"
    document.write_text("draft", encoding="utf-8")
    outside = tmp_path / "outside.txt"
    outside.write_text("private", encoding="utf-8")

    file_response = client.get(f"/projects/{project['id']}/resources/metadata", params={"path": str(document)})
    directory_response = client.get(f"/projects/{project['id']}/resources/metadata", params={"path": "notes"})
    escaped_response = client.get(f"/projects/{project['id']}/resources/metadata", params={"path": str(outside)})

    assert file_response.status_code == 200
    assert file_response.json() == {"name": "draft.md", "path": "notes/draft.md", "kind": "file"}
    assert directory_response.status_code == 200
    assert directory_response.json() == {"name": "notes", "path": "notes", "kind": "directory"}
    assert escaped_response.status_code == 404


def test_local_preview_resources_are_read_only_and_independent_of_projects(tmp_path: Path, monkeypatch):
    client = resource_client(tmp_path, monkeypatch)
    outside = tmp_path / "outside"
    assets = outside / "assets"
    assets.mkdir(parents=True)
    document = outside / "notes.md"
    document.write_text("# External notes", encoding="utf-8")
    image = assets / "photo.png"
    image.write_bytes(b"png")
    page = outside / "index.html"
    page.write_text('<img src="assets/photo.png">', encoding="utf-8")

    metadata = client.get("/local-preview/metadata", params={"path": str(document)})
    content = client.get("/local-preview/content", params={"path": str(document)})
    blob = client.get("/local-preview/blob", params={"path": str(image)})
    preview = client.get(f"/local-preview/preview/{page.as_posix()}", headers={"host": "localhost"})
    asset_preview = client.get(f"/local-preview/preview/{image.as_posix()}", headers={"host": "localhost"})
    relative = client.get("/local-preview/metadata", params={"path": "notes.md"})

    assert metadata.json() == {"name": "notes.md", "path": str(document.resolve()), "kind": "file"}
    assert content.json()["content"] == "# External notes"
    assert blob.status_code == 200
    assert preview.status_code == 200
    assert preview.headers["x-content-type-options"] == "nosniff"
    assert asset_preview.status_code == 200
    assert relative.status_code == 404


def test_local_preview_directories_open_with_the_platform_shell(tmp_path: Path, monkeypatch):
    client = resource_client(tmp_path, monkeypatch)
    directory = tmp_path / "outside"
    directory.mkdir()
    import app.main as main

    opened: list[str] = []
    monkeypatch.setattr(main.sys, "platform", "darwin")
    monkeypatch.setattr(main.subprocess, "Popen", lambda command: opened.append(command))

    assert client.post("/local-preview/open", json={"path": str(directory)}).status_code == 200
    assert opened == [["open", str(directory.resolve())]]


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
        "web_search_max_calls_per_run": 8,
        "enable_general_purpose_subagent": False,
        "persist_im_bindings": False,
        "enable_run_completion_voice_reminder": True,
        "run_completion_voice_reminder_text_zh": "HyperAgent 任务已经{status}",
        "run_completion_voice_reminder_text_en": "HyperAgent task {status}",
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
        "default_web_url": "https://www.deepseek.com/",
        "web_search_max_calls_per_run": 8,
        "enable_general_purpose_subagent": False,
        "persist_im_bindings": False,
        "enable_run_completion_voice_reminder": True,
        "run_completion_voice_reminder_text_zh": "HyperAgent 任务已经{status}",
        "run_completion_voice_reminder_text_en": "HyperAgent task {status}",
    }
    saved = client.put(
        "/application-settings",
        json={"default_web_url": "https://example.com/workspace", "web_search_max_calls_per_run": 3},
    )

    assert saved.status_code == 200
    assert client.get("/application-settings").json() == {
        "default_web_url": "https://example.com/workspace",
        "web_search_max_calls_per_run": 3,
        "enable_general_purpose_subagent": False,
        "persist_im_bindings": False,
        "enable_run_completion_voice_reminder": True,
        "run_completion_voice_reminder_text_zh": "HyperAgent 任务已经{status}",
        "run_completion_voice_reminder_text_en": "HyperAgent task {status}",
    }
    assert client.put("/application-settings", json={"default_web_url": "file:///C:/secret.txt"}).status_code == 422
    assert client.put("/application-settings", json={"web_search_max_calls_per_run": 0}).status_code == 422
    enabled = client.put("/application-settings", json={"enable_general_purpose_subagent": True})
    assert enabled.status_code == 200
    assert enabled.json()["enable_general_purpose_subagent"] is True
    assert client.get("/application-settings").json()["enable_general_purpose_subagent"] is True
    disabled_voice = client.put("/application-settings", json={
        "enable_run_completion_voice_reminder": False,
        "run_completion_voice_reminder_text_zh": "任务{status}",
        "run_completion_voice_reminder_text_en": "Job {status}",
    })
    assert disabled_voice.status_code == 200
    assert disabled_voice.json()["enable_run_completion_voice_reminder"] is False
    assert disabled_voice.json()["run_completion_voice_reminder_text_zh"] == "任务{status}"
    assert disabled_voice.json()["run_completion_voice_reminder_text_en"] == "Job {status}"
    assert client.put("/application-settings", json={"run_completion_voice_reminder_text_zh": "   "}).status_code == 422
    assert client.get("/application-settings").json()["enable_run_completion_voice_reminder"] is False


def test_web_settings_write_tavily_key_to_runtime_env_without_exposing_it(tmp_path: Path, monkeypatch):
    monkeypatch.delenv("TAVILY_API_KEY", raising=False)
    client = resource_client(tmp_path, monkeypatch)

    assert client.get("/web-settings").json() == {
        "provider": "deepseek",
        "max_search_calls_per_run": 8,
        "tavily_api_key_configured": False,
        "tavily_api_key_length": 0,
        "deepseek_api_key_configured": False,
        "deepseek_api_key_length": 0,
    }
    saved = client.put(
        "/web-settings",
        json={"provider": "tavily", "max_search_calls_per_run": 4, "tavily_api_key": "tavily-secret"},
    )
    assert saved.status_code == 200
    assert saved.json() == {
        "provider": "tavily",
        "max_search_calls_per_run": 4,
        "tavily_api_key_configured": True,
        "tavily_api_key_length": len("tavily-secret"),
        "deepseek_api_key_configured": False,
        "deepseek_api_key_length": 0,
    }
    assert "tavily-secret" not in saved.text
    env_file = tmp_path / "data" / ".env"
    assert "TAVILY_API_KEY=\"tavily-secret\"" in env_file.read_text(encoding="utf-8")
    assert "tavily-secret" not in (tmp_path / "data" / "foundation.sqlite3").read_bytes().decode("latin1", errors="ignore")

    cleared = client.put(
        "/web-settings",
        json={"provider": "duckduckgo", "max_search_calls_per_run": 8, "clear_tavily_api_key": True},
    )
    assert cleared.status_code == 200
    assert cleared.json()["tavily_api_key_configured"] is False
    assert cleared.json()["tavily_api_key_length"] == 0
    assert "TAVILY_API_KEY" not in env_file.read_text(encoding="utf-8")


def test_web_settings_write_deepseek_key_to_runtime_env_without_exposing_it(tmp_path: Path, monkeypatch):
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    client = resource_client(tmp_path, monkeypatch)
    saved = client.put(
        "/web-settings",
        json={"provider": "deepseek", "max_search_calls_per_run": 4, "deepseek_api_key": "deepseek-secret"},
    )
    assert saved.status_code == 200
    assert saved.json() == {
        "provider": "deepseek",
        "max_search_calls_per_run": 4,
        "tavily_api_key_configured": False,
        "tavily_api_key_length": 0,
        "deepseek_api_key_configured": True,
        "deepseek_api_key_length": len("deepseek-secret"),
    }
    assert "deepseek-secret" not in saved.text
    env_file = tmp_path / "data" / ".env"
    assert 'DEEPSEEK_API_KEY="deepseek-secret"' in env_file.read_text(encoding="utf-8")
    assert "deepseek-secret" not in (tmp_path / "data" / "foundation.sqlite3").read_bytes().decode("latin1", errors="ignore")

    import app.main as main

    revealed = client.get("/web-settings/deepseek-api-key", headers={main.RUNTIME_WRITE_TOKEN_HEADER: main.RUNTIME_WRITE_TOKEN})
    assert revealed.status_code == 200
    assert revealed.json() == {"api_key": "deepseek-secret"}


def test_web_settings_cannot_select_deepseek_without_a_key(tmp_path: Path, monkeypatch):
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    client = resource_client(tmp_path, monkeypatch)
    response = client.put("/web-settings", json={"provider": "deepseek", "max_search_calls_per_run": 8})
    assert response.status_code == 422
    assert "API key" in response.text


def test_web_settings_recognize_deepseek_key_from_process_environment(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("DEEPSEEK_API_KEY", "process-deepseek-secret")
    client = resource_client(tmp_path, monkeypatch)

    settings = client.get("/web-settings")
    assert settings.status_code == 200
    assert settings.json()["deepseek_api_key_configured"] is True
    assert settings.json()["deepseek_api_key_length"] == len("process-deepseek-secret")

    selected = client.put(
        "/web-settings",
        json={"provider": "deepseek", "max_search_calls_per_run": 8},
    )
    assert selected.status_code == 200
    import app.main as main

    revealed = client.get("/web-settings/deepseek-api-key", headers={main.RUNTIME_WRITE_TOKEN_HEADER: main.RUNTIME_WRITE_TOKEN})
    assert revealed.json() == {"api_key": "process-deepseek-secret"}


def test_web_settings_cannot_select_tavily_without_a_key(tmp_path: Path, monkeypatch):
    monkeypatch.delenv("TAVILY_API_KEY", raising=False)
    client = resource_client(tmp_path, monkeypatch)
    response = client.put("/web-settings", json={"provider": "tavily", "max_search_calls_per_run": 8})
    assert response.status_code == 422
    assert "API key" in response.text


def test_environment_settings_manage_local_runtime_values_without_returning_secrets(tmp_path: Path, monkeypatch):
    client = resource_client(tmp_path, monkeypatch)

    assert client.get("/environment-settings").json() == {
        "variables": [],
        "storage": "local_runtime_env",
    }
    saved = client.put("/environment-settings", json={"name": "MCP_TOKEN", "value": "mcp-secret"})
    assert saved.status_code == 200
    assert saved.json() == {
        "variables": [{"name": "MCP_TOKEN", "configured": True, "value_length": len("mcp-secret")}],
        "storage": "local_runtime_env",
    }
    assert "mcp-secret" not in saved.text
    env_file = tmp_path / "data" / ".env"
    assert 'MCP_TOKEN="mcp-secret"' in env_file.read_text(encoding="utf-8")

    replaced = client.put("/environment-settings", json={"name": "MCP_TOKEN", "value": "replacement"})
    assert replaced.status_code == 200
    assert replaced.json()["variables"][0]["value_length"] == len("replacement")
    assert "replacement" not in replaced.text
    assert 'MCP_TOKEN="replacement"' in env_file.read_text(encoding="utf-8")

    assert client.put("/environment-settings", json={"name": "1INVALID", "value": "x"}).status_code == 422
    reserved = client.put("/environment-settings", json={"name": "TAVILY_API_KEY", "value": "wrong-place"})
    assert reserved.status_code == 409
    assert "dedicated Settings" in reserved.text
    cleared = client.delete("/environment-settings/MCP_TOKEN")
    assert cleared.status_code == 200
    assert cleared.json()["variables"] == []
    assert "MCP_TOKEN" not in env_file.read_text(encoding="utf-8")


def test_environment_settings_lists_dedicated_credentials_with_ownership(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("TAVILY_API_KEY", "runtime-tavily")
    client = resource_client(tmp_path, monkeypatch)
    import app.main as main

    main.local_env.set("TAVILY_API_KEY", "runtime-tavily")
    main.local_env.set("MCP_TOKEN", "mcp-secret")
    variables = client.get("/environment-settings").json()["variables"]
    assert variables == [{"name": "MCP_TOKEN", "configured": True, "value_length": len("mcp-secret")}]
    assert "TAVILY_API_KEY" not in {item["name"] for item in variables}
