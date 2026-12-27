import importlib
import json
import os
import sqlite3
import ssl
from pathlib import Path
from datetime import datetime, timezone

import httpx
import pytest
from fastapi.testclient import TestClient

from app.env_store import LocalEnvStore
from app import model_catalog
from app.model_catalog import (
    DiscoveredModel,
    fetch_anthropic_model_catalog,
    fetch_google_genai_model_catalog,
    fetch_openai_model_catalog,
    fetch_openai_models,
    fetch_provider_model_catalog,
    model_http_client,
    probe_request_protocol,
)
from app.models import CapabilitySnapshotV1, ModelCapability, ModelCapabilitySource, ModelParameterConfig, ModelProfile, ModelProvider, ReasoningLevelOption, RequestProtocol, ToolRuntimeSnapshot, TransportMode, VisionInputState, official_base_url_for_provider
from app.store import SCHEMA_VERSION, Store
from app.product import env_name


def test_fresh_database_installs_the_current_schema(tmp_path: Path, monkeypatch):
    monkeypatch.setenv(env_name("DATA_DIR"), str(tmp_path / "data"))
    path = tmp_path / "data" / "foundation.sqlite3"

    store = Store(path)

    assert store.conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
    columns = {row["name"] for row in store.conn.execute("PRAGMA table_info(model_catalog)")}
    assert {"context_window", "vision_input", "capability_source", "vision_source", "temperature", "reasoning_level", "reasoning_level_exclusions_json"} <= columns
    profile_columns = {row["name"] for row in store.conn.execute("PRAGMA table_info(model_profiles)")}
    assert "model_parameter_config_json" in profile_columns
    profile = store.save_profile({"name": "Relay", "model": "relay-model", "base_url": "https://relay.example.test/v1"})
    assert profile.model_parameter_config.temperature_supported is False
    capability = store.save_model_capability(profile.id, "relay-model", context_window=1_000, vision_state=VisionInputState.SUPPORTED)
    assert capability.vision_source is ModelCapabilitySource.MANUAL


def test_model_profile_names_must_be_unique_case_insensitively(tmp_path: Path):
    store = Store(tmp_path / "foundation.sqlite3")
    first = store.save_profile({"name": "Company Endpoint", "model": "model-a"})

    with pytest.raises(ValueError, match="already exists"):
        store.save_profile({"name": "company endpoint", "model": "model-b"})

    renamed = store.save_profile({
        "id": first.id,
        "name": "Renamed Endpoint",
        "model": "model-a",
    })
    assert renamed.name == "Renamed Endpoint"


def test_migration_renames_legacy_duplicate_model_profile_names(tmp_path: Path):
    path = tmp_path / "foundation.sqlite3"
    store = Store(path)
    first = store.save_profile({"name": "Shared Endpoint", "model": "model-a"})
    second = store.save_profile({"name": "Other Endpoint", "model": "model-b"})
    store.conn.execute("DROP INDEX idx_model_profiles_name_unique")
    store.conn.execute("UPDATE model_profiles SET name = ' shared endpoint ' WHERE id = ?", (second.id,))
    store.conn.commit()
    store.close()

    migrated = Store(path)

    assert migrated.profile_or_raise(first.id).name == "Shared Endpoint"
    assert migrated.profile_or_raise(second.id).name == "shared endpoint (2)"
    assert migrated.profile_or_raise(second.id).model == "model-b"
    with pytest.raises(sqlite3.IntegrityError):
        migrated.conn.execute(
            "INSERT INTO model_profiles (id, name, name_key, provider, base_url, model, api_key_env, temperature, "
            "request_protocol, transport_mode, proxy_url, model_parameter_config_json, is_default, created_at, updated_at) "
            "SELECT 'duplicate-id', name, name_key, provider, base_url, 'model-c', api_key_env, temperature, "
            "request_protocol, transport_mode, proxy_url, model_parameter_config_json, 0, created_at, updated_at "
            "FROM model_profiles WHERE id = ?",
            (first.id,),
        )


def test_supplier_model_parameter_config_and_model_defaults_round_trip(tmp_path: Path):
    path = tmp_path / "foundation.sqlite3"
    store = Store(path)
    profile = store.save_profile({
        "name": "Reasoning gateway",
        "model": "reasoning-model",
        "temperature": 0.4,
        "model_parameter_config": {
            "temperature_supported": True,
            "temperature_min": 0,
            "temperature_max": 1,
            "temperature_step": 0.05,
            "shared_parameters": {"include_thoughts": True},
            "reasoning_levels": [{
                "id": "deep",
                "label": "Deep",
                "parameters": {"reasoning_effort": "high"},
            }],
        },
    })
    capability = store.save_model_capability(
        profile.id,
        "reasoning-model",
        context_window=32_000,
        temperature=0.7,
        reasoning_level="deep",
    )

    assert profile.model_parameter_config.reasoning_levels_for_protocol(profile.request_protocol)[0].parameters == {"reasoning_effort": "high"}
    assert capability.temperature == 0.7
    assert capability.reasoning_levels_by_protocol["chat_completions"] == "deep"
    store.close()

    reopened = Store(path)
    saved_profile = reopened.profile_or_raise(profile.id)
    saved_capability = reopened.model_capability_for_profile(profile.id, "reasoning-model")
    assert saved_profile.model_parameter_config.temperature_max == 1
    assert saved_profile.model_parameter_config.shared_parameters == {"include_thoughts": True}
    assert saved_profile.model_parameter_config.reasoning_levels_for_protocol(saved_profile.request_protocol)[0].id == "deep"
    assert saved_capability.temperature == 0.7
    assert saved_capability.reasoning_levels_by_protocol["chat_completions"] == "deep"


def test_model_parameter_config_defaults_shared_parameters_for_legacy_profiles():
    config = ModelParameterConfig.model_validate({
        "reasoning_levels": [{"id": "high", "label": "High", "parameters": {"thinking_level": "high"}}],
    })

    assert config.shared_parameters == {}
    assert config.anthropic_shared_parameters == {}


def test_anthropic_shared_parameters_persist_independently_from_gemini_parameters(tmp_path: Path):
    store = Store(tmp_path / "foundation.sqlite3")
    profile = store.save_profile({
        "name": "Anthropic",
        "provider": "anthropic",
        "model": "claude-sonnet-5-5",
        "model_parameter_config": {
            "shared_parameters": {"include_thoughts": True},
            "anthropic_shared_parameters": {
                "thinking": {"type": "adaptive", "display": "summarized"},
            },
        },
    })

    assert profile.model_parameter_config.shared_parameters == {"include_thoughts": True}
    assert profile.model_parameter_config.anthropic_shared_parameters == {
        "thinking": {"type": "adaptive", "display": "summarized"},
    }
    store.close()

    reopened = Store(tmp_path / "foundation.sqlite3")
    saved_profile = reopened.profile_or_raise(profile.id)
    assert saved_profile.model_parameter_config.anthropic_shared_parameters == {
        "thinking": {"type": "adaptive", "display": "summarized"},
    }
    reopened.close()


def test_anthropic_shared_parameters_reject_connection_overrides():
    with pytest.raises(ValueError):
        ModelParameterConfig.model_validate({
            "anthropic_shared_parameters": {"temperature": 0.2},
        })


def test_anthropic_profile_moves_existing_thinking_setting_out_of_reasoning_levels(tmp_path: Path):
    store = Store(tmp_path / "foundation.sqlite3")
    thinking = {"type": "adaptive", "display": "summarized"}
    profile = store.save_profile({
        "name": "Anthropic",
        "provider": "anthropic",
        "model": "claude-sonnet-5-5",
        "model_parameter_config": {
            "reasoning_levels": [
                {"id": "low", "label": "Low", "parameters": {"output_config": {"effort": "low"}}},
                {"id": "medium", "label": "Medium", "parameters": {
                    "thinking": thinking,
                    "output_config": {"effort": "medium"},
                }},
            ],
        },
    })

    assert profile.model_parameter_config.anthropic_shared_parameters == {"thinking": thinking}
    assert [level.parameters for level in profile.model_parameter_config.reasoning_levels] == [
        {"output_config": {"effort": "low"}},
        {"output_config": {"effort": "medium"}},
    ]


def test_google_profile_migrates_common_thought_setting_to_shared_parameters():
    now = datetime.now(timezone.utc)
    profile = ModelProfile(
        id="gemini-profile",
        name="Gemini",
        provider=ModelProvider.GOOGLE_GENAI,
        model="gemini-3.6-flash",
        api_key_env="GEMINI_KEY",
        model_parameter_config=ModelParameterConfig(reasoning_levels=[
            ReasoningLevelOption(id="low", label="Low", parameters={"thinking_level": "low", "include_thoughts": True}),
            ReasoningLevelOption(id="high", label="High", parameters={"thinking_level": "high", "include_thoughts": True}),
        ]),
        created_at=now,
        updated_at=now,
    )

    assert profile.model_parameter_config.shared_parameters == {"include_thoughts": True}
    assert [level.parameters for level in profile.model_parameter_config.reasoning_levels] == [
        {"thinking_level": "low"},
        {"thinking_level": "high"},
    ]


def test_anthropic_profiles_disable_custom_temperature_even_in_saved_parameters(tmp_path: Path):
    store = Store(tmp_path / "foundation.sqlite3")
    profile = store.save_profile({
        "name": "Anthropic",
        "provider": "anthropic",
        "model": "claude-sonnet-5-5",
        "model_parameter_config": {"temperature_supported": True},
    })

    assert profile.model_parameter_config.temperature_supported is False
    stored_config = json.loads(store.conn.execute(
        "SELECT model_parameter_config_json FROM model_profiles WHERE id = ?",
        (profile.id,),
    ).fetchone()["model_parameter_config_json"])
    assert stored_config["temperature_supported"] is False

    updated = store.save_profile_model_parameters(
        profile.id,
        temperature=0.2,
        parameter_config=ModelParameterConfig(temperature_supported=True),
    )

    assert updated.model_parameter_config.temperature_supported is False
    stored_config = json.loads(store.conn.execute(
        "SELECT model_parameter_config_json FROM model_profiles WHERE id = ?",
        (profile.id,),
    ).fetchone()["model_parameter_config_json"])
    assert stored_config["temperature_supported"] is False


@pytest.mark.parametrize("shared_parameters", [
    {"": True},
    {"model": "other-model"},
    {"temperature": 0.5},
])
def test_model_parameter_config_rejects_invalid_shared_parameters(shared_parameters):
    with pytest.raises(ValueError):
        ModelParameterConfig.model_validate({"shared_parameters": shared_parameters})


