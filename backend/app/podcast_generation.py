from __future__ import annotations

import base64
import binascii
import ipaddress
import logging
import math
import os
import re
import socket
import subprocess
import tempfile
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal
from urllib.parse import quote, urlsplit

import httpx
from langchain_core.tools import StructuredTool
from PIL import Image, ImageDraw, ImageFont
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from .attachments.audio_video_validation import media_duration_milliseconds, media_kind_for_name, validate_audio_video
from .attachments.file_validation import InvalidFile, MAX_FILE_BYTES, MAX_VIDEO_FILE_BYTES
from .image_generation import ImageGenerationError, ReferenceImage, _resolve_reference_images
from .model_catalog import model_http_client
from .models import TransportMode
from .tooling import BUILTIN_TOOL_SOURCE, ToolBundle


PODCAST_GENERATION_CAPABILITY = "builtin:podcast-generation"
PODCAST_GENERATION_TOOL_NAME = "generate_podcast"
PODCAST_GENERATION_PROFILE_ID = "podcast-volcengine"
PODCAST_GENERATION_API_KEY_ENV = "HYPERAGENT_VOLCENGINE_PODCAST_API_KEY"
PODCAST_GENERATION_DEFAULT_BASE_URL = "https://ark.cn-beijing.volces.com/api/v3"
PODCAST_GENERATION_DEFAULT_MODEL = "doubao-seed-audio-1-5-261128"
PODCAST_GENERATION_DEFAULT_MODELS = (PODCAST_GENERATION_DEFAULT_MODEL,)
QWEN_TTS_PROFILE_ID = "audio-qwen3-tts"
QWEN_TTS_API_KEY_ENV = "HYPERAGENT_QWEN3_TTS_API_KEY"
QWEN_TTS_DEFAULT_BASE_URL = "https://llm.strata.remindlog.com/v1"
QWEN_TTS_DEFAULT_MODEL = "Qwen3-TTS-12Hz-1.7B-Base-8bit"
QWEN_TTS_DEFAULT_MODELS = (QWEN_TTS_DEFAULT_MODEL,)
QWEN_TTS_ENDPOINT_PATH = "/v1/audio/speech"
VOLCENGINE_PODCAST_PROFILE_ID = "podcast-volcengine"
VOLCENGINE_PODCAST_API_KEY_ENV = PODCAST_GENERATION_API_KEY_ENV
VOLCENGINE_PODCAST_DEFAULT_BASE_URL = PODCAST_GENERATION_DEFAULT_BASE_URL
VOLCENGINE_PODCAST_ENDPOINT_PATH = "/api/v3/contents/generations"
VOLCENGINE_PODCAST_DEFAULT_MODEL = PODCAST_GENERATION_DEFAULT_MODEL
VOLCENGINE_PODCAST_DEFAULT_MODELS = PODCAST_GENERATION_DEFAULT_MODELS
PODCAST_GENERATION_MAX_PROMPT_CHARS = 10_000
PODCAST_GENERATION_MAX_DURATION_SECONDS = 360
PODCAST_GENERATION_MAX_SEPARATION_TOTAL_SECONDS = 2_160
PODCAST_GENERATION_DEFAULT_DURATION_SECONDS = 60
PODCAST_GENERATION_MAX_REFERENCE_AUDIO_BYTES = 15 * 1024 * 1024
PODCAST_GENERATION_MAX_AUDIO_BYTES = MAX_FILE_BYTES
PODCAST_GENERATION_MAX_VIDEO_BYTES = MAX_VIDEO_FILE_BYTES
PODCAST_GENERATION_TIMEOUT_SECONDS = 1_200.0
PODCAST_GENERATION_FONT_PATH = Path(__file__).resolve().parent / "data" / "fonts" / "NotoSansSC[wght].ttf"
PodcastMode = Literal["text_to_audio", "reference_to_audio", "audio_separation", "video_dubbing"]
PodcastEngine = Literal["default", "volcengine_seed_audio", "qwen3_tts"]
PodcastLocalVideo = Literal["none", "cover_waveform"]
PodcastAspectRatio = Literal["9:16", "16:9"]
PodcastAudioFormat = Literal["mp3", "wav", "pcm", "ogg_opus"]
PodcastSampleRate = Literal[8_000, 16_000, 24_000, 32_000, 44_100, 48_000]

logger = logging.getLogger(__name__)


def _audio_format_extension(output_format: PodcastAudioFormat) -> str:
    return {"mp3": ".mp3", "wav": ".wav", "pcm": ".pcm", "ogg_opus": ".ogg"}[output_format]


class PodcastGenerationInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    mode: PodcastMode = "text_to_audio"
    engine: PodcastEngine = "default"
    prompt: str | None = Field(default=None, max_length=PODCAST_GENERATION_MAX_PROMPT_CHARS)
    voice_instructions: str | None = Field(default=None, max_length=2_000)
    title: str | None = Field(default=None, max_length=120)
    target_duration_seconds: int | None = Field(
        default=None,
        ge=5,
        le=PODCAST_GENERATION_MAX_DURATION_SECONDS,
        description="Target generated audio duration, up to 360 seconds.",
    )
    aspect_ratio: PodcastAspectRatio = Field(default="9:16")
    reference_audios: list[str] = Field(
        default_factory=list,
        max_length=6,
        description="Audio attachment IDs, project-relative paths, HTTP(S) URLs, speaker:// IDs, file:// IDs, or absolute local paths in Desktop Runtime.",
    )
    reference_image: str | None = Field(
        default=None,
        max_length=2_000,
        description="Image attachment ID, project-relative path, or absolute local path in Desktop Runtime.",
    )
    reference_video_url: str | None = Field(
        default=None,
        max_length=4_000,
        description="HTTP(S) URL or TOS URI for a Seed-Audio reference video.",
    )
    reference_video: str | None = Field(
        default=None,
        max_length=2_000,
        description="Video attachment ID, project-relative path, or absolute local path in Desktop Runtime.",
    )
    source_audio: str | None = Field(
        default=None,
        max_length=2_000,
        description="Audio attachment ID, project-relative path, HTTP(S) audio URL, or absolute local path in Desktop Runtime.",
    )
    source_video_url: str | None = Field(
        default=None,
        max_length=4_000,
        description="HTTP(S) URL or TOS URI for a video to dub.",
    )
    source_video: str | None = Field(
        default=None,
        max_length=2_000,
        description="Video attachment ID, project-relative path, or absolute local path in Desktop Runtime.",
    )
    target_language: str | None = Field(default=None, max_length=32)
    custom_subtitle_url: str | None = Field(default=None, max_length=4_000)
    dialogue_enhancement: Literal["off", "low", "medium", "high"] = "off"
    include_subtitles: bool = True
    include_video: bool | None = None
    local_video: PodcastLocalVideo = "none"
    cover_image: str | None = Field(
        default=None,
        max_length=2_000,
        description="Optional cover image attachment ID or local path for the separate cover-waveform MP4 output. Desktop Runtime accepts absolute paths.",
    )
    speech_rate: int = Field(default=0, ge=-50, le=100)
    loudness_rate: int = Field(default=0, ge=-50, le=100)
    pitch_rate: int = Field(default=0, ge=-12, le=12)
    output_format: PodcastAudioFormat = Field(
        default="mp3",
        description="Audio output format. MP3 is the default. PCM is raw audio data.",
    )
    sample_rate: PodcastSampleRate | None = Field(
        default=None,
        description="Audio sample rate. Defaults to 44100 Hz, or 48000 Hz for OGG Opus.",
    )

    @field_validator("prompt")
    @classmethod
    def normalize_prompt(cls, value: str | None) -> str | None:
        normalized = value.strip() if value else None
        return normalized or None

    @field_validator("title")
    @classmethod
    def normalize_title(cls, value: str | None) -> str | None:
        normalized = value.strip() if value else None
        return normalized or None

    @field_validator("reference_audios")
    @classmethod
    def normalize_reference_audios(cls, values: list[str]) -> list[str]:
        normalized = [value.strip() for value in values]
        if any(not value for value in normalized):
            raise ValueError("Reference audio values must be non-empty")
        if len(set(normalized)) != len(normalized):
            raise ValueError("Reference audios must not contain duplicates")
        return normalized

    @field_validator("reference_image", "reference_video_url", "reference_video", "source_audio", "source_video_url", "source_video", "target_language", "custom_subtitle_url")
    @classmethod
    def normalize_optional_text(cls, value: str | None) -> str | None:
        normalized = value.strip() if value else None
        return normalized or None

    @field_validator("cover_image")
    @classmethod
    def normalize_cover_image(cls, value: str | None) -> str | None:
        normalized = value.strip() if value else None
        return normalized or None

    @field_validator("voice_instructions")
    @classmethod
    def normalize_voice_instructions(cls, value: str | None) -> str | None:
        normalized = value.strip() if value else None
        return normalized or None

    @model_validator(mode="after")
    def validate_mode_inputs(self) -> "PodcastGenerationInput":
        if self.reference_video and self.reference_video_url:
            raise ValueError("Use either reference_video or reference_video_url, not both")
        if self.source_video and self.source_video_url:
            raise ValueError("Use either source_video or source_video_url, not both")
        has_reference_video = bool(self.reference_video or self.reference_video_url)
        has_references = bool(self.reference_audios or self.reference_image or has_reference_video)
        if self.mode in {"text_to_audio", "reference_to_audio", "audio_separation"} and not self.prompt:
            raise ValueError("This audio-generation mode requires a prompt with the spoken dialogue")
        if self.mode == "text_to_audio" and has_references:
            raise ValueError("Text-to-audio does not accept reference media. Choose reference_to_audio")
        if self.mode == "reference_to_audio":
            if not has_references:
                raise ValueError("Reference-to-audio requires at least one reference image, video, or audio")
            if self.reference_image and (has_reference_video or self.reference_audios):
                raise ValueError("A reference image cannot be combined with reference audio or video")
        if self.mode == "audio_separation" and (has_references or not self.source_audio):
            raise ValueError("Audio separation requires source_audio and does not accept reference media")
        if self.mode == "video_dubbing":
            if not (self.source_video or self.source_video_url) or not self.target_language:
                raise ValueError("Video dubbing requires source_video or source_video_url and target_language")
            if self.prompt or has_references or self.source_audio:
                raise ValueError("Video dubbing uses the source video and dubbing settings, not a generation prompt or reference media")
        elif self.source_video or self.source_video_url or self.target_language or self.custom_subtitle_url:
            raise ValueError("Source video, target language, and custom subtitles are only valid for video dubbing")
        if self.mode != "reference_to_audio" and has_references:
            raise ValueError("Reference media is only valid in reference_to_audio mode")
        if self.mode != "audio_separation" and self.source_audio:
            raise ValueError("source_audio is only valid in audio_separation mode")
        if self.local_video == "cover_waveform" and self.mode not in {"text_to_audio", "reference_to_audio"}:
            raise ValueError("Cover-waveform video is only available for generated podcast audio")
        if self.cover_image and self.local_video != "cover_waveform":
            raise ValueError("cover_image is only used with local_video=cover_waveform")
        if self.custom_subtitle_url and self.mode != "video_dubbing":
            raise ValueError("Custom subtitles are only valid for video dubbing")
        if self.mode in {"audio_separation", "video_dubbing"} and any(
            (self.speech_rate, self.loudness_rate, self.pitch_rate)
        ):
            raise ValueError("Speech rate, loudness, and pitch controls are only valid for audio-generation modes")
        if self.output_format == "ogg_opus" and self.sample_rate not in {None, 48_000}:
            raise ValueError("OGG Opus output requires a 48000 Hz sample rate")
        if self.local_video == "cover_waveform" and self.output_format == "pcm":
            raise ValueError("Cover-waveform video requires a playable audio format, not raw PCM")
        for label, value in (
            ("reference video", self.reference_video_url),
            ("source video", self.source_video_url),
            ("custom subtitle", self.custom_subtitle_url),
        ):
            if value:
                parsed = urlsplit(value)
                allowed_schemes = {"http", "https", "tos"} if "video" in label or label == "custom subtitle" else {"http", "https"}
                if parsed.scheme not in allowed_schemes or not parsed.netloc or parsed.username or parsed.password:
                    raise ValueError(f"{label.capitalize()} must be an HTTP(S) URL or TOS URI")
        return self


