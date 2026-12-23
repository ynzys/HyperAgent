import asyncio

import pytest

from app.models import ApprovalDecision, RunStatus, RuntimeEvent
from app.service import _AssistantReplayFilter
from test_tool_run_lifecycle import tool_runtime, wait_for


def test_assistant_replay_filter_skips_only_an_exact_prefix_across_chunks():
    replay = _AssistantReplayFilter("Earlier assistant reply")

    assert replay.feed("Earlier ") is None
    assert replay.feed("assistant ") is None
    assert replay.feed("replyNew continuation") == "New continuation"
    assert replay.finish() == ""


def test_assistant_replay_filter_keeps_new_text_when_prefix_mismatches():
    replay = _AssistantReplayFilter("Earlier assistant reply")

    assert replay.feed("Earlier ") is None
    assert replay.feed("new assistant reply") == "Earlier new assistant reply"
    assert replay.feed(" and more") == " and more"


def test_assistant_replay_filter_keeps_incomplete_text_when_stream_moves_on():
    replay = _AssistantReplayFilter("Earlier assistant reply")

    assert replay.feed("Earlier assistant") is None
    assert replay.finish() == "Earlier assistant"
    assert replay.feed("New reply") == "New reply"


@pytest.mark.parametrize(
    ("resumed_chunks", "expected_new_reply"),
    [
        (["Page ", "session expired, reopen"], "Page session expired, reopen"),
        (["First", " replyNew continuation"], "New continuation"),
    ],
)
def test_approval_resume_keeps_persisted_messages_and_run_events_in_sync(
    tmp_path, resumed_chunks, expected_new_reply
):
    service, store, _, conversation, _ = tool_runtime(tmp_path)

    class Adapter:
        def effective_context(self, _thread_id):
            return None

        async def start(self, request):
            if request.resume is None:
                yield RuntimeEvent(kind="assistant_delta", payload={"text": "First reply"})
                yield RuntimeEvent(kind="tool_interrupt", payload={
                    "interrupt_id": "approval-1",
                    "interrupt": {"action_requests": [{"name": "browser_screenshot", "args": {}}]},
                })
                return
            for text in resumed_chunks:
                yield RuntimeEvent(kind="assistant_delta", payload={"text": text})
            yield RuntimeEvent(kind="completed")

    service.adapter = Adapter()

    async def scenario():
        _, run, _ = await service.start(conversation.id, "Take a screenshot")
        await wait_for(lambda: store.run(run.id).status is RunStatus.WAITING_APPROVAL)
        approval = store.conversation_detail(conversation.id).approvals[0]
        await service.decide_approval(approval.id, ApprovalDecision.APPROVE)
        await wait_for(lambda: store.run(run.id).status is RunStatus.SUCCEEDED)

        detail = store.conversation_detail(conversation.id)
        messages = [message.content for message in detail.messages if message.run_id == run.id and message.role == "assistant"]
        event_text = "".join(
            payload["text"]
            for kind, payload in store.events_for_run(run.id)
            if kind == "assistant_delta"
        )
        assert messages == ["First reply", expected_new_reply]
        assert event_text == "".join(messages)

    asyncio.run(scenario())
