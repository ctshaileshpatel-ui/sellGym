"""Comprehensive staging test suite for Gmail Send-Only & Inbound Reply Routing."""
from __future__ import annotations

import base64
import email
import email.policy
import hashlib
import hmac
import json
import time
from datetime import datetime, timedelta
from email.message import EmailMessage
from types import SimpleNamespace
from urllib.parse import parse_qs, urlparse

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app import login_rate_limit, setup_code
from app.inbound_providers import sanitize_inbound_html
from app.models import (
    Campaign,
    CampaignInbox,
    CampaignLead,
    EmailLog,
    GmailAccount,
    GmailMessage,
    GmailThread,
    InboundWebhookEvent,
    Inbox,
    Lead,
    LeadReply,
    Notification,
    QueueSlot,
    ReplyRoutingToken,
    Sequence,
    User,
)
from app.reply_routing import extract_reply_tokens_from_addresses, hash_reply_token
from app.sender import SendResult, _send_via_gmail
from app.settings_manager import settings
from app.time import utcnow

WEBHOOK_SECRET = "staging-inbound-secret-very-strong-123"


def _sign_webhook(body_bytes: bytes, *, ts: int | None = None, secret: str = WEBHOOK_SECRET) -> dict[str, str]:
    stamp = str(int(time.time()) if ts is None else ts)
    sig = hmac.new(secret.encode("utf-8"), f"{stamp}.".encode("utf-8") + body_bytes, hashlib.sha256).hexdigest()
    return {
        "X-SellGym-Provider": "cloudflare",
        "X-SellGym-Timestamp": stamp,
        "X-SellGym-Signature": f"sha256={sig}",
    }


def _make_raw_mime(
    *,
    from_addr: str,
    to_addr: str,
    subject: str,
    text_body: str,
    html_body: str | None = None,
    message_id: str = "<reply-1@prospect.example>",
    in_reply_to: str = "<out-1@mail.example>",
    extra_headers: dict[str, str] | None = None,
) -> bytes:
    msg = EmailMessage(policy=email.policy.SMTP)
    if html_body:
        msg.set_content(text_body)
        msg.add_alternative(html_body, subtype="html")
    else:
        msg.set_content(text_body)
    msg["From"] = from_addr
    msg["To"] = to_addr
    msg["Subject"] = subject
    msg["Message-ID"] = message_id
    if in_reply_to:
        msg["In-Reply-To"] = in_reply_to
        msg["References"] = in_reply_to
    for k, v in (extra_headers or {}).items():
        msg[k] = v
    return msg.as_bytes()


@pytest.fixture
def client(engine, monkeypatch):
    from app import database as adb
    from app.main import app
    from app.routers import auth as auth_routes

    monkeypatch.setenv(setup_code.ENV_VAR, "TEST-SETUP-CODE")
    monkeypatch.setenv("SELLGYM_INBOUND_WEBHOOK_SECRET", WEBHOOK_SECRET)
    monkeypatch.setenv("SELLGYM_GMAIL_SCOPE_MODE", "send_only")
    monkeypatch.setenv("SELLGYM_INBOUND_REPLY_DOMAIN", "reply.sellgym.in")
    setup_code.reset_for_tests()
    login_rate_limit.reset_for_tests()
    monkeypatch.setattr(auth_routes, "AsyncSessionLocal", adb.AsyncSessionLocal)
    monkeypatch.setattr(settings, "test_mode", False)
    yield TestClient(app)
    setup_code.reset_for_tests()
    login_rate_limit.reset_for_tests()


def _setup_tenant(client: TestClient, username: str = "tenant1", email_addr: str = "t1@sellgym.in") -> tuple[dict, int]:
    client.post(
        "/api/auth/register",
        json={
            "username": "admin_root",
            "email": "admin_root@sellgym.in",
            "password": "Password1",
            "setup_code": "TEST-SETUP-CODE",
        },
    )
    res = client.post(
        "/api/auth/signup",
        json={"username": username, "email": email_addr, "password": "Password1"},
    )
    assert res.status_code == 201
    tok = res.json()["access_token"]
    hdr = {"Authorization": f"Bearer {tok}"}
    me = client.get("/api/auth/me", headers=hdr)
    assert me.status_code == 200
    return hdr, int(me.json()["id"])


