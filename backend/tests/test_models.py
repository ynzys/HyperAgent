"""Tests for model validation and normalization utilities."""

import pytest
from app.models import (
    ContextSettings,
    DEFAULT_AUTO_COMPACT_THRESHOLD,
    ModelProvider,
    RequestProtocol,
    RuntimeEvent,
    RuntimeEventKind,
    TransportMode,
    normalize_auto_compact_threshold,
    normalize_model_provider,
    normalize_request_protocol,
    normalize_request_protocol_for_provider,
    normalize_transport_settings,
)


class TestNormalizeModelProvider:
    def test_valid_provider_aliases(self):
        assert normalize_model_provider("openai") is ModelProvider.OPENAI_COMPATIBLE
        assert normalize_model_provider("openai-compatible") is ModelProvider.OPENAI_COMPATIBLE
        assert normalize_model_provider("claude") is ModelProvider.ANTHROPIC
        assert normalize_model_provider("gemini") is ModelProvider.GOOGLE_GENAI

    def test_none_defaults_to_openai_compatible(self):
        assert normalize_model_provider(None) is ModelProvider.OPENAI_COMPATIBLE

    def test_invalid_provider_raises(self):
        with pytest.raises(ValueError, match="Model provider must be one of"):
            normalize_model_provider("bedrock")


class TestNormalizeRequestProtocol:
    def test_valid_explicit_value(self):
        assert normalize_request_protocol("chat_completions") is RequestProtocol.CHAT_COMPLETIONS
        assert normalize_request_protocol("responses") is RequestProtocol.RESPONSES
        assert normalize_request_protocol("provider_native") is RequestProtocol.PROVIDER_NATIVE

    def test_none_defaults_to_chat_completions(self):
        assert normalize_request_protocol(None) is RequestProtocol.CHAT_COMPLETIONS

    def test_empty_string_defaults_to_chat_completions(self):
        assert normalize_request_protocol("") is RequestProtocol.CHAT_COMPLETIONS

    def test_invalid_value_raises(self):
        with pytest.raises(ValueError, match="Request protocol must be one of"):
            normalize_request_protocol("invalid_protocol")

    def test_accepts_enum_instance(self):
        assert normalize_request_protocol(RequestProtocol.CHAT_COMPLETIONS) is RequestProtocol.CHAT_COMPLETIONS

    def test_openai_compatible_rejects_provider_native_marker(self):
        with pytest.raises(ValueError, match="provider_native"):
            normalize_request_protocol_for_provider(ModelProvider.OPENAI_COMPATIBLE, "provider_native")

    def test_provider_native_profiles_use_provider_native_marker(self):
        assert normalize_request_protocol_for_provider(ModelProvider.ANTHROPIC, "responses") is RequestProtocol.PROVIDER_NATIVE
        assert normalize_request_protocol_for_provider(ModelProvider.GOOGLE_GENAI, "chat_completions") is RequestProtocol.PROVIDER_NATIVE


class TestNormalizeTransportSettings:
    def test_system_mode_discards_proxy(self):
        mode, url = normalize_transport_settings("system", "http://proxy:8080")
        assert mode is TransportMode.SYSTEM
        assert url == ""

    def test_system_mode_with_empty_proxy(self):
        mode, url = normalize_transport_settings("system", "")
        assert mode is TransportMode.SYSTEM
        assert url == ""

    def test_direct_mode_discards_proxy(self):
        mode, url = normalize_transport_settings("direct", "http://proxy:8080")
        assert mode is TransportMode.DIRECT
        assert url == ""

    def test_proxy_mode_keeps_valid_url(self):
        mode, url = normalize_transport_settings("proxy", "http://127.0.0.1:7890")
        assert mode is TransportMode.PROXY
        assert url == "http://127.0.0.1:7890"

    def test_proxy_mode_strips_whitespace(self):
        mode, url = normalize_transport_settings("proxy", "  http://proxy:7890  ")
        assert url == "http://proxy:7890"

    def test_proxy_mode_requires_url(self):
        with pytest.raises(ValueError, match="A proxy URL is required"):
            normalize_transport_settings("proxy", "")

    def test_proxy_mode_rejects_credentials_in_url(self):
        with pytest.raises(ValueError, match="Proxy URL must not include"):
            normalize_transport_settings("proxy", "http://user:pass@proxy:8080")

    def test_proxy_mode_rejects_non_http_scheme(self):
        with pytest.raises(ValueError, match="Proxy URL must be a valid HTTP"):
            normalize_transport_settings("proxy", "ftp://proxy:21")

    def test_proxy_mode_rejects_url_without_host(self):
        with pytest.raises(ValueError, match="Proxy URL must be a valid HTTP"):
            normalize_transport_settings("proxy", "not-a-url")

    def test_invalid_transport_mode_raises(self):
        with pytest.raises(ValueError, match="Transport mode must be one of"):
            normalize_transport_settings("invalid_mode", "")

    def test_none_defaults_to_system(self):
        mode, _url = normalize_transport_settings(None, "")
        assert mode is TransportMode.SYSTEM

    def test_accepts_enum_instance(self):
        mode, url = normalize_transport_settings(TransportMode.PROXY, "http://proxy:8080")
        assert mode is TransportMode.PROXY
        assert url == "http://proxy:8080"


class TestContextSettings:
    def test_defaults_to_the_auto_compact_threshold(self):
        assert ContextSettings().auto_compact_threshold == DEFAULT_AUTO_COMPACT_THRESHOLD
        assert ContextSettings().office_document_max_size_mib == 100

    def test_normalizes_a_valid_threshold(self):
        assert normalize_auto_compact_threshold(0.9) == 0.9
        assert ContextSettings(auto_compact_threshold=0.75).auto_compact_threshold == 0.75

    @pytest.mark.parametrize("value", [20, 50, 100])
    def test_accepts_an_office_document_size_limit(self, value):
        assert ContextSettings(office_document_max_size_mib=value).office_document_max_size_mib == value

    @pytest.mark.parametrize("value", [19, 101, True, "50", 50.5])
    def test_rejects_invalid_office_document_size_limits(self, value):
        with pytest.raises(ValueError):
            ContextSettings(office_document_max_size_mib=value)

    @pytest.mark.parametrize("value", [0, 1, -0.1, 1.1, True, "0.85"])
    def test_rejects_invalid_thresholds(self, value):
        with pytest.raises(ValueError):
            ContextSettings(auto_compact_threshold=value)


class TestRuntimeEventKind:
    def test_known_event_kind_validates_to_the_stable_enum(self):
        event = RuntimeEvent(kind="assistant_delta", payload={"text": "hello"})

        assert event.kind is RuntimeEventKind.ASSISTANT_DELTA
        assert event.model_dump()["kind"] == "assistant_delta"

    @pytest.mark.parametrize(
        "kind",
        [
            "tool.started",
            "tool.completed",
            "tool.failed",
            "capability.snapshot.updated",
        ],
    )
    def test_side_effect_event_kinds_are_stable(self, kind):
        event = RuntimeEvent(kind=kind, payload={})

        assert isinstance(event.kind, RuntimeEventKind)
        assert event.model_dump()["kind"] == kind

    def test_unknown_event_kind_remains_forward_compatible(self):
        event = RuntimeEvent(kind="future_event", payload={})

        assert event.kind == "future_event"
