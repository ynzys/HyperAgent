from __future__ import annotations

import base64
import ipaddress
import math
import os
import socket
import subprocess
import tempfile
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlsplit

import httpx
from langchain_core.tools import StructuredTool
from PIL import Image, ImageDraw, ImageFont
from pydantic import BaseModel, ConfigDict, Field, field_validator

from .attachments.audio_video_validation import media_duration_milliseconds, media_kind_for_name, validate_audio_video
from .attachments.file_validation import InvalidFile, MAX_FILE_BYTES, MAX_VIDEO_FILE_BYTES
from .image_generation import ImageGenerationError, ReferenceImage, _resolve_reference_images
from .model_catalog import model_http_client
from .models import TransportMode
from .tooling import BUILTIN_TOOL_SOURCE, ToolBundle


PODCAST_GENERATION_CAPABILITY = "builtin:podcast-generation"
PODCAST_GENERATION_TOOL_NAME = "generate_podcast"
PODCAST_GENERATION_PROFILE_ID = "podcast-qianwen-cloud"
PODCAST_GENERATION_API_KEY_ENV = "HYPERAGENT_QWEN_PODCAST_API_KEY"
PODCAST_GENERATION_DEFAULT_BASE_URL = "https://cn-beijing.maas.qianwenaiapi.com"
PODCAST_GENERATION_ENDPOINT_PATH = "/api/v1/services/audio/tts/SpeechSynthesizer"
PODCAST_GENERATION_DEFAULT_MODEL = "qwen-audio-3.1-tts-next"
PODCAST_GENERATION_DEFAULT_MODELS = (PODCAST_GENERATION_DEFAULT_MODEL,)
PODCAST_GENERATION_MAX_PROMPT_CHARS = 3_000
PODCAST_GENERATION_MAX_DURATION_SECONDS = 240
PODCAST_GENERATION_DEFAULT_DURATION_SECONDS = 60
PODCAST_GENERATION_MAX_REFERENCE_AUDIO_BYTES = 10 * 1024 * 1024
PODCAST_GENERATION_MAX_AUDIO_BYTES = MAX_FILE_BYTES
PODCAST_GENERATION_MAX_VIDEO_BYTES = MAX_VIDEO_FILE_BYTES
PODCAST_GENERATION_TIMEOUT_SECONDS = 300.0
PODCAST_GENERATION_FONT_PATH = Path(__file__).resolve().parent / "data" / "fonts" / "NotoSansSC[wght].ttf"
PodcastOutput = Literal["audio", "video", "both"]
PodcastAspectRatio = Literal["9:16", "16:9"]


class PodcastGenerationInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    prompt: str = Field(min_length=1, max_length=PODCAST_GENERATION_MAX_PROMPT_CHARS)
    output: PodcastOutput = Field(default="audio")
    title: str | None = Field(default=None, max_length=120)
    target_duration_seconds: int | None = Field(
        default=None,
        ge=5,
        le=PODCAST_GENERATION_MAX_DURATION_SECONDS,
        description="Target podcast duration. Defaults to 60 seconds. Each provider request is limited to 240 seconds.",
    )
    aspect_ratio: PodcastAspectRatio = Field(default="9:16")
    reference_audios: list[str] = Field(default_factory=list, max_length=3)
    cover_image: str | None = Field(
        default=None,
        max_length=2_000,
        description="Optional attachment ID, project-relative image path, or explicitly provided local image path for video output.",
    )

    @field_validator("prompt")
    @classmethod
    def normalize_prompt(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("A non-empty podcast prompt is required")
        return normalized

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

    @field_validator("cover_image")
    @classmethod
    def normalize_cover_image(cls, value: str | None) -> str | None:
        normalized = value.strip() if value else None
        return normalized or None


class PodcastGenerationError(RuntimeError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class ReferenceAudio:
    content: bytes
    media_type: str


@dataclass(frozen=True)
class GeneratedPodcast:
    content: bytes
    duration_ms: int
    request_id: str | None


def validate_podcast_generation_base_url(base_url: str) -> str:
    base = base_url.strip().rstrip("/")
    try:
        parsed = urlsplit(base)
        port = parsed.port
    except ValueError as exc:
        raise ValueError("The Qwen Cloud podcast endpoint must be a valid absolute HTTP(S) URL.") from exc
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
    ):
        raise ValueError("The Qwen Cloud podcast endpoint must be a valid absolute HTTP(S) URL.")
    hostname = parsed.hostname.rstrip(".").casefold()
    loopback = hostname == "localhost"
    try:
        loopback = loopback or ipaddress.ip_address(hostname).is_loopback
    except ValueError:
        pass
    if parsed.scheme != "https" and not (parsed.scheme == "http" and loopback):
        raise ValueError("The Qwen Cloud podcast API endpoint must use HTTPS. HTTP is allowed only for localhost development endpoints.")
    if port is not None and not 1 <= port <= 65535:
        raise ValueError("The Qwen Cloud podcast endpoint has an invalid port.")
    return base


def podcast_generation_endpoint(base_url: str) -> str:
    try:
        base = validate_podcast_generation_base_url(base_url)
    except ValueError as exc:
        raise PodcastGenerationError("invalid_configuration", str(exc)) from exc
    if base.endswith(PODCAST_GENERATION_ENDPOINT_PATH):
        return base
    return base + PODCAST_GENERATION_ENDPOINT_PATH


def podcast_generation_request(
    *,
    model: str,
    prompt: str,
    reference_audios: tuple[ReferenceAudio, ...] = (),
) -> dict[str, Any]:
    references = [
        {
            "audio_data": f"data:{audio.media_type};base64,{base64.b64encode(audio.content).decode('ascii')}"
        }
        for audio in reference_audios
    ]
    request_input: dict[str, Any] = {"text_prompt": prompt, "format": "mp3"}
    if references:
        request_input["references"] = references
    return {"model": model, "input": request_input}


def _safe_podcast_audio_url(value: Any) -> str:
    if not isinstance(value, str) or not value.strip():
        raise PodcastGenerationError("invalid_response", "Qwen Cloud returned no podcast audio URL.")
    parsed = urlsplit(value.strip())
    try:
        port = parsed.port
    except ValueError as exc:
        raise PodcastGenerationError("invalid_response", "Qwen Cloud returned an invalid audio URL.") from exc
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.fragment
    ):
        raise PodcastGenerationError("invalid_response", "Qwen Cloud returned an unsafe audio URL.")
    hostname = parsed.hostname.rstrip(".").casefold()
    trusted_suffixes = ("alcasset.com", "aliyuncs.com")
    if not any(hostname == suffix or hostname.endswith(f".{suffix}") for suffix in trusted_suffixes):
        raise PodcastGenerationError("invalid_response", "Qwen Cloud returned an audio URL outside its trusted download domains.")
    expected_port = 443 if parsed.scheme == "https" else 80
    if port not in {None, expected_port}:
        raise PodcastGenerationError("invalid_response", "Qwen Cloud returned an audio URL with an unsafe port.")
    # Qwen Cloud may return signed HTTP media URLs. The URL is restricted to
    # provider-owned storage domains, has no redirects, and carries no API key.
    try:
        addresses = {
            ipaddress.ip_address(info[4][0])
            for info in socket.getaddrinfo(hostname, port or expected_port, type=socket.SOCK_STREAM)
        }
    except (OSError, ValueError) as exc:
        raise PodcastGenerationError("invalid_response", "Qwen Cloud audio URL could not be resolved safely.") from exc
    if not addresses or any(not address.is_global for address in addresses):
        raise PodcastGenerationError("invalid_response", "Qwen Cloud audio URL resolves to a non-public network address.")
    return value.strip()


def _read_audio_result(payload: Any) -> tuple[str, int, str | None]:
    if not isinstance(payload, dict):
        raise PodcastGenerationError("invalid_response", "Qwen Cloud returned an invalid podcast response.")
    error = payload.get("error")
    if isinstance(error, dict):
        message = error.get("message") or error.get("code")
        raise PodcastGenerationError("provider_error", str(message or "Qwen Cloud podcast generation failed.")[:500])
    output = payload.get("output")
    audio = output.get("audio") if isinstance(output, dict) else None
    url = audio.get("url") if isinstance(audio, dict) else None
    if not isinstance(url, str) or not url:
        message = payload.get("message") or payload.get("code")
        if isinstance(message, str) and message.strip():
            raise PodcastGenerationError("provider_error", message.strip()[:500])
        raise PodcastGenerationError("invalid_response", "Qwen Cloud returned no podcast audio URL.")
    duration = audio.get("duration") if isinstance(audio, dict) else None
    if not isinstance(duration, (int, float)) or isinstance(duration, bool) or not math.isfinite(duration) or duration <= 0:
        usage = payload.get("usage")
        duration = usage.get("duration") if isinstance(usage, dict) else None
    if not isinstance(duration, (int, float)) or isinstance(duration, bool) or not math.isfinite(duration) or duration <= 0:
        raise PodcastGenerationError("invalid_response", "Qwen Cloud returned no valid podcast duration.")
    request_id = payload.get("request_id")
    return url, math.ceil(float(duration) * 1000), request_id if isinstance(request_id, str) else None


