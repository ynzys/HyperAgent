from __future__ import annotations

from pathlib import Path

import pytest

from app.models import PermissionDecision, PermissionPolicy
from app.tooling import ToolRegistry, ToolResolutionError, WorkspaceReadTools


def events():
    captured: list[tuple[str, dict[str, object]]] = []
    return captured, lambda kind, payload: captured.append((kind, payload))


def test_workspace_read_tools_stay_inside_the_project_and_emit_audit_events(tmp_path: Path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "notes.txt").write_bytes(b"First line\nNeedle in the project\n")
    (tmp_path / "outside.txt").write_text("private", encoding="utf-8")
    captured, emit = events()
    tools = WorkspaceReadTools(workspace, emit)

    assert tools.list_directory() == {
        "path": "",
        "entries": [{"name": "notes.txt", "path": "notes.txt", "kind": "file"}],
        "truncated": False,
    }
    assert tools.read_file("notes.txt") == {
        "path": "notes.txt",
        "content": "First line\nNeedle in the project\n",
        "bytes": 33,
    }
    assert tools.search("needle") == {
        "path": "",
        "query": "needle",
        "matches": [{"path": "notes.txt", "line": 2, "text": "Needle in the project"}],
        "truncated": False,
    }

    with pytest.raises(ValueError, match="escapes the current project"):
        tools.read_file("../outside.txt")
    with pytest.raises(ValueError, match="must be relative"):
        tools.read_file(str(tmp_path / "outside.txt"))

    result = tools._invoke("workspace_read_file", "notes.txt", tools.read_file)
    assert "Needle in the project" in result
    assert [kind for kind, _payload in captured] == ["tool.started", "tool.completed"]
    assert captured[-1][1]["result"] == {"bytes": 33}


def test_tool_registry_never_treats_a_client_tool_id_as_authority():
    registry = ToolRegistry()
    controlled = PermissionPolicy()

    resolution = registry.resolve(["workspace.read"], controlled)
    assert resolution.requested_ids == ("workspace.read",)
    assert resolution.resolved_ids == ()
    assert resolution.approval_required_ids == ("workspace.read",)

    allowed = registry.resolve(
        ["workspace.read", "workspace.read"],
        controlled.model_copy(update={"workspace_read": PermissionDecision.ALLOW}),
    )
    assert allowed.resolved_ids == ("workspace.read",)

    with pytest.raises(ToolResolutionError, match="denies workspace read"):
        registry.resolve(["workspace.read"], controlled.model_copy(update={"workspace_read": PermissionDecision.DENY}))
    with pytest.raises(ToolResolutionError, match="Unknown tool"):
        registry.resolve(["shell.execute"], controlled)
