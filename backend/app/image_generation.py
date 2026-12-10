from __future__ import annotations

import base64
import ipaddress
import json
import os
import socket
import tempfile
import uuid
from collections.abc import Sequence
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
from .qianwen_cloud import QIANWEN_CLOUD_BEIJING_API_BASE_URL, normalize_qianwen_cloud_api_base_url
from .tooling import BUILTIN_TOOL_SOURCE, ToolBundle


IMAGE_GENERATION_CAPABILITY = "builtin:image-generation"
IMAGE_GENERATION_TOOL_NAME = "generate_image"
IMAGE_GENERATION_PROFILES_TOOL_NAME = "list_image_generation_profiles"
GOOGLE_IMAGE_PROFILE_ID = "image-google"
GOOGLE_IMAGE_API_KEY_ENV = "HYPERAGENT_GOOGLE_IMAGE_API_KEY"
GOOGLE_IMAGE_DEFAULT_BASE_URL = "https://generativelanguage.googleapis.com"
GOOGLE_IMAGE_DEFAULT_MODEL = "gemini-nano-banana-2.1"
GOOGLE_IMAGE_LEGACY_DEFAULT_MODEL = "gemini-3-pro-image-preview"
GOOGLE_IMAGE_DEFAULT_MODELS = (GOOGLE_IMAGE_DEFAULT_MODEL,)
GOOGLE_IMAGE_TIMEOUT_SECONDS = 180.0
MLX_IMAGE_PROFILE_ID = "image-mlx"
MLX_IMAGE_DEFAULT_BASE_URL = "https://llm.strata.remindlog.com/v1"
MLX_IMAGE_DEFAULT_MODEL = "FLUX2-klein-9B-mlx-4bit"
MLX_IMAGE_LEGACY_DEFAULT_MODEL = "Qwen-Image-2.1-MLX-Serve-8bit"
MLX_IMAGE_DEFAULT_MODELS = (
    MLX_IMAGE_DEFAULT_MODEL,
    "FLUX2-dev-mlx-8bit",
    "Krea-2-Turbo-MLX-Serve-mixed-4-8",
    "flux2-klein-base-9b-mlx-4bit",
    MLX_IMAGE_LEGACY_DEFAULT_MODEL,
)
QIANWEN_IMAGE_DEFAULT_BASE_URL = QIANWEN_CLOUD_BEIJING_API_BASE_URL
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
MAX_GENERATED_IMAGE_BATCH_BYTES = 100 * 1024 * 1024
ImageAspectRatio = Literal["1:1", "2:3", "3:2", "3:4", "4:3", "9:16", "16:9", "21:9"]


class ImageGenerationInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    prompt: str = Field(min_length=1, max_length=IMAGE_GENERATION_MAX_PROMPT_CHARS)
    aspect_ratio: ImageAspectRatio | None = Field(
        default=None,
        description="Optional standard ratio, supported values include 1:1, 16:9, 9:16, 4:3, 3:4, 3:2, 2:3, and 21:9.",
    )
    model: str | None = Field(default=None, max_length=512, description="Optional image selector. Use a configured profile ID or name, a model ID in its list, or a provider alias such as Google, Qwen, Seedream, or MLX. Provider aliases use that profile's selected model even when it is inactive. Leave empty to use the active profile.")
    reference_images: list[str] = Field(
        default_factory=list,
        max_length=14,
        description=(
            "Optional reference images. Use attachment IDs returned by list_attachments, project-relative image paths "
            "such as generated/images/image-....png, or an absolute local image path explicitly provided by the user."
        ),
    )
    image_count: int = Field(
        default=1,
        ge=1,
        le=15,
        description="Number of generated images or variations when supported by the selected provider and model.",
    )
    decompose_layers: bool = Field(
        default=False,
        description="For supported ByteDance Seedream models, split one reference image into a background and separate image layers.",
    )
    max_layer_images: int = Field(
        default=17,
        ge=2,
        le=100,
        description="Maximum total images returned in ByteDance layer-decomposition mode, including the background.",
    )

    @field_validator("prompt")
    @classmethod
    def normalize_prompt(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("A non-empty image prompt is required")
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
    metadata: dict[str, Any] | None = None


@dataclass(frozen=True)
class ReferenceImage:
    content: bytes
    media_type: str


def google_image_endpoint(base_url: str, model: str) -> str:
    normalized = base_url.strip().rstrip("/")
    try:
        parsed = urlsplit(normalized)
        port = parsed.port
        hostname = parsed.hostname
    except ValueError as exc:
        raise ValueError("Google image endpoint must be a valid absolute HTTP(S) URL") from exc
    if parsed.scheme not in {"http", "https"} or not hostname or parsed.username is not None or parsed.password is not None or parsed.query or parsed.fragment:
        raise ValueError("Google image endpoint must be an absolute HTTP(S) URL")
    if port is not None and not 1 <= port <= 65535:
        raise ValueError("Google image endpoint has an invalid port")
    path = parsed.path.rstrip("/")
    if not path.endswith("/v1beta"):
        path += "/v1beta"
    return f"{parsed.scheme}://{parsed.netloc}{path}/models/{quote(model, safe='-_.')}:generateContent"


def google_image_request(
    prompt: str,
    aspect_ratio: str | None,
    reference_images: Sequence[ReferenceImage] = (),
    image_count: int = 1,
) -> dict[str, Any]:
    image_config = {"aspectRatio": aspect_ratio} if aspect_ratio else {}
    generation_config: dict[str, Any] = {"responseModalities": ["IMAGE"]}
    if image_config:
        generation_config["imageConfig"] = image_config
    if image_count > 1:
        generation_config["candidateCount"] = image_count
    parts: list[dict[str, Any]] = [{"text": prompt}]
    parts.extend(
        {
            "inlineData": {
                "mimeType": image.media_type,
                "data": base64.b64encode(image.content).decode("ascii"),
            }
        }
        for image in reference_images
    )
    return {
        "contents": [{"parts": parts}],
        "generationConfig": generation_config,
    }


def extract_google_images(payload: Any, *, max_images: int | None = None) -> list[tuple[bytes, str]]:
    candidates = payload.get("candidates") if isinstance(payload, dict) else None
    if not isinstance(candidates, list):
        raise ImageGenerationError("invalid_response", "Google returned no image candidates.")
    images: list[tuple[bytes, str]] = []
    total_bytes = 0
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
            if len(image_bytes) + total_bytes > MAX_GENERATED_IMAGE_BATCH_BYTES:
                raise ImageGenerationError("invalid_image", "The generated image batch exceeds 100 MiB.")
            total_bytes += len(image_bytes)
            images.append((image_bytes, media_type))
            if max_images is not None and len(images) >= max_images:
                break
        if max_images is not None and len(images) >= max_images:
            break
    if images:
        return images
    raise ImageGenerationError("no_image", "Google completed the request without returning an image.")


def extract_google_image(payload: Any) -> tuple[bytes, str]:
    return extract_google_images(payload, max_images=1)[0]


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
        aspect_ratio: str | None = None,
        reference_images: Sequence[ReferenceImage] = (),
        image_count: int = 1,
        decompose_layers: bool = False,
        max_layer_images: int = 17,
    ) -> list[GeneratedImage]:
        if decompose_layers:
            raise ImageGenerationError("unsupported_parameter", "Google image models do not support layer decomposition.")
        if image_count > 6:
            raise ImageGenerationError("unsupported_parameter", "Google image models support up to 6 candidates per request.")
        if len(reference_images) > 14:
            raise ImageGenerationError("unsupported_parameter", "Google Nano Banana models support up to 14 reference images.")
        endpoint = google_image_endpoint(profile["base_url"], profile["model"])
        request_body = google_image_request(prompt, aspect_ratio, reference_images, image_count)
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
        generated: list[GeneratedImage] = []
        for image_bytes, response_media_type in extract_google_images(payload, max_images=image_count):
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
            if sum(len(item.content) for item in generated) + len(normalized.content) > MAX_GENERATED_IMAGE_BATCH_BYTES:
                raise ImageGenerationError("invalid_image", "The generated image batch exceeds 100 MiB.")
            generated.append(GeneratedImage(
                content=normalized.content,
                media_type=normalized.media_type,
                width=normalized.width,
                height=normalized.height,
            ))
        return generated


