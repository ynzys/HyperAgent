"""Versioned project briefs and measured, frame-based timelines."""
import hashlib
import json
import logging
import math
import re
import threading
import uuid
import wave
from typing import Literal

from pydantic import Field, model_validator

from .attachments.audio_video_validation import media_duration_milliseconds
from .code_video_plan import AudioTrack, Canvas, ImageElement, PlanModel, ProgressElement, Scene, VideoPlan, VisualElement

_LOCK = threading.RLock()
VoicePreset = Literal['default', 'male_steady', 'male_bright', 'female_gentle', 'female_bright',
                      'male_steady_en', 'male_bright_en', 'female_gentle_en', 'female_bright_en']
VOICE_PRESETS = {
    'male_steady': 'zh-CN-YunjianNeural',
    'male_bright': 'zh-CN-YunxiNeural',
    'female_gentle': 'zh-CN-XiaoxiaoNeural',
    'female_bright': 'zh-CN-XiaoyiNeural',
    'male_steady_en': 'en-US-AndrewNeural',
    'male_bright_en': 'en-US-GuyNeural',
    'female_gentle_en': 'en-US-EmmaNeural',
    'female_bright_en': 'en-US-JennyNeural',
}


class ProjectMismatch(ValueError):
    """The requested video is not the one selected for this conversation."""

    def __init__(self, message, *, active):
        super().__init__(message)
        self.active = active


class VideoBinding:
    """Keep the active plan outside the model's working directory, across Runs."""

    def __init__(self, store, run_id, project_id):
        run = store.run(run_id)
        message = store.message(run.trigger_message_id).content
        # Guard explicit voice instructions even if the model drops the preset.
        # Leave mixed, negated and ambiguous requests to the plan.
        genders = set(re.findall(r'(男|女)声', message))
        self.gender = None
        self.english_voice = bool(re.search(r'(?:英语|英文|美式英语)(?:的)?(?:配音|旁白|[男女]声)', message))
        if len(genders) == 1 and not re.search(r'(?:不要|不用|禁止|避免|非|取消)[^，。；\n]{0,12}[男女]声', message):
            if re.search(r'(?:普通话|中文|英文|英语|配音|旁白|使用|改用|换成|选用|沉稳|明亮|柔和)(?:的)?[男女]声', message):
                self.gender = 'male' if '男' in genders else 'female'
        key = uuid.uuid5(uuid.NAMESPACE_URL, f'{project_id}/{run.conversation_id}').hex
        self.path = store.path.parent / 'code-video-bindings' / f'{key}.json'
        self.run_id = run_id
        saved = json.loads(self.path.read_text('utf-8')) if self.path.is_file() else {}
        self.plan_id = saved.get('plan_id')
        if saved.get('run_id') == run_id:
            return
        # Only the triggering user message can select another existing project.
        new_project = re.search(r'新建(?:一个)?(?:独立)?(?:代码)?(?:视频|动画)(?:工程|项目)?|新建独立工程|new (?:independent )?(?:video )?project', message, re.I)
        if new_project and not re.search(r'(?:不|别|不要|无需)新建', message):
            self.plan_id = None
        else:
            requested = re.findall(r'(?:plan_id|计划(?:编号)?|工程编号|^)\s*[：:=\x60"]*\s*([0-9a-f]{32})(?![0-9a-f])', message, re.I)
            if len(requested) == 1:
                self.plan_id = requested[0].lower()

    def remember_listing(self, revisions: dict[str, int]) -> None:
        # A fresh tool bundle is built for each Run. Keep the last list separate
        # from the editing selection, including in chats without an active video.
        path = self.path.with_suffix('.listing.json')
        with _LOCK:
            if revisions:
                path.parent.mkdir(parents=True, exist_ok=True)
                atomic_write(path, json.dumps(revisions))
            else:
                path.unlink(missing_ok=True)

    def listed_revision(self, plan_id: str) -> int | None:
        path = self.path.with_suffix('.listing.json')
        try:
            saved = json.loads(path.read_text('utf-8'))
        except (OSError, ValueError):
            return None
        revision = saved.get(plan_id) if isinstance(saved, dict) else None
        return revision if type(revision) is int and revision > 0 else None

    def check_voice(self, brief):
        if not self.gender or not any(s.narration.strip() for s in brief.scenes):
            return
        if brief.narration_voice == 'default':
            preset = 'male_steady' if self.gender == 'male' else 'female_gentle'
            brief.narration_voice = preset + '_en' if self.english_voice else preset
        elif not brief.narration_voice.startswith(self.gender + '_'):
            options = [key for key in VOICE_PRESETS if key.startswith(self.gender + '_')]
            raise ValueError(f'Choose plan.narration_voice from {options} to match the requested voice.')

    def select(self, plan_id):
        with _LOCK:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            atomic_write(self.path, json.dumps(dict(plan_id=plan_id, run_id=self.run_id)))
            self.plan_id = plan_id

    def clear_if_selected(self, plan_id):
        with _LOCK:
            if self.plan_id == plan_id:
                self.plan_id = None
            try:
                if self.path.is_file() and json.loads(self.path.read_text('utf-8')).get('plan_id') == plan_id:
                    self.path.unlink(missing_ok=True)
            except (OSError, ValueError, AttributeError):
                # Deletion has already succeeded. A stale binding cannot load a missing plan.
                logging.getLogger(__name__).warning('Could not clear video binding', exc_info=True)

    def require(self, plan_id):
        if not self.plan_id:
            raise ProjectMismatch('No active video. Create a new plan, or ask for the existing plan_id to resume.', active=False)
        if plan_id != self.plan_id:
            raise ProjectMismatch('Wrong video. Use status without plan_id for the active video. Use create for a new video.', active=True)


