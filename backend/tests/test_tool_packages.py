from __future__ import annotations

import json
from pathlib import Path
from datetime import UTC, datetime
import threading
import time

import pytest

from app.models import Project
from app.tool_packages import ToolManager, parse_tool_package


def _package(
    root: Path,
    *,
    handler: str = "scripts/echo.py",
    schema: dict | None = None,
    source: str | None = None,
    timeout_seconds: int | None = None,
) -> Path:
    package = root / "echo-tools"
    (package / "scripts").mkdir(parents=True)
    (package / handler).parent.mkdir(parents=True, exist_ok=True)
    (package / handler).write_text(
        source or "import json, sys\npayload = json.load(sys.stdin)\nprint(json.dumps(payload['arguments']))\n",
        encoding="utf-8",
    )
    manifest = {
        "schema_version": 1,
        "id": "echo-tools",
        "version": "1.0.0",
        "description": "Test tool package",
        "tools": [{
            "name": "echo",
            "description": "Return the supplied message",
            "input_schema": schema or {
                "type": "object",
                "properties": {"message": {"type": "string"}},
                "required": ["message"],
                "additionalProperties": False,
            },
            "handler": handler,
        }],
    }
    if timeout_seconds is not None:
        manifest["tools"][0]["timeout_seconds"] = timeout_seconds
    (package / "tool.json").write_text(json.dumps(manifest), encoding="utf-8")
    return package


def _project(path: Path) -> Project:
    now = datetime.now(UTC)
    return Project(
        id="project-1", canonical_path=str(path), display_name="project",
        trust_state="trusted", created_at=now, last_opened_at=now,
    )


def test_local_tool_package_is_trusted_and_enabled_on_install_and_can_be_revoked(tmp_path: Path) -> None:
    manager = ToolManager(tmp_path / "state")
    source = _package(tmp_path / "source")
    project = _project(tmp_path / "workspace")

    installed = manager.install_local("project", str(source), project=project)
    assert installed.enabled
    assert installed.trusted
    assert len(manager.resolve(["project/echo-tools"], project)) == 1

    manager.set_enabled("project", "echo-tools", enabled=False, project=project)
    with pytest.raises(ValueError, match="missing, disabled, or untrusted"):
        manager.resolve(["project/echo-tools"], project)

    manager.set_enabled("project", "echo-tools", enabled=True, project=project)
    manager.set_trust("project", "echo-tools", trusted=False, project=project)
    assert not manager.catalog("project", project)[0].enabled
    assert not manager.catalog("project", project)[0].trusted


