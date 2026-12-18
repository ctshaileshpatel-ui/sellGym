"""Tests for SellGym 6-digit OTP Forgot Password, Update Password, & SMTP_PASS/SMTP_SECURE config."""
from __future__ import annotations

import hashlib
import logging
import re
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app import login_rate_limit, setup_code
from app.log_redaction import TokenRedactionFilter
from app.models import PasswordResetToken, User
from app.time import utcnow
from app.transactional_email import smtp_transport_settings

SETUP_CODE_RAW = "TEST-CODE-1234"


@pytest.fixture(autouse=True)
def _reset_rate_limiters_and_smtp(monkeypatch):
    monkeypatch.setenv(setup_code.ENV_VAR, SETUP_CODE_RAW)
    monkeypatch.setenv("SMTP_HOST", "smtp.gmail.com")
    monkeypatch.setenv("SMTP_PORT", "465")
    monkeypatch.setenv("SMTP_SECURE", "true")
    monkeypatch.setenv("SMTP_USER", "shaileshvpatel18@gmail.com")
    monkeypatch.setenv("SMTP_PASS", "test-app-pass")
    monkeypatch.setenv("SMTP_FROM_NAME", "SellGym")
    setup_code.reset_for_tests()
    login_rate_limit.reset_for_tests()
    yield
    setup_code.reset_for_tests()
    login_rate_limit.reset_for_tests()


@pytest.fixture
def client(engine, monkeypatch):
    from app import database as adb
    from app.main import app
    from app.routers import auth as auth_routes

    monkeypatch.setattr(auth_routes, "AsyncSessionLocal", adb.AsyncSessionLocal)
    return TestClient(app)


@pytest.fixture
def sent_emails(monkeypatch):
    captured: list[dict] = []

    def _fake_smtp_send(**kwargs):
        captured.append(kwargs)
        return True

    monkeypatch.setattr("app.transactional_email.send_smtp_html_email_sync", _fake_smtp_send)
    return captured


def _register_and_login(
    client: TestClient,
    *,
    username: str = "founder",
    email: str = "founder@sellgym.in",
    password: str = "StrongPass1",
    is_first: bool = True,
) -> dict:
    if is_first:
        r = client.post(
            "/api/auth/register",
            json={
                "username": username,
                "email": email,
                "password": password,
                "setup_code": SETUP_CODE_RAW,
            },
        )
        assert r.status_code == 201, r.text
        login_res = client.post("/api/auth/login", json={"username": email, "password": password})
        assert login_res.status_code == 200, login_res.text
        return {
            "access_token": login_res.json()["access_token"],
            "cookies": dict(login_res.cookies),
        }

    r = client.post(
        "/api/auth/signup",
        json={"username": username, "email": email, "password": password},
    )
    assert r.status_code == 201, r.text
    return {
        "access_token": r.json()["access_token"],
        "cookies": dict(r.cookies),
    }


def _extract_otp(email_payload: dict) -> str:
    match = re.search(r"OTP Code:\s*(\d{6})", email_payload["text_body"])
    assert match is not None, f"6-digit OTP not found in text_body: {email_payload['text_body']}"
    return match.group(1)


def test_smtp_env_aliases_support_smtp_pass_secure_and_from_name(monkeypatch):
    monkeypatch.delenv("SMTP_PASSWORD", raising=False)
    monkeypatch.setenv("SMTP_HOST", "smtp.gmail.com")
    monkeypatch.setenv("SMTP_PORT", "465")
    monkeypatch.setenv("SMTP_SECURE", "true")
    monkeypatch.setenv("SMTP_USER", "shaileshvpatel18@gmail.com")
    monkeypatch.setenv("SMTP_PASS", "app-pass-xyz")
    monkeypatch.setenv("SMTP_FROM_NAME", "SellGym")

    cfg = smtp_transport_settings(prefer_auth=True)
    assert cfg["host"] == "smtp.gmail.com"
    assert cfg["port"] == 465
    assert cfg["use_ssl"] is True
    assert cfg["user"] == "shaileshvpatel18@gmail.com"
    assert cfg["password"] == "app-pass-xyz"
    assert cfg["from_name"] == "SellGym"


def test_forgot_and_reset_spa_pages_have_no_referrer_and_no_store(client: TestClient):
    for route in ("/forgot-password", "/reset-password"):
        resp = client.get(route)
        assert resp.status_code == 200
        assert resp.headers.get("referrer-policy") == "no-referrer"
        assert resp.headers.get("cache-control") == "no-store"


