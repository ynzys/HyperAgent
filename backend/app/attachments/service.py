from __future__ import annotations

import hashlib
import json
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import Lock
from uuid import uuid4

from .image_validation import normalize_image
from .file_validation import (
    MAX_CONVERSATION_ATTACHMENT_BYTES,
    MAX_GLOBAL_ATTACHMENT_BYTES,
    InvalidFile,
    scan_file,
    validate_file,
)
from .audio_video_validation import validate_audio_video
from .models import StoredAttachment
from .extraction import DEFAULT_EXTRACTOR_REGISTRY, EXTRACTOR_ID, EXTRACTOR_VERSION
from .storage import AttachmentStorage
from .vision import attachment_ids_in_content
from ..store import Store


_DRAFT_CLEANUP_INTERVAL_SECONDS = 60 * 60
# Keep deterministic text injection small enough to leave room for history,
# system instructions and tool definitions. Larger files remain available via
# the attachment tools.
MAX_RUN_ATTACHMENT_CONTEXT_CHARS = 32 * 1024
# Only unambiguous references may select an attachment from a previous Run.
# Generic words such as "内容" or "这个" are deliberately excluded because
# they occur in ordinary questions that are unrelated to an uploaded file.
_ATTACHMENT_FOLLOWUP_CUES = (
    "刚才的附件", "上一个附件", "上份附件", "这个文件", "该文件", "此文件", "这份文件",
    "刚才那个文件", "刚才的文件", "这个文档", "该文档", "此文档", "这份文档",
    "刚才那个文档", "刚才的文档", "上述文件", "上述文档", "上一个文件", "上一个文档",
)