def test_connection_save_does_not_overwrite_separately_saved_provider_parameters(tmp_path: Path):
    store = Store(tmp_path / "foundation.sqlite3")
    profile = store.save_profile({"name": "Gateway", "model": "model-a"})
    parameters = ModelParameterConfig.model_validate({
        "temperature_supported": True,
        "temperature_min": 0,
        "temperature_max": 1,
        "temperature_step": 0.1,
        "reasoning_levels": [{"id": "high", "label": "High", "parameters": {"reasoning_effort": "high"}}],
    })

    store.save_profile_model_parameters(profile.id, temperature=0.6, parameter_config=parameters)
    updated = store.save_profile({"id": profile.id, "name": "Renamed gateway", "model": "model-b"})

    assert updated.temperature == 0.6
    assert updated.model_parameter_config.temperature_supported is True
    assert updated.model_parameter_config.reasoning_levels == []
    assert updated.model_parameter_config.reasoning_levels_by_protocol["chat_completions"] == parameters.reasoning_levels


def test_output_limit_migrates_and_survives_catalog_refresh(tmp_path: Path):
    path = tmp_path / "models.sqlite3"
    store = Store(path)
    profile = store.save_profile({"name": "First", "model": "a"})
    other = store.save_profile({"name": "Second", "model": "a"})
    store.replace_models_for_profile(profile.id, [DiscoveredModel(model_id="a", context_window=32000)])
    store.conn.execute("ALTER TABLE model_catalog DROP COLUMN max_output_tokens")
    store.conn.execute("ALTER TABLE model_catalog DROP COLUMN provider_output_limit")
    store.conn.execute("ALTER TABLE model_catalog DROP COLUMN manual_output_limit")
    store.conn.execute("PRAGMA user_version = 67")
    store.conn.commit()
    store.conn.close()

    store = Store(path)
    original = store.model_capability_for_profile(profile.id, "a")
    assert original.context_window == 32000 and original.max_output_tokens is None
    store.save_model_capability(profile.id, "a", max_output_tokens=16384)
    assert store.model_capability_for_profile(other.id, "a").max_output_tokens is None
    assert store.model_capability_for_profile(profile.id, "b").max_output_tokens is None
    for models in (["b"], [], [DiscoveredModel(model_id="a", context_window=64000)]):
        assert "a" in store.replace_models_for_profile(profile.id, models)
        assert store.model_capability_for_profile(profile.id, "a").max_output_tokens == 16384
    assert store.model_capability_for_profile(profile.id, "a").context_window == 64000
    store.replace_models_for_profile(profile.id, [DiscoveredModel(model_id="a", provider_output_limit=65536)])
    updated = store.save_model_capability(profile.id, "a", max_output_tokens=32768)
    assert updated.provider_output_limit == 65536
    assert updated.max_output_tokens == 32768
    store.save_model_capability(profile.id, "a", max_output_tokens=None)
    assert "a" not in store.replace_models_for_profile(profile.id, [])


def test_manual_limit_is_a_fallback_when_the_endpoint_stops_reporting(tmp_path):
    store = Store(tmp_path / "manual.sqlite3")
    profile = store.save_profile({"name": "Manual", "model": "m"})
    store.save_model_capability(profile.id, "m", manual_output_limit=32000)
    assert "m" in store.replace_models_for_profile(profile.id, [])
    store.save_model_capability(profile.id, "m", max_output_tokens=32000)
    store.replace_models_for_profile(profile.id, [DiscoveredModel("m", provider_output_limit=8192)])
    detected = store.model_capability_for_profile(profile.id, "m")
    assert detected.output_limit == 8192 and detected.max_output_tokens == 32000
    with pytest.raises(ValueError, match="read-only"):
        store.save_model_capability(profile.id, "m", manual_output_limit=64000)
    with pytest.raises(ValueError, match="8192"):
        store.save_model_capability(profile.id, "m", max_output_tokens=8193)
    store.save_model_capability(profile.id, "m", max_output_tokens=8192)
    store.replace_models_for_profile(profile.id, ["m"])
    assert store.model_capability_for_profile(profile.id, "m").output_limit == 32000


def test_model_limits_reject_inconsistent_partial_updates_and_allow_reset(tmp_path, monkeypatch):
    monkeypatch.setenv(env_name("DATA_DIR"), str(tmp_path / "data"))
    import app.main as main

    client = TestClient(importlib.reload(main).app)
    profile = client.post("/model-profiles", json={"name": "Limits", "model": "m"}).json()
    url = f"/model-profiles/{profile['id']}/model-capabilities"

    def update(**values):
        return client.put(url, json={"model_id": "m", **values})

    for invalid in (0, -1, True, 1.5, "64000", 2**53):
        assert update(manual_output_limit=invalid).status_code == 422
    assert update(manual_output_limit=32000, max_output_tokens=32001).status_code == 400
    assert update(manual_output_limit=32000, max_output_tokens=32000).status_code == 200
    assert update(max_output_tokens=32001).status_code == 400
    assert update(manual_output_limit=31999, context_window=64000).status_code == 400
    saved = update().json()
    assert saved["manual_output_limit"] == saved["max_output_tokens"] == 32000
    assert saved["context_window"] is None
    assert update(manual_output_limit=None, max_output_tokens=64000).json()["manual_output_limit"] is None
    assert update(max_output_tokens=None, manual_output_limit=8192).json()["max_output_tokens"] is None


def test_model_output_limit_api_omission_validation_and_reset(tmp_path: Path, monkeypatch):
    monkeypatch.setenv(env_name("DATA_DIR"), str(tmp_path / "data"))
    import app.main as main

    client = TestClient(importlib.reload(main).app)
    profile = client.post("/model-profiles", json={"name": "Gateway", "model": "a"}).json()
    url = f"/model-profiles/{profile['id']}/model-capabilities"
    for value in (0, -1, True, "16384", 1.5, 2**53):
        assert client.put(url, json={"model_id": "a", "max_output_tokens": value}).status_code == 422
    saved = client.put(url, json={"model_id": "a", "max_output_tokens": 32768})
    assert saved.json()["max_output_tokens"] == 32768
    changed = client.put(url, json={"model_id": "a", "context_window": 64000})
    assert changed.json()["max_output_tokens"] == 32768
    cleared = client.put(url, json={"model_id": "a", "max_output_tokens": None})
    assert cleared.json()["max_output_tokens"] is None
    assert cleared.json()["context_window"] == 64000


def test_profile_parameter_endpoint_is_independent_from_basic_profile_save(tmp_path: Path, monkeypatch):
    monkeypatch.setenv(env_name("DATA_DIR"), str(tmp_path / "data"))
    import app.main as main

    main = importlib.reload(main)
    client = TestClient(main.app)
    created = client.post("/model-profiles", json={"name": "Gateway", "model": "model-a"})
    assert created.status_code == 200
    profile_id = created.json()["id"]
    config = {
        "temperature_supported": True,
        "temperature_min": 0,
        "temperature_max": 1,
        "temperature_step": 0.1,
        "reasoning_levels": [{"id": "high", "label": "High", "parameters": {"reasoning_effort": "high"}}],
    }

    saved_parameters = client.put(f"/model-profiles/{profile_id}/parameters", json={"temperature": 0.6, "model_parameter_config": config})
    assert saved_parameters.status_code == 200
    saved_capability = client.put(f"/model-profiles/{profile_id}/model-capabilities", json={
        "model_id": "model-a",
        "context_window": None,
        "reasoning_level_exclusions": ["high"],
    })
    assert saved_capability.status_code == 200
    assert saved_capability.json()["reasoning_level_exclusions"] == ["high"]
    updated_basic = client.post("/model-profiles", json={"id": profile_id, "name": "Renamed", "model": "model-b"})
    assert updated_basic.status_code == 200
    saved_profile = client.get("/model-profiles").json()[0]

    assert saved_profile["temperature"] == 0.6
    assert saved_profile["model_parameter_config"]["reasoning_levels"] == []
    assert saved_profile["model_parameter_config"]["reasoning_levels_by_protocol"]["chat_completions"] == config["reasoning_levels"]


def test_model_parameter_defaults_survive_provider_catalog_refresh(tmp_path: Path):
    store = Store(tmp_path / "foundation.sqlite3")
    profile = store.save_profile({
        "name": "Reasoning gateway",
        "model": "reasoning-model",
        "model_parameter_config": {
            "temperature_supported": True,
            "reasoning_levels": [{"id": "high", "label": "High", "parameters": {"reasoning_effort": "high"}}],
        },
    })
    store.save_model_capability(
        profile.id,
        "reasoning-model",
        context_window=32_000,
        temperature=0.6,
        reasoning_level="high",
        source=ModelCapabilitySource.PROVIDER,
        vision_source=ModelCapabilitySource.PROVIDER,
    )

    store.replace_models_for_profile(profile.id, [DiscoveredModel(model_id="reasoning-model", context_window=64_000)])

    capability = store.model_capability_for_profile(profile.id, "reasoning-model")
    assert capability.context_window == 64_000
    assert capability.temperature == 0.6
    assert capability.reasoning_levels_by_protocol["chat_completions"] == "high"


def test_saving_model_parameters_preserves_provider_owned_capabilities(tmp_path: Path):
    store = Store(tmp_path / "foundation.sqlite3")
    profile = store.save_profile({
        "name": "Gateway",
        "model": "model-a",
        "model_parameter_config": {"temperature_supported": True},
    })
    store.save_model_capability(
        profile.id,
        "model-a",
        context_window=64_000,
        vision_state=VisionInputState.SUPPORTED,
        source=ModelCapabilitySource.PROVIDER,
        vision_source=ModelCapabilitySource.PROVIDER,
    )

    updated = store.save_model_capability(
        profile.id,
        "model-a",
        temperature=0.7,
    )

    assert updated.context_window == 64_000
    assert updated.source is ModelCapabilitySource.PROVIDER
    assert updated.vision_state is VisionInputState.SUPPORTED
    assert updated.vision_source is ModelCapabilitySource.PROVIDER


