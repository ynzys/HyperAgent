"""Public Runtime facade contract.

This protocol is an API boundary only. The package does not yet ship an
execution adapter; callers should treat construction as unsupported until the
headless adapter milestone is complete.
"""

from collections.abc import AsyncIterator
from typing import Protocol

from .contracts import (
    ApprovalDecisionRequest,
    CreateSessionRequest,
    RunEvent,
    RunRef,
    RunState,
    SessionRef,
    StartRunRequest,
)


class RuntimeFacade(Protocol):
    async def start(self) -> None: ...

    async def close(self) -> None: ...

    async def create_session(self, request: CreateSessionRequest) -> SessionRef: ...

    async def start_run(self, request: StartRunRequest) -> RunRef: ...

    async def get_run(self, run_id: str) -> RunState: ...

    def subscribe_events(self, run_id: str, after: int | None = None) -> AsyncIterator[RunEvent]: ...

    async def cancel_run(self, run_id: str) -> None: ...

    async def decide_approval(self, request: ApprovalDecisionRequest) -> None: ...
