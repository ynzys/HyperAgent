"""Ephemeral endpoint binding and setup-wizard state."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta

from .contracts import ImBinding, ImBindingSnapshot, ImEndpoint
from .status import ImStatusHub


def _now() -> datetime:
    return datetime.now(UTC)


class KeyedAsyncLockPool:
    """Serialize work per key without retaining locks after the last user."""

    def __init__(self) -> None:
        self._entries: dict[str, tuple[asyncio.Lock, int]] = {}

    @asynccontextmanager
    async def hold(self, key: str) -> AsyncIterator[None]:
        entry = self._entries.get(key)
        lock = entry[0] if entry is not None else asyncio.Lock()
        users = entry[1] if entry is not None else 0
        self._entries[key] = (lock, users + 1)
        try:
            async with lock:
                yield
        finally:
            current = self._entries.get(key)
            if current is None or current[0] is not lock:
                return
            remaining = current[1] - 1
            if remaining:
                self._entries[key] = (lock, remaining)
            else:
                self._entries.pop(key, None)

    def __len__(self) -> int:
        return len(self._entries)


class BindingRegistry:
    """Maintains the one-endpoint-to-one-Conversation association in memory."""

    def __init__(
        self,
        status_hub: ImStatusHub,
        on_change: Callable[[], Awaitable[None]] | None = None,
        on_unbind: Callable[[str, int], Awaitable[None]] | None = None,
    ) -> None:
        self._status_hub = status_hub
        self._on_change = on_change
        self._on_unbind = on_unbind
        self._lock = asyncio.Lock()
        self._by_endpoint: dict[str, ImBinding] = {}
        self._by_conversation: dict[str, set[str]] = {}
        self._generations: dict[str, int] = {}
        self._conversation_revisions: dict[str, int] = {}

    @property
    def instance_id(self) -> str:
        return self._status_hub.instance_id

    async def bind(self, endpoint: ImEndpoint, conversation_id: str) -> ImBinding:
        """Bind an unbound endpoint without silently moving an existing association."""

        changed_conversations: set[str] = set()
        async with self._lock:
            existing = self._by_endpoint.get(endpoint.key)
            if existing and existing.conversation_id == conversation_id:
                return existing

            if existing:
                raise ValueError(
                    "The IM endpoint is already bound to another Conversation; unbind it there first"
                )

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
        await self._notify_change()
        return binding

    async def bind_or_transfer(self, endpoint: ImEndpoint, conversation_id: str) -> tuple[ImBinding, str | None]:
        """Activate an endpoint for a Conversation, moving an existing owner atomically."""

        changed_conversations: set[str] = {conversation_id}
        previous_conversation_id: str | None = None
        unbound_generation: int | None = None
        async with self._lock:
            existing = self._by_endpoint.get(endpoint.key)
            if existing is not None and existing.conversation_id == conversation_id:
                updates: dict[str, object] = {}
                if existing.endpoint != endpoint:
                    updates["endpoint"] = endpoint
                if existing.state != "active":
                    updates["state"] = "active"
                if updates:
                    existing = existing.model_copy(update=updates)
                    self._by_endpoint[endpoint.key] = existing
                    changed_conversations.add(conversation_id)
                binding = existing
            elif existing is not None:
                previous_conversation_id = existing.conversation_id
                unbound_generation = existing.generation
                changed_conversations.add(previous_conversation_id)
                self._by_conversation.get(previous_conversation_id, set()).discard(endpoint.key)
                if not self._by_conversation.get(previous_conversation_id):
                    self._by_conversation.pop(previous_conversation_id, None)
                generation = existing.generation + 1
            else:
                generation = self._generations.get(endpoint.key, 0) + 1
            if existing is None or existing.conversation_id != conversation_id:
                self._generations[endpoint.key] = generation
                binding = ImBinding(
                    endpoint=endpoint,
                    conversation_id=conversation_id,
                    generation=generation,
                    state="active",
                    bound_at=_now(),
                )
                self._by_endpoint[endpoint.key] = binding
                self._by_conversation.setdefault(conversation_id, set()).add(endpoint.key)

        for changed_conversation_id in sorted(changed_conversations):
            await self._publish_snapshot(changed_conversation_id)
        if unbound_generation is not None:
            await self._notify_unbind(endpoint.key, unbound_generation)
        await self._notify_change()
        return binding, previous_conversation_id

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
        await self._notify_change()
        return True

    async def unbind(self, endpoint_key: str, generation: int | None = None) -> bool:
        """Remove a binding, optionally only when a caller holds its current generation."""

        conversation_id: str | None = None
        removed_generation: int | None = None
        async with self._lock:
            current = self._by_endpoint.get(endpoint_key)
            if current is None:
                return False
            binding = current
            conversation_id = binding.conversation_id
            if generation is not None and binding.generation != generation:
                return False
            del self._by_endpoint[endpoint_key]
            removed_generation = binding.generation
            self._by_conversation[conversation_id].discard(endpoint_key)
            if not self._by_conversation[conversation_id]:
                del self._by_conversation[conversation_id]
            self._generations[endpoint_key] = binding.generation + 1
        await self._publish_snapshot(conversation_id)
        if removed_generation is not None:
            await self._notify_unbind(endpoint_key, removed_generation)
        await self._notify_change()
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

    async def binding_for_endpoint(self, endpoint_key: str) -> ImBinding | None:
        async with self._lock:
            return self._by_endpoint.get(endpoint_key)

    async def refresh_endpoint(self, endpoint: ImEndpoint) -> bool:
        """Refresh mutable endpoint display metadata without changing its generation."""

        conversation_id: str | None = None
        async with self._lock:
            current = self._by_endpoint.get(endpoint.key)
            if current is None or current.endpoint == endpoint:
                return False
            conversation_id = current.conversation_id
            self._by_endpoint[endpoint.key] = current.model_copy(update={"endpoint": endpoint})
        await self._publish_snapshot(conversation_id)
        await self._notify_change()
        return True

    async def if_current(
        self, endpoint_key: str, conversation_id: str, generation: int,
        operation: Callable[[], Awaitable[None]], *, allow_joining: bool = False,
    ) -> bool:
        """Check the generation immediately before an external operation.

        The registry lock protects the check only. Holding it while a platform
        transport awaits would stall every other endpoint and channel in the
        process; an operation accepted by this check is allowed to finish if a
        concurrent unbind happens afterward.
        """

        async with self._lock:
            current = self._by_endpoint.get(endpoint_key)
            accepted_states = {"active", "joining"} if allow_joining else {"active"}
            if (current is None or current.conversation_id != conversation_id
                    or current.generation != generation or current.state not in accepted_states):
                return False
        await operation()
        return True

    async def unbind_conversation(self, conversation_id: str, endpoint_key: str | None = None) -> int:
        async with self._lock:
            endpoint_keys = set(self._by_conversation.get(conversation_id, set()))
            if endpoint_key is not None:
                endpoint_keys.intersection_update({endpoint_key})
            removed: list[tuple[str, int]] = []
            for key in endpoint_keys:
                binding = self._by_endpoint.pop(key)
                self._generations[key] = binding.generation + 1
                removed.append((key, binding.generation))
            remaining = self._by_conversation.get(conversation_id)
            if remaining is not None:
                remaining.difference_update(endpoint_keys)
                if not remaining:
                    self._by_conversation.pop(conversation_id, None)
        if removed:
            await self._publish_snapshot(conversation_id)
            for endpoint_key, generation in removed:
                await self._notify_unbind(endpoint_key, generation)
            await self._notify_change()
        return len(removed)

    async def unbind_channel(self, provider: str, channel_id: str) -> int:
        """Drop process-local bindings owned by a channel that is disabled or removed."""

        changed_conversations: set[str] = set()
        removed: list[tuple[str, int]] = []
        removed_count = 0
        async with self._lock:
            for endpoint_key, binding in tuple(self._by_endpoint.items()):
                endpoint = binding.endpoint
                if endpoint.provider != provider or endpoint.channel_id != channel_id:
                    continue
                del self._by_endpoint[endpoint_key]
                conversation_endpoints = self._by_conversation.get(binding.conversation_id)
                if conversation_endpoints is not None:
                    conversation_endpoints.discard(endpoint_key)
                    if not conversation_endpoints:
                        self._by_conversation.pop(binding.conversation_id, None)
                self._generations[endpoint_key] = binding.generation + 1
                removed.append((endpoint_key, binding.generation))
                changed_conversations.add(binding.conversation_id)
                removed_count += 1

        for conversation_id in sorted(changed_conversations):
            await self._publish_snapshot(conversation_id)
        if removed_count:
            for endpoint_key, generation in removed:
                await self._notify_unbind(endpoint_key, generation)
            await self._notify_change()
        return removed_count

    async def bindings(self) -> tuple[ImBinding, ...]:
        async with self._lock:
            return tuple(self._by_endpoint.values())

    async def restore(self, bindings: list[ImBinding]) -> None:
        """Restore active bindings during startup without join side effects."""

        async with self._lock:
            for binding in bindings:
                if binding.state != "active":
                    continue
                self._by_endpoint[binding.endpoint.key] = binding
                self._by_conversation.setdefault(binding.conversation_id, set()).add(binding.endpoint.key)
                self._generations[binding.endpoint.key] = max(
                    self._generations.get(binding.endpoint.key, 0), binding.generation,
                )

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

    async def _notify_change(self) -> None:
        if self._on_change is not None:
            await self._on_change()

    async def _notify_unbind(self, endpoint_key: str, generation: int) -> None:
        if self._on_unbind is not None:
            await self._on_unbind(endpoint_key, generation)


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
