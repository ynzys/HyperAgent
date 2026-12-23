from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import threading
from urllib.error import HTTPError
from urllib.parse import urljoin, urlsplit
from urllib.request import Request

import pytest

from app import publisher_server
from app.publisher_server import LocalPublisher
from app.publishing import PublisherClient
from publisher_http import urlopen


def write_site(project: Path, script: str = "old"):
    site = project / "site"
    site.mkdir(parents=True, exist_ok=True)
    (site / "index.html").write_text(f'<script type="module" src="{script}.js"></script>')
    (site / f"{script}.js").write_text(script)
    return site


def test_origins_are_separate_and_wrong_host_cannot_read_other_site(tmp_path):
    project = tmp_path / "project"
    write_site(project)
    server = LocalPublisher(tmp_path / "published", 0)
    server.start()
    try:
        a = server.publish(project, "owner", "site")
        b = server.publish(project, "owner", "site")
        with urlopen(a["url"]) as response:
            canonical = urlsplit(response.url)
            assert canonical.hostname == "127.0.0.1"
            assert "/v/" in canonical.path
            assert response.headers["Cross-Origin-Resource-Policy"] == "same-origin"
            assert response.headers["Origin-Agent-Cluster"] == "?1"
            assert response.headers.get("Access-Control-Allow-Origin") is None
            assert "frame-ancestors 'self'" in response.headers["Content-Security-Policy"]
        # Local mode shares the loopback origin; each site's page remains sandboxed.
        with urlopen(Request(b["url"], headers={"Host": canonical.netloc})) as response:
            assert response.status == 200
        with pytest.raises(HTTPError):
            urlopen(Request(a["url"], headers={"Host": "attacker.invalid"}))
        assert server.document_url(a["url"], f"127.0.0.1:{server.port}").startswith(f"http://{canonical.netloc}/")
    finally:
        server.stop()


def test_local_publication_keeps_links_on_ipv4_loopback(tmp_path):
    project = tmp_path / "project"
    write_site(project)
    server = LocalPublisher(tmp_path / "published", 0)
    server.start()
    try:
        record = server.publish(project, "owner", "site")
        parsed = urlsplit(record["url"])
        assert parsed.hostname == "127.0.0.1"
        assert server._public_listener_key is None
        with urlopen(record["url"]) as response:
            assert response.url.startswith(f"http://127.0.0.1:{server.port}/published/")
            assert response.status == 200
    finally:
        server.stop()


def test_publication_ip_mode_uses_path_and_opaque_origin_policy(tmp_path):
    project = tmp_path / "project"
    write_site(project)
    server = LocalPublisher(tmp_path / "published", 0)
    server.start()
    try:
        configured = server.configure_publication_origin("ip", f"http://127.0.0.1:{server.port}")
        assert configured["mode"] == "ip"
        assert server._public_listener_key == ("127.0.0.1", server.port)
        assert server._public_server is None
        first = server.publish(project, "owner", "site")
        second = server.publish(project, "owner", "site")
        assert first["url"].startswith(f"http://127.0.0.1:{server.port}/published/")
        assert server.list_sites("owner")["publications"][0]["check"]["status"] == "available"
        parsed = urlsplit(first["url"])
        canonical = server.document_url(parsed.path, parsed.netloc)
        assert canonical.startswith(f"http://127.0.0.1:{server.port}/published/{first['publication_id']}/v/")
        assert server.allows_same_origin(parsed.path) is False
        with urlopen(first["url"]) as response:
            assert "allow-same-origin" not in response.headers["Content-Security-Policy"]
        assert first["publication_id"] != second["publication_id"]
        with pytest.raises(ValueError, match="IP address"):
            server.configure_publication_origin("ip", "https://pages.example.test")
    finally:
        server.stop()


