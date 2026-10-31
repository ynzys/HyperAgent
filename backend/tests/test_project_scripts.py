from __future__ import annotations

import threading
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
