from __future__ import annotations

import asyncio
import importlib
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.models import ApprovalDecision, PermissionDecision, RunStatus, RuntimeEvent
from app.run_event_payloads import approval_tool_review_summaries, tool_action_summaries
from app.service import RuntimeService
from app.store import Store
from app.resource_management import SKILL_MANAGEMENT_CAPABILITY
from app.web_access import WEB_ACCESS_CAPABILITY
from app.web_research import WEB_RESEARCH_CAPABILITY
from app.product import env_name
from app.web_identity import WebIdentityStore


def test_approval_review_summaries_keep_full_redacted_commands():
    command = "set API_KEY=super-secret && " + ("echo detailed-step && " * 20) + "echo done"
    actions = [{"name": "execute", "args": {"command": command}}]

    timeline = tool_action_summaries(actions)
    review = approval_tool_review_summaries(actions)

    assert timeline[0]["details"][0]["label"] == "command"
    assert timeline[0]["details"][0]["value"].startswith("set API_KEY=[REDACTED]")
    assert timeline[0]["details"][0]["value"].endswith("...")
    assert len(timeline[0]["details"][0]["value"]) == 120
    assert review == [{
        "index": 1,
        "details": [{"label": "command", "value": "set API_KEY=[REDACTED] && " + ("echo detailed-step && " * 20) + "echo done"}],
    }]


def test_approval_review_shows_explicit_catalog_scope():
    review = approval_tool_review_summaries([{"name": "delete_skill", "args": {"scope": "global"}}])
    assert review == [{"index": 1, "details": [{"label": "scope", "value": "global"}]}]


def test_approval_review_summaries_redact_header_credentials():
    command = (
        'curl -H "X-API-Key: leaked-api-key" '
        '-H "Authorization: Bearer leaked-bearer" '
        '-H "Authorization: Basic leaked-basic" '
        '-Headers @{ "X-Api-Key" = "leaked-powershell"; Authorization = "Bearer leaked-powershell-bearer" }'
    )

    review = approval_tool_review_summaries([{"name": "execute", "args": {"command": command}}])
    redacted = review[0]["details"][0]["value"]

    assert "leaked-" not in redacted
    assert 'X-API-Key: [REDACTED]"' in redacted
    assert 'Authorization: Bearer [REDACTED]"' in redacted
    assert 'Authorization: Basic [REDACTED]"' in redacted
    assert '"X-Api-Key" = "[REDACTED]"' in redacted
    assert 'Authorization = "Bearer [REDACTED]"' in redacted


def test_tool_action_summaries_use_the_runtime_tool_source_mapping():
    summaries = tool_action_summaries(
        [{"name": "web_open", "args": {"url": "https://example.test"}}],
        tool_sources={"web_open": "builtin"},
    )

    assert summaries[0]["tool"] == {"name": "web_open", "source": "builtin"}


def test_web_access_run_snapshots_the_configured_search_budget(tmp_path: Path):
    service, store, _project, conversation, _adapter = tool_runtime(tmp_path)
    store.save_application_settings(web_search_max_calls_per_run=3)

    kind, _message, run = service._prepare_start(
        conversation.id,
        "Search the public web",
        (WEB_ACCESS_CAPABILITY,),
        (),
    )

    assert kind == "begin"
    assert run.capability_snapshot["builtin"] == {
        "version": "builtin_capability_refs.v1",
        "refs": [WEB_ACCESS_CAPABILITY],
    }
    assert run.capability_snapshot["web_access"] == {
        "version": "web_access.v2",
        "max_search_calls_per_run": 3,
        "search_provider": "deepseek",
    }

    store.save_application_settings(web_search_max_calls_per_run=7)
    assert store.run(run.id).capability_snapshot["web_access"]["max_search_calls_per_run"] == 3


def test_web_research_run_snapshots_its_independent_budget_and_model(tmp_path: Path):
    service, _store, _project, conversation, _adapter = tool_runtime(tmp_path)

    kind, _message, run = service._prepare_start(
        conversation.id,
        "Research the current options",
        (WEB_RESEARCH_CAPABILITY,),
        (),
    )

    assert kind == "begin"
    assert run.capability_snapshot["builtin"] == {
        "version": "builtin_capability_refs.v1",
        "refs": [WEB_RESEARCH_CAPABILITY],
    }
    assert run.capability_snapshot["web_research"] == {
        "version": "web_research.v1",
        "max_research_calls_per_run": 1,
        "model": "mini",
        "timeout_seconds": 300.0,
    }