def test_tool_schema_and_utf8_handler_protocol_round_trip_through_shared_bundle(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("PYTHONUTF8", "0")
    manager = ToolManager(tmp_path / "state")
    source = _package(
        tmp_path / "source",
        source=(
            "import json, sys\n"
            "payload = json.load(sys.stdin)\n"
            "print(json.dumps(payload['arguments'], ensure_ascii=False))\n"
        ),
    )
    project = _project(tmp_path / "workspace")
    manager.install_local("project", str(source), project=project)
    resources = manager.resolve(["project/echo-tools"], project)

    bundle = manager.create_bundle(resources)
    tool = bundle.tools[0]
    assert tool.name == "tool__project_echo_tools__echo"
    assert tool.args_schema is not None
    assert json.loads(tool.invoke({"message": "项目介绍与语音测试"})) == {
        "ok": True,
        "result": {"message": "项目介绍与语音测试"},
    }
    assert bundle.approval_tool_names == {tool.name}
    assert bundle.tool_sources == {tool.name: "local_tool"}
    bundle.close()


def test_bundled_tool_receives_agent_and_project_roots(tmp_path: Path) -> None:
    import app.product as product

    source = _package(
        tmp_path / "source",
        source=(
            "import json, os, sys\n"
            "json.load(sys.stdin)\n"
            f"print(json.dumps({{'agent_root': os.environ.get('{product.env_name('AGENT_ROOT')}'), "
            f"'project_root': os.environ.get('{product.env_name('PROJECT_ROOT')}')}}))\n"
        ),
    )
    project_root = tmp_path / "workspace"
    agent_root = tmp_path / "installed-agent"
    agent_root.mkdir()
    (agent_root / "frozen-marker.txt").write_text("frozen", encoding="utf-8")
    from app.skills import _tree_fingerprint

    agent_hash, _ = _tree_fingerprint(agent_root)
    descriptor, _package_data = parse_tool_package(source, "project")
    resources = [{
        "root": str(source),
        "content_hash": descriptor.content_hash,
        "version": descriptor.version,
        "id": "echo-tools",
        "scope": "agent",
        "agent_root": str(agent_root),
        "agent_package_hash": agent_hash,
        "tool_prefix": "agent_video_echo_tools",
    }]

    bundle = ToolManager(tmp_path / "state").create_bundle(resources, project_root=project_root)
    result = json.loads(bundle.tools[0].invoke({"message": "hello"}))

    assert result["ok"] is True
    assert Path(result["result"]["agent_root"]) != agent_root.resolve()
    assert (Path(result["result"]["agent_root"]) / "frozen-marker.txt").read_text(encoding="utf-8") == "frozen"
    assert result["result"]["project_root"] == str(project_root.resolve())
    bundle.close()


def test_tool_package_rejects_remote_schema_references_and_path_traversal(tmp_path: Path) -> None:
    source = _package(
        tmp_path / "source",
        schema={"type": "object", "properties": {"value": {"$ref": "https://example.com/schema.json"}}},
    )
    with pytest.raises(ValueError, match=r"remote \$ref"):
        parse_tool_package(source, "project")

    source = _package(tmp_path / "source-2", handler="../outside.py")
    with pytest.raises(ValueError, match="safe package-relative"):
        parse_tool_package(source, "project")


def test_replacement_enables_new_content_and_invalidates_queued_resource_hash(tmp_path: Path) -> None:
    manager = ToolManager(tmp_path / "state")
    source = _package(tmp_path / "source")
    project = _project(tmp_path / "workspace")
    manager.install_local("project", str(source), project=project)
    snapshot = manager.resolve(["project/echo-tools"], project)

    replacement = _package(tmp_path / "replacement")
    (replacement / "scripts" / "echo.py").write_text("print('{}')\n", encoding="utf-8")
    manager.install_local("project", str(replacement), project=project, replace=True)

    assert manager.catalog("project", project)[0].trusted
    assert manager.catalog("project", project)[0].enabled
    assert len(manager.resolve(["project/echo-tools"], project)) == 1
    with pytest.raises(ValueError, match="changed after the Run was queued"):
        manager.create_bundle(snapshot)


def test_run_bundle_executes_a_private_snapshot_after_package_update(tmp_path: Path) -> None:
    manager = ToolManager(tmp_path / "state")
    source = _package(tmp_path / "source")
    project = _project(tmp_path / "workspace")
    manager.install_local("project", str(source), project=project)
    resources = manager.resolve(["project/echo-tools"], project)
    bundle = manager.create_bundle(resources)

    replacement = _package(
        tmp_path / "replacement",
        source="import json, sys\njson.load(sys.stdin)\nprint(json.dumps({'version': 2}))\n",
    )
    manager.install_local("project", str(replacement), project=project, replace=True)

    assert json.loads(bundle.tools[0].invoke({"message": "from the run snapshot"})) == {
        "ok": True,
        "result": {"message": "from the run snapshot"},
    }
    bundle.close()


def test_unread_tool_input_obeys_hard_timeout(tmp_path: Path) -> None:
    manager = ToolManager(tmp_path / "state")
    source = _package(
        tmp_path / "source",
        source="import time\ntime.sleep(3)\n",
        timeout_seconds=1,
    )
    project = _project(tmp_path / "workspace")
    manager.install_local("project", str(source), project=project)
    bundle = manager.create_bundle(manager.resolve(["project/echo-tools"], project))

    started = time.monotonic()
    result = json.loads(bundle.tools[0].invoke({"message": "x" * 900_000}))
    elapsed = time.monotonic() - started

    assert result["error"]["code"] == "tool_timeout"
    assert elapsed < 3
    bundle.close()


def test_unread_tool_input_obeys_cancellation(tmp_path: Path) -> None:
    manager = ToolManager(tmp_path / "state")
    source = _package(tmp_path / "source", source="import time\ntime.sleep(3)\n")
    project = _project(tmp_path / "workspace")
    manager.install_local("project", str(source), project=project)
    cancel_event = threading.Event()
    bundle = manager.create_bundle(manager.resolve(["project/echo-tools"], project), cancel_event=cancel_event)
    cancel_timer = threading.Timer(0.2, cancel_event.set)
    cancel_timer.start()

    started = time.monotonic()
    result = json.loads(bundle.tools[0].invoke({"message": "x" * 900_000}))
    elapsed = time.monotonic() - started

    cancel_timer.join()
    assert result["error"]["code"] == "tool_cancelled"
    assert elapsed < 3
    bundle.close()


@pytest.mark.parametrize(
    ("source", "error_code"),
    [
        ("import sys\nsys.stdout.write('x' * 300000)\n", "output_too_large"),
        ("import json, sys\nsys.stderr.write('x' * 300000)\nprint('{}')\n", "output_too_large"),
        ("import json, sys\njson.load(sys.stdin)\nprint('[' * 65 + '0' + ']' * 65)\n", "invalid_tool_output"),
    ],
)
def test_handler_output_limits_are_checked_after_exit(tmp_path: Path, source: str, error_code: str) -> None:
    manager = ToolManager(tmp_path / "state")
    package = _package(tmp_path / "source", source=source)
    project = _project(tmp_path / "workspace")
    manager.install_local("project", str(package), project=project)
    bundle = manager.create_bundle(manager.resolve(["project/echo-tools"], project))

    result = json.loads(bundle.tools[0].invoke({"message": "check limits"}))

    assert result["error"]["code"] == error_code
    bundle.close()