def test_configured_public_listener_serves_domain_sites_without_exposing_control(tmp_path):
    import socket

    project = tmp_path / "project"
    write_site(project)
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        public_port = probe.getsockname()[1]
    server = LocalPublisher(tmp_path / "published", 0, public_listener=("127.0.0.1", public_port))
    server.token = "test-control-token-" * 3
    server.start()
    try:
        server.configure_publication_origin("domain", "https://pages.example.test")
        record = server.publish(project, "owner", "site")
        assert server._public_listener_key == ("127.0.0.1", public_port)
        assert server.list_sites("owner")["publications"][0]["check"]["status"] == "available"

        target = urlsplit(server.document_url(urlsplit(record["url"]).path, urlsplit(record["url"]).netloc))
        public_request = Request(
            f"http://127.0.0.1:{public_port}{target.path}",
            headers={"Host": target.netloc},
        )
        with urlopen(public_request) as response:
            assert response.status == 200
            assert b"old.js" in response.read()

        status_path = "/_publisher/status"
        control = Request(
            f"http://127.0.0.1:{public_port}{status_path}",
            headers={"Host": f"127.0.0.1:{server.port}", "Authorization": "Bearer " + server.token},
        )
        with pytest.raises(HTTPError) as error:
            urlopen(control)
        assert error.value.code == 403

        # The container-facing listener is independent from the editable local/IP origin.
        server.configure_publication_origin("local", "")
        assert server._public_listener_key == ("127.0.0.1", public_port)
        assert server._public_server is not None
    finally:
        server.stop()


def test_public_listener_environment_requires_complete_valid_configuration(monkeypatch):
    monkeypatch.delenv(publisher_server._PUBLIC_LISTENER_HOST_ENV, raising=False)
    monkeypatch.delenv(publisher_server._PUBLIC_LISTENER_PORT_ENV, raising=False)
    assert publisher_server._configured_public_listener(8870) is None

    monkeypatch.setenv(publisher_server._PUBLIC_LISTENER_HOST_ENV, "0.0.0.0")
    with pytest.raises(ValueError, match="configured together"):
        publisher_server._configured_public_listener(8870)

    monkeypatch.setenv(publisher_server._PUBLIC_LISTENER_HOST_ENV, "not-an-address")
    monkeypatch.setenv(publisher_server._PUBLIC_LISTENER_PORT_ENV, "8871")
    with pytest.raises(ValueError, match="numeric IP address"):
        publisher_server._configured_public_listener(8870)

    monkeypatch.setenv(publisher_server._PUBLIC_LISTENER_HOST_ENV, "0.0.0.0")
    monkeypatch.setenv(publisher_server._PUBLIC_LISTENER_PORT_ENV, "8870")
    with pytest.raises(ValueError, match="different"):
        publisher_server._configured_public_listener(8870)

    monkeypatch.setenv(publisher_server._PUBLIC_LISTENER_PORT_ENV, "8871")
    assert publisher_server._configured_public_listener(8870) == ("0.0.0.0", 8871)


def test_ip_mode_binds_selected_address_and_removes_listener_when_switched(tmp_path):
    project = tmp_path / "project"
    write_site(project)
    server = LocalPublisher(tmp_path / "published", 0)
    server.token = "test-control-token-" * 3
    server.start()
    try:
        configured = server.configure_publication_origin("ip", "http://127.0.0.2")
        assert configured["base_url"] == "http://127.0.0.2"
        assert server._public_listener_key == ("127.0.0.2", server.port)
        record = server.publish(project, "owner", "site")
        assert record["url"].startswith(f"http://127.0.0.2:{server.port}/published/")
        assert server.list_sites("owner")["publications"][0]["check"]["status"] == "available"
        server._public_listener_key = None
        assert server.list_sites("owner")["publications"][0]["check"]["status"] == "listener_unavailable"
        server._public_listener_key = ("127.0.0.2", server.port)
        with urlopen(record["url"]) as response:
            assert b"old.js" in response.read()
        remote_control = Request(
            f"http://127.0.0.2:{server.port}/_publisher/status",
            headers={"Host": f"127.0.0.1:{server.port}", "Authorization": "Bearer " + server.token},
        )
        with pytest.raises(HTTPError) as error:
            urlopen(remote_control)
        assert error.value.code == 403

        server.configure_publication_origin("local", "")
        assert server._public_server is None
        assert server._public_listener_key is None
        assert server.publication_url(record["publication_id"], "index.html").startswith("http://127.0.0.1:")
    finally:
        server.stop()


