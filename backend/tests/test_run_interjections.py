from pathlib import Path

import pytest

from app.models import RunStatus
from app.store import Store


def _conversation(store: Store, tmp_path: Path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    project = store.open_project(str(workspace))
    return store.create_conversation(project.id)


def _active_and_queued_runs(store: Store, conversation_id: str):
    _active_message, active_run = store.begin_run(conversation_id, "active prompt", {"mode": "demo"})
    store.mark_run(active_run.id, RunStatus.RUNNING)
    active_run = store.run(active_run.id)
    store.open_run_interjection_window(active_run.id)
    queued_message, queued_run = store.begin_run(conversation_id, "queued prompt", {"mode": "demo"})
    return active_run, queued_message, queued_run


def test_queue_input_can_be_edited_and_deleted_individually(tmp_path: Path):
    store = Store(tmp_path / "state.sqlite3")
    conversation = _conversation(store, tmp_path)
    _active, first, first_run = _active_and_queued_runs(store, conversation.id)
    second, second_run = store.begin_run(conversation.id, "second queued prompt", {"mode": "demo"})

    edited = store.update_queued_run_input(second_run.id, second.id, "edited second prompt")
    assert edited.content == "edited second prompt"

    store.discard_queued_run_input(first_run.id, first.id)
    assert store.run(first_run.id).status == RunStatus.CANCELLED
    assert store.run(second_run.id).status == RunStatus.QUEUED
    visible_ids = {item.id for item in store.conversation_detail(conversation.id).messages}
    assert first.id not in visible_ids
    assert second.id in visible_ids

    store.discard_queued_run_input(second_run.id, second.id)
    assert store.run(second_run.id).status == RunStatus.CANCELLED
    assert second.id not in {item.id for item in store.conversation_detail(conversation.id).messages}


def test_published_queue_input_is_claimed_and_moved_to_active_run(tmp_path: Path):
    store = Store(tmp_path / "state.sqlite3")
    conversation = _conversation(store, tmp_path)
    active_run, queued_message, queued_run = _active_and_queued_runs(store, conversation.id)

    store.queue_run_interjection(queued_run.id, active_run.id, queued_message.id)
    assert store.run(queued_run.id).status == RunStatus.INTERRUPTED
    assert store.run(queued_run.id).error_code == "input_interjected"
    with pytest.raises(RuntimeError):
        store.update_queued_run_input(queued_run.id, queued_message.id, "too late")
    with pytest.raises(RuntimeError, match="unclaimed queued message"):
        store.discard_queued_run_input(queued_run.id, queued_message.id)

    claimed = store.claim_run_interjections(active_run.id)
    assert [item.id for item in claimed] == [queued_message.id]
    assert store.events_after(active_run.id, 0)[-1] == (
        1,
        "user.interjection",
        {"message_ids": [queued_message.id]},
    )
    store.mark_run_interjections_applied(active_run.id, [queued_message.id])

    assert store.message(queued_message.id).run_id == active_run.id
    assert store.run(queued_run.id).status == RunStatus.INTERRUPTED
    assert store.run(queued_run.id).error_code == "input_interjected"
    assert store.conversation_detail(conversation.id).messages[-1].id == queued_message.id


def test_interjection_window_rejects_publish_after_atomic_close(tmp_path: Path):
    store = Store(tmp_path / "state.sqlite3")
    conversation = _conversation(store, tmp_path)
    active_run, queued_message, queued_run = _active_and_queued_runs(store, conversation.id)

    assert store.run_interjection_window_has_pending(active_run.id) is False
    with pytest.raises(RuntimeError, match="no longer available"):
        store.queue_run_interjection(queued_run.id, active_run.id, queued_message.id)


def test_failed_target_releases_unconsumed_input_back_to_queue(tmp_path: Path):
    store = Store(tmp_path / "state.sqlite3")
    conversation = _conversation(store, tmp_path)
    active_run, queued_message, queued_run = _active_and_queued_runs(store, conversation.id)

    store.queue_run_interjection(queued_run.id, active_run.id, queued_message.id)
    assert store.claim_run_interjections(active_run.id)[0].id == queued_message.id
    store.settle_run_interjections(active_run.id, applied=False)

    assert store.run(queued_run.id).status == RunStatus.QUEUED
    detail_message = next(message for message in store.conversation_detail(conversation.id).messages if message.id == queued_message.id)
    assert detail_message.queue_state == "failed"
    assert store.update_queued_run_input(queued_run.id, queued_message.id, "available again").content == "available again"

    store.open_run_interjection_window(active_run.id)
    store.queue_run_interjection(queued_run.id, active_run.id, queued_message.id)
    assert store.conversation_detail(conversation.id).messages[-1].queue_state == "pending"


def test_restart_recovers_only_queue_items(tmp_path: Path):
    store = Store(tmp_path / "state.sqlite3")
    conversation = _conversation(store, tmp_path)
    active, claimed, claimed_run = _active_and_queued_runs(store, conversation.id)
    pending, pending_run = store.begin_run(conversation.id, "pending", {})
    untouched, untouched_run = store.begin_run(conversation.id, "untouched", {})
    applied, applied_run = store.begin_run(conversation.id, "applied", {})
    store.queue_run_interjection(applied_run.id, active.id, applied.id)
    store.claim_run_interjections(active.id)
    store.mark_run_interjections_applied(active.id, [applied.id])
    store.queue_run_interjection(claimed_run.id, active.id, claimed.id)
    store.claim_run_interjections(active.id)
    store.queue_run_interjection(pending_run.id, active.id, pending.id)
    assert store.interrupt_incomplete_runs() == 2
    states = {m.id: m.queue_state for m in store.conversation_detail(conversation.id).messages}
    assert [states[m.id] for m in (claimed, pending, untouched, applied)] == ["failed", "failed", "failed", "applied"]
    with pytest.raises(RuntimeError):
        store.queued_run_for_message(active.trigger_message_id)
    with pytest.raises(RuntimeError):
        store.queued_run_for_message(applied.id)
    store.update_queued_run_input(claimed_run.id, claimed.id, "revised")
    store.discard_queued_run_input(pending_run.id, pending.id)
    _, target = store.begin_run(conversation.id, "new run", {})
    store.mark_run(target.id, RunStatus.RUNNING)
    store.open_run_interjection_window(target.id)
    store.queue_run_interjection(claimed_run.id, target.id, claimed.id)
    assert [m.content for m in store.claim_run_interjections(target.id)] == ["revised"]