def test_gmail_oauth_send_only_no_readonly_or_profile_read(client, monkeypatch):
    _hdr, uid = _setup_tenant(client)
    monkeypatch.setattr(settings, "google_client_id", "cid")
    monkeypatch.setattr(settings, "google_client_secret", "csec")
    monkeypatch.setattr(settings, "base_url", "https://app.sellgym.in")

    r_auth = client.get("/oauth/google/authorize", headers=_hdr, follow_redirects=False)
    assert r_auth.status_code in (302, 307)
    qs = parse_qs(urlparse(r_auth.headers["location"]).query)
    scopes = set(qs["scope"][0].split())
    assert scopes == {"https://www.googleapis.com/auth/gmail.send", "openid", "email"}
    assert not any("gmail.readonly" in s or "gmail.modify" in s or "mail.google.com" in s for s in scopes)

    seen_urls: list[str] = []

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
        assert "users/me/profile" not in req.full_url
        return _FakeResp({"email": "rep@company.com"})

    monkeypatch.setattr("app.routers.gmail_oauth.urllib.request.urlopen", _fake_urlopen)
    monkeypatch.setattr(
        "app.routers.gmail_oauth._exchange_code",
        lambda *a, **k: {
            "access_token": "acc-send-only",
            "refresh_token": "ref-send-only",
            "expires_in": 3600,
            "scope": "https://www.googleapis.com/auth/gmail.send openid email",
        },
    )

    state_val = qs["state"][0]
    r_cb = client.get("/oauth/google/callback", params={"code": "c1", "state": state_val}, follow_redirects=False)
    assert r_cb.status_code == 303
    assert "connected=rep%40company.com" in r_cb.headers["location"]
    assert any("userinfo" in u for u in seen_urls)


def test_send_via_gmail_send_only_never_calls_messages_get_and_sets_reply_to(monkeypatch):
    captured_mime: dict[str, str] = {}

    class _Messages:
        def send(self, userId=None, body=None):
            raw = base64.urlsafe_b64decode(body["raw"].encode("ascii")).decode("utf-8", errors="replace")
            captured_mime["raw"] = raw
            return SimpleNamespace(execute=lambda num_retries=None: {"id": "gm-1", "threadId": "th-1"})

        def get(self, *args, **kwargs):
            raise AssertionError("messages.get() must NOT be called for send-only Gmail accounts!")

    monkeypatch.setattr(
        "app.sender.build",
        lambda *a, **kw: SimpleNamespace(users=lambda: SimpleNamespace(messages=lambda: _Messages())),
    )

    ga = SimpleNamespace(
        access_token="tok-1",
        refresh_token="ref-1",
        token_expiry=None,
        google_email="sender@company.com",
        scopes="https://www.googleapis.com/auth/gmail.send openid email",
    )
    res = _send_via_gmail(
        to_email="lead@prospect.com",
        subject="Quick question",
        body="Hi there",
        from_email="sender@company.com",
        from_name="Sender",
        reply_to_msg_id=None,
        references=None,
        is_html=False,
        gmail_account=ga,
        reply_to_email="r+token1234567890ab@reply.sellgym.in",
    )
    assert isinstance(res, SendResult)
    assert res.thread_id == "th-1"
    assert "Reply-To: r+token1234567890ab@reply.sellgym.in" in captured_mime["raw"]


def test_html_xss_sanitization():
    dirty = (
        '<p>Thanks for reaching out!</p>'
        '<script>alert("xss")</script>'
        '<img src="x" onerror="fetch(\'https://evil.example\')" />'
        '<svg onload="alert(1)"></svg>'
        '<a href="javascript:alert(2)">Bad</a>'
        '<a href="https://calendly.com/demo">Book Call</a>'
    )
    clean = sanitize_inbound_html(dirty)
    assert "<script" not in clean.lower()
    assert "onerror" not in clean.lower()
    assert "<svg" not in clean.lower()
    assert "javascript:" not in clean.lower()
    assert "Thanks for reaching out!" in clean
    assert "https://calendly.com/demo" in clean