class PodcastGenerationError(RuntimeError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class ReferenceAudio:
    content: bytes | None
    media_type: str | None
    source_url: str | None = None


@dataclass(frozen=True)
class LocalVideo:
    content: bytes | None
    filename: str
    media_type: str = "video/mp4"
    path: Path | None = None

    @property
    def size(self) -> int:
        if self.content is not None:
            return len(self.content)
        return self.path.stat().st_size if self.path is not None else 0


@dataclass(frozen=True)
class GeneratedArtifact:
    kind: Literal["audio", "video", "subtitle"]
    content: bytes
    filename: str
    media_type: str
    duration_ms: int | None = None
    track_type: str | None = None
    description: str | None = None


@dataclass(frozen=True)
class ProviderArtifact:
    kind: Literal["audio", "video", "subtitle"]
    filename: str
    url: str | None = None
    content: bytes | None = None
    track_type: str | None = None
    description: str | None = None
    duration_ms: int | None = None


@dataclass(frozen=True)
class GeneratedPodcast:
    artifacts: tuple[GeneratedArtifact, ...]
    duration_ms: int
    request_id: str | None


def validate_podcast_generation_base_url(base_url: str) -> str:
    base = base_url.strip().rstrip("/")
    try:
        parsed = urlsplit(base)
        port = parsed.port
    except ValueError as exc:
        raise ValueError("The podcast endpoint must be a valid absolute HTTP(S) URL.") from exc
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
    ):
        raise ValueError("The podcast endpoint must be a valid absolute HTTP(S) URL.")
    hostname = parsed.hostname.rstrip(".").casefold()
    loopback = hostname == "localhost"
    try:
        loopback = loopback or ipaddress.ip_address(hostname).is_loopback
    except ValueError:
        pass
    if parsed.scheme != "https" and not (parsed.scheme == "http" and loopback):
        raise ValueError("The podcast API endpoint must use HTTPS. HTTP is allowed only for localhost development endpoints.")
    if port is not None and not 1 <= port <= 65535:
        raise ValueError("The podcast endpoint has an invalid port.")
    return base


def podcast_generation_endpoint(base_url: str) -> str:
    try:
        base = validate_podcast_generation_base_url(base_url)
    except ValueError as exc:
        raise PodcastGenerationError("invalid_configuration", str(exc)) from exc
    endpoint_path = VOLCENGINE_PODCAST_ENDPOINT_PATH
    if base.endswith(endpoint_path):
        return base
    if base.endswith("/api/v3"):
        return base + "/contents/generations"
    return base + endpoint_path


def podcast_files_endpoint(base_url: str) -> str:
    generation_endpoint = podcast_generation_endpoint(base_url)
    return generation_endpoint.removesuffix("/contents/generations") + "/files"


def podcast_generation_request(
    *,
    model: str,
    request: PodcastGenerationInput,
    reference_audios: tuple[ReferenceAudio, ...] = (),
    reference_image: ReferenceImage | None = None,
    source_audio: ReferenceAudio | None = None,
) -> dict[str, Any]:
    content: list[dict[str, Any]] = []
    if request.mode == "video_dubbing":
        if request.source_video:
            raise PodcastGenerationError("local_video_not_uploaded", "The local dubbing video must be uploaded to TOS before building the provider request.")
        assert request.source_video_url is not None
        content.append({
            "type": "video_url",
            "video_url": {"url": request.source_video_url},
            "role": "dubbing_video",
        })
    else:
        assert request.prompt is not None
        content.append({"type": "text", "text": request.prompt})
        if request.mode == "audio_separation":
            if source_audio is None:
                raise PodcastGenerationError("invalid_reference_audio", "The source audio could not be read.")
            content.append(_reference_audio_content(source_audio, role="separate_audio"))
        elif request.mode == "reference_to_audio":
            if request.reference_video:
                raise PodcastGenerationError("local_video_not_uploaded", "The local reference video must be uploaded to TOS before building the provider request.")
            if reference_image is not None:
                content.append({
                    "type": "image_url",
                    "image_url": {"url": f"data:{reference_image.media_type};base64,{base64.b64encode(reference_image.content).decode('ascii')}"},
                    "role": "reference_image",
                })
            if request.reference_video_url:
                content.append({
                    "type": "video_url",
                    "video_url": {"url": request.reference_video_url},
                    "role": "reference_video",
                })
            content.extend(_reference_audio_content(audio) for audio in reference_audios)

    body: dict[str, Any] = {
        "model": model,
        "content": content,
        "output_format": request.output_format,
        "audio_config": {
            "sample_rate": request.sample_rate or (48_000 if request.output_format == "ogg_opus" else 44_100),
        },
        "watermark": True,
    }
    if request.mode in {"text_to_audio", "reference_to_audio"}:
        body["audio_config"].update({
            "speech_rate": request.speech_rate,
            "loudness_rate": request.loudness_rate,
            "pitch_rate": request.pitch_rate,
        })
    include: list[str] = []
    if request.mode in {"text_to_audio", "reference_to_audio"} and request.include_subtitles:
        include.extend(("subtitles.srt", "subtitles.jsonl"))
    if request.mode == "video_dubbing":
        if request.include_video is not False:
            include.append("video_url")
        if request.include_subtitles:
            include.extend(("subtitles.srt", "subtitles.jsonl", "subtitles_source.srt", "subtitles_source.jsonl"))
        body["dubbing_config"] = {
            "target_language": request.target_language,
            "dialogue_enhancement": request.dialogue_enhancement,
        }
        if request.custom_subtitle_url:
            body["dubbing_config"]["custom_subtitle"] = {
                "format": "srt",
                "url": request.custom_subtitle_url,
            }
    if request.mode == "reference_to_audio" and request.reference_video_url and request.include_video:
        include.append("video_url")
    if include:
        body["include"] = list(dict.fromkeys(include))
    return body


def _reference_audio_content(audio: ReferenceAudio, *, role: str = "reference_audio") -> dict[str, Any]:
    if audio.source_url:
        url = audio.source_url
    elif audio.content is not None and audio.media_type:
        url = f"data:{audio.media_type};base64,{base64.b64encode(audio.content).decode('ascii')}"
    else:
        raise PodcastGenerationError("invalid_reference_audio", "A reference audio source could not be read.")
    return {"type": "audio_url", "audio_url": {"url": url}, "role": role}


def _safe_podcast_audio_url(value: Any) -> str:
    if not isinstance(value, str) or not value.strip():
        raise PodcastGenerationError("invalid_response", "The provider returned no podcast audio URL.")
    parsed = urlsplit(value.strip())
    try:
        port = parsed.port
    except ValueError as exc:
        raise PodcastGenerationError("invalid_response", "The provider returned an invalid audio URL.") from exc
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.fragment
    ):
        raise PodcastGenerationError("invalid_response", "The provider returned an unsafe audio URL.")
    hostname = parsed.hostname.rstrip(".").casefold()
    trusted_suffixes = ("volcengine.com", "volces.com", "byteimg.com", "bytedance.net")
    if not any(hostname == suffix or hostname.endswith(f".{suffix}") for suffix in trusted_suffixes):
        raise PodcastGenerationError("invalid_response", "The provider returned an audio URL outside its trusted download domains.")
    expected_port = 443 if parsed.scheme == "https" else 80
    if port not in {None, expected_port}:
        raise PodcastGenerationError("invalid_response", "The provider returned an audio URL with an unsafe port.")
    # Signed media URLs stay on provider-owned storage domains and carry no API key.
    try:
        addresses = {
            ipaddress.ip_address(info[4][0])
            for info in socket.getaddrinfo(hostname, port or expected_port, type=socket.SOCK_STREAM)
        }
    except (OSError, ValueError) as exc:
        raise PodcastGenerationError("invalid_response", "The provider audio URL could not be resolved safely.") from exc
    if not addresses or any(not address.is_global for address in addresses):
        raise PodcastGenerationError("invalid_response", "The provider audio URL resolves to a non-public network address.")
    return value.strip()


def _volcengine_response_field_summary(payload: dict[str, Any]) -> str:
    summary = [f"top-level={','.join(sorted(str(key) for key in payload)[:12]) or '(empty)'}"]
    for key in ("data", "content", "output", "result", "choices"):
        value = payload.get(key)
        if isinstance(value, list):
            item_types = [str(item.get("type") or "object") for item in value if isinstance(item, dict)]
            summary.append(f"{key}=[{','.join(item_types[:5]) or 'items'}]")
        elif isinstance(value, dict):
            summary.append(f"{key}={','.join(sorted(str(item) for item in value)[:10]) or '(empty)'}")
    return "; ".join(summary)


