"""Small, headless Runtime lifecycle implementation.

The execution engine is deliberately injected. This module owns public
session/run/event/approval semantics and persistence, while an App supplies
the specialist Agent executor without exposing desktop objects to the SDK.
"""

from __future__ import annotations

import asyncio
import json
import sqlite3
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol

from .config import RuntimeConfig
from .contracts import (
    ApprovalDecisionRequest,
    ApprovalRequest,
    CreateSessionRequest,
    RunEvent,
    RunRef,
    RunState,
    SessionRef,
    StartRunRequest,
)
from .errors import (
    ApprovalNotFound,
    ApprovalRejected,
    ConflictError,
    RunNotFound,
    RuntimeClosed,
    RuntimeError,
    SessionNotFound,
)


def _now() -> datetime:
    return datetime.now(UTC)


def _stamp(value: datetime) -> str:
    return value.astimezone(UTC).isoformat()


def _parse(value: str) -> datetime:
    return datetime.fromisoformat(value)


class RunContext:
    """Capabilities made available to one injected Agent executor."""

    def __init__(self, runtime: "InProcessRuntime", run_id: str, request: StartRunRequest, cancel: asyncio.Event) -> None:
        self._runtime = runtime
        self.run_id = run_id
        self.request = request
        self.cancelled = cancel

    async def emit(self, event_type: str, data: dict[str, Any] | None = None) -> RunEvent:
        """Append a consumer-safe event to this Run's durable event log."""

        return await self._runtime._append_event(self.run_id, event_type, data or {})

    async def request_approval(self, action: str, summary: str) -> bool:
        """Pause the Run until the owning App supplies an Approval decision."""

        return await self._runtime._request_approval(self.run_id, action, summary)

    def raise_if_cancelled(self) -> None:
        if self.cancelled.is_set():
            raise asyncio.CancelledError


class RunExecutor(Protocol):
    async def __call__(self, context: RunContext) -> None: ...


