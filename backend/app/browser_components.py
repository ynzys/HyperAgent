"""Distribution recipes for the built-in browser tool."""
from __future__ import annotations

import base64
import hashlib
import json
import time
import os
import re
import shutil
import subprocess
import tarfile
import tempfile
import urllib.request
from pathlib import Path

from .components import Component, ComponentLocation, ComponentManager

BROWSER_CAPABILITY = 'builtin:browser'
NODE_VERSION = '24.14.1'
PLAYWRIGHT_VERSION = '1.66.1'
# nodejs.org/dist/v24.14.1/SHASUMS256.txt and npm dist.integrity for playwright-core
_NODE_HASHES = {
    'windows-x64': '58e74bf02fc5bbacc41dcb8bef089961cd5bddd37830b87784e4fc624d145d1f',
    'windows-arm64': '557ba2ad04fd08464edc2ee3e399b58ff11eaba35a00bb05671661557dc6f79e',
    'darwin-arm64': '25495ff85bd89e2d8a24d88566d7e2f827c6b0d3d872b2cebf75371f93fcb1fe',
    'darwin-x64': '2526230ad7d922be82d4fdb1e7ee1e84303e133e3b4b0ec4c2897ab31de0253d',
    'linux-arm64': '71e427e28b78846f201d4d5ecc30cb13d1508ca099ef3871889a1256c7d6f67e',
    'linux-x64': '84d38715d449447117d05c3e71acd78daa49d5b1bfa8aacf610303920c3322be',
}
_CORE_HASH = base64.b64decode('lP5efAl+gYWinAxY57w9Nmrx84KG5xTxwNkMp+wygEFVXHLLjSIoVqRqW0DgJlLcTdr4qOKjyiyMb3tLHxJBAg==').hex()
NODE = f'node@{NODE_VERSION}'
CORE = f'playwright-core@{PLAYWRIGHT_VERSION}'
CHROMIUM = f'chromium@{PLAYWRIGHT_VERSION}'
_NODE_EXE = 'node.exe' if os.name == 'nt' else 'node'
HIDDEN = getattr(subprocess, 'CREATE_NO_WINDOW', 0)


def _download(url: str, file: Path, digest: str):
    checksum = hashlib.sha256() if len(digest) == 64 else hashlib.sha512()
    with urllib.request.urlopen(url, timeout=60) as response, file.open('wb') as output:
        while chunk := response.read(1024 * 256):
            output.write(chunk)
            checksum.update(chunk)
    if checksum.hexdigest() != digest:
        raise RuntimeError('Component integrity verification failed')


def system_browsers():
    if os.name == 'nt':
        for base in ('ProgramFiles(x86)', 'ProgramFiles', 'LOCALAPPDATA'):
            if os.environ.get(base):
                yield Path(os.environ[base]) / 'Microsoft/Edge/Application/msedge.exe'
                yield Path(os.environ[base]) / 'Google/Chrome/Application/chrome.exe'
    else:
        for name in ('Google Chrome', 'Microsoft Edge'):
            yield Path(f'/Applications/{name}.app/Contents/MacOS/{name}')
        yield Path('/usr/bin/google-chrome')
        yield Path('/usr/bin/microsoft-edge')


