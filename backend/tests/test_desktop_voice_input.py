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
