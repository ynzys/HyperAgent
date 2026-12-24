"""Distribution recipes for the built-in browser tool."""
from __future__ import annotations

import base64
import json
import logging
import os
import re
import shutil
import subprocess
import tarfile
import tempfile
import threading
import time
import zipfile
from pathlib import Path

from .component_download import DownloadCancelled, DownloadFailed, download_with_mirrors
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
# Chrome for Testing 161.0.8219.4 (Playwright chromium revision 1260), SHA-256.
_CHROMIUM_HASHES = {
    ('161.0.8219.4', 'mac-x64'): '4409170ff479014c6404d35de9bb9cee90406d3b3454dfadb5a367981fc27c5b',
    ('161.0.8219.4', 'mac-arm64'): '8a19ebf4f00a0c1a45565d5bdba8d256dcdca26c1abc467515b01e0ad95a85bf',
    ('161.0.8219.4', 'win64'): '9d85b561e6bcf0e5997a7abc86ace7187acfa6aca82f7808e21434bd16044af9',
    ('161.0.8219.4', 'linux64'): 'bab3d35844e4db61a3393fef2347fb6c8f41d2e8a5eaafb2aa87e4696684d859',
    ('161.0.8219.4', 'linux-arm64'): 'bf01cb7c4e50570e919d53017cd5f546c65879fe7c68ff84698ef836b2944174',
}
_CFT_TARGETS = {
    'darwin-x64': ('mac-x64', 'chrome-mac-x64.zip'),
    'darwin-arm64': ('mac-arm64', 'chrome-mac-arm64.zip'),
    'windows-x64': ('win64', 'chrome-win64.zip'),
    'windows-arm64': ('win64', 'chrome-win64.zip'),
    'linux-x64': ('linux64', 'chrome-linux64.zip'),
    'linux-arm64': ('linux-arm64', 'chrome-linux-arm64.zip'),
}
_NODE_MIRRORS = (
    'https://nodejs.org/dist/v{version}/',
    'https://cdn.npmmirror.com/binaries/node/v{version}/',
)
_CORE_MIRRORS = (
    'https://registry.npmjs.org/playwright-core/-/playwright-core-{version}.tgz',
    'https://registry.npmmirror.com/playwright-core/-/playwright-core-{version}.tgz',
)
_CFT_MIRRORS = (
    'https://cdn.playwright.dev/builds/cft/{version}/{platform}/{archive}',
    'https://cdn.npmmirror.com/binaries/chrome-for-testing/{version}/{platform}/{archive}',
)
NODE = f'node@{NODE_VERSION}'
CORE = f'playwright-core@{PLAYWRIGHT_VERSION}'
CHROMIUM = f'chromium@{PLAYWRIGHT_VERSION}'
_NODE_EXE = 'node.exe' if os.name == 'nt' else 'node'
HIDDEN = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
logger = logging.getLogger(__name__)