class AttachmentService:
    """Attachment lifecycle orchestration, kept separate from the agent runtime."""

    def __init__(self, store: Store, runtime_dir: Path) -> None:
        self.store = store
        self.storage = AttachmentStorage(runtime_dir / "message-attachments")
        self.extraction_storage = AttachmentStorage(runtime_dir / "message-extractions")
        self._draft_cleanup_lock = Lock()
        self._last_draft_cleanup = float("-inf")
        self._cleanup_orphan_uploads()
        self.cleanup_drafts_if_due()

    def _cleanup_orphan_uploads(self) -> None:
        cutoff = time.time() - 24 * 60 * 60
        for candidate in self.storage.root.glob(".incoming-*.upload"):
            try:
                if candidate.stat().st_mtime < cutoff:
                    candidate.unlink(missing_ok=True)
            except OSError:
                continue

    def create_image_draft(self, conversation_id: str, original_name: str, content: bytes) -> StoredAttachment:
        self.cleanup_drafts_if_due()
        self.store.conversation_summary(conversation_id)
        image = normalize_image(content)
        attachment_id = str(uuid4())
        storage_key = self.storage.write(attachment_id, image.extension, image.content)
        try:
            return self.store.create_attachment(
                attachment_id=attachment_id,
                conversation_id=conversation_id,
                original_name=(original_name or f"image{image.extension}").strip()[:255],
                media_type=image.media_type,
                byte_size=len(image.content),
                width=image.width,
                height=image.height,
                sha256=hashlib.sha256(image.content).hexdigest(),
                storage_key=storage_key,
            )
        except Exception:
            self.storage.delete(storage_key)
            raise

    def snapshot_project_image(self, conversation_id: str, project_id: str, source: Path) -> StoredAttachment:
        conversation = self.store.conversation_summary(conversation_id)
        if conversation.project_id != project_id:
            raise ValueError("The selected image must belong to this conversation's project")
        return self.create_image_draft(conversation_id, source.name, source.read_bytes())

    def create_file_draft_from_path(self, conversation_id: str, original_name: str, source: Path) -> StoredAttachment:
        self.cleanup_drafts_if_due()
        self.store.conversation_summary(conversation_id)
        safe_name = Path(original_name.replace("\\", "/")).name.strip()[:255]
        if not safe_name:
            raise InvalidFile("The file name is empty")
        media_type, byte_size = validate_file(source, safe_name)
        scan_file(source)
        if self.store.attachment_bytes_for_conversation(conversation_id) + byte_size > MAX_CONVERSATION_ATTACHMENT_BYTES:
            raise InvalidFile("This conversation has reached its 2 GiB attachment limit")
        if self.store.total_attachment_bytes() + byte_size > MAX_GLOBAL_ATTACHMENT_BYTES:
            raise InvalidFile("HydroAgent storage has reached its 10 GiB attachment limit")
        attachment_id = str(uuid4())
        extension = Path(safe_name).suffix.lower()
        storage_key = self.storage.write_file(attachment_id, extension, source)
        try:
            return self.store.create_attachment(
                attachment_id=attachment_id,
                conversation_id=conversation_id,
                original_name=safe_name,
                media_type=media_type,
                byte_size=byte_size,
                width=0,
                height=0,
                sha256=self._sha256_file(source),
                storage_key=storage_key,
            )
        except Exception:
            self.storage.delete(storage_key)
            raise

    def create_media_draft_from_path(self, conversation_id: str, original_name: str, source: Path) -> StoredAttachment:
        """Validate and store one bounded, scanned audio or video draft."""
        self.cleanup_drafts_if_due()
        self.store.conversation_summary(conversation_id)
        safe_name = Path(original_name.replace("\\", "/")).name.strip()[:255]
        if not safe_name:
            raise InvalidFile("The file name is empty")
        media_type, byte_size = validate_audio_video(source, safe_name)
        scan_file(source)
        if self.store.attachment_bytes_for_conversation(conversation_id) + byte_size > MAX_CONVERSATION_ATTACHMENT_BYTES:
            raise InvalidFile("This conversation has reached its 2 GiB attachment limit")
        if self.store.total_attachment_bytes() + byte_size > MAX_GLOBAL_ATTACHMENT_BYTES:
            raise InvalidFile("HydroAgent storage has reached its 10 GiB attachment limit")
        attachment_id = str(uuid4())
        extension = Path(safe_name).suffix.lower()
        storage_key = self.storage.write_file(attachment_id, extension, source)
        try:
            return self.store.create_attachment(
                attachment_id=attachment_id, conversation_id=conversation_id,
                original_name=safe_name, media_type=media_type, byte_size=byte_size,
                width=0, height=0, sha256=self._sha256_file(source), storage_key=storage_key,
            )
        except Exception:
            self.storage.delete(storage_key)
            raise

    @staticmethod
    def _sha256_file(path: Path) -> str:
        digest = hashlib.sha256()
        with path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(chunk)
        return digest.hexdigest()

    def delete_draft(self, attachment_id: str, conversation_id: str) -> None:
        extraction_keys = [
            key for key in self.store.attachment_extraction_storage_keys_for_conversation(conversation_id)
            if key.startswith(f"{attachment_id}/")
        ]
        stored = self.store.delete_draft_attachment(attachment_id, conversation_id)
        self.storage.delete(stored.storage_key)
        for key in extraction_keys:
            self.extraction_storage.delete(key)

    def read(self, storage_key: str) -> bytes:
        return self.storage.read(storage_key)

    def supports_text_extraction(self, original_name: str) -> bool:
        return DEFAULT_EXTRACTOR_REGISTRY.supports(original_name)

    def ensure_text_extraction(self, attachment: StoredAttachment) -> str | None:
        """Return a bounded deterministic extraction, reusing the persisted result."""

        if attachment.media_type.startswith(("image/", "audio/", "video/")):
            return None
        if not DEFAULT_EXTRACTOR_REGISTRY.supports(attachment.original_name):
            return None
        existing = self.store.attachment_extraction(
            attachment.id, "text", attachment.sha256, EXTRACTOR_VERSION
        )
        if existing is not None and existing["status"] == "succeeded" and existing["result_storage_key"]:
            try:
                payload = json.loads(self.extraction_storage.read(existing["result_storage_key"]))
                return payload.get("text") if isinstance(payload, dict) else None
            except (OSError, ValueError, TypeError):
                pass

        timestamp = datetime.now(UTC).isoformat()
        base = {
            "id": existing["id"] if existing else str(uuid4()),
            "attachment_id": attachment.id,
            "conversation_id": attachment.conversation_id,
            "extract_kind": "text",
            "status": "running",
            "input_sha256": attachment.sha256,
            "extractor_id": EXTRACTOR_ID,
            "extractor_version": EXTRACTOR_VERSION,
            "result_storage_key": None,
            "summary": None,
            "item_count": 0,
            "byte_size": 0,
            "error_code": None,
            "error_message": None,
            "attempt_count": int(existing["attempt_count"] or 0) + 1 if existing else 1,
            "queued_at": existing["queued_at"] if existing else timestamp,
            "started_at": timestamp,
            "finished_at": None,
            "created_at": existing["created_at"] if existing else timestamp,
            "updated_at": timestamp,
        }
        self.store.save_attachment_extraction(base)
        try:
            result = DEFAULT_EXTRACTOR_REGISTRY.extract(attachment.original_name, self.read(attachment.storage_key))
            storage_key = f"{attachment.id}/text/{EXTRACTOR_VERSION}/result.json"
            payload = json.dumps(
                {"text": result.text, "item_count": result.item_count, "source_sha256": attachment.sha256},
                ensure_ascii=False,
            ).encode("utf-8")
            self.extraction_storage.write_key(storage_key, payload)
            base.update(
                status="succeeded", result_storage_key=storage_key, summary=result.text[:1000],
                item_count=result.item_count, byte_size=len(payload), finished_at=datetime.now(UTC).isoformat(),
                updated_at=datetime.now(UTC).isoformat(), error_code=None, error_message=None,
            )
            self.store.save_attachment_extraction(base)
            return result.text
        except ValueError as exc:
            base.update(
                status="failed", error_code=str(exc), error_message=str(exc),
                finished_at=datetime.now(UTC).isoformat(), updated_at=datetime.now(UTC).isoformat(),
            )
            self.store.save_attachment_extraction(base)
            return None
        except Exception as exc:
            base.update(
                status="failed", error_code="result_storage_failed", error_message=type(exc).__name__,
                finished_at=datetime.now(UTC).isoformat(), updated_at=datetime.now(UTC).isoformat(),
            )
            self.store.save_attachment_extraction(base)
            return None

    def text_context_for_run(self, prompt: str, attachments: tuple[StoredAttachment, ...]) -> dict[str, str]:
        """Prepare only the referenced text attachments under a Run-wide bound."""

        referenced_ids = set(attachment_ids_in_content(prompt))
        if not referenced_ids:
            prompt_key = prompt.casefold()
            name_matches = {
                attachment.id
                for attachment in attachments
                if DEFAULT_EXTRACTOR_REGISTRY.supports(attachment.original_name)
                and (
                    attachment.original_name.casefold() in prompt_key
                    or Path(attachment.original_name).stem.casefold() in prompt_key
                )
            }
            if name_matches:
                referenced_ids.update(name_matches)
            elif any(cue in prompt_key for cue in _ATTACHMENT_FOLLOWUP_CUES):
                text_attachments = [
                    attachment for attachment in attachments
                    if DEFAULT_EXTRACTOR_REGISTRY.supports(attachment.original_name)
                ]
                # A fallback is safe only when there is one possible text
                # attachment. With several files, an implicit choice could
                # inject the wrong document into the current Run.
                if len(text_attachments) == 1:
                    referenced_ids.add(text_attachments[0].id)
        remaining = MAX_RUN_ATTACHMENT_CONTEXT_CHARS
        context: dict[str, str] = {}
        for attachment in attachments:
            if attachment.id not in referenced_ids or remaining <= 0:
                continue
            extracted = self.ensure_text_extraction(attachment)
            if extracted is None:
                continue
            if attachment.original_name.lower().endswith((".pdf", ".docx", ".xlsx", ".pptx")):
                preview_limit = min(12_000, remaining)
                context[attachment.id] = (
                    extracted[:preview_limit].rstrip()
                    + "\n[仅提供文档开头预览；需要其他页、工作表或段落时，请使用附件工具按范围读取或搜索。]"
                )
                remaining -= len(context[attachment.id])
                continue
            if len(extracted) > remaining:
                context[attachment.id] = extracted[:remaining].rstrip() + "\n[当前 Run 附件上下文达到上限，后续内容已省略]"
                remaining = 0
            else:
                context[attachment.id] = extracted
                remaining -= len(extracted)
        return context

    def remove_conversation_files(self, conversation_id: str) -> None:
        for storage_key in self.store.attachment_storage_keys_for_conversation(conversation_id):
            self.storage.delete(storage_key)
        for storage_key in self.store.attachment_extraction_storage_keys_for_conversation(conversation_id):
            self.extraction_storage.delete(storage_key)

    def remove_project_files(self, project_id: str) -> None:
        for storage_key in self.store.attachment_storage_keys_for_project(project_id):
            self.storage.delete(storage_key)
        for storage_key in self.store.attachment_extraction_storage_keys_for_project(project_id):
            self.extraction_storage.delete(storage_key)

    def cleanup_drafts(self, max_age: timedelta = timedelta(days=1)) -> int:
        with self._draft_cleanup_lock:
            return self._cleanup_drafts(max_age)

    def cleanup_drafts_if_due(
        self,
        max_age: timedelta = timedelta(days=1),
        *,
        interval_seconds: int = _DRAFT_CLEANUP_INTERVAL_SECONDS,
    ) -> int:
        """Clean expired drafts at startup and at most once per Runtime interval."""

        with self._draft_cleanup_lock:
            now = time.monotonic()
            if now - self._last_draft_cleanup < interval_seconds:
                return 0
            count = self._cleanup_drafts(max_age)
            self._last_draft_cleanup = now
            return count

    def _cleanup_drafts(self, max_age: timedelta) -> int:
        cutoff = datetime.now(UTC) - max_age
        expired = self.store.expired_draft_attachments(cutoff)
        for attachment in expired:
            self.storage.delete(attachment.storage_key)
            for key in self.store.attachment_extraction_storage_keys_for_conversation(attachment.conversation_id):
                if key.startswith(f"{attachment.id}/"):
                    self.extraction_storage.delete(key)
        self.store.delete_attachments([attachment.id for attachment in expired])
        return len(expired)