def image_api_key_env(profile_id: str) -> str:
    if profile_id == GOOGLE_IMAGE_PROFILE_ID:
        return GOOGLE_IMAGE_API_KEY_ENV
    safe_id = "".join(char if char.isalnum() else "_" for char in profile_id).strip("_").upper()
    return f"HYPERAGENT_IMAGE_PROFILE_{safe_id}_API_KEY"


def _openai_image_endpoint(base_url: str) -> str:
    normalized = base_url.strip().rstrip("/")
    try:
        parsed = urlsplit(normalized)
        port = parsed.port
        hostname = parsed.hostname
    except ValueError as exc:
        raise ValueError("Image endpoint must be a valid absolute HTTP(S) URL") from exc
    if parsed.scheme not in {"http", "https"} or not hostname or parsed.username is not None or parsed.password is not None or parsed.query or parsed.fragment:
        raise ValueError("Image endpoint must be an absolute HTTP(S) URL")
    if port is not None and not 1 <= port <= 65535:
        raise ValueError("Image endpoint has an invalid port")
    return normalized if parsed.path.endswith("/images/generations") else f"{normalized}/images/generations"


def _extract_openai_images_with_metadata(
    payload: Any,
    *,
    max_images: int | None,
    provider: str,
) -> list[tuple[bytes | str, str, dict[str, Any] | None]]:
    items = payload.get("data") if isinstance(payload, dict) else None
    images: list[tuple[bytes | str, str, dict[str, Any] | None]] = []
    total_bytes = 0
    if isinstance(items, list):
        for item in items:
            if not isinstance(item, dict):
                continue
            metadata_keys = ("z_index", "name", "description", "bounding_box", "text_recognition", "error")
            metadata = {key: item[key] for key in metadata_keys if key in item} or None
            encoded = item.get("b64_json")
            if isinstance(encoded, str):
                try:
                    image_bytes = base64.b64decode(encoded, validate=True)
                except (ValueError, TypeError) as exc:
                    raise ImageGenerationError("invalid_response", "Provider returned invalid image data.") from exc
                if len(image_bytes) > MAX_IMAGE_BYTES:
                    raise ImageGenerationError("invalid_image", "Provider returned an image larger than 20 MiB.")
                if len(image_bytes) + total_bytes > MAX_GENERATED_IMAGE_BATCH_BYTES:
                    raise ImageGenerationError("invalid_image", "The generated image batch exceeds 100 MiB.")
                total_bytes += len(image_bytes)
                images.append((image_bytes, "image/png", metadata))
            else:
                url = item.get("url")
                if isinstance(url, str) and url.strip():
                    images.append((_validated_provider_image_url(url.strip(), provider=provider), "image/png", metadata))
            if max_images is not None and len(images) >= max_images:
                break
    if images:
        return images
    raise ImageGenerationError("no_image", "Provider completed the request without returning an image.")


def extract_openai_images(
    payload: Any,
    *,
    max_images: int | None = None,
    provider: str = "bytedance",
) -> list[tuple[bytes | str, str]]:
    return [
        (image_data, media_type)
        for image_data, media_type, _metadata in _extract_openai_images_with_metadata(
            payload,
            max_images=max_images,
            provider=provider,
        )
    ]


