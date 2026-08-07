import json
import sqlite3
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from pathlib import Path

import pytest

from app.models import ExecutionBackend, PermissionDecision, PermissionPolicy, ProjectPermissionPreset, RunStatus, permission_policy_for_preset
from app.store import Store


def test_project_conversation_and_run_are_persistent(tmp_path: Path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    store = Store(tmp_path / "state" / "foundation.sqlite3")
    project = store.open_project(str(workspace))
    conversation = store.create_conversation(project.id)
    assert conversation.title == "New chat"
    message, run = store.begin_run(conversation.id, "Explain this project", {"mode": "demo"})
    assert message.content == "Explain this project"
    assert run.status == RunStatus.QUEUED
    binding = store.binding(conversation.id)
    reopened = Store(tmp_path / "state" / "foundation.sqlite3").conversation_detail(conversation.id)
    assert binding["thread_id"]
    assert "thread_id" not in reopened.model_dump()
    assert reopened.messages[0].content == "Explain this project"
    assert reopened.runs[0].id == run.id


def test_project_permission_policies_are_scoped_and_persistent(tmp_path: Path):
    first_workspace = tmp_path / "first"
    second_workspace = tmp_path / "second"
    first_workspace.mkdir()
    second_workspace.mkdir()
    database = tmp_path / "state" / "foundation.sqlite3"
    store = Store(database)

    first = store.open_project(str(first_workspace))
    assert store.project_permission_policy(first.id).filesystem_read == PermissionDecision.INTERRUPT

    store.save_application_settings("https://www.baidu.com", ProjectPermissionPreset.PROJECT_FULL)
    second = store.open_project(str(second_workspace))
    assert store.project_permission_policy(second.id).filesystem_read == PermissionDecision.ALLOW
    assert store.project_permission_policy(second.id).filesystem_write == PermissionDecision.ALLOW
    assert store.project_permission_policy(second.id).execution_backend == ExecutionBackend.FILESYSTEM
    assert store.project_permission_policy(second.id).execute == PermissionDecision.DENY
    assert store.project_permission_policy(first.id).filesystem_read == PermissionDecision.INTERRUPT

    store.save_project_permission_preset(first.id, ProjectPermissionPreset.FULL_ACCESS)
    reopened = Store(database)
    restored = reopened.project_permission_policy(first.id)
    assert restored.execution_backend == ExecutionBackend.LOCAL_SHELL
    assert restored.filesystem_read == PermissionDecision.ALLOW
    assert restored.filesystem_write == PermissionDecision.ALLOW
    assert restored.execute == PermissionDecision.ALLOW


def test_permission_policy_migration_restores_original_preset_boundaries(tmp_path: Path):
    database = tmp_path / "state" / "foundation.sqlite3"
    store = Store(database)
    policies = [
        (
            {
                "workspace_read": "approval",
                "workspace_write": "approval",
                "shell_execute": "deny",
            },
            ProjectPermissionPreset.CONTROLLED,
        ),
        (
            {
                "workspace_read": "allow",
                "workspace_write": "allow",
                "shell_execute": "deny",
            },
            ProjectPermissionPreset.PROJECT_FULL,
        ),
        (
            {
                "execution_backend": "local_shell",
                "filesystem_read": "interrupt",
                "filesystem_write": "interrupt",
                "execute": "interrupt",
            },
            ProjectPermissionPreset.CONTROLLED,
        ),
        (
            {
                "execution_backend": "local_shell",
                "filesystem_read": "allow",
                "filesystem_write": "allow",
                "execute": "interrupt",
            },
            ProjectPermissionPreset.PROJECT_FULL,
        ),
        (
            {
                "workspace_read": "allow",
                "workspace_write": "allow",
                "shell_execute": "allow",
            },
            ProjectPermissionPreset.FULL_ACCESS,
        ),
    ]
    project_ids: list[tuple[str, ProjectPermissionPreset]] = []
    for index, (serialized, expected_preset) in enumerate(policies):
        workspace = tmp_path / f"workspace-{index}"
        workspace.mkdir()
        project = store.open_project(str(workspace))
        with store.transaction() as conn:
            conn.execute(
                "UPDATE projects SET permission_policy_json = ? WHERE id = ?",
                (json.dumps(serialized), project.id),
            )
        project_ids.append((project.id, expected_preset))

    reopened = Store(database)
    for project_id, expected_preset in project_ids:
        expected = permission_policy_for_preset(expected_preset)
        assert reopened.project_permission_policy(project_id) == expected
        persisted = reopened.conn.execute(
            "SELECT permission_policy_json FROM projects WHERE id = ?",
            (project_id,),
        ).fetchone()["permission_policy_json"]
        assert json.loads(persisted) == expected.model_dump(mode="json")


def test_additive_run_and_event_columns_do_not_break_writes_after_a_code_rollback(tmp_path: Path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    database = tmp_path / "state" / "foundation.sqlite3"
    store = Store(database)
    project = store.open_project(str(workspace))
    conversation = store.create_conversation(project.id)

    store.conn.executescript(
        """
        ALTER TABLE runs ADD COLUMN runtime_session_id TEXT;
        ALTER TABLE runs ADD COLUMN parent_run_id TEXT;
        ALTER TABLE runs ADD COLUMN capability_snapshot_id TEXT;
        ALTER TABLE runs ADD COLUMN tool_registry_revision TEXT;
        ALTER TABLE events ADD COLUMN schema_version INTEGER NOT NULL DEFAULT 1;
        ALTER TABLE events ADD COLUMN dedupe_key TEXT;
        """
    )
    store.conn.commit()

    reopened = Store(database)
    _message, run = reopened.begin_run(conversation.id, "continue chatting", {"mode": "demo"})
    reopened.add_event(run.id, "runtime", {"status": "started"})

    run_row = reopened.conn.execute(
        "SELECT runtime_session_id, parent_run_id, capability_snapshot_id, tool_registry_revision FROM runs WHERE id = ?",
        (run.id,),
    ).fetchone()
    event_row = reopened.conn.execute("SELECT schema_version, dedupe_key FROM events WHERE run_id = ?", (run.id,)).fetchone()
    assert tuple(run_row) == (None, None, None, None)
    assert tuple(event_row) == (1, None)


def test_conversation_list_order_is_persistent_and_scoped_to_lifecycle_state(tmp_path: Path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    store = Store(tmp_path / "state" / "foundation.sqlite3")
    project = store.open_project(str(workspace))
    first, second, third = [store.create_conversation(project.id) for _ in range(3)]

    ordered = store.reorder_conversations(project.id, "active", [third.id, first.id, second.id])
    assert [conversation.id for conversation in ordered] == [third.id, first.id, second.id]

    store.archive_conversation(first.id)
    active = store.reorder_conversations(project.id, "active", [second.id, third.id])
    archived = store.reorder_conversations(project.id, "archived", [first.id])
    reopened = Store(tmp_path / "state" / "foundation.sqlite3")

    assert [conversation.id for conversation in active] == [second.id, third.id]
    assert [conversation.id for conversation in archived] == [first.id]
    assert [conversation.id for conversation in reopened.conversations(project.id)] == [second.id, third.id]
    assert [conversation.id for conversation in reopened.conversations(project.id, "archived")] == [first.id]
    with pytest.raises(ValueError, match="every chat"):
        store.reorder_conversations(project.id, "active", [second.id])


def test_second_run_is_persisted_as_queued(tmp_path: Path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    store = Store(tmp_path / "state" / "foundation.sqlite3")
    project = store.open_project(str(workspace))
    conversation = store.create_conversation(project.id)
    first_message, first_run = store.begin_run(conversation.id, "first", {})
    second_message, second_run = store.begin_run(conversation.id, "second", {})

    assert (first_message.content, second_message.content) == ("first", "second")
    assert (first_run.sequence, second_run.sequence) == (1, 2)
    assert store.next_queued_run(conversation.id).id == first_run.id


def test_conversation_detail_orders_historical_runs_as_complete_turns(tmp_path: Path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    store = Store(tmp_path / "state" / "foundation.sqlite3")
    project = store.open_project(str(workspace))
    conversation = store.create_conversation(project.id)
    first_message, first_run = store.begin_run(conversation.id, "first", {})
    second_message, second_run = store.begin_run(conversation.id, "second", {})
    third_message, third_run = store.begin_run(conversation.id, "third", {})

    for run, reply in ((first_run, "reply: first"), (second_run, "reply: second"), (third_run, "reply: third")):
        assistant = store.create_assistant_message(run.id)
        store.append_message(assistant.id, reply, complete=True)
        store.mark_run(run.id, RunStatus.SUCCEEDED)

    detail = store.conversation_detail(conversation.id)

    assert [message.content for message in detail.messages] == [
        first_message.content,
        "reply: first",
        second_message.content,
        "reply: second",
        third_message.content,
        "reply: third",
    ]


def test_conversation_detail_keeps_a_manual_summary_at_its_write_position(tmp_path: Path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    store = Store(tmp_path / "state" / "foundation.sqlite3")
    project = store.open_project(str(workspace))
    conversation = store.create_conversation(project.id)

    first_message, first_run = store.begin_run(conversation.id, "first", {})
    first_reply = store.create_assistant_message(first_run.id)
    store.append_message(first_reply.id, "reply: first", complete=True)
    store.mark_run(first_run.id, RunStatus.SUCCEEDED)
    store.create_conversation_assistant_message(conversation.id, "Conversation summary\n\nEarlier discussion.")

    second_message, second_run = store.begin_run(conversation.id, "second", {})
    second_reply = store.create_assistant_message(second_run.id)
    store.append_message(second_reply.id, "reply: second", complete=True)
    store.mark_run(second_run.id, RunStatus.SUCCEEDED)

    detail = store.conversation_detail(conversation.id)

    assert [message.content for message in detail.messages] == [
        first_message.content,
        "reply: first",
        "Conversation summary\n\nEarlier discussion.",
        second_message.content,
        "reply: second",
    ]


def test_conversation_detail_keeps_each_manual_notice_with_its_summary(tmp_path: Path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    store = Store(tmp_path / "state" / "foundation.sqlite3")
    project = store.open_project(str(workspace))
    conversation = store.create_conversation(project.id)

    store.record_compaction(
        conversation.id,
        event_key="manual-1",
        source="manual",
        summary="First compacted context.",
        show_manual_notice=True,
    )
    store.record_compaction(
        conversation.id,
        event_key="manual-2",
        source="manual",
        summary="Second compacted context.",
        show_manual_notice=True,
    )

    detail = store.conversation_detail(conversation.id)

    assert [message.content for message in detail.messages] == [
        "Context compacted manually. Full chat history is retained.",
        "Conversation summary\n\nFirst compacted context.",
        "Context compacted manually. Full chat history is retained.",
        "Conversation summary\n\nSecond compacted context.",
    ]


def test_legacy_compactions_gain_quality_diagnostic_columns_on_open(tmp_path: Path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    database = tmp_path / "foundation.sqlite3"
    store = Store(database)
    project = store.open_project(str(workspace))
    conversation = store.create_conversation(project.id)
    store.record_compaction(
        conversation.id,
        event_key="existing-compaction",
        source="manual",
        summary="Existing summary.",
    )

    for column in ("auto_compact_threshold", "context_window", "model_id", "summary_issue", "summary_status"):
        store.conn.execute(f"ALTER TABLE compactions DROP COLUMN {column}")
    store.conn.commit()

    reopened = Store(database)
    columns = {row["name"] for row in reopened.conn.execute("PRAGMA table_info(compactions)")}
    assert {"summary_status", "summary_issue", "model_id", "context_window", "auto_compact_threshold"} <= columns
    row = reopened.conn.execute(
        "SELECT summary_status, summary_issue, model_id, context_window, auto_compact_threshold FROM compactions"
    ).fetchone()
    assert tuple(row) == ("valid", None, None, None, None)


def test_conversation_model_profile_binding_is_validated_and_persistent(tmp_path: Path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    store = Store(tmp_path / "state" / "foundation.sqlite3")
    project = store.open_project(str(workspace))
    first = store.save_profile({"name": "First", "model": "model-one"})
    second = store.save_profile({"name": "Second", "model": "model-two"})

    conversation = store.create_conversation(project.id, first.id)
    assert conversation.model_profile_id == first.id
    assert store.conversation_detail(conversation.id).conversation.model_profile_id == first.id

    updated = store.set_conversation_model_profile(conversation.id, second.id)
    assert updated.model_profile_id == second.id
    assert Store(tmp_path / "state" / "foundation.sqlite3").conversation_detail(conversation.id).conversation.model_profile_id == second.id

    cleared = store.set_conversation_model_profile(conversation.id, None)
    assert cleared.model_profile_id is None

    try:
        store.create_conversation(project.id, "missing-profile")
    except KeyError as exc:
        assert "Model profile not found" in str(exc)
    else:
        raise AssertionError("expected model profile validation")


def test_deleting_a_profile_clears_its_conversation_model_binding(tmp_path: Path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    store = Store(tmp_path / "state" / "foundation.sqlite3")
    project = store.open_project(str(workspace))
    profile = store.save_profile({"name": "First", "model": "model-one"})
    conversation = store.create_conversation(project.id, profile.id, "model-two")

    store.delete_profile(profile.id)

    reopened = store.conversation_summary(conversation.id)
    assert reopened.model_profile_id is None
    assert reopened.model_id is None


def test_concurrent_event_writes_use_independent_connections_and_ordered_transactions(tmp_path: Path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    store = Store(tmp_path / "state" / "foundation.sqlite3")
    project = store.open_project(str(workspace))
    conversation = store.create_conversation(project.id)
    _message, run = store.begin_run(conversation.id, "first", {"mode": "demo"})
    writers = 8
    barrier = threading.Barrier(writers)

    def write_event(index: int) -> None:
        barrier.wait()
        store.add_event(run.id, "runtime", {"index": index})

    with ThreadPoolExecutor(max_workers=writers) as executor:
        list(executor.map(write_event, range(writers)))

    events = store.events_after(run.id, 0)
    assert [sequence for sequence, _kind, _payload in events] == list(range(1, writers + 1))
    assert {payload["index"] for _sequence, _kind, payload in events} == set(range(writers))


def test_terminal_assistant_deltas_are_pruned_without_losing_run_lifecycle_events(tmp_path: Path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    store = Store(tmp_path / "state" / "foundation.sqlite3")
    project = store.open_project(str(workspace))
    conversation = store.create_conversation(project.id)
    _message, run = store.begin_run(conversation.id, "first", {"mode": "demo"})
    store.add_event(run.id, "runtime", {"phase": "building"})
    store.add_event(run.id, "assistant_delta", {"text": "transient stream data"})
    store.add_event(run.id, "completed", {})
    store.mark_run(run.id, RunStatus.SUCCEEDED)

    assert store.prune_terminal_assistant_deltas(max_age=timedelta(0)) == 1
    assert [kind for kind, _payload in store.events_for_run(run.id)] == ["runtime", "completed"]


def test_invalid_model_env_name_is_sanitized_and_incomplete_runs_are_interrupted(tmp_path: Path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    store = Store(tmp_path / "state" / "foundation.sqlite3")
    project = store.open_project(str(workspace))
    conversation = store.create_conversation(project.id)
    _, run = store.begin_run(conversation.id, "first", {})
    assistant = store.create_assistant_message(run.id)
    store.append_message(assistant.id, "Partial reply")
    profile = store.save_profile({"name": "Test", "model": "test", "api_key_env": "sk-should-not-be-stored", "is_default": True})

    assert profile.api_key_env == "sk-should-not-be-stored"
    assert store.sanitize_model_profile_env_names() == 1
    assert store.default_profile().api_key_env == "OPENAI_API_KEY"
    assert store.interrupt_incomplete_runs() == 1
    assert store.run(run.id).status == RunStatus.INTERRUPTED
    assert store.events_for_run(run.id)[0][0] == "error"
    recovered_assistant = store.message(assistant.id)
    assert recovered_assistant.state == "complete"
    assert recovered_assistant.content == "Partial reply\n\nThe local Runtime restarted before this Run completed."


def test_terminal_streaming_assistant_is_recovered_with_its_failure(tmp_path: Path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    store = Store(tmp_path / "state" / "foundation.sqlite3")
    project = store.open_project(str(workspace))
    conversation = store.create_conversation(project.id)
    _, run = store.begin_run(conversation.id, "first", {})
    assistant = store.create_assistant_message(run.id)
    store.mark_run(run.id, RunStatus.FAILED, error=("model_not_configured", "Set OPENAI_API_KEY to run Test."))

    assert store.finalize_terminal_streaming_messages() == 1

    recovered = store.message(assistant.id)
    assert recovered.state == "complete"
    assert recovered.content == "Unable to continue: Set OPENAI_API_KEY to run Test."


def test_legacy_model_key_references_are_redacted_from_runs_and_messages(tmp_path: Path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    store = Store(tmp_path / "state" / "foundation.sqlite3")
    project = store.open_project(str(workspace))
    conversation = store.create_conversation(project.id)
    _, run = store.begin_run(conversation.id, "first", {})
    assistant = store.create_assistant_message(run.id)
    store.mark_run(run.id, RunStatus.FAILED, error=("model_not_configured", "Set sk-test-secret to run Test."))
    store.finalize_terminal_streaming_messages()

    assert store.redact_legacy_model_key_references() == 2
    assert store.run(run.id).error_message == "Set OPENAI_API_KEY to run Test."
    assert "sk-test-secret" not in store.message(assistant.id).content


def test_secondary_indexes_exist_after_migration(tmp_path: Path):
    store = Store(tmp_path / "state" / "foundation.sqlite3")
    indexes = {
        row["name"]
        for row in store.conn.execute("SELECT name FROM sqlite_master WHERE type='index' AND name LIKE 'idx_%'")
    }
    assert {
        "idx_messages_conversation",
        "idx_messages_run",
        "idx_approvals_run",
        "idx_artifacts_run",
        "idx_conversations_project",
    } <= indexes


def test_legacy_conversation_list_order_is_added_before_indexes(tmp_path: Path):
    database = tmp_path / "state" / "foundation.sqlite3"
    database.parent.mkdir(parents=True)
    created_at = "2026-08-01T00:00:00+00:00"
    policy = permission_policy_for_preset(ProjectPermissionPreset.CONTROLLED).model_dump_json()
    with sqlite3.connect(database) as conn:
        conn.executescript(
            """
            CREATE TABLE projects (
              id TEXT PRIMARY KEY, canonical_path TEXT UNIQUE NOT NULL, display_name TEXT NOT NULL,
              trust_state TEXT NOT NULL, permission_policy_json TEXT NOT NULL, created_at TEXT NOT NULL,
              last_opened_at TEXT NOT NULL, archived_at TEXT, removed_at TEXT
            );
            CREATE TABLE conversations (
              id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES projects(id), title TEXT NOT NULL,
              lifecycle_state TEXT NOT NULL, model_profile_id TEXT, model_id TEXT,
              created_at TEXT NOT NULL, updated_at TEXT NOT NULL, archived_at TEXT
            );
            """
        )
        conn.execute(
            """INSERT INTO projects
               (id, canonical_path, display_name, trust_state, permission_policy_json, created_at, last_opened_at)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            ("project", str(tmp_path / "workspace"), "workspace", "trusted", policy, created_at, created_at),
        )
        conn.execute(
            """INSERT INTO conversations
               (id, project_id, title, lifecycle_state, model_profile_id, model_id, created_at, updated_at, archived_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            ("conversation", "project", "Legacy chat", "active", None, None, created_at, created_at, None),
        )

    store = Store(database)

    columns = {row["name"] for row in store.conn.execute("PRAGMA table_info(conversations)")}
    indexes = {
        row["name"]
        for row in store.conn.execute("SELECT name FROM sqlite_master WHERE type='index' AND name = 'idx_conversations_project'")
    }
    assert "list_order" in columns
    assert indexes == {"idx_conversations_project"}
    assert [conversation.title for conversation in store.conversations("project")] == ["Legacy chat"]
