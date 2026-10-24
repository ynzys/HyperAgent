import importlib
import sqlite3
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.models import RunStatus
from app.product import env_name


def runtime_client(tmp_path: Path, monkeypatch) -> tuple[TestClient, object]:
    monkeypatch.setenv(env_name("DATA_DIR"), str(tmp_path / "data"))
    import app.main as main

    main = importlib.reload(main)
    return TestClient(main.app), main


def create_project_and_conversation(client: TestClient, tmp_path: Path) -> tuple[dict, dict]:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    project = client.post("/projects/open", json={"path": str(workspace)}).json()["project"]
    conversation = client.post(f"/projects/{project['id']}/conversations").json()
    return project, conversation


def test_conversation_title_patch_trims_and_validates(tmp_path: Path, monkeypatch):
    client, _main = runtime_client(tmp_path, monkeypatch)
    _project, conversation = create_project_and_conversation(client, tmp_path)

    renamed = client.patch(f"/conversations/{conversation['id']}", json={"title": "  Project planning  "})
    assert renamed.status_code == 200
    assert renamed.json()["title"] == "Project planning"

    exactly_120_after_trim = client.patch(f"/conversations/{conversation['id']}", json={"title": f" {'a' * 120} "})
    assert exactly_120_after_trim.status_code == 200
    assert exactly_120_after_trim.json()["title"] == "a" * 120

    assert client.patch(f"/conversations/{conversation['id']}", json={"title": "   "}).status_code == 422
    assert client.patch(f"/conversations/{conversation['id']}", json={"title": "a" * 121}).status_code == 422
    assert client.patch("/conversations/missing", json={"title": "Anything"}).status_code == 404


def test_send_message_missing_conversation_returns_404(tmp_path: Path, monkeypatch):
    client, _main = runtime_client(tmp_path, monkeypatch)

    assert client.post("/conversations/missing/messages", json={"content": "hello"}).status_code == 404


def test_archive_restore_filters_lists_and_rejects_new_runs(tmp_path: Path, monkeypatch):
    client, _main = runtime_client(tmp_path, monkeypatch)
    original_profile = client.post("/model-profiles", json={"name": "Archived original", "model": "original-model"}).json()
    replacement_profile = client.post("/model-profiles", json={"name": "Archived replacement", "model": "replacement-model"}).json()
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    project = client.post("/projects/open", json={"path": str(workspace)}).json()["project"]
    conversation = client.post(
        f"/projects/{project['id']}/conversations",
        json={"model_profile_id": original_profile["id"], "model_id": "original-model"},
    ).json()

    archived = client.post(f"/conversations/{conversation['id']}/archive")
    assert archived.status_code == 200
    assert archived.json()["lifecycle_state"] == "archived"

    assert client.get(f"/projects/{project['id']}").json()["conversations"] == []
    archived_list = client.get(f"/projects/{project['id']}", params={"state": "archived"})
    assert [item["id"] for item in archived_list.json()["conversations"]] == [conversation["id"]]
    direct_list = client.get(f"/projects/{project['id']}/conversations", params={"state": "archived"})
    assert [item["id"] for item in direct_list.json()] == [conversation["id"]]

    assert client.post(f"/conversations/{conversation['id']}/messages", json={"content": "continue"}).status_code == 409
    assert client.patch(
        f"/conversations/{conversation['id']}/model-profile",
        json={"model_profile_id": replacement_profile["id"], "model_id": "replacement-model"},
    ).status_code == 409
    archived_detail = client.get(f"/conversations/{conversation['id']}").json()["conversation"]
    assert archived_detail["model_profile_id"] == original_profile["id"]
    assert archived_detail["model_id"] == "original-model"

    restored = client.post(f"/conversations/{conversation['id']}/restore")
    assert restored.status_code == 200
    assert restored.json()["lifecycle_state"] == "active"
    assert [item["id"] for item in client.get(f"/projects/{project['id']}").json()["conversations"]] == [conversation["id"]]
    assert client.get(f"/projects/{project['id']}", params={"state": "unexpected"}).status_code == 422


