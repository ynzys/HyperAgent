from __future__ import annotations

import importlib

from fastapi.testclient import TestClient

from app.im import ImBinding, ImEndpoint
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


def test_fake_endpoint_binding_is_explicit_and_context_failure_can_be_retried(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv(env_name("DATA_DIR"), str(tmp_path / "data"))
    import app.main as main

    main = importlib.reload(main)
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    project = main.store.open_project(str(workspace))
    conversation = main.store.create_conversation(project.id)
    other_conversation = main.store.create_conversation(project.id)
    endpoint = ImEndpoint(
        provider="feishu",
        channel_id="fake-bot",
        subject_type="group",
        subject_id="product-room",
        display_name="Product room",
    )

    with TestClient(main.app) as client:
        registered = client.post("/im/fake/endpoints", json={"endpoint": endpoint.model_dump()})
        assert registered.status_code == 200
        discovered = client.get("/im/endpoints").json()["endpoints"]
        assert discovered[0]["binding"] is None
        assert discovered[0]["binding_conversation_title"] is None

        original_send = main.fake_im_transport.send
        fail_snapshot_once = True

        async def fail_snapshot_once_send(target, payload):
            nonlocal fail_snapshot_once
            if payload["kind"] == "binding.context_snapshot" and fail_snapshot_once:
                fail_snapshot_once = False
                raise RuntimeError("temporary fake delivery failure")
            await original_send(target, payload)

        monkeypatch.setattr(main.fake_im_transport, "send", fail_snapshot_once_send)
        bound = client.post(
            f"/im/conversations/{conversation.id}/bindings",
            json={"endpoint_key": endpoint.key},
        )
        assert bound.status_code == 200
        result = bound.json()
        assert result["join_status"] == "failed"
        assert "temporary fake delivery failure" in result["error"]
        assert result["snapshot"]["bindings"][0]["state"] == "active"
        assert [payload["kind"] for _target, payload in main.fake_im_transport.deliveries] == [
            "binding.joined", "binding.context_snapshot_failed",
        ]

        discovered = client.get("/im/endpoints").json()["endpoints"][0]
        assert discovered["binding_conversation_title"] == conversation.title
        assert "temporary fake delivery failure" in discovered["join_error"]

        conflict = client.post(
            f"/im/conversations/{other_conversation.id}/bindings",
            json={"endpoint_key": endpoint.key},
        )
        assert conflict.status_code == 409
        current = client.get(f"/im/conversations/{conversation.id}/bindings").json()
        assert current["bindings"][0]["conversation_id"] == conversation.id

        retry = client.post(
            f"/im/conversations/{conversation.id}/bindings/{endpoint.key}/retry-join",
        )
        assert retry.status_code == 200
        assert retry.json()["join_status"] == "delivered"
        assert client.get("/im/endpoints").json()["endpoints"][0]["join_error"] is None

        unbound = client.delete(
            f"/im/conversations/{conversation.id}/bindings",
            params={"endpoint_key": endpoint.key},
        )
        assert unbound.status_code == 200
        assert unbound.json()["removed"] == 1
        assert unbound.json()["snapshot"]["bindings"] == []


def test_bound_feishu_inbound_unbind_command_requires_confirmation(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv(env_name("DATA_DIR"), str(tmp_path / "data"))
    import app.main as main

    main = importlib.reload(main)
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    project = main.store.open_project(str(workspace))
    conversation = main.store.create_conversation(project.id)
    endpoint = ImEndpoint(
        provider="feishu",
        channel_id="fake-unbind-bot",
        subject_type="group",
        subject_id="unbind-room",
        display_name="Unbind room",
    )

    with TestClient(main.app) as client:
        assert client.post("/im/fake/endpoints", json={"endpoint": endpoint.model_dump()}).status_code == 200
        client.portal.call(main.im_gateway.bind_endpoint, endpoint, conversation.id)

        async def accept_ordinary(*_args, **_kwargs):
            return {"accepted": True}

        monkeypatch.setattr(main.conversation_ingress, "accept", accept_ordinary)
        ordinary = client.portal.call(
            main._handle_feishu_inbound, endpoint, "platform-ordinary", "请帮我解绑",
        )
        assert ordinary == {"accepted": True}
        assert client.portal.call(main.im_binding_registry.binding_for_endpoint, endpoint.key) is not None

        requested = client.portal.call(
            main._handle_feishu_inbound, endpoint, "platform-request", "解绑",
        )
        assert requested == {"unbind": "confirmation_required"}
        assert client.portal.call(main.im_binding_registry.binding_for_endpoint, endpoint.key) is not None

        confirmed = client.portal.call(
            main._handle_feishu_inbound, endpoint, "platform-confirm", "确认解绑",
        )
        assert confirmed == {"unbind": "completed"}
        assert client.portal.call(main.im_binding_registry.binding_for_endpoint, endpoint.key) is None


def test_proactive_recipient_query_and_bind_route(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv(env_name("DATA_DIR"), str(tmp_path / "data"))
    import app.main as main

    main = importlib.reload(main)
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    project = main.store.open_project(str(workspace))
    conversation = main.store.create_conversation(project.id)
    main.store.save_im_channel_configuration(
        configuration_id="channel-config",
        provider="feishu",
        channel_id="bot_a",
        enabled=True,
        configuration={"name": "产品助手", "app_id": "cli_bot_a"},
    )
    endpoint = ImEndpoint(
        provider="feishu",
        channel_id="bot_a",
        subject_type="direct",
        subject_id="ou_alice",
        channel_name="产品助手",
        display_name="Alice",
    )
    binding = ImBinding(
        endpoint=endpoint,
        conversation_id=conversation.id,
        generation=1,
        state="active",
        bound_at="2026-09-23T00:00:00Z",
    )

    async def list_recipients(_channel_id, *, query="", limit=100, subject_type="all"):
        assert limit == 100
        if subject_type == "group":
            assert query == ""
            return [{
                "subject_id": "oc_product",
                "subject_type": "group",
                "display_name": "产品群",
                "description": "研发讨论",
                "email": None,
                "department_ids": [],
            }]
        assert query == "Ali"
        assert subject_type == "all"
        return [{
            "subject_id": "ou_alice",
            "subject_type": "direct",
            "display_name": "Alice",
            "email": "alice@example.com",
            "department_ids": ["0"],
        }]

    async def proactive_bind(_endpoint, conversation_id, text):
        assert conversation_id == conversation.id
        assert text == "hello Alice"
        return {
            "binding": binding,
            "transferred": False,
            "previous_conversation_id": None,
        }

    monkeypatch.setattr(main.feishu_im_transport, "list_recipients", list_recipients)
    monkeypatch.setattr(main.im_gateway, "proactive_bind", proactive_bind)

    with TestClient(main.app) as client:
        recipients = client.get("/im/channels/feishu/bot_a/recipients", params={"query": "Ali"})
        assert recipients.status_code == 200
        assert recipients.json()["recipients"][0]["subject_id"] == "ou_alice"
        groups = client.get("/im/channels/feishu/bot_a/recipients", params={"subject_type": "group"})
        assert groups.status_code == 200
        assert groups.json()["recipients"][0]["subject_type"] == "group"

        response = client.post(
            f"/im/conversations/{conversation.id}/im/proactive-bind",
            json={
                "channel_id": "bot_a",
                "subject_type": "direct",
                "subject_id": "ou_alice",
                "display_name": "Alice",
                "text": "hello Alice",
            },
        )
        assert response.status_code == 200
        assert response.json()["endpoint"]["subject_id"] == "ou_alice"
        assert response.json()["endpoint"]["display_name"] == "飞书 · Alice"
        assert response.json()["binding"]["state"] == "active"

        async def fail_proactive(*_args, **_kwargs):
            raise RuntimeError("recipient unavailable")

        monkeypatch.setattr(main.im_gateway, "proactive_bind", fail_proactive)
        failed = client.post(
            f"/im/conversations/{conversation.id}/im/proactive-bind",
            json={"channel_id": "bot_a", "subject_id": "ou_alice", "text": "retry"},
        )
        assert failed.status_code == 409
        assert failed.json()["detail"]["code"] == "im_proactive_send_failed"
