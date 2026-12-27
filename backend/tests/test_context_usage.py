import importlib
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage
from langchain_core.messages.utils import count_tokens_approximately

from app.context_usage import estimate_context_usage
from app.models import DEFAULT_AUTO_COMPACT_THRESHOLD, Message, MessageRole, RunStatus
from app.service import RuntimeService
from app.store import Store
from app.product import env_name


def test_context_usage_uses_the_full_context_window_as_input_budget():
    timestamp = datetime.now(timezone.utc)
    usage = estimate_context_usage(
        [
            Message(
                id="message-1",
                conversation_id="conversation-1",
                role=MessageRole.USER,
                content="Earlier message",
                state="complete",
                created_at=timestamp,
            )
        ],
        "Current draft",
        context_window=10_000,
        auto_compact_threshold=0.85,
    )

    assert usage.remaining_tokens == 10_000 - usage.estimated_prompt_tokens
    assert "output_token_reserve" not in usage.model_dump()
    assert "max_output_tokens" not in usage.model_dump()
    assert usage.auto_compact_threshold == 0.85


def test_context_usage_reports_the_effective_compacted_history():
    timestamp = datetime.now(timezone.utc)
    usage = estimate_context_usage(
        [
            "Here is a summary of the conversation to date: retained facts.",
            Message(
                id="message-2",
                conversation_id="conversation-1",
                role=MessageRole.ASSISTANT,
                content="The recent assistant reply remains in the next prompt.",
                state="complete",
                created_at=timestamp,
            ),
        ],
        "Current draft",
        context_window=10_000,
        auto_compact_threshold=0.72,
        is_compacted=True,
    )

    assert usage.is_compacted is True
    assert usage.auto_compact_threshold == 0.72
    assert usage.history_tokens < 1_000


def test_context_usage_uses_the_same_counter_as_runtime_compaction():
    messages = [
        HumanMessage(content="\u4e2d\u6587\u5386\u53f2\u4fe1\u606f" * 200),
        AIMessage(content="\u6700\u8fd1\u7684\u52a9\u624b\u56de\u590d" * 120),
    ]
    draft = "\u672c\u6b21\u7528\u6237\u8f93\u5165" * 40

    usage = estimate_context_usage(
        messages,
        draft,
        context_window=20_000,
        auto_compact_threshold=0.85,
    )

    expected = count_tokens_approximately([
        SystemMessage(content="You are HyperAgent in base chat mode. Answer from the conversation only. This Run has no filesystem, shell, web, MCP, or subagent tools. Do not claim to inspect project files, execute commands, or change local data."),
        *messages,
        HumanMessage(content=draft),
    ])
    assert usage.estimated_prompt_tokens == expected


def test_model_capabilities_are_scoped_to_profile_and_model(tmp_path: Path):
    store = Store(tmp_path / "foundation.sqlite3")
    endpoint = "https://example.test/v1"
    first = store.save_profile({"name": "First", "base_url": endpoint, "model": "model-a"})
    second = store.save_profile({"name": "Second", "base_url": endpoint, "model": "model-a"})

    saved = store.save_model_capability(first.id, "model-a", context_window=32_768)
    same_model_on_second_profile = store.model_capability_for_profile(second.id, "model-a")
    other_model = store.model_capability_for_profile(first.id, "model-b")

    assert saved.context_window == 32_768
    assert saved.source == "manual"
    assert same_model_on_second_profile.context_window is None
    assert other_model.context_window is None
    assert "output_token_reserve" not in saved.model_dump()
    assert saved.max_output_tokens is None


def test_pre_baseline_model_catalog_requires_rebuild(tmp_path: Path):
    path = tmp_path / "foundation.sqlite3"
    connection = sqlite3.connect(path)
    connection.executescript(
        """
        CREATE TABLE model_profiles (
          id TEXT PRIMARY KEY, name TEXT NOT NULL, provider TEXT NOT NULL, base_url TEXT NOT NULL,
          model TEXT NOT NULL, api_key_env TEXT NOT NULL, temperature REAL NOT NULL,
          request_protocol TEXT NOT NULL, transport_mode TEXT NOT NULL, proxy_url TEXT NOT NULL,
          context_window INTEGER, output_token_reserve INTEGER NOT NULL DEFAULT 4096,
          is_default INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL, updated_at TEXT NOT NULL
        );
        CREATE TABLE model_catalog (
          base_url TEXT NOT NULL, model_id TEXT NOT NULL, discovered_at TEXT NOT NULL,
          PRIMARY KEY (base_url, model_id)
        );
        INSERT INTO model_profiles VALUES
          ('legacy', 'Legacy', 'openai_compatible', 'https://legacy.example.test/v1/', 'legacy-model', 'LEGACY_KEY', 0.2,
           'chat_completions', 'system', '', 32768, 2048, 1, '2026-01-01T00:00:00+00:00', '2026-01-01T00:00:00+00:00');
        INSERT INTO model_catalog VALUES
          ('https://legacy.example.test/v1', 'legacy-model', '2026-01-01T00:00:00+00:00');
        """
    )
    connection.commit()
    connection.close()

    with pytest.raises(RuntimeError, match="predates the v1 baseline"):
        Store(path)