def _provider_artifact_from_value(
    value: Any,
    *,
    kind: Literal["audio", "video", "subtitle"],
    filename: str,
    track_type: str | None = None,
    description: str | None = None,
) -> ProviderArtifact | None:
    if isinstance(value, str):
        if value.startswith(("https://", "http://")):
            return ProviderArtifact(kind, filename, url=value, track_type=track_type, description=description)
        if kind == "subtitle":
            return ProviderArtifact(kind, filename, content=value.encode("utf-8"), description=description)
        return None
    if not isinstance(value, dict):
        return None
    url = value.get("url") or value.get("audio_url") or value.get("video_url") or value.get("download_url")
    if isinstance(url, str) and url:
        actual_name = value.get("filename") or value.get("name") or Path(urlsplit(url).path).name or filename
        actual_type = value.get("type") or track_type
        duration_ms = value.get("duration_ms")
        if not isinstance(duration_ms, (int, float)) or isinstance(duration_ms, bool) or duration_ms <= 0:
            duration_seconds = value.get("duration")
            duration_ms = math.ceil(float(duration_seconds) * 1000) if isinstance(duration_seconds, (int, float)) and not isinstance(duration_seconds, bool) and duration_seconds > 0 else None
        return ProviderArtifact(
            kind,
            Path(str(actual_name)).name,
            url=url,
            track_type=str(actual_type) if actual_type else None,
            description=str(value.get("description") or description) if value.get("description") or description else None,
            duration_ms=int(duration_ms) if duration_ms is not None else None,
        )
    encoded = value.get("data") or value.get("b64_json") or value.get("audio_data")
    if isinstance(encoded, str):
        if encoded.startswith("data:") and "," in encoded:
            encoded = encoded.split(",", 1)[1]
        try:
            content = base64.b64decode(encoded, validate=True)
        except (ValueError, binascii.Error) as exc:
            raise PodcastGenerationError("invalid_response", "Volcengine returned invalid encoded artifact data.") from exc
        return ProviderArtifact(kind, filename, content=content, track_type=track_type, description=description)
    text = value.get("text")
    if kind == "subtitle" and isinstance(text, str):
        return ProviderArtifact(kind, filename, content=text.encode("utf-8"), description=description)
    return None


def _read_volcengine_audio_result(
    payload: Any,
    *,
    output_format: PodcastAudioFormat = "mp3",
) -> tuple[tuple[ProviderArtifact, ...], int | None, str | None]:
    if not isinstance(payload, dict):
        raise PodcastGenerationError("invalid_response", "Volcengine returned an invalid podcast response.")
    error = payload.get("error")
    if isinstance(error, dict):
        message = error.get("message") or error.get("code")
        raise PodcastGenerationError("provider_error", str(message or "Volcengine podcast generation failed.")[:500])

    content = payload.get("content")
    if not isinstance(content, dict):
        raise PodcastGenerationError(
            "invalid_response",
            "Volcengine returned no content object. Response fields: " + _volcengine_response_field_summary(payload),
        )
    artifacts: list[ProviderArtifact] = []
    audios = content.get("audios")
    audio_items = audios if isinstance(audios, list) else [audios] if audios is not None else []
    for index, item in enumerate(audio_items, start=1):
        if isinstance(item, dict) and "audio" in item and isinstance(item["audio"], dict):
            item = {**item["audio"], **{key: value for key, value in item.items() if key != "audio"}}
        kind = "audio"
        track_type = item.get("type") if isinstance(item, dict) else None
        audio_suffix = _audio_format_extension(output_format)
        filename = f"audio-{index}{audio_suffix}" if len(audio_items) > 1 else f"audio{audio_suffix}"
        artifact = _provider_artifact_from_value(item, kind=kind, filename=filename, track_type=str(track_type) if track_type else None, description=item.get("description") if isinstance(item, dict) else None)
        if artifact:
            artifacts.append(artifact)
    if sum(artifact.kind == "audio" for artifact in artifacts) > 6:
        raise PodcastGenerationError("invalid_response", "Volcengine returned more than six audio tracks.")

    video = content.get("video_url") or content.get("video")
    video_artifact = _provider_artifact_from_value(video, kind="video", filename="video.mp4")
    if video_artifact:
        artifacts.append(video_artifact)

    subtitles = content.get("subtitles")
    if isinstance(subtitles, dict):
        for key, filename in (
            ("srt", "subtitles.srt"),
            ("jsonl", "subtitles.jsonl"),
            ("subtitles.srt", "subtitles.srt"),
            ("subtitles.jsonl", "subtitles.jsonl"),
            ("subtitles_source.srt", "subtitles_source.srt"),
            ("subtitles_source.jsonl", "subtitles_source.jsonl"),
        ):
            artifact = _provider_artifact_from_value(subtitles.get(key), kind="subtitle", filename=filename)
            if artifact:
                artifacts.append(artifact)
    for key, filename in (("subtitles.srt", "subtitles.srt"), ("subtitles.jsonl", "subtitles.jsonl"), ("subtitles_source.srt", "subtitles_source.srt"), ("subtitles_source.jsonl", "subtitles_source.jsonl")):
        artifact = _provider_artifact_from_value(content.get(key), kind="subtitle", filename=filename)
        if artifact:
            artifacts.append(artifact)

    if not artifacts:
        raise PodcastGenerationError(
            "invalid_response",
            "Volcengine returned no audio, video, or subtitle artifacts. Response fields: "
            + _volcengine_response_field_summary(payload),
        )
    usage = payload.get("usage")
    duration = usage.get("duration_ms") if isinstance(usage, dict) else None
    if not isinstance(duration, (int, float)) or isinstance(duration, bool) or duration <= 0:
        duration = content.get("duration_ms")
    if not isinstance(duration, (int, float)) or isinstance(duration, bool) or duration <= 0:
        duration = None
    request_id = payload.get("id") or payload.get("request_id")
    return (
        tuple(artifacts),
        int(duration) if duration is not None else None,
        request_id if isinstance(request_id, str) else None,
    )


def _download_provider_artifact(client: httpx.Client, url: str) -> bytes:
    safe_url = _safe_podcast_audio_url(url)
    content = bytearray()
    try:
        with client.stream("GET", safe_url, follow_redirects=False) as response:
            if response.is_error:
                raise PodcastGenerationError("artifact_download_failed", "Volcengine returned an artifact URL that could not be downloaded.")
            for chunk in response.iter_bytes(chunk_size=1024 * 1024):
                if len(content) + len(chunk) > PODCAST_GENERATION_MAX_VIDEO_BYTES:
                    raise PodcastGenerationError("artifact_too_large", "A generated artifact exceeds the 500 MiB project file limit.")
                content.extend(chunk)
    except httpx.TimeoutException as exc:
        raise PodcastGenerationError("provider_timeout", "Downloading a Volcengine generation artifact timed out.") from exc
    except httpx.HTTPError as exc:
        raise PodcastGenerationError("provider_unavailable", "Could not download a Volcengine generation artifact.") from exc
    return bytes(content)


def _validate_podcast_audio(
    content: bytes,
    duration_ms: int | None,
    *,
    suffix: str = ".mp3",
    provider_name: str = "Volcengine",
) -> None:
    if duration_ms is not None and duration_ms > PODCAST_GENERATION_MAX_DURATION_SECONDS * 1000:
        raise PodcastGenerationError("unsupported_duration", f"{provider_name} audio exceeded the 360-second per-track limit.")
    if suffix == ".pcm":
        if not content or len(content) % 2:
            raise PodcastGenerationError("invalid_audio", f"{provider_name} returned invalid raw PCM audio data.")
        return
    temporary_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile("wb", suffix=suffix, delete=False) as temp_file:
            temporary_path = Path(temp_file.name)
            temp_file.write(content)
        validate_audio_video(temporary_path, f"podcast{suffix}")
    except InvalidFile as exc:
        raise PodcastGenerationError("invalid_audio", f"{provider_name} returned unreadable podcast audio: {exc}") from exc
    finally:
        if temporary_path is not None:
            try:
                temporary_path.unlink(missing_ok=True)
            except OSError:
                pass


def qwen_tts_speech_endpoint(base_url: str) -> str:
    try:
        base = validate_podcast_generation_base_url(base_url)
    except ValueError as exc:
        raise PodcastGenerationError("invalid_configuration", str(exc)) from exc
    if base.endswith(QWEN_TTS_ENDPOINT_PATH):
        return base
    if base.endswith("/v1"):
        return base + "/audio/speech"
    return base + QWEN_TTS_ENDPOINT_PATH


