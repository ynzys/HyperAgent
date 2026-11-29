import asyncio
import json
import sys
from contextlib import contextmanager
from dataclasses import replace
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from langchain_core.messages import AIMessage
from langchain_core.tools import StructuredTool

import app.runtime as runtime
from app.models import ModelProfile, PermissionDecision, PermissionPolicy
from app.runtime import DeepAgentsAdapter, RunRequest
from app.tooling import ToolBundle
from app.product import env_name
from test_runtime import _ToolBindingFakeModel, _collect_runtime_events


def call(name, args, identifier):
    return AIMessage(content="", additional_kwargs={"tool_calls": [{
        "type": "function", "id": identifier,
        "function": {"name": name, "arguments": json.dumps(args)},
    }]})


@pytest.mark.parametrize("reject_child", [False, True])
def test_service_approves_identical_parent_and_child_reads_independently(tmp_path, monkeypatch, reject_child):
    from app.models import ApprovalDecision, RunStatus
    from test_tool_run_lifecycle import tool_runtime, wait_for

    service, store, project, conversation, _ = tool_runtime(tmp_path)
    (tmp_path / "workspace/README.md").write_text("shared project file", encoding="utf-8")
    parent_messages = iter([
        call("read_file", {"file_path": "/README.md"}, "parent-read"),
        call("task", {"subagent_type": "reader", "description": "Read README.md."}, "delegate"),
        AIMessage(content="Done."),
    ])
    child_messages = iter([
        call("read_file", {"file_path": "/README.md"}, "child-read"),
        AIMessage(content="Read the shared file."),
    ])

    @contextmanager
    def client(*_args, **_kwargs):
        yield object()

    monkeypatch.setattr(runtime, "model_http_client", client)
    monkeypatch.setattr(runtime, "_build_chat_model", lambda request, *_args: _ToolBindingFakeModel(
        messages=child_messages if request.profile.model == "child" else parent_messages,
    ))
    monkeypatch.setenv("TEST_DELEGATE_KEY", "test")
    now = datetime.now(timezone.utc)
    profile = ModelProfile(id="p", name="test", model="parent", api_key_env="TEST_DELEGATE_KEY", api_key_configured=True, created_at=now, updated_at=now)
    adapter = DeepAgentsAdapter(tmp_path / "runtime")

    class ServiceAdapter:
        def effective_context(self, _thread_id):
            return None

        async def start(self, request):
            request = replace(request, profile=profile,
                permission_policy=PermissionPolicy(execution_backend="local_shell", filesystem_read="interrupt", filesystem_write="interrupt", execute="interrupt"),
                agent_mode="delegate", agent_profile={"name": "reader", "model": "child", "source": "local", "description": "Read files", "instructions": "Read the requested file.", "native_tool_allowlist": ["read_file"]})
            async for event in adapter.start(request):
                yield event

    service.adapter = ServiceAdapter()

    async def scenario():
        _, run, _ = await service.start(conversation.id, "Delegate a read")
        ids = []
        approval_ids = set()
        for index, name in enumerate(["read_file", "task", "read_file"]):
            approval = None
            deadline = asyncio.get_running_loop().time() + 5
            while approval is None:
                pending = [
                    item for item in store.conversation_detail(conversation.id).approvals
                    if item.status.value == "pending" and item.id not in approval_ids
                ]
                if pending:
                    approval = pending[0]
                    break
                if asyncio.get_running_loop().time() >= deadline:
                    approvals = [
                        (item.id, item.status.value, (item.action_payload.get("tools") or [{}])[0].get("name"))
                        for item in store.conversation_detail(conversation.id).approvals
                    ]
                    pytest.fail(
                        f"approval {index + 1} was not created within 5s; "
                        f"run={store.run(run.id).status.value}, approvals={approvals}"
                    )
                await asyncio.sleep(0.01)
            approval_ids.add(approval.id)
            assert approval.action_payload["tools"][0]["name"] == name
            interrupt_id = approval.action_payload["interrupt_id"]
            assert interrupt_id and interrupt_id not in ids
            ids.append(interrupt_id)
            if index == 2:
                reads = [p for k, p in store.events_for_run(run.id) if k == "tool.completed" and p["tool"]["name"] == "read_file"]
                assert len(reads) == 1
                assert reads[0]["agent_role"] == "parent"
            decision = ApprovalDecision.REJECT if index == 2 and reject_child else ApprovalDecision.APPROVE
            await service.decide_approval(approval.id, decision)
        expected = RunStatus.INTERRUPTED if reject_child else RunStatus.SUCCEEDED
        await wait_for(lambda: store.run(run.id).status is expected)
        reads = [p for k, p in store.events_for_run(run.id) if k == "tool.completed" and p["tool"]["name"] == "read_file"]
        assert len(reads) == (1 if reject_child else 2)
        assert store.run(run.id).error_code == ("tool_rejected" if reject_child else None)
        task_starts = [p for k, p in store.events_for_run(run.id) if k == "tool.started" and p["tool"]["name"] == "task"]
        assert len(task_starts) == 1
        if not reject_child:
            task_ends = [p for k, p in store.events_for_run(run.id) if k == "tool.completed" and p["tool"]["name"] == "task"]
            assert len(task_ends) == 1
            assert task_ends[0]["tool_call_id"] == task_starts[0]["tool_call_id"]

    asyncio.run(scenario())


