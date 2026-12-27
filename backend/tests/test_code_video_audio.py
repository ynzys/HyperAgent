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
        assert wav.getnframes() == 5 * wav.getframerate()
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
    assert not (workspace / 'generated/code-video/audio').exists()
    assert client.post("/code-video/audio/preview", json={"project_id": project.id, "duration_seconds": 5}).is_success
    assert not list(workspace.rglob("preview-*.wav"))
    store.close()


@pytest.mark.parametrize('style', ['calm', 'warm', 'bright'])
@pytest.mark.parametrize('seconds', [1/60, 13/24, 17.3])
def test_score_has_soft_edges_even_on_partial_beats(tmp_path, style, seconds):
    import array
    path = tmp_path / 'music.wav'
    write_ambient_music(path, seconds, style, 77)
    with wave.open(str(path)) as wav:
        assert wav.getnframes() == round(seconds * wav.getframerate())
        samples = array.array('h', wav.readframes(wav.getnframes()))
    assert samples[0] == samples[-1] == 0
    width = min(480, len(samples)//40)
    peak = max(map(abs, samples))
    assert 500 < peak < 32767
    assert max(map(abs, samples[:width] + samples[-width:])) < peak * .12


def test_score_preserves_timing_and_ducks_under_narration(tmp_path):
    import array
    def samples(name, spans):
        path = tmp_path / name
        write_ambient_music(path, 5, 'bright', 100, scene_starts=(0, 1, 4), speech_spans=spans)
        with wave.open(str(path)) as wav:
            return array.array('h', wav.readframes(wav.getnframes())), wav.getframerate()
    full, rate = samples('full.wav', ())
    ducked, _ = samples('ducked.wav', ((2, 3),))
    assert full[:rate] == ducked[:rate] and full[4*rate:] == ducked[4*rate:]
    assert max(ducked[2*rate:3*rate]) < .6 * max(full[2*rate:3*rate])


def test_fractional_music_through_private_tools(tmp_path):
    from app.code_video import create_code_video_bundle
    project = SimpleNamespace(id='p', canonical_path=tmp_path, archived=False, removed=False)
    store = SimpleNamespace(path=tmp_path/'db', project=lambda _: project)
    tools = {t.name: t.invoke for t in create_code_video_bundle(
        project=project, runtime_manager=object(), audio_store=store).tools}
    manage = tools['manage_code_video_plan']
    draft = manage(dict(action='create', plan=dict(title='Timing', audience='users', style='simple',
        target_seconds=2.125, timing='strict', music='local', music_style='warm', music_tempo=96,
        canvas=dict(width=640, height=360, fps=24),
        scenes=[dict(id='one', purpose='demo', estimate=2, elements=[dict(type='text', text='Hi')])])))
    pid = draft['plan_id']
    synced = manage(dict(action='sync_audio', plan_id=pid, revision=1))
    result = tools['make_code_video_audio'](dict(kind='music', plan_id=pid, revision=synced['revision']))
    assert result['style'] == 'warm'
    assert result['duration_seconds'] == result['plan_duration_seconds'] == 2.125
    assert tools['validate_code_video_plan'](dict(plan_id=pid, revision=result['revision']))['ok']


def test_settings_preview_needs_no_project_and_keeps_samples_in_memory(tmp_path, monkeypatch):
    from app import code_video_audio, code_video
    store = SimpleNamespace(path=tmp_path / 'state.sqlite3')
    app = FastAPI()
    register_code_video_audio_routes(app, store=store)
    client = TestClient(app)
    calls = []

    class Speaker:
        def __init__(self, text, voice, rate):
            calls.append((text, voice, rate))

        async def stream(self):
            yield {'type': 'audio', 'data': b'mp3'}
            yield {'type': 'WordBoundary'}
            yield {'type': 'audio', 'data': b'sample'}

    monkeypatch.setattr(code_video_audio.edge_tts, 'Communicate', Speaker)
    url = '/code-video/audio/'
    catalogue = client.get(url + 'voices').json()
    voices = catalogue['voices']
    assert not catalogue['network_required']
    assert len({v['name'] for v in voices}) == 8
    assert len({(v['locale'], v['preset']) for v in voices}) == 8
    for voice in voices:
        preview = client.post(url + 'speech/preview', json=dict(voice=voice['name'], rate=10))
        assert preview.content == b'mp3sample' and preview.headers['cache-control'] == 'no-store'
        assert calls[-1][0].isascii() == (voice['locale'] == 'en-US')
        assert calls[-1][1:] == (voice['name'], '+10%')
    assert client.post(url + 'speech/preview', json=dict(voice='unknown')).status_code == 422
    assert client.post(url + 'speech/preview', json=dict(voice=voices[0]['name'], text='custom')).status_code == 422
    assert client.post(url + 'preview', json=dict(style='bright', tempo=72)).content.startswith(b'RIFF')
    assert not list(tmp_path.iterdir())
    assert client.put(url + 'defaults', json=dict(voice='unknown')).status_code == 422
    selected = 'en-US-EmmaNeural'
    assert client.put(url + 'defaults', json=dict(voice=selected, rate=8)).is_success
    assert client.get(url + 'defaults').json()['voice'] == selected
    bundle = code_video.create_code_video_bundle(project=SimpleNamespace(canonical_path=tmp_path, id='test'),
                                                 runtime_manager=object(), audio_store=store)
    manage = next(t for t in bundle.tools if t.name == 'manage_code_video_plan')
    plan = dict(title='Demo', audience='test', style='simple', target_seconds=5, canvas=dict(width=640, height=360),
                scenes=[dict(id='one', purpose='test', narration='Hello', estimate=5, elements=[dict(type='text', text='Hi')])])
    assert manage.invoke(dict(action='create', plan=plan))['resolved_voice'] == selected
    plan['narration_voice'] = 'male_steady_en'
    assert manage.invoke(dict(action='create', plan=plan))['resolved_voice'] == 'en-US-AndrewNeural'
