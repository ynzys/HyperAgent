"""Direct code-video audio generation without an LLM.

Speech uses Microsoft's network Edge speech service through the cross-platform
edge-tts client. Background music is generated locally from slow synthesized
chords and requires no model or additional packages.
"""
from __future__ import annotations

import asyncio
import array
import math
import sys
import uuid
import wave
from pathlib import Path

import edge_tts
from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, ConfigDict, Field

from .attachments.audio_video_validation import media_duration_milliseconds
from .code_video_projects import Plans


class SpeechRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    project_id: str = Field(min_length=1, max_length=128)
    text: str = Field(min_length=1, max_length=8000)
    voice: str = Field(min_length=1, max_length=128)
    rate: int = Field(default=0, ge=-50, le=50)


class MusicRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    project_id: str = Field(min_length=1, max_length=128)
    style: str = Field(default="calm", pattern="^(calm|warm|bright)$")
    duration_seconds: int = Field(default=30, ge=5, le=120)
    tempo: int = Field(default=64, ge=48, le=100)


async def system_tts_voices() -> list[dict]:
    voices = await asyncio.wait_for(edge_tts.list_voices(), timeout=20)
    return sorted(
        [{"name": item["ShortName"], "locale": item["Locale"], "gender": item.get("Gender", "")}
         for item in voices if isinstance(item, dict) and isinstance(item.get("ShortName"), str)],
        key=lambda item: (item["locale"], item["name"]),
    )


def _smooth(x: float) -> float:
    x = min(1.0, max(0.0, x))
    return x * x * (3 - 2 * x)


