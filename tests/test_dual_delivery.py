"""Comprehensive test suite for Durable Dual Delivery (Unibox + Client Gmail Inbox).

Covers:
- TEST A: Normal inbound reply -> Unibox + Gmail forward via relay (original subject, body, Reply-To, headers)
- TEST B: Cross-tenant isolation (two customers, each receives only their own reply in their own Gmail & Unibox)
- TEST C: Duplicate protection (Worker retries, SMTP redelivery, missing/reused Message-IDs)
- TEST D: Partial failure independence (Gmail fail preserves Unibox + retries Gmail only; Unibox fail does not repeat Gmail)
- TEST E: Plain text, HTML, and binary/inline attachments preserved into forwarded Gmail delivery
- TEST F: Follow-up cancellation on reply (no further email sent to prospect)
- Admin inspection & retry endpoints (/api/admin/inbound-deliveries)
"""
from __future__ import annotations

import base64
import email
import email.policy
import hashlib
import hmac
import json
import time
from datetime import timedelta
from email.message import EmailMessage

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app import login_rate_limit, setup_code
from app.durable_jobs import run_durable_job_worker
from app.inbound_forwarder import ForwardDeliveryResult
from app.models import (
    Campaign,
    CampaignInbox,
    CampaignLead,
    GmailAccount,
    GmailMessage,
    InboundForwardOutbox,
    InboundWebhookEvent,
    Inbox,
    Lead,
    LeadReply,
    QueueSlot,
    Sequence,
)
from app.reply_routing import create_reply_routing_token
from app.sender import SendResult
from app.settings_manager import settings
from app.time import utcnow

WEBHOOK_SECRET = "dual-delivery-test-secret-1234567890"


def _sign(body_bytes: bytes) -> dict[str, str]:
    stamp = str(int(time.time()))
    sig = hmac.new(WEBHOOK_SECRET.encode("utf-8"), f"{stamp}.".encode("utf-8") + body_bytes, hashlib.sha256).hexdigest()
    return {
        "X-SellGym-Provider": "cloudflare",
        "X-SellGym-Timestamp": stamp,
        "X-SellGym-Signature": f"sha256={sig}",
        "Content-Type": "application/json",
    }


def _make_mime_with_attachments(
    *,
    from_addr: str,
    to_addr: str,
    subject: str,
    text_body: str,
    html_body: str | None = None,
    message_id: str | None = "<msg-1@prospect.io>",
    in_reply_to: str | None = "<out-camp-1@client.com>",
    date_header: str = "Tue, 23 Dec 2026 10:15:00 +0000",
    attachment: tuple[str, bytes, str] | None = None,
    inline_image: tuple[str, bytes, str, str] | None = None,
    extra_received: str | None = None,
) -> bytes:
    msg = EmailMessage(policy=email.policy.SMTP)
    msg["From"] = from_addr
    msg["To"] = to_addr
    msg["Subject"] = subject
    msg["Date"] = date_header
    if message_id:
        msg["Message-ID"] = message_id
    if in_reply_to:
        msg["In-Reply-To"] = in_reply_to
        msg["References"] = in_reply_to
    if extra_received:
        msg["Received"] = extra_received

    msg.set_content(text_body)
    if html_body:
        msg.add_alternative(html_body, subtype="html")
        if inline_image:
            fn, data, ctype, cid = inline_image
            mt, _, st = ctype.partition("/")
            msg.get_payload()[1].add_related(data, maintype=mt, subtype=st, cid=f"<{cid}>", filename=fn)
    if attachment:
        fn, data, ctype = attachment
        mt, _, st = ctype.partition("/")
        msg.add_attachment(data, maintype=mt, subtype=st, filename=fn)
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
    monkeypatch.setenv("BREVO_API_KEY", "test-brevo-key")
    monkeypatch.setenv("SELLGYM_FORWARD_FROM_EMAIL", "replies@sellgym.in")
    setup_code.reset_for_tests()
    login_rate_limit.reset_for_tests()
    monkeypatch.setattr(auth_routes, "AsyncSessionLocal", adb.AsyncSessionLocal)
    monkeypatch.setattr(settings, "test_mode", False)
    yield TestClient(app)
    setup_code.reset_for_tests()
    login_rate_limit.reset_for_tests()


