import json
import sqlite3
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from pathlib import Path

import pytest

from app.models import ApprovalStatus, ExecutionBackend, PermissionDecision, PermissionPolicy, ProjectPermissionPreset, RunStatus, permission_policy_for_preset
from app.store import SCHEMA_VERSION, Store, snapshot_hash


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


def add_failed_interjection_state(store: Store, conversation_id: str) -> None:
    _, target_run = store.begin_run(conversation_id, "target run", {})
    source_message, source_run = store.begin_run(conversation_id, "queued interjection", {})
    timestamp = "2026-12-16T00:00:00+00:00"
    with store.transaction() as conn:
        conn.execute(
            "UPDATE runs SET status = ?, error_code = 'runtime_restarted' WHERE id = ?",
            (RunStatus.INTERRUPTED, source_run.id),
        )
        conn.execute(
            "UPDATE runs SET status = ? WHERE id = ?",
            (RunStatus.INTERRUPTED, target_run.id),
        )
        for run in (target_run, source_run):
            conn.execute(
                "INSERT INTO run_interjection_windows (run_id, accepting, updated_at) VALUES (?, 0, ?)",
                (run.id, timestamp),
            )
        conn.execute(
            """INSERT INTO run_interjections
               (message_id, source_run_id, target_run_id, sequence, status, created_at, applied_at)
               VALUES (?, ?, ?, 1, 'failed', ?, NULL)""",
            (source_message.id, source_run.id, target_run.id, timestamp),
        )


