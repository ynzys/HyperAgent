"""Private, cancelable code-video build tools."""
import html
import json
import os
import re
import socket
import shutil
import threading
import time
import uuid
from pathlib import Path
from urllib.error import URLError
from urllib.parse import urlsplit
from urllib.request import urlopen

from .attachments.audio_video_validation import media_duration_milliseconds
from .code_video_components import ENTRY, RUNTIME, ensure_video_runtime, run_command
from .code_video_plan import ImageElement, ShapeElement, TextElement, VideoPlan
from .code_video_projects import Brief, Plans, digest
from .code_video_contracts import video_tool
from .tooling import ToolBundle

CODE_VIDEO_CAPABILITY = "builtin:code-video"
_BUILD_ID = re.compile(r"^[0-9a-f]{32}$")


def owns_code_video(profile: dict) -> bool:
    return profile.get("name") == "code-video-creator" and profile.get("scope") == "distribution" and profile.get("source") == "builtin"


def _write_plan_html(plan: VideoPlan, root: Path, project_root: Path) -> None:
    width, height = plan.canvas.width, plan.canvas.height
    compositions = root / "compositions"
    compositions.mkdir(parents=True, exist_ok=True)
    scenes = []
    for index, scene in enumerate(plan.scenes):
        node = scene.id
        pieces = []
        timeline = []
        speech = next((t for t in plan.audio if t.kind == 'speech' and t.scene_id == scene.id), None)
        for j, element in enumerate(scene.elements):
            element_id = f"{scene.id}-element-{j+1}"
            if isinstance(element, TextElement):
                text = html.escape(element.text, quote=False)
                markup = f'<div id="{element_id}" class="copy">{text}</div>'
                selector = f"#{element_id}"
            elif isinstance(element, ImageElement):
                source = (project_root / element.path).resolve()
                if not source.is_relative_to(project_root) or not source.is_file():
                    raise ValueError(f"Image path does not exist inside the current project: {element.path}")
                image_root = root / "assets"
                image_root.mkdir(exist_ok=True)
                filename = f"image-{index}-{j}{source.suffix.lower()}"
                shutil.copyfile(source, image_root / filename)
                markup = (
                    f'<img id="{element_id}" class="visual clip" style="object-fit:{element.fit}" src="../assets/{filename}" '
                    f'alt="{html.escape(element.alt, quote=True)}">'
                )
                selector = f"#{element_id}"
            else:
                shape_style = (
                    f"width:{element.width_percent}%;height:{element.height_percent}%;"
                    f"background:{element.color};border-radius:{'50%' if element.shape == 'circle' else '12px'}"
                )
                markup = f'<div id="{element_id}" class="visual clip" style="{shape_style}" aria-hidden="true"></div>'
                selector = f"#{element_id}"
            offset = round(speech.start - scene.start, 9) if speech else 0
            caption = element.type == 'caption' and speech is not None
            start = offset if caption else 0
            length = speech.duration if caption else scene.duration
            pieces.append(
                f'<div id="{scene.id}-item-{j+1}" class="item clip" data-start="{start}" data-duration="{length}" data-track-index="{j}">{markup}</div>'
            )
            if element.animation == "fade-up":
                timeline.append(
                    f'  tl.fromTo("{selector}", '
                    f'{{opacity:0.7,y:28}}, {{opacity:1,y:0,duration:{min(0.55, length-offset+start)},ease:"power2.out"}}, {offset});'
                )
            elif element.animation == "fade":
                timeline.append(
                    f'  tl.fromTo("{selector}", '
                    f'{{opacity:0.7}}, {{opacity:1,duration:{min(0.45, length-offset+start)}}}, {offset});'
                )
            if caption:
                timeline.append(f'  tl.set("{selector}", {{visibility:"hidden"}}, 0);')
                timeline.append(f'  tl.set("{selector}", {{visibility:"visible"}}, {start});')
                timeline.append(f'  tl.set("{selector}", {{visibility:"hidden"}}, {start+length});')
        composition = f"""<!doctype html><html><head><meta charset="utf-8">
<style>*{{box-sizing:border-box}}html,body{{margin:0;width:{width}px;height:{height}px;overflow:hidden}}
#{node}{{width:100%;height:100%;display:flex;flex-direction:column;align-items:center;justify-content:center;
gap:24px;padding:8% 10%;text-align:center;background:linear-gradient(145deg,#101522,#18273b);
color:#fff;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',sans-serif}}
.copy{{font-size:min(8vw,96px);line-height:1.13;font-weight:650;max-width:100%;overflow-wrap:anywhere;
text-shadow:0 3px 18px #0008}}.item{{display:contents}}.visual{{max-width:80%;max-height:62%;object-fit:contain}}
</style></head><body>
<section id="{scene.id}" data-composition-id="{scene.id}" data-start="0" data-duration="{scene.duration}"
data-width="{width}" data-height="{height}">{''.join(pieces)}</section>
<script src="../gsap.min.js"></script><script>const tl=gsap.timeline({{paused:true}});
{chr(10).join(timeline)}
window.__timelines=window.__timelines||{{}};window.__timelines["{scene.id}"]=tl;tl.seek(0);</script></body></html>"""
        (compositions / f"{scene.id}.html").write_text(composition, encoding="utf-8")
        scenes.append(
            f'<div id="{scene.id}-composition" class="clip" data-composition-id="{scene.id}" '
            f'data-composition-src="compositions/{scene.id}.html" data-start="{scene.start}" '
            f'data-duration="{scene.duration}" data-track-index="{index}"></div>'
        )
    audio_root = root / "assets"
    if plan.audio:
        audio_root.mkdir(exist_ok=True)
    for index, track in enumerate(plan.audio):
        source = (project_root / track.path).resolve()
        if not source.is_relative_to(project_root) or not source.is_file():
            raise ValueError(f"Audio path does not exist inside the current project: {track.path}")
        duration = media_duration_milliseconds(source) / 1000
        playback = track.duration if track.duration is not None else min(duration, plan.duration - track.start)
        if track.kind == 'speech' and abs(duration - playback) > 1e-6:
            raise ValueError('Speech duration changed. Run sync_audio again')
        if playback > duration + 0.05 or playback <= 0:
            raise ValueError(f"Audio duration is invalid for {track.path}")
        filename = f"audio-{index}{source.suffix.lower()}"
        shutil.copyfile(source, audio_root / filename)
        scenes.append(
            f'<audio id="audio-track-{index}" src="assets/{filename}" data-start="{track.start}" '
            f'data-duration="{playback}" data-track-index="{120 + index}" data-volume="{track.volume}"></audio>'
        )
    document = f"""<!doctype html>
<html><head><meta charset="utf-8"><meta name="viewport" content="width={width},height={height}">
<title>{html.escape(plan.title)}</title><style>
*{{box-sizing:border-box}}html,body{{margin:0;width:{width}px;height:{height}px;overflow:hidden;background:#101522}}
#root{{position:relative;width:{width}px;height:{height}px;overflow:hidden}}
</style></head><body><main id="root" data-composition-id="main" data-fps="{plan.canvas.fps}" data-start="0" data-duration="{plan.duration}" data-width="{width}" data-height="{height}">
{''.join(scenes)}
</main><script src="gsap.min.js"></script><script>
const tl=gsap.timeline({{paused:true}});
window.__timelines=window.__timelines||{{}};window.__timelines.main=tl;tl.seek(0);
</script></body></html>"""
    (root / "index.html").write_text(document, encoding="utf-8")
    shutil.copyfile(Path(__file__).with_name("agents") / "code-video-creator" / "package.json", root / "package.json")