def _bootstrap_admin_and_users(client: TestClient):
    r0 = client.post(
        "/api/auth/register",
        json={
            "username": "root_admin",
            "email": "ct.shaileshpatel@gmail.com",
            "password": "Password1",
            "setup_code": "TEST-SETUP-CODE",
        },
    )
    assert r0.status_code == 201
    r0_login = client.post(
        "/api/auth/login",
        json={"username": "root_admin", "password": "Password1"},
    )
    assert r0_login.status_code == 200
    admin_hdr = {"Authorization": f"Bearer {r0_login.json()['access_token']}"}

    r1 = client.post(
        "/api/auth/signup",
        json={"username": "cust1", "email": "cust1@sellgym.in", "password": "Password1"},
    )
    assert r1.status_code == 201
    h1 = {"Authorization": f"Bearer {r1.json()['access_token']}"}
    u1 = client.get("/api/auth/me", headers=h1).json()["id"]

    r2 = client.post(
        "/api/auth/signup",
        json={"username": "cust2", "email": "cust2@sellgym.in", "password": "Password1"},
    )
    assert r2.status_code == 201
    h2 = {"Authorization": f"Bearer {r2.json()['access_token']}"}
    u2 = client.get("/api/auth/me", headers=h2).json()["id"]
    return admin_hdr, (h1, int(u1)), (h2, int(u2))


