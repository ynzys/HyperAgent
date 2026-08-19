from __future__ import annotations

import hashlib
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import Lock
from uuid import uuid4

from .image_validation import normalize_image
from .models import StoredAttachment
from .storage import AttachmentStorage
from ..store import Store


_DRAFT_CLEANUP_INTERVAL_SECONDS = 60 * 60


class AttachmentService:
    """Attachment lifecycle orchestration, kept separate from the agent runtime."""

    def __init__(self, store: Store, runtime_dir: Path) -> None:
        self.store = store
        self.storage = AttachmentStorage(runtime_dir / "message-attachments")
        self._draft_cleanup_lock = Lock()
        self._last_draft_cleanup = float("-inf")
        self.cleanup_drafts_if_due()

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

    def delete_draft(self, attachment_id: str, conversation_id: str) -> None:
        stored = self.store.delete_draft_attachment(attachment_id, conversation_id)
        self.storage.delete(stored.storage_key)

    def read(self, storage_key: str) -> bytes:
        return self.storage.read(storage_key)

    def remove_conversation_files(self, conversation_id: str) -> None:
        for storage_key in self.store.attachment_storage_keys_for_conversation(conversation_id):
            self.storage.delete(storage_key)

    def remove_project_files(self, project_id: str) -> None:
        for storage_key in self.store.attachment_storage_keys_for_project(project_id):
            self.storage.delete(storage_key)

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
        self.store.delete_attachments([attachment.id for attachment in expired])
        return len(expired)