def test_web_search_and_research_can_run_in_parallel_for_a_run(tmp_path: Path):
    service, store, _project, conversation, _adapter = tool_runtime(tmp_path)

    kind, _message, run = service._prepare_start(
        conversation.id,
        "Use every web tool",
        (WEB_ACCESS_CAPABILITY, WEB_RESEARCH_CAPABILITY),
        (),
    )

    assert kind == "begin"
    assert run.capability_snapshot["builtin"] == {
        "version": "builtin_capability_refs.v1",
        "refs": [WEB_ACCESS_CAPABILITY, WEB_RESEARCH_CAPABILITY],
    }
    snapshot = store.run(run.id).capability_snapshot
    assert snapshot["web_access"]["max_search_calls_per_run"] >= 1
    assert snapshot["web_research"] == {
        "version": "web_research.v1",
        "max_research_calls_per_run": 1,
        "model": "mini",
        "timeout_seconds": 300.0,
    }


class InterruptingAdapter:
    def __init__(self, pre_interrupt_text: str | None = None, repeat_interrupt_after_resume: bool = False) -> None:
        self.requests: list = []
        self.skill_resource_contents: list[str] = []
        self.pre_interrupt_text = pre_interrupt_text
        self.repeat_interrupt_after_resume = repeat_interrupt_after_resume

    def effective_context(self, _thread_id: str):
        return None

    async def start(self, request):
        self.requests.append(request)
        if request.skill_sources and request.skill_sources.enabled:
            resource = request.skill_sources.global_root / "release-notes" / "scripts" / "publish.cmd"
            self.skill_resource_contents.append(resource.read_text(encoding="utf-8"))
        if request.resume is None:
            if self.pre_interrupt_text is not None:
                yield RuntimeEvent(kind="assistant_delta", payload={"text": self.pre_interrupt_text})
            yield RuntimeEvent(
                kind="tool_interrupt",
                payload={
                    "interrupt_id": "interrupt-1",
                    "interrupt": {
                        "action_requests": [
                            {"name": "read_file", "args": {"file_path": "/README.md"}},
                            {"name": "glob", "args": {"pattern": "*.py", "path": "/"}},
                        ],
                    },
                },
            )
            return
        if self.pre_interrupt_text is not None:
            # Replay the pre-interrupt text that LangGraph would re-emit on resume
            yield RuntimeEvent(kind="assistant_delta", payload={"text": self.pre_interrupt_text})
        if self.repeat_interrupt_after_resume:
            yield RuntimeEvent(
                kind="tool.started",
                payload={
                    "version": "run_event.v1",
                    "tool": {"name": "read_file", "source": "deepagents.native"},
                    "call": {"id": "call-1", "index": 1},
                    "input": {"summary": "object keys: file_path"},
                },
            )
            yield RuntimeEvent(
                kind="tool.completed",
                payload={
                    "version": "run_event.v1",
                    "tool": {"name": "read_file", "source": "deepagents.native"},
                    "call": {"id": "call-1", "index": 1},
                    "output": {"summary": "object keys: path, truncated"},
                },
            )
            yield RuntimeEvent(
                kind="tool_interrupt",
                payload={
                    "interrupt_id": "interrupt-1",
                    "interrupt": {
                        "action_requests": [
                            {"name": "read_file", "args": {"file_path": "/README.md"}},
                        ],
                    },
                },
            )
            return
        yield RuntimeEvent(kind="assistant_delta", payload={"text": "Native tool decision resumed."})
        yield RuntimeEvent(kind="completed")


async def wait_for(predicate) -> None:
    for _ in range(100):
        if predicate():
            return
        await asyncio.sleep(0.01)
    raise AssertionError("condition was not met")


