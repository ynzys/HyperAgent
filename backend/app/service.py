from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from pathlib import Path

from .models import RunStatus, RuntimeEvent
from .runtime import DeepAgentsAdapter, RunRequest
from .store import Store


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
        self._locks: dict[str, asyncio.Lock] = {}

    def start(self, conversation_id: str, content: str):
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
        queue: asyncio.Queue[RuntimeEvent | None] = asyncio.Queue()
        self._streams[run.id] = queue
        self._tasks[run.id] = asyncio.create_task(self._execute(run.id, user_message.content, profile, queue))
        return user_message, run

    async def _execute(self, run_id: str, content: str, profile, queue: asyncio.Queue[RuntimeEvent | None]) -> None:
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
                request = RunRequest(run_id=run_id, thread_id=binding["thread_id"], project_path=Path(project.canonical_path), prompt=content, profile=profile)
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
                    await queue.put(event)
            except asyncio.CancelledError:
                self.store.mark_run(run_id, RunStatus.CANCELLED)
                event = RuntimeEvent(kind="cancelled")
                self.store.add_event(run_id, event.kind, event.payload)
                await queue.put(event)
                raise
            except Exception as exc:
                self.store.mark_run(run_id, RunStatus.FAILED, error=("service_error", str(exc)))
                event = RuntimeEvent(kind="error", payload={"code": "service_error", "message": str(exc)})
                self.store.add_event(run_id, event.kind, event.payload)
                if assistant:
                    self.store.append_message(assistant.id, f"Unable to continue: {event.payload['message']}", complete=True)
                await queue.put(event)
            finally:
                await queue.put(None)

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

    def cancel(self, run_id: str) -> None:
        task = self._tasks.get(run_id)
        if task and not task.done():
            task.cancel()
