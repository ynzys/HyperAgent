"""Bounded and resumable summarization of a stored conversation."""

from __future__ import annotations

import json
import logging
from dataclasses import asdict, dataclass
from datetime import datetime, timezone

logger = logging.getLogger(__name__)

_MAX_BATCHES_PER_RUN = 16
_MAX_BATCH_CHARS = 2400
_MAX_NOTE_CHARS = 2400
_BATCH_EVENT = "conversation_history.summary_batch"
ORIGINAL_MESSAGES = """
    m.conversation_id = ? AND m.state = 'complete' AND m.role IN ('user', 'assistant')
    AND NOT EXISTS (
        SELECT 1 FROM compactions c
        WHERE c.conversation_id = m.conversation_id AND c.summary_message_id = m.id
    )
"""


class SummaryOutputTruncated(RuntimeError):
    """The provider stopped before completing the batch summary."""


def message_rowid(conn, conversation_id: str, message_id: str) -> int | None:
    # Persist only stable message IDs. SQLite can renumber rowids during VACUUM.
    row = conn.execute(
        "SELECT rowid FROM messages WHERE conversation_id = ? AND id = ?", (conversation_id, message_id),
    ).fetchone()
    return row[0] if row else None


@dataclass
class SummaryProgress:
    end_at: str
    end_id: str
    as_of: str
    first_at: str | None = None
    last_at: str = ""
    last_id: str = ""
    offset: int = 0
    messages: int = 0
    note: str = ""
    # Older checkpoints broke timestamp ties by UUID. Finish those in their original order.
    insertion_order: bool = False

    @property
    def complete(self) -> bool:
        return (self.last_at, self.last_id) == (self.end_at, self.end_id) and self.offset == 0


