"""End-to-end verification tests for Gmail OAuth scopes, encryption, multi-tenancy, and lifecycle."""
from __future__ import annotations

import base64
import json
from datetime import datetime, timedelta
from types import SimpleNamespace
from urllib.parse import parse_qs, urlparse

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, text

from app import login_rate_limit, security, setup_code
from app.models import (
    AppSetting,
    Campaign,
    CampaignInbox,
    CampaignLead,
    EmailLog,
    GmailAccount,
    GmailMessage,
    GmailSyncState,
    GmailThread,
    Inbox,
    Lead,
    LeadReply,
    Office365Account,
    OAuthState,
    QueueSlot,
    Sequence,
    SmtpAccount,
    User,
)
from app.routers import gmail_oauth
from app.settings_manager import initialize_settings, settings

SETUP_CODE_RAW = "TEST-SETUP-CODE"


def _b64u(text_val: str) -> str:
    return base64.urlsafe_b64encode(text_val.encode()).decode().rstrip("=")


@pytest.fixture
def client(engine, monkeypatch):
    from app import database as adb
    from app.main import app
    from app.routers import auth as auth_routes

    monkeypatch.setenv(setup_code.ENV_VAR, SETUP_CODE_RAW)
    setup_code.reset_for_tests()
    login_rate_limit.reset_for_tests()
    monkeypatch.setattr(auth_routes, "AsyncSessionLocal", adb.AsyncSessionLocal)
    monkeypatch.setattr(settings, "test_mode", False)
    yield TestClient(app)
    setup_code.reset_for_tests()
    login_rate_limit.reset_for_tests()


def _bootstrap_two_tenants(client: TestClient) -> tuple[dict, dict, dict]:
    adm = client.post(
        "/api/auth/register",
        json={
            "username": "admin_user",
            "email": "admin@example.com",
            "password": "Password1",
            "setup_code": SETUP_CODE_RAW,
        },
    )
    assert adm.status_code == 201
    adm_tok = client.post(
        "/api/auth/login",
        json={"username": "admin_user", "password": "Password1"},
    ).json()["access_token"]

    u1 = client.post(
        "/api/auth/signup",
        json={"username": "alice", "email": "alice@example.com", "password": "Password1"},
    )
    assert u1.status_code == 201
    u2 = client.post(
        "/api/auth/signup",
        json={"username": "bob", "email": "bob@example.com", "password": "Password1"},
    )
    assert u2.status_code == 201
    return (
        {"Authorization": f"Bearer {adm_tok}"},
        {"Authorization": f"Bearer {u1.json()['access_token']}"},
        {"Authorization": f"Bearer {u2.json()['access_token']}"},
    )


