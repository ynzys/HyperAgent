import importlib
from pathlib import Path

from fastapi.testclient import TestClient

from app.model_catalog import PROBE_BOTH, PROBE_SINGLE, DiscoveredModel, ProtocolProbe
from app.models import RequestProtocol
from app.product import env_name


def test_conversation_model_profile_can_be_selected_and_changed_via_api(tmp_path: Path, monkeypatch):
    monkeypatch.setenv(env_name("DATA_DIR"), str(tmp_path / "data"))
    import app.main as main

    main = importlib.reload(main)
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    client = TestClient(main.app)

    project = client.post("/projects/open", json={"path": str(workspace)}).json()["project"]
    first = client.post("/model-profiles", json={"name": "First", "model": "model-one"}).json()
    second = client.post("/model-profiles", json={"name": "Second", "model": "model-two"}).json()

    created = client.post(
        f"/projects/{project['id']}/conversations",
        json={"model_profile_id": first["id"], "title": "Planning"},
    )
    assert created.status_code == 200
    conversation = created.json()
    assert conversation["model_profile_id"] == first["id"]
    assert conversation["title"] == "Planning"

    updated = client.patch(
        f"/conversations/{conversation['id']}/model-profile",
        json={"model_profile_id": second["id"]},
    )
    assert updated.status_code == 200
    assert updated.json()["model_profile_id"] == second["id"]

    detail = client.get(f"/conversations/{conversation['id']}")
    assert detail.status_code == 200
    assert detail.json()["conversation"]["model_profile_id"] == second["id"]

    cleared = client.patch(
        f"/conversations/{conversation['id']}/model-profile",
        json={"model_profile_id": None},
    )
    assert cleared.status_code == 200
    assert cleared.json()["model_profile_id"] is None

    invalid = client.post(
        f"/projects/{project['id']}/conversations",
        json={"model_profile_id": "missing-profile"},
    )
    assert invalid.status_code == 404

    invalid_update = client.patch(
        f"/conversations/{conversation['id']}/model-profile",
        json={"model_profile_id": "missing-profile"},
    )
    assert invalid_update.status_code == 404


def test_model_profile_transport_is_validated_and_used_for_model_discovery(tmp_path: Path, monkeypatch):
    monkeypatch.setenv(env_name("DATA_DIR"), str(tmp_path / "data"))
    import app.main as main

    main = importlib.reload(main)
    client = TestClient(main.app)

    invalid_mode = client.post("/model-profiles", json={"name": "Invalid", "model": "model", "transport_mode": "not-a-mode"})
    assert invalid_mode.status_code == 422

    missing_proxy = client.post("/model-profiles", json={"name": "Missing proxy", "model": "model", "transport_mode": "proxy"})
    assert missing_proxy.status_code == 422

    credential_proxy = client.post(
        "/model-profiles",
        json={"name": "Credential proxy", "model": "model", "transport_mode": "proxy", "proxy_url": "http://user:password@proxy.example.test:8080"},
    )
    assert credential_proxy.status_code == 422

    invalid_protocol = client.post("/model-profiles", json={"name": "Invalid protocol", "model": "model", "request_protocol": "not-a-protocol"})
    assert invalid_protocol.status_code == 422

    empty_model = client.post("/model-profiles", json={"name": "Empty model", "model": "   "})
    assert empty_model.status_code == 422

    created = client.post(
        "/model-profiles",
        json={
            "name": "Proxy profile",
            "model": "model",
            "base_url": "https://api.example.test/v1",
            "request_protocol": "responses",
            "transport_mode": "proxy",
            "proxy_url": "http://proxy.example.test:8080",
            "api_key": "test-key-not-returned",
        },
    )
    assert created.status_code == 200
    profile = created.json()
    assert profile["transport_mode"] == "proxy"
    assert profile["proxy_url"] == "http://proxy.example.test:8080"
    assert profile["request_protocol"] == "responses"
    assert profile["api_key_length"] == len("test-key-not-returned")
    assert "test-key-not-returned" not in created.text

    received = {}

    def fake_fetch(provider, base_url, api_key, *, transport_mode, proxy_url):
        received.update({"provider": provider, "base_url": base_url, "api_key_configured": bool(api_key), "transport_mode": transport_mode, "proxy_url": proxy_url})
        return ["model-a", "model-b"]

    monkeypatch.setattr(main, "fetch_provider_model_catalog", fake_fetch)
    refreshed = client.post(f"/model-profiles/{profile['id']}/models/refresh")

    assert refreshed.status_code == 200
    assert refreshed.json()["models"] == ["model", "model-a", "model-b"]
    assert received == {
        "provider": "openai_compatible",
        "base_url": "https://api.example.test/v1",
        "api_key_configured": True,
        "transport_mode": "proxy",
        "proxy_url": "http://proxy.example.test:8080",
    }