@pytest.mark.asyncio
async def test_dual_delivery_normal_attachments_and_followup_stop(client, session, monkeypatch):
    """TEST A, E, F: Campaign send -> prospect reply with HTML + PDF attachment -> Unibox + Gmail forward + follow-up stop."""
    from app import database as adb
    from app.jobs import run_send_job

    admin_hdr, (h1, u1), _ = _bootstrap_admin_and_users(client)
    inbox = Inbox(owner_id=u1, email="client1.sales@gmail.com", display_name="Client 1", provider="gmail", wait_minutes_between=0)
    session.add(inbox)
    await session.flush()

    ga = GmailAccount(
        inbox_id=inbox.id,
        google_email="client1.sales@gmail.com",
        access_token="acc-1",
        refresh_token="ref-1",
        scopes="https://www.googleapis.com/auth/gmail.send openid email",
    )
    camp = Campaign(
        owner_id=u1,
        name="Dual Delivery Camp",
        stop_on_reply=True,
        paused=False,
        status="active",
        approval_status="APPROVED",
        approved_version=1,
        sending_hours_start="00:00",
        sending_hours_end="23:59",
        sending_days=[0, 1, 2, 3, 4, 5, 6],
    )
    lead = Lead(owner_id=u1, email="buyer@prospect.co", name="Alex Buyer")
    session.add_all([ga, camp, lead])
    await session.flush()

    cl = CampaignLead(campaign_id=camp.id, lead_id=lead.id, enrollment_status="active")
    seq1 = Sequence(campaign_id=camp.id, position=1, subject="Intro Proposal", body="Hi Alex", wait_days_after_previous=0)
    seq2 = Sequence(campaign_id=camp.id, position=2, subject="Follow Up 2", body="Still interested?", wait_days_after_previous=2)
    session.add_all([cl, seq1, seq2, CampaignInbox(campaign_id=camp.id, inbox_id=inbox.id)])
    await session.flush()

    cl_id = cl.id
    inbox_id = inbox.id
    lead_id = lead.id
    now = utcnow()
    session.add_all([
        QueueSlot(campaign_lead_id=cl.id, inbox_id=inbox.id, sequence_index=1, scheduled_date=now - timedelta(minutes=1), position_in_day=1),
        QueueSlot(campaign_lead_id=cl.id, inbox_id=inbox.id, sequence_index=2, scheduled_date=now + timedelta(days=2), position_in_day=1),
    ])
    await session.commit()

    campaign_sends: list[dict] = []
    monkeypatch.setattr("app.jobs.AsyncSessionLocal", adb.AsyncSessionLocal)
    monkeypatch.setattr(
        "app.jobs.send_email",
        lambda **kw: (campaign_sends.append(kw) or SendResult(message_id="<out-camp-1@client.com>", thread_id="th-dual-1")),
    )
    await run_send_job()
    assert len(campaign_sends) == 1
    reply_to_addr = campaign_sends[0]["reply_to_email"]
    assert reply_to_addr.startswith("r+") and reply_to_addr.endswith("@reply.sellgym.in")

    # Capture HTTPS relay (Brevo) call performed by durable Gmail forwarder
    relay_requests: list[dict] = []

    class _MockHttpxResp:
        status_code = 201
        content = b'{"messageId":"<brevo-fwd-1@relay>"}'
        text = '{"messageId":"<brevo-fwd-1@relay>"}'

        def json(self):
            return {"messageId": "<brevo-fwd-1@relay>"}

    class _MockHttpxClient:
        def __init__(self, *a, **kw):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def post(self, url, headers=None, json=None):
            relay_requests.append({"url": url, "headers": headers, "json": json})
            return _MockHttpxResp()

    monkeypatch.setattr("app.inbound_forwarder.httpx.Client", _MockHttpxClient)

    pdf_bytes = b"%PDF-1.4\n%fake-pdf-content\n%%EOF"
    png_bytes = b"\x89PNG\r\n\x1a\nfake-inline-png"
    raw_mime = _make_mime_with_attachments(
        from_addr="Alex Buyer <buyer@prospect.co>",
        to_addr=reply_to_addr,
        subject="Re: Intro Proposal",
        text_body="Sounds great — see attached NDA.",
        html_body='<p>Sounds great &mdash; see attached NDA.</p><img src="cid:logo123">',
        message_id="<prospect-reply-100@prospect.co>",
        in_reply_to="<out-camp-1@client.com>",
        attachment=("nda.pdf", pdf_bytes, "application/pdf"),
        inline_image=("logo.png", png_bytes, "image/png", "logo123"),
    )
    payload_bytes = json.dumps({
        "event_id": "r+abc:prospect-reply-100",
        "from": "Alex Buyer <buyer@prospect.co>",
        "to": reply_to_addr,
        "raw_mime_b64": base64.b64encode(raw_mime).decode("ascii"),
    }).encode("utf-8")

    resp = client.post("/api/inbound/reply", content=payload_bytes, headers=_sign(payload_bytes))
    assert resp.status_code == 200
    body = resp.json()
    assert body["unibox_status"] == "delivered"

    # Drain durable worker if background task ran or queued
    await run_durable_job_worker()

    # Verify ONLY 1 forwarded email was sent, strictly to client1.sales@gmail.com (never to prospect!)
    assert len(relay_requests) == 1
    sent_json = relay_requests[0]["json"]
    assert sent_json["to"] == [{"email": "client1.sales@gmail.com"}]
    assert sent_json["sender"]["email"] == "replies@sellgym.in"
    assert "Alex Buyer (buyer@prospect.co)" in sent_json["sender"]["name"]
    assert sent_json["replyTo"] == {"email": "buyer@prospect.co", "name": "Alex Buyer"}
    assert sent_json["subject"] == "Re: Intro Proposal"
    assert "Sounds great" in sent_json["textContent"]
    assert "<p>Sounds great" in sent_json["htmlContent"]
    assert sent_json["headers"]["In-Reply-To"] == "<out-camp-1@client.com>"
    assert "<out-camp-1@client.com>" in sent_json["headers"]["References"]
    assert sent_json["headers"]["X-SellGym-Original-Message-ID"] == "<prospect-reply-100@prospect.co>"
    att_names = {a["name"]: base64.b64decode(a["content"]) for a in sent_json["attachment"]}
    assert att_names["nda.pdf"] == pdf_bytes
    assert att_names["logo.png"] == png_bytes

    # Confirm no second outbound campaign send fires after prospect replied
    await run_send_job()
    assert len(campaign_sends) == 1

    session.expire_all()
    rem_slots = (await session.execute(select(QueueSlot).where(QueueSlot.campaign_lead_id == cl_id))).scalars().all()
    assert rem_slots == []
    assert (await session.execute(select(LeadReply).where(LeadReply.lead_id == lead_id))).scalar_one_or_none() is not None

    # Outbox payload should be wiped once both Unibox & Gmail delivered
    ev = (await session.execute(select(InboundWebhookEvent).where(InboundWebhookEvent.inbox_id == inbox_id))).scalar_one()
    assert ev.unibox_status == "delivered"
    assert ev.gmail_forward_status == "delivered"
    assert ev.recipient_email == "client1.sales@gmail.com"
    ob = (await session.execute(select(InboundForwardOutbox).where(InboundForwardOutbox.inbound_event_id == ev.id))).scalar_one()
    assert ob.encrypted_payload is None

    # Unibox also shows reply
    th = client.get(f"/api/unibox/threads/th-dual-1?inbox_id={inbox_id}", headers=h1)
    assert th.status_code == 200
    assert len(th.json()["messages"]) == 2

    # Admin delivery telemetry reflects delivered_both == 1
    adm = client.get("/api/admin/inbound-deliveries", headers=admin_hdr)
    assert adm.status_code == 200
    assert adm.json()["summary"]["delivered_both"] == 1


