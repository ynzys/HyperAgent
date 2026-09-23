"""Best-effort in-process IM status fan-out for local desktop clients."""

from __future__ import annotations

import asyncio
import secrets

from .contracts import ImBindingSnapshot, ImStatusEvent


class ImStatusHub:
    """Publishes coalesced binding changes; clients always reconcile via snapshots."""

    def __init__(self) -> None:
        self._sequence = 0
        self._lock = asyncio.Lock()
        self.instance_id = secrets.token_urlsafe(12)
        self._subscribers: set[asyncio.Queue[ImStatusEvent]] = set()

    def subscribe(self) -> asyncio.Queue[ImStatusEvent]:
        queue: asyncio.Queue[ImStatusEvent] = asyncio.Queue(maxsize=1)
        self._subscribers.add(queue)
        return queue

    def unsubscribe(self, queue: asyncio.Queue[ImStatusEvent]) -> None:
        self._subscribers.discard(queue)

    async def publish_bindings_changed(self, snapshot: ImBindingSnapshot) -> ImStatusEvent:
        async with self._lock:
            self._sequence += 1
            event = ImStatusEvent(
                sequence=self._sequence,
                instance_id=self.instance_id,
                conversation_id=snapshot.conversation_id,
                snapshot=snapshot,
            )
            for queue in tuple(self._subscribers):
                if queue.full():
                    try:
                        queue.get_nowait()
                    except asyncio.QueueEmpty:
                        pass
                try:
                    queue.put_nowait(event)
                except asyncio.QueueFull:
                    continue
            return event
