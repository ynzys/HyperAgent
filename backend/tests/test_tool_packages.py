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
    executable: str = "python",
    cli_args: list[str] | None = None,
    working_directory: str = "package",
    schema: dict | None = None,
    source: str | None = None,
    timeout_seconds: int | None = None,
) -> Path:
    package = root / "echo-tools"
    (package / "scripts").mkdir(parents=True)
    (package / "scripts" / "cli.py").write_text(
        source or "import json, sys\narguments = json.load(sys.stdin)\nprint(json.dumps(arguments))\n",
        encoding="utf-8",
    )
    manifest = {
        "schema_version": 2,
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
            "cli": {
                "executable": executable,
                "args": cli_args or ["scripts/cli.py"],
                "working_directory": working_directory,
            },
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


def test_registered_cli_uses_generic_argument_array_and_keeps_its_original_path(tmp_path: Path) -> None:
    manager = ToolManager(tmp_path / "state")
    executable = tmp_path / "outside-cli.py"
    executable.write_text(
        "import json, pathlib, sys\n"
        "if sys.argv[1:] == ['--help']:\n"
        "    pathlib.Path(__file__ + '.help-ran').write_text('yes', encoding='utf-8')\n"
        "    print('usage: outside-cli [ARGS...]')\n"
        "else:\n"
        "    print(json.dumps(sys.argv[1:]))\n",
        encoding="utf-8",
    )
    project_root = tmp_path / "workspace"
    project_root.mkdir()
    project = _project(project_root)

    descriptor = manager.register_cli(
        "global", "outside-cli", str(executable), description="Run the outside CLI.",
    )

    assert descriptor.kind == "cli"
    assert descriptor.enabled and descriptor.trusted
    assert not Path(str(executable) + ".help-ran").exists()
    assert Path(manager._registered_clis_path("global", None)).is_file()
    resources = manager.resolve(["global/outside-cli"], project)
    assert resources[0]["kind"] == "cli"

    bundle = manager.create_bundle(resources, project_root=project_root)
    help_result = json.loads(bundle.tools[0].invoke({"args": ["--help"]}))
    result = json.loads(bundle.tools[0].invoke({"args": ["status", "two words"]}))

    assert bundle.tools[0].name == "tool__global_outside_cli__run_cli"
    assert help_result["stdout"].strip() == "usage: outside-cli [ARGS...]"
    assert result["exit_code"] == 0
    assert json.loads(result["stdout"]) == ["status", "two words"]
    assert result["stderr"] == ""
    assert executable.is_file()
    assert not (manager.global_root / "outside-cli").exists()
    bundle.close()


def test_registered_cli_catalog_reuses_hash_until_executable_changes(tmp_path: Path, monkeypatch) -> None:
    manager = ToolManager(tmp_path / "state")
    executable = tmp_path / "git.exe"
    executable.write_bytes(b"registered executable contents")
    manager.register_cli("global", "git", str(executable), description="Run git.")

    hash_calls = 0
    original_hash = manager._file_hash

    def counting_file_hash(path: Path) -> str:
        nonlocal hash_calls
        hash_calls += 1
        return original_hash(path)

    monkeypatch.setattr(manager, "_file_hash", counting_file_hash)

    first = manager.catalog("global")[0]
    second = manager.catalog("global")[0]

    assert first.trusted and second.trusted
    assert hash_calls == 1

    executable.write_bytes(b"changed executable contents")
    changed = manager.catalog("global")[0]

    assert hash_calls == 2
    assert not changed.trusted
    assert not changed.enabled
    with pytest.raises(ValueError, match="missing, disabled, or untrusted"):
        manager.resolve(["global/git"])
    assert hash_calls == 3


def test_bundled_cli_entrypoint_runs_with_generic_arguments(tmp_path: Path) -> None:
    agent_root = tmp_path / "agent"
    cli = agent_root / "tools" / "video_cli.py"
    cli.parent.mkdir(parents=True)
    cli.write_text("import json, sys\nprint(json.dumps(sys.argv[1:]))\n", encoding="utf-8")
    project_root = tmp_path / "workspace"
    project_root.mkdir()
    manager = ToolManager(tmp_path / "state")
    resource = manager.bundled_cli_resource(agent_root, cli, agent_name="video-agent")

    bundle = manager.create_bundle([resource], project_root=project_root)
    result = json.loads(bundle.tools[0].invoke({"args": ["render", "final cut"]}))

    assert bundle.tools[0].name == "tool__agent_video_agent_video_cli__run_cli"
    assert bundle.bindings[0].capability_ref == "agent-tool:video-agent:video-cli"
    assert json.loads(result["stdout"]) == ["render", "final cut"]
    assert result["exit_code"] == 0
    bundle.close()


def test_tool_schema_and_utf8_cli_protocol_round_trip_through_shared_bundle(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("PYTHONUTF8", "0")
    manager = ToolManager(tmp_path / "state")
    source = _package(
        tmp_path / "source",
        source=(
            "import json, sys\n"
            "arguments = json.load(sys.stdin)\n"
            "print(json.dumps(arguments, ensure_ascii=False))\n"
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


def test_bundled_tool_uses_project_cwd_and_resolves_agent_root_from_cli_file(tmp_path: Path) -> None:
    source = _package(
        tmp_path / "installed-agent" / "tools",
        cli_args=["{package_root}/scripts/cli.py"],
        working_directory="project",
        source=(
            "import json, os, pathlib, sys\n"
            "json.load(sys.stdin)\n"
            "agent_root = next(parent for parent in pathlib.Path(__file__).resolve().parents if (parent / 'frozen-marker.txt').is_file())\n"
            "print(json.dumps({'cwd': os.getcwd(), 'agent_root': str(agent_root), "
            "'agent_env': os.environ.get('HYPERAGENT_AGENT_ROOT'), 'project_env': os.environ.get('HYPERAGENT_PROJECT_ROOT')}))\n"
        ),
    )
    project_root = tmp_path / "workspace"
    project_root.mkdir()
    agent_root = tmp_path / "installed-agent"
    agent_root.mkdir(exist_ok=True)
    (agent_root / "frozen-marker.txt").write_text("frozen", encoding="utf-8")
    descriptor, package_data = parse_tool_package(source, "project")
    resources = [{
        "root": str(source),
        "content_hash": descriptor.content_hash,
        "version": descriptor.version,
        "id": "echo-tools",
        "scope": "agent",
        "tool_prefix": "agent_video_echo_tools",
        "capability_ref": "agent-tool:video-agent:echo-tools",
        "tools": package_data["tools"],
    }]

    bundle = ToolManager(tmp_path / "state").create_bundle(resources, project_root=project_root)
    result = json.loads(bundle.tools[0].invoke({"message": "hello"}))

    assert result["ok"] is True
    assert result["result"]["cwd"] == str(project_root.resolve())
    assert Path(result["result"]["agent_root"]) == agent_root.resolve()
    assert (Path(result["result"]["agent_root"]) / "frozen-marker.txt").read_text(encoding="utf-8") == "frozen"
    assert result["result"]["agent_env"] is None
    assert result["result"]["project_env"] is None
    assert bundle.bindings[0].capability_ref == "agent-tool:video-agent:echo-tools"
    bundle.close()


def test_tool_package_rejects_remote_schema_references_and_path_traversal(tmp_path: Path) -> None:
    source = _package(
        tmp_path / "source",
        schema={"type": "object", "properties": {"value": {"$ref": "https://example.com/schema.json"}}},
    )
    with pytest.raises(ValueError, match=r"remote \$ref"):
        parse_tool_package(source, "project")

    source = _package(tmp_path / "source-2", executable="../outside.py")
    with pytest.raises(ValueError, match="safe package-relative"):
        parse_tool_package(source, "project")


def test_tool_package_rejects_legacy_handler_manifest(tmp_path: Path) -> None:
    package = _package(tmp_path / "legacy")
    manifest_path = package / "tool.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["schema_version"] = 1
    manifest["tools"][0]["handler"] = "scripts/cli.py"
    manifest["tools"][0].pop("cli")
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

    with pytest.raises(ValueError, match="schema_version: 2 with CLI"):
        parse_tool_package(package, "project")


def test_cli_fixed_args_are_passed_without_shell_interpolation(tmp_path: Path) -> None:
    package = _package(
        tmp_path / "source",
        cli_args=["scripts/cli.py", "literal; argument"],
        source=(
            "import json, sys\n"
            "arguments = json.load(sys.stdin)\n"
            "print(json.dumps({'args': sys.argv[1:], 'input': arguments}))\n"
        ),
    )
    project = _project(tmp_path / "workspace")
    manager = ToolManager(tmp_path / "state")
    manager.install_local("project", str(package), project=project)
    bundle = manager.create_bundle(manager.resolve(["project/echo-tools"], project))

    result = json.loads(bundle.tools[0].invoke({"message": "safe"}))

    assert result["result"] == {
        "args": ["literal; argument"],
        "input": {"message": "safe"},
    }
    bundle.close()


def test_run_bundle_uses_the_installed_package_after_an_update(tmp_path: Path) -> None:
    manager = ToolManager(tmp_path / "state")
    source = _package(tmp_path / "source")
    project = _project(tmp_path / "workspace")
    manager.install_local("project", str(source), project=project)
    snapshot = manager.resolve(["project/echo-tools"], project)

    replacement = _package(tmp_path / "replacement")
    (replacement / "scripts" / "cli.py").write_text(
        "import json\nprint(json.dumps({'version': 2}))\n",
        encoding="utf-8",
    )
    manager.install_local("project", str(replacement), project=project, replace=True)

    bundle = manager.create_bundle(snapshot)
    assert json.loads(bundle.tools[0].invoke({"message": "from the current package"})) == {
        "ok": True,
        "result": {"version": 2},
    }
    bundle.close()


def test_run_bundle_executes_from_the_installed_package_after_package_update(tmp_path: Path) -> None:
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

    assert json.loads(bundle.tools[0].invoke({"message": "from the installed package"})) == {
        "ok": True,
        "result": {"version": 2},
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
def test_cli_output_limits_are_checked_after_exit(tmp_path: Path, source: str, error_code: str) -> None:
    manager = ToolManager(tmp_path / "state")
    package = _package(tmp_path / "source", source=source)
    project = _project(tmp_path / "workspace")
    manager.install_local("project", str(package), project=project)
    bundle = manager.create_bundle(manager.resolve(["project/echo-tools"], project))

    result = json.loads(bundle.tools[0].invoke({"message": "check limits"}))

    assert result["error"]["code"] == error_code
    bundle.close()
