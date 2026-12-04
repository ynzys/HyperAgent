"""Desktop speech input must stay separate from conversation messages and files."""
import importlib

from fastapi.testclient import TestClient

from app.product import env_name


def test_desktop_voice_input_is_authenticated_temporary_and_does_not_send(tmp_path, monkeypatch):
    monkeypatch.setenv(env_name("DATA_DIR"), str(tmp_path / "data"))
    import app.main as main
    from app.attachments import voice_input
    from app.attachments.transcription import TranscriptionResult

    main = importlib.reload(main)
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    project = main.store.open_project(str(workspace))
    conversation = main.store.create_conversation(project.id)
    before = main.store.conversation_detail(conversation.id).model_dump(mode="json")
    checked_paths = []
    calls = []

    def validate(path, filename):
        assert filename == "voice.weba"
        assert path.read_bytes() == b"voice"
        checked_paths.append(path)
        return "audio/webm", 5

    def transcribe(**kwargs):
        calls.append(kwargs)
        return TranscriptionResult(text="Draft speech", segments=[], model="asr")

    monkeypatch.setattr(voice_input, "validate_audio_video", validate)
    monkeypatch.setattr(voice_input, "media_duration_milliseconds", lambda path: 1000)
    monkeypatch.setattr(voice_input, "scan_file", lambda path: None)
    monkeypatch.setattr(voice_input, "transcribe_audio", transcribe)
    monkeypatch.setattr(main.store, "active_audio_transcription_profile", lambda: {"model": "asr"})
    route = f"/conversations/{conversation.id}/voice-transcriptions"
    files = {"file": ("voice.weba", b"voice", "audio/webm")}
    client = TestClient(main.app)
    assert client.post(route, files=files, headers={main.RUNTIME_WRITE_TOKEN_HEADER: "wrong"}).status_code == 403
    assert client.post("/conversations/missing/voice-transcriptions", files=files).status_code == 404
    result = client.post(route, files=files)
    assert result.status_code == 200, result.text
    assert result.json() == {"text": "Draft speech"}
    assert len(calls) == 1
    assert checked_paths and all(not path.exists() for path in checked_paths)
    assert main.store.attachment_bytes_for_conversation(conversation.id) == 0
    assert main.store.conversation_detail(conversation.id).model_dump(mode="json") == before
    monkeypatch.setattr(main.store, "active_audio_transcription_profile", lambda: None)
    assert client.post(route, files=files).status_code == 400
    assert len(calls) == 1


