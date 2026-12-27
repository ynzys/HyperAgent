from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, replace
import json
import ssl
from threading import Lock
from urllib.parse import urlsplit, urlunsplit

import certifi
import httpx

from .models import ModelProvider, RequestProtocol, TransportMode, normalize_model_provider, normalize_transport_settings

_model_tls_lock = Lock()
_model_tls_context: ssl.SSLContext | None = None


def default_model_tls_context() -> ssl.SSLContext:
    """Reuse HTTPX's default CA bundle for clients that ignore environment settings."""
    global _model_tls_context
    with _model_tls_lock:
        if _model_tls_context is None:
            _model_tls_context = ssl.create_default_context(cafile=certifi.where())
        return _model_tls_context


@dataclass(frozen=True)
class DiscoveredModel:
    """Best-effort metadata returned by a provider model-list endpoint."""

    model_id: str
    context_window: int | None = None
    vision_input: bool | None = None
    provider_output_limit: int | None = None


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
    else:
        kwargs["trust_env"] = False
        kwargs["verify"] = default_model_tls_context()
        if mode is TransportMode.PROXY:
            kwargs["proxy"] = configured_proxy_url

    with httpx.Client(**kwargs) as client:
        yield client


_ROUTE_PRESENT = "present"
_ROUTE_GATED = "gated"
_ROUTE_ABSENT = "absent"
_ROUTE_UNKNOWN = "unknown"

PROBE_SINGLE = "single"
PROBE_BOTH = "both"
PROBE_UNDETERMINED = "undetermined"
PROBE_UNSUPPORTED = "unsupported"

# The two OpenAI-compatible request surfaces a saved Profile can select.
_PROTOCOL_PROBE_PATHS: tuple[tuple[RequestProtocol, str], ...] = (
    (RequestProtocol.CHAT_COMPLETIONS, "chat/completions"),
    (RequestProtocol.RESPONSES, "responses"),
)

# A path that cannot exist. Some gateways validate the request body before they
# match a route, so they reject an empty body on this path exactly as they do on
# a real one; that control is what separates "the route rejected the body" from
# "the gateway rejects every body".
_ROUTE_PROBE_CONTROL_PATH = "hyperagent-route-probe-not-a-route"

# A gateway that authenticates before routing answers every path with the same
# rejection, so these say nothing about whether the route itself exists.
_GATED_PROBE_STATUSES = frozenset({401, 403})
_INCONCLUSIVE_PROBE_STATUSES = frozenset({407, 408, 429})


@dataclass(frozen=True)
class ProtocolProbe:
    """Which request protocol this endpoint should be configured with."""

    protocol: RequestProtocol | None
    outcome: str


def _probe_route(client: httpx.Client, endpoint: str, api_key: str) -> str:
    """Classify one request-protocol route without running any inference.

    An empty JSON body is rejected by the route's own parameter validation when
    the route exists: the endpoint answers 4xx with a JSON API error. A relay
    that does not implement the route answers with its own 404, or with a
    non-JSON page such as a single-page-app fallback.

    A JSON auth rejection is weaker evidence: it proves the request reached the
    endpoint's API layer, but a gateway that authenticates before routing
    returns the same answer for paths it does not serve.
    """

    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    try:
        response = client.post(endpoint, headers=headers, json={})
    except httpx.HTTPError:
        return _ROUTE_UNKNOWN

    status = response.status_code
    if status in _INCONCLUSIVE_PROBE_STATUSES or status >= 500:
        return _ROUTE_UNKNOWN
    is_json = "json" in response.headers.get("content-type", "").lower()
    if status in _GATED_PROBE_STATUSES:
        return _ROUTE_GATED if is_json else _ROUTE_UNKNOWN
    if status == 404 or not is_json:
        return _ROUTE_ABSENT
    if 400 <= status < 500:
        # The route's own request validation rejected the empty body. Providers
        # answer 400 or 422 depending on their framework.
        try:
            payload = response.json()
        except (json.JSONDecodeError, ValueError):
            return _ROUTE_ABSENT
        return _ROUTE_PRESENT if isinstance(payload, dict) else _ROUTE_ABSENT
    return _ROUTE_UNKNOWN


def _recommend_protocol(chat: str, responses: str) -> tuple[RequestProtocol | None, str]:
    """Prefer Responses whenever the endpoint is proven to serve it.

    An endpoint that only proves one route is still enough to configure the
    Profile correctly, because the other route is then answered by the relay's
    own fallback page, which the model client can only report as an empty
    stream. When both routes answer, Responses is preferred.
    """

    if responses == _ROUTE_PRESENT:
        return RequestProtocol.RESPONSES, PROBE_BOTH if chat == _ROUTE_PRESENT else PROBE_SINGLE
    if responses == _ROUTE_GATED and chat == _ROUTE_ABSENT:
        return RequestProtocol.RESPONSES, PROBE_SINGLE
    if chat == _ROUTE_PRESENT and responses == _ROUTE_ABSENT:
        return RequestProtocol.CHAT_COMPLETIONS, PROBE_SINGLE
    if chat == _ROUTE_GATED and responses == _ROUTE_ABSENT:
        return RequestProtocol.CHAT_COMPLETIONS, PROBE_SINGLE
    return None, PROBE_UNDETERMINED