class Qwen3TTSProvider:
    def generate(
        self,
        *,
        profile: dict[str, Any],
        api_key: str,
        request: PodcastGenerationInput,
        cancel_event: Any = None,
    ) -> GeneratedPodcast:
        if request.mode != "text_to_audio":
            raise PodcastGenerationError(
                "unsupported_mode",
                "Qwen3-TTS currently supports spoken text generation only. Use Seed-Audio for reference audio, separation, or video dubbing.",
            )
        if request.output_format not in {"mp3", "wav"}:
            raise PodcastGenerationError(
                "unsupported_format",
                "Qwen3-TTS supports MP3 and WAV output in this integration.",
            )
        if request.sample_rate is not None or request.loudness_rate:
            raise PodcastGenerationError(
                "unsupported_audio_control",
                "Qwen3-TTS does not accept a requested sample rate or loudness adjustment.",
            )
        if cancel_event is not None and cancel_event.is_set():
            raise PodcastGenerationError("generation_cancelled", "Audio generation was canceled.")
        if not request.prompt:
            raise PodcastGenerationError("invalid_request", "Qwen3-TTS requires text to speak.")

        request_body: dict[str, Any] = {
            "model": profile["model"],
            "input": request.prompt,
            "response_format": request.output_format,
            "speed": 1 + request.speech_rate / 100,
            "pitch": 1 + request.pitch_rate / 100,
            "stream": False,
        }
        if request.voice_instructions:
            request_body["instruct"] = request.voice_instructions
        headers = {"Content-Type": "application/json"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        endpoint = qwen_tts_speech_endpoint(profile["base_url"])
        try:
            with model_http_client(
                profile.get("transport_mode", TransportMode.DIRECT.value),
                profile.get("proxy_url", ""),
                timeout=httpx.Timeout(PODCAST_GENERATION_TIMEOUT_SECONDS, connect=20.0),
            ) as client:
                response = client.post(endpoint, headers=headers, json=request_body)
        except httpx.TimeoutException as exc:
            raise PodcastGenerationError("provider_timeout", "Qwen3-TTS audio generation timed out.") from exc
        except httpx.HTTPError as exc:
            raise PodcastGenerationError("provider_unavailable", "Could not connect to the Qwen3-TTS service.") from exc

        if response.is_error:
            try:
                payload = response.json()
            except ValueError:
                payload = None
            detail = payload.get("detail") if isinstance(payload, dict) else None
            if isinstance(detail, dict):
                detail = detail.get("message") or detail.get("detail")
            message = detail if isinstance(detail, str) and detail.strip() else f"Qwen3-TTS returned HTTP {response.status_code}."
            raise PodcastGenerationError("provider_error", message[:500])

        content = bytes(response.content or b"")
        if not content:
            raise PodcastGenerationError("invalid_response", "Qwen3-TTS returned an empty audio response.")
        if len(content) > PODCAST_GENERATION_MAX_AUDIO_BYTES:
            raise PodcastGenerationError("audio_too_large", "Generated audio exceeds the 100 MiB project file limit.")
        suffix = ".wav" if request.output_format == "wav" else ".mp3"
        duration_ms = _probe_podcast_audio_duration(content, suffix)
        _validate_podcast_audio(content, duration_ms, suffix=suffix, provider_name="Qwen3-TTS")
        media_type = "audio/wav" if suffix == ".wav" else "audio/mpeg"
        artifact = GeneratedArtifact("audio", content, f"speech{suffix}", media_type, duration_ms)
        request_id = response.headers.get("x-request-id")
        return GeneratedPodcast((artifact,), duration_ms, request_id)


class VolcenginePodcastProvider:
    def generate(
        self,
        *,
        profile: dict[str, Any],
        api_key: str,
        request: PodcastGenerationInput,
        reference_audios: tuple[ReferenceAudio, ...] = (),
        reference_image: ReferenceImage | None = None,
        source_audio: ReferenceAudio | None = None,
        local_video: LocalVideo | None = None,
        cancel_event: Any = None,
    ) -> GeneratedPodcast:
        if cancel_event is not None and cancel_event.is_set():
            raise PodcastGenerationError("generation_cancelled", "Podcast generation was canceled.")
        endpoint = podcast_generation_endpoint(profile["base_url"])
        try:
            with model_http_client(
                profile.get("transport_mode", TransportMode.DIRECT.value),
                profile.get("proxy_url", ""),
                timeout=httpx.Timeout(PODCAST_GENERATION_TIMEOUT_SECONDS, connect=20.0),
            ) as client:
                uploaded_file_id: str | None = None
                effective_request = request
                if local_video is not None:
                    video_uri, uploaded_file_id = _upload_video_to_tos(
                        client,
                        base_url=profile["base_url"],
                        api_key=api_key,
                        profile=profile,
                        video=local_video,
                        cancel_event=cancel_event,
                    )
                    if request.mode == "reference_to_audio":
                        effective_request = request.model_copy(update={"reference_video_url": video_uri, "reference_video": None})
                    else:
                        effective_request = request.model_copy(update={"source_video_url": video_uri, "source_video": None})
                try:
                    request_body = podcast_generation_request(
                        model=profile["model"],
                        request=effective_request,
                        reference_audios=reference_audios,
                        reference_image=reference_image,
                        source_audio=source_audio,
                    )
                    if cancel_event is not None and cancel_event.is_set():
                        raise PodcastGenerationError("generation_cancelled", "Podcast generation was canceled.")
                    response = client.post(
                        endpoint,
                        headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
                        json=request_body,
                    )
                finally:
                    if uploaded_file_id:
                        _delete_uploaded_video(client, base_url=profile["base_url"], api_key=api_key, file_id=uploaded_file_id)
                if response.is_error:
                    raise PodcastGenerationError("provider_error", _podcast_provider_error(response, provider="Volcengine"))
                content_type = str(getattr(response, "headers", {}).get("content-type", "")).lower()
                response_content = getattr(response, "content", b"") or b""
                if content_type.startswith("audio/") or _is_wav_audio(response_content):
                    audio_format = "wav" if _is_wav_audio(response_content) else _audio_format_from_content_type(content_type, request.output_format)
                    audio_suffix = _audio_format_extension(audio_format)
                    artifacts = [ProviderArtifact("audio", f"audio{audio_suffix}", content=response_content)]
                    duration_ms = None
                    request_id = None
                else:
                    try:
                        artifacts, duration_ms, request_id = _read_volcengine_audio_result(
                            response.json(),
                            output_format=request.output_format,
                        )
                    except ValueError as exc:
                        raise PodcastGenerationError("invalid_response", "Volcengine returned an invalid podcast response.") from exc
                downloaded: list[GeneratedArtifact] = []
                audio_durations: list[int] = []
                for artifact in artifacts:
                    content = artifact.content
                    if content is None and artifact.url:
                        content = _download_provider_artifact(client, artifact.url)
                    if content is None:
                        raise PodcastGenerationError("invalid_response", f"Volcengine returned an empty {artifact.kind} artifact.")
                    suffix = Path(artifact.filename).suffix.casefold()
                    if artifact.kind == "audio":
                        suffix = suffix if suffix in {".wav", ".mp3", ".pcm", ".ogg", ".oga", ".opus"} else _audio_format_extension(request.output_format)
                        if len(content) > PODCAST_GENERATION_MAX_AUDIO_BYTES:
                            raise PodcastGenerationError("audio_too_large", "Generated audio exceeds the 100 MiB project file limit.")
                        audio_artifact_count = sum(item.kind == "audio" for item in artifacts)
                        duration = artifact.duration_ms or (duration_ms if audio_artifact_count == 1 else None)
                        if duration is None and suffix != ".pcm":
                            duration = _probe_podcast_audio_duration(content, suffix)
                        _validate_podcast_audio(content, duration, suffix=suffix)
                        if duration is not None:
                            audio_durations.append(duration)
                        media_type = {
                            ".wav": "audio/wav", ".mp3": "audio/mpeg", ".pcm": "audio/pcm",
                            ".ogg": "audio/ogg", ".oga": "audio/ogg", ".opus": "audio/opus",
                        }[suffix]
                    elif artifact.kind == "video":
                        suffix = suffix if suffix in {".mp4", ".mov"} else ".mp4"
                        if len(content) > PODCAST_GENERATION_MAX_VIDEO_BYTES:
                            raise PodcastGenerationError("video_too_large", "Generated video exceeds the 500 MiB project file limit.")
                        temporary_video: Path | None = None
                        try:
                            with tempfile.NamedTemporaryFile("wb", suffix=suffix, delete=False) as temp_file:
                                temporary_video = Path(temp_file.name)
                                temp_file.write(content)
                            validate_audio_video(temporary_video, artifact.filename)
                        except InvalidFile as exc:
                            raise PodcastGenerationError("invalid_video", f"Volcengine returned an unreadable video: {exc}") from exc
                        finally:
                            if temporary_video is not None:
                                temporary_video.unlink(missing_ok=True)
                        media_type = "video/mp4" if suffix == ".mp4" else "video/quicktime"
                    else:
                        suffix = suffix if suffix in {".srt", ".jsonl"} else ".txt"
                        if len(content) > 10 * 1024 * 1024:
                            raise PodcastGenerationError("subtitle_too_large", "A subtitle artifact exceeds the 10 MiB limit.")
                        media_type = "application/x-subrip" if suffix == ".srt" else "application/jsonl" if suffix == ".jsonl" else "text/plain"
                    downloaded.append(GeneratedArtifact(
                        kind=artifact.kind,
                        content=content,
                        filename=Path(artifact.filename).stem + suffix,
                        media_type=media_type,
                        duration_ms=duration if artifact.kind == "audio" else None,
                        track_type=artifact.track_type,
                        description=artifact.description,
                    ))
                if not duration_ms and audio_durations:
                    duration_ms = sum(audio_durations)
        except PodcastGenerationError:
            raise
        except httpx.TimeoutException as exc:
            raise PodcastGenerationError("provider_timeout", "Volcengine podcast generation timed out.") from exc
        except httpx.HTTPError as exc:
            raise PodcastGenerationError("provider_unavailable", "Could not connect to Volcengine podcast generation.") from exc
        if duration_ms is None or duration_ms <= 0:
            raise PodcastGenerationError("invalid_response", "Volcengine returned no measurable audio duration.")
        max_total_duration_ms = (
            PODCAST_GENERATION_MAX_SEPARATION_TOTAL_SECONDS * 1000
            if request.mode == "audio_separation"
            else PODCAST_GENERATION_MAX_DURATION_SECONDS * 1000
        )
        if duration_ms > max_total_duration_ms:
            raise PodcastGenerationError("unsupported_duration", "Generated audio exceeds the supported total duration.")
        return GeneratedPodcast(tuple(downloaded), duration_ms, request_id)


def _podcast_provider_error(response: httpx.Response, *, provider: str = "Volcengine") -> str:
    try:
        payload = response.json()
    except ValueError:
        payload = None
    message = payload.get("message") if isinstance(payload, dict) else None
    if not isinstance(message, str) and isinstance(payload, dict):
        message = payload.get("code")
    return message.strip()[:500] if isinstance(message, str) and message.strip() else f"{provider} podcast generation failed with HTTP {response.status_code}."


def _probe_podcast_audio_duration(content: bytes, suffix: str) -> int:
    temporary_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile("wb", suffix=suffix, delete=False) as temp_file:
            temporary_path = Path(temp_file.name)
            temp_file.write(content)
        duration_ms = media_duration_milliseconds(temporary_path)
    except (OSError, InvalidFile, ValueError) as exc:
        raise PodcastGenerationError("invalid_audio", f"The provider returned unreadable podcast audio: {exc}") from exc
    finally:
        if temporary_path is not None:
            try:
                temporary_path.unlink(missing_ok=True)
            except OSError:
                pass
    if duration_ms <= 0:
        raise PodcastGenerationError("invalid_response", "The provider returned no valid podcast duration.")
    return duration_ms


def _resolve_local_video(
    reference: str,
    *,
    project_root: Path,
    attachments: Any,
    attachment_service: Any,
    allow_external_absolute_paths: bool,
) -> LocalVideo:
    parsed = urlsplit(reference)
    if parsed.scheme in {"http", "https", "tos"}:
        raise PodcastGenerationError(
            "invalid_local_video",
            "Pass remote videos through reference_video_url or source_video_url.",
        )
    indexed = {
        str(getattr(attachment, "id", "")): attachment
        for attachment in attachments or ()
        if getattr(attachment, "id", None)
    }
    attachment = indexed.get(reference)
    video_path: Path | None = None
    content: bytes | None = None
    if attachment is not None:
        filename = str(getattr(attachment, "original_name", "video.mp4"))
        if not str(getattr(attachment, "media_type", "")).startswith("video/"):
            raise PodcastGenerationError("invalid_local_video", "Only video attachments can be used as video input.")
        if attachment_service is None:
            raise PodcastGenerationError("video_attachment_unavailable", "The video attachment cannot be read by this tool.")
        try:
            storage = getattr(attachment_service, "storage", None)
            path_for = getattr(storage, "path_for", None)
            if callable(path_for):
                video_path = Path(path_for(attachment.storage_key)).resolve(strict=True)
                if not video_path.is_file():
                    raise OSError("Video attachment is not a file")
            else:
                content = attachment_service.read(attachment.storage_key)
        except (OSError, RuntimeError, ValueError) as exc:
            raise PodcastGenerationError("video_attachment_unavailable", "The video attachment could not be read.") from exc
    else:
        if "://" in reference:
            raise PodcastGenerationError("invalid_local_video", "Use a video attachment ID, local path, HTTP(S) URL, or TOS URI.")
        candidate = Path(reference)
        try:
            video_path = candidate.resolve(strict=True) if candidate.is_absolute() else (project_root / candidate).resolve(strict=True)
            if not candidate.is_absolute() or not allow_external_absolute_paths:
                video_path.relative_to(project_root.resolve())
            if not video_path.is_file():
                raise OSError("Video path is not a file")
            if video_path.stat().st_size > PODCAST_GENERATION_MAX_VIDEO_BYTES:
                raise PodcastGenerationError("invalid_local_video", "Video inputs must be 500 MiB or smaller.")
            filename = video_path.name
        except PodcastGenerationError:
            raise
        except (OSError, ValueError) as exc:
            code = "video_path_outside_project" if candidate.is_absolute() and not allow_external_absolute_paths else "video_file_not_found"
            message = "Web podcast generation can only read video paths inside the current project." if code == "video_path_outside_project" else "A local video file was not found."
            raise PodcastGenerationError(code, message) from exc
    suffix = Path(filename).suffix.casefold()
    if suffix not in {".mp4", ".mov"} or media_kind_for_name(filename) != "video":
        raise PodcastGenerationError("invalid_local_video", "Seed-Audio local video input must be MP4 or MOV.")
    if content is not None and len(content) > PODCAST_GENERATION_MAX_VIDEO_BYTES:
        raise PodcastGenerationError("invalid_local_video", "Video inputs must be 500 MiB or smaller.")
    if video_path is not None and video_path.stat().st_size > PODCAST_GENERATION_MAX_VIDEO_BYTES:
        raise PodcastGenerationError("invalid_local_video", "Video inputs must be 500 MiB or smaller.")
    temporary_path: Path | None = None
    try:
        if video_path is not None:
            validation_path = video_path
        else:
            with tempfile.NamedTemporaryFile("wb", suffix=suffix, delete=False) as temporary_file:
                temporary_path = Path(temporary_file.name)
                temporary_file.write(content or b"")
            validation_path = temporary_path
        validate_audio_video(validation_path, filename)
        duration_ms = media_duration_milliseconds(validation_path)
    except (InvalidFile, OSError, ValueError) as exc:
        raise PodcastGenerationError("invalid_local_video", f"The local video could not be validated: {exc}") from exc
    finally:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)
    if duration_ms < 4_000 or duration_ms > PODCAST_GENERATION_MAX_DURATION_SECONDS * 1000:
        raise PodcastGenerationError("invalid_local_video", "Seed-Audio video inputs must be 4 to 360 seconds long.")
    media_type = "video/quicktime" if suffix == ".mov" else "video/mp4"
    return LocalVideo(content=content, filename=Path(filename).name, media_type=media_type, path=video_path)


