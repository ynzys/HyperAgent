from __future__ import annotations

import threading
import time
from pathlib import Path

from app.project_scripts import build_project_script_tool


def test_project_script_tool_runs_python_from_project_root_with_literal_args(tmp_path: Path):
    (tmp_path / "scripts").mkdir()
    (tmp_path / "scripts" / "inspect.py").write_text(
        "from pathlib import Path\n"
        "import sys\n"
        "Path('script-result.txt').write_text(str(Path.cwd()) + '|' + sys.argv[1])\n"
        "print('script ran')\n",
        encoding="utf-8",
    )
    tool = build_project_script_tool(project_root=tmp_path)

    result = tool.invoke({"script_path": "/scripts/inspect.py", "args": ["literal; text"]})

    assert result.strip() == "script ran"
    assert (tmp_path / "script-result.txt").read_text(encoding="utf-8") == f"{tmp_path.resolve()}|literal; text"


def test_project_script_tool_rejects_paths_outside_project_and_unsupported_files(tmp_path: Path):
    outside = tmp_path.parent / "outside.py"
    outside.write_text("print('outside')", encoding="utf-8")
    (tmp_path / "run.bat").write_text("echo outside", encoding="utf-8")
    tool = build_project_script_tool(project_root=tmp_path)

    assert "Script rejected" in tool.invoke({"script_path": "../outside.py"})
    assert "Script rejected" in tool.invoke({"script_path": str(outside)})
    assert "Script rejected" in tool.invoke({"script_path": "run.bat"})


def test_project_script_tool_rejects_symlinked_script(tmp_path: Path):
    outside = tmp_path.parent / "outside.py"
    outside.write_text("print('outside')", encoding="utf-8")
    link = tmp_path / "linked.py"
    try:
        link.symlink_to(outside)
    except (OSError, NotImplementedError):
        return
    tool = build_project_script_tool(project_root=tmp_path)

    assert "links or junctions" in tool.invoke({"script_path": "linked.py"})


def test_project_script_tool_honors_timeout_and_cancellation(tmp_path: Path):
    script = tmp_path / "wait.py"
    script.write_text("import time\ntime.sleep(30)\n", encoding="utf-8")
    timed = build_project_script_tool(project_root=tmp_path, timeout_seconds=0.1)
    assert "timed out" in timed.invoke({"script_path": "wait.py"})

    cancelled = threading.Event()
    cancelled.set()
    tool = build_project_script_tool(project_root=tmp_path, cancel_event=cancelled)
    assert tool.invoke({"script_path": "wait.py"}) == "Script cancelled."


def test_project_script_tool_kills_child_processes_when_cancelled(tmp_path: Path):
    marker = tmp_path / "child-survived.txt"
    child_code = (
        "import time; from pathlib import Path; time.sleep(0.7); "
        f"Path({str(marker)!r}).write_text('still running')"
    )
    (tmp_path / "spawn_child.py").write_text(
        "import subprocess, sys, time\n"
        f"subprocess.Popen([sys.executable, '-c', {child_code!r}])\n"
        "time.sleep(30)\n",
        encoding="utf-8",
    )
    cancelled = threading.Event()
    threading.Timer(0.3, cancelled.set).start()
    tool = build_project_script_tool(project_root=tmp_path, cancel_event=cancelled)

    assert tool.invoke({"script_path": "spawn_child.py"}) == "Script cancelled."
    time.sleep(0.9)
    assert not marker.exists()


def test_project_script_tool_kills_child_processes_on_timeout(tmp_path: Path):
    marker = tmp_path / "child-survived-timeout.txt"
    child_code = (
        "import time; from pathlib import Path; time.sleep(0.7); "
        f"Path({str(marker)!r}).write_text('still running')"
    )
    (tmp_path / "spawn_child.py").write_text(
        "import subprocess, sys, time\n"
        f"subprocess.Popen([sys.executable, '-c', {child_code!r}])\n"
        "time.sleep(30)\n",
        encoding="utf-8",
    )
    tool = build_project_script_tool(project_root=tmp_path, timeout_seconds=0.3)

    assert "timed out" in tool.invoke({"script_path": "spawn_child.py"})
    time.sleep(0.9)
    assert not marker.exists()
