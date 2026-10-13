"""Adapter from the public Runtime SDK contract to the desktop runtime.

The desktop runtime remains the source of truth for execution and persistence.
This module intentionally projects only the product-neutral SDK objects across
that boundary; Store, conversation ids, project paths, and RunRequest never
escape through the adapter.
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import AsyncIterator, Mapping
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from hydroagent_runtime.contracts import (
    ApprovalDecisionRequest,
    CreateSessionRequest,
    RunEvent,
    RunRef,
    RunState,
    SessionRef,
    StartRunRequest,
)
from hydroagent_runtime.errors import (
    ApprovalNotFound,
    ConflictError,
    RunNotFound,
    RuntimeClosed,
    SessionNotFound,
)

from .models import ApprovalDecision, RunStatus


_REDACT_KEYS = frozenset({
    "action_payload", "headers", "authorization", "api_key", "apikey", "token",
    "secret", "password", "credential", "project_path", "canonical_path", "path",
})
_WINDOWS_PATH = re.compile(r"\b[A-Za-z]:\\[^\s\"']+")
_POSIX_PATH = re.compile(r"(?<![\w:/])/(?:home|Users|tmp|var|opt|mnt|workspace)/[^\s\"']+")


def _now() -> datetime:
    return datetime.now(UTC)


def _public_status(status: RunStatus | str) -> str:
    value = status.value if isinstance(status, RunStatus) else str(status)
    if value in {"queued", "resolving"}:
        return "queued"
    if value in {"running", "resuming"}:
        return "running"
    if value == "waiting_approval":
        return value
    if value in {"succeeded", "failed", "cancelled"}:
        return value
    # A desktop restart leaves an interrupted Run. SDK consumers have no
    # equivalent resumable state, so expose a stable terminal failure.
    return "failed"


def _safe_data(value: Any, *, key: str | None = None) -> Any:
    """Keep event data useful while excluding desktop secrets and locations."""

    if key and key.lower() in _REDACT_KEYS:
        return "[REDACTED]"
    if isinstance(value, Mapping):
        return {str(k): _safe_data(v, key=str(k)) for k, v in value.items() if str(k).lower() not in _REDACT_KEYS}
    if isinstance(value, list):
        return [_safe_data(item) for item in value]
    if isinstance(value, tuple):
        return [_safe_data(item) for item in value]
    if isinstance(value, str):
        return _POSIX_PATH.sub("[REDACTED]", _WINDOWS_PATH.sub("[REDACTED]", value))
    return value


class DesktopRuntimeAdapter:
    """Implement ``RuntimeFacade`` over an already-created desktop service."""

    def __init__(self, store: Any, service: Any, *, project_id: str) -> None:
        self._store = store
        self._service = service
        self._project_id = project_id
        self._sessions: dict[str, tuple[str, datetime]] = {}
        self._conversation_sessions: dict[str, str] = {}
        self._run_sessions: dict[str, str] = {}
        self._run_created: dict[str, datetime] = {}
        self._run_updated: dict[str, datetime] = {}
        self._idempotency: dict[tuple[str, str], str] = {}
        self._lock = asyncio.Lock()
        self._closed = False

    async def start(self) -> None:
        if self._closed:
            raise RuntimeClosed()

    async def close(self) -> None:
        self._closed = True

    def _ensure_open(self) -> None:
        if self._closed:
            raise RuntimeClosed()

    def _conversation_id(self, session_id: str) -> str:
        try:
            return self._sessions[session_id][0]
        except KeyError as exc:
            raise SessionNotFound(session_id) from exc

    def _session_for_conversation(self, conversation_id: str) -> str:
        session_id = self._conversation_sessions.get(conversation_id)
        if session_id is None:
            raise SessionNotFound(conversation_id)
        return session_id

    async def create_session(self, request: CreateSessionRequest) -> SessionRef:
        self._ensure_open()
        metadata = dict(request.metadata)
        project_id = metadata.pop("project_id", self._project_id)
        if not isinstance(project_id, str) or not project_id:
            raise ConflictError("A desktop project is required for a session")
        try:
            conversation = await asyncio.to_thread(self._store.create_conversation, project_id)
        except KeyError as exc:
            raise SessionNotFound(project_id) from exc
        except (ValueError, RuntimeError) as exc:
            raise ConflictError(str(exc)) from exc
        created = _now()
        session_id = uuid4().hex
        self._sessions[session_id] = (conversation.id, created)
        self._conversation_sessions[conversation.id] = session_id
        return SessionRef(session_id=session_id, created_at=created)

    def _run_projection(self, run: Any, session_id: str | None = None) -> tuple[RunRef, RunState]:
        session_id = session_id or self._session_for_conversation(run.conversation_id)
        created = self._run_created.get(run.id) or run.started_at or _now()
        updated = self._run_updated.get(run.id) or run.finished_at or run.started_at or created
        status = _public_status(run.status)
        raw_status = run.status.value if isinstance(run.status, RunStatus) else str(run.status)
        error_code = run.error_code or ("runtime_restarted" if raw_status == "interrupted" else None)
        return (
            RunRef(run.id, session_id, status, created),
            RunState(run.id, session_id, status, created, updated, error_code),
        )

    async def start_run(self, request: StartRunRequest) -> RunRef:
        self._ensure_open()
        conversation_id = self._conversation_id(request.session_id)
        async with self._lock:
            if request.idempotency_key:
                existing_id = self._idempotency.get((request.session_id, request.idempotency_key))
                if existing_id:
                    state = await self.get_run(existing_id)
                    return RunRef(existing_id, request.session_id, state.status, state.created_at)
            raw_input = dict(request.input)
            capability_refs = [str(ref) for ref in raw_input.get("capability_refs", ()) if isinstance(ref, str) and ref.strip()]
            agent_ref = f"agent:{request.agent_id.strip()}" if request.agent_id.strip() else ""
            if agent_ref and agent_ref not in capability_refs:
                capability_refs.insert(0, agent_ref)
            attachment_ids = tuple(item for item in raw_input.get("attachment_ids", ()) if isinstance(item, str))
            agent_mode = raw_input.get("agent_mode")
            explicit_agent = raw_input.get("explicit_agent")
            try:
                _message, run, _queued = await self._service.start(
                    conversation_id,
                    request.prompt,
                    tuple(capability_refs),
                    attachment_ids,
                    agent_mode=agent_mode if isinstance(agent_mode, str) else None,
                    explicit_agent=explicit_agent if isinstance(explicit_agent, str) else None,
                )
            except KeyError as exc:
                raise SessionNotFound(request.session_id) from exc
            except (ValueError, RuntimeError) as exc:
                raise ConflictError(str(exc)) from exc
            created = run.started_at or _now()
            self._run_sessions[run.id] = request.session_id
            self._run_created[run.id] = created
            self._run_updated[run.id] = _now()
            if request.idempotency_key:
                self._idempotency[(request.session_id, request.idempotency_key)] = run.id
            return self._run_projection(run, request.session_id)[0]

    async def get_run(self, run_id: str) -> RunState:
        self._ensure_open()
        try:
            run = await asyncio.to_thread(self._store.run, run_id)
        except KeyError as exc:
            raise RunNotFound(run_id) from exc
        session_id = self._run_sessions.get(run_id) or self._session_for_conversation(run.conversation_id)
        self._run_updated[run_id] = _now()
        return self._run_projection(run, session_id)[1]

    async def subscribe_events(self, run_id: str, after: int | None = None) -> AsyncIterator[RunEvent]:
        self._ensure_open()
        try:
            await self.get_run(run_id)
            async for event in self._service.events(run_id, after_sequence=after or 0):
                created = _now()
                self._run_updated[run_id] = created
                data = _safe_data(event.payload)
                yield RunEvent(run_id, int(event.sequence or 0), str(event.kind), created, data)
        except KeyError as exc:
            raise RunNotFound(run_id) from exc

    async def cancel_run(self, run_id: str) -> None:
        self._ensure_open()
        try:
            run = await self._service.cancel(run_id)
        except KeyError as exc:
            raise RunNotFound(run_id) from exc
        except RuntimeError as exc:
            raise ConflictError(str(exc)) from exc
        self._run_updated[run_id] = _now()
        if _public_status(run.status) != "cancelled":
            raise ConflictError("Run could not be cancelled")

    async def decide_approval(self, request: ApprovalDecisionRequest) -> None:
        self._ensure_open()
        try:
            await asyncio.to_thread(self._store.approval, request.approval_id)
        except KeyError as exc:
            raise ApprovalNotFound(request.approval_id) from exc
        try:
            await self._service.decide_approval(
                request.approval_id,
                ApprovalDecision.APPROVE if request.approved else ApprovalDecision.REJECT,
            )
        except KeyError as exc:
            raise ApprovalNotFound(request.approval_id) from exc
        except RuntimeError as exc:
            raise ConflictError(str(exc)) from exc
