import json
import wave
from pathlib import Path
from types import SimpleNamespace

import pytest

from app import code_video, code_video_audio


@pytest.fixture
def workflow(tmp_path):
    project = SimpleNamespace(canonical_path=tmp_path, id='test')
    store = SimpleNamespace(path=tmp_path / 'state.sqlite3')
    bundle = code_video.create_code_video_bundle(project=project, audio_store=store,
                                                  runtime_manager=SimpleNamespace(node='node'))
    tools = {t.name: t.invoke for t in bundle.tools}
    skill = Path(code_video.__file__).parent / 'agents/code-video-creator/skills/code-video/SKILL.md'
    example = json.loads(skill.read_text('utf-8').split('```json')[1].split('```')[0])
    return tools, example


def tone(path, ms):
    with wave.open(str(path), 'wb') as audio:
        audio.setparams((1, 2, 8000, 0, 'NONE', 'NONE'))
        audio.writeframes(bytes(ms * 16))


def test_bundled_example_and_revision_guards(workflow, tmp_path, monkeypatch):
    tools, example = workflow
    manage = tools['manage_code_video_plan']
    draft = manage(example)
    pid = draft['plan_id']
    ref = dict(plan_id=pid, revision=1)
    assert draft['status'] == 'draft' and draft['scene_count'] == 2
    assert example['plan']['title'] in (tmp_path / draft['document']).read_text('utf-8')
    assert json.loads((tmp_path / draft['data']).read_text('utf-8'))['brief']['music'] == 'local'
    assert not list(tmp_path.rglob('*.wav')) and not list(tmp_path.rglob('builds'))
    assert not manage(dict(action='sync_audio', **ref))['ok']
    assert not tools['prepare_code_video'](ref)['ok']
    assert not tools['make_code_video_audio'](dict(kind='music', **ref))['ok']
    sent = []

    async def fake_speech(store, body):
        sent.append(body.text)
        path = f'{len(sent)}.wav'
        tone(tmp_path / path, 1234)
        return dict(ok=True, path=path, duration_seconds=99, bytes=100, provider='edge-tts',
                    voice=body.voice, network_required=True)

    monkeypatch.setattr(code_video_audio, 'generate_speech', fake_speech)
    for scene in example['plan']['scenes']:
        response = tools['make_code_video_audio'](dict(kind='speech', scene_id=scene['id'], **ref))
        assert response['ok']
        assert not tools['make_code_video_audio'](dict(kind='speech', scene_id=scene['id'], **ref))['ok']
        ref['revision'] = response['revision']
    assert sent == [s['narration'] for s in example['plan']['scenes']]
    synced = manage(dict(action='sync_audio', **ref))
    assert synced['duration_seconds'] == 10
    ref['revision'] = synced['revision']
    assert not tools['validate_code_video_plan'](ref)['ok']
    data = manage(dict(action='read', **ref))
    assert [t['start'] for t in data['video']['audio']] == [0.3, 5.3]
    assert data['video']['audio'][0]['duration'] == 1.234
    data['plan']['scenes'][0]['narration'] = 'new line'
    changed = manage(dict(action='update', plan=data['plan'], **ref))
    assert changed['status'] == 'draft'
    latest = manage(dict(action='read', plan_id=pid))
    assert latest['video'] is None
    assert [s['speech_path'] for s in latest['plan']['scenes']] == [None, '2.wav']
    assert manage(dict(action='history', plan_id=pid))['revisions'] == [1, 2, 3, 4, 5]
    restored = manage(dict(action='restore', plan_id=pid, revision=5, restore_revision=4))
    assert restored['status'] == 'draft' and restored['revision'] == 6
    assert manage(dict(action='read', plan_id=pid))['plan']['scenes'][0]['narration'] == sent[0]
    assert not manage(dict(action='read', plan_id='../outside'))['ok']