def _normalize_stage(state):
    """Drop stale downstream fields, including those written by older validators."""
    status = state['status']
    if status in ('draft', 'synced', 'validated'):
        state.pop('build_id', None)
        state.pop('files', None)
        state.pop('pending_scenes', None)
        state.pop('warning_review', None)
    if status != 'rendered':
        state.pop('mp4_path', None)
    if status == 'previewed' and state.get('build_id') and state.get('preview_url'):
        # Migrate Studio previews, never the old screenshot-only previews.
        if state['preview_url'].endswith('#project/' + state['build_id']):
            state['previewed_build_id'] = state['build_id']
    if status not in ('previewed', 'rendered'):
        state.pop('previewed_build_id', None)
    state.pop('preview_paths', None)
    state.pop('preview_url', None)  # Live URLs belong to the process manager.
    return state


class Shot(PlanModel):
    id: str = Field(pattern=r'^[a-zA-Z][a-zA-Z0-9_-]{0,63}$')
    purpose: str = Field(min_length=1, max_length=500, description='Shot intent. Only elements generate visuals.')
    custom_motion: str = Field(default='', max_length=600, description=(
        'For effects beyond elements, specify layout, timing and visible acceptance criteria. '
        'Requires editing this scene HTML and refreshing before preview. Omit for built-in effects.'))
    estimate: float = Field(gt=0, le=600, description='Estimated shot length in seconds, before measuring speech')
    narration: str = Field(default='', max_length=8000)
    speech_path: str | None = Field(None, description='Existing project-relative MP3/WAV. Omit to synthesize narration.')
    lead: float = Field(default=0.3, ge=0, le=60, description='Seconds before narration')
    tail: float = Field(default=0.5, ge=0, le=60, description='Seconds after narration')
    transition: Literal['cut', 'fade'] = Field(default='cut', description='Transition into this shot')
    transition_duration: float = Field(default=0.4, gt=0, le=2, description='Fade duration in seconds')
    elements: list[VisualElement] = Field(min_length=1, max_length=8)