def test_context_settings_are_singleton_and_validated(tmp_path: Path):
    store = Store(tmp_path / "foundation.sqlite3")

    assert store.context_settings().auto_compact_threshold == DEFAULT_AUTO_COMPACT_THRESHOLD
    assert store.context_settings().office_document_max_size_mib == 100
    updated = store.save_context_settings(0.9, office_document_max_size_mib=64)

    assert updated.auto_compact_threshold == 0.9
    assert updated.office_document_max_size_mib == 64
    assert store.context_settings().auto_compact_threshold == 0.9
    assert store.context_settings().office_document_max_size_mib == 64
    store.save_context_settings(0.85)
    assert store.context_settings().office_document_max_size_mib == 64
    assert store.conn.execute("SELECT COUNT(*) FROM context_settings").fetchone()[0] == 1
    with pytest.raises(ValueError, match="greater than 0"):
        store.save_context_settings(0)
    with pytest.raises(ValueError, match="between 0 and 1"):
        store.save_context_settings(True)


def test_run_snapshot_freezes_context_settings(tmp_path: Path):
    store = Store(tmp_path / "foundation.sqlite3")
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    endpoint = "https://example.test/v1"
    profile = store.save_profile({"name": "Configured", "base_url": endpoint, "model": "model-a"})
    store.save_model_capability(profile.id, "model-a", context_window=32_768)
    store.save_context_settings(0.9)
    service = RuntimeService(store)
    conversation = store.create_conversation(store.open_project(str(workspace)).id, profile.id, "model-a")
    _message, run = store.begin_run(
        conversation.id,
        "queued input",
        service._snapshot(profile),
        service._capability_snapshot(profile),
    )
    store.save_context_settings(0.75)

    assert run.model_snapshot["context_settings"] == {
        "auto_compact_threshold": 0.9,
        "office_document_max_size_mib": 100,
    }
    assert run.model_snapshot["enable_general_purpose_subagent"] is False
    assert service._auto_compact_threshold_for_run(run) == 0.9
    assert service._general_purpose_enabled_for_run(run) is False
    assert service._auto_compact_threshold_for_run(run.model_copy(update={"model_snapshot": {}})) == 0.75
    assert service._general_purpose_enabled_for_run(run.model_copy(update={"model_snapshot": {}})) is False
    assert store.context_settings().auto_compact_threshold == 0.75
    store.save_application_settings(enable_general_purpose_subagent=True)
    _message, enabled_run = store.begin_run(
        conversation.id,
        "queued input with general-purpose",
        service._snapshot(profile),
        service._capability_snapshot(profile),
    )
    store.save_application_settings(enable_general_purpose_subagent=False)
    assert enabled_run.model_snapshot["enable_general_purpose_subagent"] is True
    assert service._general_purpose_enabled_for_run(enabled_run) is True
    assert store.application_settings().enable_general_purpose_subagent is False


def test_run_snapshot_applies_reasoning_level_override_without_changing_model_default(tmp_path: Path):
    store = Store(tmp_path / "foundation.sqlite3")
    profile = store.save_profile({
        "name": "Responses",
        "model": "model-a",
        "request_protocol": "responses",
        "model_parameter_config": {
            "reasoning_levels_by_protocol": {
                "responses": [{"id": "low", "label": "Low", "parameters": {"reasoning": {"effort": "low", "summary": "auto"}}}],
            },
        },
    })
    service = RuntimeService(store)

    snapshot = service._capability_snapshot(profile, reasoning_level="low")
    saved_capability = store.model_capability_for_profile(profile.id, "model-a")

    assert snapshot["model_capability"]["reasoning_levels_by_protocol"] == {"responses": "low"}
    assert saved_capability.reasoning_levels_by_protocol == {}


