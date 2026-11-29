import asyncio

from app.models import PermissionDecision, PermissionPolicy, RuntimeEvent
from app.project_memory import project_memory_instructions


def test_project_agents_is_loaded_as_rules_and_memory(tmp_path):
    (tmp_path / "AGENTS.md").write_text(
        "# Rules\n\nUse the workspace Python.\n\n## 项目记忆\n\n- Offline deployments use SQLite.\n",
        encoding="utf-8",
    )
    instructions = project_memory_instructions(tmp_path, PermissionPolicy(filesystem_read=PermissionDecision.ALLOW))
    assert len(instructions) == 2
    assert "Use the workspace Python." in instructions[0]
    assert "Offline deployments use SQLite." in instructions[1]


def test_missing_project_agents_is_not_created(tmp_path):
    assert project_memory_instructions(tmp_path, PermissionPolicy()) == ()
    assert not (tmp_path / "AGENTS.md").exists()


def test_read_is_skipped_when_filesystem_read_is_denied(tmp_path):
    (tmp_path / "AGENTS.md").write_text("Do not load this.", encoding="utf-8")
    policy = PermissionPolicy(filesystem_read=PermissionDecision.DENY)
    assert project_memory_instructions(tmp_path, policy) == ()


def test_generic_backend_can_read_and_write_root_agents(tmp_path):
    from deepagents.backends import LocalShellBackend
    from app.runtime import _local_shell_backend_for_policy

    policy = PermissionPolicy(
        filesystem_read=PermissionDecision.ALLOW, filesystem_write=PermissionDecision.ALLOW,
    )
    backend = _local_shell_backend_for_policy(LocalShellBackend, policy, root_dir=tmp_path)
    path = tmp_path / "AGENTS.md"
    assert backend.write("/AGENTS.md", "Project rules").error is None
    assert backend.read("/AGENTS.md").error is None
    assert backend.edit("AGENTS.md", "Project", "Updated").error is None
    assert path.read_text(encoding="utf-8") == "Updated rules"
    assert backend.delete("/AGENTS.md").error is None
    assert not path.exists()


def test_agents_are_loaded_for_every_run_without_special_tool(tmp_path):
    from app.conversation_history import ConversationHistoryScope
    from app.service import RuntimeService
    from app.store import Store

    async def exercise():
        with Store(tmp_path / "state.sqlite3") as store:
            root = tmp_path / "Project"
            root.mkdir()
            (root / "AGENTS.md").write_text("Use the workspace Python.\n", encoding="utf-8")
            project = store.open_project(str(root))
            conversation = store.create_conversation(project.id)
            service = RuntimeService(store)
            requests = []

            async def adapter_start(request):
                requests.append(request)
                assert "update_project_agents" not in {tool.name for tool in request.builtin_tool_bundle.tools}
                yield RuntimeEvent(kind="completed", payload={})

            service.adapter.start = adapter_start
            try:
                _, run, _ = await service.start(
                    conversation.id, "继续处理任务", conversation_history_scope=ConversationHistoryScope(),
                )
                await service._tasks[run.id]
            finally:
                await service.shutdown()
            assert "Use the workspace Python." in requests[0].project_instructions[0]

    asyncio.run(exercise())