def test_prune_terminal_reasoning_drops_old_finished_run_reasoning(tmp_path: Path):
    from datetime import timedelta

    from app.models import RunStatus

    store = Store(tmp_path / "state" / "foundation.sqlite3")
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    project = store.open_project(str(workspace))
    conversation = store.create_conversation(project.id)
    _message, run = store.begin_run(conversation.id, "go", {"mode": "demo"})
    store.add_event(run.id, "assistant_reasoning", {"text": "kept while fresh"})
    store.add_event(run.id, "assistant_delta", {"text": "answer"})
    store.mark_run(run.id, RunStatus.SUCCEEDED)

    assert store.prune_terminal_reasoning() == 0
    assert [kind for kind, _payload in store.events_for_run(run.id)] == ["assistant_reasoning", "assistant_delta"]

    with store.transaction() as conn:
        conn.execute("UPDATE runs SET finished_at = ? WHERE id = ?", ("2000-01-01T00:00:00+00:00", run.id))

    assert store.prune_terminal_reasoning() == 1
    assert [kind for kind, _payload in store.events_for_run(run.id)] == ["assistant_delta"]
    assert store.prune_terminal_reasoning(max_age=timedelta(seconds=-1)) in {0, 1}


def test_reasoning_is_stored_as_events_and_stays_out_of_the_reply(tmp_path: Path):
    class ReasoningAdapter:
        def effective_context(self, _thread_id: str):
            return None

        async def start(self, _request):
            yield RuntimeEvent(kind="assistant_reasoning", payload={"text": "weigh the options\n"})
            yield RuntimeEvent(kind="assistant_reasoning", payload={"text": "pick the second"})
            yield RuntimeEvent(kind="assistant_delta", payload={"text": "Use the second option."})
            yield RuntimeEvent(kind="completed")

    async def scenario() -> None:
        workspace = tmp_path / "workspace"
        workspace.mkdir()
        store = Store(tmp_path / "state" / "foundation.sqlite3")
        project = store.open_project(str(workspace))
        conversation = store.create_conversation(project.id)
        service = RuntimeService(store)
        service.adapter = ReasoningAdapter()

        _message, run, queued = await service.start(conversation.id, "Which option?")
        assert queued is False
        await wait_for(lambda: store.run(run.id).status is RunStatus.SUCCEEDED)

        messages = store.conversation_detail(conversation.id).messages
        assistant = [message for message in messages if message.role.value == "assistant"]
        assert [message.content for message in assistant] == ["Use the second option."]

        reasoning = [payload["text"] for kind, payload in store.events_for_run(run.id) if kind == "assistant_reasoning"]
        assert reasoning == ["weigh the options\n", "pick the second"]

    asyncio.run(scenario())


def tool_runtime(tmp_path: Path, pre_interrupt_text: str | None = None, repeat_interrupt_after_resume: bool = False):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    store = Store(tmp_path / "state" / "foundation.sqlite3")
    project = store.open_project(str(workspace))
    conversation = store.create_conversation(project.id)
    service = RuntimeService(store)
    adapter = InterruptingAdapter(pre_interrupt_text, repeat_interrupt_after_resume=repeat_interrupt_after_resume)
    service.adapter = adapter
    return service, store, project, conversation, adapter


def test_project_resource_tools_receive_the_active_conversation_project(tmp_path: Path):
    async def scenario() -> None:
        workspace = tmp_path / "workspace"
        workspace.mkdir()
        store = Store(tmp_path / "state" / "foundation.sqlite3")
        project = store.open_project(str(workspace))
        conversation = store.create_conversation(project.id)
        service = RuntimeService(store)
        results: list[str] = []

        class ResourceToolAdapter:
            def effective_context(self, _thread_id: str):
                return None

            async def start(self, request):
                list_skills = next(
                    tool for tool in request.builtin_tool_bundle.tools if tool.name == "list_skills"
                )
                results.append(list_skills.invoke({}))
                yield RuntimeEvent(kind="completed")

        service.adapter = ResourceToolAdapter()
        _message, run, queued = await service.start(
            conversation.id,
            "List project Skills",
            (SKILL_MANAGEMENT_CAPABILITY,),
        )

        assert queued is False
        await wait_for(lambda: store.run(run.id).status is RunStatus.SUCCEEDED)
        assert results == ["[]"]

    asyncio.run(scenario())


