from __future__ import annotations

import importlib.util
import socket
import threading
from pathlib import Path

import pytest
import yaml


ROOT = Path(__file__).resolve().parents[2]
DOCKER = ROOT / "deploy" / "docker"


def load_migration_module():
    spec = importlib.util.spec_from_file_location("hyperagent-docker-migration", DOCKER / "migrate_linux.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_docker_compose_publishes_a_separate_static_site_listener():
    document = yaml.safe_load((DOCKER / "compose.yaml").read_text(encoding="utf-8"))
    web = document["services"]["web"]

    assert web["ports"] == [
        "127.0.0.1:${WEB_PORT:-8866}:8866",
        "127.0.0.1:${PUBLISH_PORT:-8870}:18870",
    ]
    environment = web["environment"]
    assert str(environment["HYPERAGENT_PUBLISH_PORT"]) == "${PUBLISH_PORT:-8870}"
    assert str(environment["HYPERAGENT_PUBLISH_PUBLIC_HOST"]) == "0.0.0.0"
    assert str(environment["HYPERAGENT_PUBLISH_PUBLIC_PORT"]) == "18870"
    assert "PUBLISH_PORT=8870" in (DOCKER / ".env.example").read_text(encoding="utf-8")
    dockerfile = (DOCKER / "Dockerfile").read_text(encoding="utf-8")
    assert "HYPERAGENT_PUBLISH_PUBLIC_HOST=0.0.0.0" in dockerfile
    assert "HYPERAGENT_PUBLISH_PUBLIC_PORT=18870" in dockerfile


def test_docker_upgrade_scripts_guard_local_command_overrides():
    shell_script = (DOCKER / "upgrade.sh").read_text(encoding="utf-8")
    batch_script = (DOCKER / "upgrade.cmd").read_text(encoding="utf-8")
    for script in (shell_script, batch_script):
        assert "--from" in script
        assert "compose.override.yaml" in script
        assert "compose.override.yml" in script
        assert "--drop-previous-overrides" in script
        assert "HYPERAGENT_UPGRADE_ALLOW_COMMAND_OVERRIDE" in script
        assert "command" in script and "entrypoint" in script
        assert "refusing to start a different or empty deployment" in script


def test_migration_preserves_native_publish_port_and_rejects_container_collision(tmp_path, monkeypatch, capsys):
    module = load_migration_module()
    native = tmp_path / "native"
    (native / "data").mkdir(parents=True)
    (native / "projects").mkdir()
    for name in ("foundation.sqlite3", "web-security.sqlite3"):
        (native / "data" / name).write_bytes(b"database")
    config = tmp_path / "web.env"
    config.write_text(
        "HYPERAGENT_WEB_PORT=8866\n"
        "HYPERAGENT_PUBLISH_PORT=19001\n"
        "HYPERAGENT_WEB_PUBLIC_ORIGIN=https://agent.example.org\n"
        "HYPERAGENT_WEB_SMTP_HOST=smtp.example.org\n"
        "HYPERAGENT_WEB_SMTP_FROM=agent@example.org\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(module, "ROOT", native)
    monkeypatch.setattr(module, "CONFIG", config)

    settings, _ = module.configuration("hyperagent-web-migrated-test")

    assert settings["PUBLISH_PORT"] == "19001"
    assert "HYPERAGENT_PUBLISH_PORT" not in capsys.readouterr().out

    config.write_text(config.read_text(encoding="utf-8").replace("19001", "18870"), encoding="utf-8")
    with pytest.raises(ValueError, match="冲突"):
        module.configuration("hyperagent-web-migrated-test")


def test_migration_verifies_the_public_listener_refuses_control_requests():
    module = load_migration_module()
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen()
    port = listener.getsockname()[1]

    def respond():
        with listener:
            connection, _ = listener.accept()
            with connection:
                connection.recv(512)
                connection.sendall(b"HTTP/1.0 403 Forbidden\r\nContent-Length: 0\r\n\r\n")

    thread = threading.Thread(target=respond)
    thread.start()
    try:
        module.verify_publisher(port)
    finally:
        thread.join(timeout=5)