@pytest.mark.asyncio
async def test_cross_tenant_isolation_and_spoofed_destination_ignored(client, session, monkeypatch):
    """TEST B: Two customers with separate Gmail inboxes; spoofed headers cannot cross-deliver."""
    _, (h1, u1), (h2, u2) = _bootstrap_admin_and_users(client)

    inb1 = Inbox(owner_id=u1, email="owner1@gmail.com", provider="gmail")
    inb2 = Inbox(owner_id=u2, email="owner2@gmail.com", provider="gmail")
    session.add_all([inb1, inb2])
    await session.flush()
    session.add_all([
        GmailAccount(inbox_id=inb1.id, google_email="owner1@gmail.com", access_token="a1", refresh_token="r1", scopes="https://www.googleapis.com/auth/gmail.send"),
        GmailAccount(inbox_id=inb2.id, google_email="owner2@gmail.com", access_token="a2", refresh_token="r2", scopes="https://www.googleapis.com/auth/gmail.send"),
    ])
    c1 = Campaign(owner_id=u1, name="C1", stop_on_reply=True)
    c2 = Campaign(owner_id=u2, name="C2", stop_on_reply=True)
    l1 = Lead(owner_id=u1, email="lead1@prospect.com", name="Lead 1")
    l2 = Lead(owner_id=u2, email="lead2@prospect.com", name="Lead 2")
    session.add_all([c1, c2, l1, l2])
    await session.flush()

    _, tok1 = await create_reply_routing_token(session, owner_id=u1, inbox_id=inb1.id, lead_id=l1.id, campaign_id=c1.id, thread_id="th-t1")
    _, tok2 = await create_reply_routing_token(session, owner_id=u2, inbox_id=inb2.id, lead_id=l2.id, campaign_id=c2.id, thread_id="th-t2")
    await session.commit()

    delivered: list[tuple[str, str]] = []

    def _fake_fwd(*, destination_email: str, event_id: int, outbox_data: dict):
        delivered.append((destination_email, outbox_data["subject"]))
        return ForwardDeliveryResult(True, "brevo", message_id=f"fwd-{event_id}")

    monkeypatch.setattr("app.inbound_forwarder.forward_original_reply_sync", _fake_fwd)

    # Even if attacker injects owner2@gmail.com into To/Delivered-To alongside tok1,
    # token resolution strictly delivers ONLY to owner1@gmail.com (Tenant 1).
    p1 = json.dumps({
        "event_id": "t1:shared-mid",
        "from": "lead1@prospect.com",
        "to": [tok1, "owner2@gmail.com"],
        "delivered_to": "attacker@evil.com",
        "message_id": "<reused-mid@mail>",
        "subject": "Tenant 1 Reply",
        "text": "Reply for tenant 1",
    }).encode()
    p2 = json.dumps({
        "event_id": "t2:shared-mid",
        "from": "lead2@prospect.com",
        "to": tok2,
        "message_id": "<reused-mid@mail>",
        "subject": "Tenant 2 Reply",
        "text": "Reply for tenant 2",
    }).encode()

    assert client.post("/api/inbound/reply", content=p1, headers=_sign(p1)).status_code == 200
    assert client.post("/api/inbound/reply", content=p2, headers=_sign(p2)).status_code == 200
    await run_durable_job_worker()

    assert ("owner1@gmail.com", "Tenant 1 Reply") in delivered
    assert ("owner2@gmail.com", "Tenant 2 Reply") in delivered
    assert all(dest != "attacker@evil.com" for dest, _ in delivered)
    assert len(delivered) == 2

    # Unibox tenant isolation check
    assert client.get(f"/api/unibox/threads/th-t1?inbox_id={inb1.id}", headers=h2).status_code in (403, 404)
    assert client.get(f"/api/unibox/threads/th-t2?inbox_id={inb2.id}", headers=h1).status_code in (403, 404)