def extract_openai_image(payload: Any) -> tuple[bytes | str, str]:
    return extract_openai_images(payload, max_images=1)[0]


def _validated_provider_image_url(value: str, *, provider: str) -> str:
    try:
        parsed = urlsplit(value)
        port = parsed.port
    except ValueError as exc:
        raise ImageGenerationError("invalid_response", "Provider returned an invalid image URL.") from exc
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.fragment
        or port not in {None, 443}
    ):
        raise ImageGenerationError("invalid_response", "Provider returned an unsafe image URL.")
    hostname = parsed.hostname.rstrip(".").lower()
    allowed_suffixes = {
        "qianwen_cloud": ("aliyuncs.com",),
        "bytedance": ("volces.com", "byteimg.com"),
    }.get(provider, ())
    if not any(hostname == suffix or hostname.endswith(f".{suffix}") for suffix in allowed_suffixes):
        raise ImageGenerationError("invalid_response", "Provider returned an image URL outside its trusted download domains.")
    try:
        addresses = {
            ipaddress.ip_address(result[4][0])
            for result in socket.getaddrinfo(hostname, parsed.port or 443, type=socket.SOCK_STREAM)
        }
    except (OSError, ValueError) as exc:
        raise ImageGenerationError("invalid_response", "Provider image URL could not be resolved safely.") from exc
    if not addresses or any(not address.is_global for address in addresses):
        raise ImageGenerationError("invalid_response", "Provider image URL resolves to a non-public network address.")
    return value


def qianwen_image_endpoint(base_url: str) -> str:
    base = normalize_qianwen_cloud_api_base_url(base_url)
    if base.endswith(QIANWEN_IMAGE_ENDPOINT_PATH):
        return base
    return f"{base}{QIANWEN_IMAGE_ENDPOINT_PATH.removeprefix('/api/v1')}"


def _extract_qianwen_image_urls(payload: dict[str, Any]) -> list[str]:
    output = payload.get("output")
    choices = output.get("choices") if isinstance(output, dict) else None
    urls: list[str] = []
    for choice in choices if isinstance(choices, list) else ():
        message = choice.get("message") if isinstance(choice, dict) else None
        parts = message.get("content") if isinstance(message, dict) else None
        for part in parts if isinstance(parts, list) else ():
            url = part.get("image") if isinstance(part, dict) else None
            if isinstance(url, str) and url.strip():
                urls.append(_validated_provider_image_url(url.strip(), provider="qianwen_cloud"))
    if urls:
        return urls
    raise ImageGenerationError("no_image", "Qwen Cloud completed the request without returning an image.")


def _extract_qianwen_image_url(payload: dict[str, Any]) -> str:
    return _extract_qianwen_image_urls(payload)[0]


