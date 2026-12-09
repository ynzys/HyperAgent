from __future__ import annotations

import json
import os
import sqlite3
import shutil
import threading
from types import SimpleNamespace
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta

import pytest

from app.web_identity import IdentityError, WebIdentityStore, digest_token, hash_password, verify_password
from app.web_billing_meter import RealtimeAudioBillingSession, WebBillingMeter


def test_payment_order_settlement_is_atomic_and_idempotent(tmp_path):
    store = WebIdentityStore(tmp_path / "payment.sqlite3")
    try:
        account, token = store.create_pending_account(
            login="pay-user", email="pay-user@example.com", display_name="Pay User", password="payment-password-123"
        )
        account = store.verify_email(token)
        order = store.create_payment_order(account.id, 500)
        store.attach_gateway_payment(account.id, order["id"], "PH-ORDER-1", "weixin://pay", "data:image/png;base64,cXJjb2Rl")

        with pytest.raises(IdentityError, match="金额"):
            store.settle_payment_order(account.id, order["id"], paid_amount_fen=501)
        first = store.settle_payment_order(account.id, order["id"], paid_amount_fen=500)
        second = store.settle_payment_order(account.id, order["id"], paid_amount_fen=500)

        assert first["balance_units"] == second["balance_units"] == 500_000_000
        assert len([item for item in second["transactions"] if item["payment_order_id"] == order["id"]]) == 1
        assert store.payment_order(account.id, order["id"])["status"] == "paid"
        with pytest.raises(IdentityError, match="金额"):
            store.settle_payment_order(account.id, order["id"], paid_amount_fen=501)
    finally:
        store.close()


def test_access_keys_block_project_deletion_only_while_they_can_access_it(tmp_path):
    store = WebIdentityStore(tmp_path / "identity.sqlite3")
    try:
        account, token = store.create_pending_account(
            login="key-owner", email="key-owner@example.com", display_name="Key Owner", password="a-long-password-123"
        )
        account = store.verify_email(token)
        store.set_project_owner("project-a", account.id)
        store.set_service_grant(
            account.id, api_enabled=True, service_enabled=True, allowed_agents=["writer"],
            allowed_models=[], monthly_quota=1000, concurrency_limit=1, actor_account_id=account.id,
        )

        def add_key(key_id, project_ids, expires_at=None):
            return store.create_service_access_key(
                account.id, key_id=key_id, secret_hash=f"hash-{key_id}", display_prefix=f"ha.{key_id}.",
                name=key_id, scopes=["catalog:read"], allowed_agents=None, project_ids=project_ids,
                expires_at=expires_at, created_by=account.id,
            )

        add_key("scoped", ["project-a"])
        add_key("other-project", ["project-b"])
        assert store.access_keys_for_project(account.id, "project-a") == ["scoped"]

        with store._lock:
            store._conn.execute("UPDATE service_access_keys SET project_ids=NULL WHERE id='other-project'")
        assert store.access_keys_for_project(account.id, "project-a") == ["scoped", "other-project"]

        store.revoke_service_access_key(account.id, "scoped", actor_account_id=account.id)
        assert store.access_keys_for_project(account.id, "project-a") == ["other-project"]
        store.revoke_service_access_key(account.id, "other-project", actor_account_id=account.id)
        store.begin_project_deletion(account.id, "project-a")
        with pytest.raises(IdentityError, match="already in progress"):
            store.begin_project_deletion(account.id, "project-a")
        with pytest.raises(IdentityError, match="project is being deleted"):
            add_key("during-delete", ["project-a"])
        store.release_project_deletion("project-a")
        add_key("after-delete-abort", ["project-a"])
    finally:
        store.close()


def test_subscription_payment_freezes_plan_and_renews_from_current_expiry(tmp_path):
    store = WebIdentityStore(tmp_path / "payment.sqlite3")
    try:
        account, token = store.create_pending_account(
            login="plan-user", email="plan-user@example.com", display_name="Plan User", password="plan-user-password-123"
        )
        account = store.verify_email(token)
        initial_billing = store.billing_account(account.id)
        plan = store.save_subscription_plan(
            plan_id=None, name="Standard", price_fen=9900, monthly_quota_fen=9900,
            period_kind="day", period_quota_fen=500, active=True, actor_account_id=account.id,
        )
        first = store.create_payment_order(account.id, 9900, product_kind="subscription", subscription_plan_id=plan["id"])
        store.attach_gateway_payment(account.id, first["id"], "PH-SUB-1", "weixin://pay", "qr")
        assert store.payment_order(account.id, first["id"])["status"] == "pending"
        assert store.billing_account(account.id)["current_subscription"] is None

        store.save_subscription_plan(
            plan_id=plan["id"], name="Standard Plus", price_fen=12900, monthly_quota_fen=12900,
            period_kind="week", period_quota_fen=3000, active=True, actor_account_id=account.id,
        )
        paid = store.settle_payment_order(account.id, first["id"], paid_amount_fen=9900)
        first_subscription = paid["current_subscription"]
        assert first_subscription["plan_name"] == "Standard"
        assert first_subscription["price_fen"] == 9900
        assert paid["balance_units"] == initial_billing["balance_units"]
        assert paid["monthly_subscription"]["quota_fen"] == 9900
        assert paid["monthly_subscription"]["period_kind"] == "day"

        second = store.create_payment_order(account.id, 12900, product_kind="subscription", subscription_plan_id=plan["id"])
        store.attach_gateway_payment(account.id, second["id"], "PH-SUB-2", "weixin://pay", "qr")
        after_renewal = store.settle_payment_order(account.id, second["id"], paid_amount_fen=12900)
        repeated_renewal = store.settle_payment_order(account.id, second["id"], paid_amount_fen=12900)
        assert after_renewal["current_subscription"]["plan_name"] == "Standard"
        assert repeated_renewal["balance_units"] == initial_billing["balance_units"]
        subscriptions = store._conn.execute(
            "SELECT plan_name,price_fen,starts_at,expires_at FROM web_account_subscriptions WHERE account_id=? ORDER BY starts_at",
            (account.id,),
        ).fetchall()
        assert len(subscriptions) == 2
        assert subscriptions[0]["plan_name"] == "Standard"
        assert subscriptions[1]["plan_name"] == "Standard Plus"
        assert subscriptions[1]["price_fen"] == 12900
        assert subscriptions[1]["starts_at"] == subscriptions[0]["expires_at"]
        assert store._conn.execute(
            "SELECT COUNT(*) FROM web_account_subscriptions WHERE account_id=?", (account.id,),
        ).fetchone()[0] == 2
    finally:
        store.close()


def test_admin_assignment_replaces_existing_subscription_with_plan_snapshot(tmp_path):
    store = WebIdentityStore(tmp_path / "admin-subscription.sqlite3")
    try:
        account, token = store.create_pending_account(
            login="assigned-user", email="assigned-user@example.com", display_name="Assigned User",
            password="assigned-user-password-123",
        )
        account = store.verify_email(token)
        original_plan = store.save_subscription_plan(
            plan_id=None, name="Original", price_fen=9900, monthly_quota_fen=8000,
            period_kind="week", period_quota_fen=2000, active=True, actor_account_id=account.id,
        )
        original_order = store.create_payment_order(
            account.id, 9900, product_kind="subscription", subscription_plan_id=original_plan["id"],
        )
        store.attach_gateway_payment(account.id, original_order["id"], "PH-ORIGINAL", "weixin://pay", "qr")
        store.settle_payment_order(account.id, original_order["id"], paid_amount_fen=9900)
        queued_order = store.create_payment_order(
            account.id, 9900, product_kind="subscription", subscription_plan_id=original_plan["id"],
        )
        store.attach_gateway_payment(account.id, queued_order["id"], "PH-QUEUED", "weixin://pay", "qr")
        store.settle_payment_order(account.id, queued_order["id"], paid_amount_fen=9900)

        replacement_plan = store.save_subscription_plan(
            plan_id=None, name="Internal", price_fen=5000, monthly_quota_fen=12000,
            period_kind="day", period_quota_fen=1000, active=True, actor_account_id=account.id,
        )
        billing = store.assign_account_subscription(account.id, replacement_plan["id"], actor_account_id=account.id)

        assert billing["current_subscription"]["plan_name"] == "Internal"
        assert billing["current_subscription"]["price_fen"] == 5000
        assert billing["monthly_subscription"]["quota_fen"] == 12000
        assert billing["monthly_subscription"]["period_kind"] == "day"
        assert billing["monthly_subscription"]["period_quota_fen"] == 1000
        assert billing["balance_units"] == 0
        rows = store._conn.execute(
            "SELECT plan_name,payment_order_id,starts_at,expires_at FROM web_account_subscriptions WHERE account_id=? ORDER BY created_at",
            (account.id,),
        ).fetchall()
        assert len(rows) == 3
        assert rows[0]["plan_name"] == "Original"
        assert rows[0]["payment_order_id"] == original_order["id"]
        assert rows[1]["plan_name"] == "Original"
        assert rows[1]["payment_order_id"] == queued_order["id"]
        assert rows[0]["expires_at"] == rows[1]["expires_at"] == rows[2]["starts_at"]
        assert rows[2]["plan_name"] == "Internal"
        assert rows[2]["payment_order_id"] is None
        assert store._conn.execute(
            "SELECT action FROM web_audit_events WHERE account_id=? ORDER BY created_at DESC LIMIT 1", (account.id,),
        ).fetchone()[0] == "billing.subscription.assigned"

        store.save_subscription_plan(
            plan_id=replacement_plan["id"], name="Internal v2", price_fen=6000, monthly_quota_fen=13000,
            period_kind="none", period_quota_fen=0, active=False, actor_account_id=account.id,
        )
        with pytest.raises(IdentityError, match="套餐不可用"):
            store.assign_account_subscription(account.id, replacement_plan["id"], actor_account_id=account.id)
    finally:
        store.close()


