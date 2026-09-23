from __future__ import annotations

import importlib

from fastapi.testclient import TestClient

from app.im import ImEndpoint
from app.product import env_name


def test_im_binding_snapshot_is_ephemeral_and_routes_are_registered(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv(env_name("DATA_DIR"), str(tmp_path / "data"))
    import app.main as main

    main = importlib.reload(main)
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    project = main.store.open_project(str(workspace))
    conversation = main.store.create_conversation(project.id)
    endpoint = ImEndpoint(
        provider="feishu",
        channel_id="bot-a",
        subject_type="direct",
        subject_id="user-a",
        display_name="User A",
    )

    with TestClient(main.app) as client:
        assert client.get(f"/im/conversations/{conversation.id}/bindings").json()["bindings"] == []
        client.portal.call(main.im_binding_registry.bind, endpoint, conversation.id)
        response = client.get(f"/im/conversations/{conversation.id}/bindings")
        assert response.status_code == 200
        assert response.json()["bindings"][0]["endpoint"]["provider"] == "feishu"
        assert response.json()["bindings"][0]["conversation_id"] == conversation.id
        assert response.json()["bindings"][0]["state"] == "joining"
        assert response.json()["revision"] == 1
        batch = client.get("/im/bindings", params=[("conversation_ids", conversation.id)])
        assert batch.status_code == 200
        assert batch.json()[0]["bindings"][0]["conversation_id"] == conversation.id

    registered = {getattr(route, "path", None) for route in main.app.routes}
    assert "/im/conversations/{conversation_id}/bindings" in registered
    assert "/im/bindings" in registered
    assert "/im/events" in registered
