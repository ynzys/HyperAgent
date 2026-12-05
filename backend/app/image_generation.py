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

from .attachments.image_validation import MAX_IMAGE_BYTES, InvalidImage, normalize_image
from .model_catalog import model_http_client
from .models import TransportMode
from .tooling import BUILTIN_TOOL_SOURCE, ToolBundle


IMAGE_GENERATION_CAPABILITY = "builtin:image-generation"
IMAGE_GENERATION_TOOL_NAME = "generate_image"
GOOGLE_IMAGE_PROFILE_ID = "image-google"
GOOGLE_IMAGE_API_KEY_ENV = "HYPERAGENT_GOOGLE_IMAGE_API_KEY"
GOOGLE_IMAGE_DEFAULT_BASE_URL = "https://generativelanguage.googleapis.com"
GOOGLE_IMAGE_DEFAULT_MODEL = "gemini-nano-banana-2.1"
GOOGLE_IMAGE_LEGACY_DEFAULT_MODEL = "gemini-3-pro-image-preview"
GOOGLE_IMAGE_DEFAULT_MODELS = (GOOGLE_IMAGE_DEFAULT_MODEL,)
GOOGLE_IMAGE_TIMEOUT_SECONDS = 180.0
QIANWEN_IMAGE_DEFAULT_BASE_URL = "https://cn-beijing.maas.qianwenaiapi.com"
QIANWEN_IMAGE_LEGACY_BASE_URL = "https://maas.qianwenaiapi.com/compatible-mode/v1"
QIANWEN_IMAGE_ENDPOINT_PATH = "/api/v1/services/aigc/multimodal-generation/generation"
QIANWEN_IMAGE_DEFAULT_MODEL = "qwen-image-3.0-pro"
QIANWEN_IMAGE_LEGACY_DEFAULT_MODEL = "qwen-image-2.0-pro"
QIANWEN_IMAGE_DEFAULT_MODELS = (
    "qwen-image-3.0",
    QIANWEN_IMAGE_DEFAULT_MODEL,
)
BYTEDANCE_IMAGE_DEFAULT_BASE_URL = "https://ark.cn-beijing.volces.com/api/v3"
BYTEDANCE_IMAGE_DEFAULT_MODEL = "doubao-seedream-5-5-261028"
BYTEDANCE_IMAGE_DEFAULT_MODELS = (
    "doubao-seedream-5-5-261028",
    "doubao-seedream-5-0-pro-260628",
    "doubao-seedream-5-0-260128",
    "doubao-seedream-5-0-flash-260915",
)
IMAGE_GENERATION_MAX_PROMPT_CHARS = 4_000
ImageAspectRatio = Literal["1:1", "2:3", "3:2", "3:4", "4:3", "9:16", "16:9", "21:9"]


class ImageGenerationInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    prompt: str = Field(min_length=1, max_length=IMAGE_GENERATION_MAX_PROMPT_CHARS)
    aspect_ratio: ImageAspectRatio | None = Field(
        default=None,
        description="Optional standard ratio, supported values include 1:1, 16:9, 9:16, 4:3, 3:4, 3:2, 2:3, and 21:9.",
    )
    model: str | None = Field(default=None, max_length=512, description="Optional image selector. Use a configured profile ID or name, or a model ID in that profile's model list. Leave empty to use the active profile and its selected default model.")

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


def image_api_key_env(profile_id: str) -> str:
    if profile_id == GOOGLE_IMAGE_PROFILE_ID:
        return GOOGLE_IMAGE_API_KEY_ENV
    safe_id = "".join(char if char.isalnum() else "_" for char in profile_id).strip("_").upper()
    return f"HYPERAGENT_IMAGE_PROFILE_{safe_id}_API_KEY"


