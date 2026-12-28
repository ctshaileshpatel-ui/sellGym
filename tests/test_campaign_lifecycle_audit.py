"""End-to-end production lifecycle & regression tests for sellGym fixes and email safety."""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
from datetime import datetime, timedelta
from email.message import EmailMessage

import httpx
import pytest
from sqlalchemy import func, select

from app import time as time_provider
from app.auth import get_current_user
from app.database import get_db
from app.main import app
from app.models import (
    Campaign,
    CampaignInbox,
    CampaignLead,
    EmailLog,
    GmailAccount,
    GmailMessage,
    Lead,
    LeadReply,
    QueueSlot,
    Sequence,
    User,
)
from app.reply_routing import create_reply_routing_token
from app.sender import SendFailure, SendResult, _send_via_gmail
from app.settings_manager import settings
from tests.conftest import (
    make_campaign,
    make_campaign_inbox,
    make_campaign_lead,
    make_inbox,
    make_lead,
    make_queue_slot,
    make_sequence,
)


async def _make_user(session, email: str, *, is_admin: bool = False) -> User:
    now = time_provider.utcnow()
    u = User(
        username=email,
        email=email,
        password_hash="x",
        role="admin" if is_admin else "user",
        is_admin=is_admin,
        is_active=True,
        plan_tier="admin_unlimited" if is_admin else "solo_monthly",
        plan_started_at=now - timedelta(days=1),
        plan_expires_at=None if is_admin else (now + timedelta(days=29)),
    )
    session.add(u)
    await session.flush()
    return u


def _sign(body: bytes, secret: str) -> dict[str, str]:
    ts = str(int(time.time()))
    sig = hmac.new(secret.encode("utf-8"), f"{ts}.".encode("utf-8") + body, hashlib.sha256).hexdigest()
    return {
        "Content-Type": "application/json",
        "X-SellGym-Provider": "cloudflare",
        "X-SellGym-Timestamp": ts,
        "X-SellGym-Signature": f"sha256={sig}",
    }


def _mime_b64(from_addr: str, to_addr: str, subject: str, body: str, msg_id: str) -> str:
    m = EmailMessage()
    m["From"] = from_addr
    m["To"] = to_addr
    m["Subject"] = subject
    m["Message-ID"] = msg_id
    m.set_content(body)
    return base64.b64encode(m.as_bytes()).decode("ascii")


@pytest.mark.asyncio
async def test_sync_csv_import_endpoint_works_after_leads_data_fix(session, monkeypatch):
    """Regression: POST /api/campaigns/{id}/leads/import must not crash with NameError('leads_data')."""
    owner = await _make_user(session, "csv-owner@test.com")
    inbox = await make_inbox(session, email="sender-csv@test.com")
    inbox.owner_id = owner.id
    campaign = await make_campaign(session, name="CSV Import Regression")
    campaign.owner_id = owner.id
    await make_campaign_inbox(session, campaign.id, inbox.id)
    await make_sequence(session, campaign.id, position=0)
    await session.flush()

    monkeypatch.setattr("app.routers.campaigns._detect_providers_background", lambda *a, **kw: None)

    async def _ov_user():
        return owner

    async def _ov_db():
        yield session

    app.dependency_overrides[get_current_user] = _ov_user
    app.dependency_overrides[get_db] = _ov_db
    try:
        csv_bytes = b"email,name\nalice@example.com,Alice\nbob@example.com,Bob\n"
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            res = await client.post(
                f"/api/campaigns/{campaign.id}/leads/import",
                files={"file": ("leads.csv", csv_bytes, "text/csv")},
            )
            assert res.status_code == 200, res.text
            data = res.json()
            assert data["ok"] is True
            assert data["added"] == 2
            assert data["total_rows"] == 2
    finally:
        app.dependency_overrides.pop(get_current_user, None)
        app.dependency_overrides.pop(get_db, None)