@pytest.mark.asyncio
async def test_duplicate_protection_smtp_redelivery_and_missing_message_id(client, session, monkeypatch):
    """TEST C: SMTP redelivery with different Received headers & missing Message-ID must deduplicate."""
    _, (_h1, u1), _ = _bootstrap_admin_and_users(client)
    inb = Inbox(owner_id=u1, email="dedup@gmail.com", provider="gmail")
    camp = Campaign(owner_id=u1, name="Dedup Camp")
    lead = Lead(owner_id=u1, email="dup@prospect.io", name="Dup")
    session.add_all([inb, camp, lead])
    await session.flush()
    session.add(GmailAccount(inbox_id=inb.id, google_email="dedup@gmail.com", access_token="a", refresh_token="r", scopes="https://www.googleapis.com/auth/gmail.send"))
    _, tok_addr = await create_reply_routing_token(session, owner_id=u1, inbox_id=inb.id, lead_id=lead.id, campaign_id=camp.id, thread_id="th-dup")
    await session.commit()
    inb_id = inb.id

    fwd_calls: list[str] = []
    monkeypatch.setattr(
        "app.inbound_forwarder.forward_original_reply_sync",
        lambda **kw: (fwd_calls.append(kw["destination_email"]) or ForwardDeliveryResult(True, "brevo", "m1")),
    )

    # First delivery (missing Message-ID!)
    raw1 = _make_mime_with_attachments(
        from_addr="dup@prospect.io",
        to_addr=tok_addr,
        subject="Re: Intro",
        text_body="Same reply content",
        message_id=None,
        extra_received="from mx1.example by cf.example id 1",
    )
    b1 = json.dumps({"event_id": "worker-1", "to": tok_addr, "raw_mime_b64": base64.b64encode(raw1).decode("ascii")}).encode()
    r1 = client.post("/api/inbound/reply", content=b1, headers=_sign(b1))
    assert r1.status_code == 200
    await run_durable_job_worker()

    # Exact Worker retry
    r1_dup = client.post("/api/inbound/reply", content=b1, headers=_sign(b1))
    assert r1_dup.status_code == 200
    assert r1_dup.json()["status"] == "duplicate"

    # SMTP redelivery with a different Received header & different Worker event_id
    raw2 = _make_mime_with_attachments(
        from_addr="dup@prospect.io",
        to_addr=tok_addr,
        subject="Re: Intro",
        text_body="Same reply content",
        message_id=None,
        extra_received="from mx2.example by cf.example id 2",
    )
    b2 = json.dumps({"event_id": "worker-2", "to": tok_addr, "raw_mime_b64": base64.b64encode(raw2).decode("ascii")}).encode()
    r2 = client.post("/api/inbound/reply", content=b2, headers=_sign(b2))
    assert r2.status_code == 200
    assert r2.json()["status"] == "duplicate"

    await run_durable_job_worker()
    assert len(fwd_calls) == 1
    msgs = (await session.execute(select(GmailMessage).where(GmailMessage.inbox_id == inb_id, GmailMessage.thread_id == "th-dup"))).scalars().all()
    assert len(msgs) == 1


