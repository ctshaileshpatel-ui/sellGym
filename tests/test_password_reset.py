"""Comprehensive tests for SellGym Forgot Password & Account Recovery."""
from __future__ import annotations

import hashlib
import logging
import re
from datetime import timedelta
from urllib.parse import parse_qs, urlparse

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app import login_rate_limit, setup_code
from app.auth import hash_password, verify_password
from app.log_redaction import TokenRedactionFilter
from app.models import PasswordResetToken, User
from app.settings_manager import settings
from app.time import utcnow

SETUP_CODE_RAW = "TEST-CODE-1234"


@pytest.fixture(autouse=True)
def _reset_rate_limiters_and_smtp(monkeypatch):
    monkeypatch.setenv(setup_code.ENV_VAR, SETUP_CODE_RAW)
    monkeypatch.setenv("SMTP_HOST", "smtp.example.test")
    monkeypatch.setenv("SMTP_PORT", "587")
    monkeypatch.setenv("SMTP_USER", "noreply@sellgym.in")
    monkeypatch.setenv("SMTP_PASSWORD", "test-smtp-secret")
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


def _extract_reset_token(email_payload: dict) -> tuple[str, str]:
    match = re.search(r"https?://[^\s\"<>]+/reset-password\?token=([A-Za-z0-9_\-]+)", email_payload["text_body"])
    assert match is not None, f"Reset URL not found in text_body: {email_payload['text_body']}"
    url = match.group(0)
    token = parse_qs(urlparse(url).query)["token"][0]
    return url, token


def test_forgot_and_reset_spa_pages_have_no_referrer_and_no_store(client: TestClient):
    for route in ("/forgot-password", "/reset-password", "/reset-password?token=dummy-token-value-123456"):
        resp = client.get(route)
        assert resp.status_code == 200
        assert resp.headers.get("referrer-policy") == "no-referrer"
        assert resp.headers.get("cache-control") == "no-store"


def test_forgot_password_fails_explicitly_when_smtp_unconfigured(client: TestClient, monkeypatch, sent_emails):
    _register_and_login(client)
    for var in (
        "AUTH_SMTP_USER",
        "AUTH_SMTP_PASSWORD",
        "BILLING_SMTP_USER",
        "BILLING_SMTP_PASSWORD",
        "SMTP_USER",
        "SMTP_PASSWORD",
    ):
        monkeypatch.delenv(var, raising=False)

    res = client.post("/api/auth/forgot-password", json={"email": "founder@sellgym.in"})
    assert res.status_code == 503
    assert "unavailable" in res.json()["detail"].lower()
    assert sent_emails == []


def test_forgot_password_generic_response_no_enumeration_and_trusted_base_url(
    client: TestClient, monkeypatch, sent_emails
):
    _register_and_login(client, email="Alice@SellGym.in")
    monkeypatch.setattr(settings, "base_url", "https://app.sellgym.in")

    res_known = client.post(
        "/api/auth/forgot-password",
        json={"email": "  ALICE@sellgym.in  "},
        headers={"Host": "evil.attacker.com", "X-Forwarded-Host": "phish.attacker.com"},
    )
    res_unknown = client.post(
        "/api/auth/forgot-password",
        json={"email": "nobody@unknown.example"},
    )

    assert res_known.status_code == 200
    assert res_unknown.status_code == 200
    assert res_known.json() == res_unknown.json()
    assert "If an account exists with this email address" in res_known.json()["detail"]

    # Only 1 email dispatched (for existing account), using trusted base_url
    assert len(sent_emails) == 1
    assert sent_emails[0]["to_email"] == "alice@sellgym.in"
    reset_url, raw_token = _extract_reset_token(sent_emails[0])
    assert reset_url.startswith("https://app.sellgym.in/reset-password?token=")
    assert "evil.attacker.com" not in reset_url
    assert "phish.attacker.com" not in reset_url
    assert len(raw_token) >= 32


