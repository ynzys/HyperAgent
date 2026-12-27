import asyncio
import threading

import pytest

from app.code_video import CODE_VIDEO_CAPABILITY
from app.code_video import _write_plan_html
from app.code_video_plan import VideoPlan
from app.models import RuntimeEvent
from app.runtime import _tools_for_delegated_profile
from app.service import RuntimeService
from app.store import Store


@pytest.mark.parametrize("mode", ["direct", "delegate"])
@pytest.mark.parametrize("enabled", [True, False])
def test_private_video_tools(tmp_path, mode, enabled):
    class Adapter:
        def effective_context(self, _thread_id):
            return None

        async def start(self, request):
            self.request = request
            yield RuntimeEvent(kind="completed")

    store = Store(tmp_path / "state" / "foundation.sqlite3")
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    project = store.open_project(str(workspace))
    conversation = store.create_conversation(project.id)
    service = RuntimeService(store)
    service.adapter = Adapter()
    with pytest.raises(ValueError, match="private capability"):
        service._partition_capability_refs((CODE_VIDEO_CAPABILITY,))
    agent = service.agent_manager.resolve("code-video-creator")
    assert agent.builtin_capability_refs == (CODE_VIDEO_CAPABILITY,)
    with pytest.raises(ValueError, match="Only the built-in"):
        service._agent_snapshot(
            agent.model_copy(update={"scope": "project"}), mode=mode,
            skill_sources=service.skill_manager.sources_for_runtime(project), project=project,
        )
    service.tool_manager.set_builtin_capability_enabled(CODE_VIDEO_CAPABILITY, enabled=enabled)
    refs = ("agent:code-video-creator",)
    if mode == "delegate":
        refs = ("agent:video-creator", *refs)
    _, _, run = service._prepare_start(conversation.id, "Make slides", refs, (), agent_mode=mode)
    asyncio.run(service._execute(
        run.id, "Make slides", service._profile_for_run(run), service._capability_for_run(run),
        run.permission_policy, None, threading.Event(), (),
    ))
    request = service.adapter.request
    private_names = {
        "manage_code_video_plan", "make_code_video_audio", "validate_code_video_plan", "prepare_code_video",
        "preview_code_video", "render_code_video", "stop_code_video_preview", "delete_code_video_project",
        "list_code_video_projects",
    }
    if mode == "delegate":
        assert private_names.isdisjoint(request.builtin_tool_bundle.tool_sources)
        assert request.agent_builtin_tool_bundle is not None
        sibling, owner = request.agent_profiles
        bundle = request.agent_builtin_tool_bundle
        def names(profile):
            return {tool.name: tool for tool in _tools_for_delegated_profile(
                profile, agent_tool_bundle=bundle, agent_mcp_tools=[],
            )}
        assert private_names.isdisjoint(names(sibling))
        assert private_names.isdisjoint(names({"name": "legacy"}))
        assert private_names.isdisjoint(names(dict(owner, source="external")))
        tools = names(owner)
        assert "generate_video" not in tools
    else:
        owner = request.agent_profile
        bundle = request.builtin_tool_bundle
        tools = {tool.name: tool for tool in bundle.tools}
    expected = private_names if enabled else set()
    assert private_names.intersection(bundle.tool_sources) == expected
    assert private_names.intersection(tools) == expected
    assert owner["bundled_skill_resources"][0]["name"] == "code-video"
    assert set(owner['native_tool_allowlist']) == {
        'ls', 'read_file', 'glob', 'grep', 'write_file', 'edit_file', 'delete', 'execute', 'write_todos',
    }
    if enabled:
        assert "delete_code_video_project" in bundle.approval_tool_names
        assert {"list_code_video_projects", "stop_code_video_preview"}.isdisjoint(bundle.approval_tool_names)
        assert all(callable(tools[name].func) for name in private_names)
        manage = tools['manage_code_video_plan'].invoke
        plan = dict(title='Demo', audience='test', style='minimal', music='local', target_seconds=2,
                    canvas=dict(width=1280, height=720), scenes=[dict(id='intro', purpose='intro', estimate=2,
                    elements=[dict(type='text', text='Demo')])])
        draft = manage(dict(action='create', plan=plan))
        pid = draft['plan_id']
        synced = manage(dict(action='sync_audio', plan_id=pid, revision=draft['revision']))
        audio = tools['make_code_video_audio'].invoke(dict(kind='music', plan_id=pid, revision=synced['revision']))
        assert (workspace / audio['path']).is_file()
        assert tools['validate_code_video_plan'].invoke(dict(plan_id=pid, revision=audio['revision']))['duration'] == 2
    store.close()


