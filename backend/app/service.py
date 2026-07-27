from __future__ import annotations

import asyncio
import logging
import threading
from collections.abc import AsyncIterator
from pathlib import Path

from .models import RunStatus, RuntimeEvent
from .runtime import DeepAgentsAdapter, RunRequest
from .store import Store

logger = logging.getLogger("hyperagent.service")


class CheckpointCleanupError(Exception):
    """The LangGraph checkpoint could not be removed safely."""


_ACTIVE_RUN_STATUSES = frozenset(
    {
        RunStatus.QUEUED,
        RunStatus.RESOLVING,
        RunStatus.RUNNING,
        RunStatus.WAITING_APPROVAL,
        RunStatus.RESUMING,
    }
)


class RuntimeService:
    def __init__(self, store: Store) -> None:
        self.store = store
        self.store.sanitize_model_profile_env_names()
        self.store.redact_legacy_model_key_references()
        self.store.interrupt_incomplete_runs()
        self.store.finalize_terminal_streaming_messages()
        self.adapter = DeepAgentsAdapter(store.path.parent / "runtime")
        self._streams: dict[str, asyncio.Queue[RuntimeEvent | None]] = {}
        self._tasks: dict[str, asyncio.Task[None]] = {}
        self._cancel_events: dict[str, threading.Event] = {}
        self._locks: dict[str, asyncio.Lock] = {}
        self._lifecycle_locks: dict[str, asyncio.Lock] = {}

    def _lifecycle_lock(self, conversation_id: str) -> asyncio.Lock:
        return self._lifecycle_locks.setdefault(conversation_id, asyncio.Lock())

    async def start(self, conversation_id: str, content: str):
        """Create a Run atomically with respect to archive and permanent delete."""

        async with self._lifecycle_lock(conversation_id):
            conversation = self.store.conversation_summary(conversation_id)
            profile = next((p for p in self.store.model_profiles() if p.id == conversation.model_profile_id), None) or self.store.default_profile()
            if profile and conversation.model_id:
                profile = profile.model_copy(update={"model": conversation.model_id})
            snapshot = (
                {
                    "profile_id": profile.id,
                    "model": profile.model,
                    "provider": profile.provider,
                    "base_url": profile.base_url,
                    "request_protocol": profile.request_protocol.value,
                    "transport_mode": profile.transport_mode,
                    # A Run must retain its routing policy without persisting a
                    # proxy URL, which could otherwise carry sensitive data.
                    "proxy_configured": profile.transport_mode == "proxy" and bool(profile.proxy_url),
                }
                if profile
                else {"mode": "demo"}
            )
            user_message, run = self.store.begin_run(conversation_id, content, snapshot)
            logger.info("Run %s started for conversation %s model=%s", run.id, conversation_id, snapshot.get("model", "demo"))
            queue: asyncio.Queue[RuntimeEvent | None] = asyncio.Queue()
            cancel_event = threading.Event()
            self._streams[run.id] = queue
            self._cancel_events[run.id] = cancel_event
            task = asyncio.create_task(self._execute(run.id, user_message.content, profile, queue, cancel_event))
            self._tasks[run.id] = task
            task.add_done_callback(lambda completed: self._on_execute_done(run.id, completed))
            return user_message, run

    async def rename_conversation(self, conversation_id: str, title: str):
        async with self._lifecycle_lock(conversation_id):
            return self.store.rename_conversation(conversation_id, title)

    async def set_conversation_model_profile(self, conversation_id: str, model_profile_id: str | None, model_id: str | None = None):
        """Keep model binding atomic with Run creation and archive operations."""

        async with self._lifecycle_lock(conversation_id):
            return self.store.set_conversation_model_profile(conversation_id, model_profile_id, model_id)

    async def archive_conversation(self, conversation_id: str):
        async with self._lifecycle_lock(conversation_id):
            return self.store.archive_conversation(conversation_id)

    async def restore_conversation(self, conversation_id: str):
        async with self._lifecycle_lock(conversation_id):
            return self.store.restore_conversation(conversation_id)

    async def delete_conversation(self, conversation_id: str) -> None:
        """Clear SDK and LangGraph state without racing a new Run start."""

        async with self._lifecycle_lock(conversation_id):
            conversation = self.store.conversation_summary(conversation_id)
            if conversation.active_run_status:
                raise RuntimeError("Conversation has an active Run")
            thread_id = self.store.binding(conversation_id)["thread_id"]

            # The checkpoint database is separate from Foundation SQLite. Do
            # this first: a failure must leave the Conversation history intact.
            try:
                await asyncio.to_thread(self.adapter.delete_thread, thread_id)
            except Exception as exc:
                raise CheckpointCleanupError("Unable to clear the conversation runtime state") from exc
            self.store.delete_conversation(conversation_id)

    def _record_cancellation(self, run_id: str, queue: asyncio.Queue[RuntimeEvent | None] | None) -> bool:
        """Make a cancellation terminal exactly once, including a pre-start race."""

        run = self.store.run(run_id)
        if run.status not in _ACTIVE_RUN_STATUSES:
            return False
        self.store.mark_run(run_id, RunStatus.CANCELLED)
        self.store.finalize_cancelled_assistant_message(run_id)
        event = RuntimeEvent(kind="cancelled")
        self.store.add_event(run_id, event.kind, event.payload)
        if queue is not None:
            queue.put_nowait(event)
        return True

    def _on_execute_done(self, run_id: str, task: asyncio.Task[None]) -> None:
        self._tasks.pop(run_id, None)
        self._cancel_events.pop(run_id, None)
        queue = self._streams.get(run_id)
        if task.cancelled() and self._record_cancellation(run_id, queue) and queue is not None:
            queue.put_nowait(None)

    async def _execute(
        self,
        run_id: str,
        content: str,
        profile,
        queue: asyncio.Queue[RuntimeEvent | None],
        cancel_event: threading.Event,
    ) -> None:
        run = self.store.run(run_id)
        lock = self._locks.setdefault(run.conversation_id, asyncio.Lock())
        async with lock:
            assistant = None
            try:
                self.store.mark_run(run_id, RunStatus.RESOLVING)
                conversation = self.store.conversation_summary(run.conversation_id)
                project = self.store.project(conversation.project_id)
                binding = self.store.binding(conversation.id)
                self.store.mark_run(run_id, RunStatus.RUNNING)
                assistant = self.store.create_assistant_message(run_id)
                request = RunRequest(
                    run_id=run_id,
                    thread_id=binding["thread_id"],
                    project_path=Path(project.canonical_path),
                    prompt=content,
                    profile=profile,
                    cancel_event=cancel_event,
                )
                async for event in self.adapter.start(request):
                    self.store.add_event(run_id, event.kind, event.payload)
                    if event.kind == "assistant_delta":
                        assistant = self.store.append_message(assistant.id, event.payload["text"])
                    elif event.kind == "error":
                        self.store.mark_run(run_id, RunStatus.FAILED, error=(event.payload["code"], event.payload["message"]))
                        self.store.append_message(assistant.id, f"Unable to continue: {event.payload['message']}", complete=True)
                    elif event.kind == "completed":
                        self.store.append_message(assistant.id, "", complete=True)
                        self.store.mark_run(run_id, RunStatus.SUCCEEDED)
                    queue.put_nowait(event)
            except asyncio.CancelledError:
                self._record_cancellation(run_id, queue)
                raise
            except Exception as exc:
                logger.exception("Run %s failed", run_id)
                self.store.mark_run(run_id, RunStatus.FAILED, error=("service_error", str(exc)))
                event = RuntimeEvent(kind="error", payload={"code": "service_error", "message": str(exc)})
                self.store.add_event(run_id, event.kind, event.payload)
                if assistant:
                    self.store.append_message(assistant.id, f"Unable to continue: {event.payload['message']}", complete=True)
                queue.put_nowait(event)
            finally:
                queue.put_nowait(None)

    async def events(self, run_id: str) -> AsyncIterator[RuntimeEvent]:
        persisted = self.store.events_for_run(run_id)
        for kind, payload in persisted:
            yield RuntimeEvent(kind=kind, payload=payload)
        queue = self._streams.get(run_id)
        if queue is None:
            return
        replayed = len(persisted)
        while True:
            event = await queue.get()
            if event is None:
                break
            if replayed:
                replayed -= 1
                continue
            yield event

    async def cancel(self, run_id: str):
        run = self.store.run(run_id)
        if run.status not in _ACTIVE_RUN_STATUSES:
            raise RuntimeError("Run is no longer active and cannot be cancelled")

        task = self._tasks.get(run_id)
        cancel_event = self._cancel_events.get(run_id)
        if cancel_event:
            cancel_event.set()
        if task and not task.done():
            task.cancel()
        cancel_adapter = getattr(self.adapter, "cancel_run", None)
        if callable(cancel_adapter):
            await asyncio.to_thread(cancel_adapter, run_id)
        if task and not task.done():
            try:
                await task
            except asyncio.CancelledError:
                pass

        queue = self._streams.get(run_id)
        if self._record_cancellation(run_id, queue) and queue is not None:
            queue.put_nowait(None)
        run = self.store.run(run_id)
        if run.status != RunStatus.CANCELLED:
            raise RuntimeError("Run finished before it could be cancelled")
        return run