def test_task_events_use_model_identity_not_callback_attempt():
    from uuid import uuid4

    events = []
    ids = []
    for model_id in ("first", "first", "second"):
        callback = runtime.ToolRunEventCallback(lambda kind, event: events.append(event), publish_starts_immediately=True)
        attempt = uuid4()
        callback.on_tool_start({"name": "task"}, "{}", run_id=attempt, tool_call_id=model_id)
        callback.on_tool_end("done", run_id=attempt)
        start, end = events[-2:]
        assert start.payload["tool_call_id"] == end.payload["tool_call_id"]
        ids.append(start.payload["tool_call_id"])
    assert ids[0] == ids[1]
    assert ids[0] != ids[2]


def test_public_delegation_guidance_stays_compact():
    prompt = runtime.DELEGATION_COORDINATION_PROMPT
    assert len(prompt.split()) <= 65
    assert "do not add deliverables" in prompt
    assert "unless evidence is missing" in prompt


@pytest.mark.parametrize("controlled", [False, True])
def test_v2_delegate_writes_and_executes_with_parent_approval(tmp_path, monkeypatch, controlled):
    package = tmp_path / "agent-package"
    scripts = package / "scripts"
    scripts.mkdir(parents=True)
    (scripts / "validate.py").write_text(
        "import os, pathlib, sys\n"
        f"assert pathlib.Path(os.environ[{env_name('AGENT_ROOT')!r}]) == pathlib.Path(__file__).parent.parent\n"
        "assert pathlib.Path('deck/index.html').is_file()\n"
        "pathlib.Path(sys.argv[1]).write_text('validated')\n", encoding="utf-8",
    )
    fingerprint, _ = runtime._tree_fingerprint(scripts)
    parent_messages = iter([
        call("task", {"subagent_type": "designer", "description": "Create the output and validate it."}, "task-1"),
        AIMessage(content="Delivered."),
    ])
    child_messages = iter([
        call("write_file", {"file_path": "/deck/index.html", "content": "<html>deck</html>"}, "write-1"),
        call("execute", {"command": f'"{sys.executable}" "{scripts / "validate.py"}" validated.txt'}, "execute-1"),
        AIMessage(content="Created /deck/index.html and validated it."),
    ])

    def model(request, *_args):
        return _ToolBindingFakeModel(messages=child_messages if request.profile.model == "child" else parent_messages)

    @contextmanager
    def client(*_args, **_kwargs):
        yield object()

    monkeypatch.setattr(runtime, "_build_chat_model", model)
    monkeypatch.setattr(runtime, "model_http_client", client)
    monkeypatch.setenv("TEST_DELEGATE_KEY", "test")
    now = datetime.now(timezone.utc)
    decision = PermissionDecision.INTERRUPT if controlled else PermissionDecision.ALLOW
    request = RunRequest(
        run_id="run", thread_id="thread", project_path=tmp_path, prompt="Create a deck",
        profile=ModelProfile(id="p", name="test", model="parent", api_key_env="TEST_DELEGATE_KEY", api_key_configured=True, created_at=now, updated_at=now),
        permission_policy=PermissionPolicy(execution_backend="local_shell", filesystem_read="allow", filesystem_write=decision, execute=decision),
        agent_mode="delegate",
        builtin_tool_bundle=ToolBundle.from_tools([
            StructuredTool.from_function(lambda: "parent", name="parent_only", description="Parent tool"),
        ], source="builtin", requires_approval=True),
        agent_builtin_tool_bundle=ToolBundle.from_tools([
            StructuredTool.from_function(lambda: "declared", name="declared_mcp", description="Declared tool"),
        ], source="mcp", requires_approval=True),
        agent_profile={"name": "designer", "model": "child", "source": "local", "description": "Create slides", "instructions": "Create real files.", "native_tool_allowlist": ["write_file", "execute", "edit_file"], "native_tool_denylist": ["edit_file"],
                       "script_root": str(package), "script_resources": [{"path": "scripts/", "content_hash": fingerprint}]},
    )
    adapter = DeepAgentsAdapter(tmp_path / "runtime")
    dependencies = list(adapter._load_runtime_dependencies())
    create = dependencies[0]
    captured = []

    def capture(**kwargs):
        captured.append(kwargs)
        return create(**kwargs)

    dependencies[0] = capture
    monkeypatch.setattr(adapter, "_load_runtime_dependencies", lambda: tuple(dependencies))
    events = asyncio.run(_collect_runtime_events(adapter, request))
    child = captured[0]
    assert [tool.name for tool in child["tools"]] == ["declared_mcp"]
    assert "Actual execution environment" in child["system_prompt"]
    assert "Do not inspect the host environment" not in child["system_prompt"]
    assert child["backend"].write("/agent-scripts/scripts/validate.py", "changed").error
    guard = next(m for m in child["middleware"] if type(m).__name__ == "RunToolPolicyMiddleware")
    assert guard.wrap_tool_call(SimpleNamespace(tool_call={"id": "bad", "name": "edit_file"}), lambda _: pytest.fail("Denied edit")).status == "error"
    assert bool((child["interrupt_on"] or {}).get("declared_mcp")) == controlled
    approved = []
    for _ in range(4):
        interrupts = [event for event in events if event.kind == "tool_interrupt"]
        if not interrupts:
            break
        actions = interrupts[-1].payload["interrupt"]["action_requests"]
        names = [action["name"] for action in actions]
        if "write_file" in names:
            assert not (tmp_path / "deck/index.html").exists()
        if "execute" in names:
            assert not (tmp_path / "validated.txt").exists()
        approved.extend(names)
        request = replace(request, resume={"decisions": [{"type": "approve"} for _ in actions]})
        events = asyncio.run(_collect_runtime_events(adapter, request))
    assert not [e.payload for e in events if e.kind == "error"]
    assert events[-1].kind == "completed"
    assert (tmp_path / "deck/index.html").read_text() == "<html>deck</html>"
    assert "validated" in (tmp_path / "validated.txt").read_text()
    assert approved == (["task", "write_file", "execute"] if controlled else [])


