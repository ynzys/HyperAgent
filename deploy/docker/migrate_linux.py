"""Migrate a local systemd installation into a fresh Compose project."""
import argparse
import json
import os
import re
import secrets
import shutil
import signal
import socket
import subprocess
import sys
import tarfile
import tempfile
import tomllib
import urllib.request
from pathlib import Path

ROOT = Path('/var/lib/hyperagent-web')
CONFIG = Path('/etc/hyperagent-web/web.env')
BACKUPS = Path('/var/backups/hyperagent-web')
VERSION = '@VERSION@'
IMAGE = 'hyperagent-web:@VERSION@-@ARCH@'
WEB = 'hyperagent-web.service'
PUBLISHER = 'hyperagent-publisher.service'
COMPOSE = ('docker', 'compose', '-f', 'compose.yaml', '--env-file', '.env')
# Prevent shell variables or an unrelated Compose project from overriding the kit.
ENV = {k: v for k, v in os.environ.items() if not k.startswith(('HYPERAGENT_', 'COMPOSE_', 'DOCKER_')) and k != 'WEB_PORT'}
ENV['DOCKER_HOST'] = 'unix:///var/run/docker.sock'


def run(*args, **kwargs):
    return subprocess.run(args, check=True, env=ENV, **kwargs)


def output(*args):
    return run(*args, stdout=subprocess.PIPE, text=True).stdout.strip()


def read_settings(path):
    values = {}
    for number, line in enumerate(path.read_text(encoding='utf-8').splitlines(), 1):
        line = line.strip()
        if not line or line.startswith(('#', ';')):
            continue
        key, sep, value = line.partition('=')
        key, value = key.strip(), value.strip()
        if not sep or not re.fullmatch('[A-Za-z_][A-Za-z_0-9]*', key):
            raise ValueError(f'{path} 第 {number} 行无法解析')
        if len(value) >= 2 and value[0] in "'\"" and value[-1] == value[0]:
            value = value[1:-1]
        if any(c in value for c in ("'", '"', '\\')):
            raise ValueError(f'{path} 第 {number} 行有复杂引号或转义，请先检查')
        values[key] = value
    return values


def configuration(project):
    source = read_settings(CONFIG)
    for key, path in [('HYPERAGENT_WEB_DATA_DIR', ROOT / 'data'), ('HYPERAGENT_WEB_PROJECT_ROOT', ROOT / 'projects')]:
        if Path(source.get(key) or path) != path or not path.is_dir() or path.resolve() != path:
            raise ValueError(f'请检查 {key}，自动迁移仅支持标准目录 {path}')
    for name in ('foundation.sqlite3', 'web-security.sqlite3'):
        db = ROOT / 'data' / name
        if not db.is_file() or db.is_symlink() or not db.stat().st_size:
            raise ValueError(f'缺少有效数据库 {db}')
    port = int(source.get('HYPERAGENT_WEB_PORT') or '8866')
    if not 1 <= port <= 65535 or source.get('HYPERAGENT_WEB_HOST', '127.0.0.1') != '127.0.0.1':
        raise ValueError('需要本机 127.0.0.1 反向代理和有效端口')
    publish_port = int(source.get('HYPERAGENT_PUBLISH_PORT') or '8870')
    if not 1 <= publish_port <= 65535 or publish_port in {port, 18870}:
        raise ValueError('发布器端口无效或与迁移容器端口冲突')
    keys = {'HYPERAGENT_WEB_' + k for k in ('PUBLIC_ORIGIN', 'CSRF_ORIGINS', 'SMTP_HOST', 'SMTP_FROM',
            'SMTP_USERNAME', 'SMTP_PASSWORD', 'SMTP_PORT', 'SMTP_TLS', 'SMTP_TIMEOUT')}
    settings = {k: v for k, v in source.items() if k in keys}
    # The runtime loads its own credentials after reading the service environment.
    effective = settings.copy()
    local = ROOT / 'data/.env'
    if local.is_symlink():
        raise ValueError('data/.env 必须是普通文件')
    if local.is_file():
        for line in local.read_text(encoding='utf-8').splitlines():
            key, _, value = line.strip().partition('=')
            if key.strip() in {'HYPERAGENT_DATA_DIR', 'HYPERAGENT_ENVIRONMENT', 'HYPERAGENT_WEB_DATA_DIR',
                               'HYPERAGENT_WEB_PROJECT_ROOT', 'HYPERAGENT_MODE'}:
                raise ValueError(f'请先移除 data/.env 中的路径或模式覆盖项 {key}')
            if key.strip() in keys:
                effective[key.strip()] = json.loads(value) if value.startswith('"') else value
    if not effective.get('HYPERAGENT_WEB_PUBLIC_ORIGIN', '').startswith('https://') or not all(
            effective.get('HYPERAGENT_WEB_SMTP_' + k, '').strip() for k in ('HOST', 'FROM')):
        raise ValueError('生产环境需要 HTTPS 公开地址、SMTP_HOST 和 SMTP_FROM，请先补齐原生服务配置')
    hosts = [f'localhost:{port}', f'127.0.0.1:{port}', source.get('HYPERAGENT_ALLOWED_HOSTS', '')]
    settings.update(COMPOSE_PROJECT_NAME=project, WEB_PORT=str(port), HYPERAGENT_ENVIRONMENT='web-installed',
                    HYPERAGENT_STATE_ROOT='/var/lib/hyperagent-web', HYPERAGENT_ALLOWED_HOSTS=','.join(filter(None, hosts)),
                    PUBLISH_PORT=str(publish_port))
    extra = source.keys() - keys - {'HYPERAGENT_WEB_HOST', 'HYPERAGENT_WEB_PORT', 'HYPERAGENT_WEB_DATA_DIR',
            'HYPERAGENT_WEB_PROJECT_ROOT', 'HYPERAGENT_LOG_DIR', 'HYPERAGENT_ALLOWED_HOSTS', 'HYPERAGENT_PUBLISH_DIR',
            'HYPERAGENT_PUBLISH_PORT'}
    if extra:
        print('以下额外配置不会自动导入，请核对', ', '.join(sorted(extra)))
    published = Path(source.get('HYPERAGENT_PUBLISH_DIR') or ROOT / '.hyperagent-publisher/published')
    if (not published.is_absolute() or published.resolve() != published or published in (ROOT, Path('/'))
            or published in ROOT.parents or published in BACKUPS.parents or published == BACKUPS
            or BACKUPS in published.parents or (source.get('HYPERAGENT_PUBLISH_DIR') and not published.is_dir())):
        raise ValueError('发布目录配置无效')
    return settings, published