class ConversationSummarizer:
    def __init__(self, store, destination_id, run_id, context_window, model, cancel_event):
        self.store = store
        self.destination_id = destination_id
        self.run_id = run_id
        self.model = model
        self.cancel_event = cancel_event
        self.batch_chars = min(_MAX_BATCH_CHARS, context_window // 16) if context_window else _MAX_BATCH_CHARS
        self.note_chars = min(_MAX_NOTE_CHARS, context_window // 16) if context_window else _MAX_NOTE_CHARS
        self.batch_messages = min(32, max(1, context_window // 1024)) if context_window else 32

    def run(self, source_id, resume, can_read):
        if self.model is None or self.batch_chars < 128:
            return {"status": "summary_unavailable"}
        if not can_read():
            return {"status": "not_found"}
        progress = self._load(source_id) if resume else None
        if resume and progress is None:
            return {"status": "summary_progress_not_found"}
        if progress is None:
            progress = self._start(source_id)
            if progress is None:
                return {"status": "ok", "coverage": {"complete": True, "messages": 0}, "summary": ""}
            self._save(source_id, progress)

        attempted = self.store.conn.execute(
            "SELECT COUNT(*) FROM events WHERE run_id = ? AND kind = ?", (self.run_id, _BATCH_EVENT),
        ).fetchone()[0]
        reason = None
        while not progress.complete:
            if self.cancel_event is not None and self.cancel_event.is_set():
                reason = "cancelled"
                break
            if attempted >= _MAX_BATCHES_PER_RUN:
                reason = "batch_budget"
                break
            if not can_read():
                return {"status": "not_found"}
            next_progress, batch = self._next_batch(source_id, progress)
            if not batch:
                reason = "source_changed"
                break

            self.store.add_event(self.run_id, _BATCH_EVENT, {})
            attempted += 1
            try:
                note = self.model(progress.note, json.dumps(batch, ensure_ascii=False))
                if not note.strip():
                    raise ValueError("The summarization model returned empty text")
            except SummaryOutputTruncated:
                reason = "model_output_truncated"
                break
            except Exception:
                # Provider errors can contain transcript material. Keep the log generic.
                logger.info("Conversation summary batch failed for run %s", self.run_id)
                reason = "cancelled" if self.cancel_event is not None and self.cancel_event.is_set() else "model_unavailable"
                break
            if self.cancel_event is not None and self.cancel_event.is_set():
                reason = "cancelled"
                break
            if not can_read():
                return {"status": "not_found"}
            next_progress.note = note[:self.note_chars]
            self._save(source_id, next_progress)
            progress = next_progress

        if not can_read():
            return {"status": "not_found"}
        result = {
            "status": "ok" if progress.complete else "partial",
            "summary": progress.note,
            "coverage": {
                "complete": progress.complete,
                "messages": progress.messages,
                "from": progress.first_at,
                "through": progress.last_at or None,
                "through_message_id": progress.last_id or None,
                "through_character": progress.offset or None,
                "snapshot_through": progress.end_at,
                "snapshot_through_message_id": progress.end_id,
            },
        }
        if reason is not None:
            result["reason"] = reason
            result["resume_summary"] = True
        return result

    def _start(self, source_id):
        as_of = datetime.now(timezone.utc).isoformat()
        row = self.store.conn.execute(
            f"""SELECT m.id, m.created_at FROM messages m
                WHERE {ORIGINAL_MESSAGES} AND COALESCE(m.completed_at, m.created_at) <= ?
                ORDER BY m.created_at DESC, m.rowid DESC LIMIT 1""",
            (source_id, as_of),
        ).fetchone()
        return SummaryProgress(row["created_at"], row["id"], as_of, insertion_order=True) if row else None

    def _load(self, source_id):
        row = self.store.conn.execute(
            """SELECT progress_json FROM conversation_summary_progress
               WHERE destination_id = ? AND source_id = ?""",
            (self.destination_id, source_id),
        ).fetchone()
        return SummaryProgress(**json.loads(row["progress_json"])) if row else None

    def _save(self, source_id, progress):
        with self.store.transaction() as conn:
            conn.execute(
                """INSERT INTO conversation_summary_progress(destination_id, source_id, progress_json)
                   VALUES (?, ?, ?) ON CONFLICT(destination_id, source_id)
                   DO UPDATE SET progress_json = excluded.progress_json""",
                (self.destination_id, source_id, json.dumps(asdict(progress), ensure_ascii=False)),
            )

    def _next_batch(self, source_id, progress):
        next_progress = SummaryProgress(**asdict(progress))
        batch = []
        remaining = self.batch_chars
        tie_breaker = "m.rowid" if progress.insertion_order else "m.id"
        end_key, last_key = progress.end_id, progress.last_id
        if progress.insertion_order:
            end_key = message_rowid(self.store.conn, source_id, progress.end_id)
            last_key = message_rowid(self.store.conn, source_id, progress.last_id) if progress.last_id else 0
            if end_key is None or last_key is None:
                return next_progress, []  # The caller reports source_changed.
        while remaining > 0 and len(batch) < self.batch_messages and not next_progress.complete:
            # A partial message stays at the cursor until all of its text is covered.
            comparison = ">=" if next_progress.offset else ">"
            row = self.store.conn.execute(
                f"""SELECT m.id, m.created_at, m.role, {tie_breaker} AS sort_key, length(m.content) AS size,
                           substr(m.content, ?, ?) AS text
                    FROM messages m WHERE {ORIGINAL_MESSAGES}
                      AND COALESCE(m.completed_at, m.created_at) <= ?
                      AND (m.created_at, {tie_breaker}) <= (?, ?)
                      AND (m.created_at, {tie_breaker}) {comparison} (?, ?)
                    ORDER BY m.created_at, {tie_breaker} LIMIT 1""",
                (
                    next_progress.offset + 1, remaining, source_id, progress.as_of,
                    progress.end_at, end_key, next_progress.last_at, last_key,
                ),
            ).fetchone()
            if row is None:
                break
            text = row["text"]
            start = next_progress.offset if row["id"] == next_progress.last_id else 0
            # If a formerly partial message disappeared, re-read the next message from its start.
            if next_progress.offset and start == 0:
                next_progress.offset = 0
                continue
            offset = start + len(text)
            next_progress.offset = offset if offset < row["size"] else 0
            next_progress.last_at, next_progress.last_id = row["created_at"], row["id"]
            last_key = row["sort_key"]
            if next_progress.first_at is None:
                next_progress.first_at = row["created_at"]
            if next_progress.offset == 0:
                next_progress.messages += 1
            batch.append({"id": row["id"], "at": row["created_at"], "role": row["role"],
                          "offset": start, "text": text})
            remaining -= len(text)
        return next_progress, batch