def probe_request_protocol(
    base_url: str,
    api_key: str = "",
    *,
    transport_mode: TransportMode | str | None = TransportMode.SYSTEM,
    proxy_url: str | None = None,
) -> ProtocolProbe:
    """Probe which request protocol this endpoint serves.

    The probe sends no model request, so it costs no tokens and works without an
    API key: a JSON auth rejection still proves the route reached the endpoint's
    API layer. A gateway that authenticates before routing hides that difference,
    and a gateway that validates the body before routing rejects a path that
    cannot exist just like a real one. Both are reported as
    `PROBE_UNDETERMINED` instead of a guess.
    """

    normalized = normalize_base_url(base_url)
    if not normalized:
        return ProtocolProbe(None, PROBE_UNDETERMINED)
    try:
        with model_http_client(transport_mode, proxy_url, timeout=httpx.Timeout(10.0, connect=5.0)) as client:
            verdicts = {
                protocol: _probe_route(client, f"{normalized}/{path}", api_key)
                for protocol, path in _PROTOCOL_PROBE_PATHS
            }
            control = _probe_route(client, f"{normalized}/{_ROUTE_PROBE_CONTROL_PATH}", api_key)
    except httpx.HTTPError:
        return ProtocolProbe(None, PROBE_UNDETERMINED)

    if control != _ROUTE_ABSENT:
        # The endpoint treats a path that cannot exist the same way it treats a
        # real one, so a rejected body proves nothing about the route.
        return ProtocolProbe(None, PROBE_UNDETERMINED)

    protocol, outcome = _recommend_protocol(
        verdicts[RequestProtocol.CHAT_COMPLETIONS],
        verdicts[RequestProtocol.RESPONSES],
    )
    return ProtocolProbe(protocol, outcome)


def _positive_integer(item: dict[str, object], names: tuple[str, ...]) -> int | None:
    for name in names:
        value = item.get(name)
        if isinstance(value, int) and not isinstance(value, bool) and value > 0:
            return value
    return None


def _output_limit(item: dict[str, object], *fields: str) -> int | None:
    value = _positive_integer(item, fields)
    return value if value is not None and value <= 2**53 - 1 else None


_IMAGE_MODALITY = "image"


def _image_input(item: dict[str, object]) -> bool | None:
    """Read whether the endpoint advertises image input for one model.

    Relays publish the modality list either at the top level (`input_modalities`)
    or nested under `architecture`, and the entries are not ordered, so the check
    is a membership test. `None` means the endpoint said nothing, which is not
    the same answer as "no image support".
    """

    modalities = item.get("input_modalities")
    if not isinstance(modalities, list):
        architecture = item.get("architecture")
        modalities = architecture.get("input_modalities") if isinstance(architecture, dict) else None
    if not isinstance(modalities, list):
        return None
    return any(isinstance(value, str) and value.strip().lower() == _IMAGE_MODALITY for value in modalities)


def builtin_vision_input(provider: ModelProvider | str | None, model_id: str) -> bool | None:
    """Read image support from the provider package's built-in model profile.

    LangChain ships a profile table per provider package, keyed by the exact
    model identifier, and that table covers names a relay never advertises. The
    lookup is private API, so a renamed or removed helper only costs the answer.
    """

    normalized_provider = normalize_model_provider(provider)
    try:
        if normalized_provider is ModelProvider.ANTHROPIC:
            from langchain_anthropic.chat_models import _get_default_model_profile
        elif normalized_provider is ModelProvider.OPENAI_COMPATIBLE:
            from langchain_openai.chat_models.base import _get_default_model_profile
        else:
            return None
        profile = _get_default_model_profile(model_id)
    except Exception:  # noqa: BLE001 - a missing private helper is not a discovery failure
        return None
    value = profile.get("image_inputs") if isinstance(profile, dict) else None
    return value if isinstance(value, bool) else None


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
            vision_input=_image_input(item),
        )
        existing = discovered.get(model_id)
        discovered[model_id] = DiscoveredModel(
            model_id=model_id,
            context_window=candidate.context_window if candidate.context_window is not None else (existing.context_window if existing else None),
            vision_input=candidate.vision_input if candidate.vision_input is not None else (existing.vision_input if existing else None),
            provider_output_limit=_output_limit(item, "max_output_tokens", "max_completion_tokens")
            or (existing.provider_output_limit if existing else None),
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
        output_limit = None
        if isinstance(item, dict):
            raw_model_id = item.get("id")
            model_id = raw_model_id.strip() if isinstance(raw_model_id, str) else ""
            context_window = _positive_integer(item, ("max_input_tokens", "context_window", "context_length", "max_context_length"))
            output_limit = _output_limit(item, "max_tokens", "max_output_tokens")
        if model_id:
            existing = discovered.get(model_id)
            discovered[model_id] = DiscoveredModel(
                model_id=model_id,
                context_window=context_window if context_window is not None else (existing.context_window if existing else None),
                provider_output_limit=output_limit or (existing.provider_output_limit if existing else None),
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
            provider_output_limit=_output_limit(item, "outputTokenLimit") or (existing.provider_output_limit if existing else None),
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
        models = fetch_openai_model_catalog(
            base_url,
            api_key,
            transport_mode=transport_mode,
            proxy_url=proxy_url,
        )
    elif normalized_provider is ModelProvider.ANTHROPIC:
        models = fetch_anthropic_model_catalog(
            base_url,
            api_key,
            transport_mode=transport_mode,
            proxy_url=proxy_url,
        )
    elif normalized_provider is ModelProvider.GOOGLE_GENAI:
        models = fetch_google_genai_model_catalog(
            base_url,
            api_key,
            transport_mode=transport_mode,
            proxy_url=proxy_url,
        )
    else:
        raise ValueError(f"Model discovery is not supported for provider {normalized_provider.value}")

    # Most endpoints publish no modality information, so a model the relay says
    # nothing about falls back to the provider package's own profile table. A
    # model neither source knows stays unknown rather than becoming "no images".
    return [
        model
        if model.vision_input is not None
        else replace(model, vision_input=builtin_vision_input(normalized_provider, model.model_id))
        for model in models
    ]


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
