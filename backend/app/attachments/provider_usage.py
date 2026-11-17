from __future__ import annotations

from typing import Any


def token_usage_from_payload(payload: Any) -> tuple[int, int] | None:
    """Read complete input/output usage counts from common model API responses."""
    usage = payload.get("usage") if isinstance(payload, dict) else None
    if not isinstance(usage, dict):
        return None
    input_tokens = usage.get("input_tokens", usage.get("prompt_tokens"))
    output_tokens = usage.get("output_tokens", usage.get("completion_tokens"))
    if any(not isinstance(value, int) or isinstance(value, bool) or value < 0
           for value in (input_tokens, output_tokens)):
        return None
    return input_tokens, output_tokens