def test_schema_v21_subscription_migration_preserves_paid_subscriptions(tmp_path):
    path = tmp_path / "subscription-migration.sqlite3"
    store = WebIdentityStore(path)
    account, token = store.create_pending_account(
        login="migration-user", email="migration-user@example.com", display_name="Migration User",
        password="migration-user-password-123",
    )
    account = store.verify_email(token)
    plan = store.save_subscription_plan(
        plan_id=None, name="Legacy", price_fen=5000, monthly_quota_fen=7000,
        period_kind="none", period_quota_fen=0, active=True, actor_account_id=account.id,
    )
    order = store.create_payment_order(account.id, 5000, product_kind="subscription", subscription_plan_id=plan["id"])
    store.attach_gateway_payment(account.id, order["id"], "PH-MIGRATION", "weixin://pay", "qr")
    store.settle_payment_order(account.id, order["id"], paid_amount_fen=5000)
    store._conn.execute("PRAGMA foreign_keys=OFF")
    store._conn.executescript(
        """
        ALTER TABLE web_account_subscriptions RENAME TO web_account_subscriptions_v22;
        CREATE TABLE web_account_subscriptions (
            id TEXT PRIMARY KEY,
            account_id TEXT NOT NULL REFERENCES web_accounts(id) ON DELETE CASCADE,
            payment_order_id TEXT NOT NULL UNIQUE REFERENCES web_payment_orders(id),
            plan_id TEXT REFERENCES web_subscription_plans(id) ON DELETE SET NULL,
            plan_name TEXT NOT NULL,
            price_fen INTEGER NOT NULL CHECK(price_fen > 0),
            monthly_quota_fen INTEGER NOT NULL CHECK(monthly_quota_fen > 0),
            period_kind TEXT NOT NULL CHECK(period_kind IN ('none','day','week')),
            period_quota_fen INTEGER NOT NULL DEFAULT 0 CHECK(period_quota_fen >= 0),
            starts_at TEXT NOT NULL,
            expires_at TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        INSERT INTO web_account_subscriptions SELECT * FROM web_account_subscriptions_v22;
        DROP TABLE web_account_subscriptions_v22;
        CREATE INDEX ix_web_account_subscriptions_active ON web_account_subscriptions(account_id,starts_at,expires_at);
        DELETE FROM web_schema_migrations WHERE version>=22;
        """
    )
    store._conn.execute("PRAGMA foreign_keys=ON")
    store.close()

    migrated = WebIdentityStore(path)
    try:
        billing = migrated.billing_account(account.id)
        assert billing["current_subscription"]["plan_name"] == "Legacy"
        assert billing["monthly_subscription"]["quota_fen"] == 7000
        payment_order_column = next(
            row for row in migrated._conn.execute("PRAGMA table_info(web_account_subscriptions)")
            if row["name"] == "payment_order_id"
        )
        assert payment_order_column["notnull"] == 0
        versions = [row[0] for row in migrated._conn.execute("SELECT version FROM web_schema_migrations ORDER BY version")]
        assert versions == list(range(1, WebIdentityStore.SCHEMA_VERSION + 1))
    finally:
        migrated.close()


def test_web_startup_bootstraps_random_admin_once_and_persists_credentials(tmp_path, monkeypatch):
    from app import main

    data_dir = tmp_path / "data"
    data_dir.mkdir()
    store = WebIdentityStore(data_dir / "web-security.sqlite3")
    monkeypatch.setattr(main, "WEB_MODE", True)
    monkeypatch.setattr(main, "WEB_CONFIG", SimpleNamespace(data_dir=data_dir))
    monkeypatch.setattr(main, "WEB_IDENTITY_STORE", store)
    for key in tuple(os.environ):
        if key.startswith("HYPERAGENT_WEB_BOOTSTRAP_ADMIN_"):
            monkeypatch.delenv(key, raising=False)
    try:
        main._bootstrap_web_admin()
        credentials_path = data_dir / "initial-admin-credentials.json"
        credentials = json.loads(credentials_path.read_text(encoding="utf-8"))
        assert credentials["login"] == "admin"
        assert credentials["password"].startswith("Ha-")
        assert store.authenticate(login="admin", password=credentials["password"]) is not None

        main._bootstrap_web_admin()
        assert credentials_path.read_text(encoding="utf-8") == json.dumps(credentials, ensure_ascii=False, indent=2) + "\n"
        assert store.authenticate(login="admin", password=credentials["password"]) is not None
    finally:
        store.close()


def test_registration_stores_only_password_and_action_token_hashes(tmp_path):
    path = tmp_path / "web-security.sqlite3"
    store = WebIdentityStore(path)
    try:
        account, token = store.create_pending_account(
            login="  Alice ", email="Alice@Example.com", display_name=" Alice A ", password="a-long-password-123"
        )
        assert account.login_key == "alice"
        assert account.email == "alice@example.com"
        assert account.status == "pending_email"
        assert store.authenticate(login="alice", password="a-long-password-123") is None
        conn = sqlite3.connect(path)
        try:
            password_hash = conn.execute("SELECT password_hash FROM web_accounts").fetchone()[0]
            token_hash = conn.execute("SELECT token_hash FROM account_action_tokens").fetchone()[0]
        finally:
            conn.close()
        assert password_hash.startswith("$argon2id$")
        assert password_hash != "a-long-password-123"
        assert token_hash != token
        assert store.audit_count(account.id) == 1
    finally:
        store.close()


def test_invitation_redemption_is_atomic_under_concurrent_registration(tmp_path):
    store = WebIdentityStore(tmp_path / "web-security.sqlite3")
    try:
        admin = store.bootstrap_admin(
            login="invite-admin", email="invite-admin@example.test", display_name="Invite Admin",
            password="invite-admin-password-123",
        )
        code = store.create_invitation(actor_account_id=admin.id, expires_in_hours=72)["code"]

        def register(index):
            try:
                store.create_pending_account(
                    login=f"racer-{index}", email=f"racer-{index}@example.test", display_name=f"Racer {index}",
                    password="racer-password-123", invite_code=code,
                )
                return True
            except IdentityError:
                return False

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(register, (1, 2), timeout=10))
        assert sum(results) == 1
        assert store._conn.execute("SELECT COUNT(*) FROM web_invitations WHERE redeemed_at IS NOT NULL").fetchone()[0] == 1
        assert store._conn.execute("SELECT COUNT(*) FROM web_accounts WHERE status='pending_email'").fetchone()[0] == 1
    finally:
        store.close()


def test_bootstrap_admin_is_created_once_and_is_active(tmp_path):
    store = WebIdentityStore(tmp_path / "web-security.sqlite3")
    try:
        admin = store.bootstrap_admin(
            login="admin", email="admin@example.com", display_name="System Admin", password="admin-password-123"
        )
        assert admin is not None
        assert admin.role == "admin"
        assert admin.status == "active"
        assert admin.email_verified_at
        assert store.authenticate(login="admin", password="admin-password-123") is not None
        assert store.bootstrap_admin(
            login="other", email="other@example.com", display_name="Other", password="other-password-123"
        ) is None
    finally:
        store.close()


def test_audit_retention_prunes_old_rows_but_keeps_deletion_evidence(tmp_path):
    store = WebIdentityStore(tmp_path / "web-security.sqlite3")
    try:
        account, token = store.create_pending_account(
            login="audit-user", email="audit@example.com", display_name="Audit User", password="audit-user-password"
        )
        store.verify_email(token)
        old = (datetime.now(UTC) - timedelta(days=10)).isoformat()
        with store._lock:
            store._conn.execute(
                "INSERT INTO web_audit_events(id,account_id,action,result,created_at) VALUES(?,?,?,?,?)",
                ("old-login", account.id, "account.login", "success", old),
            )
            store._conn.execute(
                "INSERT INTO web_audit_events(id,account_id,action,result,created_at) VALUES(?,?,?,?,?)",
                ("old-delete", account.id, "account.deleted", "success", old),
            )
            store._conn.commit()
        assert store.prune_audit_events(retention=timedelta(days=1), batch_size=10) == 1
        assert store._conn.execute("SELECT 1 FROM web_audit_events WHERE id='old-login'").fetchone() is None
        assert store._conn.execute("SELECT 1 FROM web_audit_events WHERE id='old-delete'").fetchone() is not None
    finally:
        store.close()


def test_web_run_quota_reservations_are_atomic_and_settle_idempotently(tmp_path):
    store = WebIdentityStore(tmp_path / "web-security.sqlite3")
    try:
        pending, token = store.create_pending_account(
            login="quota-user", email="quota@example.com", display_name="Quota User", password="quota-user-password"
        )
        account = store.verify_email(token)
        reservation_id = "reservation-a"
        store.reserve_run_quota(
            account.id,
            reservation_id=reservation_id,
            conversation_id="chat-a",
            month_key="2026-10",
            monthly_quota=100,
            concurrency_limit=1,
            used_tokens=20,
            active_run_ids=set(),
            active_conversation_ids=set(),
            run_usage={},
            estimated_tokens=30,
        )
        store.bind_run_quota_reservation(reservation_id, "run-a")

        with pytest.raises(IdentityError, match="concurrency"):
            store.reserve_run_quota(
                account.id,
                reservation_id="reservation-b",
                conversation_id="chat-b",
                month_key="2026-10",
                monthly_quota=100,
                concurrency_limit=1,
                used_tokens=20,
                active_run_ids={"run-a"},
                active_conversation_ids={"chat-a"},
                run_usage={},
                estimated_tokens=10,
            )

        assert store.settle_run_quota_reservation("run-a", 42) is True
        assert store.settle_run_quota_reservation("run-a", 42) is False
        store.reserve_run_quota(
            account.id,
            reservation_id="reservation-c",
            conversation_id="chat-c",
            month_key="2026-10",
            monthly_quota=100,
            concurrency_limit=1,
            used_tokens=80,
            active_run_ids=set(),
            active_conversation_ids=set(),
            run_usage={"run-a": 42},
            estimated_tokens=30,
        )

        conn = sqlite3.connect(store.path)
        try:
            status, settled_tokens = conn.execute(
                "SELECT status,settled_tokens FROM web_run_quota_reservations WHERE run_id='run-a'"
            ).fetchone()
            version = conn.execute("SELECT MAX(version) FROM web_schema_migrations").fetchone()[0]
        finally:
            conn.close()
        assert (status, settled_tokens) == ("settled", 42)
        assert version == WebIdentityStore.SCHEMA_VERSION
    finally:
        store.close()


