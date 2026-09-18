"""Recover provider reasoning that the OpenAI-compatible client drops.

``langchain-openai`` maps only the OpenAI delta fields, so a provider that
streams ``reasoning_content`` (DeepSeek, vLLM, LM Studio, Ollama, gateways)
loses the reasoning before the Runtime ever sees it — the bytes are on the wire,
but the parsed message no longer carries them.

This tap reads the same bytes as they flow: it wraps the httpx response stream,
parses SSE ``data:`` lines, and forwards reasoning text to the Run. The body is
passed through untouched, so the model call behaves exactly as before and a
parse failure can only cost the reasoning line, never the reply.
"""

from __future__ import annotations

import json
import logging
from collections.abc import AsyncIterator, Callable, Iterator
from typing import Any

import httpx

logger = logging.getLogger(__name__)

SSE_CONTENT_TYPE = "text/event-stream"

# Provider field names that carry reasoning inside a streaming delta. The list is
# transport-level, not model-level: any endpoint that streams one of these is
# covered without naming the model.
REASONING_FIELDS = ("reasoning_content", "reasoning", "thinking")

# OpenAI's Responses wire format streams reasoning as its own event kind, with
# the text in `delta` instead of a named field.
RESPONSES_REASONING_DELTA_TYPES = (
    "response.reasoning_text.delta",
    "response.reasoning_summary_text.delta",
    "response.reasoning_summary.delta",
)

# Anthropic's wire format streams thinking inside a generic content-block delta:
# {"type": "content_block_delta", "delta": {"type": "thinking_delta", "thinking": "..."}}
ANTHROPIC_THINKING_DELTA_TYPES = ("thinking_delta", "reasoning_delta")

# Some gateways nest the text one level down, e.g. {"reasoning": {"text": "..."}}.
REASONING_TEXT_KEYS = ("text", "content", "value")


def _text_of(value: Any) -> str:
    """Read reasoning text from a provider field of unknown shape."""

    if isinstance(value, str):
        return value
    if isinstance(value, dict):
        for key in REASONING_TEXT_KEYS:
            nested = value.get(key)
            if isinstance(nested, str):
                return nested
        return ""
    if isinstance(value, list):
        parts: list[str] = []
        for item in value:
            text = _text_of(item)
            if text:
                parts.append(text)
        return "".join(parts)
    return ""


def _reasoning_from_event(event: Any) -> str:
    """Read reasoning text from one parsed SSE payload."""

    if not isinstance(event, dict):
        return ""
    parts: list[str] = []
    event_type = event.get("type")
    if isinstance(event_type, str) and event_type in RESPONSES_REASONING_DELTA_TYPES:
        parts.append(_text_of(event.get("delta")))
    if event_type == "content_block_delta":
        delta = event.get("delta")
        if isinstance(delta, dict) and delta.get("type") in ANTHROPIC_THINKING_DELTA_TYPES:
            parts.append(_text_of(delta.get("thinking") or delta.get("reasoning") or delta.get("text")))
    for field in REASONING_FIELDS:
        text = _text_of(event.get(field))
        if text:
            parts.append(text)
    choices = event.get("choices")
    if isinstance(choices, list):
        for choice in choices:
            if not isinstance(choice, dict):
                continue
            for container in ("delta", "message"):
                block = choice.get(container)
                if not isinstance(block, dict):
                    continue
                for field in REASONING_FIELDS:
                    text = _text_of(block.get(field))
                    if text:
                        parts.append(text)
    return "".join(parts)


class ReasoningTap:
    """Collect reasoning from a streaming response as its bytes pass through."""

    def __init__(self, publish: Callable[[str], None]) -> None:
        self._publish = publish
        self._buffer = b""
        self._captured = False

    @property
    def captured(self) -> bool:
        """Whether this Run already received reasoning from the wire."""

        return self._captured

    def feed(self, data: bytes) -> None:
        """Parse one chunk of an SSE body, forwarding any reasoning it carries."""

        if not data:
            return
        self._buffer += data
        while True:
            newline = self._buffer.find(b"\n")
            if newline < 0:
                break
            line, self._buffer = self._buffer[:newline], self._buffer[newline + 1:]
            self._handle_line(line)

    def _handle_line(self, raw_line: bytes) -> None:
        line = raw_line.strip()
        if not line.startswith(b"data:"):
            return
        payload = line[len(b"data:"):].strip()
        if not payload or payload == b"[DONE]":
            return
        try:
            event = json.loads(payload)
        except ValueError:
            # A truncated or non-JSON keep-alive line is not an error.
            return
        text = _reasoning_from_event(event)
        if not text:
            return
        self._captured = True
        self._publish(text)

    def response_hook(self, response: httpx.Response) -> None:
        """httpx response hook: tap SSE bodies without changing them."""

        content_type = response.headers.get("content-type", "")
        if SSE_CONTENT_TYPE not in content_type:
            return
        stream = response.stream
        if isinstance(stream, httpx.SyncByteStream):
            response.stream = _TappedSyncStream(stream, self.feed)
        elif isinstance(stream, httpx.AsyncByteStream):
            response.stream = _TappedAsyncStream(stream, self.feed)


class _TappedSyncStream(httpx.SyncByteStream):
    """Pass bytes through unchanged while feeding a tap."""

    def __init__(self, inner: httpx.SyncByteStream, tap: Callable[[bytes], None]) -> None:
        self._inner = inner
        self._on_chunk = tap

    def __iter__(self) -> Iterator[bytes]:
        for chunk in self._inner:
            try:
                self._on_chunk(chunk)
            except Exception:  # noqa: BLE001 - tapping must never break the stream
                logger.debug("Reasoning tap failed to read a chunk", exc_info=True)
            yield chunk

    def close(self) -> None:
        self._inner.close()


class _TappedAsyncStream(httpx.AsyncByteStream):
    """Async counterpart of :class:`_TappedSyncStream`."""

    def __init__(self, inner: httpx.AsyncByteStream, tap: Callable[[bytes], None]) -> None:
        self._inner = inner
        self._on_chunk = tap

    async def __aiter__(self) -> AsyncIterator[bytes]:
        async for chunk in self._inner:
            try:
                self._on_chunk(chunk)
            except Exception:  # noqa: BLE001 - tapping must never break the stream
                logger.debug("Reasoning tap failed to read a chunk", exc_info=True)
            yield chunk

    async def aclose(self) -> None:
        await self._inner.aclose()
