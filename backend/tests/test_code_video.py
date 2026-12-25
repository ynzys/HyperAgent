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
    name = "prepare_code_video"
    if mode == "delegate":
        assert name not in request.builtin_tool_bundle.tool_sources
        assert request.agent_builtin_tool_bundle is not None
        sibling, owner = request.agent_profiles
        bundle = request.agent_builtin_tool_bundle
        def names(profile):
            return [tool.name for tool in _tools_for_delegated_profile(
                profile, agent_tool_bundle=bundle, agent_mcp_tools=[],
            )]
        assert name not in names(sibling)
        assert name not in names({"name": "legacy"})
        assert name not in names(dict(owner, source="external"))
        assert (name in names(owner)) == enabled
        assert "generate_video" not in names(owner)
    else:
        owner = request.agent_profile
        bundle = request.builtin_tool_bundle
    assert (name in bundle.tool_sources) == enabled
    assert owner["bundled_skill_resources"][0]["name"] == "code-video"
    if enabled:
        plan = dict(version=1, title="Demo", canvas=dict(width=1280, height=720), duration=2,
                    scenes=[dict(id="intro", start=0, duration=2, elements=[dict(type="text", text="Demo")])])
        assert VideoPlan.model_validate(plan).duration == 2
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
    assert bundle.approval_tool_names == {"render_code_video"}
    assert tools["validate_code_video_plan"].invoke({"plan": {}})["ok"] is False
    assert tools["render_code_video"].invoke({"build_id": "../outside"})["ok"] is False
    plan = dict(version=1, title="Demo", canvas=dict(width=1280, height=720, fps=25), duration=2,
                scenes=[dict(id="intro", start=0, duration=2, elements=[dict(type="text", text="Demo")])])
    assert tools["validate_code_video_plan"].invoke({"plan": plan})["ok"]
    assert not list(tmp_path.iterdir())
    plan["scenes"][0]["elements"] = [{"type": "image", "path": "script.html"}]
    assert not tools["validate_code_video_plan"].invoke({"plan": plan})["ok"]


def test_renderer_repair_and_cancel(tmp_path, monkeypatch):
    from app import code_video_components as components
    from app.browser_components import BrowserComponentManager
    from app.component_download import DownloadCancelled

    manager = BrowserComponentManager(tmp_path)
    components.register_video_components(manager)
    calls = []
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


def test_preview_never_reports_source_image_as_snapshot(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from app import code_video

    build_id = "a" * 32
    build = tmp_path / "generated" / "code-video" / "builds" / build_id
    build.mkdir(parents=True)
    (build / "build.json").write_text('{"build_id":"' + build_id + '","status":"ready"}')
    (build / "source.png").touch()
    monkeypatch.setattr(code_video, "ensure_video_runtime", lambda *_: tmp_path)
    monkeypatch.setattr(code_video, "_runtime_environment", lambda *_: {})
    monkeypatch.setattr(code_video, "run_command", lambda *_: "")
    bundle = code_video.create_code_video_bundle(project=SimpleNamespace(canonical_path=tmp_path),
                                                 runtime_manager=SimpleNamespace(node="node"))
    result = next(t for t in bundle.tools if t.name == "preview_code_video").invoke({"build_id": build_id})
    assert not result["ok"] and "no preview frames" in result["error"]