@pytest.mark.asyncio
async def test_inbound_edge_cases_paused_campaign_multi_reply_and_security(session, monkeypatch):
    """Verify invalid signature (401), malformed MIME (400), unknown token (202),
    duplicate webhook (200 duplicate), reply on paused campaign, and multiple replies."""
    secret = "audit-webhook-secret-9876543210"
    monkeypatch.setenv("SELLGYM_INBOUND_WEBHOOK_SECRET", secret)
    monkeypatch.setenv("SELLGYM_INBOUND_REPLY_DOMAIN", "reply.sellgym.in")
    monkeypatch.setattr(settings, "test_mode", False)

    owner = await _make_user(session, "inbound-owner@test.com")
    inbox = await make_inbox(session, email="client@gmail.com")
    inbox.owner_id = owner.id
    inbox.dual_delivery_enabled = False
    campaign = await make_campaign(session, name="Paused Campaign")
    campaign.owner_id = owner.id
    campaign.paused = True
    campaign.stop_on_reply = True
    await make_sequence(session, campaign.id, position=0)
    await make_sequence(session, campaign.id, position=1, wait_days_after_previous=2)

    lead = await make_lead(session, email="prospect@acme.test", name="Prospect")
    lead.owner_id = owner.id
    cl = await make_campaign_lead(session, campaign.id, lead.id)
    cl.enrollment_status = "contacted"
    elog = EmailLog(
        lead_id=lead.id,
        campaign_id=campaign.id,
        inbox_id=inbox.id,
        sequence_index=0,
        subject="Intro",
        body="Hi",
        message_id="<out-paused-1@mail.test>",
        thread_id="thr-paused-1",
    )
    session.add(elog)
    await session.flush()
    await make_queue_slot(
        session,
        cl.id,
        inbox.id,
        sequence_index=1,
        scheduled_date=time_provider.now() + timedelta(days=2),
    )
    _row, reply_addr = await create_reply_routing_token(
        session,
        owner_id=owner.id,
        inbox_id=inbox.id,
        lead_id=lead.id,
        campaign_id=campaign.id,
        email_log_id=elog.id,
        thread_id="thr-paused-1",
        outbound_message_id="<out-paused-1@mail.test>",
    )
    await session.commit()

    async def _ov_db():
        yield session

    app.dependency_overrides[get_db] = _ov_db
    try:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            # 1. Invalid signature -> 401
            bad = await client.post(
                "/api/inbound/reply",
                content=b"{}",
                headers={"X-SellGym-Provider": "cloudflare", "X-SellGym-Timestamp": str(int(time.time())), "X-SellGym-Signature": "sha256=deadbeef"},
            )
            assert bad.status_code == 401

            # 2. Malformed MIME -> 400
            malformed = json.dumps({
                "event_id": "evt-malformed-1",
                "to": reply_addr,
                "raw_mime_b64": "!!!not-base64!!!",
            }).encode("utf-8")
            bad_mime = await client.post("/api/inbound/reply", content=malformed, headers=_sign(malformed, secret))
            assert bad_mime.status_code == 400

            # 3. Unknown reply token -> 202 ignored
            unk_raw = json.dumps({
                "event_id": "evt-unknown-1",
                "from": "prospect@acme.test",
                "to": "r+UnknownToken1234567890@reply.sellgym.in",
                "raw_mime_b64": _mime_b64("prospect@acme.test", "r+UnknownToken1234567890@reply.sellgym.in", "Re: Hi", "Unknown", "<unk-1@acme.test>"),
            }).encode("utf-8")
            unk_res = await client.post("/api/inbound/reply", content=unk_raw, headers=_sign(unk_raw, secret))
            assert unk_res.status_code == 202
            assert unk_res.json()["status"] == "ignored"

            # 4. Valid reply while campaign is paused -> processed, Unibox message saved, pending follow-up slot cancelled
            rep1 = json.dumps({
                "event_id": "evt-rep-1",
                "from": "prospect@acme.test",
                "to": reply_addr,
                "message_id": "<rep-msg-1@acme.test>",
                "raw_mime_b64": _mime_b64("prospect@acme.test", reply_addr, "Re: Intro", "Interested, thanks.", "<rep-msg-1@acme.test>"),
            }).encode("utf-8")
            r1 = await client.post("/api/inbound/reply", content=rep1, headers=_sign(rep1, secret))
            assert r1.status_code == 200, r1.text

            # 5. Exact duplicate replay -> 200 duplicate
            r_dup = await client.post("/api/inbound/reply", content=rep1, headers=_sign(rep1, secret))
            assert r_dup.status_code == 200
            assert r_dup.json()["status"] == "duplicate"

            # 6. Second distinct reply in same conversation -> processed, 2 GmailMessages, 1 LeadReply
            rep2 = json.dumps({
                "event_id": "evt-rep-2",
                "from": "prospect@acme.test",
                "to": reply_addr,
                "message_id": "<rep-msg-2@acme.test>",
                "raw_mime_b64": _mime_b64("prospect@acme.test", reply_addr, "Re: Intro", "Here is my phone number too.", "<rep-msg-2@acme.test>"),
            }).encode("utf-8")
            r2 = await client.post("/api/inbound/reply", content=rep2, headers=_sign(rep2, secret))
            assert r2.status_code == 200

        remaining_slots = await session.scalar(
            select(func.count(QueueSlot.id)).where(QueueSlot.campaign_lead_id == cl.id)
        )
        assert remaining_slots == 0
        reply_rows = await session.scalar(
            select(func.count(LeadReply.id)).where(LeadReply.lead_id == lead.id, LeadReply.campaign_id == campaign.id)
        )
        assert reply_rows == 1
        msgs = await session.scalar(
            select(func.count(GmailMessage.message_id)).where(
                GmailMessage.inbox_id == inbox.id, GmailMessage.thread_id == "thr-paused-1"
            )
        )
        assert msgs == 2
    finally:
        app.dependency_overrides.pop(get_db, None)


