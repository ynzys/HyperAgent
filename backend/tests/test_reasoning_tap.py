"""Reasoning tap: read provider reasoning fields without changing the stream."""

from __future__ import annotations

import json
import gzip

import httpx
import pytest

from app.reasoning_tap import ReasoningStreamParser, ReasoningTap


def sse(*payloads: dict) -> bytes:
    return b"".join(f"data: {json.dumps(payload)}\n\n".encode() for payload in payloads) + b"data: [DONE]\n\n"


def sse_response(body: bytes, content_type: str = "text/event-stream") -> httpx.Response:
    """A streaming response: buffered content would bypass the stream wrapper."""

    return httpx.Response(200, headers={"content-type": content_type}, stream=httpx.ByteStream(body))


class ChunkedByteStream(httpx.SyncByteStream):
    def __init__(self, *chunks: bytes) -> None:
        self.chunks = chunks

    def __iter__(self):
        yield from self.chunks

    def close(self) -> None:
        pass


def test_tap_reads_reasoning_content_from_a_delta():
    captured: list[str] = []
    tap = ReasoningStreamParser(captured.append)

    tap.feed(sse(
        {"choices": [{"delta": {"reasoning_content": "weighing "}}]},
        {"choices": [{"delta": {"reasoning_content": "the options"}}]},
        {"choices": [{"delta": {"content": "Answer"}}]},
    ))

    assert "".join(captured) == "weighing the options"
    assert tap.captured is True


def test_tap_ignores_content_and_unparsable_lines():
    captured: list[str] = []
    tap = ReasoningStreamParser(captured.append)

    tap.feed(b": keep-alive\n\ndata: not-json\n\n")
    tap.feed(sse({"choices": [{"delta": {"content": "only visible text"}}]}))

    assert captured == []
    assert tap.captured is False


def test_diagnostic_summary_records_event_shapes_without_text():
    parser = ReasoningStreamParser(lambda _text: None)
    parser.feed(sse(
        {"type": "response.reasoning_summary_text.delta", "delta": "private summary text"},
        {"type": "response.output_text.delta", "delta": "visible answer text"},
    ))

    summary = parser.diagnostic_summary()
    serialized = json.dumps(summary)

    assert summary["event_counts"] == {
        "response.output_text.delta": 1,
        "response.reasoning_summary_text.delta": 1,
    }
    assert summary["reasoning_fragments_published"] == 1
    assert summary["reasoning_characters_published"] == len("private summary text")
    assert "delta" in summary["event_shapes"]["response.reasoning_summary_text.delta"]
    assert "private summary text" not in serialized
    assert "visible answer text" not in serialized


def test_diagnostic_summary_reports_anthropic_thinking_shapes_without_text():
    parser = ReasoningStreamParser(lambda _text: None)
    parser.feed(sse(
        {"type": "content_block_start", "content_block": {"type": "thinking", "thinking": "initial private text"}},
        {"type": "content_block_delta", "delta": {"type": "thinking_delta", "thinking": "streamed private text"}},
        {"type": "content_block_delta", "delta": {"type": "vendor_thinking_delta", "thinking": ""}},
    ))

    summary = parser.diagnostic_summary()
    serialized = json.dumps(summary)

    assert summary["anthropic_delta_types"] == {"thinking_delta": 1, "vendor_thinking_delta": 1}
    assert summary["anthropic_thinking_value_shapes"] == {"string_empty": 1, "string_nonempty": 1}
    assert summary["anthropic_thinking_characters"] == len("streamed private text")
    assert summary["anthropic_content_block_thinking_shapes"] == {"string_nonempty": 1}
    assert summary["anthropic_content_block_thinking_characters"] == len("initial private text")
    assert "private text" not in serialized


def test_tap_reads_nested_and_alternative_reasoning_shapes():
    captured: list[str] = []
    tap = ReasoningStreamParser(captured.append)

    tap.feed(sse(
        {"choices": [{"delta": {"reasoning": {"text": "gateway "}}}]},
        {"choices": [{"message": {"thinking": "final"}}]},
        {"reasoning_content": "top-level"},
    ))

    assert "".join(captured) == "gateway finaltop-level"


def test_tap_handles_chunks_split_across_reads():
    captured: list[str] = []
    tap = ReasoningStreamParser(captured.append)
    body = sse({"choices": [{"delta": {"reasoning_content": "split reasoning"}}]})

    for index in range(0, len(body), 7):
        tap.feed(body[index:index + 7])

    assert "".join(captured) == "split reasoning"


def test_tap_reads_anthropic_thinking_deltas():
    captured: list[str] = []
    tap = ReasoningStreamParser(captured.append)

    tap.feed(sse(
        {"type": "message_start", "message": {"id": "msg-1"}},
        {"type": "content_block_delta", "index": 0, "delta": {"type": "thinking_delta", "thinking": "weighing "}},
        {"type": "content_block_delta", "index": 0, "delta": {"type": "thinking_delta", "thinking": "the options"}},
        {"type": "content_block_delta", "index": 1, "delta": {"type": "text_delta", "text": "Answer"}},
        {"type": "message_stop"},
    ))

    assert "".join(captured) == "weighing the options"


def test_tap_reads_anthropic_thinking_field_with_unrecognized_delta_type():
    captured: list[str] = []
    tap = ReasoningStreamParser(captured.append)

    tap.feed(sse({
        "type": "content_block_delta",
        "delta": {"type": "thinking_text_delta", "thinking": "thinking from gateway"},
    }))

    assert captured == ["thinking from gateway"]


