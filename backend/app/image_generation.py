from __future__ import annotations

import base64
import os
import tempfile
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal
from urllib.parse import quote, urlsplit

import httpx
from langchain_core.tools import StructuredTool
from pydantic import BaseModel, ConfigDict, Field, field_validator

from .attachments.image_validation import InvalidImage, normalize_image
from .model_catalog import model_http_client
from .models import TransportMode
from .tooling import BUILTIN_TOOL_SOURCE, ToolBundle


IMAGE_GENERATION_CAPABILITY = "builtin:image-generation"
IMAGE_GENERATION_TOOL_NAME = "generate_image"
GOOGLE_IMAGE_PROFILE_ID = "image-google"
GOOGLE_IMAGE_API_KEY_ENV = "HYPERAGENT_GOOGLE_IMAGE_API_KEY"
GOOGLE_IMAGE_DEFAULT_BASE_URL = "https://generativelanguage.googleapis.com"
GOOGLE_IMAGE_DEFAULT_MODEL = "gemini-3-pro-image-preview"
GOOGLE_IMAGE_TIMEOUT_SECONDS = 180.0
IMAGE_GENERATION_MAX_PROMPT_CHARS = 4_000
ImageAspectRatio = Literal["1:1", "2:3", "3:2", "3:4", "4:3", "9:16", "16:9", "21:9"]


class ImageGenerationInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    prompt: str = Field(min_length=1, max_length=IMAGE_GENERATION_MAX_PROMPT_CHARS)
    aspect_ratio: ImageAspectRatio | None = Field(
        default=None,
        description="Optional standard ratio, supported values include 1:1, 16:9, 9:16, 4:3, 3:4, 3:2, 2:3, and 21:9.",
    )

    @field_validator("prompt")
    @classmethod
    def normalize_prompt(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("A non-empty image prompt is required")
        return normalized


class ImageGenerationError(RuntimeError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class GeneratedImage:
    content: bytes
    media_type: str
    width: int
    height: int


def google_image_endpoint(base_url: str, model: str) -> str:
    normalized = base_url.strip().rstrip("/")
    parsed = urlsplit(normalized)
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.netloc
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
    ):
        raise ValueError("Google image endpoint must be an absolute HTTP(S) URL")
    path = parsed.path.rstrip("/")
    if not path.endswith("/v1beta"):
        path += "/v1beta"
    return f"{parsed.scheme}://{parsed.netloc}{path}/models/{quote(model, safe='-_.')}:generateContent"


def google_image_request(prompt: str, aspect_ratio: str | None) -> dict[str, Any]:
    image_config = {"aspectRatio": aspect_ratio} if aspect_ratio else {}
    generation_config: dict[str, Any] = {"responseModalities": ["IMAGE"]}
    if image_config:
        generation_config["imageConfig"] = image_config
    return {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": generation_config,
    }


def extract_google_image(payload: Any) -> tuple[bytes, str]:
    candidates = payload.get("candidates") if isinstance(payload, dict) else None
    if not isinstance(candidates, list):
        raise ImageGenerationError("invalid_response", "Google returned no image candidates.")
    for candidate in candidates:
        content = candidate.get("content") if isinstance(candidate, dict) else None
        parts = content.get("parts") if isinstance(content, dict) else None
        if not isinstance(parts, list):
            continue
        for part in parts:
            inline_data = part.get("inlineData", part.get("inline_data")) if isinstance(part, dict) else None
            if not isinstance(inline_data, dict):
                continue
            data = inline_data.get("data")
            media_type = inline_data.get("mimeType", inline_data.get("mime_type", "image/png"))
            if not isinstance(data, str) or not isinstance(media_type, str):
                continue
            try:
                image_bytes = base64.b64decode(data, validate=True)
            except (ValueError, TypeError) as exc:
                raise ImageGenerationError("invalid_response", "Google returned invalid image data.") from exc
            return image_bytes, media_type
    raise ImageGenerationError("no_image", "Google completed the request without returning an image.")


def _google_error_message(response: httpx.Response) -> str:
    try:
        payload = response.json()
    except ValueError:
        payload = None
    error = payload.get("error") if isinstance(payload, dict) else None
    message = error.get("message") if isinstance(error, dict) else None
    if isinstance(message, str) and message.strip():
        return message.strip()[:500]
    return f"Google image generation failed with HTTP {response.status_code}."


class GoogleImageGenerationProvider:
    def generate(
        self,
        *,
        profile: dict[str, Any],
        api_key: str,
        prompt: str,
        aspect_ratio: str | None,
    ) -> GeneratedImage:
        endpoint = google_image_endpoint(profile["base_url"], profile["model"])
        request_body = google_image_request(prompt, aspect_ratio)
        try:
            with model_http_client(
                profile.get("transport_mode", TransportMode.SYSTEM.value),
                profile.get("proxy_url", ""),
                timeout=httpx.Timeout(GOOGLE_IMAGE_TIMEOUT_SECONDS, connect=15.0),
            ) as client:
                response = client.post(
                    endpoint,
                    headers={"x-goog-api-key": api_key, "Content-Type": "application/json"},
                    json=request_body,
                )
        except httpx.TimeoutException as exc:
            raise ImageGenerationError("provider_timeout", "Google image generation timed out.") from exc
        except httpx.HTTPError as exc:
            raise ImageGenerationError("provider_unavailable", "Could not connect to the Google image endpoint.") from exc

        if response.is_error:
            raise ImageGenerationError("provider_error", _google_error_message(response))
        try:
            payload = response.json()
        except ValueError as exc:
            raise ImageGenerationError("invalid_response", "Google returned an invalid JSON response.") from exc
        image_bytes, response_media_type = extract_google_image(payload)
        try:
            normalized = normalize_image(image_bytes)
        except InvalidImage as exc:
            raise ImageGenerationError("invalid_image", "Google returned an image that could not be validated.") from exc
        response_media_type = response_media_type.strip().lower().split(";", 1)[0]
        compatible_types = {normalized.media_type}
        if normalized.media_type == "image/jpeg":
            compatible_types.add("image/jpg")
        if response_media_type not in compatible_types:
            raise ImageGenerationError("invalid_response", "Google image metadata did not match its image data.")
        return GeneratedImage(
            content=normalized.content,
            media_type=normalized.media_type,
            width=normalized.width,
            height=normalized.height,
        )


def _write_generated_image(project_root: Path, image: GeneratedImage) -> str:
    try:
        normalized = normalize_image(image.content)
    except InvalidImage as exc:
        raise ImageGenerationError("invalid_image", "The generated image could not be validated before saving.") from exc
    root = project_root.resolve()
    output_dir = root / "generated" / "images"
    output_dir.mkdir(parents=True, exist_ok=True)
    resolved_output_dir = output_dir.resolve()
    try:
        relative_dir = resolved_output_dir.relative_to(root)
    except ValueError as exc:
        raise ImageGenerationError("unsafe_output_path", "The generated-image directory must stay inside the project.") from exc

    file_name = f"image-{uuid.uuid4().hex}{normalized.extension}"
    output_path = resolved_output_dir / file_name
    temporary_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile("wb", dir=resolved_output_dir, delete=False) as temp_file:
            temporary_path = Path(temp_file.name)
            temp_file.write(normalized.content)
        temporary_path.replace(output_path)
    except OSError as exc:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)
        raise ImageGenerationError("file_write_failed", "The generated image could not be saved in the project.") from exc
    return (relative_dir / file_name).as_posix()


