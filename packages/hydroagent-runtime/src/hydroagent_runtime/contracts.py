"""Stable, product-neutral request and response contracts."""

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Literal


RunStatus = Literal["queued", "running", "waiting_approval", "succeeded", "failed", "cancelled"]


@dataclass(frozen=True, slots=True)
class CreateSessionRequest:
    external_id: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class SessionRef:
    session_id: str
    created_at: datetime


@dataclass(frozen=True, slots=True)
class StartRunRequest:
    session_id: str
    prompt: str
    agent_id: str
    input: dict[str, Any] = field(default_factory=dict)
    idempotency_key: str | None = None


@dataclass(frozen=True, slots=True)
class RunRef:
    run_id: str
    session_id: str
    status: RunStatus
    created_at: datetime


@dataclass(frozen=True, slots=True)
class RunState:
    run_id: str
    session_id: str
    status: RunStatus
    created_at: datetime
    updated_at: datetime
    error_code: str | None = None


@dataclass(frozen=True, slots=True)
class RunEvent:
    run_id: str
    sequence: int
    event_type: str
    created_at: datetime
    data: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class ApprovalRequest:
    approval_id: str
    run_id: str
    action: str
    summary: str
    created_at: datetime


@dataclass(frozen=True, slots=True)
class ApprovalDecisionRequest:
    approval_id: str
    approved: bool
    reason: str | None = None
