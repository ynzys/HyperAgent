from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
import json

import httpx

from .models import TransportMode, normalize_transport_settings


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


def fetch_openai_models(
    base_url: str,
    api_key: str,
    *,
    transport_mode: TransportMode | str | None = TransportMode.SYSTEM,
    proxy_url: str | None = None,
) -> list[str]:
    """Fetch the OpenAI-compatible /models resource and return model IDs."""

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
    model_ids = [item.get("id") if isinstance(item, dict) else item for item in items]
    models = sorted({model_id.strip() for model_id in model_ids if isinstance(model_id, str) and model_id.strip()})
    if not models:
        raise ValueError("Model discovery returned no model IDs. You can still enter a model name manually.")
    return models