def test_ip_mode_uses_configured_port_without_port_forwarding(tmp_path):
    import socket

    project = tmp_path / "project"
    write_site(project)
    server = LocalPublisher(tmp_path / "published", 0)
    server.start()
    try:
        with socket.socket() as probe:
            probe.bind(("127.0.0.2", 0))
            public_port = probe.getsockname()[1]
        server.configure_publication_origin("ip", f"http://127.0.0.2:{public_port}")
        assert server._public_listener_key == ("127.0.0.2", public_port)
        record = server.publish(project, "owner", "site")
        assert urlsplit(record["url"]).port == public_port
        with urlopen(record["url"]) as response:
            assert response.status == 200
    finally:
        server.stop()


def test_publication_domain_mode_uses_shared_origin_and_keeps_legacy_subdomains(tmp_path):
    project = tmp_path / "project"
    write_site(project)
    server = LocalPublisher(tmp_path / "published", 0)
    server.start()
    try:
        server.configure_publication_origin("domain", "https://pages.example.test")
        record = server.publish(project, "owner", "site")
        parsed = urlsplit(record["url"])
        assert parsed.port is None
        assert parsed.hostname == "pages.example.test"
        canonical = server.document_url(parsed.path, parsed.netloc)
        assert canonical.startswith(f"https://pages.example.test/published/{record['publication_id']}/v/")
        canonical_parsed = urlsplit(canonical)
        assert parsed.netloc == canonical_parsed.netloc
        assert server.document_url(canonical_parsed.path, canonical_parsed.netloc) is None
        assert server.document_url(canonical_parsed.path, canonical_parsed.hostname) is None
        assert server.document_url(canonical_parsed.path, "pages.example.test:443").startswith("https://pages.example.test/")
        assert server.document_url(canonical_parsed.path, f"{record['publication_id']}.pages.example.test").startswith("https://pages.example.test/")
        assert server.document_url(canonical_parsed.path, f"{record['publication_id']}.pages.example.test:443").startswith("https://pages.example.test/")
        assert server.allows_same_origin(parsed.path) is True

        request = Request(
            f"http://127.0.0.1:{server.port}{canonical_parsed.path}",
            headers={"Host": canonical_parsed.netloc},
        )
        with urlopen(request) as response:
            assert response.status == 200
            assert b"<script" in response.read()
    finally:
        server.stop()


def test_publication_domain_mode_keeps_non_default_port(tmp_path):
    project = tmp_path / "project"
    write_site(project)
    server = LocalPublisher(tmp_path / "published")
    server.configure_publication_origin("domain", "https://pages.example.test:8443")
    record = server.publish(project, "owner", "site")
    parsed = urlsplit(record["url"])
    assert parsed.netloc == "pages.example.test:8443"
    canonical = server.document_url(parsed.path, parsed.netloc)
    assert urlsplit(canonical).port == 8443