def test_model_reasoning_exclusions_persist_and_new_provider_levels_are_inherited(tmp_path: Path):
    store = Store(tmp_path / "foundation.sqlite3")
    profile = store.save_profile({
        "name": "Gateway",
        "model": "model-a",
        "model_parameter_config": {
            "reasoning_levels": [
                {"id": "low", "label": "Low", "parameters": {"reasoning_effort": "low"}},
                {"id": "high", "label": "High", "parameters": {"reasoning_effort": "high"}},
            ],
        },
    })
    model_a = store.save_model_capability(
        profile.id,
        "model-a",
        context_window=None,
        reasoning_level="high",
        reasoning_level_exclusions=["low"],
    )
    model_b = store.save_model_capability(profile.id, "model-b", context_window=None)

    assert model_a.reasoning_level_exclusions_by_protocol["chat_completions"] == ["low"]
    assert model_b.reasoning_level_exclusions_by_protocol["chat_completions"] == []

    updated_config = ModelParameterConfig.model_validate({
        "reasoning_levels_by_protocol": {"chat_completions": [
            {"id": "low", "label": "Low", "parameters": {"reasoning_effort": "low"}},
            {"id": "high", "label": "High", "parameters": {"reasoning_effort": "high"}},
            {"id": "max", "label": "Max", "parameters": {"reasoning_effort": "max"}},
        ]},
    })
    store.save_profile_model_parameters(profile.id, temperature=0.2, parameter_config=updated_config)

    saved_profile = store.profile_or_raise(profile.id)
    assert {level.id for level in saved_profile.model_parameter_config.reasoning_levels_for_protocol(saved_profile.request_protocol)} == {"low", "high", "max"}
    assert store.model_capability_for_profile(profile.id, "model-a").reasoning_level_exclusions_by_protocol["chat_completions"] == ["low"]
    assert store.model_capability_for_profile(profile.id, "model-b").reasoning_level_exclusions_by_protocol["chat_completions"] == []
    store.replace_models_for_profile(profile.id, ["model-a", "model-b"])
    assert store.model_capability_for_profile(profile.id, "model-a").reasoning_level_exclusions_by_protocol["chat_completions"] == ["low"]

    selected_exclusion = store.save_model_capability(
        profile.id,
        "model-a",
        context_window=None,
        reasoning_level_exclusions=["high"],
    )
    assert selected_exclusion.reasoning_levels_by_protocol == {}
    assert selected_exclusion.reasoning_level_exclusions_by_protocol["chat_completions"] == ["high"]

    with pytest.raises(ValueError, match="excluded for this model"):
        store.save_model_capability(
            profile.id,
            "model-a",
            context_window=None,
            reasoning_level="high",
            reasoning_level_exclusions=["high"],
        )


def test_reasoning_levels_and_model_choices_are_isolated_by_openai_protocol(tmp_path: Path):
    store = Store(tmp_path / "foundation.sqlite3")
    profile = store.save_profile({
        "name": "OpenAI-compatible",
        "provider": ModelProvider.OPENAI_COMPATIBLE,
        "model": "model-a",
        "request_protocol": RequestProtocol.CHAT_COMPLETIONS,
        "model_parameter_config": {
            "reasoning_levels_by_protocol": {
                "chat_completions": [
                    {"id": "high", "label": "High", "parameters": {"reasoning_effort": "high"}},
                ],
                "responses": [
                    {"id": "high", "label": "High", "parameters": {"reasoning": {"effort": "high"}}},
                ],
            },
        },
    })
    chat_capability = store.save_model_capability(profile.id, "model-a", context_window=None, reasoning_level="high")
    assert chat_capability.reasoning_levels_by_protocol == {"chat_completions": "high"}

    store.save_profile({"id": profile.id, "name": profile.name, "model": profile.model, "request_protocol": "responses"})
    responses_profile = store.profile_or_raise(profile.id)
    assert [item.parameters for item in responses_profile.model_parameter_config.reasoning_levels_for_protocol(responses_profile.request_protocol)] == [
        {"reasoning": {"effort": "high"}},
    ]
    responses_capability = store.save_model_capability(profile.id, "model-a", context_window=None, reasoning_level="high")
    assert responses_capability.reasoning_levels_by_protocol == {
        "chat_completions": "high",
        "responses": "high",
    }


def test_removing_inactive_protocol_level_clears_only_that_protocol_model_choice(tmp_path: Path):
    store = Store(tmp_path / "foundation.sqlite3")
    profile = store.save_profile({
        "name": "OpenAI-compatible",
        "provider": ModelProvider.OPENAI_COMPATIBLE,
        "model": "model-a",
        "request_protocol": RequestProtocol.CHAT_COMPLETIONS,
        "model_parameter_config": {
            "reasoning_levels_by_protocol": {
                "chat_completions": [
                    {"id": "chat-high", "label": "Chat high", "parameters": {"reasoning_effort": "high"}},
                    {"id": "chat-low", "label": "Chat low", "parameters": {"reasoning_effort": "low"}},
                ],
                "responses": [
                    {"id": "responses-high", "label": "Responses high", "parameters": {"reasoning": {"effort": "high"}}},
                    {"id": "responses-low", "label": "Responses low", "parameters": {"reasoning": {"effort": "low"}}},
                    {"id": "responses-disabled", "label": "Responses disabled", "parameters": {"reasoning": {"effort": "minimal"}}},
                ],
            },
        },
    })
    store.save_model_capability(
        profile.id,
        "model-a",
        context_window=None,
        reasoning_level="chat-high",
        reasoning_level_exclusions=["chat-low"],
    )
    store.save_model_capability(
        profile.id,
        "model-a",
        context_window=None,
        reasoning_level="responses-high",
        reasoning_level_exclusions=["responses-low", "responses-disabled"],
        request_protocol=RequestProtocol.RESPONSES,
    )

    updated_config = ModelParameterConfig.model_validate({
        "reasoning_levels_by_protocol": {
            "chat_completions": [
                {"id": "chat-high", "label": "Chat high", "parameters": {"reasoning_effort": "high"}},
                {"id": "chat-low", "label": "Chat low", "parameters": {"reasoning_effort": "low"}},
            ],
            "responses": [
                {"id": "responses-low", "label": "Responses low", "parameters": {"reasoning": {"effort": "low"}}},
            ],
        },
    })
    store.save_profile_model_parameters(profile.id, temperature=0.2, parameter_config=updated_config)

    capability = store.model_capability_for_profile(profile.id, "model-a")
    assert capability.reasoning_levels_by_protocol == {"chat_completions": "chat-high"}
    assert capability.reasoning_level_exclusions_by_protocol == {
        "chat_completions": ["chat-low"],
        "responses": ["responses-low"],
    }


def test_model_capability_can_be_saved_for_a_protocol_before_the_connection_switch_is_saved(tmp_path: Path):
    store = Store(tmp_path / "foundation.sqlite3")
    profile = store.save_profile({
        "name": "OpenAI-compatible",
        "provider": ModelProvider.OPENAI_COMPATIBLE,
        "model": "model-a",
        "request_protocol": RequestProtocol.CHAT_COMPLETIONS,
        "model_parameter_config": {
            "reasoning_levels_by_protocol": {
                "chat_completions": [
                    {"id": "chat-high", "label": "Chat high", "parameters": {"reasoning_effort": "high"}},
                ],
                "responses": [
                    {"id": "responses-high", "label": "Responses high", "parameters": {"reasoning": {"effort": "high"}}},
                ],
            },
        },
    })

    saved = store.save_model_capability(
        profile.id,
        "model-a",
        context_window=None,
        reasoning_level="responses-high",
        reasoning_level_exclusions=[],
        request_protocol=RequestProtocol.RESPONSES,
    )

    assert saved.reasoning_levels_by_protocol == {"responses": "responses-high"}
    assert saved.reasoning_level_exclusions_by_protocol == {"responses": []}
    assert store.profile_or_raise(profile.id).request_protocol is RequestProtocol.CHAT_COMPLETIONS

    with pytest.raises(ValueError, match="only valid for OpenAI-compatible"):
        store.save_model_capability(
            profile.id,
            "model-a",
            context_window=None,
            request_protocol=RequestProtocol.PROVIDER_NATIVE,
        )


def test_protocol_reasoning_migration_clears_legacy_values_before_a_selection_is_removed(tmp_path: Path):
    path = tmp_path / "foundation.sqlite3"
    store = Store(path)
    profile = store.save_profile({
        "name": "OpenAI-compatible",
        "provider": ModelProvider.OPENAI_COMPATIBLE,
        "model": "model-a",
        "request_protocol": RequestProtocol.RESPONSES,
        "model_parameter_config": {
            "reasoning_levels_by_protocol": {
                "responses": [
                    {"id": "high", "label": "High", "parameters": {"reasoning": {"effort": "high"}}},
                ],
            },
        },
    })
    store.save_model_capability(profile.id, "model-a", context_window=None)
    store.conn.execute(
        """UPDATE model_catalog
           SET reasoning_level = 'high', reasoning_level_exclusions_json = '[\"low\"]',
               reasoning_levels_by_protocol_json = '{}', reasoning_level_exclusions_by_protocol_json = '{}'
           WHERE profile_id = ? AND model_id = ?""",
        (profile.id, "model-a"),
    )
    store.conn.execute("PRAGMA user_version = 34")
    assert store.conn.execute("PRAGMA user_version").fetchone()[0] == 34
    profile_row = store.conn.execute("SELECT provider, request_protocol FROM model_profiles WHERE id = ?", (profile.id,)).fetchone()
    assert profile_row["provider"] == ModelProvider.OPENAI_COMPATIBLE.value
    assert profile_row["request_protocol"] == "responses"
    store.conn.commit()
    store.close()

    upgraded = Store(path)
    migrated = upgraded.model_capability_for_profile(profile.id, "model-a")
    assert migrated.reasoning_levels_by_protocol == {"responses": "high"}
    assert migrated.reasoning_level_exclusions_by_protocol == {"responses": ["low"]}
    row = upgraded.conn.execute(
        "SELECT reasoning_level, reasoning_level_exclusions_json FROM model_catalog WHERE profile_id = ? AND model_id = ?",
        (profile.id, "model-a"),
    ).fetchone()
    assert row["reasoning_level"] is None
    assert row["reasoning_level_exclusions_json"] == "[]"

    cleared = upgraded.save_model_capability(
        profile.id,
        "model-a",
        context_window=None,
        reasoning_level=None,
        reasoning_level_exclusions=[],
    )
    assert cleared.reasoning_levels_by_protocol == {}
    assert cleared.reasoning_level_exclusions_by_protocol["responses"] == []
    upgraded.close()


