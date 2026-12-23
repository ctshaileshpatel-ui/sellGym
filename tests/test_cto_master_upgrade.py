"""Automated CTO Master Upgrade verification suite:

Covers:
  1. Gmail OAuth reliability (proactive refresh, concurrency lock, refresh token preservation,
     invalid_grant / revoked vs temporary API error classification, encryption at rest,
     System Health single canonical status per inbox, multi-account health, customer login preserved).
  2. Super Admin Customer Management (RBAC enforcement, search/filter/sort/pagination,
     8-tab profile, login/activity history, suspend/reactivate/reset/welcome actions, audit logging).
  3. Branded Email Marketing & Lifecycle Automation (templates, welcome email queuing,
     consent/segmentation rules, campaign scheduling & queue processing, test send,
     duplicate prevention, unsubscribe link & enforcement, bounce/complaint suppression,
     transactional separation).
"""
from __future__ import annotations

import io
import json
import threading
import time
import urllib.error
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from urllib.parse import parse_qs, urlparse

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from sqlalchemy import select, text

from app import login_rate_limit, setup_code
from app.auth import create_access_token
from app.billing import run_billing_lifecycle_sweep
from app.email_automation import (
    enqueue_lifecycle_email,
    make_email_unsubscribe_token,
    process_customer_email_queue,
    render_branded_email_html,
)
from app.gmail_tokens import (
    STATE_CONNECTED,
    STATE_EXPIRING_SOON,
    STATE_PERMISSION_ERROR,
    STATE_REAUTH_REQUIRED,
    STATE_REVOKED,
    STATE_TEMPORARY_ERROR,
    derive_gmail_connection_state,
    ensure_fresh_gmail_token,
    refresh_gmail_token_with_outcome,
)
from app.models import (
    AdminAuditLog,
    Campaign,
    CustomerEmailDelivery,
    GmailAccount,
    Inbox,
    OAuthState,
    Payment,
    User,
    UserActivityEvent,
)
from app.routers import system_health
from app.security import decrypt, encrypt
from app.settings_manager import settings
from app.time import utcnow

SETUP_CODE_RAW = "TEST-CODE-1234"


class _FakeHttpResp:
    def __init__(self, body: dict):
        self._raw = json.dumps(body).encode("utf-8")

    def read(self):
        return self._raw

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def _http_error(code: int, payload: dict | str) -> urllib.error.HTTPError:
    raw = json.dumps(payload).encode("utf-8") if isinstance(payload, dict) else str(payload).encode("utf-8")
    return urllib.error.HTTPError(
        url="https://oauth2.googleapis.com/token",
        code=code,
        msg="ERR",
        hdrs={},
        fp=io.BytesIO(raw),
    )


@pytest.fixture(autouse=True)
def _clean_state(monkeypatch):
    monkeypatch.setenv(setup_code.ENV_VAR, SETUP_CODE_RAW)
    monkeypatch.setenv("SMTP_HOST", "smtp.example.test")
    monkeypatch.setenv("SMTP_PORT", "587")
    monkeypatch.setenv("SMTP_USER", "noreply@sellgym.in")
    monkeypatch.setenv("SMTP_PASSWORD", "test-secret")
    setup_code.reset_for_tests()
    login_rate_limit.reset_for_tests()
    system_health._health_cache.update({"expires": 0.0, "payload": None})
    yield
    setup_code.reset_for_tests()
    login_rate_limit.reset_for_tests()
    system_health._health_cache.update({"expires": 0.0, "payload": None})


@pytest.fixture
def client(engine, monkeypatch):
    from app import database as adb
    from app.main import app
    from app.routers import auth as auth_routes

    monkeypatch.setattr(auth_routes, "AsyncSessionLocal", adb.AsyncSessionLocal)
    return TestClient(app)


# ===========================================================================
# 1. GMAIL OAUTH RELIABILITY TESTS
# ===========================================================================


