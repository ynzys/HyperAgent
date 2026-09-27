from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from io import BytesIO
from pathlib import Path

import pytest
from PIL import Image

from app.attachments.service import AttachmentService
from app.attachments.image_validation import InvalidImage, normalize_image
from app.attachments.vision import attachment_marker, convert_image_to_png, image_content_for_model
from app.service import RuntimeService
from app.store import Store


def png_bytes(*, size: tuple[int, int] = (8, 6)) -> bytes:
    output = BytesIO()
    Image.new("RGB", size, (12, 180, 90)).save(output, format="PNG")
    return output.getvalue()


def webp_bytes(*, size: tuple[int, int] = (8, 6)) -> bytes:
    output = BytesIO()
    Image.new("RGBA", size, (12, 180, 90, 180)).save(output, format="WEBP")
    return output.getvalue()


def test_convert_image_to_png_keeps_conversion_in_memory():
    converted = convert_image_to_png(webp_bytes())

    with Image.open(BytesIO(converted)) as image:
        assert image.format == "PNG"
        assert image.size == (8, 6)


def test_decompression_bomb_is_reported_as_invalid_image(monkeypatch):
    def raise_decompression_bomb(_content):
        raise Image.DecompressionBombError("pixel count exceeds Pillow limit")

    monkeypatch.setattr(Image, "open", raise_decompression_bomb)
    with pytest.raises(InvalidImage, match="20 megapixel"):
        normalize_image(b"large image header")