@pytest.mark.asyncio
async def test_only_hashed_token_stored_and_prior_tokens_invalidated(engine, client: TestClient, sent_emails):
    _register_and_login(client, email="hashcheck@sellgym.in")
    from app import database as adb

    res1 = client.post("/api/auth/forgot-password", json={"email": "hashcheck@sellgym.in"})
    assert res1.status_code == 200
    _, token1 = _extract_reset_token(sent_emails[0])

    res2 = client.post("/api/auth/forgot-password", json={"email": "hashcheck@sellgym.in"})
    assert res2.status_code == 200
    _, token2 = _extract_reset_token(sent_emails[1])
    assert token1 != token2

    hash1 = hashlib.sha256(token1.encode("utf-8")).hexdigest()
    hash2 = hashlib.sha256(token2.encode("utf-8")).hexdigest()

    async with adb.AsyncSessionLocal() as db:
        rows = (await db.execute(select(PasswordResetToken).order_by(PasswordResetToken.id))).scalars().all()
        assert len(rows) == 2
        assert rows[0].token_hash == hash1
        assert rows[0].token_hash != token1
        assert rows[0].used_at is not None  # invalidated by second request
        assert rows[1].token_hash == hash2
        assert rows[1].used_at is None

    # Submitting the superseded token1 must fail
    fail = client.post(
        "/api/auth/reset-password",
        json={"token": token1, "new_password": "NewPassword1", "confirm_password": "NewPassword1"},
    )
    assert fail.status_code == 400
    assert "already been used" in fail.json()["detail"].lower()


def test_full_reset_lifecycle_invalidates_old_sessions_and_blocks_reuse(
    client: TestClient, sent_emails
):
    session_a = _register_and_login(client, username="usera", email="usera@sellgym.in", password="OldPassword1")
    session_b = _register_and_login(
        client, username="userb", email="userb@sellgym.in", password="OtherPassword1", is_first=False
    )

    # Confirm pre-reset tokens work for both users
    assert client.get("/api/auth/me", headers={"Authorization": f"Bearer {session_a['access_token']}"}).status_code == 200
    assert client.get("/api/auth/me", headers={"Authorization": f"Bearer {session_b['access_token']}"}).status_code == 200

    res = client.post("/api/auth/forgot-password", json={"email": "usera@sellgym.in"})
    assert res.status_code == 200
    _, raw_token = _extract_reset_token(sent_emails[-1])

    # Reset password
    reset_res = client.post(
        "/api/auth/reset-password",
        json={
            "token": raw_token,
            "new_password": "BrandNewPassword9",
            "confirm_password": "BrandNewPassword9",
        },
    )
    assert reset_res.status_code == 200, reset_res.text

    # Confirmation email sent
    assert any(m["to_email"] == "usera@sellgym.in" and "changed" in m["subject"].lower() for m in sent_emails)

    # Reusing the same token must fail
    reuse_res = client.post(
        "/api/auth/reset-password",
        json={
            "token": raw_token,
            "new_password": "AnotherPassword9",
            "confirm_password": "AnotherPassword9",
        },
    )
    assert reuse_res.status_code == 400
    assert "already been used" in reuse_res.json()["detail"].lower()

    # Old access token and old refresh token for user A are invalidated
    old_me = client.get("/api/auth/me", headers={"Authorization": f"Bearer {session_a['access_token']}"})
    assert old_me.status_code == 401
    client.cookies.set("refresh_token", session_a["cookies"]["refresh_token"], path="/api/auth")
    old_refresh = client.post("/api/auth/refresh")
    assert old_refresh.status_code == 401
    client.cookies.clear()

    # Multi-tenant isolation: User B's active session stays unaffected
    b_me = client.get("/api/auth/me", headers={"Authorization": f"Bearer {session_b['access_token']}"})
    assert b_me.status_code == 200
    assert b_me.json()["email"] == "userb@sellgym.in"

    # Old password rejected, new password succeeds
    old_login = client.post("/api/auth/login", json={"username": "usera@sellgym.in", "password": "OldPassword1"})
    assert old_login.status_code == 401

    new_login = client.post("/api/auth/login", json={"username": "usera@sellgym.in", "password": "BrandNewPassword9"})
    assert new_login.status_code == 200
    new_token = new_login.json()["access_token"]
    new_me = client.get("/api/auth/me", headers={"Authorization": f"Bearer {new_token}"})
    assert new_me.status_code == 200
    assert new_me.json()["email"] == "usera@sellgym.in"


