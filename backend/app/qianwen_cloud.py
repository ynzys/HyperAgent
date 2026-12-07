from __future__ import annotations

from urllib.parse import urlsplit, urlunsplit


QIANWEN_CLOUD_API_BASE_URL = "https://maas.qianwenaiapi.com/api/v1"
QIANWEN_CLOUD_BEIJING_API_BASE_URL = "https://cn-beijing.maas.qianwenaiapi.com/api/v1"
QIANWEN_CLOUD_COMPATIBLE_API_SUFFIX = "/compatible-mode/v1"
QIANWEN_CLOUD_NATIVE_API_SUFFIX = "/api/v1"
QIANWEN_CLOUD_NATIVE_ENDPOINT_SUFFIXES = (
    "/api/v1/services/aigc/multimodal-generation/generation",
    "/api/v1/services/aigc/video-generation/video-synthesis",
    "/compatible-mode/v1/images/generations",
)
QIANWEN_CLOUD_LEGACY_API_SUFFIXES = (
    "/compatible-mode/v1",
    "/api/v1",
    "/v1",
)


def normalize_qianwen_cloud_api_base_url(value: str) -> str:
    """Normalize Qwen Cloud native API paths without changing their region host."""
    endpoint = value.strip().rstrip("/")
    try:
        parsed = urlsplit(endpoint)
        hostname = (parsed.hostname or "").lower().rstrip(".")
        port = parsed.port
    except ValueError:
        return endpoint

    if (
        parsed.scheme.lower() not in {"http", "https"}
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
    ):
        return endpoint
    if hostname != "maas.qianwenaiapi.com" and not hostname.endswith(".maas.qianwenaiapi.com"):
        return endpoint

    netloc = f"{hostname}:{port}" if port is not None else hostname
    path = parsed.path.rstrip("/")
    for suffix in (
        *QIANWEN_CLOUD_NATIVE_ENDPOINT_SUFFIXES,
        *QIANWEN_CLOUD_LEGACY_API_SUFFIXES,
    ):
        if path.endswith(suffix):
            path = path.removesuffix(suffix).rstrip("/")
            break
    api_path = f"{path}{QIANWEN_CLOUD_NATIVE_API_SUFFIX}"
    return urlunsplit((parsed.scheme.lower(), netloc, api_path, "", ""))