def test_web_billing_uses_separate_input_and_output_prices_and_settles_snapshotted_usage(tmp_path):
    store = WebIdentityStore(tmp_path / "web-security.sqlite3")
    try:
        _, token = store.create_pending_account(
            login="billing-user", email="billing@example.com", display_name="Billing User", password="billing-user-password"
        )
        account = store.verify_email(token)
        assert store.token_prices_fen_per_million() == (100, 200)
        assert store.set_token_prices_fen_per_million(100, 500, actor_account_id=account.id) == (100, 500)
        credited = store.adjust_account_balance(account.id, 200, actor_account_id=account.id, note="test credit")
        assert credited["balance_units"] == 200_000_000

        store.reserve_run_quota(
            account.id, reservation_id="bill-reservation", conversation_id="billing-chat", month_key="2026-11",
            monthly_quota=0, concurrency_limit=2, used_tokens=0, active_run_ids=set(),
            active_conversation_ids=set(), run_usage={}, estimated_input_tokens=1_000, estimated_output_tokens=200,
            input_price_fen_per_million=100, output_price_fen_per_million=500,
        )
        store.bind_run_quota_reservation("bill-reservation", "billing-run")
        with pytest.raises(IdentityError, match="预留费用"):
            store.adjust_account_balance(account.id, -200, actor_account_id=account.id, note="cannot consume held funds")
        store.set_token_prices_fen_per_million(500, 1_000, actor_account_id=account.id)
        assert store.settle_run_quota_reservation("billing-run", 1_000, 500) is True
        assert store.settle_run_quota_reservation("billing-run", 1_000, 500) is False

        billing = store.billing_account(account.id)
        assert billing["balance_units"] == 199_650_000
        assert billing["transactions"][0]["kind"] == "usage"
        assert billing["transactions"][0]["amount_units"] == -350_000
        assert billing["transactions"][0]["tokens"] == 1_500
        assert billing["transactions"][0]["input_tokens"] == 1_000
        assert billing["transactions"][0]["output_tokens"] == 500
        assert billing["transactions"][0]["input_price_fen_per_million"] == 100
        assert billing["transactions"][0]["output_price_fen_per_million"] == 500
        assert billing["transactions"][0]["input_amount_units"] == 100_000
        assert billing["transactions"][0]["output_amount_units"] == 250_000
        assert billing["transactions"][1]["kind"] == "adjustment"

        with pytest.raises(IdentityError, match="余额不足"):
            store.reserve_run_quota(
                account.id, reservation_id="too-expensive", conversation_id="billing-chat-2", month_key="2026-11",
                monthly_quota=0, concurrency_limit=2, used_tokens=0, active_run_ids=set(),
                active_conversation_ids=set(), run_usage={}, estimated_input_tokens=200_000, estimated_output_tokens=200_000,
                input_price_fen_per_million=store.token_prices_fen_per_million()[0],
                output_price_fen_per_million=store.token_prices_fen_per_million()[1],
            )
    finally:
        store.close()


def test_service_usage_reserves_and_settles_native_units_idempotently(tmp_path):
    store = WebIdentityStore(tmp_path / "service-billing.sqlite3")
    try:
        account, token = store.create_pending_account(
            login="meter-user", email="meter@example.com", display_name="Meter User", password="meter-user-password-123"
        )
        account = store.verify_email(token)
        store.adjust_account_balance(account.id, 100, actor_account_id=account.id, note="test credit")
        store.reserve_service_quota(
            account.id, reservation_id="search-reservation", service_category="web_search",
            meter_unit="call", estimated_quantity=500, native_rate_fen=2, native_rate_denominator=1000,
            provider="deepseek", model="deepseek-search", parent_run_id="parent-run",
        )
        assert store.settle_service_quota_reservation(
            "search-reservation", quantity=1000, usage_note="网页搜索用量",
        ) is True
        assert store.settle_service_quota_reservation("search-reservation", quantity=1000) is False

        billing = store.billing_account(account.id)
        transaction = billing["transactions"][0]
        assert billing["balance_units"] == 98_000_000
        assert transaction["amount_units"] == -2_000_000
        assert transaction["reservation_id"] == "search-reservation"
        assert transaction["service_category"] == "web_search"
        assert transaction["meter_unit"] == "call"
        assert transaction["meter_quantity"] == 1000
        assert transaction["provider"] == "deepseek"
        assert transaction["model"] == "deepseek-search"
        assert transaction["parent_run_id"] == "parent-run"
        assert transaction["native_amount_units"] == 2_000_000
    finally:
        store.close()


def test_media_generation_billing_reserves_requested_units_and_settles_actual_units(tmp_path):
    store = WebIdentityStore(tmp_path / "media-generation-billing.sqlite3")
    try:
        account, token = store.create_pending_account(
            login="media-meter-user", email="media-meter@example.com", display_name="Media Meter User",
            password="media-meter-user-password-123",
        )
        account = store.verify_email(token)
        store.adjust_account_balance(account.id, 1_000, actor_account_id=account.id, note="test credit")
        current = store.billing_price_config()
        store.set_billing_prices(
            current["input_price_fen_per_million"], current["output_price_fen_per_million"],
            web_search_price_fen_per_1000_calls=current["web_search_price_fen_per_1000_calls"],
            web_fetch_price_fen_per_1000_calls=current["web_fetch_price_fen_per_1000_calls"],
            web_research_price_fen_per_call=current["web_research_price_fen_per_call"],
            audio_price_fen_per_minute=current["audio_price_fen_per_minute"],
            video_price_fen_per_100_frames=current["video_price_fen_per_100_frames"],
            ocr_price_fen_per_page=current["ocr_price_fen_per_page"],
            image_generation_price_fen_per_image=12,
            video_generation_price_fen_per_second=25,
            podcast_generation_price_fen_per_minute=90,
            actor_account_id=account.id,
        )
        meter = WebBillingMeter(store, account.id, parent_run_id="media-run", conversation_id="media-chat")
        image_reservation = meter.reserve_native(
            "image_generation", 3, provider="bytedance", model="doubao-seedream-5-5-261028",
        )
        assert meter.settle_native(image_reservation, 2, note="文生图生成用量") is True

        video_reservation = meter.reserve_native(
            "video_generation", 5, provider="qianwen_cloud", model="wan3.0-video-prime",
        )
        assert meter.settle_native(video_reservation, 4, note="文生视频生成用量") is True

        podcast_reservation = meter.reserve_native(
            "podcast_generation", 90_000, provider="bytedance", model="doubao-seed-audio-1-5-261128",
        )
        assert meter.settle_native(podcast_reservation, 63_240, note="Seed-Audio 文生音频用量") is True

        media_transactions = [
            item for item in store.billing_account(account.id)["transactions"]
            if item["service_category"] in {"image_generation", "video_generation", "podcast_generation"}
        ]
        by_category = {item["service_category"]: item for item in media_transactions}
        assert by_category["image_generation"]["meter_quantity"] == 2
        assert by_category["image_generation"]["meter_unit"] == "image"
        assert by_category["image_generation"]["native_rate_fen"] == 12
        assert by_category["image_generation"]["native_amount_units"] == 24_000_000
        assert by_category["image_generation"]["parent_run_id"] == "media-run"
        assert by_category["video_generation"]["meter_quantity"] == 4
        assert by_category["video_generation"]["meter_unit"] == "second"
        assert by_category["video_generation"]["native_rate_fen"] == 25
        assert by_category["video_generation"]["native_amount_units"] == 100_000_000
        assert by_category["podcast_generation"]["meter_quantity"] == 63_240
        assert by_category["podcast_generation"]["meter_unit"] == "millisecond"
        assert by_category["podcast_generation"]["native_rate_fen"] == 90
        assert by_category["podcast_generation"]["native_amount_units"] == 94_860_000
        assert store.billing_account(account.id)["balance_units"] == 781_140_000
    finally:
        store.close()


def test_media_generation_is_blocked_until_its_rate_is_configured(tmp_path):
    store = WebIdentityStore(tmp_path / "media-generation-unpriced.sqlite3")
    try:
        account, token = store.create_pending_account(
            login="unpriced-media-user", email="unpriced-media@example.com", display_name="Unpriced Media User",
            password="unpriced-media-user-password-123",
        )
        account = store.verify_email(token)
        meter = WebBillingMeter(store, account.id)
        with pytest.raises(IdentityError, match="尚未配置价格"):
            meter.reserve_native("image_generation", 1, provider="google", model="gemini-nano-banana-2.1")
        with pytest.raises(IdentityError, match="尚未配置价格"):
            meter.reserve_native("video_generation", 5, provider="bytedance", model="doubao-seedance-2-5-260628")
        reservations = store._conn.execute(
            "SELECT COUNT(*) FROM web_run_quota_reservations WHERE reservation_type='service' AND status='reserved'"
        ).fetchone()[0]
        assert reservations == 0
    finally:
        store.close()


def test_service_token_usage_settles_with_token_snapshot_and_no_native_charge(tmp_path):
    store = WebIdentityStore(tmp_path / "service-token-billing.sqlite3")
    try:
        account, token = store.create_pending_account(
            login="meter-token-user", email="meter-token@example.com", display_name="Meter Token User",
            password="meter-token-user-password-123",
        )
        account = store.verify_email(token)
        store.adjust_account_balance(account.id, 1000, actor_account_id=account.id, note="test credit")
        meter = WebBillingMeter(store, account.id)
        reservation = meter.reserve_native(
            "ocr", 2, provider="qianwen", model="qwen3.5-ocr",
        )
        assert meter.settle_tokens(
            reservation, 2_000_000, 1_000_000, note="PDF OCR Token 用量",
        ) is True

        transaction = store.billing_account(account.id)["transactions"][0]
        assert transaction["amount_units"] == -400_000_000
        assert transaction["service_category"] == "ocr"
        assert transaction["meter_unit"] == "token"
        assert transaction["meter_quantity"] == 3_000_000
        assert transaction["input_tokens"] == 2_000_000
        assert transaction["output_tokens"] == 1_000_000
        assert transaction["native_rate_fen"] == 0
        assert transaction["native_amount_units"] is None
    finally:
        store.close()


