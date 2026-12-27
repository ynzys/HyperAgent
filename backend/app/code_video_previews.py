"""Owned, non-interactive Studio processes shared across runs of the same backend."""
import atexit
import json
import logging
import os
import queue
import socket
import subprocess
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass
from http.client import HTTPConnection, HTTPException
from pathlib import Path
from urllib.parse import quote

import psutil

from .browser_components import HIDDEN
from .code_video_builds import check_cancelled
from .code_video_components import ENTRY

logger = logging.getLogger(__name__)
_HOST = '127.0.0.1'
_IDLE_SECONDS = 2 * 60 * 60
_READY_SECONDS = 45
# A private pipe closes even when the backend dies without running atexit. Ask
# Studio to perform its own SIGTERM cleanup, including on Windows.
_WATCH_PARENT = """
process.stdin.once('end', () => {
  process.emit('SIGTERM', 'SIGTERM');
  setTimeout(() => process.exit(0), 4000).unref();
});
process.stdin.resume();
"""


class PreviewUnavailable(RuntimeError):
    pass


@dataclass
class Studio:
    process: subprocess.Popen
    build: Path
    port: int
    last_active: float

    @property
    def url(self):
        return f'http://{_HOST}:{self.port}/#project/{self.build.name}'

    def reachable(self):
        """Check both the Studio shell and the project selected by the URL fragment."""
        if self.process.poll() is not None:
            return False
        connection = HTTPConnection(_HOST, self.port, timeout=1)
        try:
            connection.request('GET', '/')
            with connection.getresponse() as response:
                if response.status != 200 or b'<html' not in response.read(1024).lower():
                    return False
            connection.close()
            connection.request('GET', f'/api/projects/{self.build.name}')
            with connection.getresponse() as response:
                if response.status != 200:
                    return False
                project = json.loads(response.read(1024 * 1024))
            return (isinstance(project, dict) and project.get('id') == self.build.name
                    and isinstance(project.get('dir'), str) and Path(project['dir']) == self.build
                    and 'index.html' in (project.get('files') or [])
                    and self.process.poll() is None)
        except (OSError, HTTPException, ValueError, TypeError):
            return False
        finally:
            connection.close()

    def stop(self):
        try:
            self.process.stdin.close()
            try:
                self.process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait(timeout=3)
        except (OSError, subprocess.TimeoutExpired):
            logger.warning('Could not close Studio for %s', self.build, exc_info=True)
        return self.process.poll() is not None


def _read_ready(process, messages):
    # Keep draining the pipe after readiness so logs cannot stall Studio.
    with process.stdout as output:
        for line in output:
            try:
                data = json.loads(line)
            except (ValueError, UnicodeError):
                continue
            if isinstance(data, dict) and data.get('operation') == 'start':
                messages.put(data)
    messages.put(None)


def launch(node, runtime, build, cancel, env):
    with socket.socket() as listener:
        listener.bind((_HOST, 0))
        port = listener.getsockname()[1]
    args = [node, '--import=data:text/javascript,' + quote(_WATCH_PARENT), runtime / ENTRY,
            'preview', '--foreground', '--no-open', '--force-new', '--json', f'--port={port}', str(build)]
    check_cancelled(cancel)
    process = subprocess.Popen(args, cwd=runtime, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                               stderr=subprocess.STDOUT, creationflags=HIDDEN, start_new_session=os.name != 'nt',
                               env=dict(env, HYPERFRAMES_PREVIEW_HOST=_HOST))
    studio = Studio(process, build, port, time.monotonic())
    try:
        messages = queue.Queue()
        threading.Thread(target=_read_ready, args=(process, messages), daemon=True, name='studio-output').start()
        deadline = time.monotonic() + _READY_SECONDS
        while time.monotonic() < deadline:
            check_cancelled(cancel)
            try:
                data = messages.get(timeout=.1)
            except queue.Empty:
                continue
            if not data or not data.get('ok'):
                raise PreviewUnavailable(f'Studio failed to start: {(data or {}).get("error", process.poll())}')
            result = data.get('result') or {}
            if (result.get('state') != 'started' or not result.get('ready') or result.get('pid') != process.pid
                    or result.get('projectName') != build.name or Path(result.get('projectDir', '')).resolve() != build
                    or result.get('port') != port or process.poll() is not None):
                raise PreviewUnavailable('Studio did not confirm the requested project and owned process')
            while time.monotonic() < deadline and process.poll() is None:
                check_cancelled(cancel)
                if studio.reachable():
                    logger.info('Studio ready for build %s on port %s', build.name, port)
                    return studio
                time.sleep(.15)
            raise PreviewUnavailable('Studio reported ready but the page or requested project was unavailable')
        raise PreviewUnavailable(f'Studio did not become ready within {_READY_SECONDS} seconds')
    except BaseException:
        studio.stop()
        raise