def test_run_snapshot_uses_endpoint_default_when_requested(tmp_path: Path):
    store = Store(tmp_path / "foundation.sqlite3")
    profile = store.save_profile({
        "name": "Responses",
        "model": "model-a",
        "request_protocol": "responses",
        "model_parameter_config": {
            "reasoning_levels_by_protocol": {
                "responses": [{"id": "high", "label": "High", "parameters": {"reasoning": {"effort": "high"}}}],
            },
        },
    })
    store.save_model_capability(profile.id, "model-a", context_window=10_000, reasoning_level="high")
    service = RuntimeService(store)

    snapshot = service._capability_snapshot(profile, use_model_default=True)
    stored_capability = store.model_capability_for_profile(profile.id, "model-a")

    assert "reasoning_level" not in snapshot["model_capability"]
    assert "responses" not in snapshot["model_capability"]["reasoning_levels_by_protocol"]
    assert snapshot["model_capability"]["context_window"] == 10_000
    assert stored_capability.reasoning_levels_by_protocol == {"responses": "high"}


def test_send_request_rejects_a_default_and_explicit_reasoning_level_together():
    from app.main import SendMessageRequest

    with pytest.raises(ValueError, match="Choose a configured reasoning level or the model default"):
        SendMessageRequest(
            content="hello",
            reasoning_level="high",
            use_model_default=True,
        )


def test_run_snapshot_rejects_excluded_reasoning_level_override(tmp_path: Path):
    store = Store(tmp_path / "foundation.sqlite3")
    profile = store.save_profile({
        "name": "Chat Completions",
        "model": "model-a",
        "model_parameter_config": {
            "reasoning_levels": [{"id": "low", "label": "Low", "parameters": {"reasoning_effort": "low"}}],
        },
    })
    store.save_model_capability(profile.id, "model-a", context_window=10_000, reasoning_level_exclusions=["low"])
    service = RuntimeService(store)

    with pytest.raises(ValueError, match="disabled for this model"):
        service._capability_snapshot(profile, reasoning_level="low")


def test_retired_context_fields_are_rejected_by_public_requests(tmp_path: Path, monkeypatch):
    monkeypatch.setenv(env_name("DATA_DIR"), str(tmp_path / "data"))
    import app.main as main

    main = importlib.reload(main)
    client = TestClient(main.app)
    retired_profile = client.post(
        "/model-profiles",
        json={"name": "Retired", "model": "model-a", "output_token_reserve": 4_096},
    )
    profile = client.post("/model-profiles", json={"name": "Configured", "model": "model-a"}).json()
    retired_capability = client.put(
        f"/model-profiles/{profile['id']}/model-capabilities",
        json={"model_id": "model-a", "context_window": 10_000, "output_token_reserve": 2_048},
    )

    assert retired_profile.status_code == 422
    assert retired_capability.status_code == 422


def test_context_settings_api_reads_updates_and_validates_the_singleton(tmp_path: Path, monkeypatch):
    monkeypatch.setenv(env_name("DATA_DIR"), str(tmp_path / "data"))
    import app.main as main

    main = importlib.reload(main)
    client = TestClient(main.app)

    assert client.get("/context-settings").json() == {
        "auto_compact_threshold": DEFAULT_AUTO_COMPACT_THRESHOLD,
        "office_document_max_size_mib": 100,
    }
    assert client.put(
        "/context-settings",
        json={"auto_compact_threshold": 0.9, "office_document_max_size_mib": 64},
    ).json() == {"auto_compact_threshold": 0.9, "office_document_max_size_mib": 64}
    assert client.put("/context-settings", json={"auto_compact_threshold": 1}).status_code == 422
    assert client.put(
        "/context-settings",
        json={"auto_compact_threshold": 0.9, "output_token_reserve": 4_096},
    ).status_code == 422


def test_context_usage_api_uses_the_active_conversation_model_context_window(tmp_path: Path, monkeypatch):
    monkeypatch.setenv(env_name("DATA_DIR"), str(tmp_path / "data"))
    import app.main as main

    main = importlib.reload(main)
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    client = TestClient(main.app)

    project = client.post("/projects/open", json={"path": str(workspace)}).json()["project"]
    profile = client.post(
        "/model-profiles",
        json={"name": "Configured", "base_url": "https://models.example.test/v1", "model": "model-a"},
    ).json()
    configured = client.put(
        f"/model-profiles/{profile['id']}/model-capabilities",
        json={"model_id": "model-a", "context_window": 10_000, "max_output_tokens": 2_048},
    )
    assert configured.status_code == 200
    assert configured.json()["source"] == "manual"
    assert "output_token_reserve" not in configured.json()

    conversation = client.post(
        f"/projects/{project['id']}/conversations",
        json={"model_profile_id": profile["id"], "model_id": "model-a"},
    ).json()
    _message, run = main.store.begin_run(conversation["id"], "A prior user message", {"mode": "demo"})
    assistant = main.store.create_assistant_message(run.id)
    main.store.append_message(assistant.id, "A prior assistant reply", complete=True)
    main.store.mark_run(run.id, RunStatus.SUCCEEDED)

    response = client.post(f"/conversations/{conversation['id']}/context-usage", json={"draft": "A current draft"})

    assert response.status_code == 200
    usage = response.json()
    assert usage["is_estimate"] is True
    assert usage["context_window"] == 10_000
    assert usage["remaining_tokens"] == 10_000 - usage["estimated_prompt_tokens"]
    assert usage["auto_compact_threshold"] == DEFAULT_AUTO_COMPACT_THRESHOLD
    assert usage["is_compacted"] is False
    assert "output_token_reserve" not in usage
    assert "max_output_tokens" not in usage

    catalog = client.get(f"/model-profiles/{profile['id']}/models").json()
    assert catalog["models"] == ["model-a"]
    assert "output_token_reserve" not in catalog["capabilities"][0]
    assert catalog["capabilities"][0]["max_output_tokens"] == 2_048