@pytest.mark.asyncio
async def test_expired_and_invalid_and_weak_and_mismatch_tokens_rejected(engine, client: TestClient, sent_emails):
    _register_and_login(client, email="edge@sellgym.in")
    from app import database as adb

    # Invalid token
    r_invalid = client.post(
        "/api/auth/reset-password",
        json={
            "token": "nonexistent-token-value-1234567890",
            "new_password": "ValidPassword1",
            "confirm_password": "ValidPassword1",
        },
    )
    assert r_invalid.status_code == 400

    # Weak password
    r_weak = client.post(
        "/api/auth/reset-password",
        json={"token": "nonexistent-token-value-1234567890", "new_password": "weak"},
    )
    assert r_weak.status_code == 422

    # Password mismatch
    r_mismatch = client.post(
        "/api/auth/reset-password",
        json={
            "token": "nonexistent-token-value-1234567890",
            "new_password": "ValidPassword1",
            "confirm_password": "DifferentPassword1",
        },
    )
    assert r_mismatch.status_code == 400
    assert "do not match" in r_mismatch.json()["detail"].lower()

    # Expired token
    raw_expired = "expired_test_token_value_1234567890abcdef"
    async with adb.AsyncSessionLocal() as db:
        user = (await db.execute(select(User).where(User.email == "edge@sellgym.in"))).scalar_one()
        db.add(
            PasswordResetToken(
                user_id=user.id,
                token_hash=hashlib.sha256(raw_expired.encode("utf-8")).hexdigest(),
                expires_at=utcnow() - timedelta(minutes=1),
                created_at=utcnow() - timedelta(minutes=21),
            )
        )
        await db.commit()

    r_exp = client.post(
        "/api/auth/reset-password",
        json={
            "token": raw_expired,
            "new_password": "ValidPassword1",
            "confirm_password": "ValidPassword1",
        },
    )
    assert r_exp.status_code == 400
    assert "expired" in r_exp.json()["detail"].lower()


def test_rate_limiting_forgot_and_reset_password(client: TestClient, monkeypatch, sent_emails):
    _register_and_login(client, email="ratelimit@sellgym.in")
    monkeypatch.setenv("QUICKLY_FORGOT_MAX_PER_EMAIL", "2")
    monkeypatch.setenv("QUICKLY_LOGIN_MAX_FAILURES_PER_IP", "3")

    for _ in range(2):
        ok = client.post("/api/auth/forgot-password", json={"email": "ratelimit@sellgym.in"})
        assert ok.status_code == 200

    throttled = client.post("/api/auth/forgot-password", json={"email": "ratelimit@sellgym.in"})
    assert throttled.status_code == 429
    assert int(throttled.headers["retry-after"]) >= 1

    # Excessive invalid token guesses on /reset-password
    for _ in range(3):
        bad = client.post(
            "/api/auth/reset-password",
            json={"token": "bad-token-guess-1234567890", "new_password": "ValidPassword1"},
        )
        assert bad.status_code == 400

    blocked = client.post(
        "/api/auth/reset-password",
        json={"token": "bad-token-guess-1234567890", "new_password": "ValidPassword1"},
    )
    assert blocked.status_code == 429
    assert int(blocked.headers["retry-after"]) >= 1


@pytest.mark.asyncio
async def test_google_sso_user_can_set_password_via_reset(engine, client: TestClient, sent_emails):
    from app import database as adb

    async with adb.AsyncSessionLocal() as db:
        user = User(
            username="ssofounder",
            email="sso@sellgym.in",
            password_hash=None,
            oauth_provider="google",
            oauth_sub="sub-123",
            role="admin",
            is_admin=True,
            is_active=True,
        )
        db.add(user)
        await db.commit()

    res = client.post("/api/auth/forgot-password", json={"email": "sso@sellgym.in"})
    assert res.status_code == 200
    _, raw_token = _extract_reset_token(sent_emails[-1])

    reset_res = client.post(
        "/api/auth/reset-password",
        json={"token": raw_token, "new_password": "SsoRecovered1", "confirm_password": "SsoRecovered1"},
    )
    assert reset_res.status_code == 200

    login_res = client.post("/api/auth/login", json={"username": "sso@sellgym.in", "password": "SsoRecovered1"})
    assert login_res.status_code == 200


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