def test_realtime_audio_billing_reserves_and_settles_actual_pcm_duration(tmp_path):
    store = WebIdentityStore(tmp_path / "realtime-audio-billing.sqlite3")
    try:
        account, token = store.create_pending_account(
            login="realtime-meter-user", email="realtime-meter@example.com",
            display_name="Realtime Meter User", password="realtime-meter-user-password-123",
        )
        account = store.verify_email(token)
        store.adjust_account_balance(account.id, 500, actor_account_id=account.id, note="test credit")
        meter = WebBillingMeter(store, account.id, conversation_id="chat-realtime")
        session = RealtimeAudioBillingSession(meter, provider="qianwen_cloud", model="qwen3-asr-flash-realtime")

        session.reserve_audio_bytes(60_000 * 16_000 * 2 // 1000)
        session.reserve_audio_bytes(32)
        assert len(session.reservations) == 2
        session.settle()

        transactions = [
            transaction for transaction in store.billing_account(account.id)["transactions"]
            if transaction["service_category"] == "audio"
        ]
        assert sorted(transaction["meter_quantity"] for transaction in transactions) == [1, 60_000]
        assert all(transaction["meter_unit"] == "millisecond" for transaction in transactions)
        assert all(transaction["provider"] == "qianwen_cloud" for transaction in transactions)
        assert all(transaction["model"] == "qwen3-asr-flash-realtime" for transaction in transactions)
        assert sum(transaction["native_amount_units"] for transaction in transactions) == 2_000_034
        assert store.billing_account(account.id)["balance_units"] == 500_000_000 - 2_000_034
        assert session.reservations == []
    finally:
        store.close()


def test_realtime_audio_billing_rejects_audio_without_reservable_balance(tmp_path):
    store = WebIdentityStore(tmp_path / "realtime-audio-insufficient-balance.sqlite3")
    try:
        account, token = store.create_pending_account(
            login="realtime-poor-user", email="realtime-poor@example.com",
            display_name="Realtime Poor User", password="realtime-poor-user-password-123",
        )
        account = store.verify_email(token)
        store.adjust_account_balance(account.id, 1, actor_account_id=account.id, note="test credit")
        session = RealtimeAudioBillingSession(
            WebBillingMeter(store, account.id),
            provider="qianwen_cloud", model="qwen3-asr-flash-realtime",
        )

        with pytest.raises(IdentityError, match="余额不足"):
            session.reserve_audio_bytes(32)

        assert session.audio_bytes == 0
        assert session.reservations == []
        assert store.billing_account(account.id)["balance_units"] == 1_000_000
    finally:
        store.close()


def test_reconcile_releases_stale_service_reservations(tmp_path):
    store = WebIdentityStore(tmp_path / "service-stale-reservation.sqlite3")
    try:
        account, token = store.create_pending_account(
            login="meter-stale-user", email="meter-stale@example.com", display_name="Meter Stale User",
            password="meter-stale-user-password-123",
        )
        account = store.verify_email(token)
        store.adjust_account_balance(account.id, 10, actor_account_id=account.id, note="test credit")
        store.reserve_service_quota(
            account.id, reservation_id="stale-service-reservation", service_category="ocr",
            meter_unit="page", estimated_quantity=1, native_rate_fen=5,
        )
        store._conn.execute(
            "UPDATE web_run_quota_reservations SET created_at='2000-01-01T00:00:00Z' "
            "WHERE id='stale-service-reservation'"
        )
        store._conn.commit()

        assert store.reconcile_run_quota_reservations(
            account.id, active_run_ids=set(), active_conversation_ids=set(), run_usage={},
        ) == (0, 1)
        status = store._conn.execute(
            "SELECT status FROM web_run_quota_reservations WHERE id='stale-service-reservation'"
        ).fetchone()[0]
        assert status == "released"
    finally:
        store.close()


def test_reconcile_keeps_stale_service_reservations_for_active_runs_and_conversations(tmp_path):
    store = WebIdentityStore(tmp_path / "active-service-reservations.sqlite3")
    try:
        account, token = store.create_pending_account(
            login="active-meter-user", email="active-meter@example.com", display_name="Active Meter User",
            password="active-meter-user-password-123",
        )
        account = store.verify_email(token)
        store.adjust_account_balance(account.id, 100, actor_account_id=account.id, note="test credit")

        reservations = (
            ("active-run-service", "active-chat", "active-run"),
            ("active-chat-service", "active-conversation", None),
            ("orphan-service", "orphan-chat", None),
        )
        for reservation_id, conversation_id, parent_run_id in reservations:
            store.reserve_service_quota(
                account.id,
                reservation_id=reservation_id,
                conversation_id=conversation_id,
                service_category="video_generation",
                meter_unit="second",
                estimated_quantity=5,
                native_rate_fen=5,
                parent_run_id=parent_run_id,
            )
        store._conn.execute(
            "UPDATE web_run_quota_reservations SET created_at='2000-01-01T00:00:00Z' "
            "WHERE id IN ('active-run-service','active-chat-service','orphan-service')"
        )
        store._conn.commit()

        assert store.reconcile_run_quota_reservations(
            account.id,
            active_run_ids={"active-run"},
            active_conversation_ids={"active-conversation"},
            run_usage={},
        ) == (0, 1)
        statuses = {
            row["id"]: row["status"]
            for row in store._conn.execute(
                "SELECT id,status FROM web_run_quota_reservations WHERE reservation_type='service'"
            )
        }
        assert statuses == {
            "active-run-service": "reserved",
            "active-chat-service": "reserved",
            "orphan-service": "released",
        }

        assert store.reconcile_run_quota_reservations(
            account.id, active_run_ids=set(), active_conversation_ids=set(), run_usage={},
        ) == (0, 2)
        statuses = {
            row["id"]: row["status"]
            for row in store._conn.execute(
                "SELECT id,status FROM web_run_quota_reservations WHERE reservation_type='service'"
            )
        }
        assert set(statuses.values()) == {"released"}
    finally:
        store.close()


def test_service_reservations_do_not_consume_run_concurrency_slots(tmp_path):
    store = WebIdentityStore(tmp_path / "service-concurrency.sqlite3")
    try:
        account, token = store.create_pending_account(
            login="meter-concurrency", email="meter-concurrency@example.com", display_name="Meter User", password="meter-concurrency-password"
        )
        account = store.verify_email(token)
        store.adjust_account_balance(account.id, 10, actor_account_id=account.id, note="test credit")
        store.reserve_service_quota(
            account.id, reservation_id="audio-reservation", service_category="audio",
            meter_unit="second", estimated_quantity=60, native_rate_fen=1, native_rate_denominator=60,
            provider="qianwen", model="asr-model",
        )
        store.reserve_run_quota(
            account.id, reservation_id="run-reservation", conversation_id="conversation", month_key="2026-11",
            concurrency_limit=1, used_tokens=0, active_run_ids=set(), active_conversation_ids=set(), run_usage={},
            estimated_input_tokens=0, estimated_output_tokens=0,
        )
        row = store._conn.execute(
            "SELECT reservation_type,status FROM web_run_quota_reservations WHERE id='audio-reservation'"
        ).fetchone()
        assert tuple(row) == ("service", "reserved")
    finally:
        store.close()


def test_native_billing_defaults_fill_zero_rates_and_preserve_custom_prices(tmp_path):
    path = tmp_path / "native-billing-defaults.sqlite3"
    store = WebIdentityStore(path)
    assert store.billing_price_config() == {
        "input_price_fen_per_million": 100,
        "output_price_fen_per_million": 200,
        "web_search_price_fen_per_1000_calls": 6000,
        "web_fetch_price_fen_per_1000_calls": 1000,
        "audio_price_fen_per_minute": 2,
        "video_price_fen_per_100_frames": 10,
        "ocr_price_fen_per_page": 5,
        "web_research_price_fen_per_call": 100,
        "image_generation_price_fen_per_image": 0,
        "video_generation_price_fen_per_second": 0,
        "podcast_generation_price_fen_per_minute": 0,
    }
    store._conn.execute(
        "UPDATE web_billing_settings SET web_search_price_fen_per_1000_calls=123,ocr_price_fen_per_page=0 WHERE id=1"
    )
    store._conn.execute(
        "INSERT INTO web_audit_events(id,actor_account_id,action,result,created_at) VALUES('price-configured','account','billing.price.update','success','2026-11-16T00:00:00Z')"
    )
    store._conn.execute("DELETE FROM web_schema_migrations WHERE version IN (25,26,27,28,29,30,31)")
    store._conn.commit()
    store.close()

    migrated = WebIdentityStore(path)
    try:
        prices = migrated.billing_price_config()
        assert prices["web_search_price_fen_per_1000_calls"] == 123
        assert prices["ocr_price_fen_per_page"] == 0
        assert prices["web_fetch_price_fen_per_1000_calls"] == 1000
    finally:
        migrated.close()


def test_native_billing_defaults_repair_legacy_all_zero_prices_after_audit(tmp_path):
    path = tmp_path / "native-billing-legacy-zero.sqlite3"
    store = WebIdentityStore(path)
    store._conn.execute(
        "UPDATE web_billing_settings SET "
        "web_search_price_fen_per_1000_calls=0,web_fetch_price_fen_per_1000_calls=0,"
        "web_research_price_fen_per_call=0,audio_price_fen_per_minute=0,"
        "video_price_fen_per_100_frames=0,ocr_price_fen_per_page=0 WHERE id=1"
    )
    store._conn.execute(
        "INSERT INTO web_audit_events(id,actor_account_id,action,result,created_at) "
        "VALUES('legacy-price-configured','account','billing.price.update','success','2026-11-16T00:00:00Z')"
    )
    store._conn.execute("DELETE FROM web_schema_migrations WHERE version IN (25,26,27,28,29,30,31)")
    store._conn.commit()
    store.close()

    migrated = WebIdentityStore(path)
    try:
        prices = migrated.billing_price_config()
        assert prices["web_search_price_fen_per_1000_calls"] == 6000
        assert prices["web_fetch_price_fen_per_1000_calls"] == 1000
        assert prices["web_research_price_fen_per_call"] == 100
        assert prices["audio_price_fen_per_minute"] == 2
        assert prices["video_price_fen_per_100_frames"] == 10
        assert prices["ocr_price_fen_per_page"] == 5
    finally:
        migrated.close()


def test_usage_over_estimate_never_makes_balance_negative_and_records_debt(tmp_path):
    store = WebIdentityStore(tmp_path / "web-security.sqlite3")
    try:
        _, token = store.create_pending_account(
            login="debt-user", email="debt@example.com", display_name="Debt User", password="debt-user-password"
        )
        account = store.verify_email(token)
        store.set_token_prices_fen_per_million(100, 200, actor_account_id=account.id)
        store.adjust_account_balance(account.id, 1, actor_account_id=account.id, note="small balance")
        store.reserve_run_quota(
            account.id, reservation_id="debt-reservation", conversation_id="debt-chat", month_key="2026-11",
            monthly_quota=0, concurrency_limit=2, used_tokens=0, active_run_ids=set(),
            active_conversation_ids=set(), run_usage={}, estimated_input_tokens=1, estimated_output_tokens=1,
            input_price_fen_per_million=100, output_price_fen_per_million=200,
        )
        store.bind_run_quota_reservation("debt-reservation", "debt-run")
        assert store.settle_run_quota_reservation("debt-run", 10_000, 5_000)
        billing = store.billing_account(account.id)
        assert billing["balance_units"] == 0
        assert billing["debt_units"] == 1_000_000
        assert billing["transactions"][0]["unpaid_amount_units"] == 1_000_000
        with pytest.raises(IdentityError, match="未结费用"):
            store.reserve_run_quota(
                account.id, reservation_id="debt-blocked", conversation_id="debt-chat-2", month_key="2026-11",
                monthly_quota=0, concurrency_limit=2, used_tokens=0, active_run_ids=set(),
                active_conversation_ids=set(), run_usage={}, estimated_input_tokens=1, estimated_output_tokens=1,
                input_price_fen_per_million=100, output_price_fen_per_million=200,
            )
        paid = store.adjust_account_balance(account.id, 1, actor_account_id=account.id, note="debt payment")
        assert paid["debt_units"] == 0
        assert paid["balance_units"] == 0
    finally:
        store.close()


def test_monthly_subscription_credit_expires_by_month_and_balance_pays_overage(tmp_path):
    store = WebIdentityStore(tmp_path / "web-security.sqlite3")
    try:
        _, token = store.create_pending_account(
            login="subscription-user", email="subscription@example.com", display_name="Subscription User", password="subscription-user-password"
        )
        account = store.verify_email(token)
        assert store.set_token_prices_fen_per_million(100, 100, actor_account_id=account.id) == (100, 100)
        store.set_service_grant(
            account.id, api_enabled=False, service_enabled=True, allowed_agents=["writer"], allowed_models=[],
            monthly_quota=0, monthly_quota_fen=100, subscription_period_kind="day",
            subscription_period_quota_fen=50, concurrency_limit=2, actor_account_id=account.id,
        )
        assert store.service_grant(account.id).monthly_quota_fen == 0
        assert store.service_grant(account.id).subscription_period_kind == "none"
        plan = store.save_subscription_plan(
            plan_id=None, name="Monthly", price_fen=100, monthly_quota_fen=100,
            period_kind="none", period_quota_fen=0, active=True, actor_account_id=account.id,
        )
        order = store.create_payment_order(account.id, 100, product_kind="subscription", subscription_plan_id=plan["id"])
        store.attach_gateway_payment(account.id, order["id"], "PH-MONTHLY-TEST", "weixin://pay", "qr")
        store.settle_payment_order(account.id, order["id"], paid_amount_fen=100)
        current_cycle = store.service_grant(account.id).subscription_cycle_key
        store.adjust_account_balance(account.id, 200, actor_account_id=account.id, note="long-lived balance")

        store.reserve_run_quota(
            account.id, reservation_id="subscription-run-reservation", conversation_id="subscription-chat",
            month_key=current_cycle, monthly_quota=0, monthly_quota_fen=100, concurrency_limit=2,
            used_tokens=0, active_run_ids=set(), active_conversation_ids=set(), run_usage={},
            estimated_input_tokens=2_000_000, estimated_output_tokens=0,
            input_price_fen_per_million=100, output_price_fen_per_million=100,
        )
        store.bind_run_quota_reservation("subscription-run-reservation", "subscription-run")
        assert store.settle_run_quota_reservation("subscription-run", 2_000_000, 0) is True

        billing = store.billing_account(account.id)
        assert billing["balance_units"] == 100_000_000
        assert billing["monthly_subscription"] == {
            "month_key": current_cycle,
            "quota_fen": 100,
            "used_units": 100_000_000,
            "reserved_units": 0,
            "remaining_units": 0,
            "period_kind": "none",
            "period_quota_fen": 0,
            "period_used_units": 0,
            "period_reserved_units": 0,
            "period_remaining_units": 0,
        }
        transaction = billing["transactions"][0]
        assert transaction["subscription_amount_units"] == 100_000_000
        assert transaction["amount_units"] == -100_000_000
        assert transaction["input_amount_units"] == 200_000_000
    finally:
        store.close()


def test_daily_subscription_limit_caps_monthly_credit_and_charges_balance_overage(tmp_path):
    store = WebIdentityStore(tmp_path / "web-security.sqlite3")
    try:
        _, token = store.create_pending_account(
            login="daily-limit-user", email="daily-limit@example.com", display_name="Daily Limit User", password="daily-limit-user-password"
        )
        account = store.verify_email(token)
        store.set_token_prices_fen_per_million(100, 100, actor_account_id=account.id)
        store.set_service_grant(
            account.id, api_enabled=False, service_enabled=True, allowed_agents=["writer"], allowed_models=[],
            monthly_quota=0, concurrency_limit=2, actor_account_id=account.id,
        )
        plan = store.save_subscription_plan(
            plan_id=None, name="Daily", price_fen=100, monthly_quota_fen=1_000,
            period_kind="day", period_quota_fen=500, active=True, actor_account_id=account.id,
        )
        order = store.create_payment_order(account.id, 100, product_kind="subscription", subscription_plan_id=plan["id"])
        store.attach_gateway_payment(account.id, order["id"], "PH-DAILY-TEST", "weixin://pay", "qr")
        store.settle_payment_order(account.id, order["id"], paid_amount_fen=100)
        current_cycle = store.service_grant(account.id).subscription_cycle_key
        store.adjust_account_balance(account.id, 2_000, actor_account_id=account.id, note="long-lived balance")

        for reservation_id, run_id, tokens in (
            ("daily-run-a", "daily-run-a-bound", 1_000_000),
            ("daily-run-b", "daily-run-b-bound", 5_000_000),
        ):
            store.reserve_run_quota(
                account.id, reservation_id=reservation_id, conversation_id=reservation_id,
                month_key=current_cycle, monthly_quota=0, monthly_quota_fen=1_000,
                subscription_period_kind="day", subscription_period_quota_fen=500, concurrency_limit=2,
                used_tokens=0, active_run_ids=set(), active_conversation_ids=set(), run_usage={},
                estimated_input_tokens=tokens, input_price_fen_per_million=100, output_price_fen_per_million=100,
            )
            store.bind_run_quota_reservation(reservation_id, run_id)
            assert store.settle_run_quota_reservation(run_id, tokens, 0) is True

        billing = store.billing_account(account.id)
        assert billing["balance_units"] == 1_900_000_000
        assert billing["monthly_subscription"]["used_units"] == 500_000_000
        assert billing["monthly_subscription"]["period_kind"] == "day"
        assert billing["monthly_subscription"]["period_used_units"] == 500_000_000
        assert billing["monthly_subscription"]["period_remaining_units"] == 0
        assert billing["transactions"][0]["subscription_amount_units"] == 400_000_000
        assert billing["transactions"][0]["amount_units"] == -100_000_000
    finally:
        store.close()


def test_web_quota_compaction_reservation_settles_by_id_once(tmp_path):
    store = WebIdentityStore(tmp_path / "web-security.sqlite3")
    try:
        _, token = store.create_pending_account(
            login="compact-user", email="compact@example.com", display_name="Compact User", password="compact-user-password"
        )
        account = store.verify_email(token)
        store.set_token_price_fen_per_million(100, actor_account_id=account.id)
        store.adjust_account_balance(account.id, 100, actor_account_id=account.id, note="test credit")
        store.reserve_run_quota(
            account.id, reservation_id="compact-reservation", conversation_id="chat-a", month_key="2026-10",
            monthly_quota=100, concurrency_limit=1, used_tokens=0, active_run_ids=set(),
            active_conversation_ids=set(), run_usage={}, estimated_tokens=25, token_price_fen_per_million=100,
        )
        assert store.settle_run_quota_reservation_by_id(
            "compact-reservation", 25, usage_note="上下文压缩估算用量",
        ) is True
        assert store.settle_run_quota_reservation_by_id("compact-reservation", 25) is False
        row = store._conn.execute(
            "SELECT status,settled_tokens FROM web_run_quota_reservations WHERE id='compact-reservation'"
        ).fetchone()
        assert tuple(row) == ("settled", 25)
        assert store.billing_account(account.id)["transactions"][0]["note"] == "上下文压缩估算用量"
    finally:
        store.close()


def test_access_key_schema_v8_migrates_from_v7_without_losing_data(tmp_path):
    path = tmp_path / "web-security.sqlite3"
    store = WebIdentityStore(path)
    account, _ = store.create_pending_account(
        login="migration-user", email="migration@example.com", display_name="Migration User", password="migration-user-password"
    )
    store.set_service_grant(
        account.id, api_enabled=False, service_enabled=True, allowed_agents=["writer"], allowed_models=[],
        monthly_quota=1234, concurrency_limit=2, actor_account_id=account.id,
    )
    store._conn.execute("UPDATE account_service_grants SET monthly_quota=1234 WHERE account_id=?", (account.id,))
    store._conn.execute(
        "UPDATE web_billing_settings SET token_price_fen_per_million=0,input_price_fen_per_million=0,output_price_fen_per_million=0 WHERE id=1"
    )
    store._conn.execute("DROP INDEX ix_service_access_keys_owner")
    store._conn.execute("ALTER TABLE service_access_keys RENAME TO service_access_keys_v8")
    store._conn.executescript(f"""
        CREATE TABLE service_access_keys (
            id TEXT PRIMARY KEY, owner_account_id TEXT NOT NULL REFERENCES web_accounts(id) ON DELETE CASCADE,
            secret_hash TEXT NOT NULL UNIQUE, display_prefix TEXT NOT NULL, name TEXT NOT NULL,
            scopes TEXT NOT NULL, allowed_agents TEXT, project_ids TEXT,
            created_by TEXT NOT NULL REFERENCES web_accounts(id), created_at TEXT NOT NULL,
            expires_at TEXT NOT NULL, last_used_at TEXT, revoked_at TEXT
        );
        INSERT INTO service_access_keys(id,owner_account_id,secret_hash,display_prefix,name,scopes,
            allowed_agents,project_ids,created_by,created_at,expires_at,last_used_at,revoked_at)
        SELECT 'key_existing',id,'existing-hash','ha.key_existing.','Existing', '["catalog:read"]',
            NULL,NULL,id,'2026-10-01T00:00:00+00:00','2026-12-30T00:00:00+00:00',NULL,NULL
        FROM web_accounts WHERE id='{account.id}';
        DROP TABLE service_access_keys_v8;
        CREATE INDEX ix_service_access_keys_owner ON service_access_keys(owner_account_id,created_at);
    """)
    store._conn.execute("DELETE FROM web_schema_migrations WHERE version>=8")
    store._conn.commit()
    store.close()

    migrated = WebIdentityStore(path)
    try:
        versions = [row[0] for row in migrated._conn.execute("SELECT version FROM web_schema_migrations ORDER BY version")]
        assert versions[-1] == WebIdentityStore.SCHEMA_VERSION
        assert versions == list(range(1, WebIdentityStore.SCHEMA_VERSION + 1))
        assert migrated.account(account.id) is not None
        assert migrated.token_prices_fen_per_million() == (100, 200)
        assert migrated.service_grant(account.id).monthly_quota == 0
        assert migrated._conn.execute(
            "SELECT monthly_quota FROM account_service_grants WHERE account_id=?", (account.id,),
        ).fetchone()[0] == 0
        assert migrated.service_grant(account.id).monthly_quota_fen == 0
        columns = {row["name"] for row in migrated._conn.execute("PRAGMA table_info(service_access_keys)")}
        assert {"secret_hash", "owner_account_id", "scopes", "expires_at", "revoked_at"}.issubset(columns)
        expires_column = next(row for row in migrated._conn.execute("PRAGMA table_info(service_access_keys)") if row["name"] == "expires_at")
        assert expires_column["notnull"] == 0
        assert migrated.list_service_access_keys(account.id)[0]["id"] == "key_existing"
    finally:
        migrated.close()


def test_schema_v16_migration_handles_legacy_settled_reservation_without_amount(tmp_path):
    path = tmp_path / "web-security.sqlite3"
    store = WebIdentityStore(path)
    account, _ = store.create_pending_account(
        login="legacy-settlement", email="legacy-settlement@example.com",
        display_name="Legacy Settlement", password="legacy-settlement-password",
    )
    store._conn.execute(
        "INSERT INTO web_run_quota_reservations "
        "(id,account_id,conversation_id,month_key,reserved_tokens,settled_tokens,status,created_at,updated_at,settled_amount_units) "
        "VALUES('legacy-settlement',?,'legacy-chat','2026-11',25,25,'settled','2026-11-01','2026-11-01',NULL)",
        (account.id,),
    )
    store._conn.execute(
        "ALTER TABLE web_run_quota_reservations DROP COLUMN settled_balance_amount_units"
    )
    store._conn.execute("DELETE FROM web_schema_migrations WHERE version>=16")
    store.close()

    migrated = WebIdentityStore(path)
    try:
        row = migrated._conn.execute(
            "SELECT settled_balance_amount_units FROM web_run_quota_reservations WHERE id='legacy-settlement'"
        ).fetchone()
        assert row["settled_balance_amount_units"] == 0
    finally:
        migrated.close()


def test_access_key_authentication_checks_hash_expiry_revocation_and_current_grant(tmp_path):
    store = WebIdentityStore(tmp_path / "web-security.sqlite3")
    try:
        account, token = store.create_pending_account(
            login="key-user", email="key@example.com", display_name="Key User", password="key-user-password"
        )
        account = store.verify_email(token)
        store.set_service_grant(
            account.id, api_enabled=True, service_enabled=True, allowed_agents=["writer"],
            allowed_models=["model-a"], monthly_quota=1000, concurrency_limit=1, actor_account_id=account.id,
        )
        raw_key = "ha.key_test.secret-value"
        item = store.create_service_access_key(
            account.id, key_id="key_test", secret_hash=digest_token(raw_key), display_prefix=raw_key[:32],
            name="test", scopes=["catalog:read"], allowed_agents=["writer"], project_ids=None,
            expires_at=(datetime.now(UTC) + timedelta(days=1)).isoformat(), created_by=account.id,
        )
        authenticated = store.authenticate_service_access_key(raw_key)
        assert authenticated == {
            "key_id": item["id"], "account_id": account.id, "role": "user", "scopes": ["catalog:read"],
            "allowed_agents": ["writer"], "project_ids": None, "expires_at": item["expires_at"],
        }
        assert store._conn.execute("SELECT last_used_at FROM service_access_keys WHERE id='key_test'").fetchone()[0]
        legacy_key = "ha2.key_legacy.secret-value"
        store.create_service_access_key(
            account.id, key_id="key_legacy", secret_hash=digest_token(legacy_key), display_prefix="ha2.key_legacy.",
            name="previous format", scopes=["catalog:read"], allowed_agents=["writer"], project_ids=None,
            expires_at=(datetime.now(UTC) + timedelta(days=1)).isoformat(), created_by=account.id,
        )
        assert store.authenticate_service_access_key(legacy_key)["account_id"] == account.id
        assert store.authenticate_service_access_key("ha.key_test.wrong-secret") is None
        assert store.authenticate_service_access_key("ha1.key_test.secret-value") is None

        permanent_key = "ha.key_permanent.permanent-secret"
        permanent_item = store.create_service_access_key(
            account.id, key_id="key_permanent", secret_hash=digest_token(permanent_key),
            display_prefix="ha.key_permanent.", name="permanent", scopes=["catalog:read"],
            allowed_agents=["writer"], project_ids=None, expires_at=None, created_by=account.id,
        )
        assert permanent_item["expires_at"] is None and permanent_item["status"] == "active"
        assert store.authenticate_service_access_key(permanent_key)["expires_at"] is None

        store.set_service_grant(
            account.id, api_enabled=False, service_enabled=True, allowed_agents=["writer"],
            allowed_models=["model-a"], monthly_quota=1000, concurrency_limit=1, actor_account_id=account.id,
        )
        assert store.authenticate_service_access_key(raw_key) is None
        store.set_service_grant(
            account.id, api_enabled=True, service_enabled=True, allowed_agents=["writer"],
            allowed_models=["model-a"], monthly_quota=1000, concurrency_limit=1, actor_account_id=account.id,
        )
        expired_key = "ha.key_expired.expired-secret"
        store.create_service_access_key(
            account.id, key_id="key_expired", secret_hash=digest_token(expired_key), display_prefix=expired_key[:32],
            name="expired", scopes=["catalog:read"], allowed_agents=None, project_ids=None,
            expires_at=(datetime.now(UTC) - timedelta(days=1)).isoformat(), created_by=account.id,
        )
        assert store.authenticate_service_access_key(expired_key) is None
        store.revoke_service_access_key(account.id, "key_test", actor_account_id=account.id)
        assert store.authenticate_service_access_key(raw_key) is None
    finally:
        store.close()


def test_web_run_quota_reservation_serializes_separate_sqlite_connections(tmp_path):
    path = tmp_path / "web-security.sqlite3"
    first_store = WebIdentityStore(path)
    second_store = WebIdentityStore(path)
    try:
        _, token = first_store.create_pending_account(
            login="parallel-user", email="parallel@example.com", display_name="Parallel User", password="parallel-user-password"
        )
        account = first_store.verify_email(token)
        barrier = threading.Barrier(2)

        def reserve(store, reservation_id):
            barrier.wait(timeout=3)
            try:
                store.reserve_run_quota(
                    account.id,
                    reservation_id=reservation_id,
                    conversation_id=reservation_id,
                    month_key="2026-10",
                    monthly_quota=100,
                    concurrency_limit=1,
                    used_tokens=0,
                    active_run_ids=set(),
                    active_conversation_ids=set(),
                    run_usage={},
                    estimated_tokens=60,
                )
                return True
            except IdentityError:
                return False

        with ThreadPoolExecutor(max_workers=2) as executor:
            results = list(executor.map(lambda pair: reserve(*pair), (
                (first_store, "reservation-a"), (second_store, "reservation-b"),
            )))
        assert sum(results) == 1
    finally:
        second_store.close()
        first_store.close()


def test_web_run_quota_reconciliation_closes_orphaned_reservations(tmp_path):
    store = WebIdentityStore(tmp_path / "web-security.sqlite3")
    try:
        _pending, token = store.create_pending_account(
            login="reconcile-user", email="reconcile@example.com", display_name="Reconcile User", password="reconcile-user-password"
        )
        account = store.verify_email(token)
        for reservation_id, conversation_id in (("reservation-bound", "chat-bound"), ("reservation-pending", "chat-pending")):
            store.reserve_run_quota(
                account.id, reservation_id=reservation_id, conversation_id=conversation_id, month_key="2026-10",
                monthly_quota=0, concurrency_limit=3, used_tokens=0, active_run_ids=set(),
                active_conversation_ids=set(), run_usage={}, estimated_tokens=10,
            )
        store.bind_run_quota_reservation("reservation-bound", "run-finished")
        assert store.reconcile_run_quota_reservations(
            account.id, active_run_ids=set(), active_conversation_ids=set(), run_usage={"run-finished": 37}
        ) == (1, 1)
        rows = store._conn.execute(
            "SELECT id,status,settled_tokens FROM web_run_quota_reservations ORDER BY id"
        ).fetchall()
        assert [tuple(row) for row in rows] == [
            ("reservation-bound", "settled", 37), ("reservation-pending", "released", None),
        ]
    finally:
        store.close()


def test_web_quota_ledger_migrates_existing_v4_identity_database(tmp_path):
    path = tmp_path / "web-security.sqlite3"
    store = WebIdentityStore(path)
    store.close()
    conn = sqlite3.connect(path)
    try:
        conn.execute("DELETE FROM web_schema_migrations WHERE version>=5")
        conn.commit()
    finally:
        conn.close()

    migrated = WebIdentityStore(path)
    try:
        conn = sqlite3.connect(path)
        try:
            version = conn.execute("SELECT MAX(version) FROM web_schema_migrations").fetchone()[0]
            table = conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name='web_run_quota_reservations'"
            ).fetchone()
        finally:
            conn.close()
        assert version == WebIdentityStore.SCHEMA_VERSION
        assert table is not None
    finally:
        migrated.close()