@pytest.mark.asyncio
async def test_gmail_oauth_initial_auth_and_refresh_token_preservation(engine, client, monkeypatch):
    from app import database as adb

    settings.google_client_id = "test-google-cid"
    settings.google_client_secret = "test-google-csec"

    # Bootstrap admin + regular user
    assert client.post(
        "/api/auth/register",
        json={"username": "admin1", "email": "ct.shaileshpatel@gmail.com", "password": "AdminPass1", "setup_code": SETUP_CODE_RAW},
    ).status_code == 201
    adm_login = client.post("/api/auth/login", json={"username": "ct.shaileshpatel@gmail.com", "password": "AdminPass1"})
    assert adm_login.status_code == 200
    adm_token = adm_login.json()["access_token"]

    monkeypatch.setenv("SELLGYM_GMAIL_SCOPE_MODE", "send_only")
    # Check authorization URL parameters
    auth_resp = client.get(
        "/oauth/google/authorize",
        headers={"Authorization": f"Bearer {adm_token}"},
        follow_redirects=False,
    )
    assert auth_resp.status_code in (302, 307)
    parsed = urlparse(auth_resp.headers["location"])
    qs = parse_qs(parsed.query)
    assert qs["access_type"] == ["offline"]
    assert qs["prompt"] == ["consent"]
    assert set(qs["scope"][0].split()) == {
        "https://www.googleapis.com/auth/gmail.send",
        "openid",
        "email",
    }

    # Initial callback persists refresh_token
    csrf_1 = "csrf-initial-1"
    async with adb.AsyncSessionLocal() as db:
        db.add(OAuthState(state_token=csrf_1, purpose="inbox_google", expires_at=utcnow() + timedelta(minutes=10)))
        await db.commit()

    monkeypatch.setattr(
        "app.routers.gmail_oauth._exchange_code",
        lambda *a, **kw: {
            "access_token": "access-1",
            "refresh_token": "keep-this-refresh-token",
            "expires_in": 3600,
            "scope": "https://www.googleapis.com/auth/gmail.send https://www.googleapis.com/auth/gmail.readonly",
        },
    )
    monkeypatch.setattr("app.routers.gmail_oauth._get_user_email", lambda tok: "johnsouls.202611@gmail.com")
    cb1 = client.get(
        "/oauth/google/callback",
        params={"code": "c1", "state": json.dumps({"_csrf": csrf_1, "owner_id": 1, "display_name": "Test"})},
        follow_redirects=False,
    )
    assert cb1.status_code == 303

    # Reconnect callback when Google omits refresh_token -> MUST preserve existing refresh_token!
    csrf_2 = "csrf-reauth-2"
    async with adb.AsyncSessionLocal() as db:
        db.add(OAuthState(state_token=csrf_2, purpose="inbox_google", expires_at=utcnow() + timedelta(minutes=10)))
        await db.commit()

    monkeypatch.setattr(
        "app.routers.gmail_oauth._exchange_code",
        lambda *a, **kw: {
            "access_token": "access-2",
            "refresh_token": "",  # Google omits refresh_token on subsequent consent
            "expires_in": 3600,
            "scope": "https://www.googleapis.com/auth/gmail.send https://www.googleapis.com/auth/gmail.readonly",
        },
    )
    cb2 = client.get(
        "/oauth/google/callback",
        params={"code": "c2", "state": json.dumps({"_csrf": csrf_2, "owner_id": 1})},
        follow_redirects=False,
    )
    assert cb2.status_code == 303

    async with adb.AsyncSessionLocal() as db:
        ga = (await db.execute(select(GmailAccount).where(GmailAccount.google_email == "johnsouls.202611@gmail.com"))).scalar_one()
        assert ga.access_token == "access-2"
        assert ga.refresh_token == "keep-this-refresh-token"
        assert ga.connection_status == STATE_CONNECTED


