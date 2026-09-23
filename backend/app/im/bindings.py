"""Ephemeral endpoint binding and setup-wizard state."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta

from .contracts import ImBinding, ImBindingSnapshot, ImEndpoint
from .status import ImStatusHub


def _now() -> datetime:
    return datetime.now(UTC)


class BindingRegistry:
    """Maintains the one-endpoint-to-one-Conversation association in memory."""

    def __init__(self, status_hub: ImStatusHub) -> None:
        self._status_hub = status_hub
        self._lock = asyncio.Lock()
        self._by_endpoint: dict[str, ImBinding] = {}
        self._by_conversation: dict[str, set[str]] = {}
        self._generations: dict[str, int] = {}
        self._conversation_revisions: dict[str, int] = {}

    async def bind(self, endpoint: ImEndpoint, conversation_id: str) -> ImBinding:
        """Bind an endpoint, atomically moving it away from any prior Conversation."""

        changed_conversations: set[str] = set()
        async with self._lock:
            existing = self._by_endpoint.get(endpoint.key)
            if existing and existing.conversation_id == conversation_id:
                return existing

            if existing:
                previous_conversation_id = existing.conversation_id
                self._by_conversation[previous_conversation_id].discard(endpoint.key)
                if not self._by_conversation[previous_conversation_id]:
                    del self._by_conversation[previous_conversation_id]
                changed_conversations.add(previous_conversation_id)

            generation = self._generations.get(endpoint.key, 0) + 1
            self._generations[endpoint.key] = generation
            binding = ImBinding(
                endpoint=endpoint,
                conversation_id=conversation_id,
                generation=generation,
                state="joining",
                bound_at=_now(),
            )
            self._by_endpoint[endpoint.key] = binding
            self._by_conversation.setdefault(conversation_id, set()).add(endpoint.key)
            changed_conversations.add(conversation_id)

        for changed_conversation_id in sorted(changed_conversations):
            await self._publish_snapshot(changed_conversation_id)
        return binding

    async def activate(self, endpoint_key: str, generation: int) -> bool:
        """Mark a joining binding active only when its generation remains current."""

        conversation_id: str | None = None
        async with self._lock:
            current = self._by_endpoint.get(endpoint_key)
            if current is None:
                return False
            binding = current
            conversation_id = binding.conversation_id
            if binding.generation != generation or binding.state != "joining":
                return False
            self._by_endpoint[endpoint_key] = binding.model_copy(update={"state": "active"})
        await self._publish_snapshot(conversation_id)
        return True

    async def unbind(self, endpoint_key: str, generation: int | None = None) -> bool:
        """Remove a binding, optionally only when a caller holds its current generation."""

        conversation_id: str | None = None
        async with self._lock:
            current = self._by_endpoint.get(endpoint_key)
            if current is None:
                return False
            binding = current
            conversation_id = binding.conversation_id
            if generation is not None and binding.generation != generation:
                return False
            del self._by_endpoint[endpoint_key]
            self._by_conversation[conversation_id].discard(endpoint_key)
            if not self._by_conversation[conversation_id]:
                del self._by_conversation[conversation_id]
            self._generations[endpoint_key] = binding.generation + 1
        await self._publish_snapshot(conversation_id)
        return True

    async def snapshot(self, conversation_id: str) -> ImBindingSnapshot:
        async with self._lock:
            bindings = [
                self._by_endpoint[endpoint_key]
                for endpoint_key in self._by_conversation.get(conversation_id, set())
            ]
            revision = self._conversation_revisions.get(conversation_id, 0)
        bindings.sort(key=lambda item: (item.endpoint.provider, item.endpoint.channel_id, item.endpoint.subject_type, item.endpoint.subject_id))
        return ImBindingSnapshot(conversation_id=conversation_id, revision=revision, bindings=bindings)

    async def _publish_snapshot(self, conversation_id: str) -> None:
        async with self._lock:
            self._conversation_revisions[conversation_id] = self._conversation_revisions.get(conversation_id, 0) + 1
            bindings = [
                self._by_endpoint[endpoint_key]
                for endpoint_key in self._by_conversation.get(conversation_id, set())
            ]
            bindings.sort(key=lambda item: (item.endpoint.provider, item.endpoint.channel_id, item.endpoint.subject_type, item.endpoint.subject_id))
            snapshot = ImBindingSnapshot(
                conversation_id=conversation_id,
                revision=self._conversation_revisions[conversation_id],
                bindings=bindings,
            )
            await self._status_hub.publish_bindings_changed(snapshot)

    async def clear(self) -> None:
        """Clear process-local state without emitting stale reset events during startup."""

        async with self._lock:
            self._by_endpoint.clear()
            self._by_conversation.clear()
            self._generations.clear()
            self._conversation_revisions.clear()


class BindingWizardRegistry:
    """Tracks short-lived setup state without persisting endpoint choices."""

    def __init__(self) -> None:
        self._states: dict[str, tuple[ImEndpoint, datetime]] = {}

    def begin(self, endpoint: ImEndpoint, ttl: timedelta = timedelta(minutes=15)) -> datetime:
        if ttl <= timedelta():
            raise ValueError("Binding wizard TTL must be positive")
        expires_at = _now() + ttl
        self._states[endpoint.key] = (endpoint, expires_at)
        return expires_at

    def get(self, endpoint_key: str) -> ImEndpoint | None:
        state = self._states.get(endpoint_key)
        if state is None:
            return None
        endpoint, expires_at = state
        if expires_at <= _now():
            del self._states[endpoint_key]
            return None
        return endpoint

    def discard(self, endpoint_key: str) -> None:
        self._states.pop(endpoint_key, None)