def test_vision_state_is_derived_from_the_stored_value_and_its_source(tmp_path: Path):
    store = Store(tmp_path / "foundation.sqlite3")
    profile = store.save_profile({"name": "Relay", "model": "relay-model", "base_url": "https://relay.example.test/v1"})

    judged = store.save_model_capability(profile.id, "relay-model", context_window=None, vision_state=VisionInputState.SUPPORTED)
    assert (judged.vision_state, judged.vision_input, judged.vision_source) == (
        VisionInputState.SUPPORTED,
        True,
        ModelCapabilitySource.MANUAL,
    )

    # "Nobody has judged" is its own source, never attributed to the user.
    unjudged = store.save_model_capability(profile.id, "relay-model", context_window=None, vision_state=VisionInputState.UNKNOWN)
    assert (unjudged.vision_state, unjudged.vision_input, unjudged.vision_source) == (
        VisionInputState.UNKNOWN,
        False,
        ModelCapabilitySource.UNKNOWN,
    )

    advertised = store.save_model_capability(
        profile.id,
        "relay-model",
        context_window=None,
        vision_state=VisionInputState.UNSUPPORTED,
        source=ModelCapabilitySource.PROVIDER,
        vision_source=ModelCapabilitySource.PROVIDER,
    )
    assert (advertised.vision_state, advertised.vision_source) == (VisionInputState.UNSUPPORTED, ModelCapabilitySource.PROVIDER)


def test_a_run_snapshot_round_trips_the_derived_vision_state(tmp_path: Path):
    """A rejected snapshot silently falls back to the live catalog, so it must validate."""

    store = Store(tmp_path / "foundation.sqlite3")
    profile = store.save_profile({"name": "Relay", "model": "relay-model", "base_url": "https://relay.example.test/v1"})
    store.save_model_capability(profile.id, "relay-model", context_window=None, vision_state=VisionInputState.UNKNOWN)

    capability = store.model_capability_for_profile(profile.id, "relay-model")
    snapshot = CapabilitySnapshotV1(tool_runtime=ToolRuntimeSnapshot(), model_capability=capability)
    frozen = snapshot.model_dump(mode="json", exclude_none=True)["model_capability"]

    assert frozen["vision_state"] == "unknown"
    assert ModelCapability.model_validate(frozen).vision_state is VisionInputState.UNKNOWN
    # The state is derived, so a stored value can never disagree with its inputs.
    assert ModelCapability.model_validate({**frozen, "vision_state": "supported"}).vision_state is VisionInputState.UNKNOWN


def test_upgrade_from_the_released_schema_adds_and_backfills_vision_source(tmp_path: Path, monkeypatch):
    """A database written by the released Runtime (schema 13) must upgrade cleanly."""

    monkeypatch.setenv(env_name("DATA_DIR"), str(tmp_path / "data"))
    path = tmp_path / "data" / "foundation.sqlite3"
    store = Store(path)
    profile = store.save_profile({"name": "Relay", "model": "relay-model", "base_url": "https://relay.example.test/v1"})
    store.save_model_capability(profile.id, "relay-model", context_window=12_000, vision_state=VisionInputState.SUPPORTED)
    store.save_model_capability(
        profile.id,
        "discovered-model",
        context_window=8_192,
        vision_state=VisionInputState.SUPPORTED,
        source=ModelCapabilitySource.PROVIDER,
        vision_source=ModelCapabilitySource.PROVIDER,
    )
    # Downgrade to the released shape: the column did not exist at schema 13.
    store.conn.execute("ALTER TABLE model_catalog DROP COLUMN vision_source")
    store.conn.execute("PRAGMA user_version = 13")
    store.conn.commit()
    store.close()

    upgraded = Store(path)

    assert upgraded.conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
    columns = {row["name"] for row in upgraded.conn.execute("PRAGMA table_info(model_catalog)")}
    assert "vision_source" in columns
    assert {"temperature", "reasoning_level"} <= columns
    profile_columns = {row["name"] for row in upgraded.conn.execute("PRAGMA table_info(model_profiles)")}
    assert "model_parameter_config_json" in profile_columns
    # Hand-saved visual input is attributed to the user, and a discovery-owned row
    # is left alone rather than being claimed as manual.
    assert upgraded.model_capability_for_profile(profile.id, "relay-model").vision_source is ModelCapabilitySource.MANUAL
    assert upgraded.model_capability_for_profile(profile.id, "discovered-model").vision_source is ModelCapabilitySource.UNKNOWN
    assert upgraded.model_capability_for_profile(profile.id, "relay-model").vision_input is True
    assert upgraded.model_capability_for_profile(profile.id, "discovered-model").context_window == 8_192


def test_schema_backfills_manual_vision_source(tmp_path: Path, monkeypatch):
    """Rows saved by hand before the column existed must not read as unknown."""

    monkeypatch.setenv(env_name("DATA_DIR"), str(tmp_path / "data"))
    path = tmp_path / "data" / "foundation.sqlite3"
    store = Store(path)
    profile = store.save_profile({"name": "Relay", "model": "relay-model", "base_url": "https://relay.example.test/v1"})
    store.save_model_capability(profile.id, "relay-model", context_window=12_000, vision_state=VisionInputState.SUPPORTED)
    # A manual row whose visual input was later auto-detected keeps that answer.
    store.save_model_capability(
        profile.id,
        "auto-model",
        context_window=None,
        vision_state=VisionInputState.SUPPORTED,
        source=ModelCapabilitySource.MANUAL,
        vision_source=ModelCapabilitySource.PROVIDER,
    )
    # Simulate the pre-column state the migration has to repair.
    store.conn.execute("UPDATE model_catalog SET vision_source = 'unknown' WHERE model_id = 'relay-model'")
    store.conn.commit()
    store.conn.execute("PRAGMA user_version = 14")
    store.conn.commit()
    store.close()

    reopened = Store(path)

    assert reopened.model_capability_for_profile(profile.id, "relay-model").vision_source is ModelCapabilitySource.MANUAL
    assert reopened.model_capability_for_profile(profile.id, "auto-model").vision_source is ModelCapabilitySource.PROVIDER


def test_local_env_store_persists_key_without_exposing_it(tmp_path: Path, monkeypatch):
    key_name = "HYPERAGENT_TEST_MODEL_KEY"
    monkeypatch.delenv(key_name, raising=False)
    path = tmp_path / ".env"
    secrets = LocalEnvStore(path)

    secrets.set(key_name, "test-secret")

    assert secrets.configured(key_name)
    assert os.environ[key_name] == "test-secret"
    assert "test-secret" in path.read_text(encoding="utf-8")
    reloaded = LocalEnvStore(path)
    assert reloaded.configured(key_name)
    reloaded.remove(key_name)
    assert not reloaded.configured(key_name)


def test_model_catalog_is_cached_per_profile(tmp_path: Path):
    store = Store(tmp_path / "foundation.sqlite3")
    profile = store.save_profile({"name": "Configured", "base_url": "https://example.test/v1", "model": "model-a"})

    assert store.models_for_profile(profile.id) == []
    assert store.replace_models_for_profile(profile.id, ["model-b", "model-a", "model-a"]) == ["model-a", "model-b"]
    assert store.replace_models_for_profile(profile.id, ["model-c"]) == ["model-c"]


def test_saving_a_profile_does_not_write_to_its_model_catalog(tmp_path: Path):
    store = Store(tmp_path / "foundation.sqlite3")
    profile = store.save_profile({"name": "Gemini", "provider": "google_genai", "model": " gemini-3.5-pro "})

    assert profile.model == "gemini-3.5-pro"
    assert store.models_for_profile(profile.id) == []
    capability = store.model_capability_for_profile(profile.id, "gemini-3.5-pro")
    assert capability.source is ModelCapabilitySource.UNKNOWN
    assert capability.context_window is None
    assert capability.vision_input is False


def test_saving_a_new_profile_and_its_discovered_catalog_is_atomic(tmp_path: Path):
    store = Store(tmp_path / "foundation.sqlite3")
    profile = store.save_profile({
        "name": "Configured",
        "base_url": "https://example.test/v1",
        "model": "model-a",
        "discovered_models": [
            DiscoveredModel(model_id="model-a", context_window=128_000, vision_input=True),
            DiscoveredModel(model_id="model-b", context_window=None, vision_input=None),
        ],
    })

    catalog = store.model_capabilities_for_profile(profile.id)
    assert [item.model_id for item in catalog] == ["model-a", "model-b"]
    assert catalog[0].context_window == 128_000
    assert catalog[0].vision_state is VisionInputState.SUPPORTED
    assert catalog[1].vision_state is VisionInputState.UNKNOWN


def test_saving_a_profile_persists_its_previewed_model_catalog_in_one_request(tmp_path: Path, monkeypatch):
    monkeypatch.setenv(env_name("DATA_DIR"), str(tmp_path / "data"))
    import app.main as main

    main = importlib.reload(main)
    client = TestClient(main.app)
    saved = client.post(
        "/model-profiles",
        json={
            "name": "Configured",
            "base_url": "https://models.example.test/v1",
            "model": "model-a",
            "discovered_models": [
                {"model_id": "model-b", "context_window": 128_000},
                {"model_id": "model-a", "context_window": None},
            ],
        },
    )

    assert saved.status_code == 200
    profile_id = saved.json()["id"]
    reloaded = importlib.reload(main)
    catalog = TestClient(reloaded.app).get(f"/model-profiles/{profile_id}/models")

    assert catalog.status_code == 200
    assert catalog.json()["models"] == ["model-a", "model-b"]
    capabilities = {item["model_id"]: item for item in catalog.json()["capabilities"]}
    assert capabilities["model-a"]["context_window"] is None
    assert capabilities["model-a"]["source"] == "unknown"
    assert capabilities["model-b"]["context_window"] == 128_000
    assert capabilities["model-b"]["source"] == "provider"


def test_saving_a_profile_persists_discovered_vision_flags_in_one_request(tmp_path: Path, monkeypatch):
    """The previewed catalog is what the user approved, so its vision answers must be stored."""

    monkeypatch.setenv(env_name("DATA_DIR"), str(tmp_path / "data"))
    import app.main as main

    main = importlib.reload(main)
    client = TestClient(main.app)
    saved = client.post(
        "/model-profiles",
        json={
            "name": "Configured",
            "base_url": "https://models.example.test/v1",
            "model": "model-a",
            "discovered_models": [
                {"model_id": "model-a", "context_window": 128_000, "vision_input": True},
                {"model_id": "model-b", "context_window": None, "vision_input": False},
                {"model_id": "model-c", "context_window": None, "vision_input": None},
            ],
        },
        )

    assert saved.status_code == 200
    reloaded = importlib.reload(main)
    catalog = TestClient(reloaded.app).get(f"/model-profiles/{saved.json()['id']}/models").json()
    capabilities = {item["model_id"]: item for item in catalog["capabilities"]}
    assert (capabilities["model-a"]["vision_state"], capabilities["model-a"]["vision_source"]) == ("supported", "provider")
    assert (capabilities["model-b"]["vision_state"], capabilities["model-b"]["vision_source"]) == ("unsupported", "provider")
    # Nothing was advertised, so the model stays unjudged rather than text-only.
    assert (capabilities["model-c"]["vision_state"], capabilities["model-c"]["vision_source"]) == ("unknown", "unknown")


