"""Private, cancelable code-video build tools."""
import html
import json
import os
import re
import shutil
import threading
import uuid
from pathlib import Path

from .attachments.audio_video_validation import media_duration_milliseconds
from .code_video_components import ENTRY, RUNTIME, ensure_video_runtime, run_command
from .component_download import DownloadCancelled
from .code_video_plan import CardElement, ImageElement, ProgressElement, TextElement, VideoPlan
from .code_video_projects import Brief, Plans, ProjectMismatch, VideoBinding, atomic_write
from .code_video_builds import (
    BuildChanged, CheckFailed, check_cancelled, cleanup, copy_inputs, snapshot, unpublished_build,
    apply_scene_updates, validate_scene_updates,
)
from .code_video_contracts import Failure, SceneUpdate, video_tool
from .code_video_checks import check_failure, collect_check
from .code_video_previews import PreviewUnavailable, previews
from .code_video_history import delete_video_project, list_video_projects, stop_project_preview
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
    main_timeline = []
    for index, scene in enumerate(plan.scenes):
        next_scene = plan.scenes[index + 1] if index + 1 < len(plan.scenes) else None
        outgoing_overlap = (
            min(next_scene.transition_duration, next_scene.duration)
            if next_scene is not None and next_scene.transition == 'fade' else 0
        )
        node = scene.id
        pieces = []
        timeline = []
        speech = next((t for t in plan.audio if t.kind == 'speech' and t.scene_id == scene.id), None)
        for j, element in enumerate(scene.elements):
            element_id = f"{scene.id}-element-{j+1}"
            if isinstance(element, (TextElement, CardElement)):
                text = html.escape(element.text, quote=False)
                style = (f'class="card" style="background:{element.color}"' if isinstance(element, CardElement)
                         else 'class="copy"')
                markup = f'<div id="{element_id}" {style}>{text}</div>'
                selector = f"#{element_id}"
            elif isinstance(element, ProgressElement):
                markup = (f'<div class="progress"><div id="{element_id}" '
                          f'style="height:100%;background:{element.color}"></div></div>')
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
            if isinstance(element, ProgressElement):
                fill_seconds = min(length-offset, max(1/plan.canvas.fps, (length-offset)*element.duration_ratio))
                timeline.append(
                    f'  tl.fromTo("{selector}", {{scaleX:0,transformOrigin:"left center"}}, '
                    f'{{scaleX:1,duration:{fill_seconds:.9g},ease:"none"}}, {offset});'
                )
            elif element.animation == "fade-up":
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
.card{{width:80%;padding:0.65em 1em;border-radius:0.45em;font-size:min(4vw,6vh);line-height:1.25;overflow-wrap:anywhere}}
.progress{{width:80%;height:2.2vh;flex:none;overflow:hidden;background:#354660;border-radius:2vh}}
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
            f'data-duration="{scene.duration + outgoing_overlap}" data-track-index="{index}"></div>'
        )
        if scene.transition == 'fade':
            fade_duration = min(scene.transition_duration, scene.duration)
            selector = f'#{scene.id}-composition'
            main_timeline.extend([
                f'  tl.set("{selector}", {{opacity:0}}, {scene.start});',
                f'  tl.to("{selector}", {{opacity:1,duration:{fade_duration}}}, {scene.start});',
            ])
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
{chr(10).join(main_timeline)}
window.__timelines=window.__timelines||{{}};window.__timelines.main=tl;tl.seek(0);
</script></body></html>"""
    (root / "index.html").write_text(document, encoding="utf-8")
    shutil.copyfile(Path(__file__).with_name("agents") / "code-video-creator" / "package.json", root / "package.json")


def _build_files(build):
    return snapshot(build)


class PendingMotion(ValueError):
    pass


def _scene_edited(scene_id, original, files):
    name = f'compositions/{scene_id}.html'
    return name in files and files[name] != original.get(name)


def _failure(exc):
    if isinstance(exc, ProjectMismatch):
        return Failure(ok=False, code='project_mismatch', error=str(exc),
                       hint='Use create for new work. Resume with status or ask for a plan ID. Do not scan directories.',
                       next_actions=['create_plan', 'ask_user'] if not exc.active else ['check_status'])
    if isinstance(exc, DownloadCancelled):
        return Failure(ok=False, code='cancelled', error='Cancelled', hint='Stop until asked to resume.', next_actions=[])
    if isinstance(exc, BuildChanged):
        code, hint = 'build_changed', 'Use prepare_code_video with action=refresh and the current source_build_id.'
    elif isinstance(exc, PreviewUnavailable):
        code, hint = 'preview_unavailable', 'Retry preview_code_video for the current build.'
    elif isinstance(exc, CheckFailed):
        return exc.args[0]
    elif isinstance(exc, PendingMotion):
        return Failure(ok=False, code='custom_motion_pending', error=str(exc)[:800],
                       hint='Use refresh with scene_updates for pending scenes. Supply complete HTML for each scene.',
                       next_actions=['edit_scenes'])
    elif getattr(exc, 'winerror', None) in (32, 33):
        code, hint = 'build_busy', 'Close the file holding the build and retry after checking status.'
    else:
        code, hint = 'operation_failed', 'Read current plan status and resolve the error before retrying.'
    return Failure(ok=False, code=code, error=f'{type(exc).__name__}: {exc}'[:800], hint=hint,
                   next_actions=['check_status'])


def _assert_build(root: Path, build_id: str, plan_id: str | None = None) -> Path:
    if not _BUILD_ID.fullmatch(build_id):
        raise ValueError("Use the exact build ID returned by prepare_code_video")
    plans = Plans(root)
    if plan_id:
        candidates = [plans.builds_folder(plan_id) / build_id]
    else:
        candidates = (directory / 'builds' / build_id for directory in plans.project_dirs())
    build = next((candidate for candidate in candidates
                  if candidate.resolve() == candidate
                  and (candidate / "build.json").is_file()
                  and not (candidate / "build.json").is_symlink()), None)
    if build is None:
        raise ValueError("Code-video build does not exist in the current project")
    state = json.loads((build / "build.json").read_text("utf-8"))
    if (state.get("build_id") != build_id or state.get("status") != "ready"
            or (plan_id is not None and state.get("plan_id") != plan_id)
            or build.parent != plans.builds_folder(state.get("plan_id") or "")):
        raise ValueError("Build is incomplete or failed HyperFrames checks")
    return build


def create_code_video_bundle(*, project=None, cancel_event=None, runtime_manager=None, audio_store=None, **kwargs) -> ToolBundle:
    if project is None or runtime_manager is None:
        return ToolBundle.from_tools([], source="builtin", requires_approval=False)
    project_root = Path(project.canonical_path).resolve()

    if cancel_event is None:
        cancel_event = threading.Event()

    from .code_video_audio import audio_defaults, private_audio_bundle
    run_id = kwargs.get('run_id')
    binding = VideoBinding(audio_store, run_id, project.id) if run_id and audio_store is not None else None
    plans = Plans(project_root, binding=binding, defaults=(lambda: audio_defaults(audio_store)) if audio_store else None)

    def manage_code_video_plan(action: str, plan_id: str = '', revision: int | None = None,
                               plan: Brief | None = None, restore_revision: int | None = None) -> dict:
        """Plan every shot before production. Use card for grouped text, progress for a moving bar.
        Declare unsupported effects in custom_motion for implementation before the first preview.
        New video: create(plan) immediately, never search old projects. Resume: status() returns active plan.
        Choose plan.narration_voice once. After permission use speech scope=all. Actions: read/status/history(plan_id),
        update(full plan), restore(restore_revision), sync_audio(measure and schedule).
        Mutations after creation need plan_id and current revision. See bundled code-video skill.
        """
        try:
            return plans.manage(action, plan_id, revision, plan, restore_revision)
        except ProjectMismatch as exc:
            return _failure(exc)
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
                if state.get('assets') == assets and state.get('build_id'):
                    build = _assert_build(project_root, state['build_id'], state['plan_id'])
                    current_build(build, build.name, ('prepared', 'previewed', 'rendered'), allow_pending=True)
                    summary = plans.summary(state, verify_files=False)
                else:
                    summary = plans.save(state, 'validated', assets=assets)
                return summary | {
                    'duration': video.duration, 'scenes': len(video.scenes), 'tracks': len(video.audio)}
            video = VideoPlan.model_validate(plan)
            return {"ok": True, "next_actions": [], "duration": video.duration, "scenes": len(video.scenes), "tracks": len(video.audio)}
        except (ValueError, OSError, KeyError) as exc:
            return _failure(exc)

    def prepared_result(build, state, actions):
        diagnostics = state.get('diagnostics')
        if diagnostics:
            # Only failed checks should point back to the previous build.
            diagnostics = dict(diagnostics, source_build_id=None)
            if actions != ['review_warnings'] and not diagnostics.get('errors'):
                diagnostics.update(issues=[], omitted_groups=0)
        return dict(ok=True, plan_id=state['plan_id'], revision=state['revision'], build_id=build.name,
                    status='ready', duration=state['duration'], title=state['title'], canvas=state['canvas'],
                    pending_scenes=state.get('pending_scenes', []), diagnostics=diagnostics,
                    check=state['check'], next_actions=actions, project_path=build.relative_to(project_root).as_posix(),
                    plan_path=(build / 'plan.json').relative_to(project_root).as_posix())

    def prepare_code_video(plan_id: str, revision: int, action: str = 'prepare', source_build_id: str | None = None,
                           scene_updates: list[SceneUpdate] | None = None) -> dict:
        """Compile or reuse a build. For custom motion, refresh with current source_build_id and
        scene_updates=[{scene_id, html}] for all target shots. Replace complete documents without deleting files.
        A failed batch is discarded. Correct it and resubmit the whole batch. Finish pending_scenes before preview.
        For existing disk edits, refresh without scene_updates. Fix blocking diagnostics by group across scene_ids.
        On review_warnings, fix only clear user-visible problems together in ONE refresh or preview immediately.
        On preview_code_video, stop editing and publish the returned build_id even if warnings remain.
        """
        try:
            check_cancelled(cancel_event)
            current = plans.load(plan_id, revision)
            if current['status'] not in ('validated', 'prepared', 'previewed', 'rendered'):
                raise ValueError('Run validate_code_video_plan first')
            video, assets = plans.validated_video(current)
            if assets != current['assets']:
                raise ValueError('Assets changed. Revalidate the plan')
            if project_root != Path(project.canonical_path).resolve():
                raise RuntimeError('Project changed')
            source = None
            pending = [s['id'] for s in current['brief']['scenes'] if s.get('custom_motion', '').strip()]
            if action == 'refresh':
                if not source_build_id or current.get('build_id') != source_build_id:
                    latest = current.get('build_id')
                    if latest:
                        return Failure(ok=False, code='build_changed', error='Refresh requires the current source_build_id',
                                       hint=f'Use source_build_id={latest}. Check status for its project_path. '
                                            'Do not edit older builds or replay changes without checking the current files.',
                                       next_actions=['check_status'])
                    raise ValueError('Prepare a build before refreshing')
                source = _assert_build(project_root, source_build_id, plan_id)
                metadata = json.loads((source / 'build.json').read_text('utf-8'))
                if metadata['plan_id'] != plan_id or metadata['revision'] != revision:
                    raise ValueError('Build belongs to another plan or revision')
                pending = current.get('pending_scenes', [])
                if scene_updates:
                    try:
                        validate_scene_updates(video, scene_updates)
                    except ValueError as exc:
                        return Failure(ok=False, code='invalid_input', error=str(exc)[:800],
                                       hint='Preserve the generated scene envelope and resubmit the batch.',
                                       next_actions=['correct_input'])
            elif current.get('build_id'):
                build = _assert_build(project_root, current['build_id'], plan_id)
                current_build(build, build.name, ('prepared', 'previewed', 'rendered'), allow_pending=True)
                return prepared_result(build, json.loads((build / 'build.json').read_text('utf-8')),
                                       plans.summary(current, verify_files=False)['next_actions'])
            root = ensure_video_runtime(runtime_manager, cancel_event)
            check_cancelled(cancel_event)
            with unpublished_build(project_root, plan_id, revision) as build:
                if source:
                    source_files = copy_inputs(source, build, video, cancel_event)
                    files = source_files
                    if scene_updates:
                        files = apply_scene_updates(build, scene_updates, current['files'], source_files, cancel_event)
                    missing = [s for s in pending if not _scene_edited(s, current['files'], files)]
                    if missing and (not scene_updates or len(missing) == len(pending)):
                        raise PendingMotion('Implement pending scenes: ' + ', '.join(missing))
                    pending = missing
                else:
                    (build / 'plan.json').write_text(video.model_dump_json(indent=2), encoding='utf-8')
                    _write_plan_html(video, build, project_root)
                    _ensure_gsap_link(root, build)
                    files = _build_files(build)
                # The CLI otherwise spawns a warm check server with the build as its working directory.
                env = dict(_runtime_environment(runtime_manager), CI='1')
                check_cancelled(cancel_event)
                try:
                    run_command([runtime_manager.node, root / ENTRY, 'check', '--no-cache', str(build)],
                                root, cancel_event, 240, env)
                except DownloadCancelled:
                    raise
                except (RuntimeError, TimeoutError) as exc:
                    raise CheckFailed(check_failure(build, plans, current, source, exc, batch=bool(scene_updates))) from exc
                check_cancelled(cancel_event)
                report = collect_check(build, plans, current, source, failed=False)
                if report.errors:
                    raise CheckFailed(check_failure(build, plans, current, source, RuntimeError('Check reported errors'),
                                                    batch=bool(scene_updates)))
                if files != _build_files(build) or (source and source_files != _build_files(source)):
                    raise BuildChanged('Build changed during HyperFrames check')
                if plans.validated_video(current)[1] != assets:
                    raise ValueError('Assets changed during check. Revalidate the plan')
                state = dict(plan_id=plan_id, revision=revision, build_id=build.name, status='ready',
                             duration=video.duration, title=video.title, canvas=video.canvas.model_dump(),
                             pending_scenes=pending, diagnostics=report.model_dump(),
                             check=(f'Passed with {report.warnings} warnings' if report.errors is not None
                                    else 'HyperFrames check passed'))
                check_cancelled(cancel_event)
                atomic_write(build / 'build.json', json.dumps(state, ensure_ascii=False, indent=2))
                review = current.get('warning_review')
                if review == 'open':
                    review = 'closed'
                elif not review and not pending and report.issues:
                    review = 'open'
                summary = plans.save(current, 'prepared', build_id=build.name, files=files,
                                     pending_scenes=pending, warning_review=review)
            return prepared_result(build, state, summary['next_actions'])
        except Exception as exc:
            return _failure(exc)

    def current_build(build, build_id, allowed, *, allow_pending=False):
        meta = json.loads((build / 'build.json').read_text('utf-8'))
        current = plans.load(meta['plan_id'], meta['revision'])
        if current.get('build_id') != build_id:
            raise ValueError('Use the current build and run preview_code_video before rendering')
        if _build_files(build) != current['files']:
            raise BuildChanged('Build changed. Refresh and preview the edited project before rendering')
        if current['status'] not in allowed:
            raise ValueError('Use the current build and run preview_code_video before rendering')
        if current.get('pending_scenes') and not allow_pending:
            raise PendingMotion('Implement before preview: ' + ', '.join(current['pending_scenes']))
        if 'assets' in current and plans.validated_video(current)[1] != current['assets']:
            raise ValueError('Assets changed. Revalidate the plan')
        return current

    def preview_code_video(build_id: str) -> dict:
        """Start HyperFrames Studio for interactive playback and review."""
        try:
            build = _assert_build(project_root, build_id)
            current = current_build(build, build_id, ('prepared', 'previewed'))
            root = ensure_video_runtime(runtime_manager, cancel_event)
            env = _runtime_environment(runtime_manager)
            key = (project_root, current['plan_id'])
            with previews.publish(key, build, runtime_manager.node, root, cancel_event, env) as preview_url:
                current = current_build(build, build_id, ('prepared', 'previewed'))
                check_cancelled(cancel_event)
                if current.get('previewed_build_id') != build_id:
                    plans.save(current, 'previewed', previewed_build_id=build_id)
            return {"ok": True, "build_id": build_id, "next_actions": ["confirm_preview"],
                    "preview_url": preview_url,
                    "instructions": "Review in HyperFrames Studio before approving render. The link expires after "
                                    "2 hours idle or a backend restart. If unavailable, call preview_code_video "
                                    "again with this build_id and share the returned link."}
        except DownloadCancelled:
            return {"ok": False, "error": "Cancelled"}
        except Exception as exc:
            return _failure(exc)

    def render_code_video(build_id: str) -> dict:
        """Render an approved build to MP4. Approval applies to this exact build ID."""
        staged_output = None
        try:
            build = _assert_build(project_root, build_id)
            current = current_build(build, build_id, ('previewed',))
            if current.get('previewed_build_id') != build_id:
                raise ValueError('Open the current HyperFrames Studio preview before rendering')
            root = ensure_video_runtime(runtime_manager, cancel_event)
            output_dir = plans.renders_folder(current['plan_id']).resolve()
            if not output_dir.is_relative_to(project_root):
                raise ValueError("Unsafe render path")
            output_dir.mkdir(parents=True, exist_ok=True)
            output = output_dir / f"{build_id}.mp4"
            staged_output = output_dir / f".{build_id}.{uuid.uuid4().hex}.part.mp4"
            env = _runtime_environment(runtime_manager)
            result = run_command([runtime_manager.node, root / ENTRY, "render", "--format=mp4",
                                  "--quality=delivery", "--workers=1", *(["--no-browser-gpu"] if os.name == "nt" else []),
                                  f"--output={staged_output}", str(build)],
                                 root, cancel_event, 900, env)
            check_cancelled(cancel_event)
            if not staged_output.is_file() or staged_output.stat().st_size == 0:
                raise RuntimeError("Renderer exited without creating an MP4")
            probe = run_command([env['HYPERFRAMES_FFPROBE_PATH'], '-v', 'error', '-show_entries',
                                 'stream=codec_type,duration', '-of', 'json', str(staged_output)], root, cancel_event, 30, env)
            streams = json.loads(probe)['streams']
            video_stream = next((s for s in streams if s['codec_type'] == 'video'), None)
            if not video_stream or (current['video']['audio'] and not any(s['codec_type'] == 'audio' for s in streams)):
                raise RuntimeError('Missing expected video or audio stream')
            duration = float(video_stream['duration'])
            expected = current['video']['duration']
            if abs(duration - expected) > 0.5 / current['video']['canvas']['fps']:
                raise RuntimeError(f"Rendered duration {duration:.2f}s differs from plan {expected:.2f}s")
            current_build(build, build_id, ('previewed',))
            check_cancelled(cancel_event)
            plans.publish_render(current, staged_output, output)
            staged_output = None
            preview_closed = previews.close((project_root, current['plan_id']), build)
            return {"ok": True, "build_id": build_id, "next_actions": ["deliver"],
                    "project_path": build.relative_to(project_root).as_posix(),
                    "mp4_path": output.relative_to(project_root).as_posix(),
                    "duration_seconds": round(duration, 3), "bytes": output.stat().st_size, "diagnostics": result[-1200:],
                    "preview_closed": preview_closed}
        except DownloadCancelled:
            return {"ok": False, "error": "Cancelled"}
        except Exception as exc:
            return _failure(exc)
        finally:
            if staged_output is not None:
                cleanup(staged_output)

    def list_code_video_projects(running_only: bool = False) -> dict:
        """List video projects in this workspace, newest update first. Leaves the active plan unchanged.
        Use title, folder and updated_at (UTC) to identify a requested video. Ask if ambiguous.
        Use plan_id and revision for management. running indicates a live Studio preview."""
        try:
            check_cancelled(cancel_event)
            projects = list_video_projects(plans, cancel=cancel_event)
            if running_only:
                projects = [item for item in projects if item.running]
            listed_revisions = {item.plan_id: item.revision for item in projects}
            if binding:
                binding.remember_listing(listed_revisions)
            active = binding.plan_id if binding else None
            return dict(ok=True, projects=projects, next_actions=[],
                        active_plan_id=active if active in listed_revisions else None)
        except Exception as exc:
            return management_failure(exc)

    def management_plans(plan_id, revision=None):
        if not binding or binding.plan_id == plan_id:
            return plans
        listed = binding.listed_revision(plan_id)
        if listed is None:
            raise ProjectMismatch('This video is missing from the latest list in this conversation.',
                                  active=bool(binding.plan_id))
        if revision is not None and revision != listed:
            raise ProjectMismatch('Requested revision differs from the last listed revision.',
                                  active=bool(binding.plan_id))
        # Use the same workspace for this operation only. Never rebind the editing tools.
        return Plans(project_root)

    def management_failure(exc):
        if isinstance(exc, PreviewUnavailable):
            return Failure(ok=False, code='preview_unavailable', error=str(exc)[:800],
                           hint='Could not stop HyperFrames. No files were deleted. Report the failure.',
                           next_actions=[])
        if isinstance(exc, DownloadCancelled):
            return _failure(exc)
        if isinstance(exc, ProjectMismatch):
            return Failure(ok=False, code='project_mismatch', error=str(exc)[:800],
                           hint='Refresh the project list. Verify the original ID and revision. Never substitute another video.',
                           next_actions=['list_code_video_projects'])
        return Failure(ok=False, code='operation_failed', error=f'{type(exc).__name__}: {exc}'[:800],
                       hint='Report the failure. Verify the project and its current state before retrying.',
                       next_actions=['check_status'])

    def stop_code_video_preview(plan_id: str) -> dict:
        """On user request, stop one video's managed HyperFrames Studio previews. Keep all files.
        Use plan_id from status for the active video or list_code_video_projects for history. Safe to repeat."""
        try:
            stop_project_preview(management_plans(plan_id), plan_id, cancel=cancel_event)
            return dict(ok=True, plan_id=plan_id, preview_closed=True, deleted=False, next_actions=[])
        except Exception as exc:
            return management_failure(exc)

    def delete_code_video_project(plan_id: str, revision: int) -> dict:
        """Only when explicitly requested, permanently delete one video including plans, audio, builds and renders.
        Use plan_id and revision from status or this chat's last list_code_video_projects. Ask if ambiguous.
        Automatically stops Studio first. Never use to rebuild."""
        try:
            target = management_plans(plan_id, revision)
            delete_video_project(target, plan_id, revision=revision, cancel=cancel_event)
            return dict(ok=True, plan_id=plan_id, revision=revision, preview_closed=True, deleted=True,
                        next_actions=[])
        except Exception as exc:
            return management_failure(exc)

    tools = [
        video_tool(manage_code_video_plan),
        video_tool(validate_code_video_plan),
        video_tool(prepare_code_video),
        video_tool(preview_code_video),
        video_tool(list_code_video_projects),
        video_tool(stop_code_video_preview),
    ]
    approval_tools = [video_tool(render_code_video), video_tool(delete_code_video_project)]
    return ToolBundle.combine(
        *([private_audio_bundle(audio_store, project, cancel_event, plans)] if audio_store is not None else []),
        ToolBundle.from_tools(tools, source="builtin", requires_approval=False),
        ToolBundle.from_tools(approval_tools, source="builtin", requires_approval=True),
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