def _upload_video_to_tos(
    client: httpx.Client,
    *,
    base_url: str,
    api_key: str,
    profile: dict[str, Any],
    video: LocalVideo,
    cancel_event: Any = None,
) -> tuple[str, str]:
    bucket = str(profile.get("tos_bucket") or "").strip()
    prefix = str(profile.get("tos_prefix") or "").strip()
    if not bucket:
        raise PodcastGenerationError("tos_bucket_required", "Configure and authorize a TOS bucket in Podcast Generation settings to upload local videos.")
    try:
        if video.size > PODCAST_GENERATION_MAX_VIDEO_BYTES:
            raise PodcastGenerationError("invalid_local_video", "Video inputs must be 500 MiB or smaller.")
    except OSError as exc:
        raise PodcastGenerationError("video_upload_failed", "The local video file is no longer available.") from exc
    if cancel_event is not None and cancel_event.is_set():
        raise PodcastGenerationError("generation_cancelled", "Video upload was canceled.")
    endpoint = podcast_files_endpoint(base_url)
    try:
        upload_filename = f"hyperagent-{uuid.uuid4().hex}{Path(video.filename).suffix.casefold()}"
        upload_file = video.path.open("rb") if video.path is not None else None
        try:
            file_content = upload_file if upload_file is not None else video.content
            if file_content is None:
                raise PodcastGenerationError("video_upload_failed", "The local video file is no longer available.")
            response = client.post(
                endpoint,
                headers={"Authorization": f"Bearer {api_key}"},
                data={"purpose": "user_data", "tos[bucket]": bucket, "tos[prefix]": prefix},
                files={"file": (upload_filename, file_content, video.media_type)},
            )
        finally:
            if upload_file is not None:
                upload_file.close()
    except PodcastGenerationError:
        raise
    except OSError as exc:
        raise PodcastGenerationError("video_upload_failed", "The local video file could not be opened for upload.") from exc
    except httpx.TimeoutException as exc:
        raise PodcastGenerationError("video_upload_timeout", "Uploading the local video to TOS timed out.") from exc
    except httpx.HTTPError as exc:
        raise PodcastGenerationError("video_upload_failed", "The local video could not be uploaded to TOS.") from exc
    if response.is_error:
        raise PodcastGenerationError("video_upload_failed", _podcast_provider_error(response, provider="Volcengine Files API"))
    try:
        payload = response.json()
    except ValueError as exc:
        raise PodcastGenerationError("invalid_upload_response", "Volcengine Files API returned an invalid upload response.") from exc
    if not isinstance(payload, dict):
        raise PodcastGenerationError("invalid_upload_response", "Volcengine Files API returned an invalid upload response.")
    file_id = payload.get("id")
    tos_info = payload.get("tos")
    result_bucket = tos_info.get("bucket") if isinstance(tos_info, dict) else None
    object_key = tos_info.get("object_key") if isinstance(tos_info, dict) else None
    status = payload.get("status")
    if status == "failed":
        error = payload.get("error")
        message = error.get("message") if isinstance(error, dict) else None
        if isinstance(file_id, str) and file_id:
            _delete_uploaded_video(client, base_url=base_url, api_key=api_key, file_id=file_id)
        raise PodcastGenerationError("video_upload_failed", str(message or "Volcengine could not store the video in the configured TOS bucket.")[:500])
    if not isinstance(file_id, str) or not file_id or not isinstance(result_bucket, str) or not isinstance(object_key, str) or not object_key:
        if isinstance(file_id, str) and file_id:
            _delete_uploaded_video(client, base_url=base_url, api_key=api_key, file_id=file_id)
        raise PodcastGenerationError("invalid_upload_response", "Volcengine Files API did not return the uploaded TOS object location.")
    if status not in {"active", "processing"}:
        _delete_uploaded_video(client, base_url=base_url, api_key=api_key, file_id=file_id)
        raise PodcastGenerationError("invalid_upload_response", "Volcengine Files API returned an unknown video processing status.")
    if result_bucket != bucket:
        _delete_uploaded_video(client, base_url=base_url, api_key=api_key, file_id=file_id)
        raise PodcastGenerationError("invalid_upload_response", "Volcengine Files API stored the video in an unexpected TOS bucket.")
    expected_prefix = prefix.strip("/")
    if expected_prefix and not object_key.lstrip("/").startswith(f"{expected_prefix}/"):
        _delete_uploaded_video(client, base_url=base_url, api_key=api_key, file_id=file_id)
        raise PodcastGenerationError("invalid_upload_response", "Volcengine Files API stored the video outside the configured TOS prefix.")
    deadline = time.monotonic() + 180
    while status == "processing":
        if cancel_event is not None and cancel_event.is_set():
            _delete_uploaded_video(client, base_url=base_url, api_key=api_key, file_id=file_id)
            raise PodcastGenerationError("generation_cancelled", "Video upload processing was canceled.")
        if time.monotonic() >= deadline:
            _delete_uploaded_video(client, base_url=base_url, api_key=api_key, file_id=file_id)
            raise PodcastGenerationError("video_upload_timeout", "Volcengine did not finish processing the uploaded video in time.")
        time.sleep(1)
        try:
            status_response = client.get(
                f"{endpoint}/{quote(file_id, safe='')}",
                headers={"Authorization": f"Bearer {api_key}"},
            )
        except httpx.HTTPError as exc:
            _delete_uploaded_video(client, base_url=base_url, api_key=api_key, file_id=file_id)
            raise PodcastGenerationError("video_upload_failed", "Could not check the uploaded video's processing status.") from exc
        if status_response.is_error:
            _delete_uploaded_video(client, base_url=base_url, api_key=api_key, file_id=file_id)
            raise PodcastGenerationError("video_upload_failed", "Could not check the uploaded video's processing status.")
        try:
            status_payload = status_response.json()
        except ValueError as exc:
            _delete_uploaded_video(client, base_url=base_url, api_key=api_key, file_id=file_id)
            raise PodcastGenerationError("invalid_upload_response", "Volcengine Files API returned an invalid processing status.") from exc
        status = status_payload.get("status") if isinstance(status_payload, dict) else None
        if status == "failed":
            error = status_payload.get("error")
            message = error.get("message") if isinstance(error, dict) else None
            _delete_uploaded_video(client, base_url=base_url, api_key=api_key, file_id=file_id)
            raise PodcastGenerationError("video_upload_failed", str(message or "Volcengine could not process the uploaded video.")[:500])
        if status not in {"active", "processing"}:
            _delete_uploaded_video(client, base_url=base_url, api_key=api_key, file_id=file_id)
            raise PodcastGenerationError("invalid_upload_response", "Volcengine Files API returned an unknown video processing status.")
    tos_uri = f"tos://{result_bucket}/{object_key.lstrip('/')}"
    return tos_uri, file_id


def _delete_uploaded_video(client: httpx.Client, *, base_url: str, api_key: str, file_id: str) -> None:
    try:
        response = client.delete(
            f"{podcast_files_endpoint(base_url)}/{quote(file_id, safe='')}",
            headers={"Authorization": f"Bearer {api_key}"},
        )
        if response.is_error:
            logger.warning("Volcengine Files API cleanup failed with HTTP %s", response.status_code)
    except httpx.HTTPError as exc:
        logger.warning("Volcengine Files API cleanup could not complete: %s", exc)


def _is_wav_audio(content: bytes) -> bool:
    return len(content) >= 12 and content[:4] in {b"RIFF", b"RF64"} and content[8:12] == b"WAVE"