def test_manual_model_capability_survives_a_provider_catalog_refresh(tmp_path: Path):
    store = Store(tmp_path / "foundation.sqlite3")
    profile = store.save_profile({"name": "Configured", "base_url": "https://example.test/v1", "model": "model-a"})
    store.save_model_capability(
        profile.id,
        "model-a",
        context_window=32_768,
        vision_state=VisionInputState.SUPPORTED,
    )

    store.replace_models_for_profile(
        profile.id,
        [DiscoveredModel(model_id="model-a", context_window=128_000)],
    )

    capability = store.model_capability_for_profile(profile.id, "model-a")
    assert capability.source == "manual"
    assert capability.context_window == 32_768
    assert capability.vision_input is True


def test_refresh_preserves_manual_vision_after_window_only_auto_when_model_is_missing(tmp_path: Path):
    store = Store(tmp_path / "foundation.sqlite3")
    profile = store.save_profile({"name": "Configured", "model": "model-a"})
    store.save_model_capability(
        profile.id,
        "model-a",
        context_window=32_768,
        vision_state=VisionInputState.SUPPORTED,
        source=ModelCapabilitySource.PROVIDER,
        vision_source=ModelCapabilitySource.MANUAL,
    )

    store.replace_models_for_profile(profile.id, [DiscoveredModel("model-b", context_window=8_192)])

    preserved = store.model_capability_for_profile(profile.id, "model-a")
    assert preserved.source is ModelCapabilitySource.PROVIDER
    assert preserved.vision_source is ModelCapabilitySource.MANUAL
    assert preserved.vision_state is VisionInputState.SUPPORTED
    assert store.models_for_profile(profile.id) == ["model-a", "model-b"]

    # An empty provider response must preserve the same user-owned vision choice.
    store.replace_models_for_profile(profile.id, [])
    preserved = store.model_capability_for_profile(profile.id, "model-a")
    assert preserved.vision_source is ModelCapabilitySource.MANUAL
    assert preserved.vision_state is VisionInputState.SUPPORTED


def test_deleting_one_model_leaves_the_rest_and_is_idempotent(tmp_path: Path):
    store = Store(tmp_path / "foundation.sqlite3")
    profile = store.save_profile({"name": "Configured", "model": "model-a"})
    store.replace_models_for_profile(profile.id, ["model-a", "model-b"])

    assert store.delete_model_capability(profile.id, "model-a") == ["model-b"]
    # Deleting an unknown or already-removed ID is a no-op, not an error.
    assert store.delete_model_capability(profile.id, "model-a") == ["model-b"]
    assert store.models_for_profile(profile.id) == ["model-b"]
    assert store.profile_or_raise(profile.id).model == "model-b"

    assert store.delete_model_capability(profile.id, "model-b") == []
    assert store.profile_or_raise(profile.id).model == ""


def test_deleting_profile_cascades_its_model_capabilities(tmp_path: Path):
    store = Store(tmp_path / "foundation.sqlite3")
    profile = store.save_profile({"name": "Configured", "model": "model-a"})
    store.save_model_capability(profile.id, "model-a", context_window=32_768)

    store.delete_profile(profile.id)

    assert store.conn.execute("SELECT COUNT(*) FROM model_catalog WHERE profile_id = ?", (profile.id,)).fetchone()[0] == 0


def test_openai_compatible_model_discovery_uses_scoped_proxy_and_bearer_key(monkeypatch):
    received: dict[str, str] = {}
    clients = []

    class _FakeResponse:
        def raise_for_status(self) -> None:
            return

        def json(self):
            return {"data": [{"id": "model-b"}, {"id": "model-a"}, {"id": "model-a"}]}

    class _FakeHttpClient:
        def __init__(self, **kwargs):
            self.kwargs = kwargs
            self.closed = False
            clients.append(self)

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            self.closed = True

        def get(self, endpoint: str, *, headers: dict[str, str]):
            received.update({"endpoint": endpoint, "authorization": headers["Authorization"]})
            return _FakeResponse()

    monkeypatch.setattr(model_catalog.httpx, "Client", _FakeHttpClient)

    assert fetch_openai_models(
        "https://api.example.test/v1/",
        "test-key",
        transport_mode="proxy",
        proxy_url="http://proxy.example.test:3128",
    ) == ["model-a", "model-b"]
    assert received == {"endpoint": "https://api.example.test/v1/models", "authorization": "Bearer test-key"}
    assert clients[0].kwargs == {
        "timeout": 15.0,
        "proxy": "http://proxy.example.test:3128",
        "trust_env": False,
        "verify": model_catalog.default_model_tls_context(),
    }
    assert clients[0].closed


def test_openai_compatible_discovery_uses_only_explicit_context_window_extensions(monkeypatch):
    class _FakeResponse:
        def raise_for_status(self) -> None:
            return

        def json(self):
            return {
                "data": [
                    {"id": "plain-model"},
                    {"id": "advertised-model", "context_length": 65_536, "max_completion_tokens": 8_192},
                    {"id": "deepseek", "max_output_tokens": 65_536},
                    {"id": "deepseek"},
                    {"id": "unavailable", "max_output_tokens": True, "max_tokens": 42},
                ]
            }

    class _FakeHttpClient:
        def __init__(self, **_kwargs):
            return

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return

        def get(self, *_args, **_kwargs):
            return _FakeResponse()

    monkeypatch.setattr(model_catalog.httpx, "Client", _FakeHttpClient)

    discovered = fetch_openai_model_catalog("https://api.example.test/v1", "test-key")

    assert discovered == [
        DiscoveredModel(model_id="advertised-model", context_window=65_536, provider_output_limit=8_192),
        DiscoveredModel(model_id="deepseek", provider_output_limit=65_536),
        DiscoveredModel(model_id="plain-model"),
        DiscoveredModel(model_id="unavailable"),
    ]


def test_anthropic_model_discovery_uses_native_models_endpoint(monkeypatch):
    received: dict[str, object] = {}

    class _FakeResponse:
        def raise_for_status(self) -> None:
            return

        def json(self):
            return {"data": [{"id": "claude-opus-4-5", "max_input_tokens": 200_000, "max_tokens": 64000}, {"id": "claude-sonnet-4-5"}]}

    class _FakeHttpClient:
        def __init__(self, **kwargs):
            received["client_kwargs"] = kwargs

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return

        def get(self, endpoint: str, *, params: dict[str, int], headers: dict[str, str]):
            received["endpoint"] = endpoint
            received["params"] = params
            received["api_key"] = headers["x-api-key"]
            received["anthropic_version"] = headers["anthropic-version"]
            return _FakeResponse()

    monkeypatch.setattr(model_catalog.httpx, "Client", _FakeHttpClient)

    discovered = fetch_anthropic_model_catalog("https://api.anthropic.com/v1/", "test-key", transport_mode="direct")

    assert discovered == [
        DiscoveredModel(model_id="claude-opus-4-5", context_window=200_000, provider_output_limit=64000),
        DiscoveredModel(model_id="claude-sonnet-4-5"),
    ]
    assert received == {
        "client_kwargs": {"timeout": 15.0, "trust_env": False, "verify": model_catalog.default_model_tls_context()},
        "endpoint": "https://api.anthropic.com/v1/models",
        "params": {"limit": 1000},
        "api_key": "test-key",
        "anthropic_version": "2023-06-01",
    }


def test_anthropic_model_discovery_asks_for_manual_entry_when_models_endpoint_is_missing(monkeypatch):
    received: list[dict[str, object]] = []

    class _Anthropic404Response:
        def __init__(self, endpoint: str):
            request = httpx.Request("GET", endpoint)
            self._response = httpx.Response(404, request=request)

        def raise_for_status(self) -> None:
            raise httpx.HTTPStatusError("Not Found", request=self._response.request, response=self._response)

        def json(self):
            return {}

    class _FakeHttpClient:
        def __init__(self, **kwargs):
            self.kwargs = kwargs

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return

        def get(self, endpoint: str, *, params=None, headers: dict[str, str]):
            received.append(
                {
                    "endpoint": endpoint,
                    "params": params,
                    "headers": dict(headers),
                    "client_kwargs": dict(self.kwargs),
                }
            )
            return _Anthropic404Response(endpoint)

    monkeypatch.setattr(model_catalog.httpx, "Client", _FakeHttpClient)

    with pytest.raises(ValueError, match="add the model ID manually"):
        fetch_anthropic_model_catalog("https://api.deepseek.com/anthropic", "test-key", transport_mode="direct")

    assert received == [
        {
            "endpoint": "https://api.deepseek.com/anthropic/v1/models",
            "params": {"limit": 1000},
            "headers": {
                "x-api-key": "test-key",
                "anthropic-version": "2023-06-01",
                "Accept": "application/json",
            },
            "client_kwargs": {"timeout": 15.0, "trust_env": False, "verify": model_catalog.default_model_tls_context()},
        }
    ]


def test_google_genai_model_discovery_filters_generate_content_models(monkeypatch):
    received: dict[str, object] = {}

    class _FakeResponse:
        def raise_for_status(self) -> None:
            return

        def json(self):
            return {
                "models": [
                    {
                        "name": "models/gemini-2.5-pro",
                        "inputTokenLimit": 1_048_576,
                        "outputTokenLimit": 65535,
                        "supportedGenerationMethods": ["generateContent", "countTokens"],
                    },
                    {
                        "name": "models/text-embedding-004",
                        "inputTokenLimit": 2_048,
                        "supportedGenerationMethods": ["embedContent"],
                    },
                    {
                        "name": "gemini-3.6-flash",
                        "supportedGenerationMethods": ["generateContent"],
                    },
                ]
            }

    class _FakeHttpClient:
        def __init__(self, **kwargs):
            received["client_kwargs"] = kwargs

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return

        def get(self, endpoint: str, *, params: dict[str, int], headers: dict[str, str]):
            received["endpoint"] = endpoint
            received["params"] = params
            received["api_key"] = headers["x-goog-api-key"]
            return _FakeResponse()

    monkeypatch.setattr(model_catalog.httpx, "Client", _FakeHttpClient)

    discovered = fetch_google_genai_model_catalog(
        "https://generativelanguage.googleapis.com",
        "gemini-key",
        transport_mode="proxy",
        proxy_url="http://proxy.example.test:8080",
    )

    assert discovered == [
        DiscoveredModel(model_id="gemini-2.5-pro", context_window=1_048_576, provider_output_limit=65535),
        DiscoveredModel(model_id="gemini-3.6-flash"),
    ]
    assert received == {
        "client_kwargs": {
            "timeout": 15.0,
            "proxy": "http://proxy.example.test:8080",
            "trust_env": False,
            "verify": model_catalog.default_model_tls_context(),
        },
        "endpoint": "https://generativelanguage.googleapis.com/v1beta/models",
        "params": {"pageSize": 1000},
        "api_key": "gemini-key",
    }