@pytest.mark.asyncio
async def test_campaign_send_to_reply_webhook_unibox_and_followup_stop(client, session, monkeypatch):
    from app import database as adb
    from app.jobs import run_send_job

    hdr, uid = _setup_tenant(client)
    inbox = Inbox(owner_id=uid, email="sales@company.com", display_name="Sales Rep", provider="gmail", max_emails_per_day=50, wait_minutes_between=0)
    session.add(inbox)
    await session.flush()

    ga = GmailAccount(
        inbox_id=inbox.id,
        google_email="sales@company.com",
        access_token="acc-1",
        refresh_token="ref-1",
        scopes="https://www.googleapis.com/auth/gmail.send openid email",
        connection_status="connected",
    )
    camp = Campaign(
        owner_id=uid,
        name="Outbound Q1",
        stop_on_reply=True,
        paused=False,
        status="active",
        approval_status="APPROVED",
        config_version=1,
        approved_version=1,
        sending_hours_start="00:00",
        sending_hours_end="23:59",
        sending_days=[0, 1, 2, 3, 4, 5, 6],
    )
    lead = Lead(owner_id=uid, email="prospect@acme.io", name="Sam Prospect")
    session.add_all([ga, camp, lead])
    await session.flush()

    cl = CampaignLead(campaign_id=camp.id, lead_id=lead.id, enrollment_status="active")
    seq1 = Sequence(campaign_id=camp.id, position=1, subject="Intro for {{name}}", body="Hello {{name}}", wait_days_after_previous=0)
    seq2 = Sequence(campaign_id=camp.id, position=2, subject="Follow up", body="Checking back", wait_days_after_previous=2)
    session.add_all([cl, seq1, seq2, CampaignInbox(campaign_id=camp.id, inbox_id=inbox.id)])
    await session.flush()

    cl_id = cl.id
    inbox_id = inbox.id
    lead_id = lead.id
    now = utcnow()
    slot1 = QueueSlot(
        campaign_lead_id=cl.id,
        inbox_id=inbox.id,
        sequence_index=1,
        scheduled_date=now - timedelta(minutes=1),
        position_in_day=1,
    )
    slot2 = QueueSlot(
        campaign_lead_id=cl.id,
        inbox_id=inbox.id,
        sequence_index=2,
        scheduled_date=now + timedelta(days=2),
        position_in_day=1,
    )
    session.add_all([slot1, slot2])
    await session.commit()

    sent_calls: list[dict] = []

    def _fake_send_email(**kwargs):
        sent_calls.append(kwargs)
        return SendResult(
            message_id=f"<out-{len(sent_calls)}@company.com>",
            thread_id="gm-thread-99",
            gmail_message_id=f"gm-msg-{len(sent_calls)}",
        )

    monkeypatch.setattr("app.jobs.AsyncSessionLocal", adb.AsyncSessionLocal)
    monkeypatch.setattr("app.jobs.send_email", _fake_send_email)
    await run_send_job()

    assert len(sent_calls) == 1
    reply_to_addr = sent_calls[0]["reply_to_email"]
    assert reply_to_addr and reply_to_addr.startswith("r+") and reply_to_addr.endswith("@reply.sellgym.in")
    raw_tokens = extract_reply_tokens_from_addresses([reply_to_addr])
    assert len(raw_tokens) == 1

    # Token hash is stored, never the raw plaintext token
    tok_row = (await session.execute(select(ReplyRoutingToken))).scalar_one()
    assert tok_row.token_hash == hash_reply_token(raw_tokens[0])
    assert raw_tokens[0] not in tok_row.token_hash

    # Reject missing/bad signatures cleanly
    bad_resp = client.post("/api/inbound/reply", json={"to": reply_to_addr, "from": "prospect@acme.io"})
    assert bad_resp.status_code == 401

    # Reject expired timestamp cleanly
    old_payload = json.dumps({"event_id": "evt-old", "to": reply_to_addr, "from": "prospect@acme.io"}).encode()
    old_headers = _sign_webhook(old_payload, ts=int(time.time()) - 900)
    old_resp = client.post("/api/inbound/reply", content=old_payload, headers={**old_headers, "Content-Type": "application/json"})
    assert old_resp.status_code == 401

    # Reject oversized payload
    monkeypatch.setenv("SELLGYM_INBOUND_MAX_BYTES", "1024")
    big_bytes = json.dumps({"pad": "x" * 2048}).encode()
    big_resp = client.post("/api/inbound/reply", content=big_bytes, headers=_sign_webhook(big_bytes))
    assert big_resp.status_code == 413
    monkeypatch.setenv("SELLGYM_INBOUND_MAX_BYTES", str(15 * 1024 * 1024))

    # Reject decoded raw MIME exceeding raw-email cap even when JSON HTTP body is under 15 MiB
    monkeypatch.setenv("SELLGYM_INBOUND_MAX_RAW_BYTES", "1024")
    big_raw_mime = b"From: p@acme.io\r\nTo: " + reply_to_addr.encode() + b"\r\nSubject: Big\r\n\r\n" + (b"A" * 2048)
    big_raw_body = json.dumps({
        "event_id": "evt-big-raw",
        "to": reply_to_addr,
        "from": "prospect@acme.io",
        "raw_mime_b64": base64.b64encode(big_raw_mime).decode("ascii"),
    }).encode()
    big_raw_resp = client.post("/api/inbound/reply", content=big_raw_body, headers={**_sign_webhook(big_raw_body), "Content-Type": "application/json"})
    assert big_raw_resp.status_code == 413
    monkeypatch.setenv("SELLGYM_INBOUND_MAX_RAW_BYTES", str(10 * 1024 * 1024))

    # Unknown token returns uniform ignored response without leaking tenant info
    unknown_addr = "r+NonExistentToken12345@reply.sellgym.in"
    unk_body = json.dumps({"event_id": "evt-unk", "to": unknown_addr, "from": "x@y.com", "text": "hi"}).encode()
    unk_resp = client.post("/api/inbound/reply", content=unk_body, headers={**_sign_webhook(unk_body), "Content-Type": "application/json"})
    assert unk_resp.status_code == 202
    assert unk_resp.json()["status"] == "ignored"

    # Valid prospect reply in raw RFC-822 MIME wrapped in Cloudflare payload + XSS sanitization check
    raw_mime = _make_raw_mime(
        from_addr="Sam Prospect <prospect@acme.io>",
        to_addr=reply_to_addr,
        subject="Re: Intro for Sam Prospect",
        text_body="Yes, let's chat Thursday!",
        html_body='<p>Yes, let\'s chat Thursday!</p><script>alert(1)</script>',
        message_id="<reply-human-1@acme.io>",
        in_reply_to="<out-1@company.com>",
    )
    cf_body = json.dumps({
        "event_id": "cf-evt-1",
        "from": "prospect@acme.io",
        "to": reply_to_addr,
        "raw_mime_b64": base64.b64encode(raw_mime).decode("ascii"),
    }).encode()
    cf_resp = client.post(
        "/api/inbound/reply",
        content=cf_body,
        headers={**_sign_webhook(cf_body), "Content-Type": "application/json"},
    )
    assert cf_resp.status_code == 200
    assert cf_resp.json()["status"] == "processed"

    # Duplicate webhook delivery is idempotent
    dup_resp = client.post(
        "/api/inbound/reply",
        content=cf_body,
        headers={**_sign_webhook(cf_body), "Content-Type": "application/json"},
    )
    assert dup_resp.status_code == 200
    assert dup_resp.json()["status"] == "duplicate"

    # Verify LeadReply recorded, Step 2 QueueSlot removed, Unibox message & notification created
    session.expire_all()
    assert (await session.execute(select(LeadReply).where(LeadReply.lead_id == lead_id))).scalar_one_or_none() is not None
    rem_slots = (await session.execute(select(QueueSlot).where(QueueSlot.campaign_lead_id == cl_id))).scalars().all()
    assert rem_slots == []

    # Check Unibox thread shows BOTH outbound email and inbound reply
    thread_res = client.get(f"/api/unibox/threads/gm-thread-99?inbox_id={inbox_id}", headers=hdr)
    assert thread_res.status_code == 200
    msgs = thread_res.json()["messages"]
    assert len(msgs) == 2
    assert msgs[1]["source"] == "inbound_reply"
    assert "<script" not in msgs[1]["body_html"]
    assert "Yes, let's chat Thursday!" in msgs[1]["body_plain"]

    # Drain durable notification worker and check Notification created for tenant
    from app.durable_jobs import run_durable_job_worker
    await run_durable_job_worker()
    session.expire_all()
    notifs = (await session.execute(select(Notification).where(Notification.user_id == uid))).scalars().all()
    assert any(n.event_type == "lead.replied" for n in notifs)