def test_provider_native_profiles_save_and_use_provider_model_refresh(tmp_path: Path, monkeypatch):
    monkeypatch.setenv(env_name("DATA_DIR"), str(tmp_path / "data"))
    import app.main as main

    main = importlib.reload(main)
    client = TestClient(main.app)

    created = client.post(
        "/model-profiles",
        json={
            "name": "Claude",
            "provider": "anthropic",
            "model": "claude-sonnet-4-5",
            "base_url": "https://api.example.test/v1",
            "request_protocol": "responses",
            "transport_mode": "proxy",
            "proxy_url": "http://proxy.example.test:8080",
            "api_key": "anthropic-key-not-returned",
        },
    )

    assert created.status_code == 200
    profile = created.json()
    assert profile["provider"] == "anthropic"
    assert profile["base_url"] == "https://api.example.test/v1"
    assert profile["request_protocol"] == "provider_native"
    assert profile["transport_mode"] == "proxy"
    assert profile["proxy_url"] == "http://proxy.example.test:8080"
    assert "anthropic-key-not-returned" not in created.text

    received = []

    def fake_fetch(provider, base_url, api_key, *, transport_mode, proxy_url):
        received.append({"provider": provider, "base_url": base_url, "api_key": api_key, "transport_mode": transport_mode, "proxy_url": proxy_url})
        return ["claude-sonnet-4-5"] if provider == "anthropic" else ["gemini-2.5-pro"]

    monkeypatch.setattr(main, "fetch_provider_model_catalog", fake_fetch)
    preview = client.post(
        "/model-profiles/models/preview",
        json={
            "name": "Gemini",
            "provider": "google_genai",
            "model": "gemini-2.5-pro",
            "api_key": "gemini-key",
        },
    )
    assert preview.status_code == 200
    assert preview.json()["base_url"] == "https://generativelanguage.googleapis.com"
    assert preview.json()["models"] == ["gemini-2.5-pro"]

    refreshed = client.post(f"/model-profiles/{profile['id']}/models/refresh")
    assert refreshed.status_code == 200
    assert refreshed.json()["models"] == ["claude-sonnet-4-5"]
    assert received == [
        {
            "provider": "google_genai",
            "base_url": "https://generativelanguage.googleapis.com",
            "api_key": "gemini-key",
            "transport_mode": "system",
            "proxy_url": "",
        },
        {
            "provider": "anthropic",
            "base_url": "https://api.example.test/v1",
            "api_key": "anthropic-key-not-returned",
            "transport_mode": "proxy",
            "proxy_url": "http://proxy.example.test:8080",
        },
    ]


def test_detect_protocol_endpoint_reports_the_recommendation_without_a_key(monkeypatch, tmp_path: Path):
    monkeypatch.setenv(env_name("DATA_DIR"), str(tmp_path / "data"))
    import app.main as main

    main = importlib.reload(main)
    client = TestClient(main.app)
    probed: list[dict[str, object]] = []

    def fake_probe(base_url, api_key, *, transport_mode, proxy_url):
        probed.append({"base_url": base_url, "api_key": api_key, "transport_mode": transport_mode, "proxy_url": proxy_url})
        return ProtocolProbe(RequestProtocol.RESPONSES, PROBE_SINGLE)

    monkeypatch.setattr(main, "probe_request_protocol", fake_probe)

    detected = client.post(
        "/model-profiles/models/detect-protocol",
        json={"name": "Relay", "base_url": "https://relay.example.test/v1", "transport_mode": "direct"},
    )

    assert detected.status_code == 200
    assert detected.json() == {
        "base_url": "https://relay.example.test/v1",
        "request_protocol": "responses",
        "outcome": "single",
    }
    assert probed == [
        {
            "base_url": "https://relay.example.test/v1",
            "api_key": "",
            "transport_mode": "direct",
            "proxy_url": "",
        }
    ]

    without_url = client.post("/model-profiles/models/detect-protocol", json={"name": "Relay", "base_url": ""})
    assert without_url.status_code == 400
    assert len(probed) == 1