def _probe_response(status_code: int, content_type: str, payload: object = None):
    class _FakeResponse:
        def __init__(self) -> None:
            self.status_code = status_code
            self.headers = {"content-type": content_type}

        def json(self):
            if payload is None:
                raise ValueError("not json")
            return payload

    return _FakeResponse()


def _probe_http_client(monkeypatch, routes: dict[str, object]) -> list[tuple]:
    """Fake the scoped httpx client used by the request-protocol probe."""

    calls: list[tuple] = []

    class _FakeHttpClient:
        def __init__(self, **kwargs):
            calls.append(("client", kwargs))

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def post(self, endpoint: str, *, headers: dict[str, str], json):
            calls.append((endpoint, dict(headers), json))
            return routes[endpoint]

    monkeypatch.setattr(model_catalog.httpx, "Client", _FakeHttpClient)
    return calls


_CHAT = "https://relay.example.test/chat/completions"
_RESPONSES = "https://relay.example.test/responses"
_CONTROL = f"https://relay.example.test/{model_catalog._ROUTE_PROBE_CONTROL_PATH}"

# A relay that routes before validating answers the control path with its own
# 404, which is what makes the other verdicts trustworthy.
_ROUTED_CONTROL = _probe_response(404, "text/plain")


def test_request_protocol_probe_selects_responses_when_the_chat_route_is_absent(monkeypatch):
    """A relay that only serves `/responses` answers `/chat/completions` with its own page."""

    calls = _probe_http_client(
        monkeypatch,
        {
            _CHAT: _probe_response(200, "text/html; charset=utf-8"),
            _RESPONSES: _probe_response(400, "application/json", {"error": {"message": "model is required"}}),
            _CONTROL: _ROUTED_CONTROL,
        },
    )

    probe = probe_request_protocol("https://relay.example.test/", "test-key", transport_mode="direct")

    assert probe.protocol is RequestProtocol.RESPONSES
    assert probe.outcome == model_catalog.PROBE_SINGLE
    assert [call[0] for call in calls[1:]] == [_CHAT, _RESPONSES, _CONTROL]
    # Probing must never run inference: an empty body is rejected by parameter
    # validation before any model is invoked.
    assert all(call[2] == {} for call in calls[1:])
    assert calls[1][1]["Authorization"] == "Bearer test-key"
    assert calls[0][0] == "client"
    assert calls[0][1]["trust_env"] is False
    assert calls[0][1]["timeout"].connect == 5.0


def test_request_protocol_probe_selects_chat_completions_when_the_responses_route_is_absent(monkeypatch):
    _probe_http_client(
        monkeypatch,
        {
            _CHAT: _probe_response(400, "application/json", {"message": "model: Field required"}),
            _RESPONSES: _probe_response(404, "text/plain"),
            _CONTROL: _ROUTED_CONTROL,
        },
    )

    probe = probe_request_protocol("https://relay.example.test", "test-key")

    assert probe.protocol is RequestProtocol.CHAT_COMPLETIONS
    assert probe.outcome == model_catalog.PROBE_SINGLE


def test_request_protocol_probe_prefers_responses_when_both_routes_answer(monkeypatch):
    _probe_http_client(
        monkeypatch,
        {
            _CHAT: _probe_response(400, "application/json", {"error": {"message": "model is required"}}),
            _RESPONSES: _probe_response(400, "application/json", {"error": {"message": "model is required"}}),
            _CONTROL: _ROUTED_CONTROL,
        },
    )

    probe = probe_request_protocol("https://relay.example.test", "test-key")

    assert probe.protocol is RequestProtocol.RESPONSES
    assert probe.outcome == model_catalog.PROBE_BOTH


def test_request_protocol_probe_accepts_a_422_validation_error(monkeypatch):
    """Providers built on FastAPI answer 422 for an empty body, not 400."""

    _probe_http_client(
        monkeypatch,
        {
            _CHAT: _probe_response(422, "application/json", {"error": {"message": "missing field `messages`"}}),
            _RESPONSES: _probe_response(422, "application/json", {"error": {"message": "missing field `model`"}}),
            _CONTROL: _ROUTED_CONTROL,
        },
    )

    probe = probe_request_protocol("https://relay.example.test", "test-key")

    assert probe.protocol is RequestProtocol.RESPONSES
    assert probe.outcome == model_catalog.PROBE_BOTH


def test_request_protocol_probe_refuses_to_guess_when_the_control_path_is_rejected_too(monkeypatch):
    """A gateway that validates the body before routing rejects every path alike.

    Aliyun's token-plan endpoint answers a path that cannot exist with the same
    "Required parameter model missing" error as a real route, so a rejected body
    there proves nothing.
    """

    _probe_http_client(
        monkeypatch,
        {
            _CHAT: _probe_response(400, "application/json", {"message": 'Required parameter "model" missing from request.'}),
            _RESPONSES: _probe_response(400, "application/json", {"message": 'Required parameter "model" missing from request.'}),
            _CONTROL: _probe_response(400, "application/json", {"message": 'Required parameter "model" missing from request.'}),
        },
    )

    probe = probe_request_protocol("https://relay.example.test", "test-key")

    assert probe.protocol is None
    assert probe.outcome == model_catalog.PROBE_UNDETERMINED


def test_request_protocol_probe_works_without_an_api_key(monkeypatch):
    """A JSON auth rejection still proves the route reached the endpoint's API layer."""

    calls = _probe_http_client(
        monkeypatch,
        {
            _CHAT: _probe_response(200, "text/html"),
            _RESPONSES: _probe_response(401, "application/json", {"code": "API_KEY_REQUIRED"}),
            _CONTROL: _probe_response(200, "text/html"),
        },
    )

    probe = probe_request_protocol("https://relay.example.test")

    assert probe.protocol is RequestProtocol.RESPONSES
    assert "Authorization" not in calls[1][1]


def test_request_protocol_probe_stays_undetermined_when_a_gateway_authenticates_before_routing(monkeypatch):
    """Every path then looks auth-gated, so the probe must not guess."""

    _probe_http_client(
        monkeypatch,
        {
            _CHAT: _probe_response(401, "application/json", {"code": "API_KEY_REQUIRED"}),
            _RESPONSES: _probe_response(401, "application/json", {"code": "API_KEY_REQUIRED"}),
            _CONTROL: _probe_response(401, "application/json", {"code": "API_KEY_REQUIRED"}),
        },
    )

    probe = probe_request_protocol("https://relay.example.test")

    assert probe.protocol is None
    assert probe.outcome == model_catalog.PROBE_UNDETERMINED


def test_request_protocol_probe_ignores_a_non_json_auth_page(monkeypatch):
    """An SSO page in front of everything says nothing about the route."""

    _probe_http_client(
        monkeypatch,
        {
            _CHAT: _probe_response(401, "text/html"),
            _RESPONSES: _probe_response(401, "text/html"),
            _CONTROL: _probe_response(401, "text/html"),
        },
    )

    assert probe_request_protocol("https://relay.example.test").outcome == model_catalog.PROBE_UNDETERMINED


def test_request_protocol_probe_leaves_the_choice_alone_when_a_route_is_inconclusive(monkeypatch):
    """Quota and server failures must never be read as "this protocol is unavailable"."""

    _probe_http_client(
        monkeypatch,
        {
            _CHAT: _probe_response(400, "application/json", {"error": {"message": "model is required"}}),
            _RESPONSES: _probe_response(429, "application/json", {"error": {"message": "rate limited"}}),
            _CONTROL: _ROUTED_CONTROL,
        },
    )

    probe = probe_request_protocol("https://relay.example.test", "test-key")

    assert probe.protocol is None
    assert probe.outcome == model_catalog.PROBE_UNDETERMINED


def test_request_protocol_probe_skips_a_missing_endpoint(monkeypatch):
    calls = _probe_http_client(monkeypatch, {})

    probe = probe_request_protocol("", "test-key")

    assert probe.protocol is None
    assert probe.outcome == model_catalog.PROBE_UNDETERMINED
    assert calls == []


def test_discovery_reads_the_advertised_modality_list(monkeypatch):
    """OpenRouter nests the list under `architecture`; other relays keep it top level."""

    assert model_catalog._image_input({"architecture": {"input_modalities": ["image", "text"]}}) is True
    assert model_catalog._image_input({"input_modalities": ["text", "image"]}) is True
    assert model_catalog._image_input({"input_modalities": ["text"]}) is False
    assert model_catalog._image_input({"input_modalities": ["IMAGE"]}) is True
    assert model_catalog._image_input({"id": "no-modality-field"}) is None
    assert model_catalog._image_input({"architecture": "not-a-mapping"}) is None


def test_builtin_vision_input_covers_names_a_relay_never_advertises():
    # `gpt-4o` is a long-lived entry in the provider package's table. A newer name
    # that table does not carry yet would answer `None`, so asserting on one would
    # test the installed dependency rather than this function.
    assert model_catalog.builtin_vision_input("openai_compatible", "gpt-4o") is True
    assert model_catalog.builtin_vision_input("anthropic", "claude-opus-5") is True
    assert model_catalog.builtin_vision_input("openai_compatible", "qwen3.8-max") is None
    # Gemini has no built-in profile table to consult.
    assert model_catalog.builtin_vision_input("google_genai", "gemini-3.6-flash") is None


def test_provider_catalog_fills_vision_from_the_builtin_table(monkeypatch):
    monkeypatch.setattr(
        model_catalog,
        "fetch_openai_model_catalog",
        lambda *_args, **_kwargs: [
            DiscoveredModel("gpt-4o"),
            DiscoveredModel("qwen3.8-max", vision_input=False),
        ],
    )

    models = fetch_provider_model_catalog("openai_compatible", "https://relay.example.test/v1", "key")

    assert [(model.model_id, model.vision_input) for model in models] == [
        ("gpt-4o", True),
        ("qwen3.8-max", False),
    ]


def test_provider_catalog_keeps_an_unknown_modality_unknown(monkeypatch):
    monkeypatch.setattr(
        model_catalog,
        "fetch_openai_model_catalog",
        lambda *_args, **_kwargs: [DiscoveredModel("unknown-model-xyz")],
    )

    models = fetch_provider_model_catalog("openai_compatible", "https://relay.example.test/v1", "key")

    assert models[0].vision_input is None