def _build_files(build):
    files = [build / name for name in ('index.html', 'gsap.min.js', 'package.json', 'plan.json')]
    for folder in ('compositions', 'assets'):
        files.extend(p for p in (build / folder).rglob('*') if p.is_file())
    return {p.relative_to(build).as_posix(): digest(p) for p in files}


def _assert_build(root: Path, build_id: str) -> Path:
    if not _BUILD_ID.fullmatch(build_id):
        raise ValueError("Use the exact build ID returned by prepare_code_video")
    build = (root / "generated" / "code-video" / "builds" / build_id).resolve()
    if not build.is_relative_to(root.resolve()) or not (build / "build.json").is_file():
        raise ValueError("Code-video build does not exist in the current project")
    state = json.loads((build / "build.json").read_text("utf-8"))
    if state.get("build_id") != build_id or state.get("status") != "ready":
        raise ValueError("Build is incomplete or failed HyperFrames checks")
    return build


def _studio_preview_url(runtime_manager, root, build, cancel_event, env, existing_url=None):
    def is_live(url):
        parsed = urlsplit(url or '')
        if parsed.scheme != 'http' or parsed.hostname not in ('localhost', '127.0.0.1'):
            return False
        if parsed.path != '/' or parsed.fragment != f'project/{build.name}' or not parsed.port:
            return False
        try:
            with urlopen(url, timeout=1) as response:
                return response.status == 200
        except (OSError, URLError, ValueError):
            return False

    if is_live(existing_url):
        return existing_url

    with socket.socket() as listener:
        listener.bind(('127.0.0.1', 0))
        port = listener.getsockname()[1]
    output = run_command(
        [runtime_manager.node, root / ENTRY, 'preview', '--background', '--no-open',
         f'--port={port}', str(build)],
        build, cancel_event, 180, env,
    )
    match = re.search(r'(?m)^\s*Studio\s+(http://localhost:\d+/#project/[0-9a-f]{32})\s*$', output)
    url = match.group(1) if match else f'http://localhost:{port}/#project/{build.name}'
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        if cancel_event and cancel_event.is_set():
            raise RuntimeError('Preview startup was cancelled')
        if is_live(url):
            return url
        time.sleep(0.2)
    raise RuntimeError('HyperFrames Studio did not become available')


