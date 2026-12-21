import asyncio
from pathlib import Path

import pytest

from app.models import RunStatus
from app.service import RuntimeService
from app.store import Store


def _conversation(store: Store, tmp_path: Path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    project = store.open_project(str(workspace))
    return store.create_conversation(project.id)


def test_runtime_startup_resumes_recovered_queued_run(tmp_path: Path):
    store = Store(tmp_path / "state.sqlite3")
    service = RuntimeService(store)
    conversation = _conversation(store, tmp_path)
    _trigger, active_run = store.begin_run(conversation.id, "active prompt", {})
    store.mark_run(active_run.id, RunStatus.RUNNING)
    store.open_run_interjection_window(active_run.id)
    interjection = store.add_run_interjection(active_run.id, "preserve across restart")
    assert store.interrupt_incomplete_runs() == 1
    queued_run = store.queued_run_for_message(interjection.id)
    assert queued_run.status is RunStatus.QUEUED

    started = []
    def record_launch(run):
        started.append(run.id)
        return False

    service._launch_run = record_launch

    asyncio.run(service.resume_queued_runs())

    assert started == [queued_run.id]
    assert store.run(queued_run.id).status is RunStatus.QUEUED
    asyncio.run(service.shutdown())


def test_runtime_startup_preserves_queue_when_a_run_is_already_executing(tmp_path: Path):
    store = Store(tmp_path / "state.sqlite3")
    service = RuntimeService(store)
    conversation = _conversation(store, tmp_path)
    _message, active_run = store.begin_run(conversation.id, "active prompt", {})
    store.mark_run(active_run.id, RunStatus.RUNNING)
    store.open_run_interjection_window(active_run.id)
    _queued_message, queued_run = store.begin_run(conversation.id, "queued prompt", {})
    started = []
    def record_launch(run):
        started.append(run.id)
        return False

    service._launch_run = record_launch

    asyncio.run(service.resume_queued_runs())

    assert started == []
    assert store.run(queued_run.id).status is RunStatus.QUEUED
    asyncio.run(service.shutdown())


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

    accepted_message = store.queue_run_interjection(queued_run.id, active_run.id, queued_message.id)
    assert accepted_message.interjection_run_id == active_run.id
    detail_message = next(
        item for item in store.conversation_detail(conversation.id).messages if item.id == queued_message.id
    )
    assert detail_message.interjection_run_id == active_run.id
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


def test_active_run_inbox_accepts_a_message_without_creating_a_second_run(tmp_path: Path):
    store = Store(tmp_path / "state.sqlite3")
    conversation = _conversation(store, tmp_path)
    active_message, active_run = store.begin_run(conversation.id, "active prompt", {})
    store.mark_run(active_run.id, RunStatus.RUNNING)
    store.open_run_interjection_window(active_run.id)

    message = store.add_run_interjection(active_run.id, "continue with this detail")
    detail_message = next(
        item for item in store.conversation_detail(conversation.id).messages if item.id == message.id
    )

    assert message.run_id == active_run.id
    assert detail_message.queue_state == "pending"
    assert [run.id for run in store.conversation_detail(conversation.id).runs] == [active_run.id]
    assert store.accepting_run_for_conversation(conversation.id).id == active_run.id
    assert store.claim_run_interjections(active_run.id)[0].id == message.id
    store.mark_run_interjections_applied(active_run.id, [message.id])
    assert store.message(message.id).run_id == active_run.id
    assert active_message.id == active_run.trigger_message_id


def test_desktop_message_automatically_joins_an_accepting_run(tmp_path: Path):
    store = Store(tmp_path / "state.sqlite3")
    conversation = _conversation(store, tmp_path)
    service = RuntimeService(store)
    _active_message, active_run = store.begin_run(conversation.id, "active prompt", {})
    store.mark_run(active_run.id, RunStatus.RUNNING)
    store.open_run_interjection_window(active_run.id)

    def fail_if_a_new_run_is_prepared(*_args, **_kwargs):
        raise AssertionError("A direct interjection should not prepare another Run")

    service._prepare_start = fail_if_a_new_run_is_prepared

    message, returned_run, queued = asyncio.run(
        service.start(conversation.id, "new detail", auto_interject=True)
    )

    assert returned_run.id == active_run.id
    assert queued is False
    assert message.content == "new detail"
    detail_message = next(
        item for item in store.conversation_detail(conversation.id).messages if item.id == message.id
    )
    assert detail_message.queue_state == "pending"
    assert [run.id for run in store.conversation_detail(conversation.id).runs] == [active_run.id]


def test_web_interjection_requires_the_run_billing_account_to_match(tmp_path: Path):
    store = Store(tmp_path / "state.sqlite3")
    conversation = _conversation(store, tmp_path)
    service = RuntimeService(store)
    _, active_run = store.begin_run(
        conversation.id,
        "active prompt",
        {},
        {"billing_context": {"account_id": "account-a"}},
    )
    store.mark_run(active_run.id, RunStatus.RUNNING)
    store.open_run_interjection_window(active_run.id)

    rejected = asyncio.run(
        service.try_interject(
            conversation.id,
            "account b input",
            expected_billing_account_id="account-b",
        )
    )
    accepted = asyncio.run(
        service.try_interject(
            conversation.id,
            "account a input",
            expected_billing_account_id="account-a",
        )
    )

    assert rejected is None
    assert accepted is not None
    message, returned_run = accepted
    assert returned_run.id == active_run.id
    assert message.content == "account a input"
    assert [item.content for item in store.conversation_detail(conversation.id).messages] == [
        "active prompt",
        "account a input",
    ]


def test_active_run_inbox_rejects_messages_after_its_window_closes(tmp_path: Path):
    store = Store(tmp_path / "state.sqlite3")
    conversation = _conversation(store, tmp_path)
    _active_message, active_run = store.begin_run(conversation.id, "active prompt", {})
    store.mark_run(active_run.id, RunStatus.RUNNING)
    store.open_run_interjection_window(active_run.id)
    store.run_interjection_window_has_pending(active_run.id)

    with pytest.raises(RuntimeError, match="no longer accepting"):
        store.add_run_interjection(active_run.id, "too late")


def test_unconsumed_direct_inbox_message_returns_to_the_run_queue(tmp_path: Path):
    store = Store(tmp_path / "state.sqlite3")
    conversation = _conversation(store, tmp_path)
    _active_message, active_run = store.begin_run(conversation.id, "active prompt", {})
    store.mark_run(active_run.id, RunStatus.RUNNING)
    store.open_run_interjection_window(active_run.id)
    message = store.add_run_interjection(active_run.id, "not consumed before failure")
    store.mark_run(active_run.id, RunStatus.FAILED)

    store.settle_run_interjections(active_run.id, applied=False)

    queued_run = store.queued_run_for_message(message.id)
    assert queued_run.id != active_run.id
    assert queued_run.status is RunStatus.QUEUED
    assert queued_run.trigger_message_id == message.id
    detail_message = next(
        item for item in store.conversation_detail(conversation.id).messages if item.id == message.id
    )
    assert detail_message.run_id == queued_run.id
    assert detail_message.queue_state == "failed"


def test_explicit_cancel_discards_unaccepted_inputs_but_preserves_claimed_input(tmp_path: Path):
    store = Store(tmp_path / "state.sqlite3")
    conversation = _conversation(store, tmp_path)
    active_run, queued_message, queued_run = _active_and_queued_runs(store, conversation.id)
    claimed = store.add_run_interjection(active_run.id, "already accepted")
    assert [item.id for item in store.claim_run_interjections(active_run.id)] == [claimed.id]
    pending = store.add_run_interjection(active_run.id, "still waiting")
    store.mark_run(active_run.id, RunStatus.CANCELLED, error=("user_cancelled", "cancelled"))
    store.discard_unaccepted_inputs_after_cancel(active_run.id)
    store.settle_run_interjections(active_run.id, applied=True)

    visible_ids = {item.id for item in store.conversation_detail(conversation.id).messages}
    assert pending.id not in visible_ids
    assert claimed.id in visible_ids
    assert queued_message.id not in visible_ids
    assert store.run(queued_run.id).status == RunStatus.CANCELLED
    assert store.run(queued_run.id).error_code == "queued_input_deleted"
    assert store.message(claimed.id).run_id == active_run.id


def test_runtime_restart_returns_unconsumed_direct_inbox_message_to_queue(tmp_path: Path):
    store = Store(tmp_path / "state.sqlite3")
    conversation = _conversation(store, tmp_path)
    _active_message, active_run = store.begin_run(conversation.id, "active prompt", {})
    store.mark_run(active_run.id, RunStatus.RUNNING)
    store.open_run_interjection_window(active_run.id)
    message = store.add_run_interjection(active_run.id, "preserve this across restart")

    assert store.interrupt_incomplete_runs() == 1

    queued_run = store.queued_run_for_message(message.id)
    assert queued_run.id != active_run.id
    assert queued_run.status is RunStatus.QUEUED
    assert queued_run.trigger_message_id == message.id
    assert store.message(message.id).run_id == queued_run.id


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