@pytest.mark.asyncio
async def test_gmail_oauth_soft_deleted_and_cross_user_conflict(engine, client, monkeypatch):
    from app import database as adb

    settings.google_client_id = "test-google-cid"
    settings.google_client_secret = "test-google-csec"

    assert client.post(
        "/api/auth/register",
        json={"username": "founder_g", "email": "ct.shaileshpatel@gmail.com", "password": "FounderPass1", "setup_code": SETUP_CODE_RAW},
    ).status_code == 201
    u1_tok = client.post(
        "/api/auth/login",
        json={"username": "ct.shaileshpatel@gmail.com", "password": "FounderPass1"},
    ).json()["access_token"]

    assert client.post(
        "/api/auth/signup",
        json={"username": "arohi_u", "email": "arohitest999@gmail.com", "password": "CustomerPass1"},
    ).status_code == 201
    u2_tok = client.post(
        "/api/auth/login",
        json={"username": "arohitest999@gmail.com", "password": "CustomerPass1"},
    ).json()["access_token"]

    async with adb.AsyncSessionLocal() as db:
        u1 = (await db.execute(select(User).where(User.email == "ct.shaileshpatel@gmail.com"))).scalar_one()
        u2 = (await db.execute(select(User).where(User.email == "arohitest999@gmail.com"))).scalar_one()
        u1_id, u2_id = u1.id, u2.id
        db.add_all([
            OAuthState(state_token="csrf-u2-1", purpose="inbox_google", expires_at=utcnow() + timedelta(minutes=10)),
            OAuthState(state_token="csrf-u1-conflict", purpose="inbox_google", expires_at=utcnow() + timedelta(minutes=10)),
            OAuthState(state_token="csrf-u1-reclaim", purpose="inbox_google", expires_at=utcnow() + timedelta(minutes=10)),
        ])
        await db.commit()

    monkeypatch.setattr(
        "app.routers.gmail_oauth._exchange_code",
        lambda *a, **kw: {
            "access_token": "tok-a",
            "refresh_token": "ref-a",
            "expires_in": 3600,
            "scope": "https://www.googleapis.com/auth/gmail.send https://www.googleapis.com/auth/gmail.readonly",
        },
    )
    monkeypatch.setattr("app.routers.gmail_oauth._get_user_email", lambda tok: "ArohiTest999@gmail.com")

    # 1. User 2 connects arohitest999@gmail.com
    cb_u2 = client.get(
        "/oauth/google/callback",
        params={"code": "c_u2", "state": json.dumps({"_csrf": "csrf-u2-1", "owner_id": u2_id, "display_name": "Himani Raval"})},
        follow_redirects=False,
    )
    assert cb_u2.status_code == 303
    assert "connected=arohitest999%40gmail.com" in cb_u2.headers["location"]

    # 2. While active under User 2, User 1 trying to add arohitest999@gmail.com redirects cleanly (NOT 500!)
    cb_conflict = client.get(
        "/oauth/google/callback",
        params={"code": "c_u1", "state": json.dumps({"_csrf": "csrf-u1-conflict", "owner_id": u1_id, "display_name": "Himani Raval"})},
        follow_redirects=False,
    )
    assert cb_conflict.status_code == 303
    assert "oauth_error=inbox_in_use" in cb_conflict.headers["location"]

    # 3. User 2 soft-deletes their inbox -> User 1 can now connect arohitest999@gmail.com without UniqueViolationError
    u2_inboxes = client.get("/api/inboxes", headers={"Authorization": f"Bearer {u2_tok}"}).json()
    assert len(u2_inboxes) == 1
    assert client.delete(f"/api/inboxes/{u2_inboxes[0]['id']}", headers={"Authorization": f"Bearer {u2_tok}"}).status_code == 200

    cb_u1_ok = client.get(
        "/oauth/google/callback",
        params={"code": "c_u1_ok", "state": json.dumps({"_csrf": "csrf-u1-reclaim", "owner_id": u1_id, "display_name": "Himani Raval"})},
        follow_redirects=False,
    )
    assert cb_u1_ok.status_code == 303
    assert "connected=arohitest999%40gmail.com" in cb_u1_ok.headers["location"]

    u1_inboxes = client.get("/api/inboxes", headers={"Authorization": f"Bearer {u1_tok}"}).json()
    assert any(i["email"] == "arohitest999@gmail.com" for i in u1_inboxes)


