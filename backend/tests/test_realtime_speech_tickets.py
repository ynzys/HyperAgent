from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta

import pytest

from app.web_identity import WebIdentityStore


@pytest.fixture
def session(tmp_path):
    store = WebIdentityStore(tmp_path / "identity.sqlite3")
    account, verification = store.create_pending_account(
        login="ios", email="ios@example.test", display_name="iOS", password="a-long-test-password",
    )
    store.verify_email(verification)
    _, token = store.authenticate(login="ios", password="a-long-test-password")
    yield store, account, token
    store.close()


def test_ticket_is_opaque_single_use_and_bound_to_session_conversation_origin(session):
    store, account, token = session
    ticket = store.create_realtime_speech_ticket(token, "chat", "capacitor://localhost")
    assert token not in ticket
    row = store._conn.execute("SELECT * FROM realtime_speech_tickets").fetchone()
    assert ticket not in tuple(row) and token not in tuple(row)
    assert store.consume_realtime_speech_ticket(ticket, "chat", "capacitor://localhost").id == account.id
    assert store.consume_realtime_speech_ticket(ticket, "chat", "capacitor://localhost") is None
    for conversation, origin in [("other", "capacitor://localhost"), ("chat", "https://attacker.test")]:
        ticket = store.create_realtime_speech_ticket(token, "chat", "capacitor://localhost")
        assert store.consume_realtime_speech_ticket(ticket, conversation, origin) is None


def test_expired_ticket_and_revoked_session_are_rejected(session, monkeypatch):
    store, _, token = session
    ticket = store.create_realtime_speech_ticket(token, "chat", "capacitor://localhost")
    from app import web_identity
    now = datetime.now(UTC)
    with monkeypatch.context() as patch:
        patch.setattr(web_identity, "_utcnow", lambda: now + timedelta(seconds=61))
        assert store.consume_realtime_speech_ticket(ticket, "chat", "capacitor://localhost") is None
    ticket = store.create_realtime_speech_ticket(token, "chat", "capacitor://localhost")
    store.revoke_session(token)
    assert store.consume_realtime_speech_ticket(ticket, "chat", "capacitor://localhost") is None


def test_only_one_worker_can_consume_ticket(session):
    store, account, token = session
    ticket = store.create_realtime_speech_ticket(token, "chat", "capacitor://localhost")
    other = WebIdentityStore(store.path)
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda worker: worker.consume_realtime_speech_ticket(ticket, "chat", "capacitor://localhost"), [store, other]))
        assert [result.id for result in results if result] == [account.id]
    finally:
        other.close()