def test_detect_protocol_endpoint_reuses_a_saved_key_and_skips_provider_native(monkeypatch, tmp_path: Path):
    monkeypatch.setenv(env_name("DATA_DIR"), str(tmp_path / "data"))
    import app.main as main

    main = importlib.reload(main)
    client = TestClient(main.app)
    saved = client.post(
        "/model-profiles",
        json={"name": "Existing", "base_url": "https://relay.example.test/v1", "model": "relay-model", "api_key": "saved-key"},
    ).json()
    probed: list[str] = []

    def fake_probe(base_url, api_key, *, transport_mode, proxy_url):
        probed.append(api_key)
        return ProtocolProbe(RequestProtocol.CHAT_COMPLETIONS, PROBE_BOTH)

    monkeypatch.setattr(main, "probe_request_protocol", fake_probe)

    detected = client.post(
        "/model-profiles/models/detect-protocol",
        json={"id": saved["id"], "name": "Existing", "base_url": saved["base_url"]},
    )

    assert detected.status_code == 200
    assert detected.json()["request_protocol"] == "chat_completions"
    assert detected.json()["outcome"] == "both"
    assert probed == ["saved-key"]

    native = client.post(
        "/model-profiles/models/detect-protocol",
        json={"name": "Claude", "provider": "anthropic", "model": "claude-sonnet-4-5"},
    )

    assert native.status_code == 200
    assert native.json()["outcome"] == "unsupported"
    assert native.json()["request_protocol"] is None
    assert probed == ["saved-key"]


def test_preview_keeps_listing_models_without_probing_the_protocol(monkeypatch, tmp_path: Path):
    monkeypatch.setenv(env_name("DATA_DIR"), str(tmp_path / "data"))
    import app.main as main

    main = importlib.reload(main)
    client = TestClient(main.app)
    monkeypatch.setattr(main, "fetch_provider_model_catalog", lambda *_args, **_kwargs: ["model-a"])
    probed: list[str] = []
    monkeypatch.setattr(main, "probe_request_protocol", lambda *args, **kwargs: probed.append("probe"))

    preview = client.post(
        "/model-profiles/models/preview",
        json={"name": "Relay", "base_url": "https://relay.example.test/v1", "api_key": "relay-key"},
    )

    assert preview.status_code == 200
    assert preview.json()["models"] == ["model-a"]
    assert "request_protocol" not in preview.json()
    assert probed == []


def test_discovery_persists_vision_without_clearing_a_manual_choice(monkeypatch, tmp_path: Path):
    monkeypatch.setenv(env_name("DATA_DIR"), str(tmp_path / "data"))
    import app.main as main

    main = importlib.reload(main)
    client = TestClient(main.app)
    saved = client.post(
        "/model-profiles",
        json={"name": "Relay", "base_url": "https://relay.example.test/v1", "model": "manual-model", "api_key": "relay-key"},
    ).json()
    client.put(
        f"/model-profiles/{saved['id']}/model-capabilities",
        json={"model_id": "manual-model", "context_window": 12_000, "vision_state": "supported"},
    )

    def fake_fetch(*_args, **_kwargs):
        return [
            DiscoveredModel("manual-model", context_window=200_000, vision_input=False),
            DiscoveredModel("provider-model", context_window=8_192, vision_input=True),
            DiscoveredModel("unknown-model"),
        ]

    monkeypatch.setattr(main, "fetch_provider_model_catalog", fake_fetch)
    refreshed = client.post(f"/model-profiles/{saved['id']}/models/refresh")

    assert refreshed.status_code == 200
    capabilities = {item["model_id"]: item for item in refreshed.json()["capabilities"]}
    # The manual row keeps both of its own answers.
    assert capabilities["manual-model"]["vision_input"] is True
    assert capabilities["manual-model"]["vision_state"] == "supported"
    assert capabilities["manual-model"]["context_window"] == 12_000
    assert capabilities["manual-model"]["source"] == "manual"
    # Discovery fills a row it owns, and leaves an unknown modality untouched.
    assert capabilities["provider-model"]["vision_input"] is True
    assert capabilities["provider-model"]["vision_state"] == "supported"
    assert capabilities["unknown-model"]["vision_input"] is False
    assert capabilities["unknown-model"]["source"] == "unknown"
    assert capabilities["unknown-model"]["vision_state"] == "unknown"


