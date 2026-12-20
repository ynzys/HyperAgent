from pathlib import Path
import asyncio
from uuid import uuid4

import pytest
from app.service import RuntimeService
from app.attachments.models import RunAttachments
from app.attachments.vision import attachment_marker
from app.runtime import _attachment_hydration_policy

from app.models import RunStatus
from app.store import Store


def create_conversation(store: Store, tmp_path: Path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    project = store.open_project(str(workspace))
    return store.create_conversation(project.id)


def draft_payload(content: str):
    return {
        "content": content,
        "capability_refs": [],
        "attachment_ids": [],
        "agent_mode": None,
        "explicit_agent": None,
        "reasoning_level": None,
        "use_model_default": False,
    }


def test_queued_draft_survives_store_reopen_and_is_consumed_with_run_creation(tmp_path: Path):
    database_path = tmp_path / "state.sqlite3"
    store = Store(database_path)
    conversation = create_conversation(store, tmp_path)
    draft = store.create_queued_input_draft(conversation.id, draft_payload("keep this for later"))

    reopened_store = Store(database_path)
    restored = reopened_store.queued_input_draft(conversation.id, draft.id)
    assert restored.payload["content"] == "keep this for later"

    edited = reopened_store.update_queued_input_draft(conversation.id, draft.id, "updated before sending")
    assert edited.payload["content"] == "updated before sending"

    message, _run = reopened_store.begin_run(
        conversation.id,
        edited.payload["content"],
        {"mode": "demo"},
        queued_draft_id=draft.id,
    )

    assert message.content == "updated before sending"
    assert reopened_store.queued_input_drafts(conversation.id) == []
    assert reopened_store.conversation_detail(conversation.id).messages[-1].id == message.id


def test_queued_draft_is_consumed_atomically_when_added_to_active_run(tmp_path: Path):
    store = Store(tmp_path / "state.sqlite3")
    conversation = create_conversation(store, tmp_path)
    _trigger_message, active_run = store.begin_run(conversation.id, "active prompt", {})
    store.mark_run(active_run.id, RunStatus.RUNNING)
    store.open_run_interjection_window(active_run.id)
    draft = store.create_queued_input_draft(conversation.id, draft_payload("insert this detail"))

    message = store.add_run_interjection(active_run.id, "insert this detail", draft.id)

    assert message.run_id == active_run.id
    assert store.queued_input_drafts(conversation.id) == []
    detail_message = next(
        item for item in store.conversation_detail(conversation.id).messages if item.id == message.id
    )
    assert detail_message.queue_state == "pending"


def test_send_second_image_draft_during_run(tmp_path: Path):
    store = Store(tmp_path / "state.sqlite3")
    conversation = create_conversation(store, tmp_path)
    service = RuntimeService(store)
    _, run = store.begin_run(conversation.id, "active prompt", {})
    store.mark_run(run.id, RunStatus.RUNNING)
    store.open_run_interjection_window(run.id)
    first = store.create_queued_input_draft(conversation.id, draft_payload("keep this"))
    image = store.create_attachment(
        attachment_id=str(uuid4()), conversation_id=conversation.id, original_name="qwen3.png",
        media_type="image/png", byte_size=3, width=1, height=1, sha256="a" * 64, storage_key="image",
    )
    payload = draft_payload("use this image")
    payload["attachment_ids"] = [image.id]
    second = store.create_queued_input_draft(conversation.id, payload)
    with pytest.raises(ValueError):
        store.add_run_interjection(run.id, payload["content"], second.id, (image.id, "missing"))
    assert store.attachment(image.id).message_id is None
    assert store.queued_input_draft(conversation.id, second.id).id == second.id

    message, target, queued = asyncio.run(service.start(
        conversation.id, payload["content"], attachment_ids=(image.id,),
        auto_interject=True, queued_draft_id=second.id,
    ))
    assert target.id == run.id and not queued
    assert store.attachment(image.id).message_id == message.id
    assert [draft.id for draft in store.queued_input_drafts(conversation.id)] == [first.id]
    assert [item.id for item in store.claim_run_interjections(run.id)] == [message.id]
    store.mark_run_interjections_applied(run.id, [message.id])
    detail = Store(store.path).conversation_detail(conversation.id)
    assert [item.id for item in detail.runs] == [run.id]
    assert [item.id for item in detail.queued_input_drafts] == [first.id]
    assert [item.content for item in detail.messages if item.role == "user"] == ["active prompt", "use this image"]
    assert next(item for item in detail.messages if item.id == message.id).attachments[0].id == image.id


def test_first_image_arrives_after_middleware_creation():
    from types import SimpleNamespace
    from langchain_core.messages import HumanMessage

    attachments = RunAttachments(())
    policy = _attachment_hydration_policy(
        object, attachments=attachments, read_attachment=lambda key: b"abc", allow_image_input=True,
    )
    image_id = str(uuid4())
    attachments.indexed[image_id] = SimpleNamespace(
        id=image_id, media_type="image/png", storage_key="image", original_name="qwen3.png",
    )
    marker = attachment_marker(image_id)
    message = HumanMessage(content=marker)
    request = SimpleNamespace(messages=[message], override=lambda messages: messages)
    outbound = policy.wrap_model_call(request, lambda messages: messages)
    assert outbound[0].content[-1] == {"type": "image", "mime_type": "image/png", "base64": "YWJj"}
    assert message.content == marker