def test_run_checks_current_admin_role_for_global_catalog_tools(tmp_path: Path):
    async def scenario() -> None:
        workspace = tmp_path / "workspace"
        workspace.mkdir()
        store = Store(tmp_path / "runtime.sqlite3")
        identity = WebIdentityStore(tmp_path / "identity.sqlite3")
        admin, token = identity.create_pending_account(
            login="admin", email="admin@example.test", display_name="Admin", password="long-test-password",
        )
        identity.verify_email(token)
        with identity._lock:
            identity._conn.execute("UPDATE web_accounts SET role='admin' WHERE id=?", (admin.id,))
        project = store.open_project(str(workspace))
        conversation = store.create_conversation(project.id)
        service = RuntimeService(store, billing_store=identity)
        service.skill_manager.create_skill(
            "global", "global-only", "---\nname: global-only\ndescription: Global Skill\n---\n\nGlobal.\n",
        )
        service.skill_manager.create_skill(
            "project", "project-only", "---\nname: project-only\ndescription: Project Skill\n---\n\nProject.\n", project,
        )
        results: list[list[str]] = []

        class ResourceToolAdapter:
            def effective_context(self, _thread_id: str):
                return None

            async def start(self, request):
                tool = next(tool for tool in request.builtin_tool_bundle.tools if tool.name == "list_skills")
                results.append([item["name"] for item in json.loads(tool.invoke({"scope": "global"}))])
                yield RuntimeEvent(kind="completed")

        async def run(**kwargs):
            _message, result, _queued = await service.start(
                conversation.id, "List Skills", (SKILL_MANAGEMENT_CAPABILITY,), **kwargs,
            )
            await wait_for(lambda: store.run(result.id).status is RunStatus.SUCCEEDED)

        service.adapter = ResourceToolAdapter()
        try:
            await run(billing_account_id=admin.id)
            await run(web_catalog_admin_id=admin.id)
            with identity._lock:
                identity._conn.execute("UPDATE web_accounts SET role='user' WHERE id=?", (admin.id,))
            await run(web_catalog_admin_id=admin.id)
            assert results == [["project-only"], ["global-only"], ["project-only"]]
        finally:
            await service.shutdown()
            identity.close()
            store.close()

    asyncio.run(scenario())


def test_approval_decision_is_idempotent_after_conversation_permission_changes(tmp_path: Path):
    async def scenario() -> None:
        service, store, _project, conversation, adapter = tool_runtime(tmp_path)
        _message, run, _queued = await service.start(conversation.id, "Read the project")
        await wait_for(lambda: store.run(run.id).status is RunStatus.WAITING_APPROVAL)
        approval = store.conversation_detail(conversation.id).approvals[0]

        controlled_snapshot = store.run(run.id).permission_policy
        full_policy = store.save_conversation_permission_preset(conversation.id, "full_access")
        assert full_policy.filesystem_read is PermissionDecision.ALLOW
        assert store.run(run.id).permission_policy == controlled_snapshot

        decided, _resumed = await service.decide_approval(approval.id, ApprovalDecision.APPROVE)
        await wait_for(lambda: store.run(run.id).status is RunStatus.SUCCEEDED)
        repeated, current_run = await service.decide_approval(approval.id, ApprovalDecision.APPROVE)

        assert decided.id == repeated.id == approval.id
        assert repeated.status.value == "approved"
        assert current_run.status is RunStatus.SUCCEEDED
        assert len(adapter.requests) == 2
        with pytest.raises(RuntimeError, match="no longer pending"):
            await service.decide_approval(approval.id, ApprovalDecision.REJECT)

    asyncio.run(scenario())


@pytest.mark.parametrize(
    ("mode", "expected_execute"),
    [("desktop", PermissionDecision.ALLOW), ("web", PermissionDecision.DENY)],
)
def test_approval_can_enable_full_access_for_current_run_only(tmp_path: Path, monkeypatch, mode, expected_execute):
    monkeypatch.setenv("HYPERAGENT_MODE", mode)

    async def scenario() -> None:
        service, store, _project, conversation, adapter = tool_runtime(tmp_path)
        original_conversation_policy = store.conversation_permission_policy(conversation.id)
        _message, run, _queued = await service.start(conversation.id, "Read the project")
        await wait_for(lambda: store.run(run.id).status is RunStatus.WAITING_APPROVAL)
        approval = store.conversation_detail(conversation.id).approvals[0]

        decided, resumed = await service.decide_approval(
            approval.id,
            ApprovalDecision.APPROVE,
            full_access_for_run=True,
        )
        await wait_for(lambda: store.run(run.id).status is RunStatus.SUCCEEDED)

        full_access_policy = store.full_access_permission_policy()
        current_run = store.run(run.id)
        assert decided.status.value == "approved"
        assert resumed.permission_policy == full_access_policy
        assert current_run.permission_policy == full_access_policy
        assert current_run.permission_policy.execute is expected_execute
        assert store.conversation_permission_policy(conversation.id) == original_conversation_policy
        assert adapter.requests[-1].permission_policy == full_access_policy

    asyncio.run(scenario())