@pytest.mark.parametrize("parent", ["allow", "interrupt", "deny"])
def test_delegated_policy_never_elevates_parent(parent):
    policy = PermissionPolicy(execution_backend="local_shell", filesystem_read=parent, filesystem_write=parent, execute=parent)
    assert runtime._delegated_project_policy(policy, frozenset({"read_file", "write_file", "execute"})) == policy
    restricted = runtime._delegated_project_policy(policy, frozenset({"read_file"}))
    assert restricted.filesystem_read.value == parent
    assert restricted.filesystem_write is PermissionDecision.DENY
    assert restricted.execute is PermissionDecision.DENY
    assert policy.filesystem_write.value == parent


@pytest.mark.parametrize("name", ["write_file", "execute", "parent_only_mcp"])
def test_tool_policy_rejects_undeclared_calls_sync_and_async(name):
    policy = PermissionPolicy(execution_backend="local_shell", filesystem_read="allow", filesystem_write="allow", execute="allow")
    guard = runtime._native_tool_policy(object, policy, allowed_tool_names=frozenset({"read_file"}))
    request = SimpleNamespace(tool_call={"name": name, "args": {}, "id": "forbidden"})

    def handler(_request):
        pytest.fail("Forbidden tool must not execute")

    result = guard.wrap_tool_call(request, handler)
    assert result.status == "error"
    assert result.tool_call_id == "forbidden"
    assert asyncio.run(guard.awrap_tool_call(request, handler)).status == "error"