def _extract_zip(archive: Path, destination: Path, cancel_event) -> None:
    destination.mkdir(parents=True, exist_ok=True)
    root = destination.resolve()
    with zipfile.ZipFile(archive) as bundle:
        for info in bundle.infolist():
            if cancel_event is not None and cancel_event.is_set():
                raise DownloadCancelled()
            target = (destination / info.filename).resolve()
            if not target.is_relative_to(root):
                raise RuntimeError('Chrome archive contains an unsafe file')
            if info.is_dir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            mode = info.external_attr >> 16
            if (mode & 0o170000) == 0o120000:
                link_target = bundle.read(info).decode('utf-8')
                resolved = (target.parent / link_target).resolve()
                if Path(link_target).is_absolute() or not resolved.is_relative_to(root):
                    raise RuntimeError('Chrome archive contains an unsafe symlink')
                os.symlink(link_target, target)
                continue
            with bundle.open(info) as source, target.open('wb') as output:
                while chunk := source.read(1024 * 1024):
                    if cancel_event is not None and cancel_event.is_set():
                        raise DownloadCancelled()
                    output.write(chunk)
            if mode & 0o777:
                try:
                    os.chmod(target, mode & 0o777)
                except OSError:
                    pass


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

    def _download_archive(self, key: str, filename: str, mirrors, digest: str) -> Path:
        destination = self._download_path(key, filename)
        download_with_mirrors(
            mirrors,
            destination,
            digest,
            progress=lambda update: self._update_installation(**update),
            cancel_event=self.cancel_event,
        )
        return destination

    def _node(self, stage: Path):
        if self.target not in _NODE_HASHES:
            raise RuntimeError('Unsupported Node platform')
        target = stage / _NODE_EXE
        if self.target.startswith('windows'):
            relative = self.target.replace('windows-', 'win-') + '/node.exe'
            filename = relative.replace('/', '-')
        else:
            name = f'node-v{NODE_VERSION}-{self.target}'
            relative = name + ('.tar.gz' if self.target.startswith('darwin') else '.tar.xz')
            filename = relative
        mirrors = [base.format(version=NODE_VERSION) + relative for base in _NODE_MIRRORS]
        archive = self._download_archive(NODE, filename, mirrors, _NODE_HASHES[self.target])
        if self.target.startswith('windows'):
            shutil.copyfile(archive, target)
        else:
            with tarfile.open(archive, 'r:*') as stream:
                source = stream.extractfile(f'node-v{NODE_VERSION}-{self.target}/bin/node')
                if source is None:
                    raise RuntimeError('Node archive is incomplete')
                with source, target.open('wb') as out:
                    shutil.copyfileobj(source, out)
            target.chmod(0o755)
        subprocess.run([target, '--version'], check=True, timeout=15, env=self.env(), creationflags=HIDDEN, capture_output=True)

    def _core(self, stage: Path):
        mirrors = [template.format(version=PLAYWRIGHT_VERSION) for template in _CORE_MIRRORS]
        archive = self._download_archive(CORE, f'playwright-core-{PLAYWRIGHT_VERSION}.tgz', mirrors, _CORE_HASH)
        root = stage.resolve()
        with tarfile.open(archive, 'r:*') as stream:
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

    def _chromium_descriptor(self) -> tuple[str, str]:
        metadata = self.core_cli.parent / 'browsers.json'
        try:
            document = json.loads(metadata.read_text('utf-8'))
        except (OSError, ValueError) as error:
            raise RuntimeError('Playwright browser metadata is unavailable') from error
        for entry in document.get('browsers', []) if isinstance(document, dict) else []:
            if isinstance(entry, dict) and entry.get('name') == 'chromium':
                revision, version = entry.get('revision'), entry.get('browserVersion')
                if isinstance(revision, (str, int)) and isinstance(version, str):
                    return str(revision), version
        raise RuntimeError('Playwright chromium metadata is unavailable')

    def _chromium(self, stage: Path):
        target = _CFT_TARGETS.get(self.target)
        if target is None:
            raise RuntimeError(f'Unsupported Chrome platform: {self.target}')
        platform_name, archive_name = target
        revision, browser_version = self._chromium_descriptor()
        digest = _CHROMIUM_HASHES.get((browser_version, platform_name))
        if digest is None:
            raise RuntimeError(f'No pinned checksum for Chrome for Testing {browser_version} ({platform_name})')
        mirrors = [
            template.format(version=browser_version, platform=platform_name, archive=archive_name)
            for template in _CFT_MIRRORS
        ]
        archive = self._download_archive(
            CHROMIUM,
            f'{platform_name}-{browser_version}-{archive_name}',
            mirrors,
            digest,
        )
        if self.cancel_event.is_set():
            raise DownloadCancelled()
        self._update_installation(state='extracting')
        browser_root = stage / f'chromium-{revision}'
        _extract_zip(archive, browser_root, self.cancel_event)
        if self.cancel_event.is_set():
            raise DownloadCancelled()
        self._update_installation(state='probing')
        env = dict(self.env(), PLAYWRIGHT_BROWSERS_PATH=str(stage))
        exe = subprocess.check_output([self.node, '-p', 'require(process.env.HA_CORE).chromium.executablePath()'],
                                      env=env, timeout=15, creationflags=HIDDEN, encoding='utf-8').strip()
        executable = Path(exe)
        if not executable.is_file():
            raise RuntimeError('Chrome for Testing executable is missing after extraction')
        self.probe(executable)
        try:
            relative = executable.relative_to(stage)
        except ValueError:
            relative = executable.resolve().relative_to(stage.resolve())
        (stage / 'executable').write_text(str(relative), 'utf-8')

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
        prefs = self.browser_preferences()
        default_mode = self.default_mode
        checked_mode = mode or default_mode
        daily_mode = checked_mode.startswith('daily')
        exe = self.daily_executable(prefs['daily_browser']) if daily_mode else self.browser()
        core_ok = self._core_ready()
        with self.lock:
            installing = self.installing
            installation = dict(self._installation) if self._installation else None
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
                         installing=installing, installation=installation, items=items)
        else:
            state['installing'] = installing
            state['installation'] = installation
        return state

    def remove(self, key: str):
        super().remove(key)
        self._checks.clear()

    def install(self, *, mode: str | None = None):
        target_mode = mode or self.default_mode
        with self.lock:
            self._checks.clear()
            self._sizes.clear()
            self._skip_system_core = False
        with self.operation():
            self.ensure(NODE)
            node = self.resolve(NODE)
            if node is not None and node.source == 'managed' and not self._managed_node_ready():
                self.ensure(NODE, repair=True)
            self.ensure(CORE)
            if not self._core_ready():
                core = self.resolve(CORE)
                if core is not None and core.source == 'system':
                    self._skip_system_core = True
                    self.ensure(CORE)
                if not self._core_ready():
                    self.ensure(CORE, repair=True)
                if not self._core_ready():
                    raise RuntimeError('Playwright Core validation failed')
            if not target_mode.startswith('daily') and not self.browser():
                self.ensure(CHROMIUM, repair=True)
        if target_mode.startswith('daily'):
            return self.status(mode=target_mode)
        result = self.status(mode=target_mode)
        if not result['ready']:
            raise RuntimeError('Chromium launch failed. Check system libraries and sandbox support.')
        return result

    def start_install(self, *, mode: str | None = None) -> dict:
        with self.lock:
            thread = self._install_thread
            busy = (thread is not None and thread.is_alive()) or self._operation_depth > 0
            if not busy:
                self._installation = None
                self._cancel_pending = False
                thread = threading.Thread(
                    target=self._run_install,
                    args=(mode,),
                    daemon=True,
                    name='hyperagent-component-install',
                )
                self._install_thread = thread
                thread.start()
        return self.status(details=True)

    def _run_install(self, mode: str | None) -> None:
        try:
            self.install(mode=mode)
        except DownloadCancelled:
            logger.info('Browser component installation cancelled')
        except Exception as exc:
            logger.exception('Browser component installation failed')
            snapshot = self.installation_snapshot()
            if not snapshot or snapshot.get('state') != 'failed':
                self._update_installation(state='failed', error=(str(exc).strip() or type(exc).__name__)[:500])
        finally:
            with self.lock:
                if self._install_thread is threading.current_thread():
                    self._install_thread = None
                    self._cancel_pending = False
                    self.installing = ""

    def cancel_install(self) -> bool:
        with self.lock:
            active = bool(self._install_thread and self._install_thread.is_alive()) or bool(self.installing) or self._operation_depth > 0
            if not active:
                return False
            if self._operation_depth > 0:
                self._cancel_event.set()
            else:
                self._cancel_pending = True
            return True