def test_auto_model_capability_restores_the_advertised_window(monkeypatch, tmp_path: Path):
    monkeypatch.setenv(env_name("DATA_DIR"), str(tmp_path / "data"))
    import app.main as main

    main = importlib.reload(main)
    client = TestClient(main.app)
    saved = client.post(
        "/model-profiles",
        json={"name": "Relay", "base_url": "https://relay.example.test/v1", "model": "relay-model", "api_key": "relay-key"},
    ).json()
    assert client.put(
        f"/model-profiles/{saved['id']}/model-capabilities",
        json={"model_id": "relay-model", "context_window": 12_000, "vision_state": "supported"},
    ).json()["source"] == "manual"

    monkeypatch.setattr(
        main,
        "fetch_provider_model_catalog",
        lambda *_args, **_kwargs: [main.DiscoveredModel("relay-model", context_window=200_000)],
    )
    restored = client.post(
        f"/model-profiles/{saved['id']}/model-capabilities/auto",
        json={"model_id": "relay-model"},
    )

    assert restored.status_code == 200
    assert restored.json()["context_window"] == 200_000
    assert restored.json()["source"] == "provider"
    # The manual vision choice survives a context-window restore.
    assert restored.json()["vision_input"] is True
    assert client.get(f"/model-profiles/{saved['id']}/models").json()["capabilities"][0]["source"] == "provider"


def test_auto_model_capability_restores_vision_without_a_context_window(monkeypatch, tmp_path: Path):
    """An Anthropic-compatible relay advertises no window, but its vision support is known."""

    monkeypatch.setenv(env_name("DATA_DIR"), str(tmp_path / "data"))
    import app.main as main

    main = importlib.reload(main)
    client = TestClient(main.app)
    saved = client.post(
        "/model-profiles",
        json={"name": "Claude relay", "provider": "anthropic", "base_url": "https://relay.example.test", "model": "claude-sonnet-5", "api_key": "relay-key"},
    ).json()
    before = client.get(f"/model-profiles/{saved['id']}/models").json()
    assert before["capabilities"][0]["vision_input"] is False

    monkeypatch.setattr(
        main,
        "fetch_provider_model_catalog",
        lambda *_args, **_kwargs: [DiscoveredModel("claude-sonnet-5", vision_input=True)],
    )
    restored = client.post(f"/model-profiles/{saved['id']}/model-capabilities/auto", json={"model_id": "claude-sonnet-5"})

    assert restored.status_code == 200
    assert restored.json()["vision_input"] is True
    assert restored.json()["context_window"] is None
    # The window was not discovered, so the row must not become discovery-owned;
    # otherwise the next refresh would clear a window this endpoint never sends.
    assert restored.json()["source"] == "unknown"


def test_auto_model_capability_tracks_vision_provenance_separately(monkeypatch, tmp_path: Path):
    """An endpoint can know vision support while advertising no context window."""

    monkeypatch.setenv(env_name("DATA_DIR"), str(tmp_path / "data"))
    import app.main as main

    main = importlib.reload(main)
    client = TestClient(main.app)
    saved = client.post(
        "/model-profiles",
        json={"name": "Claude relay", "provider": "anthropic", "base_url": "https://relay.example.test", "model": "claude-sonnet-5", "api_key": "relay-key"},
    ).json()
    monkeypatch.setattr(
        main,
        "fetch_provider_model_catalog",
        lambda *_args, **_kwargs: [DiscoveredModel("claude-sonnet-5", vision_input=True)],
    )

    restored = client.post(f"/model-profiles/{saved['id']}/model-capabilities/auto", json={"model_id": "claude-sonnet-5"}).json()

    # The window stayed unknown, so the row keeps its own source while visual
    # input is recorded as auto-detected.
    assert restored["source"] == "unknown"
    assert restored["vision_source"] == "provider"
    assert restored["vision_input"] is True

    stored = client.get(f"/model-profiles/{saved['id']}/models").json()["capabilities"][0]
    assert stored["vision_source"] == "provider"

    # A manual save owns both fields again.
    manual = client.put(
        f"/model-profiles/{saved['id']}/model-capabilities",
        json={"model_id": "claude-sonnet-5", "context_window": 12_000, "vision_state": "unsupported"},
    ).json()
    assert manual["source"] == "manual"
    assert manual["vision_source"] == "manual"
    assert manual["vision_state"] == "unsupported"