class Brief(PlanModel):
    title: str = Field(min_length=1, max_length=200)
    audience: str = Field(min_length=1, max_length=300)
    style: str = Field(min_length=1, max_length=500, description='Creative direction. Use elements for rendered content.')
    canvas: Canvas
    target_seconds: float = Field(gt=0, le=600)
    timing: Literal['strict', 'flexible'] = Field('flexible', description='Strict requires exact whole-frame target. Flexible extends shots to fit speech.')
    music: Literal['none', 'local', 'file'] = 'none'
    music_style: Literal['calm', 'warm', 'bright'] | None = Field(None, description='Optional local score override. Omit to use settings.')
    music_tempo: int | None = Field(None, ge=48, le=100, description='Local score BPM. Omit to use settings.')
    music_path: str | None = Field(None, description='Project-relative MP3/WAV required only for file music')
    music_volume: float = Field(default=0.18, ge=0, le=1)
    narration_voice: VoicePreset = Field('default', description=(
        'One voice for all generated speech. Choose male_steady or male_bright for Mandarin male, '
        'female_gentle or female_bright for Mandarin female. Append _en for US English. Default uses saved settings. Never pass a voice ID.'))
    scenes: list[Shot] = Field(min_length=1, max_length=120)

    @model_validator(mode='after')
    def check_sources(self):
        if len({s.id.lower() for s in self.scenes}) != len(self.scenes):
            raise ValueError('Duplicate scene ID')
        if (self.music == 'file') != (self.music_path is not None):
            raise ValueError('Supply music_path only for file music')
        if self.music != 'local' and (self.music_style or self.music_tempo):
            raise ValueError('music_style and music_tempo require local music')
        for path in [self.music_path, *(s.speech_path for s in self.scenes)]:
            if path is not None:
                AudioTrack(path=path)
        frames = self.target_seconds * self.canvas.fps
        if self.timing == 'strict' and abs(frames - round(frames)) > 1e-6:
            raise ValueError('Strict target must be a whole number of frames')
        return self


def asset(root, path):
    source = (root / path).resolve()
    if not source.is_relative_to(root) or not source.is_file():
        raise ValueError(f'Missing project asset: {path}')
    return source


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def compile_timeline(root, brief):
    fps = brief.canvas.fps
    minimum, preferred, speech = [], [], {}
    for shot in brief.scenes:
        frames = 1
        if shot.speech_path:
            seconds = media_duration_milliseconds(asset(root, shot.speech_path)) / 1000
            offset = math.ceil(shot.lead * fps - 1e-8)
            frames = offset + math.ceil(seconds * fps) + math.ceil(shot.tail * fps - 1e-8)
            speech[shot.id] = (offset, seconds)
        elif shot.narration.strip():
            raise ValueError(f'{shot.id}: missing speech, generate or attach it before sync_audio')
        minimum.append(frames)
        preferred.append(max(frames, round(shot.estimate * fps)))
    lengths = preferred
    if brief.timing == 'strict':
        extra = round(brief.target_seconds * fps) - sum(minimum)
        if extra < 0:
            details = ', '.join(f'{k}={v[1]:.3f}s' for k, v in speech.items())
            raise ValueError(f'Strict target {brief.target_seconds}s needs at least {sum(minimum)/fps:.3f}s. '
                             f'Shorten narration or adjust speech rate and regenerate. {details}')
        weights = [p-m for p, m in zip(preferred, minimum)]
        if not sum(weights):
            weights = preferred
        total = sum(weights)
        lengths = []
        allocated = cumulative = 0
        for base, weight in zip(minimum, weights):
            cumulative += weight
            end = round(extra * cumulative / total)
            lengths.append(base + end - allocated)
            allocated = end
    cursor, scenes, tracks = 0, [], []
    for shot, frames in zip(brief.scenes, lengths):
        scenes.append(Scene(id=shot.id, purpose=shot.purpose, elements=shot.elements,
                            start=cursor/fps, duration=frames/fps, transition=shot.transition,
                            transition_duration=shot.transition_duration))
        if shot.id in speech:
            offset, seconds = speech[shot.id]
            tracks.append(AudioTrack(kind='speech', scene_id=shot.id, path=shot.speech_path,
                                     start=(cursor+offset)/fps, duration=seconds))
        cursor += frames
    if brief.music_path:
        tracks.append(AudioTrack(path=brief.music_path, duration=cursor/fps, volume=brief.music_volume))
    return VideoPlan(version=1, title=brief.title, canvas=brief.canvas, duration=cursor/fps, scenes=scenes, audio=tracks)