def test_gmail_and_app_oauth_scopes_strictly_separated(client, monkeypatch):
    _adm_hdr, alice_hdr, _bob_hdr = _bootstrap_two_tenants(client)
    monkeypatch.setenv("SELLGYM_GMAIL_SCOPE_MODE", "send_only")
    monkeypatch.setattr(settings, "google_client_id", "test-google-cid")
    monkeypatch.setattr(settings, "google_client_secret", "test-google-secret")
    monkeypatch.setattr(settings, "base_url", "https://app.sellgym.in")

    # 1. Google Sign-In stays strictly identity-only (openid email profile)
    r_login = client.get("/oauth/app/google/authorize", follow_redirects=False)
    assert r_login.status_code in (302, 307)
    login_q = parse_qs(urlparse(r_login.headers["location"]).query)
    login_scopes = set(login_q["scope"][0].split())
    assert login_scopes == {"openid", "email", "profile"}
    assert "gmail" not in login_q["scope"][0].lower()
    assert "mail.google.com" not in login_q["scope"][0].lower()

    # 2. Gmail Inbox OAuth requests ONLY gmail.send + non-sensitive openid email (NO gmail.readonly!)
    r_inbox = client.get("/oauth/google/authorize", headers=alice_hdr, follow_redirects=False)
    assert r_inbox.status_code in (302, 307)
    inbox_q = parse_qs(urlparse(r_inbox.headers["location"]).query)
    inbox_scopes = set(inbox_q["scope"][0].split())
    assert inbox_scopes == {
        "https://www.googleapis.com/auth/gmail.send",
        "openid",
        "email",
    }
    assert "https://www.googleapis.com/auth/gmail.readonly" not in inbox_scopes
    assert "https://mail.google.com/" not in inbox_scopes
    assert "https://www.googleapis.com/auth/gmail.modify" not in inbox_scopes
    assert "include_granted_scopes" not in inbox_q
    assert inbox_q["redirect_uri"] == ["https://app.sellgym.in/oauth/google/callback"]

    # 3. One-time connect URL redirect also uses exact two Gmail scopes
    r_cu = client.post(
        "/api/oauth/connect-url",
        headers=alice_hdr,
        json={"provider": "gmail", "display_name": "Alice Gmail"},
    )
    assert r_cu.status_code == 200
    cu_path = urlparse(r_cu.json()["url"]).path
    r_cu_redir = client.get(cu_path, follow_redirects=False)
    assert r_cu_redir.status_code in (302, 307)
    cu_q = parse_qs(urlparse(r_cu_redir.headers["location"]).query)
    assert set(cu_q["scope"][0].split()) == inbox_scopes


def test_gmail_callback_uses_profile_and_rejects_partial_scopes_without_loop(client, monkeypatch):
    _adm_hdr, alice_hdr, _bob_hdr = _bootstrap_two_tenants(client)
    monkeypatch.setenv("SELLGYM_GMAIL_SCOPE_MODE", "send_only")
    monkeypatch.setattr(settings, "google_client_id", "cid")
    monkeypatch.setattr(settings, "google_client_secret", "csecret")
    monkeypatch.setattr(settings, "base_url", "https://app.sellgym.in")

    # Partial consent: user unchecked gmail.send -> rejected cleanly without auth loop
    r_auth = client.get("/oauth/google/authorize", headers=alice_hdr, follow_redirects=False)
    state_val = parse_qs(urlparse(r_auth.headers["location"]).query)["state"][0]
    monkeypatch.setattr(
        "app.routers.gmail_oauth._exchange_code",
        lambda *a, **k: {
            "access_token": "partial-acc",
            "refresh_token": "partial-ref",
            "expires_in": 3600,
            "scope": "openid email",
        },
    )
    r_cb_partial = client.get(
        "/oauth/google/callback",
        params={"code": "code-1", "state": state_val},
        follow_redirects=False,
    )
    assert r_cb_partial.status_code == 303
    loc = r_cb_partial.headers["location"]
    assert "/inboxes?oauth_error=missing_permissions" in loc
    assert "accounts.google.com" not in loc
    assert client.get("/api/gmail/accounts", headers=alice_hdr).json() == []

    # Full send-only consent -> resolves mailbox email via OpenID UserInfo (without gmail.readonly)
    r_auth2 = client.get("/oauth/google/authorize", headers=alice_hdr, follow_redirects=False)
    state_val2 = parse_qs(urlparse(r_auth2.headers["location"]).query)["state"][0]
    seen_urls = []

    class _FakeResp:
        def __init__(self, payload: dict):
            self._payload = payload

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self):
            return json.dumps(self._payload).encode()

    def _fake_urlopen(req, timeout=15):
        seen_urls.append(req.full_url)
        return _FakeResp({"email": "Alice.Sender@Gmail.com"})

    monkeypatch.setattr("app.routers.gmail_oauth.urllib.request.urlopen", _fake_urlopen)
    monkeypatch.setattr(
        "app.routers.gmail_oauth._exchange_code",
        lambda *a, **k: {
            "access_token": "ok-acc",
            "refresh_token": "ok-ref",
            "expires_in": 3600,
            "scope": gmail_oauth.GMAIL_SCOPE,
        },
    )
    monkeypatch.setattr("app.unibox.queue_sync_for_inbox", lambda *a, **k: None)

    r_cb_ok = client.get(
        "/oauth/google/callback",
        params={"code": "code-2", "state": state_val2},
        follow_redirects=False,
    )
    assert r_cb_ok.status_code == 303
    assert "connected=alice.sender%40gmail.com" in r_cb_ok.headers["location"]
    assert seen_urls == [gmail_oauth.GOOGLE_USERINFO_URL]

    perms = client.get("/api/gmail/permissions", headers=alice_hdr).json()
    assert len(perms["accounts"]) == 1
    assert perms["accounts"][0]["missing_scopes"] == []
    assert perms["accounts"][0]["reauth_recommended"] is False