def _openai_image_endpoint(base_url: str) -> str:
    normalized = base_url.strip().rstrip("/")
    parsed = urlsplit(normalized)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc or parsed.username is not None or parsed.password is not None or parsed.query or parsed.fragment:
        raise ValueError("Image endpoint must be an absolute HTTP(S) URL")
    return normalized if parsed.path.endswith("/images/generations") else f"{normalized}/images/generations"


def extract_openai_image(payload: Any) -> tuple[bytes | str, str]:
    items = payload.get("data") if isinstance(payload, dict) else None
    if isinstance(items, list):
        for item in items:
            if not isinstance(item, dict):
                continue
            encoded = item.get("b64_json")
            if isinstance(encoded, str):
                try:
                    return base64.b64decode(encoded, validate=True), "image/png"
                except (ValueError, TypeError) as exc:
                    raise ImageGenerationError("invalid_response", "Provider returned invalid image data.") from exc
            url = item.get("url")
            if isinstance(url, str) and url.strip():
                return url.strip(), "image/png"
    raise ImageGenerationError("no_image", "Provider completed the request without returning an image.")


def _validated_provider_image_url(value: str) -> str:
    parsed = urlsplit(value)
    if parsed.scheme != "https" or not parsed.hostname or parsed.username is not None or parsed.password is not None:
        raise ImageGenerationError("invalid_response", "Provider returned an unsafe image URL.")
    return value


def qianwen_image_endpoint(base_url: str) -> str:
    base = base_url.rstrip("/")
    if base.endswith(QIANWEN_IMAGE_ENDPOINT_PATH):
        return base
    for suffix in ("/compatible-mode/v1/images/generations", "/compatible-mode/v1", "/api/v1"):
        if base.endswith(suffix):
            base = base.removesuffix(suffix)
            break
    parsed = urlsplit(base)
    if parsed.hostname == "maas.qianwenaiapi.com":
        base = f"{parsed.scheme}://cn-beijing.maas.qianwenaiapi.com"
    return base + QIANWEN_IMAGE_ENDPOINT_PATH


def _extract_qianwen_image_url(payload: dict[str, Any]) -> str:
    output = payload.get("output")
    choices = output.get("choices") if isinstance(output, dict) else None
    for choice in choices if isinstance(choices, list) else ():
        message = choice.get("message") if isinstance(choice, dict) else None
        parts = message.get("content") if isinstance(message, dict) else None
        for part in parts if isinstance(parts, list) else ():
            url = part.get("image") if isinstance(part, dict) else None
            if isinstance(url, str) and url.strip():
                return _validated_provider_image_url(url.strip())
    raise ImageGenerationError("no_image", "Qwen Cloud completed the request without returning an image.")