@pytest.mark.asyncio
async def test_atomic_race_guard_aborts_followup_when_reply_arrives_pre_send(client, session, monkeypatch):
    from app.jobs import _pre_send_atomic_reply_abort

    _hdr, uid = _setup_tenant(client, username="race_u", email_addr="race@sellgym.in")
    inbox = Inbox(owner_id=uid, email="rep@sellgym.in", provider="gmail")
    camp = Campaign(owner_id=uid, name="Race Camp", stop_on_reply=True)
    lead = Lead(owner_id=uid, email="fastreply@target.io", name="Fast")
    session.add_all([inbox, camp, lead])
    await session.flush()

    cl = CampaignLead(campaign_id=camp.id, lead_id=lead.id, enrollment_status="contacted")
    session.add(cl)
    await session.flush()

    slot = QueueSlot(
        campaign_lead_id=cl.id,
        inbox_id=inbox.id,
        sequence_index=2,
        scheduled_date=utcnow(),
        position_in_day=1,
    )
    elog = EmailLog(lead_id=lead.id, campaign_id=camp.id, inbox_id=inbox.id, sequence_index=2, subject="S", message_id="")
    session.add_all([slot, elog])
    await session.flush()

    # Simulate concurrent reply webhook committed right before follow-up sends
    session.add(LeadReply(lead_id=lead.id, campaign_id=camp.id))
    await session.commit()

    aborted = await _pre_send_atomic_reply_abort(
        session,
        cl_id=cl.id,
        lead_id=lead.id,
        campaign=camp,
        slot=slot,
        email_log_entry=elog,
    )
    assert aborted is True
    assert (await session.execute(select(QueueSlot).where(QueueSlot.campaign_lead_id == cl.id))).scalars().all() == []


