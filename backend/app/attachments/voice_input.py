"""Bounded, temporary voice input using the configured transcription provider."""
from __future__ import annotations

import asyncio
import os
import tempfile
from pathlib import Path

from fastapi import HTTPException, UploadFile

from .audio_video_validation import media_kind_for_name, validate_audio_video, media_duration_milliseconds
from .file_validation import scan_file
from .transcription import transcribe_audio

MAX_VOICE_BYTES = 16 * 1024 * 1024


async def transcribe_voice_upload(store, file: UploadFile, *, billing_meter=None) -> dict[str, str]:
    """Never create a message or retain a recording after transcription."""
    try:
        profile = await asyncio.to_thread(store.active_audio_transcription_profile)
        if profile is None:
            raise HTTPException(400, "请先在设置中配置并启用语音转写模型")
        filename = Path((file.filename or "voice").replace("\\", "/")).name
        if media_kind_for_name(filename) != "audio":
            raise HTTPException(400, "语音输入仅支持音频文件")
        with tempfile.TemporaryDirectory(prefix="hyperagent-voice-") as directory:
            path = Path(directory) / filename
            size = 0
            with path.open("wb") as output:
                while chunk := await file.read(1024 * 1024):
                    size += len(chunk)
                    if size > MAX_VOICE_BYTES:
                        raise HTTPException(400, "录音文件不能超过 16 MiB")
                    output.write(chunk)
            media_type, _ = await asyncio.to_thread(validate_audio_video, path, filename)
            await asyncio.to_thread(scan_file, path)
            duration_ms = await asyncio.to_thread(media_duration_milliseconds, path)
            reservation = None
            if billing_meter is not None:
                reservation = await asyncio.to_thread(
                    billing_meter.reserve_native, "audio", duration_ms,
                    provider=str(profile.get("name") or "configured"), model=str(profile.get("model") or ""),
                )
            try:
                result = await asyncio.to_thread(
                    transcribe_audio,
                    base_url=str(profile.get("base_url") or ""),
                    model=str(profile.get("model") or ""),
                    api_key=os.environ.get(str(profile.get("api_key_env") or ""), ""),
                    filename=filename, media_type=media_type, content=path.read_bytes(),
                    language=str(profile.get("language") or ""),
                    protocol=str(profile.get("protocol") or "auto"),
                )
            except Exception:
                if reservation is not None:
                    await asyncio.to_thread(billing_meter.release, reservation)
                raise
            if reservation is not None and (result.token_usage is None or not reservation.token_pricing_enabled):
                await asyncio.to_thread(billing_meter.settle_native, reservation, duration_ms, note="语音输入转写用量")
                reservation = None
            elif reservation is not None:
                await asyncio.to_thread(
                    billing_meter.settle_tokens, reservation, *result.token_usage,
                    note="语音输入转写 Token 用量",
                )
                reservation = None
            return {"text": result.text}
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(502, f"语音识别失败（{exc}），请检查语音转写模型配置后重试") from exc
    finally:
        await file.close()