class BrowserComponentManager(ComponentManager):
    def __init__(self, root: Path):
        super().__init__(root)
        self.register(BROWSER_CAPABILITY,
                      Component('node', NODE_VERSION, _NODE_EXE, self._node,
                                detect_external=self._system_node),
                      Component('playwright-core', PLAYWRIGHT_VERSION, 'package/cli.js', self._core, (NODE,), self._system_core),
                      Component('chromium', PLAYWRIGHT_VERSION, 'executable', self._chromium, (CORE,)))
        self._checks = {}
        self._skip_system_core = False
        self._node_incompatible = False
        # Keep previous managed installations removable without selecting them for new runs.
        for name, entry, requires in [('playwright-core', 'package/cli.js', (NODE,)),
                                      ('chromium', 'executable', ('playwright-core@1.62.0',))]:
            previous = Component(name, '1.62.0', entry, self._retired, requires)
            self.register(BROWSER_CAPABILITY, previous)

    @staticmethod
    def _retired(stage):
        raise RuntimeError('This component version has been retired')

    def _cached(self, key, paths, check, ttl=30):
        try:
            stamp = tuple((path, stat.st_mtime_ns, stat.st_size) for path in paths for stat in (path.stat(),))
        except OSError:
            return None
        now = time.monotonic()
        previous = self._checks.get(key)
        if previous and previous[0] == stamp and now < previous[1]:
            return previous[2]
        result = check()
        self._checks[key] = stamp, now + ttl, result
        return result

    def _system_core(self):
        # Only consider global installations, never project-local node_modules.
        if self._skip_system_core:
            return None
        roots = []
        if os.name == 'nt' and os.environ.get('APPDATA'):
            roots.append(Path(os.environ['APPDATA']) / 'npm/node_modules')
        if executable := shutil.which('node'):
            parent = Path(executable).resolve().parent
            roots.append(parent / 'node_modules' if os.name == 'nt' else parent.parent / 'lib/node_modules')
        for root in roots:
            package = root / 'playwright-core'
            try:
                info = json.loads((package / 'package.json').read_text('utf-8'))
                if (isinstance(info, dict) and info.get('name') == 'playwright-core'
                        and info.get('version') == PLAYWRIGHT_VERSION and (package / 'index.js').is_file()
                        and (package / 'cli.js').is_file()):
                    return ComponentLocation(package / 'cli.js', PLAYWRIGHT_VERSION, 'system')
            except (OSError, ValueError):
                continue
        return None

    @property
    def core_cli(self):
        location = self.resolve(CORE)
        return location.path if location else self.path(CORE) / 'package/cli.js'

    @property
    def node(self):
        location = self.resolve(NODE)
        return location.path if location else self.path(NODE) / _NODE_EXE

    def _system_node(self) -> ComponentLocation | None:
        self._node_incompatible = False
        executable = shutil.which('node')
        if not executable:
            return None
        path = Path(executable).resolve()
        version = self._cached('node', [path], lambda: self._node_version(path))
        self._node_incompatible = bool(version and version.split('.')[0] not in {'v22', 'v24', 'v26'})
        if not version or self._node_incompatible:
            return None
        return ComponentLocation(path, version, 'system')

    @staticmethod
    def _node_version(path):
        try:
            result = subprocess.run([path, '--version'], check=True, timeout=10,
                                    creationflags=HIDDEN, capture_output=True, text=True)
        except (OSError, subprocess.SubprocessError):
            return None
        version = result.stdout.strip()
        match = re.fullmatch(r'v(\d+)\.(\d+)\.(\d+)', version)
        return version if match else None

    def _node(self, stage: Path):
        if self.target not in _NODE_HASHES:
            raise RuntimeError('Unsupported Node platform')
        target = stage / _NODE_EXE
        base = f'https://nodejs.org/dist/v{NODE_VERSION}/'
        if os.name == 'nt':
            _download(base + self.target.replace('windows-', 'win-') + '/node.exe', target, _NODE_HASHES[self.target])
        else:
            name = f'node-v{NODE_VERSION}-{self.target}'
            archive = stage.parent / 'node.tar'
            _download(base + name + ('.tar.gz' if self.target.startswith('darwin') else '.tar.xz'), archive, _NODE_HASHES[self.target])
            with tarfile.open(archive) as stream, target.open('wb') as out:
                shutil.copyfileobj(stream.extractfile(name + '/bin/node'), out)
            target.chmod(0o755)
        subprocess.run([target, '--version'], check=True, timeout=15, env=self.env(), creationflags=HIDDEN, capture_output=True)

    def _core(self, stage: Path):
        archive = stage.parent / 'core.tgz'
        _download(f'https://registry.npmjs.org/playwright-core/-/playwright-core-{PLAYWRIGHT_VERSION}.tgz', archive, _CORE_HASH)
        root = stage.resolve()
        with tarfile.open(archive) as stream:
            for member in stream.getmembers():
                destination = (stage / member.name).resolve()
                if not destination.is_relative_to(root) or not (member.isfile() or member.isdir()):
                    raise RuntimeError('Playwright archive contains an unsafe file')
                if member.isdir():
                    destination.mkdir(parents=True, exist_ok=True)
                    continue
                destination.parent.mkdir(parents=True, exist_ok=True)
                source = stream.extractfile(member)
                if source is None:
                    raise RuntimeError('Playwright archive is incomplete')
                with source, destination.open('wb') as output:
                    shutil.copyfileobj(source, output)
        subprocess.run([self.node, stage / 'package/cli.js', '--version'], env=self.env(), check=True,
                       timeout=20, creationflags=HIDDEN, capture_output=True)

    def env(self):
        env = {k: os.environ[k] for k in ('SystemRoot', 'TEMP', 'TMP', 'HOME', 'USERPROFILE', 'LOCALAPPDATA',
                                          'APPDATA', 'LANG', 'PATH', 'TMPDIR') if k in os.environ}
        env['HA_CORE'] = str(self.core_cli.parent)
        env['PLAYWRIGHT_BROWSERS_PATH'] = str(self.path(CHROMIUM))
        return env

    def _chromium(self, stage: Path):
        env = dict(self.env(), PLAYWRIGHT_BROWSERS_PATH=str(stage))
        subprocess.run([self.node, self.core_cli, 'install', 'chromium', '--no-shell'],
                       env=env, timeout=600, check=True, creationflags=HIDDEN, capture_output=True)
        exe = subprocess.check_output([self.node, '-p', 'require(process.env.HA_CORE).chromium.executablePath()'],
                                      env=env, timeout=15, creationflags=HIDDEN, encoding='utf-8').strip()
        self.probe(Path(exe))
        (stage / 'executable').write_text(str(Path(exe).relative_to(stage)), 'utf-8')

    def probe(self, exe: Path):
        subprocess.run([self.node, '-e', 'require(process.env.HA_CORE).chromium.launch({executablePath:process.env.HA_EXE,chromiumSandbox:true}).then(b=>b.close())'],
                       env=dict(self.env(), HA_EXE=str(exe)), check=True, timeout=35, creationflags=HIDDEN, capture_output=True)

    def _managed_browser(self):
        if self.installed(CHROMIUM):
            root = self.path(CHROMIUM)
            try:
                exe = (root / (root / 'executable').read_text('utf-8')).resolve()
                if exe.is_relative_to(root) and exe.is_file():
                    return exe
            except (OSError, ValueError):
                pass
        return None

    def _managed_node_ready(self):
        path = self.path(NODE) / _NODE_EXE
        return self._cached('managed_node', [path], lambda: self._node_version(path)) == 'v' + NODE_VERSION

    def _core_ready(self):
        node = self.resolve(NODE)
        if not node or not self.available(CORE):
            return False
        if node.source == 'managed' and not self._managed_node_ready():
            return False
        def check():
            try:
                result = subprocess.run([self.node, self.core_cli, '--version'], env=self.env(), check=True,
                                        timeout=15, creationflags=HIDDEN, capture_output=True, text=True)
                return result.stdout.strip() == 'Version ' + PLAYWRIGHT_VERSION
            except (OSError, subprocess.SubprocessError):
                return False
        return bool(self._cached('core', [self.node, self.core_cli, self.core_cli.parent / 'index.js'], check))

    def _launchable(self, exe):
        def check():
            try:
                self.probe(exe)
                return True
            except (OSError, subprocess.SubprocessError):
                return False
        return self._cached(exe, [self.node, self.core_cli, exe], check, ttl=300)

    def browser(self) -> Path | None:
        ready = self._core_ready()
        for exe in (*system_browsers(), self._managed_browser()):
            if exe and exe.is_file() and (not ready or self._launchable(exe)):
                return exe
        return None

    def daily_executable(self, channel: str) -> Path | None:
        names = ('msedge.exe', 'Microsoft Edge', 'microsoft-edge') if channel == 'msedge' else (
            'chrome.exe', 'Google Chrome', 'google-chrome')
        return next((exe for exe in system_browsers() if exe.name in names and exe.is_file()), None)

    def browser_preferences(self):
        try:
            data = json.loads((self.root / '.browser-preferences.json').read_text('utf-8'))
        except (OSError, ValueError):
            data = {}
        if not isinstance(data, dict):
            data = {}
        return {
            'daily': data.get('daily') is True,
            'daily_browser': data.get('daily_browser') if data.get('daily_browser') in ('chrome', 'msedge')
                             else ('msedge' if os.name == 'nt' else 'chrome'),
            'background': data.get('background') is True,
        }

    def set_browser_preferences(self, daily: bool, daily_browser: str, background: bool):
        if daily_browser not in ('msedge', 'chrome'):
            raise ValueError('Unsupported browser')
        with self.lock:
            self.root.mkdir(parents=True, exist_ok=True)
            path = self.root / '.browser-preferences.json'
            with tempfile.NamedTemporaryFile(dir=self.root, mode='w', delete=False) as out:
                temp = Path(out.name)
                json.dump(dict(daily=daily, daily_browser=daily_browser, background=background), out)
            try:
                temp.replace(path)
            finally:
                temp.unlink(missing_ok=True)

    @property
    def default_mode(self):
        prefs = self.browser_preferences()
        if prefs['daily']:
            return 'daily_background' if prefs['background'] else 'daily'
        return 'headless' if (self.root / '.browser-headless').is_file() else 'headed'

    def set_window_visible(self, visible: bool):
        with self.lock:
            marker = self.root / '.browser-headless'
            if visible:
                marker.unlink(missing_ok=True)
            else:
                self.root.mkdir(parents=True, exist_ok=True)
                marker.touch()

    def status(self, *, details=False, mode: str | None = None):
        with self.lock:
            prefs = self.browser_preferences()
            default_mode = self.default_mode
            checked_mode = mode or default_mode
            daily_mode = checked_mode.startswith('daily')
            exe = self.daily_executable(prefs['daily_browser']) if daily_mode else self.browser()
            core_ok = self._core_ready()
            state = {'ready': bool(exe and core_ok), 'browser': exe.name if exe else None,
                     'default_mode': default_mode, 'checked_mode': checked_mode, **prefs}
            items = []
            for key, spec in self.specs.items():
                retired = key in ('playwright-core@1.62.0', 'chromium@1.62.0')
                if retired and not self.owned(key):
                    continue
                item = self.describe(key)
                if item['owned'] and not item['installed'] and not item['available']:
                    item['issue'] = 'repair'
                elif key == NODE and item['source'] == 'managed' and not self._managed_node_ready():
                    item['issue'] = 'repair'
                elif key == NODE and self._node_incompatible and not item['available']:
                    item['issue'] = 'incompatible'
                elif key == CORE and item['available'] and not core_ok:
                    item['issue'] = 'repair'
                elif key == CHROMIUM and item['installed'] and not daily_mode and (not self._managed_browser() or not core_ok or not exe):
                    item['issue'] = 'repair'
                if 'issue' in item:
                    item['available'] = False
                items.append(item)
                if retired:
                    item['retired'] = True
                    continue
                state[spec.name] = {k: item[k] for k in ('installed','version','available','source',
                                    'resolved_version','resolved_path','issue') if k in item}
            if details:
                state.update(root=str(self.root), target=self.target, browser=str(exe) if exe else None,
                             installing=self.installing, items=items)
            return state

    def remove(self, key: str):
        with self.lock:
            super().remove(key)
            self._checks.clear()

    def install(self, *, mode: str | None = None):
        with self.lock:
            target_mode = mode or self.default_mode
            self._checks.clear()
            self._sizes.clear()
            self._skip_system_core = False
            self.ensure(NODE)
            if self.resolve(NODE).source == 'managed' and not self._managed_node_ready():
                self.ensure(NODE, repair=True)
            self.ensure(CORE)
            if not self._core_ready():
                if self.resolve(CORE).source == 'system':
                    self._skip_system_core = True
                    self.ensure(CORE)
                if not self._core_ready():
                    self.ensure(CORE, repair=True)
                if not self._core_ready():
                    raise RuntimeError('Playwright Core validation failed')
            if target_mode.startswith('daily'):
                return self.status(mode=target_mode)
            if not self.browser():
                self.ensure(CHROMIUM, repair=True)
            result = self.status(mode=target_mode)
            if not result['ready']:
                raise RuntimeError('Chromium launch failed. Check system libraries and sandbox support.')
            return result
