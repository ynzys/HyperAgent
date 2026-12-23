"""Run inside the target image as the application user."""
import os
import sqlite3
from contextlib import closing
from pathlib import Path

from app.store import SCHEMA_VERSION, Store
from app.web_identity import WebIdentityStore

DATA = Path(os.environ['HYPERAGENT_WEB_DATA_DIR'])
PROJECTS = Path(os.environ['HYPERAGENT_WEB_PROJECT_ROOT'])
MAIN = DATA / 'foundation.sqlite3'
AUTH = DATA / 'web-security.sqlite3'


def inspect_copy():
    with closing(sqlite3.connect(MAIN.as_uri() + '?mode=rw', uri=True)) as main, \
         closing(sqlite3.connect(AUTH.as_uri() + '?mode=rw', uri=True)) as auth:
        for db in (main, auth):
            if db.execute('PRAGMA integrity_check').fetchone() != ('ok',):
                raise RuntimeError('数据库完整性检查失败')
        versions = (main.execute('PRAGMA user_version').fetchone()[0],
                    auth.execute('SELECT MAX(version) FROM web_schema_migrations').fetchone()[0])
        if not auth.execute("SELECT 1 FROM web_accounts WHERE role='admin' AND status='active'").fetchone():
            raise RuntimeError('原数据库缺少活动管理员，拒绝初始化新账号')
        counts = {table: db.execute(f'SELECT count(*) FROM {table}').fetchone()[0]
                  for db, tables in ((main, ('projects', 'conversations', 'messages')),
                                     (auth, ('web_accounts', 'web_project_owners')))
                  for table in tables}
        return versions, counts


def migrate():
    old, before = inspect_copy()
    target = (SCHEMA_VERSION, WebIdentityStore.SCHEMA_VERSION)
    print(f'数据库版本 (主库, 账号库) {old} -> {target}', flush=True)
    if any(not v or v > t for v, t in zip(old, target)):
        raise RuntimeError('无法识别的旧库或数据库版本过新，拒绝降级')
    with closing(WebIdentityStore(AUTH)), closing(Store(MAIN)) as store:
        for (path,) in store.conn.execute('SELECT canonical_path FROM projects WHERE removed_at IS NULL'):
            resolved = Path(path).resolve(strict=True)
            if PROJECTS not in resolved.parents or not resolved.is_dir():
                raise RuntimeError('项目目录不在迁移范围内，请检查原生项目根目录')
    current, after = inspect_copy()
    if current != target or before != after:
        raise RuntimeError(f'升级后版本或记录数不符 {current}, {before} -> {after}')
    print('升级检查通过', after)


if __name__ == '__main__':
    migrate()