def test_code_video_plan_rejects_duplicate_and_incomplete_scenes():
    base = dict(version=1, title="Demo", canvas=dict(width=1280, height=720), duration=4,
                scenes=[
                    dict(id="intro", start=0, duration=2, elements=[dict(type="text", text="Demo")]),
                    dict(id="second", start=2, duration=2, elements=[dict(type="text", text="End")]),
                ])
    assert VideoPlan.model_validate(base).duration == 4
    with pytest.raises(ValueError, match="Duplicate scene ID"):
        VideoPlan.model_validate({**base, "scenes": [base["scenes"][0], {**base["scenes"][1], "id": "INTRO"}]})
    with pytest.raises(ValueError, match="timeline"):
        VideoPlan.model_validate({**base, "duration": 5})
    with pytest.raises(ValueError, match="project-relative"):
        VideoPlan.model_validate({
            **base,
            "audio": [{"path": "../outside.wav", "kind": "music"}],
        })
    with pytest.raises(ValueError, match="Unknown audio scene ID"):
        VideoPlan.model_validate({
            **base,
            "audio": [{"path": "generated/code-video/audio/music.wav", "scene_id": "missing"}],
        })


def test_generated_scene_styles_target_the_scene_id(tmp_path):
    plan = VideoPlan.model_validate({
        "version": 1,
        "title": "Demo",
        "canvas": {"width": 1280, "height": 720},
        "duration": 2,
        "scenes": [{
            "id": "intro",
            "start": 0,
            "duration": 2,
            "elements": [{"type": "text", "text": "Readable title"}],
        }],
    })
    _write_plan_html(plan, tmp_path / "build", tmp_path)
    composition = (tmp_path / "build" / "compositions" / "intro.html").read_text(encoding="utf-8")
    assert "#intro{" in composition
    assert "#scene-0{" not in composition
    assert "{opacity:0.7,y:28}" in composition

def test_private_validation_without_install_and_render_approval(tmp_path):
    from types import SimpleNamespace
    from app.code_video import create_code_video_bundle

    bundle = create_code_video_bundle(project=SimpleNamespace(canonical_path=tmp_path), runtime_manager=object())
    tools = {tool.name: tool for tool in bundle.tools}
    assert bundle.approval_tool_names == {"render_code_video", "delete_code_video_project"}
    assert tools["validate_code_video_plan"].invoke({"plan": {}})["ok"] is False
    assert tools["render_code_video"].invoke({"build_id": "../outside"})["ok"] is False
    plan = dict(version=1, title="Demo", canvas=dict(width=1280, height=720, fps=25), duration=2,
                scenes=[dict(id="intro", start=0, duration=2, elements=[dict(type="text", text="Demo")])])
    assert tools["validate_code_video_plan"].invoke({"plan": plan})["ok"]
    assert not list(tmp_path.iterdir())
    plan["scenes"][0]["elements"] = [{"type": "image", "path": "script.html"}]
    assert not tools["validate_code_video_plan"].invoke({"plan": plan})["ok"]