def test_full_access_cannot_be_added_after_an_approval_was_already_decided(tmp_path: Path):
    async def scenario() -> None:
        service, store, _project, conversation, _adapter = tool_runtime(tmp_path)
        _message, run, _queued = await service.start(conversation.id, "Read the project")
        await wait_for(lambda: store.run(run.id).status is RunStatus.WAITING_APPROVAL)
        approval = store.conversation_detail(conversation.id).approvals[0]

        await service.decide_approval(approval.id, ApprovalDecision.APPROVE)
        with pytest.raises(RuntimeError, match="already decided without enabling full access"):
            await service.decide_approval(
                approval.id,
                ApprovalDecision.APPROVE,
                full_access_for_run=True,
            )
        await wait_for(lambda: store.run(run.id).status is RunStatus.SUCCEEDED)

    asyncio.run(scenario())


def test_native_tool_interrupt_waits_for_a_real_call_then_resumes_every_action(tmp_path: Path):
    async def scenario() -> None:
        service, store, _project, conversation, adapter = tool_runtime(tmp_path)

        _message, run, queued = await service.start(conversation.id, "Read the project")
        assert queued is False
        await wait_for(lambda: store.run(run.id).status is RunStatus.WAITING_APPROVAL)
        waiting = store.run(run.id)
        assert waiting.capability_snapshot["tool_runtime"] == {
            "version": "native-v1",
            "execution_backend": "local_shell",
        }
        assert "workspace.read" not in str(waiting.capability_snapshot)
        approval = store.conversation_detail(conversation.id).approvals[0]
        assert approval.action_kind == "deepagents.tool-interrupt"
        assert [tool["name"] for tool in approval.action_payload["tools"]] == ["read_file", "glob"]
        expected_tool_summaries = [
            {
                "index": 1,
                "name": "read_file",
                "summary": "read_file path=/README.md",
                "details": [{"label": "path", "value": "/README.md"}],
                "tool": {"name": "read_file", "source": "deepagents.native"},
                "input": {"summary": "read_file path=/README.md"},
            },
            {
                "index": 2,
                "name": "glob",
                "summary": "glob path=/ pattern=*.py",
                "details": [{"label": "path", "value": "/"}, {"label": "pattern", "value": "*.py"}],
                "tool": {"name": "glob", "source": "deepagents.native"},
                "input": {"summary": "glob path=/ pattern=*.py"},
            },
        ]
        assert approval.action_payload["tool_summaries"] == expected_tool_summaries
        assert approval.action_payload["review_summaries"] == [
            {"index": 1, "details": [{"label": "path", "value": "/README.md"}]},
            {"index": 2, "details": [{"label": "path", "value": "/"}, {"label": "pattern", "value": "*.py"}]},
        ]
        expected_event_tool_summaries = [
            {
                **expected_tool_summaries[0],
                "tool_call_id": f"{approval.id}:1",
            },
            {
                **expected_tool_summaries[1],
                "tool_call_id": f"{approval.id}:2",
            },
        ]
        approval_event = next(payload for kind, payload in store.events_for_run(run.id) if kind == "approval_required")
        assert approval_event == {
            "version": "run_event.v1",
            "run_id": run.id,
            "approval_id": approval.id,
            "action_kind": "deepagents.tool-interrupt",
            "decision": None,
            "approval": approval.model_dump(mode="json"),
            "tools": expected_event_tool_summaries,
            "status": "pending",
        }

        decided, resumed = await service.decide_approval(approval.id, ApprovalDecision.APPROVE)
        assert decided.decision == "approve"
        resolved_event = next(payload for kind, payload in store.events_for_run(run.id) if kind == "approval_resolved")
        assert resolved_event == {
            "version": "run_event.v1",
            "run_id": run.id,
            "approval_id": approval.id,
            "action_kind": "deepagents.tool-interrupt",
            "approval": decided.model_dump(mode="json"),
            "tools": expected_event_tool_summaries,
            "decision": "approve",
            "status": "approved",
        }
        assert resumed.status in {RunStatus.QUEUED, RunStatus.RESOLVING, RunStatus.RUNNING, RunStatus.SUCCEEDED}
        await wait_for(lambda: store.run(run.id).status is RunStatus.SUCCEEDED)

        assert len(adapter.requests) == 2
        assert adapter.requests[1].resume == {"decisions": [{"type": "approve"}, {"type": "approve"}]}
        assert [kind for kind, _payload in store.events_for_run(run.id)] == [
            "run.status",
            "approval_required",
            "approval_resolved",
            "run.status",
            "assistant_delta",
            "completed",
        ]

    asyncio.run(scenario())