def test_verification_token_is_single_use_and_creates_secure_session(tmp_path):
    store = WebIdentityStore(tmp_path / "web-security.sqlite3")
    try:
        pending, verification_token = store.create_pending_account(
            login="bob", email="bob@example.com", display_name="Bob", password="another-long-password"
        )
        active = store.verify_email(verification_token)
        assert active.id == pending.id
        assert active.status == "active"
        assert active.email_verified_at
        with pytest.raises(IdentityError, match="invalid or expired"):
            store.verify_email(verification_token)

        result = store.authenticate(login="BOB", password="another-long-password")
        assert result is not None
        account, session_token = result
        assert account.id == active.id
        assert len(session_token) >= 32
        assert store.account_for_session(session_token).id == active.id
        assert store.revoke_session(session_token) is True
        assert store.account_for_session(session_token) is None
        assert store.revoke_session(session_token) is False
        assert store.audit_count(active.id) == 2
    finally:
        store.close()


def test_revoked_session_and_key_stay_revoked_after_restoring_an_older_database_backup(tmp_path):
    path = tmp_path / "web-security.sqlite3"
    backup = tmp_path / "web-security-before-revocation.sqlite3"
    store = WebIdentityStore(path)
    try:
        _pending, verification = store.create_pending_account(
            login="restore-user", email="restore@example.com", display_name="Restore User",
            password="restore-user-password",
        )
        account = store.verify_email(verification)
        _account, session = store.authenticate(login="restore-user", password="restore-user-password")
        store.set_service_grant(
            account.id, api_enabled=True, service_enabled=True, allowed_agents=["writer"],
            allowed_models=["model-a"], monthly_quota=100, concurrency_limit=1,
            actor_account_id=account.id,
        )
        key = "ha.restore-key.restore-secret"
        store.create_service_access_key(
            account.id, key_id="restore-key", secret_hash=digest_token(key), display_prefix="ha.restore-key.",
            name="restore", scopes=["catalog:read"], allowed_agents=["writer"], project_ids=None,
            expires_at=None, created_by=account.id,
        )
        backup_connection = sqlite3.connect(backup)
        try:
            store._conn.backup(backup_connection)
        finally:
            backup_connection.close()

        assert store.revoke_session(session) is True
        store.revoke_service_access_key(account.id, "restore-key", actor_account_id=account.id)
    finally:
        store.close()

    shutil.copy2(backup, path)
    restored = WebIdentityStore(path)
    try:
        assert restored.account_for_session(session) is None
        assert restored.authenticate_service_access_key(key) is None
    finally:
        restored.close()


