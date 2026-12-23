from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request
from publisher_http import urlopen

import pytest

from app.product import PORTS
from app.publishing import PublisherClient, _publisher_process_options, create_publishing_bundle
from app.publisher_server import LocalPublisher


@pytest.fixture
def shared_publisher(tmp_path):
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    client = PublisherClient(tmp_path / "shared" / "published", port, tmp_path / "data", "desktop-development")
    yield client
    try:
        client.stop_service()
    except (OSError, RuntimeError):
        pass


def write_site(project: Path, content="<h1>Independent</h1>"):
    site = project / "site"
    site.mkdir(parents=True)
    (site / "index.html").write_text(content, encoding="utf-8")


def test_four_environments_share_one_process_and_isolate_ownership(shared_publisher, tmp_path):
    first = shared_publisher
    project = tmp_path / "project"
    write_site(project)
    clients = [PublisherClient(first.root, first.port, tmp_path / environment, environment) for environment in (
        "desktop-development", "desktop-installed", "web-development", "web-installed",
    )]
    # Concurrent startup exercises the OS-owned bootstrap lock, including token creation.
    with ThreadPoolExecutor(max_workers=4) as executor:
        statuses = list(executor.map(lambda client: client.ensure_running(), clients))
    assert len({status["pid"] for status in statuses}) == 1
    records = [client.publish(project, "same-project-id", "site") for client in clients]
    assert len({record["publication_id"] for record in records}) == 4
    for client, record in zip(clients, records):
        listed = client.list_sites("same-project-id")["publications"]
        assert len(listed) == 1
        assert listed[0]["publication_id"] == record["publication_id"]
        assert listed[0]["check"]["status"] == "available"
        assert record["source_environment"] == client.environment
    with pytest.raises(RuntimeError, match="belong"):
        clients[1].unpublish(records[0]["publication_id"], "same-project-id")
    with pytest.raises(RuntimeError, match="belong"):
        clients[1].publish(project, "same-project-id", "site", publication_id=records[0]["publication_id"])
    with pytest.raises(RuntimeError, match="belong"):
        clients[0].unpublish(records[0]["publication_id"], "different-project")
    # All snapshots can be accessed regardless of their originating host environment.
    for record in records:
        with urlopen(record["url"]) as response:
            assert b"Independent" in response.read()


def test_host_exit_restart_and_server_restart_keep_snapshot(shared_publisher, tmp_path):
    client = shared_publisher
    project = tmp_path / "project"
    write_site(project)
    # Start the publisher FROM a real short-lived host subprocess, rather than the pytest parent.
    code = """
import json, sys
from pathlib import Path
from app.publishing import PublisherClient, create_publishing_bundle
client = PublisherClient(Path(sys.argv[1]), int(sys.argv[2]), Path(sys.argv[3]), 'desktop-development')
tools = {tool.name: tool for tool in create_publishing_bundle(client, Path(sys.argv[4]), 'owner').tools}
print(json.dumps(tools['publish_website'].invoke({'source_path': 'site'})))
"""
    child = subprocess.run([sys.executable, "-c", code, str(client.root), str(client.port), str(client.data_root), str(project)],
                           cwd=Path(__file__).resolve().parents[1], capture_output=True, text=True, timeout=40)
    assert child.returncode == 0, child.stderr
    record = json.loads(child.stdout)
    assert "url" in record, record
    pid = client.status()["pid"]
    assert pid != os.getpid()
    with urlopen(record["url"]) as response:
        assert b"Independent" in response.read()
    restarted_host = PublisherClient(client.root, client.port, client.data_root, client.environment)
    assert restarted_host.ensure_running()["pid"] == pid
    (project / "site" / "index.html").write_text("<h1>Updated</h1>", encoding="utf-8")
    updated = restarted_host.publish(project, "owner", "site", publication_id=record["publication_id"])
    assert updated["url"] == record["url"]
    assert restarted_host.list_sites("owner")["publications"][0]["publication_id"] == record["publication_id"]
    restarted_host.unpublish(record["publication_id"], "owner")
    with pytest.raises(HTTPError) as error:
        urlopen(record["url"])
    assert error.value.code == 404
    republished = restarted_host.publish(project, "owner", "site", publication_id=record["publication_id"])
    assert republished["url"] == record["url"]