def test_interjection_during_approval_is_delivered_when_the_same_run_resumes(tmp_path: Path, monkeypatch):
    from datetime import datetime, timezone

    from app.models import ModelProfile

    class ClaimingInterruptAdapter(InterruptingAdapter):
        def __init__(self):
            super().__init__()
            self.resumed_inputs: list[str] = []

        async def start(self, request):
            if request.resume is None:
                async for event in super().start(request):
                    yield event
                return
            self.requests.append(request)
            messages = request.claim_run_interjections()
            self.resumed_inputs.extend(message.content for message in messages)
            request.apply_run_interjections([message.id for message in messages])
            yield RuntimeEvent(kind="assistant_delta", payload={"text": "Resumed with the waiting input."})
            yield RuntimeEvent(kind="completed")

    async def scenario() -> None:
        service, store, _project, conversation, _adapter = tool_runtime(tmp_path)
        adapter = ClaimingInterruptAdapter()
        service.adapter = adapter
        profile = ModelProfile(
            id="approval-interjection-profile",
            name="Approval interjection test",
            model="test-model",
            created_at=datetime.now(timezone.utc),
            updated_at=datetime.now(timezone.utc),
        )
        monkeypatch.setattr(service, "_profile_for_conversation", lambda _conversation: profile)
        monkeypatch.setattr(store, "model_capability_for_profile", lambda _profile_id, _model_id: None)

        _message, run, queued = await service.start(conversation.id, "Read the project")
        assert queued is False
        await wait_for(lambda: store.run(run.id).status is RunStatus.WAITING_APPROVAL)
        approval = store.conversation_detail(conversation.id).approvals[0]

        web_result = await service.try_interject(conversation.id, "Include the Web detail after approval.")
        assert web_result is not None
        web_message, web_run = web_result
        assert web_run.id == run.id
        message, returned_run, queued = await service.start(
            conversation.id,
            "Also include this desktop detail after approval.",
            auto_interject=True,
        )

        assert returned_run.id == run.id
        assert queued is False
        assert message.queue_state == "pending"
        assert store.accepting_run_for_conversation(conversation.id).id == run.id
        assert [item.id for item in store.conversation_detail(conversation.id).runs] == [run.id]

        _decided, resumed = await service.decide_approval(approval.id, ApprovalDecision.APPROVE)
        assert resumed.id == run.id
        await wait_for(lambda: store.run(run.id).status is RunStatus.SUCCEEDED)

        assert adapter.resumed_inputs == [
            "Include the Web detail after approval.",
            "Also include this desktop detail after approval.",
        ]
        assert store.message(message.id).run_id == run.id
        assert store.message(web_message.id).run_id == run.id
        interjection = store.conn.execute(
            "SELECT status FROM run_interjections WHERE message_id = ?",
            (message.id,),
        ).fetchone()
        assert interjection["status"] == "applied"
        await service.shutdown()

    asyncio.run(scenario())


