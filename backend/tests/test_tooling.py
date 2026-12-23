import json
import asyncio
from types import SimpleNamespace

import pytest

from app.tooling import BUILTIN_TOOL_SOURCE, BuiltinToolCatalog, ToolBinding, ToolBundle
from app.tool_packages import ToolManager
from app.service import RuntimeService
from app.store import Store
from app.web_access import WEB_ACCESS_CAPABILITY
from app.web_research import WEB_RESEARCH_CAPABILITY
from app.desktop_ui import DESKTOP_UI_CAPABILITY, create_desktop_ui_bundle
from app.models import PermissionDecision, PermissionPolicy
from app.resource_management import (
    AGENT_MANAGEMENT_CAPABILITY,
    MCP_MANAGEMENT_CAPABILITY,
    SKILL_MANAGEMENT_CAPABILITY,
    TOOL_MANAGEMENT_CAPABILITY,
)


def _tool(name: str):
    return SimpleNamespace(name=name)


def test_tool_bundle_exposes_sources_approval_names_and_closes_once():
    closed: list[str] = []
    bundle = ToolBundle(
        bindings=(
            ToolBinding(_tool("web.search")),
            ToolBinding(_tool("web.open"), source="builtin", requires_approval=False),
        ),
        close_callback=lambda: closed.append("closed"),
    )

    assert bundle.tools == [_tool("web.search"), _tool("web.open")]
    assert bundle.tool_sources == {"web.search": BUILTIN_TOOL_SOURCE, "web.open": BUILTIN_TOOL_SOURCE}
    assert bundle.approval_tool_names == {"web.search"}

    bundle.add_tools([_tool("mcp__global__docs__search")], source="mcp", requires_approval=True)
    assert bundle.tool_sources["mcp__global__docs__search"] == "mcp"
    assert bundle.approval_tool_names == {"web.search", "mcp__global__docs__search"}

    bundle.close()
    bundle.close()

    assert closed == ["closed"]
    with pytest.raises(RuntimeError, match="closed"):
        bundle.add_tools([_tool("late.tool")], source="builtin", requires_approval=False)


def test_tool_bundle_combines_and_closes_each_child_in_reverse_order():
    closed: list[str] = []
    first = ToolBundle.from_tools([_tool("web.search")], source="builtin", requires_approval=False, close_callback=lambda: closed.append("first"))
    second = ToolBundle.from_tools([_tool("mcp__global__docs__search")], source="mcp", requires_approval=True, close_callback=lambda: closed.append("second"))

    combined = ToolBundle.combine(first, second)

    assert combined.tool_sources == {"web.search": "builtin", "mcp__global__docs__search": "mcp"}
    assert combined.approval_tool_names == {"mcp__global__docs__search"}
    combined.close()
    combined.close()

    assert closed == ["second", "first"]


def test_builtin_catalog_closes_previously_created_bundles_when_a_later_factory_fails():
    closed: list[str] = []
    catalog = BuiltinToolCatalog()
    catalog.register(
        "builtin:first",
        lambda **_kwargs: ToolBundle.from_tools(
            [_tool("first.tool")],
            source="builtin",
            requires_approval=False,
            close_callback=lambda: closed.append("first"),
        ),
    )
    catalog.register("builtin:failing", lambda **_kwargs: (_ for _ in ()).throw(RuntimeError("factory failed")))

    with pytest.raises(RuntimeError, match="factory failed"):
        catalog.resolve(("builtin:first", "builtin:failing"))

    assert closed == ["first"]


def test_tool_bundle_rejects_duplicate_or_unnamed_tools():
    with pytest.raises(ValueError, match="non-empty name"):
        ToolBinding(SimpleNamespace())
    with pytest.raises(ValueError, match="duplicate"):
        ToolBundle.from_tools([_tool("web.search"), _tool("web.search")], source="builtin", requires_approval=False)


