"""Comprehensive tests for atomic rolling-24h inbox quota & structured Gmail API errors.

Uses mocked Gmail API responses and local SQLite DB — zero real emails sent.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import json
from unittest.mock import MagicMock, patch

import pytest
from googleapiclient.errors import HttpError
from sqlalchemy import select

from app.database import AsyncSessionLocal, Base, engine
from app.email_health.quota import (
    finalize_inbox_quota_reservation,
    get_inbox_quota_snapshot,
    reserve_inbox_send_quota,
)
from app.models import Campaign, EmailLog, Inbox, InboxQuotaReservation, Lead, User
from app.sender import SendFailure, _send_via_gmail


def _http_err(status: int, reason: str, message: str, domain: str = "global", retry_after: str | None = None) -> HttpError:
    resp = MagicMock()
    resp.status = status
    resp.reason = reason
    headers = {"retry-after": retry_after} if retry_after is not None else {}
    resp.get = lambda k, default=None: headers.get(k.lower(), default)
    body = json.dumps({
        "error": {
            "code": status,
            "message": message,
            "errors": [{"domain": domain, "reason": reason, "message": message}],
        }
    }).encode("utf-8")
    return HttpError(resp=resp, content=body)


@pytest.mark.asyncio
async def test_rolling_24h_shared_quota_30_cap_and_independent_inboxes():
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    now = dt.datetime.utcnow()
    async with AsyncSessionLocal() as db:
        u = User(email="quota-u1@test.io", username="quotau1", role="user", is_active=True)
        db.add(u)
        await db.flush()
        inb_a = Inbox(owner_id=u.id, email="a@test.io", provider="gmail", max_emails_per_day=30)
        inb_b = Inbox(owner_id=u.id, email="b@test.io", provider="gmail", max_emails_per_day=30)
        c1 = Campaign(owner_id=u.id, name="C1", status="active")
        c2 = Campaign(owner_id=u.id, name="C2", status="active")
        c3 = Campaign(owner_id=u.id, name="C3", status="active")
        c4 = Campaign(owner_id=u.id, name="C4", status="active")
        db.add_all([inb_a, inb_b, c1, c2, c3, c4])
        await db.flush()

        # 10 + 10 + 10 = 30 shared across 3 campaigns on Inbox A
        for camp in (c1, c2, c3):
            for i in range(10):
                res, snap = await reserve_inbox_send_quota(
                    db, inbox=inb_a, owner_id=u.id, campaign_id=camp.id,
                    lead_id=None, queue_slot_id=None, sequence_index=0, now_utc=now,
                )
                assert res is not None, f"Expected reservation for {camp.name} #{i}"
                await finalize_inbox_quota_reservation(db, res, status="accepted", provider_message_id=f"gm-{camp.id}-{i}")

        # 31st attempt from Campaign 4 on Inbox A MUST be rejected
        res31, snap31 = await reserve_inbox_send_quota(
            db, inbox=inb_a, owner_id=u.id, campaign_id=c4.id,
            lead_id=None, queue_slot_id=None, sequence_index=0, now_utc=now,
        )
        assert res31 is None
        assert snap31["attempts_last_24h"] == 30
        assert snap31["remaining_app_quota"] == 0

        # Inbox B MUST have its own independent quota of 30
        res_b, snap_b = await reserve_inbox_send_quota(
            db, inbox=inb_b, owner_id=u.id, campaign_id=c4.id,
            lead_id=None, queue_slot_id=None, sequence_index=0, now_utc=now,
        )
        assert res_b is not None
        assert snap_b["remaining_app_quota"] == 29

        # Rolling 24h boundary: 25h later, old reservations expire!
        later = now + dt.timedelta(hours=25)
        snap_later = await get_inbox_quota_snapshot(db, inb_a, now_utc=later)
        assert snap_later["attempts_last_24h"] == 0
        assert snap_later["remaining_app_quota"] == 30


@pytest.mark.asyncio
async def test_ambiguous_and_rejected_stay_counted_while_deferred_releases():
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    now = dt.datetime.utcnow()
    async with AsyncSessionLocal() as db:
        u = User(email="quota-u2@test.io", username="quotau2", role="user", is_active=True)
        db.add(u)
        await db.flush()
        inb = Inbox(owner_id=u.id, email="cap3@test.io", provider="gmail", max_emails_per_day=3)
        lead = Lead(owner_id=u.id, email="p1@test.io", name="P1", status="active")
        camp = Campaign(owner_id=u.id, name="Cap3", status="active")
        db.add_all([inb, lead, camp])
        await db.flush()

        # Pre-existing legacy EmailLog counts on Day 1!
        db.add(EmailLog(lead_id=lead.id, campaign_id=camp.id, inbox_id=inb.id, sent_at=now - dt.timedelta(hours=2)))
        await db.flush()

        snap0 = await get_inbox_quota_snapshot(db, inb, now_utc=now)
        assert snap0["attempts_last_24h"] == 1
        assert snap0["remaining_app_quota"] == 2

        # Ambiguous outcome stays COUNTED
        r1, _ = await reserve_inbox_send_quota(
            db, inbox=inb, owner_id=u.id, campaign_id=camp.id, lead_id=lead.id, queue_slot_id=101, now_utc=now
        )
        await finalize_inbox_quota_reservation(db, r1, status="ambiguous", error_code="ambiguous_outcome")

        # Deferred (API 429 never submitted) does NOT burn a slot
        r2, _ = await reserve_inbox_send_quota(
            db, inbox=inb, owner_id=u.id, campaign_id=camp.id, lead_id=lead.id, queue_slot_id=102, now_utc=now
        )
        await finalize_inbox_quota_reservation(db, r2, status="deferred", error_code="api_rate_limited")

        # Rejected attempt stays COUNTED
        r3, _ = await reserve_inbox_send_quota(
            db, inbox=inb, owner_id=u.id, campaign_id=camp.id, lead_id=lead.id, queue_slot_id=103, now_utc=now
        )
        await finalize_inbox_quota_reservation(db, r3, status="rejected", error_code="sender_limit_exceeded")

        # Total reservations in DB counted = r1 + r3 = 2; legacy EmailLog = 1 -> max = 2 -> remaining = 1
        snap_final = await get_inbox_quota_snapshot(db, inb, now_utc=now)
        assert snap_final["reservations_last_24h"] == 2
        assert snap_final["remaining_app_quota"] == 1


@pytest.mark.parametrize(
    "exc,expected_type,expected_retry_after",
    [
        (_http_err(401, "authError", "Invalid Credentials"), "auth_failed", None),
        (_http_err(403, "dailyLimitExceeded", "Daily Limit Exceeded"), "sender_limit_exceeded", None),
        (_http_err(403, "userRateLimitExceeded", "You have reached a limit for sending mail."), "sender_limit_exceeded", None),
        (_http_err(403, "rateLimitExceeded", "Too many concurrent requests", retry_after="45"), "api_rate_limited", 45),
        (_http_err(403, "domainPolicy", "Domain policy restricts sending"), "permission_denied", None),
        (_http_err(429, "quotaExceeded", "Mail sending limit reached"), "sender_limit_exceeded", None),
        (_http_err(429, "rateLimitExceeded", "Concurrent request limit", retry_after="15"), "api_rate_limited", 15),
        (_http_err(500, "backendError", "Backend Error"), "temporary_error", None),
        (_http_err(503, "backendError", "Service Unavailable", retry_after="60"), "temporary_error", 60),
        (_http_err(400, "invalidArgument", "Invalid To header"), "bounce", None),
        (_http_err(404, "notFound", "Requested entity was not found"), "invalid_recipient", None),
    ],
)
def test_gmail_structured_error_classification(exc, expected_type, expected_retry_after):
    mock_service = MagicMock()
    mock_service.users.return_value.messages.return_value.send.return_value.execute.side_effect = exc

    with patch("app.sender.build", return_value=mock_service):
        res = _send_via_gmail(
            to_email="dest@example.org",
            subject="Hello",
            body="Body",
            from_email="sender@example.org",
            access_token="dummy-token",
            retry_on_auth_fail=False,
        )
    assert isinstance(res, SendFailure)
    assert res.error_type == expected_type
    assert res.retry_after_seconds == expected_retry_after


def test_gmail_network_timeout_classified_as_ambiguous():
    mock_service = MagicMock()
    mock_service.users.return_value.messages.return_value.send.return_value.execute.side_effect = TimeoutError("timed out")

    with patch("app.sender.build", return_value=mock_service):
        res = _send_via_gmail(
            to_email="dest@example.org",
            subject="Hello",
            body="Body",
            from_email="sender@example.org",
            access_token="dummy-token",
            retry_on_auth_fail=False,
        )
    assert isinstance(res, SendFailure)
    assert res.error_type == "ambiguous_outcome"