class QianwenImageGenerationProvider:
    def generate(
        self,
        *,
        profile: dict[str, Any],
        api_key: str,
        prompt: str,
        aspect_ratio: str | None = None,
        reference_images: Sequence[ReferenceImage] = (),
        image_count: int = 1,
        decompose_layers: bool = False,
        max_layer_images: int = 17,
    ) -> list[GeneratedImage]:
        if decompose_layers:
            raise ImageGenerationError("unsupported_parameter", "Qwen Image models do not support layer decomposition.")
        if image_count > 6:
            raise ImageGenerationError("unsupported_parameter", "Qwen Image 3.0 models support up to 6 output images per request.")
        if len(reference_images) > 3:
            raise ImageGenerationError("unsupported_parameter", "Qwen Image 3.0 models support up to 3 reference images.")
        if any(len(image.content) > 10 * 1024 * 1024 for image in reference_images):
            raise ImageGenerationError("invalid_reference_image", "Qwen Cloud limits each reference image to 10 MiB.")
        parameters: dict[str, Any] = {"n": image_count, "response_format": "url"}
        if aspect_ratio:
            width, height = map(int, aspect_ratio.split(":"))
            scale = 2048 // max(width, height)
            parameters["size"] = f"{width * scale}*{height * scale}"
        content = [{"text": prompt}]
        content.extend(
            {"image": f"data:{image.media_type};base64,{base64.b64encode(image.content).decode('ascii')}"}
            for image in reference_images
        )
        request_body = {
            "model": profile["model"],
            "input": {"messages": [{"role": "user", "content": content}]},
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
                images: list[GeneratedImage] = []
                total_image_bytes = 0
                for image_url in _extract_qianwen_image_urls(payload)[:image_count]:
                    image_bytes = bytearray()
                    with client.stream("GET", image_url, follow_redirects=False) as image_response:
                        if not image_response.is_success:
                            raise ImageGenerationError("image_download_failed", "Qwen Cloud image URL could not be downloaded.")
                        for chunk in image_response.iter_bytes(chunk_size=65536):
                            if len(image_bytes) + len(chunk) > MAX_IMAGE_BYTES:
                                raise ImageGenerationError("invalid_image", "Qwen Cloud returned an image larger than 20 MiB.")
                            image_bytes.extend(chunk)
                    try:
                        normalized = normalize_image(bytes(image_bytes))
                    except InvalidImage as exc:
                        raise ImageGenerationError("invalid_image", "Qwen Cloud returned an image that could not be validated.") from exc
                    total_image_bytes += len(normalized.content)
                    if total_image_bytes > MAX_GENERATED_IMAGE_BATCH_BYTES:
                        raise ImageGenerationError("invalid_image", "The generated image batch exceeds 100 MiB.")
                    images.append(GeneratedImage(normalized.content, normalized.media_type, normalized.width, normalized.height))
        except httpx.TimeoutException as exc:
            raise ImageGenerationError("provider_timeout", "Qwen Cloud image generation timed out.") from exc
        except httpx.HTTPError as exc:
            raise ImageGenerationError("provider_unavailable", "Could not connect to Qwen Cloud image generation.") from exc
        return images


def _openai_error_message(response: httpx.Response) -> str:
    try:
        payload = response.json()
    except ValueError:
        payload = None
    error = payload.get("error") if isinstance(payload, dict) else None
    message = error.get("message") if isinstance(error, dict) else None
    return message.strip()[:500] if isinstance(message, str) and message.strip() else f"Image generation failed with HTTP {response.status_code}."


class OpenAICompatibleImageGenerationProvider:
    def generate(
        self,
        *,
        profile: dict[str, Any],
        api_key: str,
        prompt: str,
        aspect_ratio: str | None = None,
        reference_images: Sequence[ReferenceImage] = (),
        image_count: int = 1,
        decompose_layers: bool = False,
        max_layer_images: int = 17,
    ) -> list[GeneratedImage]:
        if profile.get("provider") == "mlx":
            return self._generate_mlx(
                profile=profile,
                api_key=api_key,
                prompt=prompt,
                aspect_ratio=aspect_ratio,
                reference_images=reference_images,
                image_count=image_count,
                decompose_layers=decompose_layers,
            )
        model = profile["model"].strip().lower()
        seedream_4 = "seedream-4" in model
        endpoint_model = model.startswith("ep-")
        supports_reference_images = (
            seedream_4
            or "seedream-5-5" in model
            or "seedream-5-0-pro" in model
            or "seedream-5-0-flash" in model
            or endpoint_model
        )
        if reference_images and not supports_reference_images:
            raise ImageGenerationError("unsupported_parameter", "Ark documentation does not list reference-image editing for this Seedream model ID.")
        if len(reference_images) > (14 if seedream_4 else 10):
            limit = 14 if seedream_4 else 10
            raise ImageGenerationError("unsupported_parameter", f"This Ark image model supports up to {limit} reference images.")
        if decompose_layers:
            supports_layer_decomposition = (
                "seedream-5-5" in model
                or "seedream-5-0-pro" in model
                or "seedream-5-0-flash" in model
                or endpoint_model
            )
            if not supports_layer_decomposition:
                raise ImageGenerationError("unsupported_parameter", "Layer decomposition requires a Seedream 5.5/5.0 Pro/Flash model or an Ark endpoint configured for one of them.")
            if len(reference_images) != 1:
                raise ImageGenerationError("unsupported_parameter", "Layer decomposition requires exactly one reference image.")
            max_supported_layers = 100 if "seedream-5-5" in model else 17
            if max_layer_images > max_supported_layers:
                raise ImageGenerationError("unsupported_parameter", f"This Ark model supports up to {max_supported_layers} total images in layer-decomposition mode.")
            if image_count != 1:
                raise ImageGenerationError("unsupported_parameter", "Set image_count to 1 when requesting layer decomposition.")
        elif image_count > 1:
            if not seedream_4 and not endpoint_model:
                raise ImageGenerationError("unsupported_parameter", "Seedream 5.5/5.0 generates one image per request. Multi-image output is available with Seedream 4.0 group generation.")
            if len(reference_images) + image_count > 15:
                raise ImageGenerationError("unsupported_parameter", "Seedream 4.0 limits reference images plus generated images to 15 total.")
        endpoint = _openai_image_endpoint(profile["base_url"])
        request_body: dict[str, Any] = {"model": profile["model"], "prompt": prompt, "response_format": "b64_json"}
        if reference_images:
            reference_data = [
                f"data:{image.media_type};base64,{base64.b64encode(image.content).decode('ascii')}"
                for image in reference_images
            ]
            request_body["image"] = reference_data[0] if len(reference_data) == 1 else reference_data
        if aspect_ratio:
            request_body["size"] = {
                "1:1": "1024x1024", "2:3": "1024x1536", "3:2": "1536x1024",
                "3:4": "1024x1365", "4:3": "1365x1024", "9:16": "1024x1792",
                "16:9": "1792x1024", "21:9": "2048x878",
            }[aspect_ratio]
        if decompose_layers:
            request_body["layer_decomposition"] = True
            request_body["layer_decomposition_options"] = {"max_images": max_layer_images}
        elif image_count > 1:
            request_body["sequential_image_generation"] = "auto"
            request_body["sequential_image_generation_options"] = {"max_images": image_count}
        requested_images = max_layer_images if decompose_layers else image_count
        try:
            with model_http_client(profile.get("transport_mode", TransportMode.SYSTEM.value), profile.get("proxy_url", ""), timeout=httpx.Timeout(GOOGLE_IMAGE_TIMEOUT_SECONDS, connect=15.0)) as client:
                response = client.post(endpoint, headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}, json=request_body)
                if response.is_error:
                    raise ImageGenerationError("provider_error", _openai_error_message(response))
                try:
                    payload = response.json()
                except ValueError as exc:
                    raise ImageGenerationError("invalid_response", "Provider returned an invalid JSON response.") from exc
                images: list[GeneratedImage] = []
                total_image_bytes = 0
                for image_data, media_type, metadata in _extract_openai_images_with_metadata(
                    payload,
                    max_images=requested_images,
                    provider="bytedance",
                ):
                    if isinstance(image_data, str):
                        image_bytes = bytearray()
                        with client.stream("GET", image_data, follow_redirects=False) as image_response:
                            if not image_response.is_success:
                                raise ImageGenerationError("image_download_failed", "Provider image URL could not be downloaded.")
                            for chunk in image_response.iter_bytes(chunk_size=65536):
                                if len(image_bytes) + len(chunk) > MAX_IMAGE_BYTES:
                                    raise ImageGenerationError("invalid_image", "Provider returned an image larger than 20 MiB.")
                                image_bytes.extend(chunk)
                        image_data = bytes(image_bytes)
                        media_type = image_response.headers.get("content-type", media_type).split(";", 1)[0].lower()
                    try:
                        normalized = normalize_image(image_data)
                    except InvalidImage as exc:
                        raise ImageGenerationError("invalid_image", "Provider returned an image that could not be validated.") from exc
                    if media_type and media_type not in {normalized.media_type, "image/jpg" if normalized.media_type == "image/jpeg" else normalized.media_type}:
                        raise ImageGenerationError("invalid_response", "Provider image metadata did not match its image data.")
                    total_image_bytes += len(normalized.content)
                    if total_image_bytes > MAX_GENERATED_IMAGE_BATCH_BYTES:
                        raise ImageGenerationError("invalid_image", "The generated image batch exceeds 100 MiB.")
                    images.append(GeneratedImage(normalized.content, normalized.media_type, normalized.width, normalized.height, metadata))
        except ImageGenerationError:
            raise
        except httpx.TimeoutException as exc:
            raise ImageGenerationError("provider_timeout", "Image generation timed out.") from exc
        except httpx.HTTPError as exc:
            raise ImageGenerationError("provider_unavailable", "Could not connect to the image endpoint.") from exc
        return images

    def _generate_mlx(
        self,
        *,
        profile: dict[str, Any],
        api_key: str,
        prompt: str,
        aspect_ratio: str | None,
        reference_images: Sequence[ReferenceImage],
        image_count: int,
        decompose_layers: bool,
    ) -> list[GeneratedImage]:
        if reference_images or decompose_layers:
            raise ImageGenerationError(
                "unsupported_parameter",
                "The configured MLX image endpoint currently supports text-to-image only.",
            )
        endpoint = _openai_image_endpoint(profile["base_url"])
        request_body: dict[str, Any] = {
            "model": profile["model"],
            "prompt": prompt,
            "response_format": "b64_json",
        }
        if image_count > 1:
            request_body["n"] = image_count
        if aspect_ratio:
            request_body["size"] = {
                "1:1": "1024x1024", "2:3": "1024x1536", "3:2": "1536x1024",
                "3:4": "1024x1365", "4:3": "1365x1024", "9:16": "1024x1792",
                "16:9": "1792x1024", "21:9": "2048x878",
            }[aspect_ratio]
        headers = {"Content-Type": "application/json"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        try:
            with model_http_client(
                profile.get("transport_mode", TransportMode.DIRECT.value),
                profile.get("proxy_url", ""),
                timeout=httpx.Timeout(GOOGLE_IMAGE_TIMEOUT_SECONDS, connect=15.0),
            ) as client:
                response = client.post(endpoint, headers=headers, json=request_body)
                if response.is_error:
                    raise ImageGenerationError("provider_error", _openai_error_message(response))
                try:
                    payload = response.json()
                except ValueError as exc:
                    raise ImageGenerationError("invalid_response", "MLX image service returned invalid JSON.") from exc
                images = []
                total_image_bytes = 0
                for image_data, media_type, metadata in _extract_openai_images_with_metadata(
                    payload,
                    max_images=image_count,
                    provider="mlx",
                ):
                    if isinstance(image_data, str):
                        raise ImageGenerationError(
                            "invalid_response",
                            "MLX image service must return image data as b64_json.",
                        )
                    try:
                        normalized = normalize_image(image_data)
                    except InvalidImage as exc:
                        raise ImageGenerationError("invalid_image", "MLX returned an image that could not be validated.") from exc
                    if media_type and media_type != normalized.media_type:
                        raise ImageGenerationError("invalid_response", "MLX image metadata did not match its image data.")
                    total_image_bytes += len(normalized.content)
                    if total_image_bytes > MAX_GENERATED_IMAGE_BATCH_BYTES:
                        raise ImageGenerationError("invalid_image", "The generated image batch exceeds 100 MiB.")
                    images.append(GeneratedImage(normalized.content, normalized.media_type, normalized.width, normalized.height, metadata))
                return images
        except ImageGenerationError:
            raise
        except httpx.TimeoutException as exc:
            raise ImageGenerationError("provider_timeout", "MLX image generation timed out.") from exc
        except httpx.HTTPError as exc:
            raise ImageGenerationError("provider_unavailable", "Could not connect to the MLX image endpoint.") from exc


def _write_generated_image(project_root: Path, image: GeneratedImage) -> str:
    try:
        normalized = normalize_image(image.content)
    except InvalidImage as exc:
        raise ImageGenerationError("invalid_image", "The generated image could not be validated before saving.") from exc
    root = project_root.resolve()
    output_dir = root / "generated" / "images"
    try:
        output_dir.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise ImageGenerationError("file_write_failed", "The generated-image directory could not be created in the project.") from exc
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


def _write_generated_images(project_root: Path, images: Sequence[GeneratedImage]) -> tuple[list[str], str | None]:
    if not images:
        raise ImageGenerationError("no_image", "The image provider returned no output images.")
    paths: list[str] = []
    manifest_path: str | None = None
    try:
        for image in images:
            paths.append(_write_generated_image(project_root, image))
        if any(image.metadata for image in images):
            root = project_root.resolve()
            output_dir = root / "generated" / "images"
            manifest_name = f"image-set-{uuid.uuid4().hex}.json"
            manifest = {
                "images": [
                    {"path": path, "metadata": image.metadata}
                    for path, image in zip(paths, images)
                    if image.metadata
                ]
            }
            temporary_path: Path | None = None
            try:
                with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=output_dir, delete=False) as temp_file:
                    temporary_path = Path(temp_file.name)
                    json.dump(manifest, temp_file, ensure_ascii=False, indent=2)
                    temp_file.write("\n")
                temporary_path.replace(output_dir / manifest_name)
            except OSError as exc:
                if temporary_path is not None:
                    temporary_path.unlink(missing_ok=True)
                raise ImageGenerationError("file_write_failed", "The image layer metadata manifest could not be saved in the project.") from exc
            manifest_path = (Path("generated") / "images" / manifest_name).as_posix()
    except ImageGenerationError:
        root = project_root.resolve()
        for path in paths:
            try:
                (root / path).unlink(missing_ok=True)
            except OSError:
                pass
        if manifest_path:
            try:
                (root / manifest_path).unlink(missing_ok=True)
            except OSError:
                pass
        raise
    return paths, manifest_path


