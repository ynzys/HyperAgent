from __future__ import annotations

import asyncio
import threading
import time
from datetime import UTC, datetime, timedelta
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from zipfile import ZIP_DEFLATED, ZipFile

import pytest
from PIL import Image
from pypdf import PdfWriter
from pptx import Presentation
from pptx.util import Inches

from app.attachments.service import AttachmentService
from app.attachments.tools import create_attachment_tool_bundle
from app.attachments import extraction
from app.attachments.image_validation import InvalidImage, normalize_image
from app.attachments.vision import attachment_marker, convert_image_to_png, image_content_for_model
from app.attachments import transcription
from app.attachments.transcription import TranscriptionResult, _qianwen_api_root
from app.attachments.video import extract_video_audio
from app.models import PermissionDecision, PermissionPolicy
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


def heif_bytes(*, size: tuple[int, int] = (8, 6)) -> bytes:
    output = BytesIO()
    Image.new("RGB", size, (12, 180, 90)).save(output, format="HEIF")
    return output.getvalue()


def test_iphone_heif_is_normalized_to_safe_jpeg():
    normalized = normalize_image(heif_bytes())
    assert normalized.media_type == "image/jpeg"
    assert normalized.extension == ".jpg"
    assert normalized.width == 8
    assert normalized.height == 6
    with Image.open(BytesIO(normalized.content)) as image:
        assert image.format == "JPEG"
        assert image.size == (8, 6)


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


def test_png_checksum_failure_is_reported_as_invalid_image():
    content = bytearray(png_bytes())
    # Corrupt the IDAT checksum while preserving a recognizable PNG header.
    chunk_type = content.index(b"IDAT")
    chunk_size = int.from_bytes(content[chunk_type - 4:chunk_type], "big")
    content[chunk_type + 4 + chunk_size] ^= 0xFF
    with pytest.raises(InvalidImage, match="not a readable image"):
        normalize_image(bytes(content))