def test_preview_reports_vision_provenance(monkeypatch, tmp_path: Path):
    monkeypatch.setenv(env_name("DATA_DIR"), str(tmp_path / "data"))
    import app.main as main

    main = importlib.reload(main)
    client = TestClient(main.app)
    monkeypatch.setattr(
        main,
        "fetch_provider_model_catalog",
        lambda *_args, **_kwargs: [
            DiscoveredModel("known-model", context_window=8_192, vision_input=True),
            DiscoveredModel("unknown-model"),
        ],
    )

    preview = client.post(
        "/model-profiles/models/preview",
        json={"name": "Relay", "base_url": "https://relay.example.test/v1", "api_key": "relay-key"},
    )

    capabilities = {item["model_id"]: item for item in preview.json()["capabilities"]}
    assert (capabilities["known-model"]["source"], capabilities["known-model"]["vision_source"]) == ("provider", "provider")
    assert (capabilities["unknown-model"]["source"], capabilities["unknown-model"]["vision_source"]) == ("unknown", "unknown")


def test_auto_model_capability_reports_an_endpoint_that_advertises_nothing(monkeypatch, tmp_path: Path):
    monkeypatch.setenv(env_name("DATA_DIR"), str(tmp_path / "data"))
    import app.main as main

    main = importlib.reload(main)
    client = TestClient(main.app)
    saved = client.post(
        "/model-profiles",
        json={"name": "Relay", "base_url": "https://relay.example.test/v1", "model": "relay-model", "api_key": "relay-key"},
    ).json()
    monkeypatch.setattr(main, "fetch_provider_model_catalog", lambda *_args, **_kwargs: [main.DiscoveredModel("relay-model")])

    missing_window = client.post(f"/model-profiles/{saved['id']}/model-capabilities/auto", json={"model_id": "relay-model"})
    assert missing_window.status_code == 400
    # The code is what a localized client maps; the detail stays a readable fallback.
    assert missing_window.json()["detail"]["code"] == "capability_not_advertised"
    assert "advertises no context window or vision support" in missing_window.json()["detail"]["detail"]

    unknown_model = client.post(f"/model-profiles/{saved['id']}/model-capabilities/auto", json={"model_id": "not-listed"})
    assert unknown_model.status_code == 400
    assert unknown_model.json()["detail"]["code"] == "capability_model_not_listed"
    assert "does not list" in unknown_model.json()["detail"]["detail"]

    monkeypatch.setattr(main, "fetch_provider_model_catalog", lambda *_args, **_kwargs: (_ for _ in ()).throw(ValueError("Model discovery failed (401)")))
    no_key = client.post(f"/model-profiles/{saved['id']}/model-capabilities/auto", json={"model_id": "relay-model"})
    assert no_key.status_code == 400


def test_auto_model_capability_reports_missing_setup_as_codes(monkeypatch, tmp_path: Path):
    monkeypatch.setenv(env_name("DATA_DIR"), str(tmp_path / "data"))
    import app.main as main

    main = importlib.reload(main)
    client = TestClient(main.app)
    saved = client.post("/model-profiles", json={"name": "Relay", "base_url": "https://relay.example.test/v1", "model": "relay-model"}).json()

    no_key = client.post(f"/model-profiles/{saved['id']}/model-capabilities/auto", json={"model_id": "relay-model"})
    assert no_key.status_code == 400
    assert no_key.json()["detail"]["code"] == "capability_key_missing"

    client.post("/model-profiles", json={"id": saved["id"], "name": "Relay", "base_url": "", "model": "relay-model", "api_key": "relay-key"})
    no_url = client.post(f"/model-profiles/{saved['id']}/model-capabilities/auto", json={"model_id": "relay-model"})
    assert no_url.status_code == 400
    assert no_url.json()["detail"]["code"] == "capability_url_missing"