def _resolve_reference_images(
    references: Sequence[str],
    *,
    project_root: Path,
    attachments: Sequence[Any],
    attachment_service: Any,
    allow_external_absolute_paths: bool = True,
) -> tuple[ReferenceImage, ...]:
    indexed_attachments = {
        str(getattr(attachment, "id", "")): attachment
        for attachment in attachments
        if getattr(attachment, "id", None)
    }
    resolved: list[ReferenceImage] = []
    total_reference_bytes = 0
    root = project_root.resolve()
    for reference in references:
        attachment = indexed_attachments.get(reference)
        if attachment is not None:
            if not str(getattr(attachment, "media_type", "")).startswith("image/"):
                raise ImageGenerationError("invalid_reference_image", "Only image attachments can be used as reference images.")
            if attachment_service is None:
                raise ImageGenerationError("reference_image_unavailable", "The current image attachment cannot be read by this tool.")
            try:
                content = attachment_service.read(attachment.storage_key)
            except (OSError, RuntimeError, ValueError) as exc:
                raise ImageGenerationError("reference_image_unavailable", "The current image attachment could not be read.") from exc
        else:
            if "://" in reference:
                raise ImageGenerationError("invalid_reference_image", "Reference images must be attachment IDs or local image paths.")
            candidate = Path(reference)
            try:
                image_path = candidate.resolve(strict=True) if candidate.is_absolute() else (root / candidate).resolve(strict=True)
                if not candidate.is_absolute() or not allow_external_absolute_paths:
                    image_path.relative_to(root)
                if not image_path.is_file():
                    raise OSError("Reference image is not a file")
                with image_path.open("rb") as image_file:
                    content = image_file.read(MAX_IMAGE_BYTES + 1)
                if len(content) > MAX_IMAGE_BYTES:
                    raise ImageGenerationError("invalid_reference_image", "Images must be 20 MiB or smaller.")
            except ImageGenerationError:
                raise
            except (OSError, ValueError) as exc:
                code = "reference_path_outside_project" if candidate.is_absolute() and not allow_external_absolute_paths else "reference_image_not_found"
                message = (
                    "Web image generation can only read absolute reference paths inside the current project."
                    if code == "reference_path_outside_project"
                    else "A reference image was not found inside the current project."
                )
                raise ImageGenerationError(code, message) from exc
        try:
            normalized = normalize_image(content)
        except InvalidImage as exc:
            raise ImageGenerationError("invalid_reference_image", str(exc)) from exc
        total_reference_bytes += len(normalized.content)
        if total_reference_bytes > MAX_GENERATED_IMAGE_BATCH_BYTES:
            raise ImageGenerationError("invalid_reference_image", "The reference image batch exceeds 100 MiB.")
        resolved.append(ReferenceImage(normalized.content, normalized.media_type))
    return tuple(resolved)


