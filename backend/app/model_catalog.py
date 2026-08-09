from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
import json
from urllib.parse import urlsplit, urlunsplit

import httpx

from .models import ModelProvider, TransportMode, normalize_model_provider, normalize_transport_settings


@dataclass(frozen=True)
class DiscoveredModel:
    """Best-effort metadata returned by a provider model-list endpoint."""

    model_id: str
    context_window: int | None = None


def normalize_base_url(value: str) -> str:
    return value.strip().rstrip("/")


def _versioned_endpoint(base_url: str, version: str, suffix: str) -> str:
    """Append a versioned REST suffix without duplicating an existing version."""

    normalized = normalize_base_url(base_url)
    parsed = urlsplit(normalized)
    segments = [segment for segment in parsed.path.split("/") if segment]
    if segments and segments[-1].lower() == version.lower():
        path = "/" + "/".join([*segments, suffix])
    else:
        path = "/" + "/".join([*segments, version, suffix])
    return urlunsplit((parsed.scheme, parsed.netloc, path, parsed.query, parsed.fragment))


@contextmanager
def model_http_client(
    transport_mode: TransportMode | str | None = TransportMode.SYSTEM,
    proxy_url: str | None = None,
    *,
    timeout: httpx.TimeoutTypes | None = None,
    event_hooks: dict[str, list[Callable[..., object]]] | None = None,
) -> Iterator[httpx.Client]:
    """Create one scoped client for a provider operation.

    The process environment is consulted only in `system` mode. `direct` and
    `proxy` therefore cannot accidentally alter other profiles or the Runtime.
    """

    mode, configured_proxy_url = normalize_transport_settings(transport_mode, proxy_url)
    kwargs: dict[str, object] = {}
    if timeout is not None:
        kwargs["timeout"] = timeout
    if event_hooks is not None:
        kwargs["event_hooks"] = event_hooks
    if mode is TransportMode.SYSTEM:
        kwargs["trust_env"] = True
    elif mode is TransportMode.DIRECT:
        kwargs["trust_env"] = False
    else:
        kwargs["proxy"] = configured_proxy_url
        kwargs["trust_env"] = False

    with httpx.Client(**kwargs) as client:
        yield client


def _positive_integer(item: dict[str, object], names: tuple[str, ...]) -> int | None:
    for name in names:
        value = item.get(name)
        if isinstance(value, int) and not isinstance(value, bool) and value > 0:
            return value
    return None


def fetch_openai_model_catalog(
    base_url: str,
    api_key: str,
    *,
    transport_mode: TransportMode | str | None = TransportMode.SYSTEM,
    proxy_url: str | None = None,
) -> list[DiscoveredModel]:
    """Fetch model IDs plus any explicitly advertised context-window metadata."""

    endpoint = f"{normalize_base_url(base_url)}/models"
    try:
        with model_http_client(transport_mode, proxy_url, timeout=15.0) as client:
            response = client.get(endpoint, headers={"Authorization": f"Bearer {api_key}", "Accept": "application/json"})
            response.raise_for_status()
    except httpx.HTTPStatusError as exc:
        raise ValueError(f"Model discovery failed ({exc.response.status_code})") from exc
    except httpx.HTTPError as exc:
        raise ValueError("Model discovery could not reach the API URL") from exc

    try:
        payload = response.json()
    except (json.JSONDecodeError, ValueError) as exc:
        raise ValueError("Model discovery returned an invalid response") from exc

    items = payload.get("data", []) if isinstance(payload, dict) else []
    discovered: dict[str, DiscoveredModel] = {}
    for item in items:
        if isinstance(item, str):
            model_id = item.strip()
            item = {}
        elif isinstance(item, dict):
            raw_model_id = item.get("id")
            model_id = raw_model_id.strip() if isinstance(raw_model_id, str) else ""
        else:
            continue
        if not model_id:
            continue
        candidate = DiscoveredModel(
            model_id=model_id,
            context_window=_positive_integer(item, ("context_window", "context_length", "max_context_length", "max_model_len")),
        )
        existing = discovered.get(model_id)
        discovered[model_id] = DiscoveredModel(
            model_id=model_id,
            context_window=candidate.context_window if candidate.context_window is not None else (existing.context_window if existing else None),
        )

    models = [discovered[model_id] for model_id in sorted(discovered)]
    if not models:
        raise ValueError("Model discovery returned no model IDs. You can still enter a model name manually.")
    return models