def test_preview_keeps_a_hand_set_window_visible(monkeypatch, tmp_path: Path):
    """Discovery must not make a manual window look replaced before the user saves."""

    monkeypatch.setenv(env_name("DATA_DIR"), str(tmp_path / "data"))
    import app.main as main

    main = importlib.reload(main)
    client = TestClient(main.app)
    saved = client.post(
        "/model-profiles",
        json={"name": "Relay", "base_url": "https://relay.example.test/v1", "model": "relay-model", "api_key": "relay-key"},
    ).json()
    client.put(
        f"/model-profiles/{saved['id']}/model-capabilities",
        json={"model_id": "relay-model", "context_window": 12_000, "vision_state": "supported"},
    )
    monkeypatch.setattr(
        main,
        "fetch_provider_model_catalog",
        lambda *_args, **_kwargs: [main.DiscoveredModel("relay-model", context_window=200_000), main.DiscoveredModel("other-model", context_window=8_192)],
    )

    preview = client.post(
        "/model-profiles/models/preview",
        json={"id": saved["id"], "name": "Relay", "base_url": saved["base_url"], "api_key": "relay-key"},
    )

    assert preview.status_code == 200
    capabilities = {item["model_id"]: item for item in preview.json()["capabilities"]}
    assert capabilities["relay-model"]["context_window"] == 12_000
    assert capabilities["relay-model"]["source"] == "manual"
    assert capabilities["relay-model"]["vision_source"] == "manual"
    assert capabilities["relay-model"]["vision_input"] is True
    assert capabilities["relay-model"]["vision_state"] == "supported"
    assert capabilities["other-model"]["context_window"] == 8_192
    assert capabilities["other-model"]["source"] == "provider"


def test_preview_preserves_context_and_vision_sources_independently(monkeypatch, tmp_path: Path):
    monkeypatch.setenv(env_name("DATA_DIR"), str(tmp_path / "data"))
    import app.main as main

    main = importlib.reload(main)
    client = TestClient(main.app)
    saved = client.post(
        "/model-profiles",
        json={"name": "Relay", "base_url": "https://relay.example.test/v1", "model": "relay-model", "api_key": "relay-key"},
    ).json()
    # Manual context plus unknown vision must not hide newly discovered vision.
    client.put(
        f"/model-profiles/{saved['id']}/model-capabilities",
        json={"model_id": "relay-model", "context_window": 12_000, "vision_state": "unknown"},
    )
    monkeypatch.setattr(
        main,
        "fetch_provider_model_catalog",
        lambda *_args, **_kwargs: [main.DiscoveredModel("relay-model", context_window=200_000, vision_input=True)],
    )
    preview = client.post(
        "/model-profiles/models/preview",
        json={"id": saved["id"], "name": "Relay", "base_url": saved["base_url"], "api_key": "relay-key"},
    )
    entry = preview.json()["capabilities"][0]
    assert entry["context_window"] == 12_000
    assert entry["source"] == "manual"
    assert entry["vision_input"] is True
    assert entry["vision_source"] == "provider"
    assert entry["vision_state"] == "supported"

    # A window-only provider result must not hide an independently manual vision choice.
    client.put(
        f"/model-profiles/{saved['id']}/model-capabilities",
        json={"model_id": "relay-model", "context_window": 12_000, "vision_state": "supported"},
    )
    monkeypatch.setattr(
        main,
        "fetch_provider_model_catalog",
        lambda *_args, **_kwargs: [main.DiscoveredModel("relay-model", context_window=200_000)],
    )
    preview = client.post(
        "/model-profiles/models/preview",
        json={"id": saved["id"], "name": "Relay", "base_url": saved["base_url"], "api_key": "relay-key"},
    )
    entry = preview.json()["capabilities"][0]
    assert entry["context_window"] == 12_000
    assert entry["source"] == "manual"
    assert entry["vision_input"] is True
    assert entry["vision_source"] == "manual"
    assert entry["vision_state"] == "supported"