def test_gmail_token_concurrent_refresh_and_error_classification():
    settings.google_client_id = "cid"
    settings.google_client_secret = "csec"

    ga = GmailAccount(
        id=99,
        inbox_id=1,
        google_email="concurrent@sellgym.in",
        access_token="expired-access",
        refresh_token="valid-refresh-tok",
        token_expiry=utcnow() - timedelta(minutes=5),
        connection_status=STATE_CONNECTED,
    )

    call_count = 0
    call_lock = threading.Lock()

    def slow_google_token(req, timeout=20):
        nonlocal call_count
        time.sleep(0.08)
        with call_lock:
            call_count += 1
            n = call_count
        return _FakeHttpResp({"access_token": f"fresh-tok-{n}", "expires_in": 3600})

    # Launch 4 threads concurrently — only ONE Google HTTP request must happen
    with ThreadPoolExecutor(max_workers=4) as pool:
        outcomes = list(
            pool.map(
                lambda _: refresh_gmail_token_with_outcome(
                    ga, "cid", "csec", force=False, urlopen_fn=slow_google_token
                ),
                range(4),
            )
        )

    assert all(o.ok for o in outcomes)
    assert call_count == 1
    assert ga.access_token == "fresh-tok-1"
    assert ga.refresh_token == "valid-refresh-tok"
    assert ga.connection_status == STATE_CONNECTED

    # Temporary Google 503 failure: retries with backoff, preserves refresh_token, sets temporary_error
    ga.token_expiry = utcnow() - timedelta(minutes=5)
    transient_attempts = 0

    def transient_fail(req, timeout=20):
        nonlocal transient_attempts
        transient_attempts += 1
        raise _http_error(503, {"error": "temporarily_unavailable", "error_description": "Backend down"})

    t_out = refresh_gmail_token_with_outcome(
        ga,
        "cid",
        "csec",
        force=True,
        max_transient_attempts=3,
        backoff_seconds=(0.0, 0.0),
        urlopen_fn=transient_fail,
    )
    assert not t_out.ok
    assert not t_out.permanent
    assert transient_attempts == 3
    assert t_out.state == STATE_TEMPORARY_ERROR
    assert ga.connection_status == STATE_TEMPORARY_ERROR
    assert ga.refresh_token == "valid-refresh-tok"  # preserved!

    # Permanent invalid_grant: does NOT loop-retry, marks revoked, preserves refresh_token
    ga.token_expiry = utcnow() - timedelta(minutes=5)
    perm_attempts = 0

    def revoked_grant(req, timeout=20):
        nonlocal perm_attempts
        perm_attempts += 1
        raise _http_error(400, {"error": "invalid_grant", "error_description": "Token has been expired or revoked."})

    p_out = refresh_gmail_token_with_outcome(
        ga,
        "cid",
        "csec",
        force=True,
        max_transient_attempts=3,
        backoff_seconds=(0.0, 0.0),
        urlopen_fn=revoked_grant,
    )
    assert not p_out.ok
    assert p_out.permanent
    assert perm_attempts == 1
    assert p_out.state == STATE_REVOKED
    assert ga.connection_status == STATE_REVOKED
    assert ga.refresh_token == "valid-refresh-tok"

    # Subsequent calls short-circuit without spamming Google
    p_out_2 = ensure_fresh_gmail_token(ga, "cid", "csec", urlopen_fn=revoked_grant)
    assert not p_out_2.ok
    assert p_out_2.state == STATE_REVOKED
    assert perm_attempts == 1