def attachment_context(tmp_path: Path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    store = Store(tmp_path / "state" / "foundation.sqlite3")
    project = store.open_project(str(workspace))
    conversation = store.create_conversation(project.id)
    attachments = AttachmentService(store, tmp_path / "state" / "runtime")
    return store, project, conversation, attachments


def test_file_attachment_is_stored_and_reported_as_unreadable_to_model(tmp_path: Path, monkeypatch):
    store, _project, conversation, attachments = attachment_context(tmp_path)
    monkeypatch.setattr("app.attachments.service.scan_file", lambda _path: None)
    source = tmp_path / "notes.txt"
    source.write_text("private note", encoding="utf-8")

    draft = attachments.create_file_draft_from_path(conversation.id, "notes.txt", source)
    message, run = store.begin_run(conversation.id, "Summarize this", {"mode": "test"}, attachment_ids=(draft.id,))
    hydrated = image_content_for_model(
        message.content + "\n" + attachment_marker(draft.id),
        store.attachments_for_run(run.id),
        read_bytes=attachments.read,
        allow_image_input=True,
    )

    assert draft.descriptor().kind == "file"
    assert draft.descriptor().width is None
    assert attachments.read(draft.storage_key) == b"private note"
    assert isinstance(hydrated, str)
    assert "readable through the built-in attachment tools" in hydrated
    assert "private note" not in hydrated


def test_zip_file_attachment_is_accepted_with_catalog_limits(tmp_path: Path):
    from app.attachments.file_validation import MAX_FILE_BYTES, InvalidFile, max_file_bytes_for_name, validate_file

    source = tmp_path / "skill.zip"
    with ZipFile(source, "w", ZIP_DEFLATED) as archive:
        archive.writestr("package/SKILL.md", "manifest")
    assert validate_file(source, source.name) == ("application/zip", source.stat().st_size)
    assert max_file_bytes_for_name(source.name) < MAX_FILE_BYTES
    assert max_file_bytes_for_name(source.name) == 20 * 1024 * 1024

    invalid = tmp_path / "invalid.zip"
    invalid.write_bytes(b"not a zip")
    with pytest.raises(InvalidFile, match="readable ZIP"):
        validate_file(invalid, invalid.name)


def test_zip_file_attachment_rejects_archives_that_expand_past_catalog_limit(tmp_path: Path):
    from app.attachments.file_validation import InvalidFile, validate_file

    source = tmp_path / "large.zip"
    with ZipFile(source, "w", ZIP_DEFLATED) as archive:
        archive.writestr("large.bin", "x" * (20 * 1024 * 1024 + 1))
    with pytest.raises(InvalidFile, match="Expanded ZIP archive exceeds 20 MiB"):
        validate_file(source, source.name)


def test_office_attachment_uses_the_configured_parse_size_limit(tmp_path: Path, monkeypatch):
    store, _project, conversation, attachments = attachment_context(tmp_path)
    monkeypatch.setattr("app.attachments.service.scan_file", lambda _path: None)
    presentation = Presentation()
    slide = presentation.slides.add_slide(presentation.slide_layouts[6])
    textbox = slide.shapes.add_textbox(Inches(1), Inches(1), Inches(5), Inches(1))
    textbox.text = "Office size limit works"
    content = BytesIO()
    presentation.save(content)
    office_archive = BytesIO(content.getvalue())
    with ZipFile(office_archive, "a", compression=0) as archive:
        archive.writestr("ppt/media/size-test.bin", b"x" * (21 * 1024 * 1024))
    source = tmp_path / "large-presentation.pptx"
    source.write_bytes(office_archive.getvalue())
    assert source.stat().st_size > 20 * 1024 * 1024
    draft = attachments.create_file_draft_from_path(conversation.id, source.name, source)

    assert attachments.ensure_text_extraction(draft) is not None
    assert "Office size limit works" in attachments.ensure_text_extraction(draft)

    store.save_context_settings(0.85, office_document_max_size_mib=20)
    assert attachments.ensure_text_extraction(draft) is None


def test_pdf_only_upload_requests_document_parsing_without_guessing_from_filename():
    attachment = SimpleNamespace(
        id="b2bdc592-16bb-48f3-bb82-fb65eaa9817d",
        original_name="融资BP-扫描版.pdf",
        media_type="application/pdf",
        byte_size=1024,
    )

    hydrated = image_content_for_model(
        attachment_marker(attachment.id),
        [attachment],
        read_bytes=lambda _key: b"",
        allow_image_input=True,
    )

    assert isinstance(hydrated, str)
    assert "请读取并解析附件 PDF 的实际内容" in hydrated
    assert "不要根据文件名或附件元数据推断文档内容" in hydrated


def test_attachment_tool_rejects_invalid_locator_instead_of_reading_all(tmp_path: Path, monkeypatch):
    store, _project, conversation, attachments = attachment_context(tmp_path)
    monkeypatch.setattr("app.attachments.service.scan_file", lambda _path: None)
    source = tmp_path / "notes.txt"
    source.write_text("first line\nsecond line", encoding="utf-8")
    draft = attachments.create_file_draft_from_path(conversation.id, source.name, source)
    store.begin_run(conversation.id, "Read this", {"mode": "test"}, attachment_ids=(draft.id,))

    bundle = create_attachment_tool_bundle(
        attachment_service=attachments,
        attachments=store.attachments_for_conversation(conversation.id),
    )
    tool = next(item for item in bundle.tools if item.name == "read_attachment_section")
    result = tool.invoke({"attachment_id": draft.id, "locator": "not-a-range"})

    assert result["ok"] is False
    assert result["error"]["code"] == "invalid_locator"


def test_attachment_contents_are_not_auto_injected(tmp_path: Path, monkeypatch):
    store, _project, conversation, attachments = attachment_context(tmp_path)
    monkeypatch.setattr("app.attachments.service.scan_file", lambda _path: None)
    source = tmp_path / "notes.txt"
    source.write_text("private note", encoding="utf-8")
    draft = attachments.create_file_draft_from_path(conversation.id, source.name, source)
    store.begin_run(conversation.id, "Read this", {"mode": "test"}, attachment_ids=(draft.id,))
    assert attachments.ensure_text_extraction(draft) == "private note"


def test_text_extraction_serializes_same_attachment_and_profile(tmp_path: Path, monkeypatch):
    store, _project, conversation, attachments = attachment_context(tmp_path)
    monkeypatch.setattr("app.attachments.service.scan_file", lambda _path: None)
    source = tmp_path / "notes.txt"
    source.write_text("concurrent note", encoding="utf-8")
    draft = attachments.create_file_draft_from_path(conversation.id, source.name, source)
    calls = 0
    calls_lock = threading.Lock()
    original_extract = extraction.DEFAULT_EXTRACTOR_REGISTRY.extract

    def counted_extract(*args, **kwargs):
        nonlocal calls
        with calls_lock:
            calls += 1
        time.sleep(0.05)
        return original_extract(*args, **kwargs)

    monkeypatch.setattr(extraction.DEFAULT_EXTRACTOR_REGISTRY, "extract", counted_extract)
    results: list[str | None] = []

    workers = [threading.Thread(target=lambda: results.append(attachments.ensure_text_extraction(draft))) for _ in range(2)]
    for worker in workers:
        worker.start()
    for worker in workers:
        worker.join()

    assert calls == 1
    assert results == ["concurrent note", "concurrent note"]


def test_attachment_summary_is_explicitly_a_preview(tmp_path: Path, monkeypatch):
    store, _project, conversation, attachments = attachment_context(tmp_path)
    monkeypatch.setattr("app.attachments.service.scan_file", lambda _path: None)
    source = tmp_path / "notes.txt"
    source.write_text("first line\nsecond line", encoding="utf-8")
    draft = attachments.create_file_draft_from_path(conversation.id, source.name, source)
    store.begin_run(conversation.id, "Read notes.txt", {"mode": "test"}, attachment_ids=(draft.id,))

    bundle = create_attachment_tool_bundle(
        attachment_service=attachments,
        attachments=store.attachments_for_conversation(conversation.id),
    )
    tool = next(item for item in bundle.tools if item.name == "get_attachment_summary")
    result = tool.invoke({"attachment_id": draft.id})

    assert result["is_preview"] is True
    assert result["preview"].replace("\r\n", "\n") == "first line\nsecond line"
    assert "summary" not in result


def test_delete_attachment_tool_requires_approval_and_removes_sent_attachment(tmp_path: Path, monkeypatch):
    store, _project, conversation, attachments = attachment_context(tmp_path)
    monkeypatch.setattr("app.attachments.service.scan_file", lambda _path: None)
    draft = attachments.create_image_draft(conversation.id, "diagram.png", png_bytes())
    message, _run = store.begin_run(
        conversation.id,
        "Explain the diagram",
        {"mode": "test"},
        attachment_ids=(draft.id,),
    )
    bundle = create_attachment_tool_bundle(
        attachment_service=attachments,
        attachments=store.attachments_for_conversation(conversation.id),
    )
    tool = next(item for item in bundle.tools if item.name == "delete_attachment")

    assert "delete_attachment" in bundle.approval_tool_names
    assert message.attachments[0].id == draft.id
    result = tool.invoke({"attachment_id": draft.id})

    assert result == {"ok": True, "attachment_id": draft.id, "name": "diagram.png"}
    with pytest.raises(KeyError):
        store.attachment(draft.id)
    assert not attachments.storage.path_for(draft.storage_key).exists()
    assert not store.attachments_for_conversation(conversation.id)


def test_live_attachment_tools_drop_deleted_files_without_expanding_run_scope(tmp_path: Path, monkeypatch):
    from app.attachments.models import RunAttachments

    store, _, conversation, service = attachment_context(tmp_path)
    monkeypatch.setattr("app.attachments.service.scan_file", lambda _path: None)
    drafts = []
    for name in ("removed.txt", "delivered.txt", "outside.txt"):
        source = tmp_path / name
        source.write_text("needle", encoding="utf-8")
        drafts.append(service.create_file_draft_from_path(conversation.id, name, source))
    store.begin_run(conversation.id, "Search", {}, attachment_ids=tuple(item.id for item in drafts))
    removed, delivered, outside = (store.attachment(item.id) for item in drafts)
    scope = RunAttachments([removed])
    bundle = create_attachment_tool_bundle(attachment_service=service, attachments=scope)
    tools = {tool.name: tool for tool in bundle.tools}
    scope.indexed[delivered.id] = delivered
    service.delete_attachment(removed.id, conversation.id)

    listed = tools["list_attachments"].invoke({})["attachments"]
    assert [item["attachment_id"] for item in listed] == [delivered.id]
    assert list(scope.indexed) == [delivered.id]
    searched = tools["search_attachments"].invoke({"query": "needle"})
    assert [item["attachment_id"] for item in searched["matches"]] == [delivered.id]
    for item in (removed, outside):
        result = tools["delete_attachment"].invoke({"attachment_id": item.id})
        assert result["error"]["code"] == "attachment_not_available"
    assert store.attachment(outside.id) == outside
    service.delete_attachment(delivered.id, conversation.id)
    result = tools["get_attachment_summary"].invoke({"attachment_id": delivered.id})
    assert result["error"]["code"] == "attachment_not_available"
    assert not scope.indexed
    store.close()


def test_delete_attachment_handles_another_deletion_during_the_call(tmp_path: Path, monkeypatch):
    store, _, conversation, service = attachment_context(tmp_path)
    monkeypatch.setattr("app.attachments.service.scan_file", lambda _path: None)
    draft = service.create_image_draft(conversation.id, "diagram.png", png_bytes())
    store.begin_run(conversation.id, "Delete", {}, attachment_ids=(draft.id,))
    bundle = create_attachment_tool_bundle(attachment_service=service, attachments=[store.attachment(draft.id)])
    delete = service.delete_attachment

    def competing_delete(attachment_id, conversation_id):
        delete(attachment_id, conversation_id)
        return delete(attachment_id, conversation_id)

    monkeypatch.setattr(service, "delete_attachment", competing_delete)
    tools = {tool.name: tool for tool in bundle.tools}
    result = tools["delete_attachment"].invoke({"attachment_id": draft.id})
    assert result["error"]["code"] == "attachment_not_available"
    assert tools["list_attachments"].invoke({}) == {"attachments": []}
    store.close()


def test_project_file_tool_uses_existing_extractor_without_creating_attachment(tmp_path: Path):
    store, project, conversation, attachments = attachment_context(tmp_path)
    source = Path(project.canonical_path) / "notes.txt"
    source.write_text("Project file content", encoding="utf-8")
    bundle = create_attachment_tool_bundle(
        attachment_service=attachments,
        project=project,
        permission_policy=PermissionPolicy(filesystem_read=PermissionDecision.ALLOW),
    )

    tool = next(item for item in bundle.tools if item.name == "understand_project_file")
    result = tool.invoke({"path": "notes.txt"})

    assert result["ok"] is True
    assert result["text"] == "Project file content"
    assert store.attachments_for_conversation(conversation.id) == []
    assert "understand_project_file" in bundle.base_chat_tool_names
    assert "Do not inspect supported document contents first" in " ".join(bundle.system_prompt_instructions)
    assert "first content-reading tool" in tool.description


def test_project_file_extraction_cache_persists_and_invalidates_changed_content(tmp_path: Path):
    store, project, _conversation, attachments = attachment_context(tmp_path)
    calls = 0

    def produce():
        nonlocal calls
        calls += 1
        return {"ok": True, "text": f"parsed-{calls}"}

    first = attachments.cached_project_file_extraction(project.id, "notes.txt", "sha-old", "pipeline-v1", produce)
    reopened = AttachmentService(store, tmp_path / "state" / "runtime")
    cached = reopened.cached_project_file_extraction(project.id, "notes.txt", "sha-old", "pipeline-v1", produce)
    changed = reopened.cached_project_file_extraction(project.id, "notes.txt", "sha-new", "pipeline-v1", produce)
    reconfigured = reopened.cached_project_file_extraction(project.id, "notes.txt", "sha-new", "pipeline-v2", produce)

    assert first == {"ok": True, "text": "parsed-1"}
    assert cached == first
    assert changed == {"ok": True, "text": "parsed-2"}
    assert reconfigured == {"ok": True, "text": "parsed-3"}
    assert calls == 3


def test_project_file_tool_reuses_cached_parse_until_file_content_changes(tmp_path: Path, monkeypatch):
    _store, project, _conversation, attachments = attachment_context(tmp_path)
    source = Path(project.canonical_path) / "notes.txt"
    source.write_text("first version", encoding="utf-8")
    original_extract = attachments.extract_document_content
    calls = 0

    def counted_extract(*args, **kwargs):
        nonlocal calls
        calls += 1
        return original_extract(*args, **kwargs)

    monkeypatch.setattr(attachments, "extract_document_content", counted_extract)
    bundle = create_attachment_tool_bundle(
        attachment_service=attachments,
        project=project,
        permission_policy=PermissionPolicy(filesystem_read=PermissionDecision.ALLOW),
    )
    tool = next(item for item in bundle.tools if item.name == "understand_project_file")

    first = tool.invoke({"path": "notes.txt"})
    cached = tool.invoke({"path": "notes.txt"})
    source.write_text("second version", encoding="utf-8")
    refreshed = tool.invoke({"path": "notes.txt"})

    assert first["text"] == cached["text"] == "first version"
    assert refreshed["text"] == "second version"
    assert calls == 2


def test_project_office_file_uses_the_configured_size_limit(tmp_path: Path):
    store, project, _conversation, attachments = attachment_context(tmp_path)
    store.save_context_settings(0.85, office_document_max_size_mib=20)
    source = Path(project.canonical_path) / "large-presentation.pptx"
    source.write_bytes(b"x" * (21 * 1024 * 1024))
    bundle = create_attachment_tool_bundle(
        attachment_service=attachments,
        project=project,
        permission_policy=PermissionPolicy(filesystem_read=PermissionDecision.ALLOW),
    )

    tool = next(item for item in bundle.tools if item.name == "understand_project_file")
    result = tool.invoke({"path": source.name})

    assert result["ok"] is False
    assert result["error"]["code"] == "resource_limit"
    assert "20 MiB parsing limit" in result["error"]["message"]


def test_project_audio_cache_is_invalidated_when_credentials_change(tmp_path: Path, monkeypatch):
    _store, project, _conversation, attachments = attachment_context(tmp_path)
    source = Path(project.canonical_path) / "voice.mp3"
    source.write_bytes(b"audio bytes")
    profile = attachments.store.save_audio_transcription_profile({
        "name": "Test ASR", "base_url": "https://asr.example/v1", "model": "whisper-1",
        "api_key_env": "TEST_PROJECT_AUDIO_KEY", "is_active": True,
    })
    monkeypatch.setattr("app.attachments.tools.validate_audio_video", lambda *_args: ("audio/mpeg", 11))
    calls: list[str] = []

    def transcribe(_filename, _media_type, _content, _profile, api_key, **_kwargs):
        calls.append(api_key)
        return SimpleNamespace(text="spoken words")

    monkeypatch.setattr(attachments, "transcribe_audio_content", transcribe)
    bundle = create_attachment_tool_bundle(
        attachment_service=attachments,
        project=project,
        permission_policy=PermissionPolicy(filesystem_read=PermissionDecision.ALLOW),
    )
    tool = next(item for item in bundle.tools if item.name == "understand_project_file")

    monkeypatch.setenv(profile["api_key_env"], "first-key")
    first = tool.invoke({"path": "voice.mp3"})
    cached = tool.invoke({"path": "voice.mp3"})
    monkeypatch.setenv(profile["api_key_env"], "rotated-key")
    refreshed = tool.invoke({"path": "voice.mp3"})

    assert first["text"] == cached["text"] == refreshed["text"] == "spoken words"
    assert calls == ["first-key", "rotated-key"]


def test_project_file_tool_rejects_paths_outside_project(tmp_path: Path):
    _store, project, _conversation, attachments = attachment_context(tmp_path)
    outside = tmp_path / "outside.txt"
    outside.write_text("private", encoding="utf-8")
    bundle = create_attachment_tool_bundle(
        attachment_service=attachments,
        project=project,
        permission_policy=PermissionPolicy(filesystem_read=PermissionDecision.ALLOW),
    )

    tool = next(item for item in bundle.tools if item.name == "understand_project_file")
    result = tool.invoke({"path": str(outside)})

    assert result["ok"] is False
    assert result["error"]["code"] == "path_outside_project"


def test_project_file_tool_returns_project_image_as_model_input(tmp_path: Path):
    _store, project, _conversation, attachments = attachment_context(tmp_path)
    source = Path(project.canonical_path) / "diagram.png"
    source.write_bytes(png_bytes())
    bundle = create_attachment_tool_bundle(
        attachment_service=attachments,
        project=project,
        permission_policy=PermissionPolicy(filesystem_read=PermissionDecision.ALLOW),
    )

    tool = next(item for item in bundle.tools if item.name == "understand_project_file")
    result = tool.invoke({"path": "diagram.png"})

    assert result[0]["type"] == "text"
    assert result[1]["type"] == "image"
    assert result[1]["mime_type"] == "image/png"


def test_project_scanned_pdf_uses_configured_attachment_ocr(tmp_path: Path, monkeypatch):
    store, project, _conversation, attachments = attachment_context(tmp_path)
    source = Path(project.canonical_path) / "scan.pdf"
    output = BytesIO()
    writer = PdfWriter()
    writer.add_blank_page(width=72, height=72)
    writer.write(output)
    source.write_bytes(output.getvalue())
    profile = store.save_ocr_profile({
        "name": "Test OCR", "base_url": "https://example.test/v1", "model": "test-ocr",
        "api_key_env": "TEST_PROJECT_OCR_KEY", "is_active": True,
    })
    monkeypatch.setenv(profile["api_key_env"], "test-key")
    monkeypatch.setattr(
        "app.attachments.service.extract_pdf_with_qwen_ocr",
        lambda **_kwargs: ("[page 1]\nScanned invoice text", 1, None),
    )
    bundle = create_attachment_tool_bundle(
        attachment_service=attachments,
        project=project,
        permission_policy=PermissionPolicy(filesystem_read=PermissionDecision.ALLOW),
    )

    tool = next(item for item in bundle.tools if item.name == "understand_project_file")
    result = tool.invoke({"path": "scan.pdf"})

    assert result["ok"] is True
    assert result["extractor_id"] == "qwen3.5-ocr"
    assert "Scanned invoice text" in result["text"]


def test_video_content_understanding_combines_shared_audio_transcript(tmp_path: Path, monkeypatch):
    _store, _project, _conversation, attachments = attachment_context(tmp_path)
    transcribed: list[tuple[str, dict[str, object] | None]] = []
    understood: list[str] = []

    def transcribe(content, filename, profile, api_key, **kwargs):
        transcribed.append((filename, profile))
        return {"ok": True, "text": "The presenter says hello.", "segments": [], "model": "asr"}

    def understand_video(**kwargs):
        understood.append(kwargs["audio_transcript"])
        return {"text": "The presenter waves.", "frame_count": 1}

    monkeypatch.setattr(attachments, "transcribe_video_audio_content", transcribe)
    monkeypatch.setattr("app.attachments.service.understand_video", understand_video)

    result = attachments.understand_video_content(
        b"video bytes", "clip.mp4", {"base_url": "https://example.test", "model": "vision", "api_key_env": "VIDEO_KEY"},
        "video-key", prompt="Describe this clip.",
    )

    assert result["ok"] is True
    assert result["text"] == "The presenter waves."
    assert transcribed[0][0] == "clip.mp4"
    assert understood == ["The presenter says hello."]
    assert result["audio_status"]["ok"] is True


def test_project_file_tool_obeys_filesystem_read_permission(tmp_path: Path):
    _store, project, _conversation, attachments = attachment_context(tmp_path)
    interrupted = create_attachment_tool_bundle(
        attachment_service=attachments,
        project=project,
        permission_policy=PermissionPolicy(filesystem_read=PermissionDecision.INTERRUPT),
    )
    denied = create_attachment_tool_bundle(
        attachment_service=attachments,
        project=project,
        permission_policy=PermissionPolicy(filesystem_read=PermissionDecision.DENY),
    )

    assert "understand_project_file" in interrupted.approval_tool_names
    assert "understand_project_file" not in {tool.name for tool in denied.tools}


def test_copy_attachment_to_workspace_obeys_write_policy_and_preserves_existing_files(tmp_path: Path, monkeypatch):
    store, project, conversation, attachments = attachment_context(tmp_path)
    monkeypatch.setattr("app.attachments.service.scan_file", lambda _path: None)
    source = tmp_path / "clip.txt"
    source.write_bytes(b"video payload")
    attachment = attachments.create_file_draft_from_path(conversation.id, source.name, source)
    folder = project.canonical_path and Path(project.canonical_path) / "media"
    folder.mkdir()

    controlled = create_attachment_tool_bundle(
        attachment_service=attachments,
        attachments=[attachment],
        project=project,
        permission_policy=PermissionPolicy(filesystem_write=PermissionDecision.INTERRUPT),
    )
    tool = next(item for item in controlled.tools if item.name == "copy_attachment_to_workspace")
    assert "copy_attachment_to_workspace" in controlled.approval_tool_names
    assert tool.invoke({"attachment_id": attachment.id, "path": "media/clip.mp4"})["ok"] is True
    assert (folder / "clip.mp4").read_bytes() == b"video payload"
    assert tool.invoke({"attachment_id": attachment.id, "path": "media/clip.mp4"})["error"]["code"] == "destination_exists"
    assert tool.invoke({"attachment_id": attachment.id, "path": "../escape.mp4"})["error"]["code"] == "invalid_destination"
    assert "copy_attachment_to_workspace" not in create_attachment_tool_bundle(
        attachment_service=attachments,
        attachments=[attachment],
        project=project,
        permission_policy=PermissionPolicy(filesystem_write=PermissionDecision.DENY),
    ).base_chat_tool_names

    store.close()


def test_search_attachments_finds_content_without_a_selected_attachment(tmp_path: Path, monkeypatch):
    store, _project, conversation, attachments = attachment_context(tmp_path)
    monkeypatch.setattr("app.attachments.service.scan_file", lambda _path: None)
    source = tmp_path / "notes.txt"
    source.write_text("project codename is Astra", encoding="utf-8")
    draft = attachments.create_file_draft_from_path(conversation.id, source.name, source)
    store.begin_run(conversation.id, "Find Astra", {"mode": "test"}, attachment_ids=(draft.id,))

    bundle = create_attachment_tool_bundle(
        attachment_service=attachments,
        attachments=store.attachments_for_conversation(conversation.id),
    )
    tool = next(item for item in bundle.tools if item.name == "search_attachments")
    result = tool.invoke({"query": "Astra"})

    assert result["matches"][0]["attachment_id"] == draft.id
    assert result["matches"][0]["name"] == "notes.txt"


def test_search_attachments_reports_scan_budget(tmp_path: Path):
    class FakeAttachmentService:
        def supports_text_extraction(self, _name: str) -> bool:
            return True

        def ensure_text_extraction(self, _attachment: object) -> str:
            return "ordinary content"

    attachments = [
        SimpleNamespace(id=str(index), original_name=f"note-{index}.txt")
        for index in range(55)
    ]
    bundle = create_attachment_tool_bundle(attachment_service=FakeAttachmentService(), attachments=attachments)
    tool = next(item for item in bundle.tools if item.name == "search_attachments")

    result = tool.invoke({"query": "missing"})

    assert result["scanned_attachments"] == 50
    assert result["truncated"] is True


def test_extraction_deadline_is_recorded_as_parse_timeout(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(extraction, "MAX_PARSE_SECONDS", 0.0)

    with pytest.raises(ValueError, match="parse_timeout"):
        extraction.extract_text_attachment("notes.txt", b"text")


def test_audio_video_attachment_is_scanned_stored_and_typed(tmp_path: Path, monkeypatch):
    store, _project, conversation, attachments = attachment_context(tmp_path)
    source = tmp_path / "voice.mp3"
    source.write_bytes(b"safe media")
    scanned: list[Path] = []
    monkeypatch.setattr("app.attachments.service.validate_audio_video", lambda path, _name: ("audio/mpeg", path.stat().st_size))
    monkeypatch.setattr("app.attachments.service.scan_file", scanned.append)

    stored = attachments.create_media_draft_from_path(conversation.id, source.name, source)

    assert scanned == [source]
    assert stored.descriptor().kind == "audio"
    assert stored.media_type == "audio/mpeg"
    assert attachments.read(stored.storage_key) == b"safe media"
    assert store.attachment(stored.id).byte_size == len(b"safe media")


def test_audio_transcription_is_persisted_and_reused(tmp_path: Path, monkeypatch):
    store, _project, conversation, attachments = attachment_context(tmp_path)
    source = tmp_path / "voice.mp3"
    source.write_bytes(b"safe media")
    monkeypatch.setattr("app.attachments.service.validate_audio_video", lambda path, _name: ("audio/mpeg", path.stat().st_size))
    monkeypatch.setattr("app.attachments.service.scan_file", lambda _path: None)
    stored = attachments.create_media_draft_from_path(conversation.id, source.name, source)
    profile = store.save_audio_transcription_profile({
        "name": "Test ASR", "base_url": "https://asr.example/v1", "model": "whisper-1",
        "api_key_env": "TEST_ASR_KEY", "is_active": True,
    })
    calls = []
    monkeypatch.setattr(
        "app.attachments.service.transcribe_audio",
        lambda **kwargs: (calls.append(kwargs) or TranscriptionResult("hello audio", [{"start": 0, "end": 1, "text": "hello audio"}], "whisper-1")),
    )
    first = attachments.ensure_audio_transcription(stored, profile, "secret")
    second = attachments.ensure_audio_transcription(stored, profile, "secret")
    assert first["ok"] is True and first["cached"] is False
    assert second["ok"] is True and second["cached"] is True
    assert second["text"] == "hello audio"
    assert len(calls) == 1
    assert calls[0]["protocol"] == "auto"


def test_audio_and_video_profiles_get_isolated_api_key_environment_names(tmp_path: Path):
    store = Store(tmp_path / "state" / "foundation.sqlite3")

    first_audio = store.save_audio_transcription_profile({
        "name": "First ASR", "base_url": "https://asr.example/v1", "model": "model-a",
        "api_key_env": "HYPERAGENT_ASR_API_KEY",
    })
    second_audio = store.save_audio_transcription_profile({
        "name": "Second ASR", "base_url": "https://asr.example/v1", "model": "model-b",
        "api_key_env": "HYPERAGENT_ASR_API_KEY",
    })
    assert first_audio["api_key_env"] != second_audio["api_key_env"]
    assert first_audio["api_key_env"].startswith("HYPERAGENT_ASR_PROFILE_")
    assert second_audio["api_key_env"].startswith("HYPERAGENT_ASR_PROFILE_")

    first_video = store.save_video_understanding_profile({
        "name": "First video", "base_url": "https://video.example/v1", "model": "video-a",
        "api_key_env": "HYPERAGENT_QIANWEN_VIDEO_API_KEY", "request_protocol": "responses",
    })
    second_video = store.save_video_understanding_profile({
        "name": "Second video", "base_url": "https://video.example/v1", "model": "video-b",
        "api_key_env": "HYPERAGENT_QIANWEN_VIDEO_API_KEY",
    })
    assert first_video["api_key_env"] != second_video["api_key_env"]
    assert first_video["api_key_env"].startswith("HYPERAGENT_VIDEO_PROFILE_")
    assert second_video["api_key_env"].startswith("HYPERAGENT_VIDEO_PROFILE_")
    assert first_video["request_protocol"] == "responses"
    assert second_video["request_protocol"] == "chat_completions"


def test_legacy_duplicate_attachment_key_names_are_split(tmp_path: Path):
    store = Store(tmp_path / "state" / "foundation.sqlite3")
    first = store.save_audio_transcription_profile({
        "name": "First ASR", "base_url": "https://asr.example/v1", "model": "model-a",
        "api_key_env": "SHARED_ASR_KEY",
    })
    second = store.save_audio_transcription_profile({
        "name": "Second ASR", "base_url": "https://asr.example/v1", "model": "model-b",
        "api_key_env": "OTHER_ASR_KEY",
    })
    store.conn.execute("UPDATE audio_transcription_profiles SET api_key_env = ? WHERE id = ?", (first["api_key_env"], second["id"]))
    store.conn.commit()

    migrations = store.normalize_audio_transcription_key_envs()
    profiles = store.audio_transcription_profiles()
    assert migrations
    assert len({profile["api_key_env"] for profile in profiles}) == 2
    assert store.audio_transcription_profile(second["id"])["api_key_env"].startswith("HYPERAGENT_ASR_PROFILE_")

    first_video = store.save_video_understanding_profile({
        "name": "First video", "base_url": "https://video.example/v1", "model": "video-a",
        "api_key_env": "SHARED_VIDEO_KEY",
    })
    second_video = store.save_video_understanding_profile({
        "name": "Second video", "base_url": "https://video.example/v1", "model": "video-b",
        "api_key_env": "OTHER_VIDEO_KEY",
    })
    store.conn.execute("UPDATE video_understanding_profiles SET api_key_env = ? WHERE id = ?", (first_video["api_key_env"], second_video["id"]))
    store.conn.commit()

    video_migrations = store.normalize_video_understanding_key_envs()
    video_profiles = store.video_understanding_profiles()
    assert video_migrations
    assert len({profile["api_key_env"] for profile in video_profiles}) == 2


def test_audio_transcription_serializes_same_attachment_and_profile(tmp_path: Path, monkeypatch):
    store, _project, conversation, attachments = attachment_context(tmp_path)
    source = tmp_path / "voice.mp3"
    source.write_bytes(b"safe media")
    monkeypatch.setattr("app.attachments.service.validate_audio_video", lambda path, _name: ("audio/mpeg", path.stat().st_size))
    monkeypatch.setattr("app.attachments.service.scan_file", lambda _path: None)
    stored = attachments.create_media_draft_from_path(conversation.id, source.name, source)
    profile = store.save_audio_transcription_profile({
        "name": "Test ASR", "base_url": "https://asr.example/v1", "model": "whisper-1",
        "api_key_env": "TEST_ASR_KEY", "is_active": True,
    })
    calls = 0
    calls_lock = threading.Lock()

    def fake_transcribe(**_kwargs):
        nonlocal calls
        with calls_lock:
            calls += 1
        time.sleep(0.05)
        return TranscriptionResult("hello audio", [], "whisper-1")

    monkeypatch.setattr("app.attachments.service.transcribe_audio", fake_transcribe)
    results: list[dict[str, object]] = []

    def run() -> None:
        results.append(attachments.ensure_audio_transcription(stored, profile, "secret"))

    workers = [threading.Thread(target=run) for _ in range(2)]
    for worker in workers:
        worker.start()
    for worker in workers:
        worker.join()

    assert calls == 1
    assert len(results) == 2
    assert all(result["ok"] is True for result in results)
    assert sum(result["cached"] is False for result in results) == 1


def test_video_audio_extraction_reports_missing_audio_stream(monkeypatch):
    class Completed:
        returncode = 1
        stdout = b""
        stderr = b"Output file does not contain any stream"

    monkeypatch.setattr("app.attachments.video.shutil.which", lambda _name: "ffmpeg")
    monkeypatch.setattr("app.attachments.video.subprocess.run", lambda *_args, **_kwargs: Completed())

    assert extract_video_audio(b"video", "silent.mp4", start_seconds=0, end_seconds=None) is None


def test_video_transcript_cache_requires_matching_time_range(tmp_path: Path, monkeypatch):
    store, _project, conversation, attachments = attachment_context(tmp_path)
    source = tmp_path / "clip.mp4"
    source.write_bytes(b"safe video")
    monkeypatch.setattr("app.attachments.service.validate_audio_video", lambda path, _name: ("video/mp4", path.stat().st_size))
    monkeypatch.setattr("app.attachments.service.scan_file", lambda _path: None)
    stored = attachments.create_media_draft_from_path(conversation.id, source.name, source)
    profile = store.save_audio_transcription_profile({
        "name": "Test ASR", "base_url": "https://asr.example/v1", "model": "whisper-1",
        "api_key_env": "TEST_ASR_KEY", "is_active": True,
    })
    monkeypatch.setattr("app.attachments.service.extract_video_audio", lambda *_args, **_kwargs: b"wav")
    monkeypatch.setattr(
        "app.attachments.service.transcribe_audio",
        lambda **_kwargs: TranscriptionResult("video words", [], "whisper-1"),
    )

    saved = attachments.ensure_video_audio_transcription(stored, profile, "secret", start_seconds=0, end_seconds=1)
    assert saved["ok"] is True
    cached = attachments.ensure_video_audio_transcription(stored, None, "", start_seconds=0, end_seconds=1)
    assert cached["cached"] is True
    different_range = attachments.ensure_video_audio_transcription(stored, None, "", start_seconds=2, end_seconds=3)
    assert different_range["ok"] is False
    assert different_range["error"]["code"] == "no_active_transcription_profile"


def test_transcription_segments_are_bounded(monkeypatch):
    class FakeResponse:
        status_code = 200

        def json(self):
            return {
                "text": "hello",
                "usage": {"prompt_tokens": 14, "completion_tokens": 2},
                "segments": [{"start": index, "end": index + 1, "text": "x" * 10_000, "ignored": "drop"} for index in range(20_000)],
                "model": "whisper-1",
            }

    monkeypatch.setattr(transcription.httpx, "post", lambda *_args, **_kwargs: FakeResponse())
    result = transcription.transcribe_audio(
        base_url="https://asr.example/v1", model="whisper-1", api_key="secret",
        filename="voice.mp3", media_type="audio/mpeg", content=b"audio",
    )

    assert len(result.segments) <= transcription.MAX_TRANSCRIPT_SEGMENTS
    assert all(len(segment.get("text", "")) <= transcription.MAX_TRANSCRIPT_SEGMENT_TEXT_CHARS + 3 for segment in result.segments)
    assert all("ignored" not in segment for segment in result.segments)
    assert result.token_usage == (14, 2)


def test_qianwen_filetrans_uses_upload_submit_poll_and_result_download(monkeypatch):
    assert _qianwen_api_root("https://maas.qianwenaiapi.com") == "https://maas.qianwenaiapi.com/api/v1"
    assert _qianwen_api_root("https://maas.qianwenaiapi.com/compatible-mode/v1") == "https://maas.qianwenaiapi.com/api/v1"
    assert _qianwen_api_root("https://cn-beijing.maas.qianwenaiapi.com/compatible-mode/v1") == "https://cn-beijing.maas.qianwenaiapi.com/api/v1"

    class FakeResponse:
        def __init__(self, status_code: int, payload=None):
            self.status_code = status_code
            self._payload = payload

        def json(self):
            return self._payload

    calls = []
    responses = iter([
        FakeResponse(200, {"data": {
            "upload_dir": "dashscope-instant/test",
            "oss_access_key_id": "oss-key",
            "signature": "signature",
            "policy": "policy",
            "x_oss_object_acl": "private",
            "x_oss_forbid_overwrite": "true",
            "upload_host": "https://oss.example/upload",
        }}),
        FakeResponse(200),
        FakeResponse(200, {"output": {"task_id": "task-1"}}),
        FakeResponse(200, {"output": {"task_status": "RUNNING"}}),
        FakeResponse(200, {"output": {"task_status": "SUCCEEDED", "results": [{
            "subtask_status": "SUCCEEDED",
            "transcription_url": "https://result.example/transcript.json",
        }]}}),
        FakeResponse(200, {"transcripts": [{
            "text": "你好，HyperAgent。",
            "sentences": [{"begin_time": 0, "end_time": 1000, "text": "你好，HyperAgent。"}],
        }]}),
    ])

    def fake_get(url, **kwargs):
        calls.append(("GET", url, kwargs))
        return next(responses)

    def fake_post(url, **kwargs):
        calls.append(("POST", url, kwargs))
        return next(responses)

    monkeypatch.setattr(transcription.httpx, "get", fake_get)
    monkeypatch.setattr(transcription.httpx, "post", fake_post)
    monkeypatch.setattr(transcription, "QIANWEN_POLL_INTERVAL_SECONDS", 0)

    result = transcription.transcribe_audio(
        base_url="https://maas.qianwenaiapi.com",
        model="qwen-audio-3.1-asr-flash-filetrans",
        api_key="secret",
        filename="voice.mp3",
        media_type="audio/mpeg",
        content=b"audio",
        language="zh",
    )

    assert result.text == "你好，HyperAgent。"
    assert result.segments[0]["text"] == "你好，HyperAgent。"
    assert result.token_usage is None
    assert calls[0][0:2] == ("GET", "https://maas.qianwenaiapi.com/api/v1/uploads")
    upload = calls[1]
    assert upload[0:2] == ("POST", "https://oss.example/upload")
    assert upload[2]["data"]["key"] == "dashscope-instant/test/voice.mp3"
    submit = calls[2]
    assert submit[0:2] == ("POST", "https://maas.qianwenaiapi.com/api/v1/services/audio/asr/transcription")
    assert submit[2]["json"]["input"]["file_urls"] == ["oss://dashscope-instant/test/voice.mp3"]
    assert submit[2]["json"]["parameters"] == {"channel_id": [0], "language_hints": ["zh"]}
    assert submit[2]["headers"]["X-DashScope-Async"] == "enable"


def test_explicit_openai_protocol_overrides_qianwen_auto_detection(monkeypatch):
    class FakeResponse:
        status_code = 200

        def json(self):
            return {"text": "explicit openai", "segments": [], "model": "test-model"}

    calls = []
    monkeypatch.setattr(
        transcription.httpx,
        "post",
        lambda url, **kwargs: (calls.append((url, kwargs)) or FakeResponse()),
    )
    result = transcription.transcribe_audio(
        base_url="https://maas.qianwenaiapi.com",
        model="qwen-audio-3.1-asr-flash-filetrans",
        api_key="secret",
        filename="voice.mp3",
        media_type="audio/mpeg",
        content=b"audio",
        protocol="openai_compatible",
    )
    assert result.text == "explicit openai"
    assert calls[0][0] == "https://maas.qianwenaiapi.com/audio/transcriptions"


def test_file_attachment_rejects_invalid_text_before_scan(tmp_path: Path, monkeypatch):
    _store, _project, conversation, attachments = attachment_context(tmp_path)
    source = tmp_path / "invalid.txt"
    source.write_bytes(b"\xff\x00")
    scanned: list[Path] = []
    monkeypatch.setattr("app.attachments.service.scan_file", scanned.append)

    with pytest.raises(ValueError, match="valid UTF-8"):
        attachments.create_file_draft_from_path(conversation.id, "invalid.txt", source)
    assert not scanned


def test_attachment_service_keeps_scanner_unavailable_fail_closed_by_default(tmp_path: Path, monkeypatch):
    _store, _project, conversation, attachments = attachment_context(tmp_path)
    source = tmp_path / "notes.txt"
    source.write_text("safe", encoding="utf-8")
    monkeypatch.setattr(
        "app.attachments.service.scan_file",
        lambda _path: (_ for _ in ()).throw(ValueError("scanner unavailable")),
    )

    with pytest.raises(ValueError, match="scanner unavailable"):
        attachments.create_file_draft_from_path(conversation.id, source.name, source)


def test_packaged_clamav_scanner_uses_bundled_database(tmp_path: Path, monkeypatch):
    from types import SimpleNamespace

    from app.attachments import file_validation

    resource_root = tmp_path / "clamav"
    (resource_root / "bin").mkdir(parents=True)
    (resource_root / "db").mkdir()
    certs_dir = resource_root / "etc" / "certs"
    certs_dir.mkdir(parents=True)
    (certs_dir / "clamav.crt").write_text("certificate", encoding="utf-8")
    (resource_root / "bin" / "clamscan").write_bytes(b"binary")
    (resource_root / "db" / "main.cvd").write_bytes(b"database")
    source = tmp_path / "notes.txt"
    source.write_text("safe", encoding="utf-8")
    calls: list[list[str]] = []
    monkeypatch.setattr(file_validation, "os", SimpleNamespace(name="posix", environ=file_validation.os.environ))
    monkeypatch.setenv("HYPERAGENT_CLAMAV_DIR", str(resource_root))
    monkeypatch.delenv("HYPERAGENT_CLAMAV_DB_DIR", raising=False)
    monkeypatch.delenv("CVD_CERTS_DIR", raising=False)
    run_envs: list[dict[str, str] | None] = []

    def fake_run(command, **kwargs):
        calls.append(command)
        run_envs.append(kwargs.get("env"))
        return type("Result", (), {"returncode": 0})()

    monkeypatch.setattr(file_validation.subprocess, "run", fake_run)

    file_validation.scan_file(source)

    assert calls == [[str(resource_root / "bin" / "clamscan"), "--no-summary", f"--database={resource_root / 'db'}", str(source)]]
    assert run_envs[0] is None
    assert file_validation.os.environ["CVD_CERTS_DIR"] == str(resource_root / "etc" / "certs")


def test_packaged_clamav_database_update_uses_bundled_certificates(tmp_path: Path, monkeypatch):
    from app.attachments import file_validation

    resource_root = tmp_path / "clamav"
    (resource_root / "bin").mkdir(parents=True)
    (resource_root / "db").mkdir()
    certs_dir = resource_root / "etc" / "certs"
    certs_dir.mkdir(parents=True)
    (certs_dir / "clamav.crt").write_text("certificate", encoding="utf-8")
    (resource_root / "bin" / "freshclam").write_bytes(b"binary")
    (resource_root / "db" / "main.cvd").write_bytes(b"database")
    database_dir = tmp_path / "runtime-clamav-db"
    calls: list[list[str]] = []
    run_envs: list[dict[str, str] | None] = []
    monkeypatch.setenv(file_validation.CLAMAV_DIR_ENV, str(resource_root))
    monkeypatch.setenv(file_validation.CLAMAV_DB_DIR_ENV, str(database_dir))
    monkeypatch.setattr(
        file_validation.subprocess,
        "run",
        lambda command, **kwargs: (
            calls.append(command),
            run_envs.append(kwargs.get("env")),
            SimpleNamespace(returncode=0, stderr=""),
        )[-1],
    )

    assert file_validation.update_clamav_database()

    config = database_dir / "freshclam.conf"
    assert f"CVDCertsDirectory {resource_root / 'etc' / 'certs'}" in config.read_text(encoding="utf-8")
    assert calls[0][-1] == f"--cvdcertsdir={resource_root / 'etc' / 'certs'}"
    assert run_envs[0]["CVD_CERTS_DIR"] == str(resource_root / "etc" / "certs")


def test_file_attachment_rejects_extension_content_mismatch(tmp_path: Path):
    from app.attachments.file_validation import InvalidFile, validate_file

    source = tmp_path / "report.pdf"
    source.write_bytes(b"not a PDF")
    with pytest.raises(InvalidFile, match="does not match a PDF"):
        validate_file(source, source.name)


def test_file_attachment_rejects_pdf_without_trailer(tmp_path: Path):
    from app.attachments.file_validation import InvalidFile, validate_file

    source = tmp_path / "incomplete.pdf"
    source.write_bytes(b"%PDF-1.7\nmissing trailer")
    with pytest.raises(InvalidFile, match="trailer is missing"):
        validate_file(source, source.name)


def test_file_attachment_accepts_a_well_formed_docx_package(tmp_path: Path):
    from zipfile import ZipFile
    from app.attachments.file_validation import validate_file

    source = tmp_path / "report.docx"
    with ZipFile(source, "w") as archive:
        archive.writestr(
            "[Content_Types].xml",
            '<Types><Override PartName="/word/document.xml" ContentType='
            '"application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>',
        )
        archive.writestr("word/document.xml", "<document>text</document>")

    media_type, byte_size = validate_file(source, source.name)
    assert media_type == "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    assert byte_size == source.stat().st_size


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

    from unittest.mock import Mock
    first_session = Mock()
    runtime.browser_sessions.sessions[conversation.id] = first_session
    asyncio.run(runtime.delete_conversation(conversation.id))
    first_session.close.assert_called_once_with()
    assert not first_path.exists()

    conversation = store.create_conversation(project.id)
    second = attachments.create_image_draft(conversation.id, "second.png", png_bytes())
    second_path = attachments.storage.path_for(second.storage_key)
    second_session = Mock()
    runtime.browser_sessions.sessions[conversation.id] = second_session
    asyncio.run(runtime.delete_project(project.id))
    second_session.close.assert_called_once_with()

    assert not second_path.exists()
    with pytest.raises(KeyError):
        store.project(project.id)


@pytest.mark.parametrize("returncode", [0, 1])
def test_windows_attachment_scan_hides_console_and_keeps_rejections(tmp_path, monkeypatch, returncode):
    from types import SimpleNamespace
    from app.attachments import file_validation

    defender = tmp_path / "Windows Defender" / "MpCmdRun.exe"
    defender.parent.mkdir()
    defender.write_bytes(b"scanner")
    source = tmp_path / "voice.m4a"
    source.write_bytes(b"audio")
    monkeypatch.setattr(file_validation, "os", SimpleNamespace(name="nt", environ={"ProgramFiles": str(tmp_path)}))
    monkeypatch.setattr(file_validation.subprocess, "CREATE_NO_WINDOW", 0x08000000, raising=False)
    calls = []
    def run(command, **kwargs):
        calls.append((command, kwargs))
        return SimpleNamespace(returncode=returncode)
    monkeypatch.setattr(file_validation.subprocess, "run", run)
    if returncode:
        with pytest.raises(file_validation.InvalidFile, match="rejected"):
            file_validation.scan_file(source)
    else:
        file_validation.scan_file(source)
    assert calls[0][0][0] == str(defender)
    assert calls[0][1]["creationflags"] == 0x08000000
