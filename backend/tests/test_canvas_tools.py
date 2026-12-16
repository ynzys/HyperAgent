from threading import Event, Thread

import pytest
from langchain_core.utils.function_calling import convert_to_openai_tool

from app.canvas_tools import (
    AddCanvasElementsInput,
    CanvasActionBridge,
    CanvasViewInput,
    CloseAllCanvasesInput,
    CloseCanvasInput,
    CreateCanvasInput,
    DeleteCanvasElementsInput,
    OpenCanvasInput,
    ReadCanvasInput,
    RenameCanvasInput,
    SelectCanvasInput,
    UpdateCanvasElementsInput,
    create_canvas_tool_bundle,
)
from app.models import PermissionDecision, PermissionPolicy


def test_canvas_action_arguments_are_strict_and_bounded():
    assert ReadCanvasInput(path="excalidraw/sketch.excalidraw", offset=25).offset == 25
    with pytest.raises(ValueError):
        ReadCanvasInput(path="../secret.excalidraw")
    with pytest.raises(ValueError):
        AddCanvasElementsInput(elements=[{"type": "rectangle", "x": 0, "y": 0, "width": -1}])
    freedraw = AddCanvasElementsInput(elements=[{
        "type": "freedraw", "x": 300, "y": 200,
        "points": [[0, 0], [12, 8], [24, 18]],
        "stroke": "#1e1e1e", "stroke_style": "dashed",
        "stroke_width_preset": "bold", "pressure_mode": "variable",
        "roughness_preset": "cartoonist", "opacity": 80,
    }])
    assert freedraw.elements[0].points == [[0, 0], [12, 8], [24, 18]]
    assert freedraw.elements[0].stroke_style == "dashed"
    assert freedraw.elements[0].stroke_width_preset == "bold"
    assert freedraw.elements[0].roughness_preset == "cartoonist"
    assert freedraw.elements[0].pressure_mode == "variable"
    manual_pressure = AddCanvasElementsInput(elements=[{
        "type": "freedraw", "x": 300, "y": 200,
        "points": [[0, 0], [12, 8]], "pressures": [0.2, 1],
    }])
    assert manual_pressure.elements[0].pressures == [0.2, 1]
    with pytest.raises(ValueError):
        AddCanvasElementsInput(elements=[{
            "type": "freedraw", "x": 300, "y": 200,
            "points": [[0, 0], [10, 10]], "stroke_width": 2, "stroke_width_preset": "bold",
        }])
    with pytest.raises(ValueError):
        AddCanvasElementsInput(elements=[{
            "type": "freedraw", "x": 300, "y": 200,
            "points": [[0, 0], [10, 10]], "pressures": [0.1, 0.9], "pressure_mode": "variable",
        }])
    with pytest.raises(ValueError):
        AddCanvasElementsInput(elements=[{
            "type": "freedraw", "x": 300, "y": 200, "points": [[0, 0]],
        }])
    with pytest.raises(ValueError):
        AddCanvasElementsInput(elements=[{
            "type": "freedraw", "x": 300, "y": 200,
            "points": [[0, 0], [10, 10]], "pressures": [0.2],
        }])
    with pytest.raises(ValueError):
        AddCanvasElementsInput(elements=[{
            "type": "freedraw", "x": 300, "y": 200, "points": [[0, 0, 5], [10, 10]],
        }])
    with pytest.raises(ValueError):
        AddCanvasElementsInput(elements=[{
            "type": "arrow", "x": 0, "y": 0, "end_x": 10, "end_y": 10,
            "points": [[0, 0], [10, 10]],
        }])
    with pytest.raises(ValueError):
        UpdateCanvasElementsInput(updates=[{"id": "element-1"}])
    styled_update = UpdateCanvasElementsInput(updates=[{
        "id": "element-1", "stroke_style": "dotted", "stroke_width_preset": "extra_bold",
        "roughness_preset": "architect", "opacity": 65,
    }])
    assert styled_update.updates[0].stroke_style == "dotted"
    with pytest.raises(ValueError):
        UpdateCanvasElementsInput(updates=[{
            "id": "element-1", "stroke_width": 2, "stroke_width_preset": "bold",
        }])


