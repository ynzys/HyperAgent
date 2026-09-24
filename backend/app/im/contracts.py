"""Stable, platform-neutral contracts for the IM application boundary."""

from __future__ import annotations

import json
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

ImProvider = Literal["feishu", "dingtalk", "wecom"]
ImSubjectType = Literal["direct", "group"]
ImBindingState = Literal["joining", "active"]


class ImEndpoint(BaseModel):
    """One bot/channel and private-chat or group-chat destination."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    provider: ImProvider
    channel_id: str = Field(min_length=1, max_length=256)
    channel_name: str | None = Field(default=None, max_length=120)
    subject_type: ImSubjectType
    subject_id: str = Field(min_length=1, max_length=512)
    display_name: str | None = Field(default=None, max_length=256)

    @property
    def key(self) -> str:
        """Return an unambiguous stable identity that excludes mutable display text."""

        return json.dumps(
            [self.provider, self.channel_id, self.subject_type, self.subject_id],
            ensure_ascii=True,
            separators=(",", ":"),
        )


class ImBinding(BaseModel):
    """An active in-memory association between an endpoint and one Conversation."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    endpoint: ImEndpoint
    conversation_id: str = Field(min_length=1)
    generation: int = Field(ge=1)
    state: ImBindingState
    bound_at: datetime


class ImBindingSnapshot(BaseModel):
    """The complete current binding view for one Conversation."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    conversation_id: str = Field(min_length=1)
    revision: int = Field(default=0, ge=0)
    bindings: list[ImBinding] = Field(default_factory=list)


class ImStatusEvent(BaseModel):
    """A reconnect-safe notification carrying the current binding snapshot."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    sequence: int = Field(ge=1)
    instance_id: str = Field(min_length=1)
    kind: Literal["im.bindings.changed"] = "im.bindings.changed"
    conversation_id: str = Field(min_length=1)
    snapshot: ImBindingSnapshot