def test_archive_and_delete_reject_active_runs(tmp_path: Path, monkeypatch):
    client, main = runtime_client(tmp_path, monkeypatch)
    _project, conversation = create_project_and_conversation(client, tmp_path)
    main.store.begin_run(conversation["id"], "pending", {"mode": "demo"})

    assert client.post(f"/conversations/{conversation['id']}/archive").status_code == 409
    assert client.delete(f"/conversations/{conversation['id']}").status_code == 409
    assert client.get(f"/conversations/{conversation['id']}").status_code == 200


def test_delete_removes_foundation_history_and_target_checkpoint(tmp_path: Path, monkeypatch):
    from langgraph.checkpoint.sqlite import SqliteSaver

    client, main = runtime_client(tmp_path, monkeypatch)
    _project, conversation = create_project_and_conversation(client, tmp_path)
    _user_message, run = main.store.begin_run(conversation["id"], "remove this", {"mode": "demo"})
    assistant = main.store.create_assistant_message(run.id)
    main.store.append_message(assistant.id, "reply", complete=True)
    main.store.add_event(run.id, "completed", {})
    main.store.create_approval(run.id, "test", {"value": True})
    with main.store.transaction() as conn:
        conn.execute(
            "INSERT INTO artifacts VALUES (?, ?, ?, ?, ?, ?, ?)",
            ("artifact-1", run.id, "test", "artifact", "local://artifact", "{}", "2026-01-01T00:00:00+00:00"),
        )
        conn.execute(
            "INSERT INTO run_capability_snapshots VALUES (?, ?, ?, ?, ?)",
            (run.id, 2, '{"mode":"demo"}', "snapshot-hash", "2026-01-01T00:00:00+00:00"),
        )
    main.store.mark_run(run.id, RunStatus.SUCCEEDED)

    thread_id = main.store.binding(conversation["id"])["thread_id"]
    history_path = main.service.adapter.runtime_dir / "conversation_history" / f"{thread_id}.md"
    history_path.parent.mkdir(parents=True, exist_ok=True)
    history_path.write_text("archived context", encoding="utf-8")
    other_thread_id = "other-thread"
    checkpoint_path = main.service.adapter.runtime_dir / "langgraph.sqlite3"
    with SqliteSaver.from_conn_string(str(checkpoint_path)) as checkpointer:
        with checkpointer.cursor() as cursor:
            for current_thread_id in (thread_id, other_thread_id):
                cursor.execute(
                    "INSERT INTO checkpoints VALUES (?, '', ?, NULL, 'json', X'7B7D', X'7B7D')",
                    (current_thread_id, f"checkpoint-{current_thread_id}"),
                )
                cursor.execute(
                    "INSERT INTO writes (thread_id, checkpoint_ns, checkpoint_id, task_id, idx, channel, type, value) "
                    "VALUES (?, '', ?, 'task', 0, 'channel', 'json', X'7B7D')",
                    (current_thread_id, f"checkpoint-{current_thread_id}"),
                )

    deleted = client.delete(f"/conversations/{conversation['id']}")
    assert deleted.status_code == 200
    assert deleted.json() == {"ok": True}
    assert client.get(f"/conversations/{conversation['id']}").status_code == 404
    assert main.store.conn.execute("SELECT COUNT(*) FROM messages WHERE conversation_id = ?", (conversation["id"],)).fetchone()[0] == 0
    assert main.store.conn.execute("SELECT COUNT(*) FROM runs WHERE conversation_id = ?", (conversation["id"],)).fetchone()[0] == 0
    assert main.store.conn.execute("SELECT COUNT(*) FROM events WHERE run_id = ?", (run.id,)).fetchone()[0] == 0
    assert main.store.conn.execute("SELECT COUNT(*) FROM approvals WHERE run_id = ?", (run.id,)).fetchone()[0] == 0
    assert main.store.conn.execute("SELECT COUNT(*) FROM artifacts WHERE run_id = ?", (run.id,)).fetchone()[0] == 0
    assert main.store.conn.execute("SELECT COUNT(*) FROM run_capability_snapshots WHERE run_id = ?", (run.id,)).fetchone()[0] == 0
    assert main.store.conn.execute("SELECT COUNT(*) FROM runtime_bindings WHERE conversation_id = ?", (conversation["id"],)).fetchone()[0] == 0
    assert not history_path.exists()
    assert main.store.conn.execute("PRAGMA foreign_key_check").fetchall() == []

    checkpoint_conn = sqlite3.connect(checkpoint_path)
    try:
        assert checkpoint_conn.execute("SELECT COUNT(*) FROM checkpoints WHERE thread_id = ?", (thread_id,)).fetchone()[0] == 0
        assert checkpoint_conn.execute("SELECT COUNT(*) FROM writes WHERE thread_id = ?", (thread_id,)).fetchone()[0] == 0
        assert checkpoint_conn.execute("SELECT COUNT(*) FROM checkpoints WHERE thread_id = ?", (other_thread_id,)).fetchone()[0] == 1
        assert checkpoint_conn.execute("SELECT COUNT(*) FROM writes WHERE thread_id = ?", (other_thread_id,)).fetchone()[0] == 1
    finally:
        checkpoint_conn.close()