def test_context_usage_api_prefers_the_latest_provider_usage(tmp_path: Path, monkeypatch):
    monkeypatch.setenv(env_name("DATA_DIR"), str(tmp_path / "data"))
    import app.main as main

    main = importlib.reload(main)
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    client = TestClient(main.app)

    project = client.post("/projects/open", json={"path": str(workspace)}).json()["project"]
    profile = client.post(
        "/model-profiles",
        json={"name": "Configured", "base_url": "https://models.example.test/v1", "model": "model-a"},
    ).json()
    assert client.put(
        f"/model-profiles/{profile['id']}/model-capabilities",
        json={"model_id": "model-a", "context_window": 100_000},
    ).status_code == 200
    conversation = client.post(
        f"/projects/{project['id']}/conversations",
        json={"model_profile_id": profile["id"], "model_id": "model-a"},
    ).json()
    _message, run = main.store.begin_run(conversation["id"], "A prior user message", {"mode": "demo"})
    main.store.add_event(
        run.id,
        "model_usage",
        {"source": "provider_usage", "agent_role": "parent", "input_tokens": 54_000, "output_tokens": 321, "total_tokens": 54_321},
    )
    main.store.add_event(
        run.id,
        "model_usage",
        {"source": "provider_usage", "agent_role": "child", "input_tokens": 99_000, "output_tokens": 2_000, "total_tokens": 101_000},
    )
    main.store.mark_run(run.id, RunStatus.SUCCEEDED)

    response = client.post(f"/conversations/{conversation['id']}/context-usage", json={})

    assert response.status_code == 200
    usage = response.json()
    assert usage["is_estimate"] is False
    assert usage["usage_source"] == "provider_usage"
    assert usage["estimated_prompt_tokens"] == 54_000
    assert usage["history_tokens"] == 54_000
    assert usage["remaining_tokens"] == 100_000 - 54_000

    drafted = client.post(
        f"/conversations/{conversation['id']}/context-usage",
        json={"draft": "A new draft prompt"},
    ).json()
    assert drafted["is_estimate"] is True
    assert drafted["usage_source"] == "provider_usage"
    assert drafted["estimated_prompt_tokens"] > 54_000


def test_context_usage_falls_back_when_only_child_usage_is_available(tmp_path: Path, monkeypatch):
    monkeypatch.setenv(env_name("DATA_DIR"), str(tmp_path / "data"))
    import app.main as main

    main = importlib.reload(main)
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    client = TestClient(main.app)
    project = client.post("/projects/open", json={"path": str(workspace)}).json()["project"]
    profile = client.post(
        "/model-profiles",
        json={"name": "Configured", "base_url": "https://models.example.test/v1", "model": "model-a"},
    ).json()
    client.put(
        f"/model-profiles/{profile['id']}/model-capabilities",
        json={"model_id": "model-a", "context_window": 100_000},
    )
    conversation = client.post(
        f"/projects/{project['id']}/conversations",
        json={"model_profile_id": profile["id"], "model_id": "model-a"},
    ).json()
    _message, run = main.store.begin_run(conversation["id"], "Prior user content", {"mode": "demo"})
    main.store.add_event(
        run.id,
        "model_usage",
        {"source": "provider_usage", "agent_role": "child", "input_tokens": 90_000, "output_tokens": 10_000, "total_tokens": 100_000},
    )
    main.store.mark_run(run.id, RunStatus.SUCCEEDED)

    response = client.post(f"/conversations/{conversation['id']}/context-usage", json={})

    assert response.status_code == 200
    usage = response.json()
    assert usage["is_estimate"] is True
    assert usage["usage_source"] == "estimate"
    assert usage["estimated_prompt_tokens"] < 90_000