def test_control_requires_secret_and_rejects_browser_requests(shared_publisher):
    client = shared_publisher
    client.ensure_running()
    base = f"http://127.0.0.1:{client.port}"
    for path in ("/_publisher/status", "/.control-token", "/health", "/runtime/request-token"):
        with pytest.raises(HTTPError):
            urlopen(base + path)
    token = (client.root / ".control-token").read_text()
    for headers in ({}, {"Authorization": "Bearer wrong"}, {"Authorization": "Bearer " + token, "Origin": base}):
        request = Request(base + "/_publisher/control", data=b'{"operation":"shutdown"}', headers=headers)
        with pytest.raises(HTTPError) as error:
            urlopen(request)
        assert error.value.code == 403
    assert client.status()["service"] == "hyperagent-publisher"


def test_spawned_publisher_inherits_configured_public_listener(shared_publisher, monkeypatch):
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        public_port = probe.getsockname()[1]
    monkeypatch.setenv("HYPERAGENT_PUBLISH_PUBLIC_HOST", "0.0.0.0")
    monkeypatch.setenv("HYPERAGENT_PUBLISH_PUBLIC_PORT", str(public_port))

    status = shared_publisher.ensure_running()

    assert status["port"] == shared_publisher.port
    assert status["public_listener"] == f"0.0.0.0:{public_port}"


def test_shutdown_response_is_delivered_before_publisher_stops(shared_publisher):
    client = shared_publisher
    client.ensure_running()

    assert client.stop_service() == {"ok": True}
    with pytest.raises((OSError, RuntimeError)):
        client.status()


def test_restart_replaces_publisher_process_and_keeps_published_site(shared_publisher, tmp_path):
    client = shared_publisher
    project = tmp_path / "project"
    write_site(project)
    record = client.publish(project, "owner", "site")
    previous_pid = client.status()["pid"]

    status = client.restart_service()

    assert status["state"] == "running"
    assert status["pid"] != previous_pid
    assert client.list_sites("owner")["publications"][0]["publication_id"] == record["publication_id"]


def test_foreign_port_is_not_reused_or_killed(tmp_path):
    with socket.socket() as foreign:
        foreign.bind(("127.0.0.1", 0))
        port = foreign.getsockname()[1]
        foreign.listen()
        client = PublisherClient(tmp_path / "shared", port, tmp_path / "data", "web-development")
        # No token exists, so the status check fails immediately rather than contacting this socket.
        with pytest.raises(RuntimeError, match="occupied"):
            client.ensure_running()
        assert foreign.getsockname()[1] == port
    for port in {value for name, value in PORTS.items() if name != "publisher"}:
        with pytest.raises(ValueError, match="different"):
            PublisherClient(tmp_path / "shared", port, tmp_path / "data", "web-development")


def test_windows_publisher_flags_suppress_console_without_detaching():
    flags = _publisher_process_options("nt")["creationflags"]
    assert flags & getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
    assert flags & getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)
    assert not flags & getattr(subprocess, "DETACHED_PROCESS", 0x00000008)


def test_legacy_snapshots_are_copied_once_and_remain_manageable(shared_publisher, tmp_path):
    client = shared_publisher
    project = tmp_path / "project"
    write_site(project)
    old = LocalPublisher(client.data_root / "published", port=8867)
    record = old.publish(project, "owner", "site", source_environment="web-development")
    client.start()
    migrated = client.list_sites("owner")["publications"]
    assert len(migrated) == 1
    assert migrated[0]["publication_id"] == record["publication_id"]
    assert f":{client.port}/" in migrated[0]["url"]
    assert (old.root / record["publication_id"] / "metadata.json").exists()
    client.start()
    assert len(client.list_sites("owner")["publications"]) == 1
    client.unpublish(record["publication_id"], "owner")
    assert client.list_sites("owner")["publications"][0]["active"] is False


def test_publisher_entry_dispatch_does_not_start_host(tmp_path):
    code = """
import sys
from unittest.mock import patch
sys.argv = ['runtime_entry', '--publisher', '--root', 'unused', '--port', '8870']
import runtime_entry
with patch('app.publisher_server.main') as publisher, patch('uvicorn.run') as host:
    runtime_entry.main()
    publisher.assert_called_once()
    host.assert_not_called()
assert '--publisher' not in sys.argv
"""
    result = subprocess.run([sys.executable, "-c", code], cwd=Path(__file__).resolve().parents[1], capture_output=True, text=True, timeout=15)
    assert result.returncode == 0, result.stderr
