from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
import json

import httpx

from .models import TransportMode, normalize_transport_settings


@dataclass(frozen=True)
class DiscoveredModel:
    """Best-effort metadata returned by an OpenAI-compatible model endpoint."""

    model_id: str
    context_window: int | None = None


def normalize_base_url(value: str) -> str:
    return value.strip().rstrip("/")


@contextmanager
def model_http_client(
    transport_mode: TransportMode | str | None = TransportMode.SYSTEM,
    proxy_url: str | None = None,
    *,
    timeout: httpx.TimeoutTypes | None = None,
    event_hooks: dict[str, list[Callable[..., object]]] | None = None,
) -> Iterator[httpx.Client]:
    """Create one scoped client for an OpenAI-compatible operation.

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
