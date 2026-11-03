"""Exercise the Windows Web launcher without touching the real service ports."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time

import pytest


ROOT = Path(__file__).resolve().parents[2]
pytestmark = pytest.mark.skipif(os.name != "nt", reason="Windows service launcher")


@pytest.mark.parametrize("shell", ["powershell.exe", "pwsh.exe"])
def test_web_process_has_no_console_and_survives_launcher_exit(tmp_path, shell):
    executable = shutil.which(shell)
    if executable is None:
        pytest.skip(f"{shell} is unavailable")
    work = tmp_path / "web workspace 测试"
    work.mkdir()
    worker = work / "worker_probe.py"
    worker.write_text(
        "import ctypes, json, pathlib\n"
        "def record():\n"
        "    pathlib.Path('worker.json').write_text(json.dumps({\n"
        "        'console': ctypes.windll.kernel32.GetConsoleWindow(),\n"
        "    }))\n",
        encoding="utf-8",
    )
    child = work / "service probe.py"
    child.write_text(
        "import ctypes, json, multiprocessing, os, pathlib, sys, time\n"
        "from worker_probe import record\n"
        "if __name__ == '__main__':\n"
        "    worker = multiprocessing.get_context('spawn').Process(target=record)\n"
        "    worker.start()\n"
        "    worker.join(5)\n"
        "    print('stdout ready', flush=True)\n"
        "    print('stderr ready', file=sys.stderr, flush=True)\n"
        "    time.sleep(1)\n"
        "    pathlib.Path('probe.tmp').write_text(json.dumps({\n"
        "        'console': ctypes.windll.kernel32.GetConsoleWindow(),\n"
        "        'pid': os.getpid(), 'args': sys.argv[1:], 'cwd': os.getcwd(),\n"
        "        'environment': os.environ['HYDROAGENT_LAUNCH_PROBE'],\n"
        "    }), encoding='utf-8')\n"
        "    pathlib.Path('probe.tmp').replace('probe.json')\n"
        "    time.sleep(60)\n",
        encoding="utf-8",
    )
    stdout, stderr = work / "stdout.log", work / "stderr.log"
    script = tmp_path / "launch.ps1"
    # Read the actual production function, including its PowerShell argument
    # passing, without executing start-web.ps1 or changing the running services.
    quote = lambda value: "'" + str(value).replace("'", "''") + "'"
    script.write_text(
        "$ErrorActionPreference = 'Stop'\n"
        f"$python = {quote(sys.executable)}\n"
        f"$processLauncher = {quote(ROOT / 'scripts/start-web-process.py')}\n"
        f"$source = Get-Content -LiteralPath {quote(ROOT / 'scripts/start-web.ps1')} -Raw\n"
        "$ast = [System.Management.Automation.Language.Parser]::ParseInput($source, [ref]$null, [ref]$null)\n"
        "$function = $ast.Find({ param($node) $node -is [System.Management.Automation.Language.FunctionDefinitionAst] -and $node.Name -eq 'Start-WebProcess' }, $true)\n"
        ". ([scriptblock]::Create($function.Extent.Text))\n"
        "$env:HYDROAGENT_LAUNCH_PROBE = 'inherited'\n"
        f"Start-WebProcess -FilePath $python -ArgumentList @({quote(child)}, 'two words', '中文', 'literal&value') "
        f"-WorkingDirectory {quote(work)} -RedirectStandardOutput {quote(stdout)} "
        f"-RedirectStandardError {quote(stderr)} | ConvertTo-Json -Compress\n",
        encoding="utf-8-sig",
    )
    child_pid = None
    try:
        result = subprocess.run(
            [executable, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script)],
            capture_output=True, text=True, timeout=15,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        assert result.returncode == 0, result.stderr
        launch = json.loads(result.stdout)
        child_pid = launch["Id"]
        deadline = time.monotonic() + 10
        probe = work / "probe.json"
        while not probe.exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        assert probe.exists(), stderr.read_text()
        metadata = json.loads(probe.read_text(encoding="utf-8"))
        assert metadata["console"] == 0
        assert json.loads((work / "worker.json").read_text())["console"] == 0
        assert metadata["args"] == ["two words", "中文", "literal&value"]
        assert Path(metadata["cwd"]) == work
        assert metadata["environment"] == "inherited"
        assert "stdout ready" in stdout.read_text()
        assert "stderr ready" in stderr.read_text()
    finally:
        if child_pid is not None:
            subprocess.run(
                ["taskkill.exe", "/PID", str(child_pid), "/T", "/F"],
                capture_output=True, timeout=10,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
