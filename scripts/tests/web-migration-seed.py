"""Executed with the historical Linux Web package on PYTHONPATH."""
from pathlib import Path
from app.store import Store
from app.web_identity import WebIdentityStore

root = Path('/var/lib/hyperagent-web')
project = root / 'projects/示例'
project.mkdir(parents=True)
(project / 'note.txt').write_text('原项目')
data = root / 'data'
store = Store(data / 'foundation.sqlite3')
auth = WebIdentityStore(data / 'web-security.sqlite3')
user = auth.bootstrap_admin(login='migration', email='migration@example.org', display_name='Migration', password='Migration-check-123!')
item = store.open_project(str(project))
auth.set_project_owner(item.id, user.id)
chat = store.create_conversation(item.id, title='旧会话')
store.create_conversation_system_message(chat.id, '迁移前的消息')
(data / '.env').write_text('HYPERAGENT_TEST_KEY="offline-test"\n')
store.close()
auth.close()
