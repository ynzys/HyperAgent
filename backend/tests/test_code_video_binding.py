"""Run-scoped video workflow regression tests. No network or user workspace."""
import asyncio
import json
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app import code_video, code_video_audio


@pytest.fixture
def video(tmp_path, monkeypatch):
    root = tmp_path / 'workspace'
    root.mkdir()
    project = SimpleNamespace(id='workspace', canonical_path=root)
    store = SimpleNamespace(path=tmp_path / 'foundation.sqlite3')
    calls = []
    voices = [
        dict(name='zh-CN-YunjianNeural', gender='Male'),
        dict(name='zh-CN-YunxiNeural', gender='Male'),
        dict(name='zh-CN-XiaoxiaoNeural', gender='Female'),
    ]

    async def catalogue():
        return voices

    class Speech:
        def __init__(self, text, voice, rate):
            calls.append((text, voice, rate))

        async def save(self, path):
            if len(calls) == video_state.fail_at:
                raise HTTPException(502, 'service interrupted')
            Path(path).write_bytes(b'speech')

    monkeypatch.setattr(code_video_audio, 'system_tts_voices', catalogue)
    monkeypatch.setattr(code_video_audio.edge_tts, 'Communicate', Speech)
    monkeypatch.setattr(code_video_audio, 'media_duration_milliseconds', lambda _: 1000)
    monkeypatch.setattr(code_video_audio, '_project_audio_dir', lambda store, pid, output: audio_dir(output))

    def audio_dir(output):
        output.mkdir(parents=True, exist_ok=True)
        return root, output

    def start(run_id, message, conversation='chat'):
        store.run = lambda rid: SimpleNamespace(conversation_id=conversation, trigger_message_id=rid)
        store.message = lambda mid: SimpleNamespace(content=message)
        bundle = code_video.create_code_video_bundle(project=project, audio_store=store, run_id=run_id,
                                                      runtime_manager=object())
        return {t.name: t for t in bundle.tools}

    plan = dict(title='智能网络觉醒', audience='普通用户', style='科技', target_seconds=20,
                canvas=dict(width=1920, height=1080), narration_voice='male_steady',
                scenes=[dict(id=f's{i}', purpose='test', estimate=4, narration=f'第{i}幕',
                             elements=[dict(type='text', text='test')]) for i in range(5)])
    video_state = SimpleNamespace(start=start, root=root, plan=plan, voices=voices, calls=calls, fail_at=None)
    return video_state


def test_new_project_cannot_revise_other_video_and_status_resumes(video):
    old = video.start('1', '制作一个视频')['manage_code_video_plan'].invoke(dict(action='create', plan=video.plan))
    path = video.root / old['data']
    original = path.read_bytes()
    tools = video.start('2', '新建独立视频工程，给每一段都加配音。')
    manage = tools['manage_code_video_plan'].invoke
    ref = dict(plan_id=old['plan_id'], revision=1)
    assert manage(dict(action='update', plan=video.plan, **ref))['code'] == 'project_mismatch'
    assert tools['make_code_video_audio'].invoke(dict(kind='speech', scope='all', **ref))['code'] == 'project_mismatch'
    assert not video.calls
    new = manage(dict(action='create', plan=video.plan))
    assert new['plan_id'] != old['plan_id']
    assert manage(dict(action='status', plan_id=old['plan_id']))['code'] == 'project_mismatch'
    resume = video.start('3', '继续')['manage_code_video_plan'].invoke
    assert resume(dict(action='status'))['plan_id'] == new['plan_id']
    other = video.start('4', '做一个视频', 'second')['manage_code_video_plan'].invoke
    assert other(dict(action='read', **ref))['code'] == 'project_mismatch'
    explicit = video.start('5', '继续计划 ' + old['plan_id'], 'second')['manage_code_video_plan'].invoke
    assert explicit(dict(action='status'))['plan_id'] == old['plan_id']
    assert path.read_bytes() == original