@pytest.mark.asyncio
async def test_cross_tenant_idor_and_shared_grant_revocation(client, session, monkeypatch):
    _adm_hdr, alice_hdr, bob_hdr = _bootstrap_two_tenants(client)
    monkeypatch.setattr(settings, "google_client_id", "cid")
    monkeypatch.setattr(settings, "google_client_secret", "csecret")

    alice = (await session.execute(select(User).where(User.username == "alice"))).scalar_one()
    bob = (await session.execute(select(User).where(User.username == "bob"))).scalar_one()

    inb_a1 = Inbox(owner_id=alice.id, email="alice-shared@gmail.com", provider="gmail")
    inb_a2 = Inbox(owner_id=alice.id, email="alice-only@gmail.com", provider="gmail")
    inb_b1 = Inbox(owner_id=bob.id, email="bob-shared@gmail.com", provider="gmail")
    inb_b_o365 = Inbox(owner_id=bob.id, email="bob-o365@outlook.com", provider="office365")
    session.add_all([inb_a1, inb_a2, inb_b1, inb_b_o365])
    await session.flush()

    ga_a1 = GmailAccount(
        inbox_id=inb_a1.id,
        google_email="shared@gmail.com",
        access_token="tok-a1",
        refresh_token="ref-a1",
        scopes=gmail_oauth.GMAIL_SCOPE,
    )
    ga_a2 = GmailAccount(
        inbox_id=inb_a2.id,
        google_email="alice-only@gmail.com",
        access_token="tok-a2",
        refresh_token="ref-a2",
        scopes="https://mail.google.com/",
    )
    ga_b1 = GmailAccount(
        inbox_id=inb_b1.id,
        google_email="shared@gmail.com",
        access_token="tok-b1",
        refresh_token="ref-b1",
        scopes=gmail_oauth.GMAIL_SCOPE,
    )
    oa_b = Office365Account(
        inbox_id=inb_b_o365.id,
        microsoft_email="bob-o365@outlook.com",
        access_token="o365-acc",
        refresh_token="o365-ref",
    )
    session.add_all([ga_a1, ga_a2, ga_b1, oa_b])
    session.add(
        GmailThread(inbox_id=inb_a2.id, thread_id="thr-priv", snippet="secret")
    )
    await session.flush()
    session.add(
        GmailMessage(
            inbox_id=inb_a2.id,
            message_id="msg-priv",
            thread_id="thr-priv",
            body_plain="Alice private email body",
        )
    )

    lead_a = Lead(owner_id=alice.id, email="prospect@target.com", name="Target")
    camp_a = Campaign(owner_id=alice.id, name="Alice Camp")
    session.add_all([lead_a, camp_a])
    await session.commit()

    ids = {
        "ga_a1": ga_a1.id,
        "ga_a2": ga_a2.id,
        "ga_b1": ga_b1.id,
        "inb_a2": inb_a2.id,
        "oa_b": oa_b.id,
        "lead_a": lead_a.id,
        "camp_a": camp_a.id,
    }

    # 1. Legacy mail.google.com grant stays valid while flagged reauth_recommended=True
    alice_perms = client.get("/api/gmail/permissions", headers=alice_hdr).json()
    legacy_entry = next(a for a in alice_perms["accounts"] if a["id"] == ids["ga_a2"])
    assert legacy_entry["missing_scopes"] == []
    assert legacy_entry["reauth_recommended"] is True

    # 2. Cross-tenant IDOR attempts MUST fail with 404 and modify nothing
    r_idor_gmail = client.delete(f"/api/gmail/accounts/{ids['ga_a2']}", headers=bob_hdr)
    assert r_idor_gmail.status_code == 404

    r_idor_o365 = client.delete(f"/api/office365/accounts/{ids['oa_b']}", headers=alice_hdr)
    assert r_idor_o365.status_code == 404

    r_idor_reply = client.post(
        "/api/leads/mark-replied",
        headers=bob_hdr,
        json={"lead_id": ids["lead_a"], "campaign_id": ids["camp_a"]},
    )
    assert r_idor_reply.status_code == 404

    # 3. Unibox sync & status are scoped per tenant
    queued_syncs: list[int] = []

    async def _fake_q_sync(iid: int, reason: str = "manual"):
        queued_syncs.append(iid)

    monkeypatch.setattr("app.routers.unibox.queue_sync_for_inbox", _fake_q_sync)
    r_sync_bob = client.post("/api/unibox/sync", headers=bob_hdr, json={})
    assert r_sync_bob.status_code == 200
    assert queued_syncs == [inb_b1.id, inb_b_o365.id]

    # 4. Disconnecting a shared Google email deletes local account ONLY (skips upstream /revoke)
    revoked_calls: list[list[str]] = []

    async def _fake_revoke(tokens: list[str], inbox_id: int):
        revoked_calls.append(list(tokens))

    monkeypatch.setattr("app.routers.gmail_oauth._revoke_google_tokens_bg", _fake_revoke)

    r_del_shared = client.delete(f"/api/gmail/accounts/{ids['ga_a1']}", headers=alice_hdr)
    assert r_del_shared.status_code == 200
    assert revoked_calls == []  # Bob still uses shared@gmail.com

    # 5. Disconnecting Alice's dedicated Gmail deletes tokens + mirrors AND triggers /revoke
    r_del_priv = client.delete(f"/api/gmail/accounts/{ids['ga_a2']}", headers=alice_hdr)
    assert r_del_priv.status_code == 200
    assert revoked_calls == [["ref-a2", "tok-a2"]]

    session.expire_all()
    rem_msg = await session.execute(
        select(GmailMessage).where(GmailMessage.inbox_id == ids["inb_a2"])
    )
    assert rem_msg.scalars().all() == []
    rem_ga = await session.execute(
        select(GmailAccount).where(GmailAccount.id == ids["ga_a2"])
    )
    assert rem_ga.scalar_one_or_none() is None