def test_tool_bundle_shares_identical_mcp_registration_but_closes_both_views():
    shared = _tool("mcp__project__docs__search")
    closed = []
    parent = ToolBundle.from_tools([shared], source="mcp", requires_approval=True, close_callback=lambda: closed.append("parent"))
    child = ToolBundle.from_tools([shared], source="mcp", requires_approval=True, close_callback=lambda: closed.append("child"))

    combined = ToolBundle.combine(parent, child)

    assert combined.tools == [shared]
    assert parent.tools == child.tools == [shared]
    assert combined.approval_tool_names == {shared.name}
    combined.close()
    combined.close()
    assert closed == ["child", "parent"]


def test_tool_bundle_shares_repeated_builtin_capability_registration():
    schema = object()
    parent_tool = SimpleNamespace(name="list_skills", args_schema=schema)
    child_tool = SimpleNamespace(name="list_skills", args_schema=schema)
    closed = []
    parent = ToolBundle(
        bindings=(ToolBinding(
            tool=parent_tool,
            source="builtin",
            requires_approval=True,
            capability_ref="builtin:skill-management",
        ),),
        close_callback=lambda: closed.append("parent"),
    )
    child = ToolBundle(
        bindings=(ToolBinding(
            tool=child_tool,
            source="builtin",
            requires_approval=True,
            capability_ref="builtin:skill-management",
        ),),
        close_callback=lambda: closed.append("child"),
    )

    combined = ToolBundle.combine(parent, child)

    assert combined.tools == [parent_tool]
    assert combined.approval_tool_names == {"list_skills"}
    combined.close()
    assert closed == ["child", "parent"]


@pytest.mark.parametrize("conflict", ["implementation", "schema", "source", "approval", "capability", "builtin"])
def test_tool_bundle_rejects_conflicting_shared_registrations(conflict):
    shared = _tool("mcp__project__docs__search")
    source = "builtin" if conflict == "builtin" else "mcp"
    parent = ToolBundle.from_tools([shared], source=source, requires_approval=True)
    other = _tool(shared.name) if conflict in {"implementation", "schema"} else shared
    if conflict == "schema":
        shared.args_schema = {"type": "object"}
        other.args_schema = {"type": "string"}
    child = ToolBundle.from_tools(
        [other], source="builtin" if conflict == "source" else source,
        requires_approval=conflict != "approval",
        capability_ref="mcp:project:other" if conflict == "capability" else None,
    )
    with pytest.raises(ValueError, match="Conflicting tool registration.*mcp__project__docs__search"):
        ToolBundle.combine(parent, child)


def test_builtin_catalog_uses_static_factories_and_rejects_unknown_or_duplicate_capabilities():
    catalog = BuiltinToolCatalog()
    catalog.register(
        "builtin:web-access",
        lambda **_kwargs: ToolBundle.from_tools([_tool("web.search")], source="builtin", requires_approval=False),
    )

    resolved = catalog.resolve(("builtin:web-access",))

    assert catalog.capabilities == ("builtin:web-access",)
    assert resolved.tool_sources == {"web.search": "builtin"}
    with pytest.raises(ValueError, match="already registered"):
        catalog.register("builtin:web-access", lambda: ToolBundle())
    with pytest.raises(ValueError, match="Unknown"):
        catalog.resolve(("builtin:unknown",))
    with pytest.raises(ValueError, match="must start"):
        catalog.register("web-access", lambda: ToolBundle())


def test_builtin_catalog_filters_disabled_capabilities_and_tools():
    catalog = BuiltinToolCatalog()
    catalog.register(
        "builtin:sample",
        lambda **_kwargs: ToolBundle.from_tools(
            [_tool("sample.one"), _tool("sample.two")],
            source="builtin",
            requires_approval=False,
            base_chat_tool_names=("sample.one", "sample.two"),
            system_prompt_instructions=("Use sample tools when requested.",),
        ),
    )

    filtered = catalog.resolve(
        ("builtin:sample",),
        tool_filter=lambda _capability, name: name == "sample.two",
    )
    assert [tool.name for tool in filtered.tools] == ["sample.two"]
    assert filtered.base_chat_tool_names == {"sample.two"}
    assert filtered.system_prompt_instructions == ("Use sample tools when requested.",)

    disabled = catalog.resolve(("builtin:sample",), enabled_capabilities=())
    assert disabled.tools == []
    assert disabled.system_prompt_instructions == ()