def test_expired_verification_and_idle_sessions_are_rejected(tmp_path):
    store = WebIdentityStore(tmp_path / "web-security.sqlite3")
    try:
        _account, token = store.create_pending_account(
            login="carol", email="carol@example.com", display_name="Carol", password="a-different-long-password"
        )
        with store._lock:
            store._conn.execute(
                "UPDATE account_action_tokens SET expires_at=?",
                ((datetime.now(UTC) - timedelta(seconds=1)).isoformat(),),
            )
        with pytest.raises(IdentityError, match="invalid or expired"):
            store.verify_email(token)

        _pending, token = store.create_pending_account(
            login="dana", email="dana@example.com", display_name="Dana", password="yet-another-long-password"
        )
        account = store.verify_email(token)
        _account, session = store.authenticate(login="dana", password="yet-another-long-password")
        with store._lock:
            store._conn.execute(
                "UPDATE auth_sessions SET last_interaction_at=? WHERE account_id=?",
                ((datetime.now(UTC) - timedelta(minutes=31)).isoformat(), account.id),
            )
        assert store.account_for_session(session) is None
    finally:
        store.close()


@pytest.mark.parametrize("password", ["short", "x" * 129])
def test_password_length_is_bounded(password):
    with pytest.raises(IdentityError):
        hash_password(password)