def test_forgot_password_fails_explicitly_when_smtp_unconfigured(client: TestClient, monkeypatch, sent_emails):
    _register_and_login(client)
    for var in (
        "AUTH_SMTP_USER",
        "AUTH_SMTP_PASSWORD",
        "AUTH_SMTP_PASS",
        "BILLING_SMTP_USER",
        "BILLING_SMTP_PASSWORD",
        "BILLING_SMTP_PASS",
        "SMTP_USER",
        "SMTP_PASSWORD",
        "SMTP_PASS",
    ):
        monkeypatch.delenv(var, raising=False)

    res = client.post("/api/auth/forgot-password", json={"email": "founder@sellgym.in"})
    assert res.status_code == 503
    assert sent_emails == []


def test_forgot_password_surfaces_503_when_transport_fails(client: TestClient, monkeypatch):
    _register_and_login(client, email="failmail@sellgym.in")
    monkeypatch.setattr("app.transactional_email.send_smtp_html_email_sync", lambda **kwargs: False)

    res = client.post("/api/auth/forgot-password", json={"email": "failmail@sellgym.in"})
    assert res.status_code == 503
    assert "unable to send" in res.json()["detail"].lower()


def test_forgot_password_otp_no_enumeration_and_verify_flow(client: TestClient, sent_emails):
    _register_and_login(client, email="Alice@SellGym.in")

    res_known = client.post("/api/auth/forgot-password", json={"email": "  ALICE@sellgym.in  "})
    res_unknown = client.post("/api/auth/forgot-password", json={"email": "nobody@unknown.example"})

    assert res_known.status_code == 200
    assert res_unknown.status_code == 200
    assert res_known.json() == res_unknown.json()
    assert "If an account exists with this email address" in res_known.json()["detail"]

    assert len(sent_emails) == 1
    assert sent_emails[0]["to_email"] == "alice@sellgym.in"
    otp = _extract_otp(sent_emails[0])

    # Wrong OTP fails verification; correct OTP passes before showing password fields
    bad_verify = client.post("/api/auth/verify-reset-otp", json={"email": "alice@sellgym.in", "otp": "000000"})
    if otp == "000000":
        bad_verify = client.post("/api/auth/verify-reset-otp", json={"email": "alice@sellgym.in", "otp": "111111"})
    assert bad_verify.status_code == 400

    ok_verify = client.post("/api/auth/verify-reset-otp", json={"email": "alice@sellgym.in", "otp": otp})
    assert ok_verify.status_code == 200
    assert ok_verify.json()["verified"] is True


@pytest.mark.asyncio
async def test_only_hashed_otp_stored_and_prior_otps_invalidated(engine, client: TestClient, sent_emails):
    _register_and_login(client, email="hashcheck@sellgym.in")
    from app import database as adb

    assert client.post("/api/auth/forgot-password", json={"email": "hashcheck@sellgym.in"}).status_code == 200
    otp1 = _extract_otp(sent_emails[0])

    assert client.post("/api/auth/forgot-password", json={"email": "hashcheck@sellgym.in"}).status_code == 200
    otp2 = _extract_otp(sent_emails[1])

    async with adb.AsyncSessionLocal() as db:
        rows = (await db.execute(select(PasswordResetToken).order_by(PasswordResetToken.id))).scalars().all()
        assert len(rows) == 2
        assert rows[0].token_hash != otp1
        assert len(rows[0].token_hash) == 64
        assert rows[0].used_at is not None  # invalidated when OTP2 issued
        assert rows[1].token_hash != otp2
        assert rows[1].used_at is None

    # First OTP must no longer verify once superseded
    if otp1 != otp2:
        fail_v = client.post("/api/auth/verify-reset-otp", json={"email": "hashcheck@sellgym.in", "otp": otp1})
        assert fail_v.status_code == 400


def test_full_otp_reset_lifecycle_invalidates_old_sessions_and_blocks_reuse(client: TestClient, sent_emails):
    session_a = _register_and_login(client, username="usera", email="usera@sellgym.in", password="OldPassword1")
    session_b = _register_and_login(
        client, username="userb", email="userb@sellgym.in", password="OtherPassword1", is_first=False
    )

    assert client.post("/api/auth/forgot-password", json={"email": "usera@sellgym.in"}).status_code == 200
    otp = _extract_otp(sent_emails[-1])

    assert client.post("/api/auth/verify-reset-otp", json={"email": "usera@sellgym.in", "otp": otp}).status_code == 200

    reset_res = client.post(
        "/api/auth/reset-password",
        json={
            "email": "usera@sellgym.in",
            "otp": otp,
            "new_password": "BrandNewPassword9",
            "confirm_password": "BrandNewPassword9",
        },
    )
    assert reset_res.status_code == 200, reset_res.text
    assert any(m["to_email"] == "usera@sellgym.in" and "changed" in m["subject"].lower() for m in sent_emails)

    # Reusing the same OTP must fail
    reuse_res = client.post(
        "/api/auth/reset-password",
        json={
            "email": "usera@sellgym.in",
            "otp": otp,
            "new_password": "AnotherPassword9",
            "confirm_password": "AnotherPassword9",
        },
    )
    assert reuse_res.status_code == 400

    # User A's prior JWT and refresh cookie are invalidated; User B stays unaffected
    assert client.get("/api/auth/me", headers={"Authorization": f"Bearer {session_a['access_token']}"}).status_code == 401
    client.cookies.set("refresh_token", session_a["cookies"]["refresh_token"], path="/api/auth")
    assert client.post("/api/auth/refresh").status_code == 401
    client.cookies.clear()

    b_me = client.get("/api/auth/me", headers={"Authorization": f"Bearer {session_b['access_token']}"})
    assert b_me.status_code == 200

    assert client.post("/api/auth/login", json={"username": "usera@sellgym.in", "password": "OldPassword1"}).status_code == 401
    new_login = client.post("/api/auth/login", json={"username": "usera@sellgym.in", "password": "BrandNewPassword9"})
    assert new_login.status_code == 200