@pytest.mark.parametrize("available", ["system", "managed", "missing"])
def test_video_browser_fallback(tmp_path, monkeypatch, available):
    from app import browser_components as browsers, code_video, code_video_components as components

    manager = browsers.BrowserComponentManager(tmp_path)
    components.register_video_components(manager)
    system = tmp_path / "edge"
    system.touch()
    managed = tmp_path / "chromium"
    managed.touch()
    monkeypatch.setattr(browsers, "system_browsers", lambda: [system] if available == "system" else [])
    monkeypatch.setattr(manager, "_core_ready", lambda: False)
    installs = []
    monkeypatch.setattr(manager, "_managed_browser", lambda: managed if available != "missing" or installs else None)
    monkeypatch.setattr(manager, "install", lambda mode: installs.append(mode))
    monkeypatch.setattr(manager, "ensure", lambda key: None)
    monkeypatch.setattr(code_video, "run_command", lambda *args: str(tmp_path / "ffprobe"))
    (tmp_path / "ffprobe").touch()
    components.ensure_video_runtime(manager)
    env = code_video._runtime_environment(manager)
    assert env["HYPERFRAMES_BROWSER_PATH"] == str(system if available == "system" else managed)
    assert installs == (["headless"] if available == "missing" else [])


def test_renderer_registry_fallback_and_progress(tmp_path, monkeypatch):
    from app import code_video_components as components
    from app.browser_components import BrowserComponentManager
    from app.component_download import DownloadCancelled

    manager = BrowserComponentManager(tmp_path)
    components.register_video_components(manager)
    manager._start_progress(components.RUNTIME)
    manager._update_installation(mirror=components.REGISTRIES[1] + "/npm/-/npm.tgz")
    events = []
    manager.set_installation_listener(lambda event: events.append(event["installation"]))
    commands = []

    def run(args, *_):
        commands.append(args)
        if len(commands) == 1:
            raise RuntimeError("offline")

    monkeypatch.setattr(components, "run_command", run)
    monkeypatch.setattr(components, "probe", lambda *_: None)
    components._install_dependencies(manager, tmp_path, "npm", tmp_path / "cache")
    assert [e["mirror"] for e in events] == [*reversed(components.REGISTRIES), None]
    assert [e["state"] for e in events] == ["extracting", "extracting", "probing"]
    assert all(e["percent"] is None and e["can_cancel"] for e in events)
    for args, event in zip(commands, events):
        assert "--registry=" + event["mirror"] in args and "--ignore-scripts" in args
    manager.cancel_event.set()
    with pytest.raises(DownloadCancelled):
        components._install_dependencies(manager, tmp_path, "npm", tmp_path / "cache")
    assert len(commands) == 2


def test_renderer_repair_and_cancel(tmp_path, monkeypatch):
    from app import code_video_components as components
    from app.browser_components import BrowserComponentManager
    from app.component_download import DownloadCancelled

    manager = BrowserComponentManager(tmp_path)
    components.register_video_components(manager)
    calls = []
    monkeypatch.setattr(manager, "browser", lambda: tmp_path / "browser")
    monkeypatch.setattr(manager, "installed", lambda key: True)
    monkeypatch.setattr(manager, "ensure", lambda key, repair=False: calls.append((key, repair)))
    components.ensure_video_runtime(manager)
    assert calls == [(components.NODE, False), (components.RUNTIME, True)]
    cancel = threading.Event()
    cancel.set()
    with pytest.raises(DownloadCancelled):
        components.ensure_video_runtime(manager, cancel)
    assert len(calls) == 2
    cancel.clear()

    def install(key):
        cancel.set()
        assert manager.cancel_event.wait(2)
        raise DownloadCancelled()

    monkeypatch.setattr(manager, "ensure", install)
    with pytest.raises(DownloadCancelled):
        components.ensure_video_runtime(manager, cancel)
    with manager.operation():
        assert not manager.cancel_event.is_set()


