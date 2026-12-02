from __future__ import annotations

import importlib

from fastapi.testclient import TestClient

from app.product import env_name


def test_feishu_channel_settings_keep_credentials_out_of_sqlite_and_generic_env(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv(env_name("DATA_DIR"), str(tmp_path / "data"))
    import app.main as main

    main = importlib.reload(main)

    async def no_network_reload():
        return None

    monkeypatch.setattr(main, "_reload_feishu_channels", no_network_reload)
    with TestClient(main.app) as client:
        missing = client.post("/im/channels/feishu", json={
            "name": "Ops bot", "app_id": "cli_ops", "enabled": True,
        })
        assert missing.status_code == 422
        assert client.get("/im/channels").json()["channels"] == []

        created = client.post("/im/channels/feishu", json={
            "name": "Ops bot",
            "app_id": "cli_ops",
            "app_secret": "local-secret-do-not-store-in-db",
            "verification_token": "verify-token",
            "encrypt_key": "encrypt-key",
            "enabled": False,
        })
        assert created.status_code == 200
        response = created.json()
        channel_id = response["channel_id"]
        assert response["app_secret_configured"] is True
        assert response["verification_token_configured"] is True
        assert response["encrypt_key_configured"] is True
        assert "app_secret" not in response

        row = main.store.conn.execute(
            "SELECT configuration_json FROM im_channel_configurations WHERE channel_id = ?",
            (channel_id,),
        ).fetchone()
        assert "local-secret-do-not-store-in-db" not in row["configuration_json"]
        assert main.local_env.value(main._feishu_secret_env_name(channel_id)) == "local-secret-do-not-store-in-db"

        listed = client.get("/im/channels").json()["channels"]
        assert listed[0]["channel_id"] == channel_id
        assert "app_secret" not in listed[0]
        managed_variables = client.get("/environment-settings").json()["variables"]
        assert all(not item["name"].startswith("HYPERAGENT_IM_FEISHU_") for item in managed_variables)

        enabled = client.patch(f"/im/channels/feishu/{channel_id}", json={
            "name": "Ops bot",
            "app_id": "cli_ops",
            "app_secret": "",
            "enabled": True,
        })
        assert enabled.status_code == 200
        assert enabled.json()["enabled"] is True
        assert enabled.json()["verification_token_configured"] is True
        assert enabled.json()["encrypt_key_configured"] is True
        assert main.local_env.value(main._feishu_secret_env_name(channel_id)) == "local-secret-do-not-store-in-db"

        runtime_disabled = client.patch(f"/im/channels/feishu/{channel_id}/enabled", json={"enabled": False})
        assert runtime_disabled.status_code == 200
        assert runtime_disabled.json()["enabled"] is False
        assert main.store.im_channel_configuration("feishu", channel_id)["enabled"] is True

        runtime_enabled = client.patch(f"/im/channels/feishu/{channel_id}/enabled", json={"enabled": True})
        assert runtime_enabled.status_code == 200
        assert runtime_enabled.json()["enabled"] is True
        assert main.store.im_channel_configuration("feishu", channel_id)["enabled"] is True

        deleted = client.delete(f"/im/channels/feishu/{channel_id}")
        assert deleted.status_code == 200
        assert main.local_env.value(main._feishu_secret_env_name(channel_id)) == ""
        assert main.store.im_channel_configurations("feishu") == []


def test_feishu_settings_reject_unknown_channel_updates(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv(env_name("DATA_DIR"), str(tmp_path / "data"))
    import app.main as main

    main = importlib.reload(main)
    with TestClient(main.app) as client:
        response = client.patch("/im/channels/feishu/missing", json={
            "name": "Missing", "app_id": "cli_missing", "enabled": False,
        })
    assert response.status_code == 404


def test_feishu_settings_reject_duplicate_app_id_but_allow_self_update(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv(env_name("DATA_DIR"), str(tmp_path / "data"))
    import app.main as main

    main = importlib.reload(main)

    async def no_network_reload():
        return None

    monkeypatch.setattr(main, "_reload_feishu_channels", no_network_reload)
    with TestClient(main.app) as client:
        first = client.post("/im/channels/feishu", json={
            "name": "Ops bot",
            "app_id": "cli_shared",
            "app_secret": "secret-1",
            "enabled": False,
        })
        assert first.status_code == 200
        first_id = first.json()["channel_id"]

        duplicate = client.post("/im/channels/feishu", json={
            "name": "Reports bot",
            "app_id": "cli_shared",
            "app_secret": "secret-2",
            "enabled": False,
        })
        assert duplicate.status_code == 409
        assert duplicate.json()["detail"]["code"] == "im_app_id_conflict"

        self_update = client.patch(f"/im/channels/feishu/{first_id}", json={
            "name": "Ops bot renamed",
            "app_id": "cli_shared",
            "enabled": False,
        })
        assert self_update.status_code == 200
        assert self_update.json()["channel_id"] == first_id

        second = client.post("/im/channels/feishu", json={
            "name": "Reports bot",
            "app_id": "cli_reports",
            "enabled": False,
        })
        assert second.status_code == 200
        second_id = second.json()["channel_id"]

        conflict_edit = client.patch(f"/im/channels/feishu/{second_id}", json={
            "name": "Reports bot",
            "app_id": "cli_shared",
            "enabled": False,
        })
        assert conflict_edit.status_code == 409
        assert conflict_edit.json()["detail"]["code"] == "im_app_id_conflict"


def test_im_binding_persistence_setting_is_opt_in_and_clears_saved_bindings(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv(env_name("DATA_DIR"), str(tmp_path / "data"))
    import app.main as main

    main = importlib.reload(main)
    assert main.store.application_settings().persist_im_bindings is False
    assert main.store.im_persisted_bindings() == []
    enabled = main.store.save_application_settings(persist_im_bindings=True)
    assert enabled.persist_im_bindings is True
    disabled = main.store.save_application_settings(persist_im_bindings=False)
    assert disabled.persist_im_bindings is False
    main.store.clear_im_persisted_bindings()
    assert main.store.im_persisted_bindings() == []