def test_otp_brute_force_invalidates_after_5_wrong_attempts(client: TestClient, monkeypatch, sent_emails):
    _register_and_login(client, email="lockotp@sellgym.in")
    monkeypatch.setenv("QUICKLY_LOGIN_MAX_FAILURES_PER_IP", "50")

    assert client.post("/api/auth/forgot-password", json={"email": "lockotp@sellgym.in"}).status_code == 200
    real_otp = _extract_otp(sent_emails[-1])
    wrong_otp = "000000" if real_otp != "000000" else "999999"

    for i in range(5):
        resp = client.post("/api/auth/verify-reset-otp", json={"email": "lockotp@sellgym.in", "otp": wrong_otp})
        assert resp.status_code == 400

    # After 5 failed attempts, even the real OTP is permanently invalidated
    too_late = client.post("/api/auth/verify-reset-otp", json={"email": "lockotp@sellgym.in", "otp": real_otp})
    assert too_late.status_code == 400


def test_authenticated_update_password_with_otp(client: TestClient, sent_emails):
    sess = _register_and_login(client, email="updatepw@sellgym.in", password="InitialPassword1")
    old_tok = sess["access_token"]

    send_res = client.post("/api/auth/change-password/send-otp", headers={"Authorization": f"Bearer {old_tok}"})
    assert send_res.status_code == 200, send_res.text
    otp = _extract_otp(sent_emails[-1])

    verify_res = client.post(
        "/api/auth/change-password/verify-otp",
        json={"otp": otp},
        headers={"Authorization": f"Bearer {old_tok}"},
    )
    assert verify_res.status_code == 200

    upd_res = client.put(
        "/api/auth/change-password",
        json={"otp": otp, "new_password": "UpdatedPassword9", "confirm_password": "UpdatedPassword9"},
        headers={"Authorization": f"Bearer {old_tok}"},
    )
    assert upd_res.status_code == 200, upd_res.text

    # Prior JWT is invalidated while newly updated password logs in cleanly
    assert client.get("/api/auth/me", headers={"Authorization": f"Bearer {old_tok}"}).status_code == 401
    assert client.post("/api/auth/login", json={"username": "updatepw@sellgym.in", "password": "UpdatedPassword9"}).status_code == 200


@pytest.mark.asyncio
async def test_legacy_admin_reset_token_still_works(engine, client: TestClient, sent_emails):
    _register_and_login(client, email="legacy@sellgym.in")
    from app import database as adb

    raw_tok = "legacy_admin_reset_token_1234567890"
    async with adb.AsyncSessionLocal() as db:
        u = (await db.execute(select(User).where(User.email == "legacy@sellgym.in"))).scalar_one()
        db.add(
            PasswordResetToken(
                user_id=u.id,
                token_hash=hashlib.sha256(raw_tok.encode("utf-8")).hexdigest(),
                purpose="forgot_password",
                expires_at=utcnow() + timedelta(minutes=15),
                created_at=utcnow(),
            )
        )
        await db.commit()

    res = client.post(
        "/api/auth/reset-password",
        json={"token": raw_tok, "new_password": "LegacyRecovered1", "confirm_password": "LegacyRecovered1"},
    )
    assert res.status_code == 200
    assert client.post("/api/auth/login", json={"username": "legacy@sellgym.in", "password": "LegacyRecovered1"}).status_code == 200


def test_access_log_redaction_covers_reset_token():
    f = TokenRedactionFilter()
    rec = logging.LogRecord(
        name="uvicorn.access",
        level=logging.INFO,
        pathname="",
        lineno=0,
        msg='%s - "%s %s HTTP/%s" %d',
        args=("127.0.0.1:1234", "GET", "/reset-password?token=supersecretvalue123", "1.1", 200),
        exc_info=None,
    )
    assert f.filter(rec) is True
    assert "supersecretvalue123" not in rec.args[2]
    assert "token=REDACTED" in rec.args[2]
