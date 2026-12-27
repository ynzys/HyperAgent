"""Input snapshots and publication of checked HyperFrames projects."""
import json
import logging
import os
import re
import shutil
import time
import uuid
from contextlib import contextmanager
from html.parser import HTMLParser
from pathlib import Path

import psutil

from .code_video_projects import Plans, atomic_write, digest
from .component_download import DownloadCancelled

logger = logging.getLogger(__name__)
_CACHE_DIRS = {'.hyperframes', '.thumbnails', '.waveform-cache', 'node_modules', '.git'}
_REQUIRED = {'index.html', 'plan.json', 'package.json', 'gsap.min.js'}


class BuildChanged(ValueError):
    pass


class CheckFailed(RuntimeError):
    pass


def check_cancelled(cancel):
    if cancel.is_set():
        raise DownloadCancelled()


def snapshot(build: Path) -> dict[str, str]:
    """Include custom scripts, styles, fonts and vendor files in the checked inputs."""
    files = {}

    def visit(folder):
        for path in folder.iterdir():
            if path == build / 'build.json':
                continue
            if path.is_symlink() or path.resolve() != path:
                raise ValueError(f'Use ordinary files inside the build: {path.name}')
            if path.is_dir():
                if path.name not in _CACHE_DIRS:
                    visit(path)
            elif path.is_file():
                files[path.relative_to(build).as_posix()] = digest(path)
            else:
                raise ValueError(f'Unsupported build entry: {path.name}')

    visit(build)
    missing = _REQUIRED.difference(files)
    if missing:
        raise BuildChanged(f'Build changed. Restore missing files: {sorted(missing)}')
    return files


def copy_inputs(source, target, video, cancel):
    files = snapshot(source)
    if json.loads((source / 'plan.json').read_text('utf-8')) != video.model_dump(mode='json'):
        raise ValueError('Do not edit plan.json. Update and sync the plan first.')
    for name in files:
        check_cancelled(cancel)
        dest = target / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source / name, dest)
    if snapshot(target) != files:
        raise BuildChanged('Build changed while copying. Retry refresh.')
    return files


class _SceneDocument(HTMLParser):
    """Inspect the generated composition envelope without running scene scripts."""

    def __init__(self):
        super().__init__()
        self.roots = []
        self.scripts = []
        self.in_script = False
        self.closed_html = False

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        if 'data-composition-id' in attributes:
            self.roots.append(attributes)
        if tag == 'script':
            self.in_script = 'src' not in attributes

    def handle_endtag(self, tag):
        if tag == 'script':
            self.in_script = False
        if tag == 'html':
            self.closed_html = True

    def handle_data(self, data):
        if self.in_script:
            self.scripts.append(data)


def validate_scene_updates(video, updates):
    scenes = {s.id: s for s in video.scenes}
    for update in updates:
        key = update.scene_id
        if key not in scenes:
            raise ValueError(f'Unknown scene ID: {key}')
        doc = _SceneDocument()
        doc.feed(update.html)
        doc.close()
        if not doc.closed_html or len(doc.roots) != 1:
            raise ValueError(f'{key}: supply a complete HTML document with one composition root')
        root = doc.roots[0]
        if root.get('id') != key or root.get('data-composition-id') != key:
            raise ValueError(f'{key}: preserve id and data-composition-id on the composition root')
        for attr, expected in [('start', 0), ('duration', scenes[key].duration),
                               ('width', video.canvas.width), ('height', video.canvas.height)]:
            value = root.get('data-' + attr) or ''
            if not re.fullmatch(r'\d+(?:\.\d+)?', value) or float(value) != expected:
                raise ValueError(f'{key}: preserve data-{attr}="{expected}"')
        script = '\n'.join(doc.scripts)
        registration = rf"""window\s*\.\s*__timelines\s*(?:\[\s*["']{re.escape(key)}["']\s*\]|\.\s*{re.escape(key)})\s*=(?!=)"""
        if not re.search(registration, script) or not re.search(r'\bpaused\s*:\s*true\b', script):
            raise ValueError(f'{key}: register a paused GSAP timeline at window.__timelines["{key}"]')


def apply_scene_updates(build, updates, original, copied, cancel):
    # Only touch known files in the private candidate. The source may have open Studio tabs.
    for update in updates:
        check_cancelled(cancel)
        name = f'compositions/{update.scene_id}.html'
        if name not in original or copied.get(name) != original[name]:
            raise BuildChanged(f'{name} has local changes. Review and refresh those edits first.')
        atomic_write(build / name, update.html)
    return snapshot(build)


def cleanup(path: Path):
    for delay in (0, .1, .3, .6):
        if delay:
            time.sleep(delay)
        try:
            if path.is_dir():
                shutil.rmtree(path)
            else:
                path.unlink(missing_ok=True)
            return
        except OSError:
            if delay == .6:
                logger.warning('Unable to clean unpublished code-video output %s', path, exc_info=True)


def reap_abandoned(builds: Path):
    cutoff = time.time() - 86400
    for folder in builds.iterdir():
        try:
            if not folder.is_dir() or folder.is_symlink() or folder.resolve() != folder:
                continue
            if re.fullmatch(r'\.[0-9a-f]{32}\.tmp', folder.name):
                if folder.stat().st_mtime < cutoff and not any(folder.iterdir()):
                    folder.rmdir()
                continue
            marker = folder / 'build.json'
            if not re.fullmatch('[0-9a-f]{32}', folder.name) or not marker.is_file():
                continue
            if marker.stat().st_mtime >= cutoff or marker.is_symlink():
                continue
            data = json.loads(marker.read_text('utf-8'))
            if (isinstance(data, dict) and data.get('status') == 'building'
                    and data.get('build_id') == folder.name and isinstance(data.get('owner_pid'), int)
                    and data['owner_pid'] > 0 and not psutil.pid_exists(data['owner_pid'])):
                cleanup(folder)
        except (OSError, ValueError, OverflowError):
            logger.warning('Could not inspect old code-video build %s', folder, exc_info=True)


@contextmanager
def unpublished_build(project_root, plan_id, revision):
    builds = Plans(project_root).builds_folder(plan_id)
    if builds.resolve() != builds:
        raise ValueError('Unsafe project path')
    builds.mkdir(parents=True, exist_ok=True)
    reap_abandoned(builds)
    build = builds / uuid.uuid4().hex
    build.mkdir()
    pending = dict(plan_id=plan_id, revision=revision, build_id=build.name,
                   status='building', owner_pid=os.getpid())
    try:
        atomic_write(build / 'build.json', json.dumps(pending))
        yield build
    except BaseException:
        try:
            atomic_write(build / 'build.json', json.dumps(pending))
        except OSError:
            logger.warning('Could not reset build marker for %s', build, exc_info=True)
        cleanup(build)
        raise
