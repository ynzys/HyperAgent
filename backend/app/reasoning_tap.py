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
from collections import Counter
from collections.abc import Callable, Iterator
from typing import Any

import httpx
from .product import LOGGER_NAME

logger = logging.getLogger(f"{LOGGER_NAME}.reasoning_tap")

SSE_CONTENT_TYPE = "text/event-stream"

# Provider field names that carry reasoning inside a streaming delta. The list is
# transport-level, not model-level: any endpoint that streams one of these is
# covered without naming the model.
REASONING_FIELDS = ("reasoning_content", "reasoning", "thinking")
REASONING_BLOCK_TYPES = {"thinking", "reasoning", "reasoning_content"}

# OpenAI's Responses wire format streams reasoning as its own event kind, with
# the text in `delta` instead of a named field.
RESPONSES_REASONING_DELTA_TYPES = (
    "response.reasoning_text.delta",
    "response.reasoning_summary_text.delta",
    "response.reasoning_summary.delta",
)
RESPONSES_REASONING_DONE_TYPES = (
    "response.reasoning_text.done",
    "response.reasoning_summary_text.done",
    "response.reasoning_summary.done",
)

# Anthropic's wire format streams thinking inside a generic content-block delta:
# {"type": "content_block_delta", "delta": {"type": "thinking_delta", "thinking": "..."}}
ANTHROPIC_THINKING_DELTA_TYPES = ("thinking_delta", "reasoning_delta")

# Some gateways nest the text one level down, e.g. {"reasoning": {"text": "..."}}.
REASONING_TEXT_KEYS = ("text", "content", "value")
_MAX_DIAGNOSTIC_EVENT_TYPES = 32
_MAX_DIAGNOSTIC_SHAPE_PATHS = 64


def _shape_paths(value: Any, prefix: str = "", depth: int = 0) -> Iterator[str]:
    """Yield bounded JSON key paths without retaining or exposing field values."""

    if depth >= 3:
        return
    if isinstance(value, dict):
        for key, nested in list(value.items())[:32]:
            path = f"{prefix}.{key}" if prefix else str(key)
            yield path[:160]
            if isinstance(nested, (dict, list)):
                yield from _shape_paths(nested, path, depth + 1)
    elif isinstance(value, list):
        for nested in value[:2]:
            if isinstance(nested, (dict, list)):
                yield from _shape_paths(nested, f"{prefix}[]", depth + 1)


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


def _reasoning_blocks(value: Any) -> str:
    if not isinstance(value, list):
        return ""
    parts: list[str] = []
    for block in value:
        if not isinstance(block, dict) or block.get("type") not in REASONING_BLOCK_TYPES:
            continue
        for key in ("thinking", "reasoning_content", "reasoning", "text", "content"):
            text = _text_of(block.get(key))
            if text:
                parts.append(text)
                break
    return "".join(parts)


def _reasoning_from_event(event: Any) -> str:
    """Read reasoning text from one parsed SSE payload."""

    if not isinstance(event, dict):
        return ""
    parts: list[str] = []
    event_type = event.get("type")
    if isinstance(event_type, str) and event_type in RESPONSES_REASONING_DELTA_TYPES:
        parts.append(_text_of(event.get("delta")))
    elif isinstance(event_type, str) and event_type in RESPONSES_REASONING_DONE_TYPES:
        parts.append(_text_of(event.get("text") or event.get("summary") or event.get("delta")))
    if event_type == "content_block_delta":
        delta = event.get("delta")
        if isinstance(delta, dict):
            if delta.get("type") in ANTHROPIC_THINKING_DELTA_TYPES or "thinking" in delta:
                parts.append(_text_of(delta.get("thinking") or delta.get("reasoning") or delta.get("text")))
    parts.append(_reasoning_blocks(event.get("content")))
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
                parts.append(_reasoning_blocks(block.get("content")))
    return "".join(parts)


