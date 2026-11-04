"""Run explicitly selected Python and JavaScript files from a project workspace."""

from __future__ import annotations

import os
from pathlib import Path, PurePosixPath
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import threading
import time
from typing import Any


def _terminate_process_tree(process: subprocess.Popen[bytes], *, grace_seconds: float = 2) -> None:
    if process.poll() is not None:
        return

    if os.name == "nt":
        taskkill = shutil.which("taskkill")
        if taskkill is None:
            system_root = os.environ.get("SystemRoot", r"C:\Windows")
            candidate = Path(system_root) / "System32" / "taskkill.exe"
            if candidate.is_file():
                taskkill = str(candidate)
        if taskkill:
            try:
                subprocess.run(
                    [taskkill, "/PID", str(process.pid), "/T", "/F"],
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    check=False,
                    timeout=5,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
            except (OSError, subprocess.TimeoutExpired):
                pass
        if process.poll() is None:
            process.kill()
        try:
            process.wait(timeout=2)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=2)
        return

    try:
        os.killpg(process.pid, signal.SIGTERM)
    except ProcessLookupError:
        pass
    except OSError:
        if process.poll() is None:
            process.terminate()

    deadline = time.monotonic() + grace_seconds
    try:
        process.wait(timeout=grace_seconds)
    except subprocess.TimeoutExpired:
        pass

    while time.monotonic() < deadline:
        try:
            os.killpg(process.pid, 0)
        except ProcessLookupError:
            break
        except OSError:
            break
        time.sleep(0.05)
    else:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        except OSError:
            if process.poll() is None:
                process.kill()

    if process.poll() is None:
        try:
            process.wait(timeout=2)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=2)


def _safe_script_file(root: Path, script_path: str) -> Path:
    normalized = script_path.replace("\\", "/")
    if (
        not normalized
        or ":" in normalized
        or normalized.startswith("//")
        or "\x00" in normalized
        or any(part in {".", ".."} for part in normalized.split("/"))
    ):
        raise ValueError("Use a project-relative script path without traversal.")

    relative = PurePosixPath(normalized.lstrip("/"))
    if not relative.parts:
        raise ValueError("A script file is required.")
    root = root.resolve()
    target = root
    reparse_flag = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
    for part in relative.parts:
        target = target / part
        try:
            details = target.lstat()
        except OSError:
            raise ValueError("The script is unavailable in this project.") from None
        attributes = getattr(details, "st_file_attributes", 0)
        if target.is_symlink() or (reparse_flag and attributes & reparse_flag):
            raise ValueError("Script paths cannot contain links or junctions.")

    resolved = target.resolve()
    if not resolved.is_relative_to(root) or not resolved.is_file():
        raise ValueError("The script must be a file inside this project.")
    if resolved.suffix.lower() not in {".py", ".js", ".mjs", ".cjs"}:
        raise ValueError("Only Python and JavaScript scripts are supported.")
    return resolved


def build_project_script_tool(
    *,
    project_root: Path,
    cancel_event: threading.Event | None = None,
    timeout_seconds: float = 60,
    max_output_bytes: int = 32_000,
) -> Any:
    """Build the non-shell project script tool used by Web Runtime Runs."""

    from langchain_core.tools import StructuredTool
    from pydantic import BaseModel, ConfigDict, Field

    root = project_root.resolve()

    class RunProjectScriptInput(BaseModel):
        model_config = ConfigDict(extra="forbid")
        script_path: str = Field(description="A Python or JavaScript path relative to the project root.")
        args: list[str] = Field(default_factory=list, description="Literal string arguments passed to the script.")

    def run_agent_script(script_path: str, args: list[str] | None = None) -> str:
        try:
            target = _safe_script_file(root, script_path)
        except (OSError, RuntimeError, ValueError) as exc:
            return f"Script rejected: {exc}"
        if cancel_event is not None and cancel_event.is_set():
            return "Script cancelled."

        if target.suffix.lower() == ".py":
            command = [sys.executable, str(target)]
        else:
            node = shutil.which("node")
            if node is None:
                return "Script execution failed: Node.js is not installed or unavailable to the Web Runtime."
            command = [node, str(target)]
        command.extend(str(value) for value in (args or []))

        process = None
        try:
            with tempfile.TemporaryFile() as output:
                process = subprocess.Popen(
                    command,
                    cwd=str(root),
                    stdin=subprocess.DEVNULL,
                    stdout=output,
                    stderr=subprocess.STDOUT,
                    shell=False,
                    env={**os.environ, "PYTHONNOUSERSITE": "1", "PYTHONDONTWRITEBYTECODE": "1"},
                    start_new_session=os.name != "nt",
                    creationflags=(
                        (getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0))
                        if os.name == "nt"
                        else 0
                    ),
                )
                started = time.monotonic()
                reason = ""
                while process.poll() is None:
                    if cancel_event is not None and cancel_event.is_set():
                        reason = "Script cancelled."
                    elif time.monotonic() - started >= timeout_seconds:
                        reason = f"Script timed out after {timeout_seconds:g} seconds."
                    elif os.fstat(output.fileno()).st_size > max_output_bytes:
                        reason = "[output truncated]"
                    if reason:
                        break
                    time.sleep(0.02)

                if reason and process.poll() is None:
                    _terminate_process_tree(process)
                output.seek(0)
                data = output.read(max_output_bytes + 1)
                text = data[:max_output_bytes].decode("utf-8", errors="replace")
                if len(data) > max_output_bytes and not reason:
                    reason = "[output truncated]"
                if reason:
                    return f"{text}\n{reason}" if text else reason
                if process.returncode:
                    return f"{text}\nExit code: {process.returncode}" if text else f"Exit code: {process.returncode}"
                return text or "<no output>"
        except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
            return f"Script execution failed ({type(exc).__name__}): {exc}"
        finally:
            if process is not None and process.poll() is None:
                _terminate_process_tree(process)

    return StructuredTool.from_function(
        func=run_agent_script,
        name="run_agent_script",
        args_schema=RunProjectScriptInput,
        description=(
            "Run a Python or JavaScript script from the selected project without a shell. "
            "Pass a project-relative script_path and literal string args. The script runs as a host process; "
            "this tool does not confine its file or network access to the project."
        ),
    )