def test_strict_conflict_and_flexible_rounding(workflow, tmp_path):
    tools, example = workflow
    manage = tools['manage_code_video_plan']
    plan = example['plan']
    plan.update(music='none', target_seconds=2, canvas=dict(width=640, height=360, fps=25))
    for shot in plan['scenes']:
        shot.update(estimate=1, speech_path='voice.wav')
    tone(tmp_path / 'voice.wav', 1250)
    draft = manage(example)
    pid = draft['plan_id']
    conflict = manage(dict(action='sync_audio', plan_id=pid, revision=1))
    assert not conflict['ok'] and 'at least 4.240s' in conflict['error']
    plan['timing'] = 'flexible'
    manage(dict(action='update', plan_id=pid, revision=1, plan=plan))
    synced = manage(dict(action='sync_audio', plan_id=pid, revision=2))
    assert synced['duration_seconds'] == 4.24
    ref = dict(plan_id=pid, revision=3)
    assert tools['validate_code_video_plan'](ref)['ok']
    tone(tmp_path / 'voice.wav', 1500)
    assert not tools['prepare_code_video'](ref)['ok']


def test_render_requires_same_previewed_revision(workflow, tmp_path, monkeypatch):
    tools, example = workflow
    manage = tools['manage_code_video_plan']
    plan = example['plan']
    plan['music'] = 'none'
    for shot in plan['scenes']:
        shot.pop('narration')
    pid = manage(example)['plan_id']
    ref = dict(plan_id=pid, revision=1)
    monkeypatch.setattr(code_video, 'ensure_video_runtime', lambda *_: tmp_path)
    monkeypatch.setattr(code_video, '_runtime_environment', lambda *_: {})
    monkeypatch.setattr(code_video, '_ensure_gsap_link', lambda _, build: (build/'gsap.min.js').touch())

    def run(args, build, *_):
        if args[0] == 'ffprobe':
            expected = json.loads((build / 'build.json').read_text('utf-8'))['duration']
            return json.dumps({'streams': [{'codec_type': 'video', 'duration': str(expected)}]})
        assert args[2] in ('check', 'preview', 'render')
        if args[2] == 'render':
            output = next(value.split('=', 1)[1] for value in args
                          if isinstance(value, str) and value.startswith('--output='))
            Path(output).write_bytes(b'test mp4')
        if args[2] == 'preview' and '--stop' not in args:
            assert '--background' in args
            assert '--no-open' in args
            port = next(arg.split('=', 1)[1] for arg in args
                        if isinstance(arg, str) and arg.startswith('--port='))
            return f'Studio http://localhost:{port}/#project/{build.name}'
        return ''

    monkeypatch.setattr(code_video, 'run_command', run)
    monkeypatch.setattr(code_video, '_runtime_environment',
                        lambda *_: {'HYPERFRAMES_FFPROBE_PATH': 'ffprobe'})
    class Response:
        status = 200
        def __enter__(self): return self
        def __exit__(self, *_): return False
    monkeypatch.setattr(code_video, 'urlopen', lambda *_args, **_kwargs: Response())
    ref['revision'] = manage(dict(action='sync_audio', **ref))['revision']
    assert not tools['prepare_code_video'](ref)['ok']
    assert tools['validate_code_video_plan'](ref)['ok']
    build = tools['prepare_code_video'](ref)
    bid = dict(build_id=build['build_id'])
    assert 'preview_code_video' in tools['render_code_video'](bid)['error']
    preview = tools['preview_code_video'](bid)
    assert preview['ok']
    assert preview['preview_url'].endswith(f'#project/{bid["build_id"]}')
    rendered = tools['render_code_video'](bid)
    assert rendered['ok'] and rendered['preview_closed']
    assert manage(dict(action='status', plan_id=pid, revision=ref['revision']))['preview_url'] is None
    index = tmp_path / build['project_path'] / 'index.html'
    source = index.read_bytes()
    index.write_text('changed')
    assert 'Build changed' in tools['render_code_video'](bid)['error']
    index.write_bytes(source)
    assert manage(dict(action='update', plan=plan, **ref))['ok']
    assert 'Stale revision' in tools['render_code_video'](bid)['error']
    assert not tools['preview_code_video'](bid)['ok']
