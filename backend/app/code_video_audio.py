"""Direct code-video audio generation without an LLM.

Speech uses Microsoft's network Edge speech service through the cross-platform
edge-tts client. Background music is generated locally from slow synthesized
chords and requires no model or additional packages.
"""
from __future__ import annotations

import asyncio
import array
import math
import uuid
import wave
from pathlib import Path

import edge_tts
from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, ConfigDict, Field

from .attachments.audio_video_validation import media_duration_milliseconds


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


def write_ambient_music(path: Path, duration_seconds: int, style: str, tempo: int) -> None:
    chord_sets = {
        "calm": ((130.81, 196.00, 261.63), (110.00, 164.81, 220.00),
                 (146.83, 220.00, 293.66), (98.00, 146.83, 196.00)),
        "warm": ((110.00, 164.81, 220.00), (130.81, 164.81, 196.00),
                 (146.83, 196.00, 246.94), (98.00, 146.83, 196.00)),
        "bright": ((146.83, 196.00, 246.94), (123.47, 164.81, 196.00),
                   (130.81, 196.00, 261.63), (110.00, 164.81, 220.00)),
    }
    chords = chord_sets[style]
    sample_rate = 22_050
    count = duration_seconds * sample_rate
    chord_frames = max(sample_rate * 3, int(sample_rate * (240 / tempo)))
    fade_frames = min(sample_rate * 2, count // 4)
    phase = (0.0, 0.0, 0.0)
    with wave.open(str(path), "wb") as audio:
        audio.setnchannels(1)
        audio.setsampwidth(2)
        audio.setframerate(sample_rate)
        chunk_size = sample_rate // 2
        for start in range(0, count, chunk_size):
            stop = min(count, start + chunk_size)
            samples = array.array("h")
            for frame in range(start, stop):
                seconds = frame / sample_rate
                chord_index = (frame // chord_frames) % len(chords)
                blend = (frame % chord_frames) / chord_frames
                next_chord = chords[(chord_index + 1) % len(chords)]
                envelope = min(1.0, frame / fade_frames, (count - frame - 1) / fade_frames)
                swell = 0.80 + 0.20 * math.sin(2 * math.pi * seconds / 11)
                value = 0.0
                next_value = 0.0
                for i, frequency in enumerate(chords[chord_index]):
                    phase_i = 2 * math.pi * frequency * seconds
                    phase_j = 2 * math.pi * next_chord[i] * seconds
                    value += math.sin(phase_i) + 0.17 * math.sin(phase_i * 2)
                    next_value += math.sin(phase_j) + 0.17 * math.sin(phase_j * 2)
                mixed = (value * (1 - blend) + next_value * blend) / 4.0
                sample = int(max(-1.0, min(1.0, mixed * 0.19 * swell * envelope)) * 32767)
                samples.append(sample)
            if samples.itemsize != 2:
                samples.byteswap()
            audio.writeframesraw(samples.tobytes())
        audio.writeframes(b"")


def _project_audio_dir(store, project_id: str) -> tuple[Path, Path]:
    try:
        project = store.project(project_id)
    except KeyError as exc:
        raise HTTPException(404, "Project not found") from exc
    if project.archived or project.removed:
        raise HTTPException(409, "Choose an active project")
    root = Path(project.canonical_path).resolve()
    output = (root / "generated" / "code-video" / "audio").resolve()
    if not output.is_relative_to(root):
        raise HTTPException(400, "Invalid project output location")
    output.mkdir(parents=True, exist_ok=True)
    return root, output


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


async def generate_speech(store, body: SpeechRequest):
    root, output = _project_audio_dir(store, body.project_id)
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


async def generate_music(store, body: MusicRequest):
    root, output = _project_audio_dir(store, body.project_id)
    path = output / f"{uuid.uuid4().hex}-music.wav"
    temporary = path.with_suffix(".wav.part")
    try:
        await asyncio.to_thread(write_ambient_music, temporary, body.duration_seconds, body.style, body.tempo)
        duration = media_duration_milliseconds(temporary)
        temporary.replace(path)
        return {
            "ok": True, "provider": "local-synth", "network_required": False,
            "path": path.relative_to(root).as_posix(), "duration_seconds": round(duration / 1000, 3),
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
    duration_seconds: int = Field(ge=1, le=600)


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
            if kind == 'speech':
                shot = next((s for s in brief.scenes if s.id == scene_id), None)
                if not shot or not shot.narration.strip():
                    raise ValueError('Choose a scene_id with planned narration')
                result = await generate_speech(store, SpeechRequest(project_id=project.id, text=shot.narration,
                                                                   voice=defaults.voice, rate=defaults.rate))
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
                result = await generate_music(store, TimelineMusic(project_id=project.id, style=defaults.style,
                                              tempo=defaults.tempo, duration_seconds=math.ceil(video.duration)))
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
        online to Microsoft Edge TTS with permission. music synthesizes local BGM after sync_audio.
        """
        return asyncio.run(make_code_video_audio_async(kind, plan_id, revision, scene_id))

    return ToolBundle.from_tools([
        video_tool(make_code_video_audio, make_code_video_audio_async),
    ], source="builtin", requires_approval=True)