class CodeVideoPreviewManager:
    def __init__(self):
        self._sessions = {}
        self._retiring = {}
        self._guard = threading.Lock()
        self._locks = [threading.Lock() for _ in range(32)]

    def _lock(self, key):
        return self._locks[hash(key) % len(self._locks)]

    def url(self, project, plan_id, build_id):
        with self._guard:
            current = self._sessions.get((project, plan_id))
        if current and current.build.name == build_id and current.reachable():
            with self._guard:
                if self._sessions.get((project, plan_id)) is current:
                    return current.url
        return None

    @contextmanager
    def publish(self, key, build, node, runtime, cancel, env):
        # Replace the old session only after the caller commits the plan.
        with self._lock(key):
            check_cancelled(cancel)
            if not build.is_dir():
                raise PreviewUnavailable('Video project no longer exists')
            old = self._sessions.get(key)
            if old and old.build == build and old.reachable():
                old.last_active = time.monotonic()
                yield old.url
                return
            new = launch(node, runtime, build, cancel, env)
            try:
                check_cancelled(cancel)
                yield new.url
            except BaseException:
                if not new.stop():
                    self._retiring.setdefault(key, []).append(new)
                raise
            with self._guard:
                self._sessions[key] = new
            if old and not old.stop():
                self._retiring.setdefault(key, []).append(old)
            threading.Thread(target=self._watch, args=(key, new), daemon=True, name='studio-idle').start()

    def _watch(self, key, studio):
        while studio.process.poll() is None:
            time.sleep(30)
            if self._sessions.get(key) is not studio:
                return
            try:
                connections = psutil.Process(studio.process.pid).net_connections(kind='tcp')
                if any(c.laddr.port == studio.port and c.status == psutil.CONN_ESTABLISHED for c in connections):
                    studio.last_active = time.monotonic()
            except (psutil.Error, OSError, AttributeError):
                # Avoid closing an active review if OS socket information is unavailable.
                continue
            if time.monotonic() - studio.last_active >= _IDLE_SECONDS:
                break
        with self._lock(key):
            if self._sessions.get(key) is studio and (
                    studio.process.poll() is not None or time.monotonic() - studio.last_active >= _IDLE_SECONDS):
                logger.info('Removing Studio for build %s on port %s (exit=%s, idle=%.0fs)',
                            studio.build.name, studio.port, studio.process.poll(), time.monotonic() - studio.last_active)
                self._remove(key, studio)

    def _remove(self, key, studio):
        if not studio.stop():
            return False
        with self._guard:
            self._sessions.pop(key, None)
        return True

    def close(self, key, build=None):
        with self._lock(key):
            studio = self._sessions.get(key)
            if not studio or (build and studio.build != build):
                return True
            return self._remove(key, studio)

    def running(self, key):
        with self._guard:
            current = self._sessions.get(key)
            previous = list(self._retiring.get(key, ()))
        return any(item and item.process.poll() is None for item in [current, *previous])

    @contextmanager
    def stopped(self, key):
        # Serialize with publish through the end of removal, including an older build's preview.
        with self._lock(key):
            old = self._retiring.get(key, [])
            while old:
                if not old[-1].stop():
                    raise PreviewUnavailable('Previous HyperFrames session is still running')
                old.pop()
            self._retiring.pop(key, None)
            current = self._sessions.get(key)
            if current and not self._remove(key, current):
                raise PreviewUnavailable('HyperFrames is still running')
            yield

    def shutdown(self):
        with self._guard:
            keys = set(self._sessions) | set(self._retiring)
        for key in keys:
            try:
                with self.stopped(key):
                    pass
            except PreviewUnavailable:
                logger.warning('Studio is still running for %s', key)


previews = CodeVideoPreviewManager()
atexit.register(previews.shutdown)