class ReasoningStreamParser:
    """Parse one model response's SSE stream for provider reasoning."""

    def __init__(self, publish: Callable[[str], None]) -> None:
        self._publish = publish
        self._buffer = b""
        self._captured = False
        self._responses_reasoning: dict[str, str] = {}
        self._event_counts: Counter[str] = Counter()
        self._event_shapes: dict[str, set[str]] = {}
        self._anthropic_delta_types: Counter[str] = Counter()
        self._anthropic_thinking_value_shapes: Counter[str] = Counter()
        self._anthropic_thinking_characters = 0
        self._anthropic_content_block_thinking_shapes: Counter[str] = Counter()
        self._anthropic_content_block_thinking_characters = 0
        self._parsed_events = 0
        self._invalid_json_events = 0
        self._reasoning_fragments_published = 0
        self._reasoning_characters_published = 0

    @staticmethod
    def _responses_reasoning_key(event: dict[str, Any]) -> str:
        event_type = str(event.get("type", "response.reasoning_text"))
        stream_kind = event_type.removesuffix(".delta").removesuffix(".done")
        item_id = event.get("item_id")
        if not isinstance(item_id, str) or not item_id:
            item_id = str(event.get("output_index", "default"))
        return f"{stream_kind}:{item_id}"

    @property
    def captured(self) -> bool:
        """Whether the current model response delivered reasoning from the wire."""

        return self._captured

    def diagnostic_summary(self) -> dict[str, Any]:
        """Return event metadata only, never model-generated text."""

        return {
            "parsed_events": self._parsed_events,
            "invalid_json_events": self._invalid_json_events,
            "event_counts": dict(sorted(self._event_counts.items())),
            "event_shapes": {
                event_type: sorted(paths)
                for event_type, paths in sorted(self._event_shapes.items())
            },
            "anthropic_delta_types": dict(sorted(self._anthropic_delta_types.items())),
            "anthropic_thinking_value_shapes": dict(sorted(self._anthropic_thinking_value_shapes.items())),
            "anthropic_thinking_characters": self._anthropic_thinking_characters,
            "anthropic_content_block_thinking_shapes": dict(sorted(self._anthropic_content_block_thinking_shapes.items())),
            "anthropic_content_block_thinking_characters": self._anthropic_content_block_thinking_characters,
            "reasoning_fragments_published": self._reasoning_fragments_published,
            "reasoning_characters_published": self._reasoning_characters_published,
        }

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
            self._invalid_json_events += 1
            return
        self._record_event_shape(event)
        text = _reasoning_from_event(event)
        event_type = event.get("type") if isinstance(event, dict) else None
        if isinstance(event_type, str) and event_type in RESPONSES_REASONING_DELTA_TYPES and text:
            key = self._responses_reasoning_key(event)
            self._responses_reasoning[key] = self._responses_reasoning.get(key, "") + text
        elif isinstance(event_type, str) and event_type in RESPONSES_REASONING_DONE_TYPES and text:
            key = self._responses_reasoning_key(event)
            streamed_text = self._responses_reasoning.get(key, "")
            if streamed_text and text.startswith(streamed_text):
                text = text[len(streamed_text):]
            elif streamed_text:
                # The final event repeats the complete item. If a provider
                # transforms it unexpectedly, avoid duplicating emitted text.
                text = ""
        if not text:
            return
        self._captured = True
        self._reasoning_fragments_published += 1
        self._reasoning_characters_published += len(text)
        self._publish(text)

    def _record_event_shape(self, event: Any) -> None:
        self._parsed_events += 1
        if not isinstance(event, dict):
            event_type = "<non-object>"
        else:
            raw_event_type = event.get("type")
            event_type = raw_event_type[:120] if isinstance(raw_event_type, str) else "<missing-type>"
            if event_type == "content_block_delta":
                delta = event.get("delta")
                if isinstance(delta, dict):
                    delta_type = delta.get("type")
                    self._anthropic_delta_types[str(delta_type)[:120] if delta_type is not None else "<missing-type>"] += 1
                    if "thinking" in delta:
                        value = delta["thinking"]
                        if isinstance(value, str):
                            shape = "string_nonempty" if value else "string_empty"
                            self._anthropic_thinking_characters += len(value)
                        elif value is None:
                            shape = "null"
                        else:
                            shape = type(value).__name__
                        self._anthropic_thinking_value_shapes[shape] += 1
            elif event_type == "content_block_start":
                content_block = event.get("content_block")
                if isinstance(content_block, dict) and "thinking" in content_block:
                    value = content_block["thinking"]
                    if isinstance(value, str):
                        shape = "string_nonempty" if value else "string_empty"
                        self._anthropic_content_block_thinking_characters += len(value)
                    elif value is None:
                        shape = "null"
                    else:
                        shape = type(value).__name__
                    self._anthropic_content_block_thinking_shapes[shape] += 1
        if event_type not in self._event_counts and len(self._event_counts) >= _MAX_DIAGNOSTIC_EVENT_TYPES:
            event_type = "<other-event-types>"
        self._event_counts[event_type] += 1
        paths = self._event_shapes.setdefault(event_type, set())
        if len(paths) >= _MAX_DIAGNOSTIC_SHAPE_PATHS:
            return
        for path in _shape_paths(event):
            paths.add(path)
            if len(paths) >= _MAX_DIAGNOSTIC_SHAPE_PATHS:
                break