def _download_podcast_audio(client: httpx.Client, url: str) -> bytes:
    safe_url = _safe_podcast_audio_url(url)
    content = bytearray()
    try:
        with client.stream("GET", safe_url, follow_redirects=False) as response:
            if response.is_error:
                raise PodcastGenerationError("audio_download_failed", "Qwen Cloud podcast audio could not be downloaded.")
            for chunk in response.iter_bytes(chunk_size=1024 * 1024):
                if len(content) + len(chunk) > PODCAST_GENERATION_MAX_AUDIO_BYTES:
                    raise PodcastGenerationError("audio_too_large", "The generated podcast audio exceeds the 100 MiB project file limit.")
                content.extend(chunk)
    except httpx.TimeoutException as exc:
        raise PodcastGenerationError("provider_timeout", "Downloading the Qwen Cloud podcast audio timed out.") from exc
    except httpx.HTTPError as exc:
        raise PodcastGenerationError("provider_unavailable", "Could not download the Qwen Cloud podcast audio.") from exc
    return bytes(content)


def _validate_podcast_audio(content: bytes, duration_ms: int) -> None:
    if duration_ms > PODCAST_GENERATION_MAX_DURATION_SECONDS * 1000:
        raise PodcastGenerationError("unsupported_duration", "Qwen Cloud podcast audio exceeded the 240-second limit.")
    temporary_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile("wb", suffix=".mp3", delete=False) as temp_file:
            temporary_path = Path(temp_file.name)
            temp_file.write(content)
        validate_audio_video(temporary_path, "podcast.mp3")
    except InvalidFile as exc:
        raise PodcastGenerationError("invalid_audio", f"Qwen Cloud returned unreadable podcast audio: {exc}") from exc
    finally:
        if temporary_path is not None:
            try:
                temporary_path.unlink(missing_ok=True)
            except OSError:
                pass


class QwenCloudPodcastProvider:
    def generate(
        self,
        *,
        profile: dict[str, Any],
        api_key: str,
        prompt: str,
        reference_audios: tuple[ReferenceAudio, ...] = (),
        cancel_event: Any = None,
    ) -> GeneratedPodcast:
        if cancel_event is not None and cancel_event.is_set():
            raise PodcastGenerationError("generation_cancelled", "Podcast generation was canceled.")
        endpoint = podcast_generation_endpoint(profile["base_url"])
        request_body = podcast_generation_request(
            model=profile["model"], prompt=prompt, reference_audios=reference_audios,
        )
        try:
            with model_http_client(
                profile.get("transport_mode", TransportMode.DIRECT.value),
                profile.get("proxy_url", ""),
                timeout=httpx.Timeout(PODCAST_GENERATION_TIMEOUT_SECONDS, connect=20.0),
            ) as client:
                response = client.post(
                    endpoint,
                    headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
                    json=request_body,
                )
                if response.is_error:
                    raise PodcastGenerationError("provider_error", _podcast_provider_error(response))
                try:
                    result_url, duration_ms, request_id = _read_audio_result(response.json())
                except ValueError as exc:
                    raise PodcastGenerationError("invalid_response", "Qwen Cloud returned an invalid podcast response.") from exc
                audio_content = _download_podcast_audio(client, result_url)
        except PodcastGenerationError:
            raise
        except httpx.TimeoutException as exc:
            raise PodcastGenerationError("provider_timeout", "Qwen Cloud podcast generation timed out.") from exc
        except httpx.HTTPError as exc:
            raise PodcastGenerationError("provider_unavailable", "Could not connect to Qwen Cloud podcast generation.") from exc
        _validate_podcast_audio(audio_content, duration_ms)
        return GeneratedPodcast(audio_content, duration_ms, request_id)


def _podcast_provider_error(response: httpx.Response) -> str:
    try:
        payload = response.json()
    except ValueError:
        payload = None
    message = payload.get("message") if isinstance(payload, dict) else None
    if not isinstance(message, str) and isinstance(payload, dict):
        message = payload.get("code")
    return message.strip()[:500] if isinstance(message, str) and message.strip() else f"Qwen Cloud podcast generation failed with HTTP {response.status_code}."


