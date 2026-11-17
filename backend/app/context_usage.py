from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage
from langchain_core.messages.utils import count_tokens_approximately

from .models import ContextUsage, Message, MessageRole
from .runtime import BASE_CHAT_SYSTEM_PROMPT


def _runtime_message(message: Message | BaseMessage | str) -> BaseMessage:
    """Normalize persisted and checkpoint messages for the runtime token counter."""

    if isinstance(message, BaseMessage):
        return message
    if isinstance(message, str):
        return HumanMessage(content=message)
    if message.role is MessageRole.ASSISTANT:
        return AIMessage(content=message.content)
    if message.role is MessageRole.SYSTEM:
        return SystemMessage(content=message.content)
    return HumanMessage(content=message.content)


def _count(messages: Sequence[Message | BaseMessage | str]) -> int:
    return count_tokens_approximately(_runtime_message(message) for message in messages)


_BASE_CHAT_SYSTEM_TOKENS = _count([SystemMessage(content=BASE_CHAT_SYSTEM_PROMPT)])


def estimate_context_usage(
    messages: Sequence[Message | BaseMessage | str],
    draft: str,
    *,
    context_window: int | None,
    auto_compact_threshold: float,
    is_compacted: bool = False,
) -> ContextUsage:
    """Build one model-agnostic, explicitly estimated BaseChat input budget."""

    history_tokens = _count(messages)
    draft_tokens = _count([HumanMessage(content=draft)]) if draft else 0
    system_tokens = _BASE_CHAT_SYSTEM_TOKENS
    # count_tokens_approximately (use_usage_metadata_scaling=False) is additive
    # per message, so the combined count equals the sum of the parts.
    estimated_prompt_tokens = system_tokens + history_tokens + draft_tokens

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
        auto_compact_threshold=auto_compact_threshold,
        is_compacted=is_compacted,
        is_estimate=True,
    )


def measured_context_usage(
    *,
    measured_input_tokens: int,
    draft: str,
    context_window: int | None,
    auto_compact_threshold: float,
    is_compacted: bool = False,
    usage_source: str = "provider_usage",
) -> ContextUsage:
    """Build context usage from the latest provider-reported model usage.

    Provider-reported input tokens are the best available baseline for the
    full prompt the runtime actually sent, including system prompt, tool
    schemas, tool results, and media references. Output tokens are excluded.
    The current draft is still local, so only that increment is estimated.
    """

    baseline_tokens = max(measured_input_tokens, 0)
    draft_tokens = _count([HumanMessage(content=draft)]) if draft else 0
    estimated_prompt_tokens = baseline_tokens + draft_tokens

    if context_window is None:
        remaining_tokens = None
        usage_ratio = None
    else:
        remaining_tokens = max(context_window - estimated_prompt_tokens, 0)
        usage_ratio = estimated_prompt_tokens / context_window

    return ContextUsage(
        estimated_prompt_tokens=estimated_prompt_tokens,
        history_tokens=baseline_tokens,
        draft_tokens=draft_tokens,
        system_tokens=0,
        context_window=context_window,
        remaining_tokens=remaining_tokens,
        usage_ratio=usage_ratio,
        auto_compact_threshold=auto_compact_threshold,
        is_compacted=is_compacted,
        is_estimate=bool(draft),
        usage_source=usage_source,
    )
