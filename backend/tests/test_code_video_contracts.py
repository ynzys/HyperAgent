import asyncio
import json
from types import SimpleNamespace

import pytest
from langchain_core.utils.function_calling import convert_to_openai_tool

from app.code_video import create_code_video_bundle
from app.code_video_contracts import CONTRACTS, Preview, Rendered, checked_result, video_tool
from app.code_video_projects import Plans


PID = 'a' * 32
REF = dict(plan_id=PID, revision=1)


@pytest.fixture
def tools(tmp_path):
    bundle = create_code_video_bundle(project=SimpleNamespace(canonical_path=tmp_path),
                                      audio_store=object(), runtime_manager=object())
    return {tool.name: tool for tool in bundle.tools}


def test_exported_contracts(tools):
    assert len(tools) == 9 and tools.keys() == CONTRACTS.keys()
    schemas = {}
    for name, tool in tools.items():
        schema = convert_to_openai_tool(tool)['function']['parameters']
        assert schema['additionalProperties'] is False
        assert '#/$defs' not in json.dumps(schema)
        schemas[name] = schema['properties']
        output = tool.get_output_schema()
        assert 'anyOf' in output.model_json_schema()
        failure = tool.invoke({'path': '..'} if name == 'list_code_video_projects' else {})
        assert failure['code'] == 'invalid_input'
        assert output.model_validate(failure).model_dump() == failure
        assert checked_result(name, {'kind': 'speech'}, {'ok': True})['code'] == 'invalid_output'
    assert set(schemas['make_code_video_audio']['kind']['enum']) == {'speech', 'music'}
    manage = schemas['manage_code_video_plan']
    assert len(manage['action']['enum']) == 7
    brief = manage['plan']['anyOf'][0]
    assert brief['additionalProperties'] is False
    assert 'title' in brief['properties']
    scenes = brief['properties']['scenes']
    assert scenes['maxItems'] == 120
    assert scenes['items']['additionalProperties'] is False
    elements = scenes['items']['properties']['elements']
    types = [option['properties']['type'] for option in elements['items']['oneOf']]
    assert {'card', 'progress', 'image', 'shape'} <= {item.get('const') for item in types}
    assert 'custom_motion' in scenes['items']['properties']
    assert schemas['prepare_code_video']['revision']['minimum'] == 1
    assert 'preview_url' in Preview.model_fields
    assert 'preview_closed' in Rendered.model_fields


@pytest.mark.parametrize('name, args', [
    ('manage_code_video_plan', dict(action='bad')),
    ('manage_code_video_plan', dict(action='restore', **REF)),
    ('manage_code_video_plan', dict(action='create', plan={})),
    ('manage_code_video_plan', dict(action='update', **REF)),
    ('manage_code_video_plan', dict(action='read', **REF, typo=True)),
    ('manage_code_video_plan', dict(action='status', **REF, restore_revision=1)),
    ('manage_code_video_plan', dict(action='sync_audio', plan_id=PID)),
    ('make_code_video_audio', dict(kind='music', scene_id='intro', **REF)),
    ('make_code_video_audio', dict(kind='speech', **REF)),
    ('make_code_video_audio', dict(kind='speech', scene_id='intro', text='override', **REF)),
    ('make_code_video_audio', dict(kind='sound', **REF)),
    ('validate_code_video_plan', dict(plan_id=PID)),
    ('validate_code_video_plan', dict(plan=None, **REF)),
    ('prepare_code_video', dict(plan_id=PID, revision='1')),
    ('prepare_code_video', dict(plan_id=PID, revision=True)),
    ('prepare_code_video', dict(plan_id=PID, revision=0)),
    ('preview_code_video', dict(build_id='../escape')),
    ('render_code_video', dict(build_id=PID, approved=True)),
    ('list_code_video_projects', dict(project_id='other')),
    ('stop_code_video_preview', dict(plan_id='../audio')),
    ('stop_code_video_preview', dict(plan_id=PID, pid=123)),
    ('delete_code_video_project', dict(plan_id=PID)),
    ('delete_code_video_project', dict(plan_id=PID, revision=True)),
    ('delete_code_video_project', dict(**REF, path='generated/code-video')),
])
def test_invalid_calls_do_not_start_work(tools, tmp_path, name, args):
    tool = tools[name]
    result = tool.invoke(args)
    assert result['ok'] is False and result['code'] == 'invalid_input'
    assert result['error'] and result['hint'] and result['next_actions'] == ['correct_input']
    message = asyncio.run(tool.ainvoke(dict(type='tool_call', name=name, id='call1', args=args)))
    assert message.status == 'error' and json.loads(message.content) == result
    assert not list(tmp_path.iterdir())


