import wave
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.code_video_audio import register_code_video_audio_routes, write_ambient_music
from app.store import Store


def test_local_background_music_is_nonempty_playable_wav(tmp_path):
    path = tmp_path / "music.wav"
    write_ambient_music(path, 5, "calm", 64)
    with wave.open(str(path), "rb") as wav:
        assert wav.getnchannels() == 1
        assert wav.getframerate() == 22_050
        assert wav.getnframes() == 5 * 22_050
        assert wav.readframes(1024)


def test_code_video_audio_routes_are_token_protected_and_save_into_project(tmp_path):
    store = Store(tmp_path / "state" / "foundation.sqlite3")
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    project = store.open_project(str(workspace))
    app = FastAPI()
    register_code_video_audio_routes(app, store=store)
    client = TestClient(app)
    response = client.post("/code-video/audio/music", json={
        "project_id": project.id, "style": "warm", "duration_seconds": 5, "tempo": 72,
    })
    assert response.status_code == 200
    data = response.json()
    assert data["ok"] and data["network_required"] is False
    path = workspace / data["path"]
    assert path.is_file() and path.stat().st_size > 1000
    assert client.get("/code-video/audio/file", params={"project_id": project.id, "path": data["path"]}).status_code == 200
    assert client.get("/code-video/audio/file", params={
        "project_id": project.id, "path": "../../outside.wav",
    }).status_code == 404
    store.close()


def test_saved_defaults_drive_private_agent_audio(tmp_path):
    import asyncio
    from app.code_video import create_code_video_bundle

    store = Store(tmp_path / "state" / "foundation.sqlite3")
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    project = store.open_project(str(workspace))
    app = FastAPI()
    register_code_video_audio_routes(app, store=store)
    client = TestClient(app)
    url = "/code-video/audio/defaults"
    assert client.put(url, json={"text": "never saved"}).status_code == 422
    assert client.put(url, json={"tempo": 77, "style": "bright", "duration_seconds": 5}).is_success
    assert client.get(url).json()["tempo"] == 77
    bundle = create_code_video_bundle(project=project, runtime_manager=object(), audio_store=store)
    tool = next(t for t in bundle.tools if t.name == "make_code_video_audio")
    assert tool.name in bundle.approval_tool_names
    assert "project_id" not in tool.args
    manage = next(t for t in bundle.tools if t.name == 'manage_code_video_plan').invoke
    draft = manage(dict(action='create', plan=dict(title='Demo', audience='users', style='simple',
                   target_seconds=5, music='local', canvas=dict(width=640, height=360),
                   scenes=[dict(id='intro', purpose='intro', estimate=5, elements=[dict(type='text', text='Hi')])])))
    pid = draft['plan_id']
    synced = manage(dict(action='sync_audio', plan_id=pid, revision=1))
    result = asyncio.run(tool.ainvoke(dict(kind='music', plan_id=pid, revision=synced['revision'])))
    assert result["style"] == "bright" and result["duration_seconds"] == 5
    sync_result = tool.invoke(dict(kind='music', plan_id=pid, revision=result['revision']))
    assert sync_result["style"] == "bright" and sync_result["duration_seconds"] == 5
    assert (workspace / result["path"]).is_file()
    assert client.post("/code-video/audio/preview", json={"project_id": project.id, "duration_seconds": 5}).is_success
    assert not list(workspace.rglob("preview-*.wav"))
    store.close()
