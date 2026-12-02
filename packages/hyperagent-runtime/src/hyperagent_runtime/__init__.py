"""Public HyperAgent Runtime package.

The initial release exposes consumer-safe configuration, contracts, and a
headless in-process lifecycle runtime with an injected Agent executor.
"""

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
from .facade import RuntimeFacade
from .runtime import InProcessRuntime, RunContext, RunExecutor

__all__ = [
    "ApprovalDecisionRequest",
    "ApprovalNotFound",
    "ApprovalRejected",
    "ApprovalRequest",
    "ConflictError",
    "CreateSessionRequest",
    "RunEvent",
    "RunNotFound",
    "RunRef",
    "RunState",
    "RunContext",
    "RunExecutor",
    "InProcessRuntime",
    "RuntimeFacade",
    "RuntimeConfig",
    "RuntimeError",
    "RuntimeClosed",
    "SessionRef",
    "SessionNotFound",
    "StartRunRequest",
]

__version__ = "0.3.0a0"