def test_batch_checkpoints_partial_audio_and_retries_only_missing(video):
    tools = video.start('1', '制作配音版')
    manage = tools['manage_code_video_plan'].invoke
    draft = manage(dict(action='create', plan=video.plan))
    assert draft['resolved_voice'] == 'zh-CN-YunjianNeural'
    video.fail_at = 3
    audio = tools['make_code_video_audio']
    args = dict(kind='speech', scope='all', plan_id=draft['plan_id'])
    failed = asyncio.run(audio.ainvoke(dict(revision=1, **args)))
    assert failed['code'] == 'speech_failed' and failed['retryable']
    assert failed['completed_speech'] == 2 and failed['pending_speech'] == ['s2', 's3', 's4']
    assert not audio.invoke(dict(revision=1, **args))['ok']
    assert len(video.calls) == 3
    (video.root.parent / 'code-video-audio.json').write_text(json.dumps(dict(rate=30, voice='different')))
    result = audio.invoke(dict(revision=failed['revision'], **args))
    assert result['generated_scenes'] == ['s2', 's3', 's4']
    assert result['completed_speech'] == 5 and result['next_actions'] == ['sync_audio']
    assert [c[0] for c in video.calls] == ['第0幕', '第1幕', '第2幕', '第2幕', '第3幕', '第4幕']
    assert all(c[1:] == ('zh-CN-YunjianNeural', '+0%') for c in video.calls)
    again = audio.invoke(dict(revision=result['revision'], **args))
    assert not again['generated_scenes'] and len(video.calls) == 6
    assert again['revision'] == result['revision']
    ref = dict(plan_id=draft['plan_id'], revision=result['revision'])
    plan = manage(dict(action='read', **ref))['plan']
    plan['narration_voice'] = 'female_gentle'
    plan['scenes'][0]['speech_path'] = 'external.wav'
    updated = manage(dict(action='update', plan=plan, **ref))
    assert updated['pending_speech'] == ['s1', 's2', 's3', 's4']
    assert updated['resolved_voice'] == 'zh-CN-XiaoxiaoNeural'
    restored = manage(dict(action='restore', plan_id=ref['plan_id'], revision=updated['revision'],
                            restore_revision=ref['revision']))
    assert restored['resolved_voice'] == draft['resolved_voice'] and not restored['pending_speech']


def test_missing_preset_and_default_settings_cannot_override_explicit_voice(video):
    manage = video.start('1', '全片使用沉稳、自然的普通话男声。')['manage_code_video_plan'].invoke
    video.plan.pop('narration_voice')
    draft = manage(dict(action='create', plan=video.plan))
    assert draft['narration_voice'] == 'male_steady'
    assert draft['resolved_voice'] == 'zh-CN-YunjianNeural'
    wrong = dict(video.plan, narration_voice='female_gentle')
    ref = dict(action='update', plan_id=draft['plan_id'], revision=1)
    assert not manage(dict(plan=wrong, **ref))['ok']
    edit = video.start('2', '调整动画，不要新建视频工程')['manage_code_video_plan'].invoke
    assert edit(dict(plan=video.plan, **ref))['resolved_voice'] == draft['resolved_voice']
    assert not video.calls


def test_missing_male_voice_never_sends_text_or_falls_back_to_female(video):
    tools = video.start('1', '沉稳男声')
    manage = tools['manage_code_video_plan'].invoke
    draft = manage(dict(action='create', plan=video.plan))
    audio = tools['make_code_video_audio'].invoke
    args = dict(kind='speech', scope='all', plan_id=draft['plan_id'], revision=1)
    video.voices.pop(0)
    blocked = audio(args)
    assert blocked['code'] == 'voice_unavailable' and not blocked['retryable']
    assert blocked['available_presets'] == ['male_bright'] and blocked['next_actions'] == ['select_voice']
    video.voices.pop(0)
    assert audio(args)['next_actions'] == ['ask_user']
    assert manage(dict(action='status'))['revision'] == 1 and not video.calls
    assert audio(dict(scene_id='s1', **args))['code'] == 'invalid_input'
    assert audio(dict(voice='zh-CN-XiaoxiaoNeural', **args))['code'] == 'invalid_input'
    video.plan['narration_voice'] = 'zh-CN-YunjianNeural'
    assert manage(dict(action='create', plan=video.plan))['code'] == 'invalid_input'


def test_preview_stop_only_closes_target_sessions_and_can_repeat(video, monkeypatch):
    tools = video.start('1', '停止预览，保留工程')
    draft = tools['manage_code_video_plan'].invoke(dict(action='create', plan=video.plan))
    pid = draft['plan_id']
    path = video.root / draft['data']
    original = path.read_bytes()
    key = (video.root.resolve(), pid)
    events = []
    current = SimpleNamespace(stop=lambda: events.append('current') is None)
    retired = SimpleNamespace(stop=lambda: events.append('retired') is None)
    monkeypatch.setattr(code_video.previews, '_sessions', {key: current})
    monkeypatch.setattr(code_video.previews, '_retiring', {key: [retired]})
    stop = tools['stop_code_video_preview'].invoke
    for _ in range(2):
        result = stop(dict(plan_id=pid))
        assert result['ok'] and result['preview_closed'] and not result['deleted']
    assert events == ['retired', 'current'] and path.read_bytes() == original
    assert tools['manage_code_video_plan'].invoke(dict(action='status'))['plan_id'] == pid