def test_builtin_tool_source_is_preserved_across_approval_events(tmp_path: Path):
    class BuiltinInterruptAdapter:
        def effective_context(self, _thread_id: str):
            return None

        async def start(self, request):
            if request.resume is None:
                yield RuntimeEvent(
                    kind="tool_interrupt",
                    payload={
                        "interrupt": {
                            "action_requests": [
                                {"name": "web_open", "args": {"url": "https://example.test"}},
                            ],
                        },
                        "tool_sources": {"web_open": "builtin"},
                    },
                )
                return
            yield RuntimeEvent(kind="completed")

    async def scenario() -> None:
        service, store, _project, conversation, _adapter = tool_runtime(tmp_path)
        service.adapter = BuiltinInterruptAdapter()

        _message, run, queued = await service.start(conversation.id, "Open the source")
        assert queued is False
        await wait_for(lambda: store.run(run.id).status is RunStatus.WAITING_APPROVAL)

        approval = store.conversation_detail(conversation.id).approvals[0]
        assert approval.action_payload["tool_sources"] == {"web_open": "builtin"}
        assert approval.action_payload["tool_summaries"][0]["tool"] == {"name": "web_open", "source": "builtin"}
        required = next(payload for kind, payload in store.events_for_run(run.id) if kind == "approval_required")
        assert required["tools"][0]["tool"] == {"name": "web_open", "source": "builtin"}

        await service.decide_approval(approval.id, ApprovalDecision.APPROVE)
        resolved = next(payload for kind, payload in store.events_for_run(run.id) if kind == "approval_resolved")
        assert resolved["tools"][0]["tool"] == {"name": "web_open", "source": "builtin"}

    asyncio.run(scenario())


def test_skill_resources_are_resolved_for_each_tool_approval_resume(tmp_path: Path):
    async def scenario() -> None:
        service, store, _project, conversation, adapter = tool_runtime(tmp_path)
        skill_directory = service.skill_manager.global_root / "release-notes"
        skill_directory.mkdir(parents=True)
        (skill_directory / "SKILL.md").write_text(
            "---\nname: release-notes\ndescription: Read and publish release notes.\n---\n\nUse scripts/publish.cmd.\n",
            encoding="utf-8",
        )
        (skill_directory / "scripts").mkdir()
        (skill_directory / "scripts" / "publish.cmd").write_text("@echo publish\n", encoding="utf-8")

        _message, run, queued = await service.start(conversation.id, "/skill release-notes\nPublish the notes")
        assert queued is False
        assert run.capability_snapshot["skills"]["version"] == "skill_sources.v1"
        assert run.capability_snapshot["skills"]["skills"][0]["content_hash"]
        assert not (service.skill_manager.state_root / "runtime" / "skill-snapshots").exists()
        await wait_for(lambda: store.run(run.id).status is RunStatus.WAITING_APPROVAL)
        assert len(adapter.requests) == 1
        first_sources = adapter.requests[0].skill_sources
        assert first_sources is not None
        assert first_sources.enabled
        assert (first_sources.global_root / "release-notes" / "scripts" / "publish.cmd").is_file()
        (skill_directory / "scripts" / "publish.cmd").write_text("@echo updated publish\n", encoding="utf-8")

        approval = store.conversation_detail(conversation.id).approvals[0]
        await service.decide_approval(approval.id, ApprovalDecision.APPROVE)
        await wait_for(lambda: store.run(run.id).status is RunStatus.SUCCEEDED)

        assert len(adapter.requests) == 2
        resumed_sources = adapter.requests[1].skill_sources
        assert resumed_sources is not None
        assert resumed_sources.catalog_hash != first_sources.catalog_hash
        assert adapter.skill_resource_contents == ["@echo publish\n", "@echo updated publish\n"]
        assert resumed_sources.global_root == service.skill_manager.global_root

    asyncio.run(scenario())


