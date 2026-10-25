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
            assert canonical.hostname == a["publication_id"] + ".localhost"
            assert "/v/" in canonical.path
            assert response.headers["Cross-Origin-Resource-Policy"] == "same-origin"
            assert response.headers["Origin-Agent-Cluster"] == "?1"
            assert response.headers.get("Access-Control-Allow-Origin") is None
            assert "frame-ancestors 'self'" in response.headers["Content-Security-Policy"]
        # Replacing only the path must not expose B under A's origin.
        request = Request(b["url"], headers={"Host": canonical.netloc})
        with pytest.raises(HTTPError) as error:
            urlopen(request)
        assert error.value.code == 404
        # Neither an attacker-supplied Host nor the shared origin can serve script bytes.
        with pytest.raises(HTTPError):
            urlopen(Request(a["url"], headers={"Host": "attacker.invalid"}))
        assert server.document_url(a["url"], f"127.0.0.1:{server.port}").startswith(f"http://{canonical.netloc}/")
    finally:
        server.stop()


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
        assert client.list_sites("owner")["publications"] == [record]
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
