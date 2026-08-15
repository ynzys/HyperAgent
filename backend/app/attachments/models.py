from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from ..models import MessageAttachment


@dataclass(frozen=True)
class StoredAttachment:
    id: str
    conversation_id: str
    message_id: str | None
    original_name: str
    media_type: str
    byte_size: int
    width: int
    height: int
    sha256: str
    storage_key: str
    created_at: datetime

    def descriptor(self) -> MessageAttachment:
        return MessageAttachment(
            id=self.id,
            original_name=self.original_name,
            media_type=self.media_type,
            byte_size=self.byte_size,
            width=self.width,
            height=self.height,
            created_at=self.created_at,
        )