def test_preview_starts_hyperframes_studio_for_user_review(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from app import code_video

    build_id = "a" * 32
    from app.code_video_projects import Plans
    plans = Plans(tmp_path)
    draft = plans.manage('create', '', None, dict(title='demo', audience='test', style='simple', target_seconds=2,
                         canvas=dict(width=1280, height=720), scenes=[dict(id='intro', purpose='intro', estimate=2,
                         elements=[dict(type='text', text='Demo')])]), None)
    pid = draft['plan_id']
    build = plans.builds_folder(pid) / build_id
    build.mkdir(parents=True)
    (build / 'build.json').write_text('{' + f'"build_id":"{build_id}","status":"ready","plan_id":"{pid}","revision":1' + '}')
    for filename in ('index.html', 'plan.json', 'package.json', 'gsap.min.js'):
        (build / filename).touch()
    plans.save(plans.load(pid), 'prepared', build_id=build_id, files=code_video._build_files(build))
    monkeypatch.setattr(code_video, "ensure_video_runtime", lambda *_: tmp_path)
    monkeypatch.setattr(code_video, "_runtime_environment", lambda *_: {})
    import io
    import json
    from app import code_video_previews

    def spawn(args, **opts):
        assert {'preview', '--foreground', '--no-open', '--force-new', '--json'} <= set(args)
        assert opts['env']['HYPERFRAMES_PREVIEW_HOST'] == '127.0.0.1'
        port = next(value.split('=', 1)[1] for value in args
                    if isinstance(value, str) and value.startswith('--port='))
        ready = dict(operation='start', ok=True, result=dict(state='started', mode='foreground', ready=True,
                     pid=12, projectName=build_id, projectDir=str(build), port=int(port)))
        pipe = io.BytesIO()
        return SimpleNamespace(stdin=pipe, stdout=io.BytesIO(json.dumps(ready).encode()), pid=12,
                               poll=lambda: 0 if pipe.closed else None, wait=lambda **_: 0)

    monkeypatch.setattr(code_video_previews.subprocess, 'Popen', spawn)
    bundle = code_video.create_code_video_bundle(project=SimpleNamespace(canonical_path=tmp_path),
                                                 runtime_manager=SimpleNamespace(node="node"))
    plans.save(plans.load(pid), 'previewed', preview_paths=['old-frame.png'])
    blocked = next(t for t in bundle.tools if t.name == "render_code_video").invoke({"build_id": build_id})
    assert not blocked['ok'] and 'HyperFrames Studio' in blocked['error']
    plans.save(plans.load(pid), 'prepared', preview_url=None)
    preview = next(t for t in bundle.tools if t.name == "preview_code_video")
    with monkeypatch.context() as patch:
        patch.setattr(code_video_previews, '_READY_SECONDS', .5)
        patch.setattr(code_video_previews.Studio, 'reachable', lambda studio: False)
        failed = preview.invoke({"build_id": build_id})
        assert failed['code'] == 'preview_unavailable'
        assert plans.load(pid)['status'] == 'prepared'
    attempts = iter([False, True])
    monkeypatch.setattr(code_video_previews.Studio, 'reachable', lambda studio: next(attempts, True))
    result = preview.invoke({"build_id": build_id})
    assert result["ok"]
    assert result['preview_url'].startswith('http://127.0.0.1:')
    assert result["preview_url"].endswith(f'#project/{build_id}')
    assert plans.manage('status', pid, 1, None, None)['preview_url'] == result['preview_url']
    assert code_video_previews.previews.close((tmp_path, pid))
    assert plans.manage('status', pid, 1, None, None)['preview_url'] is None
    assert not (build / '.hyperframes' / 'artifacts' / 'snapshots').exists()


def test_studio_checks_http_project_before_sharing(tmp_path):
    import json
    from http.server import BaseHTTPRequestHandler, HTTPServer
    from types import SimpleNamespace
    from app.code_video_previews import Studio

    project = dict(id=tmp_path.name, dir=str(tmp_path), files=['index.html'])

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path == '/':
                body = b'<html>Studio</html>'
            elif self.path == '/api/projects/' + tmp_path.name:
                body = json.dumps(project).encode()
            else:
                self.send_error(404)
                return
            self.send_response(200)
            self.end_headers()
            self.wfile.write(body)

    with HTTPServer(('127.0.0.1', 0), Handler) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            studio = Studio(SimpleNamespace(poll=lambda: None), tmp_path, server.server_port, 0)
            assert studio.reachable()
            project['dir'] = str(tmp_path.parent)
            assert not studio.reachable()
            project.update(dir=str(tmp_path), files=[])
            assert not studio.reachable()
        finally:
            server.shutdown()
            thread.join()
