"""Stable exception types for Runtime consumers."""


class RuntimeError(Exception):
    """Base error with a stable machine-readable code."""

    code = "runtime_error"

    def __init__(self, message: str = "Runtime operation failed") -> None:
        super().__init__(message)


class RunNotFound(RuntimeError):
    code = "run_not_found"


class SessionNotFound(RuntimeError):
    code = "session_not_found"


class ApprovalNotFound(RuntimeError):
    code = "approval_not_found"


class ApprovalRejected(RuntimeError):
    code = "approval_rejected"


class RuntimeClosed(RuntimeError):
    code = "runtime_closed"


class ConflictError(RuntimeError):
    code = "conflict"