def document(state):
    b = Brief.model_validate(state['brief'])
    video = state.get('video')
    lines = [f'# {b.title}', f"计划 {state['plan_id']} · v{state['revision']} · {state['status']}",
             f'受众 · {b.audience}', f'视觉 · {b.style}',
             f'画布 · {b.canvas.width}×{b.canvas.height} / {b.canvas.fps} fps',
             f'目标 · {b.target_seconds:g} 秒（{b.timing}） · 预估 {sum(s.estimate for s in b.scenes):g} 秒',
             f'配乐 · {b.music} · 音量 {b.music_volume:g} · {b.music_path or ""}']
    if b.music == 'local':
        lines.append(f"本地配乐 · {b.music_style or '默认风格'} · {b.music_tempo or '默认速度'} BPM · 按校准时长淡入淡出")
    if voice := state.get('speech_settings'):
        lines.append(f"旁白音色 · {b.narration_voice} · {voice['voice']} · 语速 {voice['rate']:+d}%")
    audio = {}
    if video:
        lines.append(f"校准时长 · {video['duration']:.3f} 秒")
        for track in video['audio']:
            if track['kind'] == 'music':
                lines.append(f"背景音乐 · {track['path']}")
            else:
                audio[track['scene_id']] = track
    for i, s in enumerate(b.scenes):
        lines.extend([f'## {i+1}. {s.id} · {s.purpose}', f'预估 {s.estimate:g} 秒'])
        lines.append(f'转场 · {s.transition} · {s.transition_duration:g} 秒')
        if s.custom_motion.strip():
            lines.append(f'自定义动画与验收 · {s.custom_motion}')
        if video:
            scene = video['scenes'][i]
            lines.append(f"画面 {scene['start']:.3f} 至 {scene['start']+scene['duration']:.3f} 秒")
        for e in s.elements:
            if isinstance(e, ProgressElement):
                lines.append(f'- 进度条 · {e.color} · 从左至右填满 · 占可用时长 {e.duration_ratio:.0%}')
                continue
            content = e.path if isinstance(e, ImageElement) else getattr(e, 'text', None) or f'{e.shape} {e.color}'
            lines.append(f'- {e.type} · {content} · {e.animation}')
        if s.narration or s.speech_path:
            lines.extend([f'旁白 · {s.narration}', f'配音 · {s.speech_path or "待生成（联网 Edge TTS）"} · 前后留白 {s.lead:g}/{s.tail:g} 秒'])
        if t := audio.get(s.id):
            lines.append(f"语音 {t['start']:.3f} 至 {t['start']+t['duration']:.3f} 秒")
    return '\n\n'.join(lines) + '\n'


def atomic_write(path, content):
    tmp = path.with_name(uuid.uuid4().hex + '.tmp')
    try:
        with tmp.open('x', encoding='utf-8') as stream:
            stream.write(content)
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