class QianwenImageGenerationProvider:
    def generate(self, *, profile: dict[str, Any], api_key: str, prompt: str, aspect_ratio: str | None) -> GeneratedImage:
        parameters: dict[str, Any] = {"n": 1, "response_format": "url"}
        if aspect_ratio:
            width, height = map(int, aspect_ratio.split(":"))
            scale = 2048 // max(width, height)
            parameters["size"] = f"{width * scale}*{height * scale}"
        request_body = {
            "model": profile["model"],
            "input": {"messages": [{"role": "user", "content": [{"text": prompt}]}]},
            "parameters": parameters,
        }
        try:
            with model_http_client(
                profile.get("transport_mode", TransportMode.DIRECT.value),
                profile.get("proxy_url", ""),
                timeout=httpx.Timeout(GOOGLE_IMAGE_TIMEOUT_SECONDS, connect=15.0),
            ) as client:
                response = client.post(
                    qianwen_image_endpoint(profile["base_url"]),
                    headers={"Authorization": f"Bearer {api_key}"},
                    json=request_body,
                )
                try:
                    payload = response.json()
                except ValueError:
                    payload = None
                if response.is_error or (isinstance(payload, dict) and payload.get("code")):
                    message = payload.get("message") if isinstance(payload, dict) else None
                    detail = message.strip()[:500] if isinstance(message, str) and message.strip() else (
                        f"Qwen Cloud image generation failed with HTTP {response.status_code}."
                    )
                    raise ImageGenerationError("provider_error", detail)
                if not isinstance(payload, dict):
                    raise ImageGenerationError("invalid_response", "Qwen Cloud returned an invalid JSON response.")
                image_url = _extract_qianwen_image_url(payload)
                image_bytes = bytearray()
                with client.stream("GET", image_url, follow_redirects=False) as image_response:
                    if not image_response.is_success:
                        raise ImageGenerationError("image_download_failed", "Qwen Cloud image URL could not be downloaded.")
                    for chunk in image_response.iter_bytes(chunk_size=65536):
                        if len(image_bytes) + len(chunk) > MAX_IMAGE_BYTES:
                            raise ImageGenerationError("invalid_image", "Qwen Cloud returned an image larger than 20 MiB.")
                        image_bytes.extend(chunk)
        except httpx.TimeoutException as exc:
            raise ImageGenerationError("provider_timeout", "Qwen Cloud image generation timed out.") from exc
        except httpx.HTTPError as exc:
            raise ImageGenerationError("provider_unavailable", "Could not connect to Qwen Cloud image generation.") from exc
        try:
            normalized = normalize_image(bytes(image_bytes))
        except InvalidImage as exc:
            raise ImageGenerationError("invalid_image", "Qwen Cloud returned an image that could not be validated.") from exc
        return GeneratedImage(normalized.content, normalized.media_type, normalized.width, normalized.height)


def _openai_error_message(response: httpx.Response) -> str:
    try:
        payload = response.json()
    except ValueError:
        payload = None
    error = payload.get("error") if isinstance(payload, dict) else None
    message = error.get("message") if isinstance(error, dict) else None
    return message.strip()[:500] if isinstance(message, str) and message.strip() else f"Image generation failed with HTTP {response.status_code}."