def snapshot(folder, published):
    shutil.copyfile(CONFIG, folder / 'web.env')
    with tarfile.open(folder / 'state.tar', 'w') as archive:
        for name, path in [('data', ROOT / 'data'), ('projects', ROOT / 'projects'), ('published', published)]:
            if path.is_dir():
                archive.add(path, arcname=name)


def import_copy(folder):
    root = '/var/lib/hyperagent-web'
    job = (*COMPOSE, 'run', '--rm', '--no-deps', '-T', '--pull', 'never')
    run(*job, '--user', '0', 'web', 'sh', '-ec',
        'test -z "$(ls -A "$1")" && chown 10001:10001 "$1" || exit 1', 'init', root)
    with (folder / 'state.tar').open('rb') as stream:
        run(*job, 'web', 'tar', '--no-same-owner', '-C', root, '-xf', '-', stdin=stream)
    run(*job, 'web', 'mkdir', '-p', root + '/logs', root + '/published')
    with Path('migrate_databases.py').open('rb') as stream:
        run(*job, 'web', 'python', '-', stdin=stream)


def verify(port):
    client = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    for path, marker in [('/health', b'"ok":true'), ('/', b'<html')]:
        with client.open(f'http://127.0.0.1:{port}{path}', timeout=10) as response:
            if response.status != 200 or marker not in response.read(65536).lower():
                raise RuntimeError(f'Docker Web 验证失败 {path}')


def verify_publisher(port):
    """The host mapping must serve public files while refusing the control endpoint."""
    try:
        with socket.create_connection(('127.0.0.1', port), timeout=10) as connection:
            connection.sendall(b'GET /_publisher/status HTTP/1.0\r\nHost: 127.0.0.1\r\n\r\n')
            response = connection.recv(256)
    except OSError as exc:
        raise RuntimeError(f'Docker Publisher 端口 {port} 不可访问') from exc
    if not response.startswith(b'HTTP/1.0 403'):
        raise RuntimeError(f'Docker Publisher 公网监听验证失败: {response[:80]!r}')