def _audio_format_from_content_type(content_type: str, fallback: PodcastAudioFormat) -> PodcastAudioFormat:
    media_type = content_type.split(";", 1)[0].strip().casefold()
    if media_type in {"audio/mpeg", "audio/mp3"}:
        return "mp3"
    if media_type in {"audio/wav", "audio/wave", "audio/x-wav"}:
        return "wav"
    if media_type == "audio/pcm":
        return "pcm"
    if media_type in {"audio/ogg", "audio/opus"}:
        return "ogg_opus"
    return fallback


def _resolve_reference_audios(
    references: list[str],
    *,
    project_root: Path,
    attachments: Any,
    attachment_service: Any,
    allow_external_absolute_paths: bool,
    max_bytes: int = PODCAST_GENERATION_MAX_REFERENCE_AUDIO_BYTES,
    min_duration_seconds: int = 2,
    max_duration_seconds: int = 30,
    max_total_duration_seconds: int = 180,
) -> tuple[ReferenceAudio, ...]:
    indexed = {
        str(getattr(attachment, "id", "")): attachment
        for attachment in attachments or ()
        if getattr(attachment, "id", None)
    }
    resolved: list[ReferenceAudio] = []
    total_duration_ms = 0
    root = project_root.resolve()
    for reference in references:
        parsed = urlsplit(reference)
        if parsed.scheme in {"https", "http", "speaker", "file"}:
            if parsed.scheme in {"http", "https"}:
                try:
                    parsed.port
                except ValueError as exc:
                    raise PodcastGenerationError("invalid_reference_audio", "Reference audio URLs must use a valid port.") from exc
                if not parsed.hostname or parsed.username or parsed.password or parsed.fragment:
                    raise PodcastGenerationError("invalid_reference_audio", "Reference audio URLs must have a host and cannot include credentials or fragments.")
            elif not re.fullmatch(r"[A-Za-z0-9._-]+", parsed.netloc) or parsed.path or parsed.query or parsed.fragment:
                raise PodcastGenerationError("invalid_reference_audio", "Reference voice IDs must use speaker://<ID> or file://<FILE_ID>.")
            resolved.append(ReferenceAudio(None, None, reference))
            continue
        attachment = indexed.get(reference)
        if attachment is not None:
            if not str(getattr(attachment, "media_type", "")).startswith("audio/"):
                raise PodcastGenerationError("invalid_reference_audio", "Only audio attachments can be used as voice references.")
            if attachment_service is None:
                raise PodcastGenerationError("reference_audio_unavailable", "The current audio attachment cannot be read by this tool.")
            try:
                content = attachment_service.read(attachment.storage_key)
            except (OSError, RuntimeError, ValueError) as exc:
                raise PodcastGenerationError("reference_audio_unavailable", "The current audio attachment could not be read.") from exc
            filename = str(getattr(attachment, "original_name", "reference.wav"))
        else:
            if "://" in reference:
                raise PodcastGenerationError("invalid_reference_audio", "Reference audio must be an attachment ID or local audio path.")
            candidate = Path(reference)
            try:
                audio_path = candidate.resolve(strict=True) if candidate.is_absolute() else (root / candidate).resolve(strict=True)
                if not candidate.is_absolute() or not allow_external_absolute_paths:
                    audio_path.relative_to(root)
                if not audio_path.is_file():
                    raise OSError("Reference audio is not a file")
                if audio_path.stat().st_size > max_bytes:
                    raise PodcastGenerationError("invalid_reference_audio", f"Each audio file must be {max_bytes // (1024 * 1024)} MiB or smaller.")
                content = audio_path.read_bytes()
                filename = audio_path.name
            except PodcastGenerationError:
                raise
            except (OSError, ValueError) as exc:
                code = "reference_path_outside_project" if candidate.is_absolute() and not allow_external_absolute_paths else "reference_audio_not_found"
                message = "Web podcast generation can only read audio paths inside the current project." if code == "reference_path_outside_project" else "A reference audio file was not found."
                raise PodcastGenerationError(code, message) from exc
        extension = Path(filename).suffix.casefold()
        audio_types = {".wav": "audio/wav", ".mp3": "audio/mpeg"}
        media_type = audio_types.get(extension)
        if media_type is None or media_kind_for_name(filename) != "audio":
            raise PodcastGenerationError("invalid_reference_audio", "Reference audio must be WAV or MP3.")
        if len(content) > max_bytes:
            raise PodcastGenerationError("invalid_reference_audio", f"Each audio file must be {max_bytes // (1024 * 1024)} MiB or smaller.")
        temporary_path: Path | None = None
        try:
            with tempfile.NamedTemporaryFile("wb", suffix=extension, delete=False) as temp_file:
                temporary_path = Path(temp_file.name)
                temp_file.write(content)
            duration_ms = media_duration_milliseconds(temporary_path)
        except (InvalidFile, OSError, ValueError) as exc:
            raise PodcastGenerationError("invalid_reference_audio", "A reference audio file could not be validated.") from exc
        finally:
            if temporary_path is not None:
                try:
                    temporary_path.unlink(missing_ok=True)
                except OSError:
                    pass
        if duration_ms < min_duration_seconds * 1000 or duration_ms > max_duration_seconds * 1000:
            raise PodcastGenerationError("invalid_reference_audio", f"Audio file duration must be between {min_duration_seconds} and {max_duration_seconds} seconds.")
        total_duration_ms += duration_ms
        resolved.append(ReferenceAudio(content, media_type))
    if total_duration_ms > max_total_duration_seconds * 1000:
        raise PodcastGenerationError("invalid_reference_audio", f"Audio total duration must not exceed {max_total_duration_seconds} seconds.")
    return tuple(resolved)


def _resolve_source_audio(
    reference: str,
    *,
    project_root: Path,
    attachments: Any,
    attachment_service: Any,
    allow_external_absolute_paths: bool,
    max_bytes: int,
    min_duration_seconds: int,
    max_duration_seconds: int,
) -> tuple[ReferenceAudio, int | None]:
    parsed = urlsplit(reference)
    if parsed.scheme in {"speaker", "file"}:
        raise PodcastGenerationError("invalid_source_audio", "Audio separation requires an audio file URL or file, not a registered voice ID.")
    if parsed.scheme in {"http", "https"}:
        try:
            parsed.port
        except ValueError as exc:
            raise PodcastGenerationError("invalid_source_audio", "Source audio URLs must use a valid port.") from exc
        if not parsed.hostname or parsed.username or parsed.password or parsed.fragment:
            raise PodcastGenerationError("invalid_source_audio", "Source audio URLs must have a host and cannot include credentials or fragments.")
    resolved = _resolve_reference_audios(
        [reference],
        project_root=project_root,
        attachments=attachments,
        attachment_service=attachment_service,
        allow_external_absolute_paths=allow_external_absolute_paths,
        max_bytes=max_bytes,
        min_duration_seconds=min_duration_seconds,
        max_duration_seconds=max_duration_seconds,
        max_total_duration_seconds=max_duration_seconds,
    )
    audio = resolved[0]
    if audio.content is None:
        return audio, None
    if len(audio.content) > max_bytes:
        raise PodcastGenerationError("invalid_source_audio", f"Source audio exceeds the {max_bytes // (1024 * 1024)} MiB limit.")
    temporary_path: Path | None = None
    try:
        extension = ".wav" if audio.media_type == "audio/wav" else ".mp3"
        with tempfile.NamedTemporaryFile("wb", suffix=extension, delete=False) as temp_file:
            temporary_path = Path(temp_file.name)
            temp_file.write(audio.content)
        duration_ms = media_duration_milliseconds(temporary_path)
    except (OSError, InvalidFile, ValueError) as exc:
        raise PodcastGenerationError("invalid_source_audio", "The source audio could not be validated.") from exc
    finally:
        if temporary_path:
            temporary_path.unlink(missing_ok=True)
    if duration_ms < min_duration_seconds * 1000 or duration_ms > max_duration_seconds * 1000:
        raise PodcastGenerationError("invalid_source_audio", f"Source audio must be between {min_duration_seconds} and {max_duration_seconds} seconds.")
    return audio, duration_ms


def _estimated_podcast_duration_ms(request: PodcastGenerationInput, source_audio_duration_ms: int | None) -> int:
    if request.mode == "audio_separation":
        source_duration_ms = source_audio_duration_ms or PODCAST_GENERATION_MAX_DURATION_SECONDS * 1000
        return min(
            source_duration_ms * 6,
            PODCAST_GENERATION_MAX_SEPARATION_TOTAL_SECONDS * 1000,
        )
    if request.mode in {"text_to_audio", "reference_to_audio"}:
        target_duration_seconds = request.target_duration_seconds or PODCAST_GENERATION_DEFAULT_DURATION_SECONDS
        return target_duration_seconds * 1000
    return PODCAST_GENERATION_MAX_DURATION_SECONDS * 1000


def _safe_filename(title: str | None) -> str:
    normalized = "".join(char for char in (title or "播客") if char.isalnum() or char in "-_ ").strip()
    return normalized[:64].replace(" ", "-") or "播客"


def _write_podcast_audio(project_root: Path, content: bytes, audio_name: str) -> str:
    audio_dir = (project_root.resolve() / "generated" / "podcasts" / "audio").resolve()
    if not audio_dir.is_relative_to(project_root.resolve()):
        raise PodcastGenerationError("invalid_project", "The podcast audio directory is outside the current project.")
    audio_dir.mkdir(parents=True, exist_ok=True)
    output_path = audio_dir / audio_name
    temporary_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile("wb", dir=audio_dir, delete=False) as temp_file:
            temporary_path = Path(temp_file.name)
            temp_file.write(content)
        temporary_path.replace(output_path)
    except OSError as exc:
        if temporary_path is not None:
            try:
                temporary_path.unlink(missing_ok=True)
            except OSError:
                pass
        raise PodcastGenerationError("file_write_failed", "The generated podcast audio could not be saved in the project.") from exc
    return output_path.relative_to(project_root.resolve()).as_posix()


def _write_podcast_artifact(project_root: Path, artifact: GeneratedArtifact, title: str | None) -> str:
    folders = {
        "audio": "audio",
        "video": "video",
        "subtitle": "subtitles",
    }
    folder = folders[artifact.kind]
    output_dir = (project_root.resolve() / "generated" / "podcasts" / folder).resolve()
    if not output_dir.is_relative_to(project_root.resolve()):
        raise PodcastGenerationError("invalid_project", "The podcast output directory is outside the current project.")
    output_dir.mkdir(parents=True, exist_ok=True)
    base = _safe_filename(title)
    suffix = Path(artifact.filename).suffix or (".mp3" if artifact.kind == "audio" else ".mp4" if artifact.kind == "video" else ".txt")
    file_name = f"{base}-{uuid.uuid4().hex[:10]}-{Path(artifact.filename).stem[:32]}{suffix}"
    destination = output_dir / file_name
    temporary_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile("wb", dir=output_dir, delete=False) as temp_file:
            temporary_path = Path(temp_file.name)
            temp_file.write(artifact.content)
        temporary_path.replace(destination)
    except OSError as exc:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)
        raise PodcastGenerationError("file_write_failed", "A generated podcast artifact could not be saved in the project.") from exc
    return destination.relative_to(project_root.resolve()).as_posix()


