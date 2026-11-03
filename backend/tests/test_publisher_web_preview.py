"""Web preview policy on the independent publisher, without real service ports."""
import json
from urllib.error import HTTPError
from urllib.request import Request

import pytest
from publisher_http import urlopen

from app.publisher_server import LocalPublisher
from app.publishing import PublisherClient


@pytest.fixture
def publisher(tmp_path):
    root = tmp_path / "published"
    root.mkdir()
    token = "test-publisher-token-" + "a" * 48
    (root / ".control-token").write_text(token, encoding="ascii")
    server = LocalPublisher(root, port=0)
    server.token = token
    server.start()
    yield server
    server.stop()


def test_web_preview_is_scoped_persistent_and_applies_to_existing_sites(publisher, tmp_path, monkeypatch):
    project = tmp_path / "project"
    project.mkdir()
    (project / "index.html").write_text("<h1>Preview</h1>")
    web = PublisherClient(publisher.root, publisher.port, tmp_path / "web-data", "web-development")
    other = PublisherClient(publisher.root, publisher.port, tmp_path / "other-web-data", "web-installed")
    desktop = PublisherClient(publisher.root, publisher.port, tmp_path / "desktop-data", "desktop-development")
    # Simulate a site created before preview registration existed.
    record = publisher.publish(project, web.scope + ":project", ".", source_environment=web.environment)
    other_record = publisher.publish(project, other.scope + ":project", ".", source_environment=other.environment)
    desktop_record = publisher.publish(project, desktop.scope + ":project", ".", source_environment=desktop.environment)
    monkeypatch.delenv("HYDROAGENT_WEB_PUBLIC_ORIGIN", raising=False)
    monkeypatch.setenv("HYDROAGENT_WEB_ORIGIN", "http://127.0.0.1:7174")
    web.start()
    monkeypatch.setenv("HYDROAGENT_WEB_PUBLIC_ORIGIN", "https://other.example.test/")
    other.start()
    desktop.start()
    registered = json.loads((publisher.root / ".preview-origins.json").read_text())
    assert registered == {web.scope: "http://127.0.0.1:7174", other.scope: "https://other.example.test"}

    for item, expected in (
        (record, "'self' http://127.0.0.1:7174"),
        (other_record, "'self' https://other.example.test"),
        (desktop_record, "'self'"),
    ):
        # Follow the stable URL through the per-site, version-pinned redirect.
        with urlopen(Request(item["url"], headers={"Origin": "https://untrusted.example"})) as response:
            assert response.read() == b"<h1>Preview</h1>"
            assert response.headers["Content-Security-Policy"].endswith("frame-ancestors " + expected)
            assert "sandbox allow-scripts allow-same-origin" in response.headers["Content-Security-Policy"]
            assert response.headers["Cross-Origin-Resource-Policy"] == "same-origin"
            assert response.headers.get("Access-Control-Allow-Origin") is None
            assert f"{item['publication_id']}.localhost" in response.url
            assert "/v/" in response.url
        with urlopen(Request(item["url"], method="HEAD")) as response:
            assert response.headers["Content-Security-Policy"].endswith("frame-ancestors " + expected)
            assert response.read() == b""

    restarted = LocalPublisher(publisher.root, publisher.port)
    assert restarted.frame_ancestors(record["url"]) == "'self' http://127.0.0.1:7174"
    # A configuration update applies to the old publication without copying it.
    monkeypatch.setenv("HYDROAGENT_WEB_PUBLIC_ORIGIN", "https://web.example.test")
    web.start()
    with urlopen(record["url"]) as response:
        assert response.headers["Content-Security-Policy"].endswith("frame-ancestors 'self' https://web.example.test")
    web.unpublish(record["publication_id"], "project")
    with pytest.raises(HTTPError) as error:
        urlopen(record["url"])
    assert error.value.code == 404


@pytest.mark.parametrize("origin", ["*", "null", "file:///tmp", "https://user:password@example.test", "https://example.test/page", "https://example.test?x=1", "https://example.test#fragment", "https://example.test;frame-src *", "https://example.test:99999"])
def test_preview_registration_rejects_invalid_csp_sources(publisher, origin):
    with pytest.raises(ValueError):
        publisher.control({"operation": "configure-preview", "owner": "a" * 64 + ":", "origin": origin})
    assert not (publisher.root / ".preview-origins.json").exists()


def test_browser_cannot_register_preview_origins(publisher):
    body = json.dumps({"operation": "configure-preview", "owner": "a" * 64 + ":", "origin": "https://evil.example"}).encode()
    url = f"http://127.0.0.1:{publisher.port}/_publisher/control"
    for headers in ({}, {"Authorization": "Bearer " + publisher.token, "Origin": "https://evil.example"}):
        with pytest.raises(HTTPError) as error:
            urlopen(Request(url, data=body, headers=headers))
        assert error.value.code == 403
    assert not (publisher.root / ".preview-origins.json").exists()