def test_open_document_keeps_revision_assets_and_unpublish_revokes_all(tmp_path):
    project = tmp_path / "project"
    site = write_site(project)
    (site / "same.js").write_text("old same-name contents")
    server = LocalPublisher(tmp_path / "published", 0)
    server.start()
    try:
        record = server.publish(project, "owner", "site")
        with urlopen(record["url"] + "?example=1") as response:
            old_document = response.url
            assert urlsplit(old_document).query == "example=1"
        (site / "old.js").unlink()
        write_site(project, "new")
        (site / "same.js").write_text("new same-name contents")
        assert server.publish(project, "owner", "site", publication_id=record["publication_id"])["url"] == record["url"]
        with urlopen(record["url"]) as response:
            new_document = response.url
            assert b"new.js" in response.read()
        assert urlsplit(new_document).path != urlsplit(old_document).path
        for name, expected in (("old.js", b"old"), ("same.js", b"old same-name contents")):
            with urlopen(urljoin(old_document, name)) as response:
                assert response.read() == expected
        with urlopen(urljoin(new_document, "same.js")) as response:
            assert response.read() == b"new same-name contents"
        server.unpublish(record["publication_id"], "owner")
        listing = server.list_sites("owner")["publications"]
        assert listing[0]["check"]["status"] == "unpublished"
        for url in (record["url"], old_document, new_document, urljoin(old_document, "old.js")):
            with pytest.raises(HTTPError) as error:
                urlopen(url)
            assert error.value.code == 404
    finally:
        server.stop()


def test_copying_update_does_not_block_read_list_or_another_publication(tmp_path, monkeypatch):
    project = tmp_path / "project"
    write_site(project)
    server = LocalPublisher(tmp_path / "published")
    original = server.publish(project, "owner", "site")
    entered, release = threading.Event(), threading.Event()
    copy = publisher_server.shutil.copyfile

    def paused_copy(source, destination):
        if threading.current_thread().name.startswith("slow-publisher"):
            entered.set()
            assert release.wait(10)
        return copy(source, destination)

    monkeypatch.setattr(publisher_server.shutil, "copyfile", paused_copy)
    with ThreadPoolExecutor(thread_name_prefix="slow-publisher") as writers, ThreadPoolExecutor() as readers:
        update = writers.submit(server.publish, project, "owner", "site", publication_id=original["publication_id"])
        try:
            assert entered.wait(5)
            assert b"old.js" in readers.submit(server.read_url, original["url"]).result(timeout=2)[0]
            assert readers.submit(server.list_sites, "owner").result(timeout=2)["publications"]
            assert readers.submit(server.publish, project, "owner", "site").result(timeout=2)["active"]
            # A stage is outside the publicly addressable site tree.
            assert list(server.root.glob(".stage-*"))
        finally:
            release.set()
        assert update.result(timeout=5)["active"]


def test_failed_commit_cannot_expose_uncommitted_revision(tmp_path, monkeypatch):
    project = tmp_path / "project"
    site = write_site(project)
    server = LocalPublisher(tmp_path / "published")
    record = server.publish(project, "owner", "site")
    before = server._metadata(record["publication_id"])
    write_site(project, "new")

    def fail_save(*_args):
        raise OSError("commit failed")

    monkeypatch.setattr(server, "_save_metadata", fail_save)
    with pytest.raises(OSError, match="commit failed"):
        server.publish(project, "owner", "site", publication_id=record["publication_id"])
    assert b"old.js" in server.read_url(record["url"])[0]
    versions = server.root / record["publication_id"] / "versions"
    for revision in versions.iterdir():
        if revision.name != before["revision"]:
            with pytest.raises(ValueError, match="Unknown revision"):
                server.read_url(f'/published/{record["publication_id"]}/v/{revision.name}/index.html')