def test_deleting_conversation_cleans_run_interjection_foreign_keys(tmp_path: Path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    store = Store(tmp_path / "foundation.sqlite3")
    project = store.open_project(str(workspace))
    conversation = store.create_conversation(project.id)
    add_failed_interjection_state(store, conversation.id)

    store.delete_conversation(conversation.id)

    assert store.conn.execute("SELECT COUNT(*) FROM conversations WHERE id = ?", (conversation.id,)).fetchone()[0] == 0
    assert store.conn.execute("SELECT COUNT(*) FROM run_interjections").fetchone()[0] == 0
    assert store.conn.execute("SELECT COUNT(*) FROM run_interjection_windows").fetchone()[0] == 0
    assert store.conn.execute("PRAGMA foreign_key_check").fetchall() == []


def test_deleting_project_cleans_run_interjection_foreign_keys(tmp_path: Path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    store = Store(tmp_path / "foundation.sqlite3")
    project = store.open_project(str(workspace))
    conversation = store.create_conversation(project.id)
    add_failed_interjection_state(store, conversation.id)

    store.delete_project(project.id)

    assert store.conn.execute("SELECT COUNT(*) FROM projects WHERE id = ?", (project.id,)).fetchone()[0] == 0
    assert store.conn.execute("SELECT COUNT(*) FROM run_interjections").fetchone()[0] == 0
    assert store.conn.execute("SELECT COUNT(*) FROM run_interjection_windows").fetchone()[0] == 0
    assert store.conn.execute("PRAGMA foreign_key_check").fetchall() == []


def test_new_conversation_stores_the_requested_title(tmp_path: Path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    store = Store(tmp_path / "state" / "titles.sqlite3")
    project = store.open_project(str(workspace))

    conversation = store.create_conversation(project.id, title="新对话")

    assert conversation.title == "新对话"


def test_shared_reasoning_templates_are_persisted_and_replaced_atomically(tmp_path: Path):
    database = tmp_path / "state" / "templates.sqlite3"
    store = Store(database)
    built_in_templates = store.reasoning_templates()
    assert len(built_in_templates) == 12
    assert {template["id"] for template in built_in_templates} >= {
        "builtin-qwen-chat-completions",
        "builtin-qwen-responses",
        "builtin-kimi-chat-completions",
        "builtin-kimi-responses",
        "builtin-glm5-chat-completions",
        "builtin-glm5-responses",
    }
    assert all(template["is_builtin"] for template in built_in_templates)
    qwen_chat = next(template for template in built_in_templates if template["id"] == "builtin-qwen-chat-completions")
    qwen_responses = next(template for template in built_in_templates if template["id"] == "builtin-qwen-responses")
    glm_chat = next(template for template in built_in_templates if template["id"] == "builtin-glm5-chat-completions")
    assert [level["id"] for level in qwen_chat["levels"]] == ["none", "minimal", "low", "medium", "high", "xhigh", "max"]
    assert [level["id"] for level in qwen_responses["levels"]] == ["none", "minimal", "low", "medium", "high", "xhigh", "max"]
    assert [level["id"] for level in glm_chat["levels"]] == ["low", "high", "max"]
    assert [level["parameters"] for level in qwen_chat["levels"]] == [
        {"reasoning_effort": "none"},
        {"reasoning_effort": "minimal"},
        {"reasoning_effort": "low"},
        {"reasoning_effort": "medium"},
        {"reasoning_effort": "high"},
        {"reasoning_effort": "xhigh"},
        {"reasoning_effort": "max"},
    ]
    assert [level["parameters"] for level in qwen_responses["levels"]] == [
        {"reasoning": {"effort": "none"}},
        {"reasoning": {"effort": "minimal"}},
        {"reasoning": {"effort": "low"}},
        {"reasoning": {"effort": "medium"}},
        {"reasoning": {"effort": "high"}},
        {"reasoning": {"effort": "xhigh"}},
        {"reasoning": {"effort": "max"}},
    ]
    assert [level["parameters"] for level in glm_chat["levels"]] == [
        {"reasoning_effort": "low"},
        {"reasoning_effort": "high"},
        {"reasoning_effort": "max"},
    ]
    assert next(template for template in built_in_templates if template["id"] == "builtin-gemini")["shared_parameters"] == {
        "include_thoughts": True,
    }
    templates = [{
        "id": "template-1",
        "name": "OpenAI Chat",
        "provider": "openai_compatible",
        "request_protocol": "chat_completions",
        "levels": [{"id": "high", "label": "High", "parameters": {"reasoning_effort": "high"}}],
    }]

    saved = store.replace_reasoning_templates(templates)
    assert next(template for template in saved if template["id"] == "template-1") == templates[0]
    assert len(saved) == 13
    store.close()

    reopened = Store(database)
    persisted = reopened.reasoning_templates()
    assert next(template for template in persisted if template["id"] == "template-1") == templates[0]
    assert len(persisted) == 13
    assert len(reopened.replace_reasoning_templates([])) == 12


def test_builtin_reasoning_templates_seed_once_preserve_edits_and_accept_new_defaults(tmp_path: Path):
    database = tmp_path / "state" / "templates.sqlite3"
    store = Store(database)
    defaults = store._builtin_reasoning_template_defaults()
    gemini = next(template for template in store.reasoning_templates() if template["id"] == "builtin-gemini")
    custom = {
        "id": "custom-template",
        "name": "My custom template",
        "provider": "openai_compatible",
        "request_protocol": "chat_completions",
        "levels": [{"id": "high", "label": "High", "parameters": {"reasoning_effort": "high"}}],
    }
    gemini["shared_parameters"] = {}
    store.replace_reasoning_templates([gemini, custom])

    changed_default = dict(defaults[0])
    changed_default["name"] = "Updated DeepSeek default"
    defaults[0] = changed_default
    changed_gemini_default = dict(next(template for template in defaults if template["id"] == "builtin-gemini"))
    changed_gemini_default["shared_parameters"] = {"include_thoughts": True}
    defaults = [changed_default if item["id"] == changed_default["id"] else changed_gemini_default if item["id"] == "builtin-gemini" else item for item in defaults]
    store._builtin_reasoning_template_defaults = lambda: defaults
    store.seed_builtin_reasoning_templates()

    seeded = store.reasoning_templates()
    assert len(seeded) == 13
    assert next(template for template in seeded if template["id"] == "builtin-deepseek-chat-completions")["name"] == "Updated DeepSeek default"
    persisted_gemini = next(template for template in seeded if template["id"] == "builtin-gemini")
    assert persisted_gemini["shared_parameters"] == {}
    assert persisted_gemini["builtin_modified"] is True
    assert next(template for template in seeded if template["id"] == "custom-template") == custom

    store.close()
    reopened = Store(database)
    assert len(reopened.reasoning_templates()) == 13
    assert next(template for template in reopened.reasoning_templates() if template["id"] == "builtin-gemini")["shared_parameters"] == {}


def test_restore_builtin_reasoning_template_uses_current_file_default(tmp_path: Path):
    store = Store(tmp_path / "state" / "templates.sqlite3")
    gemini = next(template for template in store.reasoning_templates() if template["id"] == "builtin-gemini")
    gemini["shared_parameters"] = {"include_thoughts": False}
    store.replace_reasoning_templates([gemini])

    defaults = store._builtin_reasoning_template_defaults()
    expected = next(template for template in defaults if template["id"] == "builtin-gemini")
    restored = store.restore_builtin_reasoning_template("builtin-gemini")

    assert restored["shared_parameters"] == expected["shared_parameters"]
    assert restored["levels"] == expected["levels"]
    assert restored["builtin_modified"] is False
    assert store.restore_builtin_reasoning_template("builtin-gemini")["builtin_modified"] is False


def test_saving_templates_after_builtin_default_is_retired_does_not_fail(tmp_path: Path):
    database = tmp_path / "state" / "templates.sqlite3"
    store = Store(database)
    templates = store.reasoning_templates()
    retired_template = next(template for template in templates if template["id"] == "builtin-gemini")
    remaining_defaults = [template for template in store._builtin_reasoning_template_defaults()
                          if template["id"] != retired_template["id"]]
    store._builtin_reasoning_template_defaults = lambda: remaining_defaults
    store.seed_builtin_reasoning_templates()

    saved = store.replace_reasoning_templates(templates)
    persisted_retired_template = next(template for template in saved if template["id"] == retired_template["id"])
    assert persisted_retired_template["shared_parameters"] == retired_template["shared_parameters"]
    assert persisted_retired_template["is_builtin"] is True

    edited_retired_template = {**persisted_retired_template, "shared_parameters": {}}
    saved_again = store.replace_reasoning_templates([
        edited_retired_template if template["id"] == retired_template["id"] else template
        for template in saved
    ])
    persisted_again = next(template for template in saved_again if template["id"] == retired_template["id"])
    assert persisted_again["shared_parameters"] == {}
    assert persisted_again["builtin_modified"] is True


def test_model_configuration_templates_share_qwen_models_and_persist_builtin_edits(tmp_path: Path, monkeypatch):
    database = tmp_path / "state" / "model-templates.sqlite3"
    store = Store(database)
    templates = store.model_configuration_templates()
    assert len(templates) == 9
    token_plan = next(template for template in templates if template["id"] == "qwen-token-plan")
    pay_as_you_go = next(template for template in templates if template["id"] == "qwen-pay-as-you-go")
    deepseek = next(template for template in templates if template["id"] == "deepseek-official")
    assert token_plan["base_url"] == "https://token-plan.maas.qianwenaiapi.com/compatible-mode/v1"
    assert pay_as_you_go["base_url"] == "https://maas.qianwenaiapi.com/compatible-mode/v1"
    assert token_plan["api_key_signup_url"] == "https://platform.qianwenai.com/home/api-keys"
    assert pay_as_you_go["api_key_signup_url"] == "https://platform.qianwenai.com/home/api-keys"
    assert token_plan["models"] == pay_as_you_go["models"]
    assert "deepseek-v4-flash" not in deepseek["models"]

    edited = next(template for template in templates if template["id"] == "gemini-official")
    edited["base_url"] = "https://gateway.example.test/gemini"
    custom = {
        **edited,
        "id": "custom-gemini",
        "name": "Custom Gemini",
        "name_en": "Custom Gemini",
        "is_builtin": False,
        "builtin_modified": False,
    }
    saved = store.replace_model_configuration_templates([
        edited if template["id"] == edited["id"] else template
        for template in templates
    ] + [custom])
    assert len(saved) == 10
    persisted_gemini = next(template for template in saved if template["id"] == "gemini-official")
    assert persisted_gemini["base_url"] == "https://gateway.example.test/gemini"
    assert persisted_gemini["builtin_modified"] is True

    store.close()
    reopened = Store(database)
    upgraded_defaults = reopened._builtin_model_configuration_template_defaults()
    deepseek_default = next(template for template in upgraded_defaults if template["id"] == "deepseek-official")
    deepseek_default["base_url"] = "https://api.deepseek.com/v2"
    future_template = {
        **deepseek_default,
        "id": "future-provider",
        "name": "Future Provider",
        "name_en": "Future Provider",
    }
    upgraded_defaults.append(future_template)
    monkeypatch.setattr(reopened, "_builtin_model_configuration_template_defaults", lambda: upgraded_defaults)
    reopened.seed_builtin_model_configuration_templates()
    persisted = reopened.model_configuration_templates()
    assert len(persisted) == 11
    assert next(template for template in persisted if template["id"] == "gemini-official")["base_url"] == "https://gateway.example.test/gemini"
    assert next(template for template in persisted if template["id"] == "deepseek-official")["base_url"] == "https://api.deepseek.com/v2"
    assert next(template for template in persisted if template["id"] == "future-provider")["is_builtin"] is True
    assert len(reopened.replace_model_configuration_templates([])) == 10


def test_builtin_model_configuration_template_reasoning_references_are_compatible(tmp_path: Path):
    store = Store(tmp_path / "reasoning-template-references.sqlite3")
    reasoning_templates = {template["id"]: template for template in store.reasoning_templates()}

    for template in store.model_configuration_templates():
        assert template["default_model"] in template["models"]
        assert set(template["vision_models"]).issubset(template["models"])
        if template.get("reasoning_template_id"):
            reasoning_template = reasoning_templates[template["reasoning_template_id"]]
            assert reasoning_template["provider"] == template["provider"]
            assert reasoning_template["request_protocol"] == template["request_protocol"]
        if template.get("reasoning_effort"):
            assert template["provider"] == "openai_compatible"


def test_legacy_glm_builtin_template_is_removed_after_protocol_split(tmp_path: Path):
    store = Store(tmp_path / "legacy-glm.sqlite3")
    legacy_template = {
        "id": "glm-official",
        "name": "智谱 GLM 官方",
        "name_en": "Zhipu GLM official",
        "provider": "openai_compatible",
        "base_url": "https://open.bigmodel.cn/api/paas/v4",
        "api_key_signup_url": "https://open.bigmodel.cn/usercenter/proj-mgmt/apikeys",
        "request_protocol": "chat_completions",
        "default_model": "glm-5.3",
        "models": ["glm-5.3", "glm-5.2"],
        "vision_models": [],
        "reasoning_template_id": None,
    }

    with store.transaction() as connection:
        connection.execute(
            """INSERT INTO model_configuration_templates
               (id, definition_json, is_builtin, builtin_modified, builtin_order, created_at, updated_at)
               VALUES (?, ?, 1, 1, 0, 'created', 'updated')""",
            (legacy_template["id"], json.dumps(legacy_template, ensure_ascii=False, sort_keys=True)),
        )
    store.seed_builtin_model_configuration_templates()

    assert all(item["id"] != "glm-official" for item in store.model_configuration_templates())

    unmodified_store = Store(tmp_path / "legacy-glm-default.sqlite3")
    with unmodified_store.transaction() as connection:
        connection.execute(
            """INSERT INTO model_configuration_templates
               (id, definition_json, is_builtin, builtin_modified, builtin_order, created_at, updated_at)
               VALUES (?, ?, 1, 0, 0, 'created', 'updated')""",
            (legacy_template["id"], json.dumps(legacy_template, ensure_ascii=False, sort_keys=True)),
        )
    unmodified_store.seed_builtin_model_configuration_templates()
    assert all(item["id"] != "glm-official" for item in unmodified_store.model_configuration_templates())

    custom_store = Store(tmp_path / "custom-glm.sqlite3")
    custom_template = {
        **legacy_template,
        "id": "glm-official",
        "name": "My GLM gateway",
        "name_en": "My GLM gateway",
        "base_url": "https://gateway.example.test/v1",
        "is_builtin": False,
        "builtin_modified": False,
    }
    custom_store.replace_model_configuration_templates([
        *custom_store.model_configuration_templates(),
        custom_template,
    ])
    custom_store.seed_builtin_model_configuration_templates()
    retained_custom = next(item for item in custom_store.model_configuration_templates() if item["id"] == "glm-official")
    assert retained_custom.get("is_builtin", False) is False
    assert retained_custom["name"] == "My GLM gateway"
    assert retained_custom["base_url"] == "https://gateway.example.test/v1"


def test_run_capability_snapshot_revision_is_persisted_and_updated(tmp_path: Path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    store = Store(tmp_path / "state" / "foundation.sqlite3")
    project = store.open_project(str(workspace))
    conversation = store.create_conversation(project.id)
    snapshot = {
        "version": "capability_snapshot.v1",
        "revision": 1,
        "tool_runtime": {"version": "native-v1", "execution_backend": "filesystem"},
    }

    _message, run = store.begin_run(conversation.id, "Explain this project", {"mode": "demo"}, snapshot)

    row = store.conn.execute(
        "SELECT revision, snapshot_json, snapshot_hash FROM run_capability_snapshots WHERE run_id = ?",
        (run.id,),
    ).fetchone()
    assert row["revision"] == 1
    assert json.loads(row["snapshot_json"]) == snapshot
    assert len(row["snapshot_hash"]) == 64

    updated = {**snapshot, "native_resume": {"decisions": [{"type": "approve"}]}}
    store.update_run_capability_snapshot(run.id, updated)
    row = store.conn.execute(
        "SELECT revision, snapshot_json FROM run_capability_snapshots WHERE run_id = ?",
        (run.id,),
    ).fetchone()
    assert row["revision"] == 1
    assert json.loads(row["snapshot_json"]) == updated


def test_project_permission_policies_are_scoped_and_persistent(tmp_path: Path):
    first_workspace = tmp_path / "first"
    second_workspace = tmp_path / "second"
    first_workspace.mkdir()
    second_workspace.mkdir()
    database = tmp_path / "state" / "foundation.sqlite3"
    store = Store(database)

    first = store.open_project(str(first_workspace))
    assert store.project_permission_policy(first.id).filesystem_read == PermissionDecision.INTERRUPT

    store.save_project_permission_preset(first.id, ProjectPermissionPreset.FULL_ACCESS)
    second = store.open_project(str(second_workspace))
    assert store.project_permission_policy(second.id).filesystem_read == PermissionDecision.INTERRUPT
    assert store.project_permission_policy(second.id).filesystem_write == PermissionDecision.INTERRUPT
    assert store.project_permission_policy(second.id).execution_backend == ExecutionBackend.LOCAL_SHELL
    assert store.project_permission_policy(second.id).execute == PermissionDecision.INTERRUPT
    assert store.project_permission_policy(first.id).filesystem_read == PermissionDecision.ALLOW
    assert store.project_permission_policy(first.id).execution_backend == ExecutionBackend.LOCAL_SHELL
    assert store.project_permission_policy(first.id).execute == PermissionDecision.ALLOW

    store.save_project_permission_preset(first.id, ProjectPermissionPreset.FULL_ACCESS)
    reopened = Store(database)
    restored = reopened.project_permission_policy(first.id)
    assert restored.execution_backend == ExecutionBackend.LOCAL_SHELL
    assert restored.filesystem_read == PermissionDecision.ALLOW
    assert restored.filesystem_write == PermissionDecision.ALLOW
    assert restored.execute == PermissionDecision.ALLOW


def test_global_permission_setting_is_ignored_and_new_projects_are_controlled(tmp_path: Path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    store = Store(tmp_path / "state" / "foundation.sqlite3")
    project = store.open_project(str(workspace))

    with store.transaction() as conn:
        conn.execute(
            "UPDATE application_settings SET default_project_permission_preset = ? WHERE singleton = 1",
            ("project_full",),
        )
        conn.execute(
            "UPDATE projects SET permission_policy_json = ? WHERE id = ?",
            (json.dumps({
                "execution_backend": "filesystem",
                "filesystem_read": "allow",
                "filesystem_write": "allow",
                "execute": "deny",
            }), project.id),
        )

    settings = store.application_settings()
    assert not hasattr(settings, "default_project_permission_preset")
    assert store.project_permission_policy(project.id) == permission_policy_for_preset(ProjectPermissionPreset.CONTROLLED)
    second_workspace = tmp_path / "second"
    second_workspace.mkdir()
    second = store.open_project(str(second_workspace))
    assert store.project_permission_policy(second.id) == permission_policy_for_preset(ProjectPermissionPreset.CONTROLLED)


def test_conversation_permission_defaults_are_copied_and_isolated(tmp_path: Path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    store = Store(tmp_path / "state" / "foundation.sqlite3")
    project = store.open_project(str(workspace))
    original = store.create_conversation(project.id)
    store.save_project_permission_preset(project.id, ProjectPermissionPreset.FULL_ACCESS)
    later = store.create_conversation(project.id)
    assert store.conversation_permission_policy(original.id) == permission_policy_for_preset(ProjectPermissionPreset.CONTROLLED)
    assert store.conversation_permission_policy(later.id) == permission_policy_for_preset(ProjectPermissionPreset.FULL_ACCESS)

    store.save_conversation_permission_preset(original.id, ProjectPermissionPreset.CONTROLLED)
    assert store.conversation_permission_policy(original.id) == permission_policy_for_preset(ProjectPermissionPreset.CONTROLLED)
    assert store.project_permission_policy(project.id) == permission_policy_for_preset(ProjectPermissionPreset.FULL_ACCESS)
    assert store.conversation_permission_policy(later.id) == permission_policy_for_preset(ProjectPermissionPreset.FULL_ACCESS)


def test_new_conversation_can_atomically_use_a_draft_permission_preset(tmp_path: Path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    store = Store(tmp_path / "state" / "foundation.sqlite3")
    project = store.open_project(str(workspace))
    store.save_project_permission_preset(project.id, ProjectPermissionPreset.FULL_ACCESS)

    conversation = store.create_conversation(
        project.id,
        title="Draft-selected chat",
        permission_preset=ProjectPermissionPreset.CONTROLLED,
    )

    assert store.conversation_permission_policy(conversation.id) == permission_policy_for_preset(ProjectPermissionPreset.CONTROLLED)
    assert store.project_permission_policy(project.id) == permission_policy_for_preset(ProjectPermissionPreset.FULL_ACCESS)


def test_schema_29_conversations_inherit_project_policy_during_migration(tmp_path: Path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    database = tmp_path / "state" / "foundation.sqlite3"
    store = Store(database)
    project = store.open_project(str(workspace))
    conversation = store.create_conversation(project.id)
    store.save_project_permission_preset(project.id, ProjectPermissionPreset.FULL_ACCESS)
    store.conn.execute("ALTER TABLE conversations DROP COLUMN permission_policy_json")
    store.conn.execute("PRAGMA user_version = 29")
    store.conn.commit()

    migrated = Store(database)
    assert migrated.conversation_permission_policy(conversation.id) == permission_policy_for_preset(ProjectPermissionPreset.FULL_ACCESS)


def test_permission_policy_baseline_persists_native_policy_shape(tmp_path: Path):
    database = tmp_path / "state" / "foundation.sqlite3"
    store = Store(database)
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    project = store.open_project(str(workspace))

    reopened = Store(database)
    expected = permission_policy_for_preset(ProjectPermissionPreset.CONTROLLED)
    assert reopened.project_permission_policy(project.id) == expected
    persisted = reopened.conn.execute(
        "SELECT permission_policy_json FROM projects WHERE id = ?",
        (project.id,),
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


def test_conversation_detail_includes_latest_run_usage_without_loading_event_logs(tmp_path: Path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    store = Store(tmp_path / "state" / "foundation.sqlite3")
    project = store.open_project(str(workspace))
    conversation = store.create_conversation(project.id)
    _, run = store.begin_run(conversation.id, "prompt", {})
    store.add_event(run.id, "model_usage", {"input_tokens": 100, "output_tokens": 10, "total_tokens": 110})
    store.add_event(run.id, "model_usage", {"input_tokens": 200, "output_tokens": 20, "total_tokens": 220})

    detail = store.conversation_detail(conversation.id)

    assert detail.runs[0].latest_usage is not None
    assert detail.runs[0].latest_usage.model_dump() == {
        "input_tokens": 200,
        "output_tokens": 20,
        "total_tokens": 220,
    }


def test_conversation_detail_summarizes_parent_and_child_usage_once_per_model_call(tmp_path: Path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    store = Store(tmp_path / "state" / "foundation.sqlite3")
    project = store.open_project(str(workspace))
    conversation = store.create_conversation(project.id)
    _, run = store.begin_run(conversation.id, "prompt", {})
    calls = [
        ("parent", "parent-agent", None, 233270),
        ("child", "openmotion", "delegate-1", 13881),
        ("parent", "parent-agent", None, 233544),
        ("child", "openmotion", "delegate-1", 14327),
        ("parent", "parent-agent", None, 236350),
        ("child", "openmotion", "delegate-1", 23511),
        ("parent", "parent-agent", None, 237524),
    ]
    for index, (role, name, delegation_id, total) in enumerate(calls):
        payload = {
            "model_call_id": f"model-call-{index}",
            "agent_role": role,
            "agent_name": name,
            "input_tokens": total - 100,
            "output_tokens": 100,
            "total_tokens": total,
        }
        if delegation_id:
            payload["agent_call_id"] = delegation_id
        store.add_event(run.id, "model_usage", payload)
    store.add_event(run.id, "model_usage", payload)

    summary = store.conversation_detail(conversation.id).runs[0].usage_summary

    assert summary is not None
    assert summary.recorded_call_count == 7
    assert summary.total_tokens == 992407
    assert summary.latest_call is not None
    assert summary.latest_call.total_tokens == 237524
    assert summary.through_sequence == 8
    groups = {group.agent_role: group for group in summary.groups}
    assert groups["parent"].total_tokens == 940688
    assert groups["parent"].call_count == 4
    assert groups["child"].total_tokens == 51719
    assert groups["child"].call_count == 3
    assert groups["child"].delegation_count == 1


def test_conversation_detail_marks_partial_usage_dimensions_incomplete(tmp_path: Path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    store = Store(tmp_path / "state" / "foundation.sqlite3")
    project = store.open_project(str(workspace))
    conversation = store.create_conversation(project.id)
    _, run = store.begin_run(conversation.id, "prompt", {})
    store.add_event(run.id, "model_usage", {"model_call_id": "call-1", "input_tokens": 12, "output_tokens": 3})
    store.add_event(run.id, "model_usage", {"model_call_id": "call-2", "input_tokens": 9})

    summary = store.conversation_detail(conversation.id).runs[0].usage_summary

    assert summary is not None
    assert summary.recorded_call_count == 2
    assert summary.input_tokens == 21 and summary.input_complete
    assert summary.output_tokens is None and not summary.output_complete
    assert summary.total_tokens is None and not summary.total_complete


def test_conversation_detail_keeps_a_manual_summary_at_its_write_position(tmp_path: Path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    store = Store(tmp_path / "state" / "foundation.sqlite3")
    project = store.open_project(str(workspace))
    conversation = store.create_conversation(project.id)

    first_message, first_run = store.begin_run(conversation.id, "first", {})
    with store.transaction() as conn:
        conn.execute("UPDATE messages SET created_at = ? WHERE id = ?", ("2026-01-01T00:00:01+00:00", first_message.id))
    first_reply = store.create_assistant_message(first_run.id)
    store.append_message(first_reply.id, "reply: first", complete=True)
    with store.transaction() as conn:
        conn.execute("UPDATE messages SET created_at = ? WHERE id = ?", ("2026-01-01T00:00:02+00:00", first_reply.id))
    store.mark_run(first_run.id, RunStatus.SUCCEEDED)
    summary = store.create_conversation_assistant_message(conversation.id, "Conversation summary\n\nEarlier discussion.")
    with store.transaction() as conn:
        conn.execute("UPDATE messages SET created_at = ? WHERE id = ?", ("2026-01-01T00:00:03+00:00", summary.id))

    second_message, second_run = store.begin_run(conversation.id, "second", {})
    with store.transaction() as conn:
        conn.execute("UPDATE messages SET created_at = ? WHERE id = ?", ("2026-01-01T00:00:04+00:00", second_message.id))
    second_reply = store.create_assistant_message(second_run.id)
    store.append_message(second_reply.id, "reply: second", complete=True)
    with store.transaction() as conn:
        conn.execute("UPDATE messages SET created_at = ? WHERE id = ?", ("2026-01-01T00:00:05+00:00", second_reply.id))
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


def test_fresh_database_is_stamped_with_the_current_schema_version(tmp_path: Path):
    database = tmp_path / "foundation.sqlite3"
    store = Store(database)

    assert store.conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
    assert {"singleton", "auto_compact_threshold", "office_document_max_size_mib", "updated_at"} <= {
        row["name"] for row in store.conn.execute("PRAGMA table_info(context_settings)")
    }
    assert {"summary_status", "summary_issue", "model_id", "context_window", "auto_compact_threshold"} <= {
        row["name"] for row in store.conn.execute("PRAGMA table_info(compactions)")
    }
    assert {"provider", "platform_message_id", "message_id", "source_json"} <= {
        row["name"] for row in store.conn.execute("PRAGMA table_info(im_message_sources)")
    }
    assert {"delivery_key", "run_id", "endpoint_key", "generation", "status"} <= {
        row["name"] for row in store.conn.execute("PRAGMA table_info(im_delivery_receipts)")
    }


def test_schema_v57_adds_the_office_document_size_setting(tmp_path: Path):
    database = tmp_path / "foundation.sqlite3"
    store = Store(database)
    store.close()

    with sqlite3.connect(database) as connection:
        connection.execute("ALTER TABLE context_settings DROP COLUMN office_document_max_size_mib")
        connection.execute("PRAGMA user_version = 57")

    migrated = Store(database)
    assert migrated.context_settings().office_document_max_size_mib == 100
    assert migrated.conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
    migrated.close()


def test_schema_v16_adds_im_tables_without_touching_chat_history(tmp_path: Path):
    database = tmp_path / "foundation.sqlite3"
    store = Store(database)
    project = store.open_project(str(tmp_path))
    conversation = store.create_conversation(project.id)
    message = store.create_conversation_system_message(conversation.id, "legacy message")
    timestamp = "2026-09-23T00:00:00Z"
    with store.transaction() as conn:
        conn.execute(
            "INSERT INTO messages VALUES (?, ?, ?, ?, ?, 'complete', ?, ?)",
            ("legacy-user-message", conversation.id, "legacy-run", "user", "hello", timestamp, timestamp),
        )
        conn.execute(
            """INSERT INTO runs
               (id, conversation_id, trigger_message_id, sequence, status, model_snapshot_json,
                capability_snapshot_json, permission_policy_json, started_at, finished_at)
               VALUES (?, ?, ?, 1, 'succeeded', '{}', '{}', '{}', ?, ?)""",
            ("legacy-run", conversation.id, "legacy-user-message", timestamp, timestamp),
        )
        conn.execute(
            """INSERT INTO approvals
               (id, run_id, status, action_kind, action_payload_json, requested_at)
               VALUES ('legacy-approval', 'legacy-run', 'pending', 'tool', '{}', ?)""",
            (timestamp,),
        )
        conn.execute(
            """INSERT INTO message_attachments
               (id, conversation_id, message_id, original_name, media_type, byte_size, width, height,
                sha256, storage_key, created_at)
               VALUES ('legacy-image', ?, 'legacy-user-message', 'photo.png', 'image/png', 3, 1, 1,
                       'abc', 'legacy-storage-key', ?)""",
            (conversation.id, timestamp),
        )
    store.close()

    with sqlite3.connect(database) as connection:
        for table in (
            "im_channel_configurations", "im_inbound_deduplication",
            "im_message_sources", "im_approval_audit", "im_delivery_receipts",
        ):
            connection.execute(f"DROP TABLE {table}")
        connection.execute("PRAGMA user_version = 16")

    upgraded = Store(database)
    detail = upgraded.conversation_detail(conversation.id)

    assert upgraded.conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
    assert any(item.id == message.id and item.content == "legacy message" for item in detail.messages)
    user_message = next(item for item in detail.messages if item.id == "legacy-user-message")
    assert user_message.attachments[0].id == "legacy-image"
    assert [run.id for run in detail.runs] == ["legacy-run"]
    assert [approval.id for approval in detail.approvals] == ["legacy-approval"]
    for table in (
        "im_channel_configurations", "im_inbound_deduplication",
        "im_message_sources", "im_approval_audit", "im_delivery_receipts",
    ):
        assert upgraded.conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 0
    upgraded.close()


def test_schema_v17_adds_delivery_receipts_and_inbound_result_columns(tmp_path: Path):
    database = tmp_path / "foundation.sqlite3"
    store = Store(database)
    timestamp = "2026-09-23T00:00:00Z"
    store.conn.execute("DROP TABLE im_inbound_deduplication")
    store.conn.execute(
        """CREATE TABLE im_inbound_deduplication (
             endpoint_key TEXT NOT NULL,
             platform_message_id TEXT NOT NULL,
             conversation_id TEXT,
             received_at TEXT NOT NULL,
             processed_at TEXT,
             PRIMARY KEY (endpoint_key, platform_message_id)
           )"""
    )
    store.conn.execute(
        """INSERT INTO im_inbound_deduplication
           (endpoint_key, platform_message_id, conversation_id, received_at, processed_at)
           VALUES ('endpoint-1', 'message-1', 'conversation-1', ?, ?)""",
        (timestamp, timestamp),
    )
    store.conn.execute("DROP TABLE im_delivery_receipts")
    store.conn.execute("PRAGMA user_version = 17")
    store.conn.commit()
    store.close()

    upgraded = Store(database)
    inbound_columns = {
        row["name"] for row in upgraded.conn.execute("PRAGMA table_info(im_inbound_deduplication)")
    }
    assert {"message_id", "run_id"} <= inbound_columns
    assert upgraded.conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
    row = upgraded.conn.execute(
        "SELECT conversation_id, received_at FROM im_inbound_deduplication WHERE endpoint_key = 'endpoint-1'"
    ).fetchone()
    assert tuple(row) == ("conversation-1", timestamp)
    assert upgraded.conn.execute("SELECT COUNT(*) FROM im_delivery_receipts").fetchone()[0] == 0
    upgraded.close()


def test_im_delivery_claim_is_atomic_and_can_be_finalized(tmp_path: Path):
    store = Store(tmp_path / "foundation.sqlite3")
    try:
        fields = {
            "delivery_key": "delivery-1",
            "run_id": "run-1",
            "conversation_id": "conversation-1",
            "endpoint_key": "endpoint-1",
            "generation": 1,
            "kind": "assistant.message",
        }
        assert store.claim_im_delivery(**fields) is True
        assert store.claim_im_delivery(**fields) is False
        assert store.im_delivery_receipts("run-1")[0]["status"] == "pending"
        store.finalize_im_delivery("delivery-1", "delivered")
        assert store.im_delivery_receipts("run-1")[0]["status"] == "delivered"
    finally:
        store.close()


def test_im_delivery_claim_allows_only_one_concurrent_store(tmp_path: Path):
    database = tmp_path / "foundation.sqlite3"
    first_store = Store(database)
    second_store = Store(database)
    fields = {
        "delivery_key": "delivery-concurrent",
        "run_id": "run-concurrent",
        "conversation_id": "conversation-1",
        "endpoint_key": "endpoint-1",
        "generation": 1,
        "kind": "assistant.message",
    }
    barrier = threading.Barrier(2)

    def claim(store: Store) -> bool:
        barrier.wait()
        return store.claim_im_delivery(**fields)

    try:
        with ThreadPoolExecutor(max_workers=2) as executor:
            results = list(executor.map(claim, (first_store, second_store)))
        assert sorted(results) == [False, True]
        assert len(first_store.im_delivery_receipts("run-concurrent")) == 1
    finally:
        first_store.close()
        second_store.close()


def test_schema_v10_adds_the_web_search_budget_with_a_safe_default(tmp_path: Path):
    database = tmp_path / "foundation.sqlite3"
    connection = sqlite3.connect(database)
    connection.executescript(
        """
        CREATE TABLE application_settings (
          singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
          default_web_url TEXT NOT NULL,
          default_project_permission_preset TEXT NOT NULL DEFAULT 'controlled',
          updated_at TEXT NOT NULL
        );
        INSERT INTO application_settings
          (singleton, default_web_url, default_project_permission_preset, updated_at)
          VALUES (1, 'https://www.baidu.com', 'controlled', '2026-01-01T00:00:00Z');
        PRAGMA user_version = 10;
        """
    )
    connection.close()

    migrated = Store(database)

    assert migrated.conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
    assert migrated.application_settings().web_search_max_calls_per_run == 8
    assert migrated.application_settings().enable_general_purpose_subagent is False


def test_fresh_application_settings_default_to_deepseek(tmp_path: Path):
    store = Store(tmp_path / "foundation.sqlite3")
    settings = store.application_settings()

    assert settings.default_web_url == "https://www.deepseek.com/"
    assert settings.web_search_provider.value == "deepseek"


def test_schema_v37_migrates_old_web_defaults_independently(tmp_path: Path):
    database = tmp_path / "foundation.sqlite3"
    store = Store(database)
    store.save_application_settings(default_web_url="https://www.baidu.com", web_search_provider="duckduckgo")
    store.close()

    connection = sqlite3.connect(database)
    connection.execute("PRAGMA user_version = 37")
    connection.commit()
    connection.close()

    migrated = Store(database)
    settings = migrated.application_settings()
    assert settings.default_web_url == "https://www.deepseek.com/"
    assert settings.web_search_provider.value == "deepseek"
    migrated.close()

    custom_url_database = tmp_path / "custom-url.sqlite3"
    custom_url_store = Store(custom_url_database)
    custom_url_store.save_application_settings(default_web_url="https://example.com/", web_search_provider="duckduckgo")
    custom_url_store.close()

    connection = sqlite3.connect(custom_url_database)
    connection.execute("PRAGMA user_version = 37")
    connection.commit()
    connection.close()

    custom_url_migrated = Store(custom_url_database)
    custom_url_settings = custom_url_migrated.application_settings()
    assert custom_url_settings.default_web_url == "https://example.com/"
    assert custom_url_settings.web_search_provider.value == "deepseek"
    custom_url_migrated.close()

    custom_provider_database = tmp_path / "custom-provider.sqlite3"
    custom_provider_store = Store(custom_provider_database)
    custom_provider_store.save_application_settings(default_web_url="https://www.baidu.com", web_search_provider="tavily")
    custom_provider_store.close()

    connection = sqlite3.connect(custom_provider_database)
    connection.execute("PRAGMA user_version = 37")
    connection.commit()
    connection.close()

    custom_provider_migrated = Store(custom_provider_database)
    custom_provider_settings = custom_provider_migrated.application_settings()
    assert custom_provider_settings.default_web_url == "https://www.deepseek.com/"
    assert custom_provider_settings.web_search_provider.value == "tavily"
    custom_provider_migrated.close()


def test_existing_web_search_provider_constraint_accepts_deepseek_after_migration(tmp_path: Path):
    database = tmp_path / "foundation.sqlite3"
    connection = sqlite3.connect(database)
    connection.executescript(
        """
        CREATE TABLE application_settings (
          singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
          default_web_url TEXT NOT NULL,
          default_project_permission_preset TEXT NOT NULL DEFAULT 'controlled',
          web_search_max_calls_per_run INTEGER NOT NULL DEFAULT 8,
          web_search_provider TEXT NOT NULL DEFAULT 'duckduckgo' CHECK (web_search_provider IN ('duckduckgo', 'tavily')),
          enable_general_purpose_subagent INTEGER NOT NULL DEFAULT 0 CHECK (enable_general_purpose_subagent IN (0, 1)),
          persist_im_bindings INTEGER NOT NULL DEFAULT 0 CHECK (persist_im_bindings IN (0, 1)),
          updated_at TEXT NOT NULL
        );
        INSERT INTO application_settings VALUES (1, 'https://www.baidu.com', 'controlled', 8, 'tavily', 0, 0, '2026-01-01T00:00:00Z');
        PRAGMA user_version = 30;
        """
    )
    connection.close()

    migrated = Store(database)
    try:
        assert migrated.application_settings().web_search_provider.value == "tavily"
        saved = migrated.save_application_settings(web_search_provider="deepseek")
        assert saved.web_search_provider.value == "deepseek"
    finally:
        migrated.close()


def test_store_close_releases_the_current_thread_connection(tmp_path: Path):
    store = Store(tmp_path / "foundation.sqlite3")
    connection = store.conn

    store.close()

    with pytest.raises(sqlite3.ProgrammingError):
        connection.execute("SELECT 1")
    assert store.conn.execute("SELECT 1").fetchone()[0] == 1


def test_store_close_releases_worker_thread_connections(tmp_path: Path):
    store = Store(tmp_path / "foundation.sqlite3")
    main_connection = store.conn

    with ThreadPoolExecutor(max_workers=1) as executor:
        worker_connection = executor.submit(lambda: store.conn).result()

        store.close()

        with pytest.raises(sqlite3.ProgrammingError):
            main_connection.execute("SELECT 1")
        with pytest.raises(sqlite3.ProgrammingError):
            worker_connection.execute("SELECT 1")
        assert executor.submit(lambda: store.conn.execute("SELECT 1").fetchone()[0]).result() == 1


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
    events = store.events_for_run(run.id)
    assert [kind for kind, _payload in events] == ["runtime", "assistant.segment", "completed"]
    assert events[1][1] == {"text": "transient stream data", "compacted": True}


def test_terminal_assistant_deltas_compact_into_ordered_segments(tmp_path: Path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    store = Store(tmp_path / "state" / "foundation.sqlite3")
    project = store.open_project(str(workspace))
    conversation = store.create_conversation(project.id)
    _message, run = store.begin_run(conversation.id, "first", {"mode": "demo"})
    store.add_event(run.id, "assistant_delta", {"text": "alpha"})
    store.add_event(run.id, "assistant_delta", {"text": " beta"})
    store.add_event(run.id, "tool.started", {"tool": {"name": "read"}})
    store.add_event(run.id, "assistant_delta", {"text": "gamma"})
    store.add_event(run.id, "assistant_delta", {})
    store.add_event(run.id, "completed", {})
    store.mark_run(run.id, RunStatus.SUCCEEDED)

    assert store.prune_terminal_assistant_deltas(max_age=timedelta(0)) == 4
    events = store.events_for_run(run.id)
    assert [kind for kind, _payload in events] == [
        "assistant.segment",
        "tool.started",
        "assistant.segment",
        "completed",
    ]
    assert events[0][1] == {"text": "alpha beta", "compacted": True}
    assert events[2][1] == {"text": "gamma", "compacted": True}


def test_terminal_assistant_deltas_keep_model_call_segments_separate(tmp_path: Path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    store = Store(tmp_path / "state" / "foundation.sqlite3")
    project = store.open_project(str(workspace))
    conversation = store.create_conversation(project.id)
    _message, run = store.begin_run(conversation.id, "first", {"mode": "demo"})
    store.add_event(run.id, "assistant_delta", {"text": "first ", "model_call_id": "call-a"})
    store.add_event(run.id, "assistant_delta", {"text": "answer", "model_call_id": "call-a"})
    store.add_event(run.id, "assistant_delta", {"text": "second", "model_call_id": "call-b"})
    store.add_event(run.id, "completed", {})
    store.mark_run(run.id, RunStatus.SUCCEEDED)

    assert store.prune_terminal_assistant_deltas(max_age=timedelta(0)) == 3
    assert store.events_for_run(run.id) == [
        ("assistant.segment", {"text": "first answer", "compacted": True, "model_call_id": "call-a"}),
        ("assistant.segment", {"text": "second", "compacted": True, "model_call_id": "call-b"}),
        ("completed", {}),
    ]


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


def test_terminal_runs_close_pending_approvals_on_recovery(tmp_path: Path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    store = Store(tmp_path / "state" / "foundation.sqlite3")
    project = store.open_project(str(workspace))
    conversation = store.create_conversation(project.id)
    _, run = store.begin_run(conversation.id, "first", {})
    approval = store.create_approval(run.id, "deepagents.tool-interrupt", {"interrupt": {}, "tools": []})
    store.mark_run(run.id, RunStatus.RUNNING)

    store.interrupt_incomplete_runs()

    recovered = store.approval(approval.id)
    assert recovered.status == ApprovalStatus.REJECTED
    assert recovered.decision == "runtime_restarted"
    assert recovered.decided_at is not None


def test_reconcile_terminal_pending_approvals_closes_legacy_stale_rows(tmp_path: Path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    store = Store(tmp_path / "state" / "foundation.sqlite3")
    project = store.open_project(str(workspace))
    conversation = store.create_conversation(project.id)
    _, run = store.begin_run(conversation.id, "first", {})
    approval = store.create_approval(run.id, "deepagents.tool-interrupt", {"interrupt": {}, "tools": []})
    store.mark_run(run.id, RunStatus.INTERRUPTED, error=("runtime_restarted", "The local Runtime restarted before this Run completed."))
    terminal_approval = store.approval(approval.id)
    assert terminal_approval.status == ApprovalStatus.REJECTED
    assert terminal_approval.decision == "interrupted"
    store.conn.execute("UPDATE approvals SET status = 'pending', decision = NULL, decided_at = NULL WHERE id = ?", (approval.id,))
    store.conn.commit()

    assert store.reconcile_terminal_pending_approvals() == 1

    recovered = store.approval(approval.id)
    assert recovered.status == ApprovalStatus.REJECTED
    assert recovered.decision == "run_terminal"
    assert recovered.decided_at is not None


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


def test_schema_v8_redacts_credentials_from_historic_skill_audits(tmp_path: Path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    database = tmp_path / "state" / "foundation.sqlite3"
    store = Store(database)
    project = store.open_project(str(workspace))
    conversation = store.create_conversation(project.id)
    snapshot = {
        "revision": 1,
        "skills": {
            "version": "skill_sources.v1",
            "catalog_hash": "catalog",
            "skills": [{"name": "release-notes", "git_url": "https://user:secret@example.test/skills.git"}],
        },
    }
    _message, run = store.begin_run(conversation.id, "first", {}, snapshot)
    store.conn.execute("PRAGMA user_version = 7")
    store.conn.commit()
    store.close()

    migrated = Store(database)
    persisted_run = migrated.conn.execute(
        "SELECT capability_snapshot_json FROM runs WHERE id = ?",
        (run.id,),
    ).fetchone()["capability_snapshot_json"]
    persisted_revision = migrated.conn.execute(
        "SELECT snapshot_json, snapshot_hash FROM run_capability_snapshots WHERE run_id = ?",
        (run.id,),
    ).fetchone()

    assert "secret" not in persisted_run
    assert "secret" not in persisted_revision["snapshot_json"]
    assert persisted_revision["snapshot_hash"] == snapshot_hash(persisted_revision["snapshot_json"])
    assert migrated.run(run.id).capability_snapshot["skills"]["skills"][0]["git_url"] == "https://example.test/skills.git"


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


def test_pre_baseline_database_requires_rebuilding_the_data_root(tmp_path: Path):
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

    with pytest.raises(RuntimeError, match="predates the v1 baseline"):
        Store(database)


def test_migration_creates_recoverable_backup_for_older_schema(tmp_path: Path):
    database = tmp_path / "state" / "foundation.sqlite3"
    database.parent.mkdir(parents=True)
    with sqlite3.connect(database) as conn:
        conn.execute("PRAGMA user_version = 11")
        conn.commit()

    store = Store(database)
    backups = list((database.parent / "migration-backups").glob("foundation.v11.*.sqlite3"))
    assert backups
    metadata_path = backups[0].with_suffix(".json")
    metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
    assert metadata["database_path"] == str(database.resolve())
    assert metadata["schema_version_before"] == 11
    assert metadata["schema_version_after"] == SCHEMA_VERSION
    assert metadata["runtime_executable"]
    assert metadata["entrypoint"]
    assert metadata["process_id"] > 0
    assert "environment" in metadata
    assert store.conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
    store.close()


def test_application_settings_persist_the_general_purpose_toggle(tmp_path: Path):
    store = Store(tmp_path / "foundation.sqlite3")

    assert store.application_settings().enable_general_purpose_subagent is False
    saved = store.save_application_settings(enable_general_purpose_subagent=True)
    assert saved.enable_general_purpose_subagent is True
    assert store.application_settings().enable_general_purpose_subagent is True
    store.save_application_settings(default_web_url="https://example.com/workspace")
    assert store.application_settings().enable_general_purpose_subagent is True
    store.save_application_settings(enable_general_purpose_subagent=False)
    assert store.application_settings().enable_general_purpose_subagent is False


def test_application_settings_persist_bilingual_run_completion_reminder_text(tmp_path: Path):
    store = Store(tmp_path / "foundation.sqlite3")

    defaults = store.application_settings()
    assert defaults.run_completion_voice_reminder_text_zh == "HyperAgent 任务已经{status}"
    assert defaults.run_completion_voice_reminder_text_en == "HyperAgent task {status}"
    saved = store.save_application_settings(
        run_completion_voice_reminder_text_zh="任务{status}",
        run_completion_voice_reminder_text_en="Job {status}",
    )

    assert saved.run_completion_voice_reminder_text_zh == "任务{status}"
    assert saved.run_completion_voice_reminder_text_en == "Job {status}"
    assert store.application_settings().run_completion_voice_reminder_text_zh == "任务{status}"
    assert store.application_settings().run_completion_voice_reminder_text_en == "Job {status}"


def test_migration_adds_bilingual_run_completion_reminder_texts(tmp_path: Path):
    database = tmp_path / "foundation.sqlite3"
    store = Store(database)
    store.conn.execute("ALTER TABLE application_settings DROP COLUMN run_completion_voice_reminder_text_zh")
    store.conn.execute("ALTER TABLE application_settings DROP COLUMN run_completion_voice_reminder_text_en")
    store.conn.execute("PRAGMA user_version = 63")
    store.conn.commit()
    store.close()

    migrated = Store(database)
    assert migrated.application_settings().run_completion_voice_reminder_text_zh == "HyperAgent 任务已经{status}"
    assert migrated.application_settings().run_completion_voice_reminder_text_en == "HyperAgent task {status}"
    assert migrated.conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
    migrated.close()


def test_im_persisted_bindings_replace_and_follow_conversation_lifecycle(tmp_path: Path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    store = Store(tmp_path / "foundation.sqlite3")
    project = store.open_project(str(workspace))
    conversation = store.create_conversation(project.id)
    binding = {
        "endpoint_key": '["feishu","bot-1","direct","user-1"]',
        "provider": "feishu",
        "channel_id": "bot-1",
        "channel_name": "Ops bot",
        "subject_type": "direct",
        "subject_id": "user-1",
        "display_name": "User 1",
        "conversation_id": conversation.id,
        "bound_at": "2026-09-26T00:00:00+00:00",
    }

    store.replace_im_persisted_bindings([binding])
    rows = store.im_persisted_bindings()
    assert len(rows) == 1
    assert {key: rows[0][key] for key in binding} == binding

    replacement = {**binding, "subject_id": "user-2", "endpoint_key": '["feishu","bot-1","direct","user-2"]'}
    store.replace_im_persisted_bindings([replacement])
    rows = store.im_persisted_bindings()
    assert len(rows) == 1
    assert rows[0]["endpoint_key"] == replacement["endpoint_key"]
    assert rows[0]["conversation_id"] == conversation.id

    store.delete_conversation(conversation.id)
    assert store.im_persisted_bindings() == []


def test_im_channel_configuration_persists_secret_reference_but_not_secret(tmp_path: Path):
    database = tmp_path / "foundation.sqlite3"
    store = Store(database)
    secret_reference = "HYPERAGENT_IM_FEISHU_CHANNEL1_APP_SECRET"
    initial = store.save_im_channel_configuration(
        configuration_id="channel-1",
        provider="feishu",
        channel_id="channel-1",
        enabled=False,
        configuration={"name": "Product bot", "app_id": "cli_product", "app_secret_env": secret_reference},
    )
    assert initial["enabled"] is False
    assert initial["configuration"]["app_secret_env"] == secret_reference
    assert "app_secret" not in initial["configuration"]

    updated = store.save_im_channel_configuration(
        configuration_id="channel-1",
        provider="feishu",
        channel_id="channel-1",
        enabled=True,
        configuration={"name": "Product bot", "app_id": "cli_product", "app_secret_env": secret_reference},
    )
    assert updated["enabled"] is True
    assert len(store.im_channel_configurations("feishu")) == 1
    store.close()

    reopened = Store(database)
    saved = reopened.im_channel_configuration("feishu", "channel-1")
    assert saved is not None
    assert saved["enabled"] is True
    assert saved["configuration"]["app_id"] == "cli_product"
    assert "app_secret" not in saved["configuration"]
    assert reopened.delete_im_channel_configuration("feishu", "channel-1")["id"] == "channel-1"
    assert reopened.im_channel_configurations("feishu") == []
    reopened.close()


def test_im_channel_configuration_rejects_duplicate_app_id_per_provider(tmp_path: Path):
    store = Store(tmp_path / "foundation.sqlite3")
    base = {
        "name": "Product bot",
        "app_id": "cli_product",
        "app_secret_env": "HYPERAGENT_IM_FEISHU_CHANNEL1_APP_SECRET",
    }
    store.save_im_channel_configuration(
        configuration_id="channel-1",
        provider="feishu",
        channel_id="channel-1",
        enabled=False,
        configuration=base,
    )

    with pytest.raises(ValueError, match="app_id"):
        store.save_im_channel_configuration(
            configuration_id="channel-2",
            provider="feishu",
            channel_id="channel-2",
            enabled=False,
            configuration={**base, "name": "Another bot"},
        )

    updated = store.save_im_channel_configuration(
        configuration_id="channel-1",
        provider="feishu",
        channel_id="channel-1",
        enabled=True,
        configuration=base,
    )
    assert updated["configuration"]["app_id"] == "cli_product"

    other_provider = store.save_im_channel_configuration(
        configuration_id="channel-3",
        provider="dingtalk",
        channel_id="channel-3",
        enabled=False,
        configuration=base,
    )
    assert other_provider["provider"] == "dingtalk"
    store.close()
