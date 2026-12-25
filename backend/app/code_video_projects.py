"""Versioned project briefs and measured, frame-based timelines."""
import hashlib
import json
import math
import re
import threading
import uuid
from typing import Literal

from pydantic import Field, model_validator

from .attachments.audio_video_validation import media_duration_milliseconds
from .code_video_plan import AudioTrack, Canvas, ImageElement, PlanModel, Scene, VideoPlan, VisualElement

_LOCK = threading.RLock()


class Shot(PlanModel):
    id: str = Field(pattern=r'^[a-zA-Z][a-zA-Z0-9_-]{0,63}$')
    purpose: str = Field(min_length=1, max_length=500)
    estimate: float = Field(gt=0, le=600, description='Estimated shot length in seconds, before measuring speech')
    narration: str = Field(default='', max_length=8000)
    speech_path: str | None = Field(None, description='Existing project-relative MP3/WAV. Omit to synthesize narration.')
    lead: float = Field(default=0.3, ge=0, le=60, description='Seconds before narration')
    tail: float = Field(default=0.5, ge=0, le=60, description='Seconds after narration')
    elements: list[VisualElement] = Field(min_length=1, max_length=8)


class Brief(PlanModel):
    title: str = Field(min_length=1, max_length=200)
    audience: str = Field(min_length=1, max_length=300)
    style: str = Field(min_length=1, max_length=500, description='Creative direction. Use elements for rendered content.')
    canvas: Canvas
    target_seconds: float = Field(gt=0, le=600)
    timing: Literal['strict', 'flexible'] = Field('flexible', description='Strict requires exact whole-frame target. Flexible extends shots to fit speech.')
    music: Literal['none', 'local', 'file'] = 'none'
    music_path: str | None = Field(None, description='Project-relative MP3/WAV required only for file music')
    music_volume: float = Field(default=0.18, ge=0, le=1)
    scenes: list[Shot] = Field(min_length=1, max_length=120)

    @model_validator(mode='after')
    def check_sources(self):
        if len({s.id.lower() for s in self.scenes}) != len(self.scenes):
            raise ValueError('Duplicate scene ID')
        if (self.music == 'file') != (self.music_path is not None):
            raise ValueError('Supply music_path only for file music')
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
                            start=cursor/fps, duration=frames/fps))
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
        if video:
            scene = video['scenes'][i]
            lines.append(f"画面 {scene['start']:.3f} 至 {scene['start']+scene['duration']:.3f} 秒")
        for e in s.elements:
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
    def __init__(self, root):
        self.root = root.resolve()
        self.base = self.root / 'generated' / 'code-video' / 'projects'

    def folder(self, plan_id):
        if not re.fullmatch('[0-9a-f]{32}', plan_id):
            raise ValueError('Use the exact plan_id returned by create')
        folder = self.base / plan_id
        if folder.resolve() != folder:
            raise ValueError('Unsafe plan directory')
        return folder

    def load(self, plan_id, revision=None):
        path = self.folder(plan_id) / 'plan.json'
        state = json.loads(asset(self.root, path).read_text('utf-8'))
        if state['plan_id'] != plan_id or (revision is not None and state['revision'] != revision):
            raise ValueError('Stale revision. Read the latest plan before continuing')
        snapshot = path.with_name(f"revision-{state['revision']}.json")
        original = json.loads(asset(self.root, snapshot).read_text('utf-8'))
        if any(state.get(k) != original.get(k) for k in ('plan_id', 'revision', 'brief', 'video')):
            raise ValueError('Plan changed outside the workflow. Use update with a saved brief')
        return state

    def save(self, state, status, *, advance=False, **fields):
        folder = self.folder(state['plan_id'])
        with _LOCK:
            if state['revision']:
                if self.load(state['plan_id']) != state:
                    raise ValueError('Plan changed. Read the latest plan before continuing')
            else:
                folder.mkdir(parents=True, exist_ok=False)
            if advance:
                state = {k: state[k] for k in ('plan_id', 'revision', 'brief')}
                state['revision'] += 1
            updated = dict(state, status=status, **fields)
            data = json.dumps(updated, ensure_ascii=False, indent=2)
            markdown = document(updated)
            if advance:
                atomic_write(folder / f"revision-{updated['revision']}.json", data)
            atomic_write(folder / 'plan.md', markdown)
            atomic_write(folder / 'plan.json', data)
            return self.summary(updated)

    def summary(self, state):
        folder = self.folder(state['plan_id']).relative_to(self.root)
        scenes = state['brief']['scenes']
        status = state['status']
        if status == 'draft':
            pending = any(s['narration'].strip() and not s['speech_path'] for s in scenes)
            actions = ['review_plan', 'confirm_speech' if pending else 'sync_audio']
        elif status == 'synced':
            needs_music = state['brief']['music'] == 'local' and not any(
                t['kind'] == 'music' for t in state['video']['audio'])
            actions = ['make_music' if needs_music else 'validate_code_video_plan']
        else:
            actions = [{'validated': 'prepare_code_video', 'prepared': 'preview_code_video',
                        'previewed': 'confirm_preview', 'rendered': 'deliver'}[status]]
        return dict(ok=True, next_actions=actions, plan_id=state['plan_id'], revision=state['revision'], status=state['status'],
                    document=(folder/'plan.md').as_posix(), data=(folder/'plan.json').as_posix(),
                    scene_count=len(scenes), duration_seconds=state.get('video', {}).get('duration', sum(s['estimate'] for s in scenes)),
                    build_id=state.get('build_id'), mp4_path=state.get('mp4_path'),
                    preview_paths=state.get('preview_paths', []) if state.get('build_id') else [])

    def manage(self, action, plan_id, revision, plan, restore_revision):
        if action == 'create':
            brief = Brief.model_validate(plan)
            return self.save(dict(plan_id=uuid.uuid4().hex, revision=0, brief=brief.model_dump()), 'draft', advance=True)
        state = self.load(plan_id, revision)
        if action in ('read', 'status'):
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
                plan = json.loads(asset(self.root, path).read_text('utf-8'))['brief']
            brief = Brief.model_validate(plan)
            if action == 'update':
                old = {s['id']: s for s in state['brief']['scenes']}
                for shot in brief.scenes:
                    prior = old.get(shot.id)
                    if prior and prior['narration'] != shot.narration and prior['speech_path'] == shot.speech_path:
                        shot.speech_path = None
            return self.save(state, 'draft', advance=True, brief=brief.model_dump())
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
            if track.kind == 'music' and media_duration_milliseconds(asset(self.root, track.path))/1000 < track.duration:
                raise ValueError('Music too short. Replace the file')
            paths.add(track.path)
        return video, {p: digest(asset(self.root, p)) for p in paths}
