from __future__ import annotations

from dataclasses import dataclass
from collections.abc import Iterable, Iterator
from datetime import datetime

from ..models import MessageAttachment


class RunAttachments:
    """Share only attachments delivered to this run with its tools and model."""

    def __init__(self, initial: Iterable[StoredAttachment]):
        self.indexed = {item.id: item for item in initial}

    def __iter__(self) -> Iterator[StoredAttachment]:
        return iter(tuple(self.indexed.values()))

    def __len__(self) -> int:
        return len(self.indexed)


@dataclass(frozen=True)
class StoredAttachment:
    id: str
    conversation_id: str
    message_id: str | None
    original_name: str
    media_type: str
    byte_size: int
    width: int | None
    height: int | None
    sha256: str
    storage_key: str
    created_at: datetime

    def descriptor(self) -> MessageAttachment:
        return MessageAttachment(
            id=self.id,
            original_name=self.original_name,
            media_type=self.media_type,
            byte_size=self.byte_size,
            kind=("image" if self.media_type.startswith("image/") else
                  "audio" if self.media_type.startswith("audio/") else
                  "video" if self.media_type.startswith("video/") else "file"),
            width=self.width if self.media_type.startswith("image/") else None,
            height=self.height if self.media_type.startswith("image/") else None,
            created_at=self.created_at,
        )