def write_ambient_music(path: Path, duration_seconds: float, style: str, tempo: int,
                        *, scene_starts=(), speech_spans=()) -> None:
    """Continuous local score with a sample-accurate ending and a softer bed under speech."""
    # All supported frame rates divide 24 kHz, including 24 and 60 fps.
    rate = 24_000
    count = round(duration_seconds * rate)
    if count < 2:
        raise ValueError('Music requires at least two samples')
    chords, pulse, sparkle = {
        'calm': (((48, 55, 64), (45, 52, 60), (41, 48, 57), (43, 50, 59)), .12, .07),
        'warm': (((45, 52, 60), (41, 48, 57), (48, 55, 64), (43, 50, 59)), .20, .14),
        'bright': (((50, 57, 66), (47, 54, 62), (43, 50, 59), (45, 52, 61)), .27, .23),
    }[style]
    beat = 60 / tempo
    # Resolve to the opening harmony before the tail, even for a partial bar.
    fade_in = min(1.2, duration_seconds * .18)
    fade_out = min(2.4, duration_seconds * .30)
    finish = duration_seconds - fade_out
    bar = 4 * beat
    changes = [(0.0, 0)]
    while changes[-1][0] + bar < finish - beat:
        changes.append((changes[-1][0] + bar, len(changes) % len(chords)))
    changes.append((finish, 0))

    # Cache one cycle of a periodic tone. A table lookup avoids repeated
    # trigonometry and retains phase across blocks and shot transitions.
    table = [math.sin(math.tau * i / 4096) for i in range(4096)]
    pitches = [[4096 * 440 * 2 ** ((note - 69) / 12) / rate for note in chord] for chord in chords]
    def pad(notes, frame):
        a, b, c = notes
        return (table[int(a*frame) & 4095] + .72 * table[int(b*frame) & 4095]
                + .53 * table[int(c*frame) & 4095])

    def gain(t):
        intro = _smooth(t / fade_in)
        outro = _smooth(((count - 1) / rate - t) / fade_out)
        voice = max((_smooth((t - start + .2) / .2) * _smooth((end + .35 - t) / .35)
                     for start, end in speech_spans if start - .2 < t < end + .35), default=0.)
        return intro * outro * (1 - .48 * voice)

    change = scene = 0
    with wave.open(str(path), 'wb') as audio:
        audio.setparams((1, 2, rate, 0, 'NONE', 'NONE'))
        # Interpolate envelope control points every 5 ms (more often for tiny shots).
        block = max(1, min(rate // 200, count // 80))
        for start in range(0, count, block):
            end = min(start + block, count)
            t = start / rate
            while change + 1 < len(changes) and t >= changes[change+1][0]:
                change += 1
            while scene + 1 < len(scene_starts) and t >= scene_starts[scene+1]:
                scene += 1
            when, index = changes[change]
            notes = pitches[index]
            previous = pitches[changes[max(0, change-1)][1]]
            # Smoothly lift the middle shots, then ease back into the cadence.
            energy = 1.0
            if len(scene_starts) > 1:
                level = lambda i: .65 if i == 0 else (.85 if i == len(scene_starts)-1 else 1.25)
                base = level(max(0, scene-1))
                energy = base + (level(scene)-base) * _smooth((t-scene_starts[scene])/.45)
            first, last = gain(t), gain((end-1)/rate)
            step = (last-first) / max(1, end-start-1)
            samples = array.array('h')
            for frame in range(start, end):
                seconds = frame / rate
                blend = _smooth((seconds-when) / min(beat, fade_out))
                value = pad(notes, frame)
                if blend < 1:
                    value = blend * value + (1-blend) * pad(previous, frame)
                # Stop new attacks before the end. Each note starts and ends at zero.
                beat_no, phase = divmod(seconds / beat, 1)
                if (beat_no+1) * beat <= finish:
                    key = notes[(0, 1, 2, 1)[int(beat_no) % 4]]
                    attack = _smooth(phase * 12) * (1-phase) ** 2
                    value += energy * attack * (pulse * table[int(notes[0]*frame/2) & 4095]
                                                + sparkle * table[int(key*frame*2) & 4095])
                samples.append(round(8300 * value * (first + step*(frame-start))))
            if sys.byteorder != 'little':
                samples.byteswap()
            audio.writeframesraw(samples.tobytes())


def _project_audio_dir(store, project_id: str, output_dir: Path | None = None) -> tuple[Path, Path]:
    try:
        project = store.project(project_id)
    except KeyError as exc:
        raise HTTPException(404, "Project not found") from exc
    if project.archived or project.removed:
        raise HTTPException(409, "Choose an active project")
    root = Path(project.canonical_path).resolve()
    fallback = root / 'generated' / 'code-video' / 'audio'
    return root, _audio_output_dir(root, output_dir, fallback)


def _audio_output_dir(root: Path, output_dir: Path | None, fallback: Path) -> Path:
    output = (output_dir or fallback).resolve()
    if output != (output_dir or fallback) or not output.is_relative_to(root):
        raise HTTPException(400, "Invalid project output location")
    output.mkdir(parents=True, exist_ok=True)
    return output


class AudioDefaults(BaseModel):
    model_config = ConfigDict(extra="forbid")
    voice: str = Field(default="zh-CN-XiaoxiaoNeural", min_length=1, max_length=128)
    rate: int = Field(default=0, ge=-50, le=50)
    style: str = Field(default="calm", pattern="^(calm|warm|bright)$")
    duration_seconds: int = Field(default=30, ge=5, le=120)
    tempo: int = Field(default=64, ge=48, le=100)


def audio_defaults(store) -> AudioDefaults:
    path = store.path.with_name("code-video-audio.json")
    return AudioDefaults.model_validate_json(path.read_bytes()) if path.exists() else AudioDefaults()


async def generate_speech(store, body: SpeechRequest, output_dir: Path | None = None):
    root, output = _project_audio_dir(store, body.project_id, output_dir)
    try:
        voices = await system_tts_voices()
        if body.voice not in {item["name"] for item in voices}:
            raise HTTPException(400, "Select a voice returned by /code-video/audio/voices")
        path = output / f"{uuid.uuid4().hex}-speech.mp3"
        temporary = path.with_suffix(".mp3.part")
        communication = edge_tts.Communicate(body.text, body.voice, rate=f"{body.rate:+d}%")
        await asyncio.wait_for(communication.save(str(temporary)), timeout=180)
        if not temporary.is_file() or temporary.stat().st_size == 0:
            raise RuntimeError("Edge TTS returned an empty file")
        duration = media_duration_milliseconds(temporary)
        temporary.replace(path)
        return {
            "ok": True, "provider": "edge-tts", "network_required": True,
            "path": path.relative_to(root).as_posix(), "duration_seconds": round(duration / 1000, 3),
            "bytes": path.stat().st_size, "voice": body.voice,
        }
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(502, f"Speech generation failed: {type(exc).__name__}") from exc
    finally:
        if "temporary" in locals():
            temporary.unlink(missing_ok=True)


async def generate_music(store, body: MusicRequest, output_dir: Path | None = None):
    root, output = _project_audio_dir(store, body.project_id, output_dir)
    path = output / f"{uuid.uuid4().hex}-music.wav"
    temporary = path.with_suffix(".wav.part")
    try:
        timing = {}
        if isinstance(body, TimelineMusic):
            timing = dict(scene_starts=body.scene_starts, speech_spans=body.speech_spans)
        await asyncio.to_thread(write_ambient_music, temporary, body.duration_seconds, body.style, body.tempo, **timing)
        with wave.open(str(temporary), 'rb') as wav:
            duration_seconds = wav.getnframes() / wav.getframerate()
        temporary.replace(path)
        return {
            "ok": True, "provider": "local-synth", "network_required": False,
            "path": path.relative_to(root).as_posix(), "duration_seconds": duration_seconds,
            "bytes": path.stat().st_size, "style": body.style,
        }
    except Exception as exc:
        raise HTTPException(500, f"Music generation failed: {type(exc).__name__}") from exc
    finally:
        temporary.unlink(missing_ok=True)


def register_code_video_audio_routes(app: FastAPI, *, store) -> None:
    @app.get("/code-video/audio/voices")
    async def code_video_audio_voices():
        try:
            return {"provider": "edge-tts", "network_required": True, "voices": await system_tts_voices()}
        except Exception as exc:
            raise HTTPException(503, f"Could not list Edge TTS voices: {type(exc).__name__}") from exc

    @app.get("/code-video/audio/defaults")
    async def get_audio_defaults():
        return audio_defaults(store)

    @app.put("/code-video/audio/defaults")
    async def save_audio_defaults(body: AudioDefaults):
        path = store.path.with_name("code-video-audio.json")
        temporary = path.with_suffix(f".{uuid.uuid4().hex}.tmp")
        try:
            temporary.write_text(body.model_dump_json(), encoding="utf-8")
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)
        return body

    @app.post("/code-video/audio/speech")
    async def code_video_generate_speech(body: SpeechRequest):
        return await generate_speech(store, body)

    @app.post("/code-video/audio/music")
    async def code_video_generate_music(body: MusicRequest):
        return await generate_music(store, body)

    @app.post("/code-video/audio/preview")
    async def code_video_preview_audio(body: MusicRequest):
        _, output = _project_audio_dir(store, body.project_id)
        path = output / f"preview-{uuid.uuid4().hex}.wav"
        try:
            await asyncio.to_thread(write_ambient_music, path, min(body.duration_seconds, 8), body.style, body.tempo)
            return Response(path.read_bytes(), media_type="audio/wav")
        except (OSError, RuntimeError, ValueError) as exc:
            raise HTTPException(500, f"Music preview failed: {type(exc).__name__}") from exc
        finally:
            path.unlink(missing_ok=True)

    @app.get("/code-video/audio/file")
    async def code_video_audio_file(project_id: str, path: str = Query(min_length=1, max_length=500)):
        root, output = _project_audio_dir(store, project_id)
        candidate = (root / path).resolve()
        if not candidate.is_relative_to(output) or candidate.suffix.lower() not in {".wav", ".mp3"} or not candidate.is_file():
            raise HTTPException(404, "Audio file not found in the code-video audio directory")
        media_type = "audio/wav" if candidate.suffix.lower() == ".wav" else "audio/mpeg"
        return FileResponse(candidate, media_type=media_type)


class TimelineMusic(MusicRequest):
    duration_seconds: float = Field(gt=0, le=600)
    scene_starts: tuple[float, ...] = ()
    speech_spans: tuple[tuple[float, float], ...] = ()


def private_audio_bundle(store, project, cancel_event):
    from pydantic import ValidationError
    from .code_video_contracts import MusicFile, SpeechFile, invalid_output, video_tool
    from .code_video_projects import Brief, Plans
    from .code_video_plan import AudioTrack, VideoPlan
    from .tooling import ToolBundle

    plans = Plans(Path(project.canonical_path))

    async def make_code_video_audio_async(kind: str, plan_id: str, revision: int, scene_id: str = "") -> dict:
        if cancel_event.is_set():
            return {"ok": False, "error": "Cancelled"}
        try:
            state = plans.load(plan_id, revision)
            brief = Brief.model_validate(state['brief'])
            defaults = audio_defaults(store)
            output_dir = plans.audio_folder(plan_id)
            if kind == 'speech':
                shot = next((s for s in brief.scenes if s.id == scene_id), None)
                if not shot or not shot.narration.strip():
                    raise ValueError('Choose a scene_id with planned narration')
                result = await generate_speech(store, SpeechRequest(project_id=project.id, text=shot.narration,
                                                                   voice=defaults.voice, rate=defaults.rate), output_dir)
                try:
                    result = SpeechFile.model_validate(result).model_dump()
                    AudioTrack(path=result['path'], kind='speech')
                except ValidationError as exc:
                    return invalid_output(exc)
                shot.speech_path = result['path']
                fields = dict(brief=brief.model_dump())
                status = 'draft'
            elif kind == 'music' and brief.music == 'local' and state.get('video') and not scene_id:
                video = VideoPlan.model_validate(state['video'])
                score = TimelineMusic(
                    project_id=project.id, style=brief.music_style or defaults.style,
                    tempo=brief.music_tempo or defaults.tempo, duration_seconds=video.duration,
                    scene_starts=tuple(s.start for s in video.scenes),
                    speech_spans=tuple((t.start, t.start + t.duration) for t in video.audio if t.kind == 'speech'),
                )
                result = await generate_music(store, score, output_dir)
                try:
                    result = MusicFile.model_validate(result).model_dump()
                except ValidationError as exc:
                    return invalid_output(exc)
                video.audio = [t for t in video.audio if t.kind != 'music']
                video.audio.append(AudioTrack(path=result['path'], duration=video.duration, volume=brief.music_volume))
                fields = dict(video=video.model_dump())
                status = 'synced'
            else:
                raise ValueError('Choose speech with scene_id, or local music after sync_audio')
            if cancel_event.is_set():
                return {'ok': False, 'error': 'Cancelled'}
            summary = plans.save(state, status, advance=True, **fields)
            return summary | result | {'plan_duration_seconds': summary['duration_seconds']}
        except HTTPException as exc:
            return {"ok": False, "error": exc.detail}
        except (ValueError, OSError, KeyError) as exc:
            return {"ok": False, "error": str(exc)[:800]}

    def make_code_video_audio(kind: str, plan_id: str, revision: int, scene_id: str = "") -> dict:
        """Bind audio to a saved plan and return a new revision. speech sends one scene's narration
        online to Microsoft Edge TTS with permission. music generates a complete local score after sync_audio.
        Follows scene timing, fades both ends and ducks under speech. No scripts or shell required.
        """
        return asyncio.run(make_code_video_audio_async(kind, plan_id, revision, scene_id))

    return ToolBundle.from_tools([
        video_tool(make_code_video_audio, make_code_video_audio_async),
    ], source="builtin", requires_approval=True)
