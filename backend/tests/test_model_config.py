import importlib
import os
import sqlite3
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.env_store import LocalEnvStore
from app import model_catalog
from app.model_catalog import DiscoveredModel, fetch_openai_model_catalog, fetch_openai_models, model_http_client
from app.models import RequestProtocol, TransportMode
from app.store import Store


def test_local_env_store_persists_key_without_exposing_it(tmp_path: Path, monkeypatch):
    env_name = "HYPERAGENT_TEST_MODEL_KEY"
    monkeypatch.delenv(env_name, raising=False)
    path = tmp_path / ".env"
    secrets = LocalEnvStore(path)

    secrets.set(env_name, "test-secret")

    assert secrets.configured(env_name)
    assert os.environ[env_name] == "test-secret"
    assert "test-secret" in path.read_text(encoding="utf-8")
    reloaded = LocalEnvStore(path)
    assert reloaded.configured(env_name)
    reloaded.remove(env_name)
    assert not reloaded.configured(env_name)


def test_model_catalog_is_cached_per_profile(tmp_path: Path):
    store = Store(tmp_path / "foundation.sqlite3")
    profile = store.save_profile({"name": "Configured", "base_url": "https://example.test/v1", "model": "model-a"})

    assert store.replace_models_for_profile(profile.id, ["model-b", "model-a", "model-a"]) == ["model-a", "model-b"]
    assert store.replace_models_for_profile(profile.id, ["model-c"]) == ["model-c"]


def test_saving_a_profile_persists_its_previewed_model_catalog(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("HYPERAGENT_DATA_DIR", str(tmp_path / "data"))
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


def test_manual_model_capability_survives_a_provider_catalog_refresh(tmp_path: Path):
    store = Store(tmp_path / "foundation.sqlite3")
    profile = store.save_profile({"name": "Configured", "base_url": "https://example.test/v1", "model": "model-a"})
    store.save_model_capability(
        profile.id,
        "model-a",
        context_window=32_768,
    )

    store.replace_models_for_profile(
        profile.id,
        [DiscoveredModel(model_id="model-a", context_window=128_000)],
    )

    capability = store.model_capability_for_profile(profile.id, "model-a")
    assert capability.source == "manual"
    assert capability.context_window == 32_768


def test_deleting_one_model_leaves_the_rest_and_is_idempotent(tmp_path: Path):
    store = Store(tmp_path / "foundation.sqlite3")
    profile = store.save_profile({"name": "Configured", "model": "model-a"})
    store.replace_models_for_profile(profile.id, ["model-a", "model-b"])

    assert store.delete_model_capability(profile.id, "model-a") == ["model-b"]
    # Deleting an unknown or already-removed ID is a no-op, not an error.
    assert store.delete_model_capability(profile.id, "model-a") == ["model-b"]
    assert store.models_for_profile(profile.id) == ["model-b"]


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
    assert clients[0].kwargs == {"timeout": 15.0, "proxy": "http://proxy.example.test:3128", "trust_env": False}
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
        DiscoveredModel(model_id="advertised-model", context_window=65_536),
        DiscoveredModel(model_id="plain-model"),
    ]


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

    with model_http_client(transport_mode, proxy_url, timeout=42.0):
        pass

    assert clients[0].kwargs == {"timeout": 42.0, **expected}
    assert clients[0].closed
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


def test_legacy_model_profile_table_migrates_to_system_transport(tmp_path: Path):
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

    store = Store(path)
    profile = store._profile_or_raise("legacy")

    assert profile.transport_mode is TransportMode.SYSTEM
    assert profile.proxy_url == ""
    assert profile.request_protocol is RequestProtocol.CHAT_COMPLETIONS
    columns = {row["name"] for row in store.conn.execute("PRAGMA table_info(model_profiles)")}
    assert {"request_protocol", "transport_mode", "proxy_url"}.issubset(columns)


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
