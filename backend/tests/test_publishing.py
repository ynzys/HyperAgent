from __future__ import annotations

import asyncio
import shutil
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import Request
from publisher_http import urlopen
from urllib.error import HTTPError

import pytest

from app import publisher_server as publishing
from app.publisher_server import LocalPublisher
from app.publishing import PublisherClient, create_publishing_bundle


@pytest.fixture
def website(tmp_path):
    project = tmp_path / "project"
    site = project / "site"
    (site / "assets").mkdir(parents=True)
    (site / "index.html").write_text('<link rel="stylesheet" href="assets/style.css"><h1>Published</h1>', encoding="utf-8")
    (site / "assets" / "style.css").write_text("h1 { color: navy; }", encoding="utf-8")
    (site / ".env").write_text("SECRET=private", encoding="utf-8")
    (site / "server.py").write_text("private", encoding="utf-8")
    return project, site


def test_snapshot_update_restart_and_unpublish(website, tmp_path):
    project, site = website
    publisher = LocalPublisher(tmp_path / "data" / "published", port=0)
    publisher.start()
    try:
        result = publisher.publish(project, "project-1", "site", title="Example")
        publication_id = result["publication_id"]
        url = result["url"]
        assert result["file_count"] == 2
        with urlopen(url) as response:
            assert b"Published" in response.read()
            assert "sandbox" in response.headers["Content-Security-Policy"]
            assert response.headers.get("Access-Control-Allow-Origin") is None
        with urlopen(url.replace("index.html", "assets/style.css")) as response:
            assert b"navy" in response.read()
        with urlopen(Request(url, method="HEAD")) as response:
            assert response.read() == b""
        (site / "index.html").write_text("<h1>Updated</h1>", encoding="utf-8")
        updated = publisher.publish(project, "project-1", "site", publication_id=publication_id)
        assert updated["url"] == url
        assert updated["created_at"] == result["created_at"]
        assert updated["title"] == "Example"
        shutil.rmtree(project)
        with urlopen(url) as response:
            assert b"Updated" in response.read()
    finally:
        publisher.stop()
    restarted = LocalPublisher(publisher.root, publisher.port)
    restarted.start()
    try:
        with urlopen(url) as response:
            assert b"Updated" in response.read()
        assert restarted.list_sites("project-1")["publications"][0]["publication_id"] == publication_id
        restarted.unpublish(publication_id, "project-1")
        with pytest.raises(HTTPError) as error:
            urlopen(url)
        assert error.value.code == 404
    finally:
        restarted.stop()


def test_paths_ownership_metadata_and_failed_update(website, tmp_path, monkeypatch):
    project, site = website
    publisher = LocalPublisher(tmp_path / "published")
    record = publisher.publish(project, "owner", "site/index.html")
    publication_id = record["publication_id"]
    for path in ("metadata.json", ".env", "server.py", "../metadata.json", "%2e%2e/metadata.json", "C:/Windows/win.ini", "..\\metadata.json"):
        with pytest.raises((ValueError, OSError)):
            publisher.read_url(f"/published/{publication_id}/{path}")
    with pytest.raises(ValueError, match="current project"):
        publisher.publish(project, "owner", "../")
    with pytest.raises(ValueError, match="belong"):
        publisher.unpublish(publication_id, "other")
    with pytest.raises(ValueError, match="belong"):
        publisher.publish(project, "other", "site", publication_id=publication_id)
    assert publisher.list_sites("other") == {"publications": []}
    monkeypatch.setattr(publishing, "MAX_PUBLISH_BYTES", 1)
    with pytest.raises(ValueError, match="limit"):
        publisher.publish(project, "owner", "site", publication_id=publication_id)
    assert b"Published" in publisher.read_url(record["url"])[0]


def test_tools_require_approval_for_mutations(website, tmp_path):
    project, _ = website
    publisher = LocalPublisher(tmp_path / "published", port=0)
    from unittest.mock import Mock
    client = Mock(wraps=publisher)
    bundle = create_publishing_bundle(client, project, "owner")
    assert bundle.approval_tool_names == {"publish_website", "unpublish_website"}
    assert "do not create a temporary verification file/script" in bundle.system_prompt_instructions[0]
    tools = {tool.name: tool for tool in bundle.tools}
    publisher.start()
    try:
        result = tools["publish_website"].invoke({"source_path": "site"})
        assert "url" in result
        listing = tools["list_published_websites"].invoke({})["publications"]
        assert listing[0]["check"]["ok"] is True
        assert urlsplit(listing[0]["url"]).port == publisher.port
        assert tools["unpublish_website"].invoke({"publication_id": result["publication_id"]})["active"] is False
    finally:
        publisher.stop()


@pytest.mark.parametrize("mode", ["web", "desktop"])
def test_web_chat_run_receives_builtin_publishing_tools(website, tmp_path, monkeypatch, mode):
    from app.models import RuntimeEvent, RunStatus
    from app.service import RuntimeService
    from app.store import Store

    async def scenario():
        monkeypatch.setenv("HYPERAGENT_MODE", mode)
        project_path, _ = website
        store = Store(tmp_path / "data" / "foundation.sqlite3")
        project = store.open_project(str(project_path))
        conversation = store.create_conversation(project.id)
        service = RuntimeService(store)
        captured = []

        class Adapter:
            async def start(self, request):
                captured.append(request)
                yield RuntimeEvent(kind="completed")

        service.adapter = Adapter()
        _, run, _ = await service.start(conversation.id, "Publish my website")
        await service._tasks[run.id]
        assert store.run(run.id).status == RunStatus.SUCCEEDED
        names = {tool.name for tool in captured[0].builtin_tool_bundle.tools}
        assert {"publish_website", "unpublish_website", "list_published_websites"}.issubset(names)
        store.close()

    asyncio.run(scenario())