def test_canvas_add_tool_schema_supports_batch_freedraw_with_provider_compatible_points():
    payload = {
        "elements": [
            {
                "type": "freedraw", "x": 10, "y": 20,
                "points": [[0, 0], [15, 12]], "stroke": "#1e1e1e",
                "stroke_width": 3, "opacity": 80,
            },
            {
                "type": "freedraw", "x": 40, "y": 50,
                "points": [[0, 0], [12, 18]], "stroke": "#ff0000",
                "pressure_mode": "constant",
            },
        ],
    }
    request = AddCanvasElementsInput.model_validate(payload)

    schema = AddCanvasElementsInput.model_json_schema()
    points = schema["$defs"]["CanvasFreeDrawElement"]["properties"]["points"]
    point = points["items"]

    assert len(request.elements) == 2
    assert schema["properties"]["elements"]["maxItems"] == 30
    assert "prefixItems" not in point
    assert point["minItems"] == point["maxItems"] == 2
    assert "stroke_width" in schema["$defs"]["CanvasFreeDrawElement"]["properties"]
    assert "pressure_mode" in schema["$defs"]["CanvasFreeDrawElement"]["properties"]

    bundle = create_canvas_tool_bundle(
        permission_policy=PermissionPolicy(
            filesystem_read=PermissionDecision.ALLOW,
            filesystem_write=PermissionDecision.ALLOW,
        ),
        request_action=lambda _payload: "ok",
    )
    tool = next(item for item in bundle.tools if item.name == "add_canvas_elements")
    provider_schema = convert_to_openai_tool(tool)["function"]["parameters"]
    provider_variants = provider_schema["properties"]["elements"]["items"]["anyOf"]
    required_by_variant = [set(variant["required"]) for variant in provider_variants]

    def contains_prefix_items(value):
        if isinstance(value, dict):
            return "prefixItems" in value or any(contains_prefix_items(item) for item in value.values())
        if isinstance(value, list):
            return any(contains_prefix_items(item) for item in value)
        return False

    assert not contains_prefix_items(provider_schema)
    assert any({"type", "x", "y", "points"}.issubset(required) for required in required_by_variant)
    assert any({"type", "x", "y", "end_x", "end_y"}.issubset(required) for required in required_by_variant)
    assert any({"type", "x", "y", "text"}.issubset(required) for required in required_by_variant)
    assert tool.invoke(payload) == "ok"


def test_canvas_operation_schemas_require_their_operation_arguments():
    assert "elements" in AddCanvasElementsInput.model_json_schema()["required"]
    assert "updates" in UpdateCanvasElementsInput.model_json_schema()["required"]
    assert "element_ids" in DeleteCanvasElementsInput.model_json_schema()["required"]
    schema = AddCanvasElementsInput.model_json_schema()
    assert {"type", "x", "y", "points"}.issubset(schema["$defs"]["CanvasFreeDrawElement"]["required"])
    assert {"type", "x", "y", "end_x", "end_y"}.issubset(schema["$defs"]["CanvasLinearElement"]["required"])
    assert {"type", "x", "y", "text"}.issubset(schema["$defs"]["CanvasTextElement"]["required"])
    update_schema = UpdateCanvasElementsInput.model_json_schema()["$defs"]["UpdateCanvasElement"]
    assert all("required" in alternative for alternative in update_schema["anyOf"])
    assert CreateCanvasInput(path="excalidraw/notes.excalidraw").path == "excalidraw/notes.excalidraw"
    with pytest.raises(ValueError):
        CreateCanvasInput(path="nested/excalidraw/notes.excalidraw")
    with pytest.raises(ValueError):
        DeleteCanvasElementsInput(element_ids=["same", "same"])


def test_canvas_tools_follow_filesystem_permissions():
    denied = create_canvas_tool_bundle(
        permission_policy=PermissionPolicy(filesystem_read=PermissionDecision.DENY),
        request_action=lambda _payload: "{}",
    )
    read_only = create_canvas_tool_bundle(
        permission_policy=PermissionPolicy(
            filesystem_read=PermissionDecision.ALLOW,
            filesystem_write=PermissionDecision.DENY,
        ),
        request_action=lambda _payload: "{}",
    )

    assert denied.tools == []
    assert [tool.name for tool in read_only.tools] == [
        "read_canvas", "list_canvases", "list_open_canvases", "control_canvas_view",
        "select_canvas_elements", "open_canvas", "close_canvas", "close_all_canvases",
    ]