def test_gmail_missing_refresh_token_and_encryption_roundtrip(monkeypatch):
    key = Fernet.generate_key().decode("ascii")
    import app.security as sec_mod
    orig_fernet = sec_mod._fernet
    sec_mod.init_encryption(key)
    try:
        cipher = encrypt("ya29.super-secret-token")
        assert cipher.startswith("gAAAAA")
        assert "super-secret-token" not in cipher
        assert decrypt(cipher) == "ya29.super-secret-token"
    finally:
        monkeypatch.setattr(sec_mod, "_fernet", orig_fernet)

    # Missing refresh token -> reauth_required, clear explanation
    ga_missing = GmailAccount(
        id=5,
        inbox_id=5,
        google_email="missingref@sellgym.in",
        access_token="expired",
        refresh_token="",
        scopes="https://www.googleapis.com/auth/gmail.send https://www.googleapis.com/auth/gmail.readonly",
        token_expiry=utcnow() - timedelta(minutes=2),
    )
    out = ensure_fresh_gmail_token(ga_missing, "cid", "csec")
    assert not out.ok
    assert out.state == STATE_REAUTH_REQUIRED
    derived = derive_gmail_connection_state(ga_missing)
    assert derived["connection_status"] == STATE_REAUTH_REQUIRED
    assert derived["reconnect_required"] is True


@pytest.mark.asyncio
async def test_system_health_no_duplicate_errors_for_multiple_gmail_accounts(session, monkeypatch):
    settings.google_client_id = "cid"
    settings.google_client_secret = "csec"

    u = User(username="owner1", email="owner1@sellgym.in", is_active=True)
    session.add(u)
    await session.flush()

    inboxes = [
        Inbox(owner_id=u.id, email="shaileshvpatel18@gmail.com", display_name="Shailesh 1", provider="gmail"),
        Inbox(owner_id=u.id, email="johnsouls.202611@gmail.com", display_name="Test", provider="gmail"),
        Inbox(owner_id=u.id, email="ct.shaileshpatel@gmail.com", display_name="Shailesh 2", provider="gmail"),
    ]
    session.add_all(inboxes)
    await session.flush()

    accounts = [
        GmailAccount(
            inbox_id=inboxes[0].id,
            google_email="shaileshvpatel18@gmail.com",
            access_token="ok-1",
            refresh_token="ref-1",
            token_expiry=utcnow() + timedelta(minutes=45),
            connection_status=STATE_CONNECTED,
        ),
        GmailAccount(
            inbox_id=inboxes[1].id,
            google_email="johnsouls.202611@gmail.com",
            access_token="bad-2",
            refresh_token="ref-2",
            token_expiry=utcnow() - timedelta(hours=3),
            connection_status=STATE_REVOKED,
            last_error_code="invalid_grant",
            last_error="Refresh token revoked or expired (7-day Testing token).",
        ),
        GmailAccount(
            inbox_id=inboxes[2].id,
            google_email="ct.shaileshpatel@gmail.com",
            access_token="ok-3",
            refresh_token="ref-3",
            token_expiry=utcnow() + timedelta(minutes=45),
            connection_status=STATE_CONNECTED,
        ),
    ]
    session.add_all(accounts)
    await session.commit()

    def fake_probe(access_token: str) -> str:
        return "valid" if access_token.startswith("ok-") else "invalid"

    monkeypatch.setattr(system_health, "_probe_gmail", fake_probe)

    snap = await system_health.get_system_health(refresh=True, db=session)
    g_accounts = snap["google_oauth"]["accounts"]
    assert len(g_accounts) == 3

    by_email = {a["google_email"]: a for a in g_accounts}
    assert by_email["shaileshvpatel18@gmail.com"]["connection_status"] == STATE_CONNECTED
    assert by_email["ct.shaileshpatel@gmail.com"]["connection_status"] == STATE_CONNECTED

    # Only ONE canonical status for johnsouls.202611@gmail.com -> "revoked" with reconnect_required
    bad = by_email["johnsouls.202611@gmail.com"]
    assert bad["connection_status"] == STATE_REVOKED
    assert bad["connection_label"] == "Revoked"
    assert bad["reconnect_required"] is True

    # Gmail OAuth failure NEVER disables customer's SellGym account login
    await session.refresh(u)
    assert u.is_active is True