@pytest.mark.asyncio
async def test_partial_failure_gmail_and_unibox_independent_retry(client, session, monkeypatch):
    """TEST D:
    1) Gmail failure keeps Unibox intact + retries ONLY Gmail forward.
    2) Unibox failure retries ONLY Unibox without repeating an already-succeeded Gmail forward.
    """
    admin_hdr, (_h1, u1), _ = _bootstrap_admin_and_users(client)
    inb = Inbox(owner_id=u1, email="partial@gmail.com", provider="gmail")
    camp = Campaign(owner_id=u1, name="Partial Camp")
    lead = Lead(owner_id=u1, email="p@prospect.io", name="P")
    session.add_all([inb, camp, lead])
    await session.flush()
    session.add(GmailAccount(inbox_id=inb.id, google_email="partial@gmail.com", access_token="a", refresh_token="r", scopes="https://www.googleapis.com/auth/gmail.send"))
    _, tok_a = await create_reply_routing_token(session, owner_id=u1, inbox_id=inb.id, lead_id=lead.id, campaign_id=camp.id, thread_id="th-part-a")
    _, tok_b = await create_reply_routing_token(session, owner_id=u1, inbox_id=inb.id, lead_id=lead.id, campaign_id=camp.id, thread_id="th-part-b")
    await session.commit()
    inb_id = inb.id

    # --- Case 1: Gmail fails transiently, Unibox succeeds ---
    should_fail_gmail = {"flag": True}
    fwd_attempts: list[str] = []

    def _flaky_fwd(**kw):
        fwd_attempts.append(kw["destination_email"])
        if should_fail_gmail["flag"]:
            return ForwardDeliveryResult(False, "brevo", error="503 upstream timeout", transient=True)
        return ForwardDeliveryResult(True, "brevo", message_id="ok-after-retry")

    monkeypatch.setattr("app.inbound_forwarder.forward_original_reply_sync", _flaky_fwd)

    p_a = json.dumps({
        "event_id": "part-a-1",
        "from": "p@prospect.io",
        "to": tok_a,
        "message_id": "<part-a@prospect.io>",
        "subject": "Part A",
        "text": "Test partial Gmail failure",
    }).encode()
    res_a = client.post("/api/inbound/reply", content=p_a, headers=_sign(p_a))
    assert res_a.status_code == 200
    ev_a_id = res_a.json()["event_id"]

    # Unibox already received the message even though Gmail forward failed!
    ev_a = await session.get(InboundWebhookEvent, ev_a_id)
    assert ev_a.unibox_status == "delivered"
    assert ev_a.gmail_forward_status == "failed"
    assert len((await session.execute(select(GmailMessage).where(GmailMessage.inbox_id == inb_id, GmailMessage.thread_id == "th-part-a"))).scalars().all()) == 1

    # Admin lists failed deliveries -> sees event A -> resolves outage & clicks Retry
    failed_list = client.get("/api/admin/inbound-deliveries?status=failed", headers=admin_hdr)
    assert failed_list.status_code == 200
    assert any(item["id"] == ev_a_id for item in failed_list.json()["items"])

    should_fail_gmail["flag"] = False
    retry_a = client.post(f"/api/admin/inbound-deliveries/{ev_a_id}/retry", json={"target": "auto"}, headers=admin_hdr)
    assert retry_a.status_code == 200
    assert retry_a.json()["ok"] is True
    assert retry_a.json()["unibox_retried"] is False
    assert retry_a.json()["gmail_retried"] is True
    assert retry_a.json()["gmail_forward_status"] == "delivered"
    # Unibox still has exactly 1 message (never duplicated!)
    assert len((await session.execute(select(GmailMessage).where(GmailMessage.inbox_id == inb_id, GmailMessage.thread_id == "th-part-a"))).scalars().all()) == 1

    # --- Case 2: Unibox fails initially, then recovers without duplicating Gmail ---
    from app.routers import inbound as inbound_mod

    orig_process_unibox = inbound_mod._process_unibox_inbound
    fail_unibox = {"flag": True}

    async def _flaky_unibox(*args, **kwargs):
        if fail_unibox["flag"]:
            raise RuntimeError("Simulated DB lock timeout in Unibox")
        return await orig_process_unibox(*args, **kwargs)

    monkeypatch.setattr("app.routers.inbound._process_unibox_inbound", _flaky_unibox)

    p_b = json.dumps({
        "event_id": "part-b-1",
        "from": "p@prospect.io",
        "to": tok_b,
        "message_id": "<part-b@prospect.io>",
        "subject": "Part B",
        "text": "Test partial Unibox failure",
    }).encode()
    res_b1 = client.post("/api/inbound/reply", content=p_b, headers=_sign(p_b))
    assert res_b1.status_code == 500

    session.expire_all()
    ev_b = (await session.execute(select(InboundWebhookEvent).where(InboundWebhookEvent.external_event_id == "part-b-1"))).scalar_one()
    assert ev_b.unibox_status == "failed"

    # Simulate scenario where Gmail delivery completed beforehand; retrying Unibox must NOT re-forward to Gmail
    fwd_before = len(fwd_attempts)
    ev_b.gmail_forward_status = "delivered"
    ev_b.gmail_forward_message_id = "already-sent-1"
    await session.commit()

    fail_unibox["flag"] = False
    retry_b = client.post(f"/api/admin/inbound-deliveries/{ev_b.id}/retry", json={"target": "auto"}, headers=admin_hdr)
    assert retry_b.status_code == 200
    assert retry_b.json()["unibox_retried"] is True
    assert retry_b.json()["gmail_retried"] is False
    assert retry_b.json()["unibox_status"] == "delivered"
    assert len(fwd_attempts) == fwd_before  # Gmail delivery was NOT repeated!
    assert len((await session.execute(select(GmailMessage).where(GmailMessage.inbox_id == inb_id, GmailMessage.thread_id == "th-part-b"))).scalars().all()) == 1