def test_tap_reads_responses_api_reasoning_deltas():
    captured: list[str] = []
    tap = ReasoningStreamParser(captured.append)

    tap.feed(sse(
        {"type": "response.created", "response": {"id": "resp-1"}},
        {"type": "response.reasoning_text.delta", "delta": "The user", "output_index": 0},
        {"type": "response.reasoning_text.delta", "delta": " asks for files", "output_index": 0},
        {"type": "response.output_text.delta", "delta": "Here you go"},
        {"type": "response.completed", "response": {"id": "resp-1"}},
    ))

    assert "".join(captured) == "The user asks for files"
    assert tap.captured is True


def test_tap_reads_responses_api_reasoning_done_when_no_delta_was_sent():
    captured: list[str] = []
    tap = ReasoningStreamParser(captured.append)

    tap.feed(sse({
        "type": "response.reasoning_text.done",
        "item_id": "reasoning-1",
        "output_index": 0,
        "text": "Full thought only available at completion",
    }))

    assert captured == ["Full thought only available at completion"]


def test_tap_does_not_duplicate_responses_api_reasoning_done_after_deltas():
    captured: list[str] = []
    tap = ReasoningStreamParser(captured.append)

    tap.feed(sse(
        {"type": "response.reasoning_text.delta", "item_id": "reasoning-1", "output_index": 0, "delta": "first "},
        {"type": "response.reasoning_text.delta", "item_id": "reasoning-1", "output_index": 0, "delta": "second"},
        {"type": "response.reasoning_text.done", "item_id": "reasoning-1", "output_index": 0, "text": "first second"},
    ))

    assert captured == ["first ", "second"]


def test_tap_reads_responses_api_reasoning_summaries():
    captured: list[str] = []
    tap = ReasoningStreamParser(captured.append)

    tap.feed(sse(
        {"type": "response.reasoning_summary_text.delta", "delta": "summary part"},
    ))

    assert "".join(captured) == "summary part"


def test_tap_reads_reasoning_content_blocks_in_openai_compatible_deltas():
    captured: list[str] = []
    parser = ReasoningStreamParser(captured.append)

    parser.feed(sse({
        "choices": [{
            "delta": {
                "content": [
                    {"type": "reasoning", "reasoning": "block thought"},
                    {"type": "text", "text": "visible reply"},
                ],
            },
        }],
    }))

    assert captured == ["block thought"]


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


def test_response_hook_logs_metadata_only_and_handles_response_without_request(caplog):
    captured: list[str] = []
    tap = ReasoningTap(captured.append, run_id="run-123")
    secret_text = "do not write this private thought to logs"
    response = sse_response(sse({
        "type": "response.reasoning_summary_text.delta",
        "delta": secret_text,
    }))

    with caplog.at_level("WARNING", logger="hydroagent.reasoning_tap"):
        tap.response_hook(response)
        received = b"".join(response.iter_bytes())
        response.close()

    assert received
    diagnostics = [record.getMessage() for record in caplog.records if "model_sse_diagnostic" in record.getMessage()]
    assert len(diagnostics) == 1
    assert "run_id=run-123" in diagnostics[0]
    assert "tap_installed=True" in diagnostics[0]
    assert "response.reasoning_summary_text.delta" in diagnostics[0]
    assert f'"reasoning_characters_published": {len(secret_text)}' in diagnostics[0]
    assert secret_text not in diagnostics[0]


def test_response_hook_taps_decoded_gzip_sse_bytes():
    captured: list[str] = []
    tap = ReasoningTap(captured.append)
    body = sse({"type": "response.reasoning_summary_text.delta", "delta": "compressed thought"})
    response = httpx.Response(
        200,
        headers={"content-type": "text/event-stream", "content-encoding": "gzip"},
        stream=httpx.ByteStream(gzip.compress(body)),
    )

    tap.response_hook(response)
    received = b"".join(response.iter_bytes())

    assert received == body
    assert captured == ["compressed thought"]


def test_response_hook_keeps_concurrent_response_buffers_isolated():
    captured: list[str] = []
    tap = ReasoningTap(captured.append)
    first_body = sse({"choices": [{"delta": {"reasoning_content": "first response"}}]})
    split = first_body.index(b'"reasoning_content"') + 10
    first = httpx.Response(
        200,
        headers={"content-type": "text/event-stream"},
        stream=ChunkedByteStream(first_body[:split], first_body[split:]),
    )
    second = sse_response(sse({"choices": [{"delta": {"reasoning_content": "second response"}}]}))
    tap.response_hook(first)
    tap.response_hook(second)

    first_chunks = iter(first.iter_bytes())
    second_chunks = iter(second.iter_bytes())
    next(first_chunks)
    next(second_chunks)
    list(first_chunks)
    list(second_chunks)

    assert captured == ["second response", "first response"]


def test_response_hook_skips_non_streaming_responses():
    captured: list[str] = []
    tap = ReasoningTap(captured.append)

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, headers={"content-type": "application/json"}, json={"choices": []})
    with httpx.Client(transport=httpx.MockTransport(handler), event_hooks={"response": [tap.response_hook]}) as client:
        client.post("https://example.test/chat/completions")

    assert captured == []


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