def test_password_verification_handles_bad_hash_without_leaking_errors():
    password_hash = hash_password("correct-horse-battery-staple")
    assert verify_password(password_hash, "correct-horse-battery-staple")
    assert not verify_password(password_hash, "wrong-password")
    assert not verify_password("not-a-hash", "wrong-password")


def test_change_password_verifies_current_password_and_revokes_all_sessions(tmp_path):
    store = WebIdentityStore(tmp_path / "web-security.sqlite3")
    try:
        _pending, verification = store.create_pending_account(
            login="password-user", email="password@example.com", display_name="Password User",
            password="original-password-123",
        )
        account = store.verify_email(verification)
        _account, first_session = store.authenticate(login="password-user", password="original-password-123")
        _account, second_session = store.authenticate(login="password-user", password="original-password-123")

        with pytest.raises(IdentityError, match="Current password is incorrect"):
            store.change_password(account.id, "wrong-password", "replacement-password-123")
        assert store.account_for_session(first_session) is not None

        store.change_password(account.id, "original-password-123", "replacement-password-123")

        assert store.account_for_session(first_session) is None
        assert store.account_for_session(second_session) is None
        assert store.authenticate(login="password-user", password="original-password-123") is None
        assert store.authenticate(login="password-user", password="replacement-password-123") is not None
        actions = [row[0] for row in store._conn.execute(
            "SELECT action FROM web_audit_events WHERE account_id=? ORDER BY created_at,id", (account.id,)
        )]
        assert "account.password_changed" in actions
    finally:
        store.close()


def test_disabling_and_deleting_accounts_revoke_sessions_and_protect_last_admin(tmp_path):
    store = WebIdentityStore(tmp_path / "web-security.sqlite3")
    try:
        _pending, verify_token = store.create_pending_account(
            login="member", email="member@example.com", display_name="Member", password="member-password-123"
        )
        member = store.verify_email(verify_token)
        _account, member_session = store.authenticate(login="member", password="member-password-123")
        disabled = store.set_account_status(member.id, "disabled", actor_account_id="admin-id")
        assert disabled.status == "disabled"
        assert store.account_for_session(member_session) is None
        enabled = store.set_account_status(member.id, "active", actor_account_id="admin-id")
        assert enabled.status == "active"
        assert store.account_for_session(member_session) is None

        with store._lock:
            store._conn.execute("UPDATE web_accounts SET role='admin' WHERE id=?", (member.id,))
        with pytest.raises(IdentityError, match="last active administrator"):
            store.set_account_status(member.id, "disabled")
        with pytest.raises(IdentityError, match="last active administrator"):
            store.begin_account_deletion(member.id)
        assert store.account(member.id).status == "active"

        # Restore a regular role to exercise the fail-closed deletion state.
        with store._lock:
            store._conn.execute("UPDATE web_accounts SET role='user' WHERE id=?", (member.id,))
        _account, member_session = store.authenticate(login="member", password="member-password-123")
        deleting = store.begin_account_deletion(member.id, actor_account_id=member.id)
        assert deleting.status == "deleting"
        assert store.account_for_session(member_session) is None
        assert store.authenticate(login="member", password="member-password-123") is None
        actions = [row[0] for row in store._conn.execute(
            "SELECT action FROM web_audit_events WHERE account_id=? ORDER BY created_at,id", (member.id,)
        )]
        assert "account.disabled" in actions
        assert "account.enabled" in actions
        assert "account.deletion_started" in actions
    finally:
        store.close()


def test_pending_email_account_can_be_deleted_without_verification(tmp_path):
    store = WebIdentityStore(tmp_path / "web-security.sqlite3")
    try:
        account, _verify_token = store.create_pending_account(
            login="unverified", email="unverified@example.com", display_name="Unverified",
            password="unverified-password-123",
        )

        deleting = store.begin_account_deletion(account.id, actor_account_id="admin-id")

        assert deleting.status == "deleting"
        jobs = store.claim_account_cleanup_jobs()
        assert len(jobs) == 1
        assert jobs[0].account_id == account.id
        assert jobs[0].project_ids == ()
        store.complete_account_cleanup(jobs[0].id)
        assert store.account(account.id) is None
    finally:
        store.close()


def test_account_deletion_enqueues_retryable_cleanup_and_leaves_tombstone(tmp_path):
    store = WebIdentityStore(tmp_path / "web-security.sqlite3")
    try:
        _pending, verify_token = store.create_pending_account(
            login="cleanup-user", email="cleanup@example.com", display_name="Cleanup User", password="cleanup-password-123"
        )
        account = store.verify_email(verify_token)
        store.set_project_owner("project-a", account.id)
        store.set_project_owner("project-b", account.id)
        store.set_service_grant(
            account.id, api_enabled=True, service_enabled=True, allowed_agents=["writer"],
            allowed_models=["model-a"], monthly_quota=100, concurrency_limit=1, actor_account_id=account.id,
        )
        key = store.create_service_access_key(
            account.id, key_id="cleanup-key", secret_hash=digest_token("ha.cleanup-key.secret"),
            display_prefix="ha.cleanup-key.", name="cleanup", scopes=["catalog:read"],
            allowed_agents=["writer"], project_ids=["project-a"], expires_at=None, created_by=account.id,
        )
        deleting = store.begin_account_deletion(account.id, actor_account_id=account.id)
        assert deleting.status == "deleting"

        claimed = store.claim_account_cleanup_jobs()
        assert len(claimed) == 1
        assert claimed[0].project_ids == ("project-a", "project-b")
        assert claimed[0].attempts == 1
        failed = store.fail_account_cleanup_job(claimed[0].id, "checkpoint temporarily unavailable", retry_after=timedelta(0))
        assert failed.state == "failed"

        retried = store.claim_account_cleanup_jobs()
        assert retried[0].id == claimed[0].id
        assert retried[0].attempts == 2
        completed = store.complete_account_cleanup(retried[0].id)
        assert completed.state == "completed"
        assert store.complete_account_cleanup(completed.id).state == "completed"
        assert store.account(account.id) is None
        assert store.authenticate_service_access_key("ha.cleanup-key.secret") is None
        assert store.owned_project_ids(account.id) == []
        tombstone = store._conn.execute(
            "SELECT account_id,login_key,email FROM web_account_tombstones WHERE account_id=?", (account.id,)
        ).fetchone()
        assert tuple(tombstone) == (account.id, "cleanup-user", "cleanup@example.com")
        with pytest.raises(IdentityError, match="identity is unavailable"):
            store.create_pending_account(
                login="cleanup-user", email="cleanup@example.com", display_name="Reused", password="cleanup-password-456"
            )
        assert store._conn.execute(
            "SELECT result FROM web_audit_events WHERE account_id=? AND action='account.deleted'", (account.id,)
        ).fetchone()[0] == "success"
        assert key["id"] == "cleanup-key"
    finally:
        store.close()


