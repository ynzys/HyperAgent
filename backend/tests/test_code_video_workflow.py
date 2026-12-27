import json
import io
import time
import wave
from pathlib import Path
from types import SimpleNamespace

import pytest

from app import code_video, code_video_audio, code_video_previews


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

    async def fake_speech(store, body, output_dir=None):
        sent.append(body.text)
        path = f'{len(sent)}.wav'
        target = (output_dir or tmp_path) / path
        target.parent.mkdir(parents=True, exist_ok=True)
        tone(target, 1234)
        return dict(ok=True, path=target.relative_to(tmp_path).as_posix(), duration_seconds=99, bytes=100, provider='edge-tts',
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
    assert latest['plan']['scenes'][0]['speech_path'] is None
    assert Path(latest['plan']['scenes'][1]['speech_path']) == Path(draft['data']).parents[1] / 'audio/2.wav'
    assert manage(dict(action='history', plan_id=pid))['revisions'] == [1, 2, 3, 4, 5]
    restored = manage(dict(action='restore', plan_id=pid, revision=5, restore_revision=4))
    assert restored['status'] == 'draft' and restored['revision'] == 6
    assert manage(dict(action='read', plan_id=pid))['plan']['scenes'][0]['narration'] == sent[0]
    assert not manage(dict(action='read', plan_id='../outside'))['ok']


def test_video_directory_survives_rename_and_rejects_shared_builds(workflow, tmp_path):
    tools, example = workflow
    manage = tools['manage_code_video_plan']
    example['plan']['title'] = '城市 / 交通:视图?'
    first, second = manage(example), manage(example)
    folder = Path(first['data']).parents[1]
    assert folder.parent == Path('generated/code-video')
    assert folder.name == '城市 交通 视图-' + first['plan_id'][:8]
    assert first['data'] != second['data']
    example['plan']['title'] = 'New name'
    updated = manage(dict(action='update', plan_id=first['plan_id'], revision=1, plan=example['plan']))
    assert updated['data'] == first['data']
    bid = 'b' * 32
    old = tmp_path / 'generated/code-video/builds' / bid
    old.mkdir(parents=True)
    (old / 'build.json').write_text(json.dumps(dict(status='ready', build_id=bid, plan_id=first['plan_id'])))
    with pytest.raises(ValueError, match='does not exist'):
        code_video._assert_build(tmp_path, bid)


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


@pytest.fixture
def local_build(workflow, tmp_path, monkeypatch):
    tools, example = workflow
    manage = tools['manage_code_video_plan']
    plan = example['plan']
    plan['music'] = 'none'
    for shot in plan['scenes']:
        shot.pop('narration')
    pid = manage(example)['plan_id']
    ref = dict(plan_id=pid, revision=1)
    monkeypatch.setattr(code_video, 'ensure_video_runtime', lambda *_: tmp_path)
    monkeypatch.setattr(code_video, '_ensure_gsap_link', lambda _, build: (build/'gsap.min.js').touch())

    def run(args, cwd, cancel, timeout, env):
        assert cwd == tmp_path
        if args[0] == 'ffprobe':
            expected = plan['target_seconds']
            return json.dumps({'streams': [{'codec_type': 'video', 'duration': str(expected)}]})
        assert args[2] in ('check', 'render')
        if args[2] == 'check':
            assert '--no-cache' in args and env['CI'] == '1'
            assert json.loads((Path(args[-1]) / 'build.json').read_text())['status'] == 'building'
        if args[2] == 'render':
            output = next(value.split('=', 1)[1] for value in args
                          if isinstance(value, str) and value.startswith('--output='))
            Path(output).write_bytes(b'test mp4')
        return ''

    sessions = []

    def launch(node, runtime, build, cancel, env):
        pipe = io.BytesIO()
        process = SimpleNamespace(stdin=pipe, poll=lambda: 0 if pipe.closed else None, wait=lambda **_: 0)
        sessions.append(code_video_previews.Studio(process, build, 9000 + len(sessions), time.monotonic()))
        return sessions[-1]

    monkeypatch.setattr(code_video, 'run_command', run)
    monkeypatch.setattr(code_video, '_runtime_environment',
                        lambda *_: {'HYPERFRAMES_FFPROBE_PATH': 'ffprobe'})
    monkeypatch.setattr(code_video_previews, 'launch', launch)
    monkeypatch.setattr(code_video_previews.Studio, 'reachable', lambda studio: studio.process.poll() is None)
    ref['revision'] = manage(dict(action='sync_audio', **ref))['revision']
    assert not tools['prepare_code_video'](ref)['ok']
    assert tools['validate_code_video_plan'](ref)['ok']
    build = tools['prepare_code_video'](ref)
    assert build['ok'], build
    yield tools, ref, build, sessions
    code_video_previews.previews.close((tmp_path, pid))


def test_preview_recovers_when_process_lives_but_http_is_down(local_build, monkeypatch):
    tools, ref, build, sessions = local_build
    bid = dict(build_id=build['build_id'])
    first = tools['preview_code_video'](bid)
    assert first['ok']
    monkeypatch.setattr(sessions[0], 'reachable', lambda: False)
    status = tools['manage_code_video_plan'](dict(action='status', **ref))
    assert status['preview_url'] is None and status['next_actions'] == ['preview_code_video']
    second = tools['preview_code_video'](bid)
    assert second['ok'] and second['preview_url'] != first['preview_url']
    assert sessions[0].process.stdin.closed and len(sessions) == 2


def test_render_requires_same_previewed_revision(local_build, tmp_path, workflow):
    tools, ref, build, sessions = local_build
    manage = tools['manage_code_video_plan']
    pid = ref['plan_id']
    plan = workflow[1]['plan']
    bid = dict(build_id=build['build_id'])
    assert 'preview_code_video' in tools['render_code_video'](bid)['error']
    preview = tools['preview_code_video'](bid)
    assert preview['ok']
    assert preview['preview_url'].endswith(f'#project/{bid["build_id"]}')
    assert tools['validate_code_video_plan'](ref)['preview_url'] == preview['preview_url']
    assert tools['prepare_code_video'](ref)['build_id'] == build['build_id']
    assert tools['preview_code_video'](bid) == preview and len(sessions) == 1
    rendered = tools['render_code_video'](bid)
    assert rendered['ok'] and rendered['preview_closed']
    assert tools['validate_code_video_plan'](ref)['mp4_path'] == rendered['mp4_path']
    assert tools['prepare_code_video'](ref)['next_actions'] == ['deliver']
    assert manage(dict(action='status', plan_id=pid, revision=ref['revision']))['preview_url'] is None
    index = tmp_path / build['project_path'] / 'index.html'
    source = index.read_bytes()
    index.write_text('changed')
    assert 'Build changed' in tools['render_code_video'](bid)['error']
    index.write_bytes(source)
    assert manage(dict(action='update', plan=plan, **ref))['ok']
    assert 'Stale revision' in tools['render_code_video'](bid)['error']
    assert not tools['preview_code_video'](bid)['ok']


def test_custom_motion_requires_target_edit(local_build, workflow, tmp_path):
    tools, ref, _, sessions = local_build
    manage = tools['manage_code_video_plan']
    plan = workflow[1]['plan']
    plan['scenes'][1]['custom_motion'] = 'Slide the light into position in the first second'
    ref['revision'] = manage(dict(action='update', plan=plan, **ref))['revision']
    ref['revision'] = manage(dict(action='sync_audio', **ref))['revision']
    validated = tools['validate_code_video_plan'](ref)
    assert 'Slide the light' in (tmp_path / validated['document']).read_text('utf-8')
    build = tools['prepare_code_video'](ref)
    assert build['next_actions'] == ['edit_scenes'] and build['pending_scenes'] == ['lights']
    assert tools['preview_code_video'](dict(build_id=build['build_id']))['code'] == 'custom_motion_pending'
    assert not sessions
    folder = tmp_path / build['project_path'] / 'compositions'
    first = (folder / 'brakes.html').read_bytes()
    target = folder / 'lights.html'
    original = target.read_text('utf-8')
    assert 'scaleX:1' in original and 'class="card"' in original
    refresh = dict(**ref, action='refresh', source_build_id=build['build_id'])
    assert tools['prepare_code_video'](refresh)['code'] == 'custom_motion_pending'
    target.write_text(original.replace('tl.seek(0)', 'tl.from("#lights-element-1",{x:80,duration:1},0);tl.seek(0)'), 'utf-8')
    new = tools['prepare_code_video'](refresh)
    assert new['pending_scenes'] == [] and new['build_id'] != build['build_id']
    assert (tmp_path / new['project_path'] / 'compositions/brakes.html').read_bytes() == first
    assert tools['preview_code_video'](dict(build_id=new['build_id']))['ok']


def test_failed_refresh_keeps_errors_and_requires_new_preview(local_build, tmp_path, monkeypatch):
    tools, ref, build, _ = local_build
    bid = dict(build_id=build['build_id'])
    assert tools['preview_code_video'](bid)['ok']
    target = tmp_path / build['project_path'] / 'compositions/lights.html'
    original = target.read_text('utf-8')
    target.write_text(original.replace('Segoe UI', 'Unknown Font'), 'utf-8')
    refresh = dict(**ref, action='refresh', source_build_id=bid['build_id'])
    candidates = []

    def fail_check(args, *_):
        candidate = Path(args[-1])
        candidates.append(candidate)
        folder = candidate / '.hyperframes/artifacts/checks'
        folder.mkdir(parents=True)
        issue = dict(severity='error', sourceFile=str(candidate / 'compositions/lights.html'),
                     code='font_family_without_font_face', message='Unknown Font')
        data = dict(ok=False, craft=dict(findings=[dict(severity='warning', code='text_below_floor')]*12),
                    lint=dict(findings=[issue]))
        (folder / 'report.json').write_text(json.dumps(data))
        raise RuntimeError('0 errors, 12 warnings. Check failed')

    with monkeypatch.context() as patch:
        patch.setattr(code_video, 'run_command', fail_check)
        result = tools['prepare_code_video'](refresh)
    assert result['code'] == 'check_failed' and result['next_actions'] == ['fix_source']
    diag = result['diagnostics']
    assert diag['errors'] == 1 and diag['warnings'] == 12
    assert diag['source_build_id'] == bid['build_id']
    issue = diag['issues'][0]
    assert issue['scene_id'] == 'lights' and issue['file'] == 'compositions/lights.html'
    assert '@font-face' in issue['fix']
    assert not candidates[0].exists()
    assert json.loads((tmp_path / diag['report_path']).read_text('utf-8'))['lint']['findings']
    status = tools['manage_code_video_plan'](dict(action='status', **ref))
    assert status['needs_refresh'] and not status['preview_url'] and status['next_actions'] == ['refresh']
    assert tools['render_code_video'](bid)['code'] == 'build_changed'
    target.write_text(original.replace('#42D7B1', '#2288FF'), 'utf-8')
    new = tools['prepare_code_video'](refresh)
    assert new['ok'] and new['build_id'] != bid['build_id']
    assert not tools['render_code_video'](bid)['ok']
    assert not tools['render_code_video'](dict(build_id=new['build_id']))['ok']
    assert tools['preview_code_video'](dict(build_id=new['build_id']))['ok']


def test_missing_report_does_not_prescribe_warning_fixes(local_build, monkeypatch):
    tools, ref, build, _ = local_build

    def no_report(*_):
        raise RuntimeError('Check failed. 0 errors, 3 warnings. Report: missing.json')

    monkeypatch.setattr(code_video, 'run_command', no_report)
    result = tools['prepare_code_video'](dict(**ref, action='refresh', source_build_id=build['build_id']))
    assert result['next_actions'] == ['inspect_check']
    assert result['diagnostics']['errors'] is None and result['diagnostics']['report_path'] is None
    assert 'missing.json' not in result['error']


def scene_update(root, build, scene_id):
    path = root / build['project_path'] / 'compositions' / f'{scene_id}.html'
    html = path.read_text('utf-8').replace('tl.seek(0)', f'tl.to("#{scene_id}-element-1",{{x:42,duration:1}},0);tl.seek(0)')
    return dict(scene_id=scene_id, html=html)


def test_one_warning_review_after_last_shot_and_then_preview(local_build, workflow, tmp_path, monkeypatch):
    tools, ref, _, _ = local_build
    manage = tools['manage_code_video_plan']
    prepare = tools['prepare_code_video']
    plan = workflow[1]['plan']
    for shot in plan['scenes']:
        shot['custom_motion'] = 'Move the label'
    ref['revision'] = manage(dict(action='update', plan=plan, **ref))['revision']
    ref['revision'] = manage(dict(action='sync_audio', **ref))['revision']
    assert tools['validate_code_video_plan'](ref)['ok']
    findings = [dict(severity='warning', code='text_below_floor', message=f'{size}px',
                     sourceFile=f'compositions/{shot}.html') for shot, size in [('lights', 12), ('brakes', 9)]]
    findings.append(dict(severity='warning', code='composition_file_too_large'))

    def check(args, *_):
        folder = Path(args[-1]) / '.hyperframes/artifacts/checks'
        folder.mkdir(parents=True)
        (folder / 'report.json').write_text(json.dumps(dict(ok=True, craft=dict(findings=findings))))

    monkeypatch.setattr(code_video, 'run_command', check)
    base = prepare(ref)
    assert base['next_actions'] == ['edit_scenes'] and not base['diagnostics']['issues']
    submitted = dict(**ref, action='refresh', source_build_id=base['build_id'],
                     scene_updates=[scene_update(tmp_path, base, s) for s in ('brakes', 'lights')])
    ready = prepare(submitted)
    assert ready['next_actions'] == ['review_warnings']
    diag = ready['diagnostics']
    assert diag['source_build_id'] is None and diag['warnings'] == 3
    assert len(diag['issues']) == 1 and diag['issues'][0]['scene_ids'] == ['lights', 'brakes']
    assert (tmp_path / diag['report_path']).is_file()
    assert prepare(ref) == ready
    assert manage(dict(action='status', **ref))['next_actions'] == ['review_warnings']
    stale = prepare(submitted)
    assert stale['code'] == 'build_changed' and ready['build_id'] in stale['hint']
    updates = [dict(scene_id=s['scene_id'], html=s['html'].replace('x:42', 'x:32')) for s in submitted['scene_updates']]
    retry = dict(**ref, action='refresh', source_build_id=ready['build_id'], scene_updates=updates)
    findings.append(dict(severity='error', code='script_error', message='Bad reference'))
    assert prepare(retry)['next_actions'] == ['fix_source']
    assert prepare(ref) == ready
    findings.pop()
    revised = prepare(retry)
    assert revised['next_actions'] == ['preview_code_video']
    assert revised['diagnostics']['warnings'] == 3 and not revised['diagnostics']['issues']
    assert prepare(ref) == revised
    assert manage(dict(action='status', **ref))['next_actions'] == ['preview_code_video']
    assert tools['preview_code_video'](dict(build_id=revised['build_id']))['ok']
    assert prepare(ref)['next_actions'] == ['confirm_preview']


@pytest.mark.parametrize('warning,action', [('composition_file_too_large', 'preview_code_video'),
                                            ('container_overflow', 'review_warnings')])
def test_warnings_never_require_an_edit_to_preview(local_build, monkeypatch, warning, action):
    tools, ref, base, _ = local_build

    def check(args, *_):
        folder = Path(args[-1]) / '.hyperframes/artifacts/checks'
        folder.mkdir(parents=True)
        data = dict(ok=True, layout=dict(findings=[dict(severity='warning', code=warning)]))
        (folder / 'report.json').write_text(json.dumps(data))

    monkeypatch.setattr(code_video, 'run_command', check)
    ready = tools['prepare_code_video'](dict(**ref, action='refresh', source_build_id=base['build_id']))
    assert ready['next_actions'] == [action]
    assert tools['preview_code_video'](dict(build_id=ready['build_id']))['ok']
    assert tools['prepare_code_video'](ref)['next_actions'] == ['confirm_preview']


def test_batch_progress_preserves_source_and_review_gate(local_build, workflow, tmp_path):
    tools, ref, _, _ = local_build
    manage = tools['manage_code_video_plan']
    prepare = tools['prepare_code_video']
    plan = workflow[1]['plan']
    for shot in plan['scenes']:
        shot['custom_motion'] = 'Move label 42 pixels right over one second'
    ref['revision'] = manage(dict(action='update', plan=plan, **ref))['revision']
    ref['revision'] = manage(dict(action='sync_audio', **ref))['revision']
    assert tools['validate_code_video_plan'](ref)['ok']
    base = prepare(ref)
    original = tmp_path / base['project_path']
    before = code_video.snapshot(original)
    args = dict(**ref, action='refresh', source_build_id=base['build_id'],
                scene_updates=[scene_update(tmp_path, base, 'brakes')])
    first = prepare(args)
    assert first['pending_scenes'] == ['lights'] and first['next_actions'] == ['edit_scenes']
    assert not tools['preview_code_video'](dict(build_id=first['build_id']))['ok']
    assert not prepare(args)['ok']
    assert code_video.snapshot(original) == before
    assert manage(dict(action='status', **ref))['pending_scenes'] == ['lights']
    second = prepare(dict(**ref, action='refresh', source_build_id=first['build_id'],
                          scene_updates=[scene_update(tmp_path, first, 'lights')]))
    assert second['pending_scenes'] == [] and second['next_actions'] == ['preview_code_video']
    assert not tools['render_code_video'](dict(build_id=second['build_id']))['ok']
    assert tools['preview_code_video'](dict(build_id=second['build_id']))['ok']
    for name in ('brakes', 'lights'):
        assert 'x:42' in (tmp_path / second['project_path'] / f'compositions/{name}.html').read_text('utf-8')


@pytest.mark.parametrize('problem', ['unknown', 'duplicate', 'path', 'id', 'duration', 'width', 'timeline',
                                     'truncated', 'prepare', 'empty', 'oversize'])
def test_bad_batch_is_rejected_before_runtime(local_build, tmp_path, monkeypatch, problem):
    tools, ref, base, _ = local_build
    monkeypatch.setattr(code_video, 'ensure_video_runtime', lambda *_: pytest.fail('unexpected runtime call'))
    shot = scene_update(tmp_path, base, 'lights')
    changes = {'id': ('data-composition-id="lights"', 'data-composition-id="other"'),
               'duration': ('data-duration="5.0"', 'data-duration="50"'),
               'width': ('data-width="1280"', 'data-width="320"'),
               'timeline': ('__timelines["lights"]', '__timelines["other"]'),
               'truncated': ('</html>', '')}
    if problem in changes:
        shot['html'] = shot['html'].replace(*changes[problem])
    elif problem in ('path', 'unknown'):
        shot['scene_id'] = '../index' if problem == 'path' else 'missing'
    elif problem == 'oversize':
        shot['html'] += 'x' * 262144
    batch = [scene_update(tmp_path, base, 'brakes'), shot]
    if problem == 'duplicate':
        batch.append(shot)
    args = dict(**ref, scene_updates=[] if problem == 'empty' else batch)
    if problem != 'prepare':
        args.update(action='refresh', source_build_id=base['build_id'])
    result = tools['prepare_code_video'](args)
    assert result['code'] == 'invalid_input', result
    assert tools['manage_code_video_plan'](dict(**ref, action='status'))['build_id'] == base['build_id']


def test_batch_failure_groups_before_limiting_and_retains_preview(local_build, tmp_path, monkeypatch):
    tools, ref, base, _ = local_build
    preview = tools['preview_code_video'](dict(build_id=base['build_id']))
    folder = tmp_path / base['project_path']
    before = code_video.snapshot(folder)
    batch = [scene_update(tmp_path, base, key) for key in ('brakes', 'lights')]
    args = dict(**ref, action='refresh', source_build_id=base['build_id'], scene_updates=batch)

    def fail(command, *_):
        candidate = Path(command[-1])
        assert all((candidate / f"compositions/{s['scene_id']}.html").read_text('utf-8') == s['html'] for s in batch)
        report = candidate / '.hyperframes/artifacts/checks'
        report.mkdir(parents=True)
        issue = dict(code='font_family_without_font_face', message='Missing A', severity='error',
                     sourceFile=str(candidate / 'compositions/brakes.html'))
        findings = [issue] * 10 + [dict(issue, sourceFile='compositions/lights.html'), dict(issue, message='Missing B')]
        findings += [dict(issue, code='gsap_non_transform_motion', selector=f'#{s}',
                          message=f'Tween on "#{s}" uses letterSpacing') for s in ('brakes', 'lights')]
        (report / 'lint.json').write_text(json.dumps(dict(ok=False, lint=dict(findings=findings))))
        raise RuntimeError('check failed')

    with monkeypatch.context() as patch:
        patch.setattr(code_video, 'run_command', fail)
        result = tools['prepare_code_video'](args)
    assert result['code'] == 'check_failed' and 'ALL scene_updates' in result['hint']
    diag = result['diagnostics']
    assert diag['errors'] == 14 and diag['omitted_groups'] == 0
    assert [i['occurrences'] for i in diag['issues']] == [11, 1, 2]
    assert diag['issues'][0]['scene_ids'] == ['brakes', 'lights']
    assert len(json.loads((tmp_path / diag['report_path']).read_text('utf-8'))['lint']['findings']) == 14
    assert code_video.snapshot(folder) == before and list(folder.parent.iterdir()) == [folder]
    status = tools['manage_code_video_plan'](dict(action='status', **ref))
    assert status['preview_url'] == preview['preview_url'] and not status['needs_refresh']
    result = tools['prepare_code_video'](args)
    assert result['ok'] and result['build_id'] != base['build_id']
    assert not tools['render_code_video'](dict(build_id=result['build_id']))['ok']


def test_scene_update_preserves_concurrent_user_edits(local_build, tmp_path, monkeypatch):
    tools, ref, base, _ = local_build
    args = dict(**ref, action='refresh', source_build_id=base['build_id'],
                scene_updates=[scene_update(tmp_path, base, 'lights')])
    file = tmp_path / base['project_path'] / 'compositions/lights.html'
    edited = file.read_text('utf-8').replace('#42D7B1', '#FFFFFF')
    monkeypatch.setattr(code_video, 'run_command', lambda *_: file.write_text(edited, 'utf-8'))
    assert tools['prepare_code_video'](args)['code'] == 'build_changed'
    monkeypatch.setattr(code_video, 'run_command', lambda *_: pytest.fail('must not overwrite local edits'))
    assert tools['prepare_code_video'](args)['code'] == 'build_changed'
    assert file.read_text('utf-8') == edited
    assert tools['manage_code_video_plan'](dict(action='status', **ref))['needs_refresh']
