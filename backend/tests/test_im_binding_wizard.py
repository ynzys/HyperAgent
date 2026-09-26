from __future__ import annotations

import asyncio
from pathlib import Path

from app.im import BindingRegistry, FakeImTransport, ImEndpoint, ImStatusHub
from app.im.binding_wizard import ImBindingWizard
from app.im.gateway import ImGateway
from app.store import Store


def _endpoint(channel_id: str = "feishu-bot") -> ImEndpoint:
    return ImEndpoint(
        provider="feishu",
        channel_id=channel_id,
        subject_type="group",
        subject_id="oc_product_room",
        display_name="Product room",
    )


def _last_text(transport: FakeImTransport) -> str:
    return str(transport.deliveries[-1][1]["payload"]["text"])


def test_wizard_binds_to_existing_project_conversation_with_signed_choices(tmp_path: Path) -> None:
    async def scenario() -> None:
        state_root = tmp_path / "state"
        workspace = tmp_path / "workspace"
        workspace.mkdir()
        store = Store(state_root / "foundation.sqlite3")
        project = store.open_project(str(workspace))
        conversation = store.create_conversation(project.id)
        transport = FakeImTransport()
        registry = BindingRegistry(ImStatusHub())
        gateway = ImGateway(registry, store, object(), transport)
        wizard = ImBindingWizard(store, gateway, transport, state_root)
        endpoint = _endpoint()
        try:
            await wizard.handle(endpoint, "hello")
            project_prompt = _last_text(transport)
            assert project.id not in project_prompt
            assert "回复序号（如 1）" in project_prompt
            project_token = next(iter(wizard._states[endpoint.key].project_tokens))

            invalid = project_token[:-1] + ("A" if project_token[-1] != "A" else "B")
            await wizard.handle(endpoint, invalid)
            assert "序号无效" in _last_text(transport)

            await wizard.handle(endpoint, "1")
            conversation_prompt = _last_text(transport)
            assert conversation.id not in conversation_prompt
            assert "回复序号（如 1）" in conversation_prompt
            await wizard.handle(endpoint, "1")
            confirmation = _last_text(transport)
            assert "任何能与此飞书机器人互动的身份" in confirmation

            result = await wizard.handle(endpoint, "o")
            assert result == {"wizard": "bound", "conversation_id": conversation.id}
            binding = await registry.binding_for_endpoint(endpoint.key)
            assert binding is not None
            assert binding.conversation_id == conversation.id
            assert binding.state == "active"
            assert [message.content for message in store.conversation_detail(conversation.id).messages] == []
            assert len(wizard._locks) == 0
        finally:
            store.close()

    asyncio.run(scenario())


def test_wizard_keeps_two_digit_project_numbers_visible(tmp_path: Path) -> None:
    async def scenario() -> None:
        state_root = tmp_path / "state"
        store = Store(state_root / "foundation.sqlite3")
        transport = FakeImTransport()
        registry = BindingRegistry(ImStatusHub())
        gateway = ImGateway(registry, store, object(), transport)
        wizard = ImBindingWizard(store, gateway, transport, state_root)
        endpoint = _endpoint("two-digit-project-bot")
        try:
            projects = []
            for index in range(10):
                workspace = tmp_path / f"workspace-{index}"
                workspace.mkdir()
                projects.append(store.open_project(str(workspace)))
            conversations = [
                store.create_conversation(projects[9].id)
                for _ in range(10)
            ]

            await wizard.handle(endpoint, "hello")
            prompt = _last_text(transport)
            project_lines = prompt.splitlines()
            assert project_lines[1] == ""
            assert project_lines[2:12] == [f"- 【{index}】 " + project.display_name for index, project in enumerate(projects, 1)]
            assert project_lines[12] == ""
            assert not any(line.startswith("0. ") for line in project_lines)

            result = await wizard.handle(endpoint, "10")
            assert result == {"wizard": "conversation", "project_id": projects[9].id}
            conversation_prompt = _last_text(transport)
            conversation_lines = conversation_prompt.splitlines()
            assert conversation_lines[1] == ""
            assert conversation_lines[2:12] == [f"- 【{index}】 " + conversation.title for index, conversation in enumerate(conversations, 1)]
            assert conversation_lines[12] == ""
            assert not any(line.startswith("0. ") for line in conversation_lines)

            result = await wizard.handle(endpoint, "10")
            assert result == {"wizard": "confirm", "conversation_id": conversations[9].id}
        finally:
            store.close()

    asyncio.run(scenario())