def test_runtime_service_keeps_core_web_capability_when_catalog_is_injected(tmp_path):
    catalog = BuiltinToolCatalog()
    catalog.register(
        "builtin:custom",
        lambda **_kwargs: ToolBundle(),
    )

    RuntimeService(Store(tmp_path / "foundation.sqlite3"), builtin_tool_catalog=catalog)

    assert WEB_ACCESS_CAPABILITY in catalog.capabilities
    assert WEB_RESEARCH_CAPABILITY in catalog.capabilities
    assert {SKILL_MANAGEMENT_CAPABILITY, MCP_MANAGEMENT_CAPABILITY, AGENT_MANAGEMENT_CAPABILITY, TOOL_MANAGEMENT_CAPABILITY} <= set(catalog.capabilities)
    assert DESKTOP_UI_CAPABILITY in catalog.capabilities

    project_path = tmp_path / "project"
    project_path.mkdir()
    resolved = catalog.resolve(
        (SKILL_MANAGEMENT_CAPABILITY, MCP_MANAGEMENT_CAPABILITY, AGENT_MANAGEMENT_CAPABILITY, TOOL_MANAGEMENT_CAPABILITY),
        project=SimpleNamespace(canonical_path=str(project_path)),
    )
    assert {tool.name for tool in resolved.tools} == {
        "list_skills", "read_skill", "create_skill", "install_skill", "update_skill", "delete_skill",
        "list_mcp_servers", "read_mcp_server", "register_mcp_server", "delete_mcp_server",
        "list_agents", "read_agent", "list_builtin_capabilities", "install_agent", "update_agent", "delete_agent",
        "list_tool_packages", "create_tool", "install_tool", "update_tool", "delete_tool",
    }
    builtin_tool = next(tool for tool in resolved.tools if tool.name == "list_builtin_capabilities")
    assert set(json.loads(builtin_tool.invoke({}))) == set(catalog.capabilities)


def test_builtin_tool_switches_are_persisted_and_terminal_is_off_by_default(tmp_path):
    manager = ToolManager(tmp_path / "state")
    assert manager.builtin_capability_enabled("builtin:desktop-ui") is True
    assert manager.builtin_tool_enabled("builtin:desktop-ui", "manage_terminal") is False
    assert manager.builtin_tool_enabled("builtin:desktop-ui", "other_tool") is True

    manager.set_builtin_capability_enabled("builtin:desktop-ui", enabled=False)
    manager.set_builtin_tool_enabled("builtin:desktop-ui", "manage_terminal", enabled=True)
    reloaded = ToolManager(tmp_path / "state")
    assert reloaded.builtin_capability_enabled("builtin:desktop-ui") is False
    assert reloaded.builtin_tool_enabled("builtin:desktop-ui", "manage_terminal") is True

    reloaded.set_builtin_capability_enabled("builtin:desktop-ui", enabled=True)
    assert reloaded.builtin_capability_enabled("builtin:desktop-ui") is True


def test_desktop_ui_tool_opens_only_in_desktop_runtime():
    desktop_bundle = create_desktop_ui_bundle(
        web_runtime=False,
        request_terminal_command=lambda command, terminal_index: f"Terminal run request sent: {command} ({terminal_index}).",
    )
    web_bundle = create_desktop_ui_bundle(web_runtime=True)

    assert [tool.name for tool in desktop_bundle.tools] == ["manage_terminal"]
    assert desktop_bundle.approval_tool_names == set()
    assert desktop_bundle.tools[0].invoke({"action": "open"}) == "Terminal open request sent to the desktop preview."
    assert desktop_bundle.tools[0].invoke({"action": "close", "terminal_index": 2}) == "Terminal close request sent to the desktop preview."
    assert desktop_bundle.tools[0].invoke({"action": "switch", "terminal_index": 2}) == "Terminal switch request sent to the desktop preview."
    with pytest.raises(ValueError, match="terminal_index is required"):
        desktop_bundle.tools[0].invoke({"action": "switch"})
    assert desktop_bundle.tools[0].invoke({"action": "run", "command": "Get-ChildItem"}) == "Terminal run request sent: Get-ChildItem (None)."
    with pytest.raises(ValueError, match="command is required"):
        desktop_bundle.tools[0].invoke({"action": "run"})
    assert web_bundle.tools == []