def fetch_anthropic_model_catalog(
    base_url: str,
    api_key: str,
    *,
    transport_mode: TransportMode | str | None = TransportMode.SYSTEM,
    proxy_url: str | None = None,
) -> list[DiscoveredModel]:
    """Fetch Claude model IDs from an Anthropic-native model endpoint."""

    endpoint = _versioned_endpoint(base_url, "v1", "models")
    try:
        with model_http_client(transport_mode, proxy_url, timeout=15.0) as client:
            response = client.get(
                endpoint,
                params={"limit": 1000},
                headers={
                    "x-api-key": api_key,
                    "anthropic-version": "2023-06-01",
                    "Accept": "application/json",
                },
            )
            response.raise_for_status()
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code == 404:
            raise ValueError(
                "Model discovery failed (404). This Anthropic-compatible endpoint may not provide a model list; "
                "add the model ID manually."
            ) from exc
        raise ValueError(f"Model discovery failed ({exc.response.status_code})") from exc
    except httpx.HTTPError as exc:
        raise ValueError("Model discovery could not reach the API URL") from exc

    try:
        payload = response.json()
    except (json.JSONDecodeError, ValueError) as exc:
        raise ValueError("Model discovery returned an invalid response") from exc

    items = payload.get("data", []) if isinstance(payload, dict) else []
    discovered: dict[str, DiscoveredModel] = {}
    for item in items:
        model_id = item.strip() if isinstance(item, str) else ""
        context_window = None
        if isinstance(item, dict):
            raw_model_id = item.get("id")
            model_id = raw_model_id.strip() if isinstance(raw_model_id, str) else ""
            context_window = _positive_integer(item, ("max_input_tokens", "context_window", "context_length", "max_context_length"))
        if model_id:
            existing = discovered.get(model_id)
            discovered[model_id] = DiscoveredModel(
                model_id=model_id,
                context_window=context_window if context_window is not None else (existing.context_window if existing else None),
            )

    models = [discovered[model_id] for model_id in sorted(discovered)]
    if not models:
        raise ValueError("Model discovery returned no model IDs. You can still enter a model name manually.")
    return models


def _google_model_id(name: object) -> str:
    if not isinstance(name, str):
        return ""
    model_id = name.strip()
    if model_id.startswith("models/"):
        return model_id.removeprefix("models/").strip()
    return model_id


def fetch_google_genai_model_catalog(
    base_url: str,
    api_key: str,
    *,
    transport_mode: TransportMode | str | None = TransportMode.SYSTEM,
    proxy_url: str | None = None,
) -> list[DiscoveredModel]:
    """Fetch Gemini model IDs from a Google GenAI-compatible model endpoint."""

    endpoint = _versioned_endpoint(base_url, "v1beta", "models")
    try:
        with model_http_client(transport_mode, proxy_url, timeout=15.0) as client:
            response = client.get(
                endpoint,
                params={"pageSize": 1000},
                headers={
                    "x-goog-api-key": api_key,
                    "Accept": "application/json",
                },
            )
            response.raise_for_status()
    except httpx.HTTPStatusError as exc:
        raise ValueError(f"Model discovery failed ({exc.response.status_code})") from exc
    except httpx.HTTPError as exc:
        raise ValueError("Model discovery could not reach the API URL") from exc

    try:
        payload = response.json()
    except (json.JSONDecodeError, ValueError) as exc:
        raise ValueError("Model discovery returned an invalid response") from exc

    items = payload.get("models", []) if isinstance(payload, dict) else []
    discovered: dict[str, DiscoveredModel] = {}
    for item in items:
        if not isinstance(item, dict):
            continue
        methods = item.get("supportedGenerationMethods")
        if isinstance(methods, list) and "generateContent" not in methods:
            continue
        model_id = _google_model_id(item.get("name"))
        if not model_id:
            continue
        existing = discovered.get(model_id)
        candidate = DiscoveredModel(
            model_id=model_id,
            context_window=_positive_integer(item, ("inputTokenLimit", "context_window", "context_length", "max_context_length")),
        )
        discovered[model_id] = DiscoveredModel(
            model_id=model_id,
            context_window=candidate.context_window if candidate.context_window is not None else (existing.context_window if existing else None),
        )

    models = [discovered[model_id] for model_id in sorted(discovered)]
    if not models:
        raise ValueError("Model discovery returned no model IDs. You can still enter a model name manually.")
    return models


def fetch_provider_model_catalog(
    provider: ModelProvider | str | None,
    base_url: str,
    api_key: str,
    *,
    transport_mode: TransportMode | str | None = TransportMode.SYSTEM,
    proxy_url: str | None = None,
) -> list[DiscoveredModel]:
    """Fetch model IDs for any supported profile provider."""

    normalized_provider = normalize_model_provider(provider)
    if normalized_provider is ModelProvider.OPENAI_COMPATIBLE:
        return fetch_openai_model_catalog(
            base_url,
            api_key,
            transport_mode=transport_mode,
            proxy_url=proxy_url,
        )
    if normalized_provider is ModelProvider.ANTHROPIC:
        return fetch_anthropic_model_catalog(
            base_url,
            api_key,
            transport_mode=transport_mode,
            proxy_url=proxy_url,
        )
    if normalized_provider is ModelProvider.GOOGLE_GENAI:
        return fetch_google_genai_model_catalog(
            base_url,
            api_key,
            transport_mode=transport_mode,
            proxy_url=proxy_url,
        )
    raise ValueError(f"Model discovery is not supported for provider {normalized_provider.value}")


def fetch_openai_models(
    base_url: str,
    api_key: str,
    *,
    transport_mode: TransportMode | str | None = TransportMode.SYSTEM,
    proxy_url: str | None = None,
) -> list[str]:
    """Compatibility helper for callers that only need the model IDs."""

    return [
        model.model_id
        for model in fetch_openai_model_catalog(
            base_url,
            api_key,
            transport_mode=transport_mode,
            proxy_url=proxy_url,
        )
    ]