def _validate_image_generation_options(
    *,
    profile: dict[str, Any],
    reference_image_count: int,
    image_count: int,
    decompose_layers: bool,
    max_layer_images: int,
) -> None:
    provider = profile.get("provider")
    model = str(profile.get("model", "")).strip().lower()
    endpoint_model = model.startswith("ep-")
    seedream_4 = "seedream-4" in model

    if provider == "google":
        if reference_image_count > 14:
            raise ImageGenerationError("unsupported_parameter", "Google Nano Banana supports up to 14 reference images.")
        if image_count > 6:
            raise ImageGenerationError("unsupported_parameter", "Google Nano Banana supports up to 6 candidate images per request.")
        if decompose_layers:
            raise ImageGenerationError("unsupported_parameter", "Google image models do not support layer decomposition.")
        return

    if provider == "qianwen_cloud":
        if reference_image_count > 3:
            raise ImageGenerationError("unsupported_parameter", "Qwen Image 3.0 supports up to 3 reference images.")
        if image_count > 6:
            raise ImageGenerationError("unsupported_parameter", "Qwen Image 3.0 supports up to 6 output images per request.")
        if decompose_layers:
            raise ImageGenerationError("unsupported_parameter", "Qwen Image models do not support layer decomposition.")
        return

    if provider == "mlx":
        if reference_image_count:
            raise ImageGenerationError("unsupported_parameter", "The configured MLX image endpoint currently supports text-to-image only.")
        if image_count > 6:
            raise ImageGenerationError("unsupported_parameter", "MLX image generation supports up to 6 output images per request.")
        if decompose_layers:
            raise ImageGenerationError("unsupported_parameter", "MLX image generation does not support layer decomposition.")
        return

    if provider != "bytedance":
        raise ImageGenerationError("unsupported_provider", "The selected image provider is not supported.")

    supports_reference_images = (
        seedream_4
        or "seedream-5-5" in model
        or "seedream-5-0-pro" in model
        or "seedream-5-0-flash" in model
        or endpoint_model
    )
    if reference_image_count and not supports_reference_images:
        raise ImageGenerationError("unsupported_parameter", "Ark documentation does not list reference-image editing for this Seedream model ID.")
    reference_limit = 14 if seedream_4 else 10
    if reference_image_count > reference_limit:
        raise ImageGenerationError("unsupported_parameter", f"This Ark image model supports up to {reference_limit} reference images.")
    if decompose_layers:
        supports_layer_decomposition = (
            "seedream-5-5" in model
            or "seedream-5-0-pro" in model
            or "seedream-5-0-flash" in model
            or endpoint_model
        )
        if not supports_layer_decomposition:
            raise ImageGenerationError("unsupported_parameter", "Layer decomposition requires a Seedream 5.5/5.0 Pro/Flash model or an Ark endpoint configured for one of them.")
        if reference_image_count != 1:
            raise ImageGenerationError("unsupported_parameter", "Layer decomposition requires exactly one reference image.")
        max_supported_images = 100 if "seedream-5-5" in model else 17
        if max_layer_images > max_supported_images:
            raise ImageGenerationError("unsupported_parameter", f"This Ark model supports up to {max_supported_images} total images in layer-decomposition mode.")
        if image_count != 1:
            raise ImageGenerationError("unsupported_parameter", "Set image_count to 1 when requesting layer decomposition.")
        return
    if image_count > 1 and seedream_4:
        if reference_image_count + image_count > 15:
            raise ImageGenerationError("unsupported_parameter", "Seedream 4.0 limits reference images plus generated images to 15 total.")