def test_rejected_native_tool_call_resumes_run_with_rejection_decision(tmp_path: Path):
    async def scenario() -> None:
        service, store, project, conversation, adapter = tool_runtime(tmp_path)
        policy = store.project_permission_policy(project.id)

        _message, run, _queued = await service.start(conversation.id, "Do not read")
        await wait_for(lambda: store.run(run.id).status is RunStatus.WAITING_APPROVAL)
        approval = store.conversation_detail(conversation.id).approvals[0]
        decided, rejected_run = await service.decide_approval(approval.id, ApprovalDecision.REJECT)
        await wait_for(lambda: store.run(run.id).status is RunStatus.SUCCEEDED)
        rejected_run = store.run(run.id)

        assert decided.status.value == "rejected"
        assert rejected_run.status is RunStatus.SUCCEEDED
        assert rejected_run.error_code is None
        assert store.project_permission_policy(project.id) == policy
        assert len(adapter.requests) == 2
        assert adapter.requests[1].resume == {"decisions": [{"type": "reject"}, {"type": "reject"}]}
        assert [kind for kind, _payload in store.events_for_run(run.id)] == [
            "run.status",
            "approval_required",
            "approval_resolved",
            "run.status",
            "assistant_delta",
            "completed",
        ]
        assert [item.status.value for item in store.conversation_detail(conversation.id).approvals] == ["rejected"]
        assert [message.content for message in store.conversation_detail(conversation.id).messages if message.role.value == "assistant"] == [
            "Native tool decision resumed.",
        ]

    asyncio.run(scenario())


def test_pre_approval_assistant_message_is_finalized_and_replay_is_skipped(tmp_path: Path):
    """After approve, the pre-approval assistant text must not appear twice."""

    async def scenario() -> None:
        service, store, _project, conversation, adapter = tool_runtime(tmp_path, "Let me check that file.")

        _message, run, queued = await service.start(conversation.id, "Read the file")
        assert queued is False
        await wait_for(lambda: store.run(run.id).status is RunStatus.WAITING_APPROVAL)

        detail = store.conversation_detail(conversation.id)
        assistants = [m for m in detail.messages if m.role == "assistant"]
        assert len(assistants) == 1
        assert assistants[0].content == "Let me check that file."
        assert assistants[0].state == "complete"

        approval = detail.approvals[0]
        await service.decide_approval(approval.id, ApprovalDecision.APPROVE)
        await wait_for(lambda: store.run(run.id).status is RunStatus.SUCCEEDED)

        detail = store.conversation_detail(conversation.id)
        assistants = [m for m in detail.messages if m.role == "assistant"]
        assert len(assistants) <= 2, "replay text must not create extra assistant messages"
        # Exactly one complete pre-approval message + one new resume message
        complete = [m for m in assistants if m.state == "complete"]
        assert [m.content for m in complete] == [
            "Let me check that file.",
            "Native tool decision resumed.",
        ]

    asyncio.run(scenario())


def test_repeated_approved_tool_interrupt_stops_without_creating_a_new_approval(tmp_path: Path):
    async def scenario() -> None:
        service, store, _project, conversation, _adapter = tool_runtime(tmp_path, repeat_interrupt_after_resume=True)

        _message, run, _queued = await service.start(conversation.id, "Read the file")
        await wait_for(lambda: store.run(run.id).status is RunStatus.WAITING_APPROVAL)

        first_approval = store.conversation_detail(conversation.id).approvals[0]
        await service.decide_approval(first_approval.id, ApprovalDecision.APPROVE)
        await wait_for(lambda: store.run(run.id).status is RunStatus.FAILED)

        detail = store.conversation_detail(conversation.id)
        assert [approval.status.value for approval in detail.approvals] == ["approved"]
        failed = store.run(run.id)
        assert failed.error_code == "tool_approval_loop"
        events = store.events_for_run(run.id)
        assert [kind for kind, _payload in events] == [
            "run.status",
            "approval_required",
            "approval_resolved",
            "run.status",
            "tool.started",
            "tool.completed",
            "error",
        ]
        assert events[-1][1]["code"] == "tool_approval_loop"
        assert detail.messages[-1].content.startswith("Unable to continue: The same approval interrupt reappeared")

    asyncio.run(scenario())


def test_message_api_does_not_accept_client_supplied_tool_ids(tmp_path: Path, monkeypatch):
    monkeypatch.setenv(env_name("DATA_DIR"), str(tmp_path / "data"))
    import app.main as main

    main = importlib.reload(main)
    client = TestClient(main.app)
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    project = client.post("/projects/open", json={"path": str(workspace)}).json()["project"]
    conversation = client.post(f"/projects/{project['id']}/conversations").json()

    response = client.post(
        f"/conversations/{conversation['id']}/messages",
        json={"content": "Read the project", "tool_ids": ["workspace.read"]},
    )
    assert response.status_code == 422
    assert client.post(
        f"/conversations/{conversation['id']}/messages",
        json={"content": "Just answer normally"},
    ).status_code == 200