def test_delete_checks_binding_and_revision_then_stops_before_removing(video, monkeypatch):
    manage = video.start('1', '制作视频')['manage_code_video_plan'].invoke
    first, second = [manage(dict(action='create', plan=video.plan)) for _ in range(2)]
    tools = video.start('2', '删除当前视频工程')
    delete = tools['delete_code_video_project'].invoke
    protected = video.root / first['data']
    folder = (video.root / second['data']).parent.parent
    pid = second['plan_id']
    ref = dict(plan_id=pid, revision=second['revision'])
    key = (video.root.resolve(), pid)
    other = (video.root.resolve(), first['plan_id'])
    events = []

    def stop():
        assert folder.is_dir()
        events.append('stop')
        return len(events) > 1

    sessions = {key: SimpleNamespace(stop=stop), other: SimpleNamespace(stop=lambda: pytest.fail('wrong studio'))}
    monkeypatch.setattr(code_video.previews, '_sessions', sessions)
    wrong = dict(plan_id=first['plan_id'])
    assert tools['stop_code_video_preview'].invoke(wrong)['code'] == 'project_mismatch'
    assert delete(dict(**wrong, revision=1))['code'] == 'project_mismatch'
    assert not delete(dict(ref, revision=ref['revision']+1))['ok'] and not events
    blocked = delete(ref)
    assert blocked['code'] == 'preview_unavailable' and blocked['next_actions'] == []
    assert events == ['stop'] and (video.root / second['data']).is_file()
    result = delete(ref)
    assert result['ok'] and result['preview_closed'] and result['deleted'] and result['plan_id'] == pid
    assert events == ['stop', 'stop'] and not folder.exists()
    assert protected.is_file() and set(sessions) == {other}
    assert video.start('3', '继续')['manage_code_video_plan'].invoke(dict(action='status'))['code'] == 'project_mismatch'


def test_delete_cancelled_during_stop_keeps_project(video, monkeypatch):
    cancel = threading.Event()
    bundle = code_video.create_code_video_bundle(project=SimpleNamespace(canonical_path=video.root),
                                                 runtime_manager=object(), cancel_event=cancel)
    tools = {tool.name: tool for tool in bundle.tools}
    draft = tools['manage_code_video_plan'].invoke(dict(action='create', plan=video.plan))
    key = (video.root.resolve(), draft['plan_id'])
    studio = SimpleNamespace(stop=lambda: cancel.set() is None)
    monkeypatch.setattr(code_video.previews, '_sessions', {key: studio})
    result = tools['delete_code_video_project'].invoke(dict(plan_id=draft['plan_id'], revision=draft['revision']))
    assert result['code'] == 'cancelled' and (video.root / draft['data']).is_file()


def test_list_and_manage_same_title_history_without_switching_edit_target(video, monkeypatch):
    tools = video.start('1', '查看工程列表')
    listing = tools['list_code_video_projects'].invoke
    assert listing({}) == dict(ok=True, projects=[], active_plan_id=None, next_actions=[])
    assert not list(video.root.iterdir())
    manage = tools['manage_code_video_plan'].invoke
    first, second = [manage(dict(action='create', plan=video.plan)) for _ in range(2)]
    pid = first['plan_id']
    key = (video.root.resolve(), pid)
    studio = SimpleNamespace(stop=lambda: True, process=SimpleNamespace(poll=lambda: None))
    monkeypatch.setattr(code_video.previews, '_sessions', {key: studio})
    result = listing({})
    assert result['active_plan_id'] == second['plan_id']
    projects = result['projects']
    assert len(projects) == 2 and projects[0]['updated_at'] >= projects[1]['updated_at']
    assert {p['title'] for p in projects} == {video.plan['title']}
    assert len({p['folder'] for p in projects}) == 2
    old = next(p for p in projects if p['plan_id'] == pid)
    assert old['running'] and old['status'] == 'draft' and old['revision'] == 1
    assert listing(dict(running_only=True))['projects'] == [old]
    assert manage(dict(action='read', plan_id=pid))['code'] == 'project_mismatch'
    ref = dict(plan_id=pid, revision=old['revision'])
    other = video.start('2', '查看其他工程', 'unbound')
    assert other['delete_code_video_project'].invoke(ref)['code'] == 'project_mismatch'
    assert tools['stop_code_video_preview'].invoke(dict(plan_id=pid))['ok']
    assert not any(p['running'] for p in listing({})['projects'])
    assert tools['delete_code_video_project'].invoke(ref)['deleted']
    assert not (video.root / first['data']).exists()
    assert [p['plan_id'] for p in listing({})['projects']] == [second['plan_id']]
    assert video.start('3', '继续')['manage_code_video_plan'].invoke(dict(action='status'))['plan_id'] == second['plan_id']