class Plans:
    def __init__(self, root, *, binding=None, defaults=None):
        self.root = root.resolve()
        self.base = self.root / 'generated' / 'code-video'
        self.binding = binding
        self.defaults = defaults

    def speech_settings(self, brief):
        if not any(s.narration.strip() for s in brief.scenes):
            return None
        from .code_video_audio import AudioDefaults
        defaults = self.defaults() if self.defaults else AudioDefaults()
        return dict(voice=VOICE_PRESETS.get(brief.narration_voice, defaults.voice), rate=defaults.rate)

    def _new_folder(self, plan_id, title):
        # Keep names portable, bounded and independent of subsequent title edits.
        name = re.sub(r'[^\w -]+', ' ', title)
        name = ' '.join(name.split())[:32].strip(' -') or 'video'
        folder = self.base / f'{name}-{plan_id[:8]}'
        if folder.resolve() != folder:
            raise ValueError('Unsafe project directory')
        return folder

    def project_dirs(self):
        if self.base.resolve() != self.base or not self.base.is_dir():
            return
        for directory in self.base.iterdir():
            if re.fullmatch(r'.+-[0-9a-f]{8}', directory.name) and directory.is_dir() and directory.resolve() == directory:
                yield directory
        # Existing self-contained projects keep their original paths and asset references.
        scoped = self.base / 'projects'
        if scoped.resolve() == scoped and scoped.is_dir():
            for directory in scoped.iterdir():
                if re.fullmatch(r'[0-9a-f]{32}', directory.name) and directory.is_dir() and directory.resolve() == directory:
                    yield directory

    def project_folder(self, plan_id):
        """Return the root directory owned by one code-video project."""
        if not re.fullmatch('[0-9a-f]{32}', plan_id):
            raise ValueError('Use the exact plan_id returned by create')
        for directory in self.project_dirs():
            if directory.name != plan_id and not directory.name.endswith('-' + plan_id[:8]):
                continue
            plan = directory / 'plan' / 'plan.json'
            if plan.resolve() != plan or not plan.is_file():
                continue
            if json.loads(plan.read_text('utf-8')).get('plan_id') == plan_id:
                return directory
        raise ValueError('Video project not found. Check plan_id')

    def folder(self, plan_id):
        return self.project_folder(plan_id) / 'plan'

    def audio_folder(self, plan_id):
        folder = self.project_folder(plan_id) / 'audio'
        if folder.resolve() != folder or not folder.is_relative_to(self.root):
            raise ValueError('Unsafe audio directory')
        return folder

    def builds_folder(self, plan_id):
        folder = self.project_folder(plan_id) / 'builds'
        if folder.resolve() != folder or not folder.is_relative_to(self.root):
            raise ValueError('Unsafe builds directory')
        return folder

    def renders_folder(self, plan_id):
        folder = self.project_folder(plan_id) / 'renders'
        if folder.resolve() != folder or not folder.is_relative_to(self.root):
            raise ValueError('Unsafe renders directory')
        return folder

    def load(self, plan_id, revision=None):
        if self.binding:
            self.binding.require(plan_id)
        path = self.folder(plan_id) / 'plan.json'
        state = json.loads(asset(self.root, path).read_text('utf-8'))
        if state['plan_id'] != plan_id or (revision is not None and state['revision'] != revision):
            raise ValueError('Stale revision. Read the latest plan before continuing')
        snapshot = path.with_name(f"revision-{state['revision']}.json")
        original = json.loads(asset(self.root, snapshot).read_text('utf-8'))
        if any(state.get(k) != original.get(k) for k in ('plan_id', 'revision', 'brief', 'video', 'speech_settings', 'generated_speech')):
            raise ValueError('Plan changed outside the workflow. Use update with a saved brief')
        return _normalize_stage(state)

    def save(self, state, status, *, advance=False, **fields):
        with _LOCK:
            if state['revision']:
                folder = self.folder(state['plan_id'])
                if self.load(state['plan_id']) != state:
                    raise ValueError('Plan changed. Read the latest plan before continuing')
            else:
                project = self._new_folder(state['plan_id'], state['brief']['title'])
                project.mkdir(parents=True, exist_ok=False)
                folder = project / 'plan'
                folder.mkdir()
            if advance:
                state = {k: state[k] for k in ('plan_id', 'revision', 'brief', 'speech_settings', 'generated_speech') if k in state}
                state['revision'] += 1
            updated = _normalize_stage(dict(state, status=status, **fields))
            data = json.dumps(updated, ensure_ascii=False, indent=2)
            markdown = document(updated)
            if advance:
                atomic_write(folder / f"revision-{updated['revision']}.json", data)
            atomic_write(folder / 'plan.md', markdown)
            atomic_write(folder / 'plan.json', data)
            return self.summary(updated, verify_files=False)

    def publish_render(self, state, staged, output):
        with _LOCK:
            if self.load(state['plan_id']) != state:
                raise ValueError('Plan changed during render. Read the latest plan.')
            if output.exists():
                raise ValueError('Output already exists. Check the current delivery before retrying.')
            staged.replace(output)
            try:
                self.save(state, 'rendered', mp4_path=output.relative_to(self.root).as_posix())
            except BaseException:
                output.replace(staged)
                raise

    def summary(self, state, *, verify_files=True):
        from .code_video_previews import previews
        from .code_video_builds import snapshot

        folder = self.folder(state['plan_id']).relative_to(self.root)
        scenes = state['brief']['scenes']
        status = state['status']
        pending = [s['id'] for s in scenes if s['narration'].strip() and not s['speech_path']]
        if status == 'draft':
            actions = ['confirm_speech', 'generate_missing_speech'] if pending else ['sync_audio']
        elif status == 'synced':
            needs_music = state['brief']['music'] == 'local' and not any(
                t['kind'] == 'music' for t in state['video']['audio'])
            actions = ['make_music' if needs_music else 'validate_code_video_plan']
        else:
            actions = [{'validated': 'prepare_code_video', 'prepared': 'preview_code_video',
                        'previewed': 'confirm_preview', 'rendered': 'deliver'}[status]]
        url = None
        if status == 'previewed':
            url = previews.url(self.root, state['plan_id'], state.get('build_id'))
            if not url:
                actions = ['preview_code_video']
        project_path = None
        needs_refresh = False
        pending_scenes = state.get('pending_scenes', []) if state.get('build_id') else []
        if state.get('build_id') and re.fullmatch('[0-9a-f]{32}', state['build_id']):
            build = self.builds_folder(state['plan_id']) / state['build_id']
            if build.resolve() == build and build.is_dir():
                project_path = build.relative_to(self.root).as_posix()
                try:
                    needs_refresh = verify_files and snapshot(build) != state.get('files')
                except (OSError, ValueError):
                    needs_refresh = True
            else:
                needs_refresh = True
            if pending_scenes or needs_refresh:
                url = None
                actions = ['refresh' if needs_refresh else 'edit_scenes']
            elif status == 'prepared' and state.get('warning_review') == 'open':
                actions = ['review_warnings']
        return dict(ok=True, next_actions=actions, plan_id=state['plan_id'], revision=state['revision'], status=state['status'],
                    narration_voice=state['brief'].get('narration_voice', 'default'),
                    resolved_voice=(state.get('speech_settings') or {}).get('voice'),
                    pending_speech=pending, completed_speech=sum(bool(s['speech_path']) for s in scenes),
                    document=(folder/'plan.md').as_posix(), data=(folder/'plan.json').as_posix(),
                    scene_count=len(scenes), duration_seconds=state.get('video', {}).get('duration', sum(s['estimate'] for s in scenes)),
                    build_id=state.get('build_id'), mp4_path=state.get('mp4_path'),
                    preview_url=url, pending_scenes=pending_scenes, needs_refresh=needs_refresh, project_path=project_path)

    def manage(self, action, plan_id, revision, plan, restore_revision):
        if action == 'create':
            brief = Brief.model_validate(plan)
            if self.binding:
                self.binding.check_voice(brief)
            result = self.save(dict(plan_id=uuid.uuid4().hex, revision=0, brief=brief.model_dump()),
                               'draft', advance=True, speech_settings=self.speech_settings(brief))
            if self.binding:
                self.binding.select(result['plan_id'])
            return result
        if action == 'status' and not plan_id and self.binding:
            plan_id = self.binding.plan_id
        state = self.load(plan_id, revision)
        if action in ('read', 'status'):
            if self.binding and action == 'status':
                self.binding.select(plan_id)
            return self.summary(state) | (dict(plan=state['brief'], video=state.get('video')) if action == 'read' else {})
        if action == 'history':
            return self.summary(state) | dict(revisions=list(range(1, state['revision']+1)))
        if revision is None:
            raise ValueError('Supply current revision')
        if action in ('update', 'restore'):
            if action == 'restore':
                if not restore_revision or not 1 <= restore_revision <= revision:
                    raise ValueError('Select a revision from history')
                path = self.folder(plan_id) / f'revision-{restore_revision}.json'
                restored = json.loads(asset(self.root, path).read_text('utf-8'))
                plan = restored['brief']
            brief = Brief.model_validate(plan)
            if action == 'restore':
                settings = restored.get('speech_settings') or self.speech_settings(brief)
                generated = restored.get('generated_speech', [])
            else:
                previous = state['brief']
                if 'narration_voice' not in brief.model_fields_set:
                    brief.narration_voice = previous.get('narration_voice', 'default')
                if self.binding:
                    self.binding.check_voice(brief)
                changed = previous.get('narration_voice', 'default') != brief.narration_voice
                settings = (None if changed else state.get('speech_settings')) or self.speech_settings(brief)
                generated = set(state.get('generated_speech', []))
                old = {s['id']: s for s in previous['scenes']}
                for shot in brief.scenes:
                    prior = old.get(shot.id)
                    if shot.speech_path in generated and (changed or not prior or prior['speech_path'] != shot.speech_path):
                        shot.speech_path = None
                    elif prior and prior['narration'] != shot.narration and prior['speech_path'] == shot.speech_path:
                        shot.speech_path = None
                generated = [s.speech_path for s in brief.scenes if s.speech_path in generated]
            return self.save(state, 'draft', advance=True, brief=brief.model_dump(),
                             speech_settings=settings, generated_speech=generated)
        if action == 'sync_audio':
            video = compile_timeline(self.root, Brief.model_validate(state['brief']))
            return self.save(state, 'synced', advance=True, video=video.model_dump())
        raise ValueError('Unknown plan action')

    def validated_video(self, state):
        brief = Brief.model_validate(state['brief'])
        video = VideoPlan.model_validate(state['video'])
        expected = compile_timeline(self.root, brief)
        if brief.music == 'local':
            if not video.audio or video.audio[-1].kind != 'music':
                raise ValueError('Generate local music after sync_audio')
            expected.audio.append(AudioTrack(path=video.audio[-1].path, duration=expected.duration, volume=brief.music_volume))
        if video != expected:
            raise ValueError('Timeline changed. Run sync_audio again')
        paths = {e.path for s in video.scenes for e in s.elements if isinstance(e, ImageElement)}
        for track in video.audio:
            if track.kind == 'music':
                music = asset(self.root, track.path)
                if brief.music == 'local':
                    # FFmpeg's text duration rounds to centiseconds on systems without ffprobe.
                    with wave.open(str(music), 'rb') as wav:
                        if wav.getnframes() != round(track.duration * wav.getframerate()):
                            raise ValueError('Local music length changed. Regenerate music after sync_audio')
                elif media_duration_milliseconds(music)/1000 < track.duration:
                    raise ValueError('Music too short. Replace the file')
            paths.add(track.path)
        return video, {p: digest(asset(self.root, p)) for p in paths}