def test_wizard_creates_an_im_project_inside_runtime_state_root(tmp_path: Path) -> None:
    async def scenario() -> None:
        state_root = tmp_path / "state"
        store = Store(state_root / "foundation.sqlite3")
        transport = FakeImTransport()
        registry = BindingRegistry(ImStatusHub())
        gateway = ImGateway(registry, store, object(), transport)
        events: list[tuple[str, dict[str, str | None]]] = []
        wizard = ImBindingWizard(
            store,
            gateway,
            transport,
            state_root,
            lambda kind, **payload: events.append((kind, payload)),
        )
        endpoint = _endpoint("new-project-bot")
        try:
            await wizard.handle(endpoint, "start")
            result = await wizard.handle(endpoint, "n")
            assert result == {"wizard": "project_name"}
            assert "请输入新项目的目录名称" in _last_text(transport)

            result = await wizard.handle(endpoint, "产品助手项目")
            assert result["wizard"] == "conversation"
            assert "IM 专用项目" in _last_text(transport)
            project = store.project(result["project_id"])
            project_path = Path(project.canonical_path)
            assert project.display_name == "产品助手项目"
            assert project_path == (state_root / "im-projects" / "产品助手项目").resolve()
            assert events == [("workspace.project.created", {
                "project_id": project.id,
                "conversation_id": None,
                "source": "im",
            })]

            await wizard.handle(endpoint, "新建")
            assert events[-1] == ("workspace.conversation.created", {
                "project_id": project.id,
                "conversation_id": store.conversations(project.id)[-1].id,
                "source": "im",
            })
            result = await wizard.handle(endpoint, "yes")

            assert result["wizard"] == "bound"
            project_path = Path(store.project(store.conversation_summary(result["conversation_id"]).project_id).canonical_path)
            assert project_path.is_relative_to(state_root / "im-projects")
            assert project_path.is_dir()
        finally:
            store.close()

    asyncio.run(scenario())


def test_wizard_rejects_unsafe_and_existing_im_project_names(tmp_path: Path) -> None:
    async def scenario() -> None:
        state_root = tmp_path / "state"
        existing_root = state_root / "im-projects"
        existing_root.mkdir(parents=True)
        (existing_root / "已有项目").mkdir()
        store = Store(state_root / "foundation.sqlite3")
        transport = FakeImTransport()
        registry = BindingRegistry(ImStatusHub())
        gateway = ImGateway(registry, store, object(), transport)
        wizard = ImBindingWizard(store, gateway, transport, state_root)
        endpoint = _endpoint("unsafe-project-name-bot")
        try:
            await wizard.handle(endpoint, "start")
            await wizard.handle(endpoint, "new")

            for unsafe_name in ("../outside", r"..\outside", "NUL", "NUL .txt", "trailing.", "bad/name"):
                result = await wizard.handle(endpoint, unsafe_name)
                assert result == {"wizard": "project_name", "invalid_choice": True}
                assert "目录名称无效" in _last_text(transport)

            result = await wizard.handle(endpoint, "已有项目")
            assert result == {"wizard": "project_name", "invalid_choice": True}
            assert "已存在" in _last_text(transport)

            result = await wizard.handle(endpoint, "新项目")
            assert result["wizard"] == "conversation"
            assert Path(store.project(result["project_id"]).canonical_path) == (existing_root / "新项目").resolve()
        finally:
            store.close()

    asyncio.run(scenario())