def test_list_skips_invalid_metadata_and_delete_rechecks_disk_revision(video):
    create = video.start('1', '制作视频')['manage_code_video_plan'].invoke
    draft = create(dict(action='create', plan=video.plan))
    path = video.root / draft['data']
    bad = path.parents[2] / 'bad-11223344' / 'plan'
    bad.mkdir(parents=True)
    (bad / 'plan.json').write_text('{', encoding='utf-8')
    tools = video.start('2', '列出视频工程', 'other')
    listing = tools['list_code_video_projects'].invoke
    result = listing({})
    assert result['active_plan_id'] is None and len(result['projects']) == 1
    ref = dict(plan_id=draft['plan_id'], revision=draft['revision'])
    assert create(dict(action='update', plan=video.plan, **ref))['revision'] == 2
    delete = tools['delete_code_video_project'].invoke
    assert not delete(ref)['ok'] and path.is_file()
    assert not delete(dict(ref, revision=2))['ok'] and path.is_file()
    assert listing({})['projects'][0]['revision'] == 2
    assert delete(dict(ref, revision=2))['deleted'] and not path.exists()


def test_history_management_across_runs_keeps_active_video_and_isolates_chats(video, monkeypatch):
    create = video.start('1', '制作两个视频')['manage_code_video_plan'].invoke
    old, active = [create(dict(action='create', plan=video.plan)) for _ in range(2)]
    pid = old['plan_id']
    ref = dict(plan_id=pid, revision=old['revision'])
    key = (video.root.resolve(), pid)
    studio = SimpleNamespace(stop=lambda: True, process=SimpleNamespace(poll=lambda: None))
    monkeypatch.setattr(code_video.previews, '_sessions', {key: studio})
    listing = video.start('5', '列出工程')['list_code_video_projects'].invoke({})
    assert listing['active_plan_id'] == active['plan_id']
    assert any(p['plan_id'] == pid and p['running'] for p in listing['projects'])
    unrelated = video.start('other', '删除', 'other-chat')
    assert unrelated['delete_code_video_project'].invoke(ref)['code'] == 'project_mismatch'
    stopped = video.start('6', '停止这个预览')['stop_code_video_preview'].invoke(dict(plan_id=pid))
    assert stopped['ok'] and key not in code_video.previews._sessions
    assert (video.root / old['data']).exists()
    video.start('7', '再查一次')['list_code_video_projects'].invoke({})
    deleted = video.start('8', '删除。')['delete_code_video_project'].invoke(ref)
    assert deleted['ok'] and not (video.root / old['data']).exists()
    assert video.start('9', '继续制作')['manage_code_video_plan'].invoke(dict(action='status'))['plan_id'] == active['plan_id']


def test_unbound_history_delete_across_runs_rejects_a_changed_revision(video):
    create = video.start('1', '制作视频')['manage_code_video_plan'].invoke
    draft = create(dict(action='create', plan=video.plan))
    ref = dict(plan_id=draft['plan_id'], revision=draft['revision'])
    listing = video.start('2', '列出视频工程', 'manager')['list_code_video_projects'].invoke({})
    assert listing['active_plan_id'] is None
    assert create(dict(action='update', plan=video.plan, **ref))['revision'] == 2
    delete = video.start('3', '删除。', 'manager')['delete_code_video_project'].invoke
    assert not delete(ref)['ok']
    assert not delete(dict(ref, revision=2))['ok']
    assert (video.root / draft['data']).is_file()
    video.start('4', '重新查看', 'manager')['list_code_video_projects'].invoke({})
    delete = video.start('5', '删除新版', 'manager')['delete_code_video_project'].invoke
    assert delete(dict(ref, revision=2))['deleted']
