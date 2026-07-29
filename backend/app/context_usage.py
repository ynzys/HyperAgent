from __future__ import annotations

from collections.abc import Sequence
from math import ceil

from .models import ContextUsage, Message
from .runtime import BASE_CHAT_SYSTEM_PROMPT


_MESSAGE_OVERHEAD_TOKENS = 4


def _is_cjk(character: str) -> bool:
    codepoint = ord(character)
    return (
        0x3400 <= codepoint <= 0x4DBF
        or 0x4E00 <= codepoint <= 0x9FFF
        or 0xF900 <= codepoint <= 0xFAFF
        or 0x3040 <= codepoint <= 0x30FF
        or 0xAC00 <= codepoint <= 0xD7AF
    )


def estimate_text_tokens(text: str) -> int:
    """Estimate tokens conservatively without making model-specific claims."""

    if not text:
        return 0

    ascii_characters = 0
    cjk_characters = 0
    other_characters = 0
    for character in text:
        if _is_cjk(character):
            cjk_characters += 1
        elif ord(character) < 128:
            ascii_characters += 1
        else:
            other_characters += 1
    return cjk_characters + ceil(ascii_characters / 3) + other_characters * 2


def _estimate_message_tokens(content: str) -> int:
    return _MESSAGE_OVERHEAD_TOKENS + estimate_text_tokens(content)


def estimate_context_usage(
    messages: Sequence[Message],
    draft: str,
    *,
    context_window: int | None,
) -> ContextUsage:
    """Build one model-agnostic, explicitly estimated BaseChat input budget."""

    history_tokens = sum(_estimate_message_tokens(message.content) for message in messages)
    draft_tokens = _estimate_message_tokens(draft) if draft else 0
    system_tokens = _estimate_message_tokens(BASE_CHAT_SYSTEM_PROMPT)
    estimated_prompt_tokens = history_tokens + draft_tokens + system_tokens

    if context_window is None:
        remaining_tokens = None
        usage_ratio = None
    else:
        remaining_tokens = max(context_window - estimated_prompt_tokens, 0)
        usage_ratio = estimated_prompt_tokens / context_window

    return ContextUsage(
        estimated_prompt_tokens=estimated_prompt_tokens,
        history_tokens=history_tokens,
        draft_tokens=draft_tokens,
        system_tokens=system_tokens,
        context_window=context_window,
        remaining_tokens=remaining_tokens,
        usage_ratio=usage_ratio,
        is_estimate=True,
    )