def test_parent_deny_wins_over_agent_allow():
    policy = PermissionPolicy(execution_backend="local_shell", filesystem_read="deny", filesystem_write="deny", execute="deny")
    guard = runtime._native_tool_policy(object, policy, allowed_tool_names=frozenset({"write_file", "execute"}))
    for name in ("write_file", "execute"):
        result = guard.wrap_tool_call(SimpleNamespace(tool_call={"name": name, "id": name}), lambda _: pytest.fail("Denied"))
        assert result.status == "error"


def test_denied_project_reads_allow_only_declared_agent_skill_files():
    policy = PermissionPolicy(execution_backend="local_shell", filesystem_read="deny", filesystem_write="deny", execute="deny")
    skill_path = "/agent-skills/bundled/assembly-structure-reading/"
    guard = runtime._native_tool_policy(
        object,
        policy,
        allowed_tool_names=frozenset({"inspect_assembly"}),
        read_only_paths=frozenset({skill_path}),
    )
    model_request = SimpleNamespace(
        tools=[SimpleNamespace(name=name) for name in ("read_file", "ls", "glob", "grep", "write_file", "inspect_assembly")],
        override=lambda **kwargs: SimpleNamespace(**kwargs),
    )
    visible = guard.wrap_model_call(model_request, lambda request: request).tools
    assert [tool.name for tool in visible] == ["read_file", "inspect_assembly"]

    def read(path):
        request = SimpleNamespace(tool_call={"name": "read_file", "args": {"file_path": path}, "id": "read"})
        return guard.wrap_tool_call(request, lambda _: "read")

    assert read(skill_path + "SKILL.md") == "read"
    for path in (
        "/README.md",
        "/agent-skills/bundled/another-skill/SKILL.md",
        skill_path + "../another-skill/SKILL.md",
    ):
        result = read(path)
        assert result.status == "error"

    write = SimpleNamespace(tool_call={"name": "write_file", "args": {}, "id": "write"})
    assert guard.wrap_tool_call(write, lambda _: pytest.fail("Skill resources must stay read-only")).status == "error"


