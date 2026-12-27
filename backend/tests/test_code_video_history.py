from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.code_video_audio import register_code_video_audio_routes
from app.code_video_previews import previews
from app.code_video_projects import Plans


def test_history_stops_only_target_before_deleting_and_keeps_files_on_failure(tmp_path, monkeypatch):
    root = tmp_path.resolve()
    project = SimpleNamespace(canonical_path=root, archived=False, removed=False)
    app = FastAPI()
    register_code_video_audio_routes(app, store=SimpleNamespace(project=lambda pid: project))
    client = TestClient(app)
    plans = Plans(root)
    brief = dict(title='同名测试', audience='test', style='simple', target_seconds=4,
                 canvas=dict(width=640, height=360), scenes=[dict(id='intro', purpose='test', estimate=4,
                 elements=[dict(type='text', text='test')])])
    first, second = [plans.manage('create', '', None, brief, None)['plan_id'] for _ in range(2)]
    folder = plans.project_folder(first)
    protected = plans.project_folder(second)
    events = []
    running = True

    def stop():
        assert folder.is_dir()
        events.append('stop')
        return not running

    studio = SimpleNamespace(stop=stop, process=SimpleNamespace(poll=lambda: None))
    monkeypatch.setattr(previews, '_sessions', {(root, first): studio})
    url = '/code-video/projects/workspace'
    rows = client.get(url).json()
    assert {row['plan_id']: row['running'] for row in rows} == {first: True, second: False}
    assert client.delete(url + '/' + first).status_code == 409
    assert events == ['stop'] and folder.exists()
    running = False
    assert client.delete(url + '/' + first).is_success
    assert events == ['stop', 'stop'] and not folder.exists() and protected.is_dir()
    assert client.delete(url + '/' + first).status_code == 404
    assert client.delete(url + '/audio').status_code == 404
    assert client.post(url + '/' + second + '/stop').is_success and protected.is_dir()