def create_image_generation_tool_bundle(
    *,
    store,
    project: Any = None,
    provider: GoogleImageGenerationProvider | None = None,
    **_kwargs: Any,
) -> ToolBundle:
    if project is None:
        return ToolBundle.from_tools((), source=BUILTIN_TOOL_SOURCE, requires_approval=True)
    image_provider = provider or GoogleImageGenerationProvider()

    def generate_image(prompt: str, aspect_ratio: str | None = None) -> dict[str, Any]:
        try:
            profile = store.active_image_generation_profile()
        except KeyError:
            profile = None
        if profile is None:
            return {
                "ok": False,
                "error": {
                    "code": "configuration_required",
                    "message": "Configure and activate a Google image-generation profile in Settings.",
                },
            }
        if profile.get("provider") != "google":
            return {
                "ok": False,
                "error": {
                    "code": "unsupported_provider",
                    "message": "The active image-generation provider is not supported yet.",
                },
            }
        api_key = os.environ.get(str(profile.get("api_key_env") or GOOGLE_IMAGE_API_KEY_ENV), "").strip()
        if not api_key:
            return {
                "ok": False,
                "error": {
                    "code": "api_key_required",
                    "message": "Configure the Google image-generation API key in Settings.",
                },
            }
        try:
            generated = image_provider.generate(
                profile=profile,
                api_key=api_key,
                prompt=prompt,
                aspect_ratio=aspect_ratio,
            )
            path = _write_generated_image(Path(project.canonical_path), generated)
        except ImageGenerationError as exc:
            return {
                "ok": False,
                "error": {"code": exc.code, "message": str(exc)},
            }
        return {
            "ok": True,
            "provider": "google",
            "model": profile["model"],
            "path": path,
            "media_type": generated.media_type,
            "width": generated.width,
            "height": generated.height,
        }

    tool = StructuredTool.from_function(
        func=generate_image,
        name=IMAGE_GENERATION_TOOL_NAME,
        args_schema=ImageGenerationInput,
        description="Generate one image from a text prompt using the active image-generation model and save it in the current project.",
    )
    return ToolBundle.from_tools(
        [tool],
        source=BUILTIN_TOOL_SOURCE,
        requires_approval=True,
    )


__all__ = [
    "GOOGLE_IMAGE_API_KEY_ENV",
    "GOOGLE_IMAGE_DEFAULT_BASE_URL",
    "GOOGLE_IMAGE_DEFAULT_MODEL",
    "GOOGLE_IMAGE_PROFILE_ID",
    "IMAGE_GENERATION_CAPABILITY",
    "IMAGE_GENERATION_TOOL_NAME",
    "ImageGenerationError",
    "create_image_generation_tool_bundle",
    "extract_google_image",
    "google_image_endpoint",
    "google_image_request",
]