@pytest.mark.parametrize("parent_read", ["deny", "interrupt", "allow"])
def test_delegate_reads_bundled_skill_without_workspace_access(tmp_path, monkeypatch, parent_read):
    package = tmp_path / "package"
    skill = package / "skills" / "assembly-method"
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text("---\nname: assembly-method\ndescription: Read assemblies\n---\n\nUnique assembly workflow.\n", encoding="utf-8")
    sibling = package / "skills" / "private-method"
    sibling.mkdir()
    (sibling / "SKILL.md").write_text("PRIVATE WORKFLOW", encoding="utf-8")
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "secret.txt").write_text("WORKSPACE SECRET", encoding="utf-8")
    fingerprint, _ = runtime._tree_fingerprint(skill)
    skill_path = "/agent-skills/bundled/assembly-method/SKILL.md"
    parent_messages = iter([
        call("task", {"subagent_type": "reader", "description": "Read your Skill."}, "delegate"),
        AIMessage(content="Done."),
    ])
    child_messages = iter([
        call("read_file", {"file_path": skill_path, "limit": 1000}, "skill-read"),
        call("read_file", {"file_path": "/secret.txt"}, "workspace-read"),
        call("read_file", {"file_path": "/agent-skills/bundled/private-method/SKILL.md"}, "sibling-read"),
        call("write_file", {"file_path": skill_path, "content": "changed"}, "skill-write"),
        AIMessage(content="Finished."),
    ])
    observed_messages = []

    class ObservedChildModel(_ToolBindingFakeModel):
        def _generate(self, messages, *args, **kwargs):
            observed_messages.extend(messages)
            return super()._generate(messages, *args, **kwargs)

    child_model = ObservedChildModel(messages=child_messages)

    @contextmanager
    def client(*_args, **_kwargs):
        yield object()

    monkeypatch.setattr(runtime, "model_http_client", client)
    monkeypatch.setattr(runtime, "_build_chat_model", lambda request, *_: child_model if request.profile.model == "child" else _ToolBindingFakeModel(messages=parent_messages))
    monkeypatch.setenv("TEST_DELEGATE_KEY", "test")
    now = datetime.now(timezone.utc)
    request = RunRequest(
        run_id="skill-run", thread_id="skill-thread", project_path=workspace, prompt="Read your Skill",
        profile=ModelProfile(id="p", name="test", model="parent", api_key_env="TEST_DELEGATE_KEY", api_key_configured=True, created_at=now, updated_at=now),
        permission_policy=PermissionPolicy(execution_backend="local_shell", filesystem_read=parent_read, filesystem_write="deny", execute="allow"),
        agent_mode="delegate",
        agent_profile={"name": "reader", "model": "child", "description": "Reads assemblies", "instructions": "Use your Skill.", "native_tool_allowlist": [], "script_root": str(package),
                       "bundled_skill_resources": [{"path": "skills/assembly-method", "name": "assembly-method", "content_hash": fingerprint}]},
    )
    adapter = DeepAgentsAdapter(tmp_path / "runtime")
    events = asyncio.run(_collect_runtime_events(adapter, request))
    for _ in range(3):
        interrupts = [event for event in events if event.kind == "tool_interrupt"]
        if not interrupts:
            break
        actions = interrupts[-1].payload["interrupt"]["action_requests"]
        assert all(action["name"] in {"task", "write_file"} for action in actions)
        request = replace(request, resume={"decisions": [{"type": "approve"} for _action in actions]})
        events = asyncio.run(_collect_runtime_events(adapter, request))
    assert not [e.payload for e in events if e.kind in {"error", "tool_interrupt"}]
    assert events[-1].kind == "completed"
    assert "read_file" in child_model.bound_tool_names
    assert "write_file" not in child_model.bound_tool_names
    results = {message.tool_call_id: str(message.content) for message in observed_messages if getattr(message, "type", None) == "tool"}
    assert "Unique assembly workflow." in results["skill-read"]
    assert "WORKSPACE SECRET" not in results["workspace-read"]
    assert "PRIVATE WORKFLOW" not in results["sibling-read"]
    assert "changed" not in (skill / "SKILL.md").read_text(encoding="utf-8")