def test_nested_errors_and_status_hints(tools, tmp_path):
    manage = tools['manage_code_video_plan']
    shot = dict(id='intro', purpose='intro', estimate=2, elements=[dict(type='text', text='Hi', unexpected=1)])
    brief = dict(title='Demo', audience='test', style='simple', target_seconds=2,
                 canvas=dict(width=640, height=360), scenes=[shot])
    bad = manage.invoke(dict(action='create', plan=brief))
    assert bad['code'] == 'invalid_input' and 'unexpected' in bad['error']
    assert not list(tmp_path.iterdir())
    del shot['elements'][0]['unexpected']
    draft = manage.invoke(dict(action='create', plan=brief))
    assert 'sync_audio' in draft['next_actions']
    pid = draft['plan_id']
    premature = tools['prepare_code_video'].invoke(dict(plan_id=pid, revision=1))
    assert premature['code'] == 'operation_failed' and premature['next_actions'] == ['check_status']
    synced = manage.invoke(dict(action='sync_audio', plan_id=pid, revision=1))
    assert synced['next_actions'] == ['validate_code_video_plan']
    valid = tools['validate_code_video_plan'].invoke(dict(plan_id=pid, revision=2))
    assert valid['next_actions'] == ['prepare_code_video']


def test_bad_outputs_never_report_success(tools, monkeypatch):
    monkeypatch.setattr(Plans, 'manage', lambda *args: {'ok': True, 'status': 'draft'})
    bad = tools['manage_code_video_plan'].invoke(dict(action='read', **REF))
    assert bad['code'] == 'invalid_output' and not bad['ok']

    def make_code_video_audio(**kwargs):
        """Test malformed provider results."""
        return {'ok': True, 'path': 123}

    async def broken(**kwargs):
        return make_code_video_audio(**kwargs)

    audio = video_tool(make_code_video_audio, broken)
    request = dict(kind='music', **REF)
    assert audio.invoke(request)['code'] == 'invalid_output'
    assert asyncio.run(audio.ainvoke(request))['code'] == 'invalid_output'
    bad_id = checked_result('preview_code_video', dict(build_id=PID),
                            dict(ok=True, build_id='b'*32,
                                 preview_url=f'http://localhost:3002/#project/{"b"*32}',
                                 instructions='Review this build in Studio.',
                                 next_actions=['confirm_preview']))
    assert bad_id['code'] == 'invalid_output'


def test_invalid_provider_result_does_not_advance_plan(tmp_path, monkeypatch):
    from app import code_video_audio

    async def broken_provider(*args):
        return {'ok': True, 'path': 'broken.mp3', 'bytes': -1}

    monkeypatch.setattr(code_video_audio, 'generate_speech', broken_provider)
    bundle = create_code_video_bundle(project=SimpleNamespace(canonical_path=tmp_path, id='test'),
                                      audio_store=SimpleNamespace(path=tmp_path/'state.db'), runtime_manager=object())
    tools = {tool.name: tool for tool in bundle.tools}
    manage = tools['manage_code_video_plan'].invoke
    shot = dict(id='intro', narration='Hello', purpose='intro', estimate=2, elements=[dict(type='text', text='Hi')])
    brief = dict(title='Demo', audience='test', style='simple', target_seconds=2,
                 canvas=dict(width=640, height=360), scenes=[shot])
    draft = manage(dict(action='create', plan=brief))
    assert 'confirm_speech' in draft['next_actions']
    pid = draft['plan_id']
    result = asyncio.run(tools['make_code_video_audio'].ainvoke(
        dict(kind='speech', plan_id=pid, revision=1, scene_id='intro')))
    assert result['code'] == 'invalid_output'
    assert manage(dict(action='status', plan_id=pid)) == draft