def test_unsaved_profile_preview_does_not_persist_a_catalog_or_change_saved_profiles(tmp_path: Path, monkeypatch):
    monkeypatch.setenv(env_name("DATA_DIR"), str(tmp_path / "data"))
    import app.main as main

    main = importlib.reload(main)
    client = TestClient(main.app)
    received = {}
    saved = client.post(
        "/model-profiles",
        json={"name": "Saved connection", "base_url": "https://api.example.test/v1", "model": "saved-model"},
    ).json()
    assert client.put(
        f"/model-profiles/{saved['id']}/model-capabilities",
        json={"model_id": "saved-model", "context_window": 32_768, "vision_state": "supported"},
    ).status_code == 200
    before_preview = client.get(f"/model-profiles/{saved['id']}/models").json()
    assert before_preview["capabilities"][0]["vision_input"] is True

    def fake_fetch(provider, base_url, api_key, *, transport_mode, proxy_url):
        received.update({"provider": provider, "base_url": base_url, "api_key": api_key, "transport_mode": transport_mode, "proxy_url": proxy_url})
        return ["model-a", "model-b"]

    monkeypatch.setattr(main, "fetch_provider_model_catalog", fake_fetch)
    preview = client.post(
        "/model-profiles/models/preview",
        json={
            "name": "Unsaved local model",
            "base_url": "https://api.example.test/v1",
            "api_key": "preview-key-not-persisted",
            "transport_mode": "direct",
        },
    )

    assert preview.status_code == 200
    preview_catalog = preview.json()
    assert preview_catalog["base_url"] == "https://api.example.test/v1"
    assert preview_catalog["models"] == ["model-a", "model-b"]
    assert [item["model_id"] for item in preview_catalog["capabilities"]] == ["model-a", "model-b"]
    assert "preview-key-not-persisted" not in preview.text
    assert [profile["id"] for profile in client.get("/model-profiles").json()] == [saved["id"]]
    assert client.get(f"/model-profiles/{saved['id']}/models").json() == before_preview
    assert main.store.conn.execute("SELECT COUNT(*) FROM model_catalog").fetchone()[0] == 1
    assert received == {
        "provider": "openai_compatible",
        "base_url": "https://api.example.test/v1",
        "api_key": "preview-key-not-persisted",
        "transport_mode": "direct",
        "proxy_url": "",
    }


def test_saved_profile_preview_uses_current_form_settings_and_falls_back_to_its_saved_key(tmp_path: Path, monkeypatch):
    monkeypatch.setenv(env_name("DATA_DIR"), str(tmp_path / "data"))
    import app.main as main

    main = importlib.reload(main)
    client = TestClient(main.app)
    saved = client.post(
        "/model-profiles",
        json={"name": "Existing", "base_url": "https://old.example.test/v1", "model": "old-model", "api_key": "saved-key"},
    ).json()
    received = {}

    def fake_fetch(provider, base_url, api_key, *, transport_mode, proxy_url):
        received.update({"provider": provider, "base_url": base_url, "api_key": api_key, "transport_mode": transport_mode, "proxy_url": proxy_url})
        return ["new-model"]

    monkeypatch.setattr(main, "fetch_provider_model_catalog", fake_fetch)
    preview = client.post(
        "/model-profiles/models/preview",
        json={
            "id": saved["id"],
            "name": "Existing",
            "base_url": "https://new.example.test/v1",
            "model": "old-model",
            "transport_mode": "direct",
        },
    )

    assert preview.status_code == 200
    assert preview.json()["models"] == ["new-model"]
    assert received == {
        "provider": "openai_compatible",
        "base_url": "https://new.example.test/v1",
        "api_key": "saved-key",
        "transport_mode": "direct",
        "proxy_url": "",
    }


def test_saved_profile_key_is_revealed_only_by_its_explicit_local_endpoint(tmp_path: Path, monkeypatch):
    monkeypatch.setenv(env_name("DATA_DIR"), str(tmp_path / "data"))
    import app.main as main

    main = importlib.reload(main)
    client = TestClient(main.app)
    profile = client.post("/model-profiles", json={"name": "Personal", "model": "model", "api_key": "local-only-key"}).json()

    assert "local-only-key" not in client.get("/model-profiles").text
    assert client.get("/model-profiles").json()[0]["api_key_length"] == len("local-only-key")
    reveal = client.get(f"/model-profiles/{profile['id']}/api-key")
    assert reveal.status_code == 200
    assert reveal.json() == {"api_key": "local-only-key"}
    assert client.get("/model-profiles/missing/api-key").status_code == 404