def _resolve_font(size: int) -> ImageFont.ImageFont:
    candidates = (
        PODCAST_GENERATION_FONT_PATH,
        Path("C:/Windows/Fonts/msyh.ttc"),
        Path("C:/Windows/Fonts/simhei.ttf"),
        Path("/System/Library/Fonts/PingFang.ttc"),
        Path("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"),
        Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
    )
    for path in candidates:
        if path.is_file():
            try:
                return ImageFont.truetype(str(path), size=size)
            except OSError:
                continue
    return ImageFont.load_default()


def _create_podcast_poster(title: str, cover: ReferenceImage | None, output_path: Path, width: int, height: int) -> None:
    canvas = Image.new("RGB", (width, height), (24, 28, 43))
    if cover:
        try:
            from io import BytesIO

            with Image.open(BytesIO(cover.content)) as source:
                source = source.convert("RGB")
                ratio = max(width / source.width, height / source.height)
                resized = source.resize((round(source.width * ratio), round(source.height * ratio)))
                left = (resized.width - width) // 2
                top = (resized.height - height) // 2
                canvas = resized.crop((left, top, left + width, top + height))
        except (OSError, ValueError) as exc:
            raise PodcastGenerationError("invalid_cover_image", "The podcast cover image could not be decoded.") from exc
    overlay = Image.new("RGBA", canvas.size, (8, 12, 24, 145))
    canvas = Image.alpha_composite(canvas.convert("RGBA"), overlay)
    draw = ImageDraw.Draw(canvas)
    title_font = _resolve_font(round(width * 0.07))
    label_font = _resolve_font(round(width * 0.032))
    margin_x = round(width * 0.08)
    margin_y = round(height * 0.06)
    draw.rounded_rectangle((margin_x, margin_y, width - margin_x, height - margin_y), radius=36, fill=(10, 14, 26, 105), outline=(255, 255, 255, 55), width=2)
    draw.text((round(width * 0.14), round(height * 0.16)), "PODCAST", font=label_font, fill=(215, 221, 239, 255))
    lines: list[str] = []
    current = ""
    max_title_width = round(width * 0.72)
    for char in title:
        candidate = current + char
        if draw.textbbox((0, 0), candidate, font=title_font)[2] > max_title_width and current:
            lines.append(current)
            current = char
        else:
            current = candidate
    if current:
        lines.append(current)
    if len(lines) > 4:
        lines = lines[:4]
        lines[-1] = lines[-1].rstrip("。.!！?？") + "…"
    for line_index, line in enumerate(lines):
        draw.text((round(width * 0.14), round(height * 0.23) + line_index * round(height * 0.058)), line, font=title_font, fill=(255, 255, 255, 255), stroke_width=1, stroke_fill=(15, 20, 35, 255))
    draw.text((round(width * 0.14), round(height * 0.8)), "声音 · 故事 · 对话", font=label_font, fill=(222, 226, 238, 255))
    canvas.convert("RGB").save(output_path, format="PNG", optimize=True)