def attachment_context(tmp_path: Path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    store = Store(tmp_path / "state" / "foundation.sqlite3")
    project = store.open_project(str(workspace))
    conversation = store.create_conversation(project.id)
    attachments = AttachmentService(store, tmp_path / "state" / "runtime")
    return store, project, conversation, attachments


def test_draft_attachment_is_atomically_bound_to_a_message(tmp_path: Path):
    store, _project, conversation, attachments = attachment_context(tmp_path)
    draft = attachments.create_image_draft(conversation.id, "diagram.png", png_bytes())

    message, run = store.begin_run(
        conversation.id,
        "Explain the diagram",
        {"mode": "test"},
        attachment_ids=(draft.id,),
    )

    persisted = store.message(message.id)
    assert persisted.attachments == [draft.descriptor()]
    assert store.attachment(draft.id).message_id == message.id
    assert [item.id for item in store.attachments_for_run(run.id)] == [draft.id]
    assert store.run_input_messages(run.id) == [persisted]
    assert attachments.storage.path_for(draft.storage_key).is_file()


def test_attachment_binding_rolls_back_when_any_draft_is_invalid(tmp_path: Path):
    store, _project, conversation, attachments = attachment_context(tmp_path)
    draft = attachments.create_image_draft(conversation.id, "diagram.png", png_bytes())

    with pytest.raises(ValueError, match="no longer available"):
        store.begin_run(
            conversation.id,
            "Explain the diagram",
            {"mode": "test"},
            attachment_ids=(draft.id, "missing-attachment"),
        )

    assert store.attachment(draft.id).message_id is None
    assert store.conn.execute("SELECT COUNT(*) FROM messages").fetchone()[0] == 0
    assert store.conn.execute("SELECT COUNT(*) FROM runs").fetchone()[0] == 0


def test_attachment_draft_cleanup_removes_bytes_and_metadata(tmp_path: Path):
    store, _project, conversation, attachments = attachment_context(tmp_path)
    draft = attachments.create_image_draft(conversation.id, "stale.png", png_bytes())
    blob = attachments.storage.path_for(draft.storage_key)
    store.conn.execute(
        "UPDATE message_attachments SET created_at = ? WHERE id = ?",
        ((datetime.now(UTC) - timedelta(days=2)).isoformat(), draft.id),
    )
    store.conn.commit()

    assert attachments.cleanup_drafts() == 1
    assert not blob.exists()
    with pytest.raises(KeyError):
        store.attachment(draft.id)


def test_creating_a_draft_lazily_cleans_expired_drafts_in_a_long_lived_runtime(tmp_path: Path):
    store, _project, conversation, attachments = attachment_context(tmp_path)
    stale = attachments.create_image_draft(conversation.id, "stale.png", png_bytes())
    stale_blob = attachments.storage.path_for(stale.storage_key)
    store.conn.execute(
        "UPDATE message_attachments SET created_at = ? WHERE id = ?",
        ((datetime.now(UTC) - timedelta(days=2)).isoformat(), stale.id),
    )
    store.conn.commit()
    attachments._last_draft_cleanup = float("-inf")

    attachments.create_image_draft(conversation.id, "new.png", png_bytes())

    assert not stale_blob.exists()
    with pytest.raises(KeyError):
        store.attachment(stale.id)


def test_project_image_snapshot_is_scoped_to_the_conversation_project(tmp_path: Path):
    store, project, conversation, attachments = attachment_context(tmp_path)
    source = Path(project.canonical_path) / "chart.png"
    source.write_bytes(png_bytes(size=(12, 10)))
    snapshot = attachments.snapshot_project_image(conversation.id, project.id, source)

    assert snapshot.original_name == "chart.png"
    assert (snapshot.width, snapshot.height) == (12, 10)
    other_workspace = tmp_path / "other-workspace"
    other_workspace.mkdir()
    other = store.open_project(str(other_workspace))
    with pytest.raises(ValueError, match="belong to this conversation"):
        attachments.snapshot_project_image(conversation.id, other.id, source)


def test_image_markers_are_textified_for_nonvisual_models(tmp_path: Path):
    _store, _project, conversation, attachments = attachment_context(tmp_path)
    draft = attachments.create_image_draft(conversation.id, "diagram.png", png_bytes(size=(24, 16)))
    marked_content = f"Describe this image.\n{attachment_marker(draft.id)}"

    text_only = image_content_for_model(
        marked_content,
        [draft],
        read_bytes=attachments.read,
        allow_image_input=False,
    )
    visual = image_content_for_model(
        marked_content,
        [draft],
        read_bytes=attachments.read,
        allow_image_input=True,
    )

    assert isinstance(text_only, str)
    assert "Image attachment unavailable to this text-only model" in text_only
    assert "diagram.png" not in text_only
    assert "outside the selected project filesystem" in text_only
    assert attachment_marker(draft.id) not in text_only
    assert isinstance(visual, list)
    assert visual[0]["type"] == "text"
    assert visual[1]["type"] == "image"
    assert visual[1]["mime_type"] == "image/png"
    assert visual[1]["base64"]


def test_image_markers_expose_an_opaque_reference_for_a_model_selected_mcp_tool(tmp_path: Path):
    _store, _project, conversation, attachments = attachment_context(tmp_path)
    draft = attachments.create_image_draft(conversation.id, "diagram.png", png_bytes(size=(24, 16)))

    text_only = image_content_for_model(
        attachment_marker(draft.id),
        [draft],
        read_bytes=attachments.read,
        allow_image_input=False,
        attachment_references={draft.id: "current_image_1"},
    )

    assert "attachment://current_image_1" in text_only
    assert "select an appropriate loaded image, vision, or OCR MCP tool" in text_only
    assert "selected model cannot receive image input directly" in text_only
    assert "When, and only when, the user's request needs visual facts" in text_only
    assert "ordinary read-file" in text_only
    assert "If no suitable image-analysis MCP tool is loaded" in text_only
    assert "analyze_attached_images" not in text_only
    assert "Image attachment unavailable to this text-only model" not in text_only
    assert attachment_marker(draft.id) not in text_only


def test_marker_only_image_for_visual_models_requests_direct_recognition(tmp_path: Path):
    _store, _project, conversation, attachments = attachment_context(tmp_path)
    draft = attachments.create_image_draft(conversation.id, "diagram.png", png_bytes(size=(24, 16)))

    visual = image_content_for_model(
        attachment_marker(draft.id),
        [draft],
        read_bytes=attachments.read,
        allow_image_input=True,
    )

    assert isinstance(visual, list)
    assert "请识别理解这张图。" in visual[0]["text"]
    assert visual[1]["type"] == "image"
    assert visual[1]["mime_type"] == "image/png"


class _CheckpointAdapter:
    def delete_thread(self, _thread_id: str) -> None:
        return None


def test_deleting_conversation_and_project_removes_attachment_bytes(tmp_path: Path):
    store, project, conversation, attachments = attachment_context(tmp_path)
    first = attachments.create_image_draft(conversation.id, "first.png", png_bytes())
    first_path = attachments.storage.path_for(first.storage_key)
    runtime = RuntimeService(store, attachment_service=attachments)
    runtime.adapter = _CheckpointAdapter()

    asyncio.run(runtime.delete_conversation(conversation.id))
    assert not first_path.exists()

    conversation = store.create_conversation(project.id)
    second = attachments.create_image_draft(conversation.id, "second.png", png_bytes())
    second_path = attachments.storage.path_for(second.storage_key)
    asyncio.run(runtime.delete_project(project.id))

    assert not second_path.exists()
    with pytest.raises(KeyError):
        store.project(project.id)
