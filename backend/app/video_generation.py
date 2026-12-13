from __future__ import annotations

import base64
import ipaddress
import os
import socket
import tempfile
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal
from urllib.parse import quote, urlsplit, urlunsplit

import httpx
from langchain_core.tools import StructuredTool
from pydantic import BaseModel, ConfigDict, Field, field_validator

from .image_generation import ImageGenerationError, ReferenceImage, _resolve_reference_images
from .model_catalog import model_http_client
from .models import TransportMode
from .qianwen_cloud import QIANWEN_CLOUD_BEIJING_API_BASE_URL, normalize_qianwen_cloud_api_base_url
from .tooling import BUILTIN_TOOL_SOURCE, ToolBundle
from .attachments.audio_video_validation import media_duration_milliseconds, validate_audio_video
from .attachments.file_validation import InvalidFile, MAX_VIDEO_FILE_BYTES


VIDEO_GENERATION_CAPABILITY = "builtin:video-generation"
VIDEO_GENERATION_TOOL_NAME = "generate_video"
VIDEO_GENERATION_PROFILES_TOOL_NAME = "list_video_generation_profiles"
GOOGLE_VIDEO_PROFILE_ID = "video-google"
QIANWEN_VIDEO_PROFILE_ID = "video-qianwen-cloud"
BYTEDANCE_VIDEO_PROFILE_ID = "video-bytedance"
GOOGLE_VIDEO_API_KEY_ENV = "HYPERAGENT_GOOGLE_VIDEO_API_KEY"
GOOGLE_VIDEO_DEFAULT_BASE_URL = "https://generativelanguage.googleapis.com"
GOOGLE_VIDEO_DEFAULT_MODEL = "gemini-omni-1.2-flash"
GOOGLE_VIDEO_DEFAULT_MODELS = (GOOGLE_VIDEO_DEFAULT_MODEL,)
QIANWEN_VIDEO_DEFAULT_BASE_URL = QIANWEN_CLOUD_BEIJING_API_BASE_URL
QIANWEN_VIDEO_ENDPOINT_PATH = "/api/v1/services/aigc/video-generation/video-synthesis"
QIANWEN_VIDEO_DEFAULT_MODEL = "wan3.0-video-prime"
QIANWEN_VIDEO_DEFAULT_MODELS = (QIANWEN_VIDEO_DEFAULT_MODEL, "wan3.0-video")
BYTEDANCE_VIDEO_DEFAULT_BASE_URL = "https://ark.cn-beijing.volces.com/api/v3"
BYTEDANCE_VIDEO_DEFAULT_MODEL = "doubao-seedance-2-5-260628"
BYTEDANCE_VIDEO_DEFAULT_MODELS = (
    BYTEDANCE_VIDEO_DEFAULT_MODEL,
    "doubao-seedance-2-5-flash-261115",
)
VIDEO_GENERATION_MAX_PROMPT_CHARS = 4_000
VIDEO_GENERATION_MAX_DOWNLOAD_BYTES = MAX_VIDEO_FILE_BYTES
VIDEO_GENERATION_TIMEOUT_SECONDS = 900.0
VIDEO_GENERATION_POLL_INTERVAL_SECONDS = 10.0
VIDEO_GENERATION_MAX_POLL_SECONDS = 600.0


def _video_profile_endpoint_for_tool(value: object) -> str:
    try:
        parsed = urlsplit(str(value or ""))
    except ValueError:
        return ""
    host = parsed.netloc.rpartition("@")[2]
    return urlunsplit((parsed.scheme, host, parsed.path, "", ""))


VideoAspectRatio = Literal["16:9", "9:16", "1:1", "4:3", "3:4", "adaptive"]
VideoResolution = Literal["360p", "480p", "720p", "1080p", "4k"]


class VideoGenerationInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    prompt: str = Field(min_length=1, max_length=VIDEO_GENERATION_MAX_PROMPT_CHARS)
    model: str | None = Field(
        default=None,
        max_length=512,
        description="Optional configured video model ID or provider alias such as Google, Qwen, or Seedance. Provider aliases use that profile's selected model, even when it is not active. Leave empty to use the active profile.",
    )
    aspect_ratio: VideoAspectRatio | None = Field(default=None)
    duration: int | None = Field(default=None, ge=2, le=30, description="Requested video duration in seconds.")
    resolution: VideoResolution | None = Field(default=None)
    reference_images: list[str] = Field(
        default_factory=list,
        max_length=30,
        description=(
            "Optional first-frame or visual-reference images. Use attachment IDs returned by list_attachments, "
            "project-relative image paths, or an absolute local image path explicitly provided by the user."
        ),
    )

    @field_validator("prompt")
    @classmethod
    def normalize_prompt(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("A non-empty video prompt is required")
        return normalized

    @field_validator("reference_images")
    @classmethod
    def normalize_reference_images(cls, values: list[str]) -> list[str]:
        normalized = [value.strip() for value in values]
        if any(not value for value in normalized):
            raise ValueError("Reference image values must be non-empty")
        if len(set(normalized)) != len(normalized):
            raise ValueError("Reference images must not contain duplicates")
        return normalized


class VideoGenerationError(RuntimeError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class GeneratedVideo:
    content: bytes
    duration: int | None
    aspect_ratio: str | None
    resolution: str | None


def _validated_base_url(value: str, provider: str) -> str:
    base_url = value.strip().rstrip("/")
    parsed = urlsplit(base_url)
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.netloc
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
    ):
        raise VideoGenerationError("invalid_configuration", f"The {provider} video endpoint must be an absolute HTTP(S) URL.")
    return base_url


def google_video_endpoint(base_url: str) -> str:
    base = _validated_base_url(base_url, "Google")
    parsed = urlsplit(base)
    if parsed.path.rstrip("/").endswith("/v1beta/interactions"):
        return base
    return f"{base}/v1beta/interactions"


def google_video_request(
    *,
    model: str,
    prompt: str,
    aspect_ratio: str | None,
    duration: int | None,
    resolution: str | None,
    reference_images: tuple[ReferenceImage, ...] = (),
) -> dict[str, Any]:
    response_format: dict[str, Any] = {"type": "video"}
    if aspect_ratio:
        if aspect_ratio not in {"16:9", "9:16"}:
            raise VideoGenerationError("unsupported_parameter", "Google Gemini Omni video supports 16:9 and 9:16 aspect ratios.")
        response_format["aspect_ratio"] = aspect_ratio
    if duration is not None:
        if not 3 <= duration <= 15:
            raise VideoGenerationError("unsupported_parameter", "Google Gemini Omni video duration must be between 3 and 15 seconds.")
        response_format["duration"] = f"{duration}s"
    if resolution:
        response_format["resolution"] = resolution
    input_value: str | list[dict[str, str]] = prompt
    if reference_images:
        input_value = [{"type": "text", "text": prompt}]
        input_value.extend(
            {
                "type": "image",
                "data": base64.b64encode(image.content).decode("ascii"),
                "mime_type": image.media_type,
            }
            for image in reference_images
        )
    return {
        "model": model,
        "background": False,
        "store": False,
        "stream": False,
        "input": input_value,
        "response_format": response_format,
    }


def qianwen_video_endpoint(base_url: str) -> str:
    base = normalize_qianwen_cloud_api_base_url(_validated_base_url(base_url, "Qwen Cloud"))
    if base.endswith(QIANWEN_VIDEO_ENDPOINT_PATH):
        return base
    return f"{base}{QIANWEN_VIDEO_ENDPOINT_PATH.removeprefix('/api/v1')}"


def bytedance_video_endpoint(base_url: str) -> str:
    base = _validated_base_url(base_url, "ByteDance Ark")
    suffix = "/contents/generations/tasks"
    return base if base.endswith(suffix) else f"{base}{suffix}"


def _provider_error(response: httpx.Response, provider: str) -> str:
    try:
        payload = response.json()
    except ValueError:
        payload = None
    error = payload.get("error") if isinstance(payload, dict) else None
    if isinstance(error, dict):
        message = error.get("message") or error.get("msg")
    else:
        message = payload.get("message") if isinstance(payload, dict) else None
    if isinstance(message, str) and message.strip():
        return message.strip()[:500]
    return f"{provider} video generation failed with HTTP {response.status_code}."


def _safe_video_url(value: Any, provider: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise VideoGenerationError("invalid_response", f"{provider} returned no video URL.")
    parsed = urlsplit(value.strip())
    try:
        port = parsed.port
    except ValueError as exc:
        raise VideoGenerationError("invalid_response", f"{provider} returned an invalid video URL.") from exc
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.fragment
        or port not in {None, 443}
    ):
        raise VideoGenerationError("invalid_response", f"{provider} returned an unsafe video URL.")
    hostname = parsed.hostname.rstrip(".").casefold()
    trusted_suffixes = {
        "Qwen Cloud": ("aliyuncs.com",),
        "ByteDance Ark": ("volces.com", "byteimg.com"),
    }.get(provider, ())
    if not any(hostname == suffix or hostname.endswith(f".{suffix}") for suffix in trusted_suffixes):
        raise VideoGenerationError("invalid_response", f"{provider} returned a video URL outside its trusted download domains.")
    try:
        addresses = {
            ipaddress.ip_address(info[4][0])
            for info in socket.getaddrinfo(hostname, port or 443, type=socket.SOCK_STREAM)
        }
    except (OSError, ValueError) as exc:
        raise VideoGenerationError("invalid_response", f"{provider} video URL could not be resolved safely.") from exc
    if not addresses or any(not address.is_global for address in addresses):
        raise VideoGenerationError("invalid_response", f"{provider} video URL resolves to a non-public network address.")
    return value.strip()


def _raise_if_cancelled(cancel_event: Any) -> None:
    if cancel_event is not None and cancel_event.is_set():
        raise VideoGenerationError("generation_cancelled", "Video generation was canceled.")


def _decode_google_video(payload: Any, *, aspect_ratio: str | None, resolution: str | None) -> GeneratedVideo:
    if not isinstance(payload, dict):
        raise VideoGenerationError("invalid_response", "Google returned an invalid video response.")
    if payload.get("status") in {"failed", "error"}:
        error = payload.get("error")
        message = error.get("message") if isinstance(error, dict) else error
        raise VideoGenerationError("provider_error", str(message or "Google video generation failed.")[:500])
    steps = payload.get("steps")
    for step in steps if isinstance(steps, list) else ():
        if not isinstance(step, dict) or step.get("type") not in {"model_output", "output_video"}:
            continue
        content = step.get("content")
        for part in content if isinstance(content, list) else ():
            if not isinstance(part, dict) or part.get("type") != "video":
                continue
            data = part.get("data")
            if isinstance(data, str):
                try:
                    video_bytes = base64.b64decode(data, validate=True)
                except (ValueError, TypeError) as exc:
                    raise VideoGenerationError("invalid_response", "Google returned invalid video data.") from exc
                return GeneratedVideo(video_bytes, None, aspect_ratio, resolution)
    raise VideoGenerationError("no_video", "Google completed the request without returning a video.")


class _VideoProvider:
    def _download(self, client: httpx.Client, url: str, provider: str, metadata: dict[str, Any]) -> GeneratedVideo:
        safe_url = _safe_video_url(url, provider)
        content = bytearray()
        try:
            with client.stream("GET", safe_url, follow_redirects=False) as response:
                if response.is_error:
                    raise VideoGenerationError("video_download_failed", f"{provider} video URL could not be downloaded.")
                for chunk in response.iter_bytes(chunk_size=1024 * 1024):
                    if len(content) + len(chunk) > VIDEO_GENERATION_MAX_DOWNLOAD_BYTES:
                        raise VideoGenerationError("video_too_large", "The generated video exceeds the 500 MiB project file limit.")
                    content.extend(chunk)
        except httpx.TimeoutException as exc:
            raise VideoGenerationError("provider_timeout", f"Downloading the {provider} video timed out.") from exc
        except httpx.HTTPError as exc:
            raise VideoGenerationError("provider_unavailable", f"Could not download the {provider} video.") from exc
        return GeneratedVideo(
            bytes(content),
            _int_or_none(metadata.get("duration")),
            _str_or_none(metadata.get("ratio")),
            _str_or_none(metadata.get("resolution")),
        )

    def _poll_task(
        self,
        client: httpx.Client,
        *,
        url: str,
        headers: dict[str, str],
        provider: str,
        duration: int | None,
        aspect_ratio: str | None,
        resolution: str | None,
    ) -> GeneratedVideo:
        deadline = time.monotonic() + VIDEO_GENERATION_MAX_POLL_SECONDS
        while time.monotonic() < deadline:
            try:
                response = client.get(url, headers=headers)
            except httpx.TimeoutException as exc:
                raise VideoGenerationError("provider_timeout", f"Checking the {provider} video task timed out.") from exc
            except httpx.HTTPError as exc:
                raise VideoGenerationError("provider_unavailable", f"Could not check the {provider} video task.") from exc
            if response.is_error:
                raise VideoGenerationError("provider_error", _provider_error(response, provider))
            try:
                payload = response.json()
            except ValueError as exc:
                raise VideoGenerationError("invalid_response", f"{provider} returned an invalid task response.") from exc
            state, output, error = _task_parts(payload, provider)
            if state in {"succeeded", "success", "completed", "SUCCEEDED"}:
                video_url = _video_url(output, provider)
                return self._download(
                    client,
                    video_url,
                    provider,
                    {
                        "duration": output.get("duration") if isinstance(output, dict) else duration,
                        "ratio": output.get("ratio") if isinstance(output, dict) else aspect_ratio,
                        "resolution": output.get("resolution") if isinstance(output, dict) else resolution,
                    },
                )
            if state in {"failed", "error", "FAILED"}:
                message = error.get("message") if isinstance(error, dict) else error
                raise VideoGenerationError("provider_error", str(message or f"{provider} video generation failed.")[:500])
            if state in {"canceled", "cancelled", "CANCELED"}:
                raise VideoGenerationError("provider_canceled", f"The {provider} video task was canceled.")
            time.sleep(VIDEO_GENERATION_POLL_INTERVAL_SECONDS)
        raise VideoGenerationError("provider_timeout", f"{provider} video generation exceeded the 10-minute wait limit.")


def _int_or_none(value: Any) -> int | None:
    try:
        return int(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def _str_or_none(value: Any) -> str | None:
    return value.strip() if isinstance(value, str) and value.strip() else None


def _task_parts(payload: Any, provider: str) -> tuple[str, Any, Any]:
    if not isinstance(payload, dict):
        raise VideoGenerationError("invalid_response", f"{provider} returned an invalid task response.")
    if provider == "Qwen Cloud":
        output = payload.get("output") if isinstance(payload.get("output"), dict) else {}
        return str(output.get("task_status", "")), output, {"message": output.get("message") or output.get("code")}
    return str(payload.get("status", "")), payload, payload.get("error")


def _video_url(output: Any, provider: str) -> str:
    if provider == "Qwen Cloud":
        url = output.get("video_url") if isinstance(output, dict) else None
    else:
        content = output.get("content") if isinstance(output, dict) else None
        url = content.get("video_url") if isinstance(content, dict) else None
        url = url or (output.get("video_url") if isinstance(output, dict) else None)
    return _safe_video_url(url, provider)


class GoogleGeminiVideoProvider:
    def generate(self, *, profile: dict[str, Any], api_key: str, prompt: str, aspect_ratio: str | None, duration: int | None, resolution: str | None, reference_images: tuple[ReferenceImage, ...] = (), cancel_event: Any = None) -> GeneratedVideo:
        _raise_if_cancelled(cancel_event)
        endpoint = google_video_endpoint(profile["base_url"])
        request_body = google_video_request(
            model=profile["model"],
            prompt=prompt,
            aspect_ratio=aspect_ratio,
            duration=duration,
            resolution=resolution,
            reference_images=reference_images,
        )
        try:
            with model_http_client(
                profile.get("transport_mode", TransportMode.SYSTEM.value),
                profile.get("proxy_url", ""),
                timeout=httpx.Timeout(VIDEO_GENERATION_TIMEOUT_SECONDS, connect=20.0),
            ) as client:
                response = client.post(
                    endpoint,
                    headers={"x-goog-api-key": api_key, "Content-Type": "application/json"},
                    json=request_body,
                )
        except httpx.TimeoutException as exc:
            raise VideoGenerationError("provider_timeout", "Google video generation timed out.") from exc
        except httpx.HTTPError as exc:
            raise VideoGenerationError("provider_unavailable", "Could not connect to the Google video endpoint.") from exc
        if response.is_error:
            raise VideoGenerationError("provider_error", _provider_error(response, "Google"))
        try:
            return _decode_google_video(
                response.json(), aspect_ratio=aspect_ratio, resolution=resolution,
            )
        except ValueError as exc:
            raise VideoGenerationError("invalid_response", "Google returned an invalid video response.") from exc


class QianwenCloudVideoProvider(_VideoProvider):
    def generate(self, *, profile: dict[str, Any], api_key: str, prompt: str, aspect_ratio: str | None, duration: int | None, resolution: str | None, reference_images: tuple[ReferenceImage, ...] = (), cancel_event: Any = None) -> GeneratedVideo:
        _raise_if_cancelled(cancel_event)
        endpoint = qianwen_video_endpoint(profile["base_url"])
        parameters: dict[str, Any] = {}
        if aspect_ratio:
            parameters["ratio"] = aspect_ratio
        if duration is not None:
            parameters["duration"] = duration
        if resolution:
            parameters["resolution"] = resolution.upper()
        request_input: dict[str, Any] = {"prompt": prompt}
        if reference_images:
            if len(reference_images) > 1:
                raise VideoGenerationError("unsupported_parameter", "Qwen Cloud Wan video accepts one reference image per request.")
            image = reference_images[0]
            request_input["img_url"] = f"data:{image.media_type};base64,{base64.b64encode(image.content).decode('ascii')}"
        request_body: dict[str, Any] = {"model": profile["model"], "input": request_input}
        if parameters:
            request_body["parameters"] = parameters
        provider = "Qwen Cloud"
        headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json", "X-DashScope-Async": "enable"}
        try:
            with model_http_client(
                profile.get("transport_mode", TransportMode.DIRECT.value),
                profile.get("proxy_url", ""),
                timeout=httpx.Timeout(60.0, connect=15.0),
            ) as client:
                response = client.post(endpoint, headers=headers, json=request_body)
                if response.is_error:
                    raise VideoGenerationError("provider_error", _provider_error(response, provider))
                try:
                    payload = response.json()
                except ValueError as exc:
                    raise VideoGenerationError("invalid_response", "Qwen Cloud returned an invalid task response.") from exc
                output = payload.get("output") if isinstance(payload, dict) else None
                task_id = output.get("task_id") if isinstance(output, dict) else None
                if not isinstance(task_id, str) or not task_id:
                    raise VideoGenerationError("invalid_response", "Qwen Cloud returned no video task ID.")
                parsed = urlsplit(endpoint)
                task_url = f"{parsed.scheme}://{parsed.netloc}/api/v1/tasks/{quote(task_id, safe='')}"
                return self._poll_task(
                    client,
                    url=task_url,
                    headers={"Authorization": f"Bearer {api_key}"},
                    provider=provider,
                    duration=duration,
                    aspect_ratio=aspect_ratio,
                    resolution=resolution,
                )
        except VideoGenerationError:
            raise
        except httpx.TimeoutException as exc:
            raise VideoGenerationError("provider_timeout", "Qwen Cloud video generation timed out.") from exc
        except httpx.HTTPError as exc:
            raise VideoGenerationError("provider_unavailable", "Could not connect to Qwen Cloud video generation.") from exc


class ByteDanceArkVideoProvider(_VideoProvider):
    def generate(self, *, profile: dict[str, Any], api_key: str, prompt: str, aspect_ratio: str | None, duration: int | None, resolution: str | None, reference_images: tuple[ReferenceImage, ...] = (), cancel_event: Any = None) -> GeneratedVideo:
        _raise_if_cancelled(cancel_event)
        if duration is not None and not 4 <= duration <= 30:
            raise VideoGenerationError("unsupported_parameter", "Seedance video duration must be between 4 and 30 seconds.")
        if aspect_ratio and aspect_ratio not in {"16:9", "9:16", "1:1", "adaptive"}:
            raise VideoGenerationError("unsupported_parameter", "Seedance does not support this aspect ratio.")
        if "flash" in str(profile["model"]).casefold() and resolution and resolution.lower() not in {"480p", "720p"}:
            raise VideoGenerationError("unsupported_parameter", "Seedance 2.5 Flash supports 480p and 720p resolution only.")
        endpoint = bytedance_video_endpoint(profile["base_url"])
        text = prompt
        content = [{"type": "text", "text": text}]
        content.extend(
            {
                "type": "image_url",
                "image_url": {
                    "url": f"data:{image.media_type};base64,{base64.b64encode(image.content).decode('ascii')}"
                },
            }
            for image in reference_images
        )
        request_body: dict[str, Any] = {
            "model": profile["model"],
            "content": content,
            "output_format": "mp4",
            "watermark": False,
        }
        if aspect_ratio:
            request_body["ratio"] = aspect_ratio
        if duration is not None:
            request_body["duration"] = duration
        if resolution:
            request_body["resolution"] = resolution.lower()
        request_body["generate_audio"] = True
        provider = "ByteDance Ark"
        headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}
        try:
            with model_http_client(
                profile.get("transport_mode", TransportMode.DIRECT.value),
                profile.get("proxy_url", ""),
                timeout=httpx.Timeout(60.0, connect=15.0),
            ) as client:
                response = client.post(endpoint, headers=headers, json=request_body)
                if response.is_error:
                    raise VideoGenerationError("provider_error", _provider_error(response, provider))
                try:
                    payload = response.json()
                except ValueError as exc:
                    raise VideoGenerationError("invalid_response", "Ark returned an invalid task response.") from exc
                task_id = payload.get("id") if isinstance(payload, dict) else None
                if not isinstance(task_id, str) or not task_id:
                    raise VideoGenerationError("invalid_response", "Ark returned no video task ID.")
                task_url = f"{endpoint}/{quote(task_id, safe='')}"
                return self._poll_task(
                    client,
                    url=task_url,
                    headers=headers,
                    provider=provider,
                    duration=duration,
                    aspect_ratio=aspect_ratio,
                    resolution=resolution,
                )
        except VideoGenerationError:
            raise
        except httpx.TimeoutException as exc:
            raise VideoGenerationError("provider_timeout", "Ark video generation timed out.") from exc
        except httpx.HTTPError as exc:
            raise VideoGenerationError("provider_unavailable", "Could not connect to Ark video generation.") from exc


def _write_generated_video(project_root: Path, generated: GeneratedVideo) -> str:
    if len(generated.content) < 12 or b"ftyp" not in generated.content[:32]:
        raise VideoGenerationError("invalid_video", "The provider returned data that is not a valid MP4 video.")
    if len(generated.content) > VIDEO_GENERATION_MAX_DOWNLOAD_BYTES:
        raise VideoGenerationError("video_too_large", "The generated video exceeds the 500 MiB project file limit.")
    project_root = project_root.resolve()
    output_dir = (project_root / "generated" / "videos").resolve()
    if not output_dir.is_relative_to(project_root):
        raise VideoGenerationError("invalid_project", "The video output directory is outside the current project.")
    output_dir.mkdir(parents=True, exist_ok=True)
    file_name = f"video-{uuid.uuid4().hex}.mp4"
    output_path = output_dir / file_name
    temporary_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile("wb", dir=output_dir, delete=False) as temp_file:
            temporary_path = Path(temp_file.name)
            temp_file.write(generated.content)
        validate_audio_video(temporary_path, file_name)
        temporary_path.replace(output_path)
    except InvalidFile as exc:
        if temporary_path is not None:
            try:
                temporary_path.unlink(missing_ok=True)
            except OSError:
                pass
        raise VideoGenerationError("invalid_video", f"The provider returned an unreadable MP4 video: {exc}") from exc
    except OSError as exc:
        if temporary_path is not None:
            try:
                temporary_path.unlink(missing_ok=True)
            except OSError:
                pass
        raise VideoGenerationError("file_write_failed", "The generated video could not be saved in the project.") from exc
    return (Path("generated") / "videos" / file_name).as_posix()


def _probe_generated_video_duration_seconds(content: bytes) -> int | None:
    temporary_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile("wb", suffix=".mp4", delete=False) as temp_file:
            temporary_path = Path(temp_file.name)
            temp_file.write(content)
        duration_ms = media_duration_milliseconds(temporary_path)
        return max((duration_ms + 999) // 1000, 1)
    except (InvalidFile, OSError, ValueError):
        return None
    finally:
        if temporary_path is not None:
            try:
                temporary_path.unlink(missing_ok=True)
            except OSError:
                pass


def create_video_generation_tool_bundle(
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

    providers = {
        "google": GoogleGeminiVideoProvider(),
        "qianwen_cloud": QianwenCloudVideoProvider(),
        "bytedance": ByteDanceArkVideoProvider(),
    }

    def list_video_generation_profiles() -> dict[str, Any]:
        try:
            profiles = store.video_generation_profiles()
        except KeyError:
            profiles = []
        safe_profiles = [
            {
                "id": str(item.get("id", "")),
                "provider": str(item.get("provider", "")),
                "name": str(item.get("name", "")),
                "endpoint": _video_profile_endpoint_for_tool(item.get("base_url")),
                "model": str(item.get("model", "")),
                "model_ids": [str(model_id) for model_id in item.get("model_ids", [])],
                "is_active": bool(item.get("is_active")),
            }
            for item in profiles
        ]
        active_profile = next((item for item in safe_profiles if item["is_active"]), None)
        return {"active_profile": active_profile, "profiles": safe_profiles}

    def generate_video(
        prompt: str,
        model: str | None = None,
        aspect_ratio: str | None = None,
        duration: int | None = None,
        resolution: str | None = None,
        reference_images: list[str] | None = None,
    ) -> dict[str, Any]:
        _raise_if_cancelled(cancel_event)
        if web_runtime and billing_meter is None:
            return {
                "ok": False,
                "error": {
                    "code": "billing_context_missing",
                    "message": "Web video generation requires an account billing context.",
                },
            }
        try:
            profiles = store.video_generation_profiles()
        except KeyError:
            profiles = []
        selector = model.strip().casefold() if model and model.strip() else ""
        if selector:
            matched = [
                item for item in profiles
                if selector in {
                    str(item.get("id", "")).casefold(),
                    str(item.get("name", "")).casefold(),
                    *(str(model_id).casefold() for model_id in item.get("model_ids", [])),
                }
            ]
            if not matched:
                provider_aliases = {
                    "google": {"google", "gemini"},
                    "qianwen_cloud": {"qwen", "qianwen", "千问", "千问云", "wan"},
                    "bytedance": {"bytedance", "volcengine", "seedance", "火山", "火山引擎"},
                }
                matched = [
                    item for item in profiles
                    if selector in provider_aliases.get(str(item.get("provider", "")), set())
                ]
            profile = matched[0] if len(matched) == 1 else None
            if len(matched) > 1:
                return {"ok": False, "error": {"code": "ambiguous_model", "message": "More than one video profile matches this selector. Use a profile ID or model ID."}}
            if profile:
                selected_model = next(
                    (value for value in profile.get("model_ids", []) if str(value).casefold() == selector),
                    None,
                )
                if selected_model is not None:
                    profile = {**profile, "model": selected_model}
        else:
            profile = next((item for item in profiles if item.get("is_active")), None)
        if profile is None:
            return {"ok": False, "error": {"code": "configuration_required", "message": "Configure and activate a video-generation profile in Settings, or pass a configured model ID."}}
        api_key_env = str(profile.get("api_key_env") or "")
        api_key = os.environ.get(api_key_env, "").strip()
        if not api_key:
            return {"ok": False, "error": {"code": "api_key_required", "message": "Configure this video profile's API key in Settings."}}
        effective_duration = duration
        if (web_runtime or billing_meter is not None) and effective_duration is None:
            effective_duration = 5
        reservation = None
        if billing_meter is not None:
            try:
                reservation = billing_meter.reserve_native(
                    "video_generation",
                    effective_duration or 0,
                    provider=profile["provider"],
                    model=profile["model"],
                )
            except Exception as exc:
                return {"ok": False, "error": {"code": "billing_preflight_failed", "message": str(exc)}}
        try:
            provider = providers[profile["provider"]]
            resolved_reference_images = _resolve_reference_images(
                reference_images or [],
                project_root=Path(project.canonical_path),
                attachments=attachments or (),
                attachment_service=attachment_service,
                allow_external_absolute_paths=not web_runtime,
            )
            image_limit = 14 if profile["provider"] == "google" else 1
            if profile["provider"] == "bytedance":
                image_limit = 10 if "flash" in str(profile.get("model", "")).casefold() else 30
            if len(resolved_reference_images) > image_limit:
                raise VideoGenerationError(
                    "unsupported_parameter",
                    f"This {profile['provider']} video model accepts up to {image_limit} reference image(s).",
                )
            arguments = {
                "profile": profile,
                "api_key": api_key,
                "prompt": prompt,
                "aspect_ratio": aspect_ratio,
                "duration": effective_duration,
                "resolution": resolution,
                "reference_images": resolved_reference_images,
                "cancel_event": cancel_event,
            }
            generated = provider.generate(**arguments)
            settled_duration = (
                generated.duration
                or _probe_generated_video_duration_seconds(generated.content)
                or effective_duration
            )
            canceled_after_submission = cancel_event is not None and cancel_event.is_set()
            path = None if canceled_after_submission else _write_generated_video(Path(project.canonical_path), generated)
            if billing_meter is not None and reservation is not None:
                settlement_error = None
                try:
                    settled = billing_meter.settle_native(
                        reservation,
                        settled_duration or 0,
                        note="视频生成用量",
                    )
                except Exception as exc:
                    settled = False
                    settlement_error = str(exc)
                if not settled:
                    try:
                        billing_meter.release(reservation)
                    except Exception:
                        pass
                    try:
                        if path is not None:
                            (Path(project.canonical_path).resolve() / path).unlink(missing_ok=True)
                    except OSError:
                        pass
                    reservation = None
                    return {
                        "ok": False,
                        "error": {
                            "code": "billing_settlement_failed",
                            "message": settlement_error or "The video usage reservation was no longer available for settlement.",
                        },
                    }
                reservation = None
            if cancel_event is not None and cancel_event.is_set():
                if path is not None:
                    try:
                        (Path(project.canonical_path).resolve() / path).unlink(missing_ok=True)
                    except OSError:
                        pass
                return {
                    "ok": False,
                    "error": {
                        "code": "generation_cancelled",
                        "message": "The provider task completed after cancellation. The output was discarded.",
                    },
                }
        except ImageGenerationError as exc:
            if reservation is not None:
                try:
                    billing_meter.release(reservation)
                except Exception:
                    pass
            return {"ok": False, "error": {"code": exc.code, "message": str(exc)}}
        except VideoGenerationError as exc:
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
        return {
            "ok": True,
            "provider": profile["provider"],
            "profile_id": profile["id"],
            "model": profile["model"],
            "path": path,
            "media_type": "video/mp4",
            "duration": settled_duration,
            "aspect_ratio": generated.aspect_ratio,
            "resolution": generated.resolution,
        }

    tool = StructuredTool.from_function(
        func=generate_video,
        name=VIDEO_GENERATION_TOOL_NAME,
        args_schema=VideoGenerationInput,
        description="Generate one video from a text prompt and optional reference images, then save it in the current project. Uses the active video profile by default. A configured model ID selects that exact model, while a provider alias such as Qwen selects that profile's configured model even when it is inactive. Web generation defaults to 5 seconds when the user does not specify a duration so usage can be reserved and billed by the second.",
    )
    profiles_tool = StructuredTool.from_function(
        func=list_video_generation_profiles,
        name=VIDEO_GENERATION_PROFILES_TOOL_NAME,
        description=(
            "Read configured video-generation profiles without generating a video. Returns each provider, endpoint URL, "
            "endpoint name, selected model, available model IDs, and which profile is active. Does not return API keys "
            "or other credentials. For a simple question about the default endpoint, answer with only the active provider, "
            "endpoint name, and selected model. Use the complete profiles list only when the user asks to compare or list configurations."
        ),
    )
    return ToolBundle.combine(
        ToolBundle.from_tools([tool], source=BUILTIN_TOOL_SOURCE, requires_approval=True),
        ToolBundle.from_tools([profiles_tool], source=BUILTIN_TOOL_SOURCE, requires_approval=False),
    )


__all__ = [
    "VIDEO_GENERATION_CAPABILITY",
    "VIDEO_GENERATION_TOOL_NAME",
    "VIDEO_GENERATION_PROFILES_TOOL_NAME",
    "VIDEO_GENERATION_MAX_PROMPT_CHARS",
    "GOOGLE_VIDEO_PROFILE_ID",
    "GOOGLE_VIDEO_API_KEY_ENV",
    "GOOGLE_VIDEO_DEFAULT_BASE_URL",
    "GOOGLE_VIDEO_DEFAULT_MODEL",
    "GOOGLE_VIDEO_DEFAULT_MODELS",
    "QIANWEN_VIDEO_PROFILE_ID",
    "QIANWEN_VIDEO_DEFAULT_BASE_URL",
    "QIANWEN_VIDEO_DEFAULT_MODEL",
    "QIANWEN_VIDEO_DEFAULT_MODELS",
    "BYTEDANCE_VIDEO_PROFILE_ID",
    "BYTEDANCE_VIDEO_DEFAULT_BASE_URL",
    "BYTEDANCE_VIDEO_DEFAULT_MODEL",
    "BYTEDANCE_VIDEO_DEFAULT_MODELS",
    "VideoGenerationInput",
    "VideoGenerationError",
    "google_video_endpoint",
    "google_video_request",
    "qianwen_video_endpoint",
    "bytedance_video_endpoint",
    "create_video_generation_tool_bundle",
]
