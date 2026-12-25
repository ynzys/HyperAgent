"""Private, cancelable code-video build tools."""
import html
import json
import os
import re
import shutil
import threading
import uuid
from pathlib import Path

from langchain_core.tools import StructuredTool

from .attachments.audio_video_validation import media_duration_milliseconds
from .browser_components import system_browsers
from .code_video_components import ENTRY, RUNTIME, ensure_video_runtime, run_command
from .code_video_plan import ImageElement, ShapeElement, TextElement, VideoPlan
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
        for j, element in enumerate(scene.elements):
            element_id = f"{scene.id}-element-{j+1}"
            if isinstance(element, TextElement):
                text = html.escape(element.text, quote=False)
                markup = f'<div id="{element_id}" class="copy clip">{text}</div>'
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
            pieces.append(
                f'<div id="{scene.id}-item-{j+1}" class="item clip" data-start="0" data-duration="{scene.duration}" data-track-index="{j}">{markup}</div>'
            )
            if element.animation == "fade-up":
                timeline.append(
                    f'  tl.fromTo("{selector}", '
                    f'{{opacity:0.7,y:28}}, {{opacity:1,y:0,duration:0.55,ease:"power2.out"}}, 0);'
                )
            elif element.animation == "fade":
                timeline.append(
                    f'  tl.fromTo("{selector}", '
                    f'{{opacity:0.7}}, {{opacity:1,duration:0.45}}, 0);'
                )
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


def create_code_video_bundle(*, project=None, cancel_event=None, runtime_manager=None, audio_store=None, **kwargs) -> ToolBundle:
    if project is None or runtime_manager is None:
        return ToolBundle.from_tools([], source="builtin", requires_approval=False)
    project_root = Path(project.canonical_path).resolve()

    if cancel_event is None:
        cancel_event = threading.Event()

    def validate_code_video_plan(plan: dict) -> dict:
        """Check VideoPlan v1 timing and structure without installing components or rendering."""
        try:
            video = VideoPlan.model_validate(plan)
            return {"ok": True, "duration": video.duration, "scenes": len(video.scenes), "tracks": len(video.audio)}
        except ValueError as exc:
            return {"ok": False, "error": str(exc)[:800]}

    def prepare_code_video(plan: dict) -> dict:
        """Validate VideoPlan v1, install the managed renderer on demand, create an editable project, and run HyperFrames checks."""
        try:
            video = VideoPlan.model_validate(plan)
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
            state = {"build_id": build_id, "status": "ready", "duration": video.duration,
                     "title": video.title, "canvas": video.canvas.model_dump(), "check": result[-2000:]}
            (build / "build.json").write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
            return {"ok": True, **state, "plan_path": (build / "plan.json").relative_to(project_root).as_posix()}
        except Exception as exc:
            return {"ok": False, "error": f"{type(exc).__name__}: {exc}"[:800]}

    def preview_code_video(build_id: str) -> dict:
        """Capture HyperFrames review frames from a checked build."""
        try:
            build = _assert_build(project_root, build_id)
            root = ensure_video_runtime(runtime_manager, cancel_event)
            env = _runtime_environment(runtime_manager)
            snapshots = build / ".hyperframes" / "artifacts" / "snapshots"
            previous = set(snapshots.glob("**/*.png"))
            result = run_command([runtime_manager.node, root / ENTRY, "snapshot", "--frames=4",
                                  "--timeout=60000", str(build)], build, cancel_event, 180, env)
            candidates = sorted(set(snapshots.glob("**/*.png")) - previous)
            if not candidates:
                raise RuntimeError("HyperFrames reported success but produced no preview frames")
            return {"ok": True, "build_id": build_id, "preview_paths": [p.relative_to(project_root).as_posix() for p in candidates],
                    "diagnostics": result[-1200:]}
        except Exception as exc:
            return {"ok": False, "error": f"{type(exc).__name__}: {exc}"[:800]}

    def render_code_video(build_id: str) -> dict:
        """Render an approved build to MP4. Approval applies to this exact build ID."""
        try:
            build = _assert_build(project_root, build_id)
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
            duration = media_duration_milliseconds(output) / 1000
            expected = json.loads((build / "build.json").read_text("utf-8"))["duration"]
            if abs(duration - expected) > 1.0:
                output.unlink(missing_ok=True)
                raise RuntimeError(f"Rendered duration {duration:.2f}s differs from plan {expected:.2f}s")
            return {"ok": True, "build_id": build_id, "mp4_path": output.relative_to(project_root).as_posix(),
                    "duration_seconds": round(duration, 3), "bytes": output.stat().st_size, "diagnostics": result[-1200:]}
        except Exception as exc:
            return {"ok": False, "error": f"{type(exc).__name__}: {exc}"[:800]}

    tools = [
        StructuredTool.from_function(validate_code_video_plan),
        StructuredTool.from_function(prepare_code_video),
        StructuredTool.from_function(preview_code_video),
        StructuredTool.from_function(render_code_video),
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
    browsers = system_browsers()
    browser = next((path for path in browsers if path.is_file()), None)
    if browser is None:
        raise RuntimeError("Install a supported browser before using the code-video renderer")
    env["HYPERFRAMES_BROWSER_PATH"] = str(browser)
    env["PATH"] = str(manager.node.parent) + os.pathsep + env.get("PATH", "")
    return env


def _ffmpeg_path() -> str:
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except (ImportError, OSError, RuntimeError) as exc:
        raise RuntimeError("The bundled FFmpeg runtime is unavailable") from exc
