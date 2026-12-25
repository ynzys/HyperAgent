"""Install a locked renderer without a system npm or project install scripts."""
import base64
import os
import shutil
import subprocess
import tarfile
import tempfile
import threading
import time
from pathlib import Path

from .browser_components import HIDDEN, NODE
from .component_download import DownloadCancelled
from .components import Component

RUNTIME = "code-video-renderer@0.10.36-r1"
ENTRY = "node_modules/hyperframes/bin/hyperframes.mjs"
GSAP = "node_modules/gsap/dist/gsap.min.js"
FFPROBE_PACKAGE = "node_modules/@ffprobe-installer/ffprobe/index.js"
MANIFEST = Path(__file__).with_name("agents") / "code-video-creator"
REGISTRIES = ("https://registry.npmjs.org", "https://registry.npmmirror.com")
NPM_HASH = base64.b64decode(
    "7iKzNfy8lWYs3zq4oFPa8EXZz5xt9gQNKJZau3B1ErLBb6bF7sBJ00x09485DOvRT2l5Gerbl3VlZNT57MxJVA=="
).hex()


def run_command(args, cwd, cancel, timeout, env=None):
    deadline = time.monotonic() + timeout
    with tempfile.TemporaryFile() as output:
        with subprocess.Popen(
            args, cwd=cwd, env=env, stdin=subprocess.DEVNULL, stdout=output, stderr=subprocess.STDOUT,
            creationflags=HIDDEN, start_new_session=os.name != "nt",
        ) as proc:
            while proc.poll() is None:
                if cancel.is_set() or time.monotonic() >= deadline:
                    if os.name == "nt":
                        subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                                       capture_output=True, creationflags=HIDDEN, timeout=10)
                    else:
                        import signal
                        os.killpg(proc.pid, signal.SIGKILL)
                    proc.kill()
                    if cancel.is_set():
                        raise DownloadCancelled()
                    raise TimeoutError("Video operation timed out")
                time.sleep(0.15)
            size = os.fstat(output.fileno()).st_size
            output.seek(max(0, size - 4096))
            message = output.read().decode("utf-8", "replace").strip()
            if proc.returncode:
                raise RuntimeError(f"Video process exited with {proc.returncode}: {message[-800:]}")
            return message


def _install_dependencies(manager, stage, npm, cache):
    # Prefer the source selected by the download manager's speed checks.
    source = (manager.installation_snapshot() or {}).get("mirror") or ""
    registries = sorted(REGISTRIES, key=lambda url: not source.startswith(url + "/"))
    for attempt, registry in enumerate(registries, 1):
        if manager.cancel_event.is_set():
            raise DownloadCancelled()
        manager._update_installation(state="extracting", mirror=registry, attempt=attempt,
                                     mirrors_total=len(registries))
        try:
            run_command([manager.node, npm, "ci", "--ignore-scripts", "--no-audit", "--no-fund",
                         "--no-bin-links", "--include=optional", "--fetch-retries=1", "--fetch-timeout=30000",
                         "--replace-registry-host=npmjs", f"--registry={registry}", "--cache", cache],
                        stage, manager.cancel_event, 420)
            manager._update_installation(state="probing", mirror=None, attempt=None, mirrors_total=None)
            # npm may skip a failed optional platform package even with a zero exit code.
            probe(manager, stage)
            return
        except (RuntimeError, TimeoutError):
            if attempt == len(registries):
                raise


def register_video_components(manager):
    def install(stage):
        archive = manager._download_archive(
            RUNTIME, "npm-11.6.2.tgz", [f"{url}/npm/-/npm-11.6.2.tgz" for url in REGISTRIES], NPM_HASH,
        )
        manager._update_installation(state="extracting", downloaded_bytes=0, total_bytes=None,
                                     percent=None, bytes_per_second=None, eta_seconds=None)
        for name in ("package.json", "package-lock.json"):
            shutil.copyfile(MANIFEST / name, stage / name)
        with tempfile.TemporaryDirectory(dir=stage.parent) as tools:
            with tarfile.open(archive, "r:gz") as tar:
                for item in tar:
                    if manager.cancel_event.is_set():
                        raise DownloadCancelled()
                    if item.isfile():
                        tar.extract(item, tools, filter="data")
            npm = Path(tools) / "package/bin/npm-cli.js"
            _install_dependencies(manager, stage, npm, Path(tools) / "cache")

    manager.register("builtin:code-video", manager.specs[NODE],
                     Component("code-video-renderer", "0.10.36-r1", ENTRY, install, (NODE,)))


def probe(manager, root):
    if not (root / GSAP).is_file():
        raise RuntimeError("Missing GSAP runtime")
    if not (root / FFPROBE_PACKAGE).is_file():
        raise RuntimeError("Missing managed FFprobe package")
    ffprobe = run_command(
        [manager.node, "-e", "process.stdout.write(require('@ffprobe-installer/ffprobe').path)"],
        root, manager.cancel_event, 15,
    )
    if not Path(ffprobe).is_file():
        raise RuntimeError("Managed FFprobe executable is missing")
    run_command([ffprobe, "-version"], root, manager.cancel_event, 15)
    version = run_command([manager.node, root / ENTRY, "--version"], root, manager.cancel_event, 30)
    if "0.10.36" not in version:
        raise RuntimeError("HyperFrames version mismatch")


def ensure_video_runtime(manager, run_cancel_event=None):
    with manager.operation():
        return _ensure_in_operation(manager, run_cancel_event)


def _ensure_in_operation(manager, run_cancel_event):
    install_cancel = manager.cancel_event
    stop_monitor = threading.Event()
    monitor = None
    if run_cancel_event is not None:
        def watch_cancellation():
            while not stop_monitor.wait(0.1):
                if run_cancel_event.is_set():
                    install_cancel.set()
                    return
        monitor = threading.Thread(target=watch_cancellation, daemon=True, name="code-video-install-cancel")
        monitor.start()
    try:
        with manager.operation():
            if run_cancel_event is not None and run_cancel_event.is_set():
                raise DownloadCancelled()
            root = manager.path(RUNTIME)
            if manager.installed(RUNTIME):
                manager.ensure(NODE)
                try:
                    probe(manager, root)
                except (RuntimeError, OSError, TimeoutError):
                    manager.ensure(RUNTIME, repair=True)
            else:
                manager.ensure(RUNTIME)
            if not install_cancel.is_set() and not manager.browser():
                manager.install(mode="headless")
            if run_cancel_event is not None and run_cancel_event.is_set():
                raise DownloadCancelled()
            return root
    finally:
        stop_monitor.set()
        if monitor is not None:
            monitor.join(timeout=0.5)