def test_context_usage_ignores_provider_usage_recorded_before_compaction(tmp_path: Path, monkeypatch):
    monkeypatch.setenv(env_name("DATA_DIR"), str(tmp_path / "data"))
    import app.main as main

    main = importlib.reload(main)
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    client = TestClient(main.app)

    project = client.post("/projects/open", json={"path": str(workspace)}).json()["project"]
    profile = client.post(
        "/model-profiles",
        json={"name": "Configured", "base_url": "https://models.example.test/v1", "model": "model-a"},
    ).json()
    assert client.put(
        f"/model-profiles/{profile['id']}/model-capabilities",
        json={"model_id": "model-a", "context_window": 30_000},
    ).status_code == 200
    conversation = client.post(
        f"/projects/{project['id']}/conversations",
        json={"model_profile_id": profile["id"], "model_id": "model-a"},
    ).json()
    _message, run = main.store.begin_run(conversation["id"], "A large pre-compaction prompt", {"mode": "demo"})
    main.store.add_event(
        run.id,
        "model_usage",
        {"source": "provider_usage", "input_tokens": 29_000, "output_tokens": 500, "total_tokens": 29_500},
    )
    main.store.mark_run(run.id, RunStatus.SUCCEEDED)
    main.store.record_compaction(
        conversation["id"],
        event_key="automatic-1",
        source="automatic",
        run_id=run.id,
        summary="The useful context is now short.",
        model_id="model-a",
        context_window=30_000,
        auto_compact_threshold=DEFAULT_AUTO_COMPACT_THRESHOLD,
    )

    response = client.post(f"/conversations/{conversation['id']}/context-usage", json={})

    assert response.status_code == 200
    usage = response.json()
    assert usage["is_estimate"] is True
    assert usage["usage_source"] == "estimate"
    assert usage["estimated_prompt_tokens"] < 29_500


def test_context_usage_is_isolated_between_profiles_sharing_a_base_url(tmp_path: Path, monkeypatch):
    monkeypatch.setenv(env_name("DATA_DIR"), str(tmp_path / "data"))
    import app.main as main

    main = importlib.reload(main)
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    client = TestClient(main.app)
    project = client.post("/projects/open", json={"path": str(workspace)}).json()["project"]
    first = client.post(
        "/model-profiles",
        json={"name": "First", "base_url": "https://models.example.test/v1", "model": "model-a"},
    ).json()
    second = client.post(
        "/model-profiles",
        json={"name": "Second", "base_url": "https://models.example.test/v1", "model": "model-a"},
    ).json()
    assert client.put(
        f"/model-profiles/{first['id']}/model-capabilities",
        json={"model_id": "model-a", "context_window": 10_000},
    ).status_code == 200

    first_conversation = client.post(
        f"/projects/{project['id']}/conversations",
        json={"model_profile_id": first['id'], "model_id": "model-a"},
    ).json()
    second_conversation = client.post(
        f"/projects/{project['id']}/conversations",
        json={"model_profile_id": second['id'], "model_id": "model-a"},
    ).json()

    first_usage = client.post(f"/conversations/{first_conversation['id']}/context-usage", json={}).json()
    second_usage = client.post(f"/conversations/{second_conversation['id']}/context-usage", json={}).json()

    assert first_usage["context_window"] == 10_000
    assert second_usage["context_window"] is None
    assert client.get(f"/model-profiles/{first['id']}/models").json()["models"] == ["model-a"]
    second_catalog = client.get(f"/model-profiles/{second['id']}/models").json()
    assert second_catalog["models"] == ["model-a"]
    assert second_catalog["capabilities"][0]["context_window"] is None


def test_context_usage_reports_unknown_when_the_selected_model_has_no_capability(tmp_path: Path, monkeypatch):
    monkeypatch.setenv(env_name("DATA_DIR"), str(tmp_path / "data"))
    import app.main as main

    main = importlib.reload(main)
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    client = TestClient(main.app)
    project = client.post("/projects/open", json={"path": str(workspace)}).json()["project"]
    profile = client.post("/model-profiles", json={"name": "Unknown", "model": "model"}).json()
    conversation = client.post(
        f"/projects/{project['id']}/conversations",
        json={"model_profile_id": profile["id"]},
    ).json()

    unknown = client.post(f"/conversations/{conversation['id']}/context-usage", json={}).json()

    assert unknown["context_window"] is None
    assert unknown["remaining_tokens"] is None
    assert unknown["usage_ratio"] is None
    assert "output_token_reserve" not in unknown
    assert "max_output_tokens" not in unknown