def test_canvas_tools_describe_distinct_canvas_navigation_actions():
    bundle = create_canvas_tool_bundle(
        permission_policy=PermissionPolicy(
            filesystem_read=PermissionDecision.ALLOW,
            filesystem_write=PermissionDecision.ALLOW,
        ),
        request_action=lambda payload: str(payload),
    )
    tools = {tool.name: tool for tool in bundle.tools}
    assert "choose" in tools["list_canvases"].description.lower()
    assert "canvas" in tools["open_canvas"].description.lower()
    assert "canvas" in tools["close_canvas"].description.lower()
    assert "rename_canvas" in tools
    assert "add_canvas_elements" in tools
    assert "save_canvas" in tools
    assert "path" in tools["open_canvas"].args_schema.model_fields
    assert "discard_unsaved_changes" in tools["close_canvas"].args_schema.model_fields


def test_canvas_tab_tools_forward_open_and_explicit_discard_choices():
    requests = []
    bundle = create_canvas_tool_bundle(
        permission_policy=PermissionPolicy(
            filesystem_read=PermissionDecision.ALLOW,
            filesystem_write=PermissionDecision.ALLOW,
        ),
        request_action=lambda payload: requests.append(payload) or '{"closed":true}',
    )

    tools = {tool.name: tool for tool in bundle.tools}
    opened = tools["open_canvas"].invoke({"path": "excalidraw/sketch.excalidraw"})
    closed = tools["close_canvas"].invoke({
        "path": "excalidraw/sketch.excalidraw", "discard_unsaved_changes": True,
    })
    closed_all = tools["close_all_canvases"].invoke({"discard_unsaved_changes": True})

    assert opened == '{"closed":true}'
    assert closed == '{"closed":true}'
    assert closed_all == '{"closed":true}'
    assert requests == [{
        "action": "open", "path": "excalidraw/sketch.excalidraw",
    }, {
        "action": "close", "path": "excalidraw/sketch.excalidraw", "discard_unsaved_changes": True,
    }, {
        "action": "close_all", "discard_unsaved_changes": True,
    }]


def test_canvas_content_tools_route_to_the_matching_actions():
    requests = []
    bundle = create_canvas_tool_bundle(
        permission_policy=PermissionPolicy(
            filesystem_read=PermissionDecision.ALLOW,
            filesystem_write=PermissionDecision.ALLOW,
        ),
        request_action=lambda payload: requests.append(payload) or "ok",
    )
    tools = {tool.name: tool for tool in bundle.tools}

    tools["create_canvas"].invoke({})
    tools["update_canvas_elements"].invoke({"updates": [{"id": "element-1", "x": 15}]})
    tools["delete_canvas_elements"].invoke({"element_ids": ["element-2"]})
    tools["save_canvas"].invoke({"path": "excalidraw/sketch.excalidraw"})
    tools["export_canvas_svg"].invoke({})

    assert requests == [
        {"action": "create"},
        {"action": "update", "updates": [{"id": "element-1", "x": 15}]},
        {"action": "delete", "element_ids": ["element-2"]},
        {"action": "save", "path": "excalidraw/sketch.excalidraw"},
        {"action": "export_svg"},
    ]


def test_list_canvases_tool_requests_a_project_scan():
    requests = []
    bundle = create_canvas_tool_bundle(
        permission_policy=PermissionPolicy(
            filesystem_read=PermissionDecision.ALLOW,
            filesystem_write=PermissionDecision.ALLOW,
        ),
        request_action=lambda payload: requests.append(payload) or '{"canvases":[]}',
    )

    result = next(tool for tool in bundle.tools if tool.name == "list_canvases").invoke({})

    assert result == '{"canvases":[]}'
    assert requests == [{"action": "list"}]