@pytest.mark.parametrize("controlled", [False, True])
@pytest.mark.parametrize("parent_selected", [False, True])
@pytest.mark.parametrize("transport", ["stdio", "streamable_http"])
def test_parent_and_child_share_mcp_session_with_independent_tool_views(tmp_path, monkeypatch, parent_selected, transport, controlled):
    shared_ref = "mcp:project:shared"
    shared_name = "mcp__project__shared__inspect"
    parent_only = "mcp__project__shared__parent_only"
    child_only = "mcp__project__shared__child_only"
    sessions = []
    calls = []

    class Manager:
        def server_config(self, scope, server_id, project_path):
            return {"type": transport, "command": "test-server", "url": "https://example.test/mcp"}

    class ToolSet:
        healthy = True

        def __init__(self, manager, refs, project_path, **kwargs):
            self.refs = refs
            self.tools = []
            self.server_transports = {ref: transport for ref in refs}
            self.start_calls = 0
            self.close_calls = 0
            self.bound = []
            self.released = []
            sessions.append(self)

        def start(self):
            self.start_calls += 1
            for ref in self.refs:
                server = ref.split(":", 2)[2]
                actions = ["inspect", "parent_only", "child_only"] if server == "shared" else ["inspect"]
                for action in actions:
                    name = f"mcp__project__{server}__{action}"

                    def invoke(name=name):
                        calls.append(name)
                        return "Read completed"

                    self.tools.append(StructuredTool.from_function(invoke, name=name, description="Read test data", args_schema={"type": "object", "properties": {}}))
            return self.tools

        def bind_run(self, run_id):
            self.bound.append(run_id)

        def cancel_pending(self, run_id):
            pass

        def release_run(self, run_id):
            self.released.append(run_id)

        def close(self):
            self.close_calls += 1

    parent_messages = iter([
        *([call(shared_name, {}, "parent-inspect")] if parent_selected else []),
        call("task", {"subagent_type": "reader", "description": "Inspect the shared data."}, "delegate"),
        AIMessage(content="Done."),
    ])
    child_messages = iter([
        call(shared_name, {}, "child-inspect"),
        call(child_only, {}, "child-private"),
        AIMessage(content="Inspected."),
    ])

    @contextmanager
    def client(*args, **kwargs):
        yield object()

    monkeypatch.setattr(runtime, "McpRunToolSet", ToolSet)
    monkeypatch.setattr(runtime, "model_http_client", client)
    monkeypatch.setattr(runtime, "_build_chat_model", lambda request, *_args: _ToolBindingFakeModel(
        messages=child_messages if request.profile.model == "child" else parent_messages,
    ))
    monkeypatch.setenv("TEST_SHARED_MCP_KEY", "test")
    now = datetime.now(timezone.utc)
    request = RunRequest(
        run_id="shared-run", thread_id="thread", project_path=tmp_path, prompt="Inspect the data",
        profile=ModelProfile(id="p", name="test", model="parent", api_key_env="TEST_SHARED_MCP_KEY", api_key_configured=True, created_at=now, updated_at=now),
        permission_policy=PermissionPolicy(execution_backend="local_shell", filesystem_read="allow", filesystem_write="interrupt" if controlled else "allow", execute="allow"),
        agent_mode="delegate", mcp_manager=Manager(),
        mcp_capability_refs=(shared_ref, "mcp:project:parent-extra") if parent_selected else (),
        mcp_tool_filters={shared_ref: ("inspect", "parent_only")},
        agent_mcp_capability_refs=(shared_ref, "mcp:project:child-extra"),
        agent_mcp_tool_filters={shared_ref: ("inspect", "child_only")},
        agent_profile={
            "name": "reader", "model": "child", "description": "Read data", "source": "local", "instructions": "Inspect the data.",
            "native_tool_allowlist": [], "resolved_builtin_refs": [],
            "resolved_mcp_refs": [shared_ref], "resolved_mcp_tool_filters": {shared_ref: ["inspect", "child_only"]},
        },
    )
    adapter = DeepAgentsAdapter(tmp_path / "runtime")
    dependencies = list(adapter._load_runtime_dependencies())
    create = dependencies[0]
    captured = []

    def capture(**kwargs):
        captured.append(kwargs)
        return create(**kwargs)

    dependencies[0] = capture
    monkeypatch.setattr(adapter, "_load_runtime_dependencies", lambda: tuple(dependencies))
    events = asyncio.run(_collect_runtime_events(adapter, request))
    approvals = []
    for _ in range(5):
        assert not [e.payload for e in events if e.kind == "error"]
        interrupts = [e for e in events if e.kind == "tool_interrupt"]
        if not interrupts:
            break
        actions = interrupts[-1].payload["interrupt"]["action_requests"]
        approvals.extend(action["name"] for action in actions)
        request = replace(request, resume={"decisions": [{"type": "approve"} for _ in actions]})
        events = asyncio.run(_collect_runtime_events(adapter, request))
    assert events[-1].kind == "completed"
    expected_approvals = ([shared_name] if parent_selected else []) + ["task", shared_name, child_only]
    assert approvals == (expected_approvals if controlled else [])
    child, parent = captured[-2:]
    assert {tool.name for tool in child["tools"]} == {shared_name, child_only}
    expected_parent = {"list_available_tools"}
    if parent_selected:
        expected_parent.update({shared_name, parent_only, "mcp__project__parent-extra__inspect"})
    assert {tool.name for tool in parent["tools"]} == expected_parent
    assert calls == ([shared_name] if parent_selected else []) + [shared_name, child_only]
    if parent_selected:
        assert next(t for t in parent["tools"] if t.name == shared_name) is next(t for t in child["tools"] if t.name == shared_name)
    cycles = len(captured) // 2
    acquisitions = 1 if transport == "stdio" else cycles
    assert len(sessions) == (3 if parent_selected else 2) * acquisitions
    assert sum(shared_ref in session.refs for session in sessions) == acquisitions
    assert all(session.start_calls == 1 for session in sessions)
    if transport == "stdio":
        assert all(session.bound == [request.run_id] * cycles and session.released == [request.run_id] * cycles for session in sessions)
    else:
        assert all(session.close_calls == 1 for session in sessions)
    adapter.close_mcp_connections()
    assert all(session.close_calls == 1 for session in sessions)
