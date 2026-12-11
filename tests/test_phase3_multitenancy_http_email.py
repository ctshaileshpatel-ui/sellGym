"""Tests for Phase 3: SaaS multi-tenant isolation, self-signup, and HTTP Email API."""
from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient

from app import login_rate_limit, setup_code
from app.models import HttpEmailAccount
from app.sender import SendFailure, SendResult, send_email
from app.settings_manager import settings

SETUP_CODE_RAW = "TEST-CODE-1234"


@pytest.fixture(autouse=True)
def _reset_auth(monkeypatch):
    monkeypatch.setenv(setup_code.ENV_VAR, SETUP_CODE_RAW)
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
    monkeypatch.setattr(settings, "test_mode", False)
    return TestClient(app)


def test_signup_requires_admin_setup_then_isolates_tenants(client):
    # 1. Signup disabled before first admin exists
    assert client.get("/api/auth/signup-status").json() == {"signup_enabled": False}
    pre = client.post(
        "/api/auth/signup",
        json={"username": "tenant1", "email": "t1@example.com", "password": "Password1"},
    )
    assert pre.status_code == 403

    # 2. First admin setup succeeds using setup code
    adm = client.post(
        "/api/auth/register",
        json={
            "username": "admin1",
            "email": "admin@example.com",
            "password": "Password1",
            "setup_code": SETUP_CODE_RAW,
        },
    )
    assert adm.status_code == 201
    adm_tok = client.post(
        "/api/auth/login",
        json={"username": "admin1", "password": "Password1"},
    ).json()["access_token"]
    adm_hdr = {"Authorization": f"Bearer {adm_tok}"}

    # 3. Public signup is now enabled
    assert client.get("/api/auth/signup-status").json() == {"signup_enabled": True}

    s1 = client.post(
        "/api/auth/signup",
        json={"username": "tenant1", "email": "t1@example.com", "password": "Password1"},
    )
    assert s1.status_code == 201
    t1_hdr = {"Authorization": f"Bearer {s1.json()['access_token']}"}

    s2 = client.post(
        "/api/auth/signup",
        json={"username": "tenant2", "email": "t2@example.com", "password": "Password1"},
    )
    assert s2.status_code == 201
    t2_hdr = {"Authorization": f"Bearer {s2.json()['access_token']}"}

    # 4. Tenant 1 creates an HTTP API inbox + campaign + lead
    inb = client.post(
        "/api/inboxes",
        headers=t1_hdr,
        json={"email": "sales@t1.example.com", "display_name": "T1 Sales", "provider": "http_api"},
    )
    assert inb.status_code == 200, inb.text
    inb_id = inb.json()["id"]

    put_cred = client.put(
        f"/api/http-email/inboxes/{inb_id}",
        headers=t1_hdr,
        json={"provider_type": "resend", "api_key": "re_secret_test_key"},
    )
    assert put_cred.status_code == 200
    assert put_cred.json()["has_api_key"] is True
    assert "re_secret_test_key" not in put_cred.text

    camp = client.post(
        "/api/campaigns",
        headers=t1_hdr,
        json={"name": "T1 Campaign", "inbox_ids": [inb_id]},
    )
    assert camp.status_code == 200
    camp_id = camp.json()["id"]

    lead_res = client.post(
        f"/api/campaigns/{camp_id}/leads",
        headers=t1_hdr,
        json=[{"email": "prospect@target.com", "name": "Prospect"}],
    )
    assert lead_res.status_code == 200

    # 5. Tenant 2 and Admin cannot see or access Tenant 1's isolated resources
    assert client.get("/api/inboxes", headers=t2_hdr).json() == []
    assert client.get("/api/campaigns", headers=t2_hdr).json() == []
    assert client.get("/api/leads", headers=t2_hdr).json() == []
    assert client.get(f"/api/campaigns/{camp_id}", headers=t2_hdr).status_code == 404
    assert client.get(f"/api/http-email/inboxes/{inb_id}", headers=t2_hdr).status_code == 404
    assert client.get(f"/api/campaigns/{camp_id}", headers=adm_hdr).status_code == 404

    # Tenant 2 also cannot attach Tenant 1's inbox to a campaign
    bad_camp = client.post(
        "/api/campaigns",
        headers=t2_hdr,
        json={"name": "Steal Inbox", "inbox_ids": [inb_id]},
    )
    assert bad_camp.status_code == 404


def test_http_email_send_resend_and_auth_failure(monkeypatch):
    monkeypatch.setattr(settings, "test_mode", False)
    acct = HttpEmailAccount(inbox_id=1, provider_type="resend", api_key="re_valid_123")

    ok_resp = MagicMock(status_code=200, text='{"id": "msg_1"}')
    with patch("httpx.Client.post", return_value=ok_resp) as mock_post:
        res = send_email(
            to_email="lead@acme.com",
            subject="Hi",
            body="Hello",
            from_email="founder@sellgym.com",
            from_name="Founder",
            provider="http_api",
            http_email_account=acct,
        )
    assert isinstance(res, SendResult)
    assert res.message_id
    assert mock_post.called

    err_resp = MagicMock(status_code=401, text="Invalid API key")
    with patch("httpx.Client.post", return_value=err_resp):
        fail = send_email(
            to_email="lead@acme.com",
            subject="Hi",
            body="Hello",
            from_email="founder@sellgym.com",
            provider="http_api",
            http_email_account=acct,
        )
    assert isinstance(fail, SendFailure)
    assert fail.error_type == "auth_failed"