def cutover(folder, settings, published, units, active, enabled):
    with Path('.env').open('x', encoding='utf-8') as env:
        for key, value in settings.items():
            env.write(f"{key}='{value}'\n")
    stopped = created = disabling = False
    try:
        run(*COMPOSE, 'config', '-q')
        stopped = True
        run('systemctl', 'stop', *units)
        snapshot(folder, published)
        created = True
        import_copy(folder)
        run(*COMPOSE, 'up', '-d', '--no-build', '--pull', 'never', '--wait', '--wait-timeout', '180')
        verify(settings['WEB_PORT'])
        verify_publisher(int(settings['PUBLISH_PORT']))
        if enabled:
            disabling = True
            run('systemctl', 'disable', *enabled)
    except BaseException:
        print('迁移失败，正在回退。备份和迁移卷均保留。', file=sys.stderr)
        if created:
            try:
                run(*COMPOSE, 'down')
            except subprocess.CalledProcessError:
                print('无法确认容器已停止，暂停回退。请先检查 docker compose ps 和 services.txt。', file=sys.stderr)
                raise
        if disabling:
            run('systemctl', 'enable', *enabled)
        if stopped and active:
            run('systemctl', 'start', *active)
        shutil.move('.env', folder / 'failed.env')
        raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true', help='只检查原生安装和 Docker 环境，不停服')
    args = parser.parse_args()
    if os.geteuid() != 0:
        raise ValueError('请使用 sudo bash migrate-linux.sh')
    os.umask(0o077)
    import fcntl
    lock = open('/run/hyperagent-web-migrate.lock', 'a')
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    if Path('.env').exists() or any(Path('.').glob('compose.override.*')) or ROOT in Path.cwd().parents:
        raise ValueError('请使用全新解压目录，不要先启动 Docker')
    source = tomllib.loads(Path('/opt/hyperagent-web/backend/pyproject.toml').read_text())['project']['version']
    print(f'Linux Web {source} -> Docker {VERSION}')
    if tuple(map(int, source.split('.'))) > tuple(map(int, VERSION.split('.'))):
        raise ValueError('拒绝降级，请使用同版或更高版本的离线包')
    project = 'hyperagent-web-migrated-' + secrets.token_hex(5)
    settings, published = configuration(project)
    units, active, enabled = [], [], []
    for unit in (PUBLISHER, WEB):
        if output('systemctl', 'show', '-p', 'LoadState', '--value', unit) != 'loaded':
            if unit == PUBLISHER:
                continue
            raise ValueError('未发现原生 Web systemd 服务')
        units.append(unit)
        if output('systemctl', 'show', '-p', 'DropInPaths', '--value', unit):
            raise ValueError(f'{unit} 存在自定义 systemd 覆盖配置，请先核对路径和环境变量')
        status = output('systemctl', 'show', '-p', 'ActiveState', '--value', unit)
        if status not in ('active', 'inactive'):
            raise ValueError(f'{unit} 状态不稳定，请先检查')
        if status == 'active':
            active.append(unit)
        if output('systemctl', 'show', '-p', 'UnitFileState', '--value', unit) == 'enabled':
            enabled.append(unit)
    if output('docker', 'version', '--format', '{{.Server.Os}}/{{.Server.Arch}}') != 'linux/@ARCH@':
        raise ValueError('Docker 架构与离线包不匹配')
    run('docker', 'compose', 'version')
    if '--wait-timeout' not in output('docker', 'compose', 'up', '--help'):
        raise ValueError('需要支持 --wait-timeout 的 Docker Compose v2')
    if not Path('image.tar').is_file() or not Path('migrate_databases.py').is_file():
        raise ValueError('离线包不完整')
    volumes = output('docker', 'volume', 'ls', '-q').splitlines()
    if project + '_state' in volumes:
        raise ValueError('目标卷已存在')
    if WEB not in active and any(v.startswith('hyperagent-web-migrated-') for v in volumes):
        raise ValueError('原服务未运行且存在历史迁移卷，请核对是否已迁移，避免重复导入旧数据')
    paths = [ROOT / 'data', ROOT / 'projects'] + ([published] if published.is_dir() else [])
    size = sum(int(output('du', '-sb', str(p)).split()[0]) for p in paths)
    print(f'源数据约 {size // 1048576} MiB，需另留备份、镜像及升级空间。'
          f'已发布网站将映射到宿主机 127.0.0.1:{settings["PUBLISH_PORT"]}，公网反向代理与防火墙仍需自行配置。')
    docker_root = Path(output('docker', 'info', '--format', '{{.DockerRootDir}}'))
    backup_disk = next(p for p in (BACKUPS, *BACKUPS.parents) if p.exists())
    reserve = size + 104857600
    required = reserve + (ROOT / 'data/foundation.sqlite3').stat().st_size
    if docker_root.stat().st_dev == backup_disk.stat().st_dev:
        required += reserve
    if shutil.disk_usage(backup_disk).free < reserve or shutil.disk_usage(docker_root).free < required:
        raise ValueError('备份或 Docker 数据卷空间不足')
    if args.check:
        print('基础检查通过，尚未执行数据库升级')
        return
    run('docker', 'load', '-i', 'image.tar')
    run('docker', 'image', 'inspect', IMAGE, stdout=subprocess.DEVNULL)
    if shutil.disk_usage(backup_disk).free < reserve or shutil.disk_usage(docker_root).free < required:
        raise ValueError('导入镜像后剩余空间不足，未停止原服务')
    BACKUPS.mkdir(parents=True, exist_ok=True)
    folder = Path(tempfile.mkdtemp(prefix='native-', dir=BACKUPS))
    print('备份目录', folder, '目标卷', project + '_state', flush=True)
    (folder / 'services.txt').write_text(f'{source} -> {VERSION}\nactive={active}\nenabled={enabled}\nproject={project}\n')
    cutover(folder, settings, published, units, active, enabled)
    print('迁移完成，请核对原账号和项目。后续升级请保留 .env 和整个命名卷。')


if __name__ == '__main__':
    signal.signal(signal.SIGTERM, signal.default_int_handler)
    signal.signal(signal.SIGHUP, signal.default_int_handler)
    main()