def test_provider_model_discovery_dispatches_by_provider(monkeypatch):
    monkeypatch.setattr(model_catalog, "fetch_openai_model_catalog", lambda *_args, **_kwargs: [DiscoveredModel("openai-model")])
    monkeypatch.setattr(model_catalog, "fetch_anthropic_model_catalog", lambda *_args, **_kwargs: [DiscoveredModel("claude-model")])
    monkeypatch.setattr(model_catalog, "fetch_google_genai_model_catalog", lambda *_args, **_kwargs: [DiscoveredModel("gemini-model")])

    assert fetch_provider_model_catalog("openai_compatible", "https://api.example.test/v1", "key")[0].model_id == "openai-model"
    assert fetch_provider_model_catalog("anthropic", "https://api.anthropic.com", "key")[0].model_id == "claude-model"
    assert fetch_provider_model_catalog("google_genai", "https://generativelanguage.googleapis.com", "key")[0].model_id == "gemini-model"


@pytest.mark.parametrize(
    ("transport_mode", "proxy_url", "expected"),
    [
        ("system", "", {"trust_env": True}),
        ("direct", "", {"trust_env": False}),
        ("proxy", "https://proxy.example.test:8443", {"proxy": "https://proxy.example.test:8443", "trust_env": False}),
    ],
)
def test_model_http_client_scopes_transport_without_mutating_process_environment(monkeypatch, transport_mode, proxy_url, expected):
    clients = []

    class _FakeHttpClient:
        def __init__(self, **kwargs):
            self.kwargs = kwargs
            self.closed = False
            clients.append(self)

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            self.closed = True

    monkeypatch.setattr(model_catalog.httpx, "Client", _FakeHttpClient)
    before = dict(os.environ)

    for _ in range(2):
        with model_http_client(transport_mode, proxy_url, timeout=42.0):
            pass

    expected_kwargs = {"timeout": 42.0, **expected}
    if transport_mode != "system":
        tls_context = clients[0].kwargs["verify"]
        assert tls_context is clients[1].kwargs["verify"]
        assert tls_context.verify_mode == ssl.CERT_REQUIRED
        assert tls_context.check_hostname
        expected_kwargs["verify"] = tls_context
    assert clients[0] is not clients[1]
    assert all(client.kwargs == expected_kwargs and client.closed for client in clients)
    assert dict(os.environ) == before


def test_model_profile_transport_is_validated_and_only_persists_proxy_for_proxy_mode(tmp_path: Path):
    store = Store(tmp_path / "foundation.sqlite3")

    default = store.save_profile({"name": "System", "model": "one"})
    assert default.transport_mode is TransportMode.SYSTEM
    assert default.proxy_url == ""

    direct = store.save_profile(
        {"name": "Direct", "model": "two", "transport_mode": "direct", "proxy_url": "http://ignored.example.test:8080"}
    )
    assert direct.transport_mode is TransportMode.DIRECT
    assert direct.proxy_url == ""

    proxy = store.save_profile(
        {"name": "Proxy", "model": "three", "transport_mode": "proxy", "proxy_url": "https://proxy.example.test:8443"}
    )
    assert proxy.transport_mode is TransportMode.PROXY
    assert proxy.proxy_url == "https://proxy.example.test:8443"

    with pytest.raises(ValueError, match="Transport mode"):
        store.save_profile({"name": "Invalid", "model": "four", "transport_mode": "invalid"})
    with pytest.raises(ValueError, match="proxy URL is required"):
        store.save_profile({"name": "Missing", "model": "four", "transport_mode": "proxy"})
    with pytest.raises(ValueError, match="must not include a username or password"):
        store.save_profile(
            {"name": "Credential", "model": "four", "transport_mode": "proxy", "proxy_url": "http://user:password@proxy.example.test:8080"}
        )


def test_model_profile_request_protocol_is_validated_and_persisted(tmp_path: Path):
    store = Store(tmp_path / "foundation.sqlite3")

    default = store.save_profile({"name": "Chat", "model": "one"})
    assert default.request_protocol is RequestProtocol.CHAT_COMPLETIONS

    responses = store.save_profile({"name": "Responses", "model": "two", "request_protocol": "responses"})
    assert responses.request_protocol is RequestProtocol.RESPONSES

    updated = store.save_profile({"id": responses.id, "name": "Responses", "model": "three"})
    assert updated.request_protocol is RequestProtocol.RESPONSES

    with pytest.raises(ValueError, match="Request protocol"):
        store.save_profile({"name": "Invalid", "model": "four", "request_protocol": "invalid"})


def test_provider_native_profiles_keep_endpoint_override_and_shared_transport_fields(tmp_path: Path):
    store = Store(tmp_path / "foundation.sqlite3")

    profile = store.save_profile(
        {
            "name": "Claude",
            "provider": "claude",
            "model": "claude-sonnet-4-5",
            "base_url": "https://api.example.test/v1",
            "request_protocol": "responses",
            "transport_mode": "proxy",
            "proxy_url": "https://proxy.example.test:8443",
        }
    )

    assert profile.provider is ModelProvider.ANTHROPIC
    assert profile.base_url == "https://api.example.test/v1"
    assert profile.request_protocol is RequestProtocol.PROVIDER_NATIVE
    assert profile.transport_mode is TransportMode.PROXY
    assert profile.proxy_url == "https://proxy.example.test:8443"

    defaulted = store.save_profile(
        {
            "name": "Gemini",
            "provider": "gemini",
            "model": "gemini-2.5-pro",
        }
    )

    assert defaulted.provider is ModelProvider.GOOGLE_GENAI
    assert defaulted.base_url == official_base_url_for_provider(ModelProvider.GOOGLE_GENAI)


def test_schema_v2_migrates_provider_aliases_and_preserves_native_endpoint_overrides(tmp_path: Path):
    path = tmp_path / "foundation.sqlite3"
    connection = sqlite3.connect(path)
    connection.executescript(
        """
        PRAGMA user_version = 1;
        CREATE TABLE model_profiles (
          id TEXT PRIMARY KEY, name TEXT NOT NULL, provider TEXT NOT NULL, base_url TEXT NOT NULL,
          model TEXT NOT NULL, api_key_env TEXT NOT NULL, temperature REAL NOT NULL,
          request_protocol TEXT NOT NULL, transport_mode TEXT NOT NULL, proxy_url TEXT NOT NULL,
          is_default INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL, updated_at TEXT NOT NULL
        );
        INSERT INTO model_profiles VALUES
          ('openai', 'OpenAI', 'openai', 'https://api.example.test/v1', 'gpt', 'OPENAI_KEY', 0.2, 'responses', 'proxy', 'https://proxy.example.test:8443', 1, '2026-01-01T00:00:00+00:00', '2026-01-01T00:00:00+00:00'),
          ('claude', 'Claude', 'claude', 'https://legacy.example.test/v1', 'claude-sonnet-4-5', 'ANTHROPIC_KEY', 0.2, 'responses', 'proxy', 'https://proxy.example.test:8443', 0, '2026-01-01T00:00:00+00:00', '2026-01-01T00:00:00+00:00'),
          ('gemini', 'Gemini', 'gemini', 'https://legacy.example.test/v1', 'gemini-2.5-pro', 'GEMINI_KEY', 0.2, 'responses', 'direct', '', 0, '2026-01-01T00:00:00+00:00', '2026-01-01T00:00:00+00:00');
        """
    )
    connection.commit()
    connection.close()

    store = Store(path)

    rows = {profile.id: profile for profile in store.model_profiles()}
    assert rows["openai"].provider is ModelProvider.OPENAI_COMPATIBLE
    assert rows["openai"].base_url == "https://api.example.test/v1"
    assert rows["openai"].request_protocol is RequestProtocol.RESPONSES
    assert rows["openai"].transport_mode is TransportMode.PROXY
    assert rows["claude"].provider is ModelProvider.ANTHROPIC
    assert rows["claude"].base_url == "https://legacy.example.test/v1"
    assert rows["claude"].request_protocol is RequestProtocol.PROVIDER_NATIVE
    assert rows["claude"].transport_mode is TransportMode.PROXY
    assert rows["claude"].proxy_url == "https://proxy.example.test:8443"
    assert rows["gemini"].provider is ModelProvider.GOOGLE_GENAI
    assert rows["gemini"].base_url == "https://legacy.example.test/v1"
    assert store.conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION


def test_schema_v3_fills_blank_provider_native_official_base_urls(tmp_path: Path):
    path = tmp_path / "foundation.sqlite3"
    connection = sqlite3.connect(path)
    connection.executescript(
        """
        PRAGMA user_version = 2;
        CREATE TABLE model_profiles (
          id TEXT PRIMARY KEY, name TEXT NOT NULL, provider TEXT NOT NULL, base_url TEXT NOT NULL,
          model TEXT NOT NULL, api_key_env TEXT NOT NULL, temperature REAL NOT NULL,
          request_protocol TEXT NOT NULL, transport_mode TEXT NOT NULL, proxy_url TEXT NOT NULL,
          is_default INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL, updated_at TEXT NOT NULL
        );
        INSERT INTO model_profiles VALUES
          ('claude', 'Claude', 'anthropic', '', 'claude-sonnet-4-5', 'ANTHROPIC_KEY', 0.2, 'chat_completions', 'system', '', 0, '2026-01-01T00:00:00+00:00', '2026-01-01T00:00:00+00:00'),
          ('gemini', 'Gemini', 'google_genai', '', 'gemini-2.5-pro', 'GEMINI_KEY', 0.2, 'chat_completions', 'system', '', 0, '2026-01-01T00:00:00+00:00', '2026-01-01T00:00:00+00:00'),
          ('gateway', 'Gateway', 'google_genai', 'https://gateway.example.test/gemini', 'gemini-2.5-pro', 'GEMINI_KEY', 0.2, 'chat_completions', 'system', '', 0, '2026-01-01T00:00:00+00:00', '2026-01-01T00:00:00+00:00');
        """
    )
    connection.commit()
    connection.close()

    store = Store(path)

    rows = {profile.id: profile for profile in store.model_profiles()}
    assert rows["claude"].base_url == official_base_url_for_provider(ModelProvider.ANTHROPIC)
    assert rows["gemini"].base_url == official_base_url_for_provider(ModelProvider.GOOGLE_GENAI)
    assert rows["gateway"].base_url == "https://gateway.example.test/gemini"
    assert store.conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION


