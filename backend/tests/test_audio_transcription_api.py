from __future__ import annotations

import importlib

from fastapi.testclient import TestClient

from app.product import env_name


def test_audio_profile_requires_key_to_activate_and_cleans_renamed_key(tmp_path, monkeypatch):
    monkeypatch.setenv(env_name("DATA_DIR"), str(tmp_path / "data"))
    import app.main as main

    main = importlib.reload(main)
    with TestClient(main.app) as client:
        saved = client.post("/audio-transcription-profiles", json={
            "name": "Test ASR",
            "base_url": "https://asr.example/v1",
            "model": "whisper-1",
            "api_key_env": "HYDROAGENT_AUDIO_OLD_KEY",
            "protocol": "openai_compatible",
        })
        assert saved.status_code == 200
        profile_id = saved.json()["id"]

        missing_key = client.post(f"/audio-transcription-profiles/{profile_id}/activate")
        assert missing_key.status_code == 400

        configured = client.post("/audio-transcription-profiles", json={
            "id": profile_id,
            "name": "Test ASR",
            "base_url": "https://asr.example/v1",
            "model": "whisper-1",
            "api_key_env": "HYDROAGENT_AUDIO_OLD_KEY",
            "api_key": "old-secret",
            "protocol": "openai_compatible",
        })
        assert configured.status_code == 200
        assert client.post(f"/audio-transcription-profiles/{profile_id}/activate").status_code == 200

        renamed = client.post("/audio-transcription-profiles", json={
            "id": profile_id,
            "name": "Test ASR",
            "base_url": "https://asr.example/v1",
            "model": "whisper-1",
            "api_key_env": "HYDROAGENT_AUDIO_NEW_KEY",
            "protocol": "openai_compatible",
        })
        assert renamed.status_code == 200
        assert main.local_env.value("HYDROAGENT_AUDIO_OLD_KEY") == ""
        assert main.local_env.value("HYDROAGENT_AUDIO_NEW_KEY") == ""


def test_audio_profile_rename_does_not_remove_external_environment_key(tmp_path, monkeypatch):
    monkeypatch.setenv(env_name("DATA_DIR"), str(tmp_path / "data"))
    monkeypatch.setenv("HYDROAGENT_EXTERNAL_AUDIO_KEY", "external-secret")
    import app.main as main

    main = importlib.reload(main)
    with TestClient(main.app) as client:
        saved = client.post("/audio-transcription-profiles", json={
            "name": "Test ASR",
            "base_url": "https://asr.example/v1",
            "model": "whisper-1",
            "api_key_env": "HYDROAGENT_EXTERNAL_AUDIO_KEY",
            "protocol": "openai_compatible",
        })
        assert saved.status_code == 200
        profile_id = saved.json()["id"]
        renamed = client.post("/audio-transcription-profiles", json={
            "id": profile_id,
            "name": "Test ASR",
            "base_url": "https://asr.example/v1",
            "model": "whisper-1",
            "api_key_env": "HYDROAGENT_OTHER_AUDIO_KEY",
            "protocol": "openai_compatible",
        })
        assert renamed.status_code == 200
        assert main.local_env.value("HYDROAGENT_EXTERNAL_AUDIO_KEY") == ""
        assert main.os.environ["HYDROAGENT_EXTERNAL_AUDIO_KEY"] == "external-secret"