class InProcessRuntime:
    """A single-process, isolated Runtime implementation for SDK consumers."""

    def __init__(self, config: RuntimeConfig, executor: RunExecutor) -> None:
        self.config = config
        self._executor = executor
        self._db: sqlite3.Connection | None = None
        self._lock = asyncio.Lock()
        self._tasks: dict[str, asyncio.Task[None]] = {}
        self._cancel: dict[str, asyncio.Event] = {}
        self._approvals: dict[str, asyncio.Future[bool]] = {}
        self._closed = False

    async def start(self) -> None:
        if self._db is not None:
            return
        self.config.data_dir.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(self.config.data_dir / "runtime.sqlite3", check_same_thread=False)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA journal_mode=WAL")
        db.executescript(
            """
            CREATE TABLE IF NOT EXISTS sessions (
              id TEXT PRIMARY KEY, external_id TEXT UNIQUE, metadata_json TEXT NOT NULL, created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS runs (
              id TEXT PRIMARY KEY, session_id TEXT NOT NULL REFERENCES sessions(id), status TEXT NOT NULL,
              created_at TEXT NOT NULL, updated_at TEXT NOT NULL, error_code TEXT, idempotency_key TEXT,
              UNIQUE(session_id, idempotency_key)
            );
            CREATE TABLE IF NOT EXISTS events (
              run_id TEXT NOT NULL REFERENCES runs(id), sequence INTEGER NOT NULL,
              event_type TEXT NOT NULL, created_at TEXT NOT NULL, data_json TEXT NOT NULL,
              PRIMARY KEY(run_id, sequence)
            );
            CREATE TABLE IF NOT EXISTS approvals (
              id TEXT PRIMARY KEY, run_id TEXT NOT NULL REFERENCES runs(id), action TEXT NOT NULL,
              summary TEXT NOT NULL, created_at TEXT NOT NULL, decision INTEGER
            );
            """
        )
        db.commit()
        self._db = db

    async def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        for event in self._cancel.values():
            event.set()
        for task in self._tasks.values():
            if not task.done():
                task.cancel()
        if self._tasks:
            await asyncio.gather(*self._tasks.values(), return_exceptions=True)
        if self._db is not None:
            self._db.close()
            self._db = None

    def _connection(self) -> sqlite3.Connection:
        if self._closed or self._db is None:
            raise RuntimeClosed()
        return self._db

    async def create_session(self, request: CreateSessionRequest) -> SessionRef:
        db = self._connection()
        created = _now()
        session_id = uuid.uuid4().hex
        try:
            async with self._lock:
                db.execute(
                    "INSERT INTO sessions(id, external_id, metadata_json, created_at) VALUES (?, ?, ?, ?)",
                    (session_id, request.external_id, json.dumps(request.metadata), _stamp(created)),
                )
                db.commit()
        except sqlite3.IntegrityError as exc:
            raise ConflictError("external_id is already associated with a session") from exc
        return SessionRef(session_id=session_id, created_at=created)

    async def start_run(self, request: StartRunRequest) -> RunRef:
        db = self._connection()
        created = _now()
        run_id = uuid.uuid4().hex
        async with self._lock:
            if db.execute("SELECT 1 FROM sessions WHERE id = ?", (request.session_id,)).fetchone() is None:
                raise SessionNotFound(request.session_id)
            if request.idempotency_key:
                existing = db.execute(
                    "SELECT id, status, created_at FROM runs WHERE session_id = ? AND idempotency_key = ?",
                    (request.session_id, request.idempotency_key),
                ).fetchone()
                if existing:
                    return RunRef(existing["id"], request.session_id, existing["status"], _parse(existing["created_at"]))
            db.execute(
                "INSERT INTO runs(id, session_id, status, created_at, updated_at, idempotency_key) VALUES (?, ?, ?, ?, ?, ?)",
                (run_id, request.session_id, "running", _stamp(created), _stamp(created), request.idempotency_key),
            )
            db.commit()
        cancel = asyncio.Event()
        self._cancel[run_id] = cancel
        await self._append_event(run_id, "run.started", {"agent_id": request.agent_id})
        self._tasks[run_id] = asyncio.create_task(self._execute(run_id, request, cancel))
        return RunRef(run_id, request.session_id, "running", created)

    async def get_run(self, run_id: str) -> RunState:
        row = self._connection().execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()
        if row is None:
            raise RunNotFound(run_id)
        return RunState(row["id"], row["session_id"], row["status"], _parse(row["created_at"]), _parse(row["updated_at"]), row["error_code"])

    async def subscribe_events(self, run_id: str, after: int | None = None) -> AsyncIterator[RunEvent]:
        await self.get_run(run_id)
        sequence = after or 0
        while True:
            rows = self._connection().execute(
                "SELECT * FROM events WHERE run_id = ? AND sequence > ? ORDER BY sequence", (run_id, sequence)
            ).fetchall()
            for row in rows:
                sequence = row["sequence"]
                yield RunEvent(run_id, sequence, row["event_type"], _parse(row["created_at"]), json.loads(row["data_json"]))
            state = await self.get_run(run_id)
            if state.status in {"succeeded", "failed", "cancelled"}:
                return
            await asyncio.sleep(0.02)

    async def cancel_run(self, run_id: str) -> None:
        state = await self.get_run(run_id)
        if state.status in {"succeeded", "failed", "cancelled"}:
            raise ConflictError("Run is already terminal")
        event = self._cancel.get(run_id)
        if event:
            event.set()
        task = self._tasks.get(run_id)
        if task and not task.done():
            task.cancel()
        await self._finish(run_id, "cancelled")

    async def decide_approval(self, request: ApprovalDecisionRequest) -> None:
        row = self._connection().execute("SELECT run_id, decision FROM approvals WHERE id = ?", (request.approval_id,)).fetchone()
        if row is None:
            raise ApprovalNotFound(request.approval_id)
        if row["decision"] is not None:
            raise ConflictError("Approval has already been decided")
        async with self._lock:
            self._connection().execute("UPDATE approvals SET decision = ? WHERE id = ?", (int(request.approved), request.approval_id))
            self._connection().commit()
        future = self._approvals.get(request.approval_id)
        if future and not future.done():
            future.set_result(request.approved)

    async def _execute(self, run_id: str, request: StartRunRequest, cancel: asyncio.Event) -> None:
        try:
            await self._executor(RunContext(self, run_id, request, cancel))
            if cancel.is_set():
                return
            await self._finish(run_id, "succeeded")
        except asyncio.CancelledError:
            await self._finish(run_id, "cancelled")
        except ApprovalRejected:
            await self._finish(run_id, "failed", "approval_rejected")
        except Exception as exc:
            await self._finish(run_id, "failed", getattr(exc, "code", "executor_error"))
        finally:
            self._tasks.pop(run_id, None)
            self._cancel.pop(run_id, None)

    async def _finish(self, run_id: str, status: str, error_code: str | None = None) -> None:
        db = self._connection()
        if db.execute("SELECT id FROM runs WHERE id = ?", (run_id,)).fetchone() is None:
            return
        timestamp = _stamp(_now())
        async with self._lock:
            changed = db.execute(
                "UPDATE runs SET status = ?, updated_at = ?, error_code = ? "
                "WHERE id = ? AND status NOT IN ('succeeded', 'failed', 'cancelled')",
                (status, timestamp, error_code, run_id),
            ).rowcount
            db.commit()
        if not changed:
            return
        await self._append_event(run_id, f"run.{status}", {"error_code": error_code} if error_code else {})

    async def _append_event(self, run_id: str, event_type: str, data: dict[str, Any]) -> RunEvent:
        db = self._connection()
        created = _now()
        async with self._lock:
            row = db.execute("SELECT COALESCE(MAX(sequence), 0) + 1 AS next FROM events WHERE run_id = ?", (run_id,)).fetchone()
            sequence = int(row["next"])
            db.execute("INSERT INTO events VALUES (?, ?, ?, ?, ?)", (run_id, sequence, event_type, _stamp(created), json.dumps(data)))
            db.commit()
        return RunEvent(run_id, sequence, event_type, created, data)

    async def _request_approval(self, run_id: str, action: str, summary: str) -> bool:
        approval_id = uuid.uuid4().hex
        created = _now()
        future: asyncio.Future[bool] = asyncio.get_running_loop().create_future()
        self._approvals[approval_id] = future
        db = self._connection()
        async with self._lock:
            db.execute("UPDATE runs SET status = ?, updated_at = ? WHERE id = ?", ("waiting_approval", _stamp(created), run_id))
            db.execute("INSERT INTO approvals VALUES (?, ?, ?, ?, ?, NULL)", (approval_id, run_id, action, summary, _stamp(created)))
            db.commit()
        await self._append_event(run_id, "approval.requested", {"approval_id": approval_id, "action": action, "summary": summary})
        try:
            approved = await future
            if not approved:
                raise ApprovalRejected("Approval was rejected")
            async with self._lock:
                db.execute("UPDATE runs SET status = ?, updated_at = ? WHERE id = ?", ("running", _stamp(_now()), run_id))
                db.commit()
            await self._append_event(run_id, "approval.decided", {"approval_id": approval_id, "approved": True})
            return True
        finally:
            self._approvals.pop(approval_id, None)