def test_list_open_canvases_tool_requests_preview_tab_state():
    requests = []
    bundle = create_canvas_tool_bundle(
        permission_policy=PermissionPolicy(
            filesystem_read=PermissionDecision.ALLOW,
            filesystem_write=PermissionDecision.ALLOW,
        ),
        request_action=lambda payload: requests.append(payload) or '{"canvases":[]}',
    )

    result = next(tool for tool in bundle.tools if tool.name == "list_open_canvases").invoke({})

    assert result == '{"canvases":[]}'
    assert requests == [{"action": "list_open"}]


def test_rename_canvas_tool_requests_a_validated_project_rename():
    requests = []
    bundle = create_canvas_tool_bundle(
        permission_policy=PermissionPolicy(
            filesystem_read=PermissionDecision.ALLOW,
            filesystem_write=PermissionDecision.ALLOW,
        ),
        request_action=lambda payload: requests.append(payload) or '{"renamed":true}',
    )

    result = next(tool for tool in bundle.tools if tool.name == "rename_canvas").invoke({
        "path": "excalidraw/sketch.excalidraw",
        "new_name": "architecture.excalidraw",
    })

    assert result == '{"renamed":true}'
    assert requests == [{
        "action": "rename",
        "path": "excalidraw/sketch.excalidraw",
        "new_name": "architecture.excalidraw",
    }]


def test_canvas_view_and_selection_tools_send_typed_actions():
    requests = []
    bundle = create_canvas_tool_bundle(
        permission_policy=PermissionPolicy(
            filesystem_read=PermissionDecision.ALLOW,
            filesystem_write=PermissionDecision.ALLOW,
        ),
        request_action=lambda payload: requests.append(payload) or "{}",
    )
    tools = {tool.name: tool for tool in bundle.tools}

    tools["control_canvas_view"].invoke({"action": "pan", "delta_x": 80, "delta_y": -30})
    tools["control_canvas_view"].invoke({"action": "center_canvas"})
    tools["control_canvas_view"].invoke({"action": "center_selection"})
    tools["select_canvas_elements"].invoke({"action": "select", "element_ids": ["element-1", "element-2"]})
    tools["select_canvas_elements"].invoke({"action": "clear"})

    assert requests == [
        {"action": "pan", "delta_x": 80, "delta_y": -30},
        {"action": "center_canvas"},
        {"action": "center_selection"},
        {"action": "select", "element_ids": ["element-1", "element-2"]},
        {"action": "clear"},
    ]
    with pytest.raises(ValueError):
        RenameCanvasInput(path="excalidraw/sketch.excalidraw", new_name="renamed.svg")
    with pytest.raises(ValueError):
        CanvasViewInput(action="pan", delta_x=10)
    assert CanvasViewInput(action="center_canvas").action == "center_canvas"
    assert CanvasViewInput(action="center_selection").action == "center_selection"
    with pytest.raises(ValueError):
        SelectCanvasInput(action="select")
    assert CloseCanvasInput().discard_unsaved_changes is False
    assert CloseAllCanvasesInput(discard_unsaved_changes=True).discard_unsaved_changes is True
    assert OpenCanvasInput(path="excalidraw/sketch.excalidraw").path == "excalidraw/sketch.excalidraw"


def test_canvas_action_bridge_claims_once_and_rejects_wrong_origin():
    bridge = CanvasActionBridge()
    published = []
    result = {}
    worker = Thread(target=lambda: result.setdefault(
        "value",
        bridge.request(
            {"action": "read"}, project_id="project-1", conversation_id="conversation-1", run_id="run-1",
            publish=published.append, cancel_event=Event(), timeout=2,
        ),
    ))
    worker.start()

    import time
    deadline = time.monotonic() + 1
    while not published and time.monotonic() < deadline:
        time.sleep(0.005)
    action_id = published[0]["tool_call_id"]
    assert bridge.claim(action_id, "project-other", "conversation-1") is None
    claim = bridge.claim(action_id, "project-1", "conversation-1")
    assert claim is not None
    assert bridge.claim(action_id, "project-1", "conversation-1") is None
    assert bridge.acknowledge(action_id, claim["claim_token"], {"total": 0}, None)
    worker.join(timeout=1)

    assert result["value"] == '{"total":0}'
    bridge.close()