class ReasoningTap:
    """Install an independent reasoning parser on each streaming response."""

    def __init__(self, publish: Callable[[str], None], *, run_id: str | None = None) -> None:
        self._publish = publish
        self._run_id = run_id

    def _log_response_diagnostic(
        self,
        response: httpx.Response,
        *,
        tap_installed: bool,
        parser: ReasoningStreamParser | None = None,
        stream_end: str | None = None,
    ) -> None:
        try:
            request = response.request
        except RuntimeError:
            request = None
        request_url = request.url if request is not None else None
        request_target = (
            f"{request_url.host}{request_url.path}"
            if request_url is not None
            else "<unknown>"
        )
        request_id = (
            response.headers.get("x-request-id")
            or response.headers.get("openai-request-id")
            or response.headers.get("request-id")
        )
        logger.warning(
            "model_sse_diagnostic run_id=%s status=%s content_type=%s content_encoding=%s stream_type=%s "
            "tap_installed=%s request_target=%s request_id=%s stream_end=%s details=%s",
            self._run_id or "<unknown>",
            response.status_code,
            response.headers.get("content-type", ""),
            response.headers.get("content-encoding", "identity"),
            type(response.stream).__name__,
            tap_installed,
            request_target,
            request_id or "<unavailable>",
            stream_end or "<not-started>",
            json.dumps(parser.diagnostic_summary(), ensure_ascii=False, sort_keys=True) if parser else "{}",
        )

    def response_hook(self, response: httpx.Response) -> None:
        """httpx response hook: tap SSE bodies without changing them.

        Only the sync stream is wrapped: the model transport is a sync ``httpx.Client``
        (an async one exists solely for MCP loopback, which installs no hook).
        """

        content_type = response.headers.get("content-type", "")
        if SSE_CONTENT_TYPE not in content_type:
            self._log_response_diagnostic(response, tap_installed=False)
            return
        stream = response.stream
        if isinstance(stream, httpx.SyncByteStream):
            parser = ReasoningStreamParser(self._publish)
            original_iter_bytes = response.iter_bytes
            reported = False

            def report(stream_end: str) -> None:
                nonlocal reported
                if reported:
                    return
                reported = True
                self._log_response_diagnostic(
                    response,
                    tap_installed=True,
                    parser=parser,
                    stream_end=stream_end,
                )

            def iter_bytes_with_tap(chunk_size: int | None = None) -> Iterator[bytes]:
                try:
                    for chunk in original_iter_bytes(chunk_size):
                        try:
                            parser.feed(chunk)
                        except Exception:  # noqa: BLE001 - tapping must never break the stream
                            logger.debug("Reasoning tap failed to read a decoded chunk", exc_info=True)
                        yield chunk
                except GeneratorExit:
                    report("iteration_closed")
                    raise
                except Exception:
                    report("iteration_error")
                    raise
                else:
                    report("iteration_complete")

            response.iter_bytes = iter_bytes_with_tap  # type: ignore[method-assign]
        else:
            self._log_response_diagnostic(response, tap_installed=False)