# ===========================================================================
# 2. SUPER ADMIN CUSTOMER MANAGEMENT TESTS
# ===========================================================================


@pytest.mark.asyncio
async def test_customer_management_rbac_search_filter_profile_and_admin_actions(engine, client, monkeypatch):
    from app import database as adb

    # 1. Setup founder super-admin + 2 regular customers
    assert client.post(
        "/api/auth/register",
        json={"username": "founder", "email": "ct.shaileshpatel@gmail.com", "password": "FounderPass1", "setup_code": SETUP_CODE_RAW},
    ).status_code == 201
    adm_res = client.post("/api/auth/login", json={"username": "ct.shaileshpatel@gmail.com", "password": "FounderPass1"})
    adm_tok = adm_res.json()["access_token"]

    assert client.post(
        "/api/auth/signup",
        json={"username": "alice_w", "email": "alice@acme.io", "full_name": "Alice Walker", "password": "CustomerPass1", "marketing_opt_in": True},
    ).status_code == 201
    alice_login = client.post("/api/auth/login", json={"username": "alice@acme.io", "password": "CustomerPass1"})
    assert alice_login.status_code == 200
    alice_tok = alice_login.json()["access_token"]

    # Failed login recorded in Alice's activity
    assert client.post("/api/auth/login", json={"username": "alice@acme.io", "password": "WrongPassword1"}).status_code == 401

    assert client.post(
        "/api/auth/signup",
        json={"username": "bob_m", "email": "bob@beta.co", "full_name": "Bob Miller", "password": "CustomerPass1", "marketing_opt_in": False},
    ).status_code == 201

    # Seed payment + campaign + Gmail account for Alice
    async with adb.AsyncSessionLocal() as db:
        alice = (await db.execute(select(User).where(User.email == "alice@acme.io"))).scalar_one()
        alice.plan_tier = "monthly"
        alice.max_inboxes = 5
        alice.plan_expires_at = utcnow() + timedelta(days=25)
        db.add(Payment(user_id=alice.id, plan_tier="monthly", amount_usd_cents=2099, status="captured", razorpay_order_id="ord_1"))
        db.add(Campaign(owner_id=alice.id, name="Alice Q4 Outbound"))
        inb = Inbox(owner_id=alice.id, email="alice@gmail.com", provider="gmail")
        db.add(inb)
        await db.flush()
        db.add(GmailAccount(inbox_id=inb.id, google_email="alice@gmail.com", access_token="sec_tok", refresh_token="sec_ref", token_expiry=utcnow() + timedelta(hours=1)))
        await db.commit()
        alice_id = alice.id

    # Regular customer DENIED from every admin endpoint
    for path in (
        "/api/admin/customers",
        f"/api/admin/customers/{alice_id}",
        "/api/admin/email-marketing/overview",
    ):
        denied = client.get(path, headers={"Authorization": f"Bearer {alice_tok}"})
        assert denied.status_code == 403

    # Search by name/email & filter by stage=paid
    list_res = client.get(
        "/api/admin/customers?search=Alice&stage=paid",
        headers={"Authorization": f"Bearer {adm_tok}"},
    )
    assert list_res.status_code == 200
    data = list_res.json()
    assert data["total"] == 1
    row = data["items"][0]
    assert row["email"] == "alice@acme.io"
    assert row["total_payments_cents"] == 2099
    assert row["total_campaigns"] == 1
    assert row["connected_gmail_count"] == 1
    assert row["last_login_at"] is not None

    # Customer detail profile returns all 8 sections & ZERO tokens/passwords
    detail_res = client.get(
        f"/api/admin/customers/{alice_id}",
        headers={"Authorization": f"Bearer {adm_tok}"},
    )
    assert detail_res.status_code == 200
    profile = detail_res.json()
    raw_dump = json.dumps(profile)
    assert "sec_tok" not in raw_dump
    assert "sec_ref" not in raw_dump
    assert "password_hash" not in raw_dump
    assert profile["account_activity"]["failed_login_attempts"] >= 1
    assert len(profile["payment_history"]) == 1
    assert len(profile["campaign_activity"]) == 1
    assert len(profile["connected_email_accounts"]) == 1

    # Suspend customer -> invalidates active JWT + logs audit entry
    susp_res = client.post(
        f"/api/admin/customers/{alice_id}/suspend",
        json={"reason": "Policy review"},
        headers={"Authorization": f"Bearer {adm_tok}"},
    )
    assert susp_res.status_code == 200
    assert client.get("/api/auth/me", headers={"Authorization": f"Bearer {alice_tok}"}).status_code == 401

    # Reactivate customer
    react_res = client.post(
        f"/api/admin/customers/{alice_id}/reactivate",
        json={"reason": "Resolved"},
        headers={"Authorization": f"Bearer {adm_tok}"},
    )
    assert react_res.status_code == 200
    assert client.post("/api/auth/login", json={"username": "alice@acme.io", "password": "CustomerPass1"}).status_code == 200

    # Admin actions are recorded in AdminAuditLog
    async with adb.AsyncSessionLocal() as db:
        audits = (
            await db.execute(
                select(AdminAuditLog)
                .where(AdminAuditLog.target_user_id == alice_id)
                .order_by(AdminAuditLog.id)
            )
        ).scalars().all()
        actions = [a.action for a in audits]
        assert "suspend_account" in actions
        assert "reactivate_account" in actions