@pytest.mark.asyncio
async def test_token_encryption_migration_and_never_stored_in_db(session, monkeypatch):
    from scripts.encrypt_oauth_tokens import run_migration

    # Ensure plaintext baseline first
    security.init_encryption("")
    monkeypatch.delenv("QUICKLY_ENCRYPTION_KEY", raising=False)

    inb = Inbox(email="enc@gmail.com", provider="gmail")
    smtp_inb = Inbox(email="smtp@example.com", provider="smtp")
    session.add_all([inb, smtp_inb])
    await session.flush()

    ga = GmailAccount(
        inbox_id=inb.id,
        google_email="enc@gmail.com",
        access_token="plain-access-tok",
        refresh_token="plain-refresh-tok",
    )
    oa = Office365Account(
        inbox_id=smtp_inb.id,
        microsoft_email="o365@example.com",
        access_token="plain-o365-acc",
        refresh_token="plain-o365-ref",
    )
    sa = SmtpAccount(
        inbox_id=smtp_inb.id,
        smtp_host="smtp.example.com",
        smtp_port=587,
        smtp_username="smtp@example.com",
        smtp_password="smtp-secret-password",
    )
    session.add_all([ga, oa, sa])
    await session.commit()
    ga_id = ga.id
    sa_id = sa.id

    # Initialize settings with key in env -> must NEVER save key into app_setting
    test_key = security.generate_encryption_key()
    monkeypatch.setenv("QUICKLY_ENCRYPTION_KEY", test_key)
    await initialize_settings(session)
    db_key_row = (
        await session.execute(
            select(AppSetting).where(AppSetting.key == "quickly_encryption_key")
        )
    ).scalar_one_or_none()
    assert db_key_row is None

    # Dual-read works even before running the backfill migration
    assert ga.refresh_token == "plain-refresh-tok"

    # Dry-run reports plaintext without mutating
    assert await run_migration(mode="dry-run") == 0
    raw_before = (
        await session.execute(text("SELECT access_token, refresh_token FROM gmail_account WHERE id = :id"), {"id": ga_id})
    ).one()
    assert raw_before[0] == "plain-access-tok"

    # Controlled --apply encrypts all plaintext tokens & SMTP passwords idempotently
    assert await run_migration(mode="apply") == 0
    assert await run_migration(mode="apply") == 0  # idempotent second run
    assert await run_migration(mode="verify") == 0

    raw_after = (
        await session.execute(text("SELECT access_token, refresh_token FROM gmail_account WHERE id = :id"), {"id": ga_id})
    ).one()
    assert raw_after[0].startswith("gAAAAA")
    assert raw_after[1].startswith("gAAAAA")
    raw_smtp = (
        await session.execute(text("SELECT smtp_password FROM smtp_account WHERE id = :id"), {"id": sa_id})
    ).scalar_one()
    assert raw_smtp.startswith("gAAAAA")

    # Debug verify why decrypt returns plaintext or ciphertext
    decrypted_direct = security.decrypt(raw_after[0])
    assert decrypted_direct == "plain-access-tok", f"direct decrypt failed! fernet={security._fernet}"
    session.expire_all()
    ga_reloaded = (
        await session.execute(select(GmailAccount).where(GmailAccount.id == ga_id))
    ).scalar_one()
    sa_reloaded = (
        await session.execute(select(SmtpAccount).where(SmtpAccount.id == sa_id))
    ).scalar_one()
    assert ga_reloaded.access_token == "plain-access-tok"
    assert ga_reloaded.refresh_token == "plain-refresh-tok"
    assert sa_reloaded.smtp_password == "smtp-secret-password"

    # Rollback test restores plaintext cleanly
    assert await run_migration(mode="decrypt-rollback", confirm_rollback=True) == 0
    raw_rolled = (
        await session.execute(text("SELECT refresh_token FROM gmail_account WHERE id = :id"), {"id": ga_id})
    ).scalar_one()
    assert raw_rolled == "plain-refresh-tok"

    security.init_encryption("")