class OpenAICompatibleImageGenerationProvider:
    def generate(self, *, profile: dict[str, Any], api_key: str, prompt: str, aspect_ratio: str | None) -> GeneratedImage:
        endpoint = _openai_image_endpoint(profile["base_url"])
        request_body: dict[str, Any] = {"model": profile["model"], "prompt": prompt, "response_format": "b64_json"}
        if aspect_ratio:
            request_body["size"] = {
                "1:1": "1024x1024", "2:3": "1024x1536", "3:2": "1536x1024",
                "3:4": "1024x1365", "4:3": "1365x1024", "9:16": "1024x1792",
                "16:9": "1792x1024", "21:9": "2048x878",
            }[aspect_ratio]
        try:
            with model_http_client(profile.get("transport_mode", TransportMode.SYSTEM.value), profile.get("proxy_url", ""), timeout=httpx.Timeout(GOOGLE_IMAGE_TIMEOUT_SECONDS, connect=15.0)) as client:
                response = client.post(endpoint, headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}, json=request_body)
                if response.is_error:
                    raise ImageGenerationError("provider_error", _openai_error_message(response))
                try:
                    payload = response.json()
                except ValueError as exc:
                    raise ImageGenerationError("invalid_response", "Provider returned an invalid JSON response.") from exc
                image_data, media_type = extract_openai_image(payload)
                if isinstance(image_data, str):
                    image_response = client.get(_validated_provider_image_url(image_data))
                    if image_response.is_error:
                        raise ImageGenerationError("image_download_failed", "Provider image URL could not be downloaded.")
                    image_data = image_response.content
                    media_type = image_response.headers.get("content-type", media_type).split(";", 1)[0].lower()
        except ImageGenerationError:
            raise
        except httpx.TimeoutException as exc:
            raise ImageGenerationError("provider_timeout", "Image generation timed out.") from exc
        except httpx.HTTPError as exc:
            raise ImageGenerationError("provider_unavailable", "Could not connect to the image endpoint.") from exc
        try:
            normalized = normalize_image(image_data)
        except InvalidImage as exc:
            raise ImageGenerationError("invalid_image", "Provider returned an image that could not be validated.") from exc
        if media_type and media_type not in {normalized.media_type, "image/jpg" if normalized.media_type == "image/jpeg" else normalized.media_type}:
            raise ImageGenerationError("invalid_response", "Provider image metadata did not match its image data.")
        return GeneratedImage(normalized.content, normalized.media_type, normalized.width, normalized.height)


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
    provider: Any = None,
    **_kwargs: Any,
) -> ToolBundle:
    if project is None:
        return ToolBundle.from_tools((), source=BUILTIN_TOOL_SOURCE, requires_approval=True)
    providers = {
        "google": provider or GoogleImageGenerationProvider(),
        "qianwen_cloud": QianwenImageGenerationProvider(),
        "bytedance": OpenAICompatibleImageGenerationProvider(),
    }

    def generate_image(prompt: str, aspect_ratio: str | None = None, model: str | None = None) -> dict[str, Any]:
        try:
            profiles = store.image_generation_profiles()
        except KeyError:
            profiles = []
        profile = None
        if model and model.strip():
            selector = model.strip().casefold()
            matched = [
                item for item in profiles
                if selector in {
                    str(item.get("id", "")).casefold(),
                    str(item.get("name", "")).casefold(),
                    *(str(model_id).casefold() for model_id in item.get("model_ids", [])),
                }
            ]
            if len(matched) == 1:
                profile = matched[0]
                if selector not in {str(profile.get("id", "")).casefold(), str(profile.get("name", "")).casefold()}:
                    selected_model = next(
                        model_id for model_id in profile.get("model_ids", [])
                        if str(model_id).casefold() == selector
                    )
                    profile = {**profile, "model": selected_model}
            elif len(matched) > 1:
                return {"ok": False, "error": {"code": "ambiguous_model", "message": "More than one image profile matches this selector. Use the profile ID."}}
        else:
            profile = next((item for item in profiles if item.get("is_active")), None)
        if profile is None:
            return {
                "ok": False,
                "error": {
                    "code": "configuration_required",
                    "message": "Configure an image-generation profile in Settings and activate one or pass its profile ID in the model argument.",
                },
            }
        api_key = os.environ.get(str(profile.get("api_key_env") or GOOGLE_IMAGE_API_KEY_ENV), "").strip()
        if not api_key:
            return {
                "ok": False,
                "error": {
                    "code": "api_key_required",
                    "message": "Configure this image profile's API key in Settings.",
                },
            }
        try:
            selected_provider = providers[profile["provider"]]
            generated = selected_provider.generate(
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
            "provider": profile["provider"],
            "profile_id": profile["id"],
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
        description="Generate one image and save it in the current project. Uses the active image profile and its selected model by default. Set model to a profile ID or name, or to a model ID listed for one provider.",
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
    "GOOGLE_IMAGE_DEFAULT_MODELS",
    "GOOGLE_IMAGE_LEGACY_DEFAULT_MODEL",
    "GOOGLE_IMAGE_PROFILE_ID",
    "QIANWEN_IMAGE_DEFAULT_BASE_URL",
    "QIANWEN_IMAGE_DEFAULT_MODEL",
    "QIANWEN_IMAGE_DEFAULT_MODELS",
    "BYTEDANCE_IMAGE_DEFAULT_BASE_URL",
    "BYTEDANCE_IMAGE_DEFAULT_MODEL",
    "BYTEDANCE_IMAGE_DEFAULT_MODELS",
    "IMAGE_GENERATION_CAPABILITY",
    "IMAGE_GENERATION_TOOL_NAME",
    "ImageGenerationError",
    "OpenAICompatibleImageGenerationProvider",
    "create_image_generation_tool_bundle",
    "extract_openai_image",
    "extract_google_image",
    "google_image_endpoint",
    "google_image_request",
]
