"""Structured errors raised while delivering an IM message."""

from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Literal

DeliveryErrorCategory = Literal[
    "rate_limited", "unavailable", "auth", "invalid_request", "unknown"
]


@dataclass(slots=True)
class ImDeliveryError(RuntimeError):
    """A safe, platform-neutral description of a delivery failure."""

    category: DeliveryErrorCategory
    message: str
    retryable: bool
    retry_after_seconds: int | None = None
    platform_code: str | int | None = None
    http_status: int | None = None

    def __post_init__(self) -> None:
        RuntimeError.__init__(self, self.message)

    def as_text(self) -> str:
        parts = [f"category={self.category}", self.message[:400]]
        if self.platform_code is not None:
            parts.append(f"code={self.platform_code}")
        if self.http_status is not None:
            parts.append(f"http_status={self.http_status}")
        if self.retry_after_seconds is not None:
            parts.append(f"retry-after={self.retry_after_seconds}")
        return " ".join(parts)[:500]


def classify_feishu_failure(
    *,
    code: str | int | None,
    message: str | None,
    http_status: int | None = None,
    retry_after_seconds: int | None = None,
) -> ImDeliveryError:
    """Map Feishu API/HTTP failure details to the gateway retry contract."""

    code_text = str(code or "").casefold()
    text = str(message or "").strip()
    folded = text.casefold()
    if http_status is not None:
        try:
            http_status = int(http_status)
        except (TypeError, ValueError):
            http_status = None
    if retry_after_seconds is not None:
        try:
            retry_after_seconds = max(0, int(retry_after_seconds))
        except (TypeError, ValueError):
            retry_after_seconds = None
    if retry_after_seconds is None:
        hint = re.search(r"retry[- _]?after\s*[:=]\s*(\d+)", text, re.IGNORECASE)
        if hint:
            retry_after_seconds = int(hint.group(1))
    if (
        http_status == 429
        or code_text == "429"
        or "rate limit" in folded
        or "too many" in folded
        or "频率" in text
        or "限流" in text
    ):
        return ImDeliveryError(
            "rate_limited", "Feishu rate limit", True, retry_after_seconds,
            code, http_status,
        )
    if (
        http_status in {401, 403}
        or any(term in folded for term in (
            "unauthorized", "forbidden", "permission", "credential", "app secret",
            "access token", "tenant token", "not authorized",
        ))
    ):
        return ImDeliveryError("auth", "Feishu authentication or permission rejected", False, None, code, http_status)
    if http_status is not None and http_status >= 500:
        return ImDeliveryError("unavailable", "Feishu service unavailable", True, retry_after_seconds, code, http_status)
    if any(term in folded for term in (
        "invalid parameter", "invalid request", "invalid receive", "missing parameter",
        "not found", "does not exist", "unsupported", "malformed",
    )):
        return ImDeliveryError("invalid_request", "Feishu rejected the delivery request", False, None, code, http_status)
    if folded in {"http_error", "timeout", "timed out"} or any(term in folded for term in (
        "connection", "temporarily unavailable", "server disconnected",
    )):
        return ImDeliveryError("unavailable", "Feishu connection unavailable", True, retry_after_seconds, code, http_status)
    return ImDeliveryError("unknown", "Feishu rejected the delivery", True, retry_after_seconds, code, http_status)