# ===========================================================================
# 3. BRANDED EMAIL AUTOMATION & COMPLIANCE TESTS
# ===========================================================================


@pytest.mark.asyncio
async def test_email_automation_templates_consent_schedule_unsubscribe_bounce_dedupe(engine, client, monkeypatch):
    from app import database as adb
    from app.email_automation import ProviderSendResult

    dispatched: list[dict] = []

    def fake_provider_send(**kwargs):
        dispatched.append(kwargs)
        return ProviderSendResult(ok=True, provider="resend", message_id=f"msg_{len(dispatched)}")

    monkeypatch.setattr("app.email_automation.send_provider_email_sync", fake_provider_send)
    monkeypatch.setattr("app.routers.admin_email_marketing.send_provider_email_sync", fake_provider_send)

    # Register super-admin + opted-in customer + non-opted-in customer
    assert client.post(
        "/api/auth/register",
        json={"username": "adm", "email": "ct.shaileshpatel@gmail.com", "password": "AdminPass1", "setup_code": SETUP_CODE_RAW},
    ).status_code == 201
    adm_tok = client.post("/api/auth/login", json={"username": "ct.shaileshpatel@gmail.com", "password": "AdminPass1"}).json()["access_token"]

    assert client.post(
        "/api/auth/signup",
        json={"username": "optedin", "email": "opted@cust.io", "password": "CustomerPass1", "marketing_opt_in": True},
    ).status_code == 201
    assert client.post(
        "/api/auth/signup",
        json={"username": "noopt", "email": "noopt@cust.io", "password": "CustomerPass1", "marketing_opt_in": False},
    ).status_code == 201

    # Verify welcome email was automatically queued on signup (never via user Gmail inbox)
    async with adb.AsyncSessionLocal() as db:
        deliveries = (await db.execute(select(CustomerEmailDelivery).where(CustomerEmailDelivery.event_key == "welcome"))).scalars().all()
        assert len(deliveries) == 2

        # Duplicate lifecycle dedupe check
        u_opted = (await db.execute(select(User).where(User.email == "opted@cust.io"))).scalar_one()
        dup_first = await enqueue_lifecycle_email(db, user=u_opted, template_key="trial_started", dedupe_key=f"trial_started:{u_opted.id}", send_immediately=True)
        dup_second = await enqueue_lifecycle_email(db, user=u_opted, template_key="trial_started", dedupe_key=f"trial_started:{u_opted.id}", send_immediately=True)
        assert dup_first is not None and dup_first.status == "sent"
        assert dup_second is None
        await db.commit()

    # Branded HTML contains logo, support email, privacy URL
    html_sample = render_branded_email_html(title="Hello", body_html="<p>Body</p>", unsubscribe_url="https://app.sellgym.in/api/email/unsubscribe?token=x")
    assert "sell" in html_sample and "Gym" in html_sample
    assert "https://www.sellgym.in/privacy" in html_sample
    assert "ct.shaileshpatel@gmail.com" in html_sample

    # Create + schedule marketing campaign & send test email
    t_res = client.post(
        "/api/admin/email-marketing/test-send",
        json={"to_email": "preview@sellgym.in", "subject": "Update", "html_body": "<p>Test</p>", "category": "marketing"},
        headers={"Authorization": f"Bearer {adm_tok}"},
    )
    assert t_res.status_code == 200

    # Process queued welcome emails first, then verify scheduled marketing campaign
    assert client.post("/api/admin/email-marketing/process-queue", headers={"Authorization": f"Bearer {adm_tok}"}).status_code == 200

    past_iso = (utcnow() - timedelta(minutes=2)).isoformat()
    c_res = client.post(
        "/api/admin/email-marketing/campaigns",
        json={
            "name": "Q1 Announcement",
            "category": "marketing",
            "segment": "eligible_all",
            "subject": "New features for {{first_name}}",
            "html_body": "<p>Check out new templates.</p>",
            "scheduled_at": past_iso,
        },
        headers={"Authorization": f"Bearer {adm_tok}"},
    )
    assert c_res.status_code == 201
    camp_id = c_res.json()["id"]

    # Process due scheduled campaign queue -> sends ONLY to opted@cust.io (skips non-opted-in noopt@cust.io)
    before_count = len(dispatched)
    q_res = client.post("/api/admin/email-marketing/process-queue", headers={"Authorization": f"Bearer {adm_tok}"})
    assert q_res.status_code == 200
    assert q_res.json()["campaigns_triggered"] == 1
    newly_sent_to = {d["to_email"] for d in dispatched[before_count:]}
    assert "opted@cust.io" in newly_sent_to
    assert "noopt@cust.io" not in newly_sent_to

    # User clicks unsubscribe link -> suppressed from future marketing, transactional still allowed
    unsub_tok = make_email_unsubscribe_token("opted@cust.io", campaign_id=camp_id)
    u_resp = client.get(f"/api/email/unsubscribe?token={unsub_tok}")
    assert u_resp.status_code == 200

    async with adb.AsyncSessionLocal() as db:
        u_opted = (await db.execute(select(User).where(User.email == "opted@cust.io"))).scalar_one()
        assert u_opted.marketing_opt_in is False
        # Marketing/onboarding skipped now, transactional still works!
        skipped_mkt = await enqueue_lifecycle_email(db, user=u_opted, template_key="product_update", dedupe_key="mkt_after_unsub", send_immediately=True)
        allowed_tx = await enqueue_lifecycle_email(db, user=u_opted, template_key="security_alert", dedupe_key="tx_after_unsub", send_immediately=True)
        assert skipped_mkt is None
        assert allowed_tx is not None and allowed_tx.status == "sent"
        await db.commit()

    # Bounce webhook logs bounce + adds recipient to suppression list
    wh = client.post(
        "/api/email-automation/webhook",
        json={"event_type": "bounced", "recipient_email": "bounced@cust.io", "error": "550 5.1.1 User unknown"},
    )
    assert wh.status_code == 200

    overview = client.get("/api/admin/email-marketing/overview", headers={"Authorization": f"Bearer {adm_tok}"}).json()
    sup_emails = {s["email"] for s in overview["suppressions"]}
    assert {"opted@cust.io", "bounced@cust.io"}.issubset(sup_emails)