def _stop_studio_preview(runtime_manager, root, build, cancel_event, env):
    return run_command(
        [runtime_manager.node, root / ENTRY, 'preview', '--stop', str(build)],
        build, cancel_event, 30, env,
    )


def create_code_video_bundle(*, project=None, cancel_event=None, runtime_manager=None, audio_store=None, **kwargs) -> ToolBundle:
    if project is None or runtime_manager is None:
        return ToolBundle.from_tools([], source="builtin", requires_approval=False)
    project_root = Path(project.canonical_path).resolve()

    if cancel_event is None:
        cancel_event = threading.Event()

    plans = Plans(project_root)

    def manage_code_video_plan(action: str, plan_id: str = '', revision: int | None = None,
                               plan: Brief | None = None, restore_revision: int | None = None) -> dict:
        """Create a brief before production. Actions: create(plan), read/status/history(plan_id),
        update(full plan), restore(restore_revision), sync_audio(measure and schedule).
        Mutations after creation need plan_id and current revision. See bundled code-video skill.
        """
        try:
            return plans.manage(action, plan_id, revision, plan, restore_revision)
        except (ValueError, OSError, KeyError) as exc:
            return {'ok': False, 'error': str(exc)[:800]}

    def validate_code_video_plan(plan_id: str = '', revision: int | None = None, plan: VideoPlan | None = None) -> dict:
        """Validate synced plan_id and revision including assets before preparation. Raw v1 checks are diagnostic only."""
        try:
            if plan_id:
                state = plans.load(plan_id, revision)
                if revision is None or 'video' not in state:
                    raise ValueError('Run sync_audio and supply the current revision')
                video, assets = plans.validated_video(state)
                return plans.save(state, 'validated', assets=assets, build_id=None, mp4_path=None) | {
                    'duration': video.duration, 'scenes': len(video.scenes), 'tracks': len(video.audio)}
            video = VideoPlan.model_validate(plan)
            return {"ok": True, "next_actions": [], "duration": video.duration, "scenes": len(video.scenes), "tracks": len(video.audio)}
        except (ValueError, OSError, KeyError) as exc:
            return {"ok": False, "error": str(exc)[:800]}

    def prepare_code_video(plan_id: str, revision: int) -> dict:
        """Prepare an editable HyperFrames build only for a validated revision. Installs components on demand."""
        try:
            current = plans.load(plan_id, revision)
            if current['status'] != 'validated':
                raise ValueError('Run validate_code_video_plan first')
            video, assets = plans.validated_video(current)
            if assets != current['assets']:
                raise ValueError('Assets changed. Revalidate the plan')
            if project_root != Path(project.canonical_path).resolve():
                raise RuntimeError("Project changed")
            root = ensure_video_runtime(runtime_manager, cancel_event)
            if cancel_event and cancel_event.is_set():
                return {"ok": False, "error": "Cancelled"}
            build_id = uuid.uuid4().hex
            build = (project_root / "generated" / "code-video" / "builds" / build_id).resolve()
            if not build.is_relative_to(project_root):
                raise ValueError("Unsafe project path")
            build.mkdir(parents=True, exist_ok=False)
            (build / "plan.json").write_text(video.model_dump_json(indent=2), encoding="utf-8")
            _write_plan_html(video, build, project_root)
            _ensure_gsap_link(root, build)
            env = _runtime_environment(runtime_manager)
            result = run_command([runtime_manager.node, root / ENTRY, "check", "--no-cache", str(build)],
                                 build, cancel_event, 240, env)
            state = {"plan_id": plan_id, "revision": revision, "build_id": build_id, "status": "ready", "duration": video.duration,
                     "title": video.title, "canvas": video.canvas.model_dump(), "check": result[-2000:]}
            (build / "build.json").write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
            plans.save(current, "prepared", build_id=build_id, files=_build_files(build), preview_url=None)
            return {"ok": True, **state, "next_actions": ["preview_code_video"], "project_path": build.relative_to(project_root).as_posix(),
                    "plan_path": (build / "plan.json").relative_to(project_root).as_posix()}
        except Exception as exc:
            return {"ok": False, "error": f"{type(exc).__name__}: {exc}"[:800]}

    def current_build(build, build_id, allowed):
        meta = json.loads((build / 'build.json').read_text('utf-8'))
        current = plans.load(meta['plan_id'], meta['revision'])
        if current.get('build_id') != build_id:
            raise ValueError('Use the current build and run preview_code_video before rendering')
        if _build_files(build) != current['files']:
            raise ValueError('Build changed. Revalidate, prepare and preview again')
        if current['status'] not in allowed:
            raise ValueError('Use the current build and run preview_code_video before rendering')
        return current

    def preview_code_video(build_id: str) -> dict:
        """Start HyperFrames Studio for interactive playback and review."""
        try:
            build = _assert_build(project_root, build_id)
            current = current_build(build, build_id, ('prepared', 'previewed'))
            root = ensure_video_runtime(runtime_manager, cancel_event)
            env = _runtime_environment(runtime_manager)
            preview_url = _studio_preview_url(runtime_manager, root, build, cancel_event, env,
                                              current.get('preview_url'))
            current_build(build, build_id, ('prepared', 'previewed'))
            plans.save(current, 'previewed', preview_url=preview_url)
            return {"ok": True, "build_id": build_id, "next_actions": ["confirm_preview"],
                    "preview_url": preview_url,
                    "instructions": "Open the HyperFrames Studio link to play and review the current build before approving render."}
        except Exception as exc:
            return {"ok": False, "error": f"{type(exc).__name__}: {exc}"[:800]}

    def render_code_video(build_id: str) -> dict:
        """Render an approved build to MP4. Approval applies to this exact build ID."""
        try:
            build = _assert_build(project_root, build_id)
            current = current_build(build, build_id, ('previewed',))
            if not current.get('preview_url'):
                raise ValueError('Open the current HyperFrames Studio preview before rendering')
            root = ensure_video_runtime(runtime_manager, cancel_event)
            output_dir = (project_root / "generated" / "code-video" / "renders").resolve()
            if not output_dir.is_relative_to(project_root):
                raise ValueError("Unsafe render path")
            output_dir.mkdir(parents=True, exist_ok=True)
            output = output_dir / f"{build_id}.mp4"
            env = _runtime_environment(runtime_manager)
            result = run_command([runtime_manager.node, root / ENTRY, "render", "--format=mp4",
                                  "--quality=delivery", "--workers=1", *(["--no-browser-gpu"] if os.name == "nt" else []),
                                  f"--output={output}", str(build)],
                                 build, cancel_event, 900, env)
            if not output.is_file() or output.stat().st_size == 0:
                raise RuntimeError("Renderer exited without creating an MP4")
            probe = run_command([env['HYPERFRAMES_FFPROBE_PATH'], '-v', 'error', '-show_entries',
                                 'stream=codec_type,duration', '-of', 'json', str(output)], build, cancel_event, 30, env)
            streams = json.loads(probe)['streams']
            video_stream = next((s for s in streams if s['codec_type'] == 'video'), None)
            if not video_stream or (current['video']['audio'] and not any(s['codec_type'] == 'audio' for s in streams)):
                raise RuntimeError('Missing expected video or audio stream')
            duration = float(video_stream['duration'])
            expected = current['video']['duration']
            if abs(duration - expected) > 0.5 / current['video']['canvas']['fps']:
                output.unlink(missing_ok=True)
                raise RuntimeError(f"Rendered duration {duration:.2f}s differs from plan {expected:.2f}s")
            current_build(build, build_id, ('previewed',))
            preview_closed = False
            if current.get('preview_url'):
                try:
                    _stop_studio_preview(runtime_manager, root, build, cancel_event, env)
                    preview_closed = True
                except Exception:
                    preview_closed = False
            plans.save(current, 'rendered', mp4_path=output.relative_to(project_root).as_posix(),
                       preview_url=None if preview_closed else current.get('preview_url'))
            return {"ok": True, "build_id": build_id, "next_actions": ["deliver"],
                    "project_path": build.relative_to(project_root).as_posix(),
                    "mp4_path": output.relative_to(project_root).as_posix(),
                    "duration_seconds": round(duration, 3), "bytes": output.stat().st_size, "diagnostics": result[-1200:],
                    "preview_closed": preview_closed}
        except Exception as exc:
            return {"ok": False, "error": f"{type(exc).__name__}: {exc}"[:800]}

    tools = [
        video_tool(manage_code_video_plan),
        video_tool(validate_code_video_plan),
        video_tool(prepare_code_video),
        video_tool(preview_code_video),
        video_tool(render_code_video),
    ]
    from .code_video_audio import private_audio_bundle
    return ToolBundle.combine(
        *([private_audio_bundle(audio_store, project, cancel_event)] if audio_store is not None else []),
        ToolBundle.from_tools(tools[:-1], source="builtin", requires_approval=False),
        ToolBundle.from_tools(tools[-1:], source="builtin", requires_approval=True),
    )