def create_image_generation_tool_bundle(
    *,
    store,
    project: Any = None,
    provider: Any = None,
    attachments: Sequence[Any] = (),
    attachment_service: Any = None,
    web_runtime: bool = False,
    billing_meter: Any = None,
    **_kwargs: Any,
) -> ToolBundle:
    if project is None:
        return ToolBundle.from_tools((), source=BUILTIN_TOOL_SOURCE, requires_approval=True)
    providers = {
        "google": provider or GoogleImageGenerationProvider(),
        "qianwen_cloud": QianwenImageGenerationProvider(),
        "bytedance": OpenAICompatibleImageGenerationProvider(),
        "mlx": OpenAICompatibleImageGenerationProvider(),
    }

    def list_image_generation_profiles() -> dict[str, Any]:
        try:
            profiles = store.image_generation_profiles()
        except KeyError:
            profiles = []
        safe_profiles = [
            {
                "id": str(item.get("id", "")),
                "provider": str(item.get("provider", "")),
                "name": str(item.get("name", "")),
                "model": str(item.get("model", "")),
                "model_ids": [str(model_id) for model_id in item.get("model_ids", [])],
                "is_active": bool(item.get("is_active")),
            }
            for item in profiles
        ]
        active_profile = next((item for item in safe_profiles if item["is_active"]), None)
        return {"active_profile": active_profile, "profiles": safe_profiles}

    def generate_image(
        prompt: str,
        aspect_ratio: str | None = None,
        model: str | None = None,
        reference_images: list[str] | None = None,
        image_count: int = 1,
        decompose_layers: bool = False,
        max_layer_images: int = 17,
    ) -> dict[str, Any]:
        if web_runtime and billing_meter is None:
            return {
                "ok": False,
                "error": {
                    "code": "billing_context_missing",
                    "message": "Web image generation requires an account billing context.",
                },
            }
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
            if not matched:
                provider_aliases = {
                    "google": {"google", "gemini"},
                    "qianwen_cloud": {"qwen", "qianwen", "千问", "千问云", "wan"},
                    "bytedance": {"bytedance", "volcengine", "seedream", "火山", "火山引擎"},
                    "mlx": {"mlx", "mlx-serve", "strata", "image"},
                }
                matched = [
                    item for item in profiles
                    if selector in provider_aliases.get(str(item.get("provider", "")), set())
                ]
            if len(matched) == 1:
                profile = matched[0]
                selected_model = next(
                    (model_id for model_id in profile.get("model_ids", []) if str(model_id).casefold() == selector),
                    None,
                )
                if selected_model is not None:
                    profile = {**profile, "model": selected_model}
            elif len(matched) > 1:
                return {"ok": False, "error": {"code": "ambiguous_model", "message": "More than one image profile matches this selector. Use the profile ID or model ID."}}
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
        if not api_key and profile.get("provider") != "mlx":
            return {
                "ok": False,
                "error": {
                    "code": "api_key_required",
                    "message": "Configure this image profile's API key in Settings.",
                },
            }
        reservation = None
        try:
            selected_provider = providers[profile["provider"]]
            resolved_reference_images = _resolve_reference_images(
                reference_images or [],
                project_root=Path(project.canonical_path),
                attachments=attachments,
                attachment_service=attachment_service,
                allow_external_absolute_paths=not web_runtime,
            )
            _validate_image_generation_options(
                profile=profile,
                reference_image_count=len(resolved_reference_images),
                image_count=image_count,
                decompose_layers=decompose_layers,
                max_layer_images=max_layer_images,
            )
            if billing_meter is not None:
                estimated_images = max_layer_images if decompose_layers else image_count
                try:
                    reservation = billing_meter.reserve_native(
                        "image_generation",
                        estimated_images,
                        provider=profile["provider"],
                        model=profile["model"],
                    )
                except Exception as exc:
                    return {
                        "ok": False,
                        "error": {"code": "billing_preflight_failed", "message": str(exc)},
                    }
            batch_errors: list[dict[str, Any]] = []
            separate_image_requests = (
                profile["provider"] == "bytedance"
                and image_count > 1
                and "seedream-4" not in str(profile["model"]).lower()
            )
            if separate_image_requests:
                generated = []
                total_generated_bytes = 0
                for image_index in range(image_count):
                    variation_prompt = (
                        f"{prompt}\n\nCreate independent variation {image_index + 1} of {image_count}. Vary composition, viewpoint, or color treatment while following the prompt."
                    )
                    try:
                        images = selected_provider.generate(
                            profile=profile,
                            api_key=api_key,
                            prompt=variation_prompt,
                            aspect_ratio=aspect_ratio,
                            reference_images=resolved_reference_images,
                            image_count=1,
                            decompose_layers=False,
                            max_layer_images=max_layer_images,
                        )
                    except ImageGenerationError as exc:
                        batch_errors.append({"index": image_index + 1, "code": exc.code, "message": str(exc)})
                        continue
                    if not isinstance(images, (list, tuple)) or not images:
                        batch_errors.append({"index": image_index + 1, "code": "no_image", "message": "The provider returned no image for this variation."})
                        continue
                    image = images[0]
                    total_generated_bytes += len(image.content)
                    if total_generated_bytes > MAX_GENERATED_IMAGE_BATCH_BYTES:
                        raise ImageGenerationError("invalid_image", "The generated image batch exceeds 100 MiB.")
                    generated.append(image)
                if not generated:
                    first_error = batch_errors[0] if batch_errors else None
                    if first_error:
                        raise ImageGenerationError(first_error["code"], first_error["message"])
                    raise ImageGenerationError("no_image", "The image provider returned no output images.")
            else:
                generated = selected_provider.generate(
                    profile=profile,
                    api_key=api_key,
                    prompt=prompt,
                    aspect_ratio=aspect_ratio,
                    reference_images=resolved_reference_images,
                    image_count=image_count,
                    decompose_layers=decompose_layers,
                    max_layer_images=max_layer_images,
                )
            if not isinstance(generated, (list, tuple)):
                raise ImageGenerationError("invalid_response", "The image provider returned an unsupported output shape.")
            output_limit = max_layer_images if decompose_layers else image_count
            generated = list(generated[:output_limit])
            if not generated:
                raise ImageGenerationError("no_image", "The image provider returned no output images.")
            paths, metadata_manifest_path = _write_generated_images(Path(project.canonical_path), generated)
            if reservation is not None:
                settlement_error = None
                try:
                    settled = billing_meter.settle_native(
                        reservation,
                        len(generated),
                        note="文生图生成用量",
                    )
                except Exception as exc:
                    settled = False
                    settlement_error = str(exc)
                if not settled:
                    try:
                        billing_meter.release(reservation)
                    except Exception:
                        pass
                    root = Path(project.canonical_path).resolve()
                    for path in paths:
                        try:
                            (root / path).unlink(missing_ok=True)
                        except OSError:
                            pass
                    if metadata_manifest_path:
                        try:
                            (root / metadata_manifest_path).unlink(missing_ok=True)
                        except OSError:
                            pass
                    reservation = None
                    return {
                        "ok": False,
                        "error": {
                            "code": "billing_settlement_failed",
                            "message": settlement_error or "The image usage reservation was no longer available for settlement.",
                        },
                    }
                reservation = None
        except ImageGenerationError as exc:
            if reservation is not None:
                try:
                    billing_meter.release(reservation)
                except Exception:
                    pass
            return {
                "ok": False,
                "error": {"code": exc.code, "message": str(exc)},
            }
        except (ValueError, httpx.InvalidURL) as exc:
            if reservation is not None:
                try:
                    billing_meter.release(reservation)
                except Exception:
                    pass
            return {
                "ok": False,
                "error": {
                    "code": "invalid_configuration",
                    "message": "The configured image-generation endpoint is invalid.",
                },
            }
        except Exception as exc:
            if reservation is not None:
                try:
                    billing_meter.release(reservation)
                except Exception:
                    pass
            return {
                "ok": False,
                "error": {"code": "generation_failed", "message": str(exc)},
            }
        image_results = [
            {
                "path": path,
                "media_type": image.media_type,
                "width": image.width,
                "height": image.height,
                **({"metadata": image.metadata} if image.metadata else {}),
            }
            for path, image in zip(paths, generated)
        ]
        result = {
            "ok": True,
            "provider": profile["provider"],
            "profile_id": profile["id"],
            "model": profile["model"],
            "image_count": len(image_results),
            "paths": paths,
            "images": image_results,
        }
        if metadata_manifest_path:
            result["metadata_manifest_path"] = metadata_manifest_path
        if batch_errors:
            result["requested_image_count"] = image_count
            result["errors"] = batch_errors
            result["partial"] = True
        if separate_image_requests:
            result["requested_image_count"] = image_count
            result["generation_mode"] = "separate_single_image_requests"
        if image_results:
            result.update(image_results[0])
        return result

    profiles_tool = StructuredTool.from_function(
        func=list_image_generation_profiles,
        name=IMAGE_GENERATION_PROFILES_TOOL_NAME,
        description=(
            "Read the configured image-generation profiles without generating an image. Returns each provider, endpoint name, "
            "currently selected model, available model IDs, and which profile is active. Does not return API keys or other credentials. "
            "For a simple question about the default endpoint, answer with only the active provider, endpoint name, and selected model. "
            "Use the complete profiles list only when the user asks to compare or list configurations."
        ),
    )
    tool = StructuredTool.from_function(
        func=generate_image,
        name=IMAGE_GENERATION_TOOL_NAME,
        args_schema=ImageGenerationInput,
        description=(
            "Generate or edit images and save every result in the current project. Uses the active image profile and its selected model by default. "
            "Use reference_images with attachment IDs from list_attachments, project-relative paths, or user-provided absolute image paths to edit or fuse images. "
            "Set image_count for output variations where supported. Set decompose_layers only when the user wants separately editable layers from one reference image. "
            "Provider/model limits differ and are reported by the tool. Set model to a provider alias such as Qwen, a profile ID or name, or a model ID in that profile's list. Provider aliases use that profile's selected model even when it is inactive."
        ),
    )
    return ToolBundle.combine(
        ToolBundle.from_tools(
            [tool],
            source=BUILTIN_TOOL_SOURCE,
            requires_approval=True,
        ),
        ToolBundle.from_tools(
            [profiles_tool],
            source=BUILTIN_TOOL_SOURCE,
            requires_approval=False,
        ),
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
