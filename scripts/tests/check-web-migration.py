"""Exercise the packaged migration with a real old database and a disposable Docker project."""
import importlib.util
import os
from pathlib import Path
import secrets
import socket
import sqlite3
import subprocess
import sys
import tarfile
import tempfile
import zipfile
from contextlib import closing, contextmanager

HERE = Path(__file__).resolve().parent
KIT, OLD = map(Path.resolve, map(Path, sys.argv[1:3]))
SYSTEMD = '--systemd' in sys.argv[3:]
VERIFY = """
from app.web_identity import WebIdentityStore
from app.store import Store
from pathlib import Path
root = Path('/var/lib/hyperagent-web')
import os
assert os.environ['HYPERAGENT_WEB_SMTP_PASSWORD'] == 'demo$LITERAL#test'
auth = WebIdentityStore(root / 'data/web-security.sqlite3')
user, session = auth.authenticate(login='migration', password='Migration-check-123!')
store = Store(root / 'data/foundation.sqlite3')
project = store.project(auth.owned_project_ids(user.id)[0])
assert (Path(project.canonical_path) / 'note.txt').read_text() == '原项目'
assert store.conn.execute('SELECT content FROM messages').fetchone()[0] == '迁移前的消息'
assert 'offline-test' in (root / 'data/.env').read_text()
assert (root / 'published/test.txt').read_text() == 'snapshot'
"""


@contextmanager
def test_units():
    units = []
    try:
        if SYSTEMD:
            for role in ('publisher', 'web'):
                unit = f'ha-test-{role}-{secrets.token_hex(6)}.service'
                Path(unit).write_text('[Service]\nExecStart=/bin/sleep infinity\n[Install]\nWantedBy=multi-user.target\n')
                subprocess.run(['sudo', 'install', '-m', '644', unit, '/etc/systemd/system/'], check=True)
                units.append(unit)
        yield units
    finally:
        for unit in units:
            subprocess.run(['sudo', 'systemctl', 'disable', '--now', unit], check=True)
            subprocess.run(['sudo', 'unlink', '/etc/systemd/system/' + unit], check=True)
        if units:
            subprocess.run(['sudo', 'systemctl', 'daemon-reload'], check=True)


def check(work, services):
    with zipfile.ZipFile(KIT) as bundle:
        for name in bundle.namelist():
            if name != 'image.tar':
                bundle.extract(name, work)
    spec = importlib.util.spec_from_file_location('migration', work / 'migrate_linux.py')
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    m.ENV.pop('DOCKER_HOST', None)  # Docker Desktop uses a named pipe.
    m.ROOT = work / 'native'
    m.CONFIG = work / 'web.env'
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        port = sock.getsockname()[1]
    while True:
        with socket.socket() as publish_sock:
            publish_sock.bind(('127.0.0.1', 0))
            publish_port = publish_sock.getsockname()[1]
        if publish_port not in {port, 18870}:
            break
    m.CONFIG.write_text(f'HYPERAGENT_WEB_PORT={port}\nHYPERAGENT_PUBLISH_PORT={publish_port}\n'
                        'HYPERAGENT_WEB_PUBLIC_ORIGIN=https://example.org\n'
                        'HYPERAGENT_WEB_SMTP_FROM=test@example.org\nHYPERAGENT_WEB_SMTP_HOST=smtp.example.org\n'
                        'HYPERAGENT_WEB_SMTP_PASSWORD=demo$LITERAL#test\n')
    with open('seed.tar', 'wb') as output:
        subprocess.run(['docker', 'run', '--rm', '--network', 'none', '--tmpfs', '/var/lib/hyperagent-web:uid=10001',
                        '-v', f'{OLD}:/old.tar:ro', '-v', f'{HERE / "web-migration-seed.py"}:/seed.py:ro',
                        '-w', '/tmp', m.IMAGE, 'sh', '-ec', 'tar xf /old.tar; PYTHONPATH=/tmp/backend python /seed.py >&2; '
                        'tar -C /var/lib/hyperagent-web -cf - data projects'], stdout=output, check=True)
    with tarfile.open('seed.tar') as tar:
        tar.extractall(m.ROOT, filter='data')
    published = m.ROOT / '.hyperagent-publisher/published'
    published.mkdir(parents=True)
    (published / 'test.txt').write_text('snapshot')
    real = m.run
    events = []
    def fake_systemd(*args, **kwargs):
        if args[0] == 'systemctl':
            events.append(args[1])
            if SYSTEMD:
                return real('sudo', *args, **kwargs)
        else:
            return real(*args, **kwargs)
    m.run = fake_systemd
    units = services or [m.PUBLISHER, m.WEB]
    db = m.ROOT / 'data/foundation.sqlite3'
    for fail in (False, True):
        if SYSTEMD:
            real('sudo', 'systemctl', 'enable', '--now', *units)
        if fail:
            with closing(sqlite3.connect(db)) as conn:
                conn.execute('PRAGMA user_version=99999')
        original = db.read_bytes()
        project = 'ha-check-' + secrets.token_hex(6)
        settings, published = m.configuration(project)
        backup = work / project
        backup.mkdir()
        events.clear()
        try:
            try:
                m.cutover(backup, settings, published, units, units, units)
            except subprocess.CalledProcessError as exc:
                if not fail or list(exc.cmd[-2:]) != ['python', '-']:
                    raise
                assert events == ['stop', 'start'] and (backup / 'failed.env').exists()
            else:
                assert not fail and events == ['stop', 'disable']
                real(*m.COMPOSE, 'exec', '-T', 'web', 'python', '-', input=VERIFY.encode())
                real(*m.COMPOSE, 'restart', 'web')
                real(*m.COMPOSE, 'up', '-d', '--wait', '--wait-timeout', '150')
                m.verify(port)
                m.verify_publisher(publish_port)
            assert original == db.read_bytes() and (backup / 'state.tar').is_file()
            if SYSTEMD:
                for unit in units:
                    for cmd in ('is-active', 'is-enabled'):
                        assert (subprocess.run(['systemctl', cmd, unit]).returncode == 0) == fail
        finally:
            real('docker', 'compose', '-p', project, '-f', 'compose.yaml', 'down', '-v')
            Path('.env').unlink(missing_ok=True)


with tempfile.TemporaryDirectory() as folder:
    previous = Path.cwd()
    try:
        os.chdir(folder)
        with test_units() as services:
            check(Path.cwd(), services)
    finally:
        os.chdir(previous)