def test_schema_v5_repairs_saved_default_models_into_catalog_from_v4(tmp_path: Path):
    path = tmp_path / "foundation.sqlite3"
    connection = sqlite3.connect(path)
    connection.executescript(
        """
        PRAGMA user_version = 4;
        CREATE TABLE model_profiles (
          id TEXT PRIMARY KEY, name TEXT NOT NULL,
          provider TEXT NOT NULL DEFAULT 'openai_compatible' CHECK (provider IN ('openai_compatible', 'anthropic', 'google_genai')),
          base_url TEXT NOT NULL,
          model TEXT NOT NULL, api_key_env TEXT NOT NULL, temperature REAL NOT NULL,
          request_protocol TEXT NOT NULL DEFAULT 'chat_completions' CHECK (request_protocol IN ('chat_completions', 'responses')),
          transport_mode TEXT NOT NULL DEFAULT 'system' CHECK (transport_mode IN ('system', 'direct', 'proxy')),
          proxy_url TEXT NOT NULL DEFAULT '',
          is_default INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL, updated_at TEXT NOT NULL
        );
        CREATE TABLE model_catalog (
          profile_id TEXT NOT NULL REFERENCES model_profiles(id) ON DELETE CASCADE,
          model_id TEXT NOT NULL,
          context_window INTEGER,
          capability_source TEXT NOT NULL DEFAULT 'unknown',
          discovered_at TEXT NOT NULL, updated_at TEXT NOT NULL,
          PRIMARY KEY (profile_id, model_id)
        );
        INSERT INTO model_profiles VALUES
          ('gemini', 'Gemini', 'google_genai', 'https://generativelanguage.googleapis.com/v1beta', 'gemini-3.5-pro', 'GEMINI_KEY', 0.2, 'chat_completions', 'system', '', 1, '2026-01-01T00:00:00+00:00', '2026-01-01T00:00:00+00:00');
        INSERT INTO model_catalog VALUES
          ('gemini', 'gemini-2.5-pro', 1000000, 'manual', '2026-01-01T00:00:00+00:00', '2026-01-01T00:00:00+00:00');
        """
    )
    connection.commit()
    connection.close()

    store = Store(path)

    assert store.model_profiles()[0].base_url == official_base_url_for_provider(ModelProvider.GOOGLE_GENAI)
    assert store.models_for_profile("gemini") == ["gemini-2.5-pro", "gemini-3.5-pro"]
    assert store.model_capability_for_profile("gemini", "gemini-2.5-pro").source is ModelCapabilitySource.MANUAL
    assert store.model_capability_for_profile("gemini", "gemini-3.5-pro").source is ModelCapabilitySource.UNKNOWN
    assert store.model_capability_for_profile("gemini", "gemini-2.5-pro").vision_input is False
    assert store.model_capability_for_profile("gemini", "gemini-3.5-pro").vision_input is False
    assert store.conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION


def test_schema_v6_migrates_legacy_gemini_official_base_url_only(tmp_path: Path):
    path = tmp_path / "foundation.sqlite3"
    connection = sqlite3.connect(path)
    connection.executescript(
        """
        PRAGMA user_version = 5;
        CREATE TABLE model_profiles (
          id TEXT PRIMARY KEY, name TEXT NOT NULL,
          provider TEXT NOT NULL DEFAULT 'openai_compatible' CHECK (provider IN ('openai_compatible', 'anthropic', 'google_genai')),
          base_url TEXT NOT NULL,
          model TEXT NOT NULL, api_key_env TEXT NOT NULL, temperature REAL NOT NULL,
          request_protocol TEXT NOT NULL DEFAULT 'chat_completions' CHECK (request_protocol IN ('chat_completions', 'responses')),
          transport_mode TEXT NOT NULL DEFAULT 'system' CHECK (transport_mode IN ('system', 'direct', 'proxy')),
          proxy_url TEXT NOT NULL DEFAULT '',
          is_default INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL, updated_at TEXT NOT NULL
        );
        CREATE TABLE model_catalog (
          profile_id TEXT NOT NULL REFERENCES model_profiles(id) ON DELETE CASCADE,
          model_id TEXT NOT NULL,
          context_window INTEGER,
          capability_source TEXT NOT NULL DEFAULT 'unknown',
          discovered_at TEXT NOT NULL, updated_at TEXT NOT NULL,
          PRIMARY KEY (profile_id, model_id)
        );
        INSERT INTO model_profiles VALUES
          ('official', 'Gemini', 'google_genai', 'https://generativelanguage.googleapis.com/v1beta', 'gemini-2.5-pro', 'GEMINI_KEY', 0.2, 'chat_completions', 'system', '', 1, '2026-01-01T00:00:00+00:00', '2026-01-01T00:00:00+00:00'),
          ('gateway', 'Gateway', 'google_genai', 'https://gateway.example.test/gemini/v1beta', 'gemini-2.5-pro', 'GEMINI_KEY', 0.2, 'chat_completions', 'system', '', 0, '2026-01-01T00:00:00+00:00', '2026-01-01T00:00:00+00:00');
        """
    )
    connection.commit()
    connection.close()

    store = Store(path)

    rows = {profile.id: profile for profile in store.model_profiles()}
    assert rows["official"].base_url == official_base_url_for_provider(ModelProvider.GOOGLE_GENAI)
    assert rows["gateway"].base_url == "https://gateway.example.test/gemini/v1beta"
    assert store.conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION


def test_pre_baseline_model_profile_table_requires_rebuild(tmp_path: Path):
    path = tmp_path / "foundation.sqlite3"
    connection = sqlite3.connect(path)
    connection.executescript(
        """
        CREATE TABLE model_profiles (
          id TEXT PRIMARY KEY, name TEXT NOT NULL, provider TEXT NOT NULL, base_url TEXT NOT NULL,
          model TEXT NOT NULL, api_key_env TEXT NOT NULL, temperature REAL NOT NULL,
          is_default INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL, updated_at TEXT NOT NULL
        );
        INSERT INTO model_profiles VALUES ('legacy', 'Legacy', 'openai_compatible', '', 'legacy-model', 'LEGACY_KEY', 0.2, 1, '2026-01-01T00:00:00+00:00', '2026-01-01T00:00:00+00:00');
        """
    )
    connection.commit()
    connection.close()

    with pytest.raises(RuntimeError, match="predates the v1 baseline"):
        Store(path)


def test_deleting_default_profile_promotes_another_profile(tmp_path: Path):
    store = Store(tmp_path / "foundation.sqlite3")
    first = store.save_profile({"name": "First", "model": "one", "is_default": True})
    second = store.save_profile({"name": "Second", "model": "two", "is_default": False})

    store.delete_profile(first.id)

    assert store.default_profile().id == second.id


def test_profile_update_retains_its_api_key_environment_name(tmp_path: Path):
    store = Store(tmp_path / "foundation.sqlite3")
    saved = store.save_profile({"name": "First", "model": "one", "api_key_env": "FIRST_KEY", "is_default": True})

    updated = store.save_profile({"id": saved.id, "name": "Renamed", "model": "two"})

    assert updated.api_key_env == "FIRST_KEY"


def test_shared_api_key_environment_remains_referenced_after_one_profile_deletes(tmp_path: Path):
    store = Store(tmp_path / "foundation.sqlite3")
    first = store.save_profile({"name": "First", "model": "one", "api_key_env": "SHARED_KEY"})
    store.save_profile({"name": "Second", "model": "two", "api_key_env": "SHARED_KEY"})

    store.delete_profile(first.id)

    assert store.api_key_env_is_referenced("SHARED_KEY")


def test_desktop_reasoning_templates_api_persists_to_runtime_database(tmp_path: Path, monkeypatch):
    monkeypatch.setenv(env_name("DATA_DIR"), str(tmp_path / "data"))
    monkeypatch.setenv("HYPERAGENT_MODE", "desktop")
    import app.main as main

    main = importlib.reload(main)
    template = {
        "id": "openai-high",
        "name": "OpenAI high",
        "provider": "openai_compatible",
        "request_protocol": "chat_completions",
        "levels": [{"id": "high", "label": "High", "parameters": {"reasoning_effort": "high"}}],
    }
    headers = {main.RUNTIME_WRITE_TOKEN_HEADER: main.RUNTIME_WRITE_TOKEN}

    with TestClient(main.app) as client:
        saved = client.put("/reasoning-templates", headers=headers, json={"templates": [template]})
        assert saved.status_code == 200
        saved_templates = saved.json()["templates"]
        assert next(item for item in saved_templates if item["id"] == template["id"]) == template
        assert len(saved_templates) == 13
        assert client.get("/reasoning-templates").json() == {"templates": saved_templates}

    reopened = Store(tmp_path / "data" / "foundation.sqlite3")
    persisted = reopened.reasoning_templates()
    assert next(item for item in persisted if item["id"] == template["id"]) == template
    assert len(persisted) == 13


def test_desktop_model_configuration_templates_api_persists_edits(tmp_path: Path, monkeypatch):
    monkeypatch.setenv(env_name("DATA_DIR"), str(tmp_path / "data"))
    monkeypatch.setenv("HYPERAGENT_MODE", "desktop")
    import app.main as main

    main = importlib.reload(main)
    headers = {main.RUNTIME_WRITE_TOKEN_HEADER: main.RUNTIME_WRITE_TOKEN}

    with TestClient(main.app) as client:
        original = client.get("/model-configuration-templates")
        assert original.status_code == 200
        templates = original.json()["templates"]
        assert len(templates) == 9
        glm_chat = next(item for item in templates if item["id"] == "glm-chat-completions")
        glm_responses = next(item for item in templates if item["id"] == "glm-responses")
        assert glm_chat["base_url"] == "https://open.bigmodel.cn/api/paas/v4"
        assert glm_chat["request_protocol"] == "chat_completions"
        assert glm_chat["request_protocol_locked"] is True
        assert glm_chat["default_model"] == "glm-5.3-flash"
        assert len(glm_chat["models"]) == 13
        assert glm_responses["base_url"] == "https://open.bigmodel.cn/api/v1"
        assert glm_responses["request_protocol"] == "responses"
        assert glm_responses["request_protocol_locked"] is True
        assert glm_responses["default_model"] == "glm-5.4"
        assert glm_responses["models"] == glm_chat["models"]
        gemini = next(item for item in templates if item["id"] == "gemini-official")
        gemini["base_url"] = "https://gateway.example.test/gemini"

        saved = client.put(
            "/model-configuration-templates",
            headers=headers,
            json={"templates": templates},
        )

        assert saved.status_code == 200
        persisted_gemini = next(item for item in saved.json()["templates"] if item["id"] == "gemini-official")
        assert persisted_gemini["base_url"] == "https://gateway.example.test/gemini"
        assert persisted_gemini["builtin_modified"] is True

    reopened = Store(tmp_path / "data" / "foundation.sqlite3")
    persisted = reopened.model_configuration_templates()
    assert next(item for item in persisted if item["id"] == "gemini-official")["base_url"] == "https://gateway.example.test/gemini"