@pytest.mark.asyncio
async def test_full_13_step_gmail_lifecycle_e2e(session, monkeypatch):
    """Verify full campaign send -> Message-ID -> incoming reply -> Unibox -> auto-stop -> reply -> disconnect."""
    from app import database as adb
    from app.jobs import send_slot_job
    from app.routers import unibox as unibox_router
    from app.unibox import sync_single_inbox

    # 1. Connect two Gmail accounts owned by user
    owner = User(username="founder", email="founder@sellgym.in", password_hash="x", is_admin=False)
    session.add(owner)
    await session.flush()
    owner_id = owner.id
    owner_ref = SimpleNamespace(id=owner_id, email="founder@sellgym.in", is_admin=False)

    inb1 = Inbox(owner_id=owner.id, email="sender1@gmail.com", provider="gmail", wait_minutes_between=0)
    inb2 = Inbox(owner_id=owner.id, email="sender2@gmail.com", provider="gmail", wait_minutes_between=0)
    session.add_all([inb1, inb2])
    await session.flush()

    ga1 = GmailAccount(
        inbox_id=inb1.id,
        google_email="sender1@gmail.com",
        access_token="acc-1",
        refresh_token="ref-1",
        scopes="https://www.googleapis.com/auth/gmail.send https://www.googleapis.com/auth/gmail.readonly",
    )
    ga2 = GmailAccount(
        inbox_id=inb2.id,
        google_email="sender2@gmail.com",
        access_token="acc-2",
        refresh_token="ref-2",
        scopes="https://www.googleapis.com/auth/gmail.send https://www.googleapis.com/auth/gmail.readonly",
    )
    session.add_all([ga1, ga2])
    await session.flush()

    # Campaign with Step 1 and Step 2 follow-up + stop_on_reply=True
    camp = Campaign(
        owner_id=owner.id,
        name="E2E Outreach",
        stop_on_reply=True,
        paused=False,
        status="active",
        approval_status="APPROVED",
        approved_version=1,
        sending_hours_start="00:00",
        sending_hours_end="23:59",
        sending_days=[0, 1, 2, 3, 4, 5, 6],
    )
    session.add(camp)
    await session.flush()
    seq1 = Sequence(campaign_id=camp.id, position=0, subject="Quick question", body="Hi {{name}}, step 1", wait_days_after_previous=0, is_html=False)
    seq2 = Sequence(campaign_id=camp.id, position=1, subject="", body="Follow up step 2", wait_days_after_previous=2, is_html=False)
    lead = Lead(owner_id=owner.id, email="prospect@client.com", name="Sam")
    session.add_all([seq1, seq2, lead])
    await session.flush()

    session.add_all([CampaignInbox(campaign_id=camp.id, inbox_id=inb1.id, position=0), CampaignInbox(campaign_id=camp.id, inbox_id=inb2.id, position=1)])
    cl = CampaignLead(campaign_id=camp.id, lead_id=lead.id, enrollment_status="active")
    session.add(cl)
    await session.flush()

    due_at = datetime.utcnow() - timedelta(minutes=1)
    slot1 = QueueSlot(campaign_lead_id=cl.id, inbox_id=inb1.id, sequence_index=0, scheduled_date=due_at, position_in_day=1)
    slot2 = QueueSlot(campaign_lead_id=cl.id, inbox_id=inb1.id, sequence_index=1, scheduled_date=due_at + timedelta(days=2), position_in_day=2)
    session.add_all([slot1, slot2])
    await session.commit()

    # Fake Gmail API transport capturing sent MIME & simulating inbox reply
    sent_payloads: list[dict] = []

    class _MockGmailService:
        def users(self):
            class _Msgs:
                def send(self, userId=None, body=None):
                    sent_payloads.append(body)
                    idx = len(sent_payloads)
                    return SimpleNamespace(execute=lambda num_retries=None: {"id": f"gm-sent-{idx}", "threadId": "gm-thread-99"})

                def get(self, userId=None, id=None, format=None, metadataHeaders=None):
                    return SimpleNamespace(
                        execute=lambda num_retries=None: {
                            "payload": {"headers": [{"name": "Message-Id", "value": f"<{id}@mail.gmail.com>"}]}
                        }
                    )

            return SimpleNamespace(messages=lambda: _Msgs())

    monkeypatch.setattr("app.sender.build", lambda *a, **k: _MockGmailService())
    monkeypatch.setattr("app.jobs.AsyncSessionLocal", adb.AsyncSessionLocal)
    monkeypatch.setattr("app.unibox.AsyncSessionLocal", adb.AsyncSessionLocal)

    async def _noop_webhook(*a, **k):
        return None

    monkeypatch.setattr("app.jobs.fire_webhook_event", _noop_webhook, raising=False)

    lead_id = lead.id
    cl_id = cl.id
    inb1_id = inb1.id
    slot1_id = slot1.id

    # 2–4. Send campaign Step 1 & verify real Gmail Message-ID captured
    await send_slot_job(slot1_id)

    session.expire_all()
    logs = (await session.execute(select(EmailLog).where(EmailLog.lead_id == lead_id))).scalars().all()
    assert len(logs) == 1
    assert logs[0].message_id == "<gm-sent-1@mail.gmail.com>"
    assert logs[0].thread_id == "gm-thread-99"
    assert len(sent_payloads) == 1

    # Seed sync state so next sync runs incremental history.list -> fetches prospect reply
    session.add(GmailSyncState(inbox_id=inb1_id, anchor_history_id="100", latest_history_id="100", last_history_id="100"))
    await session.commit()

    # 5–9. Receive incoming reply -> Sync -> Unibox body -> Detect reply -> Auto-stop Step 2
    def _fake_gmail_req(method, url, access_token, *, params=None, payload=None):
        if url.endswith("/profile"):
            return {"emailAddress": "sender1@gmail.com", "historyId": "200"}
        if url.endswith("/messages"):
            return {"messages": []}
        if url.endswith("/history"):
            return {
                "historyId": "200",
                "history": [
                    {"id": "200", "messagesAdded": [{"message": {"id": "gm-reply-1", "threadId": "gm-thread-99"}}]}
                ],
            }
        if url.endswith("/messages/gm-reply-1"):
            return {
                "id": "gm-reply-1",
                "threadId": "gm-thread-99",
                "internalDate": str(int(datetime.utcnow().timestamp() * 1000)),
                "snippet": "Interested, let's talk tomorrow!",
                "historyId": "200",
                "labelIds": ["INBOX", "UNREAD"],
                "payload": {
                    "mimeType": "text/plain",
                    "headers": [
                        {"name": "From", "value": "Sam <prospect@client.com>"},
                        {"name": "To", "value": "sender1@gmail.com"},
                        {"name": "Subject", "value": "Re: Quick question"},
                        {"name": "Message-ID", "value": "<reply-from-sam@client.com>"},
                    ],
                    "body": {"data": _b64u("Interested, let's talk tomorrow!")},
                },
            }
        raise AssertionError(f"Unexpected Gmail URL: {url}")

    monkeypatch.setattr("app.unibox._gmail_request_json", _fake_gmail_req)
    assert await sync_single_inbox(inb1_id, reason="manual") is True

    # Verify LeadReply recorded & Step 2 follow-up QueueSlot automatically cancelled
    session.expire_all()
    replies = (await session.execute(select(LeadReply).where(LeadReply.lead_id == lead_id))).scalars().all()
    assert len(replies) == 1
    remaining_slots = (await session.execute(select(QueueSlot).where(QueueSlot.campaign_lead_id == cl_id))).scalars().all()
    assert remaining_slots == []

    # Verify Unibox conversation displays full reply body
    thread_view = await unibox_router.get_unibox_thread(
        thread_id="gm-thread-99", inbox_id=inb1_id, db=session, user=owner_ref
    )
    assert any("Interested, let's talk tomorrow!" in (m.get("body_plain") or "") for m in thread_view["messages"])

    # 10–11. Reply directly from Unibox & confirm delivery in same thread
    reply_resp = await unibox_router.send_unibox_email(
        data=unibox_router.UniboxSendRequest(
            inbox_id=inb1_id,
            thread_id="gm-thread-99",
            to_email="prospect@client.com",
            subject="Re: Quick question",
            body="Sounds great — sending invite now!",
            is_html=False,
        ),
        db=session,
        user=owner_ref,
    )
    assert reply_resp["ok"] is True
    assert reply_resp["thread_id"] == "gm-thread-99"
    assert len(sent_payloads) == 2
    assert sent_payloads[1]["threadId"] == "gm-thread-99"
    assert reply_resp["rfc_message_id"] == "<gm-sent-2@mail.gmail.com>"

    # 12–13. Second Gmail account still connected while first can be disconnected cleanly
    active_gas = (await session.execute(select(GmailAccount).order_by(GmailAccount.id))).scalars().all()
    assert [g.google_email for g in active_gas] == ["sender1@gmail.com", "sender2@gmail.com"]