def _resolve_reference_audios(
    references: list[str],
    *,
    project_root: Path,
    attachments: Any,
    attachment_service: Any,
    allow_external_absolute_paths: bool,
) -> tuple[ReferenceAudio, ...]:
    indexed = {
        str(getattr(attachment, "id", "")): attachment
        for attachment in attachments or ()
        if getattr(attachment, "id", None)
    }
    resolved: list[ReferenceAudio] = []
    root = project_root.resolve()
    for reference in references:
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
                if audio_path.stat().st_size > PODCAST_GENERATION_MAX_REFERENCE_AUDIO_BYTES:
                    raise PodcastGenerationError("invalid_reference_audio", "Reference audio must be 10 MiB or smaller.")
                content = audio_path.read_bytes()
                filename = audio_path.name
            except PodcastGenerationError:
                raise
            except (OSError, ValueError) as exc:
                code = "reference_path_outside_project" if candidate.is_absolute() and not allow_external_absolute_paths else "reference_audio_not_found"
                message = "Web podcast generation can only read audio paths inside the current project." if code == "reference_path_outside_project" else "A reference audio file was not found."
                raise PodcastGenerationError(code, message) from exc
        extension = Path(filename).suffix.casefold()
        audio_types = {".wav": "audio/wav", ".mp3": "audio/mpeg", ".ogg": "audio/ogg", ".opus": "audio/ogg"}
        media_type = audio_types.get(extension)
        if media_type is None or media_kind_for_name(filename) != "audio":
            raise PodcastGenerationError("invalid_reference_audio", "Reference audio must be WAV, MP3, or OGG Opus.")
        if len(content) > PODCAST_GENERATION_MAX_REFERENCE_AUDIO_BYTES:
            raise PodcastGenerationError("invalid_reference_audio", "Reference audio must be 10 MiB or smaller.")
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
        if duration_ms > 30_000:
            raise PodcastGenerationError("invalid_reference_audio", "Reference audio must be 30 seconds or shorter.")
        resolved.append(ReferenceAudio(content, media_type))
    return tuple(resolved)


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

    provider = QwenCloudPodcastProvider()

    def generate_podcast(
        prompt: str,
        output: PodcastOutput = "audio",
        title: str | None = None,
        target_duration_seconds: int | None = None,
        aspect_ratio: PodcastAspectRatio = "9:16",
        reference_audios: list[str] | None = None,
        cover_image: str | None = None,
    ) -> dict[str, Any]:
        if cancel_event is not None and cancel_event.is_set():
            return {"ok": False, "error": {"code": "generation_cancelled", "message": "Podcast generation was canceled."}}
        if web_runtime and billing_meter is None:
            return {"ok": False, "error": {"code": "billing_context_missing", "message": "Web podcast generation requires an account billing context."}}
        try:
            profiles = store.podcast_generation_profiles()
        except KeyError:
            profiles = []
        profile = next((item for item in profiles if item.get("is_active")), None)
        if profile is None:
            return {"ok": False, "error": {"code": "configuration_required", "message": "Configure a Qwen Cloud podcast profile and set it as the default in Settings."}}
        api_key = os.environ.get(str(profile.get("api_key_env") or ""), "").strip()
        if not api_key:
            return {"ok": False, "error": {"code": "api_key_required", "message": "Configure the Qwen Cloud podcast API key in Settings."}}
        target_duration = target_duration_seconds or PODCAST_GENERATION_DEFAULT_DURATION_SECONDS
        reservation = None
        if billing_meter is not None:
            try:
                reservation = billing_meter.reserve_native(
                    "podcast_generation",
                    target_duration * 1000,
                    provider=profile["provider"],
                    model=profile["model"],
                )
            except Exception as exc:
                return {"ok": False, "error": {"code": "billing_preflight_failed", "message": str(exc)}}
        generated: GeneratedPodcast | None = None
        audio_path: str | None = None
        video_path: str | None = None
        project_root = Path(project.canonical_path).resolve()
        temporary_audio: Path | None = None
        cover: ReferenceImage | None = None
        video_warning: dict[str, str] | None = None
        try:
            resolved_audios = _resolve_reference_audios(
                reference_audios or [],
                project_root=project_root,
                attachments=attachments,
                attachment_service=attachment_service,
                allow_external_absolute_paths=not web_runtime,
            )
            if cover_image and output in {"video", "both"}:
                images = _resolve_reference_images(
                    [cover_image],
                    project_root=project_root,
                    attachments=attachments,
                    attachment_service=attachment_service,
                    allow_external_absolute_paths=not web_runtime,
                )
                cover = images[0]
            provider_prompt = prompt
            duration_instruction = f"\n\n整期播客目标时长约 {target_duration} 秒。"
            if len(provider_prompt) + len(duration_instruction) <= PODCAST_GENERATION_MAX_PROMPT_CHARS:
                provider_prompt += duration_instruction
            generated = provider.generate(
                profile=profile,
                api_key=api_key,
                prompt=provider_prompt,
                reference_audios=resolved_audios,
                cancel_event=cancel_event,
            )
            if billing_meter is not None and reservation is not None:
                try:
                    settled = billing_meter.settle_native(
                        reservation,
                        generated.duration_ms,
                        note="播客生成用量",
                    )
                except Exception:
                    settled = False
                if not settled:
                    try:
                        billing_meter.release(reservation)
                    except Exception:
                        pass
                    reservation = None
                    return {"ok": False, "error": {"code": "billing_settlement_failed", "message": "Podcast usage could not be settled."}}
                reservation = None
            if cancel_event is not None and cancel_event.is_set():
                return {"ok": False, "error": {"code": "generation_cancelled", "message": "The podcast completed after cancellation. The output was discarded."}}
            audio_name = f"{_safe_filename(title)}-{uuid.uuid4().hex}.mp3"
            if output in {"audio", "both"}:
                audio_path = _write_podcast_audio(project_root, generated.content, audio_name)
                audio_target = project_root / audio_path
            else:
                audio_dir = (project_root / "generated" / "podcasts" / "audio").resolve()
                if not audio_dir.is_relative_to(project_root):
                    raise PodcastGenerationError("invalid_project", "The podcast audio directory is outside the current project.")
                audio_dir.mkdir(parents=True, exist_ok=True)
                temporary_audio = audio_dir / f".podcast-{uuid.uuid4().hex}.mp3"
                audio_target = temporary_audio
                audio_target.write_bytes(generated.content)
            if output in {"video", "both"}:
                try:
                    video_path = _render_podcast_video(
                        project_root=project_root,
                        audio_path=audio_target,
                        title=title or "播客",
                        duration_ms=generated.duration_ms,
                        aspect_ratio=aspect_ratio,
                        cover=cover,
                    )
                except PodcastGenerationError as exc:
                    video_warning = {"code": exc.code, "message": str(exc)}
                    if output == "video":
                        audio_path = _write_podcast_audio(project_root, generated.content, audio_name)
            if cancel_event is not None and cancel_event.is_set():
                for relative_path in (audio_path, video_path):
                    if relative_path:
                        (project_root / relative_path).unlink(missing_ok=True)
                return {"ok": False, "error": {"code": "generation_cancelled", "message": "The podcast completed after cancellation. The output was discarded."}}
        except ImageGenerationError as exc:
            if reservation is not None:
                try:
                    billing_meter.release(reservation)
                except Exception:
                    pass
            return {"ok": False, "error": {"code": exc.code, "message": str(exc)}}
        except PodcastGenerationError as exc:
            if reservation is not None:
                try:
                    billing_meter.release(reservation)
                except Exception:
                    pass
            return {"ok": False, "error": {"code": exc.code, "message": str(exc)}}
        except Exception as exc:
            if reservation is not None:
                try:
                    billing_meter.release(reservation)
                except Exception:
                    pass
            return {"ok": False, "error": {"code": "generation_failed", "message": str(exc)}}
        finally:
            if temporary_audio is not None:
                try:
                    temporary_audio.unlink(missing_ok=True)
                except OSError:
                    pass
        return {
            "ok": not (output == "video" and video_warning is not None),
            **({"error": video_warning} if output == "video" and video_warning is not None else {}),
            "provider": profile["provider"],
            "profile_id": profile["id"],
            "model": profile["model"],
            "output": output,
            "audio_path": audio_path,
            "video_path": video_path,
            "cover_image_used": cover is not None and video_path is not None,
            "cover_image_reference": cover_image if cover is not None and video_path is not None else None,
            "duration_seconds": round(generated.duration_ms / 1000, 3),
            "media_type": "audio/mpeg" if audio_path else None,
            "video_media_type": "video/mp4" if video_path else None,
            "request_id": generated.request_id,
            "partial": video_warning is not None,
            "video_error": video_warning,
        }

    tool = StructuredTool.from_function(
        func=generate_podcast,
        name=PODCAST_GENERATION_TOOL_NAME,
        args_schema=PodcastGenerationInput,
        description="Create a podcast audio file, a vertical MP4 podcast video, or both from a prepared multi-speaker script. Uses the default Qwen Cloud podcast model. Each provider request supports up to 240 seconds of podcast audio. Web generation defaults to a 60-second target and is billed once by actual generated audio duration.",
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
    "PodcastGenerationInput",
    "PodcastGenerationError",
    "QwenCloudPodcastProvider",
    "create_podcast_generation_tool_bundle",
    "podcast_generation_endpoint",
    "validate_podcast_generation_base_url",
    "podcast_generation_request",
]