@pytest.mark.asyncio
async def test_inbound_ooo_unsubscribe_and_bounce_edge_cases(client, session):
    _hdr, uid = _setup_tenant(client, username="edge_u", email_addr="edge@sellgym.in")
    inbox = Inbox(owner_id=uid, email="edge-sender@sellgym.in", provider="gmail")
    camp = Campaign(owner_id=uid, name="Edge Camp", stop_on_reply=True)
    lead_ooo = Lead(owner_id=uid, email="ooo@target.io", name="OOO")
    lead_unsub = Lead(owner_id=uid, email="unsub@target.io", name="Unsub")
    lead_bounce = Lead(owner_id=uid, email="dead@target.io", name="Dead")
    session.add_all([inbox, camp, lead_ooo, lead_unsub, lead_bounce])
    await session.flush()

    from app.reply_routing import create_reply_routing_token

    cl_ooo = CampaignLead(campaign_id=camp.id, lead_id=lead_ooo.id, enrollment_status="contacted")
    cl_unsub = CampaignLead(campaign_id=camp.id, lead_id=lead_unsub.id, enrollment_status="contacted")
    cl_bounce = CampaignLead(campaign_id=camp.id, lead_id=lead_bounce.id, enrollment_status="contacted")
    session.add_all([cl_ooo, cl_unsub, cl_bounce])
    await session.flush()

    cl_ooo_id = cl_ooo.id
    cl_unsub_id = cl_unsub.id
    cl_bounce_id = cl_bounce.id
    lead_bounce_id = lead_bounce.id

    _, addr_ooo = await create_reply_routing_token(session, owner_id=uid, inbox_id=inbox.id, lead_id=lead_ooo.id, campaign_id=camp.id)
    _, addr_unsub = await create_reply_routing_token(session, owner_id=uid, inbox_id=inbox.id, lead_id=lead_unsub.id, campaign_id=camp.id)
    _, addr_bounce = await create_reply_routing_token(session, owner_id=uid, inbox_id=inbox.id, lead_id=lead_bounce.id, campaign_id=camp.id)
    await session.commit()

    # 1. OOO auto-reply
    ooo_payload = json.dumps({
        "event_id": "evt-ooo",
        "from": "ooo@target.io",
        "to": addr_ooo,
        "subject": "Automatic reply: Out of Office",
        "text": "I am out of the office until Monday.",
        "headers": {"Auto-Submitted": "auto-replied"},
    }).encode()
    r1 = client.post("/api/inbound/reply", content=ooo_payload, headers={**_sign_webhook(ooo_payload), "Content-Type": "application/json"})
    assert r1.status_code == 200
    assert r1.json()["classification"] == "out_of_office"

    # 2. Unsubscribe reply
    unsub_payload = json.dumps({
        "event_id": "evt-unsub",
        "from": "unsub@target.io",
        "to": addr_unsub,
        "subject": "Re: Quick question",
        "text": "Please unsubscribe me from this list.",
    }).encode()
    r2 = client.post("/api/inbound/reply", content=unsub_payload, headers={**_sign_webhook(unsub_payload), "Content-Type": "application/json"})
    assert r2.status_code == 200
    assert r2.json()["classification"] == "unsubscribed"

    # 3. Mailer-daemon DSN bounce
    bounce_mime = (
        b"From: MAILER-DAEMON@mx.google.com\r\n"
        b"To: " + addr_bounce.encode() + b"\r\n"
        b"Subject: Delivery Status Notification (Failure)\r\n"
        b"Content-Type: multipart/report; report-type=delivery-status; boundary=b1\r\n\r\n"
        b"--b1\r\nContent-Type: text/plain\r\n\r\n550 5.1.1 The email account does not exist.\r\n"
        b"--b1\r\nContent-Type: message/delivery-status\r\n\r\nFinal-Recipient: rfc822; dead@target.io\r\nAction: failed\r\n--b1--\r\n"
    )
    r3 = client.post("/api/inbound/reply", content=bounce_mime, headers={**_sign_webhook(bounce_mime), "Content-Type": "message/rfc822"})
    assert r3.status_code == 200
    assert r3.json()["classification"] == "bounce"

    session.expire_all()
    assert (await session.get(CampaignLead, cl_ooo_id)).interest_status == "out_of_office"
    assert (await session.get(CampaignLead, cl_unsub_id)).enrollment_status == "unsubscribed"
    assert (await session.get(CampaignLead, cl_bounce_id)).enrollment_status == "bounced"
    assert (await session.execute(select(LeadReply).where(LeadReply.lead_id == lead_bounce_id))).scalar_one_or_none() is None