def test_legacy_conversation_history_migrates_into_runtime_storage_with_bound(tmp_path: Path, monkeypatch):
    client, main = runtime_client(tmp_path, monkeypatch)
    project, conversation = create_project_and_conversation(client, tmp_path)
    thread_id = main.store.binding(conversation["id"])["thread_id"]
    legacy = Path(project["canonical_path"]) / "conversation_history" / f"{thread_id}.md"
    legacy.parent.mkdir(parents=True, exist_ok=True)
    legacy.write_text("## Summarized at old\n\n" + ("old " * 200), encoding="utf-8")
    monkeypatch.setattr("app.runtime._CONVERSATION_HISTORY_MAX_BYTES", 180)

    main.service.adapter._migrate_legacy_history(Path(project["canonical_path"]), thread_id)

    target = main.service.adapter.runtime_dir / "conversation_history" / f"{thread_id}.md"
    assert target.is_file()
    assert target.stat().st_size <= 180
    assert "old" in target.read_text(encoding="utf-8")
    assert not legacy.exists()


def test_checkpoint_failure_preserves_foundation_conversation(tmp_path: Path, monkeypatch):
    client, main = runtime_client(tmp_path, monkeypatch)
    _project, conversation = create_project_and_conversation(client, tmp_path)

    def fail_delete_thread(_thread_id: str) -> None:
        raise RuntimeError("checkpoint unavailable")

    monkeypatch.setattr(main.service.adapter, "delete_thread", fail_delete_thread)

    assert client.delete(f"/conversations/{conversation['id']}").status_code == 500
    assert client.get(f"/conversations/{conversation['id']}").status_code == 200


def test_delete_removes_session_archives_from_all_checkpoints_and_namespaces(tmp_path: Path, monkeypatch):
    from deepagents.backends import FilesystemBackend, StateBackend
    from deepagents.middleware.summarization import SummarizationMiddleware
    from langchain_core.messages import HumanMessage
    from langgraph.checkpoint.base import empty_checkpoint
    from langgraph.checkpoint.sqlite import SqliteSaver
    from app.runtime import _conversation_history_backend

    client, main = runtime_client(tmp_path, monkeypatch)
    _project, conversation = create_project_and_conversation(client, tmp_path)
    adapter = main.service.adapter
    thread_id = main.store.binding(conversation["id"])["thread_id"]
    backend = _conversation_history_backend(FilesystemBackend, StateBackend(), runtime_dir=adapter.runtime_dir)
    summarizer = SummarizationMiddleware.__new__(SummarizationMiddleware)
    summarizer._history_path_prefix = "/conversation_history"
    archives = []
    checkpoint_path = adapter.runtime_dir / "langgraph.sqlite3"
    with SqliteSaver.from_conn_string(str(checkpoint_path)) as saver:
        for owner, namespace in ((thread_id, ""), (thread_id, ""), (thread_id, "child:1"), ("other-thread", "")):
            session_id = summarizer._get_session_id({})
            path = summarizer._offload_to_backend(backend, [HumanMessage(content="archived context")], session_id)
            archive = adapter.runtime_dir / path.lstrip("/")
            assert archive.is_file()
            archives.append(archive)
            checkpoint = empty_checkpoint()
            checkpoint["channel_values"] = {
                "_summarization_session_id": session_id,
                "_summarization_event": {"file_path": path},
            }
            saver.put({"configurable": {"thread_id": owner, "checkpoint_ns": namespace}}, checkpoint, {}, {})

    assert client.delete(f"/conversations/{conversation['id']}").status_code == 200
    assert all(not archive.exists() for archive in archives[:-1])
    assert archives[-1].is_file()
    with SqliteSaver.from_conn_string(str(checkpoint_path)) as saver:
        assert list(saver.list({"configurable": {"thread_id": thread_id}})) == []
        assert len(list(saver.list({"configurable": {"thread_id": "other-thread"}}))) == 1


