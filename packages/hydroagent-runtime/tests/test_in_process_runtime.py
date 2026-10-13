import asyncio

import pytest

from hydroagent_runtime import (
    ApprovalDecisionRequest,
    CreateSessionRequest,
    InProcessRuntime,
    RuntimeConfig,
    StartRunRequest,
)


async def _session(runtime: InProcessRuntime) -> str:
    return (await runtime.create_session(CreateSessionRequest())).session_id


@pytest.mark.asyncio
async def test_headless_runtime_persists_events_and_supports_replay(tmp_path):
    async def executor(context):
        await context.emit("message.delta", {"text": "hello"})

    runtime = InProcessRuntime(RuntimeConfig(tmp_path / "runtime"), executor)
    await runtime.start()
    session_id = await _session(runtime)
    run = await runtime.start_run(StartRunRequest(session_id, "hi", "specialist"))

    events = [event async for event in runtime.subscribe_events(run.run_id)]
    assert [event.event_type for event in events] == ["run.started", "message.delta", "run.succeeded"]
    assert [event.sequence for event in events] == [1, 2, 3]
    assert (await runtime.get_run(run.run_id)).status == "succeeded"

    replayed = [event async for event in runtime.subscribe_events(run.run_id, after=1)]
    assert [event.event_type for event in replayed] == ["message.delta", "run.succeeded"]
    await runtime.close()


@pytest.mark.asyncio
async def test_idempotency_key_returns_the_same_run(tmp_path):
    async def executor(context):
        await context.emit("message.completed", {"text": "done"})

    runtime = InProcessRuntime(RuntimeConfig(tmp_path), executor)
    await runtime.start()
    session_id = await _session(runtime)
    request = StartRunRequest(session_id, "hi", "agent", idempotency_key="request-1")
    first = await runtime.start_run(request)
    second = await runtime.start_run(request)
    assert first.run_id == second.run_id
    await runtime.close()


@pytest.mark.asyncio
async def test_cancel_transitions_a_running_run(tmp_path):
    started = asyncio.Event()

    async def executor(context):
        started.set()
        await asyncio.Event().wait()

    runtime = InProcessRuntime(RuntimeConfig(tmp_path), executor)
    await runtime.start()
    session_id = await _session(runtime)
    run = await runtime.start_run(StartRunRequest(session_id, "hi", "agent"))
    await started.wait()
    await runtime.cancel_run(run.run_id)
    assert (await runtime.get_run(run.run_id)).status == "cancelled"
    await runtime.close()


@pytest.mark.asyncio
async def test_approval_pauses_and_resumes_executor(tmp_path):
    async def executor(context):
        approved = await context.request_approval("publish", "Publish the report")
        await context.emit("message.completed", {"approved": approved})

    runtime = InProcessRuntime(RuntimeConfig(tmp_path), executor)
    await runtime.start()
    session_id = await _session(runtime)
    run = await runtime.start_run(StartRunRequest(session_id, "hi", "agent"))
    stream = runtime.subscribe_events(run.run_id)
    started = await stream.__anext__()
    requested = await stream.__anext__()
    assert started.event_type == "run.started"
    assert requested.event_type == "approval.requested"
    await runtime.decide_approval(ApprovalDecisionRequest(requested.data["approval_id"], True))
    remaining = [event async for event in stream]
    assert [event.event_type for event in remaining] == ["approval.decided", "message.completed", "run.succeeded"]
    await runtime.close()
