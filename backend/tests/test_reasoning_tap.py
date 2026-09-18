"""Reasoning tap: read provider reasoning fields without changing the stream."""

from __future__ import annotations

import json

import httpx
import pytest

from app.reasoning_tap import ReasoningTap


def sse(*payloads: dict) -> bytes:
    return b"".join(f"data: {json.dumps(payload)}\n\n".encode() for payload in payloads) + b"data: [DONE]\n\n"


def sse_response(body: bytes, content_type: str = "text/event-stream") -> httpx.Response:
    """A streaming response: buffered content would bypass the stream wrapper."""

    return httpx.Response(200, headers={"content-type": content_type}, stream=httpx.ByteStream(body))


def test_tap_reads_reasoning_content_from_a_delta():
    captured: list[str] = []
    tap = ReasoningTap(captured.append)

    tap.feed(sse(
        {"choices": [{"delta": {"reasoning_content": "weighing "}}]},
        {"choices": [{"delta": {"reasoning_content": "the options"}}]},
        {"choices": [{"delta": {"content": "Answer"}}]},
    ))

    assert "".join(captured) == "weighing the options"
    assert tap.captured is True


def test_tap_ignores_content_and_unparsable_lines():
    captured: list[str] = []
    tap = ReasoningTap(captured.append)

    tap.feed(b": keep-alive\n\ndata: not-json\n\n")
    tap.feed(sse({"choices": [{"delta": {"content": "only visible text"}}]}))

    assert captured == []
    assert tap.captured is False


def test_tap_reads_nested_and_alternative_reasoning_shapes():
    captured: list[str] = []
    tap = ReasoningTap(captured.append)

    tap.feed(sse(
        {"choices": [{"delta": {"reasoning": {"text": "gateway "}}}]},
        {"choices": [{"message": {"thinking": "final"}}]},
        {"reasoning_content": "top-level"},
    ))

    assert "".join(captured) == "gateway finaltop-level"


def test_tap_handles_chunks_split_across_reads():
    captured: list[str] = []
    tap = ReasoningTap(captured.append)
    body = sse({"choices": [{"delta": {"reasoning_content": "split reasoning"}}]})

    for index in range(0, len(body), 7):
        tap.feed(body[index:index + 7])

    assert "".join(captured) == "split reasoning"


def test_tap_reads_anthropic_thinking_deltas():
    captured: list[str] = []
    tap = ReasoningTap(captured.append)

    tap.feed(sse(
        {"type": "message_start", "message": {"id": "msg-1"}},
        {"type": "content_block_delta", "index": 0, "delta": {"type": "thinking_delta", "thinking": "weighing "}},
        {"type": "content_block_delta", "index": 0, "delta": {"type": "thinking_delta", "thinking": "the options"}},
        {"type": "content_block_delta", "index": 1, "delta": {"type": "text_delta", "text": "Answer"}},
        {"type": "message_stop"},
    ))

    assert "".join(captured) == "weighing the options"


def test_tap_reads_responses_api_reasoning_deltas():
    captured: list[str] = []
    tap = ReasoningTap(captured.append)

    tap.feed(sse(
        {"type": "response.created", "response": {"id": "resp-1"}},
        {"type": "response.reasoning_text.delta", "delta": "The user", "output_index": 0},
        {"type": "response.reasoning_text.delta", "delta": " asks for files", "output_index": 0},
        {"type": "response.output_text.delta", "delta": "Here you go"},
        {"type": "response.completed", "response": {"id": "resp-1"}},
    ))

    assert "".join(captured) == "The user asks for files"
    assert tap.captured is True


def test_tap_reads_responses_api_reasoning_summaries():
    captured: list[str] = []
    tap = ReasoningTap(captured.append)

    tap.feed(sse(
        {"type": "response.reasoning_summary_text.delta", "delta": "summary part"},
    ))

    assert "".join(captured) == "summary part"


def test_response_hook_passes_bytes_through_and_taps_them():
    captured: list[str] = []
    tap = ReasoningTap(captured.append)
    body = sse(
        {"choices": [{"delta": {"reasoning_content": "thinking hard"}}]},
        {"choices": [{"delta": {"content": "done"}}]},
    )

    def handler(_request: httpx.Request) -> httpx.Response:
        return sse_response(body)

    with httpx.Client(transport=httpx.MockTransport(handler), event_hooks={"response": [tap.response_hook]}) as client:
        with client.stream("POST", "https://example.test/chat/completions") as response:
            received = b"".join(response.iter_bytes())

    assert received == body, "the tap must not alter the body"
    assert "".join(captured) == "thinking hard"


def test_response_hook_skips_non_streaming_responses():
    captured: list[str] = []
    tap = ReasoningTap(captured.append)

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, headers={"content-type": "application/json"}, json={"choices": []})
    with httpx.Client(transport=httpx.MockTransport(handler), event_hooks={"response": [tap.response_hook]}) as client:
        client.post("https://example.test/chat/completions")

    assert captured == []
    assert tap.captured is False


def test_tap_never_breaks_the_stream_when_the_sink_raises():
    def explode(_text: str) -> None:
        raise RuntimeError("sink failure")

    tap = ReasoningTap(explode)
    body = sse({"choices": [{"delta": {"reasoning_content": "boom"}}]})

    def handler(_request: httpx.Request) -> httpx.Response:
        return sse_response(body)

    with httpx.Client(transport=httpx.MockTransport(handler), event_hooks={"response": [tap.response_hook]}) as client:
        with client.stream("POST", "https://example.test/chat/completions") as response:
            received = b"".join(response.iter_bytes())

    assert received == body


@pytest.mark.parametrize("content_type", ["text/event-stream", "text/event-stream; charset=utf-8"])
def test_tap_matches_sse_content_type_variants(content_type: str):
    captured: list[str] = []
    tap = ReasoningTap(captured.append)
    body = sse({"choices": [{"delta": {"reasoning_content": "matched"}}]})

    def handler(_request: httpx.Request) -> httpx.Response:
        return sse_response(body, content_type)

    with httpx.Client(transport=httpx.MockTransport(handler), event_hooks={"response": [tap.response_hook]}) as client:
        with client.stream("POST", "https://example.test/chat/completions") as response:
            response.read()

    assert "".join(captured) == "matched"
