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
            "enabled": False,
        })
        assert created.status_code == 200
        response = created.json()
        channel_id = response["channel_id"]
        assert response["app_secret_configured"] is True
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
        assert all(not item["name"].startswith("HYDROAGENT_IM_FEISHU_") for item in managed_variables)

        enabled = client.patch(f"/im/channels/feishu/{channel_id}", json={
            "name": "Ops bot",
            "app_id": "cli_ops",
            "app_secret": "",
            "enabled": True,
        })
        assert enabled.status_code == 200
        assert enabled.json()["enabled"] is True
        assert main.local_env.value(main._feishu_secret_env_name(channel_id)) == "local-secret-do-not-store-in-db"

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