@pytest.mark.asyncio
async def test_send_only_gmail_skips_unibox_api_sync_without_error(client, session, monkeypatch):
    from app import database as adb
    from app.unibox import sync_all_inboxes

    monkeypatch.setattr("app.unibox.AsyncSessionLocal", adb.AsyncSessionLocal)
    _hdr, uid = _setup_tenant(client, username="sync_skip", email_addr="skip@sellgym.in")
    inbox = Inbox(owner_id=uid, email="sendonly@gmail.com", provider="gmail")
    session.add(inbox)
    await session.flush()
    session.add(
        GmailAccount(
            inbox_id=inbox.id,
            google_email="sendonly@gmail.com",
            access_token="tok",
            refresh_token="ref",
            scopes="https://www.googleapis.com/auth/gmail.send openid email",
        )
    )
    await session.commit()

    def _forbid(*args, **kwargs):
        raise AssertionError("_sync_inbox must NOT run for send-only Gmail accounts!")

    monkeypatch.setattr("app.unibox._sync_inbox", _forbid)
    synced = await sync_all_inboxes(reason="test")
    assert synced == 0


@pytest.mark.asyncio
async def test_legacy_gmail_with_flag_uses_send_slot_job_reply_to_and_dedups_against_sync(client, session, monkeypatch):
    """Legacy gmail.readonly accounts with SELLGYM_INBOUND_REPLY_FOR_LEGACY_GMAIL=true
    emit r+<TOKEN>@reply.sellgym.in in send_slot_job AND never create duplicate Unibox
    messages or notifications if both Cloudflare webhook and Gmail sync see the same reply.
    """
    from app import database as adb
    from app.durable_jobs import run_durable_job_worker
    from app.jobs import send_slot_job
    from app.unibox import _upsert_message_from_gmail

    monkeypatch.setenv("SELLGYM_INBOUND_REPLY_FOR_LEGACY_GMAIL", "true")
    monkeypatch.setattr("app.jobs.AsyncSessionLocal", adb.AsyncSessionLocal)

    hdr, uid = _setup_tenant(client, username="legacy_dedup", email_addr="leg@sellgym.in")
    inbox = Inbox(owner_id=uid, email="legacy@gmail.com", provider="gmail", wait_minutes_between=0)
    session.add(inbox)
    await session.flush()

    ga = GmailAccount(
        inbox_id=inbox.id,
        google_email="legacy@gmail.com",
        access_token="acc-leg",
        refresh_token="ref-leg",
        scopes="https://www.googleapis.com/auth/gmail.send https://www.googleapis.com/auth/gmail.readonly",
    )
    camp = Campaign(
        owner_id=uid,
        name="Legacy Coexistence",
        stop_on_reply=True,
        paused=False,
        status="active",
        approval_status="APPROVED",
        config_version=1,
        approved_version=1,
        sending_hours_start="00:00",
        sending_hours_end="23:59",
        sending_days=[0, 1, 2, 3, 4, 5, 6],
    )
    lead = Lead(owner_id=uid, email="buyer@enterprise.com", name="Pat")
    session.add_all([ga, camp, lead])
    await session.flush()

    cl = CampaignLead(campaign_id=camp.id, lead_id=lead.id, enrollment_status="active")
    seq1 = Sequence(campaign_id=camp.id, position=1, subject="Hi Pat", body="Checking in", wait_days_after_previous=0)
    session.add_all([cl, seq1, CampaignInbox(campaign_id=camp.id, inbox_id=inbox.id)])
    await session.flush()

    slot1 = QueueSlot(
        campaign_lead_id=cl.id,
        inbox_id=inbox.id,
        sequence_index=1,
        scheduled_date=utcnow() - timedelta(minutes=1),
        position_in_day=1,
    )
    session.add(slot1)
    await session.commit()
    slot1_id = slot1.id
    inbox_id = inbox.id
    lead_id = lead.id

    captured: list[dict] = []

    def _fake_send_email(**kwargs):
        captured.append(kwargs)
        return SendResult(message_id="<leg-out-1@gmail.com>", thread_id="gm-leg-thread-1", gmail_message_id="gm-leg-1")

    monkeypatch.setattr("app.jobs.send_email", _fake_send_email)
    await send_slot_job(slot1_id)

    assert len(captured) == 1
    reply_to_addr = captured[0]["reply_to_email"]
    assert reply_to_addr and reply_to_addr.startswith("r+") and reply_to_addr.endswith("@reply.sellgym.in")

    # 1. Cloudflare inbound delivers the reply first
    cf_payload = json.dumps({
        "event_id": "cf-leg-evt-1",
        "from": "Pat <buyer@enterprise.com>",
        "to": reply_to_addr,
        "subject": "Re: Hi Pat",
        "message_id": "<shared-reply-msg@enterprise.com>",
        "in_reply_to": "<leg-out-1@gmail.com>",
        "text": "Sure, send calendar link.",
    }).encode()
    cf_resp = client.post(
        "/api/inbound/reply",
        content=cf_payload,
        headers={**_sign_webhook(cf_payload), "Content-Type": "application/json"},
    )
    assert cf_resp.status_code == 200
    await run_durable_job_worker()

    # 2. Legacy Gmail sync subsequently sees the exact same RFC Message-Id via Gmail API
    _row, created = await _upsert_message_from_gmail(
        session,
        inbox_id=inbox_id,
        gmail_message={
            "id": "gmail-api-hex-999",
            "threadId": "gm-leg-thread-1",
            "internalDate": str(int(utcnow().timestamp() * 1000)),
            "snippet": "Sure, send calendar link.",
            "labelIds": ["INBOX", "UNREAD"],
            "payload": {
                "mimeType": "text/plain",
                "headers": [
                    {"name": "From", "value": "Pat <buyer@enterprise.com>"},
                    {"name": "To", "value": "legacy@gmail.com"},
                    {"name": "Subject", "value": "Re: Hi Pat"},
                    {"name": "Message-Id", "value": "<shared-reply-msg@enterprise.com>"},
                ],
                "body": {"data": base64.urlsafe_b64encode(b"Sure, send calendar link.").decode("ascii")},
            },
        },
        include_body=True,
    )
    await session.commit()
    assert created is False

    msgs = (
        await session.execute(
            select(GmailMessage).where(GmailMessage.inbox_id == inbox_id, GmailMessage.thread_id == "gm-leg-thread-1")
        )
    ).scalars().all()
    # Only 2 messages: 1 outbound + 1 reply (NO duplicate reply!)
    assert len(msgs) == 2
    notifs = (
        await session.execute(
            select(Notification).where(Notification.user_id == uid, Notification.event_type == "lead.replied")
        )
    ).scalars().all()
    assert len(notifs) == 1
    assert (await session.execute(select(LeadReply).where(LeadReply.lead_id == lead_id))).scalar_one_or_none() is not None