def test_authorization_catalog_ownership_and_approval_are_scoped(tmp_path):
    store = WebIdentityStore(tmp_path / "web-security.sqlite3")
    try:
        _, token_a = store.create_pending_account(login="alice", email="alice@example.com", display_name="Alice", password="alice-password-123")
        alice = store.verify_email(token_a)
        _, token_b = store.create_pending_account(login="bob", email="bob@example.com", display_name="Bob", password="bob-password-123")
        bob = store.verify_email(token_b)
        assert store.service_grant(alice.id).api_enabled is False
        store.set_project_owner("project-a", alice.id)
        store.set_project_owner("project-b", bob.id)
        assert store.owned_project_ids(alice.id) == ["project-a"]

        request = store.create_permission_request(alice.id, kind="api_access", payload={"reason": "automation"})
        duplicate = store.create_permission_request(alice.id, kind="api_access", payload={"reason": "second click"})
        assert duplicate.id == request.id
        assert [item.id for item in store.permission_requests(account_id=alice.id, status="pending")] == [request.id]

        reviewed = store.review_permission_request(request.id, approved=True, reviewer_id=bob.id)
        assert reviewed.status == "approved"
        # Approving api_access must materialize into the live grant, not just the request row.
        enabled = store.service_grant(alice.id)
        assert enabled.api_enabled is True
        assert store.permission_requests(account_id=alice.id, status="pending") == []
        assert store.grant_satisfies("api_access", enabled) is True
        with pytest.raises(IdentityError):
            store.create_permission_request(alice.id, kind="api_access", payload={"reason": "after approval"})

        # Revoking the grant re-opens application; the old approved row must not block it.
        store.set_service_grant(alice.id, api_enabled=False, service_enabled=False, allowed_agents=[], allowed_models=[], monthly_quota=0, concurrency_limit=1, actor_account_id=bob.id)
        revoked = store.service_grant(alice.id)
        assert revoked.api_enabled is False
        assert store.permission_requests(account_id=alice.id, status="approved") == []
        again = store.create_permission_request(alice.id, kind="api_access", payload={"reason": "after revoke"})
        assert again.id != request.id
        assert again.status == "pending"

        # service_grant approval widens agent/quota scope but must not silently enable API access.
        store.set_service_grant(alice.id, api_enabled=False, service_enabled=False, allowed_agents=[], allowed_models=[], monthly_quota=0, concurrency_limit=1, actor_account_id=bob.id)
        service_request = store.create_permission_request(alice.id, kind="service_grant", payload={"reason": "admin fills scope"})
        store.review_permission_request(
            service_request.id, approved=True, reviewer_id=bob.id,
            approval_payload={"allowed_agents": ["writer", " writer ", "reviewer"], "monthly_quota": 500, "concurrency_limit": 3},
        )
        scoped = store.service_grant(alice.id)
        assert scoped.allowed_agents == ("reviewer", "writer")
        assert scoped.monthly_quota == 0
        assert scoped.concurrency_limit == 3
        assert scoped.service_enabled is True
        assert scoped.api_enabled is False
        assert store.grant_satisfies("service_grant", scoped) is True
        assert store.grant_satisfies("api_access", scoped) is False

        # Revoking service scope must reopen the service request while api_access stays untouched.
        store.set_service_grant(alice.id, api_enabled=False, service_enabled=False, allowed_agents=[], allowed_models=[], monthly_quota=0, concurrency_limit=1, actor_account_id=bob.id)
        reopened = store.service_grant(alice.id)
        assert store.grant_satisfies("service_grant", reopened) is False
        reapply = store.create_permission_request(alice.id, kind="service_grant", payload={"allowed_agents": ["writer"]})
        assert reapply.id != service_request.id

        rejected = store.create_permission_request(bob.id, kind="api_access", payload={})
        store.review_permission_request(rejected.id, approved=False, reviewer_id=alice.id)
        assert store.service_grant(bob.id).api_enabled is False
    finally:
        store.close()


def test_service_grant_without_scope_is_never_treated_as_effective(tmp_path):
    """An enabled-but-empty service grant must not block re-application (dead end)."""
    store = WebIdentityStore(tmp_path / "web-security.sqlite3")
    try:
        _, token = store.create_pending_account(login="alice", email="alice@example.com", display_name="Alice", password="alice-password-123")
        alice = store.verify_email(token)
        _, admin_token = store.create_pending_account(login="adm", email="adm@example.com", display_name="Admin", password="admin-password-123")
        admin = store.verify_email(admin_token)

        # Approving a scope-less request must be refused instead of creating an empty grant.
        request = store.create_permission_request(alice.id, kind="service_grant", payload={"reason": "no scope"})
        with pytest.raises(IdentityError):
            store.review_permission_request(request.id, approved=True, reviewer_id=admin.id)
        after = store.service_grant(alice.id)
        assert after.service_enabled is False
        # The request is still pending, so the admin can reject it explicitly.
        assert [item.status for item in store.permission_requests(account_id=alice.id)] == ["pending"]

        # Writing an enabled grant with no scope is refused too.
        with pytest.raises(IdentityError):
            store.set_service_grant(alice.id, api_enabled=False, service_enabled=True,
                                    allowed_agents=[], allowed_models=[], monthly_quota=0,
                                    concurrency_limit=1, actor_account_id=admin.id)
        assert store.grant_satisfies("service_grant", store.service_grant(alice.id)) is False
    finally:
        store.close()


def test_admin_service_grant_accepts_default_all_model_scope(tmp_path):
    store = WebIdentityStore(tmp_path / "web-security.sqlite3")
    try:
        admin = store.bootstrap_admin(
            login="admin", email="admin@example.com", display_name="Admin", password="admin-password-123"
        )
        assert admin is not None

        grant = store.set_service_grant(
            admin.id, api_enabled=False, service_enabled=True, allowed_agents=[], allowed_models=[],
            monthly_quota=0, concurrency_limit=1, actor_account_id=admin.id,
        )
        assert grant.service_enabled is True
        assert grant.allowed_models == ()

        request = store.create_permission_request(admin.id, kind="service_grant", payload={})
        reviewed = store.review_permission_request(request.id, approved=True, reviewer_id=admin.id)
        assert reviewed.status == "approved"
        assert store.service_grant(admin.id).service_enabled is True
    finally:
        store.close()


def test_service_grant_approval_rejects_unbounded_applicant_scope(tmp_path):
    store = WebIdentityStore(tmp_path / "web-security.sqlite3")
    try:
        _, token = store.create_pending_account(login="alice", email="alice@example.com", display_name="Alice", password="alice-password-123")
        alice = store.verify_email(token)
        _, admin_token = store.create_pending_account(login="adm", email="adm@example.com", display_name="Admin", password="admin-password-123")
        admin = store.verify_email(admin_token)

        request = store.create_permission_request(alice.id, kind="service_grant", payload={
            "all_agents": True,
            "monthly_quota": 10_000_001,
            "concurrency_limit": 101,
        })
        with pytest.raises(IdentityError, match="maximum"):
            store.review_permission_request(request.id, approved=True, reviewer_id=admin.id)

        # Failed approval is atomic: it cannot mark the request approved or persist any part of the grant.
        assert [item.status for item in store.permission_requests(account_id=alice.id)] == ["pending"]
        grant = store.service_grant(alice.id)
        assert grant.service_enabled is False
        assert grant.monthly_quota == 0
        assert grant.concurrency_limit == 3

        updated = store.set_service_grant(
            alice.id, api_enabled=False, service_enabled=True, allowed_agents=["writer"],
            allowed_models=[], monthly_quota=10_000_001, concurrency_limit=1,
            actor_account_id=admin.id,
        )
        assert updated.monthly_quota == 0
    finally:
        store.close()


def test_permission_requests_are_returned_newest_first(tmp_path):
    """The Web UI reads index 0 as the current state, so ordering must be newest-first."""
    store = WebIdentityStore(tmp_path / "web-security.sqlite3")
    try:
        _, token = store.create_pending_account(login="alice", email="alice@example.com", display_name="Alice", password="alice-password-123")
        alice = store.verify_email(token)
        _, admin_token = store.create_pending_account(login="adm", email="adm@example.com", display_name="Admin", password="admin-password-123")
        admin = store.verify_email(admin_token)

        first = store.create_permission_request(alice.id, kind="api_access", payload={})
        store.review_permission_request(first.id, approved=False, reviewer_id=admin.id)
        second = store.create_permission_request(alice.id, kind="api_access", payload={})

        items = store.permission_requests(account_id=alice.id)
        assert [item.id for item in items] == [second.id, first.id]
        assert items[0].status == "pending"
        assert items[1].status == "rejected"
    finally:
        store.close()


def test_unknown_run_is_not_settled_by_partial_account_snapshot(tmp_path):
    store = WebIdentityStore(tmp_path / 'unknown-run.sqlite3')
    try:
        account, token = store.create_pending_account(login='unknown-run',email='unknown@example.test',display_name='Unknown',password='unknown-password-123')
        store.verify_email(token)
        store.adjust_account_balance(account.id,1000,actor_account_id=account.id,note='test credit')
        for key in ('running-other-project', 'new-request'):
            store.reserve_run_quota(account.id,reservation_id=key,conversation_id=key,month_key='2026-11',concurrency_limit=3,used_tokens=0,active_run_ids=set(),active_conversation_ids=set(),run_usage={},estimated_input_tokens=1_000_000,input_price_fen_per_million=100,output_price_fen_per_million=200)
            if key == 'running-other-project':
                store.bind_run_quota_reservation(key,'running-other-project')
        assert store.reconcile_run_quota_reservations(account.id,active_run_ids=set(),active_conversation_ids={'new-request'},run_usage={}) == (0,0)
        assert store.settle_run_quota_reservation('running-other-project',1_000_000)
        assert store.billing_account(account.id)['balance_units'] == 900_000_000
    finally:
        store.close()


def test_billing_lists_upcoming_subscription_snapshots_and_clears_replaced_queue(tmp_path, monkeypatch):
    import app.web_identity as module
    now = datetime(2026, 11, 15, 8, tzinfo=UTC)
    monkeypatch.setattr(module, "_utcnow", lambda: now)
    store = WebIdentityStore(tmp_path / "upcoming.sqlite3")
    try:
        account, token = store.create_pending_account(login="queued-user", email="queued@example.com", display_name="Queued", password="queued-password-123")
        account = store.verify_email(token)
        other, token = store.create_pending_account(login="other-queued", email="other-queued@example.com", display_name="Other", password="queued-password-123")
        other = store.verify_email(token)
        plan = store.save_subscription_plan(plan_id=None, name="Original", price_fen=9900, monthly_quota_fen=9900, period_kind="day", period_quota_fen=500, active=True, actor_account_id=account.id)
        for index in range(3):
            order = store.create_payment_order(account.id, 9900, product_kind="subscription", subscription_plan_id=plan["id"])
            store.attach_gateway_payment(account.id, order["id"], f"QUEUE-{index}", "url", "qr")
            store.settle_payment_order(account.id, order["id"], paid_amount_fen=9900)
        store.save_subscription_plan(plan_id=plan["id"], name="Edited", price_fen=100, monthly_quota_fen=100, period_kind="none", period_quota_fen=0, active=False, actor_account_id=account.id)
        billing = store.billing_account(account.id)
        queued = billing["upcoming_subscriptions"]
        assert len(queued) == 2
        assert queued[0]["starts_at"] == billing["current_subscription"]["expires_at"]
        assert queued[1]["starts_at"] == queued[0]["expires_at"]
        assert all(row["plan_name"] == "Original" and row["monthly_quota_fen"] == 9900 and row["price_fen"] == 9900 and row["period_quota_fen"] == 500 for row in queued)
        assert store.billing_account(other.id)["upcoming_subscriptions"] == []
        now = datetime.fromisoformat(queued[0]["starts_at"])
        advanced = store.billing_account(account.id)
        assert advanced["current_subscription"]["id"] == queued[0]["id"]
        assert [row["id"] for row in advanced["upcoming_subscriptions"]] == [queued[1]["id"]]
        replacement = store.save_subscription_plan(plan_id=None, name="Replacement", price_fen=100, monthly_quota_fen=100, period_kind="none", period_quota_fen=0, active=True, actor_account_id=account.id)
        replaced = store.assign_account_subscription(account.id, replacement["id"], actor_account_id=account.id)
        assert replaced["current_subscription"]["plan_name"] == "Replacement"
        assert replaced["upcoming_subscriptions"] == []
    finally:
        store.close()