def test_wizard_accepts_short_cancel_alias(tmp_path: Path) -> None:
    async def scenario() -> None:
        state_root = tmp_path / "state"
        store = Store(state_root / "foundation.sqlite3")
        transport = FakeImTransport()
        registry = BindingRegistry(ImStatusHub())
        gateway = ImGateway(registry, store, object(), transport)
        wizard = ImBindingWizard(store, gateway, transport, state_root)
        endpoint = _endpoint("cancel-alias-bot")
        try:
            await wizard.handle(endpoint, "start")
            result = await wizard.handle(endpoint, "c")
            assert result == {"wizard": "cancelled"}
            assert "已取消绑定" in _last_text(transport)
        finally:
            store.close()

    asyncio.run(scenario())


def test_active_endpoint_unbind_requires_exact_command_and_confirmation(tmp_path: Path) -> None:
    async def scenario() -> None:
        state_root = tmp_path / "state"
        workspace = tmp_path / "workspace"
        workspace.mkdir()
        store = Store(state_root / "foundation.sqlite3")
        project = store.open_project(str(workspace))
        conversation = store.create_conversation(project.id)
        transport = FakeImTransport()
        registry = BindingRegistry(ImStatusHub())
        gateway = ImGateway(registry, store, object(), transport)
        wizard = ImBindingWizard(store, gateway, transport, state_root)
        endpoint = _endpoint("active-unbind-bot")
        try:
            binding = await gateway.bind_endpoint(endpoint, conversation.id)
            transport.deliveries.clear()
            assert binding["snapshot"].bindings[0].state == "active"
            current = await registry.binding_for_endpoint(endpoint.key)
            assert current is not None

            assert await wizard.handle_active(endpoint, current.generation, "请帮我解绑") is None
            assert await registry.binding_for_endpoint(endpoint.key) is not None
            assert transport.deliveries == []

            pending = await wizard.handle_active(endpoint, current.generation, "解绑")
            assert pending == {"unbind": "confirmation_required"}
            assert await registry.binding_for_endpoint(endpoint.key) is not None
            assert "确认解除" in _last_text(transport)

            cancelled = await wizard.handle_active(endpoint, current.generation, "取消")
            assert cancelled == {"unbind": "cancelled"}
            assert await registry.binding_for_endpoint(endpoint.key) is not None

            await wizard.handle_active(endpoint, current.generation, "/hydro unbind")
            completed = await wizard.handle_active(endpoint, current.generation, "/hydro confirm-unbind")
            assert completed == {"unbind": "completed"}
            assert await registry.binding_for_endpoint(endpoint.key) is None
            assert "已解除绑定" in _last_text(transport)
        finally:
            store.close()

    asyncio.run(scenario())


def test_active_unbind_confirmation_cannot_remove_a_rebound_endpoint(tmp_path: Path) -> None:
    async def scenario() -> None:
        state_root = tmp_path / "state"
        workspace = tmp_path / "workspace"
        workspace.mkdir()
        store = Store(state_root / "foundation.sqlite3")
        project = store.open_project(str(workspace))
        first = store.create_conversation(project.id)
        second = store.create_conversation(project.id)
        transport = FakeImTransport()
        registry = BindingRegistry(ImStatusHub())
        gateway = ImGateway(registry, store, object(), transport)
        wizard = ImBindingWizard(store, gateway, transport, state_root)
        endpoint = _endpoint("stale-unbind-bot")
        try:
            await gateway.bind_endpoint(endpoint, first.id)
            current = await registry.binding_for_endpoint(endpoint.key)
            assert current is not None
            await wizard.handle_active(endpoint, current.generation, "解绑")
            assert await registry.unbind(endpoint.key, current.generation) is True
            rebound = await gateway.bind_endpoint(endpoint, second.id)
            completed = await wizard.handle_active(endpoint, rebound["snapshot"].bindings[0].generation, "确认解绑")
            assert completed == {"unbind": "stale"}
            assert (await registry.binding_for_endpoint(endpoint.key)).conversation_id == second.id
        finally:
            store.close()

    asyncio.run(scenario())
