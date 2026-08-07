import importlib

import pytest
from fastapi.testclient import TestClient


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("HYPERAGENT_DATA_DIR", str(tmp_path / "data"))
    import app.main as main

    main = importlib.reload(main)
    return TestClient(main.app), main


def test_unknown_host_write_is_rejected(client):
    c, _ = client
    response = c.post("/projects/open", json={"path": "C:/tmp/x"}, headers={"host": "evil.example:8765"})
    assert response.status_code == 404


def test_unknown_host_read_is_rejected(client):
    c, _ = client
    assert c.get("/health", headers={"host": "evil.example"}).status_code == 404


def test_write_without_token_is_forbidden(client):
    c, _ = client
    response = c.post(
        "/projects/open",
        json={"path": "C:/tmp/x"},
        headers={"X-HyperAgent-Request-Token": "wrong-token"},
    )
    assert response.status_code == 403


def test_write_with_token_passes_security_gates(client, tmp_path):
    c, main = client
    target = tmp_path / "proj"
    target.mkdir()
    response = c.post(
        "/projects/open",
        json={"path": str(target)},
        headers={"X-HyperAgent-Request-Token": main.RUNTIME_WRITE_TOKEN},
    )
    assert response.status_code == 200


def test_request_token_rejects_foreign_origin(client):
    c, _ = client
    response = c.get("/runtime/request-token", headers={"origin": "http://evil.example:7173"})
    assert response.status_code == 403


def test_request_token_allows_known_origin_and_absent_origin(client):
    c, _ = client
    assert c.get("/runtime/request-token", headers={"origin": "http://127.0.0.1:7173"}).status_code == 200
    assert c.get("/runtime/request-token").status_code == 200


def test_api_key_reveal_requires_token(client):
    c, main = client
    token = {"X-HyperAgent-Request-Token": main.RUNTIME_WRITE_TOKEN}
    created = c.post(
        "/model-profiles",
        json={"name": "p", "base_url": "https://api.example/v1", "model": "m", "api_key": "sk-test"},
        headers=token,
    )
    assert created.status_code == 200
    profile_id = created.json()["id"]
    missing = c.get(
        f"/model-profiles/{profile_id}/api-key",
        headers={"X-HyperAgent-Request-Token": "wrong-token"},
    )
    assert missing.status_code == 403
    revealed = c.get(f"/model-profiles/{profile_id}/api-key", headers=token)
    assert revealed.status_code == 200
    assert revealed.json()["api_key"] == "sk-test"