def _ensure_gsap_link(runtime_root: Path, build: Path) -> None:
    source = runtime_root / "node_modules" / "gsap" / "dist" / "gsap.min.js"
    destination = build / "gsap.min.js"
    if not source.is_file():
        raise RuntimeError("Managed GSAP runtime is missing")
    if not destination.exists():
        shutil.copyfile(source, destination)


def _runtime_environment(manager) -> dict:
    env = dict(os.environ)
    env["HYPERFRAMES_SKIP_SKILLS"] = "1"
    env["HYPERFRAMES_FFMPEG_PATH"] = _ffmpeg_path()
    root = manager.path(RUNTIME)
    ffprobe = run_command(
        [manager.node, "-e", "process.stdout.write(require('@ffprobe-installer/ffprobe').path)"],
        root, manager.cancel_event, 15,
    )
    if not Path(ffprobe).is_file():
        raise RuntimeError("The managed FFprobe executable is missing")
    env["HYPERFRAMES_FFPROBE_PATH"] = ffprobe
    browser = manager.browser()
    if browser is None:
        raise RuntimeError("No usable system browser or managed Chromium found for video rendering")
    env["HYPERFRAMES_BROWSER_PATH"] = str(browser)
    env["PATH"] = str(manager.node.parent) + os.pathsep + env.get("PATH", "")
    return env


def _ffmpeg_path() -> str:
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except (ImportError, OSError, RuntimeError) as exc:
        raise RuntimeError("The bundled FFmpeg runtime is unavailable") from exc