def test_gmail_sender_handles_429_400_and_scope_errors(monkeypatch):
    """Verify _send_via_gmail error classification:
    429/503 -> transient None (retained for retry),
    400 -> SendFailure(bounce),
    403 insufficientPermissions -> SendFailure(permission_denied)."""
    from googleapiclient.errors import HttpError

    class _FakeResp:
        def __init__(self, status: int, reason: str = "Err"):
            self.status = status
            self.reason = reason

    class _FakeExec:
        def __init__(self, exc):
            self._exc = exc

        def execute(self, num_retries=0):
            raise self._exc

    class _FakeService:
        def __init__(self, exc):
            self._exc = exc

        def users(self):
            return self

        def messages(self):
            return self

        def send(self, userId, body):
            return _FakeExec(self._exc)

    def _run_with(status: int, payload: bytes):
        exc = HttpError(_FakeResp(status), payload)
        monkeypatch.setattr("app.sender.build", lambda *a, **kw: _FakeService(exc))
        return _send_via_gmail(
            to_email="lead@example.com",
            subject="Hello",
            body="Body",
            from_email="sender@gmail.com",
            access_token="tok",
            reply_to_email="r+tok1234567890@reply.sellgym.in",
        )

    assert _run_with(429, b'{"error": {"message": "Rate Limit Exceeded"}}') is None
    assert _run_with(503, b'{"error": {"message": "Backend Error"}}') is None

    bounce = _run_with(400, b'{"error": {"message": "Invalid recipient"}}')
    assert isinstance(bounce, SendFailure) and bounce.error_type == "bounce"

    perm = _run_with(403, b'{"error": {"message": "Request had insufficient authentication scopes: insufficientPermissions"}}')
    assert isinstance(perm, SendFailure) and perm.error_type == "permission_denied"