def test_desktop_realtime_speech_configuration_and_session_are_separate_from_batch_asr(tmp_path, monkeypatch):
    monkeypatch.setenv(env_name("DATA_DIR"), str(tmp_path / "realtime-data"))
    monkeypatch.delenv("HYPERAGENT_REALTIME_ASR_API_KEY", raising=False)
    import app.main as main

    main = importlib.reload(main)
    workspace = tmp_path / "realtime-workspace"
    workspace.mkdir()
    project = main.store.open_project(str(workspace))
    conversation = main.store.create_conversation(project.id)
    client = TestClient(main.app)
    try:
        saved = client.put("/realtime-speech-profile", json={
            "provider": "qianwen_cloud", "api_key": "test-qwen-api-key",
            "model": "qwen3-asr-flash-realtime", "region": "cn-beijing",
            "is_active": True,
        })
        assert saved.status_code == 200, saved.text
        assert saved.json()["api_key_configured"] is True
        assert saved.json()["vad_silence_duration_ms"] == 800
        assert saved.json()["audio_chunk_size_samples"] == 4096
        assert saved.json()["endpoint"] == "wss://cn-beijing.maas.qianwenaiapi.com/api-ws/v1/realtime?model=qwen3-asr-flash-realtime"
        assert main.local_env.value("HYPERAGENT_REALTIME_ASR_API_KEY") == "test-qwen-api-key"
        key_route = "/realtime-speech-profile/api-key"
        assert client.get(key_route, headers={main.RUNTIME_WRITE_TOKEN_HEADER: "wrong"}).status_code == 403
        assert client.get(key_route, headers={main.RUNTIME_WRITE_TOKEN_HEADER: main.RUNTIME_WRITE_TOKEN}).json() == {
            "api_key": "test-qwen-api-key",
        }
        assert "test-qwen-api-key" not in saved.text
        assert client.get("/audio-transcription-profiles").status_code == 200
        status = client.get(f"/conversations/{conversation.id}/realtime-speech-status")
        assert status.status_code == 200
        assert status.json() == {"enabled": True}

        route = f"/conversations/{conversation.id}/realtime-speech-session"
        denied = client.post(route, headers={main.RUNTIME_WRITE_TOKEN_HEADER: "invalid"})
        assert denied.status_code == 403
        session = client.post(route, headers={main.RUNTIME_WRITE_TOKEN_HEADER: main.RUNTIME_WRITE_TOKEN})
        assert session.status_code == 200, session.text
        assert session.json()["websocket_url"].startswith("ws://testserver/conversations/")
        assert session.json()["vad_silence_duration_ms"] == 800
        assert session.json()["audio_chunk_size_samples"] == 4096
        assert "token=" in session.json()["websocket_url"]
        assert "test-qwen-api-key" not in session.text

        draft_route = f"/projects/{project.id}/realtime-speech-draft-sessions/draft-1"
        assert client.post(draft_route, headers={main.RUNTIME_WRITE_TOKEN_HEADER: "invalid"}).status_code == 403
        draft_session = client.post(draft_route, headers={main.RUNTIME_WRITE_TOKEN_HEADER: main.RUNTIME_WRITE_TOKEN})
        assert draft_session.status_code == 200, draft_session.text
        assert draft_session.json()["websocket_url"].startswith(
            f"ws://testserver/projects/{project.id}/realtime-speech-drafts/draft-1/realtime-speech?token="
        )
        assert len(main.store.conversations(project.id)) == 1

        from app import speech_providers

        async def proxy_draft_websocket(websocket, **_kwargs):
            await websocket.accept()
            await websocket.send_text("draft voice connected")

        monkeypatch.setattr(speech_providers, "proxy_qwencloud_realtime", proxy_draft_websocket)
        draft_ws_path = f"/projects/{project.id}/realtime-speech-drafts/draft-1/realtime-speech"
        draft_ws_token = draft_session.json()["websocket_url"].split("?token=", 1)[1]
        with client.websocket_connect(f"{draft_ws_path}?token={draft_ws_token}") as websocket:
            assert websocket.receive_text() == "draft voice connected"
        assert len(main.store.conversations(project.id)) == 1

        updated = client.put("/realtime-speech-profile", json={
            "provider": "qianwen_cloud", "model": "qwen3-asr-flash-realtime",
            "region": "cn-beijing", "vad_silence_duration_ms": 1600,
            "audio_chunk_size_samples": 2048, "is_active": True,
        })
        assert updated.status_code == 200, updated.text
        assert updated.json()["vad_silence_duration_ms"] == 1600
        assert updated.json()["audio_chunk_size_samples"] == 2048
        invalid_chunk_size = client.put("/realtime-speech-profile", json={
            "provider": "qianwen_cloud", "model": "qwen3-asr-flash-realtime",
            "region": "cn-beijing", "audio_chunk_size_samples": 3000, "is_active": True,
        })
        assert invalid_chunk_size.status_code == 422
        updated_session = client.post(route, headers={main.RUNTIME_WRITE_TOKEN_HEADER: main.RUNTIME_WRITE_TOKEN})
        assert updated_session.status_code == 200, updated_session.text
        assert updated_session.json()["vad_silence_duration_ms"] == 1600
        assert updated_session.json()["audio_chunk_size_samples"] == 2048
    finally:
        client.close()