def test_migration_markers_survive_restart_and_bad_records_do_not_block_retry(tmp_path):
    project = tmp_path / "project"
    write_site(project)
    legacy = LocalPublisher(tmp_path / "legacy")
    shared = LocalPublisher(tmp_path / "shared")
    first = legacy.publish(project, "owner", "site")
    assert shared.migrate(legacy.root, "scope", "web-development")["migrated"] == [first["publication_id"]]
    (legacy.root / first["publication_id"] / "metadata.json").write_text("{broken")
    bad = legacy.publish(project, "owner", "site")
    bad_metadata = legacy.root / bad["publication_id"] / "metadata.json"
    valid_metadata = bad_metadata.read_text()
    bad_metadata.write_text("{broken")
    good = legacy.publish(project, "owner", "site")
    restarted = LocalPublisher(shared.root)
    result = restarted.migrate(legacy.root, "scope", "web-development")
    assert result["migrated"] == [good["publication_id"]]
    assert [warning["publication_id"] for warning in result["warnings"]] == [bad["publication_id"]]
    assert len(restarted.list_sites("scope:owner")["publications"]) == 2
    bad_metadata.write_text(valid_metadata)
    result = restarted.migrate(legacy.root, "scope", "web-development")
    assert result == {"migrated": [bad["publication_id"]], "warnings": []}
    assert restarted.migrate(legacy.root, "scope", "web-development") == {"migrated": [], "warnings": []}


def test_bad_legacy_data_does_not_disable_client_tools(tmp_path):
    import socket

    project = tmp_path / "project"
    write_site(project)
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    client = PublisherClient(tmp_path / "shared", port, tmp_path / "data", "web-development")
    bad = client.data_root / "published" / "0123456789abcdef"
    bad.mkdir(parents=True)
    (bad / "metadata.json").write_text("{broken")
    try:
        record = client.publish(project, "owner", "site")
        listed = client.list_sites("owner")["publications"]
        assert len(listed) == 1
        assert listed[0]["publication_id"] == record["publication_id"]
        assert listed[0]["check"]["status"] == "available"
        assert client.unpublish(record["publication_id"], "owner")["active"] is False
    finally:
        client.stop_service()


def test_pre_marker_import_is_recognized_and_foreign_collision_is_reported(tmp_path):
    project = tmp_path / "project"
    write_site(project)
    legacy = LocalPublisher(tmp_path / "legacy")
    shared = LocalPublisher(tmp_path / "shared")
    imported = legacy.publish(project, "owner", "site")
    source = legacy.root / imported["publication_id"]
    destination = shared.root / imported["publication_id"]
    publisher_server.shutil.copytree(source, destination)
    metadata = destination / "metadata.json"
    record = json.loads(metadata.read_text())
    record["project_id"] = "scope:owner"
    metadata.write_text(json.dumps(record))
    (source / "metadata.json").write_text("{broken")
    assert shared.migrate(legacy.root, "scope", "web-development") == {"migrated": [], "warnings": []}
    # A different host scope must never claim or overwrite this snapshot.
    result = shared.migrate(legacy.root, "other-scope", "desktop-development")
    assert len(result["warnings"]) == 1
    assert "collision" in result["warnings"][0]["error"]
    assert shared._metadata(imported["publication_id"])["project_id"] == "scope:owner"


def test_unpublish_waits_for_same_site_update_and_remains_revoked(tmp_path, monkeypatch):
    from concurrent.futures import TimeoutError

    project = tmp_path / "project"
    write_site(project)
    server = LocalPublisher(tmp_path / "published")
    record = server.publish(project, "owner", "site")
    copying, release, revoking = threading.Event(), threading.Event(), threading.Event()
    original_copy = publisher_server.shutil.copyfile

    def paused_copy(source, destination):
        copying.set()
        assert release.wait(5)
        return original_copy(source, destination)

    def revoke():
        revoking.set()
        return server.unpublish(record["publication_id"], "owner")

    monkeypatch.setattr(publisher_server.shutil, "copyfile", paused_copy)
    with ThreadPoolExecutor(max_workers=2) as executor:
        update = executor.submit(server.publish, project, "owner", "site", publication_id=record["publication_id"])
        try:
            assert copying.wait(3)
            unpublish = executor.submit(revoke)
            assert revoking.wait(3)
            with pytest.raises(TimeoutError):
                unpublish.result(timeout=0.1)
        finally:
            release.set()
        assert update.result(timeout=3)["active"]
        assert unpublish.result(timeout=3)["active"] is False
        with pytest.raises(ValueError, match="unpublished"):
            server.read_url(record["url"])