def test_history_cleanup_failure_preserves_checkpoint_for_retry(tmp_path: Path, monkeypatch):
    from app.runtime import DeepAgentsAdapter
    from langgraph.checkpoint.base import empty_checkpoint
    from langgraph.checkpoint.sqlite import SqliteSaver

    adapter = DeepAgentsAdapter(tmp_path / "runtime")
    archive = adapter.runtime_dir / "conversation_history" / "session_retry.md"
    archive.parent.mkdir(parents=True, exist_ok=True)
    archive.write_text("preserve for retry", encoding="utf-8")
    config = {"configurable": {"thread_id": "retry-thread", "checkpoint_ns": ""}}
    checkpoint_path = adapter.runtime_dir / "langgraph.sqlite3"
    with SqliteSaver.from_conn_string(str(checkpoint_path)) as saver:
        checkpoint = empty_checkpoint()
        checkpoint["channel_values"] = {"_summarization_session_id": "session_retry"}
        saver.put(config, checkpoint, {}, {})
    original_unlink = Path.unlink

    def deny_archive_unlink(path, *args, **kwargs):
        if path == archive:
            raise PermissionError("archive is locked")
        return original_unlink(path, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "unlink", deny_archive_unlink)
        with pytest.raises(PermissionError, match="archive is locked"):
            adapter.delete_thread("retry-thread")
    with SqliteSaver.from_conn_string(str(checkpoint_path)) as saver:
        assert saver.get_tuple(config) is not None
    adapter.delete_thread("retry-thread")
    assert not archive.exists()


def test_archive_cleanup_uses_event_paths_and_rejects_paths_outside_history(tmp_path: Path):
    from app.runtime import DeepAgentsAdapter
    from langgraph.checkpoint.base import empty_checkpoint
    from langgraph.checkpoint.sqlite import SqliteSaver

    adapter = DeepAgentsAdapter(tmp_path / "runtime")
    archive_root = adapter.runtime_dir / "conversation_history"
    archive_root.mkdir(parents=True, exist_ok=True)
    event_archive = archive_root / "session_event.md"
    event_archive.write_text("remove this archive", encoding="utf-8")
    unrelated = archive_root / "session_unrelated.md"
    unrelated.write_text("keep unrelated archive", encoding="utf-8")
    outside = adapter.runtime_dir / "outside.md"
    outside.write_text("keep outside file", encoding="utf-8")
    with SqliteSaver.from_conn_string(str(adapter.runtime_dir / "langgraph.sqlite3")) as saver:
        for path in ("/conversation_history/session_event.md", "/conversation_history/../outside.md", str(outside)):
            checkpoint = empty_checkpoint()
            checkpoint["channel_values"] = {
                "_summarization_session_id": "../outside",
                "_summarization_event": {"file_path": path},
            }
            saver.put({"configurable": {"thread_id": "event-thread", "checkpoint_ns": ""}}, checkpoint, {}, {})

    adapter.delete_thread("event-thread")
    adapter.delete_thread("event-thread")
    assert not event_archive.exists()
    assert unrelated.read_text(encoding="utf-8") == "keep unrelated archive"
    assert outside.read_text(encoding="utf-8") == "keep outside file"