def _render_podcast_video(
    *,
    project_root: Path,
    audio_path: Path,
    title: str,
    duration_ms: int,
    aspect_ratio: PodcastAspectRatio,
    cover: ReferenceImage | None,
) -> str:
    try:
        import imageio_ffmpeg

        ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
    except (ImportError, OSError, RuntimeError) as exc:
        raise PodcastGenerationError("ffmpeg_unavailable", "Video output requires the bundled FFmpeg runtime.") from exc
    width, height = (1080, 1920) if aspect_ratio == "9:16" else (1920, 1080)
    output_dir = (project_root.resolve() / "generated" / "podcasts" / "video").resolve()
    if not output_dir.is_relative_to(project_root.resolve()):
        raise PodcastGenerationError("invalid_project", "The podcast video directory is outside the current project.")
    output_dir.mkdir(parents=True, exist_ok=True)
    video_path = output_dir / f"podcast-{uuid.uuid4().hex}.mp4"
    with tempfile.TemporaryDirectory(prefix="podcast-video-") as temporary_directory:
        poster_path = Path(temporary_directory) / "poster.png"
        _create_podcast_poster(title, cover, poster_path, width, height)
        wave_width = int(width * 0.78)
        wave_height = int(height * 0.1)
        overlay_y = int(height * 0.74)
        filter_graph = (
            f"[0:v]scale={width}:{height}:force_original_aspect_ratio=increase,"
            f"crop={width}:{height},setsar=1[bg];"
            f"[1:a]showwaves=s={wave_width}x{wave_height}:mode=line:rate=30:colors=0xE6EDF8[wave];"
            f"[bg][wave]overlay=(W-w)/2:{overlay_y}:shortest=1,format=yuv420p[v]"
        )
        command = [
            ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
            "-loop", "1", "-framerate", "30", "-i", str(poster_path),
            "-i", str(audio_path), "-filter_complex", filter_graph,
            "-map", "[v]", "-map", "1:a:0", "-t", f"{duration_ms / 1000:.3f}",
            "-c:v", "libx264", "-preset", "veryfast", "-tune", "stillimage",
            "-c:a", "aac", "-b:a", "192k", "-shortest", "-movflags", "+faststart",
            str(video_path),
        ]
        try:
            result = subprocess.run(
                command,
                capture_output=True,
                timeout=max(120, math.ceil(duration_ms / 1000 * 5)),
                check=False,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            video_path.unlink(missing_ok=True)
            raise PodcastGenerationError("video_render_failed", "The podcast MP4 could not be rendered.") from exc
        if result.returncode != 0:
            video_path.unlink(missing_ok=True)
            diagnostic = result.stderr.decode("utf-8", errors="replace")[-500:] if result.stderr else ""
            raise PodcastGenerationError("video_render_failed", diagnostic or "The podcast MP4 could not be rendered.")
    try:
        validate_audio_video(video_path, video_path.name)
    except (InvalidFile, OSError) as exc:
        video_path.unlink(missing_ok=True)
        raise PodcastGenerationError("invalid_video", f"The rendered podcast MP4 is unreadable: {exc}") from exc
    if video_path.stat().st_size > PODCAST_GENERATION_MAX_VIDEO_BYTES:
        video_path.unlink(missing_ok=True)
        raise PodcastGenerationError("video_too_large", "The podcast MP4 exceeds the 500 MiB project file limit.")
    return video_path.relative_to(project_root.resolve()).as_posix()


def create_podcast_generation_tool_bundle(
    *,
    store,
    project: Any = None,
    web_runtime: bool = False,
    billing_meter: Any = None,
    cancel_event: Any = None,
    attachments: Any = (),
    attachment_service: Any = None,
    **_kwargs: Any,
) -> ToolBundle:
    if project is None:
        return ToolBundle.from_tools((), source=BUILTIN_TOOL_SOURCE, requires_approval=True)

    def generate_podcast(
        mode: PodcastMode = "text_to_audio",
        engine: PodcastEngine = "default",
        prompt: str | None = None,
        voice_instructions: str | None = None,
        title: str | None = None,
        target_duration_seconds: int | None = None,
        aspect_ratio: PodcastAspectRatio = "9:16",
        reference_audios: list[str] | None = None,
        reference_image: str | None = None,
        reference_video_url: str | None = None,
        reference_video: str | None = None,
        source_audio: str | None = None,
        source_video_url: str | None = None,
        source_video: str | None = None,
        target_language: str | None = None,
        custom_subtitle_url: str | None = None,
        dialogue_enhancement: Literal["off", "low", "medium", "high"] = "off",
        include_subtitles: bool = True,
        include_video: bool | None = None,
        local_video: PodcastLocalVideo = "none",
        cover_image: str | None = None,
        speech_rate: int = 0,
        loudness_rate: int = 0,
        pitch_rate: int = 0,
        output_format: PodcastAudioFormat = "mp3",
        sample_rate: PodcastSampleRate | None = None,
    ) -> dict[str, Any]:
        if cancel_event is not None and cancel_event.is_set():
            return {"ok": False, "error": {"code": "generation_cancelled", "message": "Audio generation was canceled."}}
        if web_runtime and billing_meter is None:
            return {"ok": False, "error": {"code": "billing_context_missing", "message": "Web audio generation requires an account billing context."}}
        try:
            request = PodcastGenerationInput(
                mode=mode,
                engine=engine,
                prompt=prompt,
                voice_instructions=voice_instructions,
                title=title,
                target_duration_seconds=target_duration_seconds,
                aspect_ratio=aspect_ratio,
                reference_audios=reference_audios or [],
                reference_image=reference_image,
                reference_video_url=reference_video_url,
                reference_video=reference_video,
                source_audio=source_audio,
                source_video_url=source_video_url,
                source_video=source_video,
                target_language=target_language,
                custom_subtitle_url=custom_subtitle_url,
                dialogue_enhancement=dialogue_enhancement,
                include_subtitles=include_subtitles,
                include_video=include_video,
                local_video=local_video,
                cover_image=cover_image,
                speech_rate=speech_rate,
                loudness_rate=loudness_rate,
                pitch_rate=pitch_rate,
                output_format=output_format,
                sample_rate=sample_rate,
            )
        except Exception as exc:
            return {"ok": False, "error": {"code": "invalid_request", "message": str(exc)}}
        profile_id = {
            "volcengine_seed_audio": PODCAST_GENERATION_PROFILE_ID,
            "qwen3_tts": QWEN_TTS_PROFILE_ID,
        }.get(request.engine)
        if request.engine == "default" and request.mode != "text_to_audio":
            profile_id = PODCAST_GENERATION_PROFILE_ID
        try:
            profile = store.podcast_generation_profile(profile_id) if profile_id else store.active_podcast_generation_profile()
        except KeyError:
            profile = None
        if profile is None:
            return {"ok": False, "error": {"code": "configuration_required", "message": "Configure an audio-generation service in Settings."}}
        api_key = os.environ.get(str(profile.get("api_key_env") or ""), "").strip()
        if profile["provider"] == "bytedance" and not api_key:
            return {"ok": False, "error": {"code": "api_key_required", "message": "Configure the Volcengine Ark API key in Settings."}}
        if profile["provider"] == "qwen3_tts" and request.mode != "text_to_audio":
            return {"ok": False, "error": {"code": "unsupported_mode", "message": "Qwen3-TTS currently supports spoken text generation only. Use Seed-Audio for the other audio-generation modes."}}

        project_root = Path(project.canonical_path).resolve()
        created_paths: list[str] = []
        resolved_audios: tuple[ReferenceAudio, ...] = ()
        resolved_image: ReferenceImage | None = None
        resolved_source_audio: ReferenceAudio | None = None
        resolved_local_video: LocalVideo | None = None
        source_audio_duration_ms: int | None = None
        try:
            if request.reference_audios:
                resolved_audios = _resolve_reference_audios(
                    request.reference_audios,
                    project_root=project_root,
                    attachments=attachments,
                    attachment_service=attachment_service,
                    allow_external_absolute_paths=not web_runtime,
                )
            if request.reference_image:
                images = _resolve_reference_images(
                    [request.reference_image],
                    project_root=project_root,
                    attachments=attachments,
                    attachment_service=attachment_service,
                    allow_external_absolute_paths=not web_runtime,
                )
                resolved_image = images[0]
            local_video_reference = request.reference_video or request.source_video
            if local_video_reference:
                resolved_local_video = _resolve_local_video(
                    local_video_reference,
                    project_root=project_root,
                    attachments=attachments,
                    attachment_service=attachment_service,
                    allow_external_absolute_paths=not web_runtime,
                )
            if request.source_audio:
                resolved_source_audio, source_audio_duration_ms = _resolve_source_audio(
                    request.source_audio,
                    project_root=project_root,
                    attachments=attachments,
                    attachment_service=attachment_service,
                    allow_external_absolute_paths=not web_runtime,
                    max_bytes=90 * 1024 * 1024 if mode == "audio_separation" else PODCAST_GENERATION_MAX_REFERENCE_AUDIO_BYTES,
                    min_duration_seconds=2,
                    max_duration_seconds=360 if mode == "audio_separation" else 30,
                )
            cover = None
            if request.cover_image:
                covers = _resolve_reference_images(
                    [request.cover_image],
                    project_root=project_root,
                    attachments=attachments,
                    attachment_service=attachment_service,
                    allow_external_absolute_paths=not web_runtime,
                )
                cover = covers[0]
        except ImageGenerationError as exc:
            return {"ok": False, "error": {"code": exc.code, "message": str(exc)}}
        except PodcastGenerationError as exc:
            return {"ok": False, "error": {"code": exc.code, "message": str(exc)}}

        estimated_duration_ms = _estimated_podcast_duration_ms(request, source_audio_duration_ms)
        reservation = None
        if billing_meter is not None:
            try:
                reservation = billing_meter.reserve_native(
                    "podcast_generation",
                    estimated_duration_ms,
                    provider=profile["provider"],
                    model=profile["model"],
                )
            except Exception as exc:
                return {"ok": False, "error": {"code": "billing_preflight_failed", "message": str(exc)}}
        generated: GeneratedPodcast | None = None
        try:
            if request.prompt and request.mode in {"text_to_audio", "reference_to_audio"} and profile["provider"] == "bytedance":
                target_duration_seconds = request.target_duration_seconds or PODCAST_GENERATION_DEFAULT_DURATION_SECONDS
                provider_prompt = request.prompt
                if request.voice_instructions:
                    provider_prompt += f"\n\n声音风格要求（无需朗读）：{request.voice_instructions}"
                duration_instruction = f"\n\n整段音频目标时长约 {target_duration_seconds} 秒。"
                if len(provider_prompt) + len(duration_instruction) <= PODCAST_GENERATION_MAX_PROMPT_CHARS:
                    request = request.model_copy(update={
                        "prompt": provider_prompt + duration_instruction,
                        "target_duration_seconds": target_duration_seconds,
                    })
            if profile["provider"] == "qwen3_tts":
                generated = Qwen3TTSProvider().generate(
                    profile=profile,
                    api_key=api_key,
                    request=request,
                    cancel_event=cancel_event,
                )
            else:
                generated = VolcenginePodcastProvider().generate(
                    profile=profile,
                    api_key=api_key,
                    request=request,
                    reference_audios=resolved_audios,
                    reference_image=resolved_image,
                    source_audio=resolved_source_audio,
                    local_video=resolved_local_video,
                    cancel_event=cancel_event,
                )
            if billing_meter is not None and reservation is not None:
                try:
                    settled = billing_meter.settle_native(
                        reservation,
                        generated.duration_ms,
                        note=(
                            f"Seed-Audio {request.mode} 用量"
                            if profile["provider"] == "bytedance"
                            else f"Qwen3-TTS {request.mode} 用量"
                        ),
                    )
                except Exception:
                    settled = False
                if not settled:
                    try:
                        billing_meter.release(reservation)
                    except Exception:
                        pass
                    reservation = None
                    return {"ok": False, "error": {"code": "billing_settlement_failed", "message": "Audio generation usage could not be settled."}}
                reservation = None
            if cancel_event is not None and cancel_event.is_set():
                return {"ok": False, "error": {"code": "generation_cancelled", "message": "Audio generation completed after cancellation. The output was discarded."}}
            artifact_results: list[dict[str, Any]] = []
            for artifact in generated.artifacts:
                path = _write_podcast_artifact(project_root, artifact, title)
                created_paths.append(path)
                artifact_results.append({
                    "kind": artifact.kind,
                    "path": path,
                    "media_type": artifact.media_type,
                    "duration_seconds": round(artifact.duration_ms / 1000, 3) if artifact.duration_ms else None,
                    "track_type": artifact.track_type,
                    "description": artifact.description,
                })

            local_video_path: str | None = None
            if request.local_video == "cover_waveform":
                audio_result = next((item for item in generated.artifacts if item.kind == "audio"), None)
                if audio_result is None:
                    raise PodcastGenerationError("audio_artifact_missing", "Cover-waveform video requires a generated audio track.")
                temporary_audio = (project_root / created_paths[generated.artifacts.index(audio_result)]).resolve()
                if not temporary_audio.is_relative_to(project_root):
                    raise PodcastGenerationError("invalid_project", "The audio artifact is outside the current project.")
                local_video_path = _render_podcast_video(
                    project_root=project_root,
                    audio_path=temporary_audio,
                    title=title or "播客",
                    duration_ms=generated.duration_ms,
                    aspect_ratio=aspect_ratio,
                    cover=cover,
                )
                created_paths.append(local_video_path)
                artifact_results.append({
                    "kind": "cover_waveform_video",
                    "path": local_video_path,
                    "media_type": "video/mp4",
                    "duration_seconds": round(generated.duration_ms / 1000, 3),
                })
            if cancel_event is not None and cancel_event.is_set():
                for relative_path in created_paths:
                    (project_root / relative_path).unlink(missing_ok=True)
                return {"ok": False, "error": {"code": "generation_cancelled", "message": "Audio generation completed after cancellation. The output was discarded."}}
        except ImageGenerationError as exc:
            if reservation is not None:
                try:
                    billing_meter.release(reservation)
                except Exception:
                    pass
            for relative_path in created_paths:
                (project_root / relative_path).unlink(missing_ok=True)
            return {"ok": False, "error": {"code": exc.code, "message": str(exc)}}
        except PodcastGenerationError as exc:
            if reservation is not None:
                try:
                    billing_meter.release(reservation)
                except Exception:
                    pass
            for relative_path in created_paths:
                (project_root / relative_path).unlink(missing_ok=True)
            return {"ok": False, "error": {"code": exc.code, "message": str(exc)}}
        except Exception as exc:
            if reservation is not None:
                try:
                    billing_meter.release(reservation)
                except Exception:
                    pass
            for relative_path in created_paths:
                (project_root / relative_path).unlink(missing_ok=True)
            return {"ok": False, "error": {"code": "generation_failed", "message": str(exc)}}
        audio_paths = [item["path"] for item in artifact_results if item["kind"] == "audio"]
        video_paths = [item["path"] for item in artifact_results if item["kind"] in {"video", "cover_waveform_video"}]
        subtitle_paths = [item["path"] for item in artifact_results if item["kind"] == "subtitle"]
        return {
            "ok": True,
            "provider": profile["provider"],
            "profile_id": profile["id"],
            "model": profile["model"],
            "mode": request.mode,
            "output_format": request.output_format,
            "sample_rate": (
                request.sample_rate or (48_000 if request.output_format == "ogg_opus" else 44_100)
                if profile["provider"] == "bytedance"
                else None
            ),
            "artifacts": artifact_results,
            "audio_paths": audio_paths,
            "video_paths": video_paths,
            "subtitle_paths": subtitle_paths,
            "local_video_path": local_video_path,
            "duration_seconds": round(generated.duration_ms / 1000, 3),
            "request_id": generated.request_id,
        }

    tool = StructuredTool.from_function(
        func=generate_podcast,
        name=PODCAST_GENERATION_TOOL_NAME,
        args_schema=PodcastGenerationInput,
        description="Generate spoken audio with the configured default service, Volcengine Seed-Audio, or Qwen3-TTS. Qwen3-TTS supports text-to-audio spoken narration only and can be selected with engine='qwen3_tts'. Seed-Audio also supports reference-to-audio, audio separation, and video dubbing. Put the exact text to be spoken in prompt and optional voice style in voice_instructions when using Qwen3-TTS.",
    )
    return ToolBundle.from_tools([tool], source=BUILTIN_TOOL_SOURCE, requires_approval=True)


__all__ = [
    "PODCAST_GENERATION_CAPABILITY",
    "PODCAST_GENERATION_TOOL_NAME",
    "PODCAST_GENERATION_PROFILE_ID",
    "PODCAST_GENERATION_API_KEY_ENV",
    "PODCAST_GENERATION_DEFAULT_BASE_URL",
    "PODCAST_GENERATION_DEFAULT_MODEL",
    "PODCAST_GENERATION_DEFAULT_MODELS",
    "QWEN_TTS_PROFILE_ID",
    "QWEN_TTS_API_KEY_ENV",
    "QWEN_TTS_DEFAULT_BASE_URL",
    "QWEN_TTS_DEFAULT_MODEL",
    "QWEN_TTS_DEFAULT_MODELS",
    "VOLCENGINE_PODCAST_PROFILE_ID",
    "VOLCENGINE_PODCAST_API_KEY_ENV",
    "VOLCENGINE_PODCAST_DEFAULT_BASE_URL",
    "VOLCENGINE_PODCAST_DEFAULT_MODEL",
    "VOLCENGINE_PODCAST_DEFAULT_MODELS",
    "PodcastGenerationInput",
    "PodcastGenerationError",
    "VolcenginePodcastProvider",
    "Qwen3TTSProvider",
    "qwen_tts_speech_endpoint",
    "create_podcast_generation_tool_bundle",
    "podcast_generation_endpoint",
    "validate_podcast_generation_base_url",
    "podcast_generation_request",
]