def test_terminal_command_runs_follow_the_project_execution_permission():
    denied = create_desktop_ui_bundle(permission_policy=PermissionPolicy(execute=PermissionDecision.DENY))
    allowed = create_desktop_ui_bundle(
        permission_policy=PermissionPolicy(execute=PermissionDecision.ALLOW),
        request_terminal_command=lambda command, terminal_index: "sent",
    )

    assert denied.tools[0].args_schema.model_json_schema()["properties"]["action"]["enum"] == ["open", "close", "switch"]
    assert allowed.tools[0].args_schema.model_json_schema()["properties"]["action"]["enum"] == ["open", "close", "switch", "run"]
    assert "action=run" not in denied.tools[0].description
    assert "action=run" in allowed.tools[0].description
    assert "execution is unavailable" in denied.system_prompt_instructions[0]

    no_delivery = create_desktop_ui_bundle()
    assert no_delivery.tools[0].args_schema.model_json_schema()["properties"]["action"]["enum"] == ["open", "close", "switch"]


@pytest.mark.asyncio
async def test_terminal_command_tool_waits_for_desktop_acknowledgement(tmp_path):
    service = RuntimeService(Store(tmp_path / "terminal-ack.sqlite3"))
    queue = service.subscribe_runtime_events()
    pending = asyncio.create_task(asyncio.to_thread(
        service.request_terminal_command,
        "echo hello",
        2,
        conversation_id="conversation-1",
        run_id="run-1",
        timeout_seconds=2,
    ))

    event = await asyncio.wait_for(queue.get(), timeout=1)
    assert event["kind"] == "terminal.command"
    assert event["conversation_id"] == "conversation-1"
    assert event["run_id"] == "run-1"
    assert event["command"] == "echo hello"
    assert event["terminal_index"] == 2
    assert service.acknowledge_terminal_command(
        event["tool_call_id"],
        succeeded=True,
        output="hello\n",
        exit_code=0,
    )
    assert await pending == "Exit code: 0\nOutput:\nhello\n"

    failed = asyncio.create_task(asyncio.to_thread(
        service.request_terminal_command,
        "echo fail",
        None,
        conversation_id="conversation-1",
        run_id="run-2",
        timeout_seconds=2,
    ))
    failed_event = await asyncio.wait_for(queue.get(), timeout=1)
    assert service.acknowledge_terminal_command(
        failed_event["tool_call_id"],
        succeeded=False,
        error="PTY is closed",
    )
    with pytest.raises(RuntimeError, match="PTY is closed"):
        await failed

    service.unsubscribe_runtime_events(queue)
    await service.shutdown()


def test_builtin_tool_settings_catalog_lists_registered_tools_without_mutation():
    from app.main import _builtin_tool_catalog

    capabilities = _builtin_tool_catalog(None)
    tools_by_capability = {
        capability["id"]: capability["tools"]
        for capability in capabilities
    }

    assert capabilities
    assert all(capability["status"] == "ready" for capability in capabilities)
    assert "browser_send_screenshot" in {tool["name"] for tool in tools_by_capability["builtin:browser"]}
    assert "generate_video" in {
        tool["name"] for tool in tools_by_capability["builtin:video-generation"]
    }
    assert [tool["name"] for tool in tools_by_capability[DESKTOP_UI_CAPABILITY]] == ["manage_terminal"]
    assert all(
        isinstance(tool["input_schema"], dict)
        for capability in capabilities
        for tool in capability["tools"]
    )
